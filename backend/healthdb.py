"""SQLite health store and query helpers. Stdlib only; safe to call from asyncio code."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import date as Date, datetime, time as Time, timedelta, tzinfo
from pathlib import Path

from .healthparse import ParsedRows, parse, sport_name
from .protocol import Cmd

# 2: end-of-day activity records removed. 3: activity gets exercise minutes, stand hours and
# total kcal (and calories lose the exercise minutes packed above them); workouts and the
# active score are decoded. Upgrades re-parse the kept raw packets.
SCHEMA_VERSION = "3"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS sync(id INTEGER PRIMARY KEY AUTOINCREMENT, started_at REAL,
  finished_at REAL, status TEXT, since_ts INTEGER, counts_json TEXT);
CREATE TABLE IF NOT EXISTS raw_packet(id INTEGER PRIMARY KEY AUTOINCREMENT, sync_id INTEGER,
  received_at REAL, cmd1 INTEGER, cmd2 INTEGER, payload BLOB);
CREATE TABLE IF NOT EXISTS activity(ts INTEGER PRIMARY KEY, steps INTEGER, distance_m INTEGER,
  calories INTEGER, exercise_min INTEGER, stand_h INTEGER, total_kcal INTEGER);
CREATE TABLE IF NOT EXISTS workout(start INTEGER PRIMARY KEY, end INTEGER, duration_s INTEGER,
  sport INTEGER, avg_hr INTEGER, kcal INTEGER, total_kcal INTEGER, load INTEGER, steps INTEGER,
  distance_m INTEGER, pace_s_km INTEGER, speed_m_h INTEGER, cadence INTEGER, stride_cm INTEGER,
  vo2max INTEGER);
CREATE TABLE IF NOT EXISTS active_score(ts INTEGER PRIMARY KEY, total INTEGER, low INTEGER,
  medium INTEGER, high INTEGER, low_min INTEGER, medium_min INTEGER, high_min INTEGER);
CREATE TABLE IF NOT EXISTS heart_rate(ts INTEGER PRIMARY KEY, bpm INTEGER);
CREATE TABLE IF NOT EXISTS resting_hr(ts INTEGER PRIMARY KEY, bpm INTEGER);
CREATE TABLE IF NOT EXISTS spo2(ts INTEGER PRIMARY KEY, pct INTEGER);
CREATE TABLE IF NOT EXISTS stress(ts INTEGER PRIMARY KEY, value INTEGER);
CREATE TABLE IF NOT EXISTS sleep_session(start INTEGER PRIMARY KEY, wake INTEGER, meta BLOB);
CREATE TABLE IF NOT EXISTS sleep_stage(session_start INTEGER, ts INTEGER, duration_s INTEGER,
  stage INTEGER, PRIMARY KEY(session_start, ts));
CREATE TABLE IF NOT EXISTS pc_activity(night TEXT PRIMARY KEY, last_input_ts INTEGER);
CREATE INDEX IF NOT EXISTS raw_packet_sync ON raw_packet(sync_id);
"""
_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RANGE_DAYS = {"4w": 28, "3m": 90, "1y": 365, "all": None}
METRICS = ("steps", "sleep_min", "resting_hr", "spo2", "stress", "deep_min")
NIGHT_START_H, NIGHT_END_H = 20, 8
# Stress bands as Nothing X shows them (inclusive).
STRESS_BANDS = {"relaxed": (1, 29), "normal": (30, 59), "medium": (60, 79), "high": (80, 99)}
MIN_PREV_DAYS = 5   # a trend change needs this many days in the previous period (as insights)
# Nothing X's 7-day training load bands (NtTrainingLoadModel.getValueLabel).
LOAD_BANDS = ((150, "Low"), (300, "Optimal"), (801, "High"))
_WORKOUT_COLS = ("start", "end", "duration_s", "sport", "avg_hr", "kcal", "total_kcal", "load",
                 "steps", "distance_m", "pace_s_km", "speed_m_h", "cadence", "stride_cm", "vo2max")
_EMPTY_DAY = {"steps": 0, "kcal": 0, "km": 0.0, "exercise_min": 0, "stand_h": 0}
_REPARSE = (Cmd.ACTIVITY_DATA, Cmd.WORKOUT_SUMMARY_V3, Cmd.ACTIVE_SCORE_DAY)


def load_band(load: int) -> str:
    return next((name for lim, name in LOAD_BANDS if load < lim), "Over")


def _pdate(s: str) -> Date:
    if not isinstance(s, str) or not _DATE_RX.match(s):
        raise ValueError(f"bad date: {s!r}")
    return Date.fromisoformat(s)


