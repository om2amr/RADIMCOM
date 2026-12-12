// AF groups of the master column (layout B), stacked under TX CONTROL in the order they were opened; each closes with
// its red ×. When the column has no room for one more, it is not opened and a short note says so beside the key.
//   AF SETTINGS (right click on BPF): the passband as a small graph with sloped edges; dragging an edge (or the
//     mouse wheel over the graph) moves the nearer cutoff.
//   AF FFT (AFFT key of AUDIO): the audio spectrum of the active VFO, as the bubble over the passband label.
//   DNR (right click on DNR): algorithm, level 1–10 (click / wheel), the noise taken out now.
//   NTH (right click on NTH): EXP / AUTO / FAST / LIM, the expander's curve and three sliders (SENS, CUT, HOLD; locked
//     in AUTO), the mouse wheel over a slider steps it.
// Uses the globals of app.js (st, PASS, passHz, setPassHz, passWheelStep, wheelStep, send, store, recall, fitCanvas,
// fmtBw, audioAnalyser, actx, audioBubbleTop, drawPassMarks, bubbleIsMpx, pollMpx, mpxSpec, mpxFailed). Nothing runs
// while closed; AF FFT draws at 30 frames a second while open.
"use strict";

const AFS_FMIN = 20, AFS_FMAX = 15000;              // log axis: the whole range of HPF (20 Hz) and LPF (15 kHz)
const AFS_W = 140, AFS_H = 58, AFS_TOP = 8, AFS_BASE = 44, AFS_SLOPE = 7;   // graph (px); a sloped edge 7 px wide
const afsX = (hz) => Math.log(hz / AFS_FMIN) / Math.log(AFS_FMAX / AFS_FMIN) * AFS_W;
const afsHz = (x) => AFS_FMIN * Math.pow(AFS_FMAX / AFS_FMIN, Math.min(1, Math.max(0, x / AFS_W)));
/** A dragged cutoff on the grid of the wheel: 10 Hz under 100 Hz, 50 Hz under 1 kHz, then 100 Hz. */
const afsSnap = (hz) => { const s = hz < 100 ? 10 : hz < 1000 ? 50 : 100; return Math.round(hz / s) * s; };
const afsIsB = () => document.documentElement.dataset.layout === "b";

/** One AF group: its heading with the red × and its box. */
function afsGroup(id, title, html) {
  const gh = document.createElement("span");
  gh.className = "r-gh lb-txgh afs-gh";
  gh.innerHTML = `${title}<button class="afs-x" type="button" title="Close ${title}" aria-label="Close ${title}">×</button>`;
  const box = document.createElement("div");
  box.className = "afs afs-" + id;
  box.innerHTML = html;
  gh.querySelector(".afs-x").addEventListener("click", () => afsClose(id));
  return { gh, box };
}

// ---------- AF SETTINGS: HPF / LPF ----------
const AFS_TICKS = [100, 1000, 10000];
const afsPass = afsGroup("pass", "AF SETTINGS", `<div class="afs-name">HPF / LPF</div>
<svg class="afs-graph" viewBox="0 0 ${AFS_W} ${AFS_H}" aria-label="Audio passband: drag an edge to move HPF or LPF">
  ${AFS_TICKS.map((f) => `<line class="afs-tick" x1="${afsX(f)}" x2="${afsX(f)}" y1="${AFS_TOP - 4}" y2="${AFS_BASE + 3}"/>` +
    `<text class="afs-tl" x="${afsX(f)}" y="${AFS_H - 2}">${f >= 1000 ? f / 1000 + "k" : f}</text>`).join("")}
  <path class="afs-band"/><path class="afs-env"/>
  <line class="afs-edge" data-k="hpf"/><line class="afs-edge" data-k="lpf"/>
</svg>
<div class="afs-vals"><span data-k="hpf"></span><span data-k="lpf"></span></div>`);
const afsSvg = afsPass.box.querySelector("svg");

/** Draws every open AF group from the state (called by app.js renderPassKeys on every state change). */
function renderAfSet() {
  if (!st) return;
  for (const id of afsOrder) AFS_GROUPS[id].render();
}

