# Curl counter: design

Date: 2026-12-13. Status: built on this branch, waiting for the user's watch test. The user first asked for push-ups
and dumbbell curls, then chose **"Just rep count for curls"** after the first plan. Push-ups and the webcam option
were dropped. After the first watch test ("it works") the user asked for sets, spoken cues when a set is complete,
rest time and dumbbell weight; those are added below.

## Intent
While the user does a set of dumbbell curls at the PC, CMF Desk counts the reps live from the watch, shows the count
big on screen, runs a plan of sets with rest between them, says out loud when a set or rest ends, buzzes the watch,
and keeps today's sets with their weight.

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
- A **Workout** tab: a plan (sets, reps per set, weight in lb or kg, rest seconds), a big live count, "Set 2 of 3",
  a status line, a live angle chart, −1 / +1 to fix a miscount, Finish set, Start next set, End workout, a rest
  countdown, today's sets with weight and the day's total lifted.
- Both arms curl at once (user's choice, no switch-arms step): the watch arm is counted, weight is per dumbbell, and
  the total lifted is reps x weight x 2.
- A set ends by itself at its reps. Then the rest runs, and the next set starts counting when the timer reaches 0:00
  (the user curled at 0:00 once and it wasn't counted when counting started 3 s later).
- Spoken cues from the page (browser `speechSynthesis` and a short WebAudio beep, no install, can be turned off):
  "Set 1 done. 12 curls at 25 pounds each. Rest 60 seconds.", "10 seconds.", "Rest over. Arm down for set 2 of 3." (3 s
  before the rest ends), "Go." (at 0:00, when counting starts), "Workout done. 3 sets, 36 curls." The server sends them as `workout_cue` events.
- Watch notifications (existing notify path): "Set 1 done: 12 curls", "Set 2 of 3: go", "Workout done: 36 curls".
- Sets saved locally (reps, start, duration, target, weight, unit, set number, workout).

## Non-goals
Push-ups, the webcam, other exercises, form scoring, live heart rate, decoding the watch's own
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
- `backend/workouts.py`: `Workout` (plan, phases idle / lifting / resting, adjust, target once, finish set, stop)
  and `SetStore` (`workouts.db`; new columns are added to an old file on open). Cue wording lives here too.
- `backend/server.py`: `GET /api/workout` (state + today's sets as `history`),
  `POST /api/workout/start {target?, sets, weight?, unit, rest_s}`, `POST /api/workout/finish`,
  `POST /api/workout/next`, `POST /api/workout/weight {weight}`, `POST /api/workout/stop`,
  `POST /api/workout/adjust {delta: -1|1}`, `GET /api/gsensor` (one raw reply, for the probe). The rest timer is a
  server task, so it runs even with the page closed. Status gains `workout`. `workout` events (about 5 a second
  during a set) and `workout_cue` events are kept out of the replay log, so a new page never speaks an old cue.
- `web/workout.js` and the Workout tab in `web/index.html`.
- `gsensor_probe.py`: read-only probe through the running app.

## What the user tests (Windows, with the watch)
1. **Probe:** with CMF Desk running and the watch connected, `python gsensor_probe.py`. Hold still 5 s, then 5 slow
   curls. Run it again with the watch screen off. Send the log or the last line. This confirms the format and real
   rate. If the parsed values stay empty, `parse()` gets fixed to the real format.
2. Plan 3 sets of 10, a weight, 30 s rest. Count should be 10 each set (within 1). Each set ends by itself, you
   hear "Set 1 done…" and the watch buzzes; the rest counts down, "10 seconds", "Rest over. Set 2 of 3", then set 2
   counts. After set 3 you hear "Workout done".
3. One slow set (about 4 s a rep) and one fast set (about 1 s a rep).
4. Start next set skips a rest; Finish set ends a set early; End workout saves the counting set.
5. −1 / +1 change the count; Today shows each set with its weight and the day's total lifted.
6. While a set runs, a test notification from the Watch tab still arrives (polling doesn't block other traffic).

## Risks
- `GETGSENSOR` may answer slower than 5 times a second, or stop with the screen off. The status line then shows
  "Waiting for the watch". If it's too slow to count, the fallback is the webcam (dropped for now).
- The reply format guess may be wrong. The probe shows it; the fix is one function.
