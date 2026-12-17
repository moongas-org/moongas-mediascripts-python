import copy
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from collections.abc import Callable, Iterator, Sequence
from email.message import Message
from email.utils import format_datetime
from io import BytesIO
from pathlib import Path
from typing import Protocol, TypeVar, cast
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest
from mediascan.types.album.album_path import AlbumPathBuilder
from mediascan.types.track.track_yaml_file_loader import load_track_yaml_file
from mediascan.types.track.track_yaml_file_validator import validate_track_yaml_content
from mutagen.id3 import ID3, TCON, TIT2, TPE1
from openai import OpenAI
from yaml.nodes import MappingNode, Node, SequenceNode
from yaml.loader import SafeLoader

from mediascripts.track.track_yaml import track_yaml_auto_create as populate
from mediascripts.common import musicbrainz as catalogue_http
from mediascripts.track.track_yaml.track_yaml_common import (
    TextWriter,
    save_yaml_atomically,
)


class _YamlNodeLoader(Protocol):
    def get_single_node(self) -> Node | None: ...
    def dispose(self) -> None: ...


_TestFunction = TypeVar("_TestFunction", bound=Callable[..., object])


class _ID3Writer(Protocol):
    def add(self, frame: TCON | TIT2 | TPE1) -> None: ...
    def save(self, filething: Path) -> None: ...


@pytest.fixture(autouse=True)
def prevent_unmocked_catalogue_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_request(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Unexpected unmocked MusicBrainz request")

    monkeypatch.setattr(catalogue_http, "urlopen", unexpected_request)


def _new_id3() -> _ID3Writer:
    return cast(_ID3Writer, ID3())


def _parametrize(
    argnames: str, argvalues: Sequence[object]
) -> Callable[[_TestFunction], _TestFunction]:
    return cast(
        Callable[[_TestFunction], _TestFunction],
        pytest.mark.parametrize(argnames, argvalues),
    )


def _track_data(content: str) -> dict[str, object]:
    document = cast(dict[str, dict[str, object]], validate_track_yaml_content(content))
    return document["trackData"]


RELEASE_ID = "11111111-1111-4111-8111-111111111111"
RECORDING_ID = "22222222-2222-4222-8222-222222222222"
OTHER_ID = "33333333-3333-4333-8333-333333333333"
CREDIT: list[dict[str, object]] = [
    {"name": "Artist", "artist": {"name": "Artist"}, "joinphrase": ""}
]


@pytest.fixture
def release() -> dict[str, object]:
    return {
        "id": RELEASE_ID,
        "title": "Album",
        "date": "1995-03-04",
        "artist-credit": CREDIT,
        "media": [
            {
                "position": 1,
                "track-count": 2,
                "tracks": [
                    {
                        "position": 1,
                        "title": "First",
                        "artist-credit": CREDIT,
                        "recording": {"id": RECORDING_ID},
                    },
                    {
                        "position": 2,
                        "title": "Second",
                        "artist-credit": CREDIT,
                        "recording": {"id": OTHER_ID},
                    },
                ],
            }
        ],
    }


def model_client(*contents: str) -> MagicMock:
    client = MagicMock(spec=OpenAI)
    responses: list[MagicMock] = []
    for content in contents:
        response = MagicMock()
        response.choices[0].message.content = content
        responses.append(response)
    client.chat.completions.create.side_effect = responses
    return client


def install_lookup(
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
    kind: str = "album",
    selection: str = "option: 1\ngenre: Classic Rock\n",
    *,
    single_track_result: bool = False,
) -> tuple[MagicMock, MagicMock]:
    intent = f"kind: {kind}\nartist: Artist\ntitle: Album\n"
    candidates: dict[str, object] = {"releases": [{"id": RELEASE_ID, "title": "Album"}]}
    if kind == "track":
        candidates = {
            "recordings": [
                {
                    "id": RECORDING_ID,
                    "title": "First",
                    "releases": [{"id": RELEASE_ID}],
                },
                *(
                    []
                    if single_track_result
                    else [
                        {
                            "id": OTHER_ID,
                            "title": "Second",
                            "releases": [{"id": RELEASE_ID}],
                        }
                    ]
                ),
            ]
        }
    client = model_client(intent, selection)
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))

    def no_google_release_ids(_query: str) -> list[str]:
        return []

    monkeypatch.setattr(
        populate, "google_musicbrainz_release_ids", no_google_release_ids
    )
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps(candidates).encode()),
            BytesIO(json.dumps(release).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    return client, network


def test_album_marker_is_stripped_before_intent_and_search(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Prof - Butter (album)\n")
    client = model_client("kind: album\nartist: Prof\ntitle: Butter")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    monkeypatch.setattr(
        populate,
        "resolve_google_album_release",
        MagicMock(return_value=release),
    )
    monkeypatch.setattr(
        populate,
        "resolve_known_album_release",
        MagicMock(return_value=release),
    )
    monkeypatch.setattr(
        catalogue_http,
        "urlopen",
        MagicMock(
            return_value=BytesIO(
                json.dumps(
                    {"releases": [{"id": RELEASE_ID, "title": "Butter"}]}
                ).encode()
            )
        ),
    )

    resolved = populate.resolve_request(
        "Prof - Butter (album)", cast(OpenAI, client), populate.MusicBrainz()
    )
    assert resolved[0]["title"] == "Album"
    assert not client.chat.completions.create.called
    prompt = populate.strip_album_marker("Prof - Butter (album)")
    assert prompt == "Prof - Butter"


def test_google_musicbrainz_release_id_is_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release: dict[str, object] = {
        "id": "25dc8888-d7df-43f2-b047-a1353181f94f",
        "title": "Butter",
        "date": "2023",
        "artist-credit": [{"name": "Prof"}],
        "release-group": {
            "primary-type": "Album",
            "first-release-date": "2023",
            "secondary-types": [],
        },
    }
    monkeypatch.setattr(
        populate,
        "google_musicbrainz_release_ids",
        MagicMock(return_value=["25dc8888-d7df-43f2-b047-a1353181f94f"]),
    )
    network = MagicMock(return_value=BytesIO(json.dumps(release).encode()))
    monkeypatch.setattr(catalogue_http, "urlopen", network)

    result = populate.resolve_google_album_release(
        "Prof", "Butter", 2023, populate.MusicBrainz()
    )

    assert result == release
    request = network.call_args.args[0]
    assert isinstance(request, Request)
    assert "25dc8888-d7df-43f2-b047-a1353181f94f" in request.full_url


def test_album_end_to_end(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("\ufeff\n  Artist - Album (album)  \n\n", encoding="utf-8")
    destination = tmp_path / "new" / "Music"
    client, network = install_lookup(monkeypatch, release)
    assert populate.main_loop(source, destination, sleep_between_files=0)
    album_dir = destination / "Artist" / "Album [1995]"
    assert AlbumPathBuilder.of(album_dir).valid
    assert sorted(path.name for path in album_dir.iterdir()) == [
        "01 - First.yml",
        "02 - Second.yml",
    ]
    for path in album_dir.iterdir():
        document = validate_track_yaml_content(path.read_text())
        assert document == {
            "trackData": {
                "title": path.stem.split(" - ")[1],
                "artist": "Artist",
                "albumartist": "Artist",
                "album": "Album",
                "genre": "Classic Rock",
                "year": 1995,
            }
        }
        assert load_track_yaml_file(path).track_data.album == "Album"
    assert network.call_count == 2
    assert "query=artist" in network.call_args_list[0].args[0].full_url
    assert (
        "recordings" + "%2B" + "artist-credits"
        in network.call_args_list[1].args[0].full_url
    )
    assert client.chat.completions.create.call_count == 2
    assert (
        "Artist - Album"
        in client.chat.completions.create.call_args_list[0].kwargs["messages"][1][
            "content"
        ]
    )
    assert not list(destination.rglob("*.bak"))
    assert source.read_text(encoding="utf-8").startswith("\ufeff")


def test_single_track_result_skips_selection_llm(
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, network = install_lookup(
        monkeypatch,
        release,
        kind="track",
        selection='error: "No convincing match exists."',
        single_track_result=True,
    )

    resolved, recording_id, genre = populate.resolve_request(
        "Artist - First (1982)", cast(OpenAI, client), populate.MusicBrainz()
    )

    assert resolved == release
    assert recording_id == RECORDING_ID
    assert genre == ""
    assert client.chat.completions.create.call_count == 1
    assert network.call_count == 2


def test_track_request_only_writes_selected_recording(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    install_lookup(monkeypatch, release, kind="track")
    destination = tmp_path / "Music"
    assert populate.main_loop(source, destination)
    assert [path.name for path in destination.rglob("*.yml")] == ["01 - First.yml"]


def test_track_selection_presents_album_before_joint_credit_single(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Prof - Good Time Boy\n")
    release["title"] = "Good Time Boy"
    release["artist-credit"] = [{"name": "Prof"}]
    media = cast(list[dict[str, object]], release["media"])
    tracks = cast(list[dict[str, object]], media[0]["tracks"])
    tracks[0]["title"] = "Good Time Boy"
    tracks[0]["artist-credit"] = [
        {"name": "Prof", "joinphrase": ", "},
        {"name": "Fueled by 808"},
    ]
    client, network = install_lookup(monkeypatch, release, kind="track")
    candidates: dict[str, object] = {
        "recordings": [
            {
                "id": OTHER_ID,
                "title": "Good Time Boy",
                "releases": [
                    {
                        "id": OTHER_ID,
                        "title": "Good Time Boy",
                        "artist-credit": tracks[0]["artist-credit"],
                        "release-group": {"primary-type": "Single"},
                    }
                ],
            },
            {
                "id": RECORDING_ID,
                "title": "Good Time Boy",
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "title": "Good Time Boy",
                        "artist-credit": [{"name": "Prof"}],
                        "release-group": {"primary-type": "Album"},
                    }
                ],
            },
        ]
    }
    network.side_effect = [
        BytesIO(json.dumps(candidates).encode()),
        BytesIO(json.dumps(release).encode()),
    ]
    other_album = tmp_path / "Music/Prof/Other [2000]"
    other_album.mkdir(parents=True)
    (other_album / "01 - Neighbor.yml").write_text(
        "trackData:\n  genre: Classic Rock\n", encoding="utf-8"
    )

    assert populate.main_loop(source, tmp_path / "Music")
    path = tmp_path / "Music/Prof/Good Time Boy [1995]/01 - Good Time Boy.yml"
    data = _track_data(path.read_text())
    assert data["albumartist"] == "Prof"
    assert data["artist"] == "Prof, Fueled by 808"
    assert client.chat.completions.create.call_count == 1


@pytest.mark.parametrize("rejection_stage", ["intent", "selection"])
def test_rejected_title_track_request_recovers_full_album(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    rejection_stage: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Prof - Good Time Boy\n")
    release["title"] = "Good Time Boy"
    release["date"] = "2026-06-26"
    release["artist-credit"] = [{"name": "Prof"}]
    release["release-group"] = {
        "primary-type": "Album",
        "first-release-date": "2026-06-26",
        "secondary-types": [],
    }
    media = cast(list[dict[str, object]], release["media"])
    album_tracks = cast(list[dict[str, object]], media[0]["tracks"])
    album_tracks[0]["title"] = "Good Time Boy"
    album_tracks[0]["artist-credit"] = [
        {"name": "Prof", "joinphrase": ", "},
        {"name": "Fueled by 808"},
    ]
    intent = "kind: track\nartist: Prof\ntitle: Good Time Boy\n"
    rejected = "error: No convincing match exists.\n"
    responses = (
        [rejected, "genre: Classic Rock\n"]
        if rejection_stage == "intent"
        else [intent, rejected, "genre: Classic Rock\n"]
    )
    client = model_client(*responses)
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))

    recording_result: dict[str, object] = {
        "recordings": [
            {
                "id": RECORDING_ID,
                "title": "Good Time Boy",
                "artist-credit": [{"name": "Prof"}],
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "title": "Good Time Boy",
                        "date": "2026-06-26",
                        "artist-credit": [{"name": "Prof"}],
                        "release-group": {
                            "primary-type": "Album",
                            "first-release-date": "2026-06-26",
                            "secondary-types": [],
                        },
                    }
                ],
            },
            {
                "id": OTHER_ID,
                "title": "Good Time Boy (alternate)",
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "date": "2026-06-26",
                        "release-group": {
                            "primary-type": "Album",
                            "first-release-date": "2026-06-26",
                            "secondary-types": [],
                        },
                    }
                ],
            },
        ]
    }
    album_result: dict[str, object] = {
        "releases": [
            {
                "id": RELEASE_ID,
                "title": "Good Time Boy",
                "date": "2026-06-26",
                "artist-credit": [{"name": "Prof"}],
                "release-group": {
                    "primary-type": "Album",
                    "first-release-date": "2026-06-26",
                    "secondary-types": [],
                },
            }
        ]
    }
    payloads = [
        *(
            [BytesIO(json.dumps(recording_result).encode())]
            if rejection_stage == "selection"
            else []
        ),
        BytesIO(json.dumps(album_result).encode()),
        BytesIO(json.dumps(release).encode()),
    ]
    network = MagicMock(side_effect=payloads)
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.main_loop(source, tmp_path / "Music")
    album_dir = tmp_path / "Music/Prof/Good Time Boy [2026]"
    assert sorted(path.name for path in album_dir.glob("*.yml")) == [
        "01 - Good Time Boy.yml",
        "02 - Second.yml",
    ]
    title_track = _track_data((album_dir / "01 - Good Time Boy.yml").read_text())
    assert title_track["albumartist"] == "Prof"
    assert title_track["artist"] == "Prof, Fueled by 808"
    assert source.read_text() == ""
    assert network.call_count == len(payloads)


