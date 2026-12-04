import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from mediascripts.convert import convert_covers


def test_failed_conversion_keeps_source_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    invalid_dir = tmp_path / "invalid"
    valid_dir = tmp_path / "valid"
    invalid_dir.mkdir()
    valid_dir.mkdir()
    invalid_source = invalid_dir / "cover.jpg"
    valid_source = valid_dir / "cover.jpg"
    invalid_source.write_bytes(b"invalid jpeg")
    valid_source.write_bytes(b"valid jpeg")
    def walk(*_args: object, **_kwargs: object) -> Iterator[tuple[str, list[str], list[str]]]:
        yield str(invalid_dir), [], ["cover.jpg"]
        yield str(valid_dir), [], ["cover.jpg"]

    monkeypatch.setattr(convert_covers.os, "walk", walk)
    converted: list[Path] = []

    def run(cmd: list[str], *, cwd: str, check: bool) -> None:
        assert check
        converted.append(Path(cwd))
        if Path(cwd) == invalid_dir:
            raise subprocess.CalledProcessError(1, cmd)
        (Path(cwd) / "cover.webp").write_bytes(b"converted")

    monkeypatch.setattr(convert_covers.subprocess, "run", run)
    with caplog.at_level(logging.ERROR):
        count = convert_covers.convert_medialib_cover_images_inplace(tmp_path)

    assert converted == [invalid_dir, valid_dir]
    assert count == 1
    assert invalid_source.read_bytes() == b"invalid jpeg"
    assert not valid_source.exists()
    assert (valid_dir / "cover.webp").read_bytes() == b"converted"
    assert str(invalid_source) in caplog.text
    assert "1" in caplog.text
    assert any(record.levelno == logging.ERROR and str(invalid_source) in record.message for record in caplog.records)