/** AF SETTINGS: the passband. */
function renderAfPass() {
  if (!afsPass.box.isConnected || !st) return;
  const box = afsPass.box;
  const on = { hpf: !st.dab && !!st.hpf, lpf: !st.dab && !!st.lpf };
  const xl = afsX(passHz("hpf")), xh = afsX(passHz("lpf"));
  // the envelope: only its upper outline is drawn (no line along the bottom); the fill under it closes on the bottom
  const l = on.hpf ? `M${xl - AFS_SLOPE} ${AFS_BASE}L${xl} ${AFS_TOP}` : `M0 ${AFS_TOP}`;
  const r = on.lpf ? `L${xh} ${AFS_TOP}L${xh + AFS_SLOPE} ${AFS_BASE}` : `L${AFS_W} ${AFS_TOP}`;
  const fl = on.hpf ? "" : `M0 ${AFS_BASE}L0 ${AFS_TOP}`, fr = on.lpf ? "Z" : `L${AFS_W} ${AFS_BASE}Z`;
  afsSvg.querySelector(".afs-env").setAttribute("d", l + r);
  afsSvg.querySelector(".afs-band").setAttribute("d", (fl ? fl + (l.replace(/^M0 \S+/, "")) : l) + r + fr);
  for (const [k, x] of [["hpf", xl], ["lpf", xh]]) {
    const e = afsSvg.querySelector(`.afs-edge[data-k="${k}"]`);
    e.setAttribute("x1", x); e.setAttribute("x2", x);
    e.setAttribute("y1", AFS_TOP); e.setAttribute("y2", AFS_BASE);
    e.classList.toggle("off", !on[k]);
    const v = box.querySelector(`.afs-vals [data-k="${k}"]`);
    v.textContent = `${k.toUpperCase()} ${passHz(k)} Hz`;
    v.classList.toggle("off", !on[k]);
    v.title = `${k.toUpperCase()} ${on[k] ? "on" : "off"}: click = on / off (the BPF key switches both)`;
  }
  box.classList.toggle("dis", !!st.dab);
}

// a click on HPF … / LPF … under the graph: that side on / off
afsPass.box.querySelector(".afs-vals").addEventListener("click", (e) => {
  const v = e.target.closest("[data-k]");
  if (v && st && !st.dab) setPassOn(v.dataset.k, !st[v.dataset.k]);
});

// drag: the nearer edge follows the mouse (an edge that is off is switched on); sent at most every 80 ms
let afsDrag = null;
function afsPoint(e) { const r = afsSvg.getBoundingClientRect(); return (e.clientX - r.left) / r.width * AFS_W; }
function afsNearer(x) { return Math.abs(x - afsX(passHz("hpf"))) <= Math.abs(x - afsX(passHz("lpf"))) ? "hpf" : "lpf"; }
afsSvg.addEventListener("pointerdown", (e) => {
  if (!st || st.dab || e.button !== 0) return;
  const kind = afsNearer(afsPoint(e));
  if (!st[kind]) { st[kind] = true; send({ [kind]: true }); }
  afsDrag = { kind, t: 0, hz: null };
  afsSvg.setPointerCapture(e.pointerId);
  afsMove(e);
});
function afsMove(e) {
  if (!afsDrag) return;
  afsDrag.hz = afsSnap(afsHz(afsPoint(e)));
  const now = performance.now();
  if (now - afsDrag.t >= 80 && afsDrag.hz !== passHz(afsDrag.kind)) { afsDrag.t = now; setPassHz(afsDrag.kind, afsDrag.hz); }
}
afsSvg.addEventListener("pointermove", afsMove);
const afsEnd = () => {
  if (afsDrag && afsDrag.hz != null && afsDrag.hz !== passHz(afsDrag.kind)) setPassHz(afsDrag.kind, afsDrag.hz);
  afsDrag = null;
};
afsSvg.addEventListener("pointerup", afsEnd);
afsSvg.addEventListener("pointercancel", afsEnd);
afsSvg.addEventListener("wheel", (e) => {
  e.preventDefault();
  const dir = wheelStep(e);
  if (!st || st.dab || !dir) return;
  const kind = afsNearer(afsPoint(e));
  setPassHz(kind, passWheelStep(passHz(kind), dir > 0));
}, { passive: false });

