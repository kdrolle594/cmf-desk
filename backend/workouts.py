"""Curl sets: the live set (count, target, manual fixes) and the saved history.

Sets live in their own small SQLite file next to health.db, so this feature never touches the
health schema. Stdlib only.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import date as Date, datetime, time as Time, timedelta, tzinfo
from pathlib import Path

from .reps import CurlCounter

EXERCISES = {"curl": "curls"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS rep_set(id INTEGER PRIMARY KEY AUTOINCREMENT, exercise TEXT,
  source TEXT, reps INTEGER, started_ts REAL, duration_s REAL, target INTEGER);
"""


class SetStore:
    def __init__(self, path: Path, tz: tzinfo | None = None):
        self.tz = tz
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def add(self, exercise: str, source: str, reps: int, started_ts: float, duration_s: float,
            target: int | None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO rep_set(exercise, source, reps, started_ts, duration_s, target)"
                " VALUES(?,?,?,?,?,?)", (exercise, source, reps, started_ts, duration_s, target))
            self._conn.commit()
            return cur.lastrowid

    def day(self, d: Date) -> list[dict]:
        start = datetime.combine(d, Time(0), tzinfo=self.tz).timestamp()
        end = datetime.combine(d + timedelta(days=1), Time(0), tzinfo=self.tz).timestamp()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, exercise, source, reps, started_ts, duration_s, target FROM rep_set"
                " WHERE started_ts >= ? AND started_ts < ? ORDER BY started_ts", (start, end)
            ).fetchall()
        keys = ("id", "exercise", "source", "reps", "started_ts", "duration_s", "target")
        return [dict(zip(keys, r)) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class Workout:
    """One set at a time. `feed` takes watch readings; `adjust` fixes a miscount by hand."""

    def __init__(self, store: SetStore, clock=time.time):
        self.store = store
        self._clock = clock
        self.active = False
        self.exercise = "curl"
        self.target: int | None = None
        self.started: float | None = None
        self.counter: CurlCounter | None = None
        self._adjust = 0
        self.target_hit = False
        self.last_angle: float | None = None

    @property
    def reps(self) -> int:
        return max(0, (self.counter.reps if self.counter else 0) + self._adjust)

    def start(self, target: int | None = None) -> None:
        self.active = True
        self.target = target if target and target > 0 else None
        self.started = self._clock()
        self.counter = CurlCounter()
        self._adjust = 0
        self.target_hit = False
        self.last_angle = None

    def feed(self, t: float, x: float, y: float, z: float) -> bool:
        """True when this reading completed a rep (only while a set is active)."""
        if not self.active or self.counter is None:
            return False
        ang, rep = self.counter.feed(t, x, y, z)
        self.last_angle = ang
        return rep

    def adjust(self, delta: int) -> None:
        if self.active:
            self._adjust = max(-(self.counter.reps if self.counter else 0), self._adjust + delta)

    def reached_target(self) -> bool:
        """True once, the first time the count reaches the target."""
        if self.active and self.target and not self.target_hit and self.reps >= self.target:
            self.target_hit = True
            return True
        return False

    def stop(self) -> dict | None:
        """Ends the set and saves it if it has any reps. Returns the saved row, or None."""
        if not self.active:
            return None
        self.active = False
        reps, started = self.reps, self.started or self._clock()
        duration = self._clock() - started
        if reps <= 0:
            return None
        sid = self.store.add(self.exercise, "watch", reps, started, duration, self.target)
        return {"id": sid, "exercise": self.exercise, "source": "watch", "reps": reps,
                "started_ts": started, "duration_s": duration, "target": self.target}

    def state(self) -> dict:
        return {"active": self.active, "exercise": self.exercise, "reps": self.reps,
                "target": self.target, "started": self.started,
                "angle": None if self.last_angle is None else round(self.last_angle, 1),
                "calibrating": self.active and self.counter is not None and self.counter.ref is None}
