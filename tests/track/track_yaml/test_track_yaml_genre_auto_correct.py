import logging
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from mediascan.types.genre.genres import Genre
from mediascan.types.track.track_yaml_file_validator import is_mapping, load_document

from mediascripts.track.track_yaml import track_yaml_genre_auto_correct as correct


def track_genre(path: Path) -> object:
    data = load_document(path.read_text())["trackData"]
    assert is_mapping(data)
    return data.get("genre")


@pytest.mark.parametrize(
    ("album", "siblings", "expected"),
    [
        ({"genres": ["Jazz"]}, ["Classic Rock", "Classic Rock"], "Jazz"),
        (
            {"genres": ["invalid"]},
            ["Classic Rock", "Classic Rock", "Jazz"],
            "Classic Rock",
        ),
        ({"genres": ["Jazz", "Classic Rock"]}, ["Jazz", "Classic Rock"], None),
        ({}, ["invalid", None], None),
    ],
)
def test_local_genre(
    album: dict[str, object], siblings: list[object], expected: str | None
) -> None:
    assert correct.local_genre(album, siblings) == expected


def test_instrumental_local_genre_prefers_instrumental_candidates() -> None:
    instrumental = next(
        genre.value for genre in Genre if genre.value.endswith(" (Instrumental)")
    )
    regular = next(
        genre.value for genre in Genre if not genre.value.endswith(" (Instrumental)")
    )

    assert (
        correct.local_genre({"genres": [regular, instrumental]}, [], instrumental=True)
        == instrumental
    )
    assert (
        correct.local_genre({}, [regular, instrumental], instrumental=True)
        == instrumental
    )


@pytest.fixture
def track(tmp_path: Path) -> Path:
    path = tmp_path / "Artist" / "Album [1995]" / "01 - Song.yml"
    path.parent.mkdir(parents=True)
    path.write_text(
        '# keep comment\ntrackData:\n  artist: Artist\n  title: Song\n  genre: "Jazz"\n'
    )
    return path


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", True),
        (b" \n\t", True),
        (b"x" * 99, True),
        (b"x" * 100, False),
        (b" " * 100, True),
    ],
)
def test_instrumental_detection_uses_lyrics_content_and_size(
    track: Path, content: bytes, expected: bool
) -> None:
    track.with_suffix(".txt").write_bytes(content)
    assert correct.is_instrumental_track(track) is expected


def test_missing_lyrics_file_does_not_imply_instrumental(track: Path) -> None:
    assert not track.with_suffix(".txt").exists()
    assert not correct.is_instrumental_track(track)


def test_instrumental_track_keeps_existing_instrumental_genre(
    track: Path,
) -> None:
    instrumental = next(
        genre.value for genre in Genre if genre.value.endswith(" (Instrumental)")
    )
    regular = next(
        genre.value for genre in Genre if not genre.value.endswith(" (Instrumental)")
    )
    track.write_text(
        f'trackData:\n  artist: Artist\n  title: Song\n  genre: "{instrumental}"\n'
    )
    (track.parent / "album.yml").write_text(f'albumData: {{genres: ["{regular}"]}}\n')
    track.with_suffix(".txt").write_text(" ")
    original = track.read_bytes()

    assert correct.main_loop(specific_file=track)
    assert track.read_bytes() == original
    assert not track.with_name(track.name + correct.BACKUP_SUFFIX).exists()


def test_instrumental_track_prefers_instrumental_album_genre(track: Path) -> None:
    instrumental = next(
        genre.value for genre in Genre if genre.value.endswith(" (Instrumental)")
    )
    regular = next(
        genre.value for genre in Genre if not genre.value.endswith(" (Instrumental)")
    )
    (track.parent / "album.yml").write_text(
        f'albumData: {{genres: ["{regular}", "{instrumental}"]}}\n'
    )
    track.with_suffix(".txt").write_bytes(b"short")

    assert correct.main_loop(specific_file=track)
    assert track_genre(track) == instrumental


