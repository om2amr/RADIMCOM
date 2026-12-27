// RADIMCOM mobile (/m): one VFO at a time through the launcher (/m/v/<VFO>/...), see mobile.py.
"use strict";
const $ = (id) => document.getElementById(id);
const MODES = ["AM", "FM", "WFM", "LSB", "USB", "CW", "DSD", "DRM", "FREEDV"];
const STEPS_HF = [10, 100, 1000, 5000];                // below 30 MHz
const STEPS_VHF = [1000, 6250, 12500, 25000];          // from 30 MHz
const STEPS_WFM = [10000, 50000, 100000, 200000];
const ZOOMS = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024];   // = sdr.ZOOMS (above 64× deep zoom, sdr.py _deep_rows)
const SQL_OFF = -120;
const S9_DBFS = -40;          // as the S-meter of the full page (its default)
const S9_POS = 0.6;           // S9 at 60 % of the scale, +60 dB at the end (as the full page)
const SEGS = 30;

const ls = {
  get: (k, d) => { try { return localStorage.getItem("m_" + k) ?? d; } catch (e) { return d; } },
  set: (k, v) => { try { localStorage.setItem("m_" + k, v); } catch (e) { /* private mode */ } },
};

let vfos = [], cur = null, st = {}, es = null;
let row = { c: 0, span: 0 };        // centre and span of the last waterfall row
let evBytes = 0;

const base = () => `/m/v/${encodeURIComponent(cur.name)}`;
const fmtBw = (hz) => (hz >= 1000 ? `${+(hz / 1000).toFixed(2)} kHz` : `${hz} Hz`);
const fmtStep = (hz) => (hz >= 1000 ? `${+(hz / 1000).toFixed(2)}k` : `${hz}`);
const fmtAxis = (hz, span) => (span < 2e5 ? (hz / 1e6).toFixed(3) : (hz / 1e6).toFixed(2));

/** Audio diagnostics for a phone: /m?log shows what the page and the player did (kept in localStorage, so it is still
 *  there when the phone reloaded the page in the background). Off: only the last lines are kept, nothing is shown. */
const LOG_ON = /[?&]log\b/.test(location.search);
const plogLines = (() => { try { return JSON.parse(localStorage.getItem("m_log") || "[]"); } catch (e) { return []; } })();
function plog(msg) {
  const d = new Date(), t = d.toTimeString().slice(0, 8);
  plogLines.push(`${t} ${msg}`);
  while (plogLines.length > 40) plogLines.shift();
  try { localStorage.setItem("m_log", JSON.stringify(plogLines)); } catch (e) { /* private mode */ }
  if (LOG_ON) showLog();
}
function showLog() {
  let p = document.getElementById("plog");
  if (!p) {
    p = document.createElement("pre");
    p.id = "plog";
    p.style.cssText = "position:fixed;left:4px;right:4px;bottom:4px;max-height:45vh;overflow:auto;margin:0;padding:6px;z-index:9;"
      + "background:rgba(0,0,0,.86);border:1px solid #ffb547;border-radius:4px;color:#d8e0e8;font:11px/1.35 ui-monospace,monospace;white-space:pre-wrap";
    p.title = "Tap to clear";
    p.addEventListener("click", () => { plogLines.length = 0; localStorage.removeItem("m_log"); showLog(); });
    document.body.appendChild(p);
  }
  p.textContent = plogLines.join("\n") || "(log empty: tap PLAY, turn the screen off and on)";
  p.scrollTop = p.scrollHeight;
}
plog(`page load (${navigator.userAgent.match(/Chrome\/[\d.]+|SamsungBrowser\/[\d.]+/) || "?"})`);
for (const ev of ["freeze", "resume"]) document.addEventListener(ev, () => plog(`page ${ev}`));
for (const ev of ["pagehide", "pageshow"]) addEventListener(ev, (e) => plog(`page ${ev}${e.persisted ? " (cached)" : ""}`));
document.addEventListener("visibilitychange", () => plog(`screen ${document.visibilityState}`
  + (player.el ? ` mp3 t=${player.el.currentTime.toFixed(1)} paused=${player.el.paused}` : "")));

/** A phone browser in "desktop site" mode lays the page out ~980 px wide and ignores the viewport tag: everything comes
 *  out tiny. Then the page is zoomed to the real width of the phone (screen.width) and the window height set in px. */
function fitPhone() {
  const app = $("app"), sw = screen.width;
  const touch = navigator.maxTouchPoints > 0 || "ontouchstart" in window;
  const k = touch && sw < 700 && innerWidth > sw * 1.25 ? innerWidth / sw : 1;
  document.documentElement.style.zoom = k === 1 ? "" : String(k);
  app.style.height = k === 1 ? "" : `${innerHeight / k}px`;
}
fitPhone();
addEventListener("resize", fitPhone);

function showErr(msg) {
  const e = $("err");
  e.hidden = !msg;
  e.textContent = msg || "";
}

