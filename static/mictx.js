// ---------- MIC key (TX group): the page's microphone transmitted by the FT-897 through its DATA input (mictx.py) ----------
// Loaded after app.js and uses its globals ($, vbase, escHtml, adError, passLabelBox, fitCanvas, fmtBw,
// AB_AXIS_H). app.js calls micTxStatus(s) with every status of the active VFO and micTxPtt(v, on) from pttDown / pttUp;
// rig.js calls micTxSetLoad() when SETTINGS › FT-897 opens.
// MIC armed: the server switches the radio to DIG (USB, LSB) or PKT (FM) and this page opens the microphone (echo
// cancelling, noise suppression and auto gain off) at the server's in_rate. While PTT is held the samples go to the VFO
// holding the radio in ~50 ms blocks, one request at a time; each answer carries the spectrum of the processed voice,
// drawn in a bubble under the passband label.
// The microphone works only on localhost or HTTPS (a browser rule): from another PC the page is opened on the HTTPS
// port (port + 1000, tlsserve.py).

let micTx = null;          // "mictx" of the last status (null: the active VFO does not hold the radio)
let micCap = null;         // {ctx, stream, node, rate}: the open microphone while armed
let micOpening = false;
// MIC is armed for the whole station, but only the page whose MIC key armed it opens the microphone (kept per tab
// across a reload). Another page (a second window, a phone, a page whose microphone fails) must not disarm it.
const MIC_MINE_KEY = "micTxMine";
let micMine = sessionStorage.getItem(MIC_MINE_KEY) === "1";
function micSetMine(on) {
  micMine = !!on;
  if (micMine) sessionStorage.setItem(MIC_MINE_KEY, "1"); else sessionStorage.removeItem(MIC_MINE_KEY);
}
let micSend = null;        // {v, q, n, busy, meter, err, disp} while PTT is held
let micRaf = 0;
const MIC_BLOCK_S = 0.05, MIC_QUEUE_MAX_S = 0.5;
const MIC_DB_MIN = -90, MIC_DB_MAX = 0;
// the AudioWorklet: hands the microphone's samples to the page in blocks of 512
const MIC_WORKLET_URL = URL.createObjectURL(new Blob([`
class MicTap extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(512); this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = ch[i];
      if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice(0)); this.n = 0; }
    }
    return true;
  }
}
registerProcessor("mic-tap", MicTap);`], { type: "application/javascript" }));

async function micApi(base, path, body) {
  const r = await fetch(base + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

function micTxStatus(s) {
  micTx = s.mictx || null;
  const k = $("micKey");
  if (!k) return;
  const armed = !!(micTx && micTx.armed);
  if (!armed && micMine) micSetMine(false);
  k.classList.toggle("on", armed);
  k.classList.toggle("idle", !micTx);
  k.setAttribute("aria-pressed", armed ? "true" : "false");
  k.title = !micTx ? "MIC: transmit the microphone through the FT-897 (select the VFO it follows, SETTINGS › FT-897)"
    : armed && !micMine && !micTx.tune_armed ? "MIC armed by another RADIMCOM page: its microphone is transmitted; click to disarm"
    : armed ? `MIC armed: PTT / SPACE transmits this page's microphone (USB, LSB and FREEDV as DIG, FM as PKT)${micTx.sub ? ` — FM with ${micTx.sub} (TSQ-C / TSQ-D)` : ""}; click to disarm${micTx.tone ? `\n!!! ${micTx.two ? "2-TONE" : "TONE"} is lit in SETTINGS › FT-897 › TX LEVEL: PTT sends the tone, not the voice` : ""}`
    : "MIC: click to arm — the radio goes to DIG (USB, LSB, FREEDV) or PKT (FM) and PTT / SPACE transmits this page's microphone";
  micToneKeys();
  tuneAu = s.tx_auto || null;
  tuneSwr = !!s.rig_high_swr;
  tuneRender();
  tuneDone(tuneAu);
  if (micSend && micSend.test) return;         // TEST holds the microphone (SETTINGS)
  if (armed && micCap && micCap.rate !== micTx.in_rate) micClose();
  if (armed && micMine && !micCap && !micTx.tune_armed) micOpen(micTx.in_rate);   // armed by TUNE: no microphone
  if ((!armed || !micMine) && micCap) micClose();
}

/** clicked: opened by this page's MIC key; only then a failure disarms MIC (a restore after a reload or TEST does not). */
async function micOpen(rate, clicked = false) {
  if (micCap || micOpening || !rate) return;
  micOpening = true;
  try {
    if (!window.isSecureContext || !navigator.mediaDevices) {
      // the same page over HTTPS: port + 1000 (tlsserve.HTTPS_PORT_OFFSET)
      const hp = Number(location.port || 80) + 1000;
      throw new Error(`the browser gives the microphone only on localhost or HTTPS: open https://${location.hostname}:${hp}${location.pathname}`);
    }
    const dev = recall(MIC_DEV_KEY) || "";
    const audio = { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false };
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: dev ? { ...audio, deviceId: { exact: dev } } : audio });
    } catch (e) {
      if (!dev || e.name !== "OverconstrainedError" && e.name !== "NotFoundError") throw e;
      adError("MIC: the chosen microphone is not connected, the browser's default is used");
      stream = await navigator.mediaDevices.getUserMedia({ audio });
    }
    micDevList();                              // now with the names (allowed)
    const ctx = new AudioContext({ sampleRate: rate });
    await ctx.audioWorklet.addModule(MIC_WORKLET_URL);
    const node = new AudioWorkletNode(ctx, "mic-tap");
    node.port.onmessage = (e) => micBlock(e.data);
    const mute = ctx.createGain();
    mute.gain.value = 0;                       // the node is pulled by the graph; nothing is heard
    ctx.createMediaStreamSource(stream).connect(node);
    node.connect(mute).connect(ctx.destination);
    micCap = { ctx, stream, node, rate };
    // the microphone's name: the server takes its EQ (MIC CHECK, static/miccheck.js)
    const tr = stream.getAudioTracks()[0];
    micCap.name = (tr && tr.label) || "";
    micApi(vbase, "/api/mictx", { mic: micCap.name }).catch(() => {});
  } catch (e) {
    adError(`MIC: ${e.message}`);
    if (clicked) micArm(false);                // the radio goes back to the VFO's own mode
  } finally { micOpening = false; }
}

