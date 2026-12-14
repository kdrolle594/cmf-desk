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


def test_schema_and_sync_bookkeeping(db):
    assert not db.has_syncs() and db.last_sync() is None
    sid = db.start_sync()
    db.add_raw(sid, 0x56, 1, b"\x01\x02")
    assert db.has_syncs()
    db.finish_sync(sid, "ok", 123, {"activity": 2})
    assert db.last_sync() is not None
    assert db._q("PRAGMA journal_mode")[0][0] == "wal"
    assert db._q("SELECT value FROM meta WHERE key='schema_version'")[0][0] == "3"


def test_store_dedupes(db):
    rows = ParsedRows(heart_rate=[(1000, 70)])
    db.store(rows)
    db.store(ParsedRows(heart_rate=[(1000, 70)]))
    assert db._q("SELECT COUNT(*) FROM heart_rate")[0][0] == 1


def test_sleep_merge_never_deletes(db):
    s = ts(2026, 11, 26, 23)
    a, b, c = s + 600, s + 1200, s + 1800
    db.store(ParsedRows(sleep_sessions=[(s, s + 1800, b"m" * 10)],
                        sleep_stages=[(s, a, 600, 2), (s, b, 600, 1)]))
    db.store(ParsedRows(sleep_sessions=[(s, s + 3000, b"m" * 10)],
                        sleep_stages=[(s, c, 600, 3)]))
    n = db.night("2026-11-27")
    assert [x[0] for x in n["stages"]] == [a, b, c]
    assert n["wake"] == s + 3000
    assert n["start"] == s


def test_sleep_newer_snapshot_wins_inside_its_span(db):
    # The watch revises a night between snapshots: a stage it later merged away must not
    # linger and double-count (seen in the real first sync: +180 s light sleep).
    s = ts(2026, 11, 26, 23)
    db.store(ParsedRows(sleep_sessions=[(s, s + 1800, b"m" * 10)],
                        sleep_stages=[(s, s, 1140, 1), (s, s + 1140, 180, 2), (s, s + 1320, 480, 2)]))
    db.store(ParsedRows(sleep_sessions=[(s, s + 1800, b"m" * 10)],
                        sleep_stages=[(s, s, 1200, 1), (s, s + 1320, 480, 2)]))
    n = db.night("2026-11-27")
    assert [x[0] for x in n["stages"]] == [s, s + 1320]
    assert n["totals"][1] == 1200 and n["totals"][2] == 480


def test_hourly_steps_use_local_day(db):
    db.store(ParsedRows(activity=[
        (ts(2026, 11, 26, 23, 30), 900, 700, 50),
        (ts(2026, 11, 27, 0, 30), 40, 30, 2000),
    ]))
    assert db.days() == ["2026-11-26", "2026-11-27"]
    d26, d27 = db.day("2026-11-26"), db.day("2026-11-27")
    assert d26["hourly"][23] == 900 and d26["steps"] == 900
    assert d27["hourly"][0] == 40 and d27["steps"] == 40
    assert d26["km"] == 0.7 and d26["kcal"] == 50


def test_hourly_steps_never_negative(db):
    db.store(ParsedRows(activity=[
        (ts(2026, 11, 27, 9), 500, 0, 0),
        (ts(2026, 11, 27, 10), 300, 0, 0),
        (ts(2026, 11, 27, 11), 400, 0, 0),
    ]))
    h = db.day("2026-11-27")["hourly"]
    assert (h[8], h[9], h[10]) == (500, 0, 100)   # each snapshot closes the hour before it
    assert len(h) == 24


def test_day_empty_and_vitals(db):
    d = db.day("2026-11-27")
    assert d["steps"] == 0 and d["last_ts"] is None and d["resting_hr"] is None
    db.store(ParsedRows(resting_hr=[(ts(2026, 11, 27, 6), 58)],
                        spo2=[(ts(2026, 11, 27, 7), 96), (ts(2026, 11, 27, 8), 98)]))
    d = db.day("2026-11-27")
    assert d["resting_hr"] == 58 and d["spo2"] == 97


