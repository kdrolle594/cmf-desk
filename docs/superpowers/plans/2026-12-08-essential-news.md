# Essential News Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The watch's Essential News app controls a news player in CMF Desk that plays news podcasts (background) and YouTube videos from chosen channels (in the page).

**Architecture:** Pure modules for packets (`protocol.py`), feeds (`newsfeeds.py`) and queue (`newsqueue.py`); one `NewsService` (`news.py`) owns player state, talks to the watch, a background podcast player (`podcastplayer.py`, Windows MediaPlayer) and the page's YouTube player (over the existing WebSocket). `server.py` wires it up; `web/news.js` is the News tab.

**Tech Stack:** Python 3 (FastAPI, Bleak, winrt), urllib for HTTP, plain JS + YouTube IFrame Player API, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-essential-news-design.md`

## Global Constraints

- Only these packets go to the watch: `FFFF/90D5`, `FFFF/90D6`, `FFFF/90D7`. Never 908a, 8051 or any settings write.
- `90D7 = [01][n_headsets]` with n = 1; `90D5 = [01][status][track_index][total_s u16 LE][pos_s u16 LE][00]`; `90D6 = [01][04][vol_a][vol_b][00]`.
- Status codes: idle 0, loaded 1, preparing 2, playing 3, pause 4, ending 5, preparingPause 6, end 7.
- Reply to a News request in order 90D7, ~50 ms, 90D5, ~20 ms, 90D6. Push 90D5 on every state change and every 5 s while playing.
- `a0d6 [01][sub][arg]`: sub 1 arg 1 = play, arg 0 = pause (send 90D5 with the new status before acting); sub 3 = volume.
- Volume = Windows master volume on the existing 0..15 scale (`nowplaying.VOLUME_MAX`).
- Nothing plays until the user presses play (watch or page). Starting News pauses other playing media.
- Podcast player hidden from Windows' media controls.
- YouTube only through the official IFrame player in the page; no downloading. YouTube items are skipped when no page reports `can_play_video: true`.
- Queue: newest episode per podcast; up to 5 newest matching videos per channel within `max_age_hours` (default 24); round-robin across sources; played ids dropped (keep last 500).
- Default sources: YouTube CNN, Philip DeFranco, Our News Bahamas, ZNS Digital (mode "shorts"); podcasts NPR News Now, BBC Global News Podcast.
- Network calls: urllib in a worker thread with a timeout of 15 s, no new HTTP dependency.

## Review Focus

1. **Our own acknowledgements mistaken for requests.** The watch answers each 90D5 push with an `a0d5` whose byte 0 is 01, which looks the same as a request, so the push/answer pair would loop forever. a0d5 arriving within 1.0 s after we sent 90D5 must be ignored (Task 4 test `test_ack_after_push_is_not_a_request`).
2. **A feed that is down, slow or returns garbage.** The other sources must still fill the queue, and the error is shown per source (Task 2 `test_bad_xml_returns_empty`, Task 6 `test_refresh_keeps_other_sources_when_one_fails`).
3. **Play pressed with an empty queue, or only YouTube items and no clickable page.** Stay idle and report idle to the watch, no crash (Task 4 `test_play_with_nothing_playable_stays_idle`).
4. **Long items:** durations over 65535 s and a queue index over 255 must be capped, not overflow `struct.pack` (Task 1 `test_state_payload_caps_values`).
5. **The page closes mid-video.** The player must report pause/idle, not stay "playing" forever (Task 4 `test_page_gone_while_playing_video_pauses`).

---

### Task 1: News packets and a pytest config

**Files:**
- Create: `pytest.ini`
- Modify: `backend/protocol.py` (Cmd enum, new builders)
- Test: `tests/test_news_protocol.py`

**Interfaces:**
- Produces: `Cmd.NEWS_REQUEST=(0xFFFF,0xA0D5)`, `Cmd.NEWS_CONTROL=(0xFFFF,0xA0D6)`, `Cmd.NEWS_HEADSET_ACK=(0xFFFF,0xA0D7)`, `Cmd.NEWS_STATE=(0xFFFF,0x90D5)`, `Cmd.NEWS_VOLUME=(0xFFFF,0x90D6)`, `Cmd.NEWS_HEADSET=(0xFFFF,0x90D7)`; `NEWS_STATUS: dict[str,int]` (names above → codes); `news_state_payload(status: int, index: int, total_s: int, pos_s: int) -> bytes`; `news_volume_payload(volume: int, volume_max: int) -> bytes`; `news_headset_payload(n: int = 1) -> bytes`; `parse_news_control(p: bytes) -> tuple[str, int] | None` returning `("play", 1)`, `("pause", 0)`, `("volume", n)` or None for anything else (including payloads shorter than 3).

- [ ] **Step 1:** Add `pytest.ini` with `[pytest]` `testpaths = tests` and `norecursedirs = tools .venv` (blutter's Dart SDK under `tools/` contains unrelated test files). Run `.venv/Scripts/python -m pytest -q`; expected: 166 passed.
- [ ] **Step 2: Write the failing tests**

```python
from backend.protocol import (Cmd, NEWS_STATUS, news_state_payload, news_volume_payload,
                              news_headset_payload, parse_news_control)

