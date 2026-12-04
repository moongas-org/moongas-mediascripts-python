import sys
import warnings
from pathlib import Path
from typing import cast

import pytest
from ruamel.yaml.error import ReusedAnchorWarning

from mediascripts.track.track_yaml import (
    track_yaml_copy_musicbrains_recordings_from_mediafile_data_to_track_id_data as copy,
)
from mediascripts.track.track_yaml.track_yaml_common import track_yaml

TRACK = """\
# Keep this comment
trackData:
  title: "Song"
trackIdData:
  streamingData: [{service: existing}]
  musicBrainzData:
    recordings:
      - id: existing
        title: Original
mediaFileData:
  - acoustidData:
      results:
        - recordings:
            - id: EXISTING
              title: Different
            - id: new
              title: New
              isrcs: [ABC]
        - recordings:
            - id: new
              title: Duplicate
  - acoustidData:
      results:
        - recordings:
            - id: another
"""


def test_copy_preserves_existing_and_deduplicates(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(TRACK, encoding="utf-8")
    assert copy.copy_recordings(path)
    result = path.read_text(encoding="utf-8")
    document = cast(dict[str, object], track_yaml(typ="safe").load(result))
    track = cast(dict[str, object], document["trackIdData"])
    music = cast(dict[str, object], track["musicBrainzData"])
    assert music["recordings"] == [
        {"id": "existing", "title": "Original"},
        {"id": "new", "title": "New", "isrcs": ["ABC"]},
        {"id": "another"},
    ]
    assert track["streamingData"] == [{"service": "existing"}]
    assert "# Keep this comment" in result and '"Song"' in result
    assert path.with_name("song.yml.bak").read_text(encoding="utf-8") == TRACK
    assert not copy.copy_recordings(path)
    assert path.read_text(encoding="utf-8") == result


def test_copied_recordings_do_not_reuse_anchor_names(tmp_path: Path) -> None:
    path = tmp_path / "song.yml"
    path.write_text(
        "trackData: {}\nmediaFileData:\n  - acoustidData:\n      results:\n"
        "        - recordings:\n            - id: one\n"
        "              isrcs: &codes [ABC]\n              extra: *codes\n",
        encoding="utf-8",
    )
    assert copy.copy_recordings(path)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ReusedAnchorWarning)
        document = cast(
            dict[str, object],
            track_yaml(typ="safe").load(path.read_text(encoding="utf-8")),
        )
    track = cast(dict[str, object], document["trackIdData"])
    music = cast(dict[str, object], track["musicBrainzData"])
    assert music["recordings"] == [{"id": "one", "isrcs": ["ABC"], "extra": ["ABC"]}]


def test_dry_run_and_missing_destination(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "song.yml"
    original = "trackData: {}\nmediaFileData: [{acoustidData: {results: [{recordings: [{id: one}]}]}}]\n"
    path.write_text(original, encoding="utf-8")
    assert copy.copy_recordings(path, dry_run=True)
    assert "musicBrainzData" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == original
    assert not path.with_name("song.yml.bak").exists()
    assert copy.copy_recordings(path)
    document = cast(
        dict[str, object], track_yaml(typ="safe").load(path.read_text(encoding="utf-8"))
    )
    assert document["trackIdData"] == {
        "musicBrainzData": {"recordings": [{"id": "one"}]}
    }


def test_cli_directory_count_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = tmp_path / "a.yml"
    second = tmp_path / "b.yml"
    first.write_text(TRACK, encoding="utf-8")
    second.write_text(TRACK, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["copy", "--dir", str(tmp_path), "--count", "1"])
    assert copy.main() == 0
    assert first.with_name("a.yml.bak").exists()
    assert not second.with_name("b.yml.bak").exists()
    second.write_text("trackData: {}\nmediaFileData: wrong\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["copy", "--file", str(second)])
    assert copy.main() == 1
    assert not second.with_name("b.yml.bak").exists()


def test_default_collection_scans_all_directories_and_skips_other_yaml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "data" / "unusual-directory"
    directory.mkdir(parents=True)
    path = directory / "song.yaml"
    path.write_text(TRACK, encoding="utf-8")
    (directory / "other.yml").write_text("other: value\n", encoding="utf-8")
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["copy"])
    assert copy.main() == 0
    assert path.with_name("song.yaml.bak").exists()


def test_snake_case_and_invalid_recording_are_handled_without_data_loss(
    tmp_path: Path,
) -> None:
    path = tmp_path / "song.yml"
    original = (
        "track_data: {}\ntrack_id_data:\n  musicbrainz_data:\n    recordings: [{id: first}]\n"
        "media_file_data:\n  - acoustid_data:\n      results:\n"
        "        - recordings: [{id: first}, {id: second}]\n"
    )
    path.write_text(original, encoding="utf-8")
    assert copy.copy_recordings(path)
    document = cast(
        dict[str, object], track_yaml(typ="safe").load(path.read_text(encoding="utf-8"))
    )
    assert document["track_id_data"] == {
        "musicbrainz_data": {"recordings": [{"id": "first"}, {"id": "second"}]}
    }
    invalid = original.replace("{id: second}", "{title: missing}")
    path.write_text(invalid, encoding="utf-8")
    with pytest.raises(ValueError, match="recording id"):
        copy.copy_recordings(path)
    assert path.read_text(encoding="utf-8") == invalid
    assert path.with_name("song.yml.bak").read_text(encoding="utf-8") == original
