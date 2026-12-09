// News tab: the page's YouTube player plus the queue and sources view.
// Feed titles, source names and error text come from third parties: textContent only, never HTML.

const YT_API = "https://www.youtube.com/iframe_api";
const YT_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com"];
const ACTIVE = ["playing", "preparing"];
const YT_STATES = { 0: "ended", 1: "playing", 2: "paused" };   // YT.PlayerState -> news_video state
const MODES = [["shorts", "Shorts"], ["full", "Full"], ["mixed", "Mixed"]];

// ---------------- pure helpers (tests/js/news_format.mjs) ----------------

export function fmtDuration(s) {
  if (s == null || !Number.isFinite(s)) return "";
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

export function ago(epoch, now) {
  const d = now - epoch;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return `${Math.floor(d / 86400)} d ago`;
}

/** A name for a source added by URL: the @handle or channel id for YouTube, else the host. */
export function sourceName(url) {
  const u = new URL(url);
  if (YT_HOSTS.includes(u.hostname)) {
    const parts = u.pathname.split("/").filter(Boolean);
    const handle = parts.find((p) => p.startsWith("@"));
    if (handle) return decodeURIComponent(handle.slice(1));
    if (parts.length >= 2 && ["channel", "c", "user"].includes(parts[0])) return decodeURIComponent(parts[1]);
  }
  return u.hostname;
}

// ---------------- page ----------------

const $ = (s) => document.querySelector(s);
let api, send;
let state = null;          // NewsService.state()
let sources = null;        // config "news"
let errors = {};           // source name -> last refresh error
let receivedAt = 0;        // when `state` arrived (podcast progress runs on locally between updates)
let queueSig = "";
const done = new Set();    // ids this page saw finish (plus the config's played list)

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function message(sel, text, isErr = false) {
  const m = $(sel);
  m.textContent = text || "";
  m.classList.toggle("err", isErr);
  m.hidden = !text;
}

// ---- sound permission: browsers only allow video with sound after a click or key press ----
let canPlay = false, activatedAt = 0;

function sendPage() { send({ type: "news_page", can_play_video: canPlay }); }

function activate() {
  if (canPlay) return;
  canPlay = true; activatedAt = Date.now();
  $("#newsBanner").hidden = true;
  removeEventListener("pointerdown", activate, true);
  removeEventListener("keydown", activate, true);
  sendPage();
}

// ---- YouTube IFrame player: the script loads once, the player is made once and reused ----
let ytReady = null, playerP = null, player = null, curVideo = null, ticker = null;

function loadYT() {
  if (!ytReady) {
    ytReady = new Promise((resolve, reject) => {
      window.onYouTubeIframeAPIReady = resolve;
      const s = document.createElement("script");
      s.src = YT_API;
      s.onerror = () => { ytReady = null; s.remove(); reject(new Error("Couldn't load the YouTube player")); };
      document.head.append(s);
    });
  }
  return ytReady;
}

function getPlayer(videoId) {
  if (!playerP) {
    playerP = loadYT().then(() => new Promise((resolve) => {
      new YT.Player("ytPlayer", {
        videoId, playerVars: { autoplay: 1, playsinline: 1 },
        events: {
          onReady: (e) => { player = e.target; resolve(player); },
          onStateChange: (e) => onYtState(e.data),
          onError: () => {   // unplayable here (removed, embedding off): let the backend move on
            if (curVideo) send({ type: "news_video", video_id: curVideo, state: "ended", position: 0, duration: 0 });
          },
        },
      });
    }));
    playerP.catch(() => { playerP = null; });
  }
  return playerP;
}

function reportVideo(name) {
  // Ignore the previous video's last events while a newly loaded one starts.
  if (!player || !curVideo || player.getVideoData()?.video_id !== curVideo) return;
  send({ type: "news_video", video_id: curVideo, state: name,
    position: player.getCurrentTime(), duration: player.getDuration() });
}

function onYtState(code) {
  clearInterval(ticker); ticker = null;
  // A pause that came while the video was still loading: autoplay can start it afterwards.
  if (code === 1 && want === "pause") { player.pauseVideo(); return; }
  if (code === 1) ticker = setInterval(() => reportVideo("playing"), 2000);
  if (YT_STATES[code]) reportVideo(YT_STATES[code]);
}

let want = "play";   // what the backend last asked for: "play" or "pause"

async function command(c) {
  want = c.action === "pause" ? "pause" : "play";
  try {
    if (c.action === "load") {
      curVideo = c.video_id;
      $("#newsVideo").hidden = false;   // give the player a box to start in before render() runs
      const fresh = !playerP;
      const p = await getPlayer(c.video_id);
      if (!fresh) p.loadVideoById(c.video_id);
    } else if (playerP) {
      const p = await playerP;
      if (c.action === "play") p.playVideo(); else p.pauseVideo();
    }
  } catch (e) {
    message("#newsMsg", e.message, true);
    // The player script didn't load: tell the backend, or it waits in "preparing".
    if (c.action === "load" && curVideo === c.video_id) {
      send({ type: "news_video", video_id: c.video_id, state: "error", position: 0, duration: 0 });
    }
  }
}

// ---- rendering ----

function applyState(s) {
  if (state?.current && state.current.id !== s.current?.id) done.add(state.current.id);
  state = s; receivedAt = Date.now() / 1000;
  render();
  const sig = s.queue.map((i) => i.id).join(",");
  if (sig !== queueSig) {   // the feeds were re-read: fetch the per-source errors again
    queueSig = sig;          // (load() sets it before calling here, so this doesn't loop)
    load();
  }
}

function position() {
  let pos = state.position || 0;
  if (state.status === "playing" && state.current?.kind === "podcast") pos += Date.now() / 1000 - receivedAt;
  return state.duration ? Math.min(pos, state.duration) : pos;
}

function renderTime() {
  if (!state?.current) { $("#newsTime").textContent = ""; return; }
  const pos = position();
  $("#newsTime").textContent = fmtDuration(pos) + (state.duration ? " / " + fmtDuration(state.duration) : "");
  $("#newsPodFill").style.width = state.duration ? `${(100 * pos) / state.duration}%` : "0";
}

function itemMeta(i, now) {
  const what = i.kind === "youtube" ? (i.is_short ? "Short" : "Video")
    : i.duration ? `${Math.max(1, Math.round(i.duration / 60))} min` : "Podcast";
  return `${i.source} · ${what} · ${ago(i.published, now)}`;
}

function render() {
  if (!state) return;
  const cur = state.current, active = ACTIVE.includes(state.status);
  const play = $("#newsPlay");
  play.textContent = active ? "❚❚ PAUSE" : "▶ PLAY";
  play.dataset.action = active ? "pause" : "play";
  $("#newsNext").disabled = !cur && !state.queue.length;

  const video = cur?.kind === "youtube", pod = cur?.kind === "podcast";
  $("#newsVideo").hidden = !video;
  $("#newsVideo").classList.toggle("short", !!cur?.is_short);
  $("#newsPod").hidden = !pod;
  if (pod) $("#newsPodTitle").textContent = cur.title;
  $("#newsIdle").hidden = !!cur;
  $("#newsIdle").textContent = state.queue.length ? "Press Play to start the news." : "Nothing new in the last day yet.";
  $("#newsNow").textContent = cur ? `Now: ${cur.source} · “${cur.title}”` : "";
  renderTime();

  const now = Date.now() / 1000;
  const next = state.queue.filter((i) => i.id !== cur?.id && !done.has(i.id));
  const ul = $("#newsQueue");
  ul.replaceChildren();
  for (const i of next) {
    const li = el("li");
    li.append(el("div", "", i.title), el("small", "", itemMeta(i, now)));
    ul.append(li);
  }
  if (!next.length) ul.append(el("li", "dim", "Nothing else queued."));
}

function renderSources() {
  if (!sources) return;
  const ul = $("#newsSources");
  ul.replaceChildren();
  const row = (name, controls, onRemove) => {
    const li = el("li");
    const top = el("div", "srcrow");
    const x = el("button", "ghost x", "✕");
    x.title = `Remove ${name}`; x.setAttribute("aria-label", `Remove ${name}`);
    x.onclick = onRemove;
    top.append(el("span", "srcname", name), controls, x);
    li.append(top);
    if (errors[name]) li.append(el("p", "hint err", errors[name]));
    ul.append(li);
  };
  sources.youtube.forEach((y, n) => {
    const chips = el("div", "chips");
    for (const [v, label] of MODES) {
      const b = el("button", "chip" + ((y.mode || "mixed") === v ? " on" : ""), label);
      b.onclick = () => save(sources.podcasts, sources.youtube.map((s, k) => (k === n ? { ...s, mode: v } : s)));
      chips.append(b);
    }
    row(y.name, chips, () => save(sources.podcasts, sources.youtube.filter((_, k) => k !== n)));
  });
  sources.podcasts.forEach((p, n) => {
    row(p.name, el("span", "dim", "podcast"), () => save(sources.podcasts.filter((_, k) => k !== n), sources.youtube));
  });
}

// ---- server calls ----

async function load() {
  try {
    const r = await api("/api/news");
    sources = r.sources; errors = r.errors || {};
    (sources.played || []).forEach((id) => done.add(id));
    queueSig = r.state.queue.map((i) => i.id).join(",");
    applyState(r.state);
    renderSources();
  } catch (e) { console.warn("news:", e); }
}

async function save(podcasts, youtube) {
  const card = $("#newsSourcesCard");
  card.querySelectorAll("button, input").forEach((b) => (b.disabled = true));
  try {
    const r = await api("/api/news/sources", { podcasts, youtube, max_age_hours: sources.max_age_hours ?? 24 });
    sources = r.sources;
    message("#newsAddMsg", "");
    return true;
  } catch (e) {
    message("#newsAddMsg", e.message, true);
    return false;
  } finally {
    card.querySelectorAll("button, input").forEach((b) => (b.disabled = false));
    renderSources();
  }
}

async function add(e) {
  e.preventDefault();
  const input = $("#newsAddUrl"), url = input.value.trim();
  if (!url || !sources) return;
  let u;
  try { u = new URL(url); } catch { u = null; }
  if (!u || u.protocol !== "https:") { message("#newsAddMsg", "Use an https:// address", true); return; }
  const taken = new Set([...sources.youtube, ...sources.podcasts].map((s) => s.name));
  let name = sourceName(url);
  for (let n = 2; taken.has(name); n++) name = `${sourceName(url)} ${n}`;
  const yt = YT_HOSTS.includes(u.hostname);
  message("#newsAddMsg", yt ? "Looking up the channel…" : "Adding…");
  const ok = yt ? await save(sources.podcasts, [...sources.youtube, { name, url, mode: "shorts" }])
    : await save([...sources.podcasts, { name, url }], sources.youtube);
  if (ok) { input.value = ""; message("#newsAddMsg", `Added ${name}. Its items appear after the next refresh.`); }
}

async function control(action) {
  // The click that unlocks sound also reports it over the WebSocket; let that land first,
  // or the backend would skip the videos.
  if (Date.now() - activatedAt < 1000) await new Promise((r) => setTimeout(r, 300));
  try {
    message("#newsMsg", "");
    applyState((await api("/api/news/control", { action })).state);
  } catch (e) { message("#newsMsg", e.message, true); }
}

// ---------------- wiring (app.js) ----------------

export function handle(e) {
  if (e.type === "news_state") { const { type, ...s } = e; applyState(s); }
  else if (e.type === "news_cmd") command(e);
}

/** The WebSocket (re)connected: report the sound permission again and re-read everything. */
export function onConnect() {
  sendPage();
  load();
}

/** The News tab was opened. */
export function show() {
  loadYT().catch(() => {});
}

export function init(apiFn, sendFn) {
  api = apiFn; send = sendFn;
  addEventListener("pointerdown", activate, true);
  addEventListener("keydown", activate, true);
  $("#newsPlay").onclick = () => control($("#newsPlay").dataset.action || "play");
  $("#newsNext").onclick = () => control("next");
  $("#newsAdd").onsubmit = add;
  setInterval(() => { if (state?.status === "playing") renderTime(); }, 1000);
}