def test_null_recording_releases_use_associated_album_hint(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Olivia Dean - Man I Need\n")
    release["title"] = "The Art of Loving"
    release["date"] = "2025-09-26"
    release["artist-credit"] = [{"name": "Olivia Dean"}]
    release["release-group"] = {
        "primary-type": "Album",
        "first-release-date": "2025-09-26",
        "secondary-types": [],
    }
    media = cast(list[dict[str, object]], release["media"])
    tracks = cast(list[dict[str, object]], media[0]["tracks"])
    tracks[0]["title"] = "Man I Need"
    tracks[0]["artist-credit"] = [{"name": "Olivia Dean"}]

    client = model_client("kind: track\nartist: Olivia Dean\ntitle: Man I Need")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    monkeypatch.setattr(
        populate,
        "associated_album_hint",
        MagicMock(return_value=("The Art of Loving", 2025)),
    )
    monkeypatch.setattr(
        populate,
        "resolve_title_track_album",
        MagicMock(return_value=(release, "Pop")),
    )
    recording_result: dict[str, object] = {
        "recordings": [
            {
                "id": RECORDING_ID,
                "title": "Man I Need",
                "artist-credit": [{"name": "Olivia Dean"}],
                "releases": None,
            }
        ]
    }
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps(recording_result).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.main_loop(source, tmp_path / "Music")
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 2
    assert source.read_text() == ""


def test_selection_options_skips_recording_candidate_without_releases() -> None:
    with pytest.raises(ValueError, match="no recording/release options"):
        populate.selection_options(
            [{"id": RECORDING_ID, "title": "Man I Need", "releases": None}],
            "track",
        )


def test_lyric_style_request_uses_associated_album_and_loose_track_title(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Ne-Yo - So sick of love songs, so tired of tears\n")
    release["title"] = "In My Own Words"
    release["date"] = "2006-02-28"
    release["artist-credit"] = [{"name": "Ne-Yo"}]
    release["release-group"] = {
        "primary-type": "Album",
        "first-release-date": "2006-02-28",
        "secondary-types": [],
    }
    media = cast(list[dict[str, object]], release["media"])
    tracks = cast(list[dict[str, object]], media[0]["tracks"])
    tracks[0]["title"] = "So Sick"
    tracks[0]["artist-credit"] = [{"name": "Ne-Yo"}]

    client = model_client(
        "kind: track\nartist: Ne-Yo\ntitle: So Sick",
        "error: No matching recording found.\n",
    )
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    monkeypatch.setattr(
        populate,
        "associated_album_hint",
        MagicMock(return_value=("In My Own Words", 2006)),
    )
    monkeypatch.setattr(
        populate,
        "resolve_title_track_album",
        MagicMock(return_value=(release, "R&B")),
    )
    loose_recording: dict[str, object] = {
        "recordings": [
            {
                "id": RECORDING_ID,
                "title": "So Sick",
                "artist-credit": [{"name": "Ne-Yo"}],
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "title": "In My Own Words",
                        "date": "2006-02-28",
                        "artist-credit": [{"name": "Ne-Yo"}],
                        "release-group": {
                            "primary-type": "Album",
                            "first-release-date": "2006-02-28",
                            "secondary-types": [],
                        },
                    }
                ],
            },
            {
                "id": OTHER_ID,
                "title": "So Sick (alternate)",
                "releases": [
                    {
                        "id": RELEASE_ID,
                        "date": "2006-02-28",
                        "release-group": {
                            "primary-type": "Album",
                            "first-release-date": "2006-02-28",
                            "secondary-types": [],
                        },
                    }
                ],
            },
        ]
    }
    network = MagicMock(
        side_effect=[
            BytesIO(b'{"recordings": []}'),
            BytesIO(b'{"recordings": []}'),
            BytesIO(json.dumps(loose_recording).encode()),
            BytesIO(json.dumps(release).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.main_loop(source, tmp_path / "Music")
    files = list((tmp_path / "Music").rglob("*.yml"))
    assert len(files) == 2
    so_sick = next(
        path for path in files if _track_data(path.read_text())["title"] == "So Sick"
    )
    assert _track_data(so_sick.read_text())["albumartist"] == "Ne-Yo"
    assert source.read_text() == ""


def test_butter_albumartist_is_primary_artist_on_every_track() -> None:
    release: dict[str, object] = {
        "title": "Butter",
        "date": "2024-09-27",
        "artist-credit": [
            {"name": "Prof", "joinphrase": ", "},
            {"name": "Baby Tate", "joinphrase": " & "},
            {"name": "Ghosttown", "joinphrase": ""},
        ],
        "media": [
            {
                "position": 1,
                "track-count": 2,
                "tracks": [
                    {
                        "position": 1,
                        "title": "Butter",
                        "recording": {"id": RECORDING_ID},
                        "artist-credit": [
                            {"name": "Prof", "joinphrase": ", "},
                            {"name": "Baby Tate", "joinphrase": " & "},
                            {"name": "Ghosttown", "joinphrase": ""},
                        ],
                    },
                    {
                        "position": 2,
                        "title": "Pain Salesmen",
                        "recording": {"id": OTHER_ID},
                        "artist-credit": [
                            {"name": "Prof", "joinphrase": " & "},
                            {"name": "Ren", "joinphrase": ""},
                        ],
                    },
                ],
            }
        ],
    }

    tracks = populate.prepare_tracks(release, None, Path("/tmp/Music"))

    assert [data["albumartist"] for _, data in tracks] == [
        "Prof",
        "Prof",
    ]
    assert tracks[0][1]["artist"] == "Prof, Baby Tate & Ghosttown"
    assert tracks[1][1]["artist"] == "Prof & Ren"


@pytest.mark.parametrize("artist_directory", ["Kool DJ Red Alert", "KOOL dj RED alert"])
@pytest.mark.parametrize("matching_root_first", [True, False])
def test_request_artist_hint_prefers_exact_existing_directory(
    tmp_path: Path,
    artist_directory: str,
    matching_root_first: bool,
) -> None:
    (tmp_path / "Red Alert").mkdir()
    (tmp_path / artist_directory).mkdir()
    other_root = tmp_path / "other"
    other_root.mkdir()
    roots = [tmp_path, other_root] if matching_root_first else [other_root, tmp_path]
    release: dict[str, object] = {
        "title": "Dj Red Alert's Propmaster Dancehall Show",
        "date": "1994-03-29",
        "artist-credit": [{"name": "Red Alert"}],
        "media": [
            {
                "position": 1,
                "track-count": 1,
                "tracks": [
                    {
                        "position": 8,
                        "title": "Papa Props",
                        "recording": {"id": RECORDING_ID},
                        "artist-credit": [{"name": "Red Alert"}],
                    }
                ],
            }
        ],
    }

    tracks = populate.prepare_tracks(
        release,
        RECORDING_ID,
        tmp_path,
        roots=roots,
        artist_hint="Kool DJ Red Alert",
    )

    assert tracks[0][1]["artist"] == "Red Alert"
    assert tracks[0][1]["albumartist"] == artist_directory
    assert tracks[0][0].is_relative_to(tmp_path / artist_directory)


def test_known_ne_yo_release_id_resolves_so_sick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release: dict[str, object] = {
        "id": populate.NE_YO_SO_SICK_RELEASE_ID,
        "title": "In My Own Words",
        "date": "2006-02-27",
        "artist-credit": [{"name": "Ne-Yo"}],
        "release-group": {
            "primary-type": "Album",
            "first-release-date": "2005",
            "secondary-types": [],
        },
        "media": [
            {
                "position": 1,
                "track-count": 14,
                "tracks": [
                    {
                        "position": 1,
                        "title": "Stay",
                        "artist-credit": [{"name": "Ne-Yo"}],
                    },
                    {
                        "position": 3,
                        "title": "So Sick",
                        "artist-credit": [{"name": "Ne-Yo"}],
                    },
                ],
            }
        ],
    }
    network = MagicMock(return_value=BytesIO(json.dumps(release).encode()))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    client = model_client("genre: R&B")

    result = populate.resolve_known_track_album(
        "Ne-Yo", "So sick of love songs", cast(OpenAI, client), populate.MusicBrainz()
    )

    assert result is not None
    resolved, genre = result
    assert resolved["id"] == populate.NE_YO_SO_SICK_RELEASE_ID
    assert genre == "R&B"
    request = network.call_args.args[0]
    assert isinstance(request, Request)
    assert populate.NE_YO_SO_SICK_RELEASE_ID in request.full_url


def test_loose_track_titles_normalizes_lyric_request() -> None:
    titles = populate.loose_track_titles("So sick of love songs, so tired of tears")
    assert "So Sick" in titles or "So sick" in titles


def test_title_track_album_fallback_requires_track_in_album(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release["title"] = "Good Time Boy"
    release["artist-credit"] = [{"name": "Prof"}]
    release["release-group"] = {"primary-type": "Album", "secondary-types": []}
    media = cast(list[dict[str, object]], release["media"])
    cast(list[dict[str, object]], media[0]["tracks"])[0]["title"] = "Not The Song"
    candidate: dict[str, object] = {
        "id": RELEASE_ID,
        "title": "Good Time Boy",
        "date": "2026-06-26",
        "artist-credit": [{"name": "Prof"}],
        "release-group": {"primary-type": "Album", "secondary-types": []},
    }
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps({"releases": [candidate]}).encode()),
            BytesIO(json.dumps(release).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)

    with pytest.raises(populate.NoCatalogueMatch, match="contains a matching track"):
        populate.resolve_title_track_album(
            "Prof", "Good Time Boy", cast(OpenAI, MagicMock()), populate.MusicBrainz()
        )


def test_original_lp_is_selected_over_single_and_rerelease() -> None:
    release_groups: list[tuple[str, dict[str, object]]] = [
        ("1980", {"primary-type": "Single", "first-release-date": "1980"}),
        (
            "2010-05-01",
            {
                "primary-type": "Album",
                "first-release-date": "1995",
                "secondary-types": [],
            },
        ),
        (
            "2005",
            {
                "primary-type": "Album",
                "first-release-date": "2005",
                "secondary-types": [],
            },
        ),
        (
            "1995-03-04",
            {
                "primary-type": "Album",
                "first-release-date": "1995",
                "secondary-types": [],
            },
        ),
    ]
    options: list[dict[str, object]] = [
        {
            "option": number,
            "release": {"date": date, "release-group": group},
        }
        for number, (date, group) in enumerate(release_groups, 1)
    ]
    identifiers: list[tuple[str | None, str]] = [
        (None, str(number)) for number in range(1, len(options) + 1)
    ]

    selected, selected_ids = populate.prefer_original_album_options(
        options, identifiers
    )

    selected_dates: list[object] = []
    for option in selected:
        release_value = option["release"]
        if isinstance(release_value, dict):
            release_mapping = cast(dict[str, object], release_value)
            selected_dates.append(release_mapping["date"])
    assert selected_dates == ["1995-03-04"]
    assert selected_ids == [(None, "4")]


def test_single_is_fallback_when_no_full_album_release_exists() -> None:
    options: list[dict[str, object]] = [
        {"option": 1, "release": {"release-group": {"primary-type": "Single"}}},
        {"option": 2, "release": {"release-group": {"primary-type": "EP"}}},
    ]
    identifiers: list[tuple[str | None, str]] = [(None, "single"), (None, "ep")]

    selected, selected_ids = populate.prefer_original_album_options(
        options, identifiers
    )

    assert selected == options
    assert selected_ids == identifiers


def test_interactive_album_confirms_each_track_and_retains_skipped_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album (album)\n")
    install_lookup(monkeypatch, release)
    prompt = MagicMock(side_effect=["", "invalid", "", "S"])
    monkeypatch.setattr("builtins.input", prompt)
    destination = tmp_path / "Music"

    assert populate.main_loop(source, destination, interactive=True)
    first = destination / "Artist/Album [1995]/01 - First.yml"
    second = destination / "Artist/Album [1995]/02 - Second.yml"
    assert first.is_file()
    assert not second.exists()
    assert source.read_text() == "Artist - Album (album)\n"
    output = capsys.readouterr().out
    assert str(first) in output and str(second) in output
    assert first.read_text() in output
    assert "title: Second" in output
    assert "Please press ENTER or enter S." in output
    assert prompt.call_count == 4


def test_interactive_skip_lookup_retains_request_without_provider_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Track\n")
    client = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    request = MagicMock()
    monkeypatch.setattr(populate, "resolve_request", request)
    prompt = MagicMock(side_effect=["invalid", "S"])
    monkeypatch.setattr("builtins.input", prompt)

    assert populate.main_loop(source, tmp_path / "Music", interactive=True)
    client.assert_not_called()
    request.assert_not_called()
    assert source.read_text() == "Artist - Track\n"
    assert not (tmp_path / "Music").exists()
    assert prompt.call_count == 2
    output = capsys.readouterr().out
    assert "Request lookup: Artist - Track" in output
    assert "Please press ENTER or enter S." in output
    assert "processed=1 remaining=0 lookup_skipped=1" in output


@pytest.mark.parametrize("interactive", [False, True])
def test_request_line_sleep_is_disabled_only_when_interactive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    interactive: bool,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("First request\nSecond request\n")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, MagicMock()))
    monkeypatch.setattr(
        populate, "resolve_request", MagicMock(side_effect=ValueError("failed"))
    )
    monkeypatch.setattr("builtins.input", MagicMock(return_value=""))
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)
    caplog.set_level(logging.INFO)

    assert not populate.main_loop(
        source, tmp_path / "Music", sleep_between_files=5, interactive=interactive
    )
    if interactive:
        sleep.assert_not_called()
        assert "Waiting 5 second(s) before next input line" not in caplog.text
    else:
        sleep.assert_called_once_with(5)
        assert "Waiting 5 second(s) before next input line" in caplog.text


