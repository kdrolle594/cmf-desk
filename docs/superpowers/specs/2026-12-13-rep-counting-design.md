# Rep counting for push-ups and dumbbell curls: design

Date: 2026-12-13. Status: plan only, waiting for the user's yes. Asked for by the user ("I want a rep count feature
for push ups and dumbbell curls"); gym rep counting was already on their idea list.

## Intent
While the user does a set of push-ups or dumbbell curls at the PC, CMF Desk counts the reps live, shows the count
big on screen, buzzes the watch when the target is reached, and keeps a history of sets.

## What data can reach CMF Desk (confidence: C = read in the code or verified earlier, I = inferred, ? = open)

| Source | What it gives | Status |
|---|---|---|
| Watch factory shell `AT GETGSENSOR` | One accelerometer reading per query (x, y, z) | **C** that the query exists and is allowlisted as read-only in `Watch.SAFE_SHELL`. **C** (Stage 1 spec) that the reading refreshes at only about 5 Hz. **?** the reply format, units, whether it works with the screen off or during a watch workout, and whether polling it disturbs the main link |
| Watch gyroscope | Nothing | No shell query or packet for it is known. Treat as unavailable |
| Live motion stream over BLE | Nothing | No streaming packet is known (not in our protocol notes, not in Gadgetbridge). Raw motion only comes from polling `GETGSENSOR` |
| Live heart rate | Nothing yet | Opcode undocumented; the standing rule is that we don't guess. Not used |
| Watch's own workouts | Summary, HR and GPS packets after the workout | **C** the packets arrive and are stored raw (`WORKOUT_SUMMARY*`, `HEART_RATE_WORKOUT`). Not decoded (health plan phase 2, PR 2). **I** the watch's 131 sport modes include strength training, but no review mentions rep counting on this watch |
| PC webcam | Video, read in the browser | Works on `localhost` (secure context). Pose landmarks from MediaPipe Pose Landmarker running locally in the page |
| Phone sensors | Accelerometer and gyroscope through a web page | Needs HTTPS on the LAN for motion events, plus strapping the phone on. Kept as a fallback only |

So the watch can give a slow (about 5 Hz) accelerometer stream by polling, and nothing else live.

## Does about 5 Hz work for these exercises?
- **Dumbbell curls: yes (I).** A rep takes 2 to 4 s, so we get 10 to 20 readings per rep. The forearm swings
  about 120 degrees, which moves the gravity direction a lot. Counting the swing of the forearm angle is a strong,
  slow signal that 5 Hz captures well.
- **Push-ups: weak (I).** The hands stay on the floor, so the watch barely moves. The forearm only tilts a little
  as the elbows bend, and the up-down motion is small. Wrist counting of push-ups is unreliable even on watches
  with fast sensors. The webcam sees the elbow angle directly and is the better source.

## Decision (recommended)
- **Curls: the watch accelerometer** by default, with the webcam as a second option.
- **Push-ups: the webcam** by default. A watch mode for push-ups is labelled "experimental" and only kept if the
  user's test shows it counts right.
- Both sources feed the same counter and screen, so the user can switch per set.
- If the probe (Task 1) shows `GETGSENSOR` can't be polled usefully, curls fall back to the webcam too and the
  watch path is dropped.

## Goals
- A **Workout** tab: pick Push-ups or Dumbbell curls, pick Watch or Camera, optional target reps, Start / Stop.
- A big live rep count, the last rep's time, and a small live chart of the signal (forearm angle or elbow angle).
- Camera mode shows the preview with the arm's joints drawn on it and a hint if the arm isn't in view.
- When the target is reached, the watch gets a short notification ("12 curls done"), using the existing notify path.
- Optional watch control: while **Workout mode** is on, the music screen's Play/Pause starts and stops a set,
  routed like the slide remote. Next/Previous add or remove one rep to fix a miscount.
- Sets are saved locally (exercise, source, reps, start, duration) and today's sets are listed with a rest timer.

## Non-goals
- Form scoring, weight logging, other exercises (can be added later on the same counter).
- Live heart rate during the set.
- Decoding the watch's own strength workouts (that's health plan phase 2).
- Uploading video or frames anywhere.

## Anti-goals (a failure even if it works)
- Any camera frame or motion data leaving the PC. The pose model runs in the page; the model file is served by
  CMF Desk itself, not loaded from a CDN at run time.
- Sending any `SET…` shell command or any new write command to the watch. Only `AT GETGSENSOR` (already allowlisted)
  is added to the polling.
- The camera turning on by itself. It only runs while a Camera set is in progress, and stops when the set or tab ends.
- Polling the watch when no set is running (battery).

## How reps are detected

