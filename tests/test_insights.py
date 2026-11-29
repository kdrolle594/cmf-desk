from datetime import date, datetime, timedelta, timezone

import pytest

from backend.healthdb import HealthDB
from backend.healthparse import ParsedRows
from backend.insights import insights

TZ = timezone(timedelta(hours=-5))
TODAY = "2026-11-28"


def ts(d: date, h=0, mi=0):
    return int(datetime(d.year, d.month, d.day, h, mi, tzinfo=TZ).timestamp())


def D(s):
    return date.fromisoformat(s)


@pytest.fixture
def db(tmp_path):
    d = HealthDB(tmp_path / "h.db", tz=TZ)
    yield d
    d.close()


def steps(db, day: date, total: int, hour=12):
    db.store(ParsedRows(activity=[(ts(day, hour), total, total, total * 40)]))


def sleep(db, night: date, minutes: float, deep_min: float = 0, start_h=23, start_m=0):
    """A night ending on `night` (morning date); start on the previous evening if start_h>=20."""
    day = night - timedelta(days=1) if start_h >= 20 else night
    s = ts(day, start_h, start_m)
    deep, light = int(deep_min * 60), int((minutes - deep_min) * 60)
    stages = [(s, s, deep, 1)] if deep else []
    stages.append((s, s + deep, light, 2))
    db.store(ParsedRows(sleep_sessions=[(s, s + deep + light, b"m" * 10)], sleep_stages=stages))


def rhr(db, day: date, bpm: int):
    db.store(ParsedRows(resting_hr=[(ts(day, 12), bpm)]))


def ids(db, range_="4w", today=TODAY):
    return {i["id"]: i for i in insights(db, range_, today)}


# 1 ------------------------------------------------------------------------
@pytest.mark.parametrize("low_sleep,expect", [(460, True), (461, False)])
def test_activity_vs_sleep(db, low_sleep, expect):
    for i in range(10):
        night = D("2026-11-10") + timedelta(days=i)
        high = i % 2 == 0
        steps(db, night - timedelta(days=1), 8000 if high else 3000)
        sleep(db, night, 480 if high else low_sleep)
    got = ids(db)
    assert ("activity_sleep" in got) is expect
    if expect:
        assert "20 min longer" in got["activity_sleep"]["sentence"]
        assert "6,000" in got["activity_sleep"]["sentence"]


def test_activity_vs_sleep_needs_5_per_group(db):
    for i in range(9):   # 5 high, 4 low
        night = D("2026-11-10") + timedelta(days=i)
        high = i % 2 == 0
        steps(db, night - timedelta(days=1), 8000 if high else 3000)
        sleep(db, night, 480 if high else 400)
    assert "activity_sleep" not in ids(db)


# 2 ------------------------------------------------------------------------
@pytest.mark.parametrize("cur,expect", [(62, True), (63.5, False)])
def test_rhr_trend_down_wording(db, cur, expect):
    for i in range(10):
        rhr(db, D("2026-10-10") + timedelta(days=i), 65)
        # alternate to get non-integer means with integer bpm
        v = cur if cur == int(cur) else (63 if i % 2 else 64)
        rhr(db, D("2026-11-10") + timedelta(days=i), int(v))
    got = ids(db)
    assert ("rhr_trend" in got) is expect
    if expect:
        s = got["rhr_trend"]["sentence"]
        assert "3 bpm" in s and "usually goes with improving fitness" in s


def test_rhr_trend_up_is_neutral(db):
    for i in range(10):
        rhr(db, D("2026-10-10") + timedelta(days=i), 60)
        rhr(db, D("2026-11-10") + timedelta(days=i), 63)
    s = ids(db)["rhr_trend"]["sentence"]
    assert "up 3 bpm" in s and "fitness" not in s


# 3 ------------------------------------------------------------------------
@pytest.mark.parametrize("last,expect", [((65, 65, 65), True), ((65, 64, 65), False)])
def test_rhr_elevated(db, last, expect):
    for i in range(25):
        rhr(db, D("2026-11-01") + timedelta(days=i), 60)
    for i, v in enumerate(last):
        rhr(db, D("2026-11-26") + timedelta(days=i), v)
    got = ids(db)
    assert ("rhr_elevated" in got) is expect
    if expect:
        assert "often happens with illness, stress or poor sleep" in got["rhr_elevated"]["sentence"]