/** The microphone open (opening it, or waiting up to 3 s for an opening already under way): true when it is. */
async function micEnsureOpen() {
  if (!micCap && !micOpening) await micOpen(micTx.in_rate);
  for (let i = 0; !micCap && micOpening && i < 60; i++) await new Promise((r) => setTimeout(r, 50));
  return !!micCap;
}

function micClose() {
  const c = micCap;
  micCap = null;
  if (!c) return;
  for (const t of c.stream ? c.stream.getTracks() : []) t.stop();
  if (c.ctx && c.ctx.close) c.ctx.close();
}

async function micArm(on) {
  try {
    const d = await micApi(vbase, "/api/mictx", { arm: on });
    micSetMine(on);
    if (on) micOpen(d.in_rate, true);          // still inside the click: the browser lets the microphone start
  } catch (e) { adError(`MIC: ${e.message}`); }
}

/** PTT pressed / released (app.js): the microphone's samples go to the VFO v while it is held. */
function micTxPtt(v, on) {
  if (on) {
    if (!micTx || !micTx.armed) return;
    if (!micCap) {
      // no microphone on this page (MIC armed by another page, or not reopened after a reload / a new card): the radio
      // would send a bare carrier. The page pressing PTT is the one spoken into: its microphone opens now; if it cannot,
      // PTT is released
      if (micTx.tune || micTx.tune_armed) return;      // TUNE: the server makes the tone, no microphone
      micSetMine(true);
      micEnsureOpen().then((ok) => {
        if (!ptt || ptt.v !== v) return;               // released meanwhile
        if (ok) { if (!micSend) micTxPtt(v, true); return; }
        pttUp();
        adError("MIC: no microphone on this page, PTT released (nothing would be transmitted)");
      });
      return;
    }
    if (micSend && micSend.test) micTestStop(true);
    micCap.ctx.resume();
    micSend = { v, rate: micCap.rate, q: [], n: 0, busy: false, meter: null, err: "", disp: null };
    $("micBubble").hidden = false;
    micRaf = requestAnimationFrame(micDraw);
  } else if (micSend) {
    fetch(micSend.v.base + "/api/mictx/stop", { method: "POST" }).catch(() => {});
    micSend = null;
    cancelAnimationFrame(micRaf);
    $("micBubble").hidden = true;
  }
}