// ---------- AF FFT: the audio spectrum (as the bubble over the passband label) ----------
const AFF_DB_MIN = -100, AFF_DB_MAX = -10, AFF_AXIS_H = 11, AFF_FRAME_MS = 33;
const afsFft = afsGroup("fft", "AF FFT", `<canvas class="afs-fft-cv"></canvas>`);
const afsFftCv = afsFft.box.querySelector("canvas");
let afsFftRaf = 0, afsFftAt = 0, afsFftBuf = null;
function afsFftDraw(t) {
  afsFftRaf = requestAnimationFrame(afsFftDraw);
  if (t - afsFftAt < AFF_FRAME_MS || !st) return;
  afsFftAt = t;
  const [ctx, w, h] = fitCanvas(afsFftCv);
  const ph = h - AFF_AXIS_H, top = audioBubbleTop();
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = "rgba(255,255,255,.1)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 1; i < 4; i++) { const x = Math.round(w * i / 4) + 0.5; ctx.moveTo(x, 0); ctx.lineTo(x, ph); }
  ctx.stroke();
  ctx.font = "600 8px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "#9aa4b0";
  for (const [align, x, txt] of [["left", 1, "0"], ["center", w / 2, fmtBw(Math.round(top / 2))], ["right", w - 1, fmtBw(Math.round(top))]]) {
    ctx.textAlign = align;
    ctx.fillText(txt, x, ph + AFF_AXIS_H / 2 + 1);
  }
  let buf = null, binHz = 0;
  const tx = st.tx_mod != null;           // this VFO sends audio to the radio: its spectrum from the server (txaudio.py)
  if (!tx) afsTxSpec = null;              // the next TX starts without the old one
  if (tx) {
    afsTxPoll(t);
    if (afsTxSpec) ({ db: buf, bin_hz: binHz } = afsTxSpec);
  } else if (bubbleIsMpx()) {
    pollMpx();
    if (mpxSpec) ({ db: buf, binHz } = mpxSpec);
  } else if (audioAnalyser && actx.state === "running") {
    const bins = audioAnalyser.frequencyBinCount;
    if (!afsFftBuf || afsFftBuf.length !== bins) afsFftBuf = new Float32Array(bins);
    buf = afsFftBuf;
    binHz = actx.sampleRate / audioAnalyser.fftSize;
    audioAnalyser.getFloatFrequencyData(buf);
  }
  const note = tx ? (buf ? "" : "TX") : bubbleIsMpx() ? (mpxFailed ? "no MPX data" : "") : buf ? "" : "click to start audio";
  if (note) {
    ctx.textAlign = "center";
    ctx.fillStyle = "#8b95a3";
    ctx.fillText(note, w / 2, ph / 2);
    return;
  }
  if (!buf) return;
  const n = buf.length, step = top / w / binHz;
  ctx.beginPath();
  ctx.moveTo(0, ph);
  for (let x = 0; x < w; x++) {
    const fb = x * step, i0 = Math.min(Math.floor(fb), n - 1);
    let v;
    if (step <= 1) v = buf[i0] + (buf[Math.min(i0 + 1, n - 1)] - buf[i0]) * (fb - i0);
    else { v = -Infinity; for (let i = i0; i < fb + step && i < n; i++) v = Math.max(v, buf[i]); }
    const k = Number.isFinite(v) ? Math.min(1, Math.max(0, (v - AFF_DB_MIN) / (AFF_DB_MAX - AFF_DB_MIN))) : 0;
    ctx.lineTo(x, ph * (1 - k));
  }
  ctx.lineTo(w, ph);
  ctx.closePath();
  // RX: the colour of the AUDIO keys (#ff8a65, afset.css); TX: the red of TX, its label in the corner
  ctx.fillStyle = tx ? "rgba(255,75,60,.22)" : "rgba(255,138,101,.2)";
  ctx.fill();
  ctx.strokeStyle = tx ? "#ff4b3c" : "#ff8a65";
  ctx.stroke();
  if (tx) {
    ctx.textAlign = "left";
    ctx.fillStyle = "#ff4b3c";
    ctx.fillText("TX", 3, 7);
  } else if (!st.dab) drawPassMarks(ctx, w, ph, top);   // what HPF / LPF cut off, darkened
}

