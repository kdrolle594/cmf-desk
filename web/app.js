const API = location.origin.startsWith("http://localhost") || location.origin.startsWith("http://127.0.0.1")
  ? "" : "http://localhost:8765";
import * as health from "./health.js";
import * as news from "./news.js";
import * as workout from "./workout.js";
import { clock } from "./charts.js";

const $ = (s) => document.querySelector(s);

async function api(path, body) {
  const r = await fetch(API + path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

// Text only: messages can contain device names and watch data, so never parse them as HTML.
function log(text, cls) {
  const li = document.createElement("li");
  const b = document.createElement("b");
  b.textContent = new Date().toLocaleTimeString();
  const span = document.createElement("span");
  span.textContent = text;
  if (cls) span.className = cls;
  li.append(b, " ", span);
  $("#log").prepend(li);
  while ($("#log").children.length > 60) $("#log").lastChild.remove();
}

function setState(s) {
  const el = $("#state");
  el.textContent = s.toUpperCase();
  el.className = "pill " + s;
  const on = s === "connected";
  document.querySelectorAll("[data-act=find],[data-act=time],#testBtn").forEach((b) => (b.disabled = !on));
  $("#pairCard").style.display = on ? "none" : "";
}

function setSlides(s) {
  $("#slideRemote").checked = s.on;
}

function setInfo(i) {
  if (i.battery != null) $("#batt").textContent = i.battery + "%";
  $("#charging").textContent = i.charging ? "· CHARGING" : "";
  if (i.firmware) $("#fw").textContent = i.firmware;
  if (i.serial) $("#sn").textContent = i.serial;
}

function handle(e) {
  switch (e.type) {
    case "state": setState(e.state); log(`state → ${e.state}`); break;
    case "battery": setInfo({ battery: e.level, charging: e.charging }); break;
    case "info": setInfo(e); break;
    case "error": log(e.message, "err"); break;
    case "music_button": log(`watch media: ${e.button}`); break;
    case "find_phone": log(e.active ? "watch is looking for this PC 🔊" : "find stopped"); break;
    case "forwarded": log(`→ watch: ${e.app}`); break;
    case "weather": showWeather(e); log("weather → watch"); break;
    case "raw": log(`raw ${e.cmd || e.codes.join("/")} ${e.payload.slice(0, 40)}`); break;
    case "sync": if (e.stage === "receiving") setSynced(null, true); break;
    case "health_synced":
      setSynced(e.last_sync);
      log(`health sync: ${e.status}`);
      health.refresh(currentTab());
      break;
    case "news_state": case "news_cmd": news.handle(e); break;
    case "workout": case "workout_cue": workout.handle(e); break;
    case "slides": setSlides(e); log(e.on ? (e.blank ? "slide remote: screen black" : "slide remote on") : "slide remote off"); break;
  }
}

// ---- header: "Synced 7:07 pm" ----
let lastSync = null;
function setSynced(ts, busy = false) {
  if (ts !== null && ts !== undefined) lastSync = ts;
  const el = $("#synced");
  if (busy) { el.textContent = "Syncing…"; return; }
  if (!lastSync) { el.textContent = "Not synced yet"; return; }
  const d = new Date(lastSync * 1000), today = new Date().toDateString() === d.toDateString();
  el.textContent = "Synced " + (today ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + ", ") + clock(lastSync);
  el.title = d.toLocaleString();
}

// ---- tabs (location.hash) ----
// "#health/sleep" shows the sleep page; the Health link stays lit on every health page.
const TABS = [...health.ROUTES, "trends", "news", "workout", "watch"];
function currentTab() {
  const t = location.hash.slice(1);
  if (health.ALIASES[t]) { history.replaceState(null, "", "#" + health.ALIASES[t]); return health.ALIASES[t]; }
  return TABS.includes(t) ? t : "health";
}
function showTab() {
  const t = currentTab(), page = health.pageFor(t), top = t.split("/")[0];
  // inert: the News page stays laid out off-screen when hidden (style.css); keep it out of tab order
  document.querySelectorAll("[data-page]").forEach((p) => { p.hidden = p.inert = p.dataset.page !== page; });
  document.querySelectorAll(".tabs a").forEach((a) => a.classList.toggle("on", a.dataset.tab === top));
  if (top === "health") window.scrollTo(0, 0);
  health.refresh(t);
  if (t === "news") news.show();
  if (t === "workout") workout.show();
}
window.addEventListener("hashchange", showTab);

let sock = null;
const wsSend = (msg) => { if (sock?.readyState === WebSocket.OPEN) sock.send(JSON.stringify(msg)); };

function connectWS() {
  const ws = new WebSocket((API || location.origin).replace("http", "ws") + "/ws");
  sock = ws;
  ws.onopen = () => { $("#offline").hidden = true; refresh(); news.onConnect(); };
  ws.onmessage = (m) => handle(JSON.parse(m.data));
  ws.onclose = () => { $("#offline").hidden = false; setTimeout(connectWS, 3000); };
}

async function refresh() {
  const s = await api("/api/status");
  setState(s.state); setInfo(s.info); setSynced(s.last_sync);
  $("#addr").textContent = s.address || "-";
  $("#fwdNotif").checked = s.settings.forward_notifications;
  $("#mediaCtl").checked = s.settings.media_control;
  $("#watchApprove").checked = s.settings.watch_approvals;
  $("#slideKeys").value = s.settings.slide_keys;
  setSlides(s.slides);
  $("#blocked").value = s.settings.blocked_apps.join(", ");
  $("#goalSteps").value = s.settings.goal_steps;
  $("#goalKcal").value = s.settings.goal_kcal;
  $("#goalExercise").value = s.settings.goal_exercise;
  $("#goalStand").value = s.settings.goal_stand;
  $("#units").value = s.settings.units || "metric";
  showWeather(await api("/api/weather"));
}

function showWeather(w) {
  if (w.city && document.activeElement !== $("#city")) $("#city").value = w.city.name;
  const info = $("#weatherInfo");
  if (w.error) info.textContent = w.error;
  else if (w.summary) info.textContent = `${w.summary.place}: ${w.summary.temp}°C now, ${w.summary.max}° / ${w.summary.min}° today. Updated ${new Date(w.updated * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"})}.`;
  else if (w.city) info.textContent = `${w.city.label}. Getting the forecast…`;
}

$("#city").onchange = async () => {
  try {
    const r = await api("/api/weather/city", { name: $("#city").value });
    $("#weatherInfo").textContent = r.city ? `${r.city.label}. Getting the forecast…` : "Weather turned off.";
  } catch (err) { $("#weatherInfo").textContent = err.message; }
};

$("#scanBtn").onclick = async () => {
  const btn = $("#scanBtn");
  btn.disabled = true; btn.textContent = "SCANNING…";
  try {
    const list = await api("/api/scan");
    $("#devices").replaceChildren();
    if (!list.length) {
      const li = document.createElement("li");
      li.textContent = "No watch found. Is phone Bluetooth off?";
      $("#devices").append(li);
    }
    for (const d of list) {
      const li = document.createElement("li");
      const div = document.createElement("div"), small = document.createElement("small");
      small.textContent = `${d.address} · ${d.rssi} dBm`;
      div.append(d.name || "Unknown", small);
      li.append(div);
      const b = document.createElement("button");
      b.textContent = "CONNECT";
      b.onclick = async () => {
        b.disabled = true;
        try { await api("/api/connect", { address: d.address }); $("#addr").textContent = d.address; }
        catch (err) { log(err.message, "err"); b.disabled = false; }
      };
      li.append(b); $("#devices").append(li);
    }
  } catch (err) { log(err.message); }
  btn.disabled = false; btn.textContent = "SCAN";
};

document.querySelectorAll("[data-act]").forEach((b) => (b.onclick = async () => {
  const act = b.dataset.act;
  if (act === "forget" && !confirm("Delete saved pairing key? You'll need to pair again.")) return;
  try { await api("/api/" + act, {}); log(act + " ✓"); } catch (err) { log(err.message); }
}));

$("#testBtn").onclick = () => api("/api/notify", { title: "CMF Desk", body: "Hello from your PC 👋" })
  .then(() => log("test notification sent")).catch((e) => log(e.message));

const saveSettings = () => api("/api/settings", {
  forward_notifications: $("#fwdNotif").checked,
  media_control: $("#mediaCtl").checked,
  watch_approvals: $("#watchApprove").checked,
  slide_keys: $("#slideKeys").value,
  blocked_apps: $("#blocked").value.split(",").map((s) => s.trim()).filter(Boolean),
});
["#fwdNotif", "#mediaCtl", "#watchApprove"].forEach((s) => ($(s).onchange = saveSettings));
$("#blocked").onchange = saveSettings;
$("#slideKeys").onchange = saveSettings;
$("#units").onchange = async () => {
  try {
    await api("/api/settings", { units: $("#units").value });
    log(`units set to ${$("#units").value}`);
  } catch (err) { log(err.message); }
};
// Activity goals: saved on their own so a half-typed number never blocks the other settings.
const GOALS = [["#goalSteps", "goal_steps", "step"], ["#goalKcal", "goal_kcal", "calorie"],
               ["#goalExercise", "goal_exercise", "exercise"], ["#goalStand", "goal_stand", "stand"]];
for (const [sel, key, name] of GOALS) {
  $(sel).onchange = async (e) => {
    const box = e.target;
    if (!box.checkValidity() || !box.value) { box.reportValidity(); return; }
    try {
      await api("/api/settings", { [key]: Math.round(+box.value) });
      log(`${name} goal set to ${Math.round(+box.value)}`);
      if (currentTab().startsWith("health")) health.refresh(currentTab());
    } catch (err) { log(err.message); }
  };
}
$("#slideRemote").onchange = async () => {
  const box = $("#slideRemote");
  try { setSlides(await api("/api/slides", { on: box.checked })); }
  catch (err) { box.checked = !box.checked; log(err.message, "err"); }
};

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
health.init(api);
news.init(api, wsSend);
workout.init(api, clock);
showTab();
connectWS();
