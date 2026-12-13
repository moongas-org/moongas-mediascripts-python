"""Add YouTube video streaming data to track YAML files."""

import argparse
import logging
import math
import os
import random
import shlex
import tempfile
import unicodedata
from copy import deepcopy
from io import StringIO
from pathlib import Path
from typing import Protocol, cast

from mediascripts.acoustid.acoustid import YAML_ERRORS, track_files
from mediascripts.acoustid.recording_yaml import is_mapping
from mediascripts.track.track_yaml.track_yaml_common import (
    TextWriter,
    save_yaml_atomically,
    show_yaml_file_diff,
    track_yaml,
)
from mediascripts.youtube.client import search_url, search_videos, video_url
from mediascripts.youtube.track_yaml import count_youtube_entries, store_youtube_video

logger = logging.getLogger(__name__)
MIN_SLEEP = 0.0


class _Yaml(Protocol):
    def load(self, stream: str) -> object: ...

    def dump(self, data: object, stream: TextWriter) -> None: ...


def metadata_search_queries(track_data: object) -> list[str]:
    if not is_mapping(track_data):
        return []
    title = track_data.get("title")
    artist = track_data.get("artist")
    if not isinstance(title, str) or not isinstance(artist, str):
        return []
    title = " ".join(unicodedata.normalize("NFKC", title).split())
    artist = " ".join(unicodedata.normalize("NFKC", artist).split())
    if not title or not artist:
        return []

    queries = [f"{title} - {artist}", f'"{title}" "{artist}"', f"{title} {artist}"]
    album = track_data.get("album")
    if isinstance(album, str):
        album = " ".join(unicodedata.normalize("NFKC", album).split())
        if album:
            queries.insert(0, f"{title} - {artist} {album}")
    return list(dict.fromkeys(query for query in queries if query))


