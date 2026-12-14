"""FastAPI server: REST + WebSocket for the PWA, and the background watch link."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date as Date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator

import time

from . import config, gsensor, insights, media, news, newsfeeds, notifications, nowplaying, pcactivity, weather
from .slides import SlideRemote
from .workouts import SetStore, Workout, count_words, set_done_text, workout_done_text
from .approvals import PHRASES, Approvals, load_key, sign
from .healthdb import HealthDB
from .podcastplayer import PodcastPlayer
from .protocol import Cmd
from .sync import Syncer
from .watch import Watch

log = logging.getLogger("server")
clients: set[WebSocket] = set()
event_log: list[dict] = []


async def broadcast(event: dict) -> None:
    # news_state and the watch's news acks (one per 5 s tick) are frequent; keep them out of
    # the replay log so a new page still gets recent lines. Pages read GET /api/news.
    # slides events too: a replayed old state could undo the fresh status a new page reads.
    # workout events come 5 times a second during a set and are live state only, and a
    # replayed workout_cue would make a newly opened page speak an old cue.
    if event["type"] not in ("news_state", "news", "slides", "workout", "workout_cue"):
        event_log.append(event)
        del event_log[:-100]
    syncer.handle_event(event)
    if event["type"] == "music_button":
        if slides.on:                  # slide mode wins over "Watch controls PC media"
            _spawn(handle_slide_button(event["button"]))
        elif config.load()["media_control"]:
            _spawn(handle_music_button(event["button"]))
    if event["type"] == "state" and event.get("state") == "connected":
        if slides.on:
            _spawn(push_slides())
        elif last_snapshot:
            _spawn(push_music(last_snapshot))
        weather_wake.set()
        sync_wake.set()
        if config.load()["watch_approvals"]:
            _spawn(watch.ensure_quick_replies(PHRASES))
    if event["type"] == "news":
        _spawn(_news_call(news_svc.on_watch, Cmd[event["cmd"]], bytes.fromhex(event["payload"])))
    if event["type"] == "find_phone":
        media.ring(event["active"])
    if event["type"] == "quick_reply":     # tells the watch whether the tap counted
        _spawn(watch.reply_result(approvals.on_quick_reply(event["ts"], event["text"])))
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
approvals = Approvals(notify=lambda title, body, ts: watch.notify(title, body, reply=True, ts=ts),
                      enabled=lambda: config.load()["watch_approvals"],
                      connected=lambda: watch.state == "connected", last_input=_last_input)
DB_PATH = Path(os.getenv("CMFDESK_DB") or config.DIR / "health.db")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
db = HealthDB(DB_PATH)
syncer = Syncer(watch, db)
sync_wake = asyncio.Event()
last_snapshot: nowplaying.Snapshot | None = None
slides = SlideRemote()                 # slide mode is never saved: it starts off
workout = Workout(SetStore(Path(os.getenv("CMFDESK_WORKOUT_DB") or DB_PATH.parent / "workouts.db")),
                  trace_dir=DB_PATH.parent / "curl-logs")


def _on_gsensor(sample: gsensor.Sample) -> None:
    _spawn(handle_gsensor(sample))


def _on_gsensor_status(_status: str) -> None:
    _spawn(broadcast_workout())


# The watch is only polled while a curl set is running.
gpoll = gsensor.Poller(watch.shell_query, _on_gsensor, _on_gsensor_status)


def workout_state() -> dict:
    return {**workout.state(), "sensor": gpoll.status}


async def broadcast_workout() -> None:
    await broadcast({"type": "workout", **workout_state()})


async def handle_gsensor(sample: gsensor.Sample) -> None:
    t, x, y, z = sample
    workout.feed(t, x, y, z)
    await broadcast_workout()
    await _check_target()


async def _check_target() -> None:
    if workout.reached_target():
        await finish_set()


REST_WARN_S = 10      # say "10 seconds" this long before a rest ends
READY_S = 3           # "rest over, arm down" comes this long before the rest ends; counting starts at 0:00
rest_task: asyncio.Task | None = None


async def cue(kind: str, text: str) -> None:
    """Something for the Workout page to say out loud."""
    await broadcast({"type": "workout_cue", "cue": kind, "text": text})


async def _buzz(body: str) -> None:
    if watch.state == "connected":
        try:
            await watch.notify("CMF Desk", body)
        except Exception as e:
            log.warning("workout notification failed: %s", e)


def _cancel_rest() -> None:
    global rest_task
    t, rest_task = rest_task, None
    if t and t is not asyncio.current_task():
        try:
            t.cancel()
        except RuntimeError:           # its event loop is already closed
            pass


async def _begin_set() -> None:
    _cancel_rest()
    workout.begin_set()
    gpoll.start()
    await broadcast_workout()


async def finish_set() -> dict | None:
    """End the counting set: save it, then rest or finish the workout."""
    global rest_task
    row, nxt = workout.finish_set()     # first, so readings still arriving are ignored
    await gpoll.stop()
    if nxt == "done":
        await _workout_over(row)
    elif nxt == "rest" and row:
        await cue("set_done", set_done_text(row, workout.sets, workout.rest_s, workout.unit))
        await _buzz(f"Set {row['set_no']} done: {count_words(row['reps'], row['exercise'])}")
        if workout.rest_until is not None:
            _cancel_rest()
            rest_task = asyncio.create_task(_rest())
    await broadcast_workout()
    return row


async def _workout_over(last: dict | None) -> None:
    if workout.done:
        await cue("workout_done", workout_done_text(workout.done, last))
        await _buzz(f"Workout done: {count_words(sum(r['reps'] for r in workout.done))}")


async def _rest() -> None:
    """Count down the rest, then start the next set."""
    left = workout.rest_left() or 0
    if left > REST_WARN_S + 2:
        await asyncio.sleep(left - REST_WARN_S)
        await cue("rest_soon", f"{REST_WARN_S} seconds.")
    left = workout.rest_left() or 0
    if left > READY_S:
        await asyncio.sleep(left - READY_S)
    if workout.phase != "resting":
        return
    nxt = workout.set_no + 1
    await cue("rest_over", f"Rest over. Arm down for set {nxt} of {workout.sets}.")
    await asyncio.sleep(workout.rest_left() or 0)
    if workout.phase != "resting":
        return
    # Counting starts exactly when the timer shows 0:00, so a curl started at 0:00 counts.
    await _begin_set()
    await cue("go", "Go.")
    await _buzz(f"Set {nxt} of {workout.sets}: go")


async def push_music(s: nowplaying.Snapshot) -> None:
    """Mirror Windows' now-playing state on the watch's music screen (not while slide mode is on)."""
    global last_snapshot
    last_snapshot = s
    if watch.state != "connected" or slides.on:
        return
    try:
        await watch.set_music(s.playing, s.track, s.artist, s.volume, nowplaying.VOLUME_MAX)
    except Exception as e:
        log.warning("music push failed: %s", e)


async def push_slides() -> None:
    """Show the slide remote on the watch's music screen, with the volume bar in the middle
    so the crown can always turn both ways."""
    if watch.state != "connected":
        return
    s = slides.screen()
    try:
        await watch.set_music(s["playing"], s["track"], s["artist"], s["volume"], nowplaying.VOLUME_MAX)
    except Exception as e:
        log.warning("slide screen push failed: %s", e)


async def handle_slide_button(button: str) -> None:
    was_blank = slides.blank
    try:
        action = slides.handle(button, config.load().get("slide_keys", "page"))
    except Exception as e:
        log.warning("slide key for %s failed: %s", button, e)
        action = None
    if action is None:
        return
    if slides.blank != was_blank:
        await broadcast({"type": "slides", **slides.state()})
    await push_slides()                # re-centres the volume bar after a crown turn


async def set_slide_mode(on: bool) -> dict:
    slides.set(on)
    if on:
        await push_slides()
    elif last_snapshot:
        await push_music(last_snapshot)   # the poller only pushes changes, so put it back now
    state = slides.state()
    await broadcast({"type": "slides", **state})
    return state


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


# ---------- Essential News ----------
NEWS_PLAYED_KEEP = 500
news_wake = asyncio.Event()
news_errors: dict[str, str] = {}


async def _news_send(cmd: Cmd, payload: bytes) -> None:
    if watch.state == "connected":
        await watch.send(cmd, payload)


news_pages = news.NewsPages()


async def _news_page_send(msg: dict) -> None:
    """Commands for the page's YouTube player. No page open is fine: nothing to do."""
    for sock in news_pages.targets(msg, list(clients)):
        try:
            await sock.send_json(msg)
        except Exception:
            clients.discard(sock)


