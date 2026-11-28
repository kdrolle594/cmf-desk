"""FastAPI server: REST + WebSocket for the PWA, and the background watch link."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import time

from . import config, media, notifications, nowplaying, weather
from .watch import Watch

log = logging.getLogger("server")
clients: set[WebSocket] = set()
event_log: list[dict] = []


async def broadcast(event: dict) -> None:
    event_log.append(event)
    del event_log[:-100]
    if event["type"] == "music_button" and config.load()["media_control"]:
        _spawn(handle_music_button(event["button"]))
    if event["type"] == "state" and event.get("state") == "connected":
        if last_snapshot:
            _spawn(push_music(last_snapshot))
        weather_wake.set()
    if event["type"] == "find_phone":
        media.ring(event["active"])
    for ws in list(clients):
        try:
            await ws.send_json(event)
        except Exception:
            clients.discard(ws)


watch = Watch(broadcast)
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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    tasks = [asyncio.create_task(auto_reconnect()),
             asyncio.create_task(notifications.run(forward_notification)),
             asyncio.create_task(nowplaying.run(push_music, wake=music_wake)),
             asyncio.create_task(weather.run(refresh_weather, weather_wake))]
    yield
    for t in tasks:
        t.cancel()
    await watch.disconnect()


app = FastAPI(title="CMF Desk", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8765", "http://127.0.0.1:8765"],
                   allow_methods=["*"], allow_headers=["*"])


class ConnectReq(BaseModel):
    address: str


class NotifyReq(BaseModel):
    title: str
    body: str = ""


class Settings(BaseModel):
    forward_notifications: bool | None = None
    media_control: bool | None = None
    blocked_apps: list[str] | None = None


@app.get("/api/status")
async def status():
    cfg = config.load()
    return {"state": watch.state, "info": watch.info, "address": cfg.get("last_address"),
            "settings": {k: cfg[k] for k in ("forward_notifications", "media_control", "blocked_apps")}}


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


@app.post("/api/sync")  # SPIKE: health-data probe
async def sync():
    _need_conn()
    await watch.fetch_activity()
    return {"ok": True}


@app.get("/api/probe/shell")  # SPIKE: read-only factory shell
async def probe_shell(cmd: str):
    _need_conn()
    try:
        return {"reply": await watch.shell_query(cmd)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/probe/gsensor")  # SPIKE: how fast can we poll the accelerometer?
async def probe_gsensor(seconds: float = 10):
    _need_conn()
    loop = asyncio.get_running_loop(); t0 = loop.time(); out = []
    while loop.time() - t0 < min(seconds, 30):
        r = await watch.shell_query("GETGSENSOR", timeout=1.0)
        out.append([round(loop.time() - t0, 3), r])
    return {"count": len(out), "seconds": round(loop.time() - t0, 2), "samples": out}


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


@app.post("/api/settings")
async def settings(s: Settings):
    cfg = config.load()
    cfg.update({k: v for k, v in s.model_dump().items() if v is not None})
    config.save(cfg)
    return {"ok": True}


@app.websocket("/ws")
async def ws(sock: WebSocket):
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
