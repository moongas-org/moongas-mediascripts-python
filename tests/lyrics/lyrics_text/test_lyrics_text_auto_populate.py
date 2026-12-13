import sys
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace

import pytest

from mediascripts.lyrics.lyrics_text import lyrics_text_auto_populate as combined
from mediascripts.lyrics.lyrics_text import (
    lyrics_text_auto_populate_from_media as transcription,
)
from mediascripts.lyrics.lyrics_text import (
    lyrics_text_auto_populate_from_lrclib as lrclib,
)
from mediascripts.lyrics.lyrics_text import lyrics_text_common


class Segment:
    def __init__(self, text: str) -> None:
        self.text = text
        self.start = 0.0


class Model:
    def __init__(self) -> None:
        self.transcribed: list[tuple[str, str]] = []

    def transcribe(
        self,
        audio: str,
        *,
        language: str,
    ) -> tuple[Iterable[Segment], object]:
        self.transcribed.append((audio, language))
        return iter([Segment("Fallback lyrics")]), object()


def make_track(directory: Path, name: str = "01 - Track.mp3") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    track = directory / name
    track.touch()
    return track


def empty_cache() -> dict[str, dict[str, str]]:
    return {}


def save_cache(cache: dict[str, dict[str, str]]) -> None:
    pass


def keep_order(tracks: list[Path]) -> None:
    pass


def load_model(*args: object) -> Model:
    return Model()


def lookup_miss(path: Path) -> str:
    return lrclib.STATUS_NOT_FOUND


def setup_lrclib(
    monkeypatch: pytest.MonkeyPatch,
    process: object,
) -> None:
    monkeypatch.setattr(combined.lrclib, "load_lookup_cache", empty_cache)
    monkeypatch.setattr(combined.lrclib, "process_track", process)
    monkeypatch.setattr(combined.lrclib, "save_lookup_cache", save_cache)
    monkeypatch.setattr(combined.lrclib, "wait_before_request", lambda: None)
    monkeypatch.setattr(combined.random, "shuffle", keep_order)