async def _news_volume_get() -> int:
    try:
        return await nowplaying.get_volume()
    except Exception as e:
        log.warning("news: reading the volume failed: %s", e)
        return 0


async def _news_volume_set(level: int) -> None:
    try:
        await nowplaying.set_volume(level)
    except Exception as e:
        log.warning("news: setting the volume failed: %s", e)
    music_wake.set()                   # keep the watch's music screen in step


async def _news_pause_others() -> None:
    cur = news_svc.current
    try:   # leave the page's own media session (titled like the video) alone
        await nowplaying.pause_others(skip_title=cur.title if cur and cur.kind == "youtube" else None)
    except Exception as e:
        log.warning("news: pausing other media failed: %s", e)


news_svc = news.NewsService(send=_news_send, podcast=PodcastPlayer(), page_send=_news_page_send,
                            volume_get=_news_volume_get, volume_set=_news_volume_set,
                            pause_others=_news_pause_others, volume_max=nowplaying.VOLUME_MAX)
_saved_played: list[str] = []


def _save_played() -> None:
    """Persist the played ids (newest last, at most NEWS_PLAYED_KEEP) when they change.

    on_change runs after each id is marked played, so `new` is normally that one id and
    it goes last. Ids trimmed off the saved list are dropped from memory too, or they
    would count as new on every later call."""
    saved = set(_saved_played)
    new = [i for i in news_svc.played if i not in saved]
    if not new:
        return
    _saved_played.extend(new)
    del _saved_played[:-NEWS_PLAYED_KEEP]
    news_svc.played.intersection_update(_saved_played)
    cfg = config.load()
    cfg["news"] = {**cfg["news"], "played": list(_saved_played)}
    config.save(cfg)