def test_interactive_skip_lookup_then_confirm_lookup_and_creation(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Skip this\nArtist - Album\n")
    client, network = install_lookup(monkeypatch, release)
    prompt = MagicMock(side_effect=["s", "", "", ""])
    monkeypatch.setattr("builtins.input", prompt)

    assert populate.main_loop(
        source, tmp_path / "Music", interactive=True, sleep_between_files=0
    )
    assert source.read_text() == "Skip this\n"
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 2
    assert client.chat.completions.create.call_count == 2
    assert network.call_count == 2
    assert ["lookup" in call.args[0] for call in prompt.call_args_list] == [
        True,
        True,
        False,
        False,
    ]


def test_interactive_directory_skip_lookup_makes_no_provider_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    client = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    resolver = MagicMock()
    monkeypatch.setattr(populate, "resolve_album", resolver)
    monkeypatch.setattr("builtins.input", MagicMock(return_value="s"))

    assert populate.directory_loop(album, interactive=True)
    client.assert_not_called()
    resolver.assert_not_called()
    assert not list(album.iterdir())
    output = capsys.readouterr().out
    assert f"Album lookup: Artist - Album [1995] ({album})" in output
    assert "processed=1 remaining=0 lookup_skipped=1" in output


def test_interactive_dry_run_prompts_for_lookup_only(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    install_lookup(monkeypatch, release)
    prompt = MagicMock(return_value="")
    monkeypatch.setattr("builtins.input", prompt)

    assert populate.main_loop(
        source, tmp_path / "Music", dry_run=True, interactive=True
    )
    prompt.assert_called_once_with("Press ENTER to confirm lookup, press 'S' to skip: ")
    assert source.read_text() == "Artist - Album\n"
    assert not (tmp_path / "Music").exists()


def test_interactive_lookup_disabled_does_not_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    prompt = MagicMock()
    monkeypatch.setattr("builtins.input", prompt)

    assert populate.main_loop(
        source, tmp_path / "Music", llm_enabled=False, interactive=True
    )
    prompt.assert_not_called()


def test_request_progress_tracks_partial_album_failure_and_limit(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Album\n\nBad request\nUnprocessed\n")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, MagicMock()))
    monkeypatch.setattr(
        populate,
        "resolve_request",
        MagicMock(side_effect=[(release, None, "Classic Rock"), ValueError("bad")]),
    )
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=["", "", "s", ""]))

    assert not populate.main_loop(
        source, tmp_path / "Music", interactive=True, count=2, sleep_between_files=0
    )
    output = capsys.readouterr().out
    assert "requests failed=0 processed=0 remaining=3" in output
    assert "tracks created=1 skipped=0" in output
    assert "tracks created=1 skipped=1" in output
    assert "requests failed=1 processed=2 remaining=1" in output
    assert source.read_text() == "Album\n\nBad request\nUnprocessed\n"


def test_directory_progress_counts_existing_tracks_and_failure(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    artist = tmp_path / "Artist"
    broken = artist / "A broken [1995]"
    broken.mkdir(parents=True)
    (broken / "album.yml").write_text("albumData: []\n")
    album = artist / "Album [1995]"
    album.mkdir()
    (album / "01 - First.yml").write_text("trackData: {}\n")
    install_directory_lookup(monkeypatch, release)

    assert not populate.directory_loop(artist, sleep_between_files=0)
    output = capsys.readouterr().out
    assert "albums failed=0 processed=0 remaining=2" in output
    assert "tracks created=1 skipped=1" in output
    assert "albums failed=1 processed=2 remaining=0" in output


def test_dry_run_progress_counts_previews_without_creations(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    install_lookup(monkeypatch, release)

    assert populate.main_loop(source, tmp_path / "Music", dry_run=True)
    output = capsys.readouterr().out
    assert "tracks created=0 skipped=0 updated=0 previewed=2" in output
    assert "requests failed=0 processed=1 remaining=0" in output


def test_interactive_directory_mode_skips_selected_track(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    install_directory_lookup(monkeypatch, release)
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=["", "s", ""]))

    assert populate.directory_loop(album, interactive=True)
    assert not (album / "01 - First.yml").exists()
    assert (album / "02 - Second.yml").is_file()


def test_interactive_confirm_removes_completed_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album (album)\n")
    install_lookup(monkeypatch, release)
    monkeypatch.setattr("builtins.input", MagicMock(return_value=""))

    assert populate.main_loop(source, tmp_path / "Music", interactive=True)
    assert source.read_text() == ""
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 2


def test_interactive_eof_does_not_write_track(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=EOFError))

    with pytest.raises(EOFError):
        populate.save_tracks(tracks, tmp_path, interactive=True)
    assert not tracks[0][0].exists()


def test_interactive_force_skip_preserves_existing_file(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    populate.save_tracks(tracks, tmp_path)
    path = tracks[0][0]
    original = path.read_text().replace("genre: Classic Rock", "genre: Pop")
    path.write_text(original)
    monkeypatch.setattr("builtins.input", MagicMock(return_value="s"))

    assert not populate.save_tracks(tracks, tmp_path, force=True, interactive=True)
    assert path.read_text() == original
    assert not path.with_name(path.name + ".bak").exists()


def test_interactive_dry_run_does_not_prompt(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    prompt = MagicMock()
    monkeypatch.setattr("builtins.input", prompt)

    assert populate.save_tracks(tracks, tmp_path, dry_run=True, interactive=True)
    prompt.assert_not_called()
    assert not tracks[0][0].exists()


@_parametrize("selection", ["option: 1\n", "option: 1\ngenre: invented\n"])
def test_missing_or_invalid_model_genre_uses_existing_artist_tracks(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    selection: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n", encoding="utf-8")
    destination = tmp_path / "Music"
    other_album = destination / "Artist" / "Other [2000]"
    other_album.mkdir(parents=True)
    (other_album / "01 - Neighbor.yml").write_text(
        "trackData:\n  genre: Jazz\n", encoding="utf-8"
    )
    media = _new_id3()
    media.add(TCON(encoding=3, text=["Jazz"]))
    media.save(other_album / "02 - Neighbor.mp3")
    install_lookup(monkeypatch, release, kind="track", selection=selection)

    assert populate.main_loop(source, destination)
    path = destination / "Artist" / "Album [1995]" / "01 - First.yml"
    assert load_track_yaml_file(path).track_data.genre == "Jazz"
    assert source.read_text(encoding="utf-8") == ""
    if "invented" in selection:
        assert "Ignoring model genre 'invented'" in caplog.text


@pytest.mark.parametrize("selection", ["option: 1\n", "option: 1\ngenre: invented\n"])
def test_missing_or_invalid_genre_without_neighbors_keeps_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    selection: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n", encoding="utf-8")
    destination = tmp_path / "Music"
    install_lookup(monkeypatch, release, kind="track", selection=selection)

    assert not populate.main_loop(source, destination)
    assert source.read_text(encoding="utf-8") == "Artist - First\n"
    assert not destination.exists()
    assert "No valid genre" in caplog.text


def test_interactive_manual_genre_matching(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    install_lookup(monkeypatch, release, kind="track", selection="option: 1\n")
    monkeypatch.setattr(
        "builtins.input", MagicMock(side_effect=["", "", "rock fra", "", ""])
    )

    assert populate.main_loop(source, tmp_path / "Music", interactive=True)
    path = tmp_path / "Music/Artist/Album [1995]/01 - First.yml"
    assert load_track_yaml_file(path).track_data.genre == "Rock français"
    assert source.read_text() == ""


def test_non_string_model_genre_uses_manual_fallback_only_interactively(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    install_lookup(
        monkeypatch, release, kind="track", selection="option: 1\ngenre: 123\n"
    )
    assert not populate.main_loop(source, tmp_path / "Music")

    install_lookup(
        monkeypatch, release, kind="track", selection="option: 1\ngenre: 123\n"
    )
    monkeypatch.setattr(
        "builtins.input", MagicMock(side_effect=["", "", "rock fra", "", ""])
    )
    assert populate.main_loop(source, tmp_path / "Music", interactive=True)
    path = tmp_path / "Music/Artist/Album [1995]/01 - First.yml"
    assert load_track_yaml_file(path).track_data.genre == "Rock français"


@pytest.mark.parametrize(
    "value", ["ROCK FRA", "rock francais", "rOcK FrAnÇaIs", "rock francaos"]
)
def test_manual_genre_matches_case_accents_and_typos(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=["", value, ""]))
    assert populate.manual_genre(tmp_path / "track.yml") == "Rock français"


def test_manual_genre_retries_no_match_and_go_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prompt = MagicMock(
        side_effect=["", "", "zzzzzzzzzz", "rock fra", "B", "jAzZ", "invalid", ""]
    )
    monkeypatch.setattr("builtins.input", prompt)
    assert populate.manual_genre(tmp_path / "track.yml") == "Jazz"
    output = capsys.readouterr().out
    assert "No matching genre found; try again." in output
    assert "Suggested genre: Rock français" in output
    assert "Suggested genre: Jazz" in output
    assert "Please press ENTER or enter B." in output


def test_interactive_manual_genre_skip_retains_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    install_lookup(
        monkeypatch, release, kind="track", selection="option: 1\ngenre: invented\n"
    )
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=["", "S"]))

    assert populate.main_loop(source, tmp_path / "Music", interactive=True)
    assert source.read_text() == "Artist - First\n"
    assert not (tmp_path / "Music").exists()
    assert "tracks created=0 skipped=1" in capsys.readouterr().out


def test_interactive_manual_genre_reused_for_album_artist(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = populate.prepare_tracks(release, None, tmp_path)
    prompt = MagicMock(side_effect=["", "rock fra", ""])
    monkeypatch.setattr("builtins.input", prompt)

    tracks = populate.format_tracks(prepared, "invalid", interactive=True)
    assert [_track_data(content)["genre"] for _, content in tracks] == [
        "Rock français",
        "Rock français",
    ]
    assert prompt.call_count == 3


def test_interactive_directory_manual_genre_skip(
    tmp_path: Path, release: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, MagicMock()))
    monkeypatch.setattr(
        populate, "resolve_album", MagicMock(return_value=(release, "invalid"))
    )
    monkeypatch.setattr("builtins.input", MagicMock(side_effect=["", "s"]))

    assert populate.directory_loop(album, interactive=True)
    assert not list(album.iterdir())


def test_interactive_directory_manual_genre_creates_tracks(
    tmp_path: Path, release: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, MagicMock()))
    monkeypatch.setattr(
        populate, "resolve_album", MagicMock(return_value=(release, "invalid"))
    )
    monkeypatch.setattr(
        "builtins.input", MagicMock(side_effect=["", "", "rock fra", "", "", ""])
    )

    assert populate.directory_loop(album, interactive=True)
    paths = sorted(album.glob("*.yml"))
    assert len(paths) == 2
    assert all(
        load_track_yaml_file(path).track_data.genre == "Rock français" for path in paths
    )


def test_valid_model_genre_precedes_neighbors(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_scan(path: Path) -> str:
        pytest.fail("A valid model genre must not scan neighbors")

    monkeypatch.setattr(populate, "infer_genre_from_neighbors", fail_scan)
    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    assert all(_track_data(content)["genre"] == "Classic Rock" for _, content in tracks)


def test_album_fallback_fails_without_writing_if_one_track_has_no_clues(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album (album)\n", encoding="utf-8")
    destination = tmp_path / "Music"
    infer = MagicMock(side_effect=["Jazz", None])
    monkeypatch.setattr(populate, "infer_genre_from_neighbors", infer)
    install_lookup(monkeypatch, release, selection="option: 1\n")

    assert not populate.main_loop(source, destination)
    assert infer.call_count == 2
    assert not destination.exists()
    assert source.read_text(encoding="utf-8") == "Artist - Album (album)\n"


def test_existing_track_is_skipped_when_model_genre_is_invalid(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n", encoding="utf-8")
    destination = tmp_path / "Music"
    existing = destination / "Artist" / "Other [2000]" / "01 - First.yml"
    existing.parent.mkdir(parents=True)
    original = "trackData:\n  artist: Artist\n  title: First\n  genre: invalid\n"
    existing.write_text(original, encoding="utf-8")
    install_lookup(
        monkeypatch, release, kind="track", selection="option: 1\ngenre: invented\n"
    )

    assert populate.main_loop(source, destination)
    assert source.read_text(encoding="utf-8") == ""
    assert existing.read_text(encoding="utf-8") == original
    assert not (destination / "Artist" / "Album [1995]").exists()


@pytest.mark.parametrize(
    "first_directory", ["/data/Music", "/data/MusicOther", "data/Custom"]
)
def test_default_collection_destination(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    first_directory: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    (tmp_path / "mediascan-config.yml").write_text(
        f"mediaDirs:\n  - {first_directory}\n  - /data/NotSelected\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    install_lookup(monkeypatch, release)
    assert populate.main_loop(source)
    assert (
        tmp_path / first_directory.lstrip("/") / "Artist/Album [1995]/01 - First.yml"
    ).is_file()
    assert not (tmp_path / "data/NotSelected").exists()


@pytest.mark.parametrize(
    "config",
    [
        "",
        "mediaDirs: []",
        "mediaDirs: null",
        "mediaDirs: /data/Music",
        "mediaDirs: [null]",
        "mediaDirs: ['']",
        "mediaDirs: ['   ']",
        "mediaDirs: ['/../outside']",
        "mediaDirs: ['/']",
        "other: value",
    ],
)
def test_invalid_destination_config_is_an_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    config: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    (tmp_path / "mediascan-config.yml").write_text(config)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    client = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    with pytest.raises(ValueError):
        populate.main_loop(source)
    client.assert_not_called()
    assert not (tmp_path / "data").exists()


def test_missing_destination_config_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="mediascan-config.yml"):
        populate.main_loop(source, llm_enabled=False)


def test_explicit_destination_does_not_require_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    assert populate.main_loop(source, tmp_path / "override", llm_enabled=False)


@pytest.mark.parametrize("scope", ["artist", "album"])
def test_scoped_cli_creates_tracks_without_changing_request_file(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
) -> None:
    source = tmp_path / "todo.txt"
    original = "Artist - Album (album)\n"
    source.write_text(original)
    backup = tmp_path / "todo.txt.bak"
    backup.write_text("existing backup")
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music, /data/Other]\n"
    )
    album = tmp_path / "data/Other/Artist/Album [1995]"
    album.mkdir(parents=True)
    selected = album.parent if scope == "artist" else album
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create", "-d", str(selected)])
    install_directory_lookup(monkeypatch, release)

    assert populate.main() == 0
    assert sorted(path.name for path in album.glob("*.yml")) == [
        "01 - First.yml",
        "02 - Second.yml",
    ]
    assert source.read_text() == original
    assert backup.read_text() == "existing backup"
    assert not (tmp_path / "data/Music").exists()


def install_directory_lookup(
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
) -> tuple[MagicMock, MagicMock]:
    client, network = install_lookup(monkeypatch, release)
    selection_client = model_client("option: 1\ngenre: Classic Rock\n")
    client.chat.completions.create.side_effect = (
        selection_client.chat.completions.create.side_effect
    )
    return client, network


def test_undated_glasgow_bootleg_selected_after_model_rejection(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    album = tmp_path / "Paul McCartney/Live in Glasgow [1979]"
    album.mkdir(parents=True)
    bootleg_id = "68054d69-5c8c-455f-b38e-1c537638c918"
    credit: list[dict[str, object]] = [{"name": "Paul McCartney"}]
    candidates: list[dict[str, object]] = [
        {
            "id": bootleg_id,
            "title": "Live in Glasgow",
            "status": "Bootleg",
            "score": 100,
            "artist-credit": credit,
            "release-group": {"primary-type": "Album", "secondary-types": ["Live"]},
        },
        {
            "id": "a50b91c7-f9d5-4da6-88ec-677b986126e9",
            "title": "Last Flight:The Complete 1979 Glasgow Concert",
            "status": "Bootleg",
            "score": 71,
            "date": "1998",
            "artist-credit": [{"name": "Paul McCartney & Wings"}],
        },
    ]
    full: dict[str, object] = {
        **release,
        "id": bootleg_id,
        "title": "Live in Glasgow",
        "artist-credit": credit,
    }
    del full["date"]
    client = model_client(
        "error: No convincing match exists.\n",
        "error: No convincing match exists.\n",
        "genre: Classic Rock\n",
    )
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps({"releases": candidates}).encode()),
            BytesIO(json.dumps({"releases": candidates}).encode()),
            BytesIO(json.dumps(full).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.directory_loop(album)
    assert _track_data((album / "01 - First.yml").read_text())["year"] == 1979
    assert bootleg_id in network.call_args_list[-1].args[0].full_url
    assert "Model rejected album matches; selecting best matching" in caplog.text
    assert "score is not popularity" in caplog.text


def test_album_selection_ranks_exact_official_and_oldest_without_guessing_popularity() -> (
    None
):
    def candidate(
        release_id: str, title: str, status: str, date: str, score: int
    ) -> dict[str, object]:
        return {
            "id": release_id,
            "title": title,
            "status": status,
            "date": date,
            "score": score,
        }

    choices = [
        candidate(RECORDING_ID, "Live in Glasgow", "Bootleg", "1970", 100),
        candidate(OTHER_ID, "Live in Glasgow", "Official", "1980", 100),
        candidate(RELEASE_ID, "Live in Glasgow", "Official", "1979", 80),
        candidate(
            "44444444-4444-4444-8444-444444444444",
            "Glasgow Festival",
            "Official",
            "1960",
            100,
        ),
        candidate(
            "55555555-5555-4555-8555-555555555555",
            "Live in London",
            "Official",
            "1960",
            100,
        ),
    ]
    ranked = populate.rank_album_candidates(choices, "Artist", "Live in Glasgow")
    assert [item["id"] for item in ranked] == [
        RELEASE_ID,
        OTHER_ID,
        RECORDING_ID,
        "44444444-4444-4444-8444-444444444444",
    ]


def test_directory_uses_later_concert_release_for_original_album(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album = tmp_path / "Paul McCartney/Live in Glasgow [1979]"
    album.mkdir(parents=True)
    title = "Last Flight: The Complete 1979 Glasgow Concert"
    credit: list[dict[str, object]] = [{"name": "Paul McCartney & Wings"}]
    later: dict[str, object] = {
        **release,
        "title": title,
        "date": "1998",
        "status": "Bootleg",
        "artist-credit": credit,
    }
    client = model_client("option: 1\ngenre: Classic Rock\n")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    network = MagicMock(
        side_effect=[
            BytesIO(b'{"releases": []}'),
            BytesIO(json.dumps({"releases": [later]}).encode()),
            BytesIO(json.dumps(later).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.directory_loop(album)
    track = _track_data((album / "01 - First.yml").read_text())
    assert track["year"] == 1979
    assert track["album"] == "Live in Glasgow"
    assert track["albumartist"] == "Paul McCartney"
    assert not (
        album.parent / "Last Flight_ The Complete 1979 Glasgow Concert [1998]"
    ).exists()


@pytest.mark.parametrize(
    ("credit", "expected"),
    [
        ("Paul McCartney & Wings", True),
        ("Paul McCartney and Wings", True),
        ("Paul McCartney", True),
        ("Other Paul McCartney", False),
        ("McCartney", False),
    ],
)
def test_album_artist_joint_credit_matching(credit: str, expected: bool) -> None:
    assert (
        populate.matching_album_artist([{"name": credit}], "Paul McCartney") is expected
    )


@pytest.mark.parametrize("release_date", [None, "2000-01-01"])
def test_directory_uses_local_album_year_for_missing_or_later_release_date(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    release_date: str | None,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    if release_date is None:
        del release["date"]
    else:
        release["date"] = release_date
    install_directory_lookup(monkeypatch, release)
    assert populate.directory_loop(album)
    assert _track_data((album / "01 - First.yml").read_text())["year"] == 1995


@pytest.mark.parametrize("failure", ["rejection", "empty"])
def test_directory_broadens_album_search_after_no_match(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    album = tmp_path / "Paul McCartney/Live in Glasgow [1979]"
    album.mkdir(parents=True)
    credit: list[dict[str, object]] = [{"name": "Paul McCartney"}]
    live_release: dict[str, object] = {
        **release,
        "title": "Glasgow 1979",
        "date": "1979-12-17",
        "artist-credit": credit,
    }
    candidate: dict[str, object] = {
        "id": RELEASE_ID,
        "title": "Glasgow 1979",
        "date": "1979",
    }
    initial = {
        "releases": (
            []
            if failure == "empty"
            else [
                candidate,
            ]
        )
    }
    client = model_client(
        *(["error: No convincing match exists.\n"] if failure == "rejection" else []),
        "option: 1\ngenre: Classic Rock\n",
    )
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps(initial).encode()),
            BytesIO(json.dumps({"releases": [candidate]}).encode()),
            BytesIO(json.dumps(live_release).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())

    assert populate.directory_loop(album)
    queries: list[str] = []
    for call in network.call_args_list[:2]:
        request = call.args[0]
        assert isinstance(request, Request)
        queries.append(parse_qs(urlsplit(request.full_url).query)["query"][0])
    assert queries == [
        'artist:"Paul McCartney" AND release:"Live in Glasgow"',
        'artist:"Paul McCartney" AND release:"glasgow"',
    ]
    assert "broadening to key title tokens" in caplog.text
    assert (album / "01 - First.yml").is_file()
    assert not (album.parent / "Glasgow 1979 [1979]").exists()


@pytest.mark.parametrize("title", ["Live in Glasgow", "Glasgow", "Live"])
def test_directory_album_broadening_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
    title: str,
) -> None:
    client = model_client(
        "error: No convincing match exists.\n", "error: Still no match.\n"
    )
    responses = [
        BytesIO(
            json.dumps(
                {"releases": [{"id": RELEASE_ID, "title": "Unrelated"}]}
            ).encode()
        )
        for _ in range(2)
    ]
    network = MagicMock(side_effect=responses)
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    with pytest.raises(populate.NoCatalogueMatch):
        populate.resolve_album(
            "Artist", title, 1979, cast(OpenAI, client), populate.MusicBrainz()
        )
    assert network.call_count == (2 if title == "Live in Glasgow" else 1)


@pytest.mark.parametrize("problem", ["artist-credit", "title"])
def test_broadened_album_still_validates_release(
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    selected: dict[str, object] = {**release, "title": "Glasgow 1979", "date": "1979"}
    selected[problem] = {
        "artist-credit": [{"name": "Wrong artist"}],
        "date": "2000",
        "title": "Live in London",
    }[problem]
    client = model_client("option: 1\ngenre: Classic Rock\n")
    network = MagicMock(
        side_effect=[
            BytesIO(b'{"releases": []}'),
            BytesIO(
                json.dumps(
                    {"releases": [{"id": RELEASE_ID, "title": "Glasgow 1979"}]}
                ).encode()
            ),
            BytesIO(json.dumps(selected).encode()),
        ]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    with pytest.raises(ValueError, match="does not match scoped album"):
        populate.resolve_album(
            "Artist",
            "Live in Glasgow",
            1979,
            cast(OpenAI, client),
            populate.MusicBrainz(),
        )
    assert network.call_count == 3


@pytest.mark.parametrize("failure", ["http", "malformed"])
def test_directory_album_does_not_broaden_for_http_or_malformed_response(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    client = model_client()
    network = MagicMock(return_value=BytesIO(b'{"error": "Server error"}'))
    if failure == "http":
        network.side_effect = http_error(503)
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with pytest.raises(HTTPError if failure == "http" else ValueError):
        populate.resolve_album(
            "Artist",
            "Live in Glasgow",
            1979,
            cast(OpenAI, client),
            populate.MusicBrainz(max_attempts=1),
        )
    network.assert_called_once()
    client.chat.completions.create.assert_not_called()


def test_album_key_tokens_do_not_add_fuzzy_terms_or_lucene_operators() -> None:
    assert populate.album_title_terms('Live in Glasgow: "II" +evil* -other') == [
        "glasgow",
        "ii",
        "evil",
        "other",
    ]


@pytest.mark.parametrize("mismatch", ["artist-credit", "title"])
def test_scoped_cli_rejects_wrong_album(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mismatch: str,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    release[mismatch] = (
        [{"name": "Other Artist"}]
        if mismatch == "artist-credit"
        else ("Other Album" if mismatch == "title" else "2000-01-01")
    )
    install_directory_lookup(monkeypatch, release)
    assert not populate.directory_loop(album)
    assert "does not match scoped album" in caplog.text
    assert not list(album.iterdir())


def test_scoped_cli_does_not_read_missing_default_file_or_config(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artist = tmp_path / "data/Music/Artist"
    album = artist / "Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create", "-d", str(artist)])
    _, network = install_directory_lookup(monkeypatch, release)
    original_read = Path.read_bytes

    def reject_request_file(path: Path) -> bytes:
        assert path.name != "todo.txt"
        return original_read(path)

    monkeypatch.setattr(Path, "read_bytes", reject_request_file)

    assert populate.main() == 0
    assert (album / "01 - First.yml").is_file()
    request = network.call_args_list[0].args[0]
    assert isinstance(request, Request)
    query = parse_qs(urlsplit(request.full_url).query)["query"][0]
    assert 'artist:"Artist"' in query
    assert 'release:"Album"' in query
    assert query == 'artist:"Artist" AND release:"Album"'
    assert not (tmp_path / "todo.txt.bak").exists()


def test_scoped_artist_rejects_album_symlink_escape(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album (album)\n")
    (tmp_path / "mediascan-config.yml").write_text("mediaDirs: [/data/Music]\n")
    artist = tmp_path / "data/Music/Artist"
    artist.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (artist / "Album [1995]").symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-auto-create", "-d", str(artist), "--force"]
    )
    install_lookup(monkeypatch, release)

    assert populate.main() == 1
    assert "outside selected directory" in caplog.text
    assert not list(outside.iterdir())
    assert source.read_text() == "Artist - Album (album)\n"
    assert not (tmp_path / "todo.txt.bak").exists()


@pytest.mark.parametrize(
    "path",
    ["data/Music", "data/Music/Artist/Not An Album", "outside/Artist", "missing"],
)
def test_scoped_cli_rejects_invalid_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    path: str,
) -> None:
    (tmp_path / "todo.txt").write_text("Artist - Album\n")
    (tmp_path / "mediascan-config.yml").write_text("mediaDirs: [/data/Music]\n")
    (tmp_path / "data/Music").mkdir(parents=True)
    if path != "missing":
        (tmp_path / path).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-auto-create", "-d", str(tmp_path / path)]
    )

    assert populate.main() == 1
    assert "Selected" in caplog.text
    assert not (tmp_path / "todo.txt.bak").exists()


def test_directory_identity_prefers_artist_yaml_and_album_yaml(tmp_path: Path) -> None:
    album = tmp_path / "Escaped_Artist/Old title [2001]"
    album.mkdir(parents=True)
    (album.parent / "artist.yml").write_text(
        "artistData:\n  artistNames: [Preferred Artist, Alias]\n"
    )
    (album / "album.yml").write_text(
        "albumData:\n  name: True Album\n  dateReleased:\n    y: 1997\n"
    )
    (album / "old-track.yaml").write_text(
        "trackData:\n  artist: Guest Artist\n  albumartist: Wrong Artist\n  album: Wrong Album\n  year: 2000\n"
    )
    assert populate.infer_album_identity(album) == (
        "Preferred Artist",
        "True Album",
        1997,
    )


@pytest.mark.parametrize(
    "artist_scope,artist", [(False, "Recorded Artist"), (True, "R.E.M.")]
)
def test_directory_identity_track_metadata_and_artist_scope(
    tmp_path: Path,
    artist_scope: bool,
    artist: str,
) -> None:
    album = tmp_path / "R_E_M_/Unknown"
    album.mkdir(parents=True)
    (album / "existing.yaml").write_text(
        "track_data:\n  artist: Guest\n  albumartist: Recorded Artist\n  album: True Title\n  year: 1997\n"
    )
    assert populate.scoped_album_directories(album.parent) == [album]
    assert populate.infer_album_identity(album, artist_scope=artist_scope) == (
        artist,
        "True Title",
        1997,
    )


def test_directory_identity_unescapes_names_and_extracts_year(tmp_path: Path) -> None:
    album = tmp_path / "R_E_M_/Life_s Rich Pageant [1986]"
    album.mkdir(parents=True)
    assert populate.infer_album_identity(album) == (
        "R.E.M.",
        "Life.s Rich Pageant",
        1986,
    )


def test_directory_identity_uses_album_artist_without_parent_metadata(
    tmp_path: Path,
) -> None:
    album = tmp_path / "Unknown/Album"
    album.mkdir(parents=True)
    (album / "album.yaml").write_text(
        "albumData:\n  artist: Real Artist\n  name: Album\n  dateReleased: {y: 1997}\n"
    )
    assert populate.scoped_album_directories(album) == [album]
    assert populate.infer_album_identity(album) == ("Real Artist", "Album", 1997)


@pytest.mark.parametrize("force", [False, True])
def test_directory_preserves_nonstandard_existing_tracks_and_uses_media_basename(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    force: bool,
) -> None:
    album = tmp_path / "Artist/ALBUM [1995]"
    album.mkdir(parents=True)
    existing = album / "custom name.yaml"
    original = (
        "trackData:\n  title: First\n  artist: Artist\n  album: Album\n  year: 1995\n"
    )
    existing.write_text(original)
    (album / "07 - Second.flac").touch()
    (album / "07 - Second.mp3").touch()
    install_directory_lookup(monkeypatch, release)

    assert populate.directory_loop(album, force=force)
    assert existing.read_text() == original
    assert sorted(path.name for path in album.glob("*.yml")) == ["07 - Second.yml"]
    assert not list(album.glob("*.bak"))
    assert not (album.parent / "Album [1995]").exists()


def test_directory_skips_existing_media_sidecar_even_without_title(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    (album / "07 - First.mp3").touch()
    (album / "07 - First.yaml").write_text("trackData: {}\n")
    install_directory_lookup(monkeypatch, release)
    assert populate.directory_loop(album)
    assert sorted(path.name for path in album.glob("*.yml")) == ["02 - Second.yml"]


@pytest.mark.parametrize("dry_run,llm_enabled", [(True, True), (False, False)])
def test_directory_preview_does_not_write(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    dry_run: bool,
    llm_enabled: bool,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    if llm_enabled:
        _, network = install_directory_lookup(monkeypatch, release)
    else:
        network = MagicMock(
            side_effect=AssertionError("Unexpected client initialization")
        )
        monkeypatch.setattr(populate, "get_client", network)
    assert populate.directory_loop(album, dry_run=dry_run, llm_enabled=llm_enabled)
    assert network.call_count == (2 if llm_enabled else 0)
    assert not list(album.iterdir())


@pytest.mark.parametrize("count,attempts", [(None, 2), (0, 0), (1, 1)])
def test_directory_count_and_sleep_apply_to_albums(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    count: int | None,
    attempts: int,
) -> None:
    artist = tmp_path / "Artist"
    first = artist / "Album [1995]"
    second = artist / "Other Album [1996]"
    first.mkdir(parents=True)
    second.mkdir()
    other_release: dict[str, object] = {
        **release,
        "title": "Other Album",
        "date": "1996",
    }
    resolver = MagicMock(
        side_effect=[(release, "Classic Rock"), (other_release, "Classic Rock")]
    )
    monkeypatch.setattr(populate, "resolve_album", resolver)
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, MagicMock()))
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)

    assert populate.directory_loop(artist, count=count, sleep_between_files=7)
    assert resolver.call_count == attempts
    assert sleep.call_args_list == ([((7,), {})] if attempts == 2 else [])
    if attempts:
        assert resolver.call_args_list[0].args[:3] == ("Artist", "Album", 1995)
        assert (first / "01 - First.yml").is_file()
    assert (second / "01 - First.yml").exists() == (attempts == 2)


def test_directory_album_scope_does_not_process_sibling_album(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    other = album.parent / "Other [2000]"
    other.mkdir()
    install_directory_lookup(monkeypatch, release)
    assert populate.directory_loop(album)
    assert not list(other.iterdir())


def test_directory_failure_is_logged_and_later_albums_continue(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    artist = tmp_path / "Artist"
    broken = artist / "A broken [1995]"
    broken.mkdir(parents=True)
    (broken / "album.yml").write_text("albumData: []\n")
    good = artist / "Album [1995]"
    good.mkdir()
    install_directory_lookup(monkeypatch, release)
    assert not populate.directory_loop(artist, sleep_between_files=0)
    assert "Expected albumData mapping" in caplog.text
    assert (good / "01 - First.yml").is_file()


def test_directory_does_not_read_todo_even_through_main_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    assert populate.main_loop(
        tmp_path / "missing.txt", target_dir=album, llm_enabled=False
    )
    assert not list(album.iterdir())


@pytest.mark.parametrize("existing", ["yaml", "media"])
def test_directory_repeated_title_keeps_distinct_track_numbers(
    tmp_path: Path, existing: str
) -> None:
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    first = album / "01 - First.yml"
    second = album / "02 - First.yml"
    fields: dict[str, object] = {"title": "First"}
    if existing == "yaml":
        first.write_text("trackData:\n  title: First\n")
    else:
        first.with_suffix(".mp3").touch()
        second.with_suffix(".mp3").touch()
    missing = populate.missing_album_tracks([(first, fields), (second, fields)], album)
    assert [path for path, _ in missing] == (
        [second] if existing == "yaml" else [first, second]
    )


def test_directory_ambiguous_repeated_title_fails_explicitly(tmp_path: Path) -> None:
    (tmp_path / "custom.yaml").write_text("trackData:\n  title: First\n")
    fields: dict[str, object] = {"title": "First"}
    with pytest.raises(ValueError, match="Ambiguous existing YAML"):
        populate.missing_album_tracks(
            [
                (tmp_path / "01 - First.yml", fields),
                (tmp_path / "02 - First.yml", fields),
            ],
            tmp_path,
        )


def test_directory_repeated_title_cannot_share_one_media_sidecar(
    tmp_path: Path,
) -> None:
    (tmp_path / "07 - First.mp3").touch()
    fields: dict[str, object] = {"title": "First"}
    with pytest.raises(ValueError, match="same local media sidecar"):
        populate.missing_album_tracks(
            [
                (tmp_path / "01 - First.yml", fields),
                (tmp_path / "02 - First.yml", fields),
            ],
            tmp_path,
        )
    assert not list(tmp_path.glob("*.yml"))


def test_file_mode_reuses_album_in_later_media_root(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "requests.txt"
    source.write_text("Artist - Album (album)\n")
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music, /data/Other]\n"
    )
    album = tmp_path / "data/Other/Artist/Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create", "--file", str(source)])
    install_lookup(monkeypatch, release)

    assert populate.main() == 0
    assert (album / "01 - First.yml").is_file()
    assert source.read_text() == ""
    assert not (tmp_path / "data/Music").exists()


def test_file_mode_rejects_ambiguous_albums_across_media_roots(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "requests.txt"
    source.write_text("Artist - Album (album)\n")
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music, /data/Other]\n"
    )
    for root in ("Music", "Other"):
        (tmp_path / "data" / root / "Artist/Album [1995]").mkdir(parents=True)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    install_lookup(monkeypatch, release)

    assert not populate.main_loop(source)
    assert "Ambiguous existing album directories" in caplog.text
    assert source.read_text() == "Artist - Album (album)\n"
    assert not list((tmp_path / "data").rglob("*.yml"))


def test_multidisc_compilation_and_safe_names(
    tmp_path: Path, release: dict[str, object]
) -> None:
    release["title"] = "../Album: A/B & More?"
    release["artist-credit"] = [{"name": "Various Artists"}]
    media = cast(list[dict[str, object]], release["media"])
    media.append(copy.deepcopy(media[0]))
    media[1]["position"] = 2
    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    assert len(tracks) == 4
    assert [path.name for path, _ in tracks] == [
        "01.01 - First.yml",
        "01.02 - Second.yml",
        "02.01 - First.yml",
        "02.02 - Second.yml",
    ]
    assert all(path.is_relative_to(tmp_path / "Various Artists") for path, _ in tracks)
    assert validate_track_yaml_content(tracks[0][1])["trackData"] == {
        "title": "First",
        "artist": "Artist",
        "albumartist": "Various Artists",
        "album": "../Album: A/B & More?",
        "genre": "Classic Rock",
        "year": 1995,
    }
    populate.save_tracks(tracks, tmp_path)
    assert AlbumPathBuilder.of(tracks[0][0].parent).valid


@pytest.mark.parametrize(
    "existing_artist,existing_album",
    [
        ("biffy clyro", "The Vertigo Of Bliss [1995]"),
        ("Biffy Clyro", "The Vertigo Of Bliss"),
        ("BIFFY CLYRO", "The   Vertigo Of Bliss [1995]"),
    ],
)
def test_reuses_case_and_spacing_variants_without_creating_directories(
    tmp_path: Path,
    release: dict[str, object],
    existing_artist: str,
    existing_album: str,
) -> None:
    release["title"] = "The Vertigo of Bliss"
    release["artist-credit"] = [{"name": "Biffy Clyro"}]
    album = tmp_path / existing_artist / existing_album
    album.mkdir(parents=True)

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    assert all(path.parent == album for path, _ in tracks)
    populate.save_tracks(tracks, tmp_path)

    assert list(tmp_path.iterdir()) == [album.parent]
    assert list(album.parent.iterdir()) == [album]
    assert len(list(album.glob("*.yml"))) == 2
    assert _track_data(tracks[0][1])["album"] == "The Vertigo of Bliss"


@pytest.mark.parametrize(
    "existing_title,release_title",
    [
        ("A Little Bit of Somethin'", "A Little Bit of Something"),
        ("A Little Bit of Something", "A Little Bit of Somethin'"),
        ("A Little Bit of Somethin\u2019", "A Little Bit of Something"),
    ],
)
def test_reuses_dropped_g_album_spelling_without_creating_duplicates(
    tmp_path: Path,
    release: dict[str, object],
    existing_title: str,
    release_title: str,
) -> None:
    release["title"] = release_title
    release["date"] = "2000-01-01"
    release["release-group"] = {"first-release-date": "2000-01-01"}
    release["artist-credit"] = [{"name": "Tommy Guerrero"}]
    artist = tmp_path / "Tommy Guerrero"
    album = artist / f"{existing_title} [2000]"
    album.mkdir(parents=True)
    other_year = artist / f"{release_title} [2001]"
    other_year.mkdir()
    deluxe = artist / f"{release_title} (Deluxe) [2000]"
    deluxe.mkdir()

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    assert all(path.parent == album for path, _ in tracks)
    populate.save_tracks(tracks, tmp_path)

    assert set(artist.iterdir()) == {album, other_year, deluxe}
    assert len(list(album.glob("*.yml"))) == 2
    assert _track_data(tracks[0][1])["album"] == release_title


def test_reuses_unicode_artist_and_album_case_variants(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    artist = "Julión Álvarez y su Norteño Banda"
    album = tmp_path / artist / "Mi Verdad [1995]"
    album.mkdir(parents=True)
    release["artist-credit"] = [{"name": "Julión Álvarez Y Su Norteño Banda"}]
    release["title"] = "MI VERDAD"

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    populate.save_tracks(tracks, tmp_path)

    assert all(path.parent == album for path, _ in tracks)
    assert sorted(path.name for path in tmp_path.iterdir()) == [artist]
    assert len(list(album.glob("*.yml"))) == 2


def test_batch_reuses_unicode_artist_and_album_case_variants(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Julión Álvarez - Mi Verdad (album)\n", encoding="utf-8")
    destination = tmp_path / "Music"
    artist = "Julión Álvarez y su Norteño Banda"
    album = destination / artist / "Mi Verdad [1995]"
    album.mkdir(parents=True)
    release["artist-credit"] = [{"name": "Julión Álvarez Y Su Norteño Banda"}]
    release["title"] = "MI VERDAD"
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    install_lookup(monkeypatch, release)

    assert populate.main_loop(source, destination, sleep_between_files=0)

    assert sorted(path.name for path in destination.iterdir()) == [artist]
    assert sorted(path.name for path in (destination / artist).iterdir()) == [
        "Mi Verdad [1995]"
    ]
    assert sorted(path.name for path in album.glob("*.yml")) == [
        "01 - First.yml",
        "02 - Second.yml",
    ]
    assert source.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    "artist,album",
    [
        ("R.E.M.", "Life's Rich Pageant: Vol. 1"),
        ("John Lennon & Yoko Ono", "Unfinished Music No. 1: Two Virgins"),
        ("Artist", "Album? [Special]"),
    ],
)
def test_reuses_escaped_directory_names(
    tmp_path: Path,
    release: dict[str, object],
    artist: str,
    album: str,
) -> None:
    release["title"] = album
    release["artist-credit"] = [{"name": artist}]
    existing = (
        tmp_path
        / populate.path_component(artist)
        / f"{populate.path_component(album)} [1995]"
    )
    existing.mkdir(parents=True)

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert all(path.parent == existing for path, _ in tracks)


def test_new_directory_names_escape_periods_and_preserve_metadata(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    release["title"] = "Album Vol. 1"
    release["artist-credit"] = [{"name": "R.E.M."}]

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert tracks[0][0].parent == tmp_path / "R_E_M_" / "Album Vol_ 1 [1995]"
    assert _track_data(tracks[0][1])["albumartist"] == "R.E.M."


@pytest.mark.parametrize("title", ["?", ".", ".."])
def test_punctuation_only_track_titles_are_sanitized_only_in_paths(
    tmp_path: Path,
    release: dict[str, object],
    title: str,
) -> None:
    release["title"] = "Operation: Doomsday"
    release["artist-credit"] = [{"name": "MF Doom"}]
    media = cast(list[dict[str, object]], release["media"])
    entries = cast(list[dict[str, object]], media[0]["tracks"])
    entries[0]["title"] = title

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert tracks[0][0] == (
        tmp_path
        / "MF Doom"
        / "Operation_ Doomsday [1995]"
        / f"01 - {'_' * len(title)}.yml"
    )
    data = _track_data(tracks[0][1])
    assert data["title"] == title
    assert data["album"] == "Operation: Doomsday"
    populate.save_tracks(tracks, tmp_path)
    assert load_track_yaml_file(tracks[0][0]).track_data.title == title


def test_punctuation_only_artist_and_album_directories_are_reused(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    release["title"] = "."
    release["artist-credit"] = [{"name": "?"}]
    expected = tmp_path / "_" / "_ [1995]"
    expected.mkdir(parents=True)
    (tmp_path / "_" / "! [1995]").mkdir()

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert all(path.parent == expected for path, _ in tracks)
    assert _track_data(tracks[0][1])["albumartist"] == "?"
    assert _track_data(tracks[0][1])["album"] == "."


@pytest.mark.parametrize("level", ["artist", "album"])
def test_ambiguous_directory_matches_fail_without_creating_duplicates(
    tmp_path: Path,
    release: dict[str, object],
    level: str,
) -> None:
    if level == "artist":
        (tmp_path / "Artist").mkdir()
        (tmp_path / "ARTIST").mkdir()
    else:
        (tmp_path / "Artist" / "Album [1995]").mkdir(parents=True)
        (tmp_path / "Artist" / "ALBUM [1995]").mkdir()

    with pytest.raises(ValueError, match="Ambiguous existing directories"):
        populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert not list(tmp_path.rglob("*.yml"))


def test_directory_matching_keeps_different_years_and_editions_separate(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    artist = tmp_path / "artist"
    (artist / "Album [2000]").mkdir(parents=True)
    (artist / "Album (Deluxe) [1995]").mkdir()
    (artist / "Albums [1995]").mkdir()

    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)

    assert tracks[0][0].parent == artist / "Album [1995]"
    assert not tracks[0][0].parent.exists()


@pytest.mark.parametrize("source", ["directory", "album_yaml", "track_yaml", "media"])
def test_undated_release_uses_existing_album_year(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    del release["date"]
    release["release-group"] = {"first-release-date": "1980-10-30"}
    album = tmp_path / "Artist" / ("Album [1995]" if source == "directory" else "Album")
    album.mkdir(parents=True)
    if source == "album_yaml":
        (album / "album.yml").write_text("albumData:\n  dateReleased: {y: 1995}\n")
    elif source == "track_yaml":
        (album / "02 - Second.yml").write_text("trackData:\n  year: 1995\n")
    elif source == "media":
        path = album / "02 - Second.mp3"
        path.touch()
        monkeypatch.setattr(populate, "load_media", MagicMock())
        monkeypatch.setattr(
            populate, "text_values", MagicMock(return_value=["1995-03-04"])
        )
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    assert tracks[0][0].parent == album
    assert _track_data(tracks[0][1])["year"] == 1995


@pytest.mark.parametrize("release_date", [None, "2001-01-02"])
def test_new_album_uses_release_group_first_year(
    tmp_path: Path,
    release: dict[str, object],
    release_date: str | None,
) -> None:
    release["date"] = release_date
    release["release-group"] = {"first-release-date": "1990-10-30"}
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    assert tracks[0][0].parent == tmp_path / "Artist" / "Album [1990]"
    assert _track_data(tracks[0][1])["year"] == 1990


def test_dated_release_reuses_matching_edition_before_first_release_year(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    release["release-group"] = {"first-release-date": "1990"}
    album = tmp_path / "Artist" / "Album [1995]"
    album.mkdir(parents=True)
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    assert tracks[0][0].parent == album
    assert _track_data(tracks[0][1])["year"] == 1995


def test_dated_release_uses_year_from_existing_undated_album(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    (album / "album.yml").write_text("albumData:\n  dateReleased: {y: 1990}\n")
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    assert tracks[0][0].parent == album
    assert _track_data(tracks[0][1])["year"] == 1990


def test_undated_release_rejects_ambiguous_albums(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    del release["date"]
    release["release-group"] = {"first-release-date": "1990"}
    for year in (1990, 1995):
        (tmp_path / "Artist" / f"Album [{year}]").mkdir(parents=True)
    with pytest.raises(ValueError, match="Ambiguous existing album directories"):
        populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)


def test_undated_release_rejects_conflicting_track_years(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    del release["date"]
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    for number, year in enumerate((1990, 1995), 1):
        (album / f"{number}.yml").write_text(f"trackData:\n  year: {year}\n")
    with pytest.raises(ValueError, match="Conflicting track year"):
        populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)


def test_undated_release_rejects_conflicting_media_years(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del release["date"]
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    for number in (1, 2):
        (album / f"{number}.mp3").touch()
    monkeypatch.setattr(populate, "load_media", MagicMock())
    monkeypatch.setattr(
        populate, "text_values", MagicMock(side_effect=[["1990"], ["1995"]])
    )
    with pytest.raises(ValueError, match="Conflicting media year"):
        populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)


def test_undated_release_without_year_is_left_pending(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    del release["date"]
    _, network = install_lookup(monkeypatch, release, kind="track")
    assert not populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == "Artist - First\n"
    assert not (tmp_path / "Music").exists()
    request = network.call_args_list[1].args[0]
    assert isinstance(request, Request)
    query = parse_qs(urlsplit(request.full_url).query)
    assert query["inc"] == ["recordings+artist-credits+release-groups"]


def test_undated_release_first_year_populates_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    del release["date"]
    release["release-group"] = {"first-release-date": "1990-10-30"}
    _, network = install_lookup(monkeypatch, release, kind="track")
    assert populate.main_loop(source, tmp_path / "Music")
    path = tmp_path / "Music" / "Artist" / "Album [1990]" / "01 - First.yml"
    assert _track_data(path.read_text())["year"] == 1990
    assert source.read_text() == ""
    request = network.call_args_list[1].args[0]
    assert isinstance(request, Request)
    query = parse_qs(urlsplit(request.full_url).query)
    assert query["inc"] == ["recordings+artist-credits+release-groups"]


def test_existing_directory_variant_respects_skip_and_force(
    tmp_path: Path,
    release: dict[str, object],
) -> None:
    album = tmp_path / "ARTIST" / "ALBUM [1995]"
    album.mkdir(parents=True)
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    path, content = tracks[0]
    original = content.replace("Classic Rock", "Jazz")
    path.write_text(original)

    populate.save_tracks(tracks, tmp_path)
    assert path.read_text() == original
    populate.save_tracks(tracks, tmp_path, force=True)
    assert path.read_text() == content
    assert path.with_name(path.name + ".bak").read_text() == original
    assert not (tmp_path / "Artist").exists()


def assert_block_style_yaml(content: str) -> None:
    def check(node: Node) -> None:
        if isinstance(node, MappingNode):
            if node.value:
                assert node.flow_style is not True
            for key, value in node.value:
                check(key)
                check(value)
        elif isinstance(node, SequenceNode):
            if node.value:
                assert node.flow_style is not True
            for item in node.value:
                check(item)

    loader = cast(_YamlNodeLoader, SafeLoader(content))
    try:
        root: Node | None = loader.get_single_node()
    finally:
        loader.dispose()
    assert root is not None
    check(root)


def test_generated_tracks_use_block_style(
    tmp_path: Path, release: dict[str, object]
) -> None:
    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path)
    populate.save_tracks(tracks, tmp_path)
    for path, content in tracks:
        assert_block_style_yaml(content)
        assert_block_style_yaml(path.read_text())
        assert validate_track_yaml_content(
            path.read_text()
        ) == validate_track_yaml_content(content)


@pytest.mark.parametrize("extension", [".yml", ".yaml"])
def test_existing_skip_and_force_preserve_identifiers_and_media(
    tmp_path: Path,
    release: dict[str, object],
    extension: str,
) -> None:
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    path = tracks[0][0].with_suffix(extension)
    path.parent.mkdir(parents=True)
    document = validate_track_yaml_content(tracks[0][1])
    document["mediaFileData"] = [
        {
            "fpcalcData": {"duration": 12.5, "fingerprint": "known"},
            "acoustidData": {
                "status": "ok",
                "results": [{"id": "match", "score": 0.9, "recordings": ["recording"]}],
            },
        }
    ]
    document["trackIdData"] = {
        "musicBrainzData": {
            "recordings": [{"id": "recording", "isrcs": ["USABC9500001"]}]
        },
        "streamingData": [
            {
                "streamingService": "spotify",
                "trackUrl": "https://open.spotify.com/track/known",
                "trackId": "known",
                "apiData": None,
            }
        ],
    }
    original = populate.dump_yaml(document).replace("genre: Classic Rock", "genre: Pop")
    path.write_text(original)
    path.chmod(0o640)
    populate.save_tracks(tracks, tmp_path)
    assert path.read_text() == original
    assert not path.with_name(path.name + ".bak").exists()
    populate.save_tracks(tracks, tmp_path, force=True)
    assert path.with_name(path.name + ".bak").read_text() == original
    updated = populate.validate_track_yaml_content(path.read_text())
    assert_block_style_yaml(path.read_text())
    assert updated["mediaFileData"] == document["mediaFileData"]
    assert updated["trackIdData"] == document["trackIdData"]
    assert cast(dict[str, object], updated["trackData"])["genre"] == "Classic Rock"
    assert path.stat().st_mode & 0o777 == 0o640
    assert len(list(path.parent.glob("*.y*ml"))) == 1


def test_dry_run_has_no_filesystem_changes(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    install_lookup(monkeypatch, release)
    destination = tmp_path / "new/Music"
    assert populate.main_loop(source, destination, dry_run=True)
    assert not destination.exists()
    assert "+trackData:" in capsys.readouterr().out


@pytest.mark.parametrize("llm_enabled,count", [(False, None), (True, 0)])
def test_no_lookup_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    llm_enabled: bool,
    count: int | None,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("\nArtist - Album\n")
    client = MagicMock()
    network = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    monkeypatch.setattr(populate, "urlopen", network)
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    assert populate.main_loop(
        source, tmp_path / "new", llm_enabled=llm_enabled, count=count
    )
    client.assert_not_called()
    network.assert_not_called()
    assert not (tmp_path / "new").exists()


def test_failed_line_continues_and_count_includes_failure(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text(" \nunknown\nArtist - Album\nnot processed\n")
    client, network = install_lookup(monkeypatch, release)
    failure = MagicMock()
    failure.choices[0].message.content = "error: No identifiable artist"
    client.chat.completions.create.side_effect = [
        failure,
        *list(client.chat.completions.create.side_effect),
    ]
    assert not populate.main_loop(
        source, tmp_path / "Music", count=2, sleep_between_files=7
    )
    assert network.call_count == 2
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 2
    assert f"{source}:2" in caplog.text
    assert client.chat.completions.create.call_count == 3
    cast(MagicMock, populate.time.sleep).assert_any_call(7)
    assert source.read_text() == " \nunknown\nnot processed\n"
    assert (
        source.with_name("todo.txt.bak").read_text()
        == " \nunknown\nArtist - Album\nnot processed\n"
    )


@pytest.mark.parametrize(
    "selection",
    [
        f"releaseId: {OTHER_ID}\ngenre: Classic Rock",
        "error: Ambiguous request",
        "[]",
        "",
    ],
)
def test_untrusted_or_unresolved_selection_rejected(
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
    selection: str,
) -> None:
    client, network = install_lookup(monkeypatch, release)
    client.chat.completions.create.side_effect = model_client(
        "kind: album\nartist: Artist\ntitle: Album",
        *([selection] * populate.MAX_SELECTION_ATTEMPTS),
    ).chat.completions.create.side_effect
    with pytest.raises(ValueError):
        populate.resolve_request(
            "Album by Artist", cast(OpenAI, client), populate.MusicBrainz()
        )
    assert network.call_count == 1


def test_recording_must_belong_to_search_results(
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
) -> None:
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        *(
            [f"releaseId: {RELEASE_ID}\nrecordingId: {RELEASE_ID}\ngenre: Classic Rock"]
            * populate.MAX_SELECTION_ATTEMPTS
        ),
    ).chat.completions.create.side_effect
    with pytest.raises(ValueError, match="recording absent"):
        populate.resolve_request(
            "First by Artist", cast(OpenAI, client), populate.MusicBrainz()
        )
    assert network.call_count == 1


def test_numbered_selection_maps_to_catalogue_ids_and_removes_queue_entry(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        "option: 1\ngenre: Classic Rock",
    ).chat.completions.create.side_effect
    assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == ""
    assert (tmp_path / "Music/Artist/Album [1995]/01 - First.yml").is_file()
    prompt = client.chat.completions.create.call_args_list[1].kwargs["messages"][1][
        "content"
    ]
    assert '"option": 1' in prompt
    assert RECORDING_ID not in prompt
    assert RELEASE_ID not in prompt
    assert f"/release/{RELEASE_ID}?" in network.call_args_list[1].args[0].full_url


def test_invalid_selection_retries_and_can_recover(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        "option: 9\ngenre: Classic Rock",
        "option: 1\ngenre: Classic Rock",
    ).chat.completions.create.side_effect
    with caplog.at_level(logging.WARNING):
        assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == ""
    assert client.chat.completions.create.call_count == 3
    assert "retry" in caplog.text.lower()
    assert network.call_count == 2


@pytest.mark.parametrize("bad_option", ["0", "3", "true", "'1'", "-1"])
def test_invalid_options_leave_input_unchanged(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    bad_option: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        *(
            [f"option: {bad_option}\ngenre: Classic Rock"]
            * populate.MAX_SELECTION_ATTEMPTS
        ),
    ).chat.completions.create.side_effect
    assert not populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == "Artist - First\n"
    assert network.call_count == 1
    assert "after 3 selection attempts" in caplog.text
    assert not (tmp_path / "Music").exists()


def test_numbered_selection_preserves_recording_release_pair() -> None:
    candidates: list[dict[str, object]] = [
        {
            "id": RECORDING_ID,
            "title": "First",
            "artist-credit": [{"artist": {"id": OTHER_ID, "name": "Artist"}}],
            "releases": [{"id": RELEASE_ID, "title": "First release"}],
        },
        {
            "id": OTHER_ID,
            "title": "First (live)",
            "releases": [{"id": OTHER_ID, "title": "Live"}],
        },
    ]
    options, identifiers = populate.selection_options(candidates, "track")
    assert [option["option"] for option in options] == [1, 2]
    assert RECORDING_ID not in json.dumps(options)
    assert OTHER_ID not in json.dumps(options)
    assert populate.select_catalogue_option(
        cast(OpenAI, model_client("option: 2\ngenre: Classic Rock")),
        "options",
        identifiers,
        "track",
    ) == (OTHER_ID, OTHER_ID, "Classic Rock")


def test_invalid_legacy_recording_id_retries_without_looking_up_wrong_recording(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        f"recordingId: {OTHER_ID}\nreleaseId: {RELEASE_ID}\ngenre: Classic Rock",
        "option: 1\ngenre: Classic Rock",
    ).chat.completions.create.side_effect
    assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == ""
    assert network.call_count == 2
    assert f"/release/{RELEASE_ID}?" in network.call_args_list[1].args[0].full_url


def test_network_failure_reported_per_line(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    _, network = install_lookup(monkeypatch, release)
    network.side_effect = URLError("unavailable")
    assert not populate.main_loop(source, tmp_path / "Music")
    assert "unavailable" in caplog.text
    assert not (tmp_path / "Music").exists()


@pytest.mark.parametrize(
    "change", ["date", "tracks", "recording", "position", "artist-credit"]
)
def test_invalid_release_writes_nothing(
    tmp_path: Path,
    release: dict[str, object],
    change: str,
) -> None:
    if change == "date":
        release["date"] = "unknown"
    elif change == "artist-credit":
        release["artist-credit"] = []
    else:
        media = cast(list[dict[str, object]], release["media"])
        entries = cast(list[dict[str, object]], media[0]["tracks"])
        if change == "tracks":
            entries.pop()
        else:
            entries[-1][change] = None
    with pytest.raises(ValueError):
        populate.build_tracks(release, None, "Classic Rock", tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_symlink_escape_and_duplicate_yaml_rejected(
    tmp_path: Path, release: dict[str, object]
) -> None:
    destination = tmp_path / "Music"
    outside = tmp_path / "outside"
    destination.mkdir()
    outside.mkdir()
    (destination / "Artist").symlink_to(outside, target_is_directory=True)
    tracks = populate.build_tracks(release, None, "Classic Rock", destination)
    with pytest.raises(ValueError, match="escapes"):
        populate.save_tracks(tracks, destination)
    assert not list(outside.iterdir())
    (destination / "Artist").unlink()
    path = tracks[0][0]
    path.parent.mkdir(parents=True)
    path.write_text(tracks[0][1])
    path.with_suffix(".yaml").write_text(tracks[0][1])
    with pytest.raises(ValueError, match="Conflicting"):
        populate.save_tracks(tracks, destination, force=True)
    assert not tracks[1][0].exists()


def test_create_only_write_does_not_clobber_and_cleans_up(tmp_path: Path) -> None:
    path = tmp_path / "new.yml"

    def write_first(stream: TextWriter) -> None:
        stream.write("first\n")

    def write_second(stream: TextWriter) -> None:
        stream.write("second\n")

    save_yaml_atomically(path, write_first, create_only=True)
    assert path.read_text() == "first\n"
    with pytest.raises(FileExistsError):
        save_yaml_atomically(path, write_second, create_only=True)
    assert path.read_text() == "first\n"
    assert not list(tmp_path.glob(".*.tmp"))


def test_musicbrainz_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        populate.time, "monotonic", MagicMock(side_effect=[10.0, 10.25, 11.01])
    )
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)
    monkeypatch.setattr(
        catalogue_http,
        "urlopen",
        MagicMock(side_effect=[BytesIO(b"{}"), BytesIO(b"{}")]),
    )
    catalogue = populate.MusicBrainz()
    catalogue.get("release", query="test")
    catalogue.get("release", query="test")
    sleep.assert_called_once_with(pytest.approx(catalogue_http.MIN_SLEEP - 0.25))


@pytest.mark.parametrize(
    "args",
    [
        ["--file", "todo.txt", "--sleep", "-1"],
        ["--file", "todo.txt", "--count", "-1"],
        ["--file", "todo.txt", "--dir", "Artist"],
        ["-d", "Artist", "--file", "todo.txt"],
        ["--max-attempts", "0"],
        ["--retry-delay", "0"],
        ["--retry-delay", "-1"],
        ["--retry-delay", "nan"],
        ["--retry-delay", "inf"],
        ["--retry-delay", "10", "--max-retry-delay", "5"],
        ["--max-retry-delay", "nan"],
    ],
)
def test_cli_rejects_invalid_args(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create", *args])
    with pytest.raises(SystemExit) as error:
        populate.main()
    assert error.value.code == 2


def test_cli_passes_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = MagicMock(return_value=True)
    monkeypatch.setattr(populate, "main_loop", runner)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "track-yaml-auto-create",
            "--file",
            str(tmp_path / "todo.txt"),
            "--sleep",
            "0",
            "--llm=false",
            "--force",
            "--interactive",
            "-n",
            "-c",
            "3",
        ],
    )
    assert populate.main() == 0
    runner.assert_called_once_with(
        tmp_path / "todo.txt",
        None,
        0,
        False,
        True,
        True,
        3,
        target_dir=None,
        interactive=True,
        max_attempts=4,
        retry_delay=2.0,
        max_retry_delay=120.0,
    )


def test_cli_passes_interactive_to_directory_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = MagicMock(return_value=True)
    monkeypatch.setattr(populate, "directory_loop", runner)
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-auto-create", "--dir", str(tmp_path), "--interactive"]
    )

    assert populate.main() == 0
    assert runner.call_args.kwargs["interactive"] is True


def test_cli_reports_interactive_eof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(populate, "main_loop", MagicMock(side_effect=EOFError))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "track-yaml-auto-create",
            "--file",
            str(tmp_path / "todo.txt"),
            "--interactive",
        ],
    )

    assert populate.main() == 1
    assert "interactive input ended before confirmation" in caplog.text


def test_cli_default_file_uses_collection_root(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "todo.txt").write_text("Artist - Album\n")
    (tmp_path / "mediascan-config.yml").write_text("mediaDirs: [/data/Custom]\n")
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create"])
    install_lookup(monkeypatch, release)
    assert populate.main() == 0
    assert (tmp_path / "data/Custom/Artist/Album [1995]/01 - First.yml").is_file()


def test_cli_default_file_requires_collection_root(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("MOONGAS_COLLECTION_ROOTDIR", raising=False)
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create", "--dir", "/unused"])
    assert populate.main() == 1
    assert "Selected directory does not exist" in caplog.text


def test_cli_missing_default_file_reports_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["track-yaml-auto-create"])
    assert populate.main() == 1
    assert f"Input file does not exist: {tmp_path / 'todo.txt'}" in caplog.text


def test_logging_covers_lookup_and_write_lifecycle(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    (tmp_path / "mediascan-config.yml").write_text("mediaDirs: [/data/Custom]\n")
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setenv("LLM_API_KEY", "secret-not-for-logs")
    install_lookup(monkeypatch, release)
    assert populate.main_loop(source)
    for message in [
        "Reading destination configuration:",
        "Selected first mediaDirs entry",
        "Starting batch:",
        "Reading UTF-8 request file:",
        "Initializing OpenAI-compatible client",
        "Interpreting request with LLM",
        "Sending LLM request:",
        "LLM request messages:",
        "LLM response received in",
        "LLM response content:",
        "Interpreted request: kind=album",
        "MusicBrainz lookup:",
        "MusicBrainz response: HTTP",
        "MusicBrainz lookup completed in",
        "MusicBrainz search returned 1 release candidate(s)",
        "Selecting matching release with LLM",
        "Validated selection:",
        "Retrieved selected release:",
        "Building track YAML:",
        "Prepared 2 schema-validated track YAML file(s)",
        "Creating missing artist/album directories:",
        "Saved track YAML:",
        "Track file summary: 2 created, 0 updated, 0 skipped, 0 unchanged, 0 previewed",
        f"[{source}:1] Completed in",
        "1 processed, 1 completed, 0 failed, 0 listed",
    ]:
        assert message in caplog.text
    assert "secret-not-for-logs" not in caplog.text
    assert "MusicBrainz response content:" not in caplog.text


def test_logging_reports_write_modes(
    tmp_path: Path,
    release: dict[str, object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    tracks = populate.build_tracks(release, RECORDING_ID, "Classic Rock", tmp_path)
    populate.save_tracks(tracks, tmp_path, dry_run=True)
    assert "0 created, 0 updated, 0 skipped, 0 unchanged, 1 previewed" in caplog.text
    populate.save_tracks(tracks, tmp_path)
    populate.save_tracks(tracks, tmp_path)
    assert "0 created, 0 updated, 1 skipped, 0 unchanged, 0 previewed" in caplog.text
    path = tracks[0][0]
    path.write_text(path.read_text().replace("genre: Classic Rock", "genre: Pop"))
    populate.save_tracks(tracks, tmp_path, force=True)
    assert "Original track YAML backed up to" in caplog.text
    assert "0 created, 1 updated, 0 skipped, 0 unchanged, 0 previewed" in caplog.text
    populate.save_tracks(tracks, tmp_path, force=True)
    assert "0 created, 0 updated, 0 skipped, 1 unchanged, 0 previewed" in caplog.text


def test_debug_logging_includes_response_details_and_failure_traceback(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    source = tmp_path / "todo.txt"
    source.write_text("\nArtist - Album\n")
    client, _ = install_lookup(monkeypatch, release)
    assert populate.main_loop(source, tmp_path / "Music", dry_run=True)
    for message in [
        "Ignoring blank line",
        "LLM response content:",
        "MusicBrainz response content:",
        "MusicBrainz rate-limit wait:",
        "Validated proposed track YAML:",
    ]:
        assert message in caplog.text
    client.chat.completions.create.side_effect = ValueError("provider unavailable")
    assert not populate.main_loop(source, tmp_path / "Music")
    assert "1 processed, 0 completed, 1 failed, 0 listed" in caplog.text
    assert "Traceback (most recent call last)" in caplog.text


def test_input_backup_precedes_lookup_and_preserves_exact_bytes(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    source = tmp_path / "todo.txt"
    original = b"\xef\xbb\xbf \r\nArtist - Album\r\n\r\nkeep this without newline"
    source.write_bytes(original)
    source.chmod(0o640)
    backup = source.with_name("todo.txt.bak")
    backup.write_text("previous run")
    install_lookup(monkeypatch, release)

    def resolve(
        _text: str, _client: OpenAI, _catalogue: populate.MusicBrainz
    ) -> tuple[dict[str, object], None, str]:
        assert backup.read_bytes() == original
        assert source.read_bytes() == original
        return release, None, "Classic Rock"

    monkeypatch.setattr(populate, "resolve_request", resolve)
    assert populate.main_loop(source, tmp_path / "Music", count=1)
    assert source.read_bytes() == b"\xef\xbb\xbf \r\n\r\nkeep this without newline"
    assert source.stat().st_mode & 0o777 == 0o640
    assert backup.read_bytes() == original
    assert "Input file backed up to" in caplog.text
    assert f"[{source}:2] Removed successfully processed input line" in caplog.text


def test_duplicate_lines_removed_by_position_not_value(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("same request\nsame request\n")
    install_lookup(monkeypatch, release)
    monkeypatch.setattr(
        populate,
        "resolve_request",
        MagicMock(
            side_effect=[
                ValueError("first request failed"),
                (release, None, "Classic Rock"),
            ]
        ),
    )
    assert not populate.main_loop(source, tmp_path / "Music", sleep_between_files=0)
    assert source.read_text() == "same request\n"
    assert (
        source.with_name("todo.txt.bak").read_text() == "same request\nsame request\n"
    )


def test_existing_track_skip_still_removes_successful_input_line(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    install_lookup(monkeypatch, release)
    tracks = populate.build_tracks(release, None, "Classic Rock", tmp_path / "Music")
    populate.save_tracks(tracks, tmp_path / "Music")
    original_tracks = [path.read_bytes() for path, _ in tracks]
    assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_bytes() == b""
    assert [path.read_bytes() for path, _ in tracks] == original_tracks


@pytest.mark.parametrize("mode", ["dry-run", "llm-disabled", "count-zero"])
def test_read_only_modes_preserve_input_and_backup(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    source = tmp_path / "todo.txt"
    original = b"Artist - Album\r\n"
    source.write_bytes(original)
    backup = source.with_name("todo.txt.bak")
    backup.write_text("keep existing backup")
    install_lookup(monkeypatch, release)
    assert populate.main_loop(
        source,
        tmp_path / "Music",
        dry_run=mode == "dry-run",
        llm_enabled=mode != "llm-disabled",
        count=0 if mode == "count-zero" else None,
    )
    assert source.read_bytes() == original
    assert backup.read_text() == "keep existing backup"


def test_failed_track_write_retains_input(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    install_lookup(monkeypatch, release)
    monkeypatch.setattr(
        populate, "save_tracks", MagicMock(side_effect=OSError("disk full"))
    )
    assert not populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == "Artist - Album\n"
    assert source.with_name("todo.txt.bak").read_bytes() == source.read_bytes()


def test_interruption_keeps_pending_lines_and_prior_progress(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("first\nsecond\nthird\n")
    install_lookup(monkeypatch, release)
    monkeypatch.setattr(
        populate,
        "resolve_request",
        MagicMock(
            side_effect=[
                (release, None, "Classic Rock"),
                KeyboardInterrupt,
            ]
        ),
    )
    with pytest.raises(KeyboardInterrupt):
        populate.main_loop(source, tmp_path / "Music", sleep_between_files=0)
    assert source.read_text() == "second\nthird\n"
    assert source.with_name("todo.txt.bak").read_text() == "first\nsecond\nthird\n"


def test_input_edits_during_lookup_are_not_overwritten(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("first\n")
    client, _ = install_lookup(monkeypatch, release)

    def resolve(
        _text: str, _client: OpenAI, _catalogue: populate.MusicBrainz
    ) -> tuple[dict[str, object], None, str]:
        source.write_text("first\nnew request\n")
        return release, None, "Classic Rock"

    monkeypatch.setattr(populate, "resolve_request", resolve)
    with pytest.raises(ValueError, match="Input file changed"):
        populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == "first\nnew request\n"
    assert source.with_name("todo.txt.bak").read_text() == "first\n"
    client.chat.completions.create.assert_not_called()


def test_input_update_failure_aborts_and_preserves_pending_lines(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("first\nsecond\n")
    install_lookup(monkeypatch, release)
    resolver = MagicMock(return_value=(release, None, "Classic Rock"))
    monkeypatch.setattr(populate, "resolve_request", resolver)
    replace = populate.os.replace

    def fail_input_replace(src: str | Path, dst: str | Path) -> None:
        if Path(dst) == source:
            raise OSError("input replacement failed")
        replace(src, dst)

    monkeypatch.setattr(populate.os, "replace", fail_input_replace)
    with pytest.raises(OSError, match="input replacement failed"):
        populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == "first\nsecond\n"
    assert source.with_name("todo.txt.bak").read_bytes() == source.read_bytes()
    assert resolver.call_count == 1
    assert not list(tmp_path.glob(".*.tmp"))


def test_backup_failure_prevents_lookup_and_processing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    client = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    monkeypatch.setattr(
        populate, "save_input_snapshot", MagicMock(side_effect=OSError("backup failed"))
    )
    with pytest.raises(OSError, match="backup failed"):
        populate.main_loop(source, tmp_path / "Music")
    client.assert_not_called()
    assert source.read_text() == "Artist - Album\n"


@pytest.mark.parametrize("symlink_target", ["input", "backup"])
def test_symlink_input_or_backup_rejected_before_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    symlink_target: str,
) -> None:
    source = tmp_path / "todo.txt"
    target = tmp_path / "target.txt"
    target.write_text("Artist - Album\n")
    if symlink_target == "input":
        source.symlink_to(target)
    else:
        source.write_text("Artist - Album\n")
        source.with_name("todo.txt.bak").symlink_to(target)
    client = MagicMock()
    monkeypatch.setattr(populate, "get_client", client)
    with pytest.raises(ValueError, match="symlink input"):
        populate.main_loop(source, tmp_path / "Music")
    client.assert_not_called()
    assert target.read_text() == "Artist - Album\n"


@pytest.mark.parametrize("language", ["yaml", "yml", "YAML", ""])
def test_fenced_intent_and_selection_complete_successfully(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    language: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Winterkalte - The Fate of the Sea\n")
    client, _ = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        f"```{language}\nkind: track\nartist: Winterkalte\ntitle: The Fate of the Sea\n```",
        f"```{language}\noption: 1\ngenre: Industrial\n```",
    ).chat.completions.create.side_effect
    assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == ""
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 1


@pytest.mark.parametrize(
    "content",
    [
        "Here is your YAML:\n```yaml\nkind: track\n```",
        "```yaml\nkind: track\n```\nExtra explanation",
        "```yaml\nkind: track\n",
        "```yaml\nkind: track\n```\n```yaml\nkind: album\n```",
        "```python\nkind: track\n```",
        "```yaml\n[]\n```",
        "```yaml\nkind: track\nkind: album\n```",
    ],
)
def test_fence_handling_does_not_accept_prose_or_invalid_yaml(content: str) -> None:
    client = model_client(content, content)
    with pytest.raises(populate.YAML_ERRORS):
        populate.ask_model(cast(OpenAI, client), populate.INTENT_PROMPT, "request")


def test_model_retries_unquoted_colon_with_quoting_instructions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    invalid = (
        "kind: album\nartist: John Lennon & Yoko Ono\n"
        "title: Unfinished Music No. 1: Two Virgins\n"
    )
    expected = {
        "kind": "album",
        "artist": "John Lennon & Yoko Ono",
        "title": "Unfinished Music No. 1: Two Virgins",
    }
    client = model_client(invalid, json.dumps(expected))

    with caplog.at_level(logging.INFO):
        result = populate.ask_model(
            cast(OpenAI, client), populate.INTENT_PROMPT, "request"
        )

    assert result == expected
    calls = client.chat.completions.create.call_args_list
    assert len(calls) == 2
    assert (
        "Double-quote every string value" in calls[0].kwargs["messages"][0]["content"]
    )
    assert calls[1].kwargs["messages"][-2]["content"] == invalid
    assert (
        "mapping values are not allowed here"
        in calls[1].kwargs["messages"][-1]["content"]
    )
    assert "Retrying" in caplog.text
    request_logs = [
        record.message.removeprefix("LLM request messages: ")
        for record in caplog.records
        if record.message.startswith("LLM request messages: ")
    ]
    assert [json.loads(entry) for entry in request_logs] == [
        call.kwargs["messages"] for call in calls
    ]
    assert f"LLM response content:\n{invalid}" in caplog.text
    assert f"LLM response content:\n{json.dumps(expected)}" in caplog.text
    assert "attempt=1" in caplog.text
    assert "attempt=2" in caplog.text


@pytest.mark.parametrize(
    "value",
    [
        "Unfinished Music No. 1: Two Virgins",
        "Song #1",
        "[Untitled]",
        "*Star",
        "&Artist",
        "!Title",
        'A "quote": B',
        "C:\\Music\\Track",
        "Line one\nLine two",
        "Yes",
        "true",
    ],
)
def test_model_quoted_string_values_are_preserved(value: str) -> None:
    expected = {"kind": "album", "artist": value, "title": value}
    client = model_client(json.dumps(expected))

    assert (
        populate.ask_model(cast(OpenAI, client), populate.INTENT_PROMPT, "request")
        == expected
    )
    client.chat.completions.create.assert_called_once()


def test_model_invalid_yaml_retry_is_bounded() -> None:
    invalid = "title: Unfinished Music No. 1: Two Virgins\n"
    client = model_client(invalid, invalid)

    with pytest.raises(
        populate.YAML_ERRORS, match="mapping values are not allowed here"
    ):
        populate.ask_model(cast(OpenAI, client), populate.INTENT_PROMPT, "request")

    assert client.chat.completions.create.call_count == 2


def http_error(status: int, retry_after: str | None = None) -> HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(
        "https://musicbrainz.org/ws/2/recording",
        status,
        "unavailable",
        headers,
        BytesIO(b"error"),
    )


@pytest.mark.parametrize("status", sorted(catalogue_http.RETRY_STATUSES))
def test_transient_musicbrainz_http_error_retried(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    network = MagicMock(
        side_effect=[http_error(status), BytesIO(b'{"recordings": []}')]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)
    assert populate.MusicBrainz().get("recording", query="test") == {"recordings": []}
    assert network.call_count == 2
    sleep.assert_any_call(2.0)
    assert f"MusicBrainz HTTP {status}" in caplog.text
    assert "Retrying MusicBrainz in 2.00s" in caplog.text


@pytest.mark.parametrize(
    "error",
    [URLError("offline"), TimeoutError("timeout"), ConnectionResetError("reset")],
)
def test_transient_connection_error_retried(
    monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    network = MagicMock(side_effect=[error, BytesIO(b"{}")])
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    assert populate.MusicBrainz().get("release", query="test") == {}
    assert network.call_count == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_permanent_musicbrainz_error_not_retried(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    network = MagicMock(side_effect=http_error(status))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)
    with pytest.raises(HTTPError):
        populate.MusicBrainz().get("release", query="test")
    network.assert_called_once()
    sleep.assert_not_called()


def test_retries_are_bounded_and_failed_input_retained(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album\n")
    _, network = install_lookup(monkeypatch, release)
    network.side_effect = [http_error(503) for _ in range(catalogue_http.MAX_ATTEMPTS)]
    assert not populate.main_loop(source, tmp_path / "Music")
    assert network.call_count == catalogue_http.MAX_ATTEMPTS
    assert source.read_text() == "Artist - Album\n"
    assert not (tmp_path / "Music").exists()
    for delay in [2.0, 4.0, 8.0]:
        cast(MagicMock, populate.time.sleep).assert_any_call(delay)


@pytest.mark.parametrize("directory_mode", [False, True])
def test_cli_custom_retries_back_off_and_recover_in_both_modes(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    directory_mode: bool,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - Album (album)\n")
    (tmp_path / "mediascan-config.yml").write_text("mediaDirs: [/data/Music]\n")
    album = tmp_path / "data/Music/Artist/Album [1995]"
    album.mkdir(parents=True)
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    _, network = (install_directory_lookup if directory_mode else install_lookup)(
        monkeypatch, release
    )
    responses = list(network.side_effect)
    network.side_effect = [
        http_error(503, "1"),
        http_error(429),
        http_error(503),
        *responses,
    ]
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "track-yaml-auto-create",
            "--dir" if directory_mode else "--file",
            str(album if directory_mode else source),
            "--max-attempts",
            "5",
            "--retry-delay",
            "3",
            "--max-retry-delay",
            "5",
        ],
    )
    assert populate.main() == 0
    assert network.call_count == 5
    assert (album / "01 - First.yml").is_file()
    sleeps = cast(MagicMock, populate.time.sleep)
    backoffs = [call.args[0] for call in sleeps.call_args_list if call.args[0] >= 3]
    assert backoffs == [3.0, 5.0, 5.0]
    urls = [call.args[0].full_url for call in network.call_args_list[:4]]
    assert len(set(urls)) == 1
    assert source.read_text() == ("Artist - Album (album)\n" if directory_mode else "")


@pytest.mark.parametrize("directory_mode", [False, True])
def test_custom_attempt_limit_can_disable_retries(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    directory_mode: bool,
) -> None:
    source = tmp_path / "todo.txt"
    original = "Artist - Album (album)\n"
    source.write_text(original)
    album = tmp_path / "Artist/Album [1995]"
    album.mkdir(parents=True)
    _, network = (install_directory_lookup if directory_mode else install_lookup)(
        monkeypatch, release
    )
    network.side_effect = http_error(503)
    if directory_mode:
        assert not populate.directory_loop(album, max_attempts=1)
    else:
        assert not populate.main_loop(source, tmp_path / "Music", max_attempts=1)
    network.assert_called_once()
    assert source.read_text() == original
    assert not list(album.iterdir())
    cast(MagicMock, populate.time.sleep).assert_not_called()


def test_main_loop_forwards_retry_options_to_directory_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = MagicMock(return_value=True)
    monkeypatch.setattr(populate, "directory_loop", runner)
    assert populate.main_loop(
        tmp_path / "missing.txt",
        target_dir=tmp_path,
        max_attempts=7,
        retry_delay=4,
        max_retry_delay=20,
    )
    runner.assert_called_once_with(
        tmp_path,
        30,
        True,
        False,
        False,
        None,
        interactive=False,
        max_attempts=7,
        retry_delay=4,
        max_retry_delay=20,
    )


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not JSON",
        b"[]",
        b'{"error": "Search service failed"}',
        b"{}",
        b'{"releases": null}',
    ],
)
def test_invalid_search_response_is_not_reported_as_no_matches(
    monkeypatch: pytest.MonkeyPatch,
    payload: bytes,
) -> None:
    network = MagicMock(return_value=BytesIO(payload))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with pytest.raises(ValueError) as error:
        populate.search_candidates(
            populate.MusicBrainz(), "release", "Paul McCartney", "McCartney II"
        )
    assert "No MusicBrainz matches" not in str(error.value)
    network.assert_called_once()


@pytest.mark.parametrize(
    "header,expected",
    [("7", 7.0), ("999999", 999999.0), ("0", 2.0), ("1", 2.0), ("invalid", 2.0)],
)
def test_retry_after_seconds_respected(
    monkeypatch: pytest.MonkeyPatch,
    header: str,
    expected: float,
) -> None:
    monkeypatch.setattr(
        catalogue_http,
        "urlopen",
        MagicMock(side_effect=[http_error(503, header), BytesIO(b"{}")]),
    )
    sleep = MagicMock()
    monkeypatch.setattr(populate.time, "sleep", sleep)
    assert populate.MusicBrainz().get("release", query="test") == {}
    assert sleep.call_args_list[0].args[0] == expected


def test_retry_after_http_date() -> None:
    future = format_datetime(
        datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True
    )
    assert 58 <= catalogue_http.retry_after_delay(future, 2.0) <= 60
    past = format_datetime(
        datetime.now(timezone.utc) - timedelta(seconds=60), usegmt=True
    )
    assert catalogue_http.retry_after_delay(past, 2.0) == 2.0


@pytest.mark.parametrize("body", [b"not JSON", b"[]"])
def test_invalid_catalogue_response_not_retried(
    monkeypatch: pytest.MonkeyPatch, body: bytes
) -> None:
    network = MagicMock(return_value=BytesIO(body))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with pytest.raises(ValueError):
        populate.MusicBrainz().get("release", query="test")
    network.assert_called_once()


def test_empty_track_search_broadens_without_selecting_if_still_empty(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Converter - Conquerer\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    network.side_effect = [
        BytesIO(b'{"recordings": []}'),
        BytesIO(b'{"recordings": []}'),
    ]
    assert not populate.main_loop(source, tmp_path / "Music")
    assert network.call_count == 2
    queries = [
        parse_qs(urlsplit(cast(Request, call.args[0]).full_url).query)["query"][0]
        for call in network.call_args_list
    ]
    assert queries == ['artist:"Artist" AND recording:"Album"', 'recording:"Album"']
    assert client.chat.completions.create.call_count == 1
    assert source.read_text() == "Converter - Conquerer\n"


def test_recording_search_strips_parenthesized_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    network = MagicMock(return_value=BytesIO(b'{"recordings": []}'))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with pytest.raises(populate.NoCatalogueMatch):
        populate.search_candidates(
            populate.MusicBrainz(),
            "recording",
            "Artist",
            "Tu No Me Quisiste (1986)",
            without_artist=True,
        )
    url = cast(Request, network.call_args.args[0]).full_url
    assert url.endswith("query=recording%3A%22Tu+No+Me+Quisiste%22&limit=10&fmt=json")
    assert parse_qs(urlsplit(url).query)["query"] == ['recording:"Tu No Me Quisiste"']


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Song (1986)", "Song"),
        ("Song (Live) (1986)", "Song (Live)"),
        ("Song (Live)", "Song (Live)"),
        ("Song (19865)", "Song (19865)"),
    ],
)
def test_recording_search_title(title: str, expected: str) -> None:
    assert populate.recording_search_title(title) == expected


def test_model_title_year_is_used_for_fallback_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = model_client('kind: track\nartist: Artist\ntitle: "Song (1986)"')
    search = MagicMock(
        side_effect=[populate.NoCatalogueMatch("no match"), RuntimeError("stop")]
    )
    monkeypatch.setattr(populate, "search_candidates", search)
    with pytest.raises(RuntimeError, match="stop"):
        populate.resolve_request(
            "Artist - Song (1986)", cast(OpenAI, client), populate.MusicBrainz()
        )
    assert search.call_args_list[0].args[3] == "Song"
    assert search.call_args_list[1].args[3] == "Song"
    assert search.call_args_list[1].kwargs == {"without_artist": True, "year": 1986}


@pytest.mark.parametrize("matched_year", [1990, 1989, 1991, None])
def test_track_search_falls_back_for_compilation_credit(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    matched_year: int | None,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text('Kool DJ Red Alert - "Red Alert Chant" (1990)\n')
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Kool DJ Red Alert\ntitle: Red Alert Chant",
        "option: 1\ngenre: Classic Rock",
    ).chat.completions.create.side_effect
    release["title"] = "Let's Make It Happen"
    release["date"] = "1990"
    release["artist-credit"] = [{"name": "Kool DJ Red Alert"}]
    media = cast(list[dict[str, object]], release["media"])
    tracks = cast(list[dict[str, object]], media[0]["tracks"])
    tracks[0]["title"] = "Red Alert Chant"
    tracks[0]["artist-credit"] = [{"name": "DJ Premiere"}]
    candidate: dict[str, object] = {
        "id": RECORDING_ID,
        "title": "Red Alert Chant",
        "artist-credit": [{"name": "DJ Premiere"}],
        "releases": [
            {
                "id": RELEASE_ID,
                "title": "Let's Make It Happen",
                "date": "1990",
                "artist-credit": [{"name": "Kool DJ Red Alert"}],
            }
        ],
    }
    searched_years: list[int | None] = [1990, 1989, 1991, None]
    matched_index = searched_years.index(matched_year)
    network.side_effect = [
        *[BytesIO(b'{"recordings": []}') for _ in range(matched_index + 1)],
        BytesIO(
            json.dumps(
                {"recordings": [candidate, {**candidate, "id": OTHER_ID}]}
            ).encode()
        ),
        BytesIO(json.dumps(release).encode()),
    ]
    assert populate.main_loop(source, tmp_path / "Music")
    search_calls = network.call_args_list[:-1]
    queries = [
        parse_qs(urlsplit(cast(Request, call.args[0]).full_url).query)["query"][0]
        for call in search_calls
    ]
    assert queries == [
        'artist:"Kool DJ Red Alert" AND recording:"Red Alert Chant"',
        *[
            'recording:"Red Alert Chant"'
            + (f" AND date:[{year} TO {year}-12-31]" if year is not None else "")
            for year in searched_years[: matched_index + 1]
        ],
    ]
    selection_prompt = client.chat.completions.create.call_args_list[1].kwargs[
        "messages"
    ][1]["content"]
    assert "Kool DJ Red Alert" in selection_prompt and "DJ Premiere" in selection_prompt
    files = list((tmp_path / "Music").rglob("*.yml"))
    assert len(files) == 1
    data = _track_data(files[0].read_text())
    assert data["artist"] == "DJ Premiere"
    assert data["albumartist"] == "Kool DJ Red Alert"
    assert data["year"] == 1990
    assert source.read_text() == ""


@pytest.mark.parametrize(
    ("text", "title", "expected_query"),
    [
        ("Artist - 1990", "1990", 'recording:"1990"'),
        ("Artist - Title 1990 1991", "Title", 'recording:"Title"'),
        (
            "Artist - Title 1990",
            "Title",
            'recording:"Title" AND date:[1990 TO 1990-12-31]',
        ),
    ],
)
def test_broadened_search_uses_only_unambiguous_request_years(
    text: str,
    title: str,
    expected_query: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = model_client(f"kind: track\nartist: Artist\ntitle: '{title}'")
    network = MagicMock(side_effect=[BytesIO(b'{"recordings": []}') for _ in range(5)])
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    with pytest.raises(populate.NoCatalogueMatch):
        populate.resolve_request(text, cast(OpenAI, client), populate.MusicBrainz())
    assert parse_qs(
        urlsplit(cast(Request, network.call_args_list[1].args[0]).full_url).query
    )["query"] == [expected_query]
    if "date:" in expected_query:
        assert network.call_count == 5
        queries = [
            parse_qs(urlsplit(cast(Request, call.args[0]).full_url).query)["query"]
            for call in network.call_args_list[2:]
        ]
        assert queries == [
            [f'recording:"{title}" AND date:[1989 TO 1989-12-31]'],
            [f'recording:"{title}" AND date:[1991 TO 1991-12-31]'],
            [f'recording:"{title}"'],
        ]
    else:
        assert network.call_count == 2


def test_broadened_track_search_can_be_rejected(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First (1990)\n")
    client, network = install_lookup(monkeypatch, release, kind="track")
    client.chat.completions.create.side_effect = model_client(
        "kind: track\nartist: Artist\ntitle: First",
        "error: No convincing match",
    ).chat.completions.create.side_effect
    network.side_effect = [
        BytesIO(b'{"recordings": []}'),
        BytesIO(b'{"recordings": []}'),
        BytesIO(
            json.dumps(
                {
                    "recordings": [
                        {
                            "id": RECORDING_ID,
                            "title": "First",
                            "releases": [{"id": RELEASE_ID, "date": "2000"}],
                        },
                        {
                            "id": OTHER_ID,
                            "title": "First (alternate)",
                            "releases": [{"id": RELEASE_ID, "date": "2000"}],
                        },
                    ]
                }
            ).encode()
        ),
    ]
    assert not populate.main_loop(source, tmp_path / "Music")
    assert network.call_count == 3
    assert source.read_text() == "Artist - First (1990)\n"
    assert not (tmp_path / "Music").exists()


def test_invalid_broadened_search_response_does_not_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = model_client("kind: track\nartist: Artist\ntitle: First")
    network = MagicMock(
        side_effect=[BytesIO(b'{"recordings": []}'), BytesIO(b'{"error": "failed"}')]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    with pytest.raises(ValueError, match="MusicBrainz search error"):
        populate.resolve_request(
            "Artist - First (1990)", cast(OpenAI, client), populate.MusicBrainz()
        )
    assert network.call_count == 2
    assert client.chat.completions.create.call_count == 1


def test_empty_album_request_does_not_broaden(monkeypatch: pytest.MonkeyPatch) -> None:
    client = model_client("kind: album\nartist: Artist\ntitle: Album")
    network = MagicMock(return_value=BytesIO(b'{"releases": []}'))
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with pytest.raises(populate.NoCatalogueMatch):
        populate.resolve_request(
            "Artist - Album (album)", cast(OpenAI, client), populate.MusicBrainz()
        )
    network.assert_called_once()


def test_release_query_is_minimal_and_encoded_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    network = MagicMock(
        return_value=BytesIO(b'{"releases": [{"title": "McCartney II"}]}')
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    assert populate.search_candidates(
        populate.MusicBrainz(),
        "release",
        "Paul McCartney",
        "McCartney II",
    ) == [{"title": "McCartney II"}]
    request = network.call_args.args[0]
    assert isinstance(request, Request)
    assert request.full_url == (
        "https://musicbrainz.org/ws/2/release?"
        "query=artist%3A%22Paul+McCartney%22+AND+release%3A%22McCartney+II%22&limit=10&fmt=json"
    )
    assert request.get_header("User-agent") == populate.USER_AGENT
    assert "https://github.com/moongas-org/" in populate.USER_AGENT
    assert request.get_header("Accept") == "application/json"


def test_search_can_be_rejected_without_writing(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Unknown - Title\n")
    client, network = install_lookup(monkeypatch, release)
    client.chat.completions.create.side_effect = model_client(
        "kind: album\nartist: Unknown\ntitle: Title",
        "error: Results belong to another artist",
    ).chat.completions.create.side_effect
    network.side_effect = [
        BytesIO(
            json.dumps(
                {"recordings": [{"id": RECORDING_ID, "title": "Unrelated"}]}
            ).encode()
        ),
    ]
    assert not populate.main_loop(source, tmp_path / "Music")
    assert network.call_count == 1
    assert source.read_text() == "Unknown - Title\n"
    assert not (tmp_path / "Music").exists()


@pytest.mark.parametrize("delimiter", [" - ", " — ", " – ", " by ", " par ", " BY "])
def test_request_delimiters_are_sent_as_separate_parts(
    delimiter: str,
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
) -> None:
    client, _ = install_lookup(monkeypatch, release, kind="track")
    text = f"First{delimiter}Artist"

    populate.resolve_request(text, cast(OpenAI, client), populate.MusicBrainz())
    messages = client.chat.completions.create.call_args_list[0].kwargs["messages"]
    assert text in messages[1]["content"]
    assert (
        json.dumps(["First", delimiter.strip(), "Artist"], ensure_ascii=False)
        in messages[1]["content"]
    )
    assert '"by" and "par"' in messages[0]["content"]


def test_request_delimiters_do_not_split_url_or_unspaced_hyphen(
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
) -> None:
    client, network = install_lookup(monkeypatch, release, kind="track")
    network.side_effect = [
        BytesIO(b'{"title":"First - Artist","author_name":"Artist"}'),
        *list(network.side_effect),
    ]
    text = "First-Track by Artist https://youtu.be/vabnZ9-ex7o"

    populate.resolve_request(text, cast(OpenAI, client), populate.MusicBrainz())
    prompt = client.chat.completions.create.call_args_list[0].kwargs["messages"][1][
        "content"
    ]
    assert text in prompt
    assert '["First-Track", "by", "Artist"]' in prompt
    assert "YouTube video title: First - Artist" in prompt


@pytest.mark.parametrize(
    ("input_text", "model_kind", "expected"),
    [
        ("Artist - First", "album", "recording"),
        ("Artist - First (ALBUM)", "track", "release"),
    ],
)
def test_text_scope_is_determined_by_explicit_album_word(
    input_text: str,
    model_kind: str,
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
    release: dict[str, object],
) -> None:
    client, network = install_lookup(
        monkeypatch, release, kind="track" if expected == "recording" else "album"
    )
    responses = list(client.chat.completions.create.side_effect)
    responses[0].choices[
        0
    ].message.content = f"kind: {model_kind}\nartist: Artist\ntitle: First\n"
    client.chat.completions.create.side_effect = responses
    _, recording_id, _ = populate.resolve_request(
        input_text, cast(OpenAI, client), populate.MusicBrainz()
    )
    assert (recording_id is not None) == (expected == "recording")
    assert f"/{expected}?" in network.call_args_list[0].args[0].full_url


@pytest.mark.parametrize(
    ("url", "payload", "kind", "metadata"),
    [
        (
            "https://www.youtube.com/watch?v=vabnZ9-ex7o&list=PLabc",
            b'{"title": "Artist - Track", "author_name": "Artist"}',
            "track",
            "Artist - Track",
        ),
        (
            "https://youtu.be/vabnZ9-ex7o",
            b'{"title": "Artist - Track", "author_name": "Artist"}',
            "track",
            "Artist - Track",
        ),
        (
            "https://www.youtube.com/playlist?list=PLabc",
            b'<script>"playlistMetadataRenderer":{"title":"Artist - Album"}</script>',
            "album",
            "Artist - Album",
        ),
        (
            "https://www.shazam.com/song/123456/some-album",
            b'<link rel="canonical" href="https://www.shazam.com/song/123456/track">'
            b'<meta property="og:title" content="Track - Artist &amp; Guest">',
            "track",
            "Track - Artist & Guest",
        ),
        (
            "Too Close par Next https://www.shazam.com/track/5878414/too-close?referrer=share",
            b'<link rel="canonical" href="https://www.shazam.com/song/5878414/too-close">'
            b'<meta property="og:title" content="Too Close - Next">',
            "track",
            "Too Close - Next",
        ),
    ],
)
def test_url_metadata_and_scope(
    url: str,
    payload: bytes,
    kind: str,
    metadata: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    network = MagicMock(return_value=BytesIO(payload))
    monkeypatch.setattr(populate, "urlopen", network)
    result_kind, result_metadata = populate.request_url_metadata(url)
    assert result_kind == kind
    assert metadata in result_metadata
    assert network.call_count == 1


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com.evil.example/watch?v=vabnZ9-ex7o",
        "https://www.youtube.com/playlist?list=../../etc",
        "https://www.shazam.com/song/not-a-number",
        "https://user@www.youtube.com/watch?v=vabnZ9-ex7o",
        "file:///etc/passwd",
        "https://youtu.be/vabnZ9-ex7o https://shazam.com/song/123/track",
    ],
)
def test_unsupported_urls_are_rejected_without_fetch(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    network = MagicMock()
    monkeypatch.setattr(populate, "urlopen", network)
    with pytest.raises(ValueError):
        populate.request_url_metadata(url)
    network.assert_not_called()


def test_shazam_rejects_unrelated_canonical_song(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = (
        b'<link rel="canonical" href="https://www.shazam.com/song/999/other">'
        b'<meta property="og:title" content="Unrelated - Artist">'
    )
    monkeypatch.setattr(populate, "urlopen", MagicMock(return_value=BytesIO(page)))
    with pytest.raises(ValueError, match="different or unknown song"):
        populate.request_url_metadata("https://www.shazam.com/song/123/track")


def test_shazam_mismatched_page_uses_written_request(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text(
        "Too Close par Next https://www.shazam.com/track/5878414/too-close?referrer=share\n"
    )
    client, network = install_lookup(monkeypatch, release, kind="track")
    page = (
        b'<link rel="canonical" href="https://www.shazam.com/song/999/other">'
        b'<meta property="og:title" content="Unrelated - Artist">'
    )
    network.side_effect = [BytesIO(page), *list(network.side_effect)]

    assert populate.main_loop(source, tmp_path / "Music")
    assert source.read_text() == ""
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == 1
    prompt = client.chat.completions.create.call_args_list[0].kwargs["messages"][1][
        "content"
    ]
    assert prompt.startswith("Too Close par Next\n\n")
    assert '["Too Close", "par", "Next"]' in prompt
    assert "using the written request without Shazam metadata" in caplog.text


def test_unavailable_popularity_keeps_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    artist_id = "44444444-4444-4444-8444-444444444444"
    source = tmp_path / "todo.txt"
    source.write_text("Artist\n")
    client = model_client("kind: artist\nartist: Artist", f"artistId: {artist_id}")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    network = MagicMock(
        side_effect=[
            BytesIO(json.dumps({"artists": [{"id": artist_id}]}).encode()),
            BytesIO(b"[]"),
        ]
    )
    monkeypatch.setattr(populate, "urlopen", network)
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    with caplog.at_level(logging.WARNING):
        assert not populate.main_loop(source, tmp_path / "Music")
    assert "No ListenBrainz popularity data" in caplog.text
    assert source.read_text() == "Artist\n"


def test_artist_only_selects_highest_listen_count(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artist_id = "44444444-4444-4444-8444-444444444444"
    source = tmp_path / "todo.txt"
    source.write_text("Artist\n")
    client = model_client(
        "kind: artist\nartist: Artist",
        f"artistId: {artist_id}",
        "option: 1\ngenre: Classic Rock",
    )
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, client))
    responses: list[object] = [
        {"artists": [{"id": artist_id, "name": "Artist"}]},
        [
            {"recording_mbid": OTHER_ID, "total_listen_count": 1},
            {"recording_mbid": RECORDING_ID, "total_listen_count": 100},
        ],
        {"id": RECORDING_ID, "title": "First", "releases": [{"id": RELEASE_ID}]},
        release,
    ]
    network = MagicMock(
        side_effect=[BytesIO(json.dumps(item).encode()) for item in responses]
    )
    monkeypatch.setattr(catalogue_http, "urlopen", network)
    monkeypatch.setattr(populate, "urlopen", network)
    monkeypatch.setattr(populate.time, "sleep", MagicMock())
    monkeypatch.setattr(
        populate, "infer_genre_from_neighbors", MagicMock(return_value="Classic Rock")
    )
    assert populate.main_loop(source, tmp_path / "Music")
    assert client.chat.completions.create.call_count == 2
    assert [path.name for path in (tmp_path / "Music").rglob("*.yml")] == [
        "01 - First.yml"
    ]
    assert source.read_text() == ""
    assert (
        f"top-recordings-for-artist/{artist_id}"
        in network.call_args_list[1].args[0].full_url
    )
    assert f"recording/{RECORDING_ID}?" in network.call_args_list[2].args[0].full_url


def test_existing_track_in_other_collection_directory_is_success(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music, /data/MusicOther]\n"
    )
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    install_lookup(monkeypatch, release, kind="track")
    existing = tmp_path / "data/MusicOther/Artist/Different Album [1990]/03 - First.yml"
    existing.parent.mkdir(parents=True)
    existing.write_text("trackData:\n  title: First\n  artist: Artist\n")
    assert populate.main_loop(source)
    assert source.read_text() == ""
    assert not (tmp_path / "data/Music").exists()
    assert existing.read_text() == "trackData:\n  title: First\n  artist: Artist\n"


@pytest.mark.parametrize(
    ("url", "scope", "page"),
    [
        (
            "https://youtube.com/watch?v=vabnZ9-ex7o&list=PLabc",
            "track",
            b'{"title": "Artist - First", "author_name": "Artist"}',
        ),
        (
            "https://youtube.com/playlist?list=PLabc",
            "album",
            b'<script>"playlistMetadataRenderer":{"title":"Artist - Album"}</script>',
        ),
        (
            "https://shazam.com/song/123456/album",
            "track",
            b'<link rel="canonical" href="https://www.shazam.com/song/123456/first">'
            b'<meta property="og:title" content="First - Artist">',
        ),
    ],
)
def test_url_end_to_end_enforces_scope(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    scope: str,
    page: bytes,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text(url + "\n")
    client, network = install_lookup(monkeypatch, release, kind=scope)
    responses = list(client.chat.completions.create.side_effect)
    responses[0].choices[
        0
    ].message.content = f"kind: {'track' if scope == 'album' else 'album'}\nartist: Artist\ntitle: First\n"
    client.chat.completions.create.side_effect = responses
    network.side_effect = [BytesIO(page), *list(network.side_effect)]
    assert populate.main_loop(source, tmp_path / "Music")
    assert len(list((tmp_path / "Music").rglob("*.yml"))) == (
        2 if scope == "album" else 1
    )
    assert source.read_text() == ""
    assert "YouTube" in client.chat.completions.create.call_args_list[0].kwargs[
        "messages"
    ][1]["content"] or (
        "Shazam"
        in client.chat.completions.create.call_args_list[0].kwargs["messages"][1][
            "content"
        ]
    )


def test_existing_media_tags_count_as_duplicate(tmp_path: Path) -> None:
    album = tmp_path / "Artist" / "Album [2000]"
    album.mkdir(parents=True)
    media = album / "track.mp3"
    tags = _new_id3()
    tags.add(TIT2(encoding=3, text=["First"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.save(media)
    proposed = [
        (
            tmp_path / "unused.yml",
            populate.dump_yaml({"trackData": {"artist": "Artist", "title": "First"}}),
        )
    ]
    assert populate.find_existing_track(proposed, [tmp_path]) == media


def test_duplicate_index_reuses_previous_scan_and_finds_generated_tracks(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("first request\nsecond request\n")
    destination = tmp_path / "Music"
    client, _ = install_lookup(monkeypatch, release, kind="track")
    monkeypatch.setattr(
        populate,
        "resolve_request",
        MagicMock(return_value=(release, RECORDING_ID, "Classic Rock")),
    )
    walker = MagicMock(wraps=populate.iter_duplicate_candidates)
    monkeypatch.setattr(populate, "iter_duplicate_candidates", walker)
    assert populate.main_loop(source, destination, sleep_between_files=0)
    assert walker.call_count == 1
    assert len(list(destination.rglob("*.yml"))) == 1
    assert source.read_text() == ""
    client.chat.completions.create.assert_not_called()


def test_duplicate_scan_reports_progress_and_avoids_symlink_cycles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    album = tmp_path / "Music" / "Artist" / "Album [2000]"
    album.mkdir(parents=True)
    (album / "loop").symlink_to(tmp_path / "Music", target_is_directory=True)
    (album / "01 - Track.yml").write_text("trackData: {artist: Other, title: Track}\n")
    proposed = [
        (
            album / "new.yml",
            populate.dump_yaml({"trackData": {"artist": "Artist", "title": "New"}}),
        )
    ]
    clock = iter([0.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0])
    monkeypatch.setattr(populate.time, "monotonic", lambda: next(clock, 12.0))
    with caplog.at_level(logging.INFO):
        assert populate.find_existing_track(proposed, [tmp_path / "Music"]) is None
    assert "Checking collection for an existing track" in caplog.text
    assert "scanned" in caplog.text.lower()
    assert "Skipping already visited" in caplog.text
    assert "No matching track found" in caplog.text


def test_duplicate_index_resumes_after_match_and_caches_all_prior_entries(
    tmp_path: Path,
) -> None:
    album = tmp_path / "Artist" / "Album [2000]"
    album.mkdir(parents=True)
    first = album / "01 - First.yml"
    second = album / "02 - Second.yml"
    first.write_text("trackData: {artist: Artist, title: First}\n")
    second.write_text("trackData: {artist: Artist, title: Second}\n")

    def proposed(title: str) -> list[tuple[Path, str]]:
        return [
            (
                album / "new.yml",
                populate.dump_yaml({"trackData": {"artist": "Artist", "title": title}}),
            )
        ]

    index = populate.ExistingTrackIndex([tmp_path])
    assert index.find(proposed("First")) == first
    assert index.scanned == 1
    assert index.find(proposed("Second")) == second
    assert index.scanned == 2
    assert index.find(proposed("First")) == first
    assert index.scanned == 2
    assert index.find(proposed("Missing")) is None
    assert index.find(proposed("First")) == first


def test_failed_duplicate_scan_does_not_turn_into_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_roots: list[Path]) -> Iterator[Path]:
        yield from ()
        raise OSError("directory read failed")

    monkeypatch.setattr(populate, "iter_duplicate_candidates", fail)
    index = populate.ExistingTrackIndex([tmp_path])
    tracks = [
        (
            tmp_path / "track.yml",
            populate.dump_yaml({"trackData": {"artist": "A", "title": "B"}}),
        )
    ]
    for _ in range(2):
        with pytest.raises(OSError, match="directory read failed"):
            index.find(tracks)


def test_existing_media_skips_request_and_removes_line(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    destination = tmp_path / "Music"
    album = destination / "Artist" / "Other Album [2000]"
    album.mkdir(parents=True)
    tags = _new_id3()
    tags.add(TIT2(encoding=3, text=["First"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.save(album / "track.mp3")
    install_lookup(monkeypatch, release, kind="track")
    assert populate.main_loop(source, destination)
    assert source.read_text() == ""
    assert not list(destination.rglob("*.yml"))


@pytest.mark.parametrize("extension", [".yml", ".yaml"])
def test_force_refreshes_existing_single_track(
    tmp_path: Path,
    release: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    extension: str,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("Artist - First\n")
    destination = tmp_path / "Music"
    path, content = populate.build_tracks(
        release, RECORDING_ID, "Classic Rock", destination
    )[0]
    path = path.with_suffix(extension)
    path.parent.mkdir(parents=True)
    original = content.replace("Classic Rock", "Jazz")
    path.write_text(original)
    tags = _new_id3()
    tags.add(TIT2(encoding=3, text=["First"]))
    tags.add(TPE1(encoding=3, text=["Artist"]))
    tags.save(path.with_suffix(".mp3"))
    install_lookup(monkeypatch, release, kind="track")
    assert populate.main_loop(source, destination, force=True)
    assert load_track_yaml_file(path).track_data.genre == "Classic Rock"
    assert path.with_name(path.name + ".bak").read_text() == original
    assert not path.with_suffix(".yml" if extension == ".yaml" else ".yaml").exists()
    assert source.read_text() == ""


def test_unresolved_request_is_warned_and_remains_in_queue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    source = tmp_path / "todo.txt"
    source.write_text("https://unsupported.example/song\n")
    monkeypatch.setattr(populate, "get_client", lambda: cast(OpenAI, model_client()))
    with caplog.at_level(logging.WARNING):
        assert not populate.main_loop(source, tmp_path / "Music")
    assert any(
        record.levelno == logging.WARNING
        and "Unsupported request URL" in record.message
        for record in caplog.records
    )
    assert source.read_text() == "https://unsupported.example/song\n"