def test_missing_converter_is_not_silently_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "cover.jpg"
    source.write_bytes(b"image")

    def run(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("convert")

    monkeypatch.setattr(convert_covers.subprocess, "run", run)
    with pytest.raises(FileNotFoundError, match="convert"):
        convert_covers.convert_medialib_cover_images_inplace(tmp_path)
    assert source.exists()


def test_dry_run_counts_without_converting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "cover.jpg"
    source.write_bytes(b"image")

    def run(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Dry run must not invoke the converter")

    monkeypatch.setattr(convert_covers.subprocess, "run", run)
    assert convert_covers.convert_medialib_cover_images_inplace(tmp_path, dry_run=True) == 1
    assert source.exists()


@pytest.mark.parametrize(
    ("logging_setup", "expected_prefix"),
    [
        ("", "ERROR: "),
        ("import logging; logging.basicConfig(format='CUSTOM %(levelname)s: %(message)s');", "CUSTOM ERROR: "),
    ],
)
def test_cli_displays_error_level_and_respects_existing_logging(
    tmp_path: Path, logging_setup: str, expected_prefix: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    converter = bin_dir / "convert"
    converter.write_text("#!/bin/sh\nprintf 'invalid image\\n' >&2\nexit 1\n")
    converter.chmod(0o755)
    source = tmp_path / "cover.jpg"
    source.write_bytes(b"invalid jpeg")
    env = os.environ.copy()
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")

    result = subprocess.run(
        [
            sys.executable, "-c",
            f"{logging_setup} from mediascripts.console import convert_covers; convert_covers()",
            "--src-paths", str(tmp_path), "--skip-archive",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stderr.count(f"{expected_prefix}Failed to convert '{source}' (exit status 1)") == 1
    assert "invalid image" in result.stderr
    assert "Traceback" not in result.stderr
    assert source.exists()


@pytest.mark.parametrize("quiet_flag", ["-q", "--quiet"])
def test_cli_quiet_suppresses_routine_output_but_keeps_totals_and_errors(
    tmp_path: Path, quiet_flag: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    converter = bin_dir / "convert"
    converter.write_text(
        "#!/bin/sh\n"
        "printf 'WARNING: converter warning\\n' >&2\n"
        "case \"$PWD\" in */bad) exit 1 ;; esac\n"
        "printf converted > cover.webp\n"
    )
    converter.chmod(0o755)
    for name in ("bad", "good", "excluded", "existing"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "cover.jpg").write_bytes(b"image")
    (tmp_path / "existing" / "cover.webp").write_bytes(b"existing")
    env = os.environ.copy()
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")

    result = subprocess.run(
        [
            sys.executable, "-c",
            "import logging; logging.basicConfig(level=logging.DEBUG, format='%(levelname)s: %(message)s'); "
            "from mediascripts.console import convert_covers; convert_covers()",
            "--src-paths", str(tmp_path), "--exclude-keywords", "excluded",
            "--archive-src", str(tmp_path), "--archive-dst", str(tmp_path.parent / f"{tmp_path.name}.tar.gz"),
            quiet_flag,
        ],
        env=env, capture_output=True, text=True, check=True,
    )

    assert "Skipping file" not in result.stdout
    assert "Convert cmd=" not in result.stdout
    assert "Removed source file" not in result.stdout
    assert "Converting cover images" not in result.stdout
    assert "Creating archive" not in result.stdout
    assert "Created archive" not in result.stdout
    assert "Grand total converted for all medialib dirs: 1" in result.stdout
    assert "Total converted for medialib dir" in result.stdout
    assert f"Total failed to convert for medialib dir {tmp_path}: 1" in result.stdout
    assert "Grand total failed to convert for all medialib dirs: 1" in result.stdout
    assert "WARNING: converter warning" in result.stderr
    assert f"ERROR: Failed to convert '{tmp_path / 'bad' / 'cover.jpg'}'" in result.stderr
    assert "DEBUG:" not in result.stderr
    assert (tmp_path / "bad" / "cover.jpg").exists()
    assert not (tmp_path / "good" / "cover.jpg").exists()
    assert (tmp_path / "good" / "cover.webp").exists()
    assert (tmp_path / "excluded" / "cover.jpg").exists()
    assert (tmp_path / "existing" / "cover.jpg").exists()
    assert (tmp_path.parent / f"{tmp_path.name}.tar.gz").exists()


def test_normal_mode_keeps_per_file_messages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "cover.jpg").touch()
    (tmp_path / "cover.webp").touch()
    assert convert_covers.convert_medialib_cover_images_inplace(tmp_path) == 0
    assert "Skipping file" in capsys.readouterr().out


def test_quiet_archive_still_created(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "covers"
    source.mkdir()
    (source / "cover.jpg").write_bytes(b"image")
    archive = tmp_path / "covers.tar.gz"
    archive.write_bytes(b"old archive")
    convert_covers.make_archive(source, archive, quiet=True)
    assert archive.read_bytes().startswith(b"\x1f\x8b")
    assert capsys.readouterr().out == ""


def test_quiet_restores_logger_level_after_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "cover.jpg").touch()
    monkeypatch.setattr(sys, "argv", ["convert-covers", "-q", "--src-paths", str(tmp_path)])

    def run(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("convert")

    monkeypatch.setattr(convert_covers.subprocess, "run", run)
    original_level = convert_covers.logger.level
    convert_covers.logger.setLevel(logging.DEBUG)
    try:
        with pytest.raises(FileNotFoundError):
            convert_covers.main()
        assert convert_covers.logger.level == logging.DEBUG
    finally:
        convert_covers.logger.setLevel(original_level)


@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("dry_run", [False, True])
def test_failure_totals_per_directory_and_grand_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    quiet: bool, dry_run: bool,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    for lib, names in ((first, ("bad1", "bad2", "good", "skipped")), (second, ("bad3", "good"))):
        for name in names:
            album = lib / name
            album.mkdir(parents=True)
            (album / "cover.jpg").write_bytes(b"image")
    (first / "skipped" / "cover.webp").write_bytes(b"existing")

    def run(cmd: list[str], *, cwd: str, check: bool) -> None:
        assert check
        if Path(cwd).name.startswith("bad"):
            raise subprocess.CalledProcessError(1, cmd)
        (Path(cwd) / "cover.webp").write_bytes(b"converted")

    monkeypatch.setattr(convert_covers.subprocess, "run", run)
    count = convert_covers.convert_medialibs_cover_images_inplace([first, second], quiet=quiet, dry_run=dry_run)
    output = capsys.readouterr().out
    expected_failures = (0, 0) if dry_run else (2, 1)
    expected_converted = (3, 2) if dry_run else (1, 1)
    for path, converted, failures in zip((first, second), expected_converted, expected_failures):
        assert f"Total converted for medialib dir {path}: {converted}" in output
        assert f"Total failed to convert for medialib dir {path}: {failures}" in output
    assert f"Grand total converted for all medialib dirs: {sum(expected_converted)}" in output
    assert f"Grand total failed to convert for all medialib dirs: {sum(expected_failures)}" in output
    assert count == sum(expected_converted)
    assert (first / "bad1" / "cover.jpg").exists()


def test_no_directories_reports_zero_failure_total(capsys: pytest.CaptureFixture[str]) -> None:
    assert convert_covers.convert_medialibs_cover_images_inplace([]) == 0
    assert "Grand total failed to convert for all medialib dirs: 0" in capsys.readouterr().out
