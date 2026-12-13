# Curl Counter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Count dumbbell curls live in a new Workout tab from the watch accelerometer, polled with the read-only
`AT GETGSENSOR` shell query (about 5 Hz). Buzz the watch at a target and save today's sets.

**Architecture:** `backend/gsensor.py` polls and parses readings while a set runs. `backend/reps.py` turns them into a
forearm angle and counts reps with hysteresis. `backend/workouts.py` owns the live set and `workouts.db`. The server
exposes `/api/workout/*` and `/api/gsensor`; the page shows the count from `workout` websocket events.

**Tech Stack:** Python 3, asyncio, FastAPI, SQLite, pytest (run with `.venv\Scripts\python.exe -m pytest`), vanilla
JS PWA.

**Spec:** `docs/superpowers/specs/2026-12-13-rep-counting-design.md`

## Global Constraints

- Only `AT GETGSENSOR` is added to watch traffic; `SAFE_SHELL` is not widened. One query in flight, at most 5 a
  second, and only while a set is active.
- Counter defaults: `low 50`, `high 90` degrees, smoothing 3 readings, min rep 0.6 s, min range 40 degrees,
  recalibrate to 30% / 70% after the first rep. Reference = mean of the first 3 readings.
- `workout` events stay out of the replay log.
- Sets live in `workouts.db` (path from `CMFDESK_WORKOUT_DB`, else next to `health.db`), never in the health schema.

## Review Focus

1. No polling without a set (`test_no_poll_without_set`).
2. Jitter at a threshold never counts (`test_hysteresis_rejects_jitter`).
3. Target notification fires once (`test_target_fires_once`, `test_set_lifecycle`).
4. The probe endpoint only ever sends `GETGSENSOR` (`test_gsensor_probe_endpoint`).

---

- [x] **Task 1: Probe.** `GET /api/gsensor` + `gsensor_probe.py` (stdlib, read-only, logs to the project's `curl-logs` folder).
- [x] **Task 2: `gsensor.py`.** `parse`, `Poller`. Tests: `tests/test_gsensor.py`.
- [x] **Task 3: `reps.py`.** `angle_between`, `RepCounter`, `CurlCounter`. Tests on synthetic 5 Hz curl traces
  (normal, slow, fast, noisy, short range, still, half reps): `tests/test_reps.py`.
- [x] **Task 4: `workouts.py`.** `Workout`, `SetStore`. Tests: `tests/test_workouts.py`.
- [x] **Task 5: Server.** Endpoints, status, events, target notification. Tests: `tests/test_workout_api.py`.
- [x] **Task 6: Workout tab.** `web/workout.js`, markup, styles, service worker cache `v9`. JS helper tests:
  `tests/js/workout_format.mjs`.
- [x] **Task 7: README.**
- [x] **Task 7a: Sets, weight, rest and spoken cues** (asked for after the first watch test).
  `Workout` gets a plan (sets, reps per set, weight + unit, rest seconds) and phases idle / lifting /
  resting. A set ends at its target or on Finish set; the server then speaks a `workout_cue`
  (set_done, rest_soon, rest_over, workout_done), buzzes the watch and runs the rest timer, and
  starts the next set 3 s after the rest ends. `rep_set` gains `weight`, `unit`, `set_no`,
  `session` (added to old files with ALTER TABLE). New endpoints: `/api/workout/finish`, `/next`,
  `/weight`; `GET /api/workout` returns today's sets as `history`. Speech is the browser's
  `speechSynthesis` plus a WebAudio beep, so no install. Cue events aren't replayed. Cache `v10`.
- [ ] **Task 8: User's watch test** (spec list). Then save a real probe log as `tests/fixtures/gsensor_curls.txt`,
  fix `parse()` if the format differs, and add a test that counts the real trace.
