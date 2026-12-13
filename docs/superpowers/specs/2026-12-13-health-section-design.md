# Health section update (design)

## Intent
Rebuild CMF Desk's health pages to match the Health section of the Nothing X phone app, from 9
screenshots the user sent on 2026-12-13: a dashboard of cards, and detail screens for Activity,
Exercise records, Sleep, Heart rate, Blood oxygen, Stress, Active score and Training load.

The look and data stay on the PC, as in Stage 1 (`2026-11-27-stage1-health-design.md`). Every
Stage 1 anti-goal still holds: no health data leaves the PC, nothing reads as medical advice, and
no `SET…` or watch-face command is sent.

## Where the data comes from

### Confirmed (in the code and Stage 1's verified notes)
CMF Desk already pulls health data from the watch over Bluetooth, every 30 minutes and on connect
(`backend/sync.py`). These are parsed and stored in `health.db`:

| Data | Command | Table |
|---|---|---|
| Steps, distance, calories (hourly running totals) | `ACTIVITY_DATA` 0056/0001 | `activity` |
| Heart rate (auto, manual, workout) | 0053/0001, 00e0/0001 | `heart_rate` |
| Resting heart rate | 00da/0001 | `resting_hr` |
| Blood oxygen | 0055/0001 | `spo2` |
| Stress | 009d/0001 | `stress` |
| Sleep sessions and stages (deep, light, REM, awake) | 0058/0001 | `sleep_session`, `sleep_stage` |

So the slide-remote finding ("the watch only sends music buttons") is about the music screen, not
health. Most of the new screens can be built from data CMF Desk already has.

### Received but not decoded yet
Stored as raw bytes in `raw_packet` on every sync, never parsed:
- `WORKOUT_SUMMARY` 0057/0001, `WORKOUT_SUMMARY_V3` 0160/0001, `WORKOUT_GPS` ffff/a05a: workouts.
  Needed for Exercise records and the Recent exercise card.
- 0155/0001: guessed in `protocol.py` to be goals (steps, calories, exercise, stand). Unconfirmed.
- ffff/a0c1: unknown.
- 16 unknown bytes at the end of each 32-byte `ACTIVITY_DATA` record. Exercise minutes and stand
  hours may be in there. Unconfirmed.

### Not known to come from the watch
- **Active score, training load, VO2max.** No packet for them has been seen. Nothing X probably
  works them out on the phone from heart rate and workouts. VO2max shows "No data" in the user's
  own Nothing X too.
- **Custom Running Coach** and the **exercise shortcuts** (starting a workout from the app). These
  are phone features that send commands to the watch. Out of scope.

### Other routes considered
| Route | Verdict |
|---|---|
| **Direct Bluetooth sync (what CMF Desk does now)** | **Recommended.** Already working, private, offline. Only workouts and the unknown fields need decoding. |
| Standard BLE Heart Rate service (0x180D) | Not checked: the README only lists fff0 and 77d4e67c as expected. Would only give live heart rate anyway, so it isn't needed for these screens (check C4). |
| Google Health Connect | Lives on the Android phone and has no PC or cloud API. Reports say the old CMF Watch app wrote to it for the Watch Pro 2; not checked for the Watch 3 Pro on Nothing X. Would need an Android helper app. Rejected. |
| Google Fit API | Being shut down by Google. Rejected. |
| Export from Nothing X | No export option found. Rejected. |
| Manual import (CSV) | Only as a last resort for workouts, if decoding fails. |

### The phone question (must be checked)
Stage 1 assumes **the watch sends each record only once**, to whichever device syncs it. The
screenshots show Nothing X on the phone holding workouts from 11-23 to 12-08 and heart rate for
November and December. If the phone and the PC both sync the watch, each may hold only part of
the history. This is not proven either way. See check C1.

## Screens mapped to features

| Nothing X screen | CMF Desk feature | Data | Phase |
|---|---|---|---|
| Health dashboard | New **Health** tab: a grid of cards, each opening its detail view | mixed | 1 (cards with data), 3 (custom layout) |
| Today's activities card | Rings for calories and steps against goals set in CMF Desk | have | 1 |
| | Exercise minutes and stand rings | decode | 2 |
| Activity details | Day picker with mini rings, then hourly bars for calories and steps (exercise and stand in phase 2). Replaces the Today tab | have | 1 |
| Heart rate | D/W/M/Y average with resting, highest, lowest; range bars per period | have | 1 |
| Blood oxygen | D/W/M/Y average, highest, lowest, plus the reference levels (≥95% active, ≥90% resting, <90% needs attention) | have | 1 |
| Stress | D/W/M/Y average, highest, lowest, and % of readings in each band: relaxed 1–29, normal 30–59, medium 60–79, high 80–99 | have | 1 |
| Sleep | D/W/M/Y average asleep; deep, core (light), REM split; analysis rows against reference ranges (night 6–10 h, deep 20–60%, core <55%, REM 10–30%, awake 0–1 times); naps. Replaces the Sleep tab | have | 1 |
| Exercise records | W/M/Y totals (sessions, kcal, time, distance), sport filter, dated history | decode workouts | 2 |
| Recent exercise card | Last workout's date, duration and kcal | decode workouts | 2 |
| Active score | 7-day score against a goal of 100, today's gain by intensity | CMF Desk's own estimate from heart rate, unless a packet is found | 3 |
| Training load | 7-day load rated Low <150, Optimal 150–300, High, Over; explainer | CMF Desk's own estimate, as above | 3 |
| VO2max, Running Coach, exercise shortcuts | Left out | none | — |

