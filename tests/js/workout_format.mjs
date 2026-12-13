// Run by tests/test_web_js.py. Pure helpers of the Workout tab.
import { fmtSecs, setLine, sparkPoints, statusLine } from "../../web/workout.js";

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (got, want, what) => { if (got !== want) fail(`${what}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`); };

eq(fmtSecs(0), "0:00", "fmtSecs(0)");
eq(fmtSecs(38.4), "0:38", "fmtSecs(38.4)");
eq(fmtSecs(125), "2:05", "fmtSecs(125)");
eq(fmtSecs(null), "", "fmtSecs(null)");

eq(statusLine({ active: false }), "Press Start, then curl with the arm that wears the watch.", "idle");
eq(statusLine({ active: true, sensor: "waiting" }), "Waiting for the watch. Is it connected and awake?", "waiting");
eq(statusLine({ active: true, sensor: "reading", calibrating: true }), "Hold your arm straight and still…", "calibrating");
eq(statusLine({ active: true, sensor: "reading", target: 12 }), "Target 12", "target");
eq(statusLine({ active: true, sensor: "reading" }), "Counting", "counting");

eq(setLine({ started_ts: 0, reps: 12, target: 12, duration_s: 38 }, () => "7:42 pm"), "7:42 pm · 12 of 12 curls · 0:38", "setLine");
eq(setLine({ started_ts: 0, reps: 9, target: null, duration_s: 61 }, () => "8:00 pm"), "8:00 pm · 9 curls · 1:01", "setLine no target");

eq(sparkPoints([5], 300, 60), "", "spark one point");
eq(sparkPoints([0, 180, 90], 300, 60), "0.0,60.0 150.0,0.0 300.0,30.0", "spark");
eq(sparkPoints([-10, 999], 100, 60), "0.0,60.0 100.0,0.0", "spark clamps");
