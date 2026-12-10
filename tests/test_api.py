import asyncio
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


async def _broadcast_and_settle(event):
    await server.broadcast(event)
    await asyncio.sleep(0.05)              # let spawned tasks run


def test_find_phone_always_rings(monkeypatch):
    rings = []
    monkeypatch.setattr(server.media, "ring", lambda active: rings.append(active))
    asyncio.run(_broadcast_and_settle({"type": "find_phone", "active": True}))
    assert rings == [True]


def test_quick_reply_event_answers_watch(monkeypatch):
    results, taps = [], []

    async def reply_result(ok):
        results.append(ok)
    monkeypatch.setattr(server.watch, "reply_result", reply_result)
    monkeypatch.setattr(server.approvals, "on_quick_reply",
                        lambda ts, text: taps.append((ts, text)) or False)
    asyncio.run(_broadcast_and_settle({"type": "quick_reply", "ts": 7, "title": "Claude Code",
                                       "text": "Allow"}))
    assert taps == [(7, "Allow")] and results == [False]


@pytest.mark.parametrize("enabled, calls", [(True, [["Allow", "Deny"]]), (False, [])])
def test_connect_checks_phrase_list(monkeypatch, enabled, calls):
    seen = []

    async def ensure(phrases):
        seen.append(phrases)
        return False
    monkeypatch.setattr(server.watch, "ensure_quick_replies", ensure)
    monkeypatch.setattr(server.config, "load", lambda: {**server.config.DEFAULTS,
                                                        "watch_approvals": enabled})
    asyncio.run(_broadcast_and_settle({"type": "state", "state": "connected"}))
    assert seen == calls


def test_allow_is_signed(c, monkeypatch, tmp_path):
    import claude_hook

    async def allow(tool, summary, gone=None):
        return {"decision": "allow", "reason": "allowed"}
    monkeypatch.setattr(server.approvals, "request", allow)
    monkeypatch.setattr(server, "KEY_FILE", tmp_path / "approval.key")
    body = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls", "nonce": "n1"}).json()
    key = (tmp_path / "approval.key").read_bytes()
    assert body["decision"] == "allow"
    assert body["proof"] == claude_hook.expected_proof(key, "n1", "allow")


def test_deny_is_signed(c, monkeypatch, tmp_path):
    import claude_hook

    async def deny(tool, summary, gone=None):
        return {"decision": "deny", "reason": "denied"}
    monkeypatch.setattr(server.approvals, "request", deny)
    monkeypatch.setattr(server, "KEY_FILE", tmp_path / "approval.key")
    body = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls", "nonce": "n1"}).json()
    key = (tmp_path / "approval.key").read_bytes()
    assert body["decision"] == "deny"
    assert body["proof"] == claude_hook.expected_proof(key, "n1", "deny")


