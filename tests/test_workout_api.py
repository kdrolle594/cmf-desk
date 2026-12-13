import asyncio
import os
import tempfile
from pathlib import Path

os.environ.setdefault("CMFDESK_DB", str(Path(tempfile.mkdtemp()) / "health.db"))
os.environ["CMFDESK_WORKOUT_DB"] = str(Path(tempfile.mkdtemp()) / "workouts.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import server  # noqa: E402
from backend.workouts import SetStore, Workout  # noqa: E402
from tests.test_reps import curl_trace  # noqa: E402

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def c():
    return TestClient(server.app, base_url=BASE)


@pytest.fixture
def w(monkeypatch, tmp_path):
    """A connected watch, a fresh set store, and a poller that only records start/stop."""
    rec = {"notify": [], "poll": [], "shell": []}

    async def notify(title, body, *a, **k):
        rec["notify"].append((title, body))

    async def shell_query(cmd, timeout=2.0):
        rec["shell"].append(cmd)
        return "GETGSENSOR:10,-20,1000,OK"

    async def stop():
        rec["poll"].append("stop")

    monkeypatch.setattr(server.watch, "state", "connected")
    monkeypatch.setattr(server.watch, "notify", notify)
    monkeypatch.setattr(server.watch, "shell_query", shell_query)
    monkeypatch.setattr(server, "workout", Workout(SetStore(tmp_path / "w.db")))
    monkeypatch.setattr(server.gpoll, "start", lambda: rec["poll"].append("start"))
    monkeypatch.setattr(server.gpoll, "stop", stop)
    monkeypatch.setattr(server, "clients", set())
    monkeypatch.setattr(server, "rest_task", None)
    return rec


def test_start_needs_the_watch(c, monkeypatch):
    monkeypatch.setattr(server.watch, "state", "disconnected")
    r = c.post("/api/workout/start", json={})
    assert r.status_code == 409


def test_no_poll_without_set(c, w):
    assert c.get("/api/workout").json()["active"] is False
    assert w["poll"] == []


def test_one_set_workout_ends_at_target(c, w):
    r = c.post("/api/workout/start", json={"target": 3})
    assert r.status_code == 200 and r.json()["active"] and r.json()["target"] == 3
    assert r.json()["set_no"] == 1 and r.json()["sets"] == 1
    assert w["poll"] == ["start"]
    assert c.post("/api/workout/start", json={}).status_code == 409
    for _ in range(3):
        c.post("/api/workout/adjust", json={"delta": 1})
    assert w["notify"] == [("CMF Desk", "Workout done: 3 curls")]
    assert w["poll"] == ["start", "stop"]
    r = c.get("/api/workout").json()
    assert r["phase"] == "idle" and [s["reps"] for s in r["history"]] == [3]
    assert c.get("/api/status").json()["workout"]["active"] is False
    assert c.post("/api/workout/stop").json()["saved"] is None


def test_stop_saves_the_counting_set(c, w):
    c.post("/api/workout/start", json={"sets": 3, "weight": 25, "unit": "lb", "rest_s": 60})
    c.post("/api/workout/adjust", json={"delta": 1})
    r = c.post("/api/workout/stop").json()
    assert r["saved"]["reps"] == 1 and r["saved"]["weight"] == 25 and r["phase"] == "idle"
    assert w["notify"] == [("CMF Desk", "Workout done: 1 curl")]


def test_plan_is_checked(c, w):
    assert c.post("/api/workout/start", json={"sets": 0}).status_code == 422
    assert c.post("/api/workout/start", json={"unit": "stone"}).status_code == 422
    assert c.post("/api/workout/start", json={"rest_s": 5000}).status_code == 422


def test_finish_then_next_skips_rest(c, w):
    c.post("/api/workout/start", json={"sets": 2, "rest_s": 600})
    assert c.post("/api/workout/next").status_code == 409        # not resting yet
    c.post("/api/workout/adjust", json={"delta": 1})
    r = c.post("/api/workout/finish").json()
    assert r["phase"] == "resting" and r["saved"]["set_no"] == 1 and r["rest_left"] > 590
    assert w["notify"] == [("CMF Desk", "Set 1 done: 1 curl")]
    assert c.post("/api/workout/finish").status_code == 409      # nothing counting
    r = c.post("/api/workout/next").json()
    assert r["phase"] == "lifting" and r["set_no"] == 2 and w["poll"][-1] == "start"
    c.post("/api/workout/stop")


def test_weight_change(c, w):
    assert c.post("/api/workout/weight", json={"weight": 30}).status_code == 409
    c.post("/api/workout/start", json={"weight": 25})
    assert c.post("/api/workout/weight", json={"weight": 30}).json()["weight"] == 30
    c.post("/api/workout/stop")


def test_adjust_needs_a_set_and_one_step(c, w):
    assert c.post("/api/workout/adjust", json={"delta": 1}).status_code == 409
    c.post("/api/workout/start", json={})
    assert c.post("/api/workout/adjust", json={"delta": 5}).status_code == 422
    c.post("/api/workout/stop")


def test_readings_count_reps_and_finish_at_target(w):
    server.workout.start(target=5)

    async def feed():
        for t, x, y, z in curl_trace(5):
            await server.handle_gsensor((t, x, y, z))

    asyncio.run(feed())
    assert server.workout.state()["done_reps"] == 5 and server.workout.phase == "idle"
    assert w["notify"] == [("CMF Desk", "Workout done: 5 curls")]


def test_rest_runs_out_and_next_set_starts(w, monkeypatch):
    events = []

    async def record(e):
        events.append(e)

    monkeypatch.setattr(server, "broadcast", record)
    monkeypatch.setattr(server, "READY_S", 0)

    async def flow():
        server.workout.start(target=2, sets=2, weight=20, rest_s=1)
        for _ in range(2):
            server.workout.adjust(1)
        await server._check_target()
        assert server.workout.phase == "resting"
        await server.rest_task
        assert server.workout.phase == "lifting" and server.workout.set_no == 2
        for _ in range(2):
            server.workout.adjust(1)
        await server._check_target()

    asyncio.run(flow())
    cues = [(e["cue"], e["text"]) for e in events if e["type"] == "workout_cue"]
    assert cues == [
        ("set_done", "Set 1 done. 2 curls at 20 pounds each. Rest 1 second."),
        ("rest_over", "Rest over. Arm down for set 2 of 2."),
        ("go", "Go."),
        ("workout_done", "Set 2 done. 2 curls. Workout done. 2 sets, 4 curls."),
    ]
    assert w["notify"] == [("CMF Desk", "Set 1 done: 2 curls"), ("CMF Desk", "Set 2 of 2: go"),
                           ("CMF Desk", "Workout done: 4 curls")]
    assert w["poll"] == ["stop", "start", "stop"]


def test_gsensor_probe_endpoint(c, w):
    r = c.get("/api/gsensor").json()
    assert r["raw"] == "GETGSENSOR:10,-20,1000,OK" and r["parsed"] == [10.0, -20.0, 1000.0]
    assert w["shell"] == ["GETGSENSOR"]


def test_gsensor_probe_offline(c, monkeypatch):
    monkeypatch.setattr(server.watch, "state", "disconnected")
    assert c.get("/api/gsensor").status_code == 409


def test_workout_events_not_replayed(w):
    server.event_log.clear()
    asyncio.run(server.broadcast_workout())
    asyncio.run(server.cue("set_done", "Set 1 done."))
    assert server.event_log == []