def test_local_album_genre_updates_only_genre_and_preserves_backup(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (track.parent / "album.yml").write_text("albumData:\n  genres: [Classic Rock]\n")
    original = track.read_text()
    client = MagicMock(side_effect=AssertionError("LLM must not be used"))
    monkeypatch.setattr(correct, "get_client", client)

    assert correct.main_loop(specific_file=track)
    assert track_genre(track) == "Classic Rock"
    assert track.read_text().startswith("# keep comment\n")
    assert track.with_name(track.name + correct.BACKUP_SUFFIX).read_text() == original
    client.assert_not_called()


def test_scan_logs_before_and_during_discovery(
    track: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def files(directory: Path, album_directories_only: bool) -> object:
        assert "Scanning for track YAML files" in caplog.text
        yield track
        yield track.parent / "album.yml"

    monkeypatch.setattr(correct, "iter_collection_files", files)
    monkeypatch.setattr(correct.time, "monotonic", MagicMock(side_effect=[0, 6, 12]))
    with caplog.at_level(logging.INFO, logger=correct.__name__):
        assert correct.discover_tracks(track.parent, album_directories_only=False) == [
            track
        ]
    assert "found 1 track YAML file(s)" in caplog.text
    assert "Scan complete" in caplog.text


def test_logs_evidence_and_local_unchanged_result(
    track: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (track.parent / "album.yml").write_text("albumData: {genres: [Jazz]}\n")
    with caplog.at_level(logging.INFO, logger=correct.__name__):
        assert correct.main_loop(specific_file=track, interactive=True)
    assert "Starting genre correction" in caplog.text
    assert "Reading local genre evidence [1/1]" in caplog.text
    assert "[1/1] Processing" in caplog.text
    assert "Local evidence selected genre 'Jazz'" in caplog.text
    assert "Genre already matches; no change" in caplog.text
    assert "Genre correction complete" in caplog.text


def test_logs_before_llm_request(
    track: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = MagicMock()

    def create(**_kwargs: object) -> MagicMock:
        assert "Requesting genre from LLM model" in caplog.text
        response = MagicMock()
        response.choices[0].message.content = 'genre: "Jazz"'
        return response

    client.chat.completions.create.side_effect = create
    monkeypatch.setattr(correct, "get_client", lambda: client)
    with caplog.at_level(logging.INFO, logger=correct.__name__):
        assert correct.main_loop(specific_file=track)
    assert "LLM selected genre 'Jazz'" in caplog.text
    assert "Genre already matches; no change" in caplog.text


def test_cli_interactive_confirms_after_invalid_response(
    track: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    original = track.read_bytes()
    prompt = MagicMock(side_effect=["invalid", ""])
    monkeypatch.setattr("builtins.input", prompt)
    monkeypatch.setattr(
        sys,
        "argv",
        ["track-yaml-genre-auto-correct", "--file", str(track), "--interactive"],
    )

    assert correct.main() == 0
    assert track_genre(track) == "Classic Rock"
    assert track.with_name(track.name + correct.BACKUP_SUFFIX).read_bytes() == original
    assert prompt.call_count == 2
    output = capsys.readouterr().out
    assert str(track) in output
    assert "Please press ENTER or enter S." in output


def test_interactive_skip_continues_without_touching_skipped_file(
    track: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sibling = track.with_name("02 - Song.yml")
    sibling.write_text("trackData: {artist: Artist, title: Other, genre: Jazz}\n")
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    original = track.read_bytes()
    prompt = MagicMock(side_effect=["S", ""])
    monkeypatch.setattr("builtins.input", prompt)

    assert correct.main_loop(specific_dir=track.parent, interactive=True)
    assert track.read_bytes() == original
    assert not track.with_name(track.name + correct.BACKUP_SUFFIX).exists()
    assert track_genre(sibling) == "Classic Rock"
    assert sibling.with_name(sibling.name + correct.BACKUP_SUFFIX).exists()
    assert prompt.call_count == 2


@pytest.mark.parametrize("dry_run", [False, True])
def test_interactive_dry_run_and_default_do_not_prompt(
    track: Path, monkeypatch: pytest.MonkeyPatch, dry_run: bool
) -> None:
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    prompt = MagicMock(side_effect=AssertionError("Unexpected prompt"))
    monkeypatch.setattr("builtins.input", prompt)

    assert correct.main_loop(specific_file=track, interactive=dry_run, dry_run=dry_run)
    prompt.assert_not_called()
    assert track_genre(track) == ("Jazz" if dry_run else "Classic Rock")


def test_sibling_evidence_is_snapshotted_before_changes(track: Path) -> None:
    sibling = track.with_name("02 - Song.yml")
    sibling.write_text(
        "trackData:\n  artist: Artist\n  title: Other\n  genre: Classic Rock\n"
    )
    assert correct.main_loop(specific_dir=track.parent, llm_enabled=False)
    assert track_genre(track) == "Classic Rock"
    assert track_genre(sibling) == "Jazz"


@pytest.mark.parametrize("genre", ["Classic Rock", "Rock", "", "invented"])
def test_llm_fallback_accepts_only_enum_genres(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
    genre: str,
) -> None:
    original = track.read_text()
    client = MagicMock()
    client.chat.completions.create.return_value.choices[0].message.content = (
        f'genre: "{genre}"'
    )
    monkeypatch.setattr(correct, "get_client", lambda: client)

    assert correct.main_loop(specific_file=track) == (genre == "Classic Rock")
    messages = client.chat.completions.create.call_args.kwargs["messages"]
    assert "Classic Rock" in messages[0]["content"]
    assert "Jazz" in messages[0]["content"]
    if genre == "Classic Rock":
        assert track_genre(track) == genre
    else:
        assert track.read_text() == original
        assert not track.with_name(track.name + correct.BACKUP_SUFFIX).exists()


def test_dry_run_and_disabled_llm_do_not_write(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = track.read_text()
    client = MagicMock(side_effect=AssertionError("LLM must not be used"))
    monkeypatch.setattr(correct, "get_client", client)
    assert correct.main_loop(specific_file=track, llm_enabled=False)
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    assert correct.main_loop(specific_file=track, dry_run=True)
    assert track.read_text() == original
    assert not track.with_name(track.name + correct.BACKUP_SUFFIX).exists()
    client.assert_not_called()


def test_cli_revert_and_clean_use_only_genre_backups(
    track: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = track.read_text()
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    unrelated = track.with_name(track.name + ".bak")
    unrelated.write_text("other backup")
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-genre-auto-correct", "--file", str(track)]
    )
    assert correct.main() == 0
    backup = track.with_name(track.name + correct.BACKUP_SUFFIX)
    assert backup.exists()
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-genre-auto-correct", "--file", str(track), "--revert"]
    )
    assert correct.main() == 0
    assert track.read_text() == original
    assert not backup.exists()
    assert unrelated.read_text() == "other backup"
    backup.write_text("saved")
    monkeypatch.setattr(
        sys, "argv", ["track-yaml-genre-auto-correct", "--file", str(track), "--clean"]
    )
    assert correct.main() == 0
    assert not backup.exists()
    assert unrelated.read_text() == "other backup"


def test_existing_backup_is_never_overwritten(track: Path) -> None:
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    backup = track.with_name(track.name + correct.BACKUP_SUFFIX)
    backup.write_bytes(b"previous backup")
    original = track.read_bytes()
    assert not correct.main_loop(specific_file=track)
    assert track.read_bytes() == original
    assert backup.read_bytes() == b"previous backup"


def test_backup_preserves_original_line_endings(track: Path) -> None:
    original = track.read_bytes().replace(b"\n", b"\r\n")
    track.write_bytes(original)
    (track.parent / "album.yml").write_text("albumData: {genres: [Classic Rock]}\n")
    assert correct.main_loop(specific_file=track)
    assert track.with_name(track.name + correct.BACKUP_SUFFIX).read_bytes() == original


def test_ambiguous_album_files_use_sibling_evidence(track: Path) -> None:
    (track.parent / "album.yml").write_text("albumData: {genres: [Jazz]}\n")
    (track.parent / "album.yaml").write_text("albumData: {genres: [Jazz]}\n")
    sibling = track.with_name("02 - Song.yml")
    sibling.write_text("trackData: {genre: Classic Rock}\n")
    assert correct.main_loop(specific_file=track, llm_enabled=False)
    assert track_genre(track) == "Classic Rock"


def test_reserved_file_rejected(track: Path) -> None:
    album = track.parent / "album.yml"
    album.write_text("albumData: {genres: [Jazz]}\n")
    with pytest.raises(ValueError, match="Expected a track YAML file"):
        correct.main_loop(specific_file=album)
    with pytest.raises(ValueError, match="Expected a track YAML file"):
        correct.backups_action(album, None, revert=True, dry_run=False)


def test_cleanup_ignores_reserved_metadata_backups(track: Path) -> None:
    album_backup = track.parent / "album.yml.genre.bak"
    album_backup.write_text("preserve")
    backup = track.with_name(track.name + correct.BACKUP_SUFFIX)
    backup.write_text("remove")
    correct.backups_action(None, track.parent, revert=False, dry_run=False)
    assert album_backup.read_text() == "preserve"
    assert not backup.exists()


def test_count_zero_does_not_call_llm_or_write(
    track: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = MagicMock(side_effect=AssertionError("LLM must not be used"))
    monkeypatch.setattr(correct, "get_client", client)
    original = track.read_bytes()
    assert correct.main_loop(specific_file=track, count=0)
    assert track.read_bytes() == original
    client.assert_not_called()