def test_night_window(db):
    s_nap_prev = ts(2026, 11, 26, 19, 59)
    s1 = ts(2026, 11, 26, 20, 0)
    s2 = ts(2026, 11, 27, 3, 0)
    s_nap = ts(2026, 11, 27, 13, 0)
    db.store(ParsedRows(
        sleep_sessions=[(x, x + 3600, b"") for x in (s_nap_prev, s1, s2, s_nap)],
        sleep_stages=[(s_nap_prev, s_nap_prev, 600, 1), (s1, s1, 600, 1),
                      (s2, s2, 300, 2), (s_nap, s_nap, 900, 3)]))
    n = db.night("2026-11-27")
    assert [x["start"] for x in n["sessions"]] == [s1, s2]
    assert n["totals"][1] == 600 and n["totals"][2] == 300 and n["totals"][3] == 0
    assert n["start"] == s1 and n["wake"] == s2 + 3600
    assert [x["start"] for x in n["naps"]] == [s_nap]
    assert db.night("2026-11-30") is None
    # the nap at 19:59 on the 26th belongs to the 26th's naps, not a night
    assert [x["start"] for x in db.night("2026-11-26")["naps"]] == [s_nap_prev]


def test_compare(db):
    acts = []
    for day in range(1, 6):  # 5 days with 100*day steps at 09:00
        acts.append((ts(2026, 11, day, 9), 100 * day, 0, 0))
    db.store(ParsedRows(activity=acts))
    assert db.compare("2026-11-05", "yesterday")[8] == 400
    assert db.compare("2026-11-05", "2026-11-02")[8] == 200
    assert db.compare("2026-11-06", "average")[8] == 300  # mean of 100..500
    assert db.compare("2026-11-06", "average")[0] == 0
    with pytest.raises(ValueError):
        db.compare("2026-11-06", "bogus")


def test_compare_average_ignores_days_without_data(db):
    db.store(ParsedRows(activity=[(ts(2026, 11, 1, 9), 100, 0, 0),
                                  (ts(2026, 11, 3, 9), 300, 0, 0)]))
    assert db.compare("2026-11-10", "average")[8] == 200


def _fill(db, days, today=(2026, 11, 27)):
    base = datetime(*today)
    acts, rhr = [], []
    for i in range(days):
        d = base - timedelta(days=i)
        acts.append((ts(d.year, d.month, d.day, 12), 1000 + i, 0, 0))
        rhr.append((ts(d.year, d.month, d.day, 6), 60 + (i % 2)))
    db.store(ParsedRows(activity=acts, resting_hr=rhr))


def test_trends_change_vs_previous(db):
    _fill(db, 56)
    t = db.trends("4w", "2026-11-27")
    assert set(t) == {"steps", "sleep_min", "resting_hr", "spo2", "stress", "deep_min"}
    st = t["steps"]
    assert len(st["daily"]) == 28
    assert st["daily"][0][0] == "2026-10-31" and st["daily"][-1][0] == "2026-11-27"
    assert st["avg"] == pytest.approx(1000 + 14)       # today (i=0) is a partial day
    assert st["prev_avg"] == pytest.approx(1000 + 41.5)
    assert st["change"] == pytest.approx((1014 - 1041.5) / 1041.5)
    assert all(isinstance(w[0], str) for w in st["weekly"]) and st["weekly"]
    assert t["sleep_min"]["avg"] is None and t["sleep_min"]["change"] is None


