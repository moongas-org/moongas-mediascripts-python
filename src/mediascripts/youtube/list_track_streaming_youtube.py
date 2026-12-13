"""List locally stored YouTube streaming entries from track YAML files."""

import argparse
import json
import logging
import os
from datetime import date
from pathlib import Path
from typing import Protocol, cast

from mediascripts.acoustid.acoustid import YAML_ERRORS, track_files
from mediascripts.acoustid.recording_yaml import is_mapping
from mediascripts.track.track_yaml.track_yaml_common import track_yaml
from mediascripts.youtube.track_yaml import youtube_entries

logger = logging.getLogger(__name__)


class _Yaml(Protocol):
    def load(self, stream: str) -> object: ...


def json_default(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Cannot convert {type(value).__name__} to JSON")


def run(
    specific_file: Path | None = None,
    specific_dir: Path | None = None,
    count: int | None = None,
    output: str = "text",
) -> bool:
    if count is not None and count < 0:
        raise ValueError("count must be non-negative")
    if output not in {"text", "json"}:
        raise ValueError("output must be text or json")
    configured_root = os.environ.get("MOONGAS_COLLECTION_ROOTDIR")
    root = (
        Path(configured_root)
        if configured_root
        else (
            specific_dir
            if specific_dir is not None
            else (specific_file.parent if specific_file is not None else Path.cwd())
        )
    )
    root = root.absolute()
    yaml = cast(_Yaml, track_yaml(typ="safe"))
    results: list[tuple[str, dict[str, object]]] = []
    processed = 0
    succeeded = True
    paths = iter(track_files(specific_file, specific_dir))
    while count is None or processed < count:
        try:
            path = next(paths)
        except StopIteration:
            break
        try:
            document = yaml.load(path.read_text(encoding="utf-8"))
            if not is_mapping(document) or not is_mapping(document.get("trackData")):
                if specific_file is not None:
                    raise ValueError(
                        "Expected a track YAML document with a trackData mapping"
                    )
                continue
            identifiers = document.get("trackIdData")
            if not is_mapping(identifiers):
                continue
            for entry in youtube_entries(identifiers):
                if count is not None and processed >= count:
                    break
                if output == "text":
                    url = entry.get("trackUrl")
                    if not isinstance(url, str) or not url.strip():
                        continue
                    print(url, flush=True)
                else:
                    relative_path = os.path.relpath(path.absolute(), root)
                    results.append((Path(relative_path).as_posix(), entry))
                processed += 1
        except YAML_ERRORS as error:
            logger.error(
                "[%s] Could not read YouTube streaming entries: %s", path, error
            )
            succeeded = False
    if output == "json":
        print(json.dumps(results, ensure_ascii=False, default=json_default))
    return succeeded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--file", type=Path, help="Process one track YAML file.")
    scope.add_argument(
        "-d", "--dir", type=Path, help="Recursively scan this directory."
    )
    parser.add_argument(
        "-c",
        "-n",
        "--count",
        type=int,
        help="Maximum YouTube URLs or entries (non-negative; default: unlimited).",
    )
    parser.add_argument(
        "--output",
        type=str.lower,
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    args = parser.parse_args()
    if args.count is not None and args.count < 0:
        parser.error("--count must be non-negative")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        return 0 if run(args.file, args.dir, args.count, args.output) else 1
    except YAML_ERRORS as error:
        logger.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
