import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from mediascripts.youtube import list_track_streaming_youtube as script


@pytest.fixture
def collection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.delenv("YOUTUBE_DATA_API_KEY", raising=False)
    monkeypatch.setattr(
        "urllib.request.urlopen", Mock(side_effect=AssertionError("Network call"))
    )
    monkeypatch.setattr(
        "requests.sessions.Session.request",
        Mock(side_effect=AssertionError("Network call")),
    )
    album = tmp_path / "data" / "Music" / "Artist" / "Album"
    album.mkdir(parents=True)
    track = album / "01 - Song.yml"
    track.write_text(
        "trackData:\n  title: Song\n  artist: Artist\n"
        "trackIdData:\n  streamingData:\n"
        "    - streamingService: youtube-music\n      trackUrl: https://music.youtube.com/watch?v=music\n"
        "    - streamingService: spotify\n      trackUrl: https://open.spotify.com/track/spotify\n"
        "    - streamingService: youtube\n      trackUrl: https://www.youtube.com/watch?v=one\n"
        "      trackId: one\n      isrc: null\n"
        "      apiData:\n        snippet:\n          title: Song\n"
        "          flags: [true, false]\n          views: 42\n"
        "    - streamingService: youtube\n      trackUrl: https://www.youtube.com/watch?v=two\n"
        "      trackId: two\n      apiData: {}\n",
        encoding="utf-8",
    )
    (album / "02 - Other.yaml").write_text(
        track.read_text(encoding="utf-8"), encoding="utf-8"
    )
    (album / "artist.yml").write_text("invalid: [", encoding="utf-8")
    (album / "metadata.yml").write_text("otherData: {}\n", encoding="utf-8")
    return track


def test_text_lists_only_urls_without_modifying_files(
    collection: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original = collection.read_bytes()
    assert script.run()
    assert capsys.readouterr().out.splitlines() == [
        "https://www.youtube.com/watch?v=one",
        "https://www.youtube.com/watch?v=two",
        "https://www.youtube.com/watch?v=one",
        "https://www.youtube.com/watch?v=two",
    ]
    assert collection.read_bytes() == original
    assert not collection.with_name(collection.name + ".bak").exists()


@pytest.mark.parametrize("count", [0, 1, 3])
@pytest.mark.parametrize("output", ["text", "json"])
def test_count_limits_entries_not_tracks(
    collection: Path,
    capsys: pytest.CaptureFixture[str],
    count: int,
    output: str,
) -> None:
    assert script.run(count=count, output=output)
    stdout = capsys.readouterr().out
    entries = json.loads(stdout) if output == "json" else stdout.splitlines()
    assert len(entries) == count


def test_json_preserves_entire_entries_and_relative_paths(
    collection: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert script.run(output="json")
    entries = json.loads(capsys.readouterr().out)
    assert len(entries) == 4
    assert entries[0] == [
        "data/Music/Artist/Album/01 - Song.yml",
        {
            "streamingService": "youtube",
            "trackUrl": "https://www.youtube.com/watch?v=one",
            "trackId": "one",
            "isrc": None,
            "apiData": {
                "snippet": {"title": "Song", "flags": [True, False], "views": 42}
            },
        },
    ]
    assert entries[1][0] == entries[0][0]
    assert entries[2][0] == "data/Music/Artist/Album/02 - Other.yaml"


def test_standalone_file_and_uppercase_json(
    collection: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR")
    monkeypatch.setattr(
        "sys.argv",
        [
            "list-track-streaming-youtube",
            "--file",
            str(collection),
            "--output",
            "JSON",
            "-c",
            "1",
        ],
    )
    assert script.main() == 0
    assert json.loads(capsys.readouterr().out)[0][0] == collection.name


def test_default_cli_and_directory_scope(
    collection: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR")
    monkeypatch.setattr(
        "sys.argv",
        ["list-track-streaming-youtube", "-d", str(collection.parent), "-c", "1"],
    )
    assert script.main() == 0
    assert capsys.readouterr().out == "https://www.youtube.com/watch?v=one\n"


@pytest.mark.parametrize("option", ["-n", "-c", "--count"])
@pytest.mark.parametrize("count", [0, 1, 3])
@pytest.mark.parametrize("output", ["text", "json"])
def test_cli_count_aliases(
    collection: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    count: int,
    output: str,
) -> None:
    monkeypatch.setattr(
        "sys.argv",
        ["list-track-streaming-youtube", option, str(count), "--output", output],
    )
    assert script.main() == 0
    stdout = capsys.readouterr().out
    entries = json.loads(stdout) if output == "json" else stdout.splitlines()
    assert len(entries) == count


@pytest.mark.parametrize(
    "arguments",
    [["-c", "-1"], ["-n", "-1"], ["--output", "xml"], ["--file", "a.yml", "-d", "."]],
)
def test_invalid_cli_arguments(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["list-track-streaming-youtube", *arguments])
    with pytest.raises(SystemExit) as error:
        script.main()
    assert error.value.code == 2


def test_invalid_yaml_reports_failure(
    collection: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    collection.write_text("trackData: [", encoding="utf-8")
    assert not script.run(specific_file=collection, output="json")
    assert json.loads(capsys.readouterr().out) == []


@pytest.mark.parametrize("output", ["text", "json"])
def test_entries_without_urls_and_yaml_timestamps(
    collection: Path,
    capsys: pytest.CaptureFixture[str],
    output: str,
) -> None:
    collection.write_text(
        "trackData: {}\ntrackIdData:\n  streamingData:\n"
        "    - streamingService: youtube\n      trackId: missing-url\n"
        "      apiData:\n        publishedAt: 2026-12-13T12:30:00Z\n"
        "        date: 2026-12-13\n"
        "    - streamingService: youtube\n      trackUrl: https://www.youtube.com/watch?v=one\n",
        encoding="utf-8",
    )
    assert script.run(specific_file=collection, count=1, output=output)
    stdout = capsys.readouterr().out
    if output == "text":
        assert stdout == "https://www.youtube.com/watch?v=one\n"
    else:
        entries = json.loads(stdout)
        assert len(entries) == 1
        assert entries[0][1] == {
            "streamingService": "youtube",
            "trackId": "missing-url",
            "apiData": {
                "publishedAt": "2026-12-13T12:30:00+00:00",
                "date": "2026-12-13",
            },
        }


def test_scan_continues_after_invalid_yaml(
    collection: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    collection.write_text("trackData: [", encoding="utf-8")
    assert not script.run(output="json")
    entries = json.loads(capsys.readouterr().out)
    assert len(entries) == 2
    assert all(pair[0].endswith("02 - Other.yaml") for pair in entries)


def test_empty_collection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    (tmp_path / "data").mkdir()
    assert script.run(output="json")
    assert json.loads(capsys.readouterr().out) == []


def test_missing_collection_configuration(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    monkeypatch.setattr("sys.argv", ["list-track-streaming-youtube"])
    assert script.main() == 1
    assert capsys.readouterr().out == ""
