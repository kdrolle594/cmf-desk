"""Stores paired watch keys in %APPDATA%/CMFDesk/config.json."""
import copy
import json
import os
import tempfile
from pathlib import Path

DIR = Path(os.getenv("APPDATA", Path.home())) / "CMFDesk"
FILE = DIR / "config.json"

# Essential News sources. Channel IDs were resolved from each channel page and checked
# against its feed title: @CNN, @PhilipDeFranco, @OurNewsBahamas ("OUR NEWS"),
# @znsdigital ("The ZNS Network").
NEWS_DEFAULTS = {
    "podcasts": [
        {"name": "NPR News Now", "url": "https://feeds.npr.org/500005/podcast.xml"},
        {"name": "BBC Global News Podcast", "url": "https://podcasts.files.bbci.co.uk/p02nq0gn.rss"},
    ],
    "youtube": [
        {"name": "CNN", "channel_id": "UCupvZG-5ko_eiXAupbDfxWw", "mode": "shorts"},
        {"name": "Philip DeFranco", "channel_id": "UClFSU9_bUb4Rc6OYfTt5SPw", "mode": "shorts"},
        {"name": "Our News Bahamas", "channel_id": "UCmKypNsPUqQ-3UWb1cyDs4Q", "mode": "shorts"},
        {"name": "ZNS Digital", "channel_id": "UCPCeBf3Uyx_uSaBZehylzPg", "mode": "shorts"},
    ],
    "max_age_hours": 24,
    "played": [],
}

DEFAULTS = {"devices": {}, "last_address": None, "forward_notifications": True,
            "media_control": True, "blocked_apps": [], "weather_city": None,
            "watch_approvals": True, "slide_keys": "page", "goal_steps": 5000, "goal_kcal": 400,
            "goal_exercise": 30, "goal_stand": 12, "health_cards": None,
            "units": "metric", "height_cm": None, "weight_kg": None, "age": None, "waist_cm": None,
            "news": NEWS_DEFAULTS}


def load() -> dict:
    defaults = copy.deepcopy(DEFAULTS)   # callers may mutate nested values
    try:
        return {**defaults, **json.loads(FILE.read_text())}
    except (FileNotFoundError, json.JSONDecodeError):
        return defaults


def save(cfg: dict) -> None:
    """Writes a temp file next to config.json and swaps it in, so a crash mid-write
    never leaves a half-written file (which load() would replace with defaults)."""
    DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=FILE.parent, prefix=FILE.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(json.dumps(cfg, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
