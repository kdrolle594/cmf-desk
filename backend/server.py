"""FastAPI server: REST + WebSocket for the PWA, and the background watch link."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import date as Date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import time

from . import config, insights, media, notifications, nowplaying, pcactivity, weather
from .approvals import Approvals, load_key, sign
from .healthdb import HealthDB
from .sync import Syncer
from .watch import Watch

log = logging.getLogger("server")
clients: set[WebSocket] = set()
event_log: list[dict] = []


async def broadcast(event: dict) -> None:
    event_log.append(event)
    del event_log[:-100]
    syncer.handle_event(event)
    if event["type"] == "music_button" and config.load()["media_control"]:
        _spawn(handle_music_button(event["button"]))
    if event["type"] == "state" and event.get("state") == "connected":
        if last_snapshot:
            _spawn(push_music(last_snapshot))
        weather_wake.set()
        sync_wake.set()
    if event["type"] == "find_phone" and not approvals.on_find_phone(event["active"]):
        media.ring(event["active"])        # a press taken by a waiting approval doesn't beep
    for ws in list(clients):
        try:
            await ws.send_json(event)
        except Exception:
            clients.discard(ws)


watch = Watch(broadcast)


def _last_input() -> float:
    try:
        return pcactivity.last_input_ts()
    except Exception:              # not Windows, or the call failed: count as no input
        return 0.0


KEY_FILE = config.DIR / "approval.key"    # shared with claude_hook.py
approvals = Approvals(notify=watch.notify, enabled=lambda: config.load()["watch_approvals"],
                      connected=lambda: watch.state == "connected", last_input=_last_input)
DB_PATH = Path(os.getenv("CMFDESK_DB") or config.DIR / "health.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
db = HealthDB(DB_PATH)
syncer = Syncer(watch, db)
sync_wake = asyncio.Event()
last_snapshot: nowplaying.Snapshot | None = None


async def push_music(s: nowplaying.Snapshot) -> None:
    """Mirror Windows' now-playing state on the watch's music screen."""
    global last_snapshot
    last_snapshot = s
    if watch.state != "connected":
        return
    try:
        await watch.set_music(s.playing, s.track, s.artist, s.volume, nowplaying.VOLUME_MAX)
    except Exception as e:
        log.warning("music push failed: %s", e)


music_wake = asyncio.Event()
weather_wake = asyncio.Event()
weather_state: dict = {"updated": None, "summary": None, "error": None}


async def refresh_weather() -> None:
    """Fetch the forecast for the saved city and push it to the watch (if connected)."""
    city = config.load().get("weather_city")
    if not city:
        return
    try:
        fc = await weather.fetch(city["lat"], city["lon"])
    except Exception as e:
        weather_state["error"] = f"Couldn't reach the weather service: {e}"
        raise
    c, d = fc["current"], fc["daily"]
    weather_state.update(updated=time.time(), error=None, summary={
        "place": city["label"], "temp": round(c["temperature_2m"]), "code": c["weather_code"],
        "max": round(d["temperature_2m_max"][0]), "min": round(d["temperature_2m_min"][0])})
    if watch.state == "connected":
        await watch.set_weather(weather.build_payload(fc, city["name"], time.time()))
    await broadcast({"type": "weather", **weather_state})

_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _tasks.add(t)                      # keep a reference so it isn't garbage-collected
    t.add_done_callback(_tasks.discard)


async def handle_music_button(button: str) -> None:
    try:
        if button in ("volume_up", "volume_down"):
            await nowplaying.step_volume(1 if button == "volume_up" else -1)
        else:
            media.press(button)
            await asyncio.sleep(0.4)   # give the player a moment to react
    except Exception as e:
        log.warning("music button %s failed: %s", button, e)
    music_wake.set()                   # poller re-reads and pushes (single push path)


async def forward_notification(app: str, title: str, body: str) -> None:
    cfg = config.load()
    if not cfg["forward_notifications"] or app in cfg["blocked_apps"]:
        return
    if watch.state != "connected":
        return
    try:
        await watch.notify(f"{app}: {title}" if title != app else app, body,
                           notifications.icon_for(app))
        await broadcast({"type": "forwarded", "app": app, "title": title})
    except Exception as e:
        log.warning("forward failed: %s", e)


async def auto_reconnect() -> None:
    """Keeps the watch connected to the last paired address."""
    while True:
        addr = config.load().get("last_address")
        if addr and watch.state == "disconnected":
            try:
                await watch.connect(addr)
            except Exception as e:
                log.info("reconnect failed: %s", e)
        await asyncio.sleep(15)


async def _announce_sync(res: dict) -> None:
    """Tell the UI after each sync so the "Synced <time>" header refreshes."""
    await broadcast({"type": "health_synced", "status": res["status"],
                     "last_sync": db.last_sync()})

syncer.on_done = _announce_sync


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not db.has_syncs():
        try:
            syncer.import_logs(config.DIR / "raw-sync")
        except Exception:
            log.exception("importing raw-sync logs failed")
    tasks = [asyncio.create_task(syncer.scheduler(sync_wake, every=1800, settle=2)),
             asyncio.create_task(auto_reconnect()),
             asyncio.create_task(pcactivity.run(db)),
             asyncio.create_task(notifications.run(forward_notification)),
             asyncio.create_task(nowplaying.run(push_music, wake=music_wake)),
             asyncio.create_task(weather.run(refresh_weather, weather_wake))]
    yield
    for t in tasks:
        t.cancel()
    await watch.disconnect()


app = FastAPI(title="CMF Desk", lifespan=lifespan)
ORIGINS = ["http://localhost:8765", "http://127.0.0.1:8765"]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["*"], allow_headers=["*"])
LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def _local_request(host: str | None, origin: str | None, safe_method: bool) -> bool:
    """Health data is served now: refuse other Host names (DNS rebinding) and cross-site
    writes / WebSockets (any web page could otherwise POST to 127.0.0.1)."""
    name = (host or "").rsplit(":", 1)[0] if not (host or "").startswith("[") else ""
    if name not in LOCAL_HOSTS:
        return False
    return safe_method or origin is None or origin in ORIGINS


@app.middleware("http")
async def local_only(request: Request, call_next):
    if not _local_request(request.headers.get("host"), request.headers.get("origin"),
                          request.method in ("GET", "HEAD", "OPTIONS")):
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    return await call_next(request)


class ConnectReq(BaseModel):
    address: str


class NotifyReq(BaseModel):
    title: str
    body: str = ""


class Settings(BaseModel):
    forward_notifications: bool | None = None
    media_control: bool | None = None
    blocked_apps: list[str] | None = None
    watch_approvals: bool | None = None


class ApprovalReq(BaseModel):
    tool: str
    summary: str = ""
    nonce: str = ""


@app.get("/api/status")
async def status():
    cfg = config.load()
    return {"state": watch.state, "info": watch.info, "address": cfg.get("last_address"),
            "last_sync": db.last_sync(),
            "settings": {k: cfg[k] for k in ("forward_notifications", "media_control", "blocked_apps",
                                                  "watch_approvals")}}


@app.get("/api/scan")
async def scan():
    return await Watch.scan()


@app.post("/api/connect")
async def connect(req: ConnectReq):
    try:
        await watch.connect(req.address)
    except Exception as e:
        raise HTTPException(409 if "already connecting" in str(e) else 500, str(e))
    return {"ok": True}


@app.post("/api/disconnect")
async def disconnect():
    cfg = config.load()
    cfg["last_address"] = None   # stop auto-reconnect
    config.save(cfg)
    await watch.disconnect()
    return {"ok": True}


@app.post("/api/forget")
async def forget():
    cfg = config.load()
    addr = cfg.get("last_address") or (watch.client.address if watch.client else None)
    cfg["devices"].pop(addr, None)
    cfg["last_address"] = None
    config.save(cfg)
    await watch.disconnect()
    return {"ok": True}


def _need_conn():
    if watch.state != "connected":
        raise HTTPException(409, "Watch not connected")


@app.post("/api/find")
async def find():
    _need_conn()
    await watch.find_watch()
    return {"ok": True}


@app.post("/api/time")
async def sync_time():
    _need_conn()
    await watch.set_time()
    return {"ok": True}


@app.post("/api/notify")
async def notify(req: NotifyReq):
    _need_conn()
    await watch.notify(req.title, req.body)
    return {"ok": True}


def _bad(fn, *args):
    """Run a HealthDB/insights query, turning bad dates/ranges into a plain 400."""
    try:
        return fn(*args)
    except ValueError as e:
        raise HTTPException(400, f"Bad request: {e}")


def _today() -> str:
    return Date.today().isoformat()


@app.get("/api/health/days")
async def health_days():
    return db.days()


@app.get("/api/health/nights")
async def health_nights():
    return db.nights()


@app.get("/api/health/day")
async def health_day(date: str | None = None):
    return _bad(db.day, date)


@app.get("/api/health/compare")
async def health_compare(date: str | None = None,
                         with_: str | None = Query(None, alias="with")):
    return _bad(db.compare, date, with_)


@app.get("/api/health/sleep")
async def health_sleep(date: str | None = None):
    return _bad(db.night, date)


@app.get("/api/health/trends")
async def health_trends(range: str | None = None):
    return _bad(db.trends, range, _today())


@app.get("/api/health/insights")
async def health_insights(range: str | None = None):
    return _bad(insights.insights, db, range, _today())


@app.post("/api/health/sync")
async def health_sync():
    _need_conn()
    res = await syncer.run()
    if res["status"] == "busy":
        raise HTTPException(409, "A sync is already running")
    return res


class CityReq(BaseModel):
    name: str


@app.post("/api/weather/city")
async def set_city(req: CityReq):
    name = req.name.strip()
    if not name:
        cfg = config.load(); cfg["weather_city"] = None; config.save(cfg)
        weather_state.update(updated=None, summary=None, error=None)
        return {"city": None}
    try:
        city = await weather.geocode(name)
    except Exception as e:
        raise HTTPException(502, f"Couldn't reach the weather service: {e}")
    if not city:
        raise HTTPException(404, f'No place called "{name}" found. Try adding the country, e.g. "Paris, France".')
    cfg = config.load(); cfg["weather_city"] = city; config.save(cfg)
    weather_wake.set()
    return {"city": city}


@app.get("/api/weather")
async def get_weather():
    return {"city": config.load().get("weather_city"), **weather_state}


@app.post("/api/approvals")
async def approval(req: ApprovalReq, request: Request):
    """Claude Code's PermissionRequest hook waits here for a Find phone press."""
    result = await approvals.request(req.tool, req.summary, gone=request.is_disconnected)
    if result["decision"] == "allow" and req.nonce:
        result["proof"] = sign(load_key(KEY_FILE), req.nonce)   # the hook ignores unsigned allows
    return result


@app.post("/api/settings")
async def settings(s: Settings):
    cfg = config.load()
    cfg.update({k: v for k, v in s.model_dump().items() if v is not None})
    config.save(cfg)
    return {"ok": True}


@app.websocket("/ws")
async def ws(sock: WebSocket):
    if not _local_request(sock.headers.get("host"), sock.headers.get("origin"), False):
        await sock.close(code=1008)
        return
    await sock.accept()
    clients.add(sock)
    await sock.send_json({"type": "state", "state": watch.state})
    for e in event_log[-20:]:
        await sock.send_json(e)
    try:
        while True:
            await sock.receive_text()
    except WebSocketDisconnect:
        clients.discard(sock)


WEB = Path(__file__).resolve().parent.parent / "web"
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
