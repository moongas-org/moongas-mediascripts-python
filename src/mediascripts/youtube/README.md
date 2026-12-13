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
