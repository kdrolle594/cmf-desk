// Run by tests/test_web_js.py. Routing, period moves and sleep reference checks of the Health section.
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const h = await import("../../web/health.js");

const fail = (m) => { console.error(m); process.exit(1); };
const eq = (a, b, m) => { if (JSON.stringify(a) !== JSON.stringify(b)) fail(`${m}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };

eq(h.pageFor("health"), "health", "dashboard page");
eq(h.pageFor("health/activity"), "activity", "activity page");
eq(h.pageFor("health/sleep"), "sleep", "sleep page");
eq(["hr", "spo2", "stress"].map((k) => h.pageFor("health/" + k)), ["metric", "metric", "metric"], "metric pages");
eq(h.pageFor("trends"), "trends", "other tabs unchanged");
eq(h.ALIASES, { today: "health/activity", sleep: "health/sleep" }, "old links redirect");

eq(h.shift("2026-12-13", "d", -1), "2026-12-12", "previous day");
eq(h.shift("2026-12-13", "w", 1), "2026-12-20", "next week");
eq(h.shift("2026-01-31", "m", 1), "2026-02-01", "month move does not skip February");
eq(h.shift("2026-12-13", "y", -1), "2025-01-01", "previous year");
eq(h.periodStart("2026-12-13", "w"), "2026-12-07", "weeks start Monday");
eq(h.periodStart("2026-12-07", "w"), "2026-12-07", "Monday is its own week start");
eq(h.periodStart("2026-12-13", "m"), "2026-12-01", "month start");

eq(h.periodTitle({ period: "d", date: "2026-12-13", from: "2026-12-13", to: "2026-12-13" }, "2026-12-13"), "Today", "today title");
eq(h.periodTitle({ period: "y", date: "2026-12-13", from: "2026-01-01", to: "2026-12-31" }), "2026", "year title");
eq(h.periodTitle({ period: "m", date: "2026-12-13", from: "2026-12-01", to: "2026-12-31" }), "December 2026", "month title");

eq([1, 29, 30, 59, 60, 80, 99].map(h.stressBand), ["Relaxed", "Relaxed", "Normal", "Normal", "Medium", "High", "High"], "stress bands");

const rows = h.sleepAnalysis({ period: "d", avg: { asleep: 5 * 3600, awake_times: 2 }, ratio: { deep: 25, light: 60, rem: 15 } });
eq(rows.map((r) => [r[0], r[1], r.tone]), [
  ["Night sleep", "Low", "warn"], ["Deep sleep ratio", "Normal", ""], ["Light sleep ratio", "High", "warn"],
  ["REM ratio", "Normal", ""], ["Awake", "High", "warn"]], "sleep reference checks");
console.log("ok");

// Body form: imperial input is stored in metric, blanks clear, bad values are refused.
eq(h.pageFor("health/body"), "body", "body page");
eq(h.readBody({ ft: 5, inch: 10, weight: 154, age: 30, waist: 32 }, "imperial"),
   { height_cm: 177.8, weight_kg: 69.9, age: 30, waist_cm: 81.3 }, "imperial to metric");
eq(h.readBody({ cm: 175, weight: 72, age: null, waist: null }, "metric"),
   { height_cm: 175, weight_kg: 72, age: 0, waist_cm: 0 }, "blanks clear");
eq(!!h.readBody({ cm: 17.5, weight: 72 }, "metric").error, true, "height in metres is refused");
eq(!!h.readBody({ cm: 175, weight: 72, age: 30.5 }, "metric").error, true, "age must be whole");
console.log("ok body");

// Phase 2 and 3 pages and the dashboard layout.
eq(["exercise", "active", "load"].map((k) => h.pageFor("health/" + k)), ["exercise", "active", "load"], "new pages");
eq(["health/exercise", "health/active", "health/load"].every((r) => h.ROUTES.includes(r)), true, "new routes");
const ids = (o) => o.map((c) => c.id + (c.on ? "" : "-"));
eq(ids(h.cardOrder(null)), h.CARDS.map(([id]) => id), "default card order");
eq(ids(h.cardOrder([{ id: "sleep" }, { id: "hr", on: false }, { id: "gone" }, { id: "sleep", on: false }])).slice(0, 4),
   ["sleep", "hr-", "activity", "exercise"], "saved order first, unknown and repeated ids dropped, new cards appended");
eq(h.cardOrder([]).length, h.CARDS.length, "empty layout shows every card");
eq(h.paceText(900, "metric"), "15:00 /km", "pace per km");
eq(h.paceText(373, "imperial"), "10:00 /mi", "pace per mile");
eq(h.paceText(null, "metric"), null, "no pace");
eq([0, 150, 1000, 5000].map(h.loadPos), [0, 15, 100, 100], "load marker position");
