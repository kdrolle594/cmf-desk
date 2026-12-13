// Health section (dashboard + detail screens) and Trends. Data comes from /api/health/*;
// nothing here leaves the PC.
import {
  COL, axisTicks, clock, evidence, fmt, hm, hourlyBars, hypnogram, rangeBars, rings, runningTotal,
  stageBars, trendChart, valueBars,
} from "./charts.js";
import { bodyStats, cmToFtIn, cmToIn, dist, distNum, distUnit, ftInToCm, inToCm, kgToLb, lbToKg } from "./body.js";

const $ = (s) => document.querySelector(s);
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const todayIso = () => iso(new Date());
const nice = (s) => new Date(s + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
const RED = COL.red, WHITE = "#f2f2f2";

const COPY = {
  noInsights: "Not enough history yet for patterns. Insights appear after about 2 weeks of syncing.",
};

let api;
const state = {
  cmp: "yesterday",           // "yesterday" | "average" | ISO date
  view: localStorage.getItem("cmf.stepsView") || "hourly",
  range: localStorage.getItem("cmf.range") || "4w",
  days: [],                   // dates with step data (comparison picker)
  goals: { steps: 5000, kcal: 400 },
  units: "metric",
  body: { height_cm: null, weight_kg: null, age: null, waist_cm: null },
  p: {},                      // period + date per detail screen ("activity", "sleep", "hr", ...)
  route: "health",
};
const periodOf = (key) => (state.p[key] ||= { period: "d", date: todayIso() });

function text(tag, cls, t) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (t !== undefined) e.textContent = t;
  return e;
}
const svgEl = () => document.createElementNS("http://www.w3.org/2000/svg", "svg");

function setChips(container, value) {
  container.querySelectorAll("[data-v]").forEach((b) => b.classList.toggle("on", b.dataset.v === value));
}

function limitPicker(input, dates) {
  if (dates.length) { input.min = dates[0]; input.max = dates[dates.length - 1]; }
}

// A big dot-matrix number with small units: dotNum(el, [["7", "h "], ["10", "m"]]).
function dotNum(node, parts) {
  node.replaceChildren();
  for (const [v, unit] of parts) {
    node.append(String(v));
    if (unit) node.append(text("small", "", unit));
  }
}
const hmParts = (sec) => {
  const m = Math.round(sec / 60);
  return m >= 60 ? [[Math.floor(m / 60), "h "], [m % 60, "m"]] : [[m, "m"]];
};

// Rows of <dt>label</dt><dd>value</dd>. A row is [label, value] with optional .note and .tone.
function statRows(dl, rows) {
  dl.replaceChildren();
  for (const r of rows) {
    const dt = text("dt", r.cls || "", r[0]);
    if (r.note) dt.append(text("small", "", r.note));
    dl.append(dt, text("dd", r.tone || "", r[1]));
  }
}
const row = (label, value, extra = {}) => Object.assign([label, value], extra);

// Goals, units and the body profile live in settings.
async function loadGoals() {
  try {
    const s = (await api("/api/status")).settings;
    state.goals = { steps: s.goal_steps || 5000, kcal: s.goal_kcal || 400 };
    state.units = s.units === "imperial" ? "imperial" : "metric";
    state.body = { height_cm: s.height_cm ?? null, weight_kg: s.weight_kg ?? null, age: s.age ?? null,
                   waist_cm: s.waist_cm ?? null };
  } catch { /* keep defaults */ }
  document.body.classList.toggle("imperial", state.units === "imperial");
}

function ringRows(dl, m) {
  const g = state.goals;
  statRows(dl, [row("Calories (kcal)", `${fmt(m.kcal)} / ${fmt(g.kcal)}`, { cls: "dotred" }),
                row("Steps", `${fmt(m.steps)} / ${fmt(g.steps)}`, { cls: "dotwhite" }),
                row("Distance", dist(m.km, state.units))]);
}
const ringItems = (m) => [{ name: "Calories", value: m.kcal, goal: state.goals.kcal, color: RED },
                          { name: "Steps", value: m.steps, goal: state.goals.steps, color: WHITE }];

