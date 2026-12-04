"""Shared metadata comparison, scanning, atomic writes, diffs, and CLI for track YAML scripts."""

import argparse
import logging
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping
from difflib import unified_diff
from pathlib import Path
from typing import Protocol, TextIO, cast

import mutagen
from dataclass_wizard import fromdict
from dataclass_wizard.v0.errors import JSONWizardError
from mediascan.types.track.track_data import TrackData
from mediascan.types.track.track_yaml_file_validator import (
    is_list,
    is_mapping,
    load_document,
    validate_track_yaml_content as validate_mediascan_track_yaml_content,
)
from mediascan.types.track.track_yaml_file import TrackYamlFile
from mediascan.types.album.album_path import AlbumPathBuilder
from mutagen.easyid3 import EasyID3
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError as RuamelYAMLError
from yaml import YAMLError as PyYAMLError, safe_dump

from mediascripts.common.yaml import create_yaml

logger = logging.getLogger(__name__)

BOOLEAN_LIKE_STRINGS = frozenset(
    {
        "y",
        "Y",
        "yes",
        "Yes",
        "YES",
        "true",
        "True",
        "TRUE",
        "on",
        "On",
        "ON",
        "n",
        "N",
        "no",
        "No",
        "NO",
        "false",
        "False",
        "FALSE",
        "off",
        "Off",
        "OFF",
    }
)
TAG_FIELDS = {
    "title": "title",
    "artist": "artist",
    "albumartist": "albumartist",
    "album": "album",
    "genre": "genre",
    "year": "date",
}
TRACK_ERRORS = (
    OSError,
    UnicodeError,
    PyYAMLError,
    RuamelYAMLError,
    JSONWizardError,
    ValueError,
    TypeError,
    mutagen.MutagenError,
)


class TextWriter(Protocol):
    def write(self, text: str, /) -> int: ...


class _YamlLoader(Protocol):
    def load(self, stream: TextIO) -> object: ...


class _YamlRepresenter(Protocol):
    def represent_scalar(
        self, tag: str, value: str, style: str | None = None
    ) -> object: ...


def _represent_track_yaml_string(representer: _YamlRepresenter, value: str) -> object:
    style = '"' if value in BOOLEAN_LIKE_STRINGS else None
    return representer.represent_scalar("tag:yaml.org,2002:str", value, style=style)


def track_yaml(typ: str = "rt", *, preserve_quotes: bool = False) -> YAML:
    """Create a YAML handler that quotes boolean-like strings."""
    yaml = create_yaml(typ=typ)
    yaml.preserve_quotes = preserve_quotes
    yaml.default_flow_style = False
    yaml.representer.add_representer(str, _represent_track_yaml_string)
    return yaml


def validate_track_yaml_content(content: str) -> dict[str, object]:
    document = load_document(content)
    identifiers = document.get("trackIdData")
    if not is_mapping(identifiers) or "musicBrainzData" not in identifiers:
        return validate_mediascan_track_yaml_content(content)
    music = identifiers["musicBrainzData"]
    if music is not None:
        if (
            not is_mapping(music)
            or music.keys() != {"recordings"}
            or not is_list(music["recordings"])
        ):
            raise ValueError(
                "trackIdData.musicBrainzData must contain a recordings list"
            )
        for recording in music["recordings"]:
            if not is_mapping(recording):
                raise ValueError("MusicBrainz recording must be a mapping")
            if not isinstance(recording.get("id"), str) or not recording["id"]:
                raise ValueError("MusicBrainz recording id must be a non-empty string")
            for key, value in recording.items():
                if key == "id" or value is None:
                    continue
                if key == "isrcs":
                    valid = is_list(value) and all(
                        isinstance(item, str) for item in value
                    )
                elif key == "length":
                    valid = type(value) is int
                elif key == "video":
                    valid = type(value) is bool
                elif key in {"title", "disambiguation", "firstReleaseDate"}:
                    valid = isinstance(value, str)
                else:
                    continue
                if not valid:
                    raise ValueError(f"MusicBrainz recording {key} has an invalid type")
    remaining = {
        key: value for key, value in identifiers.items() if key != "musicBrainzData"
    }
    validate_mediascan_track_yaml_content(
        safe_dump({**document, "trackIdData": remaining})
    )
    loaded: object = getattr(TrackYamlFile, "from_yaml")(content)
    if not isinstance(loaded, TrackYamlFile):
        raise ValueError("Expected a TrackYamlFile")
    return document


def collection_relative_path(media_path: Path) -> str:
    """Return a leading-slash collection path without resolving library symlinks."""
    collection_root = os.environ.get("MOONGAS_COLLECTION_ROOTDIR")
    if not collection_root:
        raise ValueError(
            "MOONGAS_COLLECTION_ROOTDIR must be set to write collection-relative media paths"
        )
    absolute_root = Path(os.path.abspath(collection_root))
    absolute_media_path = Path(os.path.abspath(media_path))
    try:
        relative_path = absolute_media_path.relative_to(absolute_root)
    except ValueError as error:
        raise ValueError(
            f"Media file is outside the collection root: {media_path}"
        ) from error
    return f"/{relative_path.as_posix()}"


