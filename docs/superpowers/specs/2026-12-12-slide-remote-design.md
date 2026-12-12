# Slide remote from the watch: design

Date: 2026-12-12. Status: feature picked by the user ("Slide remote would be nice"); defaults below chosen by
the builder and open to change after the on-watch test.

## Intent
During a presentation, the watch should move slides on the PC, like a clicker: tap next/previous on the watch,
or turn the crown, and the slide changes.

## What the watch can send us (from the code, not yet checked on the real watch for this use)
- The music screen sends `MUSIC_BUTTON` (`ffff/a05d`) with one of six codes (`protocol.MUSIC_BUTTONS`): play,
  pause, next, previous, volume_up, volume_down. This is the only watch input that reaches the PC as a button.
- The watch's play/pause button sends `pause` when we told it something is playing and `play` when paused, so the
  state we push with `MUSIC_INFO_SET` decides which code a tap sends.
- The crown is not a separate packet. On the music screen it most likely changes volume, which arrives as
  volume_up / volume_down. **Unverified:** whether a crown turn sends one packet per notch, and whether the watch
  stops sending volume_up at its max level (we push the volume, so we can keep it in the middle).
- Quick replies (`a06e`) need a notification and two taps; too slow for slides. Find phone, Essential News
  controls and the watch's own apps are not used.
- No command is known that opens the music screen from the PC. The user opens it on the watch.

## Goals
- A **Slide remote** switch in the Watch tab and in the tray menu.
- While it's on, the music screen buttons drive slides instead of media:
  - **Next** and crown/volume **up** → next slide
  - **Previous** and crown/volume **down** → previous slide
  - **Play/Pause** → black screen on/off (the `B` key in PowerPoint and Google Slides)
- Keys go to whatever window has focus. Default keys are **Page Down / Page Up**, which is what USB clickers send
  and what PowerPoint, Google Slides, Keynote on the web, Acrobat and most PDF viewers accept. A setting switches to
  **Right / Left arrows** for apps that ignore Page keys.
- While it's on, the watch's music screen shows "Slide remote" and a short hint instead of the PC's now-playing
  info, with the volume bar parked in the middle so the crown can always go both ways.
- Turning it off puts the now-playing info back and the buttons control media again.

## Non-goals
- Showing the slide number or the slide's title (no way to read it from PowerPoint without its COM API; maybe later).
- Starting or ending the slideshow (F5 / Esc) from the watch.
- Detecting a slideshow and switching on automatically.
- Laser pointer, timer or notes on the watch.

## Anti-goals
- Slide mode left on by accident hijacking music buttons for days: it is **not saved**. It starts off every time
  CMF Desk starts.
- Pressing keys in some other window by surprise: nothing is pressed unless the switch is on.
- Changing the PC volume while presenting: crown turns move slides, not the volume.

## How it works
1. **`backend/slides.py` (new):** `SlideRemote` holds `on` and `blank`. `action(button)` maps a music button to
   `next`, `previous` or `blank`. `press(action, keys)` sends one virtual key (with the extended-key flag for
   Page/arrow keys) through `keybd_event`, like `media.press`. `screen()` returns what the music screen should show.
2. **Server:** a `music_button` event goes to the slide remote when it's on (whatever "Watch controls PC media"
   says), otherwise to media keys as today. After each slide action the slide screen is pushed again, which
   re-centres the volume bar. `push_music` keeps recording the now-playing snapshot but sends the slide screen
   while slide mode is on.
3. **API:** `POST /api/slides {"on": bool}` turns it on or off and pushes the right screen. `GET /api/status`
   gains `slides: {on, blank}` and `settings.slide_keys`. `POST /api/settings` accepts `slide_keys` (`page` or
   `arrows`). The server broadcasts `{"type": "slides", "on", "blank"}` so open pages update.
4. **Tray:** a "Slide remote" item, ticked from the server's state, toggled through the local API.
5. **PWA:** a switch and a key picker in the Watch tab settings.

## Left to the builder
- Names, logging and tests (mapping, key codes per setting, screen payload, routing in the server, API, tray).
- README section and file table.
