"""Stores paired watch keys in %APPDATA%/CMFDesk/config.json."""
import json
import os
from pathlib import Path

DIR = Path(os.getenv("APPDATA", Path.home())) / "CMFDesk"
FILE = DIR / "config.json"

DEFAULTS = {"devices": {}, "last_address": None, "forward_notifications": True,
            "media_control": True, "blocked_apps": [], "weather_city": None,
            "watch_approvals": True}


def load() -> dict:
    try:
        return {**DEFAULTS, **json.loads(FILE.read_text())}
    except (FileNotFoundError, json.JSONDecodeError):
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(cfg, indent=2))
