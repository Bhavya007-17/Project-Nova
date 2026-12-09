"""His settings live in config/settings.local.yaml (git-ignored), seeded once from the shipped copy (fix F1b)."""

import re
from pathlib import Path

from nova import config, paths
from nova.config import DEFAULT_YAML, ConfigStore, Settings

ROOT = Path(__file__).resolve().parents[1]


def test_first_load_copies_the_shipped_file(tmp_path):
    shipped = tmp_path / "settings.yaml"
    shipped.write_bytes(b"# his old edits\r\nwake_name: Nora\r\n")
    local = tmp_path / "settings.local.yaml"
    store = ConfigStore(local, seed=shipped)
    assert store.load().wake_name == "Nora"
    assert local.read_bytes() == shipped.read_bytes()  # byte for byte: his comments and line ends carry over
    assert shipped.read_bytes() == b"# his old edits\r\nwake_name: Nora\r\n"  # the shipped copy is left as it was


def test_first_load_without_a_shipped_file_writes_the_defaults(tmp_path):
    local = tmp_path / "config" / "settings.local.yaml"
    store = ConfigStore(local, seed=tmp_path / "config" / "settings.yaml")
    assert store.load() == Settings()
    assert local.read_text(encoding="utf-8") == DEFAULT_YAML


def test_an_existing_local_file_is_left_alone(tmp_path):
    shipped = tmp_path / "settings.yaml"
    shipped.write_text("wake_name: Nora\n", encoding="utf-8")
    local = tmp_path / "settings.local.yaml"
    local.write_text("wake_name: Vera\n", encoding="utf-8")
    store = ConfigStore(local, seed=shipped)
    assert store.load().wake_name == "Vera"
    assert local.read_text(encoding="utf-8") == "wake_name: Vera\n"


def test_an_unreadable_shipped_file_falls_back_to_the_defaults(tmp_path):
    shipped = tmp_path / "settings.yaml"
    shipped.mkdir()  # not a file: reading it fails
    local = tmp_path / "settings.local.yaml"
    assert ConfigStore(local, seed=shipped).load() == Settings()
    assert local.read_text(encoding="utf-8") == DEFAULT_YAML


def test_nova_reads_the_local_file_seeded_from_the_shipped_one():
    assert paths.SETTINGS == paths.CONFIG / "settings.local.yaml"
    assert paths.SHIPPED_SETTINGS == paths.CONFIG / "settings.yaml"
    store = config.settings_store()
    assert store.path == paths.SETTINGS
    assert store.seed == paths.SHIPPED_SETTINGS


def test_the_local_file_is_git_ignored():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "config/settings.local.yaml" in lines
    assert "config/settings.local.yaml.saving" in lines  # save_value's temp file


def test_every_command_opens_the_local_store():
    """No command builds its own ConfigStore on a settings path: they all go through settings_store()."""
    offenders = [file.relative_to(ROOT).as_posix() for file in (ROOT / "nova").rglob("*.py")
                 if re.search(r"ConfigStore\(\s*paths\.", file.read_text(encoding="utf-8"))]
    offenders.remove("nova/config.py")  # settings_store() itself

    assert offenders == []
