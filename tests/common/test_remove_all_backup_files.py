import subprocess
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "src/mediascripts/shell/remove_all_backup_files.sh"
)


def test_removes_yaml_backups_through_directory_symlinks(tmp_path: Path) -> None:
    collection = tmp_path / "collection"
    collection.mkdir()
    album = tmp_path / "Various Artists" / "The Non-Stop Party Album [2000]"
    album.mkdir(parents=True)
    (collection / "Various Artists").symlink_to(album.parent, target_is_directory=True)
    backups = [
        album / "03 - Stars On 45, Vol_ 1_ The Beatles Medley_yml.bak",
        album / "01 Dedicated_yml_isrc-repair.bak",
        album / "track.yml.bak",
        collection / "local.yml.bak",
    ]
    for backup in backups:
        backup.touch()
    protected = [album / "track.yaml.bak", album / "track.yml", album / "other.bak"]
    for name in (".venv", ".venv.314"):
        directory = collection / name
        directory.mkdir()
        protected.append(directory / "track.yml.bak")
    for path in protected:
        path.touch()

    subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=collection,
        check=True,
        capture_output=True,
        text=True,
    )

    assert all(not backup.exists() for backup in backups)
    assert all(path.exists() for path in protected)
