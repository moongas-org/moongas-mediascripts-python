import importlib
from pathlib import Path

import pytest

populate = importlib.import_module("mediascripts.import_media.import_media")


def test_strip_track_number_and_filename_title() -> None:
    assert populate.strip_track_number("08 - Papa Props") == (8, "Papa Props")
    assert populate.split_filename_title(Path("08 - Papa Props.mp3")) == (
        None,
        None,
        "Papa Props",
    )
    assert populate.split_filename_title(Path("Artist - Album - Track.mp3")) == (
        "Artist",
        "Album",
        "Track",
    )


def test_infer_proposal_prefers_tags_and_existing_artist_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "External/Album/08 - Wrong.mp3"
    source.parent.mkdir(parents=True)
    source.touch()
    destination = tmp_path / "Music"
    (destination / "Kool DJ Red Alert").mkdir(parents=True)

    def tagged_values(_path: Path) -> dict[str, str]:
        return {
            "albumartist": "Kool DJ Red Alert",
            "artist": "Red Alert",
            "album": "Dj Red Alert's Propmaster Dancehall Show",
            "title": "Papa Props",
            "year": "1994",
            "tracknumber": "8/12",
        }

    monkeypatch.setattr(populate, "tag_values", tagged_values)

    proposal = populate.infer_proposal(source, destination)

    assert proposal.artist == "Kool DJ Red Alert"
    assert proposal.albumartist == "Kool DJ Red Alert"
    assert proposal.album == "Dj Red Alert's Propmaster Dancehall Show"
    assert proposal.title == "Papa Props"
    assert proposal.year == 1994
    assert proposal.tracknumber == 8
    assert proposal.destination.parent.parent == destination / "Kool DJ Red Alert"


def test_infer_proposal_fails_without_artist_or_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "Unknown/Unknown [2024]/track.mp3"
    source.parent.mkdir(parents=True)
    source.touch()

    def empty_tags(_path: Path) -> dict[str, str]:
        return {}

    monkeypatch.setattr(populate, "tag_values", empty_tags)

    with pytest.raises(ValueError, match="Artist/albumartist or album"):
        populate.infer_proposal(source, tmp_path / "Music")


def test_year_candidates_reads_year_from_filename() -> None:
    assert populate.year_candidates(
        Path("/External/1994/Album/officer_1994.webm"), {}
    ) == [1994]


def test_webm_without_tags_uses_directory_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "External/Artist/Album [1994]/officer_stops_him_for_DUI.webm"
    source.parent.mkdir(parents=True)
    source.touch()

    def empty_tags(_path: Path) -> dict[str, str]:
        return {}

    monkeypatch.setattr(populate, "tag_values", empty_tags)

    proposal = populate.infer_proposal(source, tmp_path / "Music")

    assert proposal.artist == "Artist"
    assert proposal.album == "Album"
    assert proposal.year == 1994