// TX: the spectrum of the audio to the radio, asked ~10 times a second while the AF FFT is drawn in TX (nothing else)
let afsTxSpec = null, afsTxAt = 0, afsTxBusy = false;
function afsTxPoll(t) {
  if (afsTxBusy || t - afsTxAt < 100) return;
  afsTxBusy = true;
  afsTxAt = t;
  fetch(vbase + "/api/txfft").then((r) => r.json()).then((d) => { afsTxSpec = d && d.db ? d : null; })
    .catch(() => { afsTxSpec = null; }).finally(() => { afsTxBusy = false; });
}

// ---------- DNR: algorithm, level 1–10, the noise taken out now ----------
const AFS_DNR_MAX_DB = 30;                                  // the meter's full scale (level 10 lowers by at most 30 dB)
const afsNrMode = () => ["AM", "LSB", "USB", "CW"].includes(st.mode);   // DNR and NTH: as their keys (app.js alcMode)
const afsDnr = afsGroup("dnr", "DNR", `<div class="afs-tgs afs-tgs2">
  <button type="button" data-algo="wiener" title="WIENER: minimum statistics (the DNR of RADIMCOM)">WIENER</button>
  <button type="button" data-algo="nr4" title="NR4: follows a changing noise faster (after libspecbleach, as Thetis NR4)">NR4</button></div>
<div class="afs-line"><span>LEVEL</span><b class="afs-dnr-lv"></b></div>
<div class="afs-steps" title="Click = level 1 (gentle) … 10 (strong); mouse wheel = level">${Array.from({ length: 10 }, (_, i) => `<i data-lv="${i + 1}"></i>`).join("")}</div>
<div class="afs-line"><span>NOISE</span><div class="afs-bar"><i></i></div><b class="afs-dnr-db"></b></div>`);
function renderAfDnr() {
  const box = afsDnr.box, on = !!st.dnr && afsNrMode(), lv = st.dnr_level ?? DNR_DEF;
  for (const b of box.querySelectorAll("[data-algo]")) b.classList.toggle("on", b.dataset.algo === (st.dnr_algo || "wiener"));
  box.querySelector(".afs-dnr-lv").textContent = lv;
  for (const s of box.querySelectorAll("[data-lv]")) s.classList.toggle("on", Number(s.dataset.lv) <= lv);
  const db = on ? st.dnr_reduction_db || 0 : 0;
  box.querySelector(".afs-bar > i").style.width = `${Math.min(100, db / AFS_DNR_MAX_DB * 100)}%`;
  box.querySelector(".afs-dnr-db").textContent = !st.dnr ? "off" : !afsNrMode() ? "—" : `−${db.toFixed(0)} dB`;
  box.classList.toggle("idle", !on);
}
afsDnr.box.addEventListener("click", (e) => {
  if (!st) return;
  const a = e.target.closest("[data-algo]"), s = e.target.closest("[data-lv]");
  if (a) { st.dnr_algo = a.dataset.algo; renderDnrKey(); send({ dnr_algo: st.dnr_algo }); renderAfDnr(); }
  if (s) { setDnrLevel(Number(s.dataset.lv)); renderAfDnr(); }
});
afsDnr.box.querySelector(".afs-steps").addEventListener("wheel", (e) => {
  e.preventDefault();
  const dir = wheelStep(e);
  if (st && dir) { setDnrLevel((st.dnr_level ?? DNR_DEF) + dir); renderAfDnr(); }
}, { passive: false });

// ---------- NTH: EXP / AUTO / FAST / LIM and the expander's curve ----------
// The curve (a picture of what the three sliders do): input level (noise … speech) against the output. Above the knee
// the audio passes 1:1, below it is turned down by CUT. The knee stands for SENS (1: only a loud voice opens it … 10:
// also a weak one). The sliders below set the values; in AUTO they are locked and show what AUTO uses now.
const NTH_X0 = 4, NTH_X1 = 136, NTH_Y0 = 4, NTH_Y1 = 48, NTH_H = 58;
const nthX = (d) => NTH_X0 + (d + 60) / 60 * (NTH_X1 - NTH_X0);                  // input dB (−60 … 0) → x
const nthY = (d) => NTH_Y1 - (d + 60) / 60 * (NTH_Y1 - NTH_Y0);                  // output dB → y
const nthKnee = (sens) => -18 - (sens - 1) / 9 * 32;                             // sens 1 → −18 dB … 10 → −50 dB
const NTH_TGS = [["dyn_exp", "EXP", true, "EXP – expander: the noise between words turned down"],
  ["dyn_exp_auto", "AUTO", true, "AUTO – the expander sets itself (sensitivity, depth, hold)"],
  ["dyn_exp_fast", "FAST", false, "FAST – for weak signals: opens sooner, does not drop in a word"],
  ["dyn_lim", "LIM", true, "LIM – soft limiter"]];