def save_yaml_atomically(
    yaml_path: Path,
    write: Callable[[TextWriter], None],
    backup_path: Path | None = None,
    *,
    create_only: bool = False,
) -> None:
    """Stage YAML atomically; optionally create a new file without overwriting."""
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=yaml_path.parent,
            prefix=f".{yaml_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            write(stream)
        if create_only:
            os.link(temporary_path, yaml_path)
        else:
            temporary_path.chmod(stat.S_IMODE(yaml_path.stat().st_mode))
            if backup_path is not None:
                shutil.copy2(yaml_path, backup_path)
            os.replace(temporary_path, yaml_path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def format_field_diff(
    field: str, original: str, updated: str, updated_label: str
) -> str:
    return f"  {field}: Track YAML = {original}; {updated_label} = {updated}"


def show_yaml_file_diff(path: Path, original: str, proposed: str) -> None:
    """Print a unified diff, including explicit missing-final-newline markers."""
    lines = unified_diff(
        original.splitlines(keepends=True),
        proposed.splitlines(keepends=True),
        fromfile=str(path),
        tofile=f"{path} (proposed)",
    )
    for line in lines:
        print(line, end="" if line.endswith("\n") else "\n", flush=True)
        if not line.endswith("\n"):
            print("\\ No newline at end of file", flush=True)


def report_walk_error(error: OSError) -> None:
    raise error


def iter_collection_files(
    path: Path,
    album_directories_only: bool = True,
    onerror: Callable[[OSError], None] = report_walk_error,
) -> Iterator[Path]:
    """Walk library symlinks, optionally restricting files to album directories."""
    for root, _, filenames in os.walk(path, followlinks=True, onerror=onerror):
        directory = Path(root)
        if album_directories_only and not AlbumPathBuilder.of(directory).valid:
            continue
        for filename in sorted(filenames):
            yield directory / filename


def load_track_metadata(track_path: Path) -> tuple[TrackData, EasyID3] | None:
    """Load core track metadata only, or return None for an excluded artist."""
    exclude_keywords = [
        keyword
        for keyword in os.environ.get("COPY_MEDIALIB_EXCLUDE_KEYWORDS", "").splitlines()
        if keyword.strip()
    ]
    artist_dirname = AlbumPathBuilder.of(track_path.parent).artist_dirname
    if any(keyword in artist_dirname for keyword in exclude_keywords):
        logger.debug(
            "[%s] Skipping excluded artist directory %r", track_path, artist_dirname
        )
        return None
    yaml_path = track_path.with_suffix(".yml")
    with yaml_path.open(encoding="utf-8") as stream:
        document = cast(_YamlLoader, track_yaml(typ="safe")).load(stream)
    if not is_mapping(document):
        raise ValueError("Expected a track YAML mapping, not a sequence")
    data = document.get("trackData", document.get("track_data"))
    if not is_mapping(data):
        raise ValueError("Expected a trackData mapping")
    track_data = fromdict(TrackData, data)
    if any(keyword in track_data.artist for keyword in exclude_keywords):
        logger.debug("[%s] Skipping excluded artist %r", track_path, track_data.artist)
        return None
    return track_data, EasyID3(track_path)


def tag_values(tags: EasyID3, field: str) -> list[str]:
    values = [
        value.strip()
        for value in cast(Mapping[str, list[str]], tags).get(TAG_FIELDS[field], [])
    ]
    if field == "year":
        return [
            value[:4] if re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value) else value
            for value in values
        ]
    return values


def track_field_values(
    track_data: TrackData, tags: EasyID3, field: str
) -> tuple[str, list[str]]:
    return str(getattr(track_data, field)).strip(), tag_values(tags, field)


def process_collection(
    collection_data_path: Path,
    track_handler: Callable[[Path, bool], bool],
    quiet: bool = False,
    album_directories_only: bool = True,
) -> bool:
    matches = True

    def report_walk_error(error: OSError) -> None:
        nonlocal matches
        matches = False
        logger.error("Could not scan collection: %s", error)

    for track_path in iter_collection_files(
        collection_data_path, album_directories_only, report_walk_error
    ):
        if track_path.suffix.lower() == ".mp3":
            if not track_handler(track_path, quiet):
                matches = False
    return matches


def run_cli(
    description: str | None, track_handler: Callable[[Path, bool], bool]
) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Only report differences and errors; suppress matching tracks.",
    )
    parser.add_argument(
        "-d",
        "--dir",
        type=Path,
        help="Recursively scan this directory instead of the configured collection.",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.dir is not None:
        if not args.dir.is_dir():
            logger.error(
                "Specified directory does not exist or is not a directory: %s", args.dir
            )
            return 1
        return (
            0
            if process_collection(
                args.dir,
                quiet=args.quiet,
                album_directories_only=False,
                track_handler=track_handler,
            )
            else 1
        )
    collection_root = os.environ.get("MOONGAS_COLLECTION_ROOTDIR")
    if not collection_root:
        logger.error("MOONGAS_COLLECTION_ROOTDIR must be set")
        return 1
    data_path = Path(collection_root) / "data"
    if not data_path.is_dir():
        logger.error("Collection data directory does not exist: %s", data_path)
        return 1
    return (
        0
        if process_collection(data_path, quiet=args.quiet, track_handler=track_handler)
        else 1
    )
