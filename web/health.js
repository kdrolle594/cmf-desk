// Today / Sleep / Trends tabs. Data comes from /api/health/*; nothing here leaves the PC.
import { clock, evidence, fmt, hm, hourlyBars, hypnogram, runningTotal, stageBars, trendChart } from "./charts.js";

const $ = (s) => document.querySelector(s);
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const todayIso = () => iso(new Date());
const nice = (s) => new Date(s + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });

const COPY = {
  noDay: "No data for today yet. It appears after the watch syncs.",
  noSleep: "No sleep recorded for this night.",
  noInsights: "Not enough history yet for patterns. Insights appear after about 2 weeks of syncing.",
};

let api;
const state = {
  cmp: "yesterday",           // "yesterday" | "average" | ISO date
  view: localStorage.getItem("cmf.stepsView") || "hourly",
  night: null,                // ISO date or null = last night
  range: localStorage.getItem("cmf.range") || "4w",
  days: [],                   // dates with step data (Today's comparison picker)
  nights: [],                 // nights with sleep (Sleep's night picker)
};

function text(tag, cls, t) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (t !== undefined) e.textContent = t;
  return e;
}

function setChips(container, value) {
  container.querySelectorAll("[data-v]").forEach((b) => b.classList.toggle("on", b.dataset.v === value));
}

// Limits a date picker to the span of dates that have data (gaps are checked on change).
function limitPicker(input, dates) {
  if (dates.length) { input.min = dates[0]; input.max = dates[dates.length - 1]; }
}

// ---------------- Today ----------------
async function loadToday() {
  const date = todayIso();
  state.days = await api("/api/health/days");
  limitPicker($("#cmpDate"), state.days);
  const d = await api(`/api/health/day?date=${date}`);
  const has = d.last_ts != null;
  $("#todayEmpty").hidden = has;
  $("#todayBody").hidden = !has;
  if (!has) return;

  const cmpWith = state.cmp;
  const cmp = await api(`/api/health/compare?date=${date}&with=${encodeURIComponent(cmpWith)}`);
  const cmpLabel = cmpWith === "yesterday" ? "Yesterday" : cmpWith === "average" ? "Average" : nice(cmpWith);
  const now = new Date();
  const nowHour = now.getHours() + now.getMinutes() / 60;

  $("#steps").textContent = fmt(d.steps);
  // Compare with the comparison day up to the same time as today's last record.
  const last = new Date(d.last_ts * 1000), lh = last.getHours(), frac = last.getMinutes() / 60;
  const cmpBy = cmp.slice(0, lh).reduce((a, b) => a + b, 0) + (cmp[lh] || 0) * frac;
  const diff = Math.round(d.steps - cmpBy);
  const sub = $("#stepsSub");
  sub.replaceChildren("steps today. ");
  const who = cmpWith === "yesterday" ? "yesterday" : cmpWith === "average" ? "your average" : nice(cmpWith);
  if (diff === 0) sub.append(`Level with ${who} by ${clock(d.last_ts)}`);
  else {
    sub.append(text("b", "", `${fmt(Math.abs(diff))} ${diff < 0 ? "fewer" : "more"}`));
    sub.append(` than ${who} by ${clock(d.last_ts)}`);
  }

  setChips($("#cmpChips"), ["yesterday", "average"].includes(cmpWith) ? cmpWith : "pick");
  $("#cmpPickLabel").textContent = ["yesterday", "average"].includes(cmpWith) ? "Pick a day…" : nice(cmpWith);
  setChips($("#viewChips"), state.view);
  $("#cmpLegend").textContent = cmpLabel;
  const draw = state.view === "running" ? runningTotal : hourlyBars;
  draw($("#stepsChart"), d.hourly, cmp, nowHour, cmpLabel);

  $("#tKm").textContent = d.km.toFixed(2);
  $("#tKcal").textContent = fmt(d.kcal);
  $("#tRhr").textContent = d.resting_hr ?? "--";
  $("#tSpo2").textContent = d.spo2 ?? "--";
}

// ---------------- Sleep ----------------
async function loadSleep() {
  const date = state.night || todayIso();
  state.nights = await api("/api/health/nights");
  limitPicker($("#nightDate"), state.nights);
  $("#nightDate").value = date;
  setChips($("#nightChips"), state.night ? "pick" : "last");
  $("#nightPickLabel").textContent = state.night ? nice(state.night) : "Pick a night…";
  const n = await api(`/api/health/sleep?date=${date}`);
  const has = n && n.sessions.length;
  $("#sleepEmpty").hidden = !!has;
  $("#sleepBody").hidden = !has;
  renderNaps(n ? n.naps : []);
  if (!has) return;

  const total = [1, 2, 3, 4].reduce((a, k) => a + (n.totals[k] || 0), 0);
  const m = Math.round(total / 60), dur = $("#sleepDur");
  dur.replaceChildren(String(Math.floor(m / 60)), text("small", "", "h "), String(m % 60), text("small", "", "m"));
  // The big number is the whole night incl. awake time; "asleep" matches Trends' Time asleep.
  const asleep = total - (n.totals[4] || 0);
  $("#sleepSub").textContent = `${state.night ? "Night of " + nice(date) : "Last night"}, ` +
    `${clock(n.start)} to ${clock(n.wake)} · ${hm(asleep)} asleep`;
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
    const card = text("div", "card insight");
    card.append(text("p", "sentence", i.sentence), text("p", "hint", i.detail));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    card.append(svg);
    box.append(card);
    evidence(svg, i.evidence);
  }

  const grid = $("#trendGrid");
  grid.replaceChildren();
  for (const [key, title, f, unit] of METRICS) {
    const t = tr[key];
    const card = text("div", "card");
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
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    card.append(head, chg, svg);
    grid.append(card);
    trendChart(svg, t.daily, t.weekly, f || minsFmt);
  }
}

// ---------------- wiring ----------------
const loaders = { today: loadToday, sleep: loadSleep, trends: loadTrends };

export async function refresh(tab) {
  const fn = loaders[tab];
  if (!fn) return;
  try { await fn(); } catch (e) { console.warn(`health ${tab}:`, e); }
}

export function init(apiFn) {
  api = apiFn;
  $("#cmpChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    if (v === "pick") { const p = $("#cmpDate"); p.showPicker ? p.showPicker() : p.focus(); return; }
    state.cmp = v; refresh("today");
  });
  $("#cmpDate").addEventListener("change", (e) => {
    const v = e.target.value;
    if (!v) return;
    if (!state.days.includes(v)) { e.target.setCustomValidity("No data for that day"); e.target.reportValidity(); return; }
    e.target.setCustomValidity("");
    state.cmp = v; refresh("today");
  });
  $("#viewChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    state.view = v; localStorage.setItem("cmf.stepsView", v); refresh("today");
  });
  $("#nightChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (v === "last") { state.night = null; refresh("sleep"); }
    if (v === "pick") { const p = $("#nightDate"); p.showPicker ? p.showPicker() : p.focus(); }
  });
  $("#nightDate").addEventListener("change", (e) => {
    if (!e.target.value) return;
    if (!state.nights.includes(e.target.value)) {
      e.target.setCustomValidity("No sleep recorded for that night"); e.target.reportValidity(); return;
    }
    e.target.setCustomValidity("");
    state.night = e.target.value === todayIso() ? null : e.target.value; refresh("sleep");
  });
  $("#rangeChips").addEventListener("click", (e) => {
    const v = e.target.closest("[data-v]")?.dataset.v;
    if (!v) return;
    state.range = v; localStorage.setItem("cmf.range", v); refresh("trends");
  });
}
