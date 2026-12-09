import asyncio

from backend.news import NewsService
from backend.newsfeeds import Item
from backend.protocol import NEWS_STATUS, Cmd


def pod(n: int) -> Item:
    return Item(id=f"p{n}", source="NPR", kind="podcast", title=f"Pod {n}",
                url=f"https://x/{n}.mp3", published=1000.0 - n, duration=300)


def vid(n: int) -> Item:
    return Item(id=f"v{n}", source="CNN", kind="youtube", title=f"Vid {n}",
                url=f"vid{n}", published=1000.0 - n, duration=60, is_short=True)


class FakePodcast:
    def __init__(self, log):
        self.log = log
        self.on_ended = None
        self.on_failed = None
        self.pos = 12.0
        self.dur = 300.0
        self.fail_play = False
        self.end_on_stop = False

    async def play(self, url):
        if self.fail_play:
            raise OSError("cannot open stream")
        self.log.append(("podcast.play", url))

    async def pause(self):
        self.log.append(("podcast.pause",))

    async def resume(self):
        self.log.append(("podcast.resume",))

    async def stop(self):
        self.log.append(("podcast.stop",))
        if self.end_on_stop:          # some players report "ended" when stopped
            self.on_ended()

    def position(self):
        return self.pos

    def duration(self):
        return self.dur


class Rig:
    """A NewsService wired to fakes that record everything in one ordered log."""

    def __init__(self, queue=()):
        self.log: list[tuple] = []
        self.t = 100.0
        self.volume = 5
        self.changes: list[dict] = []
        self.watch_up = True
        self.podcast = FakePodcast(self.log)
        self.svc = NewsService(send=self.send, podcast=self.podcast, page_send=self.page_send,
                               volume_get=self.volume_get, volume_set=self.volume_set,
                               pause_others=self.pause_others, clock=lambda: self.t,
                               sleep=self.sleep)
        self.svc.queue = list(queue)
        self.svc.on_change = self.on_change

    async def send(self, cmd, p):
        if not self.watch_up:
            raise ConnectionError("watch gone")
        self.log.append(("send", cmd, p))

    async def page_send(self, msg):
        self.log.append(("page", msg))

    async def volume_get(self):
        return self.volume

    async def volume_set(self, v):
        self.volume = v
        self.log.append(("volume_set", v))

    async def pause_others(self):
        self.log.append(("pause_others",))

    async def sleep(self, s):
        self.log.append(("sleep", s))

    async def on_change(self, st):
        self.changes.append(st)

    def sent(self):
        return [(e[1], e[2]) for e in self.log if e[0] == "send"]

    def states(self):
        return [p[1] for c, p in self.sent() if c == Cmd.NEWS_STATE]

    def clear(self):
        self.log.clear()


def run(coro):
    return asyncio.run(coro)


def test_request_replies_headset_state_volume_in_order():
    r = Rig([pod(1)])
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert [e[0] if e[0] != "send" else e[1] for e in r.log] == [
        Cmd.NEWS_HEADSET, "sleep", Cmd.NEWS_STATE, "sleep", Cmd.NEWS_VOLUME]
    assert [e[1] for e in r.log if e[0] == "sleep"] == [0.05, 0.02]
    assert r.log[0][2] == bytes([1, 1])
    assert r.log[2][2] == bytes([1, NEWS_STATUS["loaded"], 0, 0x2C, 1, 0, 0, 0])
    assert r.log[4][2] == bytes([1, 4, 5, 15, 0])


REPLY = [Cmd.NEWS_HEADSET, Cmd.NEWS_STATE, Cmd.NEWS_VOLUME]


def test_a5_ack_never_triggers_a_reply():
    r = Rig([pod(1)])
    r.t = 0.0
    run(r.svc.play())                      # pushes 90D5 at t=0
    r.clear()
    for t in (0.5, 1.6, 10.0):
        r.t = t
        run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\xa5"))
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b""))
    assert r.sent() == []


def test_a5_acks_after_a_full_reply_are_ignored():
    r = Rig([pod(1)])
    r.t = 0.0
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    r.clear()
    r.t = 0.2
    for _ in range(3):                     # the watch acks 90D7, 90D5, 90D6
        run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\xa5"))
    assert r.sent() == []


