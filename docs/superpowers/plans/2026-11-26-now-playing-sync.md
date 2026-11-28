# Now-Playing Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The watch's music screen mirrors what Windows is playing (track, artist, play/pause, volume).

**Architecture:** A poller reads the Windows media session and master volume once a second and pushes `MUSIC_INFO_SET` to the watch on change, on connect, and after each watch button press.

**Tech Stack:** Python 3.11+, asyncio, Bleak, FastAPI, `winrt-Windows.Media.Control`, `pycaw`.

**Spec:** `docs/superpowers/specs/2026-11-26-now-playing-sync-design.md`

## Global Constraints
- Payload 131 bytes: state (0 none / 1 paused / 2 playing), volume, volume_max, track[64], artist[64]; strings ≤63 UTF-8 bytes, zero-padded.
- volume_max = 15; volume = round(master_scalar * 15).
- Poll interval 1 s; send only when the snapshot changes.
- Not a git repo: skip commit steps.

## Review Focus
- Nothing playing / no media session → state 0, empty strings, no exception.
- winrt or pycaw call raises (device unplugged, app closing mid-read) → poller logs and continues.
- Watch disconnected when a change happens → no send, no crash; next connect pushes current state.
- Button press → watch updated within ~0.5 s (re-read after short delay).
- Connecting while already connected → old client is disconnected first, no orphaned link.

---

### Task 1: Music payload ✅ (done)
`backend/protocol.py: music_info_payload(playing: bool|None, volume=0, volume_max=15, track="", artist="") -> bytes`, `Watch.set_music(playing, track, artist, volume, volume_max)`. Tests in `tests/test_protocol.py` pass.

### Task 2: Now-playing reader + poller

**Files:** Create `backend/nowplaying.py`; Test `tests/test_nowplaying.py`; Modify `requirements.txt`.

**Interfaces:**
- Produces: `@dataclass(frozen=True) class Snapshot: playing: bool|None; track: str; artist: str; volume: int` ; `async def snapshot() -> Snapshot` ; `async def run(cb: Callable[[Snapshot], Awaitable[None]], read=snapshot, interval=1.0)`.

- [ ] Step 1: Tests (inject fake `read`):
  - `test_run_calls_back_only_on_change`: reads A, A, B → cb called with [A, B].
  - `test_run_survives_read_errors`: reads raise, then A → cb called with [A].
- [ ] Step 2: Run `python -m pytest tests/test_nowplaying.py -v` → FAIL (module missing).
- [ ] Step 3: Implement. `snapshot()` uses `GlobalSystemMediaTransportControlsSessionManager.request_async()`, `get_current_session()` (None → `Snapshot(None,"","",vol)`), `try_get_media_properties_async()` for title/artist, `get_playback_info().playback_status == PLAYING`. Volume via pycaw master scalar ×15, 0 on failure. Non-Windows → `Snapshot(None,"","",0)`. Add `winrt-Windows.Media.Control>=2.0 ; sys_platform == "win32"` and `pycaw>=20240210 ; sys_platform == "win32"` to requirements; pip install.
- [ ] Step 4: Tests pass; manual: `python -c "import asyncio,backend.nowplaying as n;print(asyncio.run(n.snapshot()))"` shows the playing video.

### Task 3: Wire into server + connect fix

**Files:** Modify `backend/server.py`, `backend/watch.py`.

**Interfaces:** Consumes `nowplaying.run`, `nowplaying.snapshot`, `Snapshot`, `Watch.set_music`.

- [ ] Step 1: Test `test_connect_disconnects_existing_client` in `tests/test_protocol.py`: Watch with a fake connected client; `connect()` (with BleakClient patched to fail fast) calls the old client's `disconnect()`.
- [ ] Step 2: Run → FAIL.
- [ ] Step 3: `Watch.connect()`: if `self.client` exists, `await self.disconnect()` first. Server: module-level `last_snapshot`; `push_music(s)` stores it and, if connected, calls `watch.set_music(s.playing, s.track, s.artist, s.volume)` (exceptions logged). Lifespan starts `nowplaying.run(push_music)`. On `state == "connected"` event → push `last_snapshot`. On `music_button` → after `media.press`, `await asyncio.sleep(0.4)` then `push_music(await nowplaying.snapshot())` (spawn as task). Remove `MusicReq` and `/api/music`.
- [ ] Step 4: All tests pass; manual on watch: title shows, pause flips icon, dial moves bar.
