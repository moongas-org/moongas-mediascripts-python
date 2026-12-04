"""Load recoverable track YAML and serialize independent ISRC lists."""

import logging
from copy import deepcopy
from pathlib import Path
from typing import Protocol, TypeGuard, cast

from ruamel.yaml.comments import CommentedSeq
from ruamel.yaml.error import YAMLError

from mediascripts.track.track_yaml.track_yaml_common import (
    TextWriter,
    save_yaml_atomically,
    track_yaml,
)

logger = logging.getLogger(__name__)


class _YamlLoader(Protocol):
    def load(self, stream: str) -> object: ...


class _Anchor(Protocol):
    value: str | None


class _SequenceStyle(Protocol):
    anchor: _Anchor

    def yaml_set_anchor(self, value: str | None) -> None: ...


def is_mapping(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict) and all(
        isinstance(key, str) for key in cast(dict[object, object], value)
    )


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def track_recordings(
    document: dict[str, object],
) -> tuple[
    dict[str, object], dict[str, object], list[object], dict[str, dict[str, object]]
]:
    track: object = document.get("trackIdData")
    if track is None:
        track = {}
    if not is_mapping(track):
        raise ValueError("trackIdData must be a mapping")
    music: object = track.get("musicBrainzData")
    if music is None:
        music = {}
    if not is_mapping(music):
        raise ValueError("musicBrainzData must be a mapping")
    entries: object = music.get("recordings")
    if entries is None:
        entries = []
    if not is_list(entries):
        raise ValueError("musicBrainzData recordings must be a list")
    by_id: dict[str, dict[str, object]] = {}
    for entry in entries:
        if not is_mapping(entry) or not isinstance(entry.get("id"), str):
            raise ValueError("musicBrainzData recordings must have string IDs")
        by_id.setdefault(cast(str, entry["id"]).lower(), entry)
    return track, music, entries, by_id


def load_track(path: Path, *, dry_run: bool) -> tuple[str, object, bool]:
    original = path.read_text(encoding="utf-8")
    yaml = track_yaml()
    try:
        return original, cast(_YamlLoader, yaml).load(original), False
    except YAMLError as error:
        backup = path.with_name(path.name + ".bak")
        if not backup.is_file():
            raise
        restored = backup.read_text(encoding="utf-8")
        backup_yaml = track_yaml()
        document = cast(_YamlLoader, backup_yaml).load(restored)
        if not is_mapping(document) or not is_mapping(document.get("trackData")):
            raise ValueError(
                f"Backup is not a track YAML document: {backup}"
            ) from error
        logger.warning("[%s] Unparseable YAML; recovering from %s", path, backup)
        if not dry_run:

            def write(output: TextWriter) -> None:
                output.write(restored)

            if path.read_text(encoding="utf-8") != original:
                raise ValueError(
                    "Track YAML changed during backup recovery; refusing to overwrite"
                )
            save_yaml_atomically(path, write)
            original = restored
        return original, document, True


def normalize_isrcs(document: object) -> bool:
    """Detach aliases and clear invalid ISRC values for re-lookup."""
    if not is_mapping(document):
        return False
    changed = False
    seen_lists: set[int] = set()
    groups: list[list[object]] = []
    for collection_key in ("trackIdData", "mediaFileData"):
        collection = document.get(collection_key)
        if collection_key == "trackIdData" and is_mapping(collection):
            entries = [collection]
        elif is_list(collection):
            entries = collection
        else:
            continue
        for entry in entries:
            if not is_mapping(entry):
                continue
            music = entry.get("musicBrainzData")
            if is_mapping(music) and is_list(recordings := music.get("recordings")):
                groups.append(recordings)
            data = entry.get("acoustidData")
            if not is_mapping(data) or not is_list(results := data.get("results")):
                continue
            for result in results:
                if not is_mapping(result) or not is_list(
                    recordings := result.get("recordings")
                ):
                    continue
                groups.append(recordings)
    for recordings in groups:
        for recording in recordings:
            if not is_mapping(recording) or "isrcs" not in recording:
                continue
            value = recording.get("isrcs")
            valid = is_list(value) and all(
                isinstance(item, str) and item.strip() for item in value
            )
            if not valid:
                logger.warning(
                    "Recording %r: invalid or missing isrcs %r; resetting to [] for lookup",
                    recording.get("id"),
                    value,
                )
            items = value if valid and is_list(value) else []
            shared = is_list(value) and id(value) in seen_lists
            if is_list(value):
                seen_lists.add(id(value))
            normalized = (
                deepcopy(value)
                if valid and isinstance(value, CommentedSeq)
                else CommentedSeq(items)
            )
            style = cast(_SequenceStyle, normalized)
            style.yaml_set_anchor(None)
            if (
                not isinstance(value, CommentedSeq)
                or cast(_SequenceStyle, value).anchor.value is not None
                or shared
                or not valid
            ):
                changed = True
            recording["isrcs"] = normalized
    return changed