def test_existing_track_yaml_metadata_resolves_escaped_artist_directory(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "Music"
    album_dir = destination / "Grupo Kual_" / "Musika de Barrios [2018]"
    album_dir.mkdir(parents=True)
    (album_dir / "05 - Venga Ese Sabor.yml").write_text(
        "trackData:\n"
        '  title: "Venga Ese Sabor"\n'
        '  artist: "Grupo Kual? ft. some guey"\n'
        '  albumartist: "Grupo Kual?"\n'
        '  album: "Musika de Barrios"\n'
        '  genre: "Hip-Hop"\n'
        "  year: 2018\n",
        encoding="utf-8",
    )

    metadata = populate.existing_track_yaml_metadata(
        [destination],
        "Grupo Kual?",
        "Musika de Barrios",
        2018,
        "Venga Ese Sabor",
        5,
    )

    assert metadata == ("Grupo Kual?", "Grupo Kual? ft. some guey")


def test_mismatched_source_artist_uses_exact_track_yaml_artist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "Music"
    album_dir = destination / "Grupo Kual_" / "Musika de Barrios [2018]"
    album_dir.mkdir(parents=True)
    (album_dir / "05 - Venga Ese Sabor.yml").write_text(
        "trackData:\n"
        '  title: "Venga Ese Sabor"\n'
        '  artist: "Grupo Kual?"\n'
        '  albumartist: "Grupo Kual?"\n'
        '  album: "Musika de Barrios"\n'
        '  genre: "Hip-Hop"\n'
        "  year: 2018\n",
        encoding="utf-8",
    )

    source = tmp_path / "moongas-mediadl.mp3"
    source.touch()
    monkeypatch_tags = {
        "artist": "Grupo Kual",
        "album": "Musika de Barrios",
        "title": "Venga Ese Sabor",
        "year": "2018",
        "tracknumber": "5",
    }

    def tagged_values(_path: Path) -> dict[str, str]:
        return monkeypatch_tags

    monkeypatch.setattr(populate, "tag_values", tagged_values)
    proposal = populate.infer_proposal(source, destination)

    assert proposal.artist == "Grupo Kual?"
    assert proposal.albumartist == "Grupo Kual?"


def test_artist_directory_albumartist_uses_most_common_track_yaml(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "Music"
    sibling_album = (
        destination / "Grupo Kual_" / "Los Reyes de la Cumbia (En México) [2004]"
    )
    sibling_album.mkdir(parents=True)
    (sibling_album / "05 - Rumba Cha Cha.yml").write_text(
        "trackData:\n"
        '  title: "Rumba Cha Cha"\n'
        '  artist: "Grupo Kual?"\n'
        '  albumartist: "Grupo Kual?"\n'
        '  album: "Los Reyes de la Cumbia (En México)"\n'
        '  genre: "Cumbia"\n'
        "  year: 2004\n",
        encoding="utf-8",
    )

    metadata = populate.artist_directory_albumartist([destination], "Grupo Kual?")

    assert metadata == ("Grupo Kual?", "")


def test_artist_yaml_primary_name_overrides_mismatched_source_artist(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "Music"
    artist_dir = destination / "Grupo Kual_"
    artist_dir.mkdir(parents=True)
    (artist_dir / "artist.yml").write_text(
        "artistData:\n"
        '  artistNames: ["Grupo Kual?"]\n'
        '  countryCode: "MX"\n'
        '  city: ""\n'
        '  regionCode: "MX-CMX"\n'
        "  languageCodes: []\n",
        encoding="utf-8",
    )

    metadata = populate.artist_directory_albumartist([destination], "Grupo Kual")

    assert metadata == ("Grupo Kual?", "")


def test_artist_directory_albumartist_skips_album_yaml(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "Music"
    album_dir = (
        destination / "Grupo Kual_" / "Los Reyes de la Cumbia (En México) [2004]"
    )
    album_dir.mkdir(parents=True)
    (album_dir / "album.yml").write_text(
        "albumData:\n"
        '  name: "Los Reyes de la Cumbia (En México)"\n'
        '  artist: "Grupo Kual?"\n'
        "  dateReleased:\n"
        "    y: 2004\n",
        encoding="utf-8",
    )
    (destination / "Grupo Kual_" / "artist.yml").write_text(
        "artistData:\n" '  artistNames: ["Wrong Artist"]\n',
        encoding="utf-8",
    )
    (album_dir / "05 - Rumba Cha Cha.yml").write_text(
        "trackData:\n"
        '  title: "Rumba Cha Cha"\n'
        '  artist: "Grupo Kual?"\n'
        '  albumartist: "Grupo Kual?"\n'
        '  album: "Los Reyes de la Cumbia (En México)"\n'
        '  genre: "Cumbia"\n'
        "  year: 2004\n",
        encoding="utf-8",
    )

    metadata = populate.artist_directory_albumartist([destination], "Grupo Kual?")

    assert metadata == ("Grupo Kual?", "")


def test_track_yaml_metadata_sets_albumartist_and_preserves_track_artist(
    tmp_path: Path,
) -> None:
    album_dir = tmp_path / "Grupo Kual_" / "Musika de Barrios [2018]"
    album_dir.mkdir(parents=True)
    (album_dir / "05 - Venga Ese Sabor.yml").write_text(
        "trackData:\n"
        '  title: "Venga Ese Sabor"\n'
        '  artist: "Grupo Kual? ft. some guey"\n'
        '  albumartist: "Grupo Kual?"\n'
        '  album: "Musika de Barrios"\n'
        '  genre: "Hip-Hop"\n'
        "  year: 2018\n",
        encoding="utf-8",
    )

    metadata = populate.track_yaml_metadata(album_dir, "Venga Ese Sabor", 5)

    assert metadata == ("Grupo Kual?", "Grupo Kual? ft. some guey")


def test_configured_media_extensions_reads_active_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music]\nmediaExts:\n  - .MP3\n  - .m4a\n"
    )

    assert populate.configured_media_extensions() == {".mp3", ".m4a"}


def test_media_discovery_uses_config_extensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music]\nmediaExts:\n  - .mp3\n  - .m4a\n"
    )
    source = tmp_path / "source"
    source.mkdir()
    mp3 = source / "track.mp3"
    webm = source / "video.webm"
    mp3.touch()
    webm.touch()

    assert populate.find_media_files([source]) == [mp3]


