// Run by tests/test_web_js.py. Step axes must have distinct whole-number labels.
import { stepTicks } from "../../web/charts.js";

const fail = (m) => { console.error(m); process.exit(1); };
for (const max of [0, 1, 3, 37, 99, 100, 829, 4470]) {
  const t = stepTicks(max);
  const labels = t.map((v) => Math.round(v));
  if (new Set(labels).size !== labels.length) fail(`max ${max}: repeated labels ${labels}`);
  if (t.some((v) => !Number.isInteger(v))) fail(`max ${max}: fractional ticks ${t}`);
  if (t[t.length - 1] < max) fail(`max ${max}: axis tops out at ${t[t.length - 1]}`);
}
console.log("ok");