async function send(body) {
  if (!cur) return;
  try {
    const r = await fetch(base() + "/api/set", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    showErr(r.ok ? "" : j.error || `HTTP ${r.status}`);
  } catch (e) { showErr(`${cur.name}: ${e.message}`); }
}

// ---------- 7-segment digits (as the VFO windows of the full page) ----------
const SEG7 = (() => {
  const t = 9;
  const h = (y, x1, x2) => `${x1},${y} ${x1 + t / 2},${y - t / 2} ${x2 - t / 2},${y - t / 2} ${x2},${y} ${x2 - t / 2},${y + t / 2} ${x1 + t / 2},${y + t / 2}`;
  const v = (x, y1, y2) => `${x},${y1} ${x + t / 2},${y1 + t / 2} ${x + t / 2},${y2 - t / 2} ${x},${y2} ${x - t / 2},${y2 - t / 2} ${x - t / 2},${y1 + t / 2}`;
  return { a: h(5, 7, 43), b: v(45, 7, 48), c: v(45, 52, 93), d: h(95, 7, 43), e: v(5, 52, 93), f: v(5, 7, 48), g: h(50, 7, 43) };
})();
const DIGIT_SEGS = ["abcdef", "bc", "abdeg", "abcdg", "bcfg", "acdfg", "acdefg", "abc", "abcdefg", "abcdfg"];
/** " 145.500.000" -> SVG digits; space = an unlit digit, a dot belongs to the digit before it. */
function seg7(text) {
  let out = "";
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === ".") continue;
    const lit = ch === " " ? "" : DIGIT_SEGS[Number(ch)];
    const dp = text[i + 1] === ".";
    let s = "";
    for (const k of "abcdefg") s += `<polygon points="${SEG7[k]}"${lit.includes(k) ? ' class="on"' : ""}/>`;
    s += `<circle cx="55" cy="92" r="6"${dp ? ' class="on"' : ""}/>`;
    out += `<svg viewBox="-4 0 66 100" preserveAspectRatio="xMidYMax meet" aria-hidden="true"><g transform="skewX(-6) translate(8 0)">${s}</g></svg>`;
  }
  return out;
}
function freqHtml(hz) {
  const n = Math.max(0, Math.round(hz));
  const mhz = String(Math.floor(n / 1e6)).padStart(4, " ");
  const rest = String(n % 1e6).padStart(6, "0");
  return seg7(`${mhz}.${rest.slice(0, 3)}.${rest.slice(3)}`) + `<span class="unit">MHz</span>`;   // MHz.kHz.Hz, as on a transceiver
}

// ---------- VFO list and switching ----------
async function loadVfos() {
  try {
    vfos = await (await fetch("/api/vfos")).json();
  } catch (e) { showErr("RADIMCOM not reachable"); setTimeout(loadVfos, 3000); return; }
  const want = ls.get("vfo", "");
  selectVfo(vfos.find((v) => v.name === want) || vfos[0]);
}

function renderVfoKeys() {
  const html = vfos.map((v) => `<button class="${cur && v.name === cur.name ? "on" : ""}" data-v="${v.name}">${v.name}</button>`).join("");
  if ($("vfoKeys")._html !== html) { $("vfoKeys")._html = html; $("vfoKeys").innerHTML = html; }
}
$("vfoKeys").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) selectVfo(vfos.find((v) => v.name === b.dataset.v));
});

function selectVfo(v) {
  if (!v || (cur && v.name === cur.name)) return;
  cur = v;
  ls.set("vfo", v.name);
  st = {};
  if (!$("mem").hidden) renderMem();
  row = { c: 0, span: 0 };
  clearWf();
  render();
  openEvents();
  if (player.on) player.start();
}

function nextVfo(dir) {
  if (vfos.length < 2 || !cur) return;
  const i = vfos.findIndex((v) => v.name === cur.name);
  selectVfo(vfos[(i + dir + vfos.length) % vfos.length]);
}

// ---------- events (status, meter, waterfall) ----------
function openEvents() {
  if (es) es.close();
  es = new EventSource(base() + "/api/m/events");
  es.addEventListener("status", (e) => {
    evBytes += e.data.length;
    Object.assign(st, JSON.parse(e.data));
    render();
  });
  es.addEventListener("meter", (e) => { evBytes += e.data.length; setMeter(JSON.parse(e.data).db); });
  es.addEventListener("wf", (e) => { evBytes += e.data.length; addRow(JSON.parse(e.data)); });
  es.onerror = () => { $("stTxt").textContent = "RECONNECTING"; };
  es.onopen = () => { showErr(""); $("stTxt").textContent = ""; };
}

// ---------- display ----------
let lastFreq = null;
function render() {
  renderVfoKeys();
  $("vfoFlag").textContent = cur ? `VFO-${cur.name}` : "VFO";
  $("vfoNote").textContent = cur ? cur.note || "" : "";
  const run = st.status === "running";
  const stTxt = $("stTxt");
  stTxt.textContent = st.status && !run ? st.status.toUpperCase() : st.out_of_band ? "OUT OF BAND" : "";
  stTxt.className = "m-st" + (st.error ? " bad" : "");
  if (st.tune_hz != null && $("freqIn").hidden && st.tune_hz !== lastFreq) {
    lastFreq = st.tune_hz;
    $("freq").innerHTML = freqHtml(st.tune_hz);
  }
  $("annMode").textContent = st.mode || "–";
  $("annBw").textContent = st.bandwidth ? fmtBw(st.bandwidth) : "";
  $("annBw").className = st.bandwidth ? "on" : "";
  $("annRate").textContent = st.m_rate ? `MP3 ${st.m_rate / 1000} kHz` : "";
  renderModes();
  renderSteps();
  const z = st.zoom || 1;
  $("zoomTxt").textContent = `${z >= 10 || z === Math.round(z) ? Math.round(z) : z.toFixed(1)}×`;
  if (st.squelch != null && !sqlDrag) {
    $("sql").value = st.squelch;
    $("sqlTxt").textContent = st.squelch <= SQL_OFF ? "OFF" : `${Math.round(st.squelch)} dB`;
  }
  const pw = pwrOf(st);                       // the FT-897 held by this VFO transmits: watts on the PWR scale
  if (pw != null) setPwr(pw);
  else if (st.smeter != null) setMeter(st.smeter);
  drawOverlay();
  mediaSession();
}

