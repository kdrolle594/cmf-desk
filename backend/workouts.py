"""Curl workouts, both arms at once (the weight is per dumbbell): a plan of sets, the live set, rest between sets, and the saved history.

A workout is a plan (sets, target reps, dumbbell weight, rest time). Each set counts reps from
the watch; when it reaches its target (or you press Finish set) it is saved and the rest starts.
When the rest runs out the next set starts. The server drives the timers; this module only keeps
the state, so it can be tested with a fake clock.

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
UNITS = {"lb": "pounds", "kg": "kilos"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS rep_set(id INTEGER PRIMARY KEY AUTOINCREMENT, exercise TEXT,
  source TEXT, reps INTEGER, started_ts REAL, duration_s REAL, target INTEGER);
"""
# Columns added after the first version. Old workouts.db files get them on open.
_ADDED = {"weight": "REAL", "unit": "TEXT", "set_no": "INTEGER", "session": "REAL"}
_KEYS = ("id", "exercise", "source", "reps", "started_ts", "duration_s", "target",
         "weight", "unit", "set_no", "session")


class SetStore:
    def __init__(self, path: Path, tz: tzinfo | None = None):
        self.tz = tz
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        with self._lock:
            self._conn.executescript(_SCHEMA)
            have = {r[1] for r in self._conn.execute("PRAGMA table_info(rep_set)")}
            for col, kind in _ADDED.items():
                if col not in have:
                    self._conn.execute(f"ALTER TABLE rep_set ADD COLUMN {col} {kind}")
            self._conn.commit()

    def add(self, exercise: str, source: str, reps: int, started_ts: float, duration_s: float,
            target: int | None, weight: float | None = None, unit: str | None = None,
            set_no: int | None = None, session: float | None = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO rep_set(exercise, source, reps, started_ts, duration_s, target,"
                " weight, unit, set_no, session) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (exercise, source, reps, started_ts, duration_s, target, weight, unit, set_no,
                 session))
            self._conn.commit()
            return cur.lastrowid

    def day(self, d: Date) -> list[dict]:
        start = datetime.combine(d, Time(0), tzinfo=self.tz).timestamp()
        end = datetime.combine(d + timedelta(days=1), Time(0), tzinfo=self.tz).timestamp()
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {', '.join(_KEYS)} FROM rep_set"
                " WHERE started_ts >= ? AND started_ts < ? ORDER BY started_ts", (start, end)
            ).fetchall()
        return [dict(zip(_KEYS, r)) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def count_words(n: int, exercise: str = "curl") -> str:
    """12 curls, 1 curl."""
    return f"{n} {exercise if n == 1 else EXERCISES[exercise]}"


def _num(w: float) -> str:
    return f"{w:g}"


def _weight_words(weight: float | None, unit: str) -> str:
    return f" at {_num(weight)} {UNITS.get(unit, unit)} each" if weight else ""


def set_done_text(row: dict, sets: int, rest_s: int | None, unit: str) -> str:
    """What CMF Desk says when a set (not the last one) ends."""
    words = f"Set {row['set_no']} done. {count_words(row['reps'], row['exercise'])}"
    words += _weight_words(row.get("weight"), unit) + "."
    if rest_s:
        if rest_s >= 120 and rest_s % 60 == 0:
            words += f" Rest {rest_s // 60} minutes."
        else:
            words += f" Rest {rest_s} second{'s' if rest_s != 1 else ''}."
    else:
        words += " Start the next set when you're ready."
    return words


def workout_done_text(rows: list[dict], last: dict | None) -> str:
    """What CMF Desk says when the whole workout ends."""
    total = sum(r["reps"] for r in rows)
    words = ""
    if last:
        words = f"Set {last['set_no']} done. {count_words(last['reps'], last['exercise'])}. "
    n = len(rows)
    words += f"Workout done. {n} set{'s' if n != 1 else ''}, {count_words(total)}."
    return words


TRACES_KEPT = 30


def write_trace(folder: Path, started: float, set_no: int, trace: list[tuple]) -> Path | None:
    """Save one set's readings so the counter can be tuned to real curls. Keeps the newest 30."""
    if not trace:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(started).strftime("%Y%m%d-%H%M%S")
    path = folder / f"curls-{stamp}-set{set_no}.log"
    t0 = trace[0][0]
    with open(path, "w", encoding="utf-8") as f:
        f.write("# t_s x y z angle reps\n")
        for t, x, y, z, ang, reps in trace:
            a = "" if ang is None else f"{ang:.1f}"
            f.write(f"{t - t0:.2f} {x:g} {y:g} {z:g} {a} {reps}\n")
    for old in sorted(folder.glob("curls-*.log"))[:-TRACES_KEPT]:
        old.unlink(missing_ok=True)
    return path


class Workout:
    """A plan of sets. Phases: idle, lifting (a set is counting) and resting (between sets).

    `feed` takes watch readings and `adjust` fixes a miscount, both only while lifting.
    """

    def __init__(self, store: SetStore, clock=time.time, trace_dir: Path | None = None):
        self.store = store
        self.trace_dir = trace_dir        # where each set's readings are saved (None: not saved)
        self.trace: list[tuple] = []
        self._clock = clock
        self.phase = "idle"
        self.exercise = "curl"
        self.target: int | None = None
        self.sets = 1
        self.weight: float | None = None
        self.unit = "lb"
        self.rest_s = 0
        self.set_no = 0
        self.session: float | None = None
        self.rest_until: float | None = None
        self.started: float | None = None
        self.counter: CurlCounter | None = None
        self._adjust = 0
        self.target_hit = False
        self.last_angle: float | None = None
        self.done: list[dict] = []        # sets saved in this workout
        self._repeat = False              # the last set had no reps: run that set number again

    @property
    def active(self) -> bool:
        """True while a set is counting."""
        return self.phase == "lifting"

    @property
    def in_workout(self) -> bool:
        return self.phase != "idle"

    @property
    def reps(self) -> int:
        if not self.active:
            return 0
        return max(0, (self.counter.reps if self.counter else 0) + self._adjust)

    def start(self, target: int | None = None, sets: int = 1, weight: float | None = None,
              unit: str = "lb", rest_s: int = 0) -> None:
        """Start a workout and its first set."""
        self.target = target if target and target > 0 else None
        self.sets = max(1, int(sets or 1))
        self.weight = weight if weight and weight > 0 else None
        self.unit = unit if unit in UNITS else "lb"
        self.rest_s = max(0, int(rest_s or 0))
        self.session = self._clock()
        self.set_no = 0
        self.done = []
        self.begin_set()

    def begin_set(self) -> None:
        """Start counting the next set (after a rest, or the first one)."""
        if self.session is None:
            return
        if self.phase != "resting" or not self._repeat:
            self.set_no += 1
        self._repeat = False
        self.phase = "lifting"
        self.rest_until = None
        self.started = self._clock()
        self.counter = CurlCounter()
        self._adjust = 0
        self.target_hit = False
        self.last_angle = None
        self.trace = []

    def set_weight(self, weight: float | None) -> None:
        """Change the dumbbell weight for this and later sets."""
        self.weight = weight if weight and weight > 0 else None

    def feed(self, t: float, x: float, y: float, z: float) -> bool:
        """True when this reading completed a rep (only while a set is counting)."""
        if not self.active or self.counter is None:
            return False
        ang, rep = self.counter.feed(t, x, y, z)
        self.last_angle = ang
        self.trace.append((t, x, y, z, ang, self.reps))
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

    def _write_trace(self) -> None:
        if self.trace_dir and self.trace:
            try:
                write_trace(self.trace_dir, self.started or self._clock(), self.set_no, self.trace)
            except OSError:
                pass
        self.trace = []

    def _save(self) -> dict | None:
        self._write_trace()
        reps, started = self.reps, self.started or self._clock()
        duration = self._clock() - started
        if reps <= 0:
            return None
        row = {"exercise": self.exercise, "source": "watch", "reps": reps, "started_ts": started,
               "duration_s": duration, "target": self.target, "weight": self.weight,
               "unit": self.unit if self.weight else None, "set_no": self.set_no,
               "session": self.session}
        row = {"id": self.store.add(**row), **row}
        self.done.append(row)
        return row

    def finish_set(self) -> tuple[dict | None, str]:
        """Ends the counting set and saves it if it has any reps.

        Returns (saved row or None, what's next): "rest" when more sets are left, "done" when
        the workout is over, "" when nothing was counting. A set with no reps isn't saved and
        isn't counted: the workout waits on the same set number until you start it again.
        """
        if not self.active:
            return None, ""
        row = self._save()
        self.counter = None
        self.last_angle = None
        if row and self.set_no >= self.sets:
            self.session_end()
            return row, "done"
        self.phase = "resting"
        self._repeat = row is None
        self.rest_until = self._clock() + self.rest_s if row and self.rest_s else None
        return row, "rest"

    def session_end(self) -> None:
        self.phase = "idle"
        self.rest_until = None
        self.counter = None
        self._repeat = False

    def stop(self) -> dict | None:
        """Ends the whole workout, saving the counting set if it has reps. Returns that row."""
        if not self.in_workout:
            return None
        row = self._save() if self.active else None
        self.session_end()
        return row

    def rest_left(self) -> float | None:
        if self.phase != "resting" or self.rest_until is None:
            return None
        return max(0.0, self.rest_until - self._clock())

    def state(self) -> dict:
        left = self.rest_left()
        return {"active": self.active, "phase": self.phase, "exercise": self.exercise,
                "reps": self.reps, "target": self.target, "started": self.started,
                "set_no": self.set_no, "sets": self.sets, "weight": self.weight,
                "next_set": self.set_no + (0 if self._repeat else 1) if self.phase == "resting"
                else None,
                "unit": self.unit, "rest_s": self.rest_s,
                "rest_left": None if left is None else round(left, 1),
                "done_reps": sum(r["reps"] for r in self.done),
                "angle": None if self.last_angle is None else round(self.last_angle, 1),
                "calibrating": self.active and self.counter is not None and self.counter.ref is None}
