# Stage 1: Health foundation (design)

## Intent
The PC app **fully replaces the Nothing X phone app** for the user's CMF Watch 3 Pro (fw 1.0.1.77). So this app is the only place their health history lives. Stage 1 makes the app:
- run all the time and sync the watch on its own
- keep every reading safely
- show the data on three pages: **Today**, **Sleep** and **Trends**

Trends must **explain** the data, not just chart it. The user uses the PC daily for several hours.

## Goals
- Sync health data automatically: on connect, then every 30 minutes, plus a manual "Sync now".
- Never lose data. Store it in SQLite, and keep every sync's raw packets so data can be re-parsed later.
- The app starts with Windows and runs from a tray icon. The browser/PWA UI opens from the tray.
- Three health tabs in the existing web UI, plus the existing device/settings page as a "Watch" tab.
- Built-in, local insights on Trends (statistics plus sentence templates).

## Non-goals
- Gait analysis. The user skipped it, because the watch accelerometer only refreshes at about 5 Hz.
- Workouts and GPS. They aren't decoded yet and we haven't seen one.
- Cloud or AI insights. They may come later as an add-on.
- Export, multiple watches, multiple users.
- Live heart rate. Its opcode is undocumented, and the user's rule is that we don't guess.

## Anti-goals (a failure even if it works)
- Any health data leaving the PC.
- Losing data the watch has already handed over. The watch appears to send each record only once (see Constraints).
- Insights that read as medical advice, or that claim a pattern from too little data.
- Sending any `SET…` factory-shell command, or any watch-face change. This is the user's standing rule.

## Constraints (verified on the user's watch)
- **Sync handshake:**
  1. Send `ACTIVITY_FETCH_1` (ffff/8005, payload A5).
  2. The watch replies `ACK_1` = 01.
  3. Send `ACTIVITY_FETCH_2` (ffff/9057, A5).
  4. The watch sends data packets.
  5. `ACK_1` = 02 means done. A full day took about 4 s.
- **The watch probably only sends new data.** The first sync returned data from 11-25 23:50 onward only. This is seen in one sync and not proven. `ACK_2`'s timestamp (19:00 local) doesn't match that start, so its meaning is unknown: store it, don't rely on it. Either way, treat each record as possibly arriving only once. **Persist every packet as soon as it is received, before parsing.** Parsing bugs can then be fixed by re-parsing.
- **Record formats.** All little-endian. Timestamps are UTC unix seconds (see Resolved).
  - `ACTIVITY_DATA` (0056/0001): 32-byte records `<I ts, i steps, i distance_m, i calories(cal), 16 unknown>`. Records are **hourly snapshots of the day's running totals**, plus one partial "now" record. They reset at midnight. 327942 cal means 328 kcal.
  - `HEART_RATE_MANUAL_AUTO` (0053/0001) and `HEART_RATE_WORKOUT` (00e0/0001): 8-byte `<I ts, i bpm>`. Duplicate timestamps occur.
  - `HEART_RATE_RESTING` (00da/0001): `<I ts, B bpm>` (5 bytes seen).
  - `SPO2` (0055/0001) and `STRESS` (009d/0001): 8-byte `<I ts, i value>`.
  - `SLEEP_DATA` (0058/0001): header `<I session_start, I wake, 10 bytes meta>`, then 8-byte stages `<I ts, h duration_s, h stage>`. **Stage codes: 1 deep, 2 light, 3 REM, 4 awake.** The user verified these against the watch screen. The same session is **resent as growing snapshots**: keep the latest per `session_start`.
  - Unknown packets (0155/0001, ffff/a0c1): store the raw bytes, don't parse.
- **Threading:** pycaw/comtypes must stay on their dedicated COM thread. Importing them on the asyncio thread breaks Bleak.
- **One link at a time:** `Watch.connect()` already guards against two connects running at once. Keep that.
- **First sync's data** exists only in `%APPDATA%\CMFDesk\raw-sync\2026-11-26-first-sync.log`, as debug log lines like `watch DEBUG rx SLEEP_DATA <hex>`. It must be imported.
- **Stack:** Python 3.11+ (venv runs 3.14), FastAPI, Bleak, vanilla JS PWA, no build step. Stdlib `sqlite3`.

## Approaches considered
**Insights** (the user picked option 1):
1. **Built-in statistics plus templates, all local.** Picked. It's private, works offline, costs nothing and is deterministic.
2. An AI writes insights from the data. Rejected: health data would leave the PC, it costs money, and it can overstate patterns.
3. Hybrid with AI phrasing. Possible later, without redoing option 1.

