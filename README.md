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
  and on connect, stored only on this PC (`%APPDATA%\CMFDesk\health.db`). The Health tab
  shows cards for today's activity (steps and calorie rings), heart rate, blood oxygen, sleep and
  stress; each opens a detail screen with day, week, month and year views and a calendar. Step and
  calorie goals and metric or imperial units (km or miles, cm or ft and in, kg or lb) are set in
  the Watch tab. A Body screen takes your height, weight, age and optional waist and shows your
  waist-to-height ratio (shown first, because it counts where fat sits) and BMI, as screening
  guides, not medical advice. Trends shows longer-term charts and local insights
- Approve or deny Claude Code permission prompts from the watch with a quick reply
- Slide remote: the watch's music buttons and crown move slides during a presentation
- Curl counter: counts dumbbell curls live from the watch accelerometer, in sets with weight and rest
  time, and says out loud when a set or rest ends (Workout tab)
- Tray icon with Open / Sync now / Start with Windows / Approve from watch / Slide remote / Quit, and a reminder if the watch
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
6. Make a desktop shortcut (once), so you don't need the commands next time:
   ```
   .venv\Scripts\python.exe make_shortcut.py
   ```
   Double-click **CMF Desk** on the desktop to start it in the tray and open the app. Double-clicking
   it again while it runs just opens the page. On Ubuntu, run `.venv/bin/python make_shortcut.py`
   instead; that shortcut runs in a terminal window you close to quit.
7. Install as an app (optional): in Edge or Chrome, click the install icon in the address bar.
8. Allow notification access: Settings → Privacy & security → Notifications → let apps access notifications.

## Approve Claude Code prompts from the watch
When Claude Code on this PC asks for permission, the watch buzzes with a notification titled
**Claude Code** showing what Claude wants to do (for example the command, or `Edit app.py`, or
`Fetch example.com`). Long text is shortened to fit the watch. Open it and pick a quick reply:
- **Allow** approves this one request (not "don't ask again"). **Deny** denies it, and Claude
  Code is told "Denied from the watch". The watch then shows "successful".
- A tap that no longer counts (the request was already answered, timed out, or answered at the
  PC) gets a failure message on the watch and changes nothing.
- The normal prompt stays on the PC the whole time. Answering it there, or just touching the
  keyboard or mouse, ends the watch request.
- If nobody answers within 60 s, the PC prompt handles it.
- Only one request waits at a time; a second prompt meanwhile goes to the PC only. Questions
  (`AskUserQuestion`) and plan approvals (`ExitPlanMode`) never go to the watch.
- The notification stays on the watch after you answer (the watch has no way to remove it
  remotely); dismiss it there with Ignore.
- CMF Desk sets the watch's quick replies to exactly **Allow** and **Deny** when the watch
  connects (it only writes them if they differ), so those are the only replies offered.
- Turn it off with **Approve Claude Code prompts from the watch** in the Watch tab settings, or
  **Approve from watch** in the tray menu.

To set it up, add this hook to `~/.claude/settings.json` (merge it with any hooks you already
have; adjust the paths to where CMF Desk lives):
```json
{
  "hooks": {
    "PermissionRequest": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "C:/path/to/cmf-desk/.venv/Scripts/python.exe",
            "args": ["C:/path/to/cmf-desk/claude_hook.py"],
            "timeout": 90
          }
        ]
      }
    ]
  }
}
```
If CMF Desk isn't running or the watch isn't connected, the hook returns at once and the
normal prompt works as before. CMF Desk signs each allow and deny with a secret it keeps in
`%APPDATA%\CMFDesk\approval.key`, so no other program listening on the port can answer a prompt.

## Slide remote
Use the watch like a presentation clicker.
1. Start your slideshow (PowerPoint, Google Slides, a PDF…) and click into it so it has focus.
2. Turn on **Slide remote** in the Watch tab settings, or in the tray menu.
3. Open the music screen on the watch. It shows **Slide remote** instead of your music.
   - **Next**, or turning the crown up: next slide
   - **Previous**, or turning the crown down: previous slide
   - **Play/Pause**: black screen on or off (moving to another slide also brings it back)
4. Turn it off when you're done. The watch shows your music again and the buttons control media.

The keys go to whichever window has focus. **Slide keys** in the settings picks Page Down / Page Up
(what USB clickers send, the default) or Right / Left arrows. Slide remote always starts off when
CMF Desk starts, so it can't take over the music buttons by accident.

## Curl counter
Counts dumbbell curls from the watch's accelerometer. It assumes you curl both arms at once: it
reads the arm that wears the watch, the weight is per dumbbell, and the total lifted counts both dumbbells.
1. Connect the watch and open the **Workout** tab. Set the plan: sets, reps per set, dumbbell
   weight per dumbbell (lb or kg) and rest time. The page remembers it for next time.
2. Let your arm hang straight and still, then press **Start workout**. The first second of each set
   sets the "arm straight" position.
3. Curl. The count goes up at the bottom of each rep. When a set reaches its reps it ends by
   itself: CMF Desk says "Set 1 done. 12 curls at 25 pounds each. Rest 60 seconds." and the watch buzzes.
4. The rest counts down. CMF Desk says "10 seconds", then at 3 seconds "Rest over. Arm down for set 2
   of 3". At 0:00 it beeps twice, says "Go", the watch buzzes and counting starts, so a curl started at
   0:00 counts. **Start next set** skips the rest.
5. After the last set it says "Workout done" with the total.

- **−1 / +1** fix a miscount. **Finish set** ends a set early (and is how sets end when Reps per set
  is empty). **End workout** stops everything and saves the set that's counting.
- A set with no reps isn't saved; the workout waits on the same set until you start it again.
- You can change the weight during a workout; it applies to the set that's counting and later ones.
- Turn off **Speak when a set or rest ends** to keep it quiet. The voice is the browser's own
  (Windows' speech voices), so it needs no install and nothing leaves the PC. If CMF Desk is open in
  two windows, both speak.
- Every set's watch readings are saved to `%APPDATA%\CMFDesk\curl-logs\` (newest 30 kept), so a
  miscounted set can be sent in to tune the counter. They stay on the PC.
- Today's list shows each set with its weight, and the day's total weight lifted (both dumbbells).

CMF Desk reads the accelerometer with the read-only `AT GETGSENSOR` query, about 5 times a second,
and only while a set is running. To check what your watch sends, run `python gsensor_probe.py` with
CMF Desk running; it logs 20 s of readings to `%APPDATA%\CMFDesk\gsensor-<time>.log`.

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
| `backend/slides.py` | Slide remote: watch music buttons to Page Up / Page Down (or arrows) and black screen |
| `backend/gsensor.py`, `reps.py`, `workouts.py` | Curl counter: accelerometer polling, rep counting, sets, rest and saved sets |
| `gsensor_probe.py` | Read-only accelerometer probe through the running app |
| `backend/approvals.py`, `claude_hook.py` | Watch quick-reply approvals for Claude Code prompts, and the hook script |
| `web/` | The PWA: UI, manifest and service worker |
| `scan.py` | Standalone BLE scanner/debug tool |
| `health_check.py` | Read-only report of synced health data: packet counts and dates, hex of packets not decoded yet, the day's activity records (`python health_check.py [--date YYYY-MM-DD]`) |
| `make_shortcut.py` | Puts a CMF Desk shortcut on the desktop (Windows .lnk, Linux .desktop) |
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