# 4 ------------------------------------------------------------------------
def _weeks(db, n_weeks, weekend_total, today):
    end = D(today)
    for i in range(n_weeks * 7):
        day = end - timedelta(days=i)
        if day.weekday() < 5:
            db.store(ParsedRows(activity=[(ts(day, 8, 30), 5000, 0, 0), (ts(day, 18, 30), 10000, 0, 0)]))
        else:
            morning = weekend_total - 2000
            db.store(ParsedRows(activity=[(ts(day, 8, 30), morning, 0, 0),
                                          (ts(day, 18, 30), weekend_total, 0, 0)]))


@pytest.mark.parametrize("weekend,expect", [(8000, True), (8500, False)])
def test_weekday_weekend(db, weekend, expect):
    _weeks(db, 4, weekend, "2026-11-29")
    got = ids(db, today="2026-11-29")
    assert ("weekday_weekend" in got) is expect
    if expect:
        s = got["weekday_weekend"]["sentence"]
        assert "25% more on weekdays" in s and "6–9 pm" in s


def test_weekday_weekend_needs_4_weeks(db):
    _weeks(db, 3, 6000, "2026-11-29")
    assert "weekday_weekend" not in ids(db, today="2026-11-29")


# 5 ------------------------------------------------------------------------
@pytest.mark.parametrize("early_deep,expect", [(75, True), (69, False)])
def test_late_pc_vs_deep(db, early_deep, expect):
    for i in range(12):
        night = D("2026-11-10") + timedelta(days=i)
        late = i % 2 == 0
        sleep(db, night, 420, deep_min=60 if late else early_deep)
        db.set_pc_activity(night.isoformat(),
                           ts(night, 0, 30) if late else ts(night - timedelta(days=1), 22, 0))
    got = ids(db)
    assert ("late_pc_deep" in got) is expect
    if expect:
        assert "15 min less deep sleep" in got["late_pc_deep"]["sentence"]


# 6 ------------------------------------------------------------------------
@pytest.mark.parametrize("late_start,expect", [((0, 30), True), ((0, 0), False)])
def test_bedtime_spread(db, late_start, expect):
    for i in range(10):
        night = D("2026-11-10") + timedelta(days=i)
        h, m = (22, 0) if i % 2 == 0 else late_start
        sleep(db, night, 420, start_h=h, start_m=m)
    got = ids(db)
    assert ("bedtime_spread" in got) is expect
    if expect:
        assert "about 75 min" in got["bedtime_spread"]["sentence"]


# 7 ------------------------------------------------------------------------
@pytest.mark.parametrize("cur,expect", [(5600, True), (5400, False)])
def test_biggest_change(db, cur, expect):
    for i in range(10):
        steps(db, D("2026-10-10") + timedelta(days=i), 5000)
        steps(db, D("2026-11-10") + timedelta(days=i), cur)
    got = ids(db)
    assert ("biggest_change" in got) is expect
    if expect:
        s = got["biggest_change"]["sentence"]
        assert "steps" in s and "12%" in s


def test_biggest_change_none_for_all(db):
    for i in range(10):
        steps(db, D("2026-10-10") + timedelta(days=i), 5000)
        steps(db, D("2026-11-10") + timedelta(days=i), 9000)
    assert "biggest_change" not in ids(db, range_="all")


# --------------------------------------------------------------------------
def test_empty_db_returns_nothing(db):
    for r in ("4w", "3m", "1y", "all"):
        assert insights(db, r, TODAY) == []


def test_naps_ignored(db):
    for i in range(10):
        night = D("2026-11-10") + timedelta(days=i)
        high = i % 2 == 0
        steps(db, night - timedelta(days=1), 8000 if high else 3000)
        sleep(db, night, 420)                       # same night sleep, same bedtime
        if high:                                    # a long nap only on high-step days
            sleep(db, night, 90, start_h=13)
    got = ids(db)
    assert "activity_sleep" not in got
    assert "bedtime_spread" not in got


def test_shape(db):
    for i in range(10):
        steps(db, D("2026-10-10") + timedelta(days=i), 5000)
        steps(db, D("2026-11-10") + timedelta(days=i), 7000)
    (item,) = insights(db, "4w", TODAY)
    assert set(item) == {"id", "sentence", "detail", "evidence"}
    assert isinstance(item["evidence"], dict)


def test_weekday_weekend_ignores_todays_partial_day(db):
    # 17.6% gap: under the 20% bar. Today's early-morning 100 steps must not tip it over.
    _weeks(db, 4, 8500, "2026-11-28")
    steps(db, D("2026-11-29"), 100, hour=7)
    assert "weekday_weekend" not in ids(db, today="2026-11-29")