def test_find_media_files_recurses_and_excludes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "source"
    (music / "Album").mkdir(parents=True)
    (music / "Skip").mkdir()
    kept = music / "Album" / "track.flac"
    skipped = music / "Skip" / "track.mp3"
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music]\nmediaExts:\n  - .mp3\n  - .flac\n"
    )
    kept.touch()
    skipped.touch()

    assert populate.find_media_files([music], ["Skip"]) == [kept]


def test_copy_file_overwrite_modes(tmp_path: Path) -> None:
    source = tmp_path / "source.mp3"
    destination = tmp_path / "destination.mp3"
    source.write_bytes(b"new")

    import os

    os.utime(source, (100, 100))
    destination.write_bytes(b"old")
    os.utime(destination, (200, 200))

    assert (
        populate.copy_file(
            source,
            destination,
            overwrite_existing=True,
            overwrite_newer=False,
            dry_run=False,
        )
        == "skipped"
    )
    assert (
        populate.copy_file(
            source,
            destination,
            overwrite_existing=False,
            overwrite_newer=True,
            dry_run=False,
        )
        == "imported"
    )


def test_interactive_skip_is_not_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.mp3"
    source.touch()
    destination = tmp_path / "Music"
    proposal = populate.ImportProposal(
        source=source,
        destination=destination / "Artist/Album [2024]/01 - Track.mp3",
        artist="Artist",
        albumartist="Artist",
        album="Album",
        title="Track",
        year=2024,
        tracknumber=1,
        tags={"title": "Track"},
    )

    def found_media_files(_paths: list[Path], _exclude: list[str] | None) -> list[Path]:
        return [source]

    def inferred_proposal(_source: Path, _destination: Path) -> object:
        return proposal

    def skip_confirmation(_prompt: str) -> bool:
        return False

    monkeypatch.setattr(populate, "find_media_files", found_media_files)
    monkeypatch.setattr(populate, "infer_proposal", inferred_proposal)
    monkeypatch.setattr(populate, "confirm", skip_confirmation)

    assert populate.import_media([tmp_path], destination, interactive=True)


def test_copy_associated_cover(tmp_path: Path) -> None:
    source_album = tmp_path / "External/Album"
    source_album.mkdir(parents=True)
    cover = source_album / "cover.jpg"
    cover.write_bytes(b"jpeg")
    destination_album = tmp_path / "Music/Artist/Album [2024]"

    copied = populate.copy_associated_covers(
        {destination_album}, [tmp_path / "External"]
    )

    assert copied == 1
    assert (destination_album / "cover.jpg").read_bytes() == b"jpeg"


def test_import_cli_defaults_to_active_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("MOONGAS_COLLECTION_ROOTDIR", str(tmp_path))
    (tmp_path / "mediascan-config.yml").write_text(
        "mediaDirs: [/data/Music]\nmediaExts: [.mp3, .m4a]\n"
    )

    assert populate.default_destination() == tmp_path / "data/Music"
