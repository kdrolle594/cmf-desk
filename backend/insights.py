"""Local, rule-based insight sentences for the Trends tab (spec "Insight rules (v1)").

Each rule needs a minimum amount of data and returns nothing below it. Sentences describe
what was observed; they never diagnose. Nothing here leaves the PC.
"""
from __future__ import annotations

import math
import statistics
from datetime import date as Date, timedelta

from .healthdb import _RANGE_DAYS, HealthDB, _pdate

STEP_GOAL = 6000
LABELS = {"steps": "daily steps", "sleep_min": "sleep", "resting_hr": "resting heart rate",
          "spo2": "blood oxygen", "stress": "stress level", "deep_min": "deep sleep"}
BLOCKS = ["12–3 am", "3–6 am", "6–9 am", "9 am–12 pm", "12–3 pm", "3–6 pm", "6–9 pm",
          "9 pm–12 am"]


def _r(x: float) -> int:
    """Round half away from zero (Python's round() is half-to-even)."""
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def _mean(v):
    return sum(v) / len(v) if v else None


def _iso(d: Date) -> str:
    return d.isoformat()


def _windows(db: HealthDB, range_: str, today: str):
    """(cur_lo, cur_hi, prev_lo, prev_hi) as ISO dates; prev is None for "all"."""
    if range_ not in _RANGE_DAYS:
        raise ValueError(f"unknown range: {range_!r}")
    t = _pdate(today)
    n = _RANGE_DAYS[range_]
    if n is None:
        first = db.first_day()
        return (first or today), today, None, None
    return (_iso(t - timedelta(days=n - 1)), today,
            _iso(t - timedelta(days=2 * n - 1)), _iso(t - timedelta(days=n)))


def _item(id_: str, sentence: str, detail: str, evidence: dict) -> dict:
    return {"id": id_, "sentence": sentence, "detail": detail, "evidence": evidence}


# ---- rules ------------------------------------------------------------------
def _activity_vs_sleep(cur: dict) -> dict | None:
    steps, sleep = cur["steps"], cur["sleep_min"]
    hi, lo = [], []
    for night, mins in sleep.items():
        prev = _iso(Date.fromisoformat(night) - timedelta(days=1))
        if prev in steps:
            (hi if steps[prev] >= STEP_GOAL else lo).append(mins)
    if len(hi) < 5 or len(lo) < 5:
        return None
    diff = _mean(hi) - _mean(lo)
    if abs(diff) < 20:
        return None
    word = "longer" if diff > 0 else "shorter"
    return _item(
        "activity_sleep",
        f"You sleep about {_r(abs(diff))} min {word} after days with {STEP_GOAL:,}+ steps.",
        f"Based on {len(hi)} nights after active days and {len(lo)} nights after quieter days.",
        {"type": "compare", "unit": "min",
         "labels": [f"After {STEP_GOAL:,}+ steps", "After fewer steps"],
         "values": [_r(_mean(hi)), _r(_mean(lo))]})


def _rhr_trend(cur: dict, prev: dict | None) -> dict | None:
    if prev is None:
        return None
    a, b = list(cur["resting_hr"].values()), list(prev["resting_hr"].values())
    if len(a) < 5 or len(b) < 5:
        return None
    diff = _mean(a) - _mean(b)
    if abs(diff) < 2:
        return None
    n = _r(abs(diff))
    if diff < 0:
        s = (f"Your resting heart rate is down {n} bpm on the previous period, "
             "which usually goes with improving fitness.")
    else:
        s = f"Your resting heart rate is up {n} bpm on the previous period."
    return _item("rhr_trend", s,
                 f"Average {_r(_mean(a))} bpm now, {_r(_mean(b))} bpm before.",
                 {"type": "compare", "unit": "bpm", "labels": ["This period", "Previous period"],
                  "values": [_r(_mean(a)), _r(_mean(b))]})


def _rhr_elevated(db: HealthDB, today: str) -> dict | None:
    t = _pdate(today)
    last3 = [_iso(t - timedelta(days=i)) for i in (2, 1, 0)]
    data = db.series(_iso(t - timedelta(days=32)), today)["resting_hr"]
    base = [v for k, v in data.items() if k < last3[0]]
    if len(base) < 7 or any(k not in data for k in last3):
        return None
    med = statistics.median(base)
    if not all(data[k] >= med + 5 for k in last3):
        return None
    above = _r(min(data[k] for k in last3) - med)
    return _item(
        "rhr_elevated",
        f"Your resting heart rate has been at least {above} bpm above your usual for the last "
        "3 days. This often happens with illness, stress or poor sleep.",
        f"Your usual (30-day median) is {_r(med)} bpm.",
        {"type": "series", "unit": "bpm", "ref": _r(med),
         "points": [(k, _r(v)) for k, v in sorted(data.items())]})


