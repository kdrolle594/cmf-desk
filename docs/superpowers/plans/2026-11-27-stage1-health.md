# Stage 1 Health Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sync the watch's health data automatically into a local SQLite database, and show it on Today, Sleep and Trends tabs with local insights. The app runs from the tray and starts with Windows.

**Architecture:** The data path is: watch packets → persisted raw → pure parsers → SQLite (`healthdb`) → query helpers → FastAPI `/api/health/*` → vanilla-JS tabs that draw SVG. A sync scheduler and a PC-activity poller run as asyncio tasks in the existing server lifespan. A pystray process hosts uvicorn.

**Tech Stack:** Python 3.11+ (venv 3.14), FastAPI, Bleak, stdlib sqlite3, pystray + Pillow, vanilla JS/SVG.

**Spec:** `docs/superpowers/specs/2026-11-27-stage1-health-design.md`

## Global Constraints
- Health data never leaves the PC. There are no new network calls in this plan.
- Persist every sync data packet to `raw_packet` **before** parsing.
- Sleep stages: 1 deep, 2 light, 3 REM, 4 awake. **Merge, never delete**: upsert on `(session_start, ts)`, and `wake` = the max of the old and new values.
- A night = sessions starting **20:00 (previous day) to 08:00** local. Sessions starting 08:00–20:00 are naps: they are excluded from trends and insights.
- Timestamps are UTC unix seconds. Day boundaries use the PC's local time zone.
- No `SET…` shell commands and no watch-face commands. `shell_query`'s allowlist stays.
- pycaw/comtypes stay on `nowplaying._com_thread`. Do not import them anywhere else.
- Colours: sleep awake `#cce3fd`, REM `#6aabf1`, light `#2370cd`, deep `#1757ac`. Comparison grey `#6e6e6e`. Red `#d71921` only for "now".
- Copy, exact:
  - "No data for today yet. It appears after the watch syncs."
  - "No sleep recorded for this night."
  - "Not enough history yet for patterns. Insights appear after about 2 weeks of syncing."
  - Stale-sync notification: "Your watch hasn't synced in 2 days. Bring it near the PC so it doesn't run out of storage."
- Not a git repo: skip commit steps.

## Review Focus
- A sync interrupted mid-way (watch walks out of range) → the rows already received are kept, the sync is marked "partial", and the next sync works. *(Task 3 test: `test_sync_timeout_marks_partial_and_keeps_rows`)*
- The app is started twice (autostart plus a manual start) → the second instance exits with a message instead of fighting over port 8765 and the watch. *(Task 6 test: `test_second_instance_detected`)*
- A day with records only before midnight UTC but after midnight local (or the reverse) → the steps land on the correct local day. *(Task 2 test: `test_hourly_steps_use_local_day`)*
- An ACTIVITY running total that goes down within a day (watch reset or clock change) → the hourly delta is clamped at 0, never negative. *(Task 2 test: `test_hourly_steps_never_negative`)*
- "All" range or a first-ever range → no previous period, so the change is `None` and the UI says "No earlier data". It must not crash or show 0%. *(Task 2 test: `test_trends_no_previous_period`)*

---

### Task 1: Packet parsers

**Files:** Create `backend/healthparse.py`, `tests/fixtures/first_sync.txt`, `tests/test_healthparse.py`.

**Interfaces:**
- Produces, from `healthparse`:
  - `ParsedRows` (dataclass with list fields): `activity[(ts,steps,distance_m,calories)]`, `heart_rate[(ts,bpm)]`, `resting_hr[(ts,bpm)]`, `spo2[(ts,pct)]`, `stress[(ts,value)]`, `sleep_sessions[(start,wake,meta)]`, `sleep_stages[(session_start,ts,duration_s,stage)]`
  - `parse(cmd: Cmd, payload: bytes) -> ParsedRows` (empty for unknown commands, and never raises on a short or misaligned payload; it logs and drops the remainder)
  - `parse_log_lines(lines: Iterable[str]) -> list[tuple[Cmd|None, int, int, bytes]]` (from `watch DEBUG rx <NAME or c1/c2> <hex>` lines)

