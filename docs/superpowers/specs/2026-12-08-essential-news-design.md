# Essential News on the watch (project)

## Why
The PC app replaces the Nothing X phone app. On a phone, the watch's **Essential News** app is a remote
control and progress display for news audio that the phone plays. Right now, opening News on the watch
with CMF Desk connected gets no answer. The user wants News to drive a news player on the PC: news podcasts
plus YouTube news videos from channels they choose.

## Decisions (user)
- **Content source:** CMF Desk's own sources. Nothing's news server is not used: its address and key sit
  inside a protected native security library, and we won't extract them.
- **Podcasts:** public news podcast feeds (RSS).
- **YouTube:** CNN, Philip DeFranco, Our News Bahamas and ZNS Digital to start, played in the CMF Desk page
  with YouTube's official embedded player. No downloading or audio-ripping tools.
- **Video type per source:** Shorts, full-length or mixed, chosen in CMF Desk.
- **Browser autoplay block:** a page that hasn't been clicked counts as closed: YouTube items are skipped and the
  next podcast plays. The News tab shows "Click once to allow videos"; after one click, videos play from the
  watch for as long as that tab stays open.
- **Music coexistence:** the podcast player is hidden from Windows' media controls, so the watch's Music screen
  and buttons keep controlling only the user's music. Starting News pauses other playing media. YouTube in the
  browser still shows in Windows' media list while it plays (browsers always report it); accepted.

## Goals
- Opening News on the watch shows what CMF Desk's news player is doing. The watch's play/pause and volume
  control it, and its progress display stays in sync.
- The user picks sources (podcast feeds and YouTube channels) and, for YouTube, Shorts / Full / Mixed.
- A "News" tab in the page shows the player, the queue and the sources.

## Non-goals
- Text headlines, text-to-speech, AI summaries (possible later sources).
- Downloading YouTube media, and anything from Nothing's servers.
- Watching YouTube with the CMF Desk tab closed.

## Anti-goals (failure even if it "works")
- Sending anything that changes a stored watch setting. Only the three state reports below go to the watch.
- Breaking the existing music sync, music buttons or volume control.
- Autoplaying sound unexpectedly: nothing plays until the user presses play (watch or page).

## Constraints
- Watch protocol (static analysis of Nothing X 3.10.5, never tested on the watch; full map with addresses in
  `tools/re/news-voice-protocol.md`). All cmd1 = 0xFFFF, single chunk, normal framing/encryption:
  - Watch → PC `a0d5 [01]`: News opened, wants state. Reply in order: `90d7 [01][n_headsets]` (we send n=1),
    ~50 ms later `90d5`, ~20 ms later `90d6`.
  - PC → watch `90d5 [01][status][track_index][total_s:u16 LE][pos_s:u16 LE][00]`; status idle 0, loaded 1,
    preparing 2, playing 3, pause 4, ending 5, preparingPause 6, end 7. Also sent on every player state change.
  - PC → watch `90d6 [01][04][vol_a][vol_b][00]`: media volume and maximum (which byte is which is unconfirmed).
  - Watch → PC `a0d6 [01][sub][arg]`: sub 1 = play (arg 1) / pause (arg 0); sub 3 = set volume to arg.
    The phone app sends `90d5` with the new status *before* acting.
  - The watch acknowledges our pushes with `a0d5`/`a0d6`/`a0d7` whose byte 0 is 01; those must not be
    mistaken for requests (tell them apart by length/content; the builder confirms on the watch).
  - These are new write commands to the real watch; the user approves sending them by approving this design.
- Volume: the watch's volume maps to the Windows master volume, exactly like the existing music volume
  (`backend/nowplaying.py`, 0..15).
- Python backend (FastAPI + Bleak), plain JS page served at 127.0.0.1, tray app; settings in
  `%APPDATA%/CMFDesk/config.json`. Network calls use urllib in a worker thread (as weather does).
- YouTube's embedded player only works while the CMF Desk page is open in a browser.

## Approaches
- **Podcast feeds + YouTube via the official embedded player in the page (picked).** Legitimate, shows the
  video (Shorts rely on on-screen text), robust. Cost: YouTube needs the tab open.
- Audio-only YouTube via a downloader in the background: works with the tab closed, but breaks YouTube's terms,
  breaks when YouTube changes, loses the visuals. Rejected.
- Opening each video on youtube.com and steering it through Windows media controls: least work, but no queue,
  no progress display, clumsy next-item handling. Rejected.

## Design
### Sources (config `news`)
```json
{"podcasts": [{"name": "...", "url": "<rss url>"}],
 "youtube":  [{"name": "CNN", "channel_id": "UC...", "mode": "shorts|full|mixed"}],
 "max_age_hours": 24}
```
- Defaults: the four YouTube channels above in **Shorts** mode, plus two podcast feeds the user can remove:
  NPR News Now and BBC Global News Podcast (my call: short, frequent, reputable bulletins).
