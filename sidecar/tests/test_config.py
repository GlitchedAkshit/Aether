import json
import shutil
import subprocess
from pathlib import Path

import pytest

from aether.config import ConfigStore

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "devices.example.json"


def store_with(tmp_path, body) -> ConfigStore:
    path = tmp_path / "devices.json"
    path.write_text(body if isinstance(body, str) else json.dumps(body), "utf-8")
    store = ConfigStore(path)
    store.refresh()
    return store


def test_first_run_copies_the_template_and_every_device_is_a_demo(tmp_path):
    store = ConfigStore(tmp_path / "devices.json", TEMPLATE)
    assert store.refresh() and store.error == ""
    assert (tmp_path / "devices.json").exists()
    assert len(store.current.devices) == 5
    assert not any(d.configured for d in store.current.devices.values())
    assert not store.refresh(), "an unchanged file is not reloaded"


def test_existing_settings_are_never_overwritten(tmp_path):
    store = store_with(tmp_path, {"devices": {}})
    store.template = TEMPLATE
    store.refresh()
    assert json.loads(store.path.read_text()) == {"devices": {}}


def test_a_broken_edit_keeps_the_last_good_settings(tmp_path):
    store = store_with(tmp_path, {"devices": {"pc": {}}} | {"devices": {"tower": {"name": "Tower", "type": "computer", "mac": "AA-BB-CC-DD-EE-FF"}}})
    assert store.current.devices["tower"].mac == "aa:bb:cc:dd:ee:ff"
    store.path.write_text('{"devices": \n oops}')
    assert store.refresh()
    assert "line 2" in store.error and "tower" in store.current.devices


@pytest.mark.parametrize(
    "devices, clue",
    [
        ({"tv": {"name": "TV", "type": "bravia", "hosst": "1.2.3.4"}}, "devices.tv.hosst"),
        ({"tv": {"name": "TV", "type": "bravia", "host": "http://1.2.3.4/x"}}, "just an IP address"),
        ({"pc": {"name": "PC", "type": "computer"}}, "reserved"),
        ({"x": {"name": "X", "type": "computer", "mac": "12:34"}}, "AA:BB"),
    ],
)
def test_mistakes_are_explained(tmp_path, devices, clue):
    assert clue in store_with(tmp_path, {"devices": devices}).error


def test_keys_never_show_up_in_errors_or_printouts(tmp_path):
    secret = "hunter2-secret"
    store = store_with(tmp_path, {"devices": {"tv": {"name": "TV", "type": "bravia", "host": "1.2.3.4", "psk": secret, "mac": secret}}})
    assert store.error and secret not in store.error
    good = store_with(tmp_path, {"devices": {"tv": {"name": "TV", "type": "bravia", "host": "1.2.3.4", "psk": secret}}})
    assert good.current.devices["tv"].configured
    assert secret not in repr(good.current) and secret not in good.current.model_dump_json()


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_git_ignores_real_settings_but_not_the_template(tmp_path):
    shutil.copy(ROOT / ".gitignore", tmp_path)
    for name in ("devices.json", "devices.backup.json", "devices.example.json"):
        shutil.copy(TEMPLATE, tmp_path / name)
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    git("init", "-q")
    git("add", "-A")
    assert git("ls-files").split() == [".gitignore", "devices.example.json"]
