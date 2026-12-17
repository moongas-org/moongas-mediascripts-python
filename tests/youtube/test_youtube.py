from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from mediascripts.youtube import client, youtube
from mediascripts.youtube.track_yaml import (
    count_youtube_entries,
    store_youtube_video,
)


def test_search_retries_rate_limits_until_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rate_limited = Mock(status_code=429, text="Quota exceeded")
    success = Mock(status_code=200)
    item = {
        "id": {"videoId": "video-1"},
        "snippet": {"title": "Song", "channelTitle": "Artist"},
    }
    success.json.return_value = {"items": [item]}
    events = Mock()
    request = Mock(side_effect=[rate_limited, rate_limited, success])
    wait = Mock()
    events.attach_mock(request, "request")
    events.attach_mock(wait, "wait")
    monkeypatch.setattr(client.requests, "get", request)
    monkeypatch.setattr("time.sleep", wait)

    assert client.search_videos("Song Artist", "test-key", 10) == [
        {
            "id": "video-1",
            "title": "Song",
            "channel_title": "Artist",
            "api_data": item,
        }
    ]
    expected_request = call.request(
        client.SEARCH_URL,
        params={
            "part": "snippet",
            "q": "Song Artist",
            "type": "video",
            "maxResults": "10",
            "key": "test-key",
        },
        timeout=30,
    )
    assert events.mock_calls == [
        expected_request,
        call.wait(3600),
        expected_request,
        call.wait(3600),
        expected_request,
    ]


def test_search_does_not_retry_other_http_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Mock(return_value=Mock(status_code=500, text="Server error"))
    wait = Mock()
    monkeypatch.setattr(client.requests, "get", request)
    monkeypatch.setattr("time.sleep", wait)

    with pytest.raises(ValueError, match="YouTube returned HTTP 500"):
        client.search_videos("Song Artist", "test-key", 10)

    request.assert_called_once()
    wait.assert_not_called()


def test_search_rate_limit_wait_can_be_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Mock(return_value=Mock(status_code=429, text="Quota exceeded"))
    wait = Mock(side_effect=KeyboardInterrupt)
    monkeypatch.setattr(client.requests, "get", request)
    monkeypatch.setattr("time.sleep", wait)

    with pytest.raises(KeyboardInterrupt):
        client.search_videos("Song Artist", "test-key", 10)

    request.assert_called_once()
    wait.assert_called_once_with(3600)


def test_store_unique_youtube_entries_without_isrc() -> None:
    document: dict[str, object] = {}
    entry: dict[str, object] = {"streamingData": []}
    raw = {"id": {"videoId": "video-1"}, "snippet": {"title": "Song"}}

    assert store_youtube_video(
        document,
        entry,
        "video-1",
        "https://www.youtube.com/watch?v=video-1",
        raw,
    )
    assert not store_youtube_video(
        document,
        entry,
        "video-1",
        "https://www.youtube.com/watch?v=video-1",
        raw,
    )

    item = entry["streamingData"]
    assert isinstance(item, list)
    assert item == [
        {
            "streamingService": "youtube",
            "trackUrl": "https://www.youtube.com/watch?v=video-1",
            "trackId": "video-1",
            "apiData": raw,
        }
    ]
    assert "isrc" not in item[0]
    assert count_youtube_entries(entry) == 1
    assert document["trackIdData"] is entry


def test_store_preserves_other_streaming_entries() -> None:
    spotify_entry = {
        "streamingService": "spotify",
        "trackUrl": "https://open.spotify.com/track/track-id",
        "trackId": "track-id",
        "apiData": None,
        "isrc": "US123",
    }
    entry: dict[str, object] = {"streamingData": [deepcopy(spotify_entry)]}
    document: dict[str, object] = {"trackIdData": entry}

    assert store_youtube_video(
        document,
        entry,
        "video-2",
        "https://www.youtube.com/watch?v=video-2",
        {"id": {"videoId": "video-2"}},
    )
    streaming = entry["streamingData"]
    assert isinstance(streaming, list)
    assert streaming[0] == spotify_entry
    assert streaming[1]["streamingService"] == "youtube"


