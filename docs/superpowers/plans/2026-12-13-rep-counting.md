# Rep Counting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Count push-ups and dumbbell curls live in a new Workout tab. Curls use the watch accelerometer (polled
with the read-only `AT GETGSENSOR` shell query, about 5 Hz). Push-ups use the PC webcam with pose detection in the
page. Sets are saved locally and the watch buzzes at the target.

**Architecture:** `backend/gsensor.py` polls and parses the accelerometer while a watch set runs.
`backend/reps.py` is a pure hysteresis rep counter on one angle signal. `backend/workouts.py` owns the set
lifecycle and the `rep_sets` table. The page runs MediaPipe Pose Landmarker locally and the same counter in JS
(`web/reps.js`). Workout mode routes music buttons like the slide remote.

**Tech Stack:** Python 3, asyncio, FastAPI, SQLite, pytest (run with `.venv\Scripts\python.exe -m pytest`),
vanilla JS PWA, MediaPipe Tasks Vision (vendored, Apache 2.0).

**Spec:** `docs/superpowers/specs/2026-12-13-rep-counting-design.md`

## Global Constraints

- Only `AT GETGSENSOR` is added to watch traffic. No `SET…` shell command, no new write command. `SAFE_SHELL` is not
  widened.
- One `GETGSENSOR` query in flight at a time; no polling unless a watch set is active.
- No camera frame, landmark or motion sample leaves the PC. The pose model and wasm are served from `web/vendor/`;
  nothing is fetched from a CDN at run time.
- Camera runs only during a Camera set; stopped on set end, tab change or page hide.
- `gsensor` and per-rep events stay out of the replay log.
- Workout mode is runtime only (starts off), like slide mode. Slide remote wins if both are on.
- Counter defaults (degrees): watch curls `low 50 / high 90`; camera push-ups down `< 100`, up `> 150`; camera
  curls curled `< 60`, straight `> 150`. Min rep 0.6 s. Auto-calibrate after the first rep (30% / 70% of range).

## Review Focus

1. No polling when no watch set is active (`test_no_poll_without_set`).
2. Noise around one threshold never counts a rep (`test_hysteresis_rejects_jitter`).
3. Python and JS counters give the same count on the shared fixture traces (`test_counter_parity`, run with node).
4. Music buttons behave as before when Workout mode is off.

---

### Task 1: Probe `GETGSENSOR` (gate for the watch path)

**Files:**
- Modify: `backend/server.py` (add `GET /api/gsensor`, returns one raw reply and the time it took)
- Create: `gsensor_probe.py` (calls the endpoint in a loop for 20 s, prints raw text, rate and parsed guess,
  writes `%APPDATA%\CMFDesk\gsensor-<time>.log`)

- [ ] Step 1: Endpoint uses the existing `watch.shell_query("GETGSENSOR")`. 409 if the watch isn't connected.
- [ ] Step 2: Probe script, stdlib only, read-only.
- [ ] Step 3: User runs it: still for 5 s, then 5 slow curls; then again with the screen off; then once while
  sending a test notification from the Watch tab.
- [ ] Step 4: From the log, record in the spec: reply format, units, real rate, which axis runs along the forearm,
  and whether screen-off or the notification broke it. **If the rate is below 3 Hz or it stops with the screen off,
  drop Tasks 2 and the watch parts of Task 5, and use the camera for curls too.**

### Task 2: `gsensor.py` parser and poller

**Files:** Create `backend/gsensor.py`, `tests/test_gsensor.py`, fixture `tests/fixtures/gsensor_curls.txt` (from
the probe log).

- [ ] `parse(reply: str) -> tuple[float, float, float] | None`, tolerant of the formats seen in Task 1.
- [ ] `Poller(watch, on_sample)`: `start()` / `stop()`, loops `shell_query` with no overlap, emits
  `(t, x, y, z)`, backs off on errors, stops on disconnect.

### Task 3: `reps.py` counter

**Files:** Create `backend/reps.py`, `tests/test_reps.py`.

- [ ] `forearm_angle(x, y, z, wrist="left") -> float`.
- [ ] `RepCounter(low, high, min_rep_s=0.6, start="low")` with `feed(t, value) -> bool` (True when a rep
  completes), `reps`, `last_rep_s`, auto-calibration after the first rep.
- [ ] Tests: clean trace, slow and fast reps, jitter at a threshold, half reps, calibration.

### Task 4: `workouts.py` and storage

**Files:** Create `backend/workouts.py`, `tests/test_workouts.py`; modify `backend/healthdb.py` (table `rep_sets`:
`id, exercise, source, reps, started_ts, duration_s, target`).

- [ ] `start(exercise, source, target)`, `rep()` (camera path), `adjust(delta)`, `stop() -> set row`.
- [ ] Target reached → one watch notification "N curls done" / "N push-ups done" via the existing notify path.

### Task 5: Server and watch control

**Files:** Modify `backend/server.py`, tests in `tests/test_server_workout.py`.

- [ ] Endpoints: `POST /api/workout/start|stop|adjust|rep`, `GET /api/workout/sets?day=`, `POST /api/workout/mode`.
- [ ] Status gains `workout`. Websocket events `workout` (count changes) and `gsensor` (samples, not replayed).
- [ ] Watch set: start the poller, feed `forearm_angle` into a `RepCounter`.
- [ ] Workout mode: `music_button` Play/Pause → start/stop, Next/Prev → +1/-1. Slide mode takes priority.

### Task 6: Workout tab

**Files:** Create `web/workout.js`, `web/reps.js`, `web/vendor/mediapipe/` (tasks-vision bundle, wasm,
`pose_landmarker_lite.task`); modify `web/index.html`, `web/style.css`, `web/sw.js`, `tests/test_reps_js.py`.

- [ ] Picker (exercise, source, wrist, target), Start/Stop, big count, last rep time, live angle chart
  (reuse `charts.js`), today's sets with a rest timer.
- [ ] Camera: `getUserMedia`, Pose Landmarker in VIDEO mode, elbow angle on the more visible side, joint overlay,
  visibility hint, `POST /api/workout/rep` per rep. Camera stops on stop, tab change and `visibilitychange`.
- [ ] `reps.js` mirrors `RepCounter`; parity test runs both on the fixture traces.

### Task 7: README and on-watch test

- [ ] README section and file table.
- [ ] PR body carries the user test list from the spec. Push-ups-with-watch stays only if test 8 passes.

## Left to the builder
- Names, logging, chart styling, exact hint wording.
- Smoothing window sizes, within the spec's ranges.
