// Run by tests/test_web_js.py. Labels and axes for the Health section's D/W/M/Y charts.
import { axisTicks, bucketLabel, bucketName } from "../../web/charts.js";

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) fail(`${m}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };

eq(bucketLabel("d", "09"), "09:00", "hour label");
eq(bucketName("d", "23"), "23:00–00:00", "last hour wraps");
eq(bucketLabel("w", "2026-12-07"), "Mon", "weekday label");
eq(bucketLabel("m", "2026-12-07"), "7", "day of month");
eq(bucketLabel("y", "2026-12"), "Dec", "month label");
eq(bucketName("y", "2026-01"), "Jan 2026", "month name");
eq(axisTicks("hr", 55, 181), [0, 50, 100, 150, 200], "hr axis like Nothing X");
eq(axisTicks("hr", 60, 210).at(-1), 250, "hr axis widens above 200");
eq(axisTicks("spo2", 84, 99), [80, 90, 100], "spo2 axis");
eq(axisTicks("spo2", 72, 99)[0], 70, "spo2 axis drops for low readings");
eq(axisTicks("stress", 1, 99), [0, 25, 50, 75, 100], "stress axis");
eq(axisTicks("sleep", 0, 8.5), [0, 3, 6, 9, 12], "sleep hours axis");
eq(axisTicks("sleep", 0, 13).at(-1), 15, "sleep axis widens");
const steps = axisTicks("steps", 0, 4470);
if (steps.at(-1) < 4470) fail("steps axis too short");
console.log("ok");