const nthOn = (k, def) => (def ? st[k] !== false : !!st[k]);
// The three values as sliders with their name and unit (the hold on a log scale: fine at short times). In AUTO they are
// locked and show what AUTO uses now; the sentence under them says in words what the values do.
const NTH_SLIDERS = [
  ["dyn_exp_sens", "SENS", 1, 10, "Sensitivity 1–10: how weak a voice still opens the expander (1 = only a loud voice, 10 = a weak one too)"],
  ["dyn_exp_db", "CUT", 3, 30, "Cut (dB): how much the noise between words is turned down"],
  ["dyn_exp_hold_ms", "HOLD", 0, 100, "Hold (ms): how long the expander stays open after the voice stops, so the ends of words are not cut"]];
const NTH_HOLD = [20, 1000];
const nthHoldMs = (p) => {                          // slider 0…100 → ms, snapped like the wheel did (10 ms under 200, else 50)
  const ms = NTH_HOLD[0] * Math.pow(NTH_HOLD[1] / NTH_HOLD[0], p / 100), s = ms < 200 ? 10 : 50;
  return Math.min(NTH_HOLD[1], Math.max(NTH_HOLD[0], Math.round(ms / s) * s));
};
const nthHoldPos = (ms) => Math.log(Math.max(NTH_HOLD[0], ms) / NTH_HOLD[0]) / Math.log(NTH_HOLD[1] / NTH_HOLD[0]) * 100;
const afsNth = afsGroup("nth", "NTH", `<div class="afs-tgs afs-tgs4">${NTH_TGS.map(([k, t, , tip]) =>
  `<button type="button" data-t="${k}" title="${tip}">${t}</button>`).join("")}</div>
<svg class="afs-nth" viewBox="0 0 140 ${NTH_H}" aria-label="Expander curve: the input level (noise … speech) against the output; the sliders below set it">
  <defs><clipPath id="afsNthClip"><rect x="${NTH_X0}" y="${NTH_Y0 - 2}" width="${NTH_X1 - NTH_X0}" height="${NTH_Y1 - NTH_Y0 + 2}"/></clipPath></defs>
  <path class="afs-ref" d="M${nthX(-60)} ${nthY(-60)}L${nthX(0)} ${nthY(0)}"/>
  <path class="afs-env" clip-path="url(#afsNthClip)"/>
  <circle class="afs-knob" r="3.2"/>
  <text class="afs-tl afs-tl-l" x="${NTH_X0}" y="${NTH_H - 2}">noise</text>
  <text class="afs-tl afs-tl-r" x="${NTH_X1}" y="${NTH_H - 2}">speech</text>
</svg>
${NTH_SLIDERS.map(([k, name, lo, hi, tip]) => `<div class="afs-sl" data-v="${k}" title="${tip}"><span>${name}</span>` +
  `<input type="range" min="${lo}" max="${hi}" step="1" aria-label="${tip}"><b></b></div>`).join("")}
<div class="afs-cap"></div>
<div class="afs-line afs-now"><span>SNR</span><b class="afs-nth-snr"></b></div>`);
const nthSvg = afsNth.box.querySelector("svg");
const NTH_LIM = { dyn_exp_db: [3, 30, 12], dyn_exp_sens: [1, 10, 5], dyn_exp_hold_ms: [20, 1000, 100] };
/** The values the curve shows: AUTO's live ones, else the manual ones. */
function nthVals() {
  const ei = st.dyn_exp_info, auto = st.dyn_exp_auto !== false;
  if (auto && ei) return { auto, depth: Math.round(ei.depth_db), sens: ei.sens, hold: ei.hold_ms };
  return { auto, depth: st.dyn_exp_db ?? 12, sens: st.dyn_exp_sens ?? 5, hold: st.dyn_exp_hold_ms ?? 100 };
}
function renderAfNth() {
  const box = afsNth.box, mode = afsNrMode(), exp = st.dyn_exp !== false, v = nthVals();
  for (const b of box.querySelectorAll("[data-t]")) {
    const [k, , def] = NTH_TGS.find((t) => t[0] === b.dataset.t);
    b.classList.toggle("on", nthOn(k, def));
    b.disabled = (k === "dyn_exp_auto" || k === "dyn_exp_fast") && !exp;   // AUTO and FAST only set the expander
  }
  const t = nthKnee(v.sens), y = t - v.depth;
  nthSvg.querySelector(".afs-env").setAttribute("d", exp
    ? `M${nthX(-60)} ${nthY(-60 - v.depth)}L${nthX(t)} ${nthY(y)}L${nthX(t)} ${nthY(t)}L${nthX(0)} ${nthY(0)}`
    : `M${nthX(-60)} ${nthY(-60)}L${nthX(0)} ${nthY(0)}`);
  const k = nthSvg.querySelector(".afs-knob");
  k.setAttribute("cx", nthX(t)); k.setAttribute("cy", nthY(Math.max(-60, y)));
  k.style.display = exp ? "" : "none";
  const fixed = !exp || v.auto;
  box.classList.toggle("auto", fixed);
  const vals = { dyn_exp_sens: [v.sens, `${v.sens}`], dyn_exp_db: [v.depth, `${v.depth} dB`],
    dyn_exp_hold_ms: [nthHoldPos(v.hold), `${v.hold} ms`] };
  for (const row of box.querySelectorAll(".afs-sl")) {
    const [pos, text] = vals[row.dataset.v], inp = row.querySelector("input");
    inp.disabled = fixed;
    if (document.activeElement !== inp && Number(inp.value) !== Math.round(pos)) inp.value = Math.round(pos);   // not under the finger
    row.querySelector("b").textContent = text;
    row.classList.toggle("locked", fixed);
  }
  box.querySelector(".afs-cap").textContent = !exp ? "EXP is off: the noise between words is not turned down."
    : `Noise between words turned down ${v.depth} dB; stays open ${v.hold} ms after the voice stops.`;
  const ei = st.dyn_exp_info;
  box.querySelector(".afs-nth-snr").textContent = !st.dyn ? "NTH off" : !mode ? "—"
    : `${ei && ei.snr_db != null ? Math.round(ei.snr_db) + " dB" : "…"}${exp && v.auto ? " · AUTO" : ""}`;
  box.classList.toggle("idle", !st.dyn || !mode);
}
afsNth.box.querySelector(".afs-tgs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-t]");
  if (!b || !st || b.disabled) return;
  const [k, , def] = NTH_TGS.find((t) => t[0] === b.dataset.t);
  st[k] = !nthOn(k, def);
  send({ [k]: st[k] });
  renderAfNth();
});
/** A manual value of the expander, within its limits (only with EXP on and AUTO off). */
function nthSet(key, v) {
  const [lo, hi] = NTH_LIM[key];
  v = Math.min(hi, Math.max(lo, Math.round(v)));
  if (st[key] === v) return;
  st[key] = v;
  send({ [key]: v });
  renderAfNth();
}
// the sliders (and the mouse wheel over a row); locked in AUTO and with EXP off
for (const row of afsNth.box.querySelectorAll(".afs-sl")) {
  const key = row.dataset.v, inp = row.querySelector("input");
  const val = () => (key === "dyn_exp_hold_ms" ? nthHoldMs(Number(inp.value)) : Number(inp.value));
  inp.addEventListener("input", () => { if (st && !inp.disabled) nthSet(key, val()); });
  row.addEventListener("wheel", (e) => {
    e.preventDefault();
    const dir = wheelStep(e);
    if (!st || !dir || inp.disabled) return;
    const cur = st[key] ?? NTH_LIM[key][2];
    const step = key === "dyn_exp_hold_ms" ? (cur + (dir > 0 ? 0 : -1) < 200 ? 10 : 50) : 1;
    nthSet(key, cur + dir * step);
  }, { passive: false });
}

