import json
import os
import sys
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol, cast
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

from mediascripts.common.musicbrainz import MusicBrainz
from mediascripts.common import musicbrainz as http
from mediascripts.musicbrainz.musicbrainz import run, search_recordings
from mediascripts.musicbrainz import musicbrainz
from mediascripts.common.yaml import create_yaml

RECORDING_ID = "0c652621-96d6-46bb-a886-b277b87bafd4"
SECOND_ID = "30cd7bd2-ac63-4dd7-a745-864d298f34cf"


class YamlLoader(Protocol):
    def load(self, stream: str) -> dict[str, Any]: ...


def load_document(path: Path) -> dict[str, Any]:
    return cast(YamlLoader, create_yaml(typ="safe")).load(path.read_text())


def test_search_filters_matches_and_normalizes_isrc_objects() -> None:
    catalogue = MagicMock(spec=MusicBrainz)
    match: dict[str, object] = {
        "id": RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"artist": {"name": "Artist"}}],
        "isrcs": [{"id": "USABC9500001"}],
    }
    catalogue.get.return_value = {
        "recordings": [match, match, {**match, "title": "Different"}],
    }
    result = search_recordings(
        {"trackData": {"title": "Song", "artist": "Artist"}}, catalogue
    )
    assert len(result) == 1
    assert result[0]["id"] == RECORDING_ID
    assert result[0]["isrcs"] == ["USABC9500001"]
    catalogue.get.assert_called_once_with(
        "recording", query='recording:"Song" AND artist:"Artist"', limit="100"
    )


def test_search_fetches_isrcs_missing_from_search_results(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text("trackData: {title: Song, artist: Artist}\n")
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.side_effect = [
        {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "Song",
                    "artist-credit": [{"name": "Artist"}],
                }
            ]
        },
        {"id": RECORDING_ID, "title": "Song", "isrcs": ["USABC9500001"]},
    ]

    assert run(specific_file=path, force=True, catalogue=catalogue)
    saved = load_document(path)["trackIdData"]["musicBrainzData"]["recordings"]
    assert saved[0]["isrcs"] == ["USABC9500001"]
    assert catalogue.get.call_args_list[1].args == (f"recording/{RECORDING_ID}",)
    assert catalogue.get.call_args_list[1].kwargs == {"inc": "isrcs"}


def test_search_lookup_failure_does_not_change_track(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    original = "trackData: {title: Song, artist: Artist}\n"
    path.write_text(original)
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.side_effect = [
        {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "Song",
                    "artist-credit": [{"name": "Artist"}],
                }
            ]
        },
        OSError("lookup failed"),
    ]

    assert not run(specific_file=path, force=True, catalogue=catalogue)
    assert path.read_text() == original


def test_search_paginates_and_deduplicates_recordings() -> None:
    catalogue = MagicMock(spec=MusicBrainz)
    first: dict[str, object] = {
        "id": RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
    }
    second: dict[str, object] = {**first, "id": SECOND_ID}
    catalogue.get.side_effect = [
        {"count": 101, "recordings": [first] * 100},
        {"id": RECORDING_ID, "isrcs": []},
        {"count": 101, "recordings": [second]},
        {"id": SECOND_ID, "isrcs": []},
    ]
    result = search_recordings(
        {"trackData": {"title": "Song", "artist": "Artist"}}, catalogue
    )
    assert [item["id"] for item in result] == [RECORDING_ID, SECOND_ID]
    assert catalogue.get.call_args_list[2].kwargs["offset"] == "100"
    assert catalogue.get.call_count == 4


def test_acoustid_ids_are_used_before_metadata_search(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        "trackData: {title: Song, artist: Artist}\n"
        f"mediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}, {RECORDING_ID}]}}]}}}}]\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.return_value = {
        "id": RECORDING_ID,
        "title": "Song",
        "isrcs": ["USABC9500001"],
    }
    assert run(specific_file=path, catalogue=catalogue)
    document = load_document(path)
    assert (
        document["trackIdData"]["musicBrainzData"]["recordings"][0]["id"]
        == RECORDING_ID
    )
    assert len(document["trackIdData"]["musicBrainzData"]["recordings"]) == 1
    catalogue.get.assert_called_once_with(f"recording/{RECORDING_ID}", inc="isrcs")


