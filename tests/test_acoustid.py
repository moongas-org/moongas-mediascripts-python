import json
import logging
import shlex
import sys
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Protocol, cast
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote_plus, urlsplit
from urllib.request import Request

import pytest

from mediascripts.common.yaml import create_yaml
from mediascripts.acoustid import acoustid
from mediascripts.acoustid.recording_yaml import is_list, is_mapping


class YamlLoader(Protocol):
    def load(self, stream: str) -> object: ...


def load_document(text: str) -> dict[str, object]:
    document = cast(YamlLoader, create_yaml(typ="safe")).load(text)
    assert is_mapping(document)
    return document


def media_entries(document: dict[str, object]) -> list[dict[str, object]]:
    entries = document["mediaFileData"]
    assert is_list(entries)
    result: list[dict[str, object]] = []
    for entry in entries:
        assert is_mapping(entry)
        result.append(entry)
    return result


KEY = "private+key/with spaces"
CORE = "# preserve me\ntrackData:\n  title: Track\n  artist: Artist\n"
FINGERPRINT = "mediaFileData:\n  - path: /music/existing.flac\n    fpcalcData:\n      duration: 203.75\n      fingerprint: AQADtE-example\n"
RESULT: dict[str, object] = {
    "status": "ok",
    "results": [
        {
            "id": "match-1",
            "score": 0.9,
            "recordings": [
                {"id": "recording-1", "isrcs": ["USSM18500120", "GBARL8500001"]},
                {"id": "recording-2", "isrcs": []},
            ],
        },
        {
            "id": "match-2",
            "score": 0.8,
            "recordings": [{"id": "recording-1", "isrcs": ["USSM18500120"]}],
        },
    ],
}
SAVED_RESULT: dict[str, object] = {
    "status": "ok",
    "results": [
        {"id": "match-1", "score": 0.9, "recordings": ["recording-1", "recording-2"]},
        {"id": "match-2", "score": 0.8, "recordings": ["recording-1"]},
    ],
}
SAVED_RECORDINGS: list[dict[str, object]] = [
    {"id": "recording-1", "isrcs": ["USSM18500120", "GBARL8500001"]},
    {"id": "recording-2", "isrcs": []},
]


def current_track() -> str:
    return (
        CORE
        + "trackIdData: "
        + json.dumps({"musicBrainzData": {"recordings": SAVED_RECORDINGS}})
        + "\n"
        + FINGERPRINT
        + "    acoustidData: "
        + json.dumps(SAVED_RESULT)
        + "\n"
    )


class HttpResponse(BytesIO):
    status = 200


def respond(*_args: object, **_kwargs: object) -> HttpResponse:
    return HttpResponse(json.dumps(RESULT).encode())


@pytest.fixture(autouse=True)
def isolate_proposals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    create_directory = acoustid.tempfile.mkdtemp

    def make_directory(*, prefix: str, dir: str) -> str:
        assert dir == "/tmp"
        return create_directory(prefix=prefix, dir=tmp_path)

    monkeypatch.setattr(acoustid.tempfile, "mkdtemp", make_directory)


@pytest.fixture
def track(tmp_path: Path) -> Path:
    path = tmp_path / "01 - Track.yml"
    path.write_text(CORE + FINGERPRINT)
    path.chmod(0o640)
    return path


