// ---------- TX MON: hear the audio going to the FT-897 (the TX MON key beside DVK; txmon.py) ----------
// Loaded after app.js; uses its globals ($, vfos, active, recall, store, hovered).
// While the key is on, this page asks the server that holds the radio for the samples sent to the card since the last
// ones (GET /api/txmon?from=<seq>: 16-bit mono, ~12 kHz) and plays them through Web Audio, TXMON_LAT behind; the
// volume is SETTINGS › FT-897 › AUDIO › TX MON (kept by this browser). The server keeps nothing while no page asks.
// Cost: off nothing; on ~4 small requests a second between transmissions, ~10 while something is sent (one
// AudioBuffer each), well under 1 % of a core.

const TXMON_LAT = 0.5;             // s behind the card: room for the polls' jitter (a restart in the middle garbles CW)
const TXMON_MAX = 1.2;            // further behind than this (a tab in the background): start again at TXMON_LAT
const TXMON_IDLE_MS = 250, TXMON_FLOW_MS = 100, TXMON_ERR_MS = 2000;
const txMon = { on: recall("txMon") === "1", db: +(recall("txMonDb") ?? 6), ctx: null, gain: null, base: null, seq: -1,
  t: 0, timer: 0, err: "", heard: 0 };

/** The VFO whose server holds the radio (its status carries mictx), else the active one. */
function txMonVfo() {
  return (typeof vfos !== "undefined" && vfos.find((v) => v.st && v.st.mictx)) || active;
}

function txMonCtx() {
  if (!txMon.ctx) {
    txMon.ctx = new AudioContext();
    txMon.gain = txMon.ctx.createGain();
    txMon.gain.connect(txMon.ctx.destination);
    txMonVol();
  }
  if (txMon.ctx.state === "suspended") txMon.ctx.resume().catch(() => {});
  return txMon.ctx;
}

function txMonVol() {
  if (txMon.gain) txMon.gain.gain.value = 10 ** (txMon.db / 20);
  const o = $("txMonVolV");
  if (o) o.textContent = `${txMon.db > 0 ? "+" : ""}${txMon.db} dB`;
}

function txMonPlay(pcm, rate) {
  const c = txMonCtx();
  if (c.state !== "running") return;          // no click on the page yet since it was loaded (txMonWake)
  const b = c.createBuffer(1, pcm.length, rate), d = b.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) d[i] = pcm[i] / 32768;
  const s = c.createBufferSource();
  s.buffer = b;
  s.connect(txMon.gain);
  const now = c.currentTime;
  if (txMon.t < now + 0.02 || txMon.t > now + TXMON_MAX) txMon.t = now + TXMON_LAT;
  s.start(txMon.t);
  txMon.t += b.duration;
}

async function txMonPoll() {
  txMon.timer = 0;
  if (!txMon.on) return;
  let next = TXMON_IDLE_MS;
  try {
    const v = txMonVfo();
    const base = v ? v.base || "" : "";
    if (base !== txMon.base) { txMon.base = base; txMon.seq = -1; }
    const r = await fetch(`${base}/api/txmon?from=${txMon.seq}`, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status === 404 ? "the server does not have TX MON yet (restart it)" : `HTTP ${r.status}`);
    const rate = +r.headers.get("X-Rate"), seq = +r.headers.get("X-Seq");
    // the page and the VFO's receiver on different ports: the headers are seen only when app.py's CORS exposes them
    if (!rate || !Number.isFinite(seq)) throw new Error("the VFO's server hides X-Rate / X-Seq (restart it)");
    const pcm = new Int16Array(await r.arrayBuffer());
    txMon.seq = seq;
    txMon.err = "";
    if (pcm.length && txMon.on) {
      txMonPlay(pcm, rate);
      txMon.heard = performance.now();
      next = TXMON_FLOW_MS;
    }
  } catch (e) {
    txMon.err = e.message;
    next = TXMON_ERR_MS;
  }
  txMonRender();
  if (txMon.on && !txMon.timer) txMon.timer = setTimeout(txMonPoll, next);
}