def test_existing_recordings_are_skipped_by_default(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    original = f"trackData: {{title: Song, artist: Artist}}\ntrackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    path.write_text(original)
    catalogue = MagicMock(spec=MusicBrainz)
    assert run(specific_file=path, catalogue=catalogue)
    catalogue.get.assert_not_called()
    assert path.read_text() == original


def test_nonempty_recording_list_is_skipped_before_entry_validation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "song.yml"
    original = "trackData: {title: Song, artist: Artist}\ntrackIdData: {musicBrainzData: {recordings: [{title: incomplete}]}}\n"
    path.write_text(original)
    catalogue = MagicMock(spec=MusicBrainz)
    assert run(specific_file=path, catalogue=catalogue)
    catalogue.get.assert_not_called()
    assert path.read_text() == original
    assert not run(specific_file=path, force=True, catalogue=catalogue)


@pytest.mark.parametrize("recordings", ["[]", None])
def test_empty_acoustid_recordings_fall_back_to_metadata(
    tmp_path: Path,
    recordings: str | None,
) -> None:
    path = tmp_path / "song.yml"
    field = f"recordings: {recordings}" if recordings is not None else "id: match"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\nmediaFileData: [{{acoustidData: {{results: [{{{field}}}]}}}}]\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    candidate: dict[str, object] = {
        "id": RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "isrcs": [{"id": "USABC9500001"}],
    }
    catalogue.get.return_value = {"recordings": [candidate, candidate]}
    assert run(specific_file=path, catalogue=catalogue)
    document = load_document(path)
    saved = document["trackIdData"]["musicBrainzData"]["recordings"]
    assert len(saved) == 1 and saved[0]["id"] == RECORDING_ID
    assert saved[0]["isrcs"] == ["USABC9500001"]
    assert path.with_name("song.yml.bak").exists()


def test_force_updates_existing_record_without_duplicate(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\ntrackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}, title: Old}}]}}}}\n"
        f"mediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}]}}]}}}}]\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.return_value = {"id": RECORDING_ID, "title": "New", "isrcs": []}
    assert run(specific_file=path, force=True, catalogue=catalogue)
    document = load_document(path)
    saved = document["trackIdData"]["musicBrainzData"]["recordings"]
    assert len(saved) == 1 and saved[0]["title"] == "New"


def test_force_metadata_search_preserves_existing_fields_not_in_search_result(
    tmp_path: Path,
) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\ntrackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}, title: Old, length: 123000, isrcs: [EXISTING]}}]}}}}\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.side_effect = [
        {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "Song",
                    "artist-credit": [{"name": "Artist"}],
                }
            ]
        },
        {"id": RECORDING_ID, "isrcs": []},
    ]
    assert run(specific_file=path, force=True, catalogue=catalogue)
    document = load_document(path)
    saved = document["trackIdData"]["musicBrainzData"]["recordings"]
    assert len(saved) == 1
    assert saved[0]["title"] == "Song"
    assert saved[0]["length"] == 123000
    assert saved[0]["isrcs"] == ["EXISTING"]


def test_dry_run_does_not_change_track_or_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "song.yml"
    original = "trackData: {title: Song, artist: Artist}\n"
    path.write_text(original)
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.return_value = {
        "recordings": [
            {
                "id": RECORDING_ID,
                "title": "Song",
                "artist-credit": [{"name": "Artist"}],
                "isrcs": [],
            }
        ]
    }
    from mediascripts.musicbrainz import musicbrainz

    make_directory = musicbrainz.tempfile.mkdtemp

    def create_directory(*, prefix: str, dir: str) -> str:
        assert dir == "/tmp"
        return make_directory(prefix=prefix, dir=tmp_path)

    monkeypatch.setattr(
        musicbrainz.tempfile,
        "mkdtemp",
        create_directory,
    )
    assert run(specific_file=path, dry_run=True, catalogue=catalogue)
    assert path.read_text() == original
    assert not path.with_name("song.yml.bak").exists()
    (proposal,) = tmp_path.glob("musicbrainz-proposal-*/*.yml")
    assert RECORDING_ID in proposal.read_text()