function micBlock(x) {
  const s = micSend;
  if (!s) return;
  s.q.push(x);
  s.n += x.length;
  while (s.n > MIC_QUEUE_MAX_S * s.rate) s.n -= s.q.shift().length;   // the server is slow: the oldest go
  if (!s.busy && s.n >= MIC_BLOCK_S * s.rate) micFlush(s);
}

async function micFlush(s) {
  const pcm = new Int16Array(s.n);
  let i = 0;
  // ×1/4 (12 dB of headroom, mictx.HEADROOM): a peak above the browser's full scale is not cut in the 16-bit samples
  for (const b of s.q) for (let j = 0; j < b.length; j++) pcm[i++] = Math.max(-32768, Math.min(32767, Math.round(b[j] * 8192)));
  s.q = [];
  s.n = 0;
  s.busy = true;
  try {
    const lis = s.test ? $("micTxListen").value : "";
    const q = s.test ? `&test=1${lis ? `&mode=${lis}&listen=1` : ""}` : "";
    const r = await fetch(`${s.v.base}/api/mictx/audio?rate=${s.rate}${q}`, { method: "POST",
      headers: { "Content-Type": "application/octet-stream" }, body: pcm.buffer });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    s.meter = d;
    s.err = "";
    if (d.mon && micSend === s) micListen(s, d.mon);
    if (d.spec) {
      // peak hold falling 3 dB per block, so the shape of the voice stays readable
      s.disp = s.disp && s.disp.length === d.spec.length ? d.spec.map((v, k) => Math.max(v, s.disp[k] - 3)) : d.spec.slice();
    }
  } catch (e) {
    if (s.err !== e.message) adError(`MIC: ${e.message}`);
    s.err = e.message;
  } finally {
    s.busy = false;
  }
  if (micSend === s && s.n >= MIC_BLOCK_S * s.rate) micFlush(s);
}

/** TEST › Listen: plays the voice as the receiver hears it, block after block (~150 ms behind the microphone). */
function micListen(s, b64) {
  const ctx = micCap && micCap.ctx;
  if (!ctx) return;
  const raw = atob(b64), n = raw.length >> 1, buf = ctx.createBuffer(1, n, s.rate), ch = buf.getChannelData(0);
  for (let i = 0; i < n; i++) { const v = raw.charCodeAt(2 * i) | (raw.charCodeAt(2 * i + 1) << 8); ch[i] = (v > 32767 ? v - 65536 : v) / 32768; }
  const src = ctx.createBufferSource();
  src.buffer = buf;
  src.connect(ctx.destination);
  const now = ctx.currentTime;
  if (!s.playAt || s.playAt < now + 0.02 || s.playAt > now + 0.4) s.playAt = now + 0.08;   // start / catch up
  src.start(s.playAt);
  s.playAt += n / s.rate;
}

/** The bubble under the passband label: the spectrum of the voice as it goes to the radio (0-3 kHz). */
function micDraw() {
  const s = micSend;
  if (!s) return;
  micRaf = requestAnimationFrame(micDraw);
  if (s.test) { micPaint($("micTestCanvas"), s); return; }
  const box = $("micBubble"), lb = passLabelBox;
  if (!lb) return;
  const wrap = $("specOverlay").parentElement;
  const sw = box.parentElement.clientWidth, bw = box.offsetWidth;
  box.style.left = `${Math.max(2, Math.min((lb.x0 + lb.x1) / 2 - bw / 2, sw - bw - 2))}px`;
  box.style.top = `${wrap.offsetTop + lb.y1 + 4}px`;
  micPaint($("micBubbleCanvas"), s);
}

