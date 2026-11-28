# Now-playing sync to the watch (small change)

## Why
The watch's music buttons send nothing until the watch is told something is playing
(confirmed on a real Pro 3, fw 1.0.1.77: no packets before MUSIC_INFO_SET, buttons work after).
The watch UI (title, play/pause icon, volume bar) shows only what we send it.

## Goal
Watch music screen mirrors what Windows is playing: track, artist, playing/paused, system volume.
Non-goals: album art, per-app volume, seeking.

## Approaches
- **Poll every 1s (picked):** read the Windows media session + master volume, send MUSIC_INFO_SET only on change. Simple, robust in asyncio.
- Event subscription (WinRT change events): slightly snappier, fiddlier threading. Not worth it for a watch.

## Design
- `backend/protocol.py`: `music_info_payload()` — 131 bytes: state (0 none / 1 paused / 2 playing), volume, volume_max, track[64], artist[64] (from Gadgetbridge). Done, tested.
- `backend/nowplaying.py`: `snapshot()` reads current GlobalSystemMediaTransportControls session (title, artist, playing) and master volume (pycaw, scaled to 0–15). `run(cb)` polls every 1s and calls `cb` on change.
- Server: push on change, on connect, and right after each watch button press (short delay so Windows catches up).
- Remove temporary `/api/music` endpoint.
- Bug fix: `Watch.connect()` closes any existing client first (connecting twice orphaned the old link → "device not found").
- New deps: `winrt-Windows.Media.Control`, `pycaw`.
