from copy import deepcopy

from mediascripts.youtube.track_yaml import (
    count_youtube_entries,
    store_youtube_video,
)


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
