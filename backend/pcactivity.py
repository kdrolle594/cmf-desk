"""Records when the PC was last used each night (for the "late PC use vs deep sleep" insight).

Only the time of the latest keyboard/mouse input is kept, never what was done.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import time
from datetime import datetime, timedelta, tzinfo

log = logging.getLogger("pcactivity")
EVENING_H, MORNING_H = 18, 4   # window 18:00 -> 04:00 local


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def last_input_ts() -> float:
    """Unix time of the last keyboard/mouse input in this Windows session."""
    info = _LastInputInfo(ctypes.sizeof(_LastInputInfo), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise OSError("GetLastInputInfo failed")
    kernel32 = ctypes.windll.kernel32
    kernel32.GetTickCount64.restype = ctypes.c_ulonglong
    now = kernel32.GetTickCount64()
    idle_ms = ((now & 0xFFFFFFFF) - info.dwTime) & 0xFFFFFFFF   # dwTime is a 32-bit tick count
    return time.time() - idle_ms / 1000


def night_for(ts: float, tz: tzinfo | None = None) -> str | None:
    """The night (its morning date) an input time belongs to, or None outside 18:00-04:00."""
    t = datetime.fromtimestamp(ts, tz)
    if t.hour >= EVENING_H:
        return (t.date() + timedelta(days=1)).isoformat()
    if t.hour < MORNING_H:
        return t.date().isoformat()
    return None


def record(db, ts: float, tz: tzinfo | None = None) -> None:
    night = night_for(ts, tz)
    if night is None:
        return
    if ts > db.pc_activity().get(night, 0):
        db.set_pc_activity(night, int(ts))


async def run(db, every: float = 300) -> None:
    while True:
        try:
            record(db, last_input_ts(), db.tz)
        except Exception as e:
            log.debug("pc activity poll failed: %s", e)
        await asyncio.sleep(every)
