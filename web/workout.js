// Workout tab: count dumbbell curls from the watch accelerometer, in sets with rest between them.
// The plan, count, rest and saved sets come from the server; this page shows them, sends the
// buttons, and speaks the cues the server sends (workout_cue events).

// ---------------- pure helpers (tests/js/workout_format.mjs) ----------------

export function fmtSecs(s) {
  if (s == null || !Number.isFinite(s)) return "";
  s = Math.max(0, Math.round(s));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function weightText(weight, unit) {
  return weight ? `${+weight} ${unit || "lb"} each` : "";
}

/** The small line above the count. */
export function setNoLine(w) {
  if (w.phase === "lifting") return `SET ${w.set_no} OF ${w.sets}`;
  if (w.phase === "resting") return `REST · NEXT: SET ${w.next_set} OF ${w.sets}`;
  return "";
}

/** One line under the count: what the workout is doing right now. */
export function statusLine(w) {
  if (w.phase === "resting") {
    return w.rest_left != null ? "Counting starts when the timer reaches 0:00. Arm down."
      : "Press Start next set when you're ready.";
  }
  if (!w.active) return "Set your plan, then press Start workout.";
  if (w.sensor === "waiting") return "Waiting for the watch. Is it connected and awake?";
  if (w.calibrating) return "Hold your arm straight and still…";
  const parts = [w.target ? `Target ${w.target}` : "Counting", weightText(w.weight, w.unit)];
  return parts.filter(Boolean).join(" · ");
}

export function setLine(s, clockFn) {
  const tgt = s.target ? ` of ${s.target}` : "";
  const parts = [clockFn(s.started_ts)];
  if (s.set_no) parts.push(`set ${s.set_no}`);
  parts.push(`${s.reps}${tgt} curls`);
  if (s.weight) parts.push(weightText(s.weight, s.unit));
  parts.push(fmtSecs(s.duration_s));
  return parts.join(" · ");
}

/** Today's total: sets, curls, and weight lifted (two dumbbells, so reps x weight x 2) when every set has a weight in one unit. */
export function totalLine(sets) {
  if (!sets.length) return "";
  const reps = sets.reduce((n, s) => n + s.reps, 0);
  let line = `${sets.length} set${sets.length === 1 ? "" : "s"} · ${reps} curls`;
  const units = new Set(sets.map((s) => s.weight ? s.unit : null));
  if (units.size === 1 && !units.has(null)) {
    const vol = sets.reduce((n, s) => n + s.reps * s.weight * 2, 0);
    line += ` · ${+vol.toFixed(1)} ${[...units][0]} lifted`;
  }
  return line;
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
const PLAN_KEY = "cmfdesk.wkPlan";
const VOICE_KEY = "cmfdesk.wkVoice";
let api, clockFn;
let state = { active: false, phase: "idle", reps: 0 };
let angles = [];
let restEnd = null;                  // performance.now() when the rest ends
let audio = null;

export function init(apiFn, clock) {
  api = apiFn; clockFn = clock;
  $("#wkStart").onclick = start;
  $("#wkFinish").onclick = () => post("/api/workout/finish", {}, true);
  $("#wkNext").onclick = () => post("/api/workout/next", {});
  $("#wkStop").onclick = () => post("/api/workout/stop", {}, true);
  $("#wkMinus").onclick = () => post("/api/workout/adjust", { delta: -1 });
  $("#wkPlus").onclick = () => post("/api/workout/adjust", { delta: 1 });
  $("#wkWeight").onchange = changeWeight;
  $("#wkUnit").onchange = changeWeight;
  const voice = $("#wkVoice");
  voice.checked = localStorage.getItem(VOICE_KEY) !== "off";
  voice.onchange = () => {
    localStorage.setItem(VOICE_KEY, voice.checked ? "on" : "off");
    if (voice.checked) speak("Voice on.");
  };
  loadPlan();
  setInterval(tick, 250);
}

export async function show() {
  try {
    const r = await api("/api/workout");
    render(r);
    renderHistory(r.history);
  } catch (err) { message(err.message, true); }
}

export function handle(e) {
  if (e.type === "workout_cue") { cue(e); return; }
  if (e.type !== "workout") return;
  if (e.active && e.angle != null) {
    angles.push(e.angle);
    if (angles.length > HISTORY) angles.splice(0, angles.length - HISTORY);
  }
  const wasPhase = state.phase, wasSet = state.set_no;
  render(e);
  if (e.phase !== wasPhase || e.set_no !== wasSet) refreshHistory();
}

function message(text, isErr = false) {
  const m = $("#wkMsg");
  m.textContent = text || "";
  m.hidden = !text;
  m.classList.toggle("err", isErr);
}

function render(w) {
  state = w;
  // A server from before sets sends no phase: then "active" is the only sign of a workout.
  const inWorkout = w.phase ? w.phase !== "idle" : !!w.active;
  restEnd = w.phase === "resting" && w.rest_left != null ? performance.now() + w.rest_left * 1000 : null;
  if (w.active) $("#wkCount").textContent = w.reps ?? 0;
  else if (!restEnd && w.phase !== "resting") $("#wkCount").textContent = w.reps ?? 0;
  $("#wkSetNo").textContent = setNoLine(w);
  $("#wkStatus").textContent = statusLine(w);
  $("#wkStart").disabled = !!inWorkout;
  $("#wkFinish").disabled = !w.active;
  $("#wkNext").hidden = w.phase !== "resting";
  $("#wkStop").disabled = !inWorkout;
  $("#wkMinus").disabled = $("#wkPlus").disabled = !w.active;
  for (const id of ["#wkSets", "#wkTarget", "#wkRestS"]) $(id).disabled = !!inWorkout;
  $("#wkSpark").setAttribute("points", sparkPoints(angles, 300, 60));
  tick();
}

function tick() {
  if (state.phase !== "resting") return;
  if (restEnd == null) { $("#wkCount").textContent = "–"; return; }
  $("#wkCount").textContent = fmtSecs((restEnd - performance.now()) / 1000);
}

function renderHistory(sets) {
  const ul = $("#wkHistory");
  ul.replaceChildren();
  $("#wkTotal").textContent = totalLine(sets);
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

async function refreshHistory() {
  try { renderHistory((await api("/api/workout")).history); } catch { /* the next event retries */ }
}

const num = (id) => { const v = parseFloat($(id).value); return Number.isFinite(v) && v > 0 ? v : null; };

function readPlan() {
  return {
    sets: Math.round(num("#wkSets") || 1),
    target: num("#wkTarget") ? Math.round(num("#wkTarget")) : null,
    weight: num("#wkWeight"),
    unit: $("#wkUnit").value,
    rest_s: Math.round(parseFloat($("#wkRestS").value) || 0),
  };
}

function loadPlan() {
  try {
    const p = JSON.parse(localStorage.getItem(PLAN_KEY) || "null");
    if (!p) return;
    $("#wkSets").value = p.sets ?? 3;
    $("#wkTarget").value = p.target ?? "";
    $("#wkWeight").value = p.weight ?? "";
    $("#wkUnit").value = p.unit === "kg" ? "kg" : "lb";
    $("#wkRestS").value = p.rest_s ?? 60;
  } catch { /* ignore a bad saved plan */ }
}

async function start() {
  const plan = readPlan();
  localStorage.setItem(PLAN_KEY, JSON.stringify(plan));
  unlockAudio();                     // browsers only play sound after a click on the page
  angles = [];
  message("");
  try { render(await api("/api/workout/start", plan)); }
  catch (err) { message(err.message, true); }
}

async function post(path, body, showSaved = false) {
  try {
    const r = await api(path, body);
    render(r);
    if (r.history) renderHistory(r.history);
    if (showSaved && "saved" in r && !r.saved && state.phase !== "idle") {
      message("That set had no reps, so it wasn't saved. Start it again when you're ready.");
    } else message("");
  } catch (err) { message(err.message, true); }
}

async function changeWeight() {
  const plan = readPlan();
  localStorage.setItem(PLAN_KEY, JSON.stringify(plan));
  if (!state.phase || state.phase === "idle") return;
  if (plan.unit !== state.unit) {
    message("The unit can't change during a workout. It applies to the next one.", true);
    return;
  }
  await post("/api/workout/weight", { weight: plan.weight });
}

// ---------------- sound ----------------

function unlockAudio() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch { audio = null; }
}

function beep(times = 1) {
  if (!audio) return;
  for (let i = 0; i < times; i++) {
    const t = audio.currentTime + i * 0.25;
    const osc = audio.createOscillator(), gain = audio.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.2, t);
    gain.gain.exponentialRampToValueAtTime(0.001, t + 0.18);
    osc.connect(gain).connect(audio.destination);
    osc.start(t);
    osc.stop(t + 0.2);
  }
}

function speak(text) {
  if (!("speechSynthesis" in window)) return;
  const u = new SpeechSynthesisUtterance(text);
  u.rate = 1.05;
  speechSynthesis.cancel();          // don't let old cues pile up
  speechSynthesis.speak(u);
}

function cue(e) {
  if (!$("#wkVoice").checked) return;
  beep(e.cue === "go" ? 2 : 1);
  setTimeout(() => speak(e.text), 450);
}