async def _news_changed(state: dict) -> None:
    try:
        _save_played()
    except Exception as e:
        log.warning("news: saving played items failed: %s", e)
    await broadcast({"type": "news_state", **state})

news_svc.on_change = _news_changed


async def _news_call(fn, *args) -> None:
    try:
        await fn(*args)
    except Exception:
        log.exception("news: %s failed", getattr(fn, "__name__", fn))


async def refresh_news() -> None:
    errors = await news.refresh(news_svc, config.load())
    news_errors.clear()
    news_errors.update(errors)
    await broadcast({"type": "news_state", **news_svc.state()})


async def news_refresher(every: float = 1800) -> None:
    """Refreshes the queue on start, every 30 minutes, and when the sources change."""
    while True:
        try:
            await refresh_news()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("news refresh failed")
        try:
            await asyncio.wait_for(news_wake.wait(), every)
        except asyncio.TimeoutError:
            pass
        news_wake.clear()


async def news_ticker(every: float = 5) -> None:
    while True:
        await asyncio.sleep(every)
        await _news_call(news_svc.tick)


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
    _saved_played[:] = config.load()["news"].get("played", [])[-NEWS_PLAYED_KEEP:]
    news_svc.played = set(_saved_played)
    tasks = [asyncio.create_task(syncer.scheduler(sync_wake, every=1800, settle=2)),
             asyncio.create_task(auto_reconnect()),
             asyncio.create_task(pcactivity.run(db)),
             asyncio.create_task(notifications.run(forward_notification)),
             asyncio.create_task(nowplaying.run(push_music, wake=music_wake)),
             asyncio.create_task(weather.run(refresh_weather, weather_wake)),
             asyncio.create_task(news_refresher()),
             asyncio.create_task(news_ticker())]
    yield
    for t in tasks:
        t.cancel()
    _cancel_rest()
    await gpoll.stop()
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