- [ ] **Step 1:** Copy the `watch DEBUG rx` lines from `%APPDATA%\CMFDesk\raw-sync\2026-11-26-first-sync.log` that come after the first `ACTIVITY_FETCH_ACK_1` into `tests/fixtures/first_sync.txt`.
- [ ] **Step 2: Failing tests** in `tests/test_healthparse.py`. They parse the fixture through `parse_log_lines` and `parse`, then assert:
  - `test_activity`: 21 records; the first record has steps 3694, distance 2613, calories 1638797; the last has steps 3426.
  - `test_heart_rate`: 376 rows, bpm range 57–128.
  - `test_resting`: `[(int.from_bytes(bytes.fromhex("d4c9086b"),"little"), 61)]`.
  - `test_spo2_stress`: SpO2 has 32 rows in 90–98; stress has 22 rows in 45–53.
  - `test_sleep`: 4 session snapshots, all with the same `start`. The last snapshot has 20 stages; its per-stage durations sum to `{1:7260, 2:10980, 3:4680, 4:300}`.
  - `test_short_payload_safe`: `parse(Cmd.HEART_RATE_MANUAL_AUTO, b"\x01\x02\x03")` returns empty rows without raising.
- [ ] **Step 3:** Run `python -m pytest tests/test_healthparse.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4:** Implement the parsers using the record layouts in the spec's Constraints section.
- [ ] **Step 5:** Run the same command. Expected: all PASS.

### Task 2: Health database

**Files:** Create `backend/healthdb.py`, `tests/test_healthdb.py`.

**Interfaces:**
- Consumes `ParsedRows`.
- Produces `class HealthDB(path: Path)` with these methods:
  - `start_sync() -> int`
  - `finish_sync(sync_id, status: str, since_ts: int|None, counts: dict)`
  - `add_raw(sync_id, cmd1, cmd2, payload: bytes)`
  - `store(rows: ParsedRows) -> dict[str,int]`
  - `last_sync() -> float|None`
  - `has_syncs() -> bool`
  - `days() -> list[str]` (ISO local dates that have activity)
  - `day(date: str) -> {"hourly":[24 ints], "steps":int, "km":float, "kcal":int, "resting_hr":int|None, "spo2":int|None, "last_ts":int|None}`
  - `compare(date: str, with_: str) -> list[24 ints]` (`with_` is "yesterday", "average", or an ISO date; "average" is the per-hour mean over the 30 previous days that have data)
  - `night(date: str) -> {"sessions":[...], "stages":[(ts,dur,stage)], "totals":{1..4:s}, "start":ts, "wake":ts, "naps":[...]}|None`
  - `trends(range_: str, today: str) -> {metric: {"daily":[(date,val)], "weekly":[(date,val)], "avg":float|None, "prev_avg":float|None, "change":float|None}}` for the metrics `steps, sleep_min, resting_hr, spo2, stress, deep_min`
  - `set_pc_activity(night: str, ts: int)`
  - `pc_activity() -> dict[str,int]`
- Schema is as in the spec, with `PRAGMA journal_mode=WAL` and a `meta.schema_version` of 1.

- [ ] **Step 1: Failing tests** against a tmp-path DB, storing hand-built `ParsedRows`:
  - `test_store_dedupes`: storing the same heart rate twice gives 1 row.
  - `test_sleep_merge_never_deletes`: store a snapshot with stages A and B, then a snapshot with only C. The night has A, B and C, and `wake` is the later one.
  - `test_hourly_steps_use_local_day`: set `TZ` via `time.tzset` where available, or inject `tz` into `HealthDB(path, tz=...)`. Records at 23:30 and 00:30 local fall on different days.
  - `test_hourly_steps_never_negative`: running totals 500 then 300 give a delta of 0.
  - `test_night_window`: sessions starting at 19:59 (a nap the previous day), 20:00 (night), 03:00 (night) and 13:00 (a nap). `night(date)` merges the 20:00 and 03:00 sessions and lists 13:00 under `naps`.
  - `test_compare_average`: the 30-day per-hour mean.
  - `test_trends_no_previous_period`: `change is None` for "all".
- [ ] **Step 2:** Run `python -m pytest tests/test_healthdb.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. `HealthDB(path, tz=None)`, where `tz` defaults to local. Hourly steps are deltas of consecutive running totals within a local day, with the first record of the day counted from 0, and clamped at ≥0.
- [ ] **Step 4:** Run the same command. Expected: PASS.

### Task 3: Sync engine + Watch hooks + import

