# Spotify track identifiers

The `spotify` command adds Spotify track identifiers to track YAML files. It
first attempts to map MusicBrainz recording IDs through ListenBrainz Labs, then
falls back to Spotify searches by ISRC or, when no ISRC is available, by track
metadata. Existing non-Spotify streaming data and unrelated track metadata are
preserved.

## Setup and usage

Set `SPOTIFY_API_CLIENT_ID` and `SPOTIFY_API_CLIENT_SECRET` to Spotify Developer
application credentials. Both are required for online runs, even if a
ListenBrainz lookup succeeds without contacting Spotify.

```bash
spotify                              # collection under $MOONGAS_COLLECTION_ROOTDIR/data
spotify --file "/path/to/01 - Track.yml"
spotify --dir /path/to/album --count 10 --dry-run
spotify --dry-run --offline           # print candidate URLs without requests
spotify --force --overwrite           # re-query and rewrite unchanged matches
python -m mediascripts.spotify.spotify --help
```

`--file` and `-d`/`--dir` are mutually exclusive. Directory scans are recursive,
follow library symlinks, and exclude collection metadata files. Files are
processed in random order. `-c`/`--count` limits eligible track files, not
individual requests; the default is unlimited.

## Lookup order

1. Valid, distinct IDs in `trackIdData.musicBrainzData.recordings[].id` are
   queried in order using ListenBrainz Labs `spotify-id-from-mbid`. The first
   recording with a mapping wins. Each distinct Spotify ID in that mapping
   becomes a separate streaming entry, even when the recording has no ISRC.
   ListenBrainz entries use `apiData: null`; their `isrc` is the recording's
   first nonempty ISRC, or null when none is available.
2. If no recording produces a usable mapping, the command searches Spotify by
   ISRC. Candidates come from MusicBrainz recordings, existing streaming data,
   and legacy ISRCs in AcoustID recordings under `mediaFileData`. ISRCs are
   trimmed, uppercased, stripped of hyphens, deduplicated, and searched in
   reverse alphabetical order. The first ISRC with a match wins; if Spotify
   returns multiple tracks, the first is used. Its complete Spotify search
   response is stored in `apiData`, along with the original source ISRC.
3. If there is no ListenBrainz match and no ISRC is available, the command
   searches Spotify using `trackData.title` and `trackData.artist`. Both must be
   nonempty strings. Searches proceed from strict to broad, stopping at the
   first tier with results:

   - Quoted `track:`, `artist:`, and `album:` filters, when a nonempty
     `trackData.album` is available.
   - Quoted `track:` and `artist:` filters without an album.
   - Unquoted title and primary-artist keywords.

   Each query requests up to 10 tracks. The first result is stored with its
   complete Spotify response in `apiData` and `isrc: null`. Results are not
   otherwise ranked or verified against the source tags. Metadata searches can
   return an incorrect match, particularly at broader tiers, so review the
   result, for example with `--dry-run`.

For metadata searches, title, artist, and album text is Unicode-normalized and
whitespace is collapsed. Explicit trailing remaster labels such as
`[2011 Remaster]` or `- Remastered 2020` are removed from title and album
queries; other version text is retained. The artist query omits trailing `feat.`,
`featuring`, and `ft.` credits to search for the primary artist. Source tags are
not changed. This broader search can select a different release or master.

For example, a ListenBrainz mapping can add:

```yaml
trackIdData:
  streamingData:
    - streamingService: spotify
      trackUrl: https://open.spotify.com/track/068MfdXLaZoUOI8j1riVlj
      trackId: 068MfdXLaZoUOI8j1riVlj
      apiData: null
      isrc: null
```

ListenBrainz failures and empty or invalid mappings fall back to Spotify when
ISRCs or sufficient metadata are available. Metadata search is not used when
ISRCs are present, even if those ISRC searches return no match. ListenBrainz
results and failures are cached per recording ID for the run. Spotify results,
including empty results, are cached per ISRC or metadata query; failed queries
are not retried again after exhausting their attempts. Metadata tiers advance
only after an empty result; an exhausted request error stops the tiered lookup.

## Existing data and writes

Files with a complete Spotify entry are skipped unless `--force` is supplied.
Forced ListenBrainz lookups update matching Spotify IDs and add new IDs without
removing other streaming entries. Spotify ISRC and metadata searches use the
first Spotify entry when updating existing data. A no-match result does not erase
existing data. `--overwrite` rewrites an unchanged successful match, but does not
bypass the populated-entry skip; combine it with `--force` when needed.

Changed files are saved atomically, with the original saved as `<file>.bak`.
The command prints a shell-quoted `meld` command for reviewing the change. It
refuses to write if the source changed during lookup or if the proposed YAML
contains Spotify credentials or tokens. Invalid YAML is reported rather than
restored from a backup.

`-n`/`--dry-run` still performs online lookups but leaves source files and
backups untouched. Changed proposals are retained under
`/tmp/spotify-proposal-*`, and a `meld` command is printed; remove proposals
when finished. `--offline` requires `--dry-run` and prints ListenBrainz and
Spotify candidate URLs, including all applicable metadata tiers, without
credentials, network requests, sleeping, or writes. These are previews: online
processing only performs the fallback search when the earlier lookup does not
produce a match.

## Requests and failures

Online requests have a 30-second timeout and are spaced at least `--sleep`
seconds apart (default and minimum: 1.01). Spotify HTTP 429 `Retry-After`
delays are honored; HTTP 503 adds temporary delay, and HTTP 401 triggers token
refresh. Spotify network errors, invalid responses, and retryable HTTP errors
receive up to five attempts per Spotify query; other 4xx responses are not retried.
Exhausted Spotify lookups and invalid files are logged and result in a nonzero
exit status while other files continue processing.

Spotify search responses are logged with bearer tokens redacted. Credentials
and authentication response bodies are not logged.