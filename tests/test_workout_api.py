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
    return rec


def test_start_needs_the_watch(c, monkeypatch):
    monkeypatch.setattr(server.watch, "state", "disconnected")
    r = c.post("/api/workout/start", json={})
    assert r.status_code == 409


def test_no_poll_without_set(c, w):
    assert c.get("/api/workout").json()["active"] is False
    assert w["poll"] == []


def test_set_lifecycle(c, w):
    r = c.post("/api/workout/start", json={"target": 3})
    assert r.status_code == 200 and r.json()["active"] and r.json()["target"] == 3
    assert w["poll"] == ["start"]
    assert c.post("/api/workout/start", json={}).status_code == 409
    for _ in range(3):
        c.post("/api/workout/adjust", json={"delta": 1})
    assert w["notify"] == [("CMF Desk", "3 curls done")]
    r = c.post("/api/workout/stop").json()
    assert w["poll"] == ["start", "stop"]
    assert r["active"] is False and r["saved"]["reps"] == 3 and [s["reps"] for s in r["sets"]] == [3]
    assert c.get("/api/status").json()["workout"]["active"] is False


def test_adjust_needs_a_set_and_one_step(c, w):
    assert c.post("/api/workout/adjust", json={"delta": 1}).status_code == 409
    c.post("/api/workout/start", json={})
    assert c.post("/api/workout/adjust", json={"delta": 5}).status_code == 422


def test_readings_count_reps_and_buzz_at_target(w):
    server.workout.start(target=5)

    async def feed():
        for t, x, y, z in curl_trace(5):
            await server.handle_gsensor((t, x, y, z))

    asyncio.run(feed())
    assert server.workout.reps == 5
    assert w["notify"] == [("CMF Desk", "5 curls done")]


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
    assert server.event_log == []
