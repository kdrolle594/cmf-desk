# Curl counter: design

Date: 2026-12-13. Status: built on this branch, waiting for the user's watch test. The user first asked for push-ups
and dumbbell curls, then chose **"Just rep count for curls"** after the first plan. Push-ups and the webcam option
were dropped.

## Intent
While the user does a set of dumbbell curls at the PC, CMF Desk counts the reps live from the watch, shows the count
big on screen, buzzes the watch at a target, and keeps today's sets.

## What data can reach CMF Desk (C = read in the code or verified earlier, I = inferred, ? = open)

| Source | What it gives | Status |
|---|---|---|
| Watch factory shell `AT GETGSENSOR` | One accelerometer reading per query (x, y, z) | **C** the query exists and is allowlisted read-only in `Watch.SAFE_SHELL`. **C** (Stage 1 spec) the reading refreshes at only about 5 Hz. **?** reply format, units, behaviour with the screen off, effect on other watch traffic |
| Watch gyroscope | Nothing | No query or packet known |
| Live motion stream over BLE | Nothing | No streaming packet known (our notes, Gadgetbridge) |
| Live heart rate | Nothing | Opcode undocumented; standing rule: we don't guess |
| Watch's own workouts | Packets after the workout | Stored raw, not decoded (health plan phase 2, PR 2). No sign the watch counts reps itself |

Polling `GETGSENSOR` is the only live motion source, and it's enough for curls.

## Why about 5 Hz works for curls (I)
A curl takes 1 to 4 s, so a rep gets 5 to 20 readings. The forearm turns about 100 to 150 degrees, so the gravity
direction the watch sees swings a lot. Counting that swing is a slow, strong signal. (Push-ups were the weak case,
because the wrist barely moves; they're out of scope now.)

## Goals
- A **Workout** tab: optional target, Start / Stop, a big live count, a status line, a live angle chart, −1 / +1 to
  fix a miscount, today's sets and a rest timer after Stop.
- One watch notification "N curls done" when the target is reached (existing notify path).
- Sets saved locally (reps, start, duration, target).

## Non-goals
Push-ups, the webcam, other exercises, form scoring, weight logging, live heart rate, decoding the watch's own
workouts, starting a set from the watch's buttons (possible later, routed like the slide remote).

## Anti-goals
- Motion data leaving the PC.
- Any `SET…` shell command or new write command. Only the already allowlisted `AT GETGSENSOR` is used.
- Polling the watch when no set is running (battery).
- Touching the health schema: sets live in their own `workouts.db`, so the health phase 1 branch can't conflict.

## How reps are counted
1. **Reference:** the average of the first 3 readings of a set is "arm straight". The UI says to hold the arm still
   for a second before curling.
2. **Signal:** forearm angle = angle between the current reading and the reference. It needs no axis or wrist
   setting, and wrist rotation during the curl only adds to it.
3. **Counter:** moving average over 3 readings, then hysteresis: past `high` (90) = curled, back below `low` (50) =
   one rep. Jitter around one line never counts.
4. **Rejects:** a trip shorter than 0.6 s, or covering less than 40 degrees, isn't a rep.
5. **Calibration:** after the first rep the lines move to 30% and 70% of the range that rep covered.

Starting curled instead of straight still works: the trip just runs the other way.

## Architecture
- `backend/gsensor.py`: `parse()` (first three numbers after the command word; format unconfirmed) and `Poller`
  (one query in flight, at most 5 a second, backs off and shows "waiting" when the watch doesn't answer).
- `backend/reps.py`: `angle_between`, `RepCounter`, `CurlCounter`. Pure logic.
- `backend/workouts.py`: `Workout` (live set, adjust, target once, stop and save) and `SetStore` (`workouts.db`).
- `backend/server.py`: `GET /api/workout`, `POST /api/workout/start {target?}`, `POST /api/workout/stop`,
  `POST /api/workout/adjust {delta: -1|1}`, `GET /api/gsensor` (one raw reply, for the probe). Status gains
  `workout`. `workout` websocket events (about 5 a second during a set) are kept out of the replay log.
- `web/workout.js` and the Workout tab in `web/index.html`.
- `gsensor_probe.py`: read-only probe through the running app.

## What the user tests (Windows, with the watch)
1. **Probe:** with CMF Desk running and the watch connected, `python gsensor_probe.py`. Hold still 5 s, then 5 slow
   curls. Run it again with the watch screen off. Send the log or the last line. This confirms the format and real
   rate. If the parsed values stay empty, `parse()` gets fixed to the real format.
2. Curls: 3 sets of 10 at normal speed. Count should be 10 each time (within 1).
3. One slow set (about 4 s a rep) and one fast set (about 1 s a rep).
4. Target 5: the watch buzzes with "5 curls done".
5. −1 / +1 change the count; Stop saves the set to Today and the rest timer runs.
6. While a set runs, a test notification from the Watch tab still arrives (polling doesn't block other traffic).

## Risks
- `GETGSENSOR` may answer slower than 5 times a second, or stop with the screen off. The status line then shows
  "Waiting for the watch". If it's too slow to count, the fallback is the webcam (dropped for now).
- The reply format guess may be wrong. The probe shows it; the fix is one function.