- Adding a channel: the user pastes a channel URL or @handle; CMF Desk resolves it to a channel ID once
  (fetch the channel page, read its channel ID) and stores the ID.
- Fetching: YouTube's public per-channel feed `https://www.youtube.com/feeds/videos.xml?channel_id=…`
  (latest ~15 uploads, no key). Shorts vs full: a request to `https://www.youtube.com/shorts/<id>` answers
  200 for a Short and redirects for a normal video; cache the result per video id. Podcasts: standard RSS
  `<enclosure>` audio URL, title, published date, duration if given.
- Refresh on startup, every 30 min, and when sources change.

### Queue
- Each podcast contributes only its newest episode (hourly bulletins would otherwise flood the queue).
- Each YouTube channel contributes at most its 5 newest matching videos from the last `max_age_hours`.
- Channels are interleaved (round-robin by recency) so one busy channel can't fill the queue; already-played
  items are dropped (played ids remembered in config, capped). One mixed queue. (Caps and interleaving: my call.)
- If the page is closed **or not yet clicked** (no "can play sound" flag from the page over the WebSocket),
  YouTube items are skipped and the next podcast plays.

### Players
- **Podcasts:** played by the backend in the background with Windows' media player
  (`winrt-Windows.Media.Playback` MediaPlayer, streaming the enclosure URL). It works with the page closed.
  Its system media controls integration is disabled (`CommandManager.IsEnabled = False`) so it never appears
  to `nowplaying.py` or the music buttons.
- **Pausing other media:** when News starts playing, pause any other playing Windows media session (via the
  media-control API `nowplaying.py` already uses), skipping the CMF Desk browser tab's own YouTube session.
- **Page sound permission:** the page tracks whether it has had a user click (`navigator.userActivation.hasBeenActive`
  or a first-click handler) and reports `can_play_video` over the WebSocket.
- **YouTube:** played in the page with the YouTube IFrame Player API. The page reports state/position to the
  backend over the existing WebSocket, and the backend sends play/pause/next commands back the same way.
- The backend owns one `NewsPlayer` state (status, current item, index, duration, position) whichever player is
  active, and maps it to the `90d5` fields (position/duration in whole seconds, capped at 65535; index = position
  in the queue, capped at 255).

### Watch side (`backend/watch.py`, `backend/news.py`)
- New `Cmd` entries for 90d5/90d6/90d7 and a0d5/a0d6/a0d7.
- On `a0d5` request: reply 90d7, 90d5, 90d6 with the short gaps above.
- On `a0d6` sub 1: send 90d5 with the new status, then play or pause. If nothing is queued, stay idle.
  Play with nothing loaded starts the top of the queue (a podcast if the page is closed).
- On `a0d6` sub 3: set Windows master volume, then send 90d6.
- Push 90d5 on every state change, and every ~5 s while playing (my call, so the progress display stays right).

### Page: new "News" tab
```
NEWS                                   [▶ Pause] [⏭ Next]
┌──────────────────────────────┐  Now: CNN · "Storm hits Nassau"   0:42 / 0:58
│      YouTube player          │
│   (vertical for Shorts)      │  Up next
└──────────────────────────────┘   • NPR News Now · 5 min · 1 h ago
                                   • ZNS Digital · Short · 2 h ago
SOURCES
 CNN               [Shorts|Full|Mixed]  ✕
 Philip DeFranco   [Shorts|Full|Mixed]  ✕
 Our News Bahamas  [Shorts|Full|Mixed]  ✕
 ZNS Digital       [Shorts|Full|Mixed]  ✕
 NPR News Now (podcast)                 ✕
 [+ Add YouTube channel or podcast URL]
```
- API: `GET /api/news` (queue + state + sources), `POST /api/news/sources`, `POST /api/news/control`
  (play/pause/next), plus WebSocket messages for the page player.

### Tests
Hand tests on the watch also cover: music screen/buttons still control music while a podcast plays; starting
News pauses Spotify-like players.
Unit tests for: packet builders/parsers (90d5/90d6/90d7, a0d5/a0d6 incl. acknowledgements), feed parsing
(YouTube Atom and podcast RSS fixtures), the Shorts check with a fake HTTP layer, queue ordering/filtering,
state → 90d5 mapping. The watch exchange is verified by hand on the real watch.

## Left to the builder
- Module layout beyond `backend/news.py`, error handling and backoff for feeds, the played-id cap.
- How the page reports YouTube state (event-driven plus a periodic position tick).
- Whether `90d7` must report a headset (n>0) for the watch to show controls: try n=1 first.
- Confirming on the watch which `90d6` byte is current volume and how acknowledgements look.