function renderModes() {
  const html = MODES.map((m) => `<button class="${m === st.mode ? "on" : ""}" data-m="${m}" title="${m}">${m === "FREEDV" ? "FDV" : m}</button>`).join("");   // FDV: one row of keys
  if ($("modes")._html !== html) { $("modes")._html = html; $("modes").innerHTML = html; }
}
$("modes").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) { st.mode = b.dataset.m; render(); send({ mode: b.dataset.m }); }
});

// ---------- S-meter: LED bar in the LCD and (tall windows) the amber needle ----------
$("sBar").innerHTML = Array.from({ length: SEGS }, (_, i) => `<i class="${i >= SEGS * S9_POS ? "r" : ""}"></i>`).join("");
const segEls = [...$("sBar").children];
const meterPos = (dbfs) => {
  const over = dbfs - S9_DBFS;
  return over <= 0 ? Math.max(0, (over + 54) / 54) * S9_POS : S9_POS + Math.min(over, 60) / 60 * (1 - S9_POS);
};
let segLit = -1;
function setMeter(dbfs) {
  const pos = meterPos(dbfs), over = dbfs - S9_DBFS;
  const n = Math.round(pos * SEGS);
  if (n !== segLit) { segLit = n; segEls.forEach((el, i) => el.classList.toggle("on", i < n)); }
  const sq = $("annSql");                     // squelch on: amber = closed, green = open (a signal is heard)
  sq.className = st.squelch != null && st.squelch > SQL_OFF ? (dbfs >= st.squelch ? "on" : "warn") : "";
  const t = $("sTxt");
  t.textContent = over <= 0 ? `S${Math.max(0, Math.round(9 + over / 6))}` : `S9+${Math.round(over)}`;
  t.className = over > 0 ? "over" : "";
  t.title = `${dbfs.toFixed(1)} dBFS`;
  needle(pos);
}

function setPwr(w) {
  const pos = pwrPos(w), n = Math.round(pos * SEGS);
  if (n !== segLit) { segLit = n; segEls.forEach((el, i) => el.classList.toggle("on", i < n)); }
  $("annSql").className = "";
  const t = $("sTxt");
  t.textContent = `${Math.round(w)} W`;
  t.className = "over";
  t.title = `PWR ${pwrText(w)} (PO ${st.rig_po ?? 0} / 15)`;
  needle(pos);
}

const needle = (() => {
  // the "Amber needle" face of the full page (meter arc centre below the face)
  const cx = 130, cy = 300, a = 24, r = 250, INK = "#1d1204", DARK_RED = "#8e1408";
  const fx = (v) => v.toFixed(1);
  const pt = (p, rr) => { const rad = (-a + p * 2 * a) * Math.PI / 180; return [cx + rr * Math.sin(rad), cy - rr * Math.cos(rad)]; };
  const path = (p0, p1, rr) => { const [x0, y0] = pt(p0, rr), [x1, y1] = pt(p1, rr); return `M${fx(x0)},${fx(y0)} A${rr},${rr} 0 0 1 ${fx(x1)},${fx(y1)}`; };
  let s = `<defs><radialGradient id="mface" cx=".5" cy=".55" r=".75"><stop offset="0" stop-color="#ffd27a"/>
    <stop offset=".65" stop-color="#eba53c"/><stop offset="1" stop-color="#a8660f"/></radialGradient></defs>
    <rect width="260" height="100" fill="url(#mface)"/>
    <path d="${path(0, S9_POS, r)}" stroke="${INK}" stroke-width="2.4" fill="none"/>
    <path d="${path(S9_POS, 1, r + 1)}" stroke="#a81c10" stroke-width="5" fill="none"/>`;
  for (let u = 0; u <= 9; u++) {
    const p = (u / 9) * S9_POS, major = u % 2 === 1;
    const [x0, y0] = pt(p, r + (major ? 8 : 5)), [x1, y1] = pt(p, r);
    s += `<line x1="${fx(x0)}" y1="${fx(y0)}" x2="${fx(x1)}" y2="${fx(y1)}" stroke="${INK}" stroke-width="${major ? 1.6 : 1}"/>`;
  }
  const labels = ["1", "3", "5", "7", "9", "20", "40", "60"].map((t, i) => [t, (2 * i + 1) / 15]);
  for (const [t, p] of labels) {
    const [tx, ty] = pt(p, r + 17);
    s += `<text x="${fx(tx)}" y="${fx(ty)}" fill="${p <= S9_POS ? INK : DARK_RED}">${p > S9_POS ? "+" + t : t}</text>`;
  }
  s += pwrArcSvg(pt, r - 4, INK);     // PWR scale (W) inside the S arc (pwrscale.js)
  s += `<text x="18" y="46" class="big" fill="${INK}">S</text>
    <g id="needle"><line x1="${cx}" y1="${cy}" x2="${cx}" y2="${cy - r - 7}" stroke="#120a02" stroke-width="1.8"/></g>
    <rect x="0" y="84" width="260" height="16" fill="#23170a"/><text x="130" y="92" class="hood" fill="#e6a540">SIGNAL</text>
    <rect x=".5" y=".5" width="259" height="99" rx="1" fill="none" stroke="#000"/>`;
  $("needleSvg").innerHTML = s;
  const g = $("needle");
  const ball = meterBallistics();             // meterball.js, as on the full page
  let at = 0, target = 0, anim = false;
  const step = (now) => {
    const moves = ball.step(target, (now - at) / 1000);
    at = now;
    g.setAttribute("transform", `rotate(${(-a + ball.pos * 2 * a).toFixed(2)} ${cx} ${cy})`);
    anim = moves && $("ameter").offsetParent !== null;
    if (anim) requestAnimationFrame(step);
  };
  return (pos) => {
    target = pos;
    if (!anim && $("ameter").offsetParent !== null) { anim = true; at = performance.now(); requestAnimationFrame(step); }
  };
})();

