import json
import logging
import shlex
import sys
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from typing import Protocol, TypedDict, cast
from unittest.mock import MagicMock, call

import pytest
import requests

from mediascripts.common.yaml import create_yaml
from mediascripts.acoustid import acoustid
from mediascripts.spotify import client as spotify_api
from mediascripts.spotify import spotify, track_yaml


def test_get_access_token_returns_valid_token(monkeypatch: pytest.MonkeyPatch) -> None:
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {"access_token": "token"}
    monkeypatch.setattr(spotify_api.requests, "post", post)
    assert spotify_api.get_access_token("client", "secret") == "token"
    assert post.call_args.kwargs["timeout"] == 30


@pytest.mark.parametrize(
    "payload", [[], {}, {"access_token": None}, {"access_token": 123}]
)
def test_get_access_token_rejects_invalid_payload(
    monkeypatch: pytest.MonkeyPatch, payload: object
) -> None:
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = payload
    monkeypatch.setattr(spotify_api.requests, "post", post)
    with pytest.raises(ValueError):
        spotify_api.get_access_token("client", "secret")


def test_get_track_by_isrc_returns_validated_tracks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get = MagicMock()
    get.return_value.status_code = 200
    get.return_value.json.return_value = RAW_API_RESPONSE
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify_api.get_track_by_isrc("US123", "token") == [MATCH]
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer token"
    assert get.call_args.kwargs["params"] == {"q": "isrc:US123", "type": "track"}
    assert get.call_args.kwargs["timeout"] == 30


INVALID_SEARCH_PAYLOADS: list[object] = [
    [],
    {},
    {"tracks": []},
    {"tracks": {"items": {}}},
    {"tracks": {"items": [None]}},
    {
        "tracks": {
            "items": [{"name": "Song", "id": 12, "external_urls": {"spotify": "url"}}]
        }
    },
    {"tracks": {"items": [{"name": "Song", "id": "id", "external_urls": {}}]}},
    {
        "tracks": {
            "items": [{"name": "Song", "id": None, "external_urls": {"spotify": "url"}}]
        }
    },
]


@pytest.mark.parametrize("payload", INVALID_SEARCH_PAYLOADS)
def test_get_track_by_isrc_rejects_invalid_payload(
    monkeypatch: pytest.MonkeyPatch, payload: object
) -> None:
    get = MagicMock()
    get.return_value.status_code = 200
    get.return_value.json.return_value = payload
    monkeypatch.setattr(spotify_api.requests, "get", get)
    with pytest.raises(ValueError):
        spotify_api.get_track_by_isrc("US123", "token")


CORE = "# preserve me\ntrackData:\n  title: Song\ncustomField: keep\n"
TRACK = (
    CORE + "trackIdData:\n"
    "  streamingData:\n"
    "      - streamingService: apple-music\n"
    "        trackUrl: https://music.apple.com/track/example\n"
    "        trackId: keep-this\n"
    "        apiData: null\n"
    "        isrc: USABC9500001\n"
    "mediaFileData:\n"
    "  - acoustidData:\n"
    "      status: ok\n"
    "      results:\n"
    "        - id: match\n"
    "          score: 0.9\n"
    "          recordings:\n"
    "            - id: recording\n"
    "              isrcs: [USABC9500001, USABC9500002]\n"
)
RAW_MATCH: dict[str, object] = {
    "name": "Song",
    "id": "track-id",
    "external_urls": {"spotify": "https://open.spotify.com/track/track-id"},
    "futureTrackField": {"preserved": True},
}
RAW_API_RESPONSE: dict[str, object] = {
    "tracks": {
        "href": "https://api.spotify.com/v1/search?query=isrc%3AUSABC9500001&type=track",
        "limit": 5,
        "next": None,
        "offset": 0,
        "previous": None,
        "total": 1,
        "items": [RAW_MATCH],
    },
    "futureResponseField": {"preserved": True},
}
MATCH: spotify_api.SpotifyTrack = {
    "name": "Song",
    "id": "track-id",
    "external_urls": {"spotify": "https://open.spotify.com/track/track-id"},
    "api_data": RAW_API_RESPONSE,
}


@pytest.fixture
def track(tmp_path: Path) -> Path:
    path = tmp_path / "01 - Track.yml"
    path.write_text(TRACK)
    return path


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SPOTIFY_API_CLIENT_ID", "client-credential")
    monkeypatch.setenv("SPOTIFY_API_CLIENT_SECRET", "secret-credential")
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    make_directory = spotify.tempfile.mkdtemp

    def create_directory(*, prefix: str, dir: str) -> str:
        assert dir == "/tmp"
        return make_directory(prefix=prefix, dir=tmp_path)

    monkeypatch.setattr(spotify.tempfile, "mkdtemp", create_directory)
    monkeypatch.setattr(spotify_api.time, "sleep", MagicMock())


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock]:
    token = MagicMock(return_value="access-token")
    search = MagicMock(return_value=[deepcopy(MATCH)])
    monkeypatch.setattr(spotify_api, "get_access_token", token)
    monkeypatch.setattr(spotify_api, "get_track_by_isrc", search)
    return token, search


class YamlLoader(Protocol):
    def load(self, stream: str) -> object: ...


def load(path: Path) -> dict[str, object]:
    document = cast(YamlLoader, create_yaml(typ="safe")).load(path.read_text())
    assert spotify.is_mapping(document)
    return document


def entries(document: dict[str, object]) -> list[dict[str, object]]:
    items = document["trackIdData"]
    assert spotify.is_mapping(items)
    return [items]


def spotify_entry(entry: dict[str, object]) -> dict[str, object]:
    streaming_data = entry["streamingData"]
    assert spotify.is_list(streaming_data)
    for streaming in streaming_data:
        assert spotify.is_mapping(streaming)
        if streaming.get("streamingService") == "spotify":
            return streaming
    raise AssertionError("Spotify streaming data not found")


def test_updates_only_spotify_fields_and_preserves_backup(
    track: Path, api: tuple[MagicMock, MagicMock], capsys: pytest.CaptureFixture[str]
) -> None:
    before = load(track)
    assert spotify.run(specific_file=track)
    after = load(track)
    parent = entries(after)[0]
    entry = spotify_entry(parent)
    assert entry == {
        "streamingService": "spotify",
        "trackUrl": MATCH["external_urls"]["spotify"],
        "trackId": MATCH["id"],
        "apiData": RAW_API_RESPONSE,
        "isrc": "USABC9500002",
    }
    parent["streamingData"].remove(entry)  # type: ignore[union-attr]
    assert after == before
    assert track.read_text().startswith("# preserve me\n")
    backup = track.with_name(track.name + ".bak")
    assert backup.read_text() == TRACK
    assert shlex.split(capsys.readouterr().out) == ["meld", str(backup), str(track)]
    api[0].assert_called_once_with("client-credential", "secret-credential")
    api[1].assert_called_once_with("USABC9500002", "access-token")


