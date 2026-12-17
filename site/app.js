/* Acute Care Performance dashboard - dependency-free SVG charts.
 * Data: data/dashboard.json, produced by `hspa publish` from the warehouse marts. */
"use strict";

// ============================================================== utilities
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const NS = "http://www.w3.org/2000/svg";

function S(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k === "text") e.textContent = v;
    else if (k === "style") Object.assign(e.style, v);
    else e.setAttribute(k, v);
  }
  if (parent) parent.appendChild(e);
  return e;
}
function H(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "text") e.textContent = v;
    else if (k === "class") e.className = v;
    else if (k === "style") Object.assign(e.style, v);
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null) e.append(kid);
  return e;
}

const nf = (d = 0) => new Intl.NumberFormat("en-CA", { minimumFractionDigits: d, maximumFractionDigits: d });
const fmt = {
  int: (v) => (v == null ? "–" : nf(0).format(v)),
  d1: (v) => (v == null ? "–" : nf(1).format(v)),
  d2: (v) => (v == null ? "–" : nf(2).format(v)),
  h: (v) => (v == null ? "–" : `${nf(1).format(v)} h`),
  hm: (v) => {
    if (v == null) return "–";
    const m = Math.round(v * 60);
    return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`;
  },
  pct: (v) => (v == null ? "–" : `${nf(1).format(v)}%`),
};
const UTC = (s) => Date.parse(`${s}T00:00:00Z`);
const dfmt = (opts) => new Intl.DateTimeFormat("en-CA", { timeZone: "UTC", ...opts });
const fDay = dfmt({ weekday: "short", month: "short", day: "numeric", year: "numeric" });
const fDate = dfmt({ month: "short", day: "numeric", year: "numeric" });
const fMonY = dfmt({ month: "short", year: "numeric" });
const fMon = dfmt({ month: "short" });

const lin = (d0, d1, r0, r1) => {
  const f = (v) => (v == null ? null : r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0));
  f.inv = (p) => d0 + ((p - r0) / (r1 - r0 || 1)) * (d1 - d0);
  return f;
};
function niceStep(span, n) {
  const raw = span / Math.max(n, 1);
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const e = raw / mag;
  return (e >= 7.5 ? 10 : e >= 3.5 ? 5 : e >= 1.5 ? 2 : 1) * mag;
}
function nice(lo, hi, n = 5) {
  if (hi === lo) hi = lo + 1;
  const st = niceStep(hi - lo, n);
  const a = Math.floor(lo / st) * st, b = Math.ceil(hi / st) * st;
  const ticks = [];
  for (let v = a; v <= b + st / 2; v += st) ticks.push(+v.toFixed(10));
  return { lo: a, hi: b, ticks };
}
function monthTicks(t0, t1, maxN) {
  const all = [];
  const d = new Date(t0);
  let y = d.getUTCFullYear(), m = d.getUTCMonth() + (d.getUTCDate() > 1 ? 1 : 0);
  for (;;) { const t = Date.UTC(y, m, 1); if (t > t1) break; all.push(t); m++; }
  const step = [1, 2, 3, 6, 12].find((s) => all.length / s <= maxN) || 12;
  return all.filter((t) => new Date(t).getUTCMonth() % step === 0);
}
const linePath = (pts) => {
  let d = "", pen = false;
  for (const [x, y] of pts) {
    if (y == null || Number.isNaN(y)) { pen = false; continue; }
    d += `${pen ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`; pen = true;
  }
  return d;
};
const areaPath = (pts) => {           // pts: [x, yTop, yBottom]
  if (!pts.length) return "";
  const top = pts.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join("L");
  const bot = pts.slice().reverse().map(([x, , y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join("L");
  return `M${top}L${bot}Z`;
};
/** horizontal bar with a 4px rounded data end, square at the baseline */
function hbarPath(x0, x1, y, h, r = 4) {
  const w = x1 - x0; r = Math.min(r, w, h / 2);
  if (w <= 0) return "";
  return `M${x0},${y}H${x1 - r}Q${x1},${y} ${x1},${y + r}V${y + h - r}Q${x1},${y + h} ${x1 - r},${y + h}H${x0}Z`;
}
const nearest = (xs, px) => {
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < px) lo = mid; else hi = mid; }
  return Math.abs(xs[lo] - px) <= Math.abs(xs[hi] - px) ? lo : hi;
};
const mean = (a) => (a.length ? a.reduce((s, v) => s + v, 0) / a.length : null);

// ============================================================== tooltip
const tip = $("#tip");
function showTip(cx, cy, title, rows = [], note) {
  tip.replaceChildren(H("div", { class: "tip-title", text: title }));
  for (const r of rows) {
    tip.append(H("div", { class: "tip-row" },
      H("span", { class: "sw", style: r.color ? { background: r.color } : { visibility: "hidden" } }),
      H("span", { text: r.label }), H("span", { class: "v", text: r.value })));
  }
  if (note) tip.append(H("div", { class: "tip-note", text: note }));
  tip.hidden = false;
  const w = tip.offsetWidth, h = tip.offsetHeight, pad = 14;
  let x = cx + pad, y = cy + pad;
  if (x + w > innerWidth - 8) x = cx - w - pad;
  if (y + h > innerHeight - 8) y = cy - h - pad;
  tip.style.left = `${Math.max(8, x)}px`;
  tip.style.top = `${Math.max(8, y)}px`;
}
const hideTip = () => { tip.hidden = true; };

// ============================================================== chart frame & axes
function frame(el, m = { t: 14, r: 16, b: 28, l: 44 }) {
  const W = Math.max(260, el.clientWidth), Hh = el.clientHeight || 280;
  const svg = S("svg", { width: W, height: Hh, viewBox: `0 0 ${W} ${Hh}`, class: "viz", role: "img" });
  el.replaceChildren(svg);
  const g = S("g", { transform: `translate(${m.l},${m.t})` }, svg);
  return { svg, g, W, H: Hh, m, iw: W - m.l - m.r, ih: Hh - m.t - m.b };
}
function yGrid(F, y, ticks, f = fmt.int) {
  const gl = S("g", { class: "gl" }, F.g), ax = S("g", { class: "ax" }, F.g);
  for (const t of ticks) {
    S("line", { x1: 0, x2: F.iw, y1: y(t), y2: y(t) }, gl);
    S("text", { x: -8, y: y(t), dy: "0.32em", "text-anchor": "end", text: f(t) }, ax);
  }
}
function xGrid(F, x, ticks, f) {
  const gl = S("g", { class: "gl" }, F.g), ax = S("g", { class: "ax" }, F.g);
  for (const t of ticks) {
    S("line", { x1: x(t), x2: x(t), y1: 0, y2: F.ih }, gl);
    S("text", { x: x(t), y: F.ih + 16, "text-anchor": "middle", text: f(t) }, ax);
  }
}
function xTime(F, x, t0, t1) {
  const ax = S("g", { class: "ax" }, F.g);
  S("line", { class: "domain", x1: 0, x2: F.iw, y1: F.ih, y2: F.ih }, ax);
  const ticks = monthTicks(t0, t1, Math.max(3, Math.floor(F.iw / 78)));
  ticks.forEach((t, i) => {
    const jan = new Date(t).getUTCMonth() === 0;
    S("line", { class: "tick-line", x1: x(t), x2: x(t), y1: F.ih, y2: F.ih + 4 }, ax);
    S("text", { x: x(t), y: F.ih + 17, "text-anchor": "middle", text: jan || i === 0 ? fMonY.format(t) : fMon.format(t) }, ax);
  });
}
function refLine(F, { x1, x2, y1, y2, cls = "", label, anchor = "end", lx, ly, strong }) {
  S("line", { class: `ref ${cls}`, x1, x2, y1, y2 }, F.g);
  if (label) S("text", { class: `ref-label${strong ? " strong" : ""}`, x: lx ?? x2, y: ly ?? y1 - 5, "text-anchor": anchor, text: label }, F.g);
}

/** crosshair + tooltip for line charts; keyboard: ←/→ when the chart has focus */
function crosshair(F, xs, describe) {
  const g = S("g", { visibility: "hidden", "pointer-events": "none" }, F.g);
  const vl = S("line", { class: "xhair-line", y1: 0, y2: F.ih }, g);
  const dots = S("g", {}, g);
  const ov = S("rect", { class: "overlay", x: 0, y: 0, width: F.iw, height: F.ih, fill: "transparent" }, F.g);
  let cur = -1;
  const show = (i, cx, cy) => {
    cur = i;
    const d = describe(i);
    g.setAttribute("visibility", "visible");
    vl.setAttribute("x1", xs[i]); vl.setAttribute("x2", xs[i]);
    dots.replaceChildren();
    for (const p of d.points) if (p.y != null) S("circle", { class: "dot", cx: xs[i], cy: p.y, r: 4.5, style: { fill: p.color } }, dots);
    const r = F.svg.getBoundingClientRect();
    showTip(cx ?? r.left + F.m.l + xs[i], cy ?? r.top + F.m.t + (d.points.find((p) => p.y != null)?.y ?? 0), d.title, d.rows, d.note);
  };
  const hide = () => { g.setAttribute("visibility", "hidden"); hideTip(); };
  ov.addEventListener("pointermove", (e) => {
    const r = F.svg.getBoundingClientRect();
    show(nearest(xs, e.clientX - r.left - F.m.l), e.clientX, e.clientY);
  });
  ov.addEventListener("pointerleave", hide);
  F.svg.setAttribute("tabindex", "0");
  F.svg.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      const n = cur < 0 ? xs.length - 1 : cur + (e.key === "ArrowRight" ? 1 : -1);
      show(Math.max(0, Math.min(xs.length - 1, n)));
    } else if (e.key === "Escape") hide();
  });
  F.svg.addEventListener("blur", hide);
}
/** per-mark hover with an oversized hit area */
function hoverable(node, describe) {
  node.addEventListener("pointerenter", () => node.classList.add("is-hover"));
  node.addEventListener("pointermove", (e) => { const d = describe(); showTip(e.clientX, e.clientY, d.title, d.rows, d.note); });
  node.addEventListener("pointerleave", () => { node.classList.remove("is-hover"); hideTip(); });
}

// legend swatches
const LG = {
  line: (c, dash) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("line", { x1: 1, x2: 21, y1: 6, y2: 6, class: "line", style: { stroke: c, strokeDasharray: dash || "" } }, s); return s; },
  thin: (c) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("line", { x1: 1, x2: 21, y1: 6, y2: 6, style: { stroke: c, strokeWidth: 1.25, opacity: .45 } }, s); return s; },
  ref: (dash = "5 4") => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("line", { x1: 1, x2: 21, y1: 6, y2: 6, class: "ref", style: { strokeDasharray: dash } }, s); return s; },
  band: (c) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("rect", { x: 1, y: 1, width: 20, height: 10, rx: 2, style: { fill: c, opacity: .18 } }, s); return s; },
  dot: (c) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("circle", { cx: 11, cy: 6, r: 4.5, class: "dot", style: { fill: c } }, s); return s; },
  diamond: (c) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("path", { d: "M11 0.5L16.5 6L11 11.5L5.5 6Z", class: "dot", style: { fill: c } }, s); return s; },
  bar: (c) => { const s = S("svg", { viewBox: "0 0 22 12", "aria-hidden": "true" }); S("rect", { x: 3, y: 1, width: 16, height: 10, rx: 2, style: { fill: c } }, s); return s; },
};
const legend = (card, items) => $("[data-legend]", card).replaceChildren(
  ...items.map(([sw, label]) => H("span", { class: "lg" }, sw, H("span", { text: label }))));

// status: colour + icon + label
const STATUS = {
  good: { label: "Meets target", color: "var(--good)", icon: "M3.5 8.3l2.9 2.9 6-6.2" },
  warning: { label: "Within 10% of target", color: "var(--warning)", icon: "M8 4.6v4.1M8 11.2v.1" },
  critical: { label: "Misses target", color: "var(--critical)", icon: "M5.2 5.2l5.6 5.6M10.8 5.2l-5.6 5.6" },
};
function statusOf(v, target) {
  if (target == null || v == null) return null;
  return v <= target ? "good" : v <= target * 1.1 ? "warning" : "critical";
}
function statusIcon(kind) {
  const st = STATUS[kind];
  const s = S("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" });
  S("circle", { cx: 8, cy: 8, r: 8, style: { fill: st.color } }, s);
  S("path", { d: st.icon, style: { fill: "none", stroke: kind === "warning" ? "#191919" : "#fff", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" } }, s);
  return s;
}
const statusChip = (kind, text) => H("span", { class: "status" }, statusIcon(kind), H("span", { text: text ?? STATUS[kind].label }));

// ============================================================== data & state
let D;                                   // dashboard.json
const state = { period: "12m", geo: "Alberta", spcFac: "F02", spcMetric: "pia_p90", views: {}, sort: { key: "facility_code", dir: 1 } };
const MONTHS = { "3m": 3, "6m": 6, "12m": 12, "24m": 24 };
const ZONE_ORDER = ["Calgary", "Edmonton", "Central", "South", "North"];
const fac = (code) => D.meta.facilities.find((f) => f.facility_code === code);
const kindOf = (geo) => (geo === "Alberta" ? "province" : D.meta.zones.includes(geo) ? "zone" : "facility");
const facsIn = (geo) => D.meta.facilities.filter((f) => geo === "Alberta" || f.zone === geo || f.facility_code === geo).map((f) => f.facility_code);
const geoName = (geo) => (kindOf(geo) === "facility" ? fac(geo).facility_name : kindOf(geo) === "zone" ? `${geo} Zone` : "Alberta");
const shortName = (code) => fac(code).facility_name.replace(/ (General|Regional|Community) Hospital| Health Centre| Hospital/, "");
function periodRange() {
  const end = UTC(D.meta.end) + 864e5;
  const s = new Date(end); s.setUTCMonth(s.getUTCMonth() - MONTHS[state.period]);
  return [s.getTime(), end];
}
const forecastKey = (geo) => (D.forecast[geo] ? geo : kindOf(geo) === "facility" ? fac(geo).zone : "Alberta");

// ============================================================== KPI tiles
const KPIS = [
  { key: "visits_per_day", label: "ED visits per day", f: fmt.int, unit: "", monthly: "visits", better: 0 },
  { key: "los_dis_p90", label: "ED stay, discharged · 90th percentile", f: fmt.d1, unit: "h", target: "ed_los_p90_hours_discharged", monthly: "los_discharged_p90_h", better: -1 },
  { key: "los_adm_p90", label: "ED stay, admitted · 90th percentile", f: fmt.d1, unit: "h", target: "ed_los_p90_hours_admitted", monthly: "los_admitted_p90_h", better: -1 },
  { key: "pia_p90", label: "Time to physician · 90th percentile", f: fmt.d1, unit: "h", target: "pia_p90_hours", monthly: "pia_p90_h", better: -1 },
  { key: "boarding_p90", label: "Boarding for a bed · 90th percentile", f: fmt.d1, unit: "h", monthly: "boarding_p90_h", better: -1 },
  { key: "lwbs_pct", label: "Left without being seen", f: fmt.d1, unit: "%", target: "lwbs_pct", monthly: "lwbs_pct", better: -1 },
  { key: "return_72h_pct", label: "Returned to ED within 72 h", f: fmt.d1, unit: "%", target: "return_72h_pct", monthly: "return_72h_pct", better: -1 },
  { key: "readmit_pct", label: "Readmitted within 30 days", f: fmt.d1, unit: "%", target: "readmit_30d_pct", better: -1 },
];

function sparkline(values, color) {
  const s = S("svg", { class: "spark", viewBox: "0 0 108 34", "aria-hidden": "true" });
  const v = values.filter((x) => x != null);
  if (v.length < 2) return s;
  const lo = Math.min(...v), hi = Math.max(...v);
  const x = lin(0, values.length - 1, 2, 104), y = lin(lo, hi === lo ? lo + 1 : hi, 30, 4);
  S("path", { d: areaPath(values.map((val, i) => [x(i), y(val), 32])), style: { fill: color, opacity: .1 } }, s);
  S("path", { d: linePath(values.map((val, i) => [x(i), y(val)])), class: "line", style: { stroke: color, strokeWidth: 1.75 } }, s);
  const li = values.length - 1;
  S("circle", { cx: x(li), cy: y(values[li]), r: 3, class: "dot", style: { fill: color, strokeWidth: 1.5 } }, s);
  return s;
}

function renderKpis() {
  const k = D.kpis[state.geo][state.period];
  const [t0] = periodRange();
  const months = D.monthly.filter((r) => r.geo_key === state.geo && UTC(r.month_start) >= t0);
  const plabel = { "3m": "prior 3 mo", "6m": "prior 6 mo", "12m": "prior 12 mo", "24m": "" }[state.period];
  $("#kpis").replaceChildren(...KPIS.map((m) => {
    const cur = k.current[m.key], prev = k.previous?.[m.key];
    const target = m.target ? D.meta.targets[m.target] : null;
    const st = statusOf(cur, target);
    let delta = H("span", { text: "No prior period to compare" });
    if (prev != null && cur != null) {
      const diff = cur - prev;
      const dir = Math.abs(diff) < 1e-9 ? 0 : Math.sign(diff);
      const verdict = m.better === 0 || dir === 0 ? "" : dir === m.better ? " · better" : " · worse";
      const pct = m.unit === "%" ? `${diff >= 0 ? "+" : "−"}${fmt.d1(Math.abs(diff))} pts` :
        m.unit === "h" ? `${diff >= 0 ? "+" : "−"}${fmt.hm(Math.abs(diff))}` : `${diff >= 0 ? "+" : "−"}${fmt.d1(Math.abs(diff / prev) * 100)}%`;
      delta = H("span", {}, H("b", { text: `${dir > 0 ? "▲" : dir < 0 ? "▼" : "■"} ${pct}` }), ` vs ${plabel}${verdict}`);
    }
    const spark = m.monthly ? months.map((r) => m.key === "visits_per_day"
      ? r.visits / new Date(Date.UTC(+r.month_start.slice(0, 4), +r.month_start.slice(5, 7), 0)).getUTCDate()
      : r[m.monthly]) : [];
    const valueText = m.f(cur);
    return H("article", { class: "tile", "aria-label": `${m.label}: ${valueText}${m.unit}` },
      H("p", { class: "tile-label", text: m.label }),
      H("p", { class: "tile-value" }, valueText, m.unit ? H("small", { text: m.unit === "%" ? "%" : " h" }) : null),
      H("p", { class: "tile-delta" }, delta),
      H("div", { class: "tile-foot" },
        st ? statusChip(st, `${STATUS[st].label} · ≤ ${fmt.d1(target)}${m.unit === "%" ? "%" : " h"}`)
          : H("span", { class: "status none", text: m.target ? "" : "No provincial target" }),
        spark.length > 1 ? sparkline(spark, "var(--s1)") : H("span")));
  }));
}

// ============================================================== charts
const CHARTS = {};

// ---- daily visits with 7-day average and forecast
CHARTS.volume = (card) => {
  const [t0] = periodRange();
  const dates = D.daily.dates.map(UTC);
  const y0 = D.daily.series[state.geo];
  const ma = y0.map((_, i) => (i < 6 ? null : mean(y0.slice(i - 6, i + 1))));
  const i0 = dates.findIndex((t) => t >= t0);
  const fcGeo = D.forecast[state.geo] ? state.geo : null;
  const fc = fcGeo ? D.forecast[fcGeo].forecast.map((r) => ({ ...r, t: UTC(r.date) })) : [];
  const pts = dates.slice(i0).map((t, j) => ({ t, v: y0[i0 + j], ma: ma[i0 + j] }));
  const all = [...pts, ...fc.map((r) => ({ t: r.t, f: r }))];
  const tEnd = all[all.length - 1].t;
  const vals = pts.map((p) => p.v).concat(fc.flatMap((r) => [r.lo95, r.hi95]));
  const yd = nice(Math.min(...vals) * 0.96, Math.max(...vals) * 1.02, 5);
  const F = frame($("[data-chart]", card), { t: 18, r: 18, b: 28, l: 48 });
  const x = lin(pts[0].t, tEnd, 0, F.iw), y = lin(yd.lo, yd.hi, F.ih, 0);
  yGrid(F, y, yd.ticks);
  xTime(F, x, pts[0].t, tEnd);
  if (fc.length) {
    const lastT = pts[pts.length - 1].t;
    S("path", { d: areaPath(fc.map((r) => [x(r.t), y(r.hi95), y(r.lo95)])), style: { fill: "var(--s1)", opacity: .1 } }, F.g);
    S("path", { d: areaPath(fc.map((r) => [x(r.t), y(r.hi80), y(r.lo80)])), style: { fill: "var(--s1)", opacity: .14 } }, F.g);
    refLine(F, { x1: x(lastT), x2: x(lastT), y1: 0, y2: F.ih, label: "Forecast →", anchor: "start", lx: x(lastT) + 6, ly: 10 });
    const join = [{ t: lastT, forecast: pts[pts.length - 1].ma }, ...fc];
    S("path", { class: "line", d: linePath(join.map((r) => [x(r.t), y(r.forecast)])), style: { stroke: "var(--s1)", strokeDasharray: "5 4" } }, F.g);
  }
  S("path", { d: linePath(pts.map((p) => [x(p.t), y(p.v)])), style: { fill: "none", stroke: "var(--s1)", strokeWidth: 1.25, opacity: .4 } }, F.g);
  S("path", { class: "line", d: linePath(pts.map((p) => [x(p.t), y(p.ma)])), style: { stroke: "var(--s1)" } }, F.g);
  crosshair(F, all.map((p) => x(p.t)), (i) => {
    const p = all[i];
    if (p.f) return {
      title: fDay.format(p.t),
      points: [{ y: y(p.f.forecast), color: "var(--s1)" }],
      rows: [{ color: "var(--s1)", label: "Forecast", value: fmt.int(p.f.forecast) },
        { label: "80% interval", value: `${fmt.int(p.f.lo80)}–${fmt.int(p.f.hi80)}` },
        { label: "95% interval", value: `${fmt.int(p.f.lo95)}–${fmt.int(p.f.hi95)}` }],
      note: `Model: ${D.forecast[fcGeo].best_model.toUpperCase()}`,
    };
    return {
      title: fDay.format(p.t),
      points: [{ y: y(p.ma), color: "var(--s1)" }],
      rows: [{ color: "var(--s1)", label: "7-day average", value: fmt.int(p.ma) }, { label: "Visits that day", value: fmt.int(p.v) }],
    };
  });
  F.svg.setAttribute("aria-label", `Daily ED visits for ${geoName(state.geo)}, with 7-day average${fc.length ? " and a 90-day forecast" : ""}.`);
  const items = [[LG.thin("var(--s1)"), "Daily visits"], [LG.line("var(--s1)"), "7-day average"]];
  if (fc.length) items.push([LG.line("var(--s1)", "5 4"), `Forecast (${D.forecast[fcGeo].best_model.toUpperCase()})`], [LG.band("var(--s1)"), "80% and 95% intervals"]);
  legend(card, items);
  const best = fcGeo ? D.forecast[fcGeo].backtest.find((b) => b.model === D.forecast[fcGeo].best_model) : null;
  $("[data-sub]", card).textContent = `${geoName(state.geo)} · last ${MONTHS[state.period]} months${fc.length ? " + next 90 days" : ""}`;
  $("[data-foot]", card).replaceChildren(...(best
    ? [`Forecast picked by rolling-origin backtest: `, H("strong", { text: `MASE ${fmt.d2(best.mase)}` }), `, MAPE ${fmt.d1(best.mape)}%.`]
    : ["Forecasts are fitted for the province and each zone. Choose one to see the 90-day outlook."]));
  return {
    cols: ["Date", "Visits", "7-day average", "Forecast", "80% interval", "95% interval"],
    num: [1, 2, 3],
    rows: all.map((p) => p.f
      ? [fDate.format(p.t), "", "", fmt.int(p.f.forecast), `${fmt.int(p.f.lo80)}–${fmt.int(p.f.hi80)}`, `${fmt.int(p.f.lo95)}–${fmt.int(p.f.hi95)}`]
      : [fDate.format(p.t), fmt.int(p.v), fmt.int(p.ma), "", "", ""]),
  };
};

// ---- arrivals heatmap (day of week x hour)
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
CHARTS.heatmap = (card) => {
  const m = D.heatmap[state.geo];
  const max = Math.max(...m.flat());
  const F = frame($("[data-chart]", card), { t: 6, r: 4, b: 24, l: 34 });
  const cw = F.iw / 24, ch = Math.min(F.ih / 7, 38);
  const bin = (v) => Math.min(6, Math.floor((v / max) * 7));
  const ax = S("g", { class: "ax" }, F.g);
  DAYS.forEach((d, r) => S("text", { x: -8, y: r * ch + ch / 2, dy: "0.32em", "text-anchor": "end", text: d }, ax));
  for (let hr = 0; hr < 24; hr += 3) S("text", { x: hr * cw + cw / 2, y: 7 * ch + 15, "text-anchor": "middle", text: String(hr).padStart(2, "0") }, ax);
  m.forEach((row, r) => row.forEach((v, c) => {
    const cell = S("rect", { class: "cell-rect", x: c * cw, y: r * ch, width: cw, height: ch, rx: 3, style: { fill: `var(--q${bin(v)})` } }, F.g);
    hoverable(cell, () => ({
      title: `${DAYS[r]} ${String(c).padStart(2, "0")}:00–${String(c + 1).padStart(2, "0")}:00`,
      rows: [{ color: `var(--q${bin(v)})`, label: "Arrivals per hour", value: fmt.d1(v) }],
      note: `${fmt.int((v / max) * 100)}% of the busiest hour`,
    }));
  }));
  F.svg.setAttribute("aria-label", `Average ED arrivals per hour by weekday and hour, ${geoName(state.geo)}.`);
  const steps = [0, 1, 2, 3, 4, 5, 6].map((i) => {
    const s = S("svg", { viewBox: "0 0 14 12", "aria-hidden": "true", style: { width: "14px" } });
    S("rect", { width: 14, height: 12, rx: 2, style: { fill: `var(--q${i})` } }, s);
    return s;
  });
  $("[data-legend]", card).replaceChildren(H("span", { class: "lg" }, H("span", { text: "0" }), H("span", { style: { display: "inline-flex", gap: "2px" } }, ...steps), H("span", { text: `${fmt.d1(max)} arrivals / hour` })));
  const peak = m.flatMap((row, r) => row.map((v, c) => ({ v, r, c }))).sort((a, b) => b.v - a.v)[0];
  $("[data-sub]", card).textContent = `${geoName(state.geo)} · average over all 24 months`;
  $("[data-foot]", card).replaceChildren("Busiest: ", H("strong", { text: `${DAYS[peak.r]} ${String(peak.c).padStart(2, "0")}:00` }), ` (${fmt.d1(peak.v)} per hour). Staffing rosters should follow this curve, not the daily total.`);
  return { cols: ["Day", ...Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0"))], num: Array.from({ length: 24 }, (_, i) => i + 1),
    rows: m.map((row, r) => [DAYS[r], ...row.map(fmt.d1)]) };
};

// ---- XmR control chart with phases re-based at known process changes
const RULES = { outside: "Point beyond a 3σ limit", shift: "Run of 7 on one side of the centre line", trend: "7 points trending one way", two_of_three: "2 of 3 points beyond 2σ" };
const SPC_LABEL = { pia_p90: "Time to physician, p90", boarding_p90: "Boarding time, p90", los_dis_p90: "ED stay of discharged patients, p90" };
CHARTS.spc = (card) => {
  const code = state.spcFac, metric = state.spcMetric;
  const S0 = D.spc[code][metric];
  const [t0] = periodRange();
  const pts = S0.points.map(([d, v, c, u, l, sig]) => ({ t: UTC(d), v, c, u, l, sig })).filter((p) => p.t >= t0 - 7 * 864e5);
  const changes = D.meta.changes.filter((c) => c.facility_code === code);
  const F = frame($("[data-chart]", card), { t: 22, r: 76, b: 28, l: 44 });
  const vals = pts.flatMap((p) => [p.v, p.u, p.l]);
  const yd = nice(Math.max(0, Math.min(...vals) * 0.9), Math.max(...vals) * 1.05, 5);
  const tEnd = pts[pts.length - 1].t + 6 * 864e5;
  const x = lin(pts[0].t, tEnd, 0, F.iw), y = lin(yd.lo, yd.hi, F.ih, 0);
  yGrid(F, y, yd.ticks, (v) => `${fmt.d1(v)} h`);
  xTime(F, x, pts[0].t, tEnd);
  // limits drawn per phase as steps
  const phases = [];
  for (const p of pts) { const last = phases[phases.length - 1]; if (!last || last.c !== p.c) phases.push({ c: p.c, u: p.u, l: p.l, a: p.t, b: p.t }); else last.b = p.t; }
  phases.forEach((ph, i) => {
    const xa = x(ph.a), xb = x(ph.b);
    S("line", { class: "ref solid", x1: xa, x2: xb, y1: y(ph.c), y2: y(ph.c) }, F.g);
    S("line", { class: "ref", x1: xa, x2: xb, y1: y(ph.u), y2: y(ph.u) }, F.g);
    if (ph.l > 0) S("line", { class: "ref", x1: xa, x2: xb, y1: y(ph.l), y2: y(ph.l) }, F.g);
    if (i === phases.length - 1) {
      const lab = (yy, t, strong) => S("text", { class: `ref-label${strong ? " strong" : ""}`, x: xb + 8, y: yy, dy: "0.32em", text: t }, F.g);
      lab(y(ph.u), `UCL ${fmt.d2(ph.u)}`); lab(y(ph.c), `CL ${fmt.d2(ph.c)}`, true); if (ph.l > 0) lab(y(ph.l), `LCL ${fmt.d2(ph.l)}`);
    }
  });
  for (const c of changes) {
    const t = UTC(c.valid_from);
    if (t < pts[0].t) continue;
    const label = c.ed_triage_model !== "Standard" ? `${c.ed_triage_model} introduced` : `Beds increased to ${c.inpatient_beds}`;
    refLine(F, { x1: x(t), x2: x(t), y1: -6, y2: F.ih, cls: "fine", label: `${label} · ${fMonY.format(t)}`, anchor: x(t) > F.iw * 0.7 ? "end" : "start", lx: x(t) + (x(t) > F.iw * 0.7 ? -6 : 6), ly: -8 });
  }
  S("path", { class: "line", d: linePath(pts.map((p) => [x(p.t), y(p.v)])), style: { stroke: "var(--s1)" } }, F.g);
  for (const p of pts.filter((q) => q.sig)) {
    const cx = x(p.t), cy = y(p.v);
    S("path", { class: "dot", d: `M${cx},${cy - 6}L${cx + 6},${cy}L${cx},${cy + 6}L${cx - 6},${cy}Z`, style: { fill: "var(--serious)" }, "pointer-events": "none" }, F.g);
  }
  crosshair(F, pts.map((p) => x(p.t)), (i) => {
    const p = pts[i];
    return {
      title: `Week of ${fDate.format(p.t)}`,
      points: [{ y: y(p.v), color: p.sig ? "var(--serious)" : "var(--s1)" }],
      rows: [{ color: "var(--s1)", label: SPC_LABEL[metric], value: fmt.hm(p.v) }, { label: "Centre line", value: fmt.hm(p.c) }, { label: "Control limits", value: `${fmt.hm(p.l)} – ${fmt.hm(p.u)}` }],
      note: p.sig ? `Special cause: ${RULES[p.sig]}` : "Common-cause variation",
    };
  });
  F.svg.setAttribute("aria-label", `XmR control chart of weekly ${SPC_LABEL[metric]} at ${fac(code).facility_name}.`);
  legend(card, [[LG.line("var(--s1)"), "Weekly value"], [LG.ref("none"), "Centre line"], [LG.ref(), "Control limits (±3σ)"], [LG.diamond("var(--serious)"), "Special-cause signal"]]);
  $("[data-sub]", card).textContent = `${fac(code).facility_name} · weekly ${SPC_LABEL[metric]} · limits re-based at known process changes`;
  const all = S0.phases;
  const foot = [];
  if (all.length > 1) {
    const a = all[all.length - 2].centre, b = all[all.length - 1].centre;
    foot.push("Centre line moved from ", H("strong", { text: fmt.hm(a) }), " to ", H("strong", { text: fmt.hm(b) }), ` (${b < a ? "−" : "+"}${fmt.int(Math.abs(b / a - 1) * 100)}%) after the change. `);
  }
  foot.push(`${pts.filter((p) => p.sig).length} of ${pts.length} weeks in view show special cause; winter crowding is the usual reason.`);
  $("[data-foot]", card).replaceChildren(...foot);
  return { cols: ["Week of", "Value (h)", "Centre", "LCL", "UCL", "Signal"], num: [1, 2, 3, 4],
    rows: pts.map((p) => [fDate.format(p.t), fmt.d2(p.v), fmt.d2(p.c), fmt.d2(p.l), fmt.d2(p.u), p.sig ? RULES[p.sig] : ""]) };
};

// ---- occupancy ranked bars
CHARTS.occupancy = (card) => {
  const [t0] = periodRange();
  const inGeo = new Set(facsIn(state.geo));
  const rows = D.meta.facilities.map((f) => {
    const ms = D.census.filter((r) => r.facility_code === f.facility_code && UTC(r.month) >= t0);
    return { code: f.facility_code, v: mean(ms.map((r) => r.occupancy_pct)), beds: ms.length ? ms[ms.length - 1].beds : f.inpatient_beds };
  }).sort((a, b) => b.v - a.v);
  const F = frame($("[data-chart]", card), { t: 18, r: 44, b: 22, l: 108 });
  const rowH = F.ih / rows.length, bh = Math.min(18, rowH - 5);
  const x = lin(0, 110, 0, F.iw);
  xGrid(F, x, [0, 25, 50, 75, 100], (v) => `${v}%`);
  refLine(F, { x1: x(85), x2: x(85), y1: -4, y2: F.ih, label: "85% guideline", anchor: "middle", lx: x(85), ly: -7 });
  const ax = S("g", { class: "ax" }, F.g);
  rows.forEach((r, i) => {
    const yy = i * rowH + (rowH - bh) / 2;
    const on = inGeo.has(r.code);
    S("text", { x: -10, y: yy + bh / 2, dy: "0.32em", "text-anchor": "end", text: shortName(r.code), style: { fill: on ? "var(--ink)" : "var(--ink-2)" } }, ax);
    const bar = S("path", { class: `bar${on ? "" : " dim"}`, d: hbarPath(0, x(r.v), yy, bh), style: { fill: "var(--s1)" } }, F.g);
    S("text", { class: on ? "lbl" : "lbl muted", x: x(r.v) + 6, y: yy + bh / 2, dy: "0.32em", text: `${fmt.int(r.v)}%` }, F.g);
    const hit = S("rect", { class: "hit", x: -F.m.l, y: i * rowH, width: F.iw + F.m.l + F.m.r, height: rowH }, F.g);
    hit.addEventListener("pointerenter", () => bar.classList.add("is-hover"));
    hit.addEventListener("pointerleave", () => bar.classList.remove("is-hover"));
    hoverable(hit, () => ({ title: fac(r.code).facility_name, rows: [{ color: "var(--s1)", label: "Mean occupancy", value: fmt.pct(r.v) }, { label: "Staffed beds", value: fmt.int(r.beds) }], note: `${fac(r.code).zone} Zone` }));
    hit.addEventListener("click", () => setGeo(r.code));
  });
  F.svg.setAttribute("aria-label", "Mean inpatient bed occupancy by facility for the selected period.");
  legend(card, []);
  const over = rows.filter((r) => r.v > 85).length;
  $("[data-sub]", card).textContent = `Mean midnight census ÷ staffed beds · last ${MONTHS[state.period]} months`;
  $("[data-foot]", card).replaceChildren(H("strong", { text: `${over} of ${rows.length}` }), " facilities run above 85%, where ED boarding climbs steeply. Click a bar to focus that facility.");
  return { cols: ["Facility", "Zone", "Beds", "Mean occupancy"], num: [2, 3],
    rows: rows.map((r) => [fac(r.code).facility_name, fac(r.code).zone, fmt.int(r.beds), fmt.pct(r.v)]) };
};

// ---- funnel plot of risk-adjusted O/E readmission ratios
CHARTS.funnel = (card) => {
  const R = D.readmission, fun = R.funnel, pts = R.facility;
  const inGeo = new Set(facsIn(state.geo));
  const F = frame($("[data-chart]", card), { t: 16, r: 20, b: 40, l: 48 });
  const xd = nice(0, Math.max(...pts.map((p) => p.expected), ...fun.map((f) => f.expected)) * 1.04, 6);
  const ys = fun.flatMap((f) => [f.lo998, f.hi998]).concat(pts.map((p) => p.oe_ratio));
  const yd = nice(Math.min(...ys) - 0.02, Math.max(...ys) + 0.04, 5);
  const x = lin(0, xd.hi, 0, F.iw), y = lin(yd.lo, yd.hi, F.ih, 0);
  yGrid(F, y, yd.ticks, fmt.d1);
  xGrid(F, x, xd.ticks, fmt.int);
  S("text", { class: "ref-label", x: F.iw / 2, y: F.ih + 34, "text-anchor": "middle", text: "Expected readmissions (case-mix adjusted)" }, F.g);
  S("path", { d: areaPath(fun.map((f) => [x(f.expected), y(f.hi998), y(f.lo998)])), style: { fill: "var(--ink-2)", opacity: .06 } }, F.g);
  for (const [k, dash] of [["95", "2 3"], ["998", "6 4"]]) {
    for (const side of ["lo", "hi"]) S("path", { class: "ref", d: linePath(fun.map((f) => [x(f.expected), y(f[side + k])])), style: { strokeDasharray: dash } }, F.g);
  }
  const lastF = fun[fun.length - 1];
  S("text", { class: "ref-label", x: x(lastF.expected), y: y(lastF.hi998) - 6, "text-anchor": "end", text: "99.8% limit" }, F.g);
  S("text", { class: "ref-label", x: x(lastF.expected), y: y(lastF.hi95) + 13, "text-anchor": "end", text: "95%" }, F.g);
  refLine(F, { x1: 0, x2: F.iw, y1: y(1), y2: y(1), cls: "solid", label: "As expected (O/E = 1)", anchor: "start", lx: 4, ly: y(1) + 14 });
  const colorOf = (p) => (p.signal.startsWith("Higher") ? "var(--critical)" : p.signal.startsWith("Lower") ? "var(--good)" : "var(--s1)");
  pts.slice().sort((a, b) => inGeo.has(a.facility_code) - inGeo.has(b.facility_code)).forEach((p) => {
    const cx = x(p.expected), cy = y(p.oe_ratio);
    const on = inGeo.has(p.facility_code), flagged = p.signal !== "As expected";
    const g = S("g", { class: on || flagged ? "" : "dim" }, F.g);
    S("circle", { class: "dot", cx, cy, r: 6, style: { fill: colorOf(p) } }, g);
    if (flagged || (on && state.geo !== "Alberta")) {
      const right = cx < F.iw * 0.75;
      S("text", { class: "lbl", x: cx + (right ? 11 : -11), y: cy, dy: "0.32em", "text-anchor": right ? "start" : "end",
        text: `${shortName(p.facility_code)}${flagged ? (p.signal.startsWith("Higher") ? " ▲ higher than expected" : " ▼ lower than expected") : ""}` }, g);
    }
    const hit = S("circle", { class: "hit", cx, cy, r: 13 }, F.g);
    hoverable(hit, () => ({
      title: fac(p.facility_code).facility_name,
      rows: [{ color: colorOf(p), label: "Observed ÷ expected", value: fmt.d2(p.oe_ratio) }, { label: "Observed", value: fmt.int(p.observed) }, { label: "Expected", value: fmt.d1(p.expected) },
        { label: "Crude rate", value: fmt.pct(p.crude_rate_pct) }, { label: "Risk-adjusted rate", value: fmt.pct(p.risk_adjusted_rate_pct) }],
      note: p.signal,
    }));
    hit.addEventListener("click", () => setGeo(p.facility_code));
  });
  F.svg.setAttribute("aria-label", "Funnel plot of observed over expected 30-day readmissions by facility with 95% and 99.8% control limits.");
  legend(card, [[LG.dot("var(--s1)"), "Facility, as expected"], [LG.dot("var(--critical)"), "Above 99.8% limit"], [LG.ref("2 3"), "95% limits"], [LG.ref("6 4"), "99.8% limits"]]);
  const best = R.performance.find((m) => m.model === R.best_model);
  $("[data-sub]", card).textContent = `Index stays, all 24 months · expected counts from a ${R.best_model === "logistic" ? "logistic regression" : "gradient-boosting"} case-mix model`;
  $("[data-foot]", card).replaceChildren("Model AUC ", H("strong", { text: fmt.d2(best.auc) }), `, Brier ${best.brier.toFixed(3)}. Adjusts for age, sex, chronic conditions, prior admissions, diagnosis group, admission source, length of stay and discharge disposition. Facilities outside the funnel warrant a case review, not a league-table ranking.`);
  return { cols: ["Facility", "Index stays", "Observed", "Expected", "O/E", "Crude %", "Adjusted %", "Signal"], num: [1, 2, 3, 4, 5, 6],
    rows: pts.map((p) => [fac(p.facility_code).facility_name, fmt.int(p.index_stays), fmt.int(p.observed), fmt.d1(p.expected), fmt.d2(p.oe_ratio), fmt.d1(p.crude_rate_pct), fmt.d1(p.risk_adjusted_rate_pct), p.signal]) };
};

// ---- CTAS dumbbell: median to p90 ED length of stay
const CTAS = ["Resuscitation", "Emergent", "Urgent", "Less urgent", "Non-urgent"];
CHARTS.ctas = (card) => {
  const rows = D.ctas[state.geo];
  const F = frame($("[data-chart]", card), { t: 10, r: 52, b: 28, l: 118 });
  const xd = nice(0, Math.max(...rows.map((r) => r.los_p90)) * 1.04, 5);
  const x = lin(0, xd.hi, 0, F.iw), rowH = F.ih / rows.length;
  xGrid(F, x, xd.ticks, (v) => `${v} h`);
  const ax = S("g", { class: "ax" }, F.g);
  rows.forEach((r, i) => {
    const cy = i * rowH + rowH / 2;
    S("text", { x: -10, y: cy - 6, dy: "0.32em", "text-anchor": "end", text: `CTAS ${r.ctas_level}`, style: { fill: "var(--ink)", fontWeight: 550 } }, ax);
    S("text", { x: -10, y: cy + 8, dy: "0.32em", "text-anchor": "end", text: CTAS[r.ctas_level - 1] }, ax);
    S("line", { x1: x(r.los_p50), x2: x(r.los_p90), y1: cy, y2: cy, style: { stroke: "var(--axis)", strokeWidth: 2.5, strokeLinecap: "round" } }, F.g);
    S("circle", { class: "dot", cx: x(r.los_p50), cy, r: 6, style: { fill: "var(--s1)" } }, F.g);
    S("circle", { class: "dot", cx: x(r.los_p90), cy, r: 6, style: { fill: "var(--s2)" } }, F.g);
    S("text", { class: "lbl", x: x(r.los_p90) + 11, y: cy, dy: "0.32em", text: `${fmt.d1(r.los_p90)} h` }, F.g);
    const hit = S("rect", { class: "hit", x: -F.m.l, y: i * rowH, width: F.iw + F.m.l + F.m.r, height: rowH }, F.g);
    hoverable(hit, () => ({
      title: `CTAS ${r.ctas_level} · ${CTAS[r.ctas_level - 1]}`,
      rows: [{ color: "var(--s1)", label: "Median stay", value: fmt.hm(r.los_p50) }, { color: "var(--s2)", label: "90th percentile", value: fmt.hm(r.los_p90) },
        { label: "Time to physician p90", value: fmt.hm(r.pia_p90) }, { label: "Admitted", value: fmt.pct(r.admit_pct) }, { label: "Visits", value: fmt.int(r.visits) }],
    }));
  });
  F.svg.setAttribute("aria-label", `Median and 90th percentile ED length of stay by triage level, ${geoName(state.geo)}.`);
  legend(card, [[LG.dot("var(--s1)"), "Median"], [LG.dot("var(--s2)"), "90th percentile"]]);
  $("[data-sub]", card).textContent = `${geoName(state.geo)} · all 24 months`;
  const c1 = rows[0];
  $("[data-foot]", card).replaceChildren("Sicker patients stay longer because ", H("strong", { text: `${fmt.int(c1.admit_pct)}% of CTAS 1` }), " are admitted and wait for an inpatient bed. Long tails, not medians, drive crowding.");
  return { cols: ["CTAS", "Visits", "Median stay (h)", "p90 stay (h)", "Time to physician p90 (h)", "Admitted %"], num: [1, 2, 3, 4, 5],
    rows: rows.map((r) => [`${r.ctas_level} · ${CTAS[r.ctas_level - 1]}`, fmt.int(r.visits), fmt.d1(r.los_p50), fmt.d1(r.los_p90), fmt.d2(r.pia_p90), fmt.d1(r.admit_pct)]) };
};

// ---- ED census by hour of day
CHARTS.census = (card) => {
  const codes = facsIn(state.geo);
  const hours = Array.from({ length: 24 }, (_, h) => ({
    h, p: codes.reduce((s, c) => s + D.ed_census[c][h].patients, 0), b: codes.reduce((s, c) => s + D.ed_census[c][h].boarders, 0),
  }));
  const F = frame($("[data-chart]", card), { t: 12, r: 112, b: 28, l: 40 });
  const yd = nice(0, Math.max(...hours.map((d) => d.p)) * 1.05, 5);
  const x = lin(0, 23, 0, F.iw), y = lin(0, yd.hi, F.ih, 0);
  yGrid(F, y, yd.ticks);
  const ax = S("g", { class: "ax" }, F.g);
  S("line", { class: "domain", x1: 0, x2: F.iw, y1: F.ih, y2: F.ih }, ax);
  for (let h = 0; h < 24; h += 3) S("text", { x: x(h), y: F.ih + 17, "text-anchor": "middle", text: `${String(h).padStart(2, "0")}:00` }, ax);
  S("path", { d: areaPath(hours.map((d) => [x(d.h), y(d.p), F.ih])), style: { fill: "var(--s1)", opacity: .1 } }, F.g);
  S("path", { class: "line", d: linePath(hours.map((d) => [x(d.h), y(d.p)])), style: { stroke: "var(--s1)" } }, F.g);
  S("path", { class: "line", d: linePath(hours.map((d) => [x(d.h), y(d.b)])), style: { stroke: "var(--s2)" } }, F.g);
  const last = hours[23];
  S("text", { class: "lbl", x: F.iw + 8, y: y(last.p), dy: "0.32em", text: "All patients in ED" }, F.g);
  S("text", { class: "lbl", x: F.iw + 8, y: y(last.b), dy: "0.32em", text: "Boarding" }, F.g);
  crosshair(F, hours.map((d) => x(d.h)), (i) => ({
    title: `${String(i).padStart(2, "0")}:00`,
    points: [{ y: y(hours[i].p), color: "var(--s1)" }, { y: y(hours[i].b), color: "var(--s2)" }],
    rows: [{ color: "var(--s1)", label: "Patients in ED", value: fmt.d1(hours[i].p) }, { color: "var(--s2)", label: "Of whom boarding", value: fmt.d1(hours[i].b) }],
    note: `${fmt.int((hours[i].b / hours[i].p) * 100)}% of ED spaces hold admitted patients`,
  }));
  F.svg.setAttribute("aria-label", `Average number of patients in the ED and boarding by hour of day, ${geoName(state.geo)}.`);
  legend(card, [[LG.line("var(--s1)"), "All patients in ED"], [LG.line("var(--s2)"), "Boarding (admitted, waiting for a bed)"]]);
  const pk = hours.reduce((a, b) => (b.p > a.p ? b : a));
  $("[data-sub]", card).textContent = `${geoName(state.geo)} · hourly census from a sweep-line SQL model`;
  $("[data-foot]", card).replaceChildren("Peak load at ", H("strong", { text: `${String(pk.h).padStart(2, "0")}:00` }), ` with ${fmt.int(pk.p)} patients; boarders take ${fmt.int((pk.b / pk.p) * 100)}% of spaces at that hour.`);
  return { cols: ["Hour", "Patients in ED", "Boarding"], num: [1, 2], rows: hours.map((d) => [`${String(d.h).padStart(2, "0")}:00`, fmt.d1(d.p), fmt.d1(d.b)]) };
};

// ---- forecast backtest (MASE) bars
const MODEL = { ets: "ETS (Holt-Winters)", seasonal_naive: "Seasonal naive", poisson_glm: "Poisson GLM" };
CHARTS.mase = (card) => {
  const key = forecastKey(state.geo);
  const bt = D.forecast[key].backtest.slice().sort((a, b) => a.mase - b.mase);
  const F = frame($("[data-chart]", card), { t: 20, r: 40, b: 26, l: 104 });
  const xd = nice(0, Math.max(1.1, ...bt.map((b) => b.mase)) * 1.05, 4);
  const x = lin(0, xd.hi, 0, F.iw), rowH = F.ih / bt.length, bh = Math.min(22, rowH - 10);
  xGrid(F, x, xd.ticks, fmt.d1);
  refLine(F, { x1: x(1), x2: x(1), y1: -4, y2: F.ih, label: "Naive benchmark = 1", anchor: "middle", lx: x(1), ly: -8 });
  const ax = S("g", { class: "ax" }, F.g);
  bt.forEach((b, i) => {
    const yy = i * rowH + (rowH - bh) / 2;
    S("text", { x: -10, y: yy + bh / 2, dy: "0.32em", "text-anchor": "end", text: MODEL[b.model] ?? b.model, style: { fill: i === 0 ? "var(--ink)" : "var(--ink-2)" } }, ax);
    const bar = S("path", { class: "bar", d: hbarPath(0, x(b.mase), yy, bh), style: { fill: i === 0 ? "var(--s1)" : "var(--axis)" } }, F.g);
    S("text", { class: "lbl", x: x(b.mase) + 6, y: yy + bh / 2, dy: "0.32em", text: fmt.d2(b.mase) }, F.g);
    hoverable(bar, () => ({ title: MODEL[b.model] ?? b.model, rows: [{ label: "MASE", value: fmt.d2(b.mase) }, { label: "MAPE", value: fmt.pct(b.mape) }, { label: "MAE (visits/day)", value: fmt.d1(b.mae) }] }));
  });
  F.svg.setAttribute("aria-label", `Forecast backtest error (MASE) by model for ${geoName(key)}.`);
  legend(card, []);
  $("[data-sub]", card).textContent = `${geoName(key)} · rolling-origin, 8 folds × 28 days · lower is better`;
  $("[data-foot]", card).replaceChildren(H("strong", { text: MODEL[bt[0].model] }), ` wins with ${fmt.d1(bt[0].mape)}% mean absolute error.`);
  return { cols: ["Model", "MASE", "MAPE %", "MAE"], num: [1, 2, 3], rows: bt.map((b) => [MODEL[b.model] ?? b.model, fmt.d2(b.mase), fmt.d1(b.mape), fmt.d1(b.mae)]) };
};

// ---- calibration of the readmission model
CHARTS.calibration = (card) => {
  const cal = D.readmission.calibration.map((c) => ({ ...c, p: c.predicted * 100, o: c.observed * 100 }));
  const F = frame($("[data-chart]", card), { t: 12, r: 16, b: 40, l: 40 });
  const hi = nice(0, Math.max(...cal.flatMap((c) => [c.p, c.o])) * 1.05, 4);
  const x = lin(0, hi.hi, 0, F.iw), y = lin(0, hi.hi, F.ih, 0);
  yGrid(F, y, hi.ticks, (v) => `${v}%`);
  xGrid(F, x, hi.ticks, (v) => `${v}%`);
  S("text", { class: "ref-label", x: F.iw / 2, y: F.ih + 34, "text-anchor": "middle", text: "Predicted risk (decile mean)" }, F.g);
  refLine(F, { x1: 0, x2: x(hi.hi), y1: y(0), y2: y(hi.hi), label: "Perfect calibration", anchor: "end", lx: x(hi.hi) - 4, ly: y(hi.hi) + 16 });
  S("path", { class: "line", d: linePath(cal.map((c) => [x(c.p), y(c.o)])), style: { stroke: "var(--s1)" } }, F.g);
  cal.forEach((c, i) => {
    S("circle", { class: "dot", cx: x(c.p), cy: y(c.o), r: 4.5, style: { fill: "var(--s1)" } }, F.g);
    const hit = S("circle", { class: "hit", cx: x(c.p), cy: y(c.o), r: 12 }, F.g);
    hoverable(hit, () => ({ title: `Risk decile ${i + 1}`, rows: [{ label: "Predicted", value: fmt.pct(c.p) }, { color: "var(--s1)", label: "Observed", value: fmt.pct(c.o) }, { label: "Index stays", value: fmt.int(c.n) }] }));
  });
  F.svg.setAttribute("aria-label", "Calibration plot: observed against predicted 30-day readmission by risk decile.");
  legend(card, [[LG.dot("var(--s1)"), "Observed rate by decile"]]);
  const models = D.readmission.performance;
  $("[data-sub]", card).textContent = "Out-of-fold predictions, 5-fold cross-validation";
  $("[data-foot]", card).replaceChildren(...models.flatMap((m, i) => [i ? " vs " : "AUC: ", H("strong", { text: `${m.model === "logistic" ? "logistic" : "gradient boosting"} ${fmt.d2(m.auc)}` })]), ". The simpler model is kept: same accuracy, readable odds ratios.");
  return { cols: ["Decile", "Predicted %", "Observed %", "Index stays"], num: [1, 2, 3], rows: cal.map((c, i) => [i + 1, fmt.d1(c.p), fmt.d1(c.o), fmt.int(c.n)]) };
};

// ============================================================== scorecard table
const SC_COLS = [
  { key: "facility_code", label: "Facility" },
  { key: "zone", label: "Zone" },
  { key: "visits_per_day", label: "Visits / day", f: fmt.int, num: true },
  { key: "los_dis_p90", label: "ED stay p90, discharged", f: fmt.d1, unit: "h", target: "ed_los_p90_hours_discharged", num: true },
  { key: "los_adm_p90", label: "ED stay p90, admitted", f: fmt.d1, unit: "h", target: "ed_los_p90_hours_admitted", num: true },
  { key: "pia_p90", label: "Physician p90", f: fmt.d1, unit: "h", target: "pia_p90_hours", num: true },
  { key: "boarding_p90", label: "Boarding p90", f: fmt.d1, unit: "h", num: true },
  { key: "lwbs_pct", label: "LWBS", f: fmt.d1, unit: "%", target: "lwbs_pct", num: true },
  { key: "return_72h_pct", label: "72 h return", f: fmt.d1, unit: "%", target: "return_72h_pct", num: true },
  { key: "readmit_pct", label: "30-day readmit", f: fmt.d1, unit: "%", target: "readmit_30d_pct", num: true },
];
function renderScorecard() {
  const card = $('[data-card="scorecard"]');
  const kind = kindOf(state.geo);
  const scope = kind === "facility" ? fac(state.geo).zone : state.geo;
  const codes = facsIn(scope);
  const rows = codes.map((c) => ({ facility_code: c, zone: fac(c).zone, ...D.kpis[c][state.period].current }));
  const { key, dir } = state.sort;
  rows.sort((a, b) => (typeof a[key] === "string" ? a[key].localeCompare(b[key]) : a[key] - b[key]) * dir);
  const total = { facility_code: scope, zone: "", ...D.kpis[scope][state.period].current };
  const head = H("tr", {}, SC_COLS.map((c) => H("th", {
    class: c.num ? "num" : null, scope: "col", "aria-sort": key === c.key ? (dir > 0 ? "ascending" : "descending") : "none",
  }, H("button", { type: "button", onclick: () => { state.sort = { key: c.key, dir: key === c.key ? -dir : c.num ? -1 : 1 }; renderScorecard(); } },
    c.label, c.target ? H("span", { class: "sub", text: ` ≤${D.meta.targets[c.target]}${c.unit === "%" ? "%" : "h"}` }) : null))));
  const cell = (c, r) => {
    if (c.key === "facility_code") {
      const f = D.meta.facilities.find((x) => x.facility_code === r.facility_code);
      return H("td", {}, f ? H("span", {}, H("span", { text: f.facility_name }), " ", H("span", { class: "sub", text: f.facility_code })) : H("strong", { text: `${geoName(r.facility_code)} overall` }));
    }
    if (!c.num) return H("td", { text: r[c.key] });
    const v = r[c.key];
    const st = c.target ? statusOf(v, D.meta.targets[c.target]) : null;
    return H("td", { class: "num" }, H("span", { class: "cell" }, `${c.f(v)}${c.unit === "%" ? "%" : c.unit ? " h" : ""}`, st ? statusIcon(st) : null));
  };
  const body = rows.map((r) => H("tr", {
    class: `clickable${r.facility_code === state.geo ? " is-selected" : ""}`, tabindex: 0, title: `Focus ${fac(r.facility_code).facility_name}`,
    onclick: () => setGeo(r.facility_code), onkeydown: (e) => { if (e.key === "Enter") setGeo(r.facility_code); },
  }, SC_COLS.map((c) => cell(c, r))));
  const foot = H("tr", {}, SC_COLS.map((c) => (c.key === "zone" ? H("td") : cell(c, total))));
  $("[data-table]", card).replaceChildren(H("table", {}, H("caption", { class: "sr-only", text: "Facility scorecard" }), H("thead", {}, head), H("tbody", {}, body, foot)));
  $("[data-sub]", card).textContent = `${scope === "Alberta" ? "All facilities" : `${scope} Zone`} · last ${MONTHS[state.period]} months · select a row to focus it`;
  $(".status-key", card).replaceChildren(...Object.keys(STATUS).map((s) => statusChip(s)));
}

// ============================================================== tables, view toggles, rendering
function tableFrom(spec) {
  return H("table", {},
    H("thead", {}, H("tr", {}, spec.cols.map((c, i) => H("th", { scope: "col", class: spec.num.includes(i) ? "num" : null, text: c })))),
    H("tbody", {}, spec.rows.map((r) => H("tr", {}, r.map((v, i) => H("td", { class: spec.num.includes(i) ? "num" : null, text: v }))))));
}
function renderCard(name) {
  const card = $(`[data-card="${name}"]`);
  const view = state.views[name] || "chart";
  const chartEl = $("[data-chart]", card), tableEl = $("[data-table]", card);
  const spec = CHARTS[name](card);
  chartEl.hidden = view !== "chart";
  tableEl.hidden = view !== "table";
  if (view === "table") tableEl.replaceChildren(tableFrom(spec));
}
function addViewToggles() {
  for (const name of Object.keys(CHARTS)) {
    const card = $(`[data-card="${name}"]`);
    const seg = H("div", { class: "seg sm", role: "group", "aria-label": "View as" },
      ...["chart", "table"].map((v) => H("button", {
        type: "button", "aria-pressed": String(v === "chart"), text: v === "chart" ? "Chart" : "Table",
        onclick: (e) => {
          state.views[name] = v;
          $$("button", seg).forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget)));
          renderCard(name);
        },
      })));
    $(".card-tools", card).append(seg);
  }
}
function renderAll() {
  hideTip();
  renderKpis();
  for (const name of Object.keys(CHARTS)) renderCard(name);
  renderScorecard();
  const [t0, t1] = periodRange();
  $("#period-note").textContent = `${geoName(state.geo)} · ${fDate.format(t0)} – ${fDate.format(t1 - 864e5)}`;
  $$("#period button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.period === state.period)));
  $("#geo").value = state.geo;
  $("#spc-fac").value = state.spcFac;
  $("#spc-metric").value = state.spcMetric;
  $("#kpi-sub").textContent = state.period === "24m" ? "Full history (no prior period to compare)" : "Compared with the previous period of equal length";
  history.replaceState(null, "", `#geo=${encodeURIComponent(state.geo)}&period=${state.period}&spc=${state.spcFac}:${state.spcMetric}`);
}
function setGeo(geo) {
  state.geo = geo;
  if (kindOf(geo) === "facility") state.spcFac = geo;
  renderAll();
}

function renderPipeline() {
  const P = D.pipeline;
  const tests = P.tests.pass + P.tests.warn + P.tests.fail + P.tests.error;
  const stat = (b, s) => H("div", { class: "stat" }, H("b", { text: b }), H("span", { text: s }));
  $("#pipe-stats").replaceChildren(
    stat(fmt.int(P.rows.fct_ed_visits), "ED visits in the fact table"),
    stat(`${P.models}`, "SQL models in the DAG"),
    stat(`${P.tests.pass}/${tests}`, "data tests passing"),
    stat(`${P.batches}`, "monthly loads replayed incrementally"),
    stat(`${fmt.d1(P.build_seconds)} s`, "full rebuild on a laptop"));
  const layers = [
    ["Sources", "Raw landing", "Monthly Parquet batches with late-arriving versions", "var(--axis)"],
    ["Staging", `${P.layers.staging} models`, "Incremental MERGE, latest version wins (QUALIFY)", "var(--s1)"],
    ["Snapshot", `${P.layers.snapshots} SCD2 dimension`, "Facility history: triage model, bed count", "var(--s2)"],
    ["Intermediate", `${P.layers.intermediate} models`, "Point-in-time joins, 72 h returns, readmissions", "var(--s3)"],
    ["Marts", `${P.layers.marts} models`, "Star schema, hourly census, GROUPING SETS rollups", "var(--s7)"],
    ["Serve", "Tableau · Python · Web", ".hyper extracts, SPC, forecasts, risk models", "var(--s4)"],
  ];
  $("#lineage").replaceChildren(...layers.map(([k, t, d, c]) => H("li", {},
    H("span", { class: "bar-accent", style: { background: c } }), H("div", { class: "k", text: k }), H("div", { class: "t", text: t }), H("div", { class: "d", text: d }))));
}

// ============================================================== boot
function buildFilters() {
  const sel = $("#geo");
  sel.append(H("option", { value: "Alberta", text: "Alberta (all zones)" }));
  const zg = H("optgroup", { label: "Zones" }, ZONE_ORDER.map((z) => H("option", { value: z, text: `${z} Zone` })));
  sel.append(zg);
  for (const z of ZONE_ORDER) {
    sel.append(H("optgroup", { label: `${z} facilities` }, D.meta.facilities.filter((f) => f.zone === z).map((f) => H("option", { value: f.facility_code, text: f.facility_name }))));
  }
  sel.addEventListener("change", () => setGeo(sel.value));
  $$("#period button").forEach((b) => b.addEventListener("click", () => { state.period = b.dataset.period; renderAll(); }));
  $("#period").addEventListener("keydown", (e) => {
    const keys = Object.keys(MONTHS), i = keys.indexOf(state.period);
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      state.period = keys[(i + (e.key === "ArrowRight" ? 1 : keys.length - 1)) % keys.length]; renderAll();
      $(`#period [data-period="${state.period}"]`).focus();
    }
  });
  $("#spc-fac").append(...D.meta.facilities.map((f) => H("option", { value: f.facility_code, text: f.facility_name })));
  $("#spc-fac").addEventListener("change", (e) => { state.spcFac = e.target.value; renderAll(); });
  $("#spc-metric").addEventListener("change", (e) => { state.spcMetric = e.target.value; renderAll(); });
}
function initTheme() {
  const apply = (t) => {
    if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
    $$("#theme button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.themeSet === t)));
    try { localStorage.setItem("theme", t); } catch { /* private mode */ }
  };
  let saved = "auto";
  try { saved = localStorage.getItem("theme") || "auto"; } catch { /* ignore */ }
  apply(saved);
  $$("#theme button").forEach((b) => b.addEventListener("click", () => apply(b.dataset.themeSet)));
}
function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.get("geo") && D.kpis[p.get("geo")]) state.geo = p.get("geo");
  if (MONTHS[p.get("period")]) state.period = p.get("period");
  const [f, m] = (p.get("spc") || "").split(":");
  if (D.spc[f]) state.spcFac = f;
  if (m && SPC_LABEL[m]) state.spcMetric = m;
}

initTheme();
fetch("data/dashboard.json")
  .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
  .then((json) => {
    D = json;
    readHash();
    buildFilters();
    addViewToggles();
    renderPipeline();
    $("main").setAttribute("aria-busy", "false");
    renderAll();
    $("#generated").textContent = `Data built ${new Date(D.meta.generated_at).toLocaleString("en-CA", { dateStyle: "medium", timeStyle: "short" })}.`;
    let raf;
    new ResizeObserver(() => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => { for (const n of Object.keys(CHARTS)) renderCard(n); }); }).observe($("main"));
  })
  .catch((err) => {
    $("main").setAttribute("aria-busy", "false");
    $("main").prepend(H("p", { class: "card", text: `Could not load dashboard data (${err.message}). Run \`hspa publish\` and serve the site folder over HTTP.` }));
  });