def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


class HealthDB:
    def __init__(self, path: Path, tz: tzinfo | None = None):
        self.path = Path(path)
        self.tz = tz  # None = system local zone (DST-aware)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            self._conn.execute("INSERT OR IGNORE INTO meta VALUES('schema_version', ?)",
                               (SCHEMA_VERSION,))
            ver = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'"
                                     ).fetchone()[0]
            if ver == "1":
                bad = [(t,) for t, in self._conn.execute(
                    "SELECT ts FROM activity WHERE ts % 60 >= 55") if self._end_of_day(t)]
                self._conn.executemany("DELETE FROM activity WHERE ts=?", bad)
            if ver in ("1", "2"):
                have = {r[1] for r in self._conn.execute("PRAGMA table_info(activity)")}
                for col in ("exercise_min", "stand_h", "total_kcal"):
                    if col not in have:
                        self._conn.execute(f"ALTER TABLE activity ADD COLUMN {col} INTEGER")
                # Split the packed field (exercise minutes above kcal); re-parsing the kept
                # packets then fills in everything else.
                self._conn.execute("UPDATE activity SET exercise_min = calories >> 16, "
                                   "calories = calories & 65535 WHERE exercise_min IS NULL")
            self._conn.commit()
        if ver in ("1", "2"):
            self.reparse()
            self._w("UPDATE meta SET value=? WHERE key='schema_version'", (SCHEMA_VERSION,))

    def reparse(self) -> dict[str, int]:
        """Parse the kept raw packets of the kinds decoded since they arrived, oldest first."""
        counts: dict[str, int] = {}
        for cmd in _REPARSE:
            for (payload,) in self._q("SELECT payload FROM raw_packet WHERE cmd1=? AND cmd2=? "
                                      "ORDER BY id", cmd.value):
                for k, n in self.store(parse(cmd, payload)).items():
                    counts[k] = counts.get(k, 0) + n
        return counts

    def _end_of_day(self, ts: int) -> bool:
        """The watch's 23:59:55 activity record repeats stale steps/distance (seen on every
        day of real data), so it is not a running total. Its raw packet is still kept."""
        t = self._local(ts)
        return t.hour == 23 and t.minute == 59 and t.second >= 55

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- plumbing -------------------------------------------------------
    def _q(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _w(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._conn.execute(sql, args)
            self._conn.commit()
            return cur

    def _local(self, ts: int) -> datetime:
        return datetime.fromtimestamp(ts, self.tz)

    def _at(self, d: Date, hour: int = 0) -> int:
        return int(datetime.combine(d, Time(hour), tzinfo=self.tz).timestamp())

    def _day_range(self, d: Date) -> tuple[int, int]:
        return self._at(d), self._at(d + timedelta(days=1))

    def _ldate(self, ts: int) -> str:
        return self._local(ts).date().isoformat()

    # --- sync bookkeeping -------------------------------------------------
    def start_sync(self) -> int:
        return self._w("INSERT INTO sync(started_at, status) VALUES(?, 'running')",
                       (time.time(),)).lastrowid

    def finish_sync(self, sync_id: int, status: str, since_ts: int | None, counts: dict) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE sync SET finished_at=?, status=?, since_ts=?, counts_json=? WHERE id=?",
                (now, status, since_ts, json.dumps(counts), sync_id))
            if status in ("ok", "partial"):
                self._conn.execute("INSERT OR REPLACE INTO meta VALUES('last_sync', ?)",
                                   (repr(now),))
            self._conn.commit()

    def add_raw(self, sync_id: int, cmd1: int, cmd2: int, payload: bytes) -> None:
        self._w("INSERT INTO raw_packet(sync_id, received_at, cmd1, cmd2, payload)"
                " VALUES(?,?,?,?,?)", (sync_id, time.time(), cmd1, cmd2, bytes(payload)))

    def last_sync(self) -> float | None:
        r = self._q("SELECT value FROM meta WHERE key='last_sync'")
        return float(r[0][0]) if r else None

    def get_meta(self, key: str) -> str | None:
        r = self._q("SELECT value FROM meta WHERE key=?", (key,))
        return r[0][0] if r else None

    def set_meta(self, key: str, value: str) -> None:
        self._w("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, value))

    def has_syncs(self) -> bool:
        return bool(self._q("SELECT 1 FROM sync LIMIT 1"))

    # --- storing ----------------------------------------------------------
    def store(self, rows: ParsedRows) -> dict[str, int]:
        """Upsert rows; returns the number of NEW rows per table. Sleep sessions never shrink."""
        plan = [
            ("activity", "INSERT OR REPLACE INTO activity VALUES(?,?,?,?,?,?,?)",
             [(*r, *(None,) * (7 - len(r))) for r in rows.activity   # 4-field rows still work
              if not self._end_of_day(r[0])]),
            ("workout", f"INSERT OR REPLACE INTO workout VALUES({','.join('?' * len(_WORKOUT_COLS))})",
             [tuple(w[c] for c in _WORKOUT_COLS) for w in rows.workouts]),
            ("active_score", "INSERT OR REPLACE INTO active_score VALUES(?,?,?,?,?,?,?,?)",
             rows.active_score),
            ("heart_rate", "INSERT OR REPLACE INTO heart_rate VALUES(?,?)", rows.heart_rate),
            ("resting_hr", "INSERT OR REPLACE INTO resting_hr VALUES(?,?)", rows.resting_hr),
            ("spo2", "INSERT OR REPLACE INTO spo2 VALUES(?,?)", rows.spo2),
            ("stress", "INSERT OR REPLACE INTO stress VALUES(?,?)", rows.stress),
            ("sleep_session",
             "INSERT INTO sleep_session VALUES(?,?,?) ON CONFLICT(start) DO UPDATE SET "
             "wake=max(wake, excluded.wake), meta=excluded.meta", rows.sleep_sessions),
            ("sleep_stage", "INSERT OR REPLACE INTO sleep_stage VALUES(?,?,?,?)",
             rows.sleep_stages),
        ]
        # A newer snapshot is the watch's current view of the span it covers: older stages
        # overlapping that span are replaced (the watch merges/revises stages). Stages outside
        # it are kept, so a later sync that only sends the rest of a night loses nothing.
        # A snapshot that ends earlier than the stored session is older (re-sent): its stages
        # are dropped so it can't overwrite the newer view.
        counts: dict[str, int] = {}
        with self._lock:
            stored = dict(self._conn.execute("SELECT start, wake FROM sleep_session").fetchall())
            older = {st for st, wake, _ in rows.sleep_sessions if wake < stored.get(st, wake)}
            stages = [r for r in rows.sleep_stages if r[0] not in older]
            i = next(i for i, (t, _, _) in enumerate(plan) if t == "sleep_stage")
            plan[i] = (*plan[i][:2], stages)
            spans: dict[int, list[int]] = {}
            for sess, t, dur, _stage in stages:
                lo_hi = spans.setdefault(sess, [t, t + dur])
                lo_hi[0], lo_hi[1] = min(lo_hi[0], t), max(lo_hi[1], t + dur)
            try:
                for sess, (lo, hi) in spans.items():
                    self._conn.execute("DELETE FROM sleep_stage WHERE session_start=? AND ts<? "
                                       "AND ts+duration_s>?", (sess, hi, lo))
                for table, sql, data in plan:
                    before = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if data:
                        self._conn.executemany(sql, data)
                    counts[table] = max(0, self._conn.execute(
                        f"SELECT COUNT(*) FROM {table}").fetchone()[0] - before)
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return counts

    # --- day --------------------------------------------------------------
    def _activity_rows(self, d: Date) -> list[tuple]:
        lo, hi = self._day_range(d)
        return self._q("SELECT ts, steps, distance_m, calories FROM activity "
                       "WHERE ts>=? AND ts<? ORDER BY ts", (lo, hi))

    def _hourly(self, d: Date) -> list[int]:
        out, prev = [0] * 24, 0
        for ts, steps, _, _ in self._activity_rows(d):
            out[self._local(ts - 1).hour] += max(0, steps - prev)   # snapshot ends the hour
            prev = steps
        return out

    def days(self) -> list[str]:
        """Local dates with activity records (what step comparisons can use)."""
        return sorted({self._ldate(r[0]) for r in self._q("SELECT ts FROM activity")})

    def nights(self) -> list[str]:
        """Nights (morning dates) with a sleep session; naps don't count."""
        keys = {self._night_key(s) for s, in self._q("SELECT start FROM sleep_session")}
        return sorted(k for k in keys if k)

    def day(self, date: str) -> dict:
        d = _pdate(date)
        lo, hi = self._day_range(d)
        act = self._activity_rows(d)
        last = act[-1] if act else None
        more = self._q("SELECT exercise_min, stand_h, total_kcal FROM activity WHERE ts>=? AND "
                       "ts<? ORDER BY ts DESC LIMIT 1", (lo, hi))
        ex, stand, total = more[0] if more else (None, None, None)
        rhr = self._q("SELECT bpm FROM resting_hr WHERE ts>=? AND ts<? ORDER BY ts DESC LIMIT 1",
                      (lo, hi))
        sp = self._q("SELECT AVG(pct) FROM spo2 WHERE ts>=? AND ts<?", (lo, hi))[0][0]
        stamps = [r[0] for r in act]
        for t in ("heart_rate", "resting_hr", "spo2", "stress"):
            m = self._q(f"SELECT MAX(ts) FROM {t} WHERE ts>=? AND ts<?", (lo, hi))[0][0]
            if m is not None:
                stamps.append(m)
        return {
            "hourly": self._hourly(d),
            "steps": max((r[1] for r in act), default=0),
            "km": round(last[2] / 1000, 2) if last else 0.0,
            "kcal": last[3] if last else 0,
            "exercise_min": ex or 0, "stand_h": stand or 0, "total_kcal": total,
            "resting_hr": rhr[0][0] if rhr else None,
            "spo2": round(sp) if sp is not None else None,
            "last_ts": max(stamps) if stamps else None,
        }

    def compare(self, date: str, with_: str) -> list[int]:
        d = _pdate(date)
        if with_ == "yesterday":
            return self._hourly(d - timedelta(days=1))
        if with_ == "average":
            have = set(self.days())
            series = [self._hourly(d - timedelta(days=i)) for i in range(1, 31)
                      if (d - timedelta(days=i)).isoformat() in have]
            if not series:
                return [0] * 24
            return [round(sum(h) / len(series)) for h in zip(*series)]
        return self._hourly(_pdate(with_))

    # --- sleep ------------------------------------------------------------
    def _sessions(self, lo: int, hi: int) -> list[dict]:
        out = []
        for start, wake in self._q("SELECT start, wake FROM sleep_session "
                                   "WHERE start>=? AND start<? ORDER BY start", (lo, hi)):
            stages = [(ts, dur, st) for ts, dur, st in self._q(
                "SELECT ts, duration_s, stage FROM sleep_stage WHERE session_start=? "
                "ORDER BY ts", (start,))]
            totals = {k: 0 for k in (1, 2, 3, 4)}
            for _, dur, st in stages:
                if st in totals:
                    totals[st] += dur
            out.append({"start": start, "wake": wake, "stages": stages, "totals": totals})
        return out

    def night(self, date: str) -> dict | None:
        d = _pdate(date)
        night = self._sessions(self._at(d - timedelta(days=1), NIGHT_START_H),
                               self._at(d, NIGHT_END_H))
        naps = self._sessions(self._at(d, NIGHT_END_H), self._at(d, NIGHT_START_H))
        if not night and not naps:
            return None
        totals = {k: sum(s["totals"][k] for s in night) for k in (1, 2, 3, 4)}
        return {
            "sessions": [{"start": s["start"], "wake": s["wake"]} for s in night],
            "stages": sorted(x for s in night for x in s["stages"]),
            "totals": totals,
            "start": min((s["start"] for s in night), default=None),
            "wake": max((s["wake"] for s in night), default=None),
            "naps": naps,
        }

    def _night_key(self, start: int) -> str | None:
        """Date a session's night ends on, or None for a nap."""
        t = self._local(start)
        if t.hour >= NIGHT_START_H:
            return (t.date() + timedelta(days=1)).isoformat()
        if t.hour < NIGHT_END_H:
            return t.date().isoformat()
        return None

    # --- trends -----------------------------------------------------------
    def _daily(self, lo: int, hi: int) -> dict[str, dict[str, float]]:
        """metric -> {local date -> value} for data with ts in [lo, hi)."""
        out: dict[str, dict[str, float]] = {m: {} for m in METRICS}
        steps: dict[str, int] = {}
        for ts, n in self._q("SELECT ts, steps FROM activity WHERE ts>=? AND ts<?", (lo, hi)):
            k = self._ldate(ts)
            steps[k] = max(steps.get(k, 0), n)
        out["steps"] = {k: float(v) for k, v in steps.items()}
        for metric, table, col in (("resting_hr", "resting_hr", "bpm"), ("spo2", "spo2", "pct"),
                                   ("stress", "stress", "value")):
            acc: dict[str, list[int]] = {}
            for ts, v in self._q(f"SELECT ts, {col} FROM {table} WHERE ts>=? AND ts<?",
                                 (lo, hi)):
                acc.setdefault(self._ldate(ts), []).append(v)
            out[metric] = {k: sum(v) / len(v) for k, v in acc.items()}
        sleep: dict[str, float] = {}
        deep: dict[str, float] = {}
        # From 20:00 the evening before `lo`, so the first night of the span is complete.
        night_lo = (self._at(self._local(lo).date() - timedelta(days=1), NIGHT_START_H)
                    if lo > 2 * 86400 else lo)   # lo=0 means "everything"
        for start, in self._q("SELECT start FROM sleep_session WHERE start>=? AND start<?",
                              (night_lo, hi)):
            key = self._night_key(start)
            if key is None:
                continue
            for dur, st in self._q("SELECT duration_s, stage FROM sleep_stage "
                                   "WHERE session_start=?", (start,)):
                if st in (1, 2, 3):
                    sleep[key] = sleep.get(key, 0.0) + dur / 60
                if st == 1:
                    deep[key] = deep.get(key, 0.0) + dur / 60
            deep.setdefault(key, 0.0)
        out["sleep_min"], out["deep_min"] = sleep, deep
        return out

    def series(self, lo: str, hi: str) -> dict[str, dict[str, float]]:
        """metric -> {date -> value} for local dates lo..hi inclusive (sleep keyed by the
        morning date; naps excluded). Read-only helper for insights."""
        a, b = _pdate(lo), _pdate(hi)
        data = self._daily(self._at(a - timedelta(days=1)), self._at(b + timedelta(days=1)))
        return {m: {k: v for k, v in s.items() if lo <= k <= hi} for m, s in data.items()}

    def bedtimes(self, lo: str, hi: str) -> dict[str, int]:
        """night (morning date) -> start ts of its first session, for nights lo..hi."""
        a, b = _pdate(lo), _pdate(hi)
        out: dict[str, int] = {}
        for start, in self._q("SELECT start FROM sleep_session WHERE start>=? AND start<? "
                              "ORDER BY start", (self._at(a - timedelta(days=1), NIGHT_START_H),
                                                 self._at(b, NIGHT_END_H))):
            key = self._night_key(start)
            if key is not None and lo <= key <= hi:
                out.setdefault(key, start)
        return out

    def hourly(self, date: str) -> list[int]:
        return self._hourly(_pdate(date))

    def local_dt(self, ts: int) -> datetime:
        return self._local(ts)

    def first_day(self) -> str | None:
        """Earliest local date with any health data."""
        lows = [r[0] for t in ("activity", "resting_hr", "spo2", "stress")
                for r in self._q(f"SELECT MIN(ts) FROM {t}") if r[0] is not None]
        s = self._q("SELECT MIN(start) FROM sleep_session")[0][0]
        if s is not None:
            lows.append(s)
        return self._ldate(min(lows)) if lows else None

    def trends(self, range_: str, today: str) -> dict:
        if range_ not in _RANGE_DAYS:
            raise ValueError(f"unknown range: {range_!r}")
        t = _pdate(today)
        n = _RANGE_DAYS[range_]
        end = self._at(t + timedelta(days=1))
        if n is None:
            cur_lo, prev_lo = 0, None
        else:
            cur_lo = self._at(t - timedelta(days=n - 1))
            prev_lo = self._at(t - timedelta(days=2 * n - 1))
        data = self._daily(prev_lo if prev_lo is not None else 0, end)
        first_d = self._ldate(prev_lo) if prev_lo is not None else "0000-00-00"
        result = {}
        for m in METRICS:
            series = {k: v for k, v in data[m].items() if first_d <= k <= today}
            lo_d = self._ldate(cur_lo) if n is not None else "0000-00-00"
            cur = sorted((k, v) for k, v in series.items() if k >= lo_d)
            # Today's step count is a partial day: drawn, but kept out of the average.
            avg = _mean([v for k, v in cur if not (m == "steps" and k == today)])
            prev_avg, prev = None, []
            if prev_lo is not None:
                prev = [v for k, v in series.items() if k < lo_d]
                prev_avg = _mean(prev)
            change = None
            if avg is not None and prev_avg and len(prev) >= MIN_PREV_DAYS:
                change = (avg - prev_avg) / prev_avg
            weeks: dict[Date, list[float]] = {}
            for k, v in cur:
                dd = Date.fromisoformat(k)
                weeks.setdefault(dd - timedelta(days=dd.weekday()), []).append(v)
            result[m] = {
                "daily": cur,
                "weekly": [(w.isoformat(), _mean(v)) for w, v in sorted(weeks.items())],
                "avg": avg, "prev_avg": prev_avg, "change": change,
            }
        return result

    # --- Health section: D/W/M/Y metric views -------------------------------
    def _buckets(self, period: str, d: Date) -> tuple[Date, Date, list[tuple[str, int, int]]]:
        """(first date, date after the last, [(key, lo_ts, hi_ts)]) for a period holding d.
        d: 24 hours; w: Monday..Sunday; m: the calendar month by day; y: the year by month."""
        if period == "d":
            return d, d + timedelta(days=1), [(f"{h:02d}", self._at(d, h), self._at(d, h + 1)
                                               if h < 23 else self._at(d + timedelta(days=1)))
                                              for h in range(24)]
        if period in ("w", "m"):
            if period == "w":
                a = d - timedelta(days=d.weekday())
                b = a + timedelta(days=7)
            else:
                a = d.replace(day=1)
                b = (a + timedelta(days=32)).replace(day=1)
            days = [a + timedelta(days=i) for i in range((b - a).days)]
            return a, b, [(x.isoformat(), *self._day_range(x)) for x in days]
        if period == "y":
            a, b = d.replace(month=1, day=1), d.replace(year=d.year + 1, month=1, day=1)
            months = [d.replace(month=m, day=1) for m in range(1, 13)]
            ends = months[1:] + [b]
            return a, b, [(f"{m.year}-{m.month:02d}", self._at(m), self._at(e))
                          for m, e in zip(months, ends)]
        raise ValueError(f"unknown period: {period!r}")

    def _range_metric(self, table: str, col: str, lo: int, hi: int,
                      buckets: list[tuple[str, int, int]]) -> dict:
        rows = self._q(f"SELECT ts, {col} FROM {table} WHERE ts>=? AND ts<? ORDER BY ts", (lo, hi))
        per: dict[str, list[int]] = {k: [] for k, _, _ in buckets}
        for t, v in rows:
            for k, blo, bhi in buckets:
                if blo <= t < bhi:
                    per[k].append(v)
                    break
        vals = [v for _, v in rows]
        return {
            "bars": [{"key": k, "lo": min(v) if v else None, "hi": max(v) if v else None,
                      "avg": round(sum(v) / len(v), 1) if v else None} for k, v in per.items()],
            "avg": round(sum(vals) / len(vals)) if vals else None,
            "max": max(vals) if vals else None,
            "min": min(vals) if vals else None,
            "count": len(vals),
            "latest": list(rows[-1]) if rows else None,
        }

    def _day_totals(self, a: Date, b: Date) -> dict[str, dict]:
        """local date -> {steps, kcal, km, exercise_min, stand_h} for dates a..b-1 that have
        activity records."""
        out: dict[str, dict] = {}
        for t, steps, dist, cal, ex, stand in self._q(
                "SELECT ts, steps, distance_m, calories, exercise_min, stand_h FROM activity "
                "WHERE ts>=? AND ts<? ORDER BY ts", (self._at(a), self._at(b))):
            k = self._ldate(t)
            e = out.setdefault(k, _EMPTY_DAY.copy())
            e["steps"] = max(e["steps"], steps)
            e["kcal"] = cal                   # the day's last snapshot wins (rows are in order)
            e["km"] = round(dist / 1000, 2)
            e["exercise_min"], e["stand_h"] = ex or 0, stand or 0
        return out

    def _hourly_kcal(self, d: Date) -> list[int]:
        out, prev = [0] * 24, 0
        for t, _, _, cal in self._activity_rows(d):
            out[self._local(t - 1).hour] += max(0, cal - prev)
            prev = cal
        return out

    def _activity_metric(self, period: str, d: Date, a: Date, b: Date,
                         buckets: list[tuple[str, int, int]]) -> dict:
        days = self._day_totals(a, b)
        if period == "d":
            steps, kcal = self._hourly(d), self._hourly_kcal(d)
            bars = [{"key": k, "steps": steps[i], "kcal": kcal[i]}
                    for i, (k, _, _) in enumerate(buckets)]
            today = days.get(d.isoformat(), _EMPTY_DAY)
            strip_from = d - timedelta(days=6)
            strip = self._day_totals(strip_from, d + timedelta(days=1))
            return {"bars": bars, **today, "has_data": d.isoformat() in days,
                    "strip": [{"date": (strip_from + timedelta(days=i)).isoformat(),
                               **strip.get((strip_from + timedelta(days=i)).isoformat(),
                                           _EMPTY_DAY)}
                              for i in range(7)]}
        if period == "y":
            bars = []
            for k, _, _ in buckets:
                month = [v for dd, v in days.items() if dd.startswith(k)]
                bars.append({"key": k,
                             "steps": round(_mean([v["steps"] for v in month])) if month else 0,
                             "kcal": round(_mean([v["kcal"] for v in month])) if month else 0})
        else:
            bars = [{"key": k, "steps": days.get(k, {}).get("steps", 0),
                     "kcal": days.get(k, {}).get("kcal", 0)} for k, _, _ in buckets]
        vals = list(days.values())
        return {"bars": bars, "has_data": bool(vals), "days": len(vals),
                "steps": sum(v["steps"] for v in vals), "kcal": sum(v["kcal"] for v in vals),
                "km": round(sum(v["km"] for v in vals), 2),
                "steps_avg": round(_mean([v["steps"] for v in vals])) if vals else None,
                "kcal_avg": round(_mean([v["kcal"] for v in vals])) if vals else None,
                "exercise_avg": round(_mean([v["exercise_min"] for v in vals])) if vals else None,
                "stand_avg": round(_mean([v["stand_h"] for v in vals]), 1) if vals else None}

    def _night_stats(self, a: Date, b: Date) -> tuple[dict[str, dict], dict[str, int]]:
        """(night date -> stage seconds and awake count, date -> nap seconds) for dates a..b-1."""
        nights: dict[str, dict] = {}
        naps: dict[str, int] = {}
        lo = self._at(a - timedelta(days=1), NIGHT_START_H)
        for start, wake in self._q("SELECT start, wake FROM sleep_session WHERE start>=? AND "
                                   "start<? ORDER BY start", (lo, self._at(b))):
            stages = self._q("SELECT duration_s, stage FROM sleep_stage WHERE session_start=? "
                             "ORDER BY ts", (start,))
            key = self._night_key(start)
            if key is None:
                k = self._ldate(start)
                if a.isoformat() <= k < b.isoformat():
                    secs = sum(dur for dur, st in stages if st in (1, 2, 3)) or (wake - start)
                    naps[k] = naps.get(k, 0) + secs
                continue
            if not (a.isoformat() <= key < b.isoformat()):
                continue
            n = nights.setdefault(key, {"deep": 0, "light": 0, "rem": 0, "awake": 0,
                                        "awake_times": 0})
            prev = None
            for dur, st in stages:
                name = {1: "deep", 2: "light", 3: "rem", 4: "awake"}.get(st)
                if name:
                    n[name] += dur
                if st == 4 and prev != 4:
                    n["awake_times"] += 1
                prev = st
        for n in nights.values():
            n["asleep"] = n["deep"] + n["light"] + n["rem"]
        return nights, naps

    def _sleep_metric(self, period: str, a: Date, b: Date,
                      buckets: list[tuple[str, int, int]]) -> dict:
        nights, naps = self._night_stats(a, b)
        nights = {k: v for k, v in nights.items() if v["asleep"] > 0}
        if period == "y":
            bars = []
            for k, _, _ in buckets:
                ms = [v["asleep"] for dd, v in nights.items() if dd.startswith(k)]
                bars.append({"key": k, "asleep": round(_mean(ms)) if ms else 0})
        elif period == "d":
            bars = []
        else:
            bars = [{"key": k, "asleep": nights.get(k, {}).get("asleep", 0)}
                    for k, _, _ in buckets]
        vals = list(nights.values())
        avg = {f: round(_mean([v[f] for v in vals])) for f in
               ("asleep", "deep", "light", "rem", "awake")} if vals else None
        if avg is not None:
            avg["awake_times"] = round(_mean([v["awake_times"] for v in vals]), 1)
        ratio = None
        if avg and avg["asleep"]:
            ratio = {f: round(100 * avg[f] / avg["asleep"]) for f in ("deep", "light", "rem")}
        return {"bars": bars, "nights": len(vals), "avg": avg, "ratio": ratio,
                "nap_days": len(naps),
                "nap_avg": round(_mean(list(naps.values()))) if naps else None}

    def metric(self, kind: str, period: str, date: str) -> dict:
        """One Health detail screen: kind hr|spo2|stress|sleep|activity over period d|w|m|y
        holding `date`. Bars are per hour (d), day (w, m) or month (y)."""
        d = _pdate(date)
        a, b, buckets = self._buckets(period, d)
        out: dict = {"kind": kind, "period": period, "date": date,
                     "from": a.isoformat(), "to": (b - timedelta(days=1)).isoformat()}
        lo, hi = self._at(a), self._at(b)
        if kind == "hr":
            out.update(self._range_metric("heart_rate", "bpm", lo, hi, buckets))
            r = self._q("SELECT AVG(bpm) FROM resting_hr WHERE ts>=? AND ts<?", (lo, hi))[0][0]
            out["resting"] = round(r) if r is not None else None
        elif kind == "spo2":
            out.update(self._range_metric("spo2", "pct", lo, hi, buckets))
        elif kind == "stress":
            out.update(self._range_metric("stress", "value", lo, hi, buckets))
            vals = [v for v, in self._q("SELECT value FROM stress WHERE ts>=? AND ts<?", (lo, hi))]
            out["bands"] = {name: (round(100 * sum(1 for v in vals if blo <= v <= bhi)
                                         / len(vals), 1) if vals else None)
                            for name, (blo, bhi) in STRESS_BANDS.items()}
        elif kind == "sleep":
            out.update(self._sleep_metric(period, a, b, buckets))
        elif kind == "activity":
            out.update(self._activity_metric(period, d, a, b, buckets))
        else:
            raise ValueError(f"unknown kind: {kind!r}")
        return out

    # --- workouts, active score, training load -------------------------------
    def _workout_rows(self, lo: int, hi: int, sport: int | None = None) -> list[dict]:
        sql = f"SELECT {','.join(_WORKOUT_COLS)} FROM workout WHERE start>=? AND start<?"
        args: tuple = (lo, hi)
        if sport is not None:
            sql += " AND sport=?"
            args += (sport,)
        rows = [dict(zip(_WORKOUT_COLS, r)) for r in self._q(sql + " ORDER BY start DESC", args)]
        for w in rows:
            w["name"] = sport_name(w["sport"])
        return rows

    def workouts(self, period: str, date: str, sport: int | None = None) -> dict:
        """Exercise records: the workouts started in the period (w|m|y) holding `date`, newest
        first, with totals. `sports` lists every sport ever recorded, for the filter."""
        d = _pdate(date)
        a, b, _ = self._buckets(period, d)
        rows = self._workout_rows(self._at(a), self._at(b), sport)
        sports = sorted({s for s, in self._q("SELECT DISTINCT sport FROM workout")})
        return {"period": period, "date": date, "from": a.isoformat(),
                "to": (b - timedelta(days=1)).isoformat(), "workouts": rows,
                "sports": [{"sport": s, "name": sport_name(s)} for s in sports],
                "totals": {"sessions": len(rows), "kcal": sum(w["kcal"] or 0 for w in rows),
                           "duration_s": sum(w["duration_s"] or 0 for w in rows),
                           "distance_m": sum(w["distance_m"] or 0 for w in rows)}}

    def latest_workout(self) -> dict | None:
        rows = self._workout_rows(0, 2 ** 40)
        return rows[0] if rows else None

    def _week(self, date: str) -> tuple[Date, list[str]]:
        d = _pdate(date)
        return d, [(d - timedelta(days=6 - i)).isoformat() for i in range(7)]

    def active_score(self, date: str) -> dict:
        """The watch's active score for the 7 days ending `date`. The watch sends each day once
        it is over (stamped 23:59:55), so the day in progress has no score yet."""
        d, week = self._week(date)
        lo, hi = self._at(d - timedelta(days=6)), self._at(d + timedelta(days=1))
        per = {self._ldate(r[0]): r for r in self._q(
            "SELECT * FROM active_score WHERE ts>=? AND ts<? ORDER BY ts", (lo, hi))}
        keys = ("total", "low", "medium", "high", "low_min", "medium_min", "high_min")
        days = [{"date": k, **(dict(zip(keys, per[k][1:])) if k in per else
                               {x: None for x in keys})} for k in week]
        have = [x for x in days if x["total"] is not None]
        last = have[-1] if have else None
        return {"date": date, "days": days, "score": sum(x["total"] for x in have),
                "goal": 100, "has_data": bool(have), "latest": last}

    def training_load(self, date: str) -> dict:
        """7-day training load: the sum of the watch's load for each workout in the 7 days
        ending `date`, with Nothing X's bands."""
        d, week = self._week(date)
        rows = self._workout_rows(self._at(d - timedelta(days=6)), self._at(d + timedelta(days=1)))
        per = {k: 0 for k in week}
        for w in rows:
            per[self._ldate(w["start"])] += w["load"] or 0
        total = sum(per.values())
        return {"date": date, "days": [{"date": k, "load": v} for k, v in per.items()],
                "load": total, "band": load_band(total), "workouts": len(rows),
                "bands": [{"name": n, "below": lim} for lim, n in LOAD_BANDS]}

    # --- PC activity --------------------------------------------------------
    def set_pc_activity(self, night: str, ts: int) -> None:
        self._w("INSERT OR REPLACE INTO pc_activity VALUES(?,?)", (night, ts))

    def pc_activity(self) -> dict[str, int]:
        return dict(self._q("SELECT night, last_input_ts FROM pc_activity"))
