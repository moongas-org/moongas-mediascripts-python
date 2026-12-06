from collections.abc import Mapping, Sequence
from io import StringIO
from pathlib import Path
from typing import Protocol, TextIO, cast

import pytest

from mediascripts.common.yaml import create_yaml
from mediascripts.acoustid.recording_yaml import load_track, normalize_isrcs


class YamlHandler(Protocol):
    def dump(self, data: object, stream: TextIO) -> None: ...
    def load(self, stream: str | TextIO) -> object: ...


def yaml_handler() -> YamlHandler:
    return cast(YamlHandler, create_yaml())


def as_mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise AssertionError(f"Expected a string-keyed YAML mapping, got {value!r}")
    mapping = cast(Mapping[object, object], value)
    if not all(isinstance(key, str) for key in mapping):
        raise AssertionError(f"Expected a string-keyed YAML mapping, got {value!r}")
    return cast(Mapping[str, object], mapping)


def as_sequence(value: object) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise AssertionError(f"Expected a YAML sequence, got {value!r}")
    return cast(Sequence[object], value)


def first_recording_isrcs(data: object, collection_key: str) -> object:
    collection = as_mapping(data)[collection_key]
    entry: object = (
        cast(Mapping[str, object], collection)
        if isinstance(collection, Mapping)
        else as_sequence(collection)[0]
    )
    acoustid = as_mapping(entry)["acoustidData"]
    results = as_sequence(as_mapping(acoustid)["results"])
    recordings = as_sequence(as_mapping(results[0])["recordings"])
    return as_mapping(recordings[0])["isrcs"]


def document(value: object) -> dict[str, object]:
    return {
        "trackData": {},
        "trackIdData": [
            {
                "acoustidData": {
                    "results": [
                        {
                            "recordings": [
                                {"id": "one", "isrcs": value},
                                {"id": "two", "isrcs": value},
                            ]
                        }
                    ]
                }
            }
        ],
    }


def test_shared_list_serializes_without_aliases_or_forced_quotes() -> None:
    data = document(["GBAAA0500078"])
    assert normalize_isrcs(data)
    stream = StringIO()
    yaml_handler().dump(data, stream)
    text = stream.getvalue()
    assert text.count("- GBAAA0500078") == 2
    assert '"GBAAA0500078"' not in text
    assert "&id" not in text and "*id" not in text
    assert not normalize_isrcs(yaml_handler().load(text))


@pytest.mark.parametrize("value", ["*id001", "&id001", None, 123, {"bad": "value"}, [12]])
def test_invalid_values_are_reset(value: object) -> None:
    data = document(value)
    normalize_isrcs(data)
    assert first_recording_isrcs(data, "trackIdData") == []


def test_existing_aliases_are_expanded() -> None:
    stream = StringIO()
    yaml_handler().dump(document(["GBAAA0500078"]), stream)
    assert "&id" in stream.getvalue()
    data = yaml_handler().load(stream.getvalue())
    assert normalize_isrcs(data)
    output = StringIO()
    yaml_handler().dump(data, output)
    assert "&id" not in output.getvalue()
    assert "*id" not in output.getvalue()


def test_block_sequence_comments_are_preserved() -> None:
    text = (
        "trackData: {}\ntrackIdData:\n- acoustidData:\n    results:\n    - recordings:\n"
        "      - id: x\n        isrcs: # collection note\n        - GBAAA0500078 # recording note\n"
    )
    data = yaml_handler().load(text)
    assert not normalize_isrcs(data)
    output = StringIO()
    yaml_handler().dump(data, output)
    assert "# collection note" in output.getvalue()
    assert "# recording note" in output.getvalue()
    assert "- GBAAA0500078" in output.getvalue()


def test_unquoted_string_lists_are_not_flagged_for_repair() -> None:
    data = yaml_handler().load(
        "trackIdData: [{acoustidData: {results: [{recordings: [{id: one, isrcs: [GBAAA0500078]}]}]}}]"
    )
    assert not normalize_isrcs(data)


def test_scalar_track_id_data_is_normalized() -> None:
    data = yaml_handler().load(
        "trackIdData: {acoustidData: {results: [{recordings: [{id: one, isrcs: invalid}]}]}}"
    )
    assert normalize_isrcs(data)
    assert first_recording_isrcs(data, "trackIdData") == []


def test_invalid_media_file_acoustid_isrc_lists_are_reset() -> None:
    data = yaml_handler().load(
        "mediaFileData: [{acoustidData: {results: [{recordings: "
        "[{id: one, isrcs: invalid}]}]}}]"
    )
    assert normalize_isrcs(data)
    assert first_recording_isrcs(data, "mediaFileData") == []


def test_yaml_handles_strings_that_need_quoting() -> None:
    data = document(["123", "true"])
    normalize_isrcs(data)
    output = StringIO()
    yaml_handler().dump(data, output)
    assert cast(YamlHandler, create_yaml(typ="safe")).load(output.getvalue()) == data


@pytest.mark.parametrize("dry_run", [True, False])
def test_bad_yaml_restores_valid_backup(tmp_path: Path, dry_run: bool) -> None:
    path = tmp_path / "track.yml"
    bad = "trackData: {}\nisrcs: *undefined\n"
    good = "trackData: {}\ntrackIdData: {}\n"
    path.write_text(bad)
    backup = path.with_name(path.name + ".bak")
    backup.write_text(good)
    original, data, recovered = load_track(path, dry_run=dry_run)
    assert recovered and as_mapping(data)["trackData"] == {}
    assert path.read_text() == (bad if dry_run else good)
    assert original == path.read_text()
    assert backup.read_text() == good


def test_bad_backup_does_not_replace_source(tmp_path: Path) -> None:
    path = tmp_path / "track.yml"
    path.write_text("trackData: *missing\n")
    path.with_name(path.name + ".bak").write_text("[]")
    with pytest.raises(ValueError, match="Backup is not a track"):
        load_track(path, dry_run=False)
    assert path.read_text() == "trackData: *missing\n"
