// Hand-drawn SVG charts for the health tabs (ported from the approved mockups).
// Every mark that carries a value has a <title> so hovering shows it.
const NS = "http://www.w3.org/2000/svg";
export const COL = {
  fg: "#f2f2f2", cmp: "#6e6e6e", daily: "#4a4a4a", grid: "#1a1a1a", axis: "#333", red: "#d71921",
  stage: { 1: "#1757ac", 2: "#2370cd", 3: "#6aabf1", 4: "#cce3fd" },
};
export const STAGE_NAMES = { 1: "Deep", 2: "Light", 3: "REM", 4: "Awake" };

export const fmt = (n) => Math.round(n).toLocaleString("en-US");
export const hourLbl = (h) => (h % 24 === 0 ? "12am" : h < 12 ? h + "am" : h === 12 ? "12pm" : (h - 12) + "pm");
export const clock = (ts) => new Date(ts * 1000)
  .toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).toLowerCase();
export const hm = (sec) => {
  const m = Math.round(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)}h ${m % 60}m` : `${m}m`;
};

function el(name, attrs, parent, text) {
  const e = document.createElementNS(NS, name);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== undefined) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}
const tip = (node, text) => el("title", {}, node, text);

function clear(svg, W, H, label) {
  svg.replaceChildren();
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("width", "100%");
  svg.setAttribute("role", "img");
  if (label) svg.setAttribute("aria-label", label);
}

// A "nice" upper bound and evenly spaced ticks for 0..max.
function niceTicks(max, n = 4) {
  if (!(max > 0)) return [0, 1];
  const raw = max / n, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const out = [];
  for (let v = 0; v <= max + step * 0.999; v += step) out.push(+v.toFixed(6));
  return out;
}

// Step axes start at 0-100 so an almost empty day doesn't get fractional, repeated labels.
export const stepTicks = (max) => niceTicks(Math.max(max, 100));

// Axes shared by both step charts. nowHour (0..24, fractional) draws the red "now" mark.
function stepFrame(svg, ticks, nowHour, R = 20) {
  const W = 900, H = 280, L = 56, T = 14, B = 30;
  const max = ticks[ticks.length - 1], cw = (W - L - R) / 24;
  const y = (v) => H - B - (v / max) * (H - B - T);
  ticks.forEach((v) => {
    el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: v ? COL.grid : COL.axis }, svg);
    el("text", { x: L - 10, y: y(v) + 4, "text-anchor": "end" }, svg, fmt(v));
  });
  for (let h = 0; h < 24; h += 3)
    el("text", { x: L + h * cw, y: H - 8, "text-anchor": h === 0 ? "start" : "middle" }, svg, hourLbl(h));
  if (nowHour != null) {
    const nx = L + nowHour * cw;
    el("line", { x1: nx, x2: nx, y1: T, y2: H - B, stroke: COL.red, "stroke-width": 1.5 }, svg);
    const lbl = "now, " + hourLbl(Math.floor(nowHour));
    el("text", { x: nowHour > 20 ? nx - 6 : nx + 6, y: T + 10, class: "nowlbl",
      "text-anchor": nowHour > 20 ? "end" : "start" }, svg, lbl);
  }
  return { W, H, L, T, B, cw, y };
}

export function hourlyBars(svg, today, cmp, nowHour, cmpLabel = "Comparison") {
  clear(svg, 900, 280, `Steps per hour: today and ${cmpLabel.toLowerCase()}`);
  const max = Math.max(1, ...today, ...(cmp || []));
  const { H, L, B, cw, y } = stepFrame(svg, stepTicks(max), nowHour);
  const top3 = today.map((v, i) => [v, i]).filter(([v]) => v > 0)
    .sort((a, b) => b[0] - a[0]).slice(0, 3).map((a) => a[1]);
  const w = (cw - 8) / 2;
  for (let h = 0; h < 24; h++) {
    const x = L + h * cw + 3;
    [[cmp ? cmp[h] : 0, COL.cmp, x, cmpLabel], [today[h], COL.fg, x + w + 2, "Today"]].forEach(([v, c, bx, who]) => {
      if (!v) return;
      const t = y(v), r = Math.min(3, (H - B - t) / 2);
      const p = el("path", { d: `M${bx},${H - B}V${t + r}q0,-${r} ${r},-${r}h${w - 2 * r}q${r},0 ${r},${r}V${H - B}Z`, fill: c }, svg);
      tip(p, `${hourLbl(h)}–${hourLbl(h + 1)}: ${who} ${fmt(v)} steps`);
    });
    if (top3.includes(h))
      el("text", { x: x + w * 1.5 + 2, y: y(today[h]) - 7, "text-anchor": "middle", class: "val" }, svg, fmt(today[h]));
  }
}

export function runningTotal(svg, today, cmp, nowHour, cmpLabel = "Comparison") {
  clear(svg, 900, 280, `Running step total: today and ${cmpLabel.toLowerCase()}`);
  const cum = (a) => a.reduce((o, v, i) => (o.push((o[i - 1] || 0) + v), o), []);
  const t = cum(today), c = cmp ? cum(cmp) : null;
  const upTo = nowHour == null ? 24 : Math.min(24, Math.ceil(nowHour));
  const max = Math.max(1, t[23], c ? c[23] : 0);
  const { L, cw, y } = stepFrame(svg, stepTicks(max), nowHour, 130);
  const line = (arr, n) => `M${L},${y(0)}` + arr.slice(0, n).map((v, i) => `L${L + (i + 1) * cw},${y(v)}`).join("");
  if (c) {
    el("path", { d: line(c, 24), fill: "none", stroke: COL.cmp, "stroke-width": 2, "stroke-linejoin": "round" }, svg);
    const ex = L + 24 * cw, ey = y(c[23]);
    el("text", { x: ex + 8, y: ey + 4, class: "end" }, svg, cmpLabel);
    el("text", { x: ex + 8, y: ey + 20, class: "end" }, svg, fmt(c[23]) + " total");
  }
  if (upTo > 0) {
    el("path", { d: line(t, upTo), fill: "none", stroke: COL.fg, "stroke-width": 2.5, "stroke-linejoin": "round" }, svg);
    const tx = L + upTo * cw, ty = y(t[upTo - 1]);
    el("circle", { cx: tx, cy: ty, r: 5, fill: COL.fg, stroke: "#0b0b0b", "stroke-width": 2 }, svg);
    el("text", { x: Math.min(tx + 10, 900 - 120), y: ty + 18, class: "val end" }, svg, "Today " + fmt(t[upTo - 1]));
  }
  for (let i = 0; i < upTo; i++) {
    const dot = el("circle", { cx: L + (i + 1) * cw, cy: y(t[i]), r: 9, fill: "transparent" }, svg);
    tip(dot, `By ${hourLbl(i + 1)}: today ${fmt(t[i])}` + (c ? `, ${cmpLabel.toLowerCase()} ${fmt(c[i])}` : ""));
  }
}

// stages: [[ts, duration_s, stage], ...]; start/wake: unix seconds.
export function hypnogram(svg, stages, start, wake) {
  const W = 640, H = 230, L = 62, R = 10, B = 30, T = 6, rows = [4, 3, 2, 1], rh = (H - B - T) / 4;
  clear(svg, W, H, "Sleep stages through the night");
  const end = Math.max(wake || 0, ...stages.map(([t, d]) => t + d));
  const span = Math.max(1, end - start), px = (t) => L + ((t - start) / span) * (W - L - R);
  rows.forEach((s, i) => {
    const yy = T + i * rh;
    el("text", { x: L - 10, y: yy + rh / 2 + 4, "text-anchor": "end" }, svg, STAGE_NAMES[s]);
    el("line", { x1: L, x2: W - R, y1: yy + rh, y2: yy + rh, stroke: "#161616" }, svg);
  });
  const first = new Date(start * 1000); first.setMinutes(0, 0, 0);
  const stepH = span > 10 * 3600 ? 2 : 1;
  for (let t = first.getTime() / 1000 + 3600; t < end; t += 3600) {
    const h = new Date(t * 1000).getHours();
    if (h % stepH) continue;
    const x = px(t);
    el("line", { x1: x, x2: x, y1: T, y2: H - B, stroke: "#1c1c1c" }, svg);
    el("text", { x, y: H - 8, "text-anchor": "middle" }, svg, hourLbl(h));
  }
  for (const [t, d, s] of stages) {
    if (!rows.includes(s)) continue;
    const x = px(t), w = Math.max(2, px(t + d) - x - 2), yy = T + rows.indexOf(s) * rh + 4;
    const r = el("rect", { x, y: yy, width: w, height: rh - 8, rx: 3, fill: COL.stage[s] }, svg);
    tip(r, `${STAGE_NAMES[s]}, ${Math.round(d / 60)} min from ${clock(t)}`);
  }
}

// totals: {1: s, 2: s, 3: s, 4: s} (keys may be strings from JSON)
export function stageBars(el_, totals) {
  el_.replaceChildren();
  const all = [1, 2, 3, 4].reduce((a, k) => a + (totals[k] || 0), 0) || 1;
  for (const k of [1, 2, 3, 4]) {
    const v = totals[k] || 0;
    const row = document.createElement("div"); row.className = "row";
    const name = document.createElement("span"); name.textContent = STAGE_NAMES[k];
    const track = document.createElement("div"); track.className = "track";
    const fill = document.createElement("div"); fill.className = "fill";
    fill.style.width = (100 * v / all).toFixed(1) + "%"; fill.style.background = COL.stage[k];
    track.append(fill);
    const t = document.createElement("span"); t.className = "t"; t.textContent = hm(v);
    row.title = `${STAGE_NAMES[k]}: ${hm(v)} (${Math.round(100 * v / all)}%)`;
    row.append(name, track, t); el_.append(row);
  }
}

// daily/weekly: [[ISO date, value], ...]; fmt formats axis + tooltip values.
export function trendChart(svg, daily, weekly, f = fmt, W = 440, H = 170) {
  clear(svg, W, H);
  const L = 52, R = 8, T = 10, B = 24;
  if (!daily.length) {
    el("text", { x: W / 2, y: H / 2, "text-anchor": "middle" }, svg, "No data in this range");
    return null;
  }
  const day = (s) => Date.parse(s + "T12:00:00");
  const x0 = day(daily[0][0]), x1 = Math.max(day(daily[daily.length - 1][0]), x0 + 864e5);
  const x = (s) => L + ((day(s) - x0) / (x1 - x0)) * (W - L - R);
  const vals = daily.map((d) => d[1]);
  // round tick steps (>= 1 unit) so labels never repeat after rounding
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const raw = Math.max((hi - lo) / 3, 1), mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw);
  lo = Math.max(0, Math.floor(lo / step) * step);
  hi = Math.max(lo + step, Math.ceil(hi / step) * step);
  if (hi === Math.max(...vals)) hi += step;          // keep the top line off the frame
  const y = (v) => H - B - ((v - lo) / (hi - lo)) * (H - B - T);
  for (let v = lo; v <= hi + step / 2; v += step) {
    el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: COL.grid }, svg);
    el("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, svg, f(v));
  }
  // date labels: month starts for long ranges, otherwise ~4 evenly spaced days
  const spanDays = (x1 - x0) / 864e5, labels = [];
  if (spanDays > 45) {
    const d = new Date(x0); d.setDate(1); d.setMonth(d.getMonth() + 1);
    const every = spanDays > 400 ? 3 : 1;
    for (let i = 0; d.getTime() <= x1; d.setMonth(d.getMonth() + 1), i++)
      if (i % every === 0) labels.push([d.toISOString().slice(0, 10), d.toLocaleDateString("en-US", { month: "short" })]);
  } else {
    const n = Math.min(4, daily.length);
    for (let i = 0; i < n; i++) {
      const s = daily[Math.round((i * (daily.length - 1)) / Math.max(1, n - 1))][0];
      labels.push([s, new Date(day(s)).toLocaleDateString("en-US", { month: "short", day: "numeric" })]);
    }
  }
  labels.forEach(([s, t]) => {
    const px = x(s), a = px < L + 30 ? "start" : px > W - R - 30 ? "end" : "middle";
    el("text", { x: px, y: H - 6, "text-anchor": a }, svg, t);
  });
  const path = (pts) => pts.map(([s, v], i) => (i ? "L" : "M") + x(s) + "," + y(v)).join("");
  el("path", { d: path(daily), fill: "none", stroke: COL.daily, "stroke-width": 1.25 }, svg);
  daily.forEach(([s, v]) => tip(el("circle", { cx: x(s), cy: y(v), r: daily.length > 60 ? 3 : 6, fill: "transparent" }, svg),
    `${new Date(day(s)).toLocaleDateString("en-US", { month: "short", day: "numeric" })}: ${f(v)}`));
  const wk = weekly.filter(([, v]) => v != null).map(([s, v]) => {
    const mid = new Date(day(s) + 3 * 864e5).toISOString().slice(0, 10);   // centre of the week
    return [day(mid) > x1 ? daily[daily.length - 1][0] : day(mid) < x0 ? daily[0][0] : mid, v, s];
  });
  if (wk.length > 1)
    el("path", { d: path(wk), fill: "none", stroke: COL.fg, "stroke-width": 2.5, "stroke-linejoin": "round" }, svg);
  wk.forEach(([s, v, w]) => tip(el("circle", { cx: x(s), cy: y(v), r: wk.length > 1 ? 7 : 4,
    fill: wk.length > 1 ? "transparent" : COL.fg }, svg),
    `Week of ${new Date(day(w)).toLocaleDateString("en-US", { month: "short", day: "numeric" })}: ${f(v)}`));
  return { y, L, R, W, lo, hi };
}

// Small evidence charts under insight cards.
export function evidence(svg, ev) {
  if (ev.type === "compare") {
    const W = 360, H = 74; clear(svg, W, H, "Comparison");
    const max = Math.max(...ev.values, 1);
    ev.values.forEach((v, i) => {
      const yy = 6 + i * 34, w = ((W - 170) * v) / max;
      el("text", { x: 0, y: yy + 14 }, svg, ev.labels[i]);
      tip(el("rect", { x: 160, y: yy + 2, width: Math.max(2, w), height: 16, rx: 3, fill: i ? COL.cmp : COL.fg }, svg),
        `${ev.labels[i]}: ${fmt(v)} ${ev.unit || ""}`);
      el("text", { x: 166 + w, y: yy + 15, class: "val" }, svg, fmt(v) + (ev.unit === "min" ? " min" : ev.unit === "bpm" ? " bpm" : ""));
    });
  } else if (ev.type === "series") {
    const bed = ev.unit === "bedtime_min_after_20h";
    const f = bed ? (m) => clock(Date.parse("2026-01-01T20:00:00") / 1000 + m * 60) : (v) => fmt(v);
    const sc = trendChart(svg, ev.points, [], f, 360, 110);
    if (sc && ev.ref != null && ev.ref >= sc.lo && ev.ref <= sc.hi) {
      const ry = sc.y(ev.ref);
      el("line", { x1: sc.L, x2: sc.W - sc.R, y1: ry, y2: ry, stroke: COL.cmp, "stroke-dasharray": "4 4" }, svg);
      el("text", { x: sc.W - sc.R, y: ry - 5, "text-anchor": "end" }, svg, `usual ${fmt(ev.ref)} ${ev.unit}`);
    }
  } else if (ev.type === "blocks") {
    const W = 360, H = 110, L = 4, B = 20, names = Object.keys(ev.series);
    clear(svg, W, H, "Steps by time of day");
    const max = Math.max(1, ...names.flatMap((n) => ev.series[n]));
    const cw = (W - L) / ev.labels.length, bw = (cw - 6) / names.length;
    ev.labels.forEach((lab, i) => {
      names.forEach((n, j) => {
        const v = ev.series[n][i], h = ((H - B - 6) * v) / max;
        tip(el("rect", { x: L + i * cw + j * bw, y: H - B - h, width: bw - 1, height: Math.max(1, h), rx: 2,
          fill: j ? COL.cmp : COL.fg }, svg), `${n}, ${lab}: ${fmt(v)} steps`);
      });
      if (i % 2 === 0) el("text", { x: L + i * cw, y: H - 5 }, svg, lab.split("–")[0]);
    });
  }
}

// ---------------- Health section (D/W/M/Y views) ----------------
const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// Axis label and tooltip name for one bucket key ("09", "2026-12-07" or "2026-12").
export function bucketLabel(period, key) {
  if (period === "d") return key + ":00";
  if (period === "y") return MON[+key.slice(5, 7) - 1];
  const d = new Date(key + "T12:00:00");
  return period === "w" ? WD[d.getDay()] : String(d.getDate());
}
export function bucketName(period, key) {
  if (period === "d") return `${key}:00–${String((+key + 1) % 24).padStart(2, "0")}:00`;
  if (period === "y") return `${MON[+key.slice(5, 7) - 1]} ${key.slice(0, 4)}`;
  return new Date(key + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
}
// Which buckets get an axis label: every 6 hours, every weekday, every 7th day, every month.
const labelled = (period, i) => (period === "d" ? i % 6 === 0 : period === "m" ? i % 7 === 0 : true);

// Shared frame for the Health bar charts. ticks: y values (first = bottom). Returns the scale.
function barFrame(svg, n, period, keys, ticks, fmtTick, W, H, small) {
  const L = small ? 4 : 44, R = 6, T = 8, B = small ? 4 : 26;
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const y = (v) => H - B - ((Math.min(Math.max(v, lo), hi) - lo) / (hi - lo)) * (H - B - T);
  const cw = (W - L - R) / n;
  if (!small) {
    ticks.forEach((v) => {
      el("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: v === lo ? COL.axis : COL.grid }, svg);
      el("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, svg, fmtTick(v));
    });
    keys.forEach((k, i) => {
      if (labelled(period, i))
        el("text", { x: L + i * cw + cw / 2, y: H - 6, "text-anchor": "middle" }, svg, bucketLabel(period, k));
    });
  } else {
    el("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, stroke: COL.axis, "stroke-dasharray": "2 4" }, svg);
  }
  return { L, R, T, B, cw, y };
}

function pill(svg, x, w, y1, y2, fill) {
  const h = Math.max(w, y2 - y1), top = y1 - (h - (y2 - y1)) / 2;
  return el("rect", { x, y: top, width: w, height: h, rx: w / 2, fill }, svg);
}

// Bars that span each bucket's lowest..highest reading (heart rate, SpO2, stress).
// bars: [{key, lo, hi, avg}]; opts: {ticks, fmt, unit, small}
export function rangeBars(svg, period, bars, opts) {
  const W = opts.small ? 300 : 900, H = opts.small ? 90 : 260;
  clear(svg, W, H, opts.label || "Range of readings");
  const f = opts.fmt || fmt;
  const { L, cw, y } = barFrame(svg, bars.length, period, bars.map((b) => b.key), opts.ticks, f, W, H, opts.small);
  const bw = Math.max(2, Math.min(14, cw * 0.45));
  bars.forEach((b, i) => {
    if (b.lo == null) return;
    const x = L + i * cw + (cw - bw) / 2;
    const p = pill(svg, x, bw, y(b.hi), y(b.lo), COL.fg);
    tip(p, `${bucketName(period, b.key)}: ${b.lo === b.hi ? f(b.lo) : `${f(b.lo)}–${f(b.hi)}`}${opts.unit || ""}` +
      (b.lo !== b.hi ? `, average ${f(b.avg)}${opts.unit || ""}` : ""));
  });
}

// Bars from zero (steps, calories, hours asleep). opts: {field, ticks, fmt, unit, goal, small}
export function valueBars(svg, period, bars, opts) {
  const W = opts.small ? 300 : 900, H = opts.small ? 90 : 240;
  clear(svg, W, H, opts.label || "Values");
  const f = opts.fmt || fmt;
  const { L, R, cw, y } = barFrame(svg, bars.length, period, bars.map((b) => b.key), opts.ticks, f, W, H, opts.small);
  if (opts.goal && !opts.small && opts.goal <= opts.ticks[opts.ticks.length - 1]) {
    const gy = y(opts.goal);
    el("line", { x1: L, x2: W - R, y1: gy, y2: gy, stroke: COL.red, "stroke-dasharray": "4 4" }, svg);
    el("text", { x: W - R, y: gy - 6, "text-anchor": "end", class: "nowlbl" }, svg, "goal " + f(opts.goal));
  }
  const bw = Math.max(2, Math.min(14, cw * 0.45));
  bars.forEach((b, i) => {
    const v = b[opts.field];
    if (!v) return;
    const x = L + i * cw + (cw - bw) / 2;
    tip(pill(svg, x, bw, y(v), y(opts.ticks[0]), COL.fg), `${bucketName(period, b.key)}: ${f(v)}${opts.unit || ""}`);
  });
}

// Fixed axes like Nothing X's, widened only when a reading falls outside them.
export function axisTicks(kind, lo, hi) {
  if (kind === "hr") { const top = Math.max(200, Math.ceil((hi || 0) / 50) * 50); return range0(0, top, 50); }
  if (kind === "spo2") { const b = Math.min(80, Math.floor((lo ?? 80) / 10) * 10); return range0(b, 100, b < 80 ? 10 : 10); }
  if (kind === "stress") return [0, 25, 50, 75, 100];
  if (kind === "sleep") { const top = Math.max(12, Math.ceil((hi || 0) / 3) * 3); return range0(0, top, 3); }
  return stepTicks(hi || 0);
}
function range0(a, b, s) { const o = []; for (let v = a; v <= b; v += s) o.push(v); return o; }

// Concentric progress rings. items: [{value, goal, color, name}] outermost first.
export function rings(svg, items, size = 160, small = false) {
  clear(svg, size, size, items.map((i) => `${i.name} ${fmt(i.value)} of ${fmt(i.goal)}`).join(", "));
  // Thinner rings when there are more than two, so the innermost still fits.
  const many = items.length > 2;
  const c = size / 2, sw = small ? (many ? 3.5 : 5) : (many ? 10 : 14), gap = small ? (many ? 1.5 : 2) : (many ? 4 : 6);
  items.forEach((it, i) => {
    const r = c - sw / 2 - i * (sw + gap) - 1;
    if (r <= sw) return;
    el("circle", { cx: c, cy: c, r, fill: "none", stroke: "#262626", "stroke-width": sw }, svg);
    const frac = it.goal > 0 ? Math.min(1, it.value / it.goal) : 0;
    if (frac > 0) {
      const len = 2 * Math.PI * r;
      const arc = el("circle", { cx: c, cy: c, r, fill: "none", stroke: it.color, "stroke-width": sw,
        "stroke-linecap": "round", "stroke-dasharray": `${len * frac} ${len}`,
        transform: `rotate(-90 ${c} ${c})` }, svg);
      tip(arc, `${it.name}: ${fmt(it.value)} of ${fmt(it.goal)}`);
    }
  });
}