BODY_RANGES = {"height_cm": (50, 250), "weight_kg": (20, 350), "age": (5, 120), "waist_cm": (40, 200)}
SETTING_KEYS = ("forward_notifications", "media_control", "blocked_apps", "watch_approvals", "slide_keys",
                "goal_steps", "goal_kcal", "goal_exercise", "goal_stand", "units", "health_cards",
                *BODY_RANGES)
# Dashboard cards, in their default order.
HEALTH_CARDS = ("activity", "exercise", "active", "load", "hr", "spo2", "sleep", "stress", "body")


class HealthCard(BaseModel):
    id: Literal[HEALTH_CARDS]
    on: bool = True


class Settings(BaseModel):
    forward_notifications: bool | None = None
    media_control: bool | None = None
    blocked_apps: list[str] | None = None
    watch_approvals: bool | None = None
    slide_keys: Literal["page", "arrows"] | None = None
    goal_steps: int | None = Field(None, ge=100, le=100_000)
    goal_kcal: int | None = Field(None, ge=10, le=10_000)
    goal_exercise: int | None = Field(None, ge=5, le=600)
    goal_stand: int | None = Field(None, ge=1, le=24)
    health_cards: list[HealthCard] | None = None
    units: Literal["metric", "imperial"] | None = None
    # Body profile, stored in metric. 0 clears a value.
    height_cm: float | None = None
    weight_kg: float | None = None
    age: int | None = None
    waist_cm: float | None = None

    @field_validator("health_cards")
    @classmethod
    def _cards_once(cls, v):
        if v is not None and len({c.id for c in v}) != len(v):
            raise ValueError("each card may appear once")
        return v

    @field_validator("height_cm", "weight_kg", "age", "waist_cm")
    @classmethod
    def _body_range(cls, v, info):
        lo, hi = BODY_RANGES[info.field_name]
        if v is not None and v != 0 and not lo <= v <= hi:
            raise ValueError(f"must be 0 (clear) or between {lo} and {hi}")
        return v


class SlidesReq(BaseModel):
    on: bool


class WorkoutStartReq(BaseModel):
    target: int | None = Field(None, ge=1, le=200)     # reps per set; None counts until you stop
    sets: int = Field(1, ge=1, le=20)
    weight: float | None = Field(None, ge=0, le=1000)  # dumbbell weight
    unit: Literal["lb", "kg"] = "lb"
    rest_s: int = Field(0, ge=0, le=900)               # rest between sets


class WorkoutWeightReq(BaseModel):
    weight: float | None = Field(None, ge=0, le=1000)


class WorkoutAdjustReq(BaseModel):
    delta: Literal[-1, 1]


class ApprovalReq(BaseModel):
    tool: str
    summary: str = ""
    nonce: str = ""


@app.get("/api/status")
async def status():
    cfg = config.load()
    return {"state": watch.state, "info": watch.info, "address": cfg.get("last_address"),
            "last_sync": db.last_sync(), "slides": slides.state(), "workout": workout_state(),
            "settings": {k: cfg.get(k) for k in SETTING_KEYS}}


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


@app.get("/api/health/metric")
async def health_metric(kind: str | None = None, period: str | None = None,
                        date: str | None = None):
    """One Health detail screen: kind hr|spo2|stress|sleep|activity, period d|w|m|y."""
    return _bad(db.metric, kind, period, date or _today())