/** The voice's spectrum with IN / PK / GR in the head line (the bubble while transmitting, the meter of TEST). */
function micPaint(cv, s) {
  const [ctx, w, h] = fitCanvas(cv);
  const m = s.meter || {}, top = 3000, head = 13, ph = h - AB_AXIS_H;
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = "rgba(255,255,255,.12)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 1; i < 3; i++) { const x = Math.round(w * i / 3) + 0.5; ctx.moveTo(x, head); ctx.lineTo(x, ph); }
  ctx.stroke();
  ctx.font = "600 10px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "#ff8f7a";
  for (const [align, x, txt] of [["left", 1, "0"], ["center", w / 3, "1k"], ["center", 2 * w / 3, "2k"], ["right", w - 1, fmtBw(top)]]) {
    ctx.textAlign = align; ctx.fillText(txt, x, ph + AB_AXIS_H / 2);
  }
  ctx.textAlign = "left";
  ctx.fillText(`${s.test ? "TEST" : m.on_air === false ? "WAIT" : micTx && micTx.tone ? (micTx.two ? "2TONE" : "TONE") : "TX"}${m.mode ? " " + m.mode : ""}${m.sub ? " " + m.sub.replace("CTCSS ", "T").replace("DCS ", "D") : ""}`, 1, 6);
  ctx.textAlign = "right";
  if (m.peak_db != null) {
    // IN at 0 dB: the microphone clips already in the browser (lower it in Windows, Mic in dB cannot undo that)
    const inTxt = `IN ${Math.round(m.in_db)}`, rest = ` · PK ${Math.round(m.peak_db)} · GR ${Math.round(-m.gr_db)} dB`;
    ctx.fillText(rest, w - 1, 6);
    ctx.fillStyle = m.in_db > -1 ? "#ff4040" : "#ff8f7a";
    ctx.fillText(inTxt, w - 1 - ctx.measureText(rest).width, 6);
  }
  if (s.err) {
    ctx.textAlign = "center";
    ctx.fillStyle = "#8b95a3";
    ctx.fillText(s.err.length > 34 ? s.err.slice(0, 33) + "…" : s.err, w / 2, (head + ph) / 2);
  } else if (s.disp) {
    const pk = ph - head, n = s.disp.length;
    ctx.beginPath();
    ctx.moveTo(0, ph);
    for (let x = 0; x < w; x++) {
      const fb = x * top / w / m.bin_hz, i0 = Math.min(Math.floor(fb), n - 1), i1 = Math.min(i0 + 1, n - 1);
      const v = s.disp[i0] + (s.disp[i1] - s.disp[i0]) * (fb - i0);
      const k = Math.min(1, Math.max(0, (v - MIC_DB_MIN) / (MIC_DB_MAX - MIC_DB_MIN)));
      ctx.lineTo(x, ph - pk * k);
    }
    ctx.lineTo(w, ph);
    ctx.closePath();
    ctx.fillStyle = "rgba(255,110,90,.3)";
    ctx.fill();
    ctx.strokeStyle = "#ff6e5a";
    ctx.stroke();
  }
  // the voice band: what the filters cut is darkened; in SETTINGS the two lines are dragged (the band of the inputs, not the meter's)
  const edit = cv.id === "micTestCanvas";
  const lo = edit ? Number($("micTxLow").value) : m.low_hz, hi = edit ? Number($("micTxHigh").value) : m.high_hz;
  if (!edit && !s.disp) return;
  const pk = ph - head;
  ctx.fillStyle = "rgba(0,0,0,.45)";
  if (lo) ctx.fillRect(0, head, lo / top * w, pk);
  if (hi && hi < top) ctx.fillRect(hi / top * w, head, w, pk);
  if (!edit) return;
  ctx.strokeStyle = "#ffd84a";
  ctx.fillStyle = "#ffd84a";
  ctx.lineWidth = 2;
  ctx.textBaseline = "top";
  for (const [f, align] of [[lo, "left"], [hi, "right"]]) {
    if (!f) continue;
    const x = Math.round(f / top * w);
    ctx.beginPath(); ctx.moveTo(x, head); ctx.lineTo(x, ph); ctx.stroke();
    ctx.fillRect(x - 3, ph - 8, 6, 8);                                    // the grip
    ctx.textAlign = align;
    ctx.fillText(String(f), align === "left" ? x + 4 : x - 4, head + 2);
  }
}