**Trends** (with the local insights) and **News** and **Watch** tabs stay as they are. The tab bar
becomes Health | Trends | News | Watch.

### Shared patterns (built once in phase 1)
- **Period tabs** D / W / M / Y, and a **calendar picker** limited to days that have data.
- **Big dot-matrix number** (the Doto font CMF Desk already uses) with a unit.
- **Range bars**: each bar spans lowest to highest for that hour, day or month (heart rate, SpO2,
  stress).
- **Stat rows** (Highest / Lowest / Resting) and **reference rows** with a Normal / High label.
- Dark theme with the red accent, as in the screenshots and the current app.

## Phases

### Phase 1: health dashboard from the data we have (smallest useful slice)
- New Health tab with cards: Today's activities (calories and steps), Heart rate, Blood oxygen,
  Sleep, Stress. Cards with no data show "No data", as Nothing X does.
- Detail views: Activity, Heart rate, Blood oxygen, Stress, Sleep, with the shared patterns above.
  The current Today and Sleep tab content moves into Activity and Sleep.
- Goals for steps and calories in the Watch tab settings, saved in `config.json`. Defaults 5000
  steps and 400 kcal, matching the screenshots.
- One new endpoint, `GET /api/health/metric?kind=hr|spo2|stress|sleep&period=d|w|m|y&date=YYYY-MM-DD`,
  returning the bars, average, highest, lowest (and resting, bands or stage split where they apply).
  Built on `HealthDB`, with tests on fixture data like the existing `test_healthdb.py`.
- **A read-only check tool, `health_check.py`**, run on the PC. It prints, from `health.db`:
  the number of raw packets per command and their date range; the hex of every workout, 0155 and
  a0c1 packet; and the 16 unknown bytes of today's activity records next to the hour. It sends
  nothing to the watch. Its output is what phase 2 needs.

### Phase 2: decode workouts, exercise minutes, stand and goals
- Using `health_check.py` output and the matching Nothing X screens, decode `WORKOUT_SUMMARY(_V3)`
  (sport, start, duration, kcal, distance, heart rate) into a `workout` table, and re-parse all
  stored raw packets so past workouts appear.
- Exercise records screen and Recent exercise card.
- If the unknown activity bytes or 0155 turn out to hold exercise minutes, stand hours and goals,
  add the two missing rings and read goals from the watch.
- Same rule as Stage 1: nothing is guessed. A field ships only once it matches the watch or the
  phone screen.

### Phase 3: scores and custom layout
- Active score and training load, only if no watch packet carries them. Worked out from heart rate
  and workouts, labelled "CMF Desk estimate", with Nothing X's bands. Numbers will not match
  Nothing X exactly.
- Custom layout: show, hide and reorder dashboard cards, saved in `config.json`.

## Checks the user does (the cloud can't reach the watch)
- **C1, which device syncs:** say whether Nothing X on the phone still connects to the watch. Then,
  after a CMF Desk sync, compare today's steps in CMF Desk with Nothing X. If they differ a lot,
  the two are splitting the data, and one device should be the only one that syncs.
- **C2, phase 1 numbers:** for one day, compare CMF Desk's heart rate, SpO2, stress and sleep
  numbers with the same day in Nothing X.
- **C3, before phase 2:** record a short workout on the watch, let CMF Desk sync, run
  `python health_check.py`, and send the output with a screenshot of that workout in Nothing X (if
  the phone has it). Also screenshots of today's Activity details, for the unknown bytes.
- **C4, optional:** run `python scan.py <watch address>` and say whether a `0000180d` service appears.
- Tests run on Windows with `.venv\Scripts\python.exe -m pytest`, as before.

## Open questions
- Does the watch resend records to a second device? (C1)
- Is `ACTIVITY_DATA` calories active or total? Nothing X shows 120 active and 1330 total for the
  same day. (C2)
- Does the watch send active score or training load at all? (C3 output will show any new command.)