def test_request_after_gap_is_answered_even_right_after_a_tick():
    r = Rig([pod(1)])
    r.t = 0.0
    run(r.svc.play())
    r.t = 5.0
    run(r.svc.tick())                      # push at t=5
    r.clear()
    r.t = 5.1                              # the user opens News on the watch
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert [c for c, _ in r.sent()] == REPLY


def test_duplicate_request_burst_gets_one_reply():
    r = Rig([pod(1)])
    r.t = 0.0
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))   # 1 ms later
    r.t = 1.0
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))   # ~1 s later
    assert [c for c, _ in r.sent()] == REPLY


def test_requests_are_rate_limited_then_answered():
    r = Rig([pod(1)])
    r.t = 0.0
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    r.clear()
    r.t = 1.0
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.sent() == []
    r.t = 2.5
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert [c for c, _ in r.sent()] == REPLY


def test_a5_is_not_a_control():
    from backend.protocol import parse_news_control
    assert parse_news_control(b"\xa5") is None
    r = Rig([pod(1)])
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, b"\xa5"))
    assert r.sent() == [] and r.svc.status == "idle"


def test_idle_with_queue_reports_loaded_to_the_watch():
    r = Rig([pod(1)])
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.log[2][2] == bytes([1, NEWS_STATUS["loaded"], 0, 0x2C, 0x01, 0, 0, 0])
    assert r.svc.status == "idle" and r.svc.state()["status"] == "idle"


def test_idle_with_unknown_duration_reports_loaded_total_zero():
    item = Item(id="p9", source="NPR", kind="podcast", title="x", url="u", published=1.0, duration=None)
    r = Rig([item])
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.log[2][2] == bytes([1, NEWS_STATUS["loaded"], 0, 0, 0, 0, 0, 0])


def test_loaded_only_while_unplayed_news_is_queued():
    second = Item(id="p2", source="NPR", kind="podcast", title="x", url="u", published=1.0, duration=120)
    r = Rig([pod(1), second])
    r.svc.played.update({"p1", "p2"})
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.log[2][2] == bytes([1, NEWS_STATUS["idle"], 0, 0, 0, 0, 0, 0])
    r.clear()
    r.t = 200.0
    r.svc.played.discard("p2")
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.log[2][2] == bytes([1, NEWS_STATUS["loaded"], 0, 120, 0, 0, 0, 0])


def test_idle_with_empty_queue_reports_idle():
    r = Rig([])
    run(r.svc.on_watch(Cmd.NEWS_REQUEST, b"\x01"))
    assert r.log[2][2] == bytes([1, NEWS_STATUS["idle"], 0, 0, 0, 0, 0, 0])


def test_watch_play_sends_state_before_acting():
    r = Rig([pod(1), pod(2)])
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1])))
    assert r.log[0][0] == "send" and r.log[0][1] == Cmd.NEWS_STATE
    assert r.log[0][2][1] == NEWS_STATUS["playing"]
    names = [e[0] for e in r.log]
    assert names.index("pause_others") < names.index("podcast.play")
    assert ("podcast.play", "https://x/1.mp3") in r.log
    assert r.svc.status == "playing" and r.svc.current == pod(1)
    assert r.changes[-1]["status"] == "playing"

    r.clear()
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 0])))   # pause
    assert r.log[0][0] == "send" and r.log[0][2][1] == NEWS_STATUS["pause"]
    assert ("podcast.pause",) in r.log
    r.clear()
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1])))   # resume, not restart
    assert r.log[0][2][1] == NEWS_STATUS["playing"]
    assert [e[0] for e in r.log[1:]] == ["pause_others", "podcast.resume"]


def test_play_with_nothing_playable_stays_idle():
    for queue in ([], [vid(1), vid(2)]):
        r = Rig(queue)
        run(r.svc.play())
        assert r.svc.status == "idle" and r.svc.current is None
        want = "loaded" if queue else "idle"   # the watch hears loaded while news is queued
        assert r.states() == [NEWS_STATUS[want]]
        assert not any(e[0] in ("podcast.play", "page", "pause_others") for e in r.log)