def test_acoustid_isrcs_create_streaming_entry_when_track_ids_are_absent(
    tmp_path: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    path = tmp_path / "01 - Media only.yml"
    path.write_text(
        CORE
        + "mediaFileData:\n"
        + "  - fpcalcData: {duration: 123, fingerprint: example}\n"
        + "    acoustidData:\n"
        + "      status: ok\n"
        + "      results: [{id: match, score: 0.9, recordings: [{id: recording, isrcs: [USABC9500001]}]}]\n"
    )
    assert spotify.run(specific_file=path)
    document = load(path)
    entry = spotify_entry(entries(document)[0])
    assert entry == {
        "streamingService": "spotify",
        "trackUrl": MATCH["external_urls"]["spotify"],
        "trackId": MATCH["id"],
        "apiData": RAW_API_RESPONSE,
        "isrc": "USABC9500001",
    }
    media_file_data = document["mediaFileData"]
    assert spotify.is_list(media_file_data)
    media_file = media_file_data[0]
    assert spotify.is_mapping(media_file)
    fpcalc_data = media_file["fpcalcData"]
    assert spotify.is_mapping(fpcalc_data)
    assert fpcalc_data["fingerprint"] == "example"


def test_musicbrainz_track_recordings_supply_spotify_isrcs(
    track: Path,
    api: tuple[MagicMock, MagicMock],
) -> None:
    track.write_text(
        CORE
        + "trackIdData:\n  musicBrainzData:\n    recordings:\n"
        + "      - id: recording\n        isrcs: [USABC9500001]\n"
        + "mediaFileData:\n  - acoustidData:\n      results:\n"
        + "        - recordings: [recording]\n"
    )
    assert spotify.run(specific_file=track)
    document = load(track)
    identifiers = entries(document)[0]
    assert identifiers["musicBrainzData"] == {
        "recordings": [{"id": "recording", "isrcs": ["USABC9500001"]}]
    }
    assert spotify_entry(identifiers)["isrc"] == "USABC9500001"
    api[1].assert_called_once_with("USABC9500001", "access-token")


def test_spotify_uses_recordings_saved_by_acoustid(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response(BytesIO):
        status = 200

    track.write_text(
        CORE + "mediaFileData: [{fpcalcData: {duration: 123, fingerprint: example}}]\n"
    )
    response: dict[str, object] = {
        "status": "ok",
        "results": [
            {
                "id": "match",
                "score": 0.9,
                "recordings": [
                    {"id": "recording", "isrcs": ["USABC9500001"]},
                ],
            }
        ],
    }
    monkeypatch.setattr(
        acoustid,
        "urlopen",
        MagicMock(return_value=Response(json.dumps(response).encode())),
    )
    assert acoustid.run("test-key", specific_file=track)
    assert spotify.run(specific_file=track)
    document = load(track)
    identifiers = entries(document)[0]
    assert identifiers["musicBrainzData"] == {
        "recordings": [{"id": "recording", "isrcs": ["USABC9500001"]}]
    }
    assert spotify_entry(identifiers)["isrc"] == "USABC9500001"
    media = document["mediaFileData"]
    assert spotify.is_list(media) and spotify.is_mapping(media[0])
    acoustid_data = media[0]["acoustidData"]
    assert spotify.is_mapping(acoustid_data) and spotify.is_list(
        acoustid_data["results"]
    )
    assert spotify.is_mapping(acoustid_data["results"][0])
    assert acoustid_data["results"][0]["recordings"] == ["recording"]
    api[1].assert_called_once_with("USABC9500001", "access-token")


def test_dry_run_retains_proposal_and_does_not_touch_source_or_backup(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    backup = track.with_name(track.name + ".bak")
    backup.write_text("existing backup")
    with caplog.at_level(logging.INFO):
        assert spotify.run(specific_file=track, dry_run=True)
    command = shlex.split(capsys.readouterr().out)
    proposal = Path(command[2])
    assert command[:2] == ["meld", str(track)]
    assert (
        f"Diff command: meld {shlex.quote(str(track.resolve()))} {shlex.quote(str(proposal))}"
        in caplog.text
    )
    assert spotify_entry(entries(load(proposal))[0])["trackId"] == "track-id"
    assert track.read_text() == TRACK
    assert backup.read_text() == "existing backup"


def test_offline_needs_no_credentials_and_never_calls_api(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SPOTIFY_API_CLIENT_ID")
    monkeypatch.delenv("SPOTIFY_API_CLIENT_SECRET")
    assert spotify.run(specific_file=track, dry_run=True, offline=True, overwrite=True)
    assert capsys.readouterr().out.splitlines() == [
        spotify.search_url("USABC9500002"),
        spotify.search_url("USABC9500001"),
    ]
    for mock in api:
        mock.assert_not_called()
    assert track.read_text() == TRACK
    cast(MagicMock, spotify_api.time.sleep).assert_not_called()
    assert not list(track.parent.glob("spotify-proposal-*"))
    assert not track.with_name(track.name + ".bak").exists()


def test_nested_isrcs_and_first_result(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        TRACK.replace("        isrc: USABC9500001\n", "        isrc: ''\n")
    )
    second = deepcopy(MATCH)
    second["id"] = "second"
    api[1].return_value = [MATCH, second]
    assert spotify.run(specific_file=track)
    assert spotify_entry(entries(load(track))[0])["trackId"] == "track-id"
    api[1].assert_called_once_with("USABC9500002", "access-token")


def test_musicbrainz_isrcs_are_deduplicated_with_streaming_data() -> None:
    document: dict[str, object] = {
        "trackIdData": {
            "musicBrainzData": {
                "recordings": [
                    {"id": "one", "isrcs": [" us-abc-95-00001 ", "GBBBL9600109"]},
                    {"id": "two", "isrcs": ["USABC9500001", "gb-bbl-96-00109"]},
                ]
            },
            "streamingData": [
                {
                    "streamingService": "apple-music",
                    "trackUrl": "url",
                    "trackId": "one",
                    "apiData": None,
                    "isrc": "USABC9500001",
                }
            ],
        },
        "mediaFileData": [
            {"acoustidData": {"results": [{"recordings": ["one", "two"]}]}}
        ],
    }
    original = deepcopy(document)
    prepared = track_yaml.identifier_entries(document, Path("track.yml"))
    assert [isrc for _, values in prepared for isrc, _ in values] == [
        "USABC9500001",
        "GBBBL9600109",
    ]
    assert document == original


def test_recording_id_without_isrc_is_eligible() -> None:
    recording_id = "7c5063ed-c7c7-4373-90a6-71e59f3bed60"
    entry: dict[str, object] = {
        "musicBrainzData": {"recordings": [{"id": recording_id}]}
    }
    assert track_yaml.identifier_entries({"trackIdData": entry}, Path("track.yml")) == [
        (entry, [])
    ]
    assert track_yaml.recording_ids(entry) == [recording_id]


def test_falls_back_to_next_isrc_after_no_match(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    api[1].side_effect = [[], [MATCH]]
    assert spotify.run(specific_file=track)
    assert api[1].call_count == 2
    assert spotify_entry(entries(load(track))[0])["trackId"] == "track-id"


RECORDING_ID = "7c5063ed-c7c7-4373-90a6-71e59f3bed60"
LABS_TRACK_ID = "4uLU6hMCjMI75M1A2tKUQC"
LABS_RESULT: dict[str, object] = {"spotify_track_ids": [LABS_TRACK_ID]}


def test_listenbrainz_request_returns_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    get = MagicMock()
    get.return_value.json.return_value = [LABS_RESULT]
    monkeypatch.setattr(spotify_api.requests, "get", get)
    result = spotify_api.get_track_by_recording_id(RECORDING_ID)
    assert len(result) == 1
    assert result[0]["id"] == LABS_TRACK_ID
    assert result[0]["api_data"] is None
    assert get.call_args.args == (spotify_api.LABS_URL,)
    assert get.call_args.kwargs["params"] == {"recording_mbid": RECORDING_ID}
    assert get.call_args.kwargs["timeout"] == 30


@pytest.mark.parametrize(
    "payload", [[], [{"spotify_track_ids": []}], [{"spotify_track_ids": None}]]
)
def test_listenbrainz_empty_mapping(
    monkeypatch: pytest.MonkeyPatch, payload: object
) -> None:
    get = MagicMock()
    get.return_value.json.return_value = payload
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify_api.get_track_by_recording_id(RECORDING_ID) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        [None],
        [{"spotify_track_ids": "invalid"}],
        [{"spotify_track_ids": ["bad/id"]}],
        [{"spotify_track_ids": [LABS_TRACK_ID, "bad/id"]}],
    ],
)
def test_listenbrainz_invalid_mapping(
    monkeypatch: pytest.MonkeyPatch, payload: object
) -> None:
    get = MagicMock()
    get.return_value.json.return_value = payload
    monkeypatch.setattr(spotify_api.requests, "get", get)
    with pytest.raises(ValueError):
        spotify_api.get_track_by_recording_id(RECORDING_ID)


@pytest.mark.parametrize("isrc", [None, "USABC9500001"])
def test_listenbrainz_match_avoids_spotify_api(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    isrc: str | None,
) -> None:
    track.write_text(
        CORE
        + f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}, isrcs: {json.dumps([isrc] if isrc else [])}}}]}}}}\n"
    )
    get = MagicMock()
    get.return_value.json.return_value = [LABS_RESULT]
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track)
    assert spotify_entry(entries(load(track))[0]) == {
        "streamingService": "spotify",
        "trackUrl": f"https://open.spotify.com/track/{LABS_TRACK_ID}",
        "trackId": LABS_TRACK_ID,
        "apiData": None,
        "isrc": isrc,
    }
    for mock in api:
        mock.assert_not_called()
    get.assert_called_once()