**Background running:**
- **Tray icon process that hosts the server (picked).** `pystray` + Pillow run uvicorn in a thread. It's simple and the user can see it.
- A Windows service. Rejected: services can't easily use the user's Bluetooth session or notifications.

**Charts:**
- **Hand-drawn SVG, as in the approved mockups (picked).** No dependency, works offline, matches the look.
- A chart library. Rejected: it adds a dependency and is restyled more slowly.

## Decided with the user
- **Layout A: tabs.** Today | Sleep | Trends | Watch. The mockups are in `.superpowers/brainstorm/253-1795743433/content/`:
  - `health-layout.html` (option A)
  - `health-charts-v2.html` (chart styles)
  - `trends-gait.html` (Trends; ignore its Gait tab)
- **Visual style:** the existing app look. Black background, Doto dot-matrix numbers, Space Mono text, red `#d71921` used only for "now" markers. Sleep stages use a blue ordinal ramp, already validated for colour-blind readers on `#0b0b0b`: awake `#cce3fd`, REM `#6aabf1`, light `#2370cd`, deep `#1757ac`. Comparison series are grey `#6e6e6e`.
- **Today tab:**
  - big step count
  - a switch between **Hourly bars** (today next to the comparison day; the top 3 hours labelled) and **Running total** (two lines, each labelled at its end). The last choice is remembered.
  - compare presets **Yesterday** and **Average**, plus **Pick a day…**, which can choose **any** past day with data
  - a sentence like "268 fewer than yesterday by 7 pm"
  - tiles for distance, kcal, resting HR, and SpO2 average
- **Sleep tab:** last night by default, plus **Pick a night…**. It shows the total duration, the start and wake times, a hypnogram with labelled rows (Awake/REM/Light/Deep) and hour marks, and stage-total bars.
- **Trends tab:** one range switch for the whole page: **4 weeks / 3 months / 1 year / All**.
  - **Insight sentences come first.** Each one has a small chart as evidence.
  - Then six charts: steps/day, sleep duration, resting HR, SpO2, stress, deep sleep. Each chart shows a thin daily line, a bold weekly-average line, the current average, and the change against the previous period of the same length.
- **Sync cadence:** on connect, every 30 min, and "Sync now".
- **A night** is every sleep session that starts between 20:00 and 08:00, merged into one. Sessions starting 08:00–20:00 are naps: they are shown separately and left out of trends and insights.
- **"Not synced lately"** appears as a Windows notification on the PC, not on the watch.

## Design