def test_video_item_goes_to_page_when_allowed():
    r = Rig([vid(1), pod(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    assert ("page", {"type": "news_cmd", "action": "load", "video_id": "vid1"}) in r.log
    assert r.svc.status == "preparing"
    assert r.states() == [NEWS_STATUS["preparing"]]
    r.clear()
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 3.0, "duration": 61.0}))
    assert r.svc.status == "playing"
    assert r.sent() == [(Cmd.NEWS_STATE, bytes([1, NEWS_STATUS["playing"], 0, 61, 0, 3, 0, 0]))]
    st = r.svc.state()
    assert st["position"] == 3.0 and st["duration"] == 61.0 and st["current"]["id"] == "v1"
    r.clear()
    run(r.svc.pause())
    assert r.log[0] == ("page", {"type": "news_cmd", "action": "pause"})
    assert r.states() == [NEWS_STATUS["pause"]]


def test_item_end_marks_played_and_advances():
    async def go(r):
        await r.svc.play()
        r.podcast.on_ended()               # backend reports the end from the event loop
        for _ in range(5):
            await asyncio.sleep(0)

    r = Rig([pod(1), pod(2)])
    run(go(r))
    assert "p1" in r.svc.played
    assert r.svc.current == pod(2) and r.svc.status == "playing"
    assert ("podcast.play", "https://x/2.mp3") in r.log
    assert r.states()[-1] == NEWS_STATUS["playing"]
    assert r.sent()[-1][1][2] == 0          # track index within the unplayed queue

    # a video ending in the page advances too
    r = Rig([vid(1), pod(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "ended",
                       "position": 60.0, "duration": 60.0}))
    assert "v1" in r.svc.played and r.svc.current == pod(1)
    assert r.svc.queue == [vid(1), pod(1)]   # queue is not mutated

    # nothing left: idle
    r.clear()
    run(r.svc.next())
    assert r.svc.status == "idle" and r.svc.current is None
    assert r.states()[-1] == NEWS_STATUS["idle"]


def test_page_gone_while_playing_video_pauses():
    r = Rig([vid(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 1.0, "duration": 60.0}))
    r.clear()
    run(r.svc.on_page_gone())
    assert r.svc.status == "pause" and r.svc.can_play_video is False
    assert r.states() == [NEWS_STATUS["pause"]]
    assert r.changes[-1]["can_play_video"] is False


def test_volume_control_sets_and_reports():
    r = Rig()
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 3, 9])))
    assert r.log == [("volume_set", 9), ("send", Cmd.NEWS_VOLUME, bytes([1, 4, 9, 15, 0]))]


def test_tick_pushes_only_while_playing():
    r = Rig([pod(1)])
    run(r.svc.tick())
    assert r.sent() == []
    run(r.svc.play())
    r.clear()
    r.podcast.pos = 42.0
    run(r.svc.tick())
    assert r.sent() == [(Cmd.NEWS_STATE, bytes([1, NEWS_STATUS["playing"], 0, 44, 1, 42, 0, 0]))]
    run(r.svc.pause())
    r.clear()
    run(r.svc.tick())
    assert r.sent() == []


def test_watch_send_failure_does_not_break_player():
    r = Rig([pod(1)])
    r.watch_up = False
    run(r.svc.play())
    assert r.svc.status == "playing"
    assert ("podcast.play", "https://x/1.mp3") in r.log


def test_play_after_page_reload_loads_the_video_again():
    r = Rig([vid(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 5.0, "duration": 60.0}))
    run(r.svc.on_page_gone())
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    r.clear()
    run(r.svc.play())
    assert ("page", {"type": "news_cmd", "action": "load", "video_id": "vid1"}) in r.log
    assert ("page", {"type": "news_cmd", "action": "play"}) not in r.log
    assert r.svc.status == "preparing"
    assert r.states() == [NEWS_STATUS["preparing"]]


def test_stale_end_after_next_does_not_skip():
    async def go(r):
        await r.svc.play()
        r.podcast.end_on_stop = True
        await r.svc.next()                 # stopping p1 fires a stale "ended"
        for _ in range(5):
            await asyncio.sleep(0)

    r = Rig([pod(1), pod(2), pod(3)])
    run(go(r))
    assert r.svc.current == pod(2) and r.svc.status == "playing"
    assert r.svc.played == {"p1"}


