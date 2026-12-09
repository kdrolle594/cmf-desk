import json

import pytest

from backend import config


@pytest.fixture
def cfg_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DIR", tmp_path)
    monkeypatch.setattr(config, "FILE", tmp_path / "config.json")
    return tmp_path


def test_save_then_load_round_trips(cfg_dir):
    cfg = config.load()
    cfg["devices"] = {"AA:BB": {"key": "00ff"}}
    config.save(cfg)
    assert json.loads((cfg_dir / "config.json").read_text()) == cfg
    assert config.load()["devices"] == {"AA:BB": {"key": "00ff"}}
    assert [p.name for p in cfg_dir.iterdir()] == ["config.json"]   # no temp file left


def test_failed_save_keeps_the_old_file(cfg_dir, monkeypatch):
    config.save({"devices": {"AA:BB": {"key": "00ff"}}})
    before = (cfg_dir / "config.json").read_text()

    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(config.os, "replace", boom)
    with pytest.raises(OSError):
        config.save({"devices": {}})
    assert (cfg_dir / "config.json").read_text() == before
    assert [p.name for p in cfg_dir.iterdir()] == ["config.json"]
