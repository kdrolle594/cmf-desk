// Run by tests/test_web_js.py. Pure helpers of the Workout tab.
import { fmtSecs, setLine, setNoLine, sparkPoints, statusLine, totalLine, weightText } from "../../web/workout.js";

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (got, want, what) => { if (got !== want) fail(`${what}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); };

eq(fmtSecs(0), "0:00", "fmtSecs(0)");
eq(fmtSecs(38.4), "0:38", "fmtSecs(38.4)");
eq(fmtSecs(125), "2:05", "fmtSecs(125)");
eq(fmtSecs(null), "", "fmtSecs(null)");

eq(weightText(25, "lb"), "25 lb each", "weight");
eq(weightText(12.5, "kg"), "12.5 kg each", "weight kg");
eq(weightText(null, "lb"), "", "no weight");

eq(statusLine({ active: false, phase: "idle" }), "Set your plan, then press Start workout.", "idle");
eq(statusLine({ active: true, phase: "lifting", sensor: "waiting" }), "Waiting for the watch. Is it connected and awake?", "waiting");
eq(statusLine({ active: true, phase: "lifting", sensor: "reading", calibrating: true }), "Hold your arm straight and still…", "calibrating");
eq(statusLine({ active: true, phase: "lifting", sensor: "reading", target: 12, weight: 25, unit: "lb" }), "Target 12 · 25 lb each", "target");
eq(statusLine({ active: true, phase: "lifting", sensor: "reading" }), "Counting", "counting");
eq(statusLine({ active: false, phase: "resting", rest_left: 40 }), "Counting starts when the timer reaches 0:00. Arm down.", "resting");
eq(statusLine({ active: false, phase: "resting", rest_left: null }), "Press Start next set when you're ready.", "resting no timer");

eq(setNoLine({ phase: "lifting", set_no: 2, sets: 3 }), "SET 2 OF 3", "set no");
eq(setNoLine({ phase: "resting", set_no: 2, next_set: 3, sets: 3 }), "REST · NEXT: SET 3 OF 3", "rest set no");
eq(setNoLine({ phase: "idle" }), "", "idle set no");

eq(setLine({ started_ts: 0, reps: 12, target: 12, duration_s: 38, set_no: 1, weight: 25, unit: "lb" }, () => "7:42 pm"),
  "7:42 pm · set 1 · 12 of 12 curls · 25 lb each · 0:38", "setLine");
eq(setLine({ started_ts: 0, reps: 9, target: null, duration_s: 61 }, () => "8:00 pm"), "8:00 pm · 9 curls · 1:01", "setLine old row");

eq(totalLine([]), "", "no total");
eq(totalLine([{ reps: 12, weight: 25, unit: "lb" }, { reps: 10, weight: 25, unit: "lb" }]), "2 sets · 22 curls · 1100 lb lifted", "total");
eq(totalLine([{ reps: 12, weight: 25, unit: "lb" }, { reps: 10, weight: null }]), "2 sets · 22 curls", "total mixed");
eq(totalLine([{ reps: 8 }]), "1 set · 8 curls", "total one");

eq(sparkPoints([5], 300, 60), "", "spark one point");
eq(sparkPoints([0, 180, 90], 300, 60), "0.0,60.0 150.0,0.0 300.0,30.0", "spark");
eq(sparkPoints([-10, 999], 100, 60), "0.0,60.0 100.0,0.0", "spark clamps");