def test_search_retries_transient_http_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Response(BytesIO):
        status = 200

    path = tmp_path / "song.yml"
    path.write_text("trackData: {title: Song, artist: Artist}\n")
    candidate: dict[str, object] = {
        "id": RECORDING_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "isrcs": [],
    }
    request = MagicMock(
        side_effect=[
            HTTPError(
                "https://musicbrainz.org", 503, "busy", Message(), BytesIO(b"busy")
            ),
            Response(json.dumps({"recordings": [candidate]}).encode()),
        ]
    )
    monkeypatch.setattr(http, "urlopen", request)
    sleep = MagicMock()
    monkeypatch.setattr(http.time, "sleep", sleep)
    assert run(specific_file=path)
    assert request.call_count == 2
    assert any(call.args[0] == 2.0 for call in sleep.call_args_list)


def test_acoustid_id_lookup_retries_transient_http_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response(BytesIO):
        status = 200

    path = tmp_path / "song.yml"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\nmediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}]}}]}}}}]\n"
    )
    request = MagicMock(
        side_effect=[
            HTTPError(
                "https://musicbrainz.org", 503, "busy", Message(), BytesIO(b"busy")
            ),
            Response(
                json.dumps(
                    {"id": RECORDING_ID, "title": "Song", "isrcs": ["USABC9500001"]}
                ).encode()
            ),
        ]
    )
    monkeypatch.setattr(http, "urlopen", request)
    sleep = MagicMock()
    monkeypatch.setattr(http.time, "sleep", sleep)
    assert run(specific_file=path)
    assert request.call_count == 2
    assert any(call.args[0] == 2.0 for call in sleep.call_args_list)
    assert "inc=isrcs" in request.call_args.args[0].full_url


def test_not_found_acoustid_recording_falls_back_to_search(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\nmediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}]}}]}}}}]\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    candidate: dict[str, object] = {
        "id": SECOND_ID,
        "title": "Song",
        "artist-credit": [{"name": "Artist"}],
        "isrcs": [],
    }
    catalogue.get.side_effect = [
        HTTPError("https://musicbrainz.org", 404, "missing", Message(), BytesIO()),
        {"recordings": [candidate]},
    ]
    assert run(specific_file=path, catalogue=catalogue)
    document = load_document(path)
    assert (
        document["trackIdData"]["musicBrainzData"]["recordings"][0]["id"] == SECOND_ID
    )
    assert catalogue.get.call_count == 2


def test_failed_acoustid_id_does_not_discard_successful_matches(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        f"trackData: {{title: Song, artist: Artist}}\nmediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}, {SECOND_ID}]}}]}}}}]\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.side_effect = [
        HTTPError("https://musicbrainz.org", 503, "busy", Message(), BytesIO()),
        {"id": SECOND_ID, "title": "Song", "isrcs": []},
    ]
    assert not run(specific_file=path, catalogue=catalogue)
    document = load_document(path)
    assert [
        item["id"] for item in document["trackIdData"]["musicBrainzData"]["recordings"]
    ] == [SECOND_ID]
    assert catalogue.get.call_count == 2


def test_concurrent_track_edit_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    original = "trackData: {title: Song, artist: Artist}\n"
    path.write_text(original)
    catalogue = MagicMock(spec=MusicBrainz)

    def search(*args: object, **kwargs: object) -> dict[str, object]:
        path.write_text(original + "# concurrent edit\n")
        return {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "Song",
                    "artist-credit": [{"name": "Artist"}],
                }
            ]
        }

    catalogue.get.side_effect = search
    assert not run(specific_file=path, catalogue=catalogue)
    assert path.read_text() == original + "# concurrent edit\n"
    assert not path.with_name("song.yml.bak").exists()


def test_default_collection_count_ignores_populated_tracks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "data" / "nested"
    directory.mkdir(parents=True)
    (directory / "00.yml").write_text(
        f"trackData: {{title: Song, artist: Artist}}\ntrackIdData: {{musicBrainzData: {{recordings: [{{id: {RECORDING_ID}}}]}}}}\n"
    )
    first = directory / "01.yml"
    first.write_text("trackData: {title: Song, artist: Artist}\n")
    second = directory / "02.yml"
    second.write_text("trackData: {title: Song, artist: Artist}\n")
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.side_effect = [
        {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "Song",
                    "artist-credit": [{"name": "Artist"}],
                }
            ]
        },
        {"id": RECORDING_ID, "isrcs": []},
    ]
    assert run(count=1, catalogue=catalogue)
    assert first.with_name("01.yml.bak").exists()
    assert not second.with_name("02.yml.bak").exists()
    assert catalogue.get.call_count == 2