@pytest.fixture
def http_mock(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(return_value=HttpResponse(json.dumps(RESULT).encode()))
    monkeypatch.setattr(acoustid, "urlopen", mock)
    monkeypatch.setattr(acoustid.time, "sleep", MagicMock())
    return mock


@pytest.mark.parametrize("dry_run", [False, True])
def test_lookup_saves_full_response_or_leaves_dry_run_untouched(
    track: Path,
    http_mock: MagicMock,
    dry_run: bool,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = track.read_bytes()
    with caplog.at_level(logging.INFO, logger=acoustid.__name__):
        assert acoustid.run(KEY, specific_file=track, dry_run=dry_run)
    request: Request = http_mock.call_args.args[0]
    params = parse_qs(urlsplit(request.full_url).query)
    assert params == {
        "client": [KEY],
        "duration": ["203"],
        "fingerprint": ["AQADtE-example"],
        "meta": ["recordingids", "releases", "releasegroups", "isrcs"],
        "format": ["json"],
    }
    assert http_mock.call_args.kwargs["timeout"] == 30
    assert "AcoustID raw response JSON:" in caplog.text
    assert "recording-1" in caplog.text
    assert KEY not in caplog.text
    assert quote_plus(KEY) not in caplog.text
    assert "[REDACTED]" in caplog.text
    backup = track.with_name(track.name + ".bak")
    command = shlex.split(capsys.readouterr().out.strip())
    assert command[0] == "meld"
    if dry_run:
        assert track.read_bytes() == original
        assert not backup.exists()
        assert command[1] == str(track.resolve())
        proposal = Path(command[2])
        assert proposal.parent.name.startswith("acoustid-proposal-")
        assert proposal.name == track.name
        document = load_document(proposal.read_text())
        assert media_entries(document)[0]["acoustidData"] == SAVED_RESULT
        assert KEY not in proposal.read_text()
    else:
        assert command[1:] == [str(backup.resolve()), str(track.resolve())]
        document = load_document(track.read_text())
        entry = media_entries(document)[0]
        assert entry["acoustidData"] == SAVED_RESULT
        assert "acoustidIds" not in entry
        assert "musicbrainzRecordingIds" not in entry
        assert entry["path"] == "/music/existing.flac"
        fingerprint_data = entry["fpcalcData"]
        assert is_mapping(fingerprint_data)
        assert fingerprint_data["duration"] == 203.75
        assert fingerprint_data["fingerprint"] == "AQADtE-example"
        assert track.read_text().startswith("# preserve me")
        assert backup.read_bytes() == original
        assert track.stat().st_mode & 0o777 == 0o640
    assert document["trackIdData"] == {
        "musicBrainzData": {"recordings": SAVED_RECORDINGS}
    }


def test_lookup_stores_recording_ids_and_merges_track_musicbrainz_data(
    track: Path,
    http_mock: MagicMock,
) -> None:
    track.write_text(
        CORE
        + "trackIdData:\n  streamingData: [{trackId: existing}]\n"
        + "  musicBrainzData:\n    recordings:\n"
        + "      - {id: recording-1, title: Preferred, isrcs: [EXISTING]}\n"
        + FINGERPRINT
    )
    assert acoustid.run(KEY, specific_file=track)
    document = load_document(track.read_text())
    identifiers = document["trackIdData"]
    assert is_mapping(identifiers) and is_mapping(identifiers["musicBrainzData"])
    assert identifiers["streamingData"] == [{"trackId": "existing"}]
    assert identifiers["musicBrainzData"]["recordings"] == [
        {
            "id": "recording-1",
            "title": "Preferred",
            "isrcs": ["EXISTING", "USSM18500120", "GBARL8500001"],
        },
        {"id": "recording-2", "isrcs": []},
    ]
    data = media_entries(document)[0]["acoustidData"]
    assert is_mapping(data) and is_list(data["results"])
    assert is_mapping(data["results"][0]) and is_mapping(data["results"][1])
    assert data["results"][0]["recordings"] == ["recording-1", "recording-2"]
    assert data["results"][1]["recordings"] == ["recording-1"]


def test_saved_lookup_loads_with_current_track_model(
    track: Path, http_mock: MagicMock
) -> None:
    from mediascan.types.track.track_yaml_file_loader import load_track_yaml_file
    from mediascripts.track.track_yaml.track_yaml_common import (
        validate_track_yaml_content,
    )

    track.write_text(
        "trackData: {title: Track, artist: Artist, albumartist: Artist, album: Album, genre: Rock, year: 1995}\n"
        + FINGERPRINT
    )
    assert acoustid.run(KEY, specific_file=track)
    validate_track_yaml_content(track.read_text())
    loaded = load_track_yaml_file(track)
    assert (
        loaded.track_id_data is not None
        and loaded.track_id_data.musicbrainz_data is not None
    )
    assert loaded.track_id_data.musicbrainz_data.recordings[0].isrcs == [
        "USSM18500120",
        "GBARL8500001",
    ]
    assert (
        loaded.mediafile_data is not None
        and loaded.mediafile_data[0].acoustid_data is not None
    )
    assert loaded.mediafile_data[0].acoustid_data.results[0].recordings == [
        "recording-1",
        "recording-2",
    ]


def test_lookup_deduplicates_normalized_isrcs_when_merging(
    track: Path,
    http_mock: MagicMock,
) -> None:
    track.write_text(
        CORE
        + "trackIdData: {musicBrainzData: {recordings: [{id: recording-1, isrcs: ['us-sm1-85-00120']}]}}\n"
        + FINGERPRINT
    )
    assert acoustid.run(KEY, specific_file=track)
    document = load_document(track.read_text())
    identifiers = document["trackIdData"]
    assert is_mapping(identifiers) and is_mapping(identifiers["musicBrainzData"])
    recordings = identifiers["musicBrainzData"]["recordings"]
    assert is_list(recordings) and is_mapping(recordings[0])
    assert recordings[0]["isrcs"] == ["us-sm1-85-00120", "GBARL8500001"]


@pytest.mark.parametrize(
    "ids",
    [
        "",
        "mediaFileData: null\n",
        "mediaFileData: []\n",
        "mediaFileData:\n  - path: /music/existing.flac\n",
        "mediaFileData:\n  - fpcalcData: {duration: 203}\n",
        "mediaFileData:\n  - fpcalcData: {duration: 203, fingerprint: '  '}\n",
        "mediaFileData:\n  - fpcalcData: {duration: 0, fingerprint: AQAA}\n",
        "mediaFileData:\n  - fpcalcData: {duration: .nan, fingerprint: AQAA}\n",
        "mediaFileData:\n  - fpcalcData: {duration: true, fingerprint: AQAA}\n",
    ],
)
def test_missing_fingerprint_or_duration_warns_without_request(
    track: Path,
    http_mock: MagicMock,
    ids: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    track.write_text(CORE + ids)
    original = track.read_bytes()
    assert acoustid.run(KEY, specific_file=track)
    http_mock.assert_not_called()
    assert "skipping" in caplog.text
    assert any(record.levelno == logging.WARNING for record in caplog.records)
    assert track.read_bytes() == original


def test_count_limits_eligible_tracks_and_default_collection(
    tmp_path: Path,
    http_mock: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "00 - missing.yml").write_text(CORE)
    for name in ("01.yml", "02.yaml", "03.yml"):
        (data / name).write_text(CORE + FINGERPRINT)
    (data / "artist.yml").write_text(CORE + FINGERPRINT)
    (data / "album.yml").write_text(CORE + FINGERPRINT)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    http_mock.side_effect = respond
    assert acoustid.run(KEY, count=2)
    assert http_mock.call_count == 2
    assert len(list(data.glob("*.bak"))) == 2
    assert not (data / "artist.yml.bak").exists()
    assert not (data / "03.yml.bak").exists()
    assert cast(MagicMock, acoustid.time.sleep).call_count == 1


def test_zero_count_makes_no_requests(track: Path, http_mock: MagicMock) -> None:
    assert acoustid.run(KEY, specific_file=track, count=0)
    http_mock.assert_not_called()


def test_multiple_fingerprints_count_as_one_track_and_are_rate_limited(
    track: Path,
    http_mock: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track.write_text(
        CORE
        + FINGERPRINT
        + "  - fpcalcData:\n      duration: 204\n      fingerprint: SECOND\n"
    )
    http_mock.side_effect = respond
    monkeypatch.setattr(
        acoustid.time, "monotonic", MagicMock(side_effect=[10, 10.1, 10.4])
    )
    assert acoustid.run(KEY, specific_file=track, count=1)
    assert http_mock.call_count == 2
    cast(MagicMock, acoustid.time.sleep).assert_called_once()
    delay = cast(MagicMock, acoustid.time.sleep).call_args.args[0]
    assert delay == pytest.approx(acoustid.MIN_SLEEP - 0.1)
    assert delay > 1 / 3 - 0.1
    entries = media_entries(load_document(track.read_text()))
    assert all(entry["acoustidData"] == SAVED_RESULT for entry in entries)


def test_error_on_one_track_does_not_stop_other_lookups(
    tmp_path: Path,
    http_mock: MagicMock,
) -> None:
    for name in ("01.yml", "02.yml"):
        (tmp_path / name).write_text(CORE + FINGERPRINT)
    http_mock.side_effect = [
        URLError("offline"),
        HttpResponse(json.dumps(RESULT).encode()),
    ]
    assert not acoustid.run(KEY, specific_dir=tmp_path)
    assert http_mock.call_count == 2
    assert not (tmp_path / "01.yml.bak").exists()
    assert (tmp_path / "02.yml.bak").exists()


@pytest.mark.parametrize("content", ["trackData: [", "[]", "mediaFileData: []"])
def test_invalid_explicit_track_is_reported(
    track: Path,
    http_mock: MagicMock,
    content: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    track.write_text(content)
    assert not acoustid.run(KEY, specific_file=track)
    http_mock.assert_not_called()
    assert "Lookup failed" in caplog.text


def test_redaction_handles_escaped_values() -> None:
    key = "secret'\\\n+"
    for value in (key, repr([key]), json.dumps({"key": key}), quote_plus(key)):
        scrubbed = acoustid.redact(value, key)
        assert "[REDACTED]" in scrubbed
        assert key not in scrubbed


def test_dry_run_preserves_existing_backup_and_retains_unique_proposals(
    track: Path,
    http_mock: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backup = track.with_name(track.name + ".bak")
    backup.write_text("previous backup")
    http_mock.side_effect = respond
    proposals: list[Path] = []
    for _ in range(2):
        assert acoustid.run(KEY, specific_file=track, dry_run=True)
        proposals.append(Path(shlex.split(capsys.readouterr().out.strip())[2]))
    assert proposals[0] != proposals[1]
    assert all(proposal.is_file() for proposal in proposals)
    assert backup.read_text() == "previous backup"


@pytest.mark.parametrize("dry_run", [False, True])
def test_no_changes_create_no_proposal_or_meld_command(
    track: Path,
    http_mock: MagicMock,
    capsys: pytest.CaptureFixture[str],
    dry_run: bool,
) -> None:
    track.write_text(current_track())
    original = track.read_bytes()
    assert acoustid.run(KEY, specific_file=track, dry_run=dry_run, force=True)
    http_mock.assert_called_once()
    assert track.read_bytes() == original
    assert capsys.readouterr().out == ""
    assert not list(track.parent.glob("acoustid-proposal-*"))
    assert not track.with_name(track.name + ".bak").exists()


@pytest.mark.parametrize("status", [200, 429])
@pytest.mark.parametrize(
    "body",
    [
        '{\n  "status" : "ok", "results" : [], "echo" : "' + KEY + '"\n}\n',
        '{"status": invalid JSON, "echo": "' + KEY + '"}',
    ],
)
def test_raw_response_logged_before_parsing(
    http_mock: MagicMock,
    caplog: pytest.LogCaptureFixture,
    status: int,
    body: str,
) -> None:
    if status == 429:
        http_mock.side_effect = HTTPError(
            acoustid.LOOKUP_URL,
            status,
            "Too many requests",
            Message(),
            BytesIO(body.encode()),
        )
    else:
        http_mock.return_value = HttpResponse(body.encode())
    with caplog.at_level(logging.INFO, logger=acoustid.__name__):
        if status != 200 or "invalid JSON" in body:
            with pytest.raises(ValueError):
                acoustid.lookup(KEY, 203, "AQADtE-example")
        else:
            acoustid.lookup(KEY, 203, "AQADtE-example")
    messages = [record.getMessage() for record in caplog.records]
    if "invalid JSON" in body:
        assert (
            "AcoustID response is not valid JSON; raw response body:\n"
            + body.replace(KEY, "[REDACTED]")
        ) in messages
    else:
        formatted = json.dumps(json.loads(body), indent=2).replace(KEY, "[REDACTED]")
        assert f"AcoustID raw response JSON:\n{formatted}" in messages
    assert f"AcoustID response: HTTP {status}" in messages
    assert any(
        "AcoustID request: GET https://" in message and "headers=" in message
        for message in messages
    )
    assert any(
        "User-agent" in message and "timeout=30s" in message for message in messages
    )
    assert KEY not in caplog.text
    assert quote_plus(KEY) not in caplog.text


@pytest.mark.parametrize(
    "result",
    [
        {"status": "ok", "results": []},
        {"status": "ok", "results": [{"id": "match-1"}]},
    ],
)
def test_no_matches_or_unlinked_match(
    track: Path,
    http_mock: MagicMock,
    result: dict[str, object],
) -> None:
    original = track.read_bytes()
    http_mock.return_value = HttpResponse(json.dumps(result).encode())
    assert acoustid.run(KEY, specific_file=track)
    expected = json.loads(json.dumps(result))
    for match in expected["results"]:
        match.setdefault("recordings", [])
    assert (
        media_entries(load_document(track.read_text()))[0]["acoustidData"] == expected
    )
    assert track.with_name(track.name + ".bak").read_bytes() == original


@pytest.mark.parametrize(
    "response",
    [
        b"invalid JSON",
        b"[]",
        b'{"status":"error","error":{"message":"bad client"}}',
        b'{"status":"ok","results":{}}',
        b'{"status":"ok","results":[{}]}',
        b'{"status":"ok","results":[{"id":"match","recordings":[{}]}]}',
    ],
)
def test_invalid_response_never_saves(
    track: Path,
    http_mock: MagicMock,
    response: bytes,
    caplog: pytest.LogCaptureFixture,
) -> None:
    original = track.read_bytes()
    http_mock.return_value = HttpResponse(response)
    assert not acoustid.run(KEY, specific_file=track)
    assert track.read_bytes() == original
    assert not track.with_name(track.name + ".bak").exists()
    assert "Lookup failed" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        HTTPError(f"https://example.test/?client={KEY}", 429, KEY, Message(), None),
        URLError(f"failed https://example.test/?client={quote_plus(KEY)}"),
        TimeoutError(KEY),
    ],
)
def test_network_errors_never_expose_key(
    track: Path,
    http_mock: MagicMock,
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    http_mock.side_effect = error
    assert not acoustid.run(KEY, specific_file=track)
    assert KEY not in caplog.text
    assert quote_plus(KEY) not in caplog.text
    assert "Lookup failed" in caplog.text


def test_api_response_is_scrubbed_and_secret_ids_are_not_saved(
    track: Path,
    http_mock: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    original = track.read_bytes()
    http_mock.return_value = HttpResponse(
        json.dumps({"status": "ok", "results": [{"id": KEY}]}).encode()
    )
    with caplog.at_level(logging.INFO):
        assert not acoustid.run(KEY, specific_file=track)
    assert KEY not in caplog.text
    assert quote_plus(KEY) not in caplog.text
    assert track.read_bytes() == original


def test_only_acoustid_data_is_modified(track: Path, http_mock: MagicMock) -> None:
    track.write_text(
        CORE
        + FINGERPRINT
        + "    acoustidData: {status: ok, results: []}\n"
        + "  - path: /music/untouched.flac\n"
    )
    original = load_document(track.read_text())
    assert acoustid.run(KEY, specific_file=track, force=True)
    updated = load_document(track.read_text())
    assert media_entries(updated)[0].pop("acoustidData") == SAVED_RESULT
    media_entries(original)[0].pop("acoustidData")
    assert updated.pop("trackIdData") == {
        "musicBrainzData": {"recordings": SAVED_RECORDINGS}
    }
    assert updated == original


def test_full_response_retains_additional_fields(
    track: Path, http_mock: MagicMock
) -> None:
    response: dict[str, object] = {
        **RESULT,
        "extra": {"nested": [True, None, 42, "value"]},
    }
    http_mock.return_value = HttpResponse(json.dumps(response).encode())
    assert acoustid.run(KEY, specific_file=track)
    assert media_entries(load_document(track.read_text()))[0]["acoustidData"] == {
        **SAVED_RESULT,
        "extra": response["extra"],
    }


def test_changed_source_is_not_overwritten(track: Path, http_mock: MagicMock) -> None:
    def lookup(*args: object, **kwargs: object) -> HttpResponse:
        track.write_text(CORE + "# concurrently edited\n")
        return HttpResponse(json.dumps(RESULT).encode())

    http_mock.side_effect = lookup
    assert not acoustid.run(KEY, specific_file=track)
    assert track.read_text() == CORE + "# concurrently edited\n"
    assert not track.with_name(track.name + ".bak").exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--count", "-1"],
        ["--file", "a.yml", "--dir", "directory"],
        ["--sleep", "0.3"],
        ["--sleep", "-1"],
        ["--sleep", "nan"],
        ["--sleep", "inf"],
        ["--sleep", "abc"],
    ],
)
def test_invalid_cli_arguments(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["acoustid", *arguments])
    with pytest.raises(SystemExit) as error:
        acoustid.main()
    assert error.value.code == 2


def test_cli_requires_key(
    track: Path, monkeypatch: pytest.MonkeyPatch, http_mock: MagicMock
) -> None:
    monkeypatch.delenv("ACOUSTID_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["acoustid", "--file", str(track)])
    assert acoustid.main() == 1
    http_mock.assert_not_called()


def test_cli_dry_run(
    track: Path, monkeypatch: pytest.MonkeyPatch, http_mock: MagicMock
) -> None:
    original = track.read_bytes()
    monkeypatch.setenv("ACOUSTID_API_KEY", KEY)
    monkeypatch.setattr(
        sys, "argv", ["acoustid", "--file", str(track), "-n", "-c", "1"]
    )
    assert acoustid.main() == 0
    http_mock.assert_called_once()
    assert track.read_bytes() == original


@pytest.mark.parametrize("dry_run", [False, True])
def test_existing_acoustid_data_is_skipped_without_force(
    track: Path,
    http_mock: MagicMock,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    dry_run: bool,
) -> None:
    track.write_text(
        track.read_text() + "    acoustidData: {status: ok, results: []}\n"
    )
    original = track.read_bytes()
    with caplog.at_level(logging.INFO):
        assert acoustid.run(KEY, specific_file=track, dry_run=dry_run)
    http_mock.assert_not_called()
    assert track.read_bytes() == original
    assert capsys.readouterr().out == ""
    assert "use --force" in caplog.text
    assert "No usable fpcalc fingerprint" not in caplog.text


@pytest.mark.parametrize("existing", ["{}", "null", "[]"])
def test_empty_acoustid_data_is_looked_up(
    track: Path, http_mock: MagicMock, existing: str
) -> None:
    track.write_text(track.read_text() + "    acoustidData: " + existing + "\n")
    assert acoustid.run(KEY, specific_file=track)
    http_mock.assert_called_once()
    assert (
        media_entries(load_document(track.read_text()))[0]["acoustidData"]
        == SAVED_RESULT
    )


def test_force_looks_up_existing_acoustid_data(
    track: Path, http_mock: MagicMock
) -> None:
    track.write_text(
        track.read_text() + "    acoustidData: {status: ok, results: []}\n"
    )
    assert acoustid.run(KEY, specific_file=track, force=True)
    http_mock.assert_called_once()
    assert (
        media_entries(load_document(track.read_text()))[0]["acoustidData"]
        == SAVED_RESULT
    )


def test_skipped_tracks_do_not_consume_count(track: Path, http_mock: MagicMock) -> None:
    done = track.with_name("00-done.yml")
    done.write_text(track.read_text() + "    acoustidData: {status: ok, results: []}\n")
    assert acoustid.run(KEY, specific_dir=track.parent, count=1)
    http_mock.assert_called_once()
    assert (
        media_entries(load_document(track.read_text()))[0]["acoustidData"]
        == SAVED_RESULT
    )


@pytest.mark.parametrize("overwrite", [False, True])
def test_cli_force(
    track: Path, monkeypatch: pytest.MonkeyPatch, http_mock: MagicMock, overwrite: bool
) -> None:
    track.write_text(
        track.read_text() + "    acoustidData: {status: ok, results: []}\n"
    )
    monkeypatch.setenv("ACOUSTID_API_KEY", KEY)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "acoustid",
            "--file",
            str(track),
            "--force",
            *(["--overwrite"] if overwrite else []),
        ],
    )
    assert acoustid.main() == 0
    http_mock.assert_called_once()


@pytest.mark.parametrize("dry_run", [False, True])
def test_overwrite_rewrites_equal_response_and_removes_unnecessary_quotes(
    track: Path, http_mock: MagicMock, dry_run: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    track.write_text(current_track())
    original = track.read_text()
    before = load_document(original)
    assert '"USSM18500120"' in original
    assert acoustid.run(
        KEY, specific_file=track, force=True, overwrite=True, dry_run=dry_run
    )
    http_mock.assert_called_once()
    backup = track.with_name(track.name + ".bak")
    if dry_run:
        (output,) = track.parent.glob("acoustid-proposal-*/" + track.name)
        assert track.read_text() == original
        assert not backup.exists()
    else:
        output = track
        assert backup.read_text() == original
    text = output.read_text()
    assert '"USSM18500120"' not in text
    assert "USSM18500120" in text
    assert load_document(text) == before
    assert capsys.readouterr().out.startswith("meld ")


@pytest.mark.parametrize("offline", [False, True])
def test_overwrite_does_not_rewrite_without_real_lookup(
    track: Path, http_mock: MagicMock, offline: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    track.write_text(
        track.read_text() + "    acoustidData: " + json.dumps(RESULT) + "\n"
    )
    original = track.read_bytes()
    assert acoustid.run(
        KEY,
        specific_file=track,
        overwrite=True,
        force=offline,
        dry_run=offline,
        offline=offline,
    )
    http_mock.assert_not_called()
    assert track.read_bytes() == original
    assert not track.with_name(track.name + ".bak").exists()
    assert not list(track.parent.glob("acoustid-proposal-*"))
    assert "meld " not in capsys.readouterr().out


def test_overwrite_does_not_save_failed_lookup(
    track: Path, http_mock: MagicMock
) -> None:
    original = track.read_bytes()
    http_mock.side_effect = URLError("unavailable")
    assert not acoustid.run(KEY, specific_file=track, overwrite=True)
    assert track.read_bytes() == original
    assert not track.with_name(track.name + ".bak").exists()


def test_custom_sleep_is_used_between_requests(
    track: Path,
    http_mock: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    track.write_text(
        CORE
        + FINGERPRINT
        + "  - fpcalcData:\n      duration: 204\n      fingerprint: SECOND\n"
    )
    http_mock.side_effect = respond
    monkeypatch.setattr(
        acoustid.time, "monotonic", MagicMock(side_effect=[10, 10.1, 12.1])
    )
    with caplog.at_level(logging.INFO):
        assert acoustid.run(KEY, specific_file=track, sleep=2)
    assert cast(MagicMock, acoustid.time.sleep).call_args.args[0] == pytest.approx(1.9)
    assert "Sleeping 1.900 second(s) before next AcoustID request" in caplog.text


def test_no_sleep_or_sleep_log_when_interval_already_elapsed(
    track: Path,
    http_mock: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    track.write_text(
        CORE
        + FINGERPRINT
        + "  - fpcalcData:\n      duration: 204\n      fingerprint: SECOND\n"
    )
    http_mock.side_effect = respond
    monkeypatch.setattr(acoustid.time, "monotonic", MagicMock(side_effect=[10, 15, 15]))
    with caplog.at_level(logging.INFO):
        assert acoustid.run(KEY, specific_file=track)
    assert http_mock.call_count == 2
    cast(MagicMock, acoustid.time.sleep).assert_not_called()
    assert "Sleeping" not in caplog.text


@pytest.mark.parametrize("sleep", [0, 1 / 3, float("nan"), float("inf")])
def test_run_rejects_invalid_sleep(
    track: Path, http_mock: MagicMock, sleep: float
) -> None:
    with pytest.raises(ValueError, match="sleep"):
        acoustid.run(KEY, specific_file=track, sleep=sleep)
    http_mock.assert_not_called()


def test_cli_sleep(
    track: Path, monkeypatch: pytest.MonkeyPatch, http_mock: MagicMock
) -> None:
    run = MagicMock(return_value=True)
    monkeypatch.setattr(acoustid, "run", run)
    monkeypatch.setenv("ACOUSTID_API_KEY", KEY)
    monkeypatch.setattr(sys, "argv", ["acoustid", "--file", str(track)])
    assert acoustid.main() == 0
    assert run.call_args.args[6] == acoustid.MIN_SLEEP
    monkeypatch.setattr(
        sys, "argv", ["acoustid", "--file", str(track), "--sleep", "1.5"]
    )
    assert acoustid.main() == 0
    assert run.call_args.args[6] == 1.5


def test_request_asks_for_recording_ids_and_isrcs(
    track: Path, http_mock: MagicMock
) -> None:
    assert acoustid.run(KEY, specific_file=track)
    assert (
        "&meta=recordingids&meta=releases&meta=releasegroups&meta=isrcs&"
        in http_mock.call_args.args[0].full_url
    )


@pytest.mark.parametrize(
    "recording", [{"id": "recording-1"}, {"id": "recording-1", "isrcs": None}]
)
def test_missing_or_null_isrcs_are_saved_unchanged(
    track: Path, http_mock: MagicMock, recording: dict[str, object]
) -> None:
    response: dict[str, object] = {
        "status": "ok",
        "results": [{"id": "match-1", "score": 0.9, "recordings": [recording]}],
    }
    http_mock.return_value = HttpResponse(json.dumps(response).encode())
    assert acoustid.run(KEY, specific_file=track)
    document = load_document(track.read_text())
    saved = media_entries(document)[0]["acoustidData"]
    assert saved == {
        "status": "ok",
        "results": [{"id": "match-1", "score": 0.9, "recordings": ["recording-1"]}],
    }
    if "isrcs" in recording:
        assert document["trackIdData"] == {
            "musicBrainzData": {"recordings": [{"id": "recording-1", "isrcs": []}]}
        }
    else:
        assert "trackIdData" not in document


@pytest.mark.parametrize("isrcs", ['"USSM18500120"', "[1]", '[""]'])
def test_invalid_isrcs_never_save(
    track: Path, http_mock: MagicMock, isrcs: str
) -> None:
    body = (
        '{"status": "ok", "results": [{"id": "m", "score": 1, "recordings": [{"id": "r", "isrcs": '
        + isrcs
        + "}]}]}"
    )
    http_mock.return_value = HttpResponse(body.encode())
    original = track.read_bytes()
    assert not acoustid.run(KEY, specific_file=track)
    assert track.read_bytes() == original


def test_offline_prints_redacted_urls_without_requests(
    track: Path,
    http_mock: MagicMock,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    track.write_text(
        CORE
        + FINGERPRINT
        + "  - fpcalcData:\n      duration: 204\n      fingerprint: SECOND\n"
    )
    original = track.read_bytes()
    with caplog.at_level(logging.INFO):
        assert acoustid.run(KEY, specific_file=track, dry_run=True, offline=True)
    http_mock.assert_not_called()
    cast(MagicMock, acoustid.time.sleep).assert_not_called()
    assert track.read_bytes() == original
    assert not list(track.parent.glob("acoustid-proposal-*"))
    urls = capsys.readouterr().out.splitlines()
    assert len(urls) == 2
    for url, (duration, fingerprint) in zip(
        urls, [("203", "AQADtE-example"), ("204", "SECOND")]
    ):
        query = parse_qs(urlsplit(url).query)
        assert url.startswith(acoustid.LOOKUP_URL + "?")
        assert query["client"] == ["[REDACTED]"]
        assert query["duration"] == [duration]
        assert query["fingerprint"] == [fingerprint]
        assert query["meta"] == ["recordingids", "releases", "releasegroups", "isrcs"]
    output = caplog.text + "\n".join(urls)
    assert KEY not in output and quote_plus(KEY) not in output
    assert "Offline: AcoustID request not sent" in caplog.text


def test_offline_respects_count_and_existing_data(
    track: Path, http_mock: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    done = track.with_name("00-done.yml")
    done.write_text(track.read_text() + "    acoustidData: {status: ok, results: []}\n")
    track.with_name("02 - Other.yml").write_text(track.read_text())
    assert acoustid.run(
        KEY, specific_dir=track.parent, count=1, dry_run=True, offline=True
    )
    http_mock.assert_not_called()
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_offline_requires_dry_run(track: Path, http_mock: MagicMock) -> None:
    with pytest.raises(ValueError, match="dry run"):
        acoustid.run(KEY, specific_file=track, offline=True)
    http_mock.assert_not_called()


def test_cli_offline(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
    http_mock: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ACOUSTID_API_KEY", KEY)
    monkeypatch.setattr(
        sys, "argv", ["acoustid", "--file", str(track), "-n", "--offline"]
    )
    assert acoustid.main() == 0
    http_mock.assert_not_called()
    out = capsys.readouterr().out
    assert "client=[REDACTED]&" in out and KEY not in out
    monkeypatch.setattr(sys, "argv", ["acoustid", "--file", str(track), "--offline"])
    with pytest.raises(SystemExit) as error:
        acoustid.main()
    assert error.value.code == 2