@app.get("/api/health/workouts")
async def health_workouts(period: str | None = None, date: str | None = None,
                          sport: int | None = None):
    """Exercise records for period w|m|y holding date, optionally one sport."""
    return _bad(db.workouts, period or "w", date or _today(), sport)


@app.get("/api/health/workouts/latest")
async def health_latest_workout():
    return db.latest_workout()


@app.get("/api/health/active")
async def health_active(date: str | None = None):
    """The watch's active score for the 7 days ending date."""
    return _bad(db.active_score, date or _today())


@app.get("/api/health/load")
async def health_load(date: str | None = None):
    """7-day training load from the watch's per-workout load."""
    return _bad(db.training_load, date or _today())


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


class PodcastSource(BaseModel):
    name: str
    url: str


class YoutubeSource(BaseModel):
    name: str
    channel_id: str | None = None
    url: str | None = None             # a channel page, when the id isn't known
    mode: Literal["shorts", "full", "mixed"] = "mixed"


class NewsSources(BaseModel):
    podcasts: list[PodcastSource]
    youtube: list[YoutubeSource]
    max_age_hours: float = 24


class NewsControl(BaseModel):
    action: Literal["play", "pause", "next"]


@app.get("/api/news")
async def get_news():
    return {"state": news_svc.state(), "sources": config.load()["news"], "errors": news_errors}


YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
NO_CHANNEL = "Couldn't find a YouTube channel at that address"


async def _channel_id(src: YoutubeSource) -> str:
    if src.channel_id:
        return src.channel_id
    if not src.url:
        raise HTTPException(400, f'"{src.name}" needs a channel URL or channel ID')
    if (not newsfeeds.is_web_url(src.url, https_only=True)
            or urlsplit(src.url).hostname not in YOUTUBE_HOSTS):
        raise HTTPException(400, "Use a YouTube channel address (https://www.youtube.com/...)")
    try:
        cid = newsfeeds.channel_id_from_html(await newsfeeds.fetch_text(src.url))
    except Exception as e:
        log.warning("news: channel lookup for %s failed: %s", src.url, e)
        cid = None
    if not cid:
        raise HTTPException(400, NO_CHANNEL)
    return cid


@app.post("/api/news/sources")
async def set_news_sources(req: NewsSources):
    for p in req.podcasts:
        if not newsfeeds.is_web_url(p.url, https_only=True):
            raise HTTPException(400, f'"{p.name}" needs an https:// feed address')
    youtube = [{"name": y.name, "channel_id": await _channel_id(y), "mode": y.mode}
               for y in req.youtube]
    cfg = config.load()
    cfg["news"] = {**cfg["news"], "podcasts": [p.model_dump() for p in req.podcasts],
                   "youtube": youtube, "max_age_hours": req.max_age_hours}
    config.save(cfg)
    news_wake.set()
    return {"sources": cfg["news"]}


@app.post("/api/news/control")
async def news_control(req: NewsControl):
    await getattr(news_svc, req.action)()
    return {"state": news_svc.state()}


@app.post("/api/approvals")
async def approval(req: ApprovalReq, request: Request):
    """Claude Code's PermissionRequest hook waits here for an Allow/Deny quick reply."""
    result = await approvals.request(req.tool, req.summary, gone=request.is_disconnected)
    if result["decision"] in ("allow", "deny") and req.nonce:
        # the hook ignores unsigned decisions
        result["proof"] = sign(load_key(KEY_FILE), req.nonce, result["decision"])
    return result


@app.post("/api/slides")
async def slide_mode(req: SlidesReq):
    """Slide remote on/off (the Watch tab and the tray menu)."""
    return await set_slide_mode(req.on)