// ---------- the stack under TX CONTROL ----------
const AFS_GROUPS = {
  pass: { g: afsPass, key: "bpfKey", render: renderAfPass, start: renderAfPass, stop: () => {} },
  fft: { g: afsFft, key: "afftKey", render: () => {},
    start: () => { cancelAnimationFrame(afsFftRaf); afsFftRaf = requestAnimationFrame(afsFftDraw); },
    stop: () => cancelAnimationFrame(afsFftRaf) },
  dnr: { g: afsDnr, key: "dnrKey", render: renderAfDnr, start: renderAfDnr, stop: () => {} },
  nth: { g: afsNth, key: "dynKey", render: renderAfNth, start: renderAfNth, stop: () => {} },
};
let afsOrder = [];   // open groups, top to bottom (the order they were opened)
const afsStore = () => store("afsetOrder", afsOrder.join(","));
function afsKeys() { $("afftKey").classList.toggle("on", afsOrder.includes("fft")); }

/** Lowest bottom of the master column's content against its inner bottom: is there room for `extra` more px? */
function afsFits() {
  const m = document.querySelector(".rig > .r-master");
  if (!m) return false;
  const limit = m.getBoundingClientRect().bottom - parseFloat(getComputedStyle(m).paddingBottom || 0);
  let bottom = 0;
  for (const k of m.children) bottom = Math.max(bottom, k.getBoundingClientRect().bottom);
  return bottom <= limit + 0.5;
}