@pytest.mark.parametrize("entry_point", ["combined", "lrclib", "media"])
@pytest.mark.parametrize("metadata", ["yaml", "tags"])
def test_instrumental_genre_creates_empty_lyrics_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entry_point: str,
    metadata: str,
) -> None:
    track = make_track(tmp_path)
    if metadata == "yaml":
        track.with_suffix(".YAML").write_text(
            "trackData:\n  genre: Jazz (iNsTrUmEnTaL)\n", encoding="utf-8"
        )
    else:

        def fake_mutagen_file(*args: object, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(tags={"genre": ["Rock INSTRUMENTAL"]})

        monkeypatch.setattr(lyrics_text_common.mutagen, "File", fake_mutagen_file)

    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("Instrumental tracks must not be looked up or transcribed")

    setup_lrclib(monkeypatch, unexpected)
    monkeypatch.setattr(lrclib, "lookup_lyrics", unexpected)
    monkeypatch.setattr(combined, "load_transcription_model", unexpected)
    monkeypatch.setattr(transcription, "load_transcription_model", unexpected)

    def run() -> None:
        if entry_point == "combined":
            assert combined.main_loop(specific_file=track) == 0
        elif entry_point == "lrclib":
            lrclib.main_loop(0, specific_file=track)
        else:
            assert transcription.main_loop(specific_file=track) == 0

    run()
    assert track.with_suffix(".txt").read_bytes() == b""
    track.with_suffix(".txt").write_text("existing lyrics", encoding="utf-8")
    run()
    assert track.with_suffix(".txt").read_text(encoding="utf-8") == "existing lyrics"


def test_saves_lrclib_result_without_loading_transcription(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = make_track(tmp_path)
    events: list[str] = []

    def lookup(path: Path) -> str:
        events.append("lrclib")
        path.with_suffix(".txt").write_text("LRCLIB lyrics\n", encoding="utf-8")
        return lrclib.STATUS_SAVED

    setup_lrclib(monkeypatch, lookup)

    def unexpected_model(*args: object) -> None:
        pytest.fail("A successful LRCLIB result must not load a model")

    monkeypatch.setattr(combined, "load_transcription_model", unexpected_model)
    assert combined.main_loop(specific_file=track) == 0
    assert events == ["lrclib"]
    assert track.with_suffix(".txt").read_text(encoding="utf-8") == "LRCLIB lyrics\n"


@pytest.mark.parametrize(
    "lookup_status",
    [
        lrclib.STATUS_NOT_FOUND,
        lrclib.STATUS_ERROR,
        lrclib.STATUS_RETRY,
    ],
)
def test_falls_back_to_media_after_lrclib_does_not_find_lyrics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lookup_status: str,
) -> None:
    track = make_track(tmp_path)
    events: list[str] = []
    model = Model()

    def lookup(path: Path) -> str:
        events.append("lrclib")
        return lookup_status

    def load_model(model_name: str, device: str | None) -> Model:
        events.append("load-model")
        assert model_name == "medium"
        assert device == "cpu"
        return model

    def transcribe(path: Path, actual_model: Model, language: str) -> str:
        events.append("media")
        assert actual_model is model
        assert language == "fr"
        return transcription.STATUS_SAVED

    setup_lrclib(monkeypatch, lookup)
    monkeypatch.setattr(combined.lrclib, "LRCLIB_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(combined, "load_transcription_model", load_model)
    monkeypatch.setattr(combined.media_transcription, "process_track", transcribe)

    assert (
        combined.main_loop(
            specific_file=track,
            model_name="medium",
            language="fr",
            device="cpu",
        )
        == 0
    )
    assert events == ["lrclib", "load-model", "media"]
    assert model.transcribed == []


def test_cached_not_found_skips_lrclib_but_still_tries_media(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = make_track(tmp_path)
    key = str(track.resolve())
    cache = {key: {"status": lrclib.STATUS_NOT_FOUND}}
    monkeypatch.setattr(combined.lrclib, "load_lookup_cache", lambda: cache)

    def unexpected_lookup(path: Path) -> None:
        pytest.fail("Cached not-found result should skip LRCLIB")

    monkeypatch.setattr(combined.lrclib, "process_track", unexpected_lookup)
    monkeypatch.setattr(combined.lrclib, "save_lookup_cache", save_cache)
    monkeypatch.setattr(combined.random, "shuffle", keep_order)
    model = Model()

    def existing_model(*args: object) -> Model:
        return model

    def saved(path: Path, actual_model: Model, language: str) -> str:
        return transcription.STATUS_SAVED

    monkeypatch.setattr(combined, "load_transcription_model", existing_model)
    monkeypatch.setattr(combined.media_transcription, "process_track", saved)
    assert combined.main_loop(specific_file=track) == 0


def test_fallback_transcription_uses_artist_language(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artist = tmp_path / "Artist"
    track = make_track(artist / "Album [2000]")
    (artist / "artist.yml").write_text(
        "artistData:\n  artistNames: [Artist]\n  city: ''\n  countryCode: ''\n"
        "  regionCode: ''\n  languageCodes: [es, en]\n",
        encoding="utf-8",
    )
    setup_lrclib(monkeypatch, lookup_miss)
    model = Model()

    def existing_model(*args: object) -> Model:
        return model

    monkeypatch.setattr(combined, "load_transcription_model", existing_model)
    assert combined.main_loop(specific_file=track, language="fr") == 0
    assert model.transcribed == [(str(track), "es")]


def test_transcription_failure_is_reported_after_lrclib_miss(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = make_track(tmp_path)
    setup_lrclib(monkeypatch, lookup_miss)
    monkeypatch.setattr(combined, "load_transcription_model", load_model)

    def failure(*args: object) -> str:
        return transcription.STATUS_ERROR

    monkeypatch.setattr(combined.media_transcription, "process_track", failure)
    assert combined.main_loop(specific_file=track) == 1


def test_cli_accepts_the_union_of_lookup_and_transcription_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = make_track(tmp_path)
    captured: dict[str, object] = {}

    def main_loop(**options: object) -> int:
        captured.update(options)
        return 0

    monkeypatch.setattr(combined, "main_loop", main_loop)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "lyrics-text-auto-populate",
            "--file",
            str(track),
            "--sleep",
            "0.25",
            "--backoff",
            "0.75",
            "--lookup=false",
            "--transcribe=true",
            "--retry-not-found",
            "--model",
            "medium",
            "--language",
            "fr",
            "--cpu",
        ],
    )
    assert combined.main() == 0
    assert captured == {
        "sleep_between_requests": 0.25,
        "backoff": 0.75,
        "lookup_enabled": False,
        "transcribe_enabled": True,
        "specific_file": track,
        "specific_dir": None,
        "retry_not_found": True,
        "model_name": "medium",
        "language": "fr",
        "device": "cpu",
    }


def test_cli_entry_point_is_registered() -> None:
    import tomllib

    from mediascripts import console

    project_file = Path(__file__).parents[3] / "pyproject.toml"
    config = tomllib.loads(project_file.read_text(encoding="utf-8"))
    assert config["project"]["scripts"]["lyrics-text-auto-populate"] == (
        "mediascripts.console:lyrics_text_auto_populate"
    )
    assert console.lyrics_text_auto_populate.module == combined.__name__