def run(
    specific_file: Path | None = None,
    specific_dir: Path | None = None,
    count: int | None = None,
    limit: int = 3,
    dry_run: bool = False,
    force: bool = False,
    sleep: float = MIN_SLEEP,
    offline: bool = False,
    interactive: bool = False,
) -> bool:
    if not math.isfinite(sleep) or sleep < MIN_SLEEP:
        raise ValueError(f"sleep must be a finite number of seconds >= {MIN_SLEEP:g}")
    if count is not None and count < 0:
        raise ValueError("count must be non-negative")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if offline and not dry_run:
        raise ValueError("offline mode requires dry run")

    api_key = os.environ.get("YOUTUBE_DATA_API_KEY", "").strip()
    if not offline and not api_key:
        raise ValueError("YOUTUBE_DATA_API_KEY must be set")

    succeeded = True
    processed = 0
    track_paths = list(track_files(specific_file, specific_dir))
    random.shuffle(track_paths)

    for path in track_paths:
        if count is not None and processed >= count:
            break
        try:
            original = path.read_text(encoding="utf-8")
            yaml = cast(_Yaml, track_yaml())
            document = yaml.load(original)
            if not is_mapping(document) or not is_mapping(document.get("trackData")):
                if specific_file is not None:
                    raise ValueError(
                        "Expected a track YAML document with a trackData mapping"
                    )
                logger.debug("[%s] Not a track YAML mapping; skipping", path)
                continue

            identifiers = document.get("trackIdData")
            if is_mapping(identifiers):
                document["trackIdData"] = deepcopy(identifiers)
            entry = document.get("trackIdData")
            if not is_mapping(entry):
                entry = {}
                document["trackIdData"] = entry

            existing_count = count_youtube_entries(entry)
            if not force and existing_count >= limit:
                logger.info(
                    "[%s] Already has %d YouTube entries (limit %d); skipping",
                    path,
                    existing_count,
                    limit,
                )
                continue

            processed += 1
            track_data = document["trackData"]
            queries = metadata_search_queries(track_data)
            if not queries:
                logger.warning("[%s] Missing title or artist; skipping", path)
                continue

            changed = False
            for query_index, query in enumerate(queries, 1):
                needed = limit - count_youtube_entries(entry)
                if needed <= 0:
                    break

                if offline:
                    url = search_url(query, max(needed, 10), "API_KEY_REDACTED")
                    logger.info(
                        "[%s] Offline: YouTube request not sent: GET %s", path, url
                    )
                    print(url, flush=True)
                    continue

                logger.info(
                    "[%s] Searching YouTube (tier %d/%d, need %d): %s",
                    path,
                    query_index,
                    len(queries),
                    needed,
                    query,
                )
                try:
                    videos = search_videos(query, api_key, max(needed, 10))
                except (OSError, ValueError) as error:
                    logger.error("[%s] %s", path, error)
                    succeeded = False
                    continue

                if sleep:
                    import time

                    time.sleep(sleep)

                for video in videos:
                    if count_youtube_entries(entry) >= limit:
                        break
                    changed = (
                        store_youtube_video(
                            document,
                            entry,
                            video["id"],
                            video_url(video["id"]),
                            video["api_data"],
                        )
                        or changed
                    )

            if offline:
                continue
            if not changed:
                logger.info("[%s] YouTube fields unchanged; no YAML write", path)
                continue
            if path.read_text(encoding="utf-8") != original:
                raise ValueError(
                    "Track YAML changed during lookup; refusing to overwrite"
                )

            stream = StringIO()
            yaml.dump(document, stream)
            proposed = stream.getvalue()

            if dry_run or interactive:
                proposal_dir = Path(
                    tempfile.mkdtemp(prefix="youtube-proposal-", dir="/tmp")
                )
                proposal_path = proposal_dir / path.name
                try:
                    with proposal_path.open("x", encoding="utf-8") as output:
                        output.write(proposed)
                except OSError:
                    proposal_path.unlink(missing_ok=True)
                    proposal_dir.rmdir()
                    raise
                logger.info("[%s] Proposal retained at %s", path, proposal_path)
                command = shlex.join(["meld", str(path.resolve()), str(proposal_path)])
                if interactive:
                    show_yaml_file_diff(path, original, proposed)
                    print(command, flush=True)
                else:
                    logger.info("[%s] Diff command: %s", path, command)
            if dry_run:
                continue
            if interactive:
                while True:
                    response = (
                        input("Press ENTER to confirm, press 'S' to skip: ")
                        .strip()
                        .lower()
                    )
                    if response in {"", "s"}:
                        break
                    print("Please press ENTER or enter S.")
                if response == "s":
                    logger.info("[%s] YouTube update skipped by user", path)
                    continue
                if path.read_text(encoding="utf-8") != original:
                    raise ValueError(
                        "Track YAML changed during confirmation; refusing to overwrite"
                    )

            def write(output: TextWriter) -> None:
                output.write(proposed)

            backup_path = path.with_name(path.name + ".bak")
            save_yaml_atomically(path, write, backup_path)
            logger.info(
                "[%s] Saved YouTube fields; original backed up to %s",
                path,
                backup_path,
            )
        except YAML_ERRORS as error:
            logger.error("[%s] YouTube lookup failed: %s", path, error)
            succeeded = False
        except KeyboardInterrupt:
            logger.warning(
                "[%s] Interrupted; pending updates are not saved automatically", path
            )
            raise
    logger.info("Processed %d track(s)", processed)
    return succeeded


def sleep_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid number: {value!r}") from None
    if not math.isfinite(seconds) or seconds < MIN_SLEEP:
        raise argparse.ArgumentTypeError(
            f"must be a finite number of seconds >= {MIN_SLEEP:g}"
        )
    return seconds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--file", type=Path, help="Process one track YAML file.")
    scope.add_argument(
        "-d", "--dir", type=Path, help="Recursively scan this directory."
    )
    parser.add_argument(
        "-c",
        "--count",
        type=int,
        help="Maximum eligible tracks (non-negative; default: unlimited).",
    )
    parser.add_argument(
        "-l",
        "--limit",
        type=int,
        default=3,
        help="Unique YouTube videos per track (default: 3).",
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Write /tmp proposals without modifying sources.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-query tracks that already meet the limit.",
    )
    parser.add_argument(
        "--sleep",
        type=sleep_seconds,
        default=MIN_SLEEP,
        help=f"Minimum request interval (default: {MIN_SLEEP:g}s).",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="With --dry-run, print search URLs without API requests.",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Review and confirm proposed YAML changes before saving.",
    )
    args = parser.parse_args()
    if args.count is not None and args.count < 0:
        parser.error("--count must be non-negative")
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.offline and not args.dry_run:
        parser.error("--offline requires --dry-run")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        return (
            0
            if run(
                args.file,
                args.dir,
                args.count,
                args.limit,
                args.dry_run,
                args.force,
                args.sleep,
                args.offline,
                args.interactive,
            )
            else 1
        )
    except YAML_ERRORS as error:
        logger.error("%s", error)
        return 1
    except EOFError:
        logger.error("Interactive input ended before confirmation")
        return 1
    except KeyboardInterrupt:
        logger.info("Interrupted by user; exiting")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
