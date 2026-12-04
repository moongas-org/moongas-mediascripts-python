"""Copy MusicBrainz recordings from media-file AcoustID results to track identifiers."""

import argparse
import logging
import os
import shlex
from collections.abc import MutableMapping
from copy import deepcopy
from io import StringIO
from pathlib import Path
from typing import Protocol, cast

from ruamel.yaml.error import YAMLError

from mediascripts.track.track_yaml.scan_media_files_to_track_yaml import (
    TRACK_YAML_SUFFIXES,
    collection_data_path,
    load_track_yaml_files,
)
from mediascripts.track.track_yaml.track_yaml_common import (
    TextWriter,
    save_yaml_atomically,
    show_yaml_file_diff,
    track_yaml,
)

logger = logging.getLogger(__name__)


class _Yaml(Protocol):
    def load(self, stream: str) -> object: ...
    def dump(self, data: MutableMapping[str, object], stream: StringIO) -> None: ...


class NotTrackYaml(ValueError):
    pass


def _mapping(value: object, name: str) -> MutableMapping[str, object]:
    if not isinstance(value, MutableMapping):
        raise ValueError(f"{name} must be a mapping")
    return cast(MutableMapping[str, object], value)


def _list(value: object, name: str) -> list[object]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list")
    return cast(list[object], value)


def _key(data: MutableMapping[str, object], default: str, *aliases: str) -> str:
    return next((key for key in (default, *aliases) if key in data), default)


def _recording_id(recording: object) -> str:
    value = _mapping(recording, "recording").get("id")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("recording id must be a non-empty string")
    return value.strip().casefold()


def _clear_anchor_names(value: object, seen: set[int]) -> None:
    if id(value) in seen:
        return
    seen.add(id(value))
    set_anchor = getattr(value, "yaml_set_anchor", None)
    if callable(set_anchor):
        set_anchor(None)
    if isinstance(value, MutableMapping):
        for key, child in cast(MutableMapping[object, object], value).items():
            _clear_anchor_names(key, seen)
            _clear_anchor_names(child, seen)
    elif isinstance(value, list):
        for child in cast(list[object], value):
            _clear_anchor_names(child, seen)


def copy_recordings(path: Path, dry_run: bool = False) -> bool:
    original = path.read_text(encoding="utf-8")
    yaml = cast(_Yaml, track_yaml(preserve_quotes=True))
    loaded = yaml.load(original)
    if not isinstance(loaded, MutableMapping):
        raise NotTrackYaml("Expected a track YAML mapping")
    document = cast(MutableMapping[str, object], loaded)
    if "trackData" not in document and "track_data" not in document:
        raise NotTrackYaml("Expected a trackData mapping")
    if not isinstance(
        document.get("trackData", document.get("track_data")), MutableMapping
    ):
        raise ValueError("Expected a trackData mapping")

    media_key = _key(document, "mediaFileData", "media_file_data", "mediafile_data")
    sources: list[object] = []
    for entry in _list(document.get(media_key), media_key):
        media = _mapping(entry, media_key)
        acoustid_key = _key(media, "acoustidData", "acoustid_data")
        if media.get(acoustid_key) is None:
            continue
        acoustid = _mapping(media[acoustid_key], acoustid_key)
        for result in _list(acoustid.get("results"), "acoustidData results"):
            match = _mapping(result, "acoustidData result")
            sources.extend(_list(match.get("recordings"), "acoustidData recordings"))
    if not sources:
        return False

    track_key = _key(document, "trackIdData", "track_id_data")
    track: MutableMapping[str, object] = (
        _mapping(document[track_key], track_key)
        if document.get(track_key) is not None
        else {}
    )
    music_key = _key(track, "musicBrainzData", "musicbrainz_data", "musicbrains_data")
    music: MutableMapping[str, object] = (
        _mapping(track[music_key], music_key)
        if track.get(music_key) is not None
        else {}
    )
    recordings = _list(music.get("recordings"), "musicBrainzData recordings")
    seen = {_recording_id(recording) for recording in recordings}
    additions: list[object] = []
    for recording in sources:
        recording_id = _recording_id(recording)
        if recording_id not in seen:
            copied = deepcopy(recording)
            _clear_anchor_names(copied, set())
            additions.append(copied)
            seen.add(recording_id)
    if not additions:
        return False

    recordings.extend(additions)
    music["recordings"] = recordings
    track[music_key] = music
    document[track_key] = track
    output = StringIO()
    yaml.dump(document, output)
    proposed = output.getvalue()
    if dry_run:
        show_yaml_file_diff(path, original, proposed)
    else:

        def write(stream: TextWriter) -> None:
            stream.write(proposed)

        resolved = path.resolve()
        backup = resolved.with_name(f"{resolved.name}.bak")
        save_yaml_atomically(resolved, write, backup)
        logger.info("%s", shlex.join(["meld", str(backup), str(resolved)]))
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--file", type=Path, help="Process one track YAML file.")
    scope.add_argument(
        "-d",
        "--dir",
        type=Path,
        help="Recursively scan a directory instead of the collection.",
    )
    parser.add_argument(
        "-c", "--count", type=int, help="Update at most this many track YAML files."
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Show changes without writing files.",
    )
    args = parser.parse_args()
    if args.count is not None and args.count < 0:
        parser.error("--count must be non-negative")
    logging.basicConfig(
        level=getattr(
            logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO
        )
    )
    try:
        if args.file is not None:
            if (
                not args.file.is_file()
                or args.file.suffix.lower() not in TRACK_YAML_SUFFIXES
            ):
                raise ValueError(
                    f"Specified file is not an existing YAML file: {args.file}"
                )
            files = [args.file]
        else:
            files = load_track_yaml_files(
                collection_data_path(args.dir), album_directories_only=False
            )
        updated = 0
        failed = 0
        for path in files:
            if args.count is not None and updated >= args.count:
                break
            try:
                if copy_recordings(path, dry_run=args.dry_run):
                    updated += 1
                    logger.info(
                        "%s %s", "Would update" if args.dry_run else "Updated", path
                    )
            except NotTrackYaml as error:
                if args.file is not None:
                    logger.warning("Could not process %s: %s", path, error)
                    failed += 1
                else:
                    logger.debug("Skipping non-track YAML %s", path)
            except (OSError, UnicodeError, YAMLError, ValueError, TypeError) as error:
                logger.warning("Could not process %s: %s", path, error)
                failed += 1
        logger.info(
            "%d %s, %d failed",
            updated,
            "would change" if args.dry_run else "updated",
            failed,
        )
        return 1 if failed else 0
    except (OSError, ValueError) as error:
        logger.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