// ---------- SETTINGS › FT-897 › MIC › the voice band dragged in the spectrum ----------
let micBandLim = { low_hz: [100, 500], high_hz: [2000, 3000] }, micBandDrag = null;
function micBandAt(cv, ev) {
  const r = cv.getBoundingClientRect(), f = (ev.clientX - r.left) / r.width * 3000;
  return { f, xLo: Number($("micTxLow").value) / 3000 * r.width, xHi: Number($("micTxHigh").value) / 3000 * r.width, x: ev.clientX - r.left };
}
function micBandRepaint() {
  if (!(micSend && micSend.test)) micPaint($("micTestCanvas"), { test: true, err: "TEST: speak, nothing is sent" });
}
(() => {
  const cv = $("micTestCanvas");
  cv.addEventListener("pointerdown", (ev) => {
    const a = micBandAt(cv, ev);
    ev.preventDefault();                                                   // no text selection while dragging
    micBandDrag = Math.abs(a.x - a.xLo) <= Math.abs(a.x - a.xHi) ? "low_hz" : "high_hz";
    cv.setPointerCapture(ev.pointerId);
    cv.dispatchEvent(new PointerEvent("pointermove", ev));
  });
  cv.addEventListener("pointermove", (ev) => {
    const a = micBandAt(cv, ev);
    if (!micBandDrag) { cv.style.cursor = Math.min(Math.abs(a.x - a.xLo), Math.abs(a.x - a.xHi)) < 10 ? "ew-resize" : "pointer"; return; }
    const [lo, hi] = micBandLim[micBandDrag], lowEl = $("micTxLow"), highEl = $("micTxHigh");
    let f = Math.round(a.f / 50) * 50;
    f = Math.min(hi, Math.max(lo, f));
    // the server keeps the band at least 1500 Hz wide (mictx.py)
    if (micBandDrag === "low_hz") lowEl.value = Math.min(f, Number(highEl.value) - 1500);
    else highEl.value = Math.max(f, Number(lowEl.value) + 1500);
    micBandRepaint();
  });
  const end = () => {
    if (!micBandDrag) return;
    micBandDrag = null;
    if (micSend && micSend.test) micTxSave("mic");
  };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
})();

// ---------- TUNE key (TX group): keys the FT-897 for an antenna tuner (mictx.MicTx.tune) ----------
// A click keys, another click (or SPACE, leaving the page) releases; it ends itself after TUNE_MAX_S. The server
// arms MIC if it is not (the radio to DIG / PKT) and sends a steady 1 kHz in USB / LSB, the bare carrier in FM.
// The PTT keepalive is app.js's ptt object with tune: true, so the mute, TX in the VFO window and pttUp work as for PTT.
const TUNE_MAX_S = 30;
let tuneBusy = false;
let tuneAu = null;         // "tx_auto" of the last status: the search of the level (txauto.py)
let tuneSwr = false;       // the radio flags HIGH SWR now: the antenna tuner is not done

function tuneRender() {
  const k = $("tuneKey");
  if (!k) return;
  const on = !!(ptt && ptt.tune), mode = active && active.st ? active.st.mode : "";
  k.classList.toggle("on", on || tuneBusy);
  k.classList.toggle("lev-search", on && !tuneSwr && !!tuneAu && tuneAu.state === "search");   // the colours of DRV in the TX MOD row
  k.classList.toggle("lev-ok", on && !tuneSwr && !!tuneAu && tuneAu.state === "done");
  k.classList.toggle("idle", !micTx);
  k.setAttribute("aria-pressed", on ? "true" : "false");
  const fk = $("fdvTune"), fon = on && !!ptt.fdv;            // TUNE of the FREEDV tab
  fk.classList.toggle("on", fon);
  fk.title = fon ? "TUNE: transmitting — click (or SPACE) to stop"
    : `TUNE: a steady 1 kHz tone with the peak of FREEDV, at most ${TUNE_MAX_S} s. It waits for the antenna tuner, then finds the most power with the ALC of the FT-897 at 0 and saves it as the FREEDV level (SETTINGS › FT-897 › TX LEVEL) and ends; DRIVE does not change` +
      (micTx ? "" : "\nThe FT-897 does not follow this VFO (SETTINGS › FT-897)");
  if (typeof atuneRender === "function" && atuneRender(k)) return;   // ATUNE (static/atune.js)
  k.title = !micTx ? "TUNE: key the FT-897 for an antenna tuner (select the VFO it follows, SETTINGS › FT-897)"
    : on ? "TUNE: transmitting — click (or SPACE) to stop"
    : `TUNE: click to key the FT-897 for an antenna tuner, at most ${TUNE_MAX_S} s — USB / LSB ${micTx.tone && micTx.two ? "700 + 1900 Hz (2-TONE is lit)" : "a steady 1 kHz tone"} ` +
      `(the TONE level of SETTINGS › FT-897 › TX LEVEL), FM the bare carrier` + (mode ? ` (the VFO is ${mode})` : "") +
      "\nAmber: looks for the best DRIVE; green: found and saved, TUNE ends by itself after 1 s (not with 2-TONE lit). " +
      "With TUNE SETS DRIVE off (TX LEVEL) only the tone, DRIVE stays\nRight click: ATUNE (the whole ham band, for a tuner with memories)";
}

