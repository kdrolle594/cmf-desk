"""Essential News player: the watch's News app is a remote for this service.

Podcasts play through a PodcastBackend; YouTube items play in the web page's
IFrame player. The service keeps the player state and speaks the watch protocol
(90D5 state, 90D6 volume, 90D7 headset).
"""
import asyncio
import dataclasses
import logging
import time
from typing import Awaitable, Callable, Protocol

from backend.newsfeeds import (YT_FEED, Item, fetch_text, head_status, parse_podcast_feed,
                               parse_youtube_feed)
from backend.newsqueue import build_queue, next_playable
from backend.protocol import (NEWS_STATUS, Cmd, news_headset_payload, news_state_payload,
                              news_volume_payload, parse_news_control)

log = logging.getLogger("news")

# The watch acks every 90D5 with an a0d5 that looks just like a News request.
ACK_EXPIRE = 3.0   # an a0d5 this soon after an unacked 90D5 push is that push's ack
REPLY_GAP = 2.0    # answer at most one full request per this many seconds
PAUSE_SETTLE = 1.0       # a page "playing" report this soon after a pause was sent before it
PREPARE_TIMEOUT = 15.0   # a video the page hasn't reported on by then is dropped
ACTIVE = ("playing", "preparing")


class PodcastBackend(Protocol):
    on_ended: Callable[[], None] | None
    on_failed: Callable[[], None] | None    # the stream broke after play() returned

    async def play(self, url: str) -> None: ...
    async def pause(self) -> None: ...
    async def resume(self) -> None: ...
    async def stop(self) -> None: ...
    def position(self) -> float: ...
    def duration(self) -> float | None: ...


