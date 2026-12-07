"""Find MusicBrainz recordings for track YAML files."""

import argparse
import logging
import shlex
import tempfile
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from typing import Protocol, cast
from urllib.error import HTTPError
from urllib.parse import urlencode

from mediascripts.acoustid.acoustid import YAML_ERRORS, track_files
from mediascripts.acoustid.recording_yaml import (
    is_list,
    is_mapping,
    load_track,
    normalize_isrcs,
    track_recordings,
)
from mediascripts.common.musicbrainz import (
    API_URL,
    MAX_ATTEMPTS,
    MAX_RETRY_DELAY,
    MusicBrainz,
    lucene_phrase,
    validate_retry_options,
)
from mediascripts.musicbrainz.musicbrainz_recordings_from_acoustid_results import (
    MIN_SLEEP,
    acoustid_recordings,
    is_recording_id,
    migrate_embedded_recordings,
    sleep_seconds,
    validate_response,
)
from mediascripts.track.track_yaml.track_yaml_common import (
    TextWriter,
    save_yaml_atomically,
    track_yaml,
)

logger = logging.getLogger(__name__)


class _Yaml(Protocol):
    def dump(self, data: dict[str, object], stream: StringIO) -> None: ...


def normalized_name(value: str) -> str:
    return " ".join(value.split()).casefold()


def search_query(document: dict[str, object]) -> tuple[str, str, str]:
    track = document.get("trackData")
    if not is_mapping(track):
        raise ValueError("trackData must be a mapping")
    title = track.get("title")
    artist = track.get("artist")
    if (
        not isinstance(title, str)
        or not title.strip()
        or not isinstance(artist, str)
        or not artist.strip()
    ):
        raise ValueError("trackData requires a title and artist for MusicBrainz search")
    query = f"recording:{lucene_phrase(title.strip())} AND artist:{lucene_phrase(artist.strip())}"
    return query, title, artist


def search_candidates(catalogue: MusicBrainz, query: str) -> Iterator[object]:
    offset = 0
    while True:
        params = {"query": query, "limit": "100"}
        if offset:
            params["offset"] = str(offset)
        response = catalogue.get("recording", **params)
        candidates = response.get("recordings")
        if not is_list(candidates):
            raise ValueError("MusicBrainz search recordings must be a list")
        total = response.get("count")
        if total is not None and (type(total) is not int or total < 0):
            raise ValueError("MusicBrainz search count must be a non-negative integer")
        if not candidates and total is not None and offset < total:
            raise ValueError("MusicBrainz search results are incomplete")
        yield from candidates
        offset += len(candidates)
        if total is None or offset >= total:
            return


def search_recordings(
    document: dict[str, object], catalogue: MusicBrainz
) -> list[dict[str, object]]:
    query, title, artist = search_query(document)
    matches: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in search_candidates(catalogue, query):
        if not is_mapping(candidate):
            raise ValueError("MusicBrainz search recordings must be mappings")
        recording_id = candidate.get("id")
        candidate_title = candidate.get("title")
        credits = candidate.get("artist-credit")
        if (
            not is_recording_id(recording_id)
            or not isinstance(candidate_title, str)
            or not is_list(credits)
        ):
            continue
        credited = ""
        for credit in credits:
            if not is_mapping(credit):
                continue
            credited_artist = credit.get("artist")
            name = credit.get("name")
            if not isinstance(name, str) and is_mapping(credited_artist):
                name = credited_artist.get("name")
            if isinstance(name, str):
                credited += name
                joinphrase = credit.get("joinphrase")
                if isinstance(joinphrase, str):
                    credited += joinphrase
        if normalized_name(candidate_title) != normalized_name(
            title
        ) or normalized_name(credited) != normalized_name(artist):
            continue
        assert isinstance(recording_id, str)
        if recording_id.lower() in seen:
            continue
        if "isrcs" in candidate:
            isrcs = candidate["isrcs"]
        else:
            result = catalogue.get(f"recording/{recording_id}", inc="isrcs")
            isrcs = validate_response(result, recording_id)["isrcs"]
        if not is_list(isrcs):
            raise ValueError("MusicBrainz search ISRCs must be a list")
        converted: list[str] = []
        for isrc in isrcs:
            value = isrc.get("id") if is_mapping(isrc) else isrc
            if not isinstance(value, str) or not value:
                raise ValueError("MusicBrainz search ISRCs must have non-empty IDs")
            converted.append(value)
        details = validate_response({**candidate, "isrcs": converted}, recording_id)
        matches.append({"id": recording_id, **details})
        seen.add(recording_id.lower())
    return matches


