"""Import external media files into a Moongas collection directory structure."""

import argparse
import logging
import os
import re
import shutil
import time
from PIL import Image
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import mutagen
from mediascan.types.artist.artist_yaml_file_loader import load_artist_yaml_file
from mediascan.types.track.track_yaml_file_loader import load_track_yaml_file
from mediascan.types.track.track_yaml_file_validator import load_document
from mediascan.types.config.mediascan_config_loader import load_mediascan_config_file

from mediascripts.common.files import (
    album_directory,
    exact_existing_directory_name,
    path_component,
)
from mediascripts.mediafile.auto_tag_media_file import load_media, text_values

logger = logging.getLogger(__name__)
COVER_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
UNKNOWN_NAMES = {"unknown", "unknown artist", "various artists", "va"}
GENERIC_DIR_NAMES = {
    "cd",
    "cd1",
    "cd2",
    "disc",
    "disc1",
    "disc2",
    "tracks",
    "track",
    "music",
}


@dataclass
class ImportCounts:
    found: int = 0
    imported: int = 0
    failed: int = 0
    skipped: int = 0
    previewed: int = 0


@dataclass
class ImportProposal:
    source: Path
    destination: Path
    artist: str
    albumartist: str
    album: str
    title: str
    year: int
    tracknumber: int | None
    tags: dict[str, str]