// ---------- spectrum + waterfall ----------
const wf = $("wf"), wctx = wf.getContext("2d");
const spec = $("spec"), sctx = spec.getContext("2d");
const ov = $("ov"), octx = ov.getContext("2d");
// the "Classic" scheme of the full page: noise almost black to dark blue, signals sharply yellow and red
const LUT = (() => {
  const stops = [[0, 0, 0, 10], [0.16, 4, 14, 70], [0.32, 18, 60, 190], [0.46, 40, 175, 240],
    [0.6, 250, 235, 60], [0.78, 255, 100, 20], [1, 255, 255, 255]];
  const p = new Uint8Array(256 * 3);
  for (let i = 0; i < 256; i++) {
    const t = i / 255;
    let k = 0;
    while (k < stops.length - 2 && t > stops[k + 1][0]) k++;
    const [t0, ...a] = stops[k], [t1, ...b] = stops[k + 1];
    const f = (t - t0) / (t1 - t0);
    for (let c = 0; c < 3; c++) p[i * 3 + c] = Math.round(a[c] + (b[c] - a[c]) * f);
  }
  return p;
})();
let floor = null;              // noise floor (byte units, 0.5 dB each), follows the rows
const RANGE = 64;              // 32 dB from the noise to the top of the colours
const SPEC_RANGE = 120;        // spectrum: 60 dB over its height
let line = null;               // the smoothed spectrum line

function clearWf() {
  wctx.fillStyle = "#020828";
  wctx.fillRect(0, 0, wf.width, wf.height);
  floor = null;
  line = null;
}

function addRow(d) {
  const bytes = Uint8Array.from(atob(d.row), (ch) => ch.charCodeAt(0));
  const n = bytes.length;
  if (wf.width !== n) { wf.width = n; clearWf(); }
  if (row.span && d.span !== row.span) clearWf();
  else if (row.span && d.c !== row.c) {
    // retuned: the old rows move with the frequency
    const dx = Math.round((row.c - d.c) / d.span * n);
    if (Math.abs(dx) >= n) clearWf();
    else if (dx) { wctx.drawImage(wf, dx, 0); wctx.fillStyle = "#020828"; wctx.fillRect(dx > 0 ? 0 : n + dx, 0, Math.abs(dx), wf.height); }
  }
  const moved = row.c !== d.c || row.span !== d.span;
  row = { c: d.c, span: d.span };
  const sorted = Array.from(bytes).sort((a, b) => a - b);
  const f = sorted[Math.floor(n * 0.5)];               // the median: the noise of the band
  floor = floor == null ? f : floor + (f - floor) * 0.1;
  wctx.drawImage(wf, 0, 1);
  const img = wctx.createImageData(n, 1);
  for (let i = 0; i < n; i++) {
    const v = Math.max(0, Math.min(255, Math.round((bytes[i] - floor + 6) / RANGE * 255))) * 3;
    img.data[i * 4] = LUT[v]; img.data[i * 4 + 1] = LUT[v + 1]; img.data[i * 4 + 2] = LUT[v + 2]; img.data[i * 4 + 3] = 255;
  }
  wctx.putImageData(img, 0, 0);
  if (!line || line.length !== n) line = Float32Array.from(bytes);
  else for (let i = 0; i < n; i++) line[i] += (bytes[i] - line[i]) * 0.45;
  drawSpectrum();
  if (moved) { drawAxis(); drawOverlay(); }
  $("spanTxt").textContent = fmtBw(Math.round(d.span));
}

