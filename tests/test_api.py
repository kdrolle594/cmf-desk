import os
import tempfile
from pathlib import Path

os.environ["CMFDESK_DB"] = str(Path(tempfile.mkdtemp()) / "health.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import server  # noqa: E402

BASE = "http://127.0.0.1:8765"


@pytest.fixture
def c():
    # (TestClient websockets ignore base_url and send Host: testserver, so tests set Host.)
    # No `with`: the lifespan (BLE reconnect, log import) does not run; the watch stays offline.
    return TestClient(server.app, base_url=BASE)


def test_db_path_from_env():
    assert str(server.DB_PATH) == os.environ["CMFDESK_DB"]


def test_day_empty_200(c):
    r = c.get("/api/health/day", params={"date": "2026-11-26"})
    assert r.status_code == 200
    body = r.json()
    assert body["steps"] == 0 and body["hourly"] == [0] * 24 and body["last_ts"] is None


def test_days_and_compare(c):
    assert c.get("/api/health/days").json() == []
    r = c.get("/api/health/compare", params={"date": "2026-11-26", "with": "average"})
    assert r.status_code == 200 and r.json() == [0] * 24


@pytest.mark.parametrize("path,params", [
    ("/api/health/trends", {"range": "2w"}),
    ("/api/health/insights", {"range": "week"}),
    ("/api/health/day", {"date": "26-11-2026"}),
    ("/api/health/day", {}),
    ("/api/health/sleep", {"date": "2026-13-01"}),
    ("/api/health/compare", {"date": "2026-11-26", "with": "lastweek"}),
])
def test_bad_range_400(c, path, params):
    r = c.get(path, params=params)
    assert r.status_code == 400
    assert isinstance(r.json()["detail"], str)


def test_sleep_none_returns_null(c):
    r = c.get("/api/health/sleep", params={"date": "2026-11-26"})
    assert r.status_code == 200 and r.json() is None


def test_trends_and_insights_empty(c):
    t = c.get("/api/health/trends", params={"range": "all"}).json()
    assert t["steps"]["change"] is None
    assert c.get("/api/health/insights", params={"range": "4w"}).json() == []


def test_sync_offline_409(c):
    r = c.post("/api/health/sync")
    assert r.status_code == 409


def test_status_has_last_sync(c):
    assert "last_sync" in c.get("/api/status").json()


def test_foreign_host_rejected():
    c = TestClient(server.app, base_url="http://evil.example:8765")
    assert c.get("/api/health/days").status_code == 403


def test_cross_origin_post_rejected(c):
    r = c.post("/api/health/sync", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    ok = c.post("/api/health/sync", headers={"Origin": BASE})
    assert ok.status_code == 409


def test_cross_origin_ws_rejected(c):
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers={"Origin": "http://evil.example",
                                                 "Host": "127.0.0.1:8765"}) as ws:
            ws.receive_json()
    with c.websocket_connect("/ws", headers={"Origin": BASE, "Host": "127.0.0.1:8765"}) as ws:
        assert ws.receive_json()["type"] == "state"


def test_nights(c):
    assert c.get("/api/health/nights").json() == []


def test_approvals_offline(c):
    r = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls"})
    assert r.status_code == 200
    assert r.json()["decision"] == "none" and r.json()["reason"] in ("off", "offline")


def test_approvals_cross_origin_rejected(c):
    r = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls"},
               headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_status_has_watch_approvals(c):
    assert "watch_approvals" in c.get("/api/status").json()["settings"]


def test_find_phone_rings_only_when_idle(monkeypatch):
    import asyncio
    rings, taken = [], iter([True, False])
    monkeypatch.setattr(server.media, "ring", lambda active: rings.append(active))
    monkeypatch.setattr(server.approvals, "on_find_phone", lambda active: next(taken))
    asyncio.run(server.broadcast({"type": "find_phone", "active": True}))
    assert rings == []
    asyncio.run(server.broadcast({"type": "find_phone", "active": True}))
    assert rings == [True]


def test_allow_is_signed(c, monkeypatch, tmp_path):
    import claude_hook

    async def allow(tool, summary, gone=None):
        return {"decision": "allow", "reason": "allowed"}
    monkeypatch.setattr(server.approvals, "request", allow)
    monkeypatch.setattr(server, "KEY_FILE", tmp_path / "approval.key")
    body = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls", "nonce": "n1"}).json()
    key = (tmp_path / "approval.key").read_bytes()
    assert body["decision"] == "allow"
    assert body["proof"] == claude_hook.expected_proof(key, "n1")


def test_none_is_not_signed(c, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEY_FILE", tmp_path / "approval.key")
    body = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls", "nonce": "n1"}).json()
    assert body["decision"] == "none" and "proof" not in body