@app.get("/api/gsensor")
async def gsensor_read():
    """One raw accelerometer reply (read-only shell query), for gsensor_probe.py."""
    if watch.state != "connected":
        raise HTTPException(409, "The watch isn't connected.")
    began = time.monotonic()
    try:
        raw = await watch.shell_query(gsensor.QUERY)
    except Exception as e:
        raise HTTPException(502, f"The watch didn't answer: {e}")
    return {"raw": raw, "parsed": gsensor.parse(raw), "ms": round((time.monotonic() - began) * 1000)}


@app.get("/api/workout")
async def workout_get():
    return {**workout_state(), "history": workout.store.day(Date.today())}


@app.post("/api/workout/start")
async def workout_start(req: WorkoutStartReq):
    """Start a curl workout: CMF Desk polls the watch accelerometer while a set is counting."""
    if workout.in_workout:
        raise HTTPException(409, "A workout is already running.")
    if watch.state != "connected":
        raise HTTPException(409, "Connect the watch first.")
    workout.start(req.target, sets=req.sets, weight=req.weight, unit=req.unit, rest_s=req.rest_s)
    gpoll.start()
    await broadcast_workout()
    return workout_state()


@app.post("/api/workout/finish")
async def workout_finish():
    """End the counting set early, before its target."""
    if not workout.active:
        raise HTTPException(409, "No set is running.")
    saved = await finish_set()
    return {**workout_state(), "saved": saved, "history": workout.store.day(Date.today())}


@app.post("/api/workout/next")
async def workout_next():
    """Start the next set now, skipping what's left of the rest."""
    if workout.phase != "resting":
        raise HTTPException(409, "Not resting between sets.")
    if watch.state != "connected":
        raise HTTPException(409, "Connect the watch first.")
    await _begin_set()
    return workout_state()


@app.post("/api/workout/weight")
async def workout_weight(req: WorkoutWeightReq):
    """Change the dumbbell weight for the current and later sets."""
    if not workout.in_workout:
        raise HTTPException(409, "No workout is running.")
    workout.set_weight(req.weight)
    await broadcast_workout()
    return workout_state()


@app.post("/api/workout/stop")
async def workout_stop():
    """End the whole workout, saving the counting set if it has reps."""
    _cancel_rest()
    was_on = workout.in_workout
    saved = workout.stop()
    await gpoll.stop()
    if was_on:
        await _workout_over(saved)
    await broadcast_workout()
    return {**workout_state(), "saved": saved, "history": workout.store.day(Date.today())}


@app.post("/api/workout/adjust")
async def workout_adjust(req: WorkoutAdjustReq):
    """Fix a miscount by one rep."""
    if not workout.active:
        raise HTTPException(409, "No set is running.")
    workout.adjust(req.delta)
    await _check_target()
    await broadcast_workout()
    return workout_state()


@app.post("/api/settings")
async def settings(s: Settings):
    cfg = config.load()
    new = {k: v for k, v in s.model_dump().items() if v is not None}
    for k in BODY_RANGES:
        if new.get(k) == 0:
            new[k] = None
    cfg.update(new)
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
            await _on_page_message(sock, await sock.receive_text())
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(sock)
        await _news_page_closed(sock)


async def _news_pages_changed(player_lost: bool) -> None:
    if player_lost:
        await _news_call(news_svc.on_page_gone, news_pages.can_play_video)
    else:
        await _news_call(news_svc.on_page, {"type": "news_page",
                                            "can_play_video": news_pages.can_play_video})


async def _news_page_closed(sock) -> None:
    await _news_pages_changed(news_pages.remove(sock))


async def _on_page_message(sock, text: str) -> None:
    try:
        msg = json.loads(text)
    except Exception:   # not JSON, or nested deep enough to raise RecursionError
        return
    if not isinstance(msg, dict):
        return
    if msg.get("type") == "news_page":
        await _news_pages_changed(news_pages.report(sock, bool(msg.get("can_play_video"))))
    elif msg.get("type") == "news_video" and sock is news_pages.player:
        await _news_call(news_svc.on_page, msg)


WEB = Path(__file__).resolve().parent.parent / "web"
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
