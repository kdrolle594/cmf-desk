const API = location.origin.startsWith("http://localhost") || location.origin.startsWith("http://127.0.0.1")
  ? "" : "http://localhost:8765";
const $ = (s) => document.querySelector(s);

async function api(path, body) {
  const r = await fetch(API + path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

function log(text) {
  const li = document.createElement("li");
  li.innerHTML = `<b>${new Date().toLocaleTimeString()}</b> ${text}`;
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
    case "error": log(`<span style="color:var(--red)">${e.message}</span>`); break;
    case "music_button": log(`watch media: ${e.button}`); break;
    case "find_phone": log(e.active ? "watch is looking for this PC 🔊" : "find stopped"); break;
    case "forwarded": log(`→ watch: ${e.app}`); break;
    case "weather": showWeather(e); log("weather → watch"); break;
    case "raw": log(`raw ${e.cmd || e.codes.join("/")} ${e.payload.slice(0, 40)}`); break;
  }
}

function connectWS() {
  const ws = new WebSocket((API || location.origin).replace("http", "ws") + "/ws");
  ws.onopen = () => { $("#offline").hidden = true; refresh(); };
  ws.onmessage = (m) => handle(JSON.parse(m.data));
  ws.onclose = () => { $("#offline").hidden = false; setTimeout(connectWS, 3000); };
}

async function refresh() {
  const s = await api("/api/status");
  setState(s.state); setInfo(s.info);
  $("#addr").textContent = s.address || "-";
  $("#fwdNotif").checked = s.settings.forward_notifications;
  $("#mediaCtl").checked = s.settings.media_control;
  $("#blocked").value = s.settings.blocked_apps.join(", ");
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
    $("#devices").innerHTML = list.length ? "" : "<li>No watch found. Is phone Bluetooth off?</li>";
    for (const d of list) {
      const li = document.createElement("li");
      li.innerHTML = `<div>${d.name || "Unknown"}<small>${d.address} · ${d.rssi} dBm</small></div>`;
      const b = document.createElement("button");
      b.textContent = "CONNECT";
      b.onclick = async () => {
        b.disabled = true;
        try { await api("/api/connect", { address: d.address }); $("#addr").textContent = d.address; }
        catch (err) { log(`<span style="color:var(--red)">${err.message}</span>`); b.disabled = false; }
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
  blocked_apps: $("#blocked").value.split(",").map((s) => s.trim()).filter(Boolean),
});
["#fwdNotif", "#mediaCtl"].forEach((s) => ($(s).onchange = saveSettings));
$("#blocked").onchange = saveSettings;

if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
connectWS();