function drawSpectrum() {
  const r = spec.getBoundingClientRect();
  const W = Math.round(r.width * devicePixelRatio), H = Math.round(r.height * devicePixelRatio);
  if (spec.width !== W || spec.height !== H) { spec.width = W; spec.height = H; }
  const g = sctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, "#0b0e13"); g.addColorStop(1, "#1a2028");
  sctx.fillStyle = g;
  sctx.fillRect(0, 0, W, H);
  sctx.strokeStyle = "rgba(255,255,255,.07)";        // grid: 10 dB lines and the axis ticks
  sctx.lineWidth = 1;
  sctx.beginPath();
  for (let k = 1; k < 6; k++) { const y = Math.round(H * k / 6) + 0.5; sctx.moveTo(0, y); sctx.lineTo(W, y); }
  for (const x of axisTicks()) { const px = Math.round(x * W) + 0.5; sctx.moveTo(px, 0); sctx.lineTo(px, H); }
  sctx.stroke();
  if (!line) return;
  const n = line.length;
  const y = (i) => H - Math.max(0, Math.min(1, (line[i] - floor + 16) / SPEC_RANGE)) * (H - 3) - 1.5;
  sctx.beginPath();
  for (let i = 0; i < n; i++) { const x = (i + 0.5) / n * W; i ? sctx.lineTo(x, y(i)) : sctx.moveTo(x, y(i)); }
  sctx.lineTo(W, H); sctx.lineTo(0, H); sctx.closePath();
  const fg = sctx.createLinearGradient(0, 0, 0, H);
  fg.addColorStop(0, "rgba(64,216,255,.28)"); fg.addColorStop(1, "rgba(64,216,255,.02)");
  sctx.fillStyle = fg;
  sctx.fill();
  sctx.beginPath();
  for (let i = 0; i < n; i++) { const x = (i + 0.5) / n * W; i ? sctx.lineTo(x, y(i)) : sctx.moveTo(x, y(i)); }
  sctx.strokeStyle = "#f4f7fa";
  sctx.lineWidth = 1.3 * devicePixelRatio;
  sctx.stroke();
}

/** The centre of the view: the tuned frequency. The tuning mark stays in the middle of the screen, the spectrum and
 *  waterfall (drawn around the centre of the rows, row.c) move under it: placeView() shifts both canvases. */
const viewC = () => {
  if (st.tune_hz == null || !row.span) return row.c;
  const v = viewFor(st.tune_hz);
  return v == null ? row.c : v;
};
/** Centre of the section for the tuned frequency hz: hz itself, but kept inside the received band (the server would
 *  retune the dongle for a section outside it, its DC spike onto the signal); null at zoom 1 (the whole band). */
function viewFor(hz) {
  const fs = st.sample_rate, c = st.center_hz, z = st.zoom || 1;
  if (!fs || c == null || z <= 1) return null;
  const half = fs / 2 * 0.97 - fs / z / 2;
  return Math.max(c - half, Math.min(c + half, hz));
}
let viewPx = null;
function placeView() {
  const px = row.span ? Math.round((row.c - viewC()) / row.span * $("wfBox").clientWidth) : 0;
  if (px === viewPx) return;
  viewPx = px;
  wf.style.transform = spec.style.transform = px ? `translateX(${px}px)` : "";
}

/** Tick positions (0..1) of round frequencies around the centre c: about one per 90 px. */
function axisTicks(c = row.c) {
  if (!row.span) return [];
  const w = spec.clientWidth || 300, want = Math.max(2, Math.floor(w / 90));
  const raw = row.span / want, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const stepHz = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const lo = c - row.span / 2, out = [];
  for (let f = Math.ceil(lo / stepHz) * stepHz; f < lo + row.span; f += stepHz) out.push((f - lo) / row.span);
  return out;
}
let axisKey = "";
function drawAxis() {
  const c = viewC(), lo = c - row.span / 2, key = `${c}|${row.span}|${spec.clientWidth}`;
  if (key === axisKey) return;
  axisKey = key;
  $("axis").innerHTML = axisTicks(c).filter((x) => x > 0.06 && x < 0.94)
    .map((x) => `<span style="left:${(x * 100).toFixed(2)}%">${fmtAxis(lo + x * row.span, row.span)}</span>`).join("");
}

function passband() {
  const f = st.tune_hz, bw = st.bandwidth || 3000;
  if (st.mode === "USB") return [f + 300, f + bw];
  if (st.mode === "LSB") return [f - bw, f - 300];
  return [f - bw / 2, f + bw / 2];
}

function drawOverlay() {
  const r = ov.getBoundingClientRect();
  const W = Math.round(r.width * devicePixelRatio), H = Math.round(r.height * devicePixelRatio);
  if (ov.width !== W || ov.height !== H) { ov.width = W; ov.height = H; }
  octx.clearRect(0, 0, W, H);
  placeView();
  if (row.span) drawAxis();
  if (!row.span || st.tune_hz == null) return;
  const x = (hz) => ((hz - (viewC() - row.span / 2)) / row.span) * W;   // the tuned frequency in the middle
  const [lo, hi] = passband();
  const x0 = x(lo), x1 = Math.max(x(hi), x0 + 2);
  const sh = spec.getBoundingClientRect().height * devicePixelRatio;
  octx.fillStyle = "rgba(255,181,71,.18)";             // the passband: amber over the spectrum, dashed edges below
  octx.fillRect(x0, 0, x1 - x0, sh);
  octx.fillStyle = "rgba(20,14,30,.35)";
  octx.fillRect(x0, sh, x1 - x0, H - sh);
  octx.strokeStyle = "rgba(255,181,71,.9)";
  octx.lineWidth = devicePixelRatio;
  octx.beginPath(); octx.moveTo(x0 + 0.5, 0); octx.lineTo(x0 + 0.5, sh); octx.moveTo(x1 - 0.5, 0); octx.lineTo(x1 - 0.5, sh); octx.stroke();
  octx.setLineDash([4 * devicePixelRatio, 3 * devicePixelRatio]);
  octx.beginPath(); octx.moveTo(x0 + 0.5, sh); octx.lineTo(x0 + 0.5, H); octx.moveTo(x1 - 0.5, sh); octx.lineTo(x1 - 0.5, H); octx.stroke();
  octx.setLineDash([]);
  octx.fillStyle = "#ff4b3e";
  octx.fillRect(Math.round(x(st.tune_hz)) - devicePixelRatio / 2, 0, devicePixelRatio * 1.5, H);
}

