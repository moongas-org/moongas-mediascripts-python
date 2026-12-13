# YouTube track identifiers

The `youtube` command searches YouTube Data V3 for matching track videos and stores unique YouTube video URLs in track YAML streaming data.

Set `YOUTUBE_DATA_API_KEY` to a YouTube Data V3 API key.

```bash
youtube
youtube --file "/path/to/01 - Track.yml"
youtube --dir /path/to/album --limit 5 --dry-run
youtube --dir /path/to/album --interactive
youtube --dry-run --offline
```

Each new entry uses `streamingService: youtube`, `trackUrl: https://www.youtube.com/watch?v=<videoId>`, `trackId: <videoId>`, and the raw YouTube API result in `apiData`. YouTube entries do not set `isrc`.

`--interactive` shows the proposed YAML diff and a Meld command after lookup.
Press Enter to save or S to skip. Dry runs never prompt or modify the source.

## List stored YouTube entries

`list-track-streaming-youtube` reads local track YAML files without any network
requests, API keys, LLM calls, or file modifications. By default it scans
`$MOONGAS_COLLECTION_ROOTDIR/data` and prints only YouTube URLs, one per line.
YouTube Music entries are excluded.

```bash
list-track-streaming-youtube
list-track-streaming-youtube -n 10
list-track-streaming-youtube --output JSON
list-track-streaming-youtube --file "/path/to/01 - Track.yml"
list-track-streaming-youtube -d /path/to/album --output json
```

`-n` / `-c` / `--count` limits individual URLs in text mode or individual entries in
JSON mode, not tracks. JSON output is a flat list of pairs:
`[["data/Music/Artist/Album/01 - Track.yml", {"streamingService": "youtube", ...}], ...]`.
Each object includes the entire stored streaming entry, including nested API
data. Paths are relative to the collection root; without the environment
variable, they are relative to `--dir` or the parent directory of `--file`.
YAML timestamps are represented as ISO-formatted JSON strings.