def test_trends_no_previous_period(db):
    _fill(db, 56)
    t = db.trends("all", "2026-11-27")["steps"]
    assert t["avg"] is not None and t["prev_avg"] is None and t["change"] is None
    _fill(HealthDB(db.path.parent / "other.db", tz=TZ), 10)
    t4 = db.trends("4w", "2026-11-27")["steps"]
    assert t4["prev_avg"] is not None
    # previous window empty
    d2 = HealthDB(db.path.parent / "third.db", tz=TZ)
    _fill(d2, 10)
    r = d2.trends("4w", "2026-11-27")["steps"]
    assert r["avg"] is not None and r["prev_avg"] is None and r["change"] is None


def test_trends_sleep_uses_nights_only(db):
    s = ts(2026, 11, 26, 23)
    nap = ts(2026, 11, 26, 14)
    db.store(ParsedRows(
        sleep_sessions=[(s, s + 100, b""), (nap, nap + 100, b"")],
        sleep_stages=[(s, s, 3600, 1), (s, s + 3600, 1800, 2), (s, s + 5400, 600, 4),
                      (nap, nap, 7200, 2)]))
    t = db.trends("4w", "2026-11-27")
    assert t["sleep_min"]["daily"] == [("2026-11-27", 90.0)]  # awake and naps excluded
    assert t["deep_min"]["daily"] == [("2026-11-27", 60.0)]


def test_trends_bad_input(db):
    with pytest.raises(ValueError):
        db.trends("2w", "2026-11-27")
    with pytest.raises(ValueError):
        db.trends("4w", "27/11/2026")
    with pytest.raises(ValueError):
        db.day("nope")


def test_pc_activity(db):
    db.set_pc_activity("2026-11-26", 111)
    db.set_pc_activity("2026-11-26", 222)
    db.set_pc_activity("2026-11-27", 333)
    assert db.pc_activity() == {"2026-11-26": 222, "2026-11-27": 333}


def test_end_of_day_record_ignored(tmp_path):
    # The watch stamps a record at 23:59:55 every day whose steps/distance are a stale constant
    # (3694 / 2613 on four different days of real data). It must not count.
    d = HealthDB(tmp_path / "eod.db", tz=TZ)
    d.store(ParsedRows(activity=[
        (ts(2026, 11, 28, 22), 1549, 387, 100000),
        (ts(2026, 11, 28, 23), 1560, 387, 100000),
        (ts(2026, 11, 28, 23, 59) + 55, 3694, 2613, 590221),
    ]))
    day = d.day("2026-11-28")
    assert day["steps"] == 1560 and sum(day["hourly"]) == 1560 and day["km"] == 0.39
    d.close()