function txMonSet(on) {
  txMon.on = !!on;
  store("txMon", txMon.on ? "1" : "0");
  if (txMon.on) {
    txMonCtx();
    txMon.seq = -1;
    if (!txMon.timer) txMonPoll();
  } else {
    clearTimeout(txMon.timer);
    txMon.timer = 0;
    txMon.err = "";
    if (txMon.ctx) { txMon.ctx.close().catch(() => {}); txMon.ctx = txMon.gain = null; }
  }
  txMonRender();
}

/** The key: lit while on, its legend brighter while something is being heard; the block's state in SETTINGS. */
function txMonRender() {
  const k = $("txMonKey");
  const sending = txMon.on && performance.now() - txMon.heard < 600;
  const waiting = txMon.on && txMon.ctx && txMon.ctx.state !== "running";
  if (k) {
    k.classList.toggle("on", txMon.on);
    k.classList.toggle("txmon-live", sending);
    k.setAttribute("aria-pressed", txMon.on ? "true" : "false");
    const t = `TX MON: ${txMon.on ? "on" : "off"} — hear the audio going to the FT-897 (FT8, MIC, DVK, TUNE) while it is sent, ` +
      `about 0.6 s late;headphones, or the microphone hears it again. Volume: SETTINGS › FT-897 › AUDIO › TX MON` +
      (txMon.err ? `\n⚠ ${txMon.err}` : waiting ? "\nClick anywhere on the page: the browser plays sound only after a click" : "");
    if (k.title !== t && !hovered(k)) k.title = t;
  }
  const st = $("txMonSt");
  if (st) {
    st.textContent = !txMon.on ? "OFF" : txMon.err ? "ERROR" : sending ? "SENDING · HEARD" : "ON · NOTHING SENT";
    st.classList.toggle("err", !!txMon.err);
  }
  const m = $("txMonMsg");
  if (m) {
    const t = txMon.err ? txMon.err : waiting ? "click on the page: the browser plays sound only after a click"
      : "The TX MON key (TX group) switches it on and off";
    if (m.textContent !== t) { m.textContent = t; m.title = t; }
  }
}

{
  const k = $("txMonKey");
  if (k) k.addEventListener("click", () => txMonSet(!txMon.on));
  const sl = $("txMonVol");
  if (sl) {
    sl.value = txMon.db;
    sl.addEventListener("input", () => { txMon.db = +sl.value; store("txMonDb", String(txMon.db)); txMonVol(); });
  }
  txMonVol();
  // on from the last time: the AudioContext may start only after a gesture of the user (autoplay policy)
  const wake = () => { if (txMon.on) { txMonCtx(); txMonRender(); } };
  document.addEventListener("pointerdown", wake, true);
  document.addEventListener("keydown", wake, true);
  if (txMon.on) txMonSet(true); else txMonRender();
}

// The graphs of SETTINGS › FT-897 › AUDIO change their size with the panel (txmon.css): drawn again then, not stretched.
if (typeof ResizeObserver === "function") {
  let raf = 0;
  const redraw = () => {
    raf = 0;
    if (typeof micBandRepaint === "function") micBandRepaint();
    if (typeof bwTestDraw === "function" && typeof bwTestLast !== "undefined" && bwTestLast) bwTestDraw(bwTestLast.result);
    if (typeof micChkDraw === "function" && typeof micChkLast !== "undefined" && micChkLast.d) micChkDraw(micChkLast.d.result, micChkLast.eq);
  };
  const ro = new ResizeObserver(() => { if (!raf) raf = requestAnimationFrame(redraw); });
  for (const id of ["micTestCanvas", "bwTestCanvas", "micChkCanvas"]) { const c = $(id); if (c) ro.observe(c); }
}