/** Opens a group under the last open one (under PTT when none). False when the column has no room for it. */
function afsOpen(id, keep) {
  if (afsOrder.includes(id)) return true;
  if (!afsIsB() || !$("pttKey").parentElement.classList.contains("vol")) return false;
  const { g, start } = AFS_GROUPS[id];
  const last = afsOrder.length ? AFS_GROUPS[afsOrder[afsOrder.length - 1]].g.box : $("pttKey");
  last.after(g.gh, g.box);
  if (!afsFits()) { g.gh.remove(); g.box.remove(); return false; }
  afsOrder.push(id);
  if (!keep) afsStore();
  afsKeys();
  start();
  return true;
}
function afsClose(id, keep) {
  const { g, stop } = AFS_GROUPS[id];
  stop();
  g.gh.remove(); g.box.remove();
  afsOrder = afsOrder.filter((x) => x !== id);
  if (!keep) afsStore();
  afsKeys();
}

/** A short red note beside the key: no room left in the column. */
let afsNoteT = 0;
function afsNoRoom(key) {
  let n = $("afsNote");
  if (!n) { n = document.createElement("div"); n.id = "afsNote"; n.className = "afs-note"; document.body.append(n); }
  n.textContent = "No room under TX CONTROL: close an AF group (×) first";
  const r = key.getBoundingClientRect();
  n.style.left = `${Math.round(r.left)}px`;
  n.style.top = `${Math.round(r.bottom + 4)}px`;
  n.hidden = false;
  clearTimeout(afsNoteT);
  afsNoteT = setTimeout(() => { n.hidden = true; }, 3000);
}

// right click on BPF: AF SETTINGS; the AFFT key: AF FFT on / off
for (const [k, id] of [["bpfKey", "pass"], ["dnrKey", "dnr"], ["dynKey", "nth"]]) {
  $(k).addEventListener("contextmenu", (e) => {
    if (!afsIsB()) return;
    e.preventDefault();
    if (!afsOpen(id)) afsNoRoom($(k));
  });
}
$("afftKey").addEventListener("click", () => {
  if (afsOrder.includes("fft")) afsClose("fft");
  else if (!afsOpen("fft")) afsNoRoom($("afftKey"));
});

// the layout: in A there is no column, all close (and come back with B, in the same order)
function afsRestore() {
  for (const id of [...afsOrder].reverse()) afsClose(id, true);
  if (!afsIsB()) return;
  for (const id of (recall("afsetOrder") || "").split(",")) if (AFS_GROUPS[id]) afsOpen(id, true);
}
new MutationObserver(afsRestore).observe(document.documentElement, { attributes: true, attributeFilter: ["data-layout"] });
// first after the page has loaded and laid out (the column is scaled late); once more a little later if a stored
// group did not fit yet
function afsFirstRestore() {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    afsRestore();
    const want = (recall("afsetOrder") || "").split(",").filter((id) => AFS_GROUPS[id]);
    if (afsIsB() && afsOrder.length < want.length) setTimeout(afsRestore, 1500);
  }));
}
if (document.readyState === "complete") afsFirstRestore(); else window.addEventListener("load", afsFirstRestore, { once: true });