@pytest.mark.parametrize(
    "answers, saved", [([""], True), (["S"], False), (["x", ""], True)]
)
def test_interactive_review_after_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: list[str],
    saved: bool,
) -> None:
    track = tmp_path / "01 - Song.yml"
    original = "trackData:\n  artist: Artist\n  title: Song\n"
    track.write_text(original, encoding="utf-8")
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "test-key")
    search = Mock(
        return_value=[
            {
                "id": "video1",
                "title": "Song",
                "channel_title": "Artist",
                "api_data": {"id": {"videoId": "video1"}},
            }
        ]
    )
    monkeypatch.setattr(youtube, "search_videos", search)
    proposal_dir = tmp_path / "proposal"
    proposal_dir.mkdir()
    monkeypatch.setattr(youtube.tempfile, "mkdtemp", lambda **kwargs: str(proposal_dir))
    responses = iter(answers)

    def confirm(prompt: str) -> str:
        assert search.call_count == 1
        assert track.read_text(encoding="utf-8") == original
        assert "ENTER" in prompt
        return next(responses)

    monkeypatch.setattr("builtins.input", confirm)
    assert youtube.run(specific_file=track, limit=1, interactive=True)
    output = capsys.readouterr().out
    assert f"--- {track}" in output
    assert "+++ " in output and "(proposed)" in output
    assert any(
        line.startswith("+") and "streamingService: youtube" in line
        for line in output.splitlines()
    )
    assert "meld " in output and str(proposal_dir / track.name) in output
    if len(answers) > 1:
        assert "Please press ENTER or enter S." in output
    assert (track.read_text(encoding="utf-8") != original) is saved
    backup = track.with_name(track.name + ".bak")
    assert backup.exists() is saved
    if saved:
        assert backup.read_text(encoding="utf-8") == original


def test_interactive_refuses_changes_made_during_confirmation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = tmp_path / "track.yml"
    track.write_text("trackData:\n  artist: Artist\n  title: Song\n", encoding="utf-8")
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "test-key")
    monkeypatch.setattr(
        youtube,
        "search_videos",
        Mock(
            return_value=[
                {
                    "id": "video1",
                    "title": "Song",
                    "channel_title": "Artist",
                    "api_data": {},
                }
            ]
        ),
    )
    proposal_dir = tmp_path / "proposal"
    proposal_dir.mkdir()
    monkeypatch.setattr(youtube.tempfile, "mkdtemp", lambda **kwargs: str(proposal_dir))

    def confirm(prompt: str) -> str:
        track.write_text("changed externally\n", encoding="utf-8")
        return ""

    monkeypatch.setattr("builtins.input", confirm)
    assert not youtube.run(specific_file=track, limit=1, interactive=True)
    assert track.read_text(encoding="utf-8") == "changed externally\n"
    assert not track.with_name(track.name + ".bak").exists()


def test_interactive_dry_run_does_not_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = tmp_path / "track.yml"
    original = "trackData:\n  artist: Artist\n  title: Song\n"
    track.write_text(original, encoding="utf-8")
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "test-key")
    monkeypatch.setattr(
        youtube,
        "search_videos",
        Mock(
            return_value=[
                {
                    "id": "video1",
                    "title": "Song",
                    "channel_title": "Artist",
                    "api_data": {},
                }
            ]
        ),
    )
    proposal_dir = tmp_path / "proposal"
    proposal_dir.mkdir()
    monkeypatch.setattr(youtube.tempfile, "mkdtemp", lambda **kwargs: str(proposal_dir))
    monkeypatch.setattr(
        "builtins.input", Mock(side_effect=AssertionError("Unexpected prompt"))
    )
    assert youtube.run(specific_file=track, limit=1, interactive=True, dry_run=True)
    assert track.read_text(encoding="utf-8") == original