def test_start_failure_does_not_leave_playing():
    r = Rig([pod(1)])
    r.podcast.fail_play = True
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1])))   # must not raise
    assert r.svc.status == "idle" and r.svc.current is None
    assert "p1" in r.svc.played
    assert r.states()[-1] == NEWS_STATUS["idle"]
    assert r.changes[-1]["status"] == "idle"


def test_podcast_stream_failure_marks_played_and_goes_idle():
    async def go(r):
        await r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1]))
        r.clear()
        r.podcast.on_failed()              # MediaFailed: 404, dropped connection, bad codec
        for _ in range(5):
            await asyncio.sleep(0)

    r = Rig([pod(1), pod(2)])
    run(go(r))
    assert r.svc.status == "idle" and r.svc.current is None
    assert "p1" in r.svc.played
    assert ("podcast.stop",) in r.log
    assert r.states() == [NEWS_STATUS["loaded"]]   # p2 is still unplayed
    assert r.changes[-1]["status"] == "idle"
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1])))   # the watch can carry on
    assert r.svc.current == pod(2) and r.svc.status == "playing"


def test_video_reports_for_another_video_are_ignored():
    r = Rig([vid(1), vid(2), vid(3)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.next())                      # vid2 is loading now
    assert r.svc.current == vid(2)
    r.clear()
    # a late "ended" for vid1 (or one from a second window) must not skip vid2
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "ended",
                       "position": 60.0, "duration": 60.0}))
    run(r.svc.on_page({"type": "news_video", "state": "ended", "position": 60.0,
                       "duration": 60.0}))   # no id at all
    assert r.svc.current == vid(2) and r.svc.played == {"v1"}
    assert r.log == []
    run(r.svc.on_page({"type": "news_video", "video_id": "vid2", "state": "playing",
                       "position": 1.0, "duration": 30.0}))
    assert r.svc.status == "playing"


def test_page_gone_keeps_can_play_video_when_another_page_may_play():
    r = Rig([vid(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.on_page_gone(can_play_video=True))
    assert r.svc.status == "pause"
    assert r.svc.can_play_video is True
    r.clear()
    run(r.svc.play())                      # reloads in the remaining page
    assert ("page", {"type": "news_cmd", "action": "load", "video_id": "vid1"}) in r.log


def test_video_stuck_preparing_is_dropped_by_the_tick():
    r = Rig([vid(1), vid(2)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    r.t = 0.0
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 1])))
    assert r.svc.status == "preparing"
    r.clear()
    r.t = 10.0
    run(r.svc.tick())                      # still within the watchdog time
    assert r.svc.status == "preparing" and r.log == []
    r.t = 15.0
    run(r.svc.tick())                      # no report from the page: give up on it
    assert r.svc.status == "idle" and r.svc.current is None
    assert "v1" in r.svc.played
    assert ("page", {"type": "news_cmd", "action": "pause"}) in r.log
    assert r.states() == [NEWS_STATUS["loaded"]]   # v2 is still unplayed
    assert r.changes[-1]["status"] == "idle"


def test_video_that_starts_in_time_is_not_dropped():
    r = Rig([vid(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    r.t = 0.0
    run(r.svc.play())
    r.t = 3.0
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 1.0, "duration": 60.0}))
    r.t = 30.0
    run(r.svc.tick())
    assert r.svc.status == "playing" and r.svc.current == vid(1)


def test_page_error_for_the_current_video_goes_idle():
    r = Rig([vid(1), vid(2)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    r.clear()
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "error"}))
    assert r.svc.status == "idle" and r.svc.current is None and "v1" in r.svc.played
    assert r.states() == [NEWS_STATUS["loaded"]]   # v2 is still unplayed


def test_in_flight_playing_report_after_a_pause_is_ignored():
    r = Rig([vid(1)])
    run(r.svc.on_page({"type": "news_page", "can_play_video": True}))
    run(r.svc.play())
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 1.0, "duration": 60.0}))
    r.t = 200.0
    run(r.svc.on_watch(Cmd.NEWS_CONTROL, bytes([1, 1, 0])))   # pause from the watch
    r.clear()
    r.t = 200.5                            # sent by the page before the pause reached it
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 2.0, "duration": 60.0}))
    assert r.svc.status == "pause" and r.sent() == []
    r.t = 202.0                            # later: someone pressed play in the player itself
    run(r.svc.on_page({"type": "news_video", "video_id": "vid1", "state": "playing",
                       "position": 3.0, "duration": 60.0}))
    assert r.svc.status == "playing"