def test_state_payload_layout():
    assert news_state_payload(NEWS_STATUS["playing"], 2, 300, 61) == bytes([1, 3, 2, 0x2C, 0x01, 61, 0, 0])

def test_state_payload_caps_values():
    p = news_state_payload(3, 999, 100_000, 70_000)
    assert p[2] == 255 and p[3:5] == b"\xff\xff" and p[5:7] == b"\xff\xff"

def test_volume_and_headset_payloads():
    assert news_volume_payload(7, 15) == bytes([1, 4, 7, 15, 0])
    assert news_headset_payload() == bytes([1, 1])

def test_parse_control():
    assert parse_news_control(bytes([1, 1, 1])) == ("play", 1)
    assert parse_news_control(bytes([1, 1, 0])) == ("pause", 0)
    assert parse_news_control(bytes([1, 3, 9])) == ("volume", 9)
    assert parse_news_control(bytes([1])) is None          # acknowledgement
    assert parse_news_control(bytes([1, 2, 0])) is None    # unknown sub

def test_cmd_codes():
    assert Cmd.from_codes(0xFFFF, 0xA0D5) is Cmd.NEWS_REQUEST
    assert Cmd.NEWS_STATE.value == (0xFFFF, 0x90D5)
```

- [ ] **Step 3:** Run `.venv/Scripts/python -m pytest tests/test_news_protocol.py -q`; expected FAIL (ImportError).
- [ ] **Step 4:** Implement the Cmd entries and the four functions in `backend/protocol.py` (negative values clamp to 0; volume clamps to 0..255).
- [ ] **Step 5:** Run the test file; expected PASS. Run the whole suite; expected all pass.
- [ ] **Step 6:** Commit `feat(news): news packets; pytest only collects tests/`.

### Task 2: Feeds (YouTube, podcasts, Shorts check, channel lookup)

**Files:**
- Create: `backend/newsfeeds.py`
- Test: `tests/test_newsfeeds.py`, fixtures `tests/fixtures/yt_feed.xml`, `tests/fixtures/podcast_feed.xml` (hand-written, 3 entries each)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) Item: id: str; source: str; kind: str ("podcast"|"youtube"); title: str; url: str (audio URL or video id); published: float (epoch); duration: int | None; is_short: bool | None = None`
  - `parse_youtube_feed(xml: str, source: str) -> list[Item]` (Atom: `yt:videoId`, `title`, `published`; id = `"yt:" + videoId`)
  - `parse_podcast_feed(xml: str, source: str) -> list[Item]` (RSS `item`: `enclosure@url`, `title`, `pubDate` RFC 2822, `itunes:duration` as seconds or H:MM:SS; id = `guid` or enclosure URL, prefixed `"pod:"`), newest first
  - `is_short(video_id: str, head: Callable[[str], int], cache: dict[str, bool]) -> bool` — `head(url)` returns the final HTTP status for `https://www.youtube.com/shorts/<id>` **without following redirects**; 200 → True, anything else → False; result cached
  - `channel_id_from_html(html: str) -> str | None` (first `"channelId":"UC…"` or `<meta itemprop="identifier" content="UC…">`)
  - `async fetch_text(url: str) -> str` and `async head_status(url: str) -> int` (urllib in `asyncio.to_thread`, timeout 15 s, no redirect following for `head_status`)
  - `YT_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"`

- [ ] **Step 1: Write the failing tests:** `test_parse_youtube_feed` (3 items, ids `yt:<id>`, published parsed, newest first), `test_parse_podcast_feed` (enclosure URL, duration "4:59" → 299, "300" → 300, missing → None), `test_bad_xml_returns_empty` (both parsers return `[]` on `"<oops"`), `test_is_short_uses_status_and_cache` (fake head returns 200 for "a", 303 for "b"; second call for "a" does not call head), `test_channel_id_from_html` (both patterns; None when absent).
- [ ] **Step 2:** Run; expected FAIL.
- [ ] **Step 3:** Implement with `xml.etree.ElementTree` and `email.utils.parsedate_to_datetime`.
- [ ] **Step 4:** Run; expected PASS.
- [ ] **Step 5:** Commit `feat(news): parse YouTube and podcast feeds`.

