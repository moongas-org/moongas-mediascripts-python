<img src="https://raw.githubusercontent.com/moongas-org/moongas-mediatunes-web-vue/refs/heads/main/client/public/moongas.svg" width="128" height="128">
# moongas-mediascripts-python  

> 🚧 **Status: Work in Progress (WIP)**  
> This project is currently under active development. Features, APIs, and documentation are subject to change.

---

## Overview

**Python scripts for working with Moongas media collections.**

### A component of the `moongas` ecosystem of media library tools

- [moongas-collection-demo](https://github.com/moongas-org/moongas-collection-demo) [![CI](https://github.com/moongas-org/moongas-collection-demo/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-collection-demo/actions/workflows/ci.yml) - Example Moongas media collection (metadata only)
- [moongas-mediatunes-web-vue](https://github.com/moongas-org/moongas-mediatunes-web-vue) [![CI](https://github.com/moongas-org/moongas-mediatunes-web-vue/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediatunes-web-vue/actions/workflows/ci.yml) - A Deno-tooled TypeScript/Vue SPA for Moongas hybrid media collections, pairing with the separate moongas-mediatunes-svc-python-blacksheep backend to seamlessly blend offline and streaming playback
- [moongas-mediatunes-svc-python-blacksheep](https://github.com/moongas-org/moongas-mediatunes-svc-python-blacksheep) [![CI](https://github.com/moongas-org/moongas-mediatunes-svc-python-blacksheep/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediatunes-svc-python-blacksheep/actions/workflows/ci.yml) - Python+BlackSheep implementation of API service for Moongas hybrid media collections—backend for Moongas mediatunes web application (moongas-mediatunes-web-vue)
- [moongas-mediatunes-svc-java-javalin](https://github.com/moongas-org/moongas-mediatunes-svc-java-javalin) [![CI](https://github.com/moongas-org/moongas-mediatunes-svc-python-blacksheep/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediatunes-svc-java-javalin/actions/workflows/ci.yml) - Java+Javalin implementation of API service for Moongas hybrid media collections—backend for Moongas mediatunes web application (moongas-mediatunes-web-vue)
- [moongas-mediascan-go](https://github.com/moongas-org/moongas-mediascan-go) [![CI](https://github.com/moongas-org/moongas-mediascan-go/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediascan-go/actions/workflows/ci.yml) - Golang module to scan media collections and Moongas Yaml metadata, outputs Moongas database
- [moongas-mediascan-python](https://github.com/moongas-org/moongas-mediascan-python) [![CI](https://github.com/moongas-org/moongas-mediascan-python/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediascan-python/actions/workflows/ci.yml) - Python library with data classes for loading Moongas mediascan databases and Yaml metadata files
- [moongas-mediascripts-python](https://github.com/moongas-org/moongas-mediascripts-python) [![CI](https://github.com/moongas-org/moongas-mediascripts-python/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediascripts-python/actions/workflows/ci.yml) - Python scripts for working with Moongas media collections.
- [moongas-mediatest-python-pytest](https://github.com/moongas-org/moongas-mediatest-python-pytest) [![CI](https://github.com/moongas-org/moongas-mediatest-python-pytest/actions/workflows/ci.yml/badge.svg)](https://github.com/moongas-org/moongas-mediatest-python-pytest/actions/workflows/ci.yml) - Python tool for enforcing media collection rules (implemented with `pytest`)

## Live Demos
- [Live Demo (hosted on moongas.org)](https://moongas.org/mediaserver)
- [Live Demo (hosted on moongas.org)](https://moongas.org/mediaserver)

```mermaid
graph TD;
    A[Start] --- B(Choose Frontend and Backend);
    B --- C{Choose Backend};
    C ---|Python| D[mediatunes-svc-python-blacksheep];
    C ---|Java| E[mediatunes-svc-java-javalin];
    B --- F{Choose Frontend};
    F ---|Deno+Vue| G[mediatunes-web-vue];
    F ---|TBD| H[tbd];
    D ---|has dependency| I[mediascan-python];
    I ---|loads| J[mediascan.db];
    J ---|generates| K[mediascan-go];
    E ---|loads| J[mediascan.db];
    J ---|validates| L[mediatest-python-pytest];
    J ---|reads readonly| M[mediascripts-python];
```

# Quick Start

```bash
uv tool install "mediascripts[stats] @ git+https://github.com/moongas-org/moongas-mediascripts-python.git"
```

### (Developer) Clone GitHub repo and install (editable)

```bash
git clone git@github.com:moongas-org/moongas-mediascripts-python.git
cd moongas-mediascripts-python
uv sync --extra dev --extra llm --extra stats
```

### Optional dependency groups

- `[dev]` - development dependencies (includes `pytest` and `ruff`)
- `[stats]` - statistics script dependencies (includes `matplotlib` and `numpy`)
- `[essentia]` - Essentia audio feature extraction (`uv sync --extra essentia`)
- `[lyrics]` - local lyrics transcription using faster-whisper with int8 quantization (`uv sync --extra lyrics`)
- `[lyrics-align]` - optional forced alignment of supplied `.txt` lyrics for Python <3.14 (`uv sync --extra lyrics-align`)

# Usage

### Convert cover images

Use `convert-covers -q` or `convert-covers --quiet` to suppress routine
per-file and archive progress messages. Successful and failed conversion
totals, warnings, and errors remain visible. Skipped files are not counted as
failures, and a dry run reports zero failures because it does not convert files.

### Populate one artist directory

Without `--dir` or `--file`, collection runs also discover missing `artist.yml`
files from valid mediascan album directories. Missing files are seeded using the
local clues described below, then passed through normal LLM auto-population.
Existing artist files are not overwritten by seeding. Existing files in artist
directories matching the case-sensitive glob `A*` are used as reference examples
and excluded from collection processing. Override the glob with
`--reference-artist-dir-pattern PATTERN` (quote it to avoid shell expansion).
All other artist directories are eligible, including names beginning with digits
or punctuation. Matching reference directories with missing files are still seeded
and processed; their new files are excluded from examples for that run.
Collection-wide `--llm=false` runs create no files. Explicit `--dir`/`--file`
targets remain eligible regardless of the reference pattern.

```bash
artist-yaml-auto-populate --dir "/music/Artist"
artist-yaml-auto-populate --dir "/music/Artist" --artist "Artist" --artist "Alias" \
  --city "London" --country-code GB --region-code GB-LND --language-code en
artist-yaml-auto-populate --dir "/music/Artist" --llm=false
```

`--dir` and `--file` are mutually exclusive. If `artist.yml` is missing,
`--dir` creates a minimal `artistData` document. Artist names come from explicit
`--artist` values first, then track YAML in immediate album subdirectories,
then media tags in those same directories. Album artist is preferred over
track artist; conflicting names use the most frequent value, with sorted
file order breaking ties and a warning describing the decision. As a last
resort, the artist directory name is used (`_` becomes `.`).

`--artist` and `--language-code` are repeatable. These and `--city`,
`--country-code`, and `--region-code` seed new files only and require `--dir`.
Unknown location/language values stay empty rather than being guessed from
track metadata. Unreadable local clues are warned about and skipped.
Existing artist YAML files are never overwritten by the seeding step.

After creation, the selected file enters the existing LLM enrichment flow,
even when outside the configured collection. Newly created files bypass the
already-valid skip once; existing files retain normal validation/`--force`
behavior. `--llm=false` creates a missing file using local clues only, without
calling the model. Default collection-wide behavior is unchanged.

### Tag a media file

```bash
auto-tag-media-file --file "/music/Artist/Album [2024]/05 - BIG 5.mp3" -n
auto-tag-media-file --file "/music/Artist/Album [2024]/05 - BIG 5.mp3"
auto-tag-media-file --file track.flac --artist "Artist" --album-artist "Artist" \
  --album "Album" --title "Title" --genre "Hip-Hop" --year 2024 --cover cover.jpg
python -m mediascripts.mediafile.auto_tag_media_file --help
```

Explicit arguments override same-basename `.yml` / `.yaml` `trackData` values
(`track_data` is also accepted). Missing or empty YAML values fall back to the
artist directory, album directory, bracketed album year, and filename without
its leading track number. The artist directory supplies both artist and album
artist unless overridden. Existing differing text tags are updated; unrelated
tags and artwork are preserved. `--genre` matches mediascan
`Genre` enum values case-insensitively, ignoring hyphens, and writes the enum's
canonical spelling (for example, `--genre jazz` writes `Jazz`, and
`--genre synthpop` writes `Synth-pop`); invalid CLI values log
an error and exit before reading or modifying the media file, even in dry-run.
An invalid YAML genre causes the genre field to be cleared with a warning,
unless overridden by a valid CLI genre. Without a CLI/YAML genre,
existing file genres are checked; if any value is invalid the whole genre
field is cleared. Dry-run warns and proposes clearing without saving.
When no valid genre is supplied by the CLI, target track YAML, or existing
target tags, the script infers the most common valid genre from other tracks
in the same album and immediate sibling album directories under the artist.
Each neighboring track counts once, preferring its valid YAML genre over
media tags; duplicate formats do not multiply votes. The target track is
excluded. Only exact enum values count; ties use alphabetical order.
The counts and selected genre are logged, unreadable clues are warned about,
and neighboring files are never modified. If no valid clues exist, no genre
is added. Dry-run shows the proposed inferred genre without saving.
Other invalid metadata is reported, not silently ignored.

When the filename begins with a number from 1 through 99, that number sets the
track-number tag: both `05 - BIG 5.mp3` and `5 BIG 5.mp3` yield track 5.
Use `--track 7` to set the track number explicitly, overriding the filename,
and `--disc 1` to set the disc number. Both accept `number` or `number/total`,
with positions from 1 through 99 and optional totals from 1 through 65535.
Explicit options replace the whole field: `--track 1 --disc ""` sets track
1 without a total and removes the disc field, while `--track "1/10" --disc "1/2"`
sets both positions and totals. An empty string clears either field; omitting
`--disc` preserves existing disc metadata.
Filename-inferred track numbers preserve existing totals. Missing
or out-of-range prefixes leave existing track numbers unchanged; out-of-range
prefixes are logged as warnings. Track-number changes also respect dry-run.

Use `--comment "Notes"`, `--composer "Composer"`, and `--copyright "Copyright"`
to set these optional tags. Omitted options preserve existing values; an
explicit empty string (for example, `--comment ""`) removes the field.
Setting or clearing an ID3 comment replaces/removes all comment frames,
including comments with different descriptions or languages. Other formats
use their native equivalent tags. These options also respect dry-run.

Path reconstruction is best-effort: `_` becomes `.` to reverse the main
replacement in the album-file renamer. Its other transformations are lossy:
an underscore could originally have been a dollar sign or asterisk, and
`and` could have been `&`. These cannot be reliably recovered; use YAML or
explicit arguments for exact spelling. YAML and argument values are not
unescaped.

Missing artwork is filled from a sibling `cover.jpg` or `cover.webp`,
preferring JPEG over WebP and the largest file within that preference
(including case variants). `--cover` selects a specific JPEG, PNG, or WebP
instead, but never replaces existing artwork. WebP is converted in memory to
JPEG for MP4/M4A embedding; the source image is not changed.

MP3 and WAV use ID3; FLAC, Ogg/Opus, MP4/M4A, and WMA use their native metadata.
Recognized extensions that Mutagen cannot write (such as raw AAC, MKV, and
WebM) report an error rather than inserting incompatible ID3 data. All changes
are logged after a successful save. `-n` / `--dry-run` validates and logs the
same proposed changes without writing either the media file or YAML.
Every successful run prints the final artist, album artist, album, title,
genre, year, track number, disc number, comment, composer, copyright, and
cover-art presence, including unset fields. Values are read back from the file;
dry-run shows proposed in-memory values clearly labeled as unsaved.
With `-v` / `--verbose`, successful runs additionally print all tags from the media
file, including unchanged tags, plus FLAC picture summaries. Verbose dry-run
instead prints the proposed in-memory tags, clearly labeled as unsaved.
Binary artwork is summarized rather
than dumped as raw bytes where supported by Mutagen's tag formatter.

### Populate text lyrics from LRCLIB with local transcription fallback

`lyrics-text-auto-populate` first looks up each missing `.txt` lyrics file via
LRCLIB, then falls back to local faster-whisper transcription if no lyrics are
available. faster-whisper uses int8 quantization. Existing lyrics files are
never overwritten.

```bash
uv sync --extra lyrics
lyrics-text-auto-populate                                  # LRCLIB, then local fallback
lyrics-text-auto-populate --lookup=false                   # local transcription only
lyrics-text-auto-populate --transcribe=false               # LRCLIB only
lyrics-text-auto-populate --file "/path/to/01 - Track.mp3"
lyrics-text-auto-populate --dir "/path/to/album" --sleep 1
lyrics-text-auto-populate --retry-not-found --model medium --language en --cpu
```

`--lookup=false` disables LRCLIB; `--transcribe=false` disables the local
fallback. Using both false lists missing lyrics files without doing lookups or
loading a model. Cached LRCLIB misses skip repeat requests but still proceed to
local transcription. Transcription failures are counted as errors while the
batch continues. Model weights may download on first use.

For LRCLIB lookups, both `lyrics-text-auto-populate` and
`lyrics-text-auto-populate-from-lrclib` accept `--sleep` for the initial delay
between requests (default 0.5 seconds) and `--backoff` for the amount added
to that delay after each HTTP 4xx/5xx response for the rest of the run
(default 0.5 seconds). With nonzero backoff, 429/5xx responses may also use
`Retry-After` for the next request. Set `--backoff 0` to disable both increases
and `Retry-After` delays, leaving only the `--sleep` delay between requests.

The local-transcription-only command is also available:

```bash
uv sync --extra lyrics
lyrics-text-auto-populate-from-media                         # collection album tracks
lyrics-text-auto-populate-from-media --file "/path/to/01 - Track.mp3"
lyrics-text-auto-populate-from-media --file "/path/to/01 - Track.yml"
lyrics-text-auto-populate-from-media --dir "/path/to/album"   # non-recursive
lyrics-text-auto-populate-from-media --transcribe=false      # sorted listing only
lyrics-text-auto-populate-from-media --cpu --model medium --language en
lyrics-text-auto-populate-from-media --verbose               # include exception tracebacks
python -m mediascripts.lyrics.lyrics_text.lyrics_text_auto_populate_from_media --help
```

The model loads once per batch (`small` by default) with int8 quantization;
weights may download on first use. Both text-transcription commands log model
loading and the `model.bin` size when available. For remote models this involves
a best-effort Hugging Face metadata request; failures do not prevent loading, and
`HF_HUB_OFFLINE=1` skips the request. Local checkpoints use their local file size.
`--device` selects a faster-whisper device,
with `--cpu` taking precedence. For both text-lyrics commands, transcription uses
the first `languageCodes` entry in the artist's `artist.yml` (one directory above
the album), overriding `--language`. If the file is absent or the list is empty,
`--language` is used instead, defaulting to `en`. Invalid artist metadata is
reported as a transcription error. Transcribed segments are saved as plain text,
one nonempty segment per line, without timestamps.
Speech recognition can mishear singing or hallucinate lyrics on instrumental
audio; review generated text before using it for LRC alignment.

Only media tracks without a sibling `.txt` are processed, in random order.
Existing lyrics, including files created during transcription, are never
overwritten; LRC files and media files are left untouched. With no target,
album directories under `$MOONGAS_COLLECTION_ROOTDIR/data` are scanned,
including library symlinks. `--file` and `--dir` are mutually exclusive.
Track YAML input resolves to sibling media using the preference order below;
without media it reports an error. Empty transcription and processing failures
are logged and return a nonzero exit status while other tracks continue.
`--lookup=false` aliases `--transcribe=false`; listing and no-work runs do not
load faster-whisper. No lookup cache or network pacing options are needed for
this standalone transcription command.

### Generate synchronized LRC lyrics locally

Run `uv sync --extra lyrics`. By default, LRC files are generated from
faster-whisper transcription segments, using int8 quantization and timestamps
from the recognized audio. Model weights may download on first use; subsequent
runs can use the cached weights offline. No system FFmpeg, lyrics lookup
service, or OpenAI API key is needed for this default mode.

```bash
lyrics-lrc-auto-populate                          # eligible collection album tracks
lyrics-lrc-auto-populate --file "/path/to/01 - Track.mp3"
lyrics-lrc-auto-populate --file "/path/to/01 - Track.yml"
lyrics-lrc-auto-populate --dir "/path/to/album"    # this directory only
lyrics-lrc-auto-populate --align=false            # list eligible tracks, without loading a model
lyrics-lrc-auto-populate --cpu                    # force CPU mode instead of CUDA
lyrics-lrc-auto-populate --dir "/path/to/album" --model medium --language en --device cpu
uv sync --extra lyrics-align
lyrics-lrc-auto-populate --use-lyrics-txt          # force-align existing .txt lyrics instead
python -m mediascripts.lyrics.lyrics_lrc.lyrics_lrc_auto_populate --help
```

By default, media tracks without an existing `.lrc` are transcribed and their
recognized segments are timestamped. Existing `.lrc` files are never
overwritten. The optional `--use-lyrics-txt` mode instead requires a sibling
UTF-8 `.txt` file and force-aligns its lines with WhisperX; install the
`lyrics-align` extra and system FFmpeg for this mode. WhisperX currently
supports Python versions below 3.14. Existing text lyrics remain untouched.
The default target is
album directories under `$MOONGAS_COLLECTION_ROOTDIR/data` (including library
symlinks), with the same fallback root as `lyrics-text-auto-populate`.
`--file` and `--dir` are mutually exclusive.

Both `lyrics-text-auto-populate --file` and `lyrics-lrc-auto-populate --file`
accept a media file or a track YAML file (`.yml` / `.yaml`). The final extension
is stripped to identify sibling lyrics files; YAML contents are not parsed.
For YAML input, a same-basename media file is selected in this preference order:
`.mp3`, `.m4a`, `.flac`, `.ogg`, `.opus`, `.wav`, `.wma`, `.aac`, then video
formats `.mp4`, `.webm`, `.mkv`. Extension matching is case-insensitive.
An explicitly selected media file is used unchanged, preserving embedded-tag and duration
lookup for text lyrics and supplying the actual audio for LRC alignment.
Without sibling media, the text script can still look up lyrics using the
filename and artist/album directories; the LRC script reports an error because
alignment requires local audio.

Both scripts share media resolution, lyrics paths, logging configuration, and
atomic non-overwriting lyrics writes in `mediascripts.lyrics.lyrics_common`.

Eligible tracks are processed once per run in random order, using the same
shared file-shuffling helper as track YAML auto-population. Listing mode
(`--align=false`) keeps sorted order, and `--file` still selects only one track.

In default mode, the faster-whisper model is loaded once per batch (`small` by
default); `--model` also accepts a local checkpoint path. `--language` defaults
to `en`; `--device` defaults to automatic device selection, and `--cpu` forces
CPU mode. The script writes one timestamped LRC line per recognized segment.
With `--use-lyrics-txt`, WhisperX aligns the existing text and preserves its
line breaks with one `[mm:ss.xx]` timestamp per line; the alignment model uses
the selected language and device. Empty text, failed transcription or
alignment, and write failures are logged, do not leave a partial LRC, and
produce a nonzero exit status; other tracks continue processing.

`--lookup=false` is an alias for `--align=false`, for compatibility with the
text-lyrics script's listing mode. Network pacing (`--sleep`) and lookup-cache
options (`--retry-not-found`) do not apply to local alignment.

### AcoustID fingerprint lookup

Set `ACOUSTID_API_KEY` to your AcoustID client API key, then run:

```bash
acoustid                         # all track YAML files under $MOONGAS_COLLECTION_ROOTDIR/data
acoustid --dir /path/to/album     # recursively scan one directory
acoustid --file "/path/to/01 - Track.yml"
acoustid --count 10 --dry-run     # query up to 10 eligible tracks without writing
acoustid --force --dir /path/to/album  # re-query tracks that already have acoustidData
acoustid --force --overwrite --dir /path/to/album  # also rewrite unchanged lookup results
acoustid --dry-run --offline       # print request URLs without contacting AcoustID
python -m mediascripts.acoustid.acoustid --help
```

`--file` and `--dir` are mutually exclusive. Both `.yml` and `.yaml` files are
supported; collection metadata files such as `artist.yml`, `album.yml`, and
`files.yml` are excluded. A track must have a `trackData` mapping and a
`mediaFileData` entry containing `fpcalcData.fingerprint` and a positive numeric
`fpcalcData.duration` in seconds. Missing fingerprints or invalid durations are
warned about and skipped; this script does not run `fpcalc`.

`-c` / `--count` limits eligible tracks, not individual requests; zero processes
none. By default, fingerprint entries that already have non-empty `acoustidData`
are skipped without a request (logged at INFO), and tracks with nothing left to
look up don't count toward `--count`. Pass `--force` to query them again; a
response is replaced only when it changes.
All returned matches, scores, recording data, and additional response fields are
retained; no best-match selection is implied.

The script calls AcoustID over HTTPS with
`meta=recordingids&meta=releases&meta=releasegroups&meta=isrcs`, pacing requests
below the service's three-per-second limit within a single process. `--sleep`
sets the minimum seconds between requests; it defaults to `1/3 + 0.01`
(about 0.343) and rejects smaller values. Avoid running
multiple instances against the same API key. Each request's method, full URL,
headers, and timeout are logged, together with the HTTP status and full response
JSON pretty-printed with two-space indentation (including HTTP error bodies).
Invalid JSON is logged verbatim with a warning. The API key is redacted
throughout. `-n` / `--dry-run` still performs and logs lookups. For each proposed
change it writes a track YAML file in a unique `/tmp/acoustid-proposal-*`
directory and prints a shell-quoted `meld` command comparing the existing file
with the proposal. Source files and backups remain unchanged. Proposals remain
available for review; remove their temporary directories when finished.
Add `--offline` (only valid with `--dry-run`) to skip the API entirely: each
request URL the script would have sent is printed to stdout, with the API key
replaced by `[REDACTED]`, and no sleeping, proposals, or file changes occur.
`--count` and the existing-`acoustidData` skip still apply.

The successful response is saved as `acoustidData` alongside `fpcalcData` in the
matching `mediaFileData` entry, with recording IDs as strings. Returned recording
details are merged into `trackIdData.musicBrainzData.recordings`, preserving
existing populated fields and combining distinct ISRCs without duplicate
recordings. ISRC lists are written independently, without YAML anchors or
aliases. Existing metadata, fingerprints, other entries, and YAML comments are
preserved. `track-yaml-auto-populate` accepts and preserves this data.
Changed
files are saved atomically with an original-content `.bak` backup, and a
shell-quoted `meld` command compares the backup against the modified file.
Successful no-match responses (`results: []`) are saved too; identical responses
leave files unchanged unless `--overwrite` is specified. `--overwrite` rewrites
YAML after a successful lookup even when the response is unchanged, using the
usual backup and `meld` workflow (or a proposal in dry-run mode). It does not
force lookups for populated tracks; combine it with `--force` for that.
Rewriting lets the YAML writer remove unnecessary double quotes, while keeping
quotes required to preserve string types. Skipped tracks and offline runs are
not rewritten by this option. Errors are logged and produce a nonzero exit
status without saving the failed track.

### Spotify track identifiers

The Spotify package separates API requests, rate limiting, and caching into
`client.py`, track identifier validation and YAML updates into `track_yaml.py`,
and command-line orchestration into `spotify.py`. See the
[Spotify README](src/mediascripts/spotify/README.md) for the full lookup and
write behavior.

Set `SPOTIFY_API_CLIENT_ID` and `SPOTIFY_API_CLIENT_SECRET` to your Spotify
Developer application credentials, then run:

```bash
spotify                              # tracks under $MOONGAS_COLLECTION_ROOTDIR/data
spotify --file "/path/to/01 - Track.yml"
spotify --dir /path/to/album --count 10 --dry-run
spotify --dry-run --offline           # preview search URLs; no credentials needed
spotify --force --overwrite           # re-query populated entries and rewrite unchanged matches
python -m mediascripts.spotify.spotify --help
```

Spotify accepts the same mutually exclusive `--file` / `-d, --dir`,
`-c, --count`, `-n, --dry-run`, `--offline`, `--force`, `--overwrite`, and
`--sleep` options as AcoustID and MusicBrainz. Directory scans follow library
symlinks and exclude collection metadata files. Discovered track files are
collected and processed in random order rather than traversal order. The count
limits eligible track files, not individual ISRC requests.

Before searching Spotify by ISRC, valid recording IDs in
`trackIdData.musicBrainzData.recordings` are looked up using ListenBrainz Labs
`spotify-id-from-mbid`. Every distinct mapped Spotify ID is stored as a separate
streaming entry for the first recording with a mapping, without a Spotify API
request, including when no ISRC is available. Its `apiData` is null, and the
recording's first nonempty ISRC is used when available. Empty, invalid, or failed
mappings fall back to Spotify searches. Mapping results and failures are cached
per recording ID for the run.

When no ListenBrainz mapping and no ISRC are available, Spotify is searched
using nonempty string values from `trackData.title` and `trackData.artist`.
Spotify searches proceed in tiers: quoted title, primary artist, and album when
available; quoted title and primary artist; then unquoted title and primary
artist. Each requests up to 10 tracks, and the first result from the first
nonempty tier is stored with its Spotify response in `apiData` and a null
`isrc`. Results are not otherwise verified against the source tags. Metadata
search is not attempted when ISRCs are available, even if their searches return
no match. Searches may return incorrect matches; use `--dry-run` to review them.
Search text is Unicode-normalized, whitespace is collapsed, explicit trailing
remaster labels are removed from title and album queries, and trailing featured
artist credits are omitted from the artist query. Source tags are unchanged.
This can select a different release or master.

ISRCs are collected from `trackIdData.streamingData[]` and
`trackIdData.musicBrainzData.recordings[].isrcs`, deduplicated, and
searched in reverse alphabetical order (`US...` before `AUS...`). Search values
are trimmed, uppercased, and stripped of hyphens without changing source ISRCs.
An empty `tracks.items` response advances to the next ISRC after the normal
request-spacing delay, until a match is found or all candidates are exhausted.
The first ISRC returning a match wins; if Spotify returns multiple tracks, the
first result is used. A `streamingData` entry with `streamingService: spotify`,
`trackId`, `trackUrl`, the complete search response in `apiData`, and the source
`isrc` is added to the scalar `trackIdData` mapping. Legacy ISRCs embedded in
AcoustID recordings are also accepted, and the mapping is created if needed.
Spotify response payloads, track metadata, and source ISRC values are not
modified. Malformed YAML is reported, not restored from backups, so unrelated
fields cannot be changed through automatic recovery.

Entries with a complete Spotify streaming record are skipped unless `--force`
is used. Incomplete records are filled when existing values agree with the
result; conflicting values are logged and left unchanged unless forced.
Forced ListenBrainz lookups update matching Spotify IDs and add new IDs without
removing other existing streaming entries.
No-match results never erase existing fields. Successful searches, including
empty results, are cached per ISRC or metadata query for the run, and failed
queries are not retried again after exhausting their attempts.

Requests have a 30-second timeout and are spaced at least `--sleep` seconds
apart (default and minimum: 1.01). This is a conservative interval, not a
guarantee against Spotify's application-dependent rate limits. HTTP 429
`Retry-After` delays are honored. HTTP 503 adds 0.5 seconds of temporary extra
sleep; successful searches reduce it by 0.1 seconds. Expired-token HTTP 401
responses trigger reauthentication. Spotify network errors, invalid responses,
and retryable HTTP errors get up to five attempts per ISRC or metadata query;
other 4xx responses are not retried. Exhausted Spotify lookups and invalid files
are logged and produce a nonzero exit status while other files continue processing.

Requests, statuses, and pretty-printed search responses are logged with bearer
tokens redacted; authentication bodies and credentials are never logged.
Changed files are saved atomically with an original-content `.bak` backup and
a shell-quoted `meld` command. Dry runs still query Spotify but retain proposals
under `/tmp/spotify-proposal-*`, print `meld` commands, and leave sources and
backups untouched; remove proposals when finished. Offline dry runs print
candidate ListenBrainz, Spotify ISRC, and, when applicable, Spotify metadata
search tier URLs without authentication, requests, sleeping, or writes.
`--overwrite` rewrites unchanged successful matches only; it does not bypass
the populated-entry skip, so combine it with `--force` when needed.

### MusicBrainz recording details

Run `musicbrainz` to populate `trackIdData.musicBrainzData.recordings` for the
active collection. It looks up available AcoustID recording IDs first and falls
back to a MusicBrainz recording search by title and artist when no ID lookup
succeeds. The search keeps exact title and credited-artist matches, includes
ISRCs, and stores each recording ID at most once. Empty or missing AcoustID
recording lists cannot supply IDs and therefore use the metadata search.
Existing non-empty recording lists are skipped unless `--force` is supplied;
forced results update matching IDs and retain other existing entries.

Use `--file` or `--dir` to select inputs, `--count` to limit eligible tracks,
`--reverse` to reverse traversal, and `--dry-run` to retain proposals without
changing track files. `--offline --dry-run` prints the first-tier URLs without
requests. `--sleep`, `--max-attempts`, `--retry-delay`, and `--max-retry-delay`
control request pacing and retry backoff. Changed tracks are written atomically
with `.bak` backups; `--overwrite` also rewrites unchanged successful results.

Run `musicbrainz-recordings-from-acoustid-results` after `acoustid` to look
up recording IDs and save MusicBrainz details in
`trackIdData.musicBrainzData.recordings`. AcoustID result recordings contain
only ID strings. Legacy embedded recording objects are migrated to the track
section, preserving existing track data and avoiding new duplicate IDs. The
optional `MusicBrainzRecording` fields include
`title`, `length` (milliseconds), `video`, `disambiguation`, `firstReleaseDate`
(from MusicBrainz `first-release-date`), and `isrcs`:

```bash
musicbrainz-recordings-from-acoustid-results                         # all track YAML files under $MOONGAS_COLLECTION_ROOTDIR/data
musicbrainz-recordings-from-acoustid-results --file "/path/to/01 - Track.yml" --dry-run
musicbrainz-recordings-from-acoustid-results --dry-run --offline     # print request URLs without contacting MusicBrainz
musicbrainz-recordings-from-acoustid-results --force --overwrite     # rewrite even when recording details are unchanged
musicbrainz-recordings-from-acoustid-results --reverse --count 10    # start with the last eligible tracks in normal traversal order
```

It accepts the same `--file`, `--dir`, `-c/--count`, `-n/--dry-run`,
`--offline`, `--force`, `--overwrite`, and `--sleep` options as `acoustid`.
Additionally, `--reverse` processes files in the exact reverse of the normal
collection or `--dir` traversal order, with `--count` applied in that reversed
order. It collects the discovered paths before processing; the default traversal
is unchanged. Recording order within each file is unchanged, and `--file` still
processes just that file. No API key is needed.
Each recording ID under `mediaFileData[].acoustidData.results[].recordings[]`
is requested when its track-level recording is missing or its `isrcs` is missing or empty, from
`https://musicbrainz.org/ws/2/recording/<id>?inc=isrcs&fmt=json`. Recordings
with no ISRCs in MusicBrainz therefore keep an empty list and are checked again
on later runs. `--force` also re-queries recordings that already have ISRCs.
Requests are spaced at least 1.01 seconds apart (MusicBrainz allows one per
second), and IDs repeated within a run are requested only once. Each HTTP 503
adds 0.5 seconds of temporary extra sleep between requests; each later 2xx
response removes 0.1 seconds, down to zero. Requests, pretty-printed responses,
sleeps, and extra-sleep changes are logged.

Each recording ID gets at most five attempts per run, with the usual sleep
between them. HTTP errors other than 404, network errors, and invalid responses
each count as a failed attempt. After five failures that recording is left
unchanged and the script moves on to the next recording ID. Other recordings in
the same track are still saved, the ID isn't requested again later in the run,
and the exit status is nonzero. HTTP 404 is not retried and leaves that
recording unchanged. Invalid recording IDs are skipped with a warning.

Every field except `id` is replaced from the response; fields MusicBrainz omits
or returns as `null` are stored as `null` (`isrcs` as `[]`). Other keys are left
alone, and `id` is never changed, even when MusicBrainz returns a merged
recording. Saving, `.bak` backups, dry-run proposals
(`/tmp/musicbrainz-proposal-*`), and `meld` commands work as for `acoustid`. A
normal run replaces any existing `.bak`, including one written by `acoustid`.
`--overwrite` also rewrites unchanged recording details after a successful
lookup, including a result cached earlier in the run. Combine it with `--force`
to include recordings that already have ISRCs. Normal YAML quoting rules apply;
unnecessary double quotes are removed on rewrite. Skipped, offline, failed,
and not-found lookups do not trigger an overwrite, although legacy recording
objects can still require migration.

Logs identify the track, each recording's progress and attempt number, and
whether its fields changed in memory. The track is saved only after all its
recording entries finish; `--overwrite` does not save after each response.
Completion logs explain whether YAML was written, a dry-run proposal was
created, or no write was needed, and include the `meld` command in the logs as
well as stdout. Interrupting a track discards its pending in-memory updates;
previously completed tracks remain saved.

Both lookup scripts expand existing shared ISRC lists even when a recording's
lookup would otherwise be skipped. Ordinary unquoted string lists are valid
and do not need repair. Missing optional
fields remain missing; an explicitly malformed ISRC value is logged and reset
to `[]`, allowing `musicbrainz-recordings-from-acoustid-results` to look it up again. This repair does not consume
`--count` when no lookup is needed.

If a track YAML cannot be parsed and its `.bak` is a loadable track document,
the scripts restore that backup before processing it. A missing or invalid
backup causes an explicit error instead of overwriting the track. Dry runs
use the backup in memory and leave source files and backups untouched; offline
mode never writes repairs. Repaired output follows the usual backup/proposal
and `meld` workflow.

YAML `&id001` defines an anchor and `*id001` references it; these are valid YAML,
not ISRC strings. Sharing one cached list between recording entries previously
caused ruamel to emit these references. Each entry now gets an independent list,
and existing references are expanded without losing their identifiers.

The current source targets `mediascan` 1.2.5 or newer: metadata types and YAML
helpers under `mediascan.types`, and database
loading under `mediascan.utils.db.mediascan_db_loader`. When developing against
that sibling checkout, install its current source into the project environment
(`uv pip install --python .venv/bin/python --editable ../moongas-mediascan-python`); an older installed wheel may
still use the previous module layout.

The `mediascripts` package installs a console script named `mediascripts` so it can be executed either with `python -m mediascripts` or simply with `mediascripts`.

```bash
$ mediascripts --h
usage: mediascripts [-h] [--list] [--create-script-symlinks] [--remove-script-symlinks]

Utility for media* console script entry points.

options:
  -h, --help            show this help message and exit
  --list                list all media* console script entry points, grouped by scripts subdirectory
  --create-script-symlinks
                        create hyphenated symlinks in the current directory to every console entry script and supported shell script
  --remove-script-symlinks
                        remove symlinks to files in the current directory except data and .venv
```

Shell symlinks are created from the packaged script list, not obsolete files
left in an installation or build directory. Existing obsolete links in the
collection directory are not automatically removed.

Run `mediascripts --remove-script-symlinks` from the collection directory to
remove its immediate symlinks to regular files, including hidden symlinks,
except those named `data` or `.venv`. Symlinks to directories, dangling links
and links to special files are preserved. It does not recurse or remove regular
files, directories, or symlink targets. This action cannot be combined with
`--list` or `--create-script-symlinks`.

The `--list` option may be used to list all console scripts and shell scripts installed by any `media*` packages.
```bash
$ mediascripts --list
artist:
  artist-countries-to-mapgraph-json
  artist-yaml-auto-populate
  artist-yaml-reformat
  artist-yaml-test
  list-missing-region-names
convert:
  convert-covers
  convert-videos
  make-covers-video
copy:
  copy-medialib
dev:
  generate-dataclasses
lyrics:
  lyrics-lrc-auto-populate
  lyrics-text-auto-populate
  lyrics-text-auto-populate-from-media
mediascan_db:
  list-albums
  list-artists
  list-mediafiles
  list-tracks
  list-trackstreaming
move:
  move-from-various-artists
rename:
  rename-album-files
stats:
  genre-clusters
track:
  compare-track-yaml-with-media-file
  merge-track-yaml-with-media-file
  scan-media-files-to-track-yaml
  track-yaml-auto-populate
  track-yaml-reformat
```

Python console scripts exit with status 130 when interrupted with Ctrl+C, without
a traceback. Completed changes may remain; review the command's output before
rerunning it.

Use `rename-album-files -q` (or `--quiet`) to show only successful renames and
errors. With `--dry-run --quiet`, planned renames are not printed.

`rename-album-files` also renames track YAML sidecars and updates filename/path
references in the album's `.yml` and `.yaml` files, including all media formats
for a track. References to files skipped because of a filename collision stay
unchanged. YAML comments and quoting are preserved; dry runs do not modify files.
Straight and curly double quotation marks in filenames become single quotes,
which avoids invalid double-quote characters on NTFS.

## Remove Empty Collection Directories

`remove-empty-directories` (shell source: `remove_empty_directories.sh`) removes
empty directories recursively under `$MOONGAS_COLLECTION_ROOTDIR/data`, deepest
first, including parents that become empty. It prints each removed directory.
The data root, all files (including hidden files), and symlinks are preserved.
Library directory symlinks are followed, so empty directories inside their
targets are also removed. Missing configuration or a nonexistent data directory
is an error; it never falls back to cleaning the current working directory.

Run `mediascripts --create-script-symlinks` in the collection directory after
installing the updated package to create the `remove-empty-directories` helper.

## Move Tracks Out of Various Artists

`move-from-various-artists` attempts to move **all identifiable tracks by default**
from a `Various Artists` directory into its own artist/album directory.
Whitespace and case variants such as `Various  Artists` are recognized.
By default it recursively scans `$MOONGAS_COLLECTION_ROOTDIR/data`; use `-d` /
`--dir` to supply a collection data directory instead. Nested libraries such as
`data/Music/Various Artists` are supported; destination artists are siblings of
the source `Various Artists` directory, not placed at the top of `data`.

```bash
move-from-various-artists -n
move-from-various-artists --dir /collection/data
move-from-various-artists --interactive
move-from-various-artists --count 10 --sleep 2
move-from-various-artists -n --sleep 10 --max-attempts 8 --retry-delay 30 --max-retry-delay 300
```

Changes are made by default; `-n` / `--dry-run` performs the same online lookup
and previews moves and YAML changes without writing anything. `-c` / `--count`
optionally limits successful moves (or dry-run previews); the default is unlimited.
Use `--interactive` to confirm each move after reviewing its preview; press Enter
to move or `S` to skip. Dry runs do not prompt, even with `--interactive`.
Skipped tracks do not consume the limit, and 0 processes nothing. Use `--count 1`
to stop after one successful move. Each discovered track is attempted once;
unidentifiable or colliding tracks are left in place rather than retried
indefinitely. `--sleep` sets the minimum
seconds between MusicBrainz API requests, including retries (default and minimum:
1.01). Local
identification uses track YAML, embedded artist tags, then an `Artist - Title`
filename (optionally track-number-prefixed). Title/year prefer track YAML over
embedded tags; the source album YAML or directory supplies a missing year.
The compilation album name is **never used as the destination album**.

The script sends an artist/title search to MusicBrainz with
`primarytype:album AND status:official` and, when a source year is known,
`firstreleasedate:[* TO YYYY-12-31]`. It checks exact normalized artist/title
credits and filters the search response's embedded releases locally.
There are **no per-recording release browse requests**. Only distinct eligible
album groups missing original metadata are looked up (cached within the track)
to verify the original album title, artist and first-release year. If that
metadata is already embedded, the search alone is sufficient.
A recording's first-release date might be
a single's date, and an embedded release might be a later reissue, so neither
is used as a substitute for the album group's original year.
The search deliberately does not use `-secondarytype:*`: the indexed fields
describe *any* release containing the recording, so this could exclude an original
studio recording merely because it also appears on a compilation. Compilation,
live and other secondary types are rejected on the embedded releases instead.
It selects the earliest studio album release group, excluding compilations,
live albums, remixes, singles and other secondary release types. Original
release-group names and earliest years replace the compilation album and year in
track YAML. The oldest eligible album year is selected across all matching
recordings, not just within each recording. The source year is only an upper
bound: albums newer than that year are excluded; it never favors a later reissue
over an earlier original album. Recognizable trailing edition labels such as
`(Deluxe Edition)`, `[2011 Remastered]`, and `- 25th Anniversary Edition` are
removed from destination directory names and album/track YAML titles.
Meaningful title text such as `(Part II)` is retained. Edition groups with the
same normalized original title and year are treated as the same album.
Different oldest album titles in the same year remain ambiguous. Multiple unresolved album
groups, unlabelled alternative recordings and incomplete catalog results are
handled conservatively; uncertain tracks remain in place. Explicitly
disambiguated live/remix/demo recordings are skipped rather than assumed to be
the studio version. Unknown/conflicting artists, malformed YAML, ambiguous
directories and destination collisions are also reported and skipped.
Requests are rate-limited with bounded retries; network failures stop the run
without moving the track. No API key or LLM service is required.

Logs include timestamps, settings, per-track progress, recording search counts,
recording IDs being examined locally, embedded release counts and rejection-reason totals
(such as compilation/live releases or mismatched artist credits). One local
track may match multiple MusicBrainz recordings, all filtered from the search
response without individual recording requests; distinct album groups require
original-metadata lookups instead.
`--count` limits tracks, not API requests. Rate-limit waits are shown at INFO.
For example, `--sleep 10` enforces at least 10 seconds between request starts.
`--max-attempts` controls total attempts per request, including the first
(default: 6; 1 disables retries). `--retry-delay` is the initial exponential
backoff (default: 10 seconds), doubled after each transient failure up to
`--max-retry-delay` (default: 120 seconds). The default backoffs are therefore
10, 20, 40, 80 and 120 seconds. These retry defaults apply to this move script;
other shared-client users retain their existing attempt/backoff defaults.
A valid `Retry-After` is an additional minimum, never a reason to shorten the
exponential backoff; server-requested waits above the backoff cap are honored.
Request-start pacing is also enforced, without adding a full `--sleep` again
when the backoff already satisfies it. Backoff resets after a successful request.
Persistent 503s, including on the first request, do not by themselves prove
client rate limiting: the service or an upstream proxy may be unavailable.
Longer waits may help temporary outages, but are not a guaranteed fix.
Repeated HTTP 503 responses exhaust the bounded retries
and stop the run, with the current track path and completed-track count logged.
Use `-v` / `--verbose` for individual candidate rejection details and raw
MusicBrainz responses. Dry runs still query MusicBrainz but never change files.

Existing artist/album directories are reused using the same case-insensitive,
punctuation-normalizing rules as `track-yaml-auto-create`. New albums use
`Album [YYYY]` names. All same-basename media, lyrics and other sidecars move
together; YAML-only tracks are supported. Filenames are retained. The script
preserves track metadata/comments, updates artist/albumartist/album/year and
collection-relative media paths, and creates or updates destination album
metadata with the original name and year. Equivalent edition-labelled album
names are corrected; unrelated album names are never overwritten. When correcting
a different release year, edition-specific month/day values are removed;
otherwise existing release dates and other album fields are preserved.
After a successful move, the source album directory is removed if no track YAML
or media files remain anywhere inside it. Leftover album metadata, artwork,
backups and other non-track files in that album are deleted too. If any track
or media remains (including in disc subdirectories), the album is kept.
Dry runs preview this cleanup without deleting anything. Album-directory
symlinks and albums containing directory symlinks are kept to avoid deleting
unrelated targets; library symlinks above the album continue to be supported.
The `Various Artists` directory itself is never removed. Cleanup failures are
reported and stop the run, but do not undo an already completed track move.
Existing destination tracks are
never overwritten. Originals are removed only after destination files and YAML
have been written; filesystem errors trigger rollback. Embedded media tags are
not rewritten (the media file's own metadata describes the original file);
use `auto-tag-media-file` separately if desired. Missing genres are explicitly
reported and written as `Unknown` rather than inferred from the compilation.

## Copy Media Library Diagnostics

`copy-medialib` logs its source, destination, filters, and overwrite settings
at INFO level. After scanning, it reports how many filenames matched the
include patterns and counts each skip reason. Matching files skipped because
of exclude keywords, identical content, or destination overwrite rules are
also logged at INFO; unmatched filenames remain DEBUG-only.
Use `-q` / `--quiet` to suppress per-file skip messages (including identical,
newer, existing, excluded, and already-converted files). The startup settings
line reports `quiet=True` or `quiet=False`. Copy/delete actions, dry-run
previews, summary counts, warnings, and errors remain visible.

The shell wrappers `copy-{album-yaml,all-yaml,artist-yaml,lyrics,media}-files`
copy from the active `$MOONGAS_COLLECTION_ROOTDIR/data/Music` to the `data`
directory of the named destination collection. The required collection name is
case-insensitive: `demo` selects `$MOONGAS_COLLECTION_DEMO`, and `LoCaL` selects
`$MOONGAS_COLLECTION_LOCAL`. Other names use the corresponding uppercase
`MOONGAS_COLLECTION_<NAME>` environment variable; names may contain letters,
digits, and underscores. The source and destination variables must be exported,
set, and nonempty. Additional options are forwarded to `copy-medialib`; for
example, `copy-artist-yaml-files demo --dry-run` previews the copy. After renaming the scripts,
rerun `mediascripts --create-script-symlinks` to create the new command links.
To remove obsolete directional links first, use `--remove-script-symlinks`;
note that it removes all unprotected links to existing regular files in the
current directory, not just script links. Dangling links must be removed separately.

All `copy_*.sh` wrappers require `COPY_MEDIALIB_EXCLUDE_KEYWORDS` and pass its
nonempty newline-separated entries to `--exclude-keywords`. An empty variable
means no exclusions; an unset variable causes the wrappers to exit before copying
or deleting files. If you call `copy-medialib` directly, an explicit empty
keyword still matches every path and triggers a warning.
`--overwrite-existing` still skips newer destination files;
`--overwrite-newer` permits replacing those files instead.
Before each copy or `--make-track-yml` write, missing destination parent
directories are created, including artist and album directories. Dry runs
do not create directories.

## Import External Media

`import-media` recursively imports media files and associated album cover images
from external directories into the active Moongas collection:

```text
import-media --src-paths /external/Downloads /external/USB
import-media -s /external/Downloads --dry-run
import-media -s /external/Downloads --interactive
import-media -s /external/Downloads --overwrite-newer
```

Album and artist names come from embedded tags first, then filename and parent
directory context. Imports require reliable artist/albumartist, album, and year
metadata. `--interactive` displays the full destination path and inferred tags
before each copy. It does not create track YAML or lyrics.

Use `--delete` to remove destination-only files matching the include filename
globs, while retaining excluded paths and all directories. Files with source
counterparts remain protected even when copying is skipped (for example, because
the destination is newer or identical). With `--make-track-yml`, matching and
counterparts use the generated `.yml` names instead of the source extensions.
Deletion runs after successful copying; each deletion and its totals are logged.
Preview first with `--delete --dry-run`; no files or directories are changed.

`--delete` requires the default `PreserveStructure` mode, existing source
directories, non-overlapping source/destination paths, and unique destination
library names. It refuses numbered `SingleDirectory` mode because those names
cannot reliably be mapped back to source paths. Scan errors abort deletion.
Library roots may be symlinks. Nested destination directory symlinks are not
traversed, and subtrees corresponding to nested source directory symlinks are
protected.

## Reformat Track YAML

`track-yaml-reformat` converts non-empty flow-style mappings and sequences to
block style, including nested collections. Empty collections remain `[]` or
`{}`. It also inserts `recordings: []` into media-file AcoustID results that lack
the required `recordings` field, including in files already in block style.
Existing `recordings` values and track-level AcoustID results are left unchanged.
Comments, quoted strings and aliases are retained where supported; files with
unintended content, alias or comment changes are reported and left untouched.

```bash
track-yaml-reformat
track-yaml-reformat --file "/path/to/01 - Song.yml"
track-yaml-reformat --dir "/path/to/music" --count 10 --dry-run
```

By default, track YAML files in album directories under
`$MOONGAS_COLLECTION_ROOTDIR/data` are scanned, including library symlinks.
`--dir` recursively scans the specified directory; artist, album and files
metadata YAML is excluded. `--file` selects one YAML file. `--count` limits
the number of files actually updated (or that would be updated in dry-run),
including AcoustID repairs; unchanged files do not count. `--dry-run` shows
proposed diffs without writing files. At INFO level (the default), the command
logs when discovery starts, the number of files found, and the first file being
processed. While processing, it reports progress about every five seconds
between files, including the current path and update/error counts, even when
files need no changes. Updates retain a `.bak` copy and log a
shell-ready `meld` command. Errors are reported and produce a nonzero exit status
while processing continues.

## Download Missing Cover Images

`cover-images-auto-download` scans valid album directories under
`$MOONGAS_COLLECTION_ROOTDIR/data` for albums missing a cover image. An album
is covered when its directory contains a file with basename `cover` and a
`.jpg` or `.webp` extension. The default lookup source is MusicBrainz, which looks up release
groups by artist and title, preferring the requested year, and download
artwork from Cover Art Archive. It checks the release group's JSON artwork
listing first, preferring front art over `Single`, `Other`, or untagged art.
If none works, it checks up to 50 individual releases in the group. If
`DISCOGS_TOKEN` is set to a Discogs personal access token, it next checks
Discogs links from MusicBrainz and then searches Discogs directly (masters,
then releases), checking the artist and title and skipping placeholder images.
Discogs API requests are paced separately; the token is not sent to the image CDN.
Without a token, the Discogs step is skipped. For
a matched single with no usable artwork after these steps, it searches for an exact recording
and artist match on official non-compilation releases, prefers albums
closest to the single's year, and logs when it uses a parent album's cover.
For each candidate, it tries the listed 1200 px thumbnail and original,
saving whichever usable image has more pixels. This source requires no
browser or search API key. MusicBrainz requests are spaced at least 1.1 seconds apart.
At INFO level, each attempt logs the HTTP method, full encoded URL, and request headers.
Rate limits and temporary server errors are retried up to four times with
exponential backoff and respect `Retry-After`. If retries are exhausted, the
album is counted as failed and the batch continues with the next album. The
command still returns a nonzero exit status if any album failed. The batch
stops if the server requests a wait longer than two minutes.

Before using the selected lookup source, the downloader loads track YAML files
with mediascan and checks the recording IDs in `trackIdData.musicBrainzData`.
It browses their releases, preferring matching album titles before other
ID-linked releases. It tries all local recording IDs before falling back to the selected source. Streaming
entries and `mediaFileData` are not used for this lookup. Google and LLM name
correction are only started when the local IDs do not yield usable artwork.

The downloader uses the first name in `artistData.artistNames` from the
artist directory's `artist.yml` (for example, `AC/DC`), falling back to the
directory name if the file is missing or has no usable primary name.

By default, MusicBrainz lookup sends the
artist name, folder-derived release title, and year to your configured LLM
(`LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`). The script tries the
corrected names first, keeping the artist name from `artist.yml` when present, then uses
the original names if the model fails or MusicBrainz finds no matching
release group. This changes only the search, not your saved metadata. Use
`--no-llm-correct` to skip this correction and avoid sending the metadata to the LLM.

The optional `--lookup-source google` uses headless Chromium to search Google Images
with the **Large** size filter and a query like
`<artist> <album> (<year> album) album cover art image`. The script takes up
to five original image URLs from the results, not from an LLM.
Candidate downloads use the same User-Agent as Chromium. JPEG is preferred,
then images of at least 1000x1000 pixels, then larger images. The result is saved as
`cover.jpg`; non-JPEG images are converted with Pillow. If the album has an
`album.yml`, the LLM checks whether the album's artwork is known to be explicit.
If so, `explicitCover` is set to `true`, with the original backed up to
`album.yml.bak`.

```bash
uv sync --extra cover-search --extra llm
uv run --extra cover-search --extra llm python -m playwright install chromium

uv run --extra llm cover-images-auto-download --lookup-source musicbrainz --no-explicit-check --dry-run --count 1
uv run --extra llm cover-images-auto-download --lookup-source musicbrainz --no-llm-correct --no-explicit-check --dry-run --count 1
uv run --extra llm cover-images-auto-download --lookup-source musicbrainz --no-explicit-check
uv run --extra cover-search --extra llm cover-images-auto-download --lookup-source google
cover-images-auto-download --dry-run          # search and download without saving
cover-images-auto-download --dir "/music/Artist/Album [1999]"
cover-images-auto-download --llm=false        # only report albums missing covers
cover-images-auto-download --force            # also replace existing covers
```

`--sleep` (default 30) paces albums; `-c`/`--count` limits how many albums are
processed; `-q`/`--quiet` suppresses the progress bar. Downloads failing for
individual URLs are logged and the next candidate is tried; albums with no
usable image are reported as failures. If Google blocks automated requests,
requires consent, or no longer shows a recognizable results grid, the batch
stops rather than repeatedly querying Google; rerun with `--lookup-source musicbrainz`
to skip Google and process the remaining albums. `--no-explicit-check` skips
the explicit-cover LLM check and leaves `album.yml` unchanged. For MusicBrainz,
also use `--no-llm-correct` to make the download LLM-free.

## Scan Media Files into Track YAML

Populate or refresh the `mediaFileData` entry in each track YAML file from a
matching media file in the same directory:

```bash
scan-media-files-to-track-yaml
scan-media-files-to-track-yaml --file "/path/to/Some Song.yml"
scan-media-files-to-track-yaml --dir "/path/to/music" --count 10
scan-media-files-to-track-yaml --dir "/path/to/music" --dry-run
```

By default, the script scans track YAML files under
`$MOONGAS_COLLECTION_ROOTDIR/data`. It matches media files by basename in the
same directory, selecting the first readable match in filename order. It
creates one `mediaFileData` entry if absent and expects no more than one entry
per track. `path` is stored relative to `MOONGAS_COLLECTION_ROOTDIR` with a
leading `/` (for example, `/data/Music/Artist/Album/Song.mp3`); the media file
must be beneath that collection root. Obsolete `albumPath` and `artistPath`
fields are removed. Size, format, modification time, duration, and tagged
metadata are updated from the media file; missing tag values fall back to
`trackData`. Existing `fpcalcData` and `acoustidData` are preserved.

`--count` limits track YAML files processed; zero processes none. `--dry-run`
prints the proposed diff and a `meld` command without changing source files or
backups. Normal runs preserve the previous YAML in a `.bak` file.

## Auto-Correct Track YAML Genres

`track-yaml-genre-auto-correct` reassesses existing and missing genres. It uses
an unambiguous valid genre from `album.yml`, then the most common valid genre
among sibling track YAML files. Ties and missing local evidence fall back to
the configured LLM. All selected genres must exactly match a mediascan `Genre`
value. Local evidence is captured before corrections are written.

```bash
track-yaml-genre-auto-correct --file "/path/to/01 - Song.yml" --dry-run
track-yaml-genre-auto-correct --dir /path/to/music --llm=false
track-yaml-genre-auto-correct --dir /path/to/music --interactive
track-yaml-genre-auto-correct --count 10 --sleep 10
track-yaml-genre-auto-correct --dir /path/to/music --revert
track-yaml-genre-auto-correct --dir /path/to/music --clean
```

By default the command scans album directories under
`$MOONGAS_COLLECTION_ROOTDIR/data`. `--llm=false` skips tracks without
unambiguous local evidence. Changes are previewed before writing and backed up
as `.genre.bak`; an existing genre backup is never overwritten. `--revert`
restores these backups, and `--clean` removes only these backups. Both support
`--dry-run`. With `--interactive`, review each proposed correction and press
Enter to apply it or `S` to skip it. Dry runs and backup actions do not prompt.
Install the LLM extras and configure a provider as described below when using
LLM fallback.

## Auto-Populate Track YAML

The track YAML commands share collection scanning, atomic file writes, and
field-diff formatting through
[`track_yaml_common.py`](./src/mediascripts/track/track_yaml/track_yaml_common.py).

Install the LLM extras (`uv sync --extra llm`) and configure an
OpenAI-compatible provider using `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`.
The existing `GITHUB_MODELS_BASE_URL`, `GITHUB_TOKEN`, and `GITHUB_MODEL`
fallbacks are also supported, as for artist YAML auto-population.

```bash
track-yaml-auto-populate
track-yaml-auto-populate --file "/path/to/01 - Song.yml" --force
track-yaml-auto-populate --dir "/path/to/music" --sleep 10
track-yaml-auto-populate --dir "/path/to/music" --dry-run
track-yaml-auto-populate --count 10
track-yaml-auto-populate --llm=false
track-yaml-auto-populate --dir "/path/to/music" --clean
track-yaml-auto-populate --revert --dry-run
track-yaml-auto-populate --revert
```

By default, scans existing `.yml`/`.yaml` files in album directories beneath
`$MOONGAS_COLLECTION_ROOTDIR/data`, following library symlinks. `--dir` scans
any directory recursively; `--file` processes just one file. Artist, album,
and collection index YAML files are excluded. No media files are changed and
missing sidecars are not created.

Uses the mediascan `TrackYamlFile` schema: `trackData` contains `title`, `artist`,
`albumartist`, `album`, `genre`, and integer `year`; optional `trackIdData` is a
**mapping** containing a `streamingData` list. Each streaming entry has
`streamingService`, `trackUrl`, `trackId`, `apiData`, and optional `isrc`.
Optional `mediaFileData` contains local-file metadata, `fpcalcData` fingerprints,
and `acoustidData` results. Tracks with valid core metadata, a genre in the
mediascan `Genre` enum, and at least one non-empty streaming track ID or URL
are skipped unless `--force` is used.
The LLM must preserve `mediaFileData` exactly; it cannot add or change audio
fingerprints, local-file metadata, or AcoustID data.
If the original `trackData.albumartist` is missing or blank, the command fills
it from the artist directory name for tracks in recognized album directories
before requesting the model. It saves this local fallback with a backup even
if the model request or response subsequently fails; model output is still
validated separately. If the original is non-empty, it is never replaced.
As with media tagging, underscores in directory names are converted back to
periods; this conversion is best-effort and may be lossy. Dry runs preview the
fallback without saving, and `--llm=false` still makes no changes.
For a missing or invalid existing genre, the command uses the model's genre
if it exactly matches a mediascan `Genre` value; otherwise it infers the most
common valid genre from neighboring tracks under the artist, using the same
rules as `auto-tag-media-file`. If neither source yields a valid genre, the
model result is rejected; any album-artist fallback already saved remains in
place. Existing valid genres and other non-empty metadata are protected.
Up to three complete files in the selected scope serve as reference examples.
Pending tracks are shuffled and processed once per run, with 30 seconds between
requests by default. `--llm=false` only checks files, without creating a client
or changing anything.

`-n` / `--dry-run` requests updates from the LLM, validates the responses, and
shows the proposed diffs without modifying source files or backups.
Each changed result prints a shell-quoted `meld` command. In dry-run mode, the
proposal is retained in a private temporary YAML file so the command remains
usable after the script exits; remove that file when finished reviewing.
Normal runs compare the backup against the updated source.
Normal completion checks, `--force`, and request pacing still apply; this mode
uses provider credentials and may incur API charges. Use `--llm=false` instead
to check files without making requests.
With `--clean`, it logs which backups would be deleted without deleting them.
With `--revert`, it previews restoration without modifying either file.

`--revert` restores track `.yml.bak` files in album directories, replacing each
corresponding `.yml` file and consuming the backup. Replacement is atomic, so a
failed rename does not first delete the current file. Missing `.yml` files are
restored too. It follows library directory symlinks but rejects symlink backups.
It never restores `album.yml`, `artist.yml`, or collection index YAML files,
even with `--file`. `--dir` limits the scan; `--file` selects one track `.yml`
in an album directory. This mode exits without contacting the LLM, is mutually
exclusive with `--clean`, and is not limited by `--count`.

`-c` / `--count VALUE` limits processing to at most that many eligible tracks.
Skipped complete tracks do not count; failed attempts do. The default is
unlimited, and `--count 0` makes no LLM requests. The limit also applies to
dry-run previews, but does not limit backup cleanup with `--clean`.

Responses must pass schema validation and preserve existing non-empty metadata
and identifiers, except for invalid existing genres, before being saved atomically. Unquoted decimal service IDs
returned by the model are converted to strings, preserving their original digits
(including leading zeros); other invalid identifier types are rejected with the
field path and offending value. Before saving, changed fields
are displayed with their `Track YAML` and `LLM Result` values, including indexed
identifier fields such as `trackIdData.streamingData[0].trackId`. A unified file-content diff
also shows the original/proposed filenames, context lines, and `-`/`+` YAML
lines, including during dry-run. This is informational;
no interactive confirmation is required. Changed files get a sibling
`.yml.bak`/`.yaml.bak` backup. `--clean` removes only track YAML backups in the
selected scope and exits. LLM results still require human review: schema checks
cannot establish that a suggested streaming identifier belongs to the recording.
Exit status is 0 on success, 1 for errors, or 130 if interrupted.
Also runs as `python -m mediascripts.track.track_yaml.track_yaml_auto_populate`.

## Create Track YAML from a Request File

`track-yaml-auto-create` reads a UTF-8 text file in order, ignoring
blank lines. `--file` defaults to `$MOONGAS_COLLECTION_ROOTDIR/todo.txt`;
specify `--file` to use another input file. Each non-empty line normally
describes one desired track. The word `album` (case-insensitive) requests the
entire album; an artist-only request selects that artist's most-listened track
according to ListenBrainz:

Spaced `-`, `—`, `–`, `by`, and `par` delimit request parts. For `by` and
`par`, put the title before the artist; dash-separated requests use context to
identify each part.
If the model cannot interpret or select a request whose title is also an album
title, the script can recover through MusicBrainz only when a full album release
by that artist contains the exact title track. It then creates the full album
using the album release's artist credit and date.

```text
Nirvana - Come As You Are (track)
Portishead - Dummy (album)
Nirvana
https://www.youtube.com/watch?v=vabnZ9-ex7o
https://www.youtube.com/playlist?list=PLAYLIST_ID
https://www.shazam.com/song/SONG_ID/SONG_SLUG
Too Close par Next https://www.shazam.com/track/5878414/too-close?referrer=share
```

Install the LLM extras (`uv sync --extra llm`) and configure the same
`LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` settings described above.
Existing GitHub Models environment-variable fallbacks also apply.
INFO logs include the full messages sent to the LLM and its responses, which may
contain request details or other sensitive information.

```bash
track-yaml-auto-create
track-yaml-auto-create --file "/home/brett/Git/moongas.org/moongas-collection-local/todo.txt"
track-yaml-auto-create --file "/path/to/todo.txt" --dry-run
track-yaml-auto-create --file "/path/to/todo.txt" --interactive
track-yaml-auto-create --file "/path/to/todo.txt" --count 10 --sleep 5
track-yaml-auto-create --dir "$MOONGAS_COLLECTION_ROOTDIR/data/Music/Artist"
track-yaml-auto-create --dir "$MOONGAS_COLLECTION_ROOTDIR/data/Music/Artist/Album [1995]"
track-yaml-auto-create --file "/path/to/todo.txt" --llm=false
track-yaml-auto-create --file "/path/to/todo.txt" --force
```

`--interactive` asks before each request or album lookup. Press Enter to proceed
or enter `S` to skip the lookup; skipped requests remain in the input file.
It then displays the proposed path and complete track YAML before each creation
or `--force` update and asks for confirmation again. A request with any skipped
tracks remains in the input file; already approved tracks are retained. The
option also applies in directory mode. With `--dry-run`, lookup confirmation
still applies, but previews do not require creation confirmation.
Interactive request-file mode skips the `--sleep` delay between input lines;
directory-mode album delays and provider rate limits still apply.
If no valid genre can be inferred, interactive mode offers manual entry or
skipping. Entries are matched loosely against the valid genre list; confirm the
suggestion with Enter or press `B` to try another entry. Skipped requests remain
in the input file.

Progress is displayed throughout the run: track counts show creations, skips,
updates and previews, while failures, processed items and remaining items count
request lines or directory-mode albums. Skipped lookups are counted separately.
Remaining includes items beyond `--count`.

After updating the package, regenerate script symlinks with
`mediascripts --create-script-symlinks`. Remove any previously created
`track-yaml-auto-populate-from-file` symlink separately; creating symlinks does
not remove obsolete names.

The default destination is the first `mediaDirs` entry in
`$MOONGAS_COLLECTION_ROOTDIR/mediascan-config.yml`, interpreted relative to the
collection root even when it begins with `/`. For example, `mediaDirs: [/data/Music,
/data/MusicOther]` selects `$MOONGAS_COLLECTION_ROOTDIR/data/Music`.
A missing config or missing, empty, or invalid first entry is an error; there is
no hard-coded directory fallback. `--file` and `-d` / `--dir` are mutually
exclusive. `--dir` completes existing albums in the selected artist directory,
or just the selected album directory. It never reads `todo.txt` or any request
file, and does not require the collection environment variable or configuration.
Albums are recognized by a trailing `[YYYY]`, an `album.yml` / `album.yaml`,
or existing track YAML containing album metadata.
For artist-directory scope, the preferred name comes from
`artist.yml` / `artist.yaml` (`artistData.artistNames[0]`), otherwise the
unescaped artist directory name. For album-directory scope, parent artist YAML
takes precedence, followed by artist information in album or existing track
YAML, then the unescaped parent directory name. Album name and year come from
`albumData.name` and `albumData.dateReleased.y`, then existing track metadata,
then the album directory name with its trailing `[YYYY]` removed and used as
the year. Directory unescaping restores underscores to periods, which is
necessarily best-effort. Malformed or conflicting metadata is reported, not
silently guessed.
Each identified album is searched using quoted artist/title phrases only,
without fuzzy terms or a date clause. The inferred year is used to filter returned
candidates, rather than restricting the search by a specific release-event
date. A missing or later release date does not rule out an album: the locally
inferred album year is used for generated track metadata even when an older or
later pressing supplies the tracklist. The local album title and album artist
are also preserved; individual track artists come from the selected release.
If this search returns no usable
candidates or the model finds no convincing match, directory mode tries one
broader search using individual key title words, omitting generic words such
as `live`, `in`, and `the`. For example, `Live in Glasgow` falls back to
`artist:"Paul McCartney" AND release:"glasgow"`. This fallback retains the artist
filter, uses no fuzzy operators or date clause, and is skipped when there are
no useful terms or the query would be unchanged. If the model rejects results,
the best locally matching catalogue candidate is still selected, including
bootlegs. Candidates must match the artist (including as one artist in a joint
credit) and either the title or its key
words. They are ranked by exact title, album primary type, official status,
earliest known release year, and MusicBrainz search relevance, in that order.
Search relevance is not popularity; the search response has no popularity
metric. Missing metadata is ranked after known values. The chosen release's
artist and title are checked again after lookup; its date and the locally
inferred year are logged. Genre still comes from the model or neighboring
tracks; if neither provides a valid genre, the album fails without writing.
HTTP and malformed-response errors do not trigger search broadening.
New files stay in the existing album directory
even when its spelling differs from the catalogue. Existing track YAML is
preserved, including tracks with nonstandard filenames matched by title.
When matching local media exists, its basename is used for the new YAML sidecar.
Directory mode only adds missing files, even with `--force`; it does not refresh
existing files or create additional album directories. Directory symlinks are
followed within the selected scope, with cycles skipped and escapes rejected.
In file mode, matching existing artist and album directories are reused across
all configured media directories; if none exists, the first is used. Ambiguous
matches are errors.
The command creates
missing artist and album directories, using the release's album artist for the
artist directory (including compilations). Output follows mediascan's album
naming convention, for example `Artist/Album [1995]/01 - Track.yml`.
Multi-disc releases use `01.01 - Track.yml`. Unsupported filename characters
are replaced with underscores; original metadata spelling is retained inside YAML.
Names consisting only of such characters are also supported: a track titled
`?` becomes `01 - _.yml`, while its YAML title remains `?`. Blank names are
still rejected.
Existing artist/album YAML files are left untouched; no audio is downloaded.

Before creating artist or album directories, the command reuses existing sibling
directories matching after Unicode/case, punctuation, escaping, and whitespace
normalization. For example, `The Vertigo of Bliss` reuses `The Vertigo Of Bliss`;
periods in new names are escaped as underscores (`R.E.M.` becomes `R_E_M_`).
Album matching accepts the same release year or an existing name without a year
suffix; different years and edition names remain separate. Existing directories
are not renamed. Multiple matching directories are reported as ambiguous and the
request remains pending rather than choosing one or creating another. Arbitrary
spelling differences are not automatically fuzzy-matched, to avoid mixing
different artists or releases.

The OpenAI-compatible LLM interprets each line, then selects a recording and
release from live MusicBrainz search results. YouTube playlist URLs request a
full album; YouTube video and Shazam song URLs request a single track, even
when their URL contains `album`. A YouTube watch URL with a `list` parameter is
a video request; use `/playlist?list=...` for the playlist. The command fetches
public URL metadata to identify the request; inaccessible or ambiguous pages
remain in the input file with a warning. When a Shazam page identifies a
different or unknown song, a line with accompanying text falls back to that
text, with a warning; the unrelated page metadata is discarded. A playlist must be identifiable as an
album; arbitrary mixed playlists are not imported as a collection of videos.
Artist-only requests resolve the artist via MusicBrainz and choose the recording
with the highest ListenBrainz total listen count; missing popularity data is an
error, not a guessed selection. Searches use quoted artist/title phrases,
for example `artist:"Paul McCartney" AND release:"McCartney II"`, with at most
ten candidates. If a track search has no results, it retries without the artist
filter, using a release-year clause when the request contains a single
unambiguous year outside the title. If that search is empty, it retries by title
alone. Requests without an unambiguous year go directly to the title-only
fallback. Album requests do not remove the artist filter; directory-mode albums
use the bounded key-word fallback described above. There are no fuzzy searches.
The LLM must reject unrelated artists, recordings and editions, but may recognize
a recording by a different artist when the supplied catalogue details connect it
to the requested compilation or release artist. Incomplete catalogue data can
still leave a request pending; later releases do not establish the requested
year or compilation on their own.
The LLM selects from numbered recording/release pairs rather than copying
MusicBrainz IDs; the command resolves those numbers back to the original
catalogue IDs. Invalid selections are retried up to three times, then the
request remains in the input file with a warning. A requested track must occur
on the selected release. Album requests
expand into every track on the selected release, not just its title track.
Track titles, artist credits, album titles, years and disc/track positions come
from MusicBrainz. Only a year is required, not a full release date. For a
matching existing album, the command uses its album YAML, track YAML, directory
year, or media tags, in that order. When the selected release has no usable
date, the existing album must be uniquely identifiable by name; otherwise the
command uses the release group's first-release year.
For a new album directory, the release group's earlier first-release year is
preferred to the selected release's year; a matching existing dated edition
retains its own year. Ambiguous album directories or conflicting local track
or media years are reported rather than guessed. If no year is available, the
request remains pending. Genre uses the LLM's value when it exactly matches a mediascan
`Genre` enum value; otherwise it falls back to the most common valid genre on
neighboring tracks under the release's album artist, using the same rules as
`auto-tag-media-file`. The model is asked to omit an unknown genre. If neither
source provides a valid genre, the request remains pending with a warning.
Requests without a convincing match, release year, or complete tracklist are
reported as errors rather than creating placeholders. Model selections and genres still need human
review. Requests not catalogued in MusicBrainz cannot currently be imported.
No streaming IDs, fingerprints, or local-media data are invented.
Responses wrapped in a single YAML markdown code fence are unwrapped before
strict YAML parsing. All model responses are instructed to double-quote strings,
including titles containing `:` or `#`, and escape quotes and backslashes.
YAML parsing failures trigger one logged retry with the parser error and quoting
instructions; a second parsing failure leaves the request pending. Surrounding
prose, multiple blocks, and invalid response structures are not accepted.

Every proposed track passes the mediascan `TrackYamlFile` validator before
writing. Generated YAML uses block-style mappings and sequences (empty
collections use YAML's `[]` or `{}` notation). For single-track requests, the
command scans the destination and all configured collection `mediaDirs` for
existing track YAML or tagged media with
matching artist and title (case- and whitespace-insensitive); a match is
skipped and counts as success. This is a metadata match, not a recording-ID
comparison, so distinct recordings with identical artist and title cannot be
distinguished. Unreadable files are reported as warnings. Scanning large
collections may take time; the command logs scan progress and reuses an
incrementally built in-memory index for later requests in the same run.
Symlinked directory cycles and repeated directory targets are skipped.
The index is a per-run snapshot: do not modify the collection concurrently.
Album requests create the requested album's track files even when the same songs
exist on another release.
Existing destination `.yml` or `.yaml` files are skipped by default. `--force`
refreshes their six core fields while retaining streaming identifiers and
`mediaFileData`, and saves the original as `.yml.bak` or `.yaml.bak`; it does
not overwrite a matching track elsewhere in the collection.
Ambiguous duplicate `.yml`/`.yaml` paths, symlink output files, and directory
symlinks leading outside the destination are rejected. New files are published
atomically without overwriting files that appear during processing.

`-n` / `--dry-run` performs the lookups and shows unified diffs, but creates no
directories, YAML files, or backups. `--llm=false` only lists input requests
(or locally inferred albums with `--dir`);
it makes no LLM or MusicBrainz calls and changes nothing.
`-c` / `--count` limits non-empty input lines, including failed attempts;
`--count 0` makes no requests. With `--dir`, count limits albums instead of lines,
including failed attempts, and failures do not prevent later albums being tried.
`--sleep` defaults to 30 seconds between lines or directory-mode album attempts.
MusicBrainz calls are additionally paced at just over one second apart.
Temporary HTTP 429/500/502/503/504 responses and connection/timeout failures are
retried up to `--max-attempts` total attempts per catalogue request (default: 4;
1 disables retries), in both file and directory modes. `--retry-delay` sets the
initial exponential backoff (default: 2 seconds); it doubles after each failure,
capped by `--max-retry-delay` (default: 120 seconds). Default waits are 2/4/8 seconds.
A valid `Retry-After` header (seconds or HTTP date) is a minimum wait: it never
shortens backoff and may exceed the cap. Ordinary rate-limit pacing still applies.
For a busy server, for example:

```bash
track-yaml-auto-create --dir "/path/to/Artist/Album [1980]" \
  --max-attempts 8 --retry-delay 10 --max-retry-delay 120
```

Requests identify the application and project URL in `User-Agent`, request JSON,
and URL-encode the query once. Empty or malformed bodies, error responses, and
missing result lists are errors, not zero-match results.
Other HTTP errors and malformed catalogue responses fail without retries.
Search result counts, failed attempts, and retry delays are logged explicitly.
Lines are not shuffled. Before lookups in a normal run, the command atomically
copies the input to a sibling `.bak` file (for example `todo.txt.bak`), replacing
the previous run's backup. After successfully handling all track files for a
line, it atomically removes that particular line from the input. Existing track
files skipped without `--force` also count as successfully handled.
Failed, unprocessed, and blank lines remain, preserving their order, whitespace,
line endings, and UTF-8 BOM if present. Each failed line is logged as a warning with its
original source line number, and later lines are still attempted. Progress is
saved after each successful line so an interruption leaves pending work intact.
`--dir`, `--dry-run`, `--llm=false`, and `--count 0` leave both the input and its backup
untouched. Backup failures prevent processing; input-update failures or detected
input edits abort the batch rather than discarding pending work. Do not edit the
input or run concurrent writers while processing. Symlink input/backup files are
rejected for normal runs.
INFO logging includes resolved input/config/destination paths, run options,
LLM request and MusicBrainz response timings, interpreted requests, candidate
counts, selected release/recording IDs, directory creation, file saves/skips,
backup locations, and per-line completion. File summaries distinguish created,
updated, skipped, unchanged and dry-run previewed files; the final batch summary
reports completed, failed and lookup-disabled lines with elapsed time.
Use `LOG_LEVEL=DEBUG` for model/catalogue response bodies, validated YAML,
filename sanitization, blank-line and rate-limit details, and error tracebacks.
Debug logs can contain input and music metadata; review them before sharing.
Credentials and authorization headers are not logged by this script.
Exit status is 0 on success, 1 if any line fails, or 130 if interrupted.
Lookups send each request to the configured LLM provider and artist/title
searches to MusicBrainz; artist-only requests also query ListenBrainz, and URLs
are looked up on their respective providers. Dry runs still make these requests and may incur
provider charges.
Also runs as
`python -m mediascripts.track.track_yaml.track_yaml_auto_create`.

## Compare Track YAML with MP3 Tags

With `MOONGAS_COLLECTION_ROOTDIR` set, run:

```bash
compare-track-yaml-with-media-file
compare-track-yaml-with-media-file --quiet
compare-track-yaml-with-media-file --dir "/path/to/music" --quiet
```

`-d` / `--dir` recursively scans the specified directory and all subdirectories,
without requiring `MOONGAS_COLLECTION_ROOTDIR` or a collection folder structure.
It takes precedence over the environment variable.

The script walks album directories under `$MOONGAS_COLLECTION_ROOTDIR/data`,
following library symlinks, and compares each MP3 with its sibling `<track>.yml`.
It uses Mutagen to compare the six core `trackData` fields: `title`, `artist`,
`albumartist`, `album`, `genre`, and `year` (against the ID3 date's year).
Leading/trailing whitespace is ignored; additional ID3 values are reported as
differences. Extra tags and streaming identifiers are not compared.
Only core track metadata is deserialized, so incomplete optional AcoustID results
(such as results without `recordings`) do not prevent comparison or merging.

Tracks are skipped before reading YAML or media tags when their artist directory
contains any newline-separated keyword in `COPY_MEDIALIB_EXCLUDE_KEYWORDS`.
The YAML `artist` is also checked when the directory is not excluded. Matching is
case-sensitive, as in the copy scripts; blank lines are ignored. For example:

```bash
export COPY_MEDIALIB_EXCLUDE_KEYWORDS=$'Excluded Artist\nAnother Artist'
```

`-q` / `--quiet` suppresses matching tracks, but still reports differences,
missing YAML or tags, malformed YAML, and unreadable media files.
Files are never modified. Exit status is 0 if all tracks match, or 1 for any
difference or error. It also runs as
`python -m mediascripts.track.track_yaml.compare_track_yaml_with_media_file`.

## Merge Track YAML with MP3 Tags

```bash
merge-track-yaml-with-media-file
merge-track-yaml-with-media-file --dir "/path/to/music" --quiet
```

Uses the same recursive scanning, six-field comparison, and artist exclusions as
the comparison script. For each difference, it displays the track, field, and
both values, then accepts a single shortcut key immediately (no Enter needed):

| Shortcut | Choice | Effect |
|----------|--------|--------|
| `y` or Enter | Accept Track YAML (default) | Updates that ID3 tag from YAML |
| `m` | Accept Media File Tags | Updates that YAML field from ID3 |
| `e` | Enter value | Prompts for a value and saves it to both YAML and ID3 |
| `s` | Skip | Leaves that field unchanged |

Enter still selects the default, Accept Track YAML. After pressing `e`, type the
custom value and press Enter. Redirected/piped input retains line-based choices.
Invalid shortcuts prompt again. Custom values cannot be blank; custom years
must contain four digits. Missing or multiple media values cannot be
copied into a single YAML field; choose YAML, Enter value, or Skip instead. ID3 dates are
compared by year; accepting media tags writes an integer YAML year, while
accepting the YAML year replaces the ID3 date with that year.

Each accepted field is saved immediately. Unrelated media tags and YAML fields,
comments, and quoted strings are preserved using round-trip YAML support.
The merge also fills missing `mediaFileData` values using the mediascan
`MediaFileData` model, preserving existing values and fingerprint/AcoustID data.
New `path` values are relative to `MOONGAS_COLLECTION_ROOTDIR` with a leading
slash, for example `/data/Music/Artist/Album [1995]/Track.mp3`. Library symlinks
are not resolved. The variable is required even with `--dir`, and media files
outside that root are rejected before any changes to their tags or YAML.
Existing `path` values are preserved.
Obsolete `albumPath` and `artistPath` fields are removed from that entry.
YAML updates use a temporary file and atomic replacement. `--quiet` suppresses
matching tracks, not conflict prompts or errors. Ctrl+C or end-of-input stops
the run, preserving previously accepted changes.

Exit status is 0 if every conflict is resolved, 1 for skipped conflicts or
errors, and 130 when interrupted. Missing or malformed YAML and unreadable tags
are reported, not synthesized. You can also run
`python -m mediascripts.track.track_yaml.merge_track_yaml_with_media_file`.

## List Mediascan Database Tables

Set `MOONGAS_COLLECTION_ROOTDIR` to the active Moongas collection, then run:

```bash
list-artists
list-albums
list-mediafiles
list-tracks
list-trackstreaming
```

These scripts use the `mediascan` library to open
`$MOONGAS_COLLECTION_ROOTDIR/mediascan.db` and print every row and column of the
`artist`, `album`, `mediafile`, `track`, and `trackstreaming` tables,
respectively, without modifying the database. All headers and values are
left-aligned, with no row, column, or value truncation. The collection variable
and an existing database file are required.

The modules can also be run with
`python -m mediascripts.mediascan_db.list_artists`,
`python -m mediascripts.mediascan_db.list_albums`, or
`python -m mediascripts.mediascan_db.list_mediafiles`,
`python -m mediascripts.mediascan_db.list_tracks`, or
`python -m mediascripts.mediascan_db.list_trackstreaming`.

## `scan-to-album-yaml` - Create Album YAML Files

With `MOONGAS_COLLECTION_ROOTDIR` set and `moongas-mediascan-go` available beneath
that directory, run:

```bash
mediascripts --create-script-symlinks
./scan-to-album-yaml
```

This uses the collection's `mediascan-config.yml` to create missing `album.yml`
files. Existing album YAML files are never overwritten. Additional arguments are
passed through to the Go scanner.

## `show-env` - Show Moongas Environment Variables
```bash
user@host:~/Git/moongas-org/moongas/moongas-collection-local$ ./show-env 
------------------------------------------------------------------------------
                             Moongas Environment                              
------------------------------------------------------------------------------
  MOONGAS_COLLECTION_ROOTDIR:
    "/home/user/Git/moongas-org/moongas/moongas-collection-local"
  MOONGAS_REMOTE_SERVER_IP:
    "159.89.93.193"
------------------------------------------------------------------------------

```

## Nvidia CUDA Pascal Installation (Ubuntu x86_64)

I have a decade old budget graphics card (GTX 1060 6GB), so in order to use CUDA I have to manually install the older CUDA toolkit (because my 1060 is of the older _Pascal_ architecture):

```bash
wget https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/cuda-ubuntu2404.pin
sudo mv cuda-ubuntu2404.pin /etc/apt/preferences.d/cuda-repository-pin-600
wget https://developer.download.nvidia.com/compute/cuda/12.8.0/local_installers/cuda-repo-ubuntu2404-12-8-local_12.8.0-570.86.10-1_amd64.deb
sudo dpkg -i cuda-repo-ubuntu2404-12-8-local_12.8.0-570.86.10-1_amd64.deb
sudo cp /var/cuda-repo-ubuntu2404-12-8-local/cuda-*-keyring.gpg /usr/share/keyrings/
sudo apt-get update
sudo apt-get -y install cuda-toolkit-12-8
```