### Storage: `%APPDATA%\CMFDesk\health.db` (SQLite, WAL)
- `raw_packet(id, sync_id, received_at, cmd1, cmd2, payload BLOB)`: every decrypted data packet, written immediately.
- `sync(id, started_at, finished_at, status, since_ts, counts_json)`
- `activity(ts PK, steps, distance_m, calories)`: the raw running totals. Hourly steps are computed as differences within each local day.
- `heart_rate(ts PK, bpm)`, `resting_hr(ts PK, bpm)`, `spo2(ts PK, pct)`, `stress(ts PK, value)`: inserted with `INSERT OR REPLACE`, which also removes duplicates.
- `sleep_session(start PK, wake, meta BLOB)` and `sleep_stage(session_start, ts, duration_s, stage, PK(session_start, ts))`. **Merge, never delete** (builder's call, made in review). Stages are upserted on `(session_start, ts)`, and `wake` takes the latest value. If a sync catches a night still in progress and a later sync only sends the rest, nothing is lost.
- `pc_activity(night DATE PK, last_input_ts)`: the time of the last keyboard or mouse input before 04:00 each night. It feeds the "late PC use vs sleep" insight.
- `meta(key PK, value)`: schema version and last successful sync time.

### Backend modules
- `backend/healthdb.py`: schema, migrations, inserts, and query helpers. Day boundaries use the PC's local time zone.
- `backend/healthparse.py`: pure functions that turn `(cmd, payload)` into rows. They are tested with the real packets in the first-sync log.
- `backend/sync.py`: runs a sync through `Watch`.
  - It records each data packet to `raw_packet` before parsing.
  - It finishes on `ACK_1` = 02, or after a 60 s timeout. A timeout keeps the stored rows and marks the sync "partial".
  - It is serialised with a lock. A scheduler runs it on connect and every 30 min.
  - `ACK_2`'s "since" timestamp is stored on the sync row.
- `backend/insights.py`: the rule functions (below). Each returns `None` or `{id, sentence, detail, evidence}`, where `evidence` is the data for a small chart.
- `backend/pcactivity.py`: polls Windows `GetLastInputInfo` every 5 minutes. It writes the last input time between 18:00 and 04:00 into `pc_activity`.
- `backend/tray.py`, with the entry point `python run.py --tray` (run via `pythonw`):
  - A tray icon with **Open**, **Sync now**, **Start with Windows** (a checkbox) and **Quit**.
  - "Start with Windows" writes or removes an `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` value pointing at `pythonw run.py --tray --no-browser`.
- `Watch` gets:
  - a raw-packet callback, called for the sync's data commands
  - ACK_1 / ACK_2 events
  The temporary `/api/sync` and `/api/probe/*` spike endpoints are removed. `shell_query` stays, still allowlisted.
- **Import of the first sync:** on first start, if `health.db` has no syncs, parse the `rx <CMD> <hex>` lines from `raw-sync\*.log` into a sync row with `status="imported"`.

### "Not synced lately" warning
Show a **Windows notification** (the user confirmed this), when the last successful sync is more than 48 h old while the app is running: "Your watch hasn't synced in 2 days. Bring it near the PC so it doesn't run out of storage." It repeats at most once a day.

### API (all GET unless noted)
- `/api/health/day?date=YYYY-MM-DD` returns hourly steps, totals (steps, km, kcal), resting HR, SpO2 average, and the last record time.
- `/api/health/compare?date=…&with=yesterday|average|YYYY-MM-DD` returns the comparison day's hourly steps. "Average" is the hourly mean over the previous 30 days that have data.
- `/api/health/days` returns the list of dates that have data, used to limit the date picker.
- `/api/health/sleep?date=…` returns that date's **night**: all sessions that start between **20:00 the previous day and 08:00** on the date. They are combined into one timeline with summed stage totals. Any **naps** (sessions starting 08:00–20:00 on the date) are listed separately. Trends and insights use night sleep only (see Decided).
- `/api/health/trends?range=4w|3m|1y|all` returns daily series and weekly averages for the six metrics, plus the change against the previous period.
- `/api/health/insights?range=…` returns the insights that apply.
- `POST /api/health/sync` triggers a sync. `/api/status` gains `last_sync`.

### Insight rules (v1)
Each rule has a minimum amount of data, and shows nothing below it. Numbers are rounded. The wording describes what was observed, never a diagnosis.
1. **Activity vs sleep:** compare sleep duration after days with ≥6,000 steps against days with fewer. Needs ≥5 nights in each group and a difference of ≥20 min.
2. **Resting HR trend:** compare the range's average with the previous range's. Shown at a difference of ≥2 bpm. A fall is phrased as "usually goes with improving fitness". A rise is stated neutrally.
3. **Resting HR above normal:** the last 3 days are each ≥5 bpm above the 30-day median. Phrased as "often happens with illness, stress or poor sleep".
4. **Weekday vs weekend steps:** needs ≥4 weeks and a difference of ≥20%. Names the 3-hour block with the biggest gap.
5. **Late PC use vs deep sleep:** compare deep sleep after nights with last PC input after 00:00 against nights before 23:00. Needs ≥5 nights in each group and a difference of ≥10 min.
6. **Bedtime consistency:** the standard deviation of sleep start over the range. Shown when it is >60 min, as "your bedtime varies by about X".
7. **Biggest change:** the metric with the largest relative change against the previous period, if it is ≥10%.

When no rule applies, Trends says: "Not enough history yet for patterns. Insights appear after about 2 weeks of syncing."

### UI
- **Navigation:** tabs Today, Sleep, Trends and Watch in `web/`. The current page content becomes the Watch tab. Plain JS modules, plus a small `charts.js` that draws the SVG (bars, lines, hypnogram, sparkline-style trend charts, with hover tooltips).
- **Empty states:**
  - Today before the first sync: "No data for today yet. It appears after the watch syncs."
  - Sleep with no session: "No sleep recorded for this night."
- **"Synced 7:07 pm"** sits in the header and refreshes after each sync.

## Left to the builder
File layout inside `web/`, SQL index choices, tray icon artwork, the exact tooltip styling, test structure, and how the scheduler is written. They must follow the existing patterns, such as `_spawn` and the single push path.

## Resolved
- **Timestamps are true UTC unix seconds.** Checked: the "now" ACTIVITY record `d5c9086b`, which is 1795738069, converted to local time (US Eastern) gives 19:07:49. That exactly matches the log line's receive time. Store the times as they arrive, and convert to the PC's local zone for day boundaries and display.