// ---------------- period header (D / W / M / Y, arrows, calendar) ----------------
const PERIODS = [["d", "D"], ["w", "W"], ["m", "M"], ["y", "Y"]];

export function shift(date, period, n) {
  const d = new Date(date + "T12:00:00");
  if (period === "d") d.setDate(d.getDate() + n);
  else if (period === "w") d.setDate(d.getDate() + 7 * n);
  else if (period === "m") { d.setDate(1); d.setMonth(d.getMonth() + n); }
  else { d.setDate(1); d.setMonth(0); d.setFullYear(d.getFullYear() + n); }
  return iso(d);
}
// First day of the period that holds date (weeks start on Monday).
export function periodStart(date, period) {
  const d = new Date(date + "T12:00:00");
  if (period === "w") d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  else if (period === "m") d.setDate(1);
  else if (period === "y") { d.setDate(1); d.setMonth(0); }
  return iso(d);
}

export function periodTitle(m, today = todayIso()) {
  const { period, from, to, date } = m;
  if (period === "d") return date === today ? "Today" : nice(date);
  if (period === "y") return from.slice(0, 4);
  if (period === "m") return new Date(from + "T12:00:00").toLocaleDateString("en-US", { month: "long", year: "numeric" });
  const f = (s) => new Date(s + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return `${f(from)} – ${f(to)}`;
}

// Builds (once) and updates the header of a detail page. key picks the saved period.
function header(page, title, key) {
  const sec = document.querySelector(`[data-page="${page}"] .phead`);
  if (!sec.dataset.built) {
    sec.dataset.built = "1";
    const back = text("a", "back", "‹ Health");
    back.href = "#health";
    const tabs = text("div", "chips ptabs");
    for (const [v, t] of PERIODS) {
      const b = text("button", "chip", t);
      b.dataset.v = v;
      tabs.append(b);
    }
    const nav = text("div", "pnav");
    const prev = text("button", "chip prev", "‹"), next = text("button", "chip next", "›");
    prev.setAttribute("aria-label", "Earlier"); next.setAttribute("aria-label", "Later");
    const cal = text("button", "chip", "Calendar");
    const pick = document.createElement("input");
    pick.type = "date"; pick.className = "hiddenpick"; pick.setAttribute("aria-label", "Pick a date");
    nav.append(prev, text("span", "plabel"), next, cal, pick);
    sec.append(back, text("h2", "ptitle"), tabs, nav);
    const go = (fn) => { fn(periodOf(sec.dataset.key)); refresh(state.route); };
    tabs.addEventListener("click", (e) => {
      const v = e.target.closest("[data-v]")?.dataset.v;
      if (v) go((p) => { p.period = v; });
    });
    prev.onclick = () => go((p) => { p.date = shift(p.date, p.period, -1); });
    next.onclick = () => go((p) => { p.date = shift(p.date, p.period, 1); });
    cal.onclick = () => (pick.showPicker ? pick.showPicker() : pick.focus());
    pick.onchange = () => { if (pick.value) go((p) => { p.date = pick.value; }); };
  }
  sec.dataset.key = key;
  const p = periodOf(key);
  if (p.date > todayIso()) p.date = todayIso();
  sec.querySelector(".ptitle").textContent = title;
  setChips(sec.querySelector(".ptabs"), p.period);
  const pick = sec.querySelector("input");
  pick.max = todayIso();
  pick.value = p.date;
  // No "later" past the period that holds today.
  sec.querySelector(".next").disabled = periodStart(shift(p.date, p.period, 1), p.period) > todayIso();
  return { p, setLabel: (m) => { sec.querySelector(".plabel").textContent = periodTitle(m); } };
}

// ---------------- dashboard ----------------
function card(href, title) {
  const a = text("a", "card hcard");
  a.href = href;
  a.append(text("h3", "", title));
  return a;
}

const BANDS = [["relaxed", "Relaxed", 1, 29], ["normal", "Normal", 30, 59], ["medium", "Medium", 60, 79], ["high", "High", 80, 99]];
export const stressBand = (v) => (BANDS.find(([, , lo, hi]) => v >= lo && v <= hi) || [0, v >= 100 ? "High" : "Relaxed"])[1];

async function loadDashboard() {
  const t = todayIso();
  await loadGoals();
  const get = (kind) => api(`/api/health/metric?kind=${kind}&period=d&date=${t}`);
  const [act, hr, sp, st, sl] = await Promise.all(["activity", "hr", "spo2", "stress", "sleep"].map(get));
  const box = $("#hDash");
  box.replaceChildren();

  const a = card("#health/activity", "Today's activities");
  a.classList.add("wide");
  const body = text("div", "ringcard");
  const rs = svgEl();
  rings(rs, ringItems(act), 150);
  const dl = text("dl", "ringrows");
  ringRows(dl, act);
  body.append(rs, dl);
  a.append(body);
  box.append(a);

  for (const [m, kind, title, unit] of [[hr, "hr", "Heart rate", " bpm"], [sp, "spo2", "Blood oxygen", "%"]]) {
    const c = card(`#health/${kind}`, title);
    c.append(text("p", "hval", m.latest ? `${m.latest[1]}${unit}` : "No data"));
    if (m.latest) {
      c.append(text("p", "hint", `Latest, at ${clock(m.latest[0])}`));
      const s = svgEl();
      rangeBars(s, "d", m.bars, { ticks: axisTicks(kind, m.min, m.max), small: true, unit, label: `${title} today` });
      c.append(s);
    }
    box.append(c);
  }

  const s = card("#health/sleep", "Sleep");
  if (sl.avg) {
    s.append(text("p", "hval", `${hm(sl.avg.asleep)} asleep`));
    const split = text("div", "split");
    for (const [k, n] of [["deep", 1], ["light", 2], ["rem", 3]]) {
      const seg = text("i");
      seg.style.flex = String(sl.avg[k] || 0);
      seg.style.background = COL.stage[n];
      split.append(seg);
    }
    s.append(split, text("p", "hint", "Last night"));
  } else s.append(text("p", "hval", "No data"));
  box.append(s);

  const c = card("#health/stress", "Stress");
  if (st.latest) {
    const v = st.latest[1];
    c.append(text("p", "hval", `${v} · ${stressBand(v)}`));
    const meter = text("div", "meter");
    const knob = text("i");
    knob.style.left = `${Math.min(100, Math.max(0, v))}%`;
    meter.append(knob);
    c.append(meter, text("p", "hint", `Latest, at ${clock(st.latest[0])}`));
  } else c.append(text("p", "hval", "No data"));
  box.append(c);

  const b = card("#health/body", "Body");
  const bs = bodyStats(state.body);
  if (bs.main) {
    const [v, name, word] = bs.main === "whtr" ? [bs.whtr.toFixed(2), "Waist-to-height", bs.whtrBand]
      : [bs.bmi.toFixed(1), "BMI", bs.bmiBand];
    b.append(text("p", "hval", v), text("p", "hint", word ? `${name} · ${word}` : name));
  } else b.append(text("p", "hval", "Not set"), text("p", "hint", "Add your height and weight"));
  box.append(b);
}

// ---------------- body ----------------
const num = (sel) => { const v = $(sel).value.trim(); return v === "" ? null : +v; };

function fillBodyForm() {
  const p = state.body, imp = state.units === "imperial";
  $("#wLbl").textContent = imp ? "Weight (lb)" : "Weight (kg)";
  $("#waistLbl").textContent = imp ? "Waist (in), optional" : "Waist (cm), optional";
  const w = $("#wVal"), waist = $("#waistVal");
  [w.min, w.max] = imp ? [44, 770] : [20, 350];
  [waist.min, waist.max] = imp ? [16, 79] : [40, 200];
  const r1 = (x) => (x == null ? "" : String(Math.round(x * 10) / 10));
  $("#hCm").value = r1(p.height_cm);
  const [ft, inch] = p.height_cm ? cmToFtIn(p.height_cm) : ["", ""];
  $("#hFt").value = ft; $("#hIn").value = inch;
  w.value = r1(p.weight_kg == null ? null : imp ? kgToLb(p.weight_kg) : p.weight_kg);
  $("#ageVal").value = p.age ?? "";
  waist.value = r1(p.waist_cm == null ? null : imp ? cmToIn(p.waist_cm) : p.waist_cm);
}

// The form's values in metric, or an error message.
export function readBody(v, units) {
  const imp = units === "imperial";
  const height = imp ? (v.ft == null && v.inch == null ? null : ftInToCm(v.ft, v.inch)) : v.cm;
  const weight = v.weight == null ? null : imp ? lbToKg(v.weight) : v.weight;
  const waist = v.waist == null ? null : imp ? inToCm(v.waist) : v.waist;
  const check = [["height", height, 50, 250], ["weight", weight, 20, 350], ["age", v.age, 5, 120], ["waist", waist, 40, 200]];
  for (const [name, x, lo, hi] of check) {
    if (x != null && !(x >= lo && x <= hi)) return { error: `That ${name} looks out of range. Check the number and the units.` };
  }
  if (v.age != null && !Number.isInteger(v.age)) return { error: "Age should be a whole number." };
  const r1 = (x) => (x == null ? 0 : Math.round(x * 10) / 10);   // 0 clears a value
  return { height_cm: r1(height), weight_kg: r1(weight), age: v.age ?? 0, waist_cm: r1(waist) };
}

async function saveBody(e) {
  e.preventDefault();
  const msg = $("#bodyMsg");
  const res = readBody({ cm: num("#hCm"), ft: num("#hFt"), inch: num("#hIn"), weight: num("#wVal"),
                         age: num("#ageVal"), waist: num("#waistVal") }, state.units);
  if (res.error) { msg.textContent = res.error; return; }
  try {
    await api("/api/settings", res);
    msg.textContent = "Saved";
    await loadBody();
  } catch (err) { msg.textContent = err.message; }
}

async function loadBody() {
  await loadGoals();
  if (document.activeElement?.closest?.("#bodyForm") == null) fillBodyForm();
  const s = bodyStats(state.body);
  const big = $("#bodyBig"), sub = $("#bodySub");
  if (s.main === "whtr") {
    $("#bodyMainLbl").textContent = "WAIST-TO-HEIGHT RATIO";
    big.textContent = s.whtr.toFixed(2);
    sub.textContent = s.whtrBand || "";
  } else if (s.main === "bmi") {
    $("#bodyMainLbl").textContent = "BMI";
    big.textContent = s.bmi.toFixed(1);
    sub.textContent = (s.bmiBand || "") + (s.bmiBand ? ". " : "") + "Add your waist for a better guide.";
  } else {
    $("#bodyMainLbl").textContent = "BODY MEASURES";
    big.textContent = "--";
    sub.textContent = "Add your height and weight below.";
  }
  const rows = [];
  if (s.whtr != null) rows.push(row("Waist-to-height ratio", s.whtr.toFixed(2),
    { note: `${s.whtrBand ? s.whtrBand + " · " : ""}healthy range 0.40 to 0.49`, tone: s.whtrTone }));
  if (s.bmi != null) rows.push(row("BMI", s.bmi.toFixed(1),
    { note: `${s.bmiBand ? s.bmiBand + " · " : ""}healthy range 18.5 to 24.9`, tone: s.bmiTone }));
  if (s.adult === false) rows.push(row("Under 18", "–",
    { note: "Adult ranges don't apply. A doctor uses charts for age and sex." }));
  if (s.missing.length && s.main) rows.push(row("Not entered", s.missing.join(", ")));
  statRows($("#bodyStats"), rows);
}

// ---------------- heart rate / blood oxygen / stress ----------------
const METRIC_PAGES = {
  hr: { title: "Heart rate", avg: "AVERAGE HEART RATE", unit: " bpm", big: " bpm" },
  spo2: { title: "Blood oxygen", avg: "AVERAGE BLOOD OXYGEN", unit: "%", big: "%" },
  stress: { title: "Stress", avg: "AVERAGE STRESS", unit: "", big: "" },
};

async function loadMetric(kind) {
  const cfg = METRIC_PAGES[kind];
  const { p, setLabel } = header("metric", cfg.title, kind);
  const m = await api(`/api/health/metric?kind=${kind}&period=${p.period}&date=${p.date}`);
  setLabel(m);
  $("#mLabel").textContent = cfg.avg;
  const has = m.avg != null;
  $("#mEmpty").hidden = has;
  $("#mChart").style.display = has ? "" : "none";
  dotNum($("#mBig"), has ? [[m.avg, cfg.big]] : [["--"]]);
  const per = m.period === "d" ? "hour" : m.period === "y" ? "month" : "day";
  if (has) rangeBars($("#mChart"), m.period, m.bars, { ticks: axisTicks(kind, m.min, m.max), unit: cfg.unit,
    label: `${cfg.title}: lowest to highest reading per ${per}` });
  const v = (x) => (x == null ? "--" : `${x}${cfg.unit}`);
  const rows = [];
  if (kind === "hr") rows.push(row("Resting", v(m.resting)));
  rows.push(row("Highest", v(m.max)), row("Lowest", v(m.min)));
  statRows($("#mStats"), rows);

  $("#mExtraCard").hidden = kind === "hr";
  if (kind === "spo2") {
    $("#mExtraTitle").textContent = "BLOOD OXYGEN LEVELS";
    statRows($("#mExtra"), [row("Active", "95% or more"), row("Resting", "90% or more"), row("Needs attention", "under 90%")]);
    $("#mExtraHint").textContent = "These are the reference levels Nothing X shows. They're general guides, not medical advice.";
  } else if (kind === "stress") {
    $("#mExtraTitle").textContent = "STRESS LEVEL";
    const pct = (x) => (x == null || x === 0 ? "–" : `${x}%`);
    statRows($("#mExtra"), [...BANDS].reverse().map(([k, name, lo, hi]) => row(`${name} (${lo}–${hi})`, pct(m.bands && m.bands[k]))));
    $("#mExtraHint").textContent = "Share of this period's stress readings in each band.";
  }
}

// ---------------- sleep ----------------
// Nothing X's reference ranges. "warn" marks a value outside its range.
export function sleepAnalysis(m) {
  const a = m.avg, r = m.ratio;
  const check = (x, lo, hi) => (x == null ? ["--", ""] : x < lo ? ["Low", "warn"] : x > hi ? ["High", "warn"] : ["Normal", ""]);
  const add = (name, value, ref, [word, tone]) => row(name, word, { note: `${value} · reference ${ref}`, tone });
  return [
    add(m.period === "d" ? "Night sleep" : "Night sleep (average)", hm(a.asleep), "6–10 h", check(a.asleep / 3600, 6, 10)),
    add("Deep sleep ratio", `${r.deep}%`, "20–60%", check(r.deep, 20, 60)),
    add("Light sleep ratio", `${r.light}%`, "under 55%", check(r.light, 0, 55)),
    add("REM ratio", `${r.rem}%`, "10–30%", check(r.rem, 10, 30)),
    add("Awake", `${a.awake_times} ${a.awake_times === 1 ? "time" : "times"}`, "0–1 times", check(a.awake_times, 0, 1)),
  ];
}

async function loadSleep() {
  const { p, setLabel } = header("sleep", "Sleep", "sleep");
  const m = await api(`/api/health/metric?kind=sleep&period=${p.period}&date=${p.date}`);
  setLabel(m);
  const day = p.period === "d";
  $("#sleepDay").hidden = !day;
  $("#sleepRange").hidden = day;
  $("#sleepAnalysisCard").hidden = !m.avg;
  if (m.avg) statRows($("#sleepAnalysis"), sleepAnalysis(m));
  if (day) return loadNight(p.date);

  dotNum($("#sleepAvg"), m.avg ? hmParts(m.avg.asleep) : [["--"]]);
  const bars = m.bars.map((b) => ({ ...b, hours: b.asleep / 3600 }));
  valueBars($("#sleepChart"), m.period, bars, {
    field: "hours", ticks: axisTicks("sleep", 0, Math.max(0, ...bars.map((b) => b.hours))),
    fmt: (v) => (Number.isInteger(v) ? String(v) : hm(v * 3600)), label: "Time asleep per night" });
  statRows($("#sleepRows"), [
    row(`Average night sleep (${m.nights} ${m.nights === 1 ? "night" : "nights"})`, m.avg ? hm(m.avg.asleep) : "--"),
    row(`Average nap (${m.nap_days || 0} ${m.nap_days === 1 ? "day" : "days"})`, m.nap_avg ? hm(m.nap_avg) : "–"),
  ]);
  stageBars($("#sleepSplit"), m.avg ? { 1: m.avg.deep, 2: m.avg.light, 3: m.avg.rem, 4: m.avg.awake } : {});
}

async function loadNight(date) {
  const n = await api(`/api/health/sleep?date=${date}`);
  const has = n && n.sessions.length;
  $("#sleepEmpty").hidden = !!has;
  $("#sleepBody").hidden = !has;
  renderNaps(n ? n.naps : []);
  const label = date === todayIso() ? "Last night" : "Night before " + nice(date);
  if (!has) { dotNum($("#sleepDur"), [["--"]]); $("#sleepSub").textContent = label; return; }
  const total = [1, 2, 3, 4].reduce((a, k) => a + (n.totals[k] || 0), 0);
  dotNum($("#sleepDur"), hmParts(total - (n.totals[4] || 0)));
  $("#sleepSub").textContent = `${label}, ${clock(n.start)} to ${clock(n.wake)} · ${hm(total)} in bed`;
  hypnogram($("#hypno"), n.stages, n.start, n.wake);
  stageBars($("#stageBars"), n.totals);
}

function renderNaps(naps) {
  const box = $("#naps");
  box.replaceChildren();
  box.hidden = !naps.length;
  if (!naps.length) return;
  box.append(text("h3", "", naps.length === 1 ? "Nap" : "Naps"));
  for (const nap of naps) {
    const secs = [1, 2, 3, 4].reduce((a, k) => a + (nap.totals[k] || 0), 0) || nap.wake - nap.start;
    box.append(text("p", "", `${clock(nap.start)} to ${clock(nap.wake)} · ${hm(secs)}`));
  }
}

// ---------------- activity ----------------
async function loadActivity() {
  const { p, setLabel } = header("activity", "Activity details", "activity");
  await loadGoals();
  const m = await api(`/api/health/metric?kind=activity&period=${p.period}&date=${p.date}`);
  setLabel(m);
  const day = p.period === "d";
  $("#actDay").hidden = !day;
  $("#actRange").hidden = day;
  const g = state.goals;
  if (!day) {
    dotNum($("#actStepsAvg"), [[m.steps_avg == null ? "--" : fmt(m.steps_avg)]]);
    dotNum($("#actKcalAvg"), [[m.kcal_avg == null ? "--" : fmt(m.kcal_avg), " kcal"]]);
    const per = m.period === "y" ? "Daily average per month" : "Daily total";
    const maxS = Math.max(g.steps, ...m.bars.map((b) => b.steps || 0));
    const maxK = Math.max(g.kcal, ...m.bars.map((b) => b.kcal || 0));
    valueBars($("#actStepsChart"), m.period, m.bars, { field: "steps", ticks: axisTicks("steps", 0, maxS),
      unit: " steps", goal: g.steps, label: `${per} of steps` });
    valueBars($("#actKcalChart"), m.period, m.bars, { field: "kcal", ticks: axisTicks("kcal", 0, maxK),
      unit: " kcal", goal: g.kcal, label: `${per} of calories` });
    statRows($("#actTotals"), [row("Days with data", String(m.days)), row("Total steps", fmt(m.steps)),
      row("Total calories", `${fmt(m.kcal)} kcal`), row("Total distance", dist(m.km, state.units))]);
    return;
  }

  // Seven days with mini rings; a tap picks that day.
  const strip = $("#actStrip");
  strip.replaceChildren();
  for (const d of m.strip) {
    const b = text("button", "sday" + (d.date === p.date ? " on" : ""));
    b.append(text("span", "", d.date === todayIso() ? "Today" : `${+d.date.slice(5, 7)}/${+d.date.slice(8)}`));
    const s = svgEl();
    rings(s, ringItems(d), 44, true);
    b.append(s);
    b.onclick = () => { p.date = d.date; refresh(state.route); };
    strip.append(b);
  }
  rings($("#actRings"), ringItems(m), 170);
  ringRows($("#actRows"), m);
  dotNum($("#kcalBig"), [[fmt(m.kcal)], [" / " + fmt(g.kcal) + " kcal"]]);
  valueBars($("#kcalChart"), "d", m.bars, { field: "kcal", unit: " kcal",
    ticks: axisTicks("kcal", 0, Math.max(10, ...m.bars.map((b) => b.kcal || 0))), label: "Calories per hour" });
  await loadSteps(p.date);
}

async function loadSteps(date) {
  state.days = await api("/api/health/days");
  limitPicker($("#cmpDate"), state.days);
  const d = await api(`/api/health/day?date=${date}`);
  const has = d.last_ts != null;
  $("#todayEmpty").hidden = has;
  $("#todayBody").hidden = !has;
  if (!has) return;

  const cmpWith = state.cmp;
  const cmp = await api(`/api/health/compare?date=${date}&with=${encodeURIComponent(cmpWith)}`);
  const cmpLabel = cmpWith === "yesterday" ? "Day before" : cmpWith === "average" ? "Average" : nice(cmpWith);
  const isToday = date === todayIso();
  const now = new Date();
  const nowHour = isToday ? now.getHours() + now.getMinutes() / 60 : null;

  $("#steps").textContent = fmt(d.steps);
  // Compare with the comparison day up to the same time as this day's last record.
  const last = new Date(d.last_ts * 1000), lh = last.getHours(), frac = last.getMinutes() / 60;
  const cmpBy = cmp.slice(0, lh).reduce((a, b) => a + b, 0) + (cmp[lh] || 0) * frac;
  const diff = Math.round(d.steps - cmpBy);
  const sub = $("#stepsSub");
  sub.replaceChildren(isToday ? "steps today. " : "steps. ");
  const who = cmpWith === "yesterday" ? "the day before" : cmpWith === "average" ? "your average" : nice(cmpWith);
  if (diff === 0) sub.append(`Level with ${who} by ${clock(d.last_ts)}`);
  else {
    sub.append(text("b", "", `${fmt(Math.abs(diff))} ${diff < 0 ? "fewer" : "more"}`));
    sub.append(` than ${who} by ${clock(d.last_ts)}`);
  }

  setChips($("#cmpChips"), ["yesterday", "average"].includes(cmpWith) ? cmpWith : "pick");
  $("#cmpPickLabel").textContent = ["yesterday", "average"].includes(cmpWith) ? "Pick a day…" : nice(cmpWith);
  setChips($("#viewChips"), state.view);
  $("#cmpLegend").textContent = cmpLabel;
  $("#dayLegend").textContent = isToday ? "Today" : nice(date);
  const draw = state.view === "running" ? runningTotal : hourlyBars;
  draw($("#stepsChart"), d.hourly, cmp, nowHour, cmpLabel);

  $("#tKm").textContent = distNum(d.km, state.units);
  $("#tKmUnit").textContent = " " + distUnit(state.units);
  $("#tKcal").textContent = fmt(d.kcal);
  $("#tRhr").textContent = d.resting_hr ?? "--";
  $("#tSpo2").textContent = d.spo2 ?? "--";
}

// ---------------- Trends ----------------
const METRICS = [
  ["steps", "Steps", (v) => fmt(v), " /day"],
  ["sleep_min", "Time asleep", null, ""],
  ["resting_hr", "Resting heart rate", (v) => fmt(v), " bpm"],
  ["spo2", "SpO2", (v) => fmt(v), " %"],
  ["stress", "Stress", (v) => fmt(v), ""],
  ["deep_min", "Deep sleep", null, ""],
];
const minsFmt = (v) => hm(v * 60);
const BEFORE = { "4w": "the 4 weeks before", "3m": "the 3 months before", "1y": "the year before" };

function changeText(key, t, range) {
  if (t.change == null || t.prev_avg == null || t.avg == null) return [null, "No earlier data"];
  let s;
  if (key === "steps") {
    const p = Math.round(t.change * 100);
    if (p === 0) return [null, "No change"];
    s = `${p > 0 ? "+" : ""}${p}%`;
  } else {
    const d = Math.round(t.avg - t.prev_avg);
    if (d === 0) return [null, "No change"];
    const unit = key.endsWith("_min") ? " min" : key === "resting_hr" ? " bpm" : key === "spo2" ? "%" : "";
    s = `${d > 0 ? "+" : ""}${d}${unit}`;
  }
  return [s, ` vs ${BEFORE[range] || "before"}`];
}

async function loadTrends() {
  const range = state.range;
  setChips($("#rangeChips"), range);
  const [ins, tr] = await Promise.all([api(`/api/health/insights?range=${range}`),
                                       api(`/api/health/trends?range=${range}`)]);
  const box = $("#insights");
  box.replaceChildren();
  if (!ins.length) box.append(text("p", "hint", COPY.noInsights));
  for (const i of ins) {
    const c = text("div", "card insight");
    c.append(text("p", "sentence", i.sentence), text("p", "hint", i.detail));
    const svg = svgEl();
    c.append(svg);
    box.append(c);
    evidence(svg, i.evidence);
  }

  const grid = $("#trendGrid");
  grid.replaceChildren();
  for (const [key, title, f, unit] of METRICS) {
    const t = tr[key];
    const c = text("div", "card");
    const head = text("div", "head");
    head.append(text("h3", "", title));
    const now = text("span", "now");
    if (t.avg == null) now.textContent = "--";
    else if (key.endsWith("_min")) {
      const m = Math.round(t.avg);
      now.append(String(Math.floor(m / 60)), text("small", "", "h "), String(m % 60), text("small", "", "m"));
    } else { now.append(f(t.avg)); if (unit) now.append(text("small", "", unit)); }
    head.append(now);
    const [b, rest] = changeText(key, t, range);
    const chg = text("div", "chg");
    if (b) chg.append(text("b", "", b));
    chg.append(rest);
    const svg = svgEl();
    c.append(head, chg, svg);
    grid.append(c);
    trendChart(svg, t.daily, t.weekly, f || minsFmt);
  }
}

// ---------------- routing ----------------
// Routes: "health", "health/activity", "health/sleep", "health/hr|spo2|stress", "trends".
export const ROUTES = ["health", "health/activity", "health/sleep", "health/hr", "health/spo2", "health/stress",
  "health/body"];
// Old bookmarks from before the Health tab.
export const ALIASES = { today: "health/activity", sleep: "health/sleep" };

// The page (data-page attribute) that shows a route.
export function pageFor(route) {
  const [top, sub] = route.split("/");
  if (top !== "health" || !sub) return top;
  return METRIC_PAGES[sub] ? "metric" : sub;
}

export async function refresh(route) {
  state.route = route;
  const [top, sub] = route.split("/");
  let fn = null;
  if (top === "trends") fn = loadTrends;
  else if (top === "health" && !sub) fn = loadDashboard;
  else if (sub === "activity") fn = loadActivity;
  else if (sub === "sleep") fn = loadSleep;
  else if (sub === "body") fn = loadBody;
  else if (METRIC_PAGES[sub]) fn = () => loadMetric(sub);
  if (!fn) return;
  try { await fn(); } catch (e) { console.warn(`health ${route}:`, e); }
}

export function init(apiFn) {
  api = apiFn;
  $("#bodyForm").addEventListener("submit", saveBody);
  $("#cmpChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    if (v === "pick") { const p = $("#cmpDate"); p.showPicker ? p.showPicker() : p.focus(); return; }
    state.cmp = v; refresh(state.route);
  });
  $("#cmpDate").addEventListener("change", (e) => {
    const v = e.target.value;
    if (!v) return;
    if (!state.days.includes(v)) { e.target.setCustomValidity("No data for that day"); e.target.reportValidity(); return; }
    e.target.setCustomValidity("");
    state.cmp = v; refresh(state.route);
  });
  $("#viewChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    state.view = v; localStorage.setItem("cmf.stepsView", v); refresh(state.route);
  });
  $("#rangeChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    state.range = v; localStorage.setItem("cmf.range", v); refresh("trends");
  });
}