/** fdv: TUNE of the FREEDV tab (the FREEDV level with the ALC at 0, in place of DRIVE). */
async function tuneStart(fdv = false) {
  if (ptt || tuneBusy || (typeof atuneRun !== "undefined" && atuneRun)) return;
  if (!micTx) { adError("TUNE: the FT-897 does not follow this VFO (SETTINGS › FT-897)"); return; }
  const v = active;
  tuneBusy = true;
  tuneAu = null;           // the result of the TUNE before is not the one of this
  tuneRender();
  try {
    await micApi(v.base, "/api/mictx", fdv ? { tune: true, fdv: true } : { tune: true });
    let r = null;
    for (let i = 0; i < 15; i++) {              // the radio goes to DIG / PKT first (~0.1–0.5 s)
      r = await pttSend(v, true);
      if (r && !r.error) break;
      if (!r || !/being switched|not known|not connected/.test(r.error)) break;
      await new Promise((res) => setTimeout(res, 200));
    }
    if (!r || r.error) throw new Error(r ? r.error : "no answer");
    if (ptt || active !== v) { pttSend(v, false); throw new Error("stopped"); }
    ptt = { v, tune: true, fdv, timer: setInterval(() => pttSend(v, true), 300),
      stop: setTimeout(() => { if (ptt && ptt.tune) pttUp(); }, TUNE_MAX_S * 1000) };
    renderTx();
  } catch (e) {
    micApi(v.base, "/api/mictx", { tune: false }).catch(() => {});
    if (e.message !== "stopped") adError(`TUNE: ${e.message}`);
  } finally {
    tuneBusy = false;
    tuneRender();
  }
}

/** From app.js pttUp() when the held PTT was TUNE's. */
function tuneEnd(p) {
  clearTimeout(p.stop);
  micApi(p.v.base, "/api/mictx", { tune: false }).catch(() => {});
  setTimeout(tuneRender, 0);
}

const tuneKeyEl = document.getElementById("tuneKey");
if (tuneKeyEl) tuneKeyEl.addEventListener("click", () => {
  if (ptt && ptt.tune) pttUp();
  else if (typeof atuneClick === "function" && atuneClick()) return;   // ATUNE (static/atune.js)
  else tuneStart();
});
$("fdvTune").addEventListener("click", () => { if (ptt && ptt.tune) pttUp(); else tuneStart(true); });

/** The level is found (DRV / FDV green) and saved, or the search failed (txmeter.js tells why): TUNE ends. With 2-TONE lit it goes on, its two tones come only now.
 *  The FREEDV level also goes to the slider of TX LEVEL (read once, when SETTINGS opens). */
const TUNE_SHOW_MS = 1000;      // the level found stays to be read for this long
const TUNE_SWR_MS = 2500;       // HIGH SWR came back: the tuner gets this much more, again and again (TUNE_MAX_S ends it)
let tuneSeen = 0;
function tuneDone(au) {
  if (!au || !["done", "fail"].includes(au.state) || au.t === tuneSeen) return;
  tuneSeen = au.t;
  const p = ptt;
  const end = () => {
    if (ptt !== p) return;
    if (tuneSwr && !au.bad_cat) setTimeout(end, TUNE_SWR_MS); else pttUp();
  };
  if (p && p.tune && (p.fdv || !(micTx && micTx.two))) setTimeout(end, TUNE_SHOW_MS);
  if (au.what !== "FDV" || au.state !== "done") return;
  $("micTxFdv").value = au.db;
  micSlOut();
}

const micKeyEl = document.getElementById("micKey");
if (micKeyEl) micKeyEl.addEventListener("click", () => {
  if (!micTx) { adError("MIC: the FT-897 does not follow this VFO (SETTINGS › FT-897)"); return; }
  micArm(!micTx.armed);
});

// ---------- SETTINGS › FT-897 › MIC, FM (and the levels of TX LEVEL, static/txlevel.js) ----------
const MIC_FIELDS = { micTxMic: "mic_db", micTxComp: "comp_db", micTxClip: "clip_db", micTxTreble: "treble_db", micTxFmComp: "fm_comp_db", micTxFmTreble: "fm_treble_db", micTxSsb: "ssb_db", micTxFm: "fm_db", micTxFdv: "fdv_level_db", micTxLow: "low_hz", micTxHigh: "high_hz", micTxDexp: "dexp_db", micTxDexpDepth: "dexp_depth_db", micTxNrLevel: "nr_level" };