class NewsService:
    def __init__(self, send: Callable[[Cmd, bytes], Awaitable[None]], podcast: PodcastBackend,
                 page_send: Callable[[dict], Awaitable[None]],
                 volume_get: Callable[[], Awaitable[int]],
                 volume_set: Callable[[int], Awaitable[None]],
                 pause_others: Callable[[], Awaitable[None]],
                 clock: Callable[[], float] = time.monotonic, sleep=asyncio.sleep,
                 volume_max: int = 15):
        self._send = send
        self.podcast = podcast
        self._page_send = page_send
        self._volume_get = volume_get
        self._volume_set = volume_set
        self._pause_others = pause_others
        self._clock = clock
        self._sleep = sleep
        self.volume_max = volume_max

        self.queue: list[Item] = []
        self.current: Item | None = None
        self.status = "idle"
        self.can_play_video = False
        self.played: set[str] = set()
        self.on_change: Callable[[dict], Awaitable[None]] | None = None

        self._started = False          # current item has been started (pause/play resumes)
        self._index = 0                # track index of the current item for 90D5
        self._video_pos = 0.0
        self._video_dur: float | None = None
        self._last_state_at: float | None = None
        self._unacked = 0              # 90D5 pushes the watch hasn't acked yet
        self._last_reply_at: float | None = None
        self._preparing_since = 0.0
        self._paused_at: float | None = None
        self._end_tasks: set[asyncio.Task] = set()
        podcast.on_ended = self._podcast_ended
        podcast.on_failed = self._podcast_failed

    # ---- watch -------------------------------------------------------------

    async def on_watch(self, cmd: Cmd, p: bytes) -> None:
        if cmd == Cmd.NEWS_REQUEST:
            now = self._clock()
            if self._unacked and now - self._last_state_at < ACK_EXPIRE:
                self._unacked -= 1         # the ack of an earlier push
                return
            self._unacked = 0
            if self._last_reply_at is not None and now - self._last_reply_at < REPLY_GAP:
                return                     # just answered: the watch is up to date
            self._last_reply_at = now
            await self._watch_send(Cmd.NEWS_HEADSET, news_headset_payload(1))
            await self._sleep(0.05)
            await self._push_state()
            await self._sleep(0.02)
            await self._push_volume(await self._volume_get())
        elif cmd == Cmd.NEWS_CONTROL:
            ctl = parse_news_control(p)
            if ctl is None:
                return
            action, arg = ctl
            if action == "play":
                await self._play(from_watch=True)
            elif action == "pause":
                await self._pause(from_watch=True)
            else:
                await self.set_volume(arg)

    async def _watch_send(self, cmd: Cmd, p: bytes) -> None:
        try:
            await self._send(cmd, p)
        except Exception as e:   # the watch may be disconnected; the player carries on
            log.warning("news: send %s failed: %s", cmd, e)

    async def _push_state(self) -> None:
        now = self._clock()
        if self._last_state_at is None or now - self._last_state_at >= ACK_EXPIRE:
            self._unacked = 0              # earlier acks were lost
        self._unacked += 1
        self._last_state_at = now
        await self._watch_send(Cmd.NEWS_STATE, news_state_payload(
            NEWS_STATUS[self.status], self._index if self.current else 0,
            int(self._duration() or 0), int(self._position())))

    async def _push_volume(self, level: int) -> None:
        await self._watch_send(Cmd.NEWS_VOLUME, news_volume_payload(level, self.volume_max))

    async def _changed(self) -> None:
        if self.on_change is not None:
            await self.on_change(self.state())

    # ---- control -----------------------------------------------------------

    async def play(self) -> None:
        await self._play(from_watch=False)

    async def pause(self) -> None:
        await self._pause(from_watch=False)

    async def _play(self, from_watch: bool) -> None:
        if self.status in ACTIVE:
            await self._push_state()
            return
        if self.current is not None and self.current.kind == "youtube" and not self.can_play_video:
            self._drop_current()          # no page to play it in; it stays in the queue
        if self.current is None and not self._select():
            self.status = "idle"
            await self._push_state()
            await self._changed()
            return
        target = "preparing" if self.current.kind == "youtube" and not self._started else "playing"
        if target == "preparing":
            self._preparing_since = self._clock()
        if from_watch:
            self.status = target
            await self._push_state()
        await self._pause_others()
        item = self.current
        try:
            if self._started:
                await self._resume_current()
            else:
                await self._start_current()
                self._started = True
        except Exception as e:
            await self._fail(item, e)
            return
        if not from_watch:
            self.status = target
            await self._push_state()
        await self._changed()

    async def _pause(self, from_watch: bool) -> None:
        if self.current is None or self.status not in ACTIVE:
            await self._push_state()
            return
        if from_watch:
            self.status = "pause"
            await self._push_state()
        if self.current.kind == "podcast":
            await self.podcast.pause()
        else:
            self._paused_at = self._clock()
            await self._page_send({"type": "news_cmd", "action": "pause"})
        if not from_watch:
            self.status = "pause"
            await self._push_state()
        await self._changed()

    async def next(self) -> None:
        if self.current is not None:
            self.played.add(self.current.id)
            if self.current.kind == "podcast":
                await self.podcast.stop()
            else:
                await self._page_send({"type": "news_cmd", "action": "pause"})
            self._drop_current()
        self.status = "idle"
        await self._play(from_watch=False)

    async def set_volume(self, level: int) -> None:
        level = max(0, min(int(level), self.volume_max))
        await self._volume_set(level)
        await self._push_volume(level)
        await self._changed()

    def _select(self) -> bool:
        unplayed = [i for i in self.queue if i.id not in self.played]
        item = next_playable(unplayed, self.can_play_video)
        if item is None:
            return False
        self.current = item
        self._index = unplayed.index(item)
        self._started = False
        self._video_pos, self._video_dur = 0.0, None
        return True

    def _drop_current(self) -> None:
        self.current = None
        self._started = False
        self._index = 0
        self._video_pos, self._video_dur = 0.0, None

    async def _start_current(self) -> None:
        if self.current.kind == "podcast":
            await self.podcast.play(self.current.url)
        else:
            await self._page_send({"type": "news_cmd", "action": "load",
                                   "video_id": self.current.url})

    async def _resume_current(self) -> None:
        if self.current.kind == "podcast":
            await self.podcast.resume()
        else:
            await self._page_send({"type": "news_cmd", "action": "play"})

    # ---- item end ----------------------------------------------------------

    def _spawn(self, coro) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._end_tasks.add(task)
        task.add_done_callback(self._end_tasks.discard)

    def _podcast_ended(self) -> None:
        self._spawn(self._item_ended(self.current))

    def _podcast_failed(self) -> None:
        self._spawn(self._item_failed(self.current, "the stream failed"))

    async def _item_failed(self, item: Item | None, why) -> None:
        try:
            if item is not None and self.current is item:
                await self._fail(item, why)
        except Exception:
            log.exception("news: dropping %s failed", item.id)

    async def _fail(self, item: Item, why) -> None:
        """A broken item: mark it played so it is not retried forever, and go idle
        (advancing could run through a whole queue of items failing the same way)."""
        log.warning("news: cannot play %s: %s", item.id, why)
        self.played.add(item.id)
        if self.current is not item:
            return
        if item.kind == "podcast":
            await self.podcast.stop()
        else:
            await self._page_send({"type": "news_cmd", "action": "pause"})
        self._drop_current()
        self.status = "idle"
        await self._push_state()
        await self._changed()

    async def _item_ended(self, item: Item | None) -> None:
        """Advance only if the item that ended is still current (ignores stale end signals)."""
        try:
            if item is not None and self.current is item:
                await self.next()
        except Exception:
            log.exception("news: advancing after %s ended failed", item.id)

    # ---- page --------------------------------------------------------------

    async def on_page(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "news_page":
            self.can_play_video = bool(msg.get("can_play_video"))
            await self._changed()
        elif kind == "news_video":
            # Only reports about the current video count: a late "ended" from before a Next,
            # or one from another window, must not skip the item playing now.
            if (self.current is None or self.current.kind != "youtube"
                    or msg.get("video_id") != self.current.url):
                return
            if msg.get("state") == "error":    # the page couldn't load the player
                await self._fail(self.current, "the page couldn't play it")
                return
            self._video_pos = float(msg.get("position") or 0)
            self._video_dur = float(msg.get("duration") or 0) or None
            state = msg.get("state")
            if state == "ended":
                await self._item_ended(self.current)
                return
            new = {"playing": "playing", "paused": "pause"}.get(state)
            if (new == "playing" and self.status == "pause" and self._paused_at is not None
                    and self._clock() - self._paused_at < PAUSE_SETTLE):
                new = None                 # in flight before the pause reached the page
            if new is not None and new != self.status:
                self.status = new
                await self._push_state()
            await self._changed()

    async def on_page_gone(self, can_play_video: bool = False) -> None:
        """The page holding the video player went away. can_play_video: whether another
        open page may still play video."""
        self.can_play_video = can_play_video
        if self.current is not None and self.current.kind == "youtube":
            self._started = False   # the next page has nothing loaded: play must load again
            if self.status in ACTIVE:
                self.status = "pause"
                await self._push_state()
        await self._changed()

    # ---- state -------------------------------------------------------------

    def _position(self) -> float:
        if self.current is None:
            return 0.0
        if self.current.kind == "podcast":
            return self.podcast.position()
        return self._video_pos

    def _duration(self) -> float | None:
        if self.current is None:
            return None
        if self.current.kind == "podcast":
            return self.podcast.duration()
        return self._video_dur

    async def tick(self) -> None:
        if (self.status == "preparing" and self.current is not None
                and self._clock() - self._preparing_since >= PREPARE_TIMEOUT):
            # The page never started it: the player script didn't load, autoplay was
            # blocked, the page went quiet. Don't leave the watch on "preparing" forever.
            await self._fail(self.current, "the page never started the video")
        elif self.status == "playing":
            await self._push_state()

    def state(self) -> dict:
        return {
            "status": self.status,
            "current": dataclasses.asdict(self.current) if self.current else None,
            "position": self._position(),
            "duration": self._duration(),
            "queue": [dataclasses.asdict(i) for i in self.queue[:20]],
            "can_play_video": self.can_play_video,
        }


class NewsPages:
    """The open pages: which may play video (sound unlocked by a click) and which one holds
    the player. load/play go to that one page only, so two windows never both play; pause
    goes to every page. Sockets are opaque here."""

    def __init__(self) -> None:
        self._allowed: dict = {}    # sockets that may play video, most recently allowed last
        self.player = None          # the socket the current video was loaded into

    @property
    def can_play_video(self) -> bool:
        return bool(self._allowed)

    def report(self, sock, can_play: bool) -> bool:
        """A page reported its sound permission. True when that took away the player page."""
        if can_play:
            self._allowed.setdefault(sock, None)
            return False
        self._allowed.pop(sock, None)
        return self._lose(sock)

    def remove(self, sock) -> bool:
        """A page closed. True when it held the player."""
        self._allowed.pop(sock, None)
        return self._lose(sock)

    def _lose(self, sock) -> bool:
        if self.player is not None and sock is self.player:
            self.player = None
            return True
        return False

    def targets(self, msg: dict, socks) -> list:
        action = msg.get("action")
        if action == "load":
            self.player = next(reversed(self._allowed), None)
        if action in ("load", "play"):
            return [self.player] if self.player is not None else []
        return list(socks)


# ---- feeds -----------------------------------------------------------------

SHORTS_URL = "https://www.youtube.com/shorts/{}"
_shorts_cache: dict[str, bool] = {}   # video id -> is a Short; kept across refreshes


async def _is_short(video_id: str, head, cache: dict[str, bool]) -> bool | None:
    """Like newsfeeds.is_short with an async check; None (and nothing cached) when it fails."""
    if video_id not in cache:
        try:
            cache[video_id] = await head(SHORTS_URL.format(video_id)) == 200
        except Exception as e:
            log.debug("news: Shorts check for %s failed: %s", video_id, e)
            return None
    return cache[video_id]


async def _load(kind: str, src: dict, fetch, head, cache: dict[str, bool],
                oldest: float) -> list[Item]:
    if kind == "podcast":
        return parse_podcast_feed(await fetch(src["url"]), src["name"])
    items = parse_youtube_feed(await fetch(YT_FEED.format(src["channel_id"])), src["name"])
    if src.get("mode", "mixed") not in ("shorts", "full"):
        return items
    # Only recent videos can be queued, so only they need the (one request per video) check.
    return [dataclasses.replace(i, is_short=await _is_short(i.url, head, cache))
            if i.published >= oldest else i for i in items]


async def refresh(svc: NewsService, cfg: dict, fetch=fetch_text, head=head_status,
                  now: float | None = None,
                  shorts_cache: dict[str, bool] | None = None) -> dict[str, str]:
    """Re-reads every source in cfg["news"] and rebuilds svc.queue. Returns {source: error}."""
    news = cfg["news"]
    now = time.time() if now is None else now
    max_age = news.get("max_age_hours", 24)
    cache = _shorts_cache if shorts_cache is None else shorts_cache
    sources = ([("podcast", s) for s in news.get("podcasts", [])]
               + [("youtube", s) for s in news.get("youtube", [])])
    results = await asyncio.gather(
        *(_load(kind, src, fetch, head, cache, now - max_age * 3600) for kind, src in sources),
        return_exceptions=True)
    by_source, errors = {}, {}
    for (_, src), res in zip(sources, results):
        if isinstance(res, Exception):
            errors[src["name"]] = str(res) or type(res).__name__
        elif isinstance(res, BaseException):   # cancelled: don't swallow it
            raise res
        else:
            by_source[src["name"]] = res
    modes = {s["name"]: s.get("mode", "mixed") for s in news.get("youtube", [])}
    svc.queue = build_queue(by_source, modes, svc.played, now, max_age)
    return errors