def test_none_is_not_signed(c, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEY_FILE", tmp_path / "approval.key")
    body = c.post("/api/approvals", json={"tool": "Bash", "summary": "ls", "nonce": "n1"}).json()
    assert body["decision"] == "none" and "proof" not in body


# ---- Essential News ----------------------------------------------------------

@pytest.fixture
def cfg_file(monkeypatch, tmp_path):
    monkeypatch.setattr(server.config, "DIR", tmp_path)
    monkeypatch.setattr(server.config, "FILE", tmp_path / "config.json")
    return tmp_path / "config.json"


def test_get_news_returns_state_and_sources(c, cfg_file):
    body = c.get("/api/news").json()
    assert body["state"]["status"] == "idle"
    assert {p["name"] for p in body["sources"]["podcasts"]} == {"NPR News Now", "BBC Global News Podcast"}
    assert all(y["channel_id"].startswith("UC") and y["mode"] == "shorts"
               for y in body["sources"]["youtube"])
    assert body["errors"] == {}


def test_post_sources_resolves_channel_url(c, cfg_file, monkeypatch):
    fetched = []

    async def fetch(url):
        fetched.append(url)
        return '<html>"channelId":"UCabc123"</html>'
    monkeypatch.setattr(server.newsfeeds, "fetch_text", fetch)
    r = c.post("/api/news/sources", json={
        "podcasts": [{"name": "NPR", "url": "https://npr/feed"}],
        "youtube": [{"name": "Chan", "url": "https://www.youtube.com/@Chan", "mode": "full"},
                    {"name": "Known", "channel_id": "UCknown", "mode": "mixed"}],
        "max_age_hours": 12})
    assert r.status_code == 200
    assert fetched == ["https://www.youtube.com/@Chan"]
    news = server.config.load()["news"]
    assert news["youtube"] == [{"name": "Chan", "channel_id": "UCabc123", "mode": "full"},
                               {"name": "Known", "channel_id": "UCknown", "mode": "mixed"}]
    assert news["podcasts"] == [{"name": "NPR", "url": "https://npr/feed"}]
    assert news["max_age_hours"] == 12
    assert c.get("/api/news").json()["sources"] == news


def test_post_sources_unknown_channel_is_400(c, cfg_file, monkeypatch):
    async def fetch(url):
        return "<html>no channel here</html>"
    monkeypatch.setattr(server.newsfeeds, "fetch_text", fetch)
    r = c.post("/api/news/sources", json={
        "podcasts": [], "youtube": [{"name": "X", "url": "https://www.youtube.com/@nope"}],
        "max_age_hours": 24})
    assert r.status_code == 400
    assert r.json()["detail"] == "Couldn't find a YouTube channel at that address"
    assert not cfg_file.exists()


def test_control_play_calls_service(c, monkeypatch):
    calls = []

    async def play():
        calls.append("play")
    monkeypatch.setattr(server.news_svc, "play", play)
    r = c.post("/api/news/control", json={"action": "play"})
    assert r.status_code == 200 and calls == ["play"]
    assert c.post("/api/news/control", json={"action": "rewind"}).status_code == 422


def test_news_events_reach_the_service(monkeypatch):
    import asyncio
    got = []

    async def on_watch(cmd, p):
        got.append((cmd, p))
    monkeypatch.setattr(server.news_svc, "on_watch", on_watch)

    async def go():
        await server.broadcast({"type": "news", "cmd": "NEWS_CONTROL", "payload": "010101"})
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    asyncio.run(go())
    assert got == [(server.Cmd.NEWS_CONTROL, bytes([1, 1, 1]))]


def test_news_page_messages_reach_the_service(c, monkeypatch):
    got = []

    async def on_page(msg):
        got.append(msg)

    async def gone(can_play_video=False):
        got.append(("gone", can_play_video))
    monkeypatch.setattr(server.news_svc, "on_page", on_page)
    monkeypatch.setattr(server.news_svc, "on_page_gone", gone)
    monkeypatch.setattr(server, "news_pages", server.news.NewsPages())
    with c.websocket_connect("/ws", headers={"Origin": BASE, "Host": "127.0.0.1:8765"}) as ws:
        ws.receive_json()
        ws.send_text('{"type": "news_page", "can_play_video": true}')
        ws.send_text("not json")
        ws.send_text("[" * 100000)            # RecursionError in json.loads
        ws.send_text('{"type": "other"}')
        ws.send_text('{"type": "news_page", "can_play_video": true}')
    # the socket closing updates the aggregate permission (it never held the player)
    assert got == [{"type": "news_page", "can_play_video": True}] * 2 + [
        {"type": "news_page", "can_play_video": False}]
    assert not server.clients


class FakeSock:
    def __init__(self, name, log):
        self.name, self.log = name, log

    async def send_json(self, e):
        self.log.append((self.name, e))


def test_news_commands_go_to_one_page_and_only_its_reports_count(monkeypatch):
    import asyncio
    sent, got = [], []
    a, b = FakeSock("a", sent), FakeSock("b", sent)
    monkeypatch.setattr(server, "clients", {a, b})
    monkeypatch.setattr(server, "news_pages", server.news.NewsPages())

    async def on_page(msg):
        got.append(msg)

    async def gone(can_play_video=False):
        got.append(("gone", can_play_video))
    monkeypatch.setattr(server.news_svc, "on_page", on_page)
    monkeypatch.setattr(server.news_svc, "on_page_gone", gone)
    video = '{"type": "news_video", "video_id": "v", "state": "ended"}'

    async def go():
        await server._on_page_message(a, '{"type": "news_page", "can_play_video": true}')
        await server._on_page_message(b, '{"type": "news_page", "can_play_video": true}')
        await server._news_page_send({"type": "news_cmd", "action": "load", "video_id": "v"})
        await server._news_page_send({"type": "news_cmd", "action": "play"})
        await server._news_page_send({"type": "news_cmd", "action": "pause"})
        got.clear()
        await server._on_page_message(a, video)          # a has no player: ignored
        await server._on_page_message(b, video)
        await server._news_page_closed(a)
        await server._news_page_closed(b)                # the player page went away
    asyncio.run(go())
    acts = [(n, e["action"]) for n, e in sent]
    assert acts[:2] == [("b", "load"), ("b", "play")]       # newest allowed page only
    assert sorted(acts[2:]) == [("a", "pause"), ("b", "pause")]   # pause goes to all
    assert got == [{"type": "news_video", "video_id": "v", "state": "ended"},
                   {"type": "news_page", "can_play_video": True},
                   ("gone", False)]


def test_watch_emits_news_events():
    import asyncio
    from backend.watch import Watch
    events = []

    async def on_event(e):
        events.append(e)
    w = Watch(on_event)
    asyncio.run(w._handle(server.Cmd.NEWS_REQUEST, b"\x01", server.Cmd.NEWS_REQUEST.value))
    assert events == [{"type": "news", "cmd": "NEWS_REQUEST", "payload": "01"}]


@pytest.mark.parametrize("url", ["file:///C:/x", "http://127.0.0.1/", "https://example.com/",
                                 "http://www.youtube.com/@x", "https://youtube.com.evil.com/@x"])
def test_post_sources_rejects_bad_channel_urls_without_fetching(c, cfg_file, monkeypatch, url):
    fetched = []

    async def fetch(u):
        fetched.append(u)
        return '"channelId":"UCx"'
    monkeypatch.setattr(server.newsfeeds, "fetch_text", fetch)
    r = c.post("/api/news/sources", json={
        "podcasts": [], "youtube": [{"name": "X", "url": url}], "max_age_hours": 24})
    assert r.status_code == 400 and fetched == []
    assert not cfg_file.exists()


@pytest.mark.parametrize("url", ["file:///C:/x", "http://feeds.example/rss", r"\host\share\x"])
def test_post_sources_rejects_non_https_podcasts(c, cfg_file, url):
    r = c.post("/api/news/sources", json={
        "podcasts": [{"name": "P", "url": url}], "youtube": [], "max_age_hours": 24})
    assert r.status_code == 400
    assert not cfg_file.exists()


def test_channel_lookup_error_does_not_echo_details(c, cfg_file, monkeypatch):
    async def fetch(u):
        raise OSError(r"C:\secret\path leaked")
    monkeypatch.setattr(server.newsfeeds, "fetch_text", fetch)
    r = c.post("/api/news/sources", json={
        "podcasts": [], "youtube": [{"name": "X", "url": "https://m.youtube.com/@x"}],
        "max_age_hours": 24})
    assert r.status_code == 400
    assert r.json()["detail"] == "Couldn't find a YouTube channel at that address"


def test_news_state_is_sent_but_not_logged(monkeypatch):
    import asyncio
    sent = []

    class Sock:
        async def send_json(self, e):
            sent.append(e["type"])
    monkeypatch.setattr(server, "clients", {Sock()})
    monkeypatch.setattr(server, "event_log", [])

    async def go():
        await server.broadcast({"type": "battery", "level": 50, "charging": False})
        for _ in range(150):
            await server.broadcast({"type": "news_state", "status": "playing"})
            await server.broadcast({"type": "news", "cmd": "NEWS_REQUEST", "payload": "01"})
    monkeypatch.setattr(server, "_news_call", lambda fn, *a: asyncio.sleep(0))
    asyncio.run(go())
    assert sent.count("news_state") == 150 and sent.count("news") == 150
    assert [e["type"] for e in server.event_log] == ["battery"]


def test_save_played_at_the_cap_saves_once_and_keeps_the_new_id(cfg_file, monkeypatch):
    saves = []
    real_save = server.config.save
    monkeypatch.setattr(server.config, "save", lambda cfg: (saves.append(1), real_save(cfg)))
    monkeypatch.setattr(server, "NEWS_PLAYED_KEEP", 5)
    old = [f"old{n}" for n in range(5)]
    monkeypatch.setattr(server, "_saved_played", list(old))
    monkeypatch.setattr(server.news_svc, "played", set(old))

    server.news_svc.played.add("a-new")    # sorts before the old ids
    server._save_played()
    for _ in range(10):                    # later state changes with nothing newly played
        server._save_played()

    assert len(saves) == 1
    played = server.config.load()["news"]["played"]
    assert played == old[1:] + ["a-new"]
    assert server.news_svc.played == set(played)