@pytest.mark.parametrize(
    "failure",
    [None, requests.ConnectionError("unavailable"), ValueError("invalid response")],
)
def test_listenbrainz_no_match_or_error_falls_back_to_spotify(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception | None,
) -> None:
    track.write_text(
        CORE
        + f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}, isrcs: [USABC9500001]}}]}}}}\n"
    )
    lookup = MagicMock(return_value=[], side_effect=failure)
    monkeypatch.setattr(spotify_api, "get_track_by_recording_id", lookup)
    assert spotify.run(specific_file=track)
    lookup.assert_called_once_with(RECORDING_ID)
    api[1].assert_called_once_with("USABC9500001", "access-token")
    assert spotify_entry(entries(load(track))[0])["trackId"] == MATCH["id"]


@pytest.mark.parametrize("has_recording", [False, True])
def test_metadata_search_without_isrc(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    has_recording: bool,
) -> None:
    original = "trackData: {title: Song, artist: Artist}\n"
    if has_recording:
        original += f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    track.write_text(original)
    labs = MagicMock(return_value=[])
    monkeypatch.setattr(spotify_api, "get_track_by_recording_id", labs)
    get = MagicMock()
    get.return_value.status_code = 200
    get.return_value.json.return_value = RAW_API_RESPONSE
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track)
    saved = spotify_entry(entries(load(track))[0])
    assert saved["trackId"] == MATCH["id"]
    assert saved["apiData"] == RAW_API_RESPONSE
    assert saved["isrc"] is None
    assert get.call_args.kwargs["params"] == {
        "q": 'track:"Song" artist:"Artist"',
        "type": "track",
        "limit": "10",
    }
    assert labs.call_count == int(has_recording)
    api[1].assert_not_called()


@pytest.mark.parametrize("successful_tier", [1, 2, 3])
def test_metadata_search_tries_tiers_until_a_match(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    successful_tier: int,
) -> None:
    original = 'trackData: {title: "Song [2011 Remaster]", artist: "Artist feat. Guest", album: "Album"}\n'
    track.write_text(original)
    search = MagicMock(side_effect=[[]] * (successful_tier - 1) + [[MATCH]])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_file=track)
    queries = [
        'track:"Song" artist:"Artist" album:"Album"',
        'track:"Song" artist:"Artist"',
        "Song Artist",
    ]
    assert search.call_args_list == [
        call(query, "access-token") for query in queries[:successful_tier]
    ]
    assert spotify_entry(entries(load(track))[0])["trackId"] == MATCH["id"]
    assert track.with_name(track.name + ".bak").read_text() == original
    api[1].assert_not_called()


def test_metadata_http_tiers_include_limit_and_keep_last_response(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track.write_text(
        "trackData: {title: Song, artist: Artist, album: 'Album - Remastered 2020'}\n"
    )
    empty_response = MagicMock(status_code=200)
    empty_response.json.return_value = {"tracks": {"items": []}}
    matched_response = MagicMock(status_code=200)
    matched_response.json.return_value = RAW_API_RESPONSE
    get = MagicMock(side_effect=[empty_response, empty_response, matched_response])
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track)
    assert [request.kwargs["params"] for request in get.call_args_list] == [
        {"q": query, "type": "track", "limit": "10"}
        for query in (
            'track:"Song" artist:"Artist" album:"Album"',
            'track:"Song" artist:"Artist"',
            "Song Artist",
        )
    ]
    assert spotify_entry(entries(load(track))[0])["apiData"] == RAW_API_RESPONSE
    api[1].assert_not_called()