async function micTxSetLoad() {
  try {
    const d = await micApi(vbase, "/api/mictx/settings");
    for (const [id, k] of Object.entries(MIC_FIELDS)) {
      if (!d.limits[k]) continue;       // a server older than this page (restart pending)
      const el = $(id), [lo, hi] = d.limits[k];
      el.min = lo; el.max = hi; el.value = d.cfg[k];
      if (k in micBandLim) micBandLim[k] = [lo, hi];
    }
    $("micTxNr").value = d.cfg.nr || "";
    micSlOut();
    $("micTxPre").checked = !!d.cfg.preemph;
    $("micTxAuto").checked = !!d.cfg.auto_level;
    micDriveLoad();
    micDevList();
    $("micTxSetMsg").textContent = "";
    requestAnimationFrame(micBandRepaint);
  } catch (e) { $("micTxSetMsg").textContent = e.message; }
}

/** SAVE of MIC (what = "mic") or of FM ("fm"): only the settings of that page; the levels are saved at once (txlevel.js). */
const MIC_FM_IDS = ["micTxFmComp", "micTxFmTreble"], MIC_LEVEL_IDS = ["micTxSsb", "micTxFm", "micTxFdv"];
async function micTxSave(what) {
  const fm = what === "fm", msg = $(fm ? "micFmMsg" : "micTxSetMsg");
  const body = fm ? { preemph: $("micTxPre").checked } : { nr: $("micTxNr").value };
  for (const [id, k] of Object.entries(MIC_FIELDS)) if (!MIC_LEVEL_IDS.includes(id) && MIC_FM_IDS.includes(id) === fm) body[k] = Number($(id).value);
  try {
    await micApi(vbase, "/api/mictx/settings", body);
    msg.textContent = "Saved";
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  msg.title = msg.textContent;
  setTimeout(() => { msg.textContent = ""; }, 3000);
}
$("micTxSave").addEventListener("click", () => micTxSave("mic"));
$("micFmSave").addEventListener("click", () => micTxSave("fm"));
/** The value beside each slider (dB, signed). */
function micSlOut() {
  for (const id of ["micTxMic", "micTxComp", "micTxClip", "micTxTreble", "micTxFmComp", "micTxFmTreble", "micTxSsb", "micTxFm", "micTxFdv", "micTxDexp"]) {
    const v = Number($(id).value);
    $(id + "V").textContent = `${v > 0 ? "+" : ""}${v} dB`;
  }
  const depth = Number($("micTxDexpDepth").value);           // DEXP depth: a cut, no sign; 0 = DEXP off
  $("micTxDexpDepthV").textContent = depth > 0 ? `${depth} dB` : "OFF";
  $("micTxDexp").disabled = depth <= 0;
  const nr = $("micTxNr").value, lv = Number($("micTxNrLevel").value);   // NR level -> its floor (micnr / DNR key)
  $("micTxNrLevelV").textContent = nr ? `${Math.round(3 + 2.7 * lv)} dB` : "OFF";
  $("micTxNrLevel").disabled = !nr;
}
for (const id of ["micTxSetB", "micFmB", "txLevB"]) $(id).addEventListener("input", (e) => { if (e.target.type === "range" || e.target.id === "micTxNr") micSlOut(); });
// while TEST runs, every change is saved at once, so it is heard (seen) in the meter right away
$("micTxSetB").addEventListener("change", (e) => { if (micSend && micSend.test && e.target.matches("input, #micTxNr")) micTxSave("mic"); });
$("micFmB").addEventListener("change", () => { if (micSend && micSend.test) micTxSave("fm"); });

// ---------- DRIVE of the band (txdrive.py): saved at once, not with SAVE; while TUNE sends it works at once ----------
let micDrive = null;
function micDriveShow(d) {
  micDrive = d;
  const el = $("micTxDrive"), busy = document.activeElement === el && el.matches(":active");
  $("micTxDriveL").textContent = d && d.band ? `DRIVE ${d.band}` : "DRIVE";
  el.disabled = !(d && d.band);
  if (busy) return;                           // being dragged
  el.value = d ? d.db : 0;
  $("micTxDriveV").textContent = d && d.set ? `${d.db} dB` : "–";
}
async function micDriveLoad() {
  try { micDriveShow(await micApi(vbase, "/api/txdrive")); } catch { micDriveShow(null); }
}
let micDriveT = 0;
$("micTxDrive").addEventListener("input", () => {
  const el = $("micTxDrive"), band = micDrive && micDrive.band;
  $("micTxDriveV").textContent = `${Number(el.value)} dB`;
  clearTimeout(micDriveT);
  micDriveT = setTimeout(async () => {
    try { micDriveShow(await micApi(vbase, "/api/txdrive", { band, db: Number(el.value) })); }
    catch (e) { txLevMsg(e.message); }
  }, 120);
});
setInterval(() => { if (typeof rigPanelOpen === "function" && rigPanelOpen() && micTx) micDriveLoad(); }, 2000);   // the band changes

// ---------- Input: which microphone of this PC (kept by this browser, not by the station) ----------
const MIC_DEV_KEY = "mic_tx_dev";
async function micDevList() {
  const sel = $("micTxDev");
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) {
    sel.disabled = true;
    sel.title = "No microphone here: the page is not on localhost or HTTPS";
    return;
  }
  const want = recall(MIC_DEV_KEY) || "";
  const devs = (await navigator.mediaDevices.enumerateDevices().catch(() => []))
    .filter((d) => d.kind === "audioinput" && d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications");
  sel.innerHTML = `<option value="">Browser default</option>` + devs.map((d, i) =>
    `<option value="${escHtml(d.deviceId)}">${escHtml(d.label || `Microphone ${i + 1}`)}</option>`).join("");
  if (want && !devs.some((d) => d.deviceId === want)) {
    // not connected now, or no names yet (not allowed): kept, shown as such
    sel.insertAdjacentHTML("beforeend", `<option value="${escHtml(want)}">${devs.some((d) => d.label) ? "Chosen microphone (not connected)" : "Chosen microphone"}</option>`);
  }
  sel.value = want;
  sel.title = sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : "";
}
$("micTxDev").addEventListener("change", () => {
  const sel = $("micTxDev");
  store(MIC_DEV_KEY, sel.value);
  sel.title = sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : "";
  if (micCap) { const rate = micCap.rate; micClose(); micOpen(rate); }    // the open microphone changes at once
});
if (navigator.mediaDevices) navigator.mediaDevices.addEventListener("devicechange", () => { if (typeof rigPanelOpen === "function" && rigPanelOpen()) micDevList(); });

// ---------- TEST: the microphone through the same processing, measured only (no PTT, no sound card, the radio untouched) ----------
async function micTestStart() {
  try {
    const d = await micApi(vbase, "/api/mictx", { test: true });
    if (micCap && micCap.rate !== d.in_rate) micClose();
    if (!micCap) await micOpen(d.in_rate);
    if (!micCap) return;
    micCap.ctx.resume();
    micSend = { v: { base: vbase }, test: true, rate: micCap.rate, q: [], n: 0, busy: false, meter: null, err: "", disp: null };
    $("micTest").classList.add("on");
    micRaf = requestAnimationFrame(micDraw);
  } catch (e) { $("micTxSetMsg").textContent = e.message; }
}

function micTestStop(keepMic) {
  if (!micSend || !micSend.test) return;
  micSend = null;
  cancelAnimationFrame(micRaf);
  $("micTest").classList.remove("on");
  micApi(vbase, "/api/mictx", { test: false }).catch(() => {});
  if (!keepMic && !(micTx && micTx.armed && micMine)) micClose();
}

/** TONE / 2-TONE keys: one of them or none (two = 2-TONE). */
async function micToneSet(two) {
  if (!micTx) { txLevMsg(`${two ? "2-TONE" : "TONE"}: select the VFO the FT-897 follows`); return; }
  const on = !(micTx.tone && !!micTx.two === two);           // the lit key again: off; the other key: switch to it
  try {
    const d = await micApi(vbase, "/api/mictx", { tone: on, two });
    micTx = Object.assign({}, micTx, d);
    micToneKeys();
  } catch (e) { txLevMsg(e.message); }
}
function micToneKeys() {
  $("micTone").classList.toggle("on", !!(micTx && micTx.tone && !micTx.two));
  $("micTone2").classList.toggle("on", !!(micTx && micTx.tone && micTx.two));
}
$("micTone").addEventListener("click", () => micToneSet(false));
$("micTone2").addEventListener("click", () => micToneSet(true));
$("micTest").addEventListener("click",() => { if (micSend && micSend.test) micTestStop(); else micTestStart(); });
// TEST ends when SETTINGS › FT-897 is left (the microphone is not kept open for nothing)
setInterval(() => { if (micSend && micSend.test && typeof rigPanelOpen === "function" && !rigPanelOpen()) micTestStop(); }, 1000);
