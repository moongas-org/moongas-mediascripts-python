"""YouTube Data V3 search requests and response validation."""

import logging
import time
from typing import Any, TypedDict

import requests

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"


class YouTubeVideo(TypedDict):
    id: str
    title: str
    channel_title: str
    api_data: dict[str, Any]


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def search_url(query: str, limit: int, api_key: str = "") -> str:
    from urllib.parse import urlencode

    params: dict[str, str] = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": str(max(1, min(limit, 50))),
    }
    if api_key:
        params["key"] = api_key
    return f"{SEARCH_URL}?{urlencode(params)}"


def search_videos(query: str, api_key: str, limit: int) -> list[YouTubeVideo]:
    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": str(max(1, min(limit, 50))),
        "key": api_key,
    }
    while True:
        logger.info(
            "YouTube request: GET %s params=%r",
            SEARCH_URL,
            {**params, "key": "[REDACTED]"},
        )
        response = requests.get(SEARCH_URL, params=params, timeout=30)
        if response.status_code != 429:
            break
        logger.warning(
            "YouTube returned HTTP 429: %s; sleeping for 1 hour before retrying",
            response.text[:500],
        )
        time.sleep(3600)
    if response.status_code != 200:
        raise ValueError(
            f"YouTube returned HTTP {response.status_code}: {response.text[:500]}"
        )
    try:
        payload = response.json()
    except requests.exceptions.JSONDecodeError:
        raise ValueError("YouTube response is not valid JSON") from None
    if not isinstance(payload, dict):
        raise ValueError("YouTube search response must be a JSON object")
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("YouTube search response has no items list")

    videos: list[YouTubeVideo] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        identifier = item.get("id")
        snippet = item.get("snippet")
        if not isinstance(identifier, dict) or not isinstance(snippet, dict):
            continue
        video_id = identifier.get("videoId")
        title = snippet.get("title")
        channel_title = snippet.get("channelTitle")
        if not isinstance(video_id, str) or not video_id.strip():
            continue
        if not isinstance(title, str) or not isinstance(channel_title, str):
            continue
        if video_id in seen:
            continue
        seen.add(video_id)
        videos.append(
            YouTubeVideo(
                id=video_id,
                title=title,
                channel_title=channel_title,
                api_data=item,
            )
        )
    return videos