def directory_name_key(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = value.replace("&", " and ").replace("’", "'").replace("´", "'")
    return re.sub(r"[\W_]+", " ", value).strip()


def unescape_directory_name(value: str) -> str:
    return value.replace("_", ".").strip()


def configured_media_extensions(config_root: Path | None = None) -> set[str]:
    root = config_root
    if root is None:
        root_value = os.environ.get("MOONGAS_COLLECTION_ROOTDIR")
        if not root_value:
            raise ValueError("MOONGAS_COLLECTION_ROOTDIR must be set")
        root = Path(root_value)
    config_path = root / "mediascan-config.yml"
    config = load_mediascan_config_file(config_path)
    media_exts = config.media_exts
    if not media_exts:
        raise ValueError(f"{config_path}: mediaExts must be a non-empty list")

    extensions: set[str] = set()
    for value in media_exts:
        if not value.strip():
            raise ValueError(
                f"{config_path}: mediaExts entries must be non-empty strings"
            )
        extension = value.strip().casefold()
        if not extension.startswith("."):
            raise ValueError(f"{config_path}: invalid media extension {value!r}")
        extensions.add(extension)
    if not extensions:
        raise ValueError(f"{config_path}: mediaExts must not be empty")
    return extensions


def strip_track_number(stem: str) -> tuple[int | None, str]:
    match = re.match(r"^(?:(\d{1,3})(?:[.\-_)\s]+)?)", stem.strip())
    number = int(match.group(1)) if match and match.group(1) else None
    if match is not None and match.group(1) is not None:
        stem = stem[match.end() :].strip(" ._-)")
    stem = re.sub(r"^[-.\s]+|[-.\s]+$", "", stem)
    return number, stem


def split_filename_title(path: Path) -> tuple[str | None, str | None, str]:
    stem = path.stem.strip()
    number, stem = strip_track_number(stem)
    parts = [part.strip() for part in re.split(r"\s+[—–-]\s+", stem) if part.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], " - ".join(parts[2:])
    if len(parts) == 2:
        return parts[0], None, parts[1]
    del number
    return None, None, stem


YEAR_PATTERN = re.compile(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)")


def year_candidates(path: Path, tags: dict[str, str]) -> list[int]:
    candidates: list[int] = []
    if tags.get("year"):
        match = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", tags["year"])
        if match:
            candidates.append(int(match.group(1)))

    for directory in (path.parent, path.parent.parent):
        for match in YEAR_PATTERN.findall(directory.name):
            candidates.append(int(match))
    for match in YEAR_PATTERN.findall(path.stem):
        candidates.append(int(match))

    unique = list(dict.fromkeys(candidates))
    if len(unique) == 1:
        return unique
    return []


def tag_values(path: Path) -> dict[str, str]:
    if path.suffix.lower() not in configured_media_extensions():
        return {}
    try:
        media = load_media(path)
    except (OSError, ValueError, mutagen.MutagenError) as error:
        raise ValueError(f"Could not read media tags: {error}") from error

    values: dict[str, str] = {}
    for field in ("albumartist", "artist", "album", "title", "year", "tracknumber"):
        try:
            candidates = [
                value.strip() for value in text_values(media, field) if value.strip()
            ]
        except (
            KeyError,
            AttributeError,
            ValueError,
            TypeError,
            mutagen.MutagenError,
        ) as error:
            raise ValueError(f"Could not read media tag {field}: {error}") from error
        if candidates:
            values[field] = candidates[0]
    return values


def track_yaml_paths(directory: Path) -> list[Path]:
    paths: list[Path] = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".yml", ".yaml"}:
            continue
        if path.stem.casefold() in {"album", "artist", "artists", "files"}:
            continue
        try:
            document = load_document(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            logger.warning("Could not read YAML %s: %s", path, error)
            continue
        if "trackData" in document or "track_data" in document:
            paths.append(path)
    return paths


def artist_yaml_primary_name(artist_dir: Path) -> str | None:
    for filename in ("artist.yml", "artist.yaml"):
        path = artist_dir / filename
        if not path.is_file():
            continue
        try:
            artist_file = load_artist_yaml_file(path)
            for name in artist_file.artist_data.artist_names:
                if name.strip():
                    return name.strip()
        except (OSError, ValueError) as error:
            logger.warning("Could not read artist YAML %s: %s", path, error)
    return None


def artist_directory_albumartist(
    roots: list[Path], artist: str
) -> tuple[str, str] | None:
    for root in roots:
        exact_artist_dir = exact_existing_directory_name(root, artist)
        if exact_artist_dir is None:
            artist_dir = equivalent_existing_artist_directory(root, artist)
        else:
            artist_dir = root / exact_artist_dir
        if artist_dir is None:
            continue
        counts: dict[str, int] = {}
        artist_values: dict[str, str] = {}
        for track_yaml in track_yaml_paths(artist_dir):
            try:
                loaded = load_track_yaml_file(track_yaml)
                data = loaded.track_data
            except (OSError, ValueError) as error:
                logger.warning("Could not read track YAML %s: %s", track_yaml, error)
                continue
            albumartist = data.albumartist.strip()
            if not albumartist:
                continue
            key = directory_name_key(albumartist)
            counts[key] = counts.get(key, 0) + 1
            artist_values[key] = albumartist
        if counts:
            highest = max(counts.values())
            winners = [key for key, count in counts.items() if count == highest]
            if len(winners) == 1:
                winner = winners[0]
                logger.info(
                    "Resolved albumartist %r from track YAML metadata under %s",
                    artist_values[winner],
                    artist_dir,
                )
                return artist_values[winner], ""
        primary_name = artist_yaml_primary_name(artist_dir)
        if primary_name:
            logger.info(
                "Resolved albumartist %r from artist YAML under %s",
                primary_name,
                artist_dir,
            )
            return primary_name, ""
        counts: dict[str, int] = {}
        artist_values: dict[str, str] = {}
        for track_yaml in track_yaml_paths(artist_dir):
            try:
                loaded = load_track_yaml_file(track_yaml)
                data = loaded.track_data
            except (OSError, ValueError) as error:
                logger.warning("Could not read track YAML %s: %s", track_yaml, error)
                continue
            albumartist = data.albumartist.strip()
            if not albumartist:
                continue
            key = directory_name_key(albumartist)
            counts[key] = counts.get(key, 0) + 1
            artist_values[key] = albumartist
        if counts:
            highest = max(counts.values())
            winners = [key for key, count in counts.items() if count == highest]
            if len(winners) == 1:
                winner = winners[0]
                logger.info(
                    "Resolved albumartist %r from most common track YAML metadata under %s",
                    artist_values[winner],
                    artist_dir,
                )
                return artist_values[winner], ""
    return None


def equivalent_existing_artist_directory(root: Path, artist: str) -> Path | None:
    if not root.exists():
        return None
    exact = exact_existing_directory_name(root, artist)
    if exact is not None:
        return root / exact
    wanted = re.sub(r"[^a-z0-9]+", "", directory_name_key(artist), flags=re.IGNORECASE)
    matches = [
        candidate
        for candidate in sorted(root.iterdir())
        if candidate.is_dir()
        and re.sub(
            r"[^a-z0-9]+", "", directory_name_key(candidate.name), flags=re.IGNORECASE
        )
        == wanted
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def existing_track_yaml_metadata(
    roots: list[Path],
    artist: str,
    album: str,
    year: int,
    title: str,
    tracknumber: int | None,
) -> tuple[str, str] | None:
    matches: list[tuple[str, str]] = []
    for root in roots:
        artist_dir = equivalent_existing_artist_directory(root, artist)
        if artist_dir is None:
            continue
        for candidate in sorted(artist_dir.iterdir() if artist_dir.is_dir() else []):
            if not candidate.is_dir():
                continue
            directory_match = re.fullmatch(r"(.+?)\s*\[(\d{4})\]\s*$", candidate.name)
            if not directory_match:
                continue
            candidate_album = directory_match.group(1)
            candidate_year = int(directory_match.group(2))
            if (
                directory_name_key(candidate_album) == directory_name_key(album)
                and candidate_year == year
            ):
                metadata = track_yaml_metadata(candidate, title, tracknumber)
                if metadata is not None:
                    matches.append(metadata)

    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0]
    if len(unique) > 1:
        logger.warning(
            "Ambiguous track YAML metadata across existing album directories"
        )
    return None


def track_yaml_metadata(
    album_dir: Path, title: str, tracknumber: int | None
) -> tuple[str, str] | None:
    matches: list[tuple[str, str]] = []
    for path in track_yaml_paths(album_dir):
        try:
            loaded = load_track_yaml_file(path)
            data = loaded.track_data
        except (OSError, ValueError) as error:
            logger.warning("Could not read track YAML %s: %s", path, error)
            continue
        stem_match = re.match(r"^(\d+(?:\.\d+)?)\s*[-.]\s*", path.stem)
        stem_number: int | None = None
        if stem_match:
            parts = stem_match.group(1).split(".")
            stem_number = int(parts[-1])
        title_match = directory_name_key(data.title) == directory_name_key(title)
        number_match = tracknumber is not None and stem_number == tracknumber
        if title_match or number_match:
            matches.append((data.albumartist.strip(), data.artist.strip()))

    if not matches:
        return None
    unique = list(dict.fromkeys(matches))
    if len(unique) != 1:
        logger.warning(
            "Ambiguous track YAML metadata for title=%r tracknumber=%r",
            title,
            tracknumber,
        )
        return None
    return unique[0]


def infer_proposal(
    source: Path,
    destination_root: Path,
    roots: list[Path] | None = None,
) -> ImportProposal:
    tags = tag_values(source)
    filename_artist, filename_album, filename_title = split_filename_title(source)

    artist = tags.get("albumartist") or tags.get("artist") or filename_artist
    if not artist:
        grandparent = unescape_directory_name(source.parent.parent.name)
        parent = unescape_directory_name(source.parent.name)
        if directory_name_key(parent) not in GENERIC_DIR_NAMES:
            artist = grandparent
        elif grandparent:
            artist = grandparent

    album = tags.get("album")
    if not album:
        parent = unescape_directory_name(source.parent.name)
        grandparent = unescape_directory_name(source.parent.parent.name)
        if filename_album:
            album = filename_album
        elif directory_name_key(parent) not in GENERIC_DIR_NAMES:
            stripped = re.sub(r"\s*[\[(]\d{4}[\])]?\s*$", "", parent).strip()
            album = stripped or parent
        elif directory_name_key(grandparent) not in GENERIC_DIR_NAMES:
            album = re.sub(r"\s*[\[(]\d{4}[\])]?\s*$", "", grandparent).strip()

    title = tags.get("title") or filename_title or source.stem

    years = year_candidates(source, tags)
    if len(years) != 1:
        raise ValueError("Album year could not be determined reliably")
    year = years[0]

    if (
        not artist
        or not album
        or directory_name_key(artist) in UNKNOWN_NAMES
        or directory_name_key(album) in UNKNOWN_NAMES
    ):
        raise ValueError("Artist/albumartist or album could not be determined reliably")

    search_roots = roots if roots is not None else [destination_root]
    exact_artist = next(
        (
            exact_name
            for root in search_roots
            if (exact_name := exact_existing_directory_name(root, artist)) is not None
        ),
        None,
    )
    if exact_artist:
        artist = exact_artist

    tracknumber: int | None = None
    raw_track = tags.get("tracknumber")
    if raw_track:
        match = re.match(r"(\d+)", raw_track)
        if match:
            tracknumber = int(match.group(1))
    if tracknumber is None:
        number, _ = strip_track_number(source.stem)
        tracknumber = number

    album_dir = album_directory(destination_root, artist, album, year, search_roots)
    albumartist = artist
    yaml_metadata = existing_track_yaml_metadata(
        search_roots, artist, album, year, title, tracknumber
    )
    if yaml_metadata is None:
        yaml_metadata = artist_directory_albumartist(search_roots, artist)
    if yaml_metadata is not None:
        yaml_albumartist, yaml_artist = yaml_metadata
        albumartist = yaml_albumartist
        tagged_artist = tags.get("artist") or tags.get("albumartist") or ""
        tagged_key = tagged_artist.strip().casefold()
        albumartist_key = yaml_albumartist.strip().casefold()
        if tagged_key and len(tagged_key) < len(albumartist_key):
            artist = yaml_albumartist
        elif tagged_artist and (
            tagged_key == albumartist_key
            or tagged_key.startswith(albumartist_key + " ")
            or tagged_key.startswith(albumartist_key + " ft.")
            or tagged_key.startswith(albumartist_key + " feat.")
        ):
            artist = tagged_artist
        elif yaml_artist:
            artist = yaml_artist
        else:
            artist = tagged_artist or artist
    if tracknumber is None:
        destination_name = f"{path_component(title)}{source.suffix.lower()}"
    else:
        destination_name = (
            f"{tracknumber:02d} - {path_component(title)}{source.suffix.lower()}"
        )
    destination = album_dir / destination_name

    return ImportProposal(
        source=source,
        destination=destination,
        artist=artist,
        albumartist=albumartist,
        album=album,
        title=title,
        year=year,
        tracknumber=tracknumber,
        tags=tags,
    )


def find_media_files(
    src_paths: list[Path], exclude_keywords: list[str] | None = None
) -> list[Path]:
    found: list[Path] = []
    visited: set[Path] = set()
    for src_path in src_paths:
        if not src_path.exists():
            raise ValueError(f"Source directory does not exist: {src_path}")
        if not src_path.is_dir():
            raise ValueError(f"Source path is not a directory: {src_path}")
        for path in sorted(src_path.rglob("*")):
            if exclude_keywords:
                lowered = str(path).casefold()
                if any(
                    keyword.casefold() in lowered
                    for keyword in exclude_keywords
                    if keyword
                ):
                    continue
            resolved = path.resolve()
            if resolved in visited:
                continue
            visited.add(resolved)
            media_extensions = configured_media_extensions()
            if path.is_file() and path.suffix.lower() in media_extensions:
                found.append(path)
    return found


def find_cover_images(src_paths: list[Path]) -> list[Path]:
    covers: list[Path] = []
    for src_path in src_paths:
        for path in sorted(src_path.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in COVER_EXTENSIONS:
                continue
            if path.stem.casefold() in {
                "cover",
                "folder",
                "front",
                "albumart",
                "album art",
                "artwork",
            }:
                covers.append(path)
    return covers


def copy_associated_covers(
    imported_directories: set[Path],
    src_paths: list[Path],
) -> int:
    if not imported_directories:
        return 0
    covers = find_cover_images(src_paths)
    copied = 0
    for album_dir in sorted(imported_directories):
        destination_album_name = re.sub(
            r"\s*\[(?:18|19|20)\d{2}(?:-\d{4})?\]\s*$",
            "",
            album_dir.name,
        ).strip()
        destination_key = directory_name_key(destination_album_name)
        candidates: list[Path] = []
        for cover in covers:
            source_album_name = re.sub(
                r"\s*\[(?:18|19|20)\d{2}(?:-\d{4})?\]\s*$",
                "",
                cover.parent.name,
            ).strip()
            if directory_name_key(source_album_name) == destination_key:
                candidates.append(cover)
        if not candidates:
            continue
        source_cover = sorted(
            candidates,
            key=lambda path: (
                path.stem.lower() not in {"cover", "folder", "front"},
                str(path),
            ),
        )[0]
        destination_cover = album_dir / (
            "cover.webp" if source_cover.suffix.lower() == ".webp" else "cover.jpg"
        )
        if destination_cover.exists():
            continue
        album_dir.mkdir(parents=True, exist_ok=True)
        if source_cover.suffix.lower() == ".png":
            with Image.open(source_cover) as image:
                image.convert("RGB").save(destination_cover, "JPEG", quality=92)
        else:
            shutil.copy2(source_cover, destination_cover)
        copied += 1
    return copied


def confirm(prompt: str) -> bool:
    while True:
        response = input(prompt).strip().lower()
        if response in {"", "s"}:
            return response == ""
        print("Please press ENTER or enter S.")


def print_proposal(proposal: ImportProposal) -> None:
    print(f"Destination: {proposal.destination}")
    print("ID3 tags:")
    print(f"  artist: {proposal.artist}")
    print(f"  albumartist: {proposal.albumartist}")
    print(f"  album: {proposal.album}")
    print(f"  title: {proposal.title}")
    print(f"  year: {proposal.year}")
    if proposal.tracknumber is not None:
        print(f"  tracknumber: {proposal.tracknumber}")


def display_progress(counts: ImportCounts) -> None:
    print(
        f"Import progress: found={counts.found} imported={counts.imported} "
        f"failed={counts.failed} skipped={counts.skipped} previewed={counts.previewed}",
        flush=True,
    )


def default_destination() -> Path:
    root = os.environ.get("MOONGAS_COLLECTION_ROOTDIR")
    if not root:
        raise ValueError("MOONGAS_COLLECTION_ROOTDIR must be set, or use --dst-path")
    config_path = Path(root) / "mediascan-config.yml"
    if not config_path.exists():
        raise FileNotFoundError(str(config_path))
    config = load_mediascan_config_file(config_path)
    directories = config.media_dirs
    if not directories:
        raise ValueError(f"{config_path}: mediaDirs must be a non-empty list")
    first = directories[0]
    if not first.strip():
        raise ValueError(f"{config_path}: mediaDirs[0] must be a non-empty string")
    relative = Path(first.strip().lstrip("/"))
    if not relative.parts or ".." in relative.parts:
        raise ValueError(f"{config_path}: invalid mediaDirs[0]")
    return Path(root) / relative


def copy_file(
    source: Path,
    destination: Path,
    *,
    overwrite_existing: bool,
    overwrite_newer: bool,
    dry_run: bool,
) -> str:
    if destination.exists():
        if not overwrite_existing and not overwrite_newer:
            return "skipped"
        if overwrite_existing:
            source_mtime = source.stat().st_mtime
            destination_mtime = destination.stat().st_mtime
            if source_mtime <= destination_mtime:
                return "skipped"
    if dry_run:
        return "previewed"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return "imported"


def import_media(
    src_paths: list[Path],
    destination: Path,
    *,
    dry_run: bool = False,
    interactive: bool = False,
    overwrite_existing: bool = False,
    overwrite_newer: bool = False,
    count: int | None = None,
    sleep_between_files: int = 0,
    exclude_keywords: list[str] | None = None,
    quiet: bool = False,
) -> bool:
    if overwrite_existing and overwrite_newer:
        raise ValueError(
            "--overwrite-existing and --overwrite-newer are mutually exclusive"
        )
    if sleep_between_files < 0:
        raise ValueError("sleep must be non-negative")

    files = find_media_files(src_paths, exclude_keywords)
    counts = ImportCounts(found=len(files))
    display_progress(counts)
    succeeded = True
    processed = 0
    imported_directories: set[Path] = set()

    for source in files:
        if count is not None and processed >= count:
            break
        if processed and sleep_between_files:
            time.sleep(sleep_between_files)
        processed += 1
        try:
            proposal = infer_proposal(source, destination)
        except (OSError, ValueError, mutagen.MutagenError) as error:
            logger.warning("[import failed] %s: %s", source, error)
            counts.failed += 1
            display_progress(counts)
            succeeded = False
            continue

        if not quiet or interactive:
            print_proposal(proposal)
        if interactive:
            if not confirm("Press ENTER to confirm import, press 'S' to skip: "):
                counts.skipped += 1
                display_progress(counts)
                continue

        try:
            result = copy_file(
                proposal.source,
                proposal.destination,
                overwrite_existing=overwrite_existing,
                overwrite_newer=overwrite_newer,
                dry_run=dry_run,
            )
            if result == "imported":
                counts.imported += 1
                imported_directories.add(proposal.destination.parent)
            elif result == "previewed":
                counts.previewed += 1
            else:
                counts.skipped += 1
        except (OSError, shutil.Error) as error:
            logger.warning(
                "[import failed] %s -> %s: %s", source, proposal.destination, error
            )
            counts.failed += 1
            succeeded = False
        display_progress(counts)

    if not dry_run:
        copied_covers = copy_associated_covers(imported_directories, src_paths)
        if copied_covers:
            logger.info("Imported %d album cover image(s)", copied_covers)

    logger.info(
        "Import complete: found=%d imported=%d failed=%d skipped=%d previewed=%d",
        counts.found,
        counts.imported,
        counts.failed,
        counts.skipped,
        counts.previewed,
    )
    return succeeded


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-s",
        "--src-paths",
        type=Path,
        nargs="+",
        required=True,
        help="External source directories to scan recursively.",
    )
    parser.add_argument(
        "-d", "--dst-path", type=Path, help="Override destination media directory."
    )
    parser.add_argument(
        "-e",
        "--exclude-keywords",
        nargs="*",
        default=[],
        help="Exclude source paths containing these keywords.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show proposed imports without copying files.",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Confirm each media file before copying.",
    )
    overwrite = parser.add_mutually_exclusive_group()
    overwrite.add_argument(
        "--overwrite-existing",
        action="store_true",
        help="Overwrite older existing destination files.",
    )
    overwrite.add_argument(
        "--overwrite-newer",
        action="store_true",
        help="Overwrite existing destination files regardless of timestamps.",
    )
    parser.add_argument(
        "-c", "--count", type=int, help="Process at most this many media files."
    )
    parser.add_argument(
        "--sleep", type=int, default=0, help="Seconds between media files (default: 0)."
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress proposed-file output outside interactive mode.",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default="INFO",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if args.count is not None and args.count < 0:
        raise ValueError("--count must be non-negative")
    if args.sleep < 0:
        raise ValueError("--sleep must be non-negative")
    try:
        destination = args.dst_path or default_destination()
        if destination.exists() and not destination.is_dir():
            raise ValueError(f"Destination is not a directory: {destination}")
        return (
            0
            if import_media(
                args.src_paths,
                destination,
                dry_run=args.dry_run,
                interactive=args.interactive,
                overwrite_existing=args.overwrite_existing,
                overwrite_newer=args.overwrite_newer,
                count=args.count,
                sleep_between_files=args.sleep,
                exclude_keywords=args.exclude_keywords,
            )
            else 1
        )
    except KeyboardInterrupt:
        logger.info("Interrupted by user; exiting")
        return 130
    except (OSError, ValueError, mutagen.MutagenError) as error:
        logger.error("Import aborted: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