/** The waterfall takes the height left in the window: one row = 2 screen px (the history kept on a resize). */
function fitWf() {
  // 2 px a row, but at most 30 s of rows (8 a second): a tall window fills in 30 s with thicker rows
  const h = Math.max(40, Math.min(240, Math.round(wf.clientHeight / 2)));
  if (h !== wf.height) {
    const old = document.createElement("canvas");
    old.width = wf.width; old.height = wf.height;
    old.getContext("2d").drawImage(wf, 0, 0);
    wf.height = h;
    wctx.fillStyle = "#020828";
    wctx.fillRect(0, 0, wf.width, h);
    wctx.drawImage(old, 0, 0);
  }
  drawSpectrum();
  drawAxis();
  drawOverlay();
}
addEventListener("resize", fitWf);

// ---------- tuning ----------
const stepSet = () => (st.mode === "WFM" ? "wfm" : (st.tune_hz || 0) >= 30e6 ? "vhf" : "hf");
const STEP_SETS = { hf: STEPS_HF, vhf: STEPS_VHF, wfm: STEPS_WFM };
const stepHz = () => Number(ls.get("step_" + stepSet(), { hf: 1000, vhf: 12500, wfm: 100000 }[stepSet()]));

function renderSteps() {
  const cur_ = stepHz();
  const html = STEP_SETS[stepSet()].map((s) => `<button class="${s === cur_ ? "on" : ""}" data-s="${s}">${fmtStep(s)}</button>`).join("");
  if ($("steps")._html !== html) { $("steps")._html = html; $("steps").innerHTML = html; }
}
$("steps").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b) { ls.set("step_" + stepSet(), b.dataset.s); renderSteps(); }
});

function tune(hz, snap = true) {
  const s = stepHz();
  if (snap) hz = Math.round(hz / s) * s;
  hz = Math.max(0, Math.round(hz));
  st.tune_hz = hz;
  render();
  sendTune(hz);
}
let tuneTimer = null, tunePending = null;
function sendTune(hz) {                  // at most ~12 a second while dragging
  tunePending = hz;
  if (tuneTimer) return;
  const v = viewFor(hz);                 // the waterfall section centred on the mark (as dragging on the full page)
  send(v == null ? { tune_hz: hz } : { tune_hz: hz, view_hz: Math.round(v) });
  tunePending = null;
  tuneTimer = setTimeout(() => { tuneTimer = null; if (tunePending != null) sendTune(tunePending); }, 80);
}
$("dn").addEventListener("click", () => st.tune_hz != null && tune(st.tune_hz - stepHz()));
$("up").addEventListener("click", () => st.tune_hz != null && tune(st.tune_hz + stepHz()));
// ---------- memories: 8 per VFO in this browser (tap = go there; empty slot or STORE + tap = keep the frequency) ----------
const MEMS = 8;
let memStore = false;
const memKey = () => `mem_${cur ? cur.name : ""}`;
function memList() {
  try { const a = JSON.parse(ls.get(memKey(), "[]")); return Array.isArray(a) ? a : []; } catch (e) { return []; }
}
const fmtMem = (hz) => (hz / 1e6).toFixed(3);
function renderMem() {
  const a = memList();
  let html = "";
  for (let i = 0; i < MEMS; i++) {
    const m = a[i];
    const here = m && m.f === st.tune_hz && m.m === st.mode;
    html += m
      ? `<button data-i="${i}" class="${here ? "on cur" : ""}" title="M${i + 1}: ${fmtMem(m.f)} MHz ${m.m}"><b>${fmtMem(m.f)}</b><small>M${i + 1} · ${m.m}</small></button>`
      : `<button data-i="${i}" class="empty" title="M${i + 1}: empty, tap to keep the frequency"><b>—</b><small>M${i + 1}</small></button>`;
  }
  $("memSlots").innerHTML = html;
  $("mem").classList.toggle("store", memStore);
  $("memStore").classList.toggle("on", memStore);
  $("memHint").textContent = memStore ? "tap a slot to keep the frequency" : "tap to tune";
}
function memOpen(open) {
  $("mem").hidden = !open;
  $("memKey").classList.toggle("on", open);
  memStore = false;
  if (open) renderMem();
}
$("memKey").addEventListener("click", () => memOpen($("mem").hidden));
$("memClose").addEventListener("click", () => memOpen(false));
$("memStore").addEventListener("click", () => { memStore = !memStore; renderMem(); });
$("memSlots").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b || st.tune_hz == null) return;
  const i = Number(b.dataset.i), a = memList();
  if (memStore || !a[i]) {
    a[i] = { f: st.tune_hz, m: st.mode };
    for (let k = 0; k < MEMS; k++) a[k] = a[k] || null;
    ls.set(memKey(), JSON.stringify(a));
    memStore = false;
    renderMem();
    return;
  }
  const m = a[i];
  if (m.m && m.m !== st.mode) { st.mode = m.m; render(); await send({ mode: m.m }); }
  tune(m.f, false);
  memOpen(false);
});