### Task 3: Queue

**Files:**
- Create: `backend/newsqueue.py`
- Test: `tests/test_newsqueue.py`

**Interfaces:**
- Consumes: `Item` (Task 2).
- Produces: `build_queue(by_source: dict[str, list[Item]], modes: dict[str, str], played: set[str], now: float, max_age_hours: float = 24, per_channel: int = 5) -> list[Item]`; `next_playable(queue: list[Item], can_play_video: bool) -> Item | None`.
- Rules: podcast source → its single newest item (if not played and within max age); YouTube source → filter by mode (`shorts`: is_short True; `full`: is_short False; `mixed`: all), then newest `per_channel` within max age, not played. Merge round-robin: each source's list sorted newest first; take one from each source in order of their newest item, repeat. `next_playable` returns the first item, skipping `kind == "youtube"` when `can_play_video` is False.

- [ ] **Step 1: Write the failing tests:** `test_one_episode_per_podcast`, `test_youtube_mode_filters` (shorts/full/mixed), `test_per_channel_cap_and_age`, `test_round_robin_interleaves` (CNN with 5 items and ZNS with 2 → order alternates CNN, ZNS, CNN, ZNS, CNN…), `test_played_items_dropped`, `test_next_playable_skips_video_without_page`.
- [ ] **Step 2:** Run; expected FAIL. **Step 3:** Implement. **Step 4:** Run; PASS.
- [ ] **Step 5:** Commit `feat(news): build the news queue`.

### Task 4: NewsService (state, watch protocol, control)

**Files:**
- Create: `backend/news.py`
- Test: `tests/test_news.py`