def _old_db(path, version, activity):
    """A database as an older build left it: 4-column activity table, no workout tables."""
    import sqlite3
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE raw_packet(id INTEGER PRIMARY KEY AUTOINCREMENT, sync_id INTEGER,
          received_at REAL, cmd1 INTEGER, cmd2 INTEGER, payload BLOB);
        CREATE TABLE activity(ts INTEGER PRIMARY KEY, steps INTEGER, distance_m INTEGER,
          calories INTEGER);""")
    c.execute("INSERT INTO meta VALUES('schema_version', ?)", (version,))
    c.executemany("INSERT INTO activity VALUES(?,?,?,?)", activity)
    return c


def test_end_of_day_record_removed_on_open(tmp_path):
    p = tmp_path / "old.db"
    eod = ts(2026, 11, 26, 23, 59) + 55
    c = _old_db(p, "1", [(eod, 3694, 2613, 1)])
    c.commit(); c.close()
    d = HealthDB(p, tz=TZ)
    assert d._q("SELECT COUNT(*) FROM activity")[0][0] == 0
    assert d.get_meta("schema_version") == "3"
    d.close()


def test_upgrade_to_3_reparses_kept_packets(tmp_path):
    from tests.test_healthparse import ACT_REC, ACTIVE_DAY, WORKOUT
    p = tmp_path / "old.db"
    t = int.from_bytes(ACT_REC[:4], "little")
    c = _old_db(p, "2", [(t, 6233, 4088, (50 << 16) | 200), (t - 3600, 10, 5, (7 << 16) | 9)])
    c.executemany("INSERT INTO raw_packet(cmd1, cmd2, payload) VALUES(?,?,?)",
                  [(0x56, 1, ACT_REC), (0x160, 1, WORKOUT), (0x155, 1, ACTIVE_DAY)])
    c.commit(); c.close()
    d = HealthDB(p, tz=TZ)
    assert d.get_meta("schema_version") == "3"
    rows = dict((r[0], r[1:]) for r in d._q("SELECT * FROM activity"))
    assert rows[t] == (6233, 4088, 200, 50, 2, 689)
    assert rows[t - 3600] == (10, 5, 9, 7, None, None)   # no raw packet: split, nothing lost
    assert d._q("SELECT steps, load FROM workout") == [(929, 15)]
    assert d._q("SELECT total, high_min FROM active_score") == [(62, 23)]
    d.close()
    assert HealthDB(p, tz=TZ)._q("SELECT COUNT(*) FROM workout") == [(1,)]   # no second pass


def test_hourly_bucket_is_the_hour_before_the_snapshot(db):
    # Activity records are running totals taken on the hour: the 09:00 record counts
    # the steps walked from 08:00 to 09:00.
    db.store(ParsedRows(activity=[
        (ts(2026, 11, 27, 1), 0, 0, 0),
        (ts(2026, 11, 27, 8), 981, 0, 0),
        (ts(2026, 11, 27, 9), 1810, 0, 0),
    ]))
    h = db.day("2026-11-27")["hourly"]
    assert h[7] == 981 and h[8] == 829 and h[9] == 0


def test_older_sleep_snapshot_does_not_replace_newer(db):
    s = ts(2026, 11, 26, 23)
    newer = ParsedRows(sleep_sessions=[(s, s + 2400, b"n" * 10)],
                       sleep_stages=[(s, s, 2400, 2)])
    older = ParsedRows(sleep_sessions=[(s, s + 1800, b"o" * 10)],
                       sleep_stages=[(s, s, 1200, 2), (s, s + 1200, 600, 1)])
    db.store(newer)
    db.store(older)      # re-sent after the newer one
    n = db.night("2026-11-27")
    assert n["stages"] == [(s, 2400, 2)]
    assert n["wake"] == s + 2400


def test_day_has_exercise_stand_and_total_kcal(db):
    db.store(ParsedRows(activity=[(ts(2026, 11, 27, 9), 4470, 1833, 313, 11, 3, 900),
                                  (ts(2026, 11, 27, 23), 5000, 2000, 340, 12, 6, 1900)]))
    d = db.day("2026-11-27")
    assert (d["kcal"], d["exercise_min"], d["stand_h"], d["total_kcal"]) == (340, 12, 6, 1900)


def test_nights_lists_sleep_nights_without_activity(db):
    s, nap = ts(2026, 11, 26, 23), ts(2026, 11, 27, 14)
    db.store(ParsedRows(sleep_sessions=[(s, s + 100, b""), (nap, nap + 100, b"")]))
    assert db.nights() == ["2026-11-27"]
    assert db.days() == []


def _night(db, start):
    db.store(ParsedRows(sleep_sessions=[(start, start + 3600, b"")],
                        sleep_stages=[(start, start, 3600, 2)]))


def test_trends_window_edges_for_sleep(db):
    _night(db, ts(2026, 11, 27, 21))   # tonight: belongs to 11-28, after "today"
    _night(db, ts(2026, 10, 2, 23))    # night of 10-03, first day of the previous 4w window
    t = db.trends("4w", "2026-11-27")["sleep_min"]
    assert t["daily"] == []
    assert t["prev_avg"] == 60.0


def test_trends_steps_average_leaves_out_today(db):
    db.store(ParsedRows(activity=[(ts(2026, 11, 26, 20), 8000, 0, 0),
                                  (ts(2026, 11, 27, 9), 500, 0, 0)]))
    st = db.trends("4w", "2026-11-27")["steps"]
    assert st["daily"][-1] == ("2026-11-27", 500.0)   # still drawn
    assert st["avg"] == 8000.0                        # but today's partial day isn't averaged


def test_trends_change_needs_5_days_in_previous_period(db):
    _fill(db, 32)          # previous 4w window has only 4 days
    st = db.trends("4w", "2026-11-27")["steps"]
    assert st["prev_avg"] is not None and st["change"] is None
    _fill(db, 33)
    assert db.trends("4w", "2026-11-27")["steps"]["change"] is not None


def _wk(start, sport=1, load=10, kcal=100, steps=1000, dist=800):
    return {"start": start, "end": start + 1800, "duration_s": 1800, "sport": sport, "avg_hr": 110,
            "kcal": kcal, "total_kcal": kcal + 30, "load": load, "steps": steps, "distance_m": dist,
            "pace_s_km": 900, "speed_m_h": 4000, "cadence": 100, "stride_cm": 70, "vo2max": None}


def test_workouts_period_filter_and_latest(db):
    db.store(ParsedRows(workouts=[_wk(ts(2026, 12, 7, 8)), _wk(ts(2026, 12, 9, 8), sport=5),
                                  _wk(ts(2026, 12, 10, 8), kcal=50), _wk(ts(2026, 11, 20, 8))]))
    w = db.workouts("w", "2026-12-10")          # Mon 12-07 .. Sun 12-13
    assert [x["start"] for x in w["workouts"]] == [ts(2026, 12, 10, 8), ts(2026, 12, 9, 8),
                                                   ts(2026, 12, 7, 8)]
    assert w["totals"] == {"sessions": 3, "kcal": 250, "duration_s": 5400, "distance_m": 2400}
    assert [s["name"] for s in w["sports"]] == ["Outdoor walk", "Outdoor cycling"]
    assert db.workouts("w", "2026-12-10", sport=5)["totals"]["sessions"] == 1
    assert db.workouts("m", "2026-11-05")["totals"]["sessions"] == 1
    assert db.latest_workout()["start"] == ts(2026, 12, 10, 8)
    assert db.latest_workout()["name"] == "Outdoor walk"


def test_active_score_week(db):
    eod = lambda d: ts(2026, 12, d, 23, 59) + 55
    db.store(ParsedRows(active_score=[(eod(4), 30, 10, 10, 10, 5, 5, 5), (eod(8), 62, 20, 20, 22, 60, 44, 23),
                                      (eod(9), 59, 14, 38, 7, 42, 87, 6), (eod(1), 99, 0, 0, 0, 0, 0, 0)]))
    a = db.active_score("2026-12-10")          # 12-04 .. 12-10
    assert a["score"] == 151 and a["goal"] == 100
    assert [x["total"] for x in a["days"]] == [30, None, None, None, 62, 59, None]
    assert a["latest"]["date"] == "2026-12-09" and a["latest"]["medium_min"] == 87
    assert db.active_score("2026-11-20")["has_data"] is False


def test_training_load_week_and_bands(db):
    db.store(ParsedRows(workouts=[_wk(ts(2026, 12, 9, 6), load=17), _wk(ts(2026, 12, 9, 7), load=29),
                                  _wk(ts(2026, 12, 10, 11), load=15), _wk(ts(2026, 12, 2, 9), load=99)]))
    t = db.training_load("2026-12-10")
    assert t["load"] == 61 and t["band"] == "Low" and t["workouts"] == 3
    assert t["days"][-2:] == [{"date": "2026-12-09", "load": 46}, {"date": "2026-12-10", "load": 15}]
    from backend.healthdb import load_band
    assert [load_band(x) for x in (149, 150, 299, 300, 800, 801)] == \
        ["Low", "Optimal", "Optimal", "High", "High", "Over"]
