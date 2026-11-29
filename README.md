# CMF Desk

A desktop companion app for the **CMF Watch 3 Pro** on Windows 11.
Python runs the Bluetooth link in the background, and a PWA is the UI.

```
Watch ⇄ BLE ⇄ Python (Bleak + FastAPI) ⇄ WebSocket ⇄ PWA (browser / installed app)
```

## Features (MVP)
- Pair + auto-reconnect, with the key saved in `%APPDATA%\CMFDesk\config.json`
- Battery, firmware and serial number
- Sends Windows notifications to the watch (WhatsApp, Discord, Outlook, …)
- Watch music buttons control PC media (Spotify, YouTube, …); the watch shows what's playing, play/pause state and PC volume
- "Find phone" on the watch makes the laptop beep
- Weather on the watch (today, 24 hours, 6 days) for a city you type in Settings, from Open-Meteo (no account needed)
- Find watch, sync time, test notification
- Health: steps, heart rate, SpO2, stress and sleep synced from the watch every 30 minutes
  and on connect, stored only on this PC (`%APPDATA%\CMFDesk\health.db`), shown in the
  Today, Sleep and Trends tabs with local insights
- Tray icon with Open / Sync now / Start with Windows / Quit, and a reminder if the watch
  hasn't synced in 2 days

## Setup
1. Install **Python 3.11+** from python.org and tick "Add to PATH".
2. In this folder:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. **Turn off Bluetooth on your phone** (the watch only talks to one device at a time).
4. Test that the PC sees the watch:
   ```
   python scan.py                 # lists devices, find your watch's address
   python scan.py AA:BB:CC:DD:EE:FF   # dumps its services
   ```
   You should see service `0000fff0-…` and `77d4e67c-…`. If you do, the protocol matches.
5. Run the app:
   ```
   python run.py --debug
   ```
   The browser opens at http://localhost:8765. Click SCAN, then CONNECT.
   Or run it from the system tray (no console window):
   ```
   pythonw run.py --tray
   ```
   Tick **Start with Windows** in the tray menu to start it at sign-in (it then runs with
   `--no-browser`). Only one copy runs at a time; starting another opens the running one.
   Tray mode logs to `%APPDATA%\CMFDesk\cmfdesk.log`.
6. Install as an app: in Edge or Chrome, click the install icon in the address bar.
7. Allow notification access: Settings → Privacy & security → Notifications → let apps access notifications.

## Pairing notes
- First pairing asks the watch for its secret over the "shell" channel (`AT GETSECRET`). This is the same flow Gadgetbridge uses.
- If pairing fails, the watch is probably still bonded to Nothing X. Unpair it in Nothing X (or factory reset the watch), then try again.
- After pairing, the watch is linked to the PC, not your phone. To go back to the phone, re-pair in Nothing X.

## Files
| File | What it does |
|---|---|
| `backend/protocol.py` | Packet format, AES-128-CBC encryption, CRC32, command codes |
| `backend/watch.py` | BLE connection, auth handshake, features |
| `backend/notifications.py` | Reads Windows notifications (WinRT API) |
| `backend/media.py` | Media keys + laptop beep |
| `backend/weather.py` | Open-Meteo forecast → watch weather message |
| `backend/nowplaying.py` | Reads Windows now-playing + volume, keeps the watch's music screen in sync |
| `backend/server.py` | FastAPI REST + WebSocket, serves the PWA |
| `backend/healthparse.py`, `healthdb.py`, `sync.py` | Health packet parsers, SQLite store, sync engine |
| `backend/insights.py` | Local insight rules for the Trends tab |
| `backend/tray.py`, `pcactivity.py` | Tray icon, Start with Windows, last-PC-use time per night |
| `web/` | The PWA: UI, manifest and service worker |
| `scan.py` | Standalone BLE scanner/debug tool |
| `tests/` | Tests with a simulated watch: `pip install -r requirements-dev.txt`, then `python -m pytest tests` |

## Next steps
- Bundle into an .exe with PyInstaller

## Status / honesty
The protocol is ported from Gadgetbridge's CMF Watch Pro / Pro 2 code. Gadgetbridge
says the Pro 3 works with the same code but is **untested**. The tests prove the Python
port is internally consistent, not that it's been run on real hardware. Run with
`--debug` and check the log if something fails.

## License
The protocol code is ported from [Gadgetbridge](https://codeberg.org/Freeyourgadget/Gadgetbridge) (AGPL-3.0),
so this project must be AGPL-3.0 if you publish it.