**Interfaces:**
- Consumes: Task 1 payload functions and Cmds; `Item`, `next_playable`.
- Produces:
  - `class PodcastBackend(Protocol)`: `async play(url: str) -> None`, `async pause()`, `async resume()`, `async stop()`, `position() -> float`, `duration() -> float | None`, `on_ended: Callable[[], None] | None`
  - `class NewsService(send: Callable[[Cmd, bytes], Awaitable[None]], podcast: PodcastBackend, page_send: Callable[[dict], Awaitable[None]], volume_get: Callable[[], Awaitable[int]], volume_set: Callable[[int], Awaitable[None]], pause_others: Callable[[], Awaitable[None]], clock: Callable[[], float] = time.monotonic, sleep=asyncio.sleep)`
  - attributes: `queue: list[Item]`, `current: Item | None`, `status: str` (key of `NEWS_STATUS`), `can_play_video: bool`, `played: set[str]`
  - `async on_watch(cmd: Cmd, p: bytes)` — NEWS_REQUEST → reply 90D7, sleep 0.05, 90D5, sleep 0.02, 90D6 (ignored if a 90D5 was sent less than 1.0 s ago: that is the watch's acknowledgement); NEWS_CONTROL → `parse_news_control`, then play/pause/volume; NEWS_HEADSET_ACK → nothing
  - `async play()`, `async pause()`, `async next()`, `async set_volume(level: int)`
  - `async on_page(msg: dict)` — `{"type":"news_page","can_play_video":bool}`, `{"type":"news_video","state":"playing|paused|ended","position":float,"duration":float}`, page disconnect → `on_page_gone()`
  - `async on_page_gone()`
  - `state() -> dict` for the UI: status, current item (as dict), position, duration, queue (first 20), can_play_video
  - `async tick()` — called every 5 s by the server: pushes 90D5 while playing
  - `on_change: Callable[[dict], Awaitable[None]] | None` — called with `state()` after every change (server broadcasts it)
- Behaviour: play with no current item → `next_playable`; none → stay idle and push 90D5 idle. Before starting: `pause_others()`. Podcast items → `podcast.play(url)`; video items → `page_send({"type":"news_cmd","action":"load","video_id":…})`. Pause/resume map to podcast or page (`"pause"`/`"play"`). Item ended (podcast `on_ended` or page `ended`) → mark played, `next()`. `on_page_gone` while a video is current → status pause, `can_play_video=False`. Every status change sends 90D5 (status first, then acting, for watch-initiated play/pause). Position/duration from the podcast backend or the last page report.

- [ ] **Step 1: Write the failing tests** with fakes recording sent packets and calls:
  - `test_request_replies_headset_state_volume_in_order` (sends NEWS_HEADSET, NEWS_STATE, NEWS_VOLUME; sleeps 0.05 then 0.02)
  - `test_ack_after_push_is_not_a_request` (push 90D5 at t=0; NEWS_REQUEST at t=0.5 → no reply; at t=1.6 → reply)
  - `test_watch_play_sends_state_before_acting` (NEWS_CONTROL [1,1,1] → first sent packet is NEWS_STATE with status playing, then podcast.play called, pause_others called before play)
  - `test_play_with_nothing_playable_stays_idle` (empty queue, and queue with only YouTube + can_play_video False)
  - `test_video_item_goes_to_page_when_allowed`
  - `test_item_end_marks_played_and_advances`
  - `test_page_gone_while_playing_video_pauses`
  - `test_volume_control_sets_and_reports` (NEWS_CONTROL [1,3,9] → volume_set(9) then NEWS_VOLUME [1,4,9,15,0])
  - `test_tick_pushes_only_while_playing`
- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement. **Step 4:** Run; PASS.
- [ ] **Step 5:** Commit `feat(news): news player service and watch protocol`.

### Task 5: Background podcast player and pausing other media

**Files:**
- Create: `backend/podcastplayer.py`
- Modify: `backend/nowplaying.py` (add `pause_others`), `requirements.txt`
- Test: `tests/test_nowplaying.py` (pause_others with fake sessions)

**Interfaces:**
- Produces: `class PodcastPlayer` implementing `PodcastBackend` (Task 4) with `winrt.windows.media.playback.MediaPlayer`; `MediaSource.create_from_uri(Uri(url))`; `player.command_manager.is_enabled = False` (hides it from Windows' media controls); `media_ended` event → `on_ended` via `loop.call_soon_threadsafe`; volume left at 1.0 (master volume controls loudness). Non-Windows: a no-op stub.
- `async nowplaying.pause_others(skip_title: str | None = None, sessions=None) -> int` — pause every GSMTC session whose status is PLAYING, except one whose media title equals `skip_title` (the page's own YouTube video); returns how many were paused. `sessions` lets tests pass fakes with `try_get_media_properties_async`, `get_playback_info`, `try_pause_async`.
- `requirements.txt`: add `winrt-Windows.Media.Playback>=2.0`, `winrt-Windows.Media.Core>=2.0` (Windows only, same marker as the others).

- [ ] **Step 1:** Failing tests `test_pause_others_pauses_playing_sessions` and `test_pause_others_skips_matching_title`.
- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement `pause_others`; install the two packages into `.venv`; implement `PodcastPlayer`. **Step 4:** Run; PASS.
- [ ] **Step 5: Manual check:** a 10-line script plays the NPR News Now enclosure URL for 5 s through `PodcastPlayer`, prints position, pauses. Confirm sound, and that the Windows volume flyout / Win+media overlay does **not** list it.
- [ ] **Step 6:** Commit `feat(news): background podcast player; pause other media`.

### Task 6: Server wiring, config, API, refresh loop

**Files:**
- Modify: `backend/config.py` (DEFAULTS `news`), `backend/watch.py` (emit `news` events), `backend/server.py`
- Test: `tests/test_api.py` (new tests), `tests/test_news.py` (refresh)

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces:
  - config `news = {"podcasts": [{"name","url"}], "youtube": [{"name","channel_id","mode"}], "max_age_hours": 24, "played": []}` with the default sources (resolve the four channel IDs once while implementing by fetching each channel page and `channel_id_from_html`; store the IDs in DEFAULTS; podcast URLs: NPR News Now `https://feeds.npr.org/500005/podcast.xml`, BBC Global News `https://podcasts.files.bbci.co.uk/p02nq0gn.rss`; verify both return audio enclosures)
  - `watch.py`: NEWS_REQUEST / NEWS_CONTROL / NEWS_HEADSET_ACK → `await self._emit("news", cmd=cmd.name, payload=p.hex())` (not "raw")
  - `async news.refresh(svc: NewsService, cfg: dict, fetch=fetch_text, head=head_status) -> dict[str, str]` — fetch all sources concurrently, errors per source returned as `{source: message}`, rebuild `svc.queue` via `build_queue`; test `test_refresh_keeps_other_sources_when_one_fails`
  - server: one `NewsService` (send = `watch.send` guarded by connected state; volume via nowplaying 0..15 helpers — add `async nowplaying.get_volume() -> int` and `async nowplaying.set_volume(level: int)` reusing `_com_thread`); `broadcast` routes `news` events to `svc.on_watch`; `svc.on_change` broadcasts `{"type":"news_state", **state}`; background task refreshes on start and every 30 min and when sources change; 5 s tick task
  - WebSocket: parse incoming text as JSON; `news_page` / `news_video` → `svc.on_page`; on disconnect of the last client → `svc.on_page_gone()`
  - REST: `GET /api/news` → `{"state": svc.state(), "sources": cfg["news"], "errors": {...}}`; `POST /api/news/sources` body `{podcasts, youtube, max_age_hours}` (YouTube entries may give `url` instead of `channel_id`; resolve via fetch + `channel_id_from_html`, 400 with a message if not found); `POST /api/news/control` body `{"action": "play"|"pause"|"next"}`
- [ ] **Step 1:** Failing API tests (with the network functions monkeypatched): `test_get_news_returns_state_and_sources`, `test_post_sources_resolves_channel_url`, `test_post_sources_unknown_channel_is_400`, `test_control_play_calls_service`; and the refresh test.
- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement. **Step 4:** Run full suite; PASS.
- [ ] **Step 5:** Commit `feat(news): wire news into the server`.

### Task 7: News tab in the page

**Files:**
- Create: `web/news.js`
- Modify: `web/index.html` (nav link `#news`, `<section class="page" data-page="news">`), `web/app.js` (route `news_state` events to news.js, expose the WebSocket for sending), `web/style.css`, `web/sw.js` (add `/news.js` to SHELL, bump `CACHE` to `cmfdesk-v6`)
- Test: `tests/js/news_format.mjs` (pure helpers)

**Interfaces:**
- Consumes: WebSocket events `news_state`, `news_cmd {action: "load"|"play"|"pause", video_id}`; REST from Task 6.
- Produces (in `news.js`, exported for the test): `fmtDuration(s: number) -> string` ("0:42", "1:02:03"), `ago(epoch: number, now: number) -> string` ("5 min ago", "2 h ago").
- Layout per the spec's sketch: player area (YouTube IFrame, 9:16 when the item is a Short, 16:9 otherwise; podcast shows title + progress), Pause/Play and Next buttons, "Up next" list, Sources list with Shorts/Full/Mixed chips and ✕, an add field accepting a YouTube channel URL/@handle or a podcast URL, per-source error text.
- Sound permission: until the first click/keypress in the page, show the banner "Click once to allow videos" and report `{"type":"news_page","can_play_video":false}`; on the first user activation send `true`. Re-send on WebSocket reconnect.
- YouTube: load `https://www.youtube.com/iframe_api` once; on `news_cmd load` create/reuse the player with `videoId`, `playerVars: {autoplay: 1, playsinline: 1}`; report `news_video` on state changes and every 2 s while playing (`state`, `position`, `duration`).

- [ ] **Step 1:** Failing JS test `tests/js/news_format.mjs` for `fmtDuration` and `ago` (run via `.venv/Scripts/python -m pytest tests/test_web_js.py -q`).
- [ ] **Step 2:** Run; FAIL. **Step 3:** Implement the tab. **Step 4:** Run; PASS.
- [ ] **Step 5: Manual check in the browser:** banner appears; after a click, Play in the page plays the top YouTube item; mode chips change the queue; adding `https://www.youtube.com/@ZNSBahamas`-style URLs works; a bad URL shows the error.
- [ ] **Step 6:** Commit `feat(news): News tab`.

### Task 8: On the real watch

**Files:** none new (fixes go to the owning task's files). Update `C:\Users\Kenne\.claude\projects\D--Freeze-Downloads-cmf-desk-cmf-desk\memory\cmf-watch-hardware-facts.md` with what's confirmed.

- [ ] **Step 1:** Start CMF Desk with `.venv\Scripts\pythonw.exe run.py`, connect the watch, open the page and click once.
- [ ] **Step 2:** Open News on the watch. Confirm in the log: `a0d5` in, 90D7/90D5/90D6 out, one acknowledgement each, **no loop**. The watch shows the player (if not, try 90D7 n=1 vs the order of packets and note it).
- [ ] **Step 3:** Press play on the watch: a Short plays in the page, the watch shows playing and progress moves. Pause from the watch. Volume from the watch changes Windows volume; note which 90D6 byte the watch shows as current and fix the order if needed.
- [ ] **Step 4:** Close the tab, press play: a podcast plays in the background, absent from Windows' media overlay. Start Spotify/another player first and confirm News pauses it; confirm the watch's Music screen still shows/controls music.
- [ ] **Step 5:** Record the findings in the memory file; commit any fixes `fix(news): …`.