**Files:** Create `backend/sync.py`, `tests/test_sync.py`. Modify `backend/watch.py` (the `_handle` ACK branches and data commands), `backend/server.py` (remove `/api/sync`, `/api/probe/*`; add the scheduler, `POST /api/health/sync`, and `last_sync` in `/api/status`).

**Interfaces:**
- Consumes `HealthDB` and `healthparse`.
- Produces:
  - `Watch.on_packet: Callable[[Cmd|None,int,int,bytes], None] | None`, called for every received data command (ACTIVITY_DATA, HEART_RATE_*, SPO2, STRESS, SLEEP_DATA, 0155/0001, ffff/a0c1, WORKOUT_*) before `_handle` does anything else.
  - The events `{"type":"sync","stage":"receiving"|"done"}` (they already exist) and `{"type":"sync_since","ts":int}` from ACK_2.
  - `class Syncer(watch, db)` with:
    - `async run(timeout=60) -> dict` (`{"status":"ok"|"partial"|"busy"|"offline","counts":...}`)
    - `async scheduler(wake: asyncio.Event, every=1800)`
    - `import_logs(folder: Path) -> int` (sync rows created with status "imported")
- [ ] **Step 1: Failing tests** with a `FakeWatch`. Its `fetch_activity()` schedules `on_packet` calls from the fixture, then a "done" event.
  - `test_sync_stores_rows`
  - `test_sync_timeout_marks_partial_and_keeps_rows`: the fake never sends "done" and `timeout=0.2`.
  - `test_sync_busy_when_running`
  - `test_import_logs_once`: running it a second time imports 0.
- [ ] **Step 2:** Run `python -m pytest tests/test_sync.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
  - Each packet goes `db.add_raw` → `parse` → `db.store`.
  - The scheduler syncs when the state becomes "connected" (server sets `sync_wake`) and every 30 min. It skips when not connected.
  - On server start, if `not db.has_syncs()`, call `import_logs(%APPDATA%\CMFDesk\raw-sync)`.
- [ ] **Step 4:** Run `python -m pytest tests -q`. Expected: everything passes. The old spike endpoints are gone.

### Task 4: Insights

**Files:** Create `backend/insights.py`, `tests/test_insights.py`.

**Interfaces:**
- Consumes `HealthDB` (the `trends`, `night`, `day` and `pc_activity` methods, or a direct read-only SQL helper `HealthDB.series(...)` if added in this task).
- Produces `insights(db: HealthDB, range_: str, today: str) -> list[{"id":str,"sentence":str,"detail":str,"evidence":dict}]`.
- Rules and thresholds: exactly the 7 in the spec's "Insight rules (v1)".

- [ ] **Step 1: Failing tests.** Each test seeds a DB with synthetic data that just meets, and just misses, a rule's threshold. Tests:
  - `test_activity_vs_sleep` (≥5 nights per group, ≥20 min)
  - `test_rhr_trend_down_wording` (contains "usually goes with improving fitness")
  - `test_rhr_elevated` (3 days ≥5 bpm over the 30-day median)
  - `test_weekday_weekend` (≥4 weeks, ≥20%)
  - `test_late_pc_vs_deep` (≥5 per group, ≥10 min)
  - `test_bedtime_spread` (>60 min)
  - `test_biggest_change` (≥10%)
  - `test_empty_db_returns_nothing`
  - `test_naps_ignored`
- [ ] **Step 2:** Run `python -m pytest tests/test_insights.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. Sentences round to whole minutes, bpm and percent. They contain no diagnosis words beyond the spec's phrasing.
- [ ] **Step 4:** Run the same command. Expected: PASS.

### Task 5: Health API

**Files:** Modify `backend/server.py`. Create `tests/test_api.py` (FastAPI `TestClient` with a tmp DB, and the watch never connected).

**Interfaces:** These endpoints follow the spec's API section and return the `HealthDB`/`insights` shapes unchanged:
- `GET /api/health/days`
- `GET /api/health/day?date=`
- `GET /api/health/compare?date=&with=`
- `GET /api/health/sleep?date=`
- `GET /api/health/trends?range=`
- `GET /api/health/insights?range=`
- `POST /api/health/sync`

A bad `date` or `range` → 400 with a plain message.

- [ ] **Step 1:** Failing tests:
  - `test_day_empty_200`
  - `test_bad_range_400`
  - `test_sleep_none_returns_null`
  - `test_sync_offline_409`