### Shared counter (`backend/reps.py`)
A small state machine with hysteresis on one angle signal:
1. Smooth the signal (moving average over the last 3 readings at 5 Hz, or a 0.2 s window for the camera).
2. Two thresholds, `low` and `high`, with a gap between them so noise near one line doesn't count twice.
3. A rep is one full trip: start side → far side → back to the start side. Count on the return.
4. Reject a rep shorter than 0.6 s (noise) or a swing smaller than the minimum range.
5. **Auto calibration:** the first rep sets the range. `low`/`high` are placed at 30% and 70% of the measured
   range; until then, default thresholds per exercise are used.

The counter is pure Python with no I/O, so it's tested with recorded traces. The camera path runs the same logic in
JS (`web/reps.js`), with the same thresholds, and both have tests on the same fixture traces.

### Curls with the watch
- Poll `AT GETGSENSOR` as fast as the watch answers (target 5 Hz, never faster than one query in flight).
- Forearm angle = `atan2` of the gravity components along and across the forearm. Which axis is "along the
  forearm" is found from the probe (Task 1); the default guess is the watch's long axis.
- Defaults: bottom (arm straight) about 0 to 30 degrees, top about 110 to 150 degrees; `low` 50, `high` 90.
- Works for either wrist; the user picks which wrist the watch is on, which flips the sign.

### Push-ups with the camera
- MediaPipe Pose Landmarker (lite model) in the browser, side view.
- Elbow angle from shoulder, elbow and wrist on the side facing the camera (the side with higher visibility).
- Up when the elbow is above 150 degrees, down below 100 (defaults), counted on the way back up.
- Hint shown when shoulder, elbow or wrist visibility is low ("Turn side-on to the camera").

### Curls with the camera
- Same elbow angle, front or side view. Arm straight above 150 degrees, curled below 60.

### Push-ups with the watch (experimental)
- Same forearm angle signal, with a much smaller range (expected 10 to 30 degrees). Shown as experimental. Kept
  only if the user's test counts right; otherwise removed before merge.

## Architecture
1. **`backend/gsensor.py` (new):** parses a `GETGSENSOR` reply into `(x, y, z)` and runs the poll loop while a
   watch set is active. Emits `gsensor` events (`t, x, y, z`) on the websocket, not saved to the replay log.
2. **`backend/reps.py` (new):** the counter above, plus `forearm_angle(x, y, z, wrist)`.
3. **`backend/workouts.py` (new):** set lifecycle (start, stop, manual +1/-1), writes finished sets to SQLite
   (new `rep_sets` table in the health DB), sends the target notification.
4. **Server:** `POST /api/workout/start {exercise, source, target?}`, `POST /api/workout/stop`,
   `POST /api/workout/adjust {delta}`, `POST /api/workout/rep` (camera reps reported by the page),
   `GET /api/workout/sets?day=`. Status gains `workout: {active, exercise, source, reps, started}`. While Workout
   mode is on, `music_button` is routed to the workout (Play/Pause = start/stop, Next/Prev = +1/-1), with the same
   pattern as the slide remote; slide remote wins if both are on.
5. **PWA:** a new **Workout** tab (`web/workout.js`, `web/reps.js`), the vendored pose model and wasm under
   `web/vendor/mediapipe/`, added to the service-worker cache.

## Tests the user runs (on Windows, with the watch)
1. **Probe (built first, before anything else):** with CMF Desk running and the watch connected,
   `python gsensor_probe.py` reads the accelerometer through CMF Desk for 20 s (read-only). Hold the watch still,
   then do 5 slow curls; repeat with the watch screen off, and once while sending a test notification. Send the
   log. This confirms the reply format, the real rate, the forearm axis, and that other watch traffic still works.
2. Curls with the watch: 3 sets of 10 at normal speed. Count shown should be 10 each time (within 1).
3. Curls with the watch, slow (4 s per rep) and fast (1 s per rep).
4. Push-ups with the camera, side-on: 2 sets of 10. Then one set with the arm partly out of view, to see the hint.
5. Curls with the camera: 1 set of 10.
6. Target notification arrives on the watch at the target.
7. Workout mode on: Play/Pause on the music screen starts and stops a set; Next/Prev fix the count.
8. Push-ups with the watch (experimental): 1 set of 10, to decide whether that mode stays.
9. After Stop, the camera light goes off and the watch is no longer polled (battery).

## Open questions for the user
- OK to use the PC webcam for push-ups (recommended), or watch only?
- Which wrist is the watch on?
- On the watch, does the workout list have a strength training mode, and does it show reps? (If it does, decoding
  its records later could add a third source.)

## Risks
- The probe may show `GETGSENSOR` is slower than 5 Hz when polled continuously, or stops answering with the screen
  off. Then the watch path is dropped and the camera does both.
- Polling the shell may slow other watch traffic (notifications, sync). The probe checks this with a test
  notification sent while polling.
- Lighting and camera angle affect the camera path; the hint and manual +1/-1 cover miscounts.