def run(
    specific_file: Path | None = None,
    specific_dir: Path | None = None,
    count: int | None = None,
    dry_run: bool = False,
    force: bool = False,
    sleep: float = MIN_SLEEP,
    offline: bool = False,
    overwrite: bool = False,
    reverse: bool = False,
    max_attempts: int = MAX_ATTEMPTS,
    retry_delay: float = 2.0,
    max_retry_delay: float = MAX_RETRY_DELAY,
    sort: str = "name",
    *,
    catalogue: MusicBrainz | None = None,
) -> bool:
    if count is not None and count < 0:
        raise ValueError("count must be non-negative")
    if sort not in {"name", "mtime"}:
        raise ValueError("sort must be 'name' or 'mtime'")
    if offline and not dry_run:
        raise ValueError("offline mode requires dry run")
    client = catalogue or MusicBrainz(
        sleep=sleep,
        max_attempts=max_attempts,
        retry_delay=retry_delay,
        max_retry_delay=max_retry_delay,
    )
    paths = track_files(specific_file, specific_dir)
    if sort == "mtime" and count != 0:
        paths = iter(sorted(paths, key=lambda path: path.stat().st_mtime, reverse=True))
    if reverse and count != 0:
        paths = iter(reversed(list(paths)))
    cached: dict[str, dict[str, object] | None] = {}
    failed: set[str] = set()
    succeeded = True
    processed = 0
    while count is None or processed < count:
        path = next(paths, None)
        if path is None:
            break
        try:
            original, document, recovered = load_track(path, dry_run=dry_run or offline)
            if not is_mapping(document) or not is_mapping(document.get("trackData")):
                if specific_file is not None:
                    raise ValueError(
                        "Expected a track YAML document with a trackData mapping"
                    )
                logger.debug("[%s] Not a track YAML document; skipping", path)
                continue
            identifiers = document.get("trackIdData")
            if is_mapping(identifiers) and is_mapping(
                existing_music := identifiers.get("musicBrainzData")
            ):
                existing_recordings = existing_music.get("recordings")
                if is_list(existing_recordings) and existing_recordings and not force:
                    logger.info(
                        "[%s] MusicBrainz recordings already exist; skipping (use --force to re-query)",
                        path,
                    )
                    continue
            track, music, entries, by_id = track_recordings(document)
            ids = list(dict.fromkeys(acoustid_recordings(document, path)))
            processed += 1
            if offline:
                if ids:
                    for recording_id in ids:
                        print(
                            f"{API_URL}/recording/{recording_id}?{urlencode({'inc': 'isrcs', 'fmt': 'json'})}",
                            flush=True,
                        )
                else:
                    query, _, _ = search_query(document)
                    print(
                        f"{API_URL}/recording?{urlencode({'query': query, 'limit': '100', 'fmt': 'json'})}",
                        flush=True,
                    )
                continue
            changed = migrate_embedded_recordings(
                document, track, music, entries, by_id
            )
            matches: list[dict[str, object]] = []
            lookup_failed = False
            for recording_id in ids:
                cache_key = recording_id.lower()
                if cache_key in failed:
                    lookup_failed = True
                    continue
                if cache_key not in cached:
                    try:
                        result = client.get(f"recording/{recording_id}", inc="isrcs")
                    except HTTPError as error:
                        if error.code == 404:
                            cached[cache_key] = None
                            continue
                        logger.warning(
                            "[%s] MusicBrainz lookup for %s failed: %s",
                            path,
                            recording_id,
                            error,
                        )
                        failed.add(cache_key)
                        lookup_failed = True
                        succeeded = False
                        continue
                    except (OSError, ValueError) as error:
                        logger.warning(
                            "[%s] MusicBrainz lookup for %s failed: %s",
                            path,
                            recording_id,
                            error,
                        )
                        failed.add(cache_key)
                        lookup_failed = True
                        succeeded = False
                        continue
                    try:
                        cached[cache_key] = validate_response(result, recording_id)
                    except ValueError as error:
                        logger.warning(
                            "[%s] Invalid MusicBrainz result for %s: %s",
                            path,
                            recording_id,
                            error,
                        )
                        failed.add(cache_key)
                        lookup_failed = True
                        succeeded = False
                        continue
                details = cached[cache_key]
                if details is not None:
                    matches.append({"id": recording_id, **details})
            searched = not matches and not lookup_failed
            if searched:
                matches = search_recordings(document, client)
            if lookup_failed and not matches:
                continue
            for match in matches:
                recording_id = cast(str, match["id"])
                existing = by_id.get(recording_id.lower())
                if existing is None:
                    entries.append(match)
                    by_id[recording_id.lower()] = match
                    changed = True
                else:
                    for key, value in match.items():
                        if key == "id":
                            continue
                        if (
                            searched
                            and key == "isrcs"
                            and is_list(value)
                            and is_list(existing.get(key))
                        ):
                            current = cast(list[object], existing[key])
                            known = {
                                item.strip().replace("-", "").upper()
                                for item in current
                                if isinstance(item, str)
                            }
                            for item in value:
                                if (
                                    isinstance(item, str)
                                    and item.strip().replace("-", "").upper()
                                    not in known
                                ):
                                    current.append(item)
                                    known.add(item.strip().replace("-", "").upper())
                                    changed = True
                            continue
                        if (
                            searched
                            and value in (None, [])
                            and existing.get(key) not in (None, "", [])
                        ):
                            continue
                        if existing.get(key) != value:
                            existing[key] = value
                            changed = True
            if not matches and not changed and not recovered:
                logger.info("[%s] No matching MusicBrainz recordings", path)
                continue
            if entries:
                music["recordings"] = entries
                track["musicBrainzData"] = music
                document["trackIdData"] = track
            if not changed and not recovered and not (overwrite and matches):
                continue
            normalize_isrcs(document)
            if path.read_text(encoding="utf-8") != original:
                raise ValueError(
                    "Track YAML changed during lookup; refusing to overwrite"
                )
            output = StringIO()
            cast(_Yaml, track_yaml(preserve_quotes=True)).dump(document, output)
            proposed = output.getvalue()
            if dry_run:
                proposal_dir = Path(
                    tempfile.mkdtemp(prefix="musicbrainz-proposal-", dir="/tmp")
                )
                proposal = proposal_dir / path.name
                try:
                    proposal.write_text(proposed, encoding="utf-8")
                except OSError:
                    proposal.unlink(missing_ok=True)
                    proposal_dir.rmdir()
                    raise
                logger.info("[%s] Dry-run proposal retained at %s", path, proposal)
                print(
                    shlex.join(["meld", str(path.resolve()), str(proposal)]), flush=True
                )
            else:

                def write(stream: TextWriter) -> None:
                    stream.write(proposed)

                resolved = path.resolve()
                backup = resolved.with_name(resolved.name + ".bak")
                save_yaml_atomically(resolved, write, backup)
                logger.info(
                    "[%s] Saved MusicBrainz recordings; original backed up to %s",
                    path,
                    backup,
                )
                print(shlex.join(["meld", str(backup), str(resolved)]), flush=True)
        except YAML_ERRORS as error:
            logger.error("[%s] MusicBrainz lookup failed: %s", path, error)
            succeeded = False
    logger.info("Processed %d eligible track(s)", processed)
    return succeeded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--file", type=Path, help="Process one track YAML file.")
    scope.add_argument("-d", "--dir", type=Path, help="Recursively scan a directory.")
    parser.add_argument("-c", "--count", type=int, help="Maximum eligible track files.")
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="Write proposals without changing track files.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Also process tracks with existing MusicBrainz recordings.",
    )
    parser.add_argument(
        "--reverse",
        action="store_true",
        help="Process files in reverse traversal order.",
    )
    parser.add_argument(
        "--sort",
        choices=("name", "mtime"),
        default="name",
        help="Sort by filename (default) or modification time, newest first.",
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="Rewrite unchanged successful results."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="With --dry-run, print lookup URLs without requests.",
    )
    parser.add_argument(
        "--sleep",
        type=sleep_seconds,
        default=MIN_SLEEP,
        help=f"Minimum seconds between requests (default: {MIN_SLEEP:g}).",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=MAX_ATTEMPTS,
        help="Maximum attempts per request.",
    )
    parser.add_argument(
        "--retry-delay",
        type=float,
        default=2.0,
        help="Initial retry backoff in seconds.",
    )
    parser.add_argument(
        "--max-retry-delay",
        type=float,
        default=MAX_RETRY_DELAY,
        help="Maximum exponential retry backoff in seconds.",
    )
    args = parser.parse_args()
    if args.count is not None and args.count < 0:
        parser.error("--count must be non-negative")
    if args.offline and not args.dry_run:
        parser.error("--offline requires --dry-run")
    try:
        validate_retry_options(
            args.max_attempts, args.retry_delay, args.max_retry_delay
        )
    except ValueError as error:
        parser.error(str(error))
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        return (
            0
            if run(
                specific_file=args.file,
                specific_dir=args.dir,
                count=args.count,
                dry_run=args.dry_run,
                force=args.force,
                sleep=args.sleep,
                offline=args.offline,
                overwrite=args.overwrite,
                reverse=args.reverse,
                max_attempts=args.max_attempts,
                retry_delay=args.retry_delay,
                max_retry_delay=args.max_retry_delay,
                sort=args.sort,
            )
            else 1
        )
    except YAML_ERRORS as error:
        logger.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
