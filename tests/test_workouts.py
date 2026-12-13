from datetime import date, datetime, timezone

from backend.workouts import SetStore, Workout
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
