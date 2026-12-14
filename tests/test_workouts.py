from datetime import date, datetime, timezone

import sqlite3

from backend.workouts import SetStore, Workout, set_done_text, workout_done_text
from tests.test_reps import curl_trace

UTC = timezone.utc


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make(tmp_path, t0=datetime(2026, 12, 13, 18, 0, tzinfo=UTC).timestamp()):
    clock = Clock(t0)
    return Workout(SetStore(tmp_path / "w.db", tz=UTC), clock=clock), clock


def run_set(w, trace):
    reps = 0
    for s in trace:
        reps += w.feed(*s)
    return reps


def test_set_counts_and_saves(tmp_path):
    w, clock = make(tmp_path)
    w.start(target=10)
    assert w.state()["calibrating"] is True
    assert run_set(w, curl_trace(10)) == 10
    assert w.reps == 10 and w.state()["calibrating"] is False
    clock.t += 40
    row = w.stop()
    assert row["reps"] == 10 and row["duration_s"] == 40 and row["target"] == 10
    assert [s["reps"] for s in w.store.day(date(2026, 12, 13))] == [10]
    assert w.store.day(date(2026, 12, 14)) == []


def test_readings_ignored_without_a_set(tmp_path):
    w, _ = make(tmp_path)
    assert run_set(w, curl_trace(5)) == 0
    assert w.reps == 0 and w.stop() is None


def test_adjust_and_floor(tmp_path):
    w, _ = make(tmp_path)
    w.start()
    w.adjust(-1)
    assert w.reps == 0
    w.adjust(1); w.adjust(1)
    assert w.reps == 2
    w.adjust(-1)
    assert w.reps == 1


def test_target_fires_once(tmp_path):
    w, _ = make(tmp_path)
    w.start(target=2)
    w.adjust(1)
    assert w.reached_target() is False
    w.adjust(1)
    assert w.reached_target() is True
    w.adjust(1)
    assert w.reached_target() is False


def test_empty_set_not_saved(tmp_path):
    w, _ = make(tmp_path)
    w.start()
    assert w.stop() is None
    assert w.store.day(date(2026, 12, 13)) == []


def test_plan_of_sets_with_rest(tmp_path):
    w, clock = make(tmp_path)
    w.start(target=3, sets=2, weight=25, unit="lb", rest_s=60)
    st = w.state()
    assert st["phase"] == "lifting" and st["set_no"] == 1 and st["sets"] == 2 and st["weight"] == 25
    assert run_set(w, curl_trace(3)) == 3 and w.reached_target()
    row, nxt = w.finish_set()
    assert nxt == "rest" and row["set_no"] == 1 and row["weight"] == 25 and row["unit"] == "lb"
    assert w.state()["phase"] == "resting" and w.state()["next_set"] == 2
    assert w.state()["rest_left"] == 60 and w.reps == 0
    clock.t += 45
    assert w.state()["rest_left"] == 15
    assert run_set(w, curl_trace(2)) == 0          # readings during rest don't count
    w.begin_set()
    assert w.state()["set_no"] == 2 and w.state()["rest_left"] is None
    run_set(w, curl_trace(3))
    row, nxt = w.finish_set()
    assert nxt == "done" and row["set_no"] == 2 and w.state()["phase"] == "idle"
    rows = w.store.day(date(2026, 12, 13))
    assert [(r["set_no"], r["reps"]) for r in rows] == [(1, 3), (2, 3)]
    assert rows[0]["session"] == rows[1]["session"]
    assert w.state()["done_reps"] == 6


def test_empty_set_repeats_the_same_set_number(tmp_path):
    w, _ = make(tmp_path)
    w.start(target=5, sets=3, rest_s=60)
    row, nxt = w.finish_set()
    assert row is None and nxt == "rest"
    st = w.state()
    assert st["rest_left"] is None and st["next_set"] == 1   # no timer, waits for Start next set
    w.begin_set()
    assert w.state()["set_no"] == 1


def test_no_rest_waits_for_next(tmp_path):
    w, _ = make(tmp_path)
    w.start(sets=2, rest_s=0)
    w.adjust(1)
    _, nxt = w.finish_set()
    assert nxt == "rest" and w.state()["rest_left"] is None and w.state()["next_set"] == 2


def test_stop_ends_workout_mid_rest(tmp_path):
    w, _ = make(tmp_path)
    w.start(target=1, sets=3, rest_s=30)
    w.adjust(1)
    w.finish_set()
    assert w.stop() is None and w.state()["phase"] == "idle"
    assert len(w.store.day(date(2026, 12, 13))) == 1


def test_weight_change_applies_to_next_set(tmp_path):
    w, _ = make(tmp_path)
    w.start(target=1, sets=2, weight=20, unit="kg", rest_s=30)
    w.adjust(1)
    w.finish_set()
    w.set_weight(22.5)
    w.begin_set()
    w.adjust(1)
    w.finish_set()
    assert [r["weight"] for r in w.store.day(date(2026, 12, 13))] == [20, 22.5]


def test_old_database_gets_new_columns(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "w.db"))
    conn.executescript("CREATE TABLE rep_set(id INTEGER PRIMARY KEY AUTOINCREMENT, exercise TEXT,"
                       " source TEXT, reps INTEGER, started_ts REAL, duration_s REAL, target INTEGER);"
                       "INSERT INTO rep_set(exercise, source, reps, started_ts, duration_s, target)"
                       f" VALUES('curl', 'watch', 8, {datetime(2026, 12, 13, 9, tzinfo=UTC).timestamp()}, 30, NULL);")
    conn.commit(); conn.close()
    store = SetStore(tmp_path / "w.db", tz=UTC)
    rows = store.day(date(2026, 12, 13))
    assert rows[0]["reps"] == 8 and rows[0]["weight"] is None and rows[0]["set_no"] is None


def test_spoken_cues():
    row = {"set_no": 1, "reps": 12, "exercise": "curl", "weight": 25.0}
    assert set_done_text(row, 3, 60, "lb") == "Set 1 done. 12 curls at 25 pounds each. Rest 60 seconds."
    assert set_done_text(row, 3, 120, "lb").endswith("Rest 2 minutes.")
    assert set_done_text(row, 3, 90, "lb").endswith("Rest 90 seconds.")
    assert set_done_text({**row, "weight": None}, 3, 0, "kg") == \
        "Set 1 done. 12 curls. Start the next set when you're ready."
    rows = [row, {**row, "set_no": 2, "reps": 10}]
    assert workout_done_text(rows, rows[-1]) == "Set 2 done. 10 curls. Workout done. 2 sets, 22 curls."
    assert workout_done_text(rows[:1], None) == "Workout done. 1 set, 12 curls."
    assert set_done_text({**row, "reps": 1}, 2, 1, "lb") == "Set 1 done. 1 curl at 25 pounds each. Rest 1 second."


def test_each_set_is_recorded(tmp_path):
    w = Workout(SetStore(tmp_path / "w.db"), trace_dir=tmp_path / "logs")
    w.start(target=3, sets=2, rest_s=0)
    run_set(w, curl_trace(3))
    w.finish_set()
    w.begin_set()
    run_set(w, curl_trace(1)[:4])       # a set with no reps is recorded too
    w.adjust(0)
    w.stop()
    logs = sorted((tmp_path / "logs").glob("curls-*.log"))
    assert [p.name.endswith(f"set{n}.log") for n, p in zip((1, 2), logs)] == [True, True]
    lines = logs[0].read_text().splitlines()
    assert lines[0].startswith("# t_s") and lines[-1].split()[-1] == "3"