$("zIn").addEventListener("click", () => zoom(1));
$("zOut").addEventListener("click", () => zoom(-1));
function zoom(dir) {
  const cur = st.zoom || 1;   // any zoom (the full page zooms smoothly): the next preset above / below it
  const z = dir > 0 ? ZOOMS.find((p) => p > cur * 1.001) : [...ZOOMS].reverse().find((p) => p < cur / 1.001);
  if (z) { st.zoom = z; render(); send({ zoom: z }); }
}

// the screen: tap = tune there, horizontal drag = pull the spectrum under the fixed mark (it follows the finger), wheel = steps
(() => {
  const box = $("wfBox");
  let p0 = null;
  box.addEventListener("pointerdown", (e) => {
    if (!row.span || st.tune_hz == null) return;
    p0 = { x: e.clientX, y: e.clientY, hz: st.tune_hz, drag: false, w: box.getBoundingClientRect().width, id: e.pointerId };
  });
  box.addEventListener("pointermove", (e) => {
    if (!p0 || e.pointerId !== p0.id) return;
    const dx = e.clientX - p0.x;
    if (!p0.drag && Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(e.clientY - p0.y)) {
      p0.drag = true;
      box.setPointerCapture(e.pointerId);
    }
    if (p0.drag) tune(p0.hz - dx / p0.w * row.span);
  });
  const end = (e) => {
    if (!p0 || e.pointerId !== p0.id) return;
    if (!p0.drag && e.type === "pointerup") {
      const r = box.getBoundingClientRect();
      tune(viewC() - row.span / 2 + (e.clientX - r.left) / r.width * row.span);
    }
    p0 = null;
  };
  box.addEventListener("pointerup", end);
  box.addEventListener("pointercancel", end);
  box.addEventListener("wheel", (e) => {
    if (st.tune_hz == null) return;
    e.preventDefault();
    tune(st.tune_hz + (e.deltaY < 0 ? stepHz() : -stepHz()));
  }, { passive: false });
})();

