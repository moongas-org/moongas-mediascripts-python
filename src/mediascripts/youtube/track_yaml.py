"""Read track metadata and store unique YouTube streaming entries."""

from collections.abc import Mapping
from typing import Any

from mediascripts.acoustid.recording_yaml import is_list, is_mapping


def youtube_entries(entry: Mapping[str, object]) -> list[dict[str, object]]:
    streaming_data = entry.get("streamingData")
    if not is_list(streaming_data):
        return []
    return [
        item
        for item in streaming_data
        if is_mapping(item) and item.get("streamingService") == "youtube"
    ]


def count_youtube_entries(entry: Mapping[str, object]) -> int:
    ids: set[str] = set()
    for item in youtube_entries(entry):
        video_id = item.get("trackId")
        if isinstance(video_id, str) and video_id.strip():
            ids.add(video_id.strip())
    return len(ids)


def store_youtube_video(
    document: dict[str, object],
    entry: dict[str, object],
    video_id: str,
    track_url: str,
    api_data: dict[str, Any],
) -> bool:
    if any(item.get("trackId") == video_id for item in youtube_entries(entry)):
        return False

    streaming_value = entry.get("streamingData")
    if streaming_value is None:
        streaming_data: list[object] = []
        entry["streamingData"] = streaming_data
    elif is_list(streaming_value):
        streaming_data = streaming_value
    else:
        raise ValueError("streamingData must be a list")

    streaming_data.append(
        {
            "streamingService": "youtube",
            "trackUrl": track_url,
            "trackId": video_id,
            "apiData": api_data,
        }
    )

    identifiers_value = document.get("trackIdData")
    if identifiers_value is None:
        document["trackIdData"] = entry
    elif not is_mapping(identifiers_value):
        raise ValueError("trackIdData must be a mapping")
    elif identifiers_value is not entry:
        document["trackIdData"] = entry
    return True