@pytest.mark.parametrize("album", [None, "", "  ", 12])
def test_metadata_queries_skip_album_tier_without_album(album: object) -> None:
    assert spotify.metadata_search_queries(
        {"title": "Song", "artist": "Artist", "album": album}
    ) == ['track:"Song" artist:"Artist"', "Song Artist"]


def test_metadata_queries_quote_tags_and_keep_keyword_tier_unquoted() -> None:
    assert spotify.metadata_search_queries(
        {"title": 'Song "Title"', "artist": 'Artist "Name"'}
    ) == [
        'track:"Song \\"Title\\"" artist:"Artist \\"Name\\""',
        "Song Title Artist Name",
    ]


def test_metadata_tier_failure_stops_fallback_without_writing(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "trackData: {title: Song, artist: Artist, album: Album}\n"
    track.write_text(original)
    search = MagicMock(side_effect=[[], spotify_api.SpotifyHTTPError(403)])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert not spotify.run(specific_file=track)
    assert search.call_args_list == [
        call('track:"Song" artist:"Artist" album:"Album"', "access-token"),
        call('track:"Song" artist:"Artist"', "access-token"),
    ]
    assert track.read_text() == original
    assert not track.with_name(track.name + ".bak").exists()
    api[1].assert_not_called()


def test_offline_metadata_previews_all_album_tiers(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    track.write_text("trackData: {title: Song, artist: Artist, album: Album}\n")
    get = MagicMock()
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track, dry_run=True, offline=True)
    assert capsys.readouterr().out.splitlines() == [
        f"{spotify_api.SEARCH_URL}?q=track%3A%22Song%22+artist%3A%22Artist%22+album%3A%22Album%22&type=track&limit=10",
        f"{spotify_api.SEARCH_URL}?q=track%3A%22Song%22+artist%3A%22Artist%22&type=track&limit=10",
        f"{spotify_api.SEARCH_URL}?q=Song+Artist&type=track&limit=10",
    ]
    get.assert_not_called()
    for mock in api:
        mock.assert_not_called()


def test_metadata_tiers_cache_empty_and_successful_results_across_files(
    tmp_path: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = tmp_path / "01 - First.yml"
    second = tmp_path / "02 - Second.yml"
    for path in (first, second):
        path.write_text("trackData: {title: Song, artist: Artist, album: Album}\n")
    search = MagicMock(side_effect=[[], [MATCH]])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_dir=tmp_path)
    assert search.call_args_list == [
        call('track:"Song" artist:"Artist" album:"Album"', "access-token"),
        call('track:"Song" artist:"Artist"', "access-token"),
    ]
    for path in (first, second):
        assert spotify_entry(entries(load(path))[0])["trackId"] == MATCH["id"]
    api[1].assert_not_called()


@pytest.mark.parametrize(
    ("title", "artist", "query"),
    [
        (
            "  Song   [2011 Remaster]  ",
            "  The   Artist  ",
            'track:"Song" artist:"The Artist"',
        ),
        ("Song - Remastered 2020", "Artist", 'track:"Song" artist:"Artist"'),
        ("Song ( 2011 REMASTERED )", "Artist", 'track:"Song" artist:"Artist"'),
        ("Song \u2013 Remastered", "Artist", 'track:"Song" artist:"Artist"'),
        (
            "Cafe\u0301\u00a0  Song",
            "Beyonce\u0301",
            'track:"Caf\u00e9 Song" artist:"Beyonc\u00e9"',
        ),
        ("(Remastered)", "Artist", 'track:"(Remastered)" artist:"Artist"'),
        (
            "Song (2011 Live Remaster)",
            "Artist",
            'track:"Song (2011 Live Remaster)" artist:"Artist"',
        ),
        (
            "Song (Live Remix)",
            "Artist feat. Guest",
            'track:"Song (Live Remix)" artist:"Artist"',
        ),
    ],
)
def test_metadata_query_normalizes_tags_without_changing_yaml(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    title: str,
    artist: str,
    query: str,
) -> None:
    original = (
        f"trackData: {{title: {json.dumps(title)}, artist: {json.dumps(artist)}}}\n"
    )
    track.write_text(original)
    search = MagicMock(return_value=[MATCH])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_file=track)
    search.assert_called_once_with(query, "access-token")
    document = load(track)
    assert document["trackData"] == {"title": title, "artist": artist}
    assert track.with_name(track.name + ".bak").read_text() == original
    api[1].assert_not_called()


