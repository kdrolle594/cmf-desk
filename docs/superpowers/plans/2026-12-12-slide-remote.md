# Slide Remote Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While **Slide remote** is on, the watch's music screen moves slides on the PC: Next / crown up = next
slide, Previous / crown down = previous slide, Play/Pause = black screen.

**Architecture:** A small `SlideRemote` (new `backend/slides.py`) maps music buttons to slide actions and sends one
virtual key. The server routes `music_button` events to it while it's on, and shows a "Slide remote" screen on
the watch instead of the PC's now-playing info. An API switch, a tray item and a Watch-tab switch turn it on and off.
No new watch command: only `MUSIC_BUTTON` (in) and `MUSIC_INFO_SET` (out), which the app already uses.

**Tech Stack:** Python 3, asyncio, FastAPI, pytest (run with `.venv\Scripts\python.exe -m pytest`), vanilla JS PWA.

**Spec:** `docs/superpowers/specs/2026-12-12-slide-remote-design.md`

## Global Constraints

- Button → action: `next`, `volume_up` → `next`; `previous`, `volume_down` → `previous`; `play`, `pause` → `blank`.
- Keys: `slide_keys = "page"` (default) sends Page Down `0x22` / Page Up `0x21`; `"arrows"` sends Right `0x27` /
  Left `0x25`. `blank` sends `B` `0x42` in both. Page and arrow keys use `KEYEVENTF_EXTENDEDKEY` (`0x1`).
- Blank state: `blank` toggles it; `next` / `previous` clear it (PowerPoint un-blacks when you move on).
- Watch screen while on: `MUSIC_INFO_SET` with playing = not blank, track `Slide remote`, artist
  `Next / Prev move slides` (or `Screen is black` while blank), volume 8 of 15 (re-sent after every action).
- Slide mode is runtime state only, never saved; it starts off. `slide_keys` is saved in config.
- While on, buttons go to slides even if "Watch controls PC media" is off; media keys and PC volume are untouched.
- Turning it off pushes the last now-playing snapshot back to the watch.
- `slides` events stay out of the replay log (a replayed old state could undo the page's fresh status).

## Review Focus

1. Slide mode off → music buttons behave exactly as before (`test_music_button_off_uses_media_keys`).
2. Slide mode on → no media key and no volume change for any of the six buttons (`test_slide_mode_sends_no_media_keys`).
3. The now-playing poller can't overwrite the slide screen while slide mode is on (`test_push_music_skips_watch_in_slide_mode`).
4. An unknown `slide_keys` value falls back to Page keys rather than crashing (`test_unknown_key_setting_uses_page_keys`).

---

### Task 1: `SlideRemote`

**Files:**
- Create: `backend/slides.py`
- Test: `tests/test_slides.py`

**Interfaces:**
- `ACTIONS: dict[str, str]`, `KEYS: dict[str, dict[str, int]]`, `VK_B`, `VOLUME_MID = 8`
- `send_key(vk: int) -> None` (Windows `keybd_event`, no-op elsewhere)
- `class SlideRemote(send_key=send_key)`: `on`, `blank`, `set(on)`, `handle(button, keys="page") -> str | None`,
  `screen() -> dict(playing, track, artist, volume)`, `state() -> dict(on, blank)`

- [x] **Step 1:** Tests for the mapping, both key settings, blank toggling, off = nothing pressed, screen text.
- [x] **Step 2:** Implement. **Step 3:** Run `tests/test_slides.py`. **Step 4:** Commit.

### Task 2: Server wiring and API

**Files:**
- Modify: `backend/server.py`, `backend/config.py` (`slide_keys: "page"` default)
- Test: `tests/test_api.py` (slide remote section)

**Interfaces:**
- `server.slides: SlideRemote`; `async push_slides()`; `async handle_slide_button(button)`
- `POST /api/slides {"on": bool}` → `{"on", "blank"}`; broadcasts `{"type": "slides", "on", "blank"}`
- `GET /api/status` → `slides: {on, blank}`, `settings.slide_keys`; `POST /api/settings` accepts `slide_keys`
- On connect: slide screen if on, else the last now-playing snapshot (as before)

- [x] **Step 1:** Tests for routing (on/off), no media keys while on, screen pushes, push_music suppression,
  restore on off, status/settings fields, bad `slide_keys` rejected (422).
- [x] **Step 2:** Implement. **Step 3:** Run the whole suite. **Step 4:** Commit.

### Task 3: Tray, PWA and README

**Files:**
- Modify: `backend/tray.py` ("Slide remote" item via the local API), `web/index.html`, `web/app.js`,
  `web/style.css`, `README.md`
- Test: `tests/test_tray.py` (`slides_enabled` / `set_slides` against a faked `urlopen`)

- [x] **Step 1:** Tests. **Step 2:** Implement. **Step 3:** Run the whole suite. **Step 4:** Commit.

### Task 4: Verify on the real watch

**Files:** none (manual; the user presses on the watch). See the checklist in the pull request and README.

- [ ] **Step 1:** Open a deck in PowerPoint (and Google Slides in the browser), start the slideshow, click into it.
- [ ] **Step 2:** Turn on **Slide remote** in the Watch tab. The watch's music screen shows "Slide remote".
- [ ] **Step 3:** Next / Previous move one slide each. Crown turns move one slide per notch, both ways, many times.
- [ ] **Step 4:** Play/Pause blacks the screen and brings it back; Next while black un-blacks and moves on.
- [ ] **Step 5:** Turn it off: the music screen shows the PC's music again and the buttons control media.
- [ ] **Step 6:** If an app ignores Page keys, switch "Slide keys" to arrows and repeat Step 3.