# ---- pages -------------------------------------------------------------------

def test_pages_load_goes_to_the_newest_allowed_page_and_pause_to_all():
    from backend.news import NewsPages
    pages, a, b, c = NewsPages(), "A", "B", "C"
    assert pages.can_play_video is False
    assert pages.targets({"action": "load"}, [a, b, c]) == []
    assert pages.report(a, True) is False
    assert pages.report(b, True) is False
    assert pages.report(c, False) is False
    assert pages.can_play_video is True
    assert pages.targets({"action": "load"}, [a, b, c]) == [b]
    assert pages.player == b
    assert pages.targets({"action": "play"}, [a, b, c]) == [b]
    assert pages.targets({"action": "pause"}, [a, b, c]) == [a, b, c]
    assert pages.report(a, True) is False          # a re-report doesn't move the player
    assert pages.targets({"action": "play"}, [a, b, c]) == [b]
    assert pages.remove(c) is False                # a page without the player closing
    assert pages.remove(b) is True                 # the player page closing
    assert pages.player is None and pages.can_play_video is True
    assert pages.targets({"action": "play"}, [a]) == []
    assert pages.targets({"action": "load"}, [a]) == [a]
    assert pages.report(a, False) is True          # the player page losing sound permission
    assert pages.can_play_video is False


# ---- refresh ----------------------------------------------------------------

YT_XML = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
<entry><yt:videoId>{vid}</yt:videoId><title>{title}</title><published>{ts}</published></entry>
</feed>"""
POD_XML = """<rss><channel><item><title>Ep</title><guid>g1</guid>
<pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate><enclosure url="https://x/ep.mp3"/></item>
</channel></rss>"""
NOW = 1796727600.0   # 2026-12-08 11:00:00 UTC


def news_cfg(**youtube_modes):
    return {"news": {"podcasts": [{"name": "NPR", "url": "https://npr/feed"}],
                     "youtube": [{"name": n, "channel_id": f"UC{n}", "mode": m}
                                 for n, m in youtube_modes.items()],
                     "max_age_hours": 24, "played": []}}


def test_refresh_keeps_other_sources_when_one_fails():
    from backend import news

    async def fetch(url):
        if "UCBad" in url:
            raise TimeoutError("timed out")
        return YT_XML.format(vid="a1", title="Mixed vid", ts="2026-12-08T09:00:00+00:00") \
            if "UCGood" in url else POD_XML

    async def head(url):
        raise AssertionError("mixed mode never checks Shorts")

    r = Rig()
    errors = run(news.refresh(r.svc, news_cfg(Good="mixed", Bad="mixed"),
                              fetch=fetch, head=head, now=NOW))
    assert errors == {"Bad": "timed out"}
    assert {i.source for i in r.svc.queue} == {"NPR", "Good"}


def test_refresh_checks_shorts_once_and_survives_head_errors():
    from backend import news
    calls = []

    async def fetch(url):
        return YT_XML.format(vid="s1", title="Short", ts="2026-12-08T09:00:00+00:00") \
            if "UCCnn" in url else YT_XML.format(vid="e1", title="Err", ts="2026-12-08T09:00:00+00:00") \
            if "UCErr" in url else POD_XML

    async def head(url):
        calls.append(url)
        if url.endswith("e1"):
            raise OSError("reset")
        return 200

    r = Rig()
    cache: dict = {}
    run(news.refresh(r.svc, news_cfg(Cnn="shorts", Err="shorts"), fetch=fetch, head=head,
                     now=NOW, shorts_cache=cache))
    assert [i.id for i in r.svc.queue if i.kind == "youtube"] == ["yt:s1"]
    assert cache == {"s1": True}          # the failed check is not cached
    run(news.refresh(r.svc, news_cfg(Cnn="shorts", Err="shorts"), fetch=fetch, head=head,
                     now=NOW, shorts_cache=cache))
    assert calls.count("https://www.youtube.com/shorts/s1") == 1
    assert calls.count("https://www.youtube.com/shorts/e1") == 2
