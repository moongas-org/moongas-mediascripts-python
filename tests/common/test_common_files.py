from pathlib import Path

import pytest

from mediascripts.common import files


@pytest.mark.parametrize("names", [[], ["one.mp3"], ["one.mp3", "two.mp3", "one.mp3"]])
def test_shuffled_files_preserves_input_and_all_entries(
    monkeypatch: pytest.MonkeyPatch,
    names: list[str],
) -> None:
    paths = [Path(name) for name in names]
    original = paths.copy()

    def reverse_order(items: list[Path]) -> None:
        items.reverse()

    monkeypatch.setattr(files.random, "shuffle", reverse_order)
    assert files.shuffled_files(iter(paths)) == list(reversed(original))
    assert paths == original


@pytest.mark.parametrize(
    ("name", "expected"),
    [("?", "_"), (".", "_"), ("..", "__"), ("? .", "_ _"), ("R.E.M.", "R_E_M_")],
)
def test_path_component_preserves_sanitized_punctuation(
    name: str,
    expected: str,
) -> None:
    assert files.path_component(name) == expected


@pytest.mark.parametrize("name", ["", " ", "\t\n"])
def test_path_component_rejects_blank_names(name: str) -> None:
    with pytest.raises(ValueError, match="safe path component"):
        files.path_component(name)


@pytest.mark.parametrize("year", [None, 1999])
def test_existing_directory_reuses_punctuation_only_sanitized_name(
    tmp_path: Path,
    year: int | None,
) -> None:
    expected = tmp_path / ("_" if year is None else "_ [1999]")
    expected.mkdir()
    (tmp_path / ("!" if year is None else "! [1999]")).mkdir()
    assert files.existing_directory(tmp_path, "?", year) == expected


@pytest.mark.parametrize(
    "colloquial,standard",
    [
        ("A Little Bit of Somethin'", "A Little Bit of Something"),
        ("SOMETHIN' Else", "Something Else"),
        ("Nothin'", "Nothing"),
        ("Lovin' You", "Loving You"),
        ("Rockin' & Rollin'", "Rocking and Rolling"),
        ("Somethin\u2019", "Something"),
        ("Somethin\u00b4", "Something"),
    ],
)
def test_directory_name_key_equates_explicit_dropped_g_spellings(
    colloquial: str,
    standard: str,
) -> None:
    assert files.directory_name_key(colloquial) == files.directory_name_key(standard)


@pytest.mark.parametrize(
    "first,second",
    [
        ("Somethin", "Something"),
        ("Robin", "Robing"),
        ("Somethin'", "Somethings"),
        ("Somethin' Else", "Something Else (Deluxe)"),
        ("Somethin'ing", "Somethinging"),
    ],
)
def test_directory_name_key_keeps_other_words_and_editions_distinct(
    first: str,
    second: str,
) -> None:
    assert files.directory_name_key(first) != files.directory_name_key(second)