// the LCD: tap = type the frequency, swipe = next / previous VFO, wheel = steps
(() => {
  const lcd = $("lcd"), fr = $("freq"), inp = $("freqIn");
  let p0 = null;
  lcd.addEventListener("pointerdown", (e) => { if (e.target !== inp) p0 = { x: e.clientX, y: e.clientY }; });
  lcd.addEventListener("pointerup", (e) => {
    if (!p0) return;
    const dx = e.clientX - p0.x, dy = e.clientY - p0.y;
    p0 = null;
    if (Math.abs(dx) > 50 && Math.abs(dx) > 2 * Math.abs(dy)) { nextVfo(dx < 0 ? 1 : -1); return; }
    if (Math.abs(dx) < 8 && Math.abs(dy) < 8 && inp.hidden) {
      fr.hidden = true; inp.hidden = false; inp.value = ""; inp.focus();
    }
  });
  lcd.addEventListener("wheel", (e) => {
    if (st.tune_hz == null) return;
    e.preventDefault();
    tune(st.tune_hz + (e.deltaY < 0 ? stepHz() : -stepHz()));
  }, { passive: false });
  const done = (ok) => {
    if (inp.hidden) return;                 // Enter, then the blur of the hidden field
    inp.hidden = true; fr.hidden = false;
    lastFreq = null;
    if (ok) {
      const t = inp.value.trim().toLowerCase().replace(",", ".");
      const m = /^([0-9]*\.?[0-9]+)\s*([km]?)/.exec(t);
      if (m) {
        const v = parseFloat(m[1]);
        // no unit: below 2000 MHz, from 2000 on kHz (7074 = 7.074 MHz); "k" / "m" force the unit
        tune(m[2] === "k" ? v * 1e3 : m[2] === "m" ? v * 1e6 : v < 2000 ? v * 1e6 : v * 1e3, false);
        return;
      }
    }
    render();
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") done(true); else if (e.key === "Escape") done(false); });
  inp.addEventListener("blur", () => done(true));
})();

// squelch
let sqlDrag = false;
$("sql").addEventListener("input", () => {
  sqlDrag = true;
  const v = Number($("sql").value);
  $("sqlTxt").textContent = v <= SQL_OFF ? "OFF" : `${v} dB`;
});
$("sql").addEventListener("change", () => {
  sqlDrag = false;
  st.squelch = Number($("sql").value);
  send({ squelch: st.squelch, squelch_mode: st.mode });
});

// ---------- audio: one MP3 stream in an <audio> element, the same with the screen on and off ----------
// A phone plays an <audio> on like an internet radio with the screen off (Chrome on Android stops a fetch() stream
// there). 320 kbit/s, 32 kHz: the sound as it is, about 1 s late (Chrome needs a 32 kB block before it plays).
const player = {
  on: false, el: null, retry: null, tag: 0, base: null, err: "",

  start() {                                   // on the PLAY tap (a phone allows playing then), a VFO switch, a restart
    if (!cur) return;
    this.on = true;
    clearTimeout(this.retry);
    if (!this.el) {
      const m = (this.el = new Audio());      // one element: once played after a tap, it may play again later
      for (const ev of ["play", "playing", "pause", "waiting", "stalled", "error", "ended", "abort"]) {
        m.addEventListener(ev, () => plog(`mp3 ${ev}${ev === "error" && m.error ? " " + m.error.code : ""} t=${m.currentTime.toFixed(1)}`));
      }
    }
    const el = this.el, tag = ++this.tag;
    el.volume = volGain();
    el.onended = el.onerror = () => { if (this.tag === tag && this.on) this.later(); };
    this.base = null;                         // wall clock - currentTime when it began to play: the lag grows from it
    el.onplaying = () => { if (this.tag === tag && this.base == null) this.base = performance.now() / 1000 - el.currentTime; };
    el.src = `${base()}/api/m/mp3?t=${Date.now()}`;
    plog(`PLAY VFO-${cur.name}`);
    el.play().catch((e) => {
      if (this.tag === tag && e.name !== "AbortError") { this.err = `${e.name}: ${e.message}`; plog(`play() refused: ${e.name}`); }
    });
    renderPlay();
    mediaSession(true);
  },

  stop() {
    if (this.on) plog("STOP");
    this.on = false;
    this.tag++;
    clearTimeout(this.retry);
    const el = this.el;
    if (el) {
      el.onended = el.onerror = el.onplaying = null;
      el.pause();
      el.removeAttribute("src");
      el.load();
    }
    renderPlay();
    if (navigator.mediaSession) navigator.mediaSession.playbackState = "paused";
  },

  later() {                                   // the stream broke (VFO restarted, network): open it again
    clearTimeout(this.retry);
    this.retry = setTimeout(() => this.on && this.start(), 1500);
  },

  /** Seconds the stream fell behind since it began (stalls of the network or the phone: a live stream skips nothing). */
  lag() {
    const el = this.el;
    return el && this.base != null ? performance.now() / 1000 - el.currentTime - this.base : 0;
  },

  visible(v) {                                // back in view: behind or stopped meanwhile = opened again, near live
    if (!v || !this.on || !this.el) return;
    const lag = this.lag();
    plog(`in view: lag ${lag.toFixed(1)} s, paused=${this.el.paused}`);
    if (lag > 1 || this.el.paused) this.start();
  },
};
// in view: when the stream fell more than 1.5 s behind (a network stall), it is opened again near live
setInterval(() => {
  if (!player.on || document.hidden || !player.el) return;
  const lag = player.lag();
  if (lag > 1.5 || (player.el.paused && player.base != null)) {
    plog(`behind ${lag.toFixed(1)} s${player.el.paused ? " (paused)" : ""}: opened again`);
    player.start();
  }
}, 2000);


function renderPlay() {
  const b = $("play");
  b.classList.toggle("on", player.on);
  b.textContent = player.on ? "STOP" : "PLAY";
}
$("play").addEventListener("click", () => (player.on ? player.stop() : player.start()));

function volGain() { return (Number($("vol").value) / 100) ** 2; }
function setVol() {
  ls.set("vol", Number($("vol").value));
  if (player.el) player.el.volume = volGain();
}
$("vol").value = ls.get("vol", 80);
$("vol").addEventListener("input", setVol);
setVol();

/** The media notification / lock screen: VFO, frequency and mode; play / pause, next / previous = a step. */
let msKey = "";
function mediaSession(force) {
  const ms = navigator.mediaSession;
  if (!ms || !window.MediaMetadata || !player.on) return;
  ms.playbackState = "playing";
  const key = `${cur && cur.name}|${st.tune_hz}|${st.mode}`;
  if (key === msKey && !force) return;
  msKey = key;
  const f = st.tune_hz;
  ms.metadata = new MediaMetadata({
    title: f != null ? `${(f / 1e6).toFixed(f >= 30e6 ? 4 : 3)} MHz ${st.mode || ""}` : "RADIMCOM",
    artist: cur ? `RADIMCOM · VFO-${cur.name}${cur.note ? " · " + cur.note : ""}` : "RADIMCOM", album: "RADIMCOM mobile" });
  if (ms._set) return;
  ms._set = true;
  const act = (a, fn) => { try { ms.setActionHandler(a, fn); } catch (e) { /* not supported */ } };
  act("play", () => player.start());
  act("pause", () => player.stop());
  act("stop", () => player.stop());
  act("nexttrack", () => st.tune_hz != null && tune(st.tune_hz + stepHz()));
  act("previoustrack", () => st.tune_hz != null && tune(st.tune_hz - stepHz()));
}

// screen off / tab hidden: the spectrum, waterfall and meter are not needed, only the audio goes on (saves the data)
document.addEventListener("visibilitychange", () => {
  if (!cur) return;
  if (document.hidden) {
    if (es) { es.close(); es = null; }
  } else openEvents();
  player.visible(!document.hidden);
});

// data of this page: events counted, the audio from its rate (8 bits a sample)
let netAt = performance.now();
setInterval(() => {
  const now = performance.now();
  const kbps = evBytes * 8 / (now - netAt) + (player.on ? 320 : 0);   // the MP3: 320 kbit/s
  $("annRate").title = `This page receives about ${Math.round(kbps)} kbit/s`;
  evBytes = 0; netAt = now;
}, 2000);

renderPlay();
fitWf();
loadVfos();