def test_offline_metadata_query_uses_normalized_tags(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = (
        'trackData: {title: " Song  [2020 Remaster] ", artist: " The   Artist "}\n'
    )
    track.write_text(original)
    assert spotify.run(specific_file=track, dry_run=True, offline=True)
    assert capsys.readouterr().out.splitlines() == [
        f"{spotify_api.SEARCH_URL}?q=track%3A%22Song%22+artist%3A%22The+Artist%22&type=track&limit=10",
        f"{spotify_api.SEARCH_URL}?q=Song+The+Artist&type=track&limit=10",
    ]
    assert track.read_text() == original
    for mock in api:
        mock.assert_not_called()


def test_metadata_search_is_not_used_when_isrcs_exist(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track.write_text(
        TRACK.replace("  title: Song\n", "  title: Song\n  artist: Artist\n")
    )
    api[1].return_value = []
    metadata = MagicMock()
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", metadata)
    original = track.read_text()
    assert spotify.run(specific_file=track)
    assert api[1].call_count == 2
    metadata.assert_not_called()
    assert track.read_text() == original


def test_listenbrainz_match_skips_metadata_search(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track.write_text(
        f"trackData: {{title: Song, artist: Artist}}\ntrackIdData: "
        f"{{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    )
    match: spotify_api.SpotifyTrack = {
        "name": "",
        "id": LABS_TRACK_ID,
        "external_urls": {"spotify": f"https://open.spotify.com/track/{LABS_TRACK_ID}"},
        "api_data": None,
    }
    monkeypatch.setattr(
        spotify_api, "get_track_by_recording_id", MagicMock(return_value=[match])
    )
    metadata = MagicMock()
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", metadata)
    assert spotify.run(specific_file=track)
    metadata.assert_not_called()
    for mock in api:
        mock.assert_not_called()


@pytest.mark.parametrize(
    "metadata", ["title: Song", "artist: Artist", "title: '', artist: Artist"]
)
def test_metadata_search_requires_title_and_artist(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    metadata: str,
) -> None:
    original = f"trackData: {{{metadata}}}\n"
    track.write_text(original)
    search = MagicMock()
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_file=track)
    search.assert_not_called()
    assert track.read_text() == original
    api[0].assert_not_called()


def test_metadata_search_no_match_leaves_file_unchanged(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "trackData: {title: Song, artist: Artist}\n"
    track.write_text(original)
    search = MagicMock(return_value=[])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_file=track)
    assert search.call_args_list == [
        call('track:"Song" artist:"Artist"', "access-token"),
        call("Song Artist", "access-token"),
    ]
    assert track.read_text() == original
    assert not track.with_name(track.name + ".bak").exists()
    api[1].assert_not_called()


def test_metadata_offline_prints_search_url_without_requests(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    track.write_text("trackData: {title: 'Song & Dance', artist: 'The Artist'}\n")
    monkeypatch.delenv("SPOTIFY_API_CLIENT_ID")
    monkeypatch.delenv("SPOTIFY_API_CLIENT_SECRET")
    get = MagicMock()
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track, dry_run=True, offline=True)
    assert capsys.readouterr().out.splitlines() == [
        f"{spotify_api.SEARCH_URL}?q=track%3A%22Song+%26+Dance%22+artist%3A%22The+Artist%22&type=track&limit=10",
        f"{spotify_api.SEARCH_URL}?q=Song+%26+Dance+The+Artist&type=track&limit=10",
    ]
    get.assert_not_called()
    for mock in api:
        mock.assert_not_called()


def test_metadata_lookup_retries_and_caches(
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search = MagicMock(side_effect=[spotify_api.SpotifyHTTPError(401), [MATCH]])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    client = spotify_api.SpotifyClient("client", "secret", spotify_api.MIN_SLEEP)
    assert client.lookup_metadata("track:Song artist:Artist") == [MATCH]
    assert client.lookup_metadata("track:Song artist:Artist") == [MATCH]
    assert search.call_count == 2
    assert api[0].call_count == 2
    api[1].assert_not_called()


def test_metadata_lookup_failure_does_not_write(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "trackData: {title: Song, artist: Artist}\n"
    track.write_text(original)
    search = MagicMock(side_effect=requests.Timeout("timeout"))
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert not spotify.run(specific_file=track)
    assert search.call_count == spotify_api.MAX_ATTEMPTS
    assert track.read_text() == original
    assert not track.with_name(track.name + ".bak").exists()
    api[1].assert_not_called()


@pytest.mark.parametrize("force", [False, True])
def test_metadata_lookup_respects_existing_spotify_entry(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    force: bool,
) -> None:
    original = (
        "trackData: {title: Song, artist: Artist}\ntrackIdData:\n  streamingData:\n"
        "    - {streamingService: spotify, trackId: old, trackUrl: old-url, apiData: null}\n"
    )
    track.write_text(original)
    search = MagicMock(return_value=[MATCH])
    monkeypatch.setattr(spotify_api, "get_track_by_metadata", search)
    assert spotify.run(specific_file=track, force=force)
    if force:
        search.assert_called_once()
        assert spotify_entry(entries(load(track))[0])["trackId"] == MATCH["id"]
        assert track.with_name(track.name + ".bak").read_text() == original
    else:
        search.assert_not_called()
        assert track.read_text() == original
        api[0].assert_not_called()
    api[1].assert_not_called()


def test_listenbrainz_creates_entries_for_all_spotify_ids(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_id = "068MfdXLaZoUOI8j1riVlj"
    track.write_text(
        CORE
        + f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    )
    get = MagicMock()
    get.return_value.json.return_value = [
        {"spotify_track_ids": [LABS_TRACK_ID, second_id, LABS_TRACK_ID]}
    ]
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track)
    streaming = entries(load(track))[0]["streamingData"]
    assert spotify.is_list(streaming)
    assert streaming == [
        {
            "streamingService": "spotify",
            "trackUrl": f"https://open.spotify.com/track/{track_id}",
            "trackId": track_id,
            "apiData": None,
            "isrc": None,
        }
        for track_id in (LABS_TRACK_ID, second_id)
    ]
    for mock in api:
        mock.assert_not_called()


def test_listenbrainz_force_updates_by_track_id_without_duplicates(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_id = "068MfdXLaZoUOI8j1riVlj"
    track.write_text(
        CORE
        + f"trackIdData:\n  musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}\n"
        + "  streamingData:\n"
        + f"    - {{streamingService: spotify, trackId: {LABS_TRACK_ID}, "
        + f"trackUrl: 'https://open.spotify.com/track/{LABS_TRACK_ID}', apiData: {{old: data}}}}\n"
        + "    - {streamingService: apple-music, trackId: apple, trackUrl: apple-url, apiData: null}\n"
    )
    get = MagicMock()
    get.return_value.json.return_value = [
        {"spotify_track_ids": [LABS_TRACK_ID, second_id]}
    ]
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track, force=True)
    first_result = track.read_text()
    streaming = entries(load(track))[0]["streamingData"]
    assert spotify.is_list(streaming)
    assert len(streaming) == 3
    assert spotify.is_mapping(streaming[0]) and streaming[0]["apiData"] is None
    assert spotify.is_mapping(streaming[1]) and streaming[1]["trackId"] == "apple"
    assert spotify.is_mapping(streaming[2]) and streaming[2]["trackId"] == second_id
    assert spotify.run(specific_file=track, force=True)
    assert track.read_text() == first_result
    for mock in api:
        mock.assert_not_called()


def test_offline_recording_id_prints_labs_url_without_requests(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    track.write_text(
        CORE
        + f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    )
    get = MagicMock()
    monkeypatch.setattr(spotify_api.requests, "get", get)
    assert spotify.run(specific_file=track, dry_run=True, offline=True)
    assert capsys.readouterr().out.splitlines() == [spotify_api.labs_url(RECORDING_ID)]
    get.assert_not_called()
    for mock in api:
        mock.assert_not_called()


def test_listenbrainz_tries_next_recording_and_caches_results(
    track: Path,
    api: tuple[MagicMock, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    second_id = "fa7d93bb-6c8c-4c79-858f-e3f70ddf1783"
    track.write_text(
        CORE
        + f"trackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}, "
        f"{{id: {second_id}, isrcs: [USABC9500002]}}]}}}}\n"
    )
    match: spotify_api.SpotifyTrack = {
        "name": "",
        "id": LABS_TRACK_ID,
        "external_urls": {"spotify": f"https://open.spotify.com/track/{LABS_TRACK_ID}"},
        "api_data": None,
    }
    lookup = MagicMock(side_effect=[[], [match]])
    monkeypatch.setattr(spotify_api, "get_track_by_recording_id", lookup)
    client = spotify_api.SpotifyClient("client", "secret", spotify_api.MIN_SLEEP)
    assert client.lookup_recording(RECORDING_ID) == []
    assert client.lookup_recording(RECORDING_ID) == []
    assert client.lookup_recording(second_id) == [match]
    assert client.lookup_recording(second_id) == [match]
    assert lookup.call_count == 2
    lookup.reset_mock(side_effect=True)
    lookup.side_effect = [[], [match]]
    assert spotify.run(specific_file=track)
    assert lookup.call_args_list == [call(RECORDING_ID), call(second_id)]
    assert spotify_entry(entries(load(track))[0])["isrc"] == "USABC9500002"
    for mock in api:
        mock.assert_not_called()


@pytest.mark.parametrize("streaming_isrcs", [True, False])
def test_deduplicates_normalized_isrcs_before_lookup(
    track: Path, api: tuple[MagicMock, MagicMock], streaming_isrcs: bool
) -> None:
    streaming = (
        "trackIdData:\n"
        "  streamingData:\n"
        "    - {streamingService: apple-music, trackUrl: url, trackId: one, apiData: null, isrc: ' us-abc-95-00001 '}\n"
        "    - {streamingService: deezer, trackUrl: url, trackId: two, apiData: null, isrc: USABC9500001}\n"
    )
    track.write_text(
        CORE
        + (streaming if streaming_isrcs else "")
        + "mediaFileData:\n"
        + "  - acoustidData:\n"
        + "      results:\n"
        + "        - recordings:\n"
        + "            - {isrcs: [USABC9500001, USABC9500001, ' us-abc-95-00001 ']}\n"
        + "            - {isrcs: [GBBBL9600109, ' gb-bbl-96-00109 ']}\n"
        + "        - recordings: [{isrcs: [USABC9500001, GBBBL9600109]}]\n"
        + "  - acoustidData:\n"
        + "      results: [{recordings: [{isrcs: [USABC9500001, GBBBL9600109]}]}]\n"
    )
    original = track.read_text()
    prepared = track_yaml.identifier_entries(load(track), track)
    assert len(prepared) == 1
    assert [isrc for _, isrcs in prepared for isrc, _ in isrcs] == [
        "USABC9500001",
        "GBBBL9600109",
    ]
    for mock in api:
        mock.assert_not_called()

    api[1].return_value = []
    assert spotify.run(specific_file=track)

    assert [call.args[0] for call in api[1].call_args_list] == [
        "USABC9500001",
        "GBBBL9600109",
    ]
    assert track.read_text() == original


@pytest.mark.parametrize("sleep", [spotify.MIN_SLEEP, 2.5])
@pytest.mark.parametrize("last_isrc_matches", [True, False])
def test_empty_search_responses_try_remaining_isrcs_with_delay(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    sleep: float,
    last_isrc_matches: bool,
) -> None:
    track.write_text(
        TRACK.replace(
            "[USABC9500001, USABC9500002]",
            "[AUSABC9500001, GBBBL9600109, USABC9500001]",
        )
    )
    original = track.read_text()
    empty_response: dict[str, object] = {"tracks": {"total": 0, "items": []}}
    response = MagicMock()
    response.status_code = 200
    response.json.side_effect = [
        empty_response,
        empty_response,
        RAW_API_RESPONSE if last_isrc_matches else empty_response,
    ]
    now = 100.0
    request_times: list[float] = []

    def wait(seconds: float) -> None:
        nonlocal now
        now += seconds

    def get(*_args: object, **_kwargs: object) -> MagicMock:
        request_times.append(now)
        return response

    search = MagicMock(side_effect=get)
    monkeypatch.setattr(
        spotify_api, "get_access_token", MagicMock(return_value="access-token")
    )
    monkeypatch.setattr(spotify_api.requests, "get", search)
    monkeypatch.setattr(spotify_api.time, "monotonic", lambda: now)
    monkeypatch.setattr(spotify_api.time, "sleep", wait)

    with caplog.at_level(logging.INFO):
        assert spotify.run(specific_file=track, sleep=sleep)

    assert [call.kwargs["params"]["q"] for call in search.call_args_list] == [
        "isrc:USABC9500001",
        "isrc:GBBBL9600109",
        "isrc:AUSABC9500001",
    ]
    assert [
        later - earlier for earlier, later in zip(request_times, request_times[1:])
    ] == (pytest.approx([sleep, sleep]))
    assert (
        "No Spotify match for GBBBL9600109; 1 ISRC(s) remaining to try" in caplog.text
    )
    if last_isrc_matches:
        assert spotify_entry(entries(load(track))[0])["isrc"] == "AUSABC9500001"
    else:
        assert track.read_text() == original
        assert not track.with_name(track.name + ".bak").exists()
        assert (
            "No Spotify match for AUSABC9500001; 0 ISRC(s) remaining to try"
            in caplog.text
        )


def test_isrc_lookup_prefers_us_codes_before_aus_codes(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        TRACK.replace(
            "        isrc: USABC9500001\n", "        isrc: AUSABC9500001\n"
        ).replace(
            "[USABC9500001, USABC9500002]",
            "[AUSABC9500001, USABC9500001]",
        )
    )
    api[1].side_effect = [[], [MATCH]]

    assert spotify.run(specific_file=track)

    api[1].assert_has_calls(
        [
            call("USABC9500001", "access-token"),
            call("AUSABC9500001", "access-token"),
        ]
    )


def test_existing_complete_entry_skips_unless_forced(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    assert spotify.run(specific_file=track)
    original = track.read_text()
    api[1].reset_mock()
    assert spotify.run(specific_file=track, overwrite=True)
    api[1].assert_not_called()
    assert track.read_text() == original
    assert spotify.run(specific_file=track, force=True)
    assert track.read_text() == original
    assert track.with_name(track.name + ".bak").read_text() == TRACK
    assert spotify.run(specific_file=track, force=True, overwrite=True)
    assert track.with_name(track.name + ".bak").read_text() == original


@pytest.mark.parametrize("existing", ["track-id", "conflict"])
def test_incomplete_entries_preserve_existing_values_unless_forced(
    track: Path, api: tuple[MagicMock, MagicMock], existing: str
) -> None:
    track.write_text(
        TRACK.replace(
            "        isrc: USABC9500001\n",
            "        isrc: USABC9500001\n"
            "      - streamingService: spotify\n"
            "        trackUrl: existing-url\n"
            f"        trackId: {existing}\n"
            "        apiData: null\n"
            "        isrc: USABC9500001\n",
        )
    )
    original = track.read_text()
    assert spotify.run(specific_file=track)
    if existing == "conflict":
        assert track.read_text() == original
        assert spotify.run(specific_file=track, force=True)
        expected_url = MATCH["external_urls"]["spotify"]
    else:
        expected_url = "existing-url"
    assert spotify_entry(entries(load(track))[0])["trackUrl"] == expected_url


@pytest.mark.parametrize("source", ["isrc: ''", "isrc: null"])
def test_no_isrc_means_no_write(
    track: Path, api: tuple[MagicMock, MagicMock], source: str
) -> None:
    track.write_text(
        CORE
        + "trackIdData:\n  streamingData:\n      - streamingService: spotify\n"
        + "        trackUrl: https://open.spotify.com/track/old\n"
        + "        trackId: old\n        apiData: null\n        "
        + source
        + "\n"
    )
    original = track.read_text()
    assert spotify.run(specific_file=track, overwrite=True)
    assert track.read_text() == original
    api[1].assert_not_called()


def test_no_match_does_not_clear_existing_fields(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        TRACK.replace(
            "        isrc: USABC9500001\n",
            "        isrc: USABC9500001\n"
            "      - streamingService: spotify\n"
            "        trackUrl: existing-url\n"
            "        trackId: existing\n"
            "        apiData: null\n"
            "        isrc: USABC9500001\n",
        )
    )
    original = track.read_text()
    api[1].return_value = []
    assert spotify.run(specific_file=track, force=True, overwrite=True)
    assert track.read_text() == original
    assert not track.with_name(track.name + ".bak").exists()


def test_collection_discovery_count_and_cache(
    tmp_path: Path, api: tuple[MagicMock, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    library = tmp_path / "library"
    data.mkdir()
    library.mkdir()
    (data / "Music").symlink_to(library, target_is_directory=True)
    (library / "artist.yml").write_text(TRACK)
    (library / "files.yml").write_text(TRACK)
    (library / "not-track.yml").write_text("something: else\n")
    first = library / "01.yml"
    second = library / "02.yaml"
    first.write_text(TRACK)
    second.write_text(TRACK)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    assert spotify.run(count=1)
    assert (
        sum("streamingService: spotify" in path.read_text() for path in (first, second))
        == 1
    )
    assert spotify.run()
    assert all(
        "streamingService: spotify" in path.read_text() for path in (first, second)
    )
    assert (library / "artist.yml").read_text() == TRACK
    api[1].reset_mock()
    assert spotify.run(specific_dir=library, force=True)
    api[1].assert_called_once()


def test_count_zero_does_not_authenticate(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    assert spotify.run(specific_file=track, count=0)
    api[0].assert_not_called()
    api[1].assert_not_called()


def test_retries_and_failure_cache(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        TRACK.replace(
            "mediaFileData:\n",
            "      - {streamingService: deezer, trackUrl: url, trackId: id, apiData: null, isrc: USABC9500001}\n"
            "mediaFileData:\n",
        )
    )
    api[1].side_effect = requests.ConnectionError("network unavailable")
    assert not spotify.run(specific_file=track)
    assert api[1].call_count == spotify_api.MAX_ATTEMPTS * 2
    assert not track.with_name(track.name + ".bak").exists()


def test_scalar_track_id_data_uses_first_successful_isrc(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        CORE
        + "trackIdData:\n"
        + "  streamingData:\n"
        + "    - {streamingService: apple-music, trackUrl: url, trackId: one, apiData: null, isrc: USABC9500001}\n"
        + "    - {streamingService: deezer, trackUrl: url, trackId: two, apiData: null, isrc: USABC9500002}\n"
    )
    api[1].side_effect = [[], [MATCH]]
    assert spotify.run(specific_file=track)
    identifiers = entries(load(track))
    assert spotify_entry(identifiers[0])["trackId"] == "track-id"
    api[1].assert_has_calls(
        [
            call("USABC9500002", "access-token"),
            call("USABC9500001", "access-token"),
        ]
    )


@pytest.mark.parametrize("status", [401, 429, 503])
def test_http_retry_refresh_and_backoff(
    api: tuple[MagicMock, MagicMock], monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr(spotify_api.time, "monotonic", lambda: 100.0)
    api[1].side_effect = [spotify_api.SpotifyHTTPError(status, 8), [MATCH]]
    client = spotify_api.SpotifyClient(
        "client-credential", "secret-credential", spotify_api.MIN_SLEEP
    )
    assert client.lookup("USABC9500001") == [MATCH]
    assert api[0].call_count == (2 if status == 401 else 1)
    delays = [
        call.args[0] for call in cast(MagicMock, spotify_api.time.sleep).call_args_list
    ]
    assert max(delays) >= (8 if status == 429 else spotify.MIN_SLEEP)
    if status == 503:
        assert max(delays) >= spotify.MIN_SLEEP + 0.5
        assert client.extra_sleep == 0.4
    assert client.lookup("USABC9500001") == [MATCH]
    assert api[1].call_count == 2


def test_authentication_retries(api: tuple[MagicMock, MagicMock]) -> None:
    api[0].side_effect = [requests.Timeout("timeout"), "access-token"]
    assert spotify_api.SpotifyClient(
        "client-credential", "secret-credential", spotify_api.MIN_SLEEP
    ).lookup("USABC9500001")
    assert api[0].call_count == 2


def test_permanent_http_error_is_not_retried(api: tuple[MagicMock, MagicMock]) -> None:
    api[1].side_effect = spotify_api.SpotifyHTTPError(403)
    with pytest.raises(ValueError, match="Giving up"):
        spotify_api.SpotifyClient(
            "client-credential", "secret-credential", spotify_api.MIN_SLEEP
        ).lookup("USABC9500001")
    api[1].assert_called_once()


def test_concurrent_edit_is_not_overwritten(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    def edit(*args: object) -> list[spotify_api.SpotifyTrack]:
        track.write_text(TRACK + "concurrent: change\n")
        return [MATCH]

    api[1].side_effect = edit
    assert not spotify.run(specific_file=track)
    assert track.read_text() == TRACK + "concurrent: change\n"
    assert not track.with_name(track.name + ".bak").exists()


def test_malformed_yaml_is_not_restored_or_repaired(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    backup = track.with_name(track.name + ".bak")
    backup.write_text(TRACK)
    track.write_text("trackData: *undefined\n")
    assert not spotify.run(specific_file=track)
    assert track.read_text() == "trackData: *undefined\n"
    assert backup.read_text() == TRACK
    api[1].assert_not_called()


@pytest.mark.parametrize(
    "content",
    [
        "trackData: []\n",
        CORE + "trackIdData: []\n",
        CORE + "trackIdData: invalid\n",
        CORE + "trackIdData: {unknownId: value}\n",
        CORE
        + "trackIdData: {streamingData: [{streamingService: spotify, trackUrl: 12}]}\n",
        CORE
        + "mediaFileData: [{acoustidData: {results: [{recordings: [{isrcs: wrong}]}]}}]\n",
    ],
)
def test_invalid_track_schema_fails_without_writes(
    track: Path, api: tuple[MagicMock, MagicMock], content: str
) -> None:
    track.write_text(content)
    assert not spotify.run(specific_file=track)
    assert track.read_text() == content
    api[1].assert_not_called()


class RunOptions(TypedDict, total=False):
    count: int
    sleep: float
    offline: bool


INVALID_OPTIONS: list[RunOptions] = [
    {"count": -1},
    {"sleep": 0},
    {"sleep": float("nan")},
    {"sleep": float("inf")},
    {"offline": True},
]


@pytest.mark.parametrize("kwargs", INVALID_OPTIONS)
def test_invalid_options(kwargs: RunOptions) -> None:
    with pytest.raises(ValueError):
        spotify.run(**kwargs)


def test_missing_credentials(track: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SPOTIFY_API_CLIENT_SECRET")
    with pytest.raises(ValueError, match="SPOTIFY_API_CLIENT_SECRET"):
        spotify.run(specific_file=track)


@pytest.mark.parametrize(
    "args",
    [["--offline"], ["--count", "-1"], ["--sleep", "0"], ["--file", "a", "--dir", "b"]],
)
def test_cli_rejects_invalid_options(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["spotify", *args])
    with pytest.raises(SystemExit) as error:
        spotify.main()
    assert error.value.code == 2


def test_main_exit_status(
    track: Path, api: tuple[MagicMock, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["spotify", "--file", str(track)])
    assert spotify.main() == 0
    api[1].side_effect = ValueError("unavailable")
    monkeypatch.setattr(sys, "argv", ["spotify", "--file", str(track), "--force"])
    assert spotify.main() == 1


def test_authentication_body_and_secrets_are_not_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {"access_token": "private-token"}
    monkeypatch.setattr(spotify_api.requests, "post", post)
    with caplog.at_level(logging.INFO):
        assert (
            spotify_api.get_access_token("private-client", "private-secret")
            == "private-token"
        )
    assert not any(
        secret in caplog.text
        for secret in ("private-client", "private-secret", "private-token")
    )


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 503])
def test_search_http_errors_are_not_successful_empty_results(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    response = requests.Response()
    response.status_code = status
    response._content = b'{"error": "failed"}'
    response.headers["Retry-After"] = "7"
    monkeypatch.setattr(spotify_api.requests, "get", MagicMock(return_value=response))
    with pytest.raises(spotify_api.SpotifyHTTPError) as error:
        spotify_api.get_track_by_isrc("USABC9500001", "access-token")
    assert error.value.status == status
    assert error.value.retry_after == (7 if status == 429 else 0)


def test_request_errors_redact_credentials(
    track: Path, api: tuple[MagicMock, MagicMock], caplog: pytest.LogCaptureFixture
) -> None:
    api[1].side_effect = requests.ConnectionError(
        "client-credential secret-credential access-token"
    )
    with caplog.at_level(logging.INFO):
        assert not spotify.run(specific_file=track)
    assert not any(
        secret in caplog.text
        for secret in ("client-credential", "secret-credential", "access-token")
    )


def test_real_request_flow(
    track: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    post = MagicMock()
    post.return_value.status_code = 200
    post.return_value.json.return_value = {
        "access_token": "private-token",
        "expires_in": 3600,
    }
    get = MagicMock()
    get.return_value.status_code = 200
    get.return_value.json.return_value = RAW_API_RESPONSE
    monkeypatch.setattr(spotify_api.requests, "post", post)
    monkeypatch.setattr(spotify_api.requests, "get", get)
    with caplog.at_level(logging.INFO):
        assert spotify.run(specific_file=track)
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer private-token"
    assert spotify_entry(entries(load(track))[0])["trackId"] == "track-id"
    assert "private-token" not in caplog.text
    assert "client-credential" not in caplog.text
    assert "secret-credential" not in caplog.text
    assert "Spotify raw response JSON" in caplog.text


def test_normalizes_query_without_changing_isrcs(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        CORE
        + "trackIdData:\n  streamingData:\n      - {streamingService: apple-music, trackUrl: url, trackId: id, apiData: null, isrc: ' us-abc-95-00001 '}\n"
    )
    assert spotify.run(specific_file=track)
    api[1].assert_called_once_with("USABC9500001", "access-token")
    assert spotify_entry(entries(load(track))[0])["isrc"] == " us-abc-95-00001 "


def test_yaml_aliases_cannot_change_unrelated_fields(
    track: Path, api: tuple[MagicMock, MagicMock]
) -> None:
    track.write_text(
        CORE + "customIdentifiers: &identifiers\n  streamingData: &entries\n"
        "      - {streamingService: apple-music, trackUrl: url, trackId: id, apiData: null, isrc: USABC9500001}\n"
        "customEntry: *entries\ntrackIdData: *identifiers\n"
    )
    before = load(track)
    assert spotify.run(specific_file=track)
    after = load(track)
    assert after["customIdentifiers"] == before["customIdentifiers"]
    assert after["customEntry"] == before["customEntry"]
    assert spotify_entry(entries(after)[0])["trackId"] == "track-id"


def test_empty_results_are_cached(api: tuple[MagicMock, MagicMock]) -> None:
    api[1].return_value = []
    client = spotify_api.SpotifyClient(
        "client-credential", "secret-credential", spotify_api.MIN_SLEEP
    )
    assert client.lookup("USABC9500001") == []
    assert client.lookup("USABC9500001") == []
    api[1].assert_called_once()


@pytest.mark.parametrize("header", ["NaN", "inf", "-1", "invalid"])
def test_invalid_retry_after_is_logged(
    header: str, caplog: pytest.LogCaptureFixture
) -> None:
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = header
    assert spotify_api.retry_after_seconds(response) == 0
    assert "Invalid Spotify Retry-After" in caplog.text


def test_interrupted_track_has_no_partial_write(
    track: Path, api: tuple[MagicMock, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    original = (
        CORE + "trackIdData:\n"
        "  streamingData:\n"
        "    - {streamingService: apple-music, trackUrl: url, trackId: one, apiData: null, isrc: USABC9500001}\n"
        "    - {streamingService: deezer, trackUrl: url, trackId: two, apiData: null, isrc: USABC9500002}\n"
    )
    track.write_text(original)
    api[1].side_effect = [[], KeyboardInterrupt()]
    monkeypatch.setattr(sys, "argv", ["spotify", "--file", str(track)])
    assert spotify.main() == 130
    assert track.read_text() == original
    assert not track.with_name(track.name + ".bak").exists()


def test_backup_failure_preserves_source(
    track: Path, api: tuple[MagicMock, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "mediascripts.track.track_yaml.track_yaml_common.shutil.copy2",
        MagicMock(side_effect=OSError("backup failed")),
    )
    assert not spotify.run(specific_file=track)
    assert track.read_text() == TRACK
    assert not list(track.parent.glob(".*.tmp"))
