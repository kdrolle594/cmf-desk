// Workout tab: count dumbbell curls from the watch accelerometer.
// The count, angle and sets come from the server; this page only shows them and sends Start / Stop.

// ---------------- pure helpers (tests/js/workout_format.mjs) ----------------

export function fmtSecs(s) {
  if (s == null || !Number.isFinite(s)) return "";
  s = Math.max(0, Math.round(s));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** One line under the count: what the set is doing right now. */
export function statusLine(w) {
  if (!w.active) return "Press Start, then curl with the arm that wears the watch.";
  if (w.sensor === "waiting") return "Waiting for the watch. Is it connected and awake?";
  if (w.calibrating) return "Hold your arm straight and still…";
  return w.target ? `Target ${w.target}` : "Counting";
}

export function setLine(s, clockFn) {
  const tgt = s.target ? ` of ${s.target}` : "";
  return `${clockFn(s.started_ts)} · ${s.reps}${tgt} curls · ${fmtSecs(s.duration_s)}`;
}

/** SVG polyline points for angles (0 to 180 degrees) across a W x H box. */
export function sparkPoints(vals, W, H) {
  if (vals.length < 2) return "";
  const step = W / (vals.length - 1);
  return vals.map((v, i) => `${(i * step).toFixed(1)},${(H - (Math.min(180, Math.max(0, v)) / 180) * H).toFixed(1)}`).join(" ");
}

// ---------------- page ----------------

const $ = (s) => document.querySelector(s);
const HISTORY = 150;                 // about 30 s of readings at 5 per second
let api, clockFn;
let state = { active: false, reps: 0 };
let angles = [];
let lastStop = null;                 // when the last set ended, for the rest timer
let restTimer = null;

export function init(apiFn, clock) {
  api = apiFn; clockFn = clock;
  $("#wkStart").onclick = start;
  $("#wkStop").onclick = stop;
  $("#wkMinus").onclick = () => adjust(-1);
  $("#wkPlus").onclick = () => adjust(1);
}

export async function show() {
  try {
    const r = await api("/api/workout");
    render(r);
    renderSets(r.sets);
  } catch (err) { message(err.message, true); }
}

export function handle(e) {
  if (e.type !== "workout") return;
  if (e.active && e.angle != null) {
    angles.push(e.angle);
    if (angles.length > HISTORY) angles.splice(0, angles.length - HISTORY);
  }
  render(e);
}

function message(text, isErr = false) {
  const m = $("#wkMsg");
  m.textContent = text || "";
  m.hidden = !text;
  m.classList.toggle("err", isErr);
}

function render(w) {
  state = w;
  $("#wkCount").textContent = w.reps ?? 0;
  $("#wkStatus").textContent = statusLine(w);
  $("#wkStart").disabled = !!w.active;
  $("#wkStop").disabled = !w.active;
  $("#wkMinus").disabled = $("#wkPlus").disabled = !w.active;
  $("#wkTarget").disabled = !!w.active;
  $("#wkSpark").setAttribute("points", sparkPoints(angles, 300, 60));
}

function renderSets(sets) {
  const ul = $("#wkSets");
  ul.replaceChildren();
  if (!sets.length) {
    const li = document.createElement("li");
    li.textContent = "No sets yet today.";
    ul.append(li);
    return;
  }
  for (const s of sets.slice().reverse()) {
    const li = document.createElement("li");
    li.textContent = setLine(s, clockFn);
    ul.append(li);
  }
}

function tickRest() {
  const el = $("#wkRest");
  if (state.active || !lastStop) { el.textContent = ""; return; }
  el.textContent = `Rest ${fmtSecs((Date.now() - lastStop) / 1000)}`;
}

async function start() {
  const t = parseInt($("#wkTarget").value, 10);
  angles = [];
  message("");
  try { render(await api("/api/workout/start", { target: Number.isFinite(t) && t > 0 ? t : null })); }
  catch (err) { message(err.message, true); }
  tickRest();
}

async function stop() {
  try {
    const r = await api("/api/workout/stop", {});
    render(r);
    renderSets(r.sets);
    lastStop = Date.now();
    clearInterval(restTimer);
    restTimer = setInterval(tickRest, 1000);
    tickRest();
    message(r.saved ? "" : "Nothing was saved: the set had no reps.");
  } catch (err) { message(err.message, true); }
}

async function adjust(delta) {
  try { render(await api("/api/workout/adjust", { delta })); }
  catch (err) { message(err.message, true); }
}