def _weekday_weekend(db: HealthDB, cur: dict) -> dict | None:
    steps = cur["steps"]
    days = [Date.fromisoformat(k) for k in steps]
    weeks = {d - timedelta(days=d.weekday()) for d in days}
    wk = [d for d in days if d.weekday() < 5]
    we = [d for d in days if d.weekday() >= 5]
    if len(weeks) < 4 or len(wk) < 4 or len(we) < 4:
        return None
    a, b = _mean([steps[_iso(d)] for d in wk]), _mean([steps[_iso(d)] for d in we])
    if not a or not b:
        return None
    more, less, word = (a, b, "weekdays than at weekends") if a >= b else \
        (b, a, "at weekends than on weekdays")
    pct = (more - less) / less
    if pct < 0.20:
        return None

    def blocks(ds):
        hours = [db.hourly(_iso(d)) for d in ds]
        avg = [sum(h[i] for h in hours) / len(hours) for i in range(24)]
        return [sum(avg[i * 3:i * 3 + 3]) for i in range(8)]

    bwk, bwe = blocks(wk), blocks(we)
    gaps = [x - y for x, y in zip(bwk, bwe)]
    i = max(range(8), key=lambda j: abs(gaps[j]))
    return _item(
        "weekday_weekend",
        f"You walk about {_r(pct * 100)}% more on {word}. The biggest gap is {BLOCKS[i]}.",
        f"Average {_r(a):,} steps on weekdays and {_r(b):,} at weekends.",
        {"type": "blocks", "unit": "steps", "labels": BLOCKS,
         "series": {"Weekdays": [_r(x) for x in bwk], "Weekends": [_r(x) for x in bwe]}})


def _late_pc_vs_deep(db: HealthDB, cur: dict) -> dict | None:
    deep = cur["deep_min"]
    late, early = [], []
    for night, last in db.pc_activity().items():
        if night not in deep:
            continue
        t = db.local_dt(last)
        if t.date().isoformat() == night and t.hour < 12:      # after midnight
            late.append(deep[night])
        elif t.date().isoformat() < night and t.hour < 23:     # stopped before 11 pm
            early.append(deep[night])
    if len(late) < 5 or len(early) < 5:
        return None
    diff = _mean(early) - _mean(late)
    if abs(diff) < 10:
        return None
    word = "less" if diff > 0 else "more"
    return _item(
        "late_pc_deep",
        f"On nights you use the PC past midnight, you get about {_r(abs(diff))} min {word} "
        "deep sleep than when you stop before 11 pm.",
        f"Based on {len(late)} late nights and {len(early)} earlier nights.",
        {"type": "compare", "unit": "min", "labels": ["PC past midnight", "PC off before 11 pm"],
         "values": [_r(_mean(late)), _r(_mean(early))]})


def _bedtime_spread(db: HealthDB, lo: str, hi: str) -> dict | None:
    starts = db.bedtimes(lo, hi)
    if len(starts) < 5:
        return None
    # minutes after 20:00, so a night window (20:00-08:00) never wraps around midnight
    mins = {k: ((t := db.local_dt(s)).hour * 60 + t.minute - 20 * 60) % 1440
            for k, s in starts.items()}
    sd = statistics.pstdev(mins.values())
    if sd <= 60:
        return None
    return _item(
        "bedtime_spread",
        f"Your bedtime varies by about {_r(sd)} min from night to night.",
        f"Based on {len(mins)} nights.",
        {"type": "series", "unit": "bedtime_min_after_20h",
         "points": sorted(mins.items())})


def _biggest_change(cur: dict, prev: dict | None, skip: set[str]) -> dict | None:
    if prev is None:
        return None
    best = None
    for m in LABELS:
        if m in skip:
            continue
        a, b = list(cur[m].values()), list(prev[m].values())
        if len(a) < 5 or len(b) < 5 or not _mean(b):
            continue
        ch = (_mean(a) - _mean(b)) / _mean(b)
        if best is None or abs(ch) > abs(best[1]):
            best = (m, ch, _mean(a), _mean(b))
    if best is None or abs(best[1]) < 0.10:
        return None
    m, ch, a, b = best
    word = "up" if ch > 0 else "down"
    return _item(
        "biggest_change",
        f"Your {LABELS[m]} is {word} {_r(abs(ch) * 100)}% on the previous period.",
        "The largest change of all your measures.",
        {"type": "compare", "metric": m, "labels": ["This period", "Previous period"],
         "values": [round(a, 1), round(b, 1)]})


def insights(db: HealthDB, range_: str, today: str) -> list[dict]:
    lo, hi, plo, phi = _windows(db, range_, today)
    cur = db.series(lo, hi)
    cur["steps"].pop(today, None)    # today's steps are a partial day
    prev = db.series(plo, phi) if plo else None
    out = [
        _activity_vs_sleep(cur),
        trend := _rhr_trend(cur, prev),
        _rhr_elevated(db, today),
        _weekday_weekend(db, cur),
        _late_pc_vs_deep(db, cur),
        _bedtime_spread(db, lo, hi),
        _biggest_change(cur, prev, {"resting_hr"} if trend else set()),
    ]
    return [i for i in out if i]