- [ ] **Step 2:** Run `python -m pytest tests/test_api.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement. The DB path comes from `config.DIR / "health.db"`, and can be overridden by the env var `CMFDESK_DB` for tests.
- [ ] **Step 4:** Run `python -m pytest tests -q`. Expected: PASS.

### Task 6: Tray, autostart, single instance, PC activity, stale-sync notice

**Files:** Create `backend/tray.py`, `backend/pcactivity.py`, `tests/test_tray.py`. Modify `run.py` (`--tray` flag) and `requirements.txt` (`pystray>=0.19`, `Pillow>=10`).

**Interfaces:**
- `pcactivity.last_input_ts() -> float` (ctypes `GetLastInputInfo` + `GetTickCount64`)
- `pcactivity.run(db, every=300)`: records the latest input time between 18:00 and 04:00 against that night's date (the date of the following morning).
- `tray.main(no_browser: bool)`
- `tray.is_running(port=8765) -> bool`
- `tray.set_autostart(on: bool)` and `tray.autostart_enabled() -> bool`. These use `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`, value `CMFDesk` = `"<venv>\pythonw.exe" "<repo>\run.py" --tray --no-browser`.
- The stale-sync check runs every hour. If `last_sync` is more than 48 h old and no notice has been sent in the last 24 h, it calls `icon.notify(<exact copy>)`.

- [ ] **Step 1:** Failing tests:
  - `test_second_instance_detected`: bind a socket on a free port, and `is_running(port)` returns True.
  - `test_autostart_roundtrip`: with `winreg` patched by an in-memory fake, setting on then off adds and removes the value.
  - `test_stale_notice_once_per_day`: uses a fake clock.
- [ ] **Step 2:** Run `python -m pytest tests/test_tray.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement.
  - The tray menu has **Open** (opens `http://localhost:8765`), **Sync now** (POSTs `/api/health/sync`), **Start with Windows** (a checkbox) and **Quit** (stops uvicorn, then the icon).
  - `run.py --tray` exits with the message "CMF Desk is already running." if `is_running()`.
- [ ] **Step 4:** Run `python -m pytest tests -q`. Expected: PASS. Manual check: `pythonw run.py --tray` shows the icon, and Open loads the UI.

### Task 7: Web UI tabs and charts

**Files:**
- Create `web/charts.js` and `web/health.js`.
- Modify `web/index.html` (tab bar: Today | Sleep | Trends | Watch; the existing cards move into the Watch tab), `web/style.css`, `web/app.js` (tab routing by `location.hash`, plus the "Synced <time>" header) and `web/sw.js` (cache `cmfdesk-v3`, add the new files).

**Interfaces:**
- Consumes the Task 5 endpoints.
- `charts.js` exports these functions. Each draws into an `<svg>` and adds `<title>` hover tooltips, following the approved mockups in `.superpowers/brainstorm/253-1795743433/content/health-charts-v2.html` and `trends-gait.html`:
  - `hourlyBars(svg, today[24], cmp[24], nowHour)`
  - `runningTotal(svg, today[24], cmp[24], nowHour, cmpLabel)`
  - `hypnogram(svg, stages, start, wake)`
  - `trendChart(svg, daily, weekly, fmt)`
  - `stageBars(el, totals)`

- [ ] **Step 1:** Implement the Today tab:
  - the big number and the "N fewer/more than <cmp> by <time>" sentence
  - the Hourly/Running switch, saved in `localStorage["cmf.stepsView"]`
  - chips for Yesterday / Average / Pick a day… (an `<input type="date">` limited to `/api/health/days`)
  - the four tiles
  - the empty-state copy
- [ ] **Step 2:** Implement the Sleep tab: the duration, the start and wake times, the hypnogram, the stage bars, naps listed under them, Pick a night…, and the empty-state copy.
- [ ] **Step 3:** Implement the Trends tab: the range chips, the insight cards (sentence, detail and small evidence chart) first, then the six charts with average and change. For a missing previous period, show "No earlier data". When there are no insights, show the exact "Not enough history…" copy.
- [ ] **Step 4:** Verify. Run the app, open each tab in a browser and take screenshots at 1100 px and 390 px wide.
  - Expected: no console errors.
  - Today shows the imported 11-26 data (3,426 steps).
  - Sleep for 11-26 shows 6h 27m with Deep 2h 1m, Light 3h 3m, REM 1h 18m and Awake 5m.