@pytest.mark.parametrize("has_ids", [False, True])
def test_offline_prints_first_tier_without_requests(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    has_ids: bool,
) -> None:
    path = tmp_path / "song.yml"
    content = "trackData: {title: Song, artist: Artist}\n"
    if has_ids:
        content += f"mediaFileData: [{{acoustidData: {{results: [{{recordings: [{RECORDING_ID}]}}]}}}}]\n"
    path.write_text(content)
    catalogue = MagicMock(spec=MusicBrainz)
    assert run(specific_file=path, dry_run=True, offline=True, catalogue=catalogue)
    output = capsys.readouterr().out
    assert (
        (f"/recording/{RECORDING_ID}?inc=isrcs" in output)
        if has_ids
        else ("/recording?query=" in output)
    )
    catalogue.get.assert_not_called()
    assert path.read_text() == content
    assert not path.with_name("song.yml.bak").exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--count", "-1"],
        ["--offline"],
        ["--sleep", "nan"],
        ["--max-attempts", "0"],
        ["--retry-delay", "0"],
        ["--max-retry-delay", "nan"],
        ["--file", "one.yml", "--dir", "directory"],
        ["--sort", "size"],
    ],
)
def test_cli_rejects_invalid_options(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["musicbrainz", *arguments])
    with pytest.raises(SystemExit) as error:
        musicbrainz.main()
    assert error.value.code == 2


@pytest.mark.parametrize(
    "sort_args, expected_sort", [([], "name"), (["--sort=mtime"], "mtime")]
)
def test_cli_passes_sort_option(
    monkeypatch: pytest.MonkeyPatch,
    sort_args: list[str],
    expected_sort: str,
) -> None:
    run_mock = MagicMock(return_value=True)
    monkeypatch.setattr(musicbrainz, "run", run_mock)
    monkeypatch.setattr(sys, "argv", ["musicbrainz", *sort_args])

    assert musicbrainz.main() == 0
    assert run_mock.call_args.kwargs["sort"] == expected_sort


def test_mtime_sort_processes_newest_track_first(tmp_path: Path) -> None:
    tracks = [("a.yml", "Oldest", 1), ("b.yml", "Middle", 2), ("c.yml", "Newest", 3)]
    for filename, title, timestamp in tracks:
        path = tmp_path / filename
        path.write_text(f"trackData: {{title: {title}, artist: Artist}}\n")
        os.utime(path, (timestamp, timestamp))

    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.return_value = {"recordings": []}

    assert run(specific_dir=tmp_path, sort="mtime", catalogue=catalogue)
    assert [call.kwargs["query"] for call in catalogue.get.call_args_list] == [
        'recording:"Newest" AND artist:"Artist"',
        'recording:"Middle" AND artist:"Artist"',
        'recording:"Oldest" AND artist:"Artist"',
    ]


def test_saved_search_loads_with_mediascan_model(tmp_path: Path) -> None:
    from mediascan.types.track.track_yaml_file_loader import load_track_yaml_file

    path = tmp_path / "song.yml"
    path.write_text(
        "trackData: {title: Song, artist: Artist, albumartist: Artist, album: Album, genre: Rock, year: 2000}\n"
    )
    catalogue = MagicMock(spec=MusicBrainz)
    catalogue.get.return_value = {
        "recordings": [
            {
                "id": RECORDING_ID,
                "title": "Song",
                "artist-credit": [{"name": "Artist"}],
                "isrcs": [{"id": "USABC9500001"}],
            }
        ]
    }
    assert run(specific_file=path, catalogue=catalogue)
    loaded = load_track_yaml_file(path)
    assert (
        loaded.track_id_data is not None
        and loaded.track_id_data.musicbrainz_data is not None
    )
    assert loaded.track_id_data.musicbrainz_data.recordings[0].isrcs == ["USABC9500001"]
