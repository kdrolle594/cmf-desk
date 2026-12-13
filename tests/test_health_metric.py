"""HealthDB.metric: the D/W/M/Y views behind the Health section's detail screens."""
from datetime import datetime, timedelta, timezone

import pytest

from backend.healthdb import HealthDB
from backend.healthparse import ParsedRows

TZ = timezone(timedelta(hours=-5))


def ts(y, mo, d, h=0, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=TZ).timestamp())


@pytest.fixture
def db(tmp_path):
    d = HealthDB(tmp_path / "health.db", tz=TZ)
    yield d
    d.close()


def test_day_hr_bars_per_hour(db):
    db.store(ParsedRows(heart_rate=[(ts(2026, 12, 12, 9, 5), 70), (ts(2026, 12, 12, 9, 40), 90),
                                    (ts(2026, 12, 12, 14), 60), (ts(2026, 12, 11, 23), 50)],
                        resting_hr=[(ts(2026, 12, 12, 6), 58)]))
    m = db.metric("hr", "d", "2026-12-12")
    assert len(m["bars"]) == 24
    assert m["bars"][9] == {"key": "09", "lo": 70, "hi": 90, "avg": 80.0}
    assert m["bars"][10]["lo"] is None
    assert (m["avg"], m["max"], m["min"], m["count"]) == (73, 90, 60, 3)
    assert m["resting"] == 58
    assert m["latest"] == [ts(2026, 12, 12, 14), 60]


def test_empty_period(db):
    m = db.metric("spo2", "w", "2026-12-12")
    assert m["avg"] is None and m["latest"] is None and len(m["bars"]) == 7
    assert all(b["lo"] is None for b in m["bars"])


def test_week_is_monday_to_sunday(db):
    m = db.metric("hr", "w", "2026-12-12")        # a Saturday
    assert (m["from"], m["to"]) == ("2026-12-07", "2026-12-13")
    assert [b["key"] for b in m["bars"]][0] == "2026-12-07"


def test_month_and_year_buckets(db):
    db.store(ParsedRows(spo2=[(ts(2026, 11, 3, 10), 92), (ts(2026, 12, 1, 10), 99),
                              (ts(2026, 12, 31, 23), 95)]))
    m = db.metric("spo2", "m", "2026-12-12")
    assert len(m["bars"]) == 31 and (m["from"], m["to"]) == ("2026-12-01", "2026-12-31")
    assert m["bars"][0]["hi"] == 99 and m["bars"][30]["lo"] == 95 and m["min"] == 95
    y = db.metric("spo2", "y", "2026-12-12")
    assert [b["key"] for b in y["bars"]][-1] == "2026-12" and len(y["bars"]) == 12
    assert y["bars"][10]["lo"] == 92 and y["bars"][11]["lo"] == 95
    assert (y["min"], y["max"]) == (92, 99)


def test_stress_bands(db):
    vals = [10, 40, 45, 50, 65, 85, 59, 30, 29, 60]
    db.store(ParsedRows(stress=[(ts(2026, 12, 12, 8, i), v) for i, v in enumerate(vals)]))
    m = db.metric("stress", "d", "2026-12-12")
    assert m["bands"] == {"relaxed": 20.0, "normal": 50.0, "medium": 20.0, "high": 10.0}
    assert db.metric("stress", "d", "2026-12-01")["bands"]["normal"] is None


def _night(db, start, stages):
    db.store(ParsedRows(sleep_sessions=[(start, start + sum(d for d, _ in stages), b"")],
                        sleep_stages=[(start, start + sum(d for d, _ in stages[:i]), dur, st)
                                      for i, (dur, st) in enumerate(stages)]))


def test_sleep_day_and_week(db):
    # night of 12-11: 1h deep, 2h light, 30m awake, 30m light, 1h REM, 30m awake
    _night(db, ts(2026, 12, 10, 23), [(3600, 1), (7200, 2), (1800, 4), (1800, 2), (3600, 3), (1800, 4)])
    # night of 12-12: 2h deep, 4h light
    _night(db, ts(2026, 12, 11, 22), [(7200, 1), (14400, 2)])
    # a nap on 12-12
    _night(db, ts(2026, 12, 12, 14), [(1800, 2)])
    d = db.metric("sleep", "d", "2026-12-12")
    assert d["nights"] == 1 and d["bars"] == []
    assert d["avg"]["asleep"] == 6 * 3600 and d["avg"]["awake_times"] == 0
    assert d["ratio"] == {"deep": 33, "light": 67, "rem": 0}
    assert d["nap_days"] == 1 and d["nap_avg"] == 1800
    w = db.metric("sleep", "w", "2026-12-12")
    assert w["nights"] == 2
    bars = {b["key"]: b["asleep"] for b in w["bars"]}
    assert bars["2026-12-11"] == 4.5 * 3600 and bars["2026-12-12"] == 6 * 3600
    assert w["avg"]["asleep"] == round(5.25 * 3600)
    assert w["avg"]["awake_times"] == 1.0          # (2 + 0) / 2


def test_sleep_year_averages_per_month(db):
    _night(db, ts(2026, 12, 10, 23), [(3600, 2)])
    _night(db, ts(2026, 12, 11, 23), [(7200, 2)])
    y = db.metric("sleep", "y", "2026-06-01")
    assert y["bars"][11] == {"key": "2026-12", "asleep": 5400}


def test_activity_day(db):
    db.store(ParsedRows(activity=[(ts(2026, 12, 12, 9), 400, 300, 50),
                                  (ts(2026, 12, 12, 10), 1000, 800, 90),
                                  (ts(2026, 12, 10, 10), 3000, 2000, 200)]))
    m = db.metric("activity", "d", "2026-12-12")
    assert m["bars"][8] == {"key": "08", "steps": 400, "kcal": 50}
    assert m["bars"][9] == {"key": "09", "steps": 600, "kcal": 40}
    assert (m["steps"], m["kcal"], m["km"], m["has_data"]) == (1000, 90, 0.8, True)
    strip = {s["date"]: s["steps"] for s in m["strip"]}
    assert len(m["strip"]) == 7 and m["strip"][-1]["date"] == "2026-12-12"
    assert strip["2026-12-10"] == 3000 and strip["2026-12-11"] == 0


def test_activity_week_and_year(db):
    db.store(ParsedRows(activity=[(ts(2026, 12, 8, 10), 2000, 1000, 100),
                                  (ts(2026, 12, 9, 10), 4000, 3000, 300)]))
    w = db.metric("activity", "w", "2026-12-12")
    assert [b["steps"] for b in w["bars"]][:3] == [0, 2000, 4000]
    assert (w["steps"], w["steps_avg"], w["kcal_avg"], w["days"]) == (6000, 3000, 200, 2)
    y = db.metric("activity", "y", "2026-12-12")
    assert y["bars"][11]["steps"] == 3000 and y["bars"][0]["steps"] == 0


def test_metric_bad_input(db):
    for args in (("hr", "q", "2026-12-12"), ("pulse", "d", "2026-12-12"), ("hr", "d", "12-12-2026")):
        with pytest.raises(ValueError):
            db.metric(*args)
