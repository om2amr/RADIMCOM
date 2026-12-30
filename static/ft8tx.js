// ---------- DECODERS › FT8 › TX (ft8qso.py): FT8 contacts through the FT-897, WSJT-X style ----------
// Loaded after app.js and rig.js; uses their globals ($, vbase, escHtml, st, store, recall, renderFt8Map). app.js calls
// ft8TxStatus(s) with every status of the selected VFO, ft8TxRow(tr, d) for every decode row, ft8WfRow(row) for every
// row of the audio waterfall and ft8TxMapPath(layer, qth) when it draws the FT8 map; rig.js calls ft8TxSetLoad() when
// SETTINGS › FT-897 opens. The TX part is shown on the VFO that holds the radio (status "ft8tx").

var ft8tx = null;            // the last "ft8tx" of the status (null: this VFO does not hold the radio)
let ft8TxProgTimer = null;
let ft8TxDxDrawn = null;     // the station drawn on the map (redrawn when it changes)

async function ft8TxApi(body, path = "/api/ft8tx") {
  const r = await fetch(vbase + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

/** A command; a refusal is shown in the status chip of the TX bar (with the reason in the tooltip) for FT8TX_ERR_MS,
 *  so the next status (several a second while transmitting) does not hide it at once. */
const FT8TX_ERR_MS = 10000;
let ft8TxErr = null;         // {text, until}: the last refused command
async function ft8TxCmd(body) {
  try {
    ft8TxErr = null;
    ft8TxRender(await ft8TxApi(body));
  } catch (e) {
    ft8TxErr = { text: e.message, until: Date.now() + FT8TX_ERR_MS };
    ft8TxText("ft8TxSt", e.message, true);
  }
}

function ft8TxStatus(s) {
  ft8tx = s.ft8tx || null;
  if (ft8tx && ft8tx.tx_hi && ft8tx.tx_hi !== FT8_TX_MAX) {   // the TX range as the server has it (BW TEST)
    FT8_TX_MIN = ft8tx.tx_lo;
    FT8_TX_MAX = ft8tx.tx_hi;
    $("ft8TxHz").min = FT8_TX_MIN;
    $("ft8TxHz").max = FT8_TX_MAX;
    $("ft8TxHz").parentElement.title = $("ft8TxHz").parentElement.title.replace(/\d+–\d+ Hz/, `${FT8_TX_MIN}–${FT8_TX_MAX} Hz`);
  }
  $("ft8Tx").hidden = !ft8tx;
  if (ft8tx) ft8TxRender(ft8tx);
  else { ft8TxProgStop(); ft8WfMarks(); }
  // the map draws the path to the station we call: again when it changes or the QSO ends
  const dx = ft8tx && ft8tx.dx && !["done", "idle"].includes(ft8tx.state) ? ft8tx.dx : null;
  if (dx !== ft8TxDxDrawn) {
    ft8TxDxDrawn = dx;
    if (typeof renderFt8Map === "function") renderFt8Map();
  }
  // TUNE looks for DRIVE / has found it: amber / green, as the TUNE key of TX CONTROL (mictx.js); red with HIGH SWR
  const lev = ft8tx && ft8tx.kind === "tune" && ft8tx.busy && !s.rig_high_swr && s.tx_auto ? s.tx_auto.state : "";
  $("ft8TxTune").classList.toggle("lev-search", lev === "search");
  $("ft8TxTune").classList.toggle("lev-ok", lev === "done");
}

const FT8TX_STEP = { cq: "CQ", call: "Tx1 · GRID", report: "Tx2 · REPORT", rreport: "Tx3 · R+REPORT", rr73: "Tx4 · RR73",
  "73": "Tx5 · 73", done: "DONE", idle: "GAVE UP" };
const LQ8TX_STEP = { ...FT8TX_STEP, call: "GRID + REPORT", rr73: "R+REPORT", "73": "73" };   // LQ8: 4 transmissions

function ft8TxText(id, text, err) {
  const el = $(id);
  el.textContent = text;
  el.title = text;
  el.classList.toggle("err", !!err);
}

const ft8Utc = (ts) => new Date(ts * 1000).toISOString().slice(11, 19);

function ft8TxRender(t) {
  ft8tx = t;
  if (ft8WorkedN != null && t.n_logged !== ft8WorkedN) { ft8WorkedN = t.n_logged; ft8WorkedLoad(); }   // a new QSO
  if (typeof ft8LoggedCheck === "function") ft8LoggedCheck(t);   // the QSO LOGGED bubble over the map (ft8logged.js)
  const tx = !!t.tx, armed = !!t.armed;
  const bar = $("ft8TxB");
  bar.classList.toggle("bad", tx);
  bar.classList.toggle("warn", armed && !tx);
  // status chip: TX now / armed / why it cannot / why it went off (HUNT: what it does)
  const hunt = t.hunt || {};
  let chip = "OFF", err = false;
  if (tx) chip = "TRANSMITTING";
  else if (t.busy) chip = "KEYING…";
  else if (armed) chip = `ON${t.watchdog_left != null ? ` · watchdog ${Math.floor(t.watchdog_left / 60)}:${String(t.watchdog_left % 60).padStart(2, "0")}` : ""}`;
  else if (t.why) { chip = t.why; err = true; }
  else if (hunt.on) chip = `HUNT ${hunt.n} · ${Math.ceil((hunt.left || 0) / 60)} min · ${hunt.note}`;
  else if (t.why_off) { chip = t.why_off; err = t.why_off.startsWith("error"); }
  else if (hunt.note) chip = hunt.note;
  if (hunt.on && (tx || t.busy || armed)) chip = `HUNT ${hunt.n} · ${chip}`;
  const acq = t.auto_cq || {};
  const acqLeft = acq.on ? `${Math.floor(acq.left / 60)}:${String(acq.left % 60).padStart(2, "0")}` : "";
  if (acq.on) chip = `AUTO CQ ${acqLeft} · ${chip.replace(/ · watchdog [\d:]+/, "")}`;
  else if (!armed && !t.why && acq.note && t.why_off === acq.note) chip = acq.note;
  if (ft8TxErr && Date.now() < ft8TxErr.until) { chip = ft8TxErr.text; err = true; }
  ft8TxText("ft8TxSt", chip, err);
  $("ft8TxEnable").classList.toggle("on", armed);
  $("ft8TxTune").classList.toggle("on", t.kind === "tune" && (armed || t.busy));
  $("ft8TxCq").classList.toggle("on", t.state === "cq" && armed && !t.cq_mod);
  $("ft8TxCqDx").classList.toggle("on", t.state === "cq" && armed && t.cq_mod === "DX");
  for (const b of document.querySelectorAll("#ft8Tx [data-par]")) b.classList.toggle("on", Number(b.dataset.par) === t.parity);
  if (document.activeElement !== $("ft8TxHz")) $("ft8TxHz").value = t.audio_hz;
  if (document.activeElement !== $("ft8RxHz")) $("ft8RxHz").value = t.rx_hz;
  $("ft8RxHz").disabled = !!t.sync;
  const sy = $("ft8TxSync");
  sy.textContent = t.sync ? "SYNC" : "SPLIT";
  sy.classList.toggle("on", !t.sync);
  const sk = $("ft8TxSkip");
  sk.textContent = t.skip_grid ? "TX1 REPORT" : "TX1 GRID";
  sk.classList.toggle("on", !!t.skip_grid);
  sk.hidden = t.mode === "LQ8";                 // its first answer always has both
  $("ft8TxAuto").classList.toggle("on", !!t.auto_answer);
  $("ft8TxAutoHz").classList.toggle("on", t.auto_hz !== false);
  const ab = $("ft8TxAutoCq");
  ab.classList.toggle("on", !!acq.on);
  const hb = $("ft8TxHunt");
  hb.classList.toggle("on", !!hunt.on);
  const next = t.busy && t.tx_msg ? t.tx_msg : t.next_msg;
  ft8TxText("ft8TxNext", next ? `${t.busy ? "▶ " : "NEXT "}${next}` : "");
  $("ft8TxNext").classList.toggle("tx", !!t.busy);
  // QSO: the partner in the title, the messages as a table (time, TX / our SNR, message)
  $("ft8QsoB").classList.toggle("lit", !!t.dx && !["done", "idle"].includes(t.state));
  const km = t.dx_km != null ? `${t.dx_km.toLocaleString("en")} km` : "";
  ft8TxText("ft8QsoDx", t.dx ? `${t.dx}${t.dx_grid ? ` · ${t.dx_grid}` : ""}${km ? ` · ${km}` : ""} · ${t.rst_sent || "—"} / ${t.rst_rcvd || "—"}` : "");
  $("ft8QsoDx").title = t.dx ? `${t.dx} ${t.dx_grid || ""}${km ? ` ${km}` : ""} · report sent ${t.rst_sent || "—"} / received ${t.rst_rcvd || "—"}` : "";
  ft8TxText("ft8QsoSt", t.state ? `${(t.mode === "LQ8" ? LQ8TX_STEP : FT8TX_STEP)[t.state] || t.state}${t.tries && !["cq", "done", "idle"].includes(t.state) ? ` · ${t.tries}/${t.retries}` : ""}` : "");
  // rewritten only when it changed: a rewrite between the two clicks of a double click (the state comes several times
  // a second while transmitting) would lose the double click on a station calling us
  // newest on top by the slot time (a decode of a slot comes after our TX of the next slot was put in)
  const histHtml = (t.history || []).slice().sort((a, b) => a.t - b.t).reverse().map((h) => {
    const snr = h.snr != null ? `${h.snr > 0 ? "+" : ""}${h.snr}` : "";
    const me = h.dir === "rx" && t.my_call && h.msg.split(/\s+/)[0] === t.my_call;   // calling us: red, ours (TX): yellow
    const data = me && h.slot ? ` data-msg="${escHtml(h.msg)}" data-snr="${h.snr ?? 0}" data-time="${escHtml(h.slot)}" data-df="${h.df ?? ""}"` : "";
    return `<div class="${h.dir}${me ? " me" : ""}"${data} title="${escHtml(`${ft8Utc(h.t)} ${h.dir.toUpperCase()} ${h.msg}${snr ? ` ${snr} dB` : ""}`)}">` +
      `<span>${ft8Utc(h.t)}</span><span>${h.dir === "tx" ? "TX" : h.dir === "note" ? "··" : snr || "RX"}</span>` +
      `<span class="hz">${h.df ?? ""}</span><span>${ft8QsoMsg(h.msg, t)}</span></div>`;
  }).join("") || `<div class="muted">CQ, or double click a decode to call that station</div>`;
  const hist = $("ft8QsoHist");
  if (hist._html !== histHtml) { hist._html = histHtml; hist.innerHTML = histHtml; }
  for (const tr of document.querySelectorAll("#ft8Rows tr[data-msg]")) ft8TxMark(tr);
  ft8WfMarks();
  if (t.busy && t.tx_start) ft8TxProgStart(); else ft8TxProgStop();
}

// progress of the transmission (12.64 s), only while one runs
function ft8TxProgStart() {
  if (ft8TxProgTimer) return;
  const step = () => {
    const t = ft8tx;
    if (!t || !t.busy || !t.tx_start) { ft8TxProgStop(); return; }
    const len = t.tx_msg === "TUNE" ? 30 : 12.64;
    const p = Math.max(0, Math.min(1, (Date.now() / 1000 - t.tx_start) / len));
    $("ft8TxProg").style.width = `${(p * 100).toFixed(1)}%`;
  };
  step();
  ft8TxProgTimer = setInterval(step, 250);
}
function ft8TxProgStop() {
  if (ft8TxProgTimer) { clearInterval(ft8TxProgTimer); ft8TxProgTimer = null; }
  $("ft8TxProg").style.width = "0";
}

// ---------- worked before: the calls of the QSO log (data\logs\ft8_qso.adi) struck out on the band of the QSO ----------
// the ADIF band names of ft8tx.BANDS
const FT8TX_BANDS = [[1.8e6, 2.0e6, "160m"], [3.5e6, 4.0e6, "80m"], [5.3e6, 5.4e6, "60m"], [7.0e6, 7.3e6, "40m"],
  [10.1e6, 10.15e6, "30m"], [14.0e6, 14.35e6, "20m"], [18.068e6, 18.168e6, "17m"], [21.0e6, 21.45e6, "15m"],
  [24.89e6, 24.99e6, "12m"], [28.0e6, 29.7e6, "10m"], [50e6, 54e6, "6m"], [70e6, 71e6, "4m"], [144e6, 148e6, "2m"], [420e6, 450e6, "70cm"]];
const ft8TxBand = (hz) => (FT8TX_BANDS.find(([lo, hi]) => hz >= lo && hz <= hi) || [])[2] || "";
let ft8Worked = {}, ft8WorkedN = null, ft8WorkedAt = 0;

async function ft8WorkedLoad() {
  try {
    const d = await ft8TxApi(null, "/api/ft8tx/worked");
    ft8Worked = Object.fromEntries(Object.entries(d.worked || {}).map(([b, c]) => [b, new Set(c)]));
    ft8WorkedN = d.n;
    for (const tr of document.querySelectorAll("#ft8Rows tr[data-msg]")) ft8TxMark(tr);
  } catch { /* server unreachable: no marks */ }
}

/** A new decode row: its data for the double click, our call / the QSO partner / the RX frequency / worked marked. */
function ft8TxRow(tr, d) {
  tr.dataset.msg = d.msg;
  tr.dataset.snr = d.snr;
  tr.dataset.time = d.time;
  tr.dataset.df = d.df;
  tr.dataset.band = ft8TxBand(d.freq_hz);
  // the log again after a QSO (status), on the first decode and every 10 min (another VFO may hold the radio)
  if (!ft8WorkedAt || Date.now() - ft8WorkedAt > 600000) { ft8WorkedAt = Date.now(); ft8WorkedLoad(); }
  ft8TxMark(tr);
}
function ft8TxMark(tr) {
  const w = tr.dataset.msg.replace(/[<>]/g, "").split(/\s+/), t = ft8tx;   // <OM0ABC> EG1SANTA: hashed calls bare
  tr.classList.toggle("to-me", !!(t && t.my_call && w[0] === t.my_call));
  tr.classList.toggle("from-dx", !!(t && t.dx && w[1] === t.dx && w[0] !== t.my_call));
  tr.classList.toggle("at-rx", !!(t && Math.abs(Number(tr.dataset.df) - t.rx_hz) <= 25));
  const worked = ft8Worked[tr.dataset.band], skip = (t && t.hunt && t.hunt.skip) || [];
  for (const sp of tr.querySelectorAll("td.msg .t-call")) {
    const call = sp.textContent.replace(/[<>]/g, "");
    const on = !!worked && worked.has(call), off = skip.includes(call);
    sp.classList.toggle("worked", on);
    sp.classList.toggle("hunt-skip", off);
    sp.title = [on ? `${sp.textContent}: QSO in the log on ${tr.dataset.band}` : "", off ? "HUNT does not call it (right click to change)" : ""].filter(Boolean).join(" · ");
  }
}

/** A message of the QSO window: the other stations' calls as spans, struck out when worked on the radio's band (as in
 *  the decode table) and marked when HUNT leaves them out; right click on one: ft8huntset.js. */
const FT8_NOT_CALL = /^(CQ|RR73|RRR|73|R?[+-]\d{2}|[A-R]{2}\d{2})$/;
function ft8QsoMsg(msg, t) {
  const worked = ft8Worked[t.band], skip = (t.hunt && t.hunt.skip) || [];
  return msg.trim().split(/\s+/).map((w) => {
    const c = w.replace(/[<>]/g, "");
    if (c === t.my_call || FT8_NOT_CALL.test(c) || !/\d/.test(c) || !/[A-Z]/.test(c)) return escHtml(w);
    const k = `${worked && worked.has(c) ? " worked" : ""}${skip.includes(c) ? " hunt-skip" : ""}`;
    return `<span class="q-call${k}">${escHtml(w)}</span>`;
  }).join(" ");
}

$("ft8Rows").addEventListener("dblclick", (e) => {
  const tr = e.target.closest("tr[data-msg]");
  if (!tr || !ft8tx) return;
  window.getSelection()?.removeAllRanges();
  ft8TxCmd({ cmd: "answer", msg: tr.dataset.msg, snr: Number(tr.dataset.snr), time: tr.dataset.time, df: Number(tr.dataset.df) });
});
/** A double click on a station of the FT8 map: its newest decode in the table is answered (the same rules as there);
 *  without one in the table, its newest message of the station list (slot from the time it was decoded). */
function ft8TxAnswerCall(call) {
  if (!ft8tx) return;
  const from = (msg) => { const w = msg.split(/\s+/); return w[0] === "CQ" ? w[w.length - (/^[A-R]{2}\d{2}$/.test(w[w.length - 1]) ? 2 : 1)] : w[1]; };
  const tr = [...document.querySelectorAll("#ft8Rows tr[data-msg]")].find((r) => from(r.dataset.msg) === call);
  if (tr) {
    ft8TxCmd({ cmd: "answer", msg: tr.dataset.msg, snr: Number(tr.dataset.snr), time: tr.dataset.time, df: Number(tr.dataset.df) });
    return;
  }
  const s = typeof ft8St !== "undefined" ? ft8St.get(call) : null;
  if (!s) return;
  // a decode comes 10.4-17 s after the start of its slot
  const t0 = Math.floor((s.ts - 10) / 15) * 15;
  const df = st && st.tune_hz ? Math.round(s.freq_hz - st.tune_hz) : null;
  ft8TxCmd({ cmd: "answer", msg: s.msg, snr: s.snr, time: new Date(t0 * 1000).toISOString().slice(11, 19), df: df > 0 && df < 3000 ? df : null });
}

// a double click on a message to us in the QSO window answers it (the same as on its decode); after GAVE UP a double
// click on any other line of the QSO (our call, the station's other messages, the note) calls the station again
$("ft8QsoHist").addEventListener("dblclick", (e) => {
  if (!ft8tx) return;
  window.getSelection()?.removeAllRanges();
  const r = e.target.closest("[data-msg]");
  if (r) {
    ft8TxCmd({ cmd: "answer", msg: r.dataset.msg, snr: Number(r.dataset.snr), time: r.dataset.time, df: r.dataset.df === "" ? null : Number(r.dataset.df) });
    return;
  }
  if (ft8tx.state === "idle" && ft8tx.dx && e.target.closest("#ft8QsoHist > div:not(.muted)")) ft8TxCmd({ cmd: "again" });
});

$("ft8Rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-msg]");
  if (!tr || !ft8tx || !e.shiftKey) return;
  window.getSelection()?.removeAllRanges();
  ft8TxCmd({ cmd: "audio_hz", hz: ft8TxClamp(Number(tr.dataset.df)), which: "tx" });
});
$("ft8TxEnable").addEventListener("click", () => ft8TxCmd({ cmd: "enable", on: !(ft8tx && ft8tx.armed) }));
$("ft8TxHalt").addEventListener("click", () => ft8TxCmd({ cmd: "halt" }));
$("ft8TxCq").addEventListener("click", () => ft8TxCmd({ cmd: "cq", parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxCqDx").addEventListener("click", () => ft8TxCmd({ cmd: "cq", dx: true, parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxTune").addEventListener("click", () => ft8TxCmd({ cmd: "tune", on: !(ft8tx && ft8tx.kind === "tune" && (ft8tx.armed || ft8tx.busy)) }));
$("ft8TxSend").addEventListener("click", () => ft8TxCmd({ cmd: "send", msg: $("ft8TxMsg").value, parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxSync").addEventListener("click", () => ft8TxCmd({ cmd: "sync", on: !(ft8tx && ft8tx.sync) }));
$("ft8TxSkip").addEventListener("click", () => ft8TxCmd({ cmd: "skip_grid", on: !(ft8tx && ft8tx.skip_grid) }));
$("ft8TxAutoHz").addEventListener("click", () => ft8TxCmd({ cmd: "auto_hz", on: !(ft8tx && ft8tx.auto_hz !== false) }));
$("ft8TxAuto").addEventListener("click", () => ft8TxCmd({ cmd: "auto_answer", on: !(ft8tx && ft8tx.auto_answer) }));
$("ft8TxHunt").addEventListener("click", () => ft8TxCmd({ cmd: "hunt", on: !(ft8tx && ft8tx.hunt && ft8tx.hunt.on) }));
$("ft8TxAutoCq").addEventListener("click", () => ft8TxCmd({ cmd: "auto_cq", on: !(ft8tx && ft8tx.auto_cq && ft8tx.auto_cq.on), parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxMsg").addEventListener("keydown", (e) => { if (e.key === "Enter") $("ft8TxSend").click(); e.stopPropagation(); });
document.querySelector("#ft8Tx .ft8tx-par").addEventListener("click", (e) => {
  const b = e.target.closest("[data-par]");
  if (b) ft8TxCmd({ cmd: "parity", parity: Number(b.dataset.par) });
});
for (const [id, which] of [["ft8TxHz", "tx"], ["ft8RxHz", "rx"]]) {
  $(id).addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") e.target.blur(); });
  $(id).addEventListener("change", () => ft8TxCmd({ cmd: "audio_hz", hz: Number($(id).value), which }));
}

// ---------- the audio waterfall 0-3 kHz, as WSJT-X's (rows from ft8.py every 0.4 s: 1024 pixels of 2.93 Hz, each the
// dB above the flattened baseline + 10 in 0.25 dB steps) ----------
const FT8WF_HZ = 3000;
// WSJT-X CPlotter::draw: colour index = 10 * gain * dB + Zero (0..254), gain = sqrt(BinsPerPixel 4 * Avg 5 / 15) *
// 10^(0.015 * Gain); its sliders Gain and Zero go -50..+50, both 0 by default
const FT8WF_FAC = Math.sqrt(4 * 5 / 15);
let ft8WfGain = Number(recall("ft8WfGain") || 0), ft8WfZero = Number(recall("ft8WfZero") || 0);
let ft8WfMap = null;                  // RGBA of each byte value for the Gain / Zero set
const FT8WF_LUT = (() => {     // the colour index: black -> blue -> cyan -> yellow -> red
  const stops = [[0, 0, 0, 0], [0.25, 10, 30, 110], [0.5, 0, 170, 210], [0.75, 240, 230, 60], [1, 255, 60, 40]];
  const lut = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const x = Math.min(1, i / 254);
    let k = 1;
    while (k < stops.length - 1 && stops[k][0] < x) k++;
    const [x0, r0, g0, b0] = stops[k - 1], [x1, r1, g1, b1] = stops[k], f = (x - x0) / (x1 - x0 || 1);
    lut.set([r0 + (r1 - r0) * f, g0 + (g1 - g0) * f, b0 + (b1 - b0) * f], i * 3);
  }
  return lut;
})();

// One screen pixel per row as WSJT-X (CPlotter::draw), but the picture glides between the rows (a row comes every 0.4 s:
// a step of a whole pixel was seen as jerks): drawn once per row, FT8WF_MORE rows higher than its box, and moved by parts
// of a pixel FT8WF_FPS times a second with a CSS transform (the graphics card; nothing is drawn for it). The first row
// of a slot is a line across, green, red after a slot we transmitted in. Each row is mixed 1:2:1 with its neighbours
// in time, else the picture would pulse (sharp on a whole pixel, blurred between two).
// The rows are kept in a canvas of their own as a ring (FT8WF_KEEP rows, enough for the enlarged bubble), each written
// twice, FT8WF_KEEP lines apart: the picture from the newest row down is always in one piece and nothing is ever moved.
const FT8WF_KEEP = 600;               // 600 x 0.4 s = 4 min
const FT8WF_ROW_MS = 400, FT8WF_FPS = 20, FT8WF_MORE = 3;
let ft8WfOff = null, ft8WfRaf = 0, ft8WfDirty = false;   // dirty: to be drawn again, not only moved
let ft8WfHead = 0;                    // the ring's line of the newest row
let ft8WfRaw = [];                    // the last two rows as they came, newest first (the newest waits for the next one)
let ft8WfRows = [];                   // the mixed rows, newest first: {bin, edge: 0 / "tx" / "rx", p: parity}
let ft8WfLag = 0, ft8WfLagAt = 0, ft8WfTimer = 0;   // rows still above the top edge (they glide in), when counted

function ft8WfMapMake() {
  const g = 10 * FT8WF_FAC * Math.pow(10, 0.015 * ft8WfGain);
  ft8WfMap = new Uint8ClampedArray(256 * 4);
  for (let b = 0; b < 256; b++) {
    const i = Math.max(0, Math.min(254, Math.round(g * (b / 4 - 10) + ft8WfZero))) * 3;
    ft8WfMap.set([FT8WF_LUT[i], FT8WF_LUT[i + 1], FT8WF_LUT[i + 2], 255], b * 4);
  }
}
/** One row into image data at line y: the colours of its dB. */
function ft8WfPaint(data, y, w, r) {
  const o = y * w * 4;
  for (let x = 0; x < w; x++) {
    const m = r.bin[x] * 4;
    data[o + x * 4] = ft8WfMap[m]; data[o + x * 4 + 1] = ft8WfMap[m + 1]; data[o + x * 4 + 2] = ft8WfMap[m + 2]; data[o + x * 4 + 3] = 255;
  }
}
/** All kept rows coloured again (Gain / Zero changed), as WSJT-X replots. */
function ft8WfRepaint() {
  ft8WfMapMake();
  if (!ft8WfOff) return;
  const w = ft8WfOff.width, oc = ft8WfOff.getContext("2d"), img = oc.createImageData(w, FT8WF_KEEP);
  ft8WfRows.forEach((r, y) => ft8WfPaint(img.data, y, w, r));
  ft8WfHead = 0;
  oc.putImageData(img, 0, 0);
  oc.putImageData(img, 0, FT8WF_KEEP);
  ft8WfRedraw();
}

for (const [id, key] of [["ft8WfGain", "ft8WfGain"], ["ft8WfZero", "ft8WfZero"]]) {
  const el = $(id);
  el.value = key === "ft8WfGain" ? ft8WfGain : ft8WfZero;
  const set = (v) => {
    el.value = v;
    if (key === "ft8WfGain") ft8WfGain = Number(v); else ft8WfZero = Number(v);
    store(key, String(v));
    el.title = `${el.parentElement.title.split(";")[0]}: ${v}`;
    ft8WfRepaint();
  };
  el.addEventListener("input", () => set(el.value));
  el.addEventListener("dblclick", () => set(0));
}

function ft8WfRow(b64, edge, parity) {
  const box = $("ft8WfBox");
  if (box.offsetParent === null) return;                // hidden: nothing drawn
  const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  if (!ft8WfMap) ft8WfMapMake();
  if (!ft8WfOff || ft8WfOff.width !== bin.length) {
    ft8WfOff = document.createElement("canvas");
    ft8WfOff.width = bin.length;
    ft8WfOff.height = 2 * FT8WF_KEEP;
    const c0 = ft8WfOff.getContext("2d");
    c0.fillStyle = "#000";
    c0.fillRect(0, 0, bin.length, 2 * FT8WF_KEEP);
    ft8WfRows = [];
    ft8WfRaw = [];
    ft8WfHead = 0;
  }
  let e = 0;
  if (edge) {
    const now = Date.now() / 1000;
    e = ((ft8tx && ft8tx.history) || []).some((h) => h.dir === "tx" && now - h.t < 16) ? "tx" : "rx";
  }
  const [b, c = b] = ft8WfRaw;                          // the row before, and the one before it
  ft8WfRaw = [{ bin, edge: e, p: parity }];
  if (!b) return;
  ft8WfRaw.push(b);
  const r = { bin: b.bin.map((v, x) => (bin[x] + 2 * v + c.bin[x] + 2) >> 2), edge: b.edge, p: b.p };
  ft8WfRows.unshift(r);
  ft8WfRows.length = Math.min(ft8WfRows.length, FT8WF_KEEP);
  ft8WfHead = (ft8WfHead - 1 + FT8WF_KEEP) % FT8WF_KEEP;
  const oc = ft8WfOff.getContext("2d"), img = oc.createImageData(bin.length, 1);
  ft8WfPaint(img.data, 0, bin.length, r);
  oc.putImageData(img, 0, ft8WfHead);
  oc.putImageData(img, 0, ft8WfHead + FT8WF_KEEP);
  ft8WfGlide();
  ft8WfLag = ft8WfLag > 2 ? 1 : ft8WfLag + 1;           // far behind (the page was hidden): no catching up
  ft8WfRedraw();
}

/** Moves the picture on to the present moment: one row per 0.4 s, a little faster / slower when more / fewer rows wait,
 *  so rows that come unevenly (0.36-0.47 s) do not show. */
function ft8WfGlide() {
  const now = performance.now(), dt = now - ft8WfLagAt;
  ft8WfLagAt = now;
  ft8WfLag = Math.max(0, ft8WfLag - dt / FT8WF_ROW_MS * (1 + 0.25 * (ft8WfLag - 0.8)));
}

/** Draws the waterfall (and the bubble) again in the next animation frame: a new row, other colours, a resize. */
function ft8WfRedraw() {
  ft8WfDirty = true;
  if (!ft8WfRaf) ft8WfRaf = requestAnimationFrame(ft8WfFrame);
}
function ft8WfFrame() {
  ft8WfRaf = 0;
  const box = $("ft8WfBox");
  // sizes are read only when it is drawn (reading them makes the browser lay out the page); a glide step only moves it
  if (!ft8WfOff || document.hidden || (ft8WfDirty && box.offsetParent === null)) return;   // again with the next row
  ft8WfGlide();
  if (ft8WfLag > 0 && !ft8WfTimer) {
    ft8WfTimer = setTimeout(() => { ft8WfTimer = 0; if (!ft8WfRaf) ft8WfRaf = requestAnimationFrame(ft8WfFrame); }, 1000 / FT8WF_FPS);
  }
  ft8WfShow($("ft8Wf"), box);
  if (ft8WfZoomOn) {
    ft8WfShow(ft8WfZoomBox.firstChild, ft8WfZoomBox);
    if (ft8WfDirty) ft8WfZoomMarks();
  }
  ft8WfDirty = false;
}
/** One waterfall canvas in its box: drawn when needed, in real screen pixels (page zoom, display scaling; one row = one
 *  pixel on the screen, as in WSJT-X), and moved up by the rows that still glide in. */
function ft8WfShow(cv, box) {
  const k = window.devicePixelRatio || 1;
  if (ft8WfDirty) {
    const w = Math.max(1, Math.round(box.clientWidth * k)), h = Math.max(1, Math.round(box.clientHeight * k)) + FT8WF_MORE;
    if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; cv.style.height = `${h / k}px`; }
    ft8WfDraw(cv.getContext("2d"), w, h);
  }
  cv.style.transform = `translateY(${(-Math.min(ft8WfLag, FT8WF_MORE) / k).toFixed(3)}px)`;
}

/** The newest h rows, one pixel each (stretched only across), the slot lines (WSJT-X: green, red after a slot we
 *  transmitted in) and our TX slots as a yellow strip on the left edge. */
function ft8WfDraw(ctx, w, h) {
  const n = Math.min(h, FT8WF_KEEP), m = Math.min(n, ft8WfRows.length);
  ctx.imageSmoothingEnabled = true;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, w, h);
  ctx.drawImage(ft8WfOff, 0, ft8WfHead, ft8WfOff.width, n, 0, 0, w, n);
  for (let i = 0; i < m; i++) {
    if (!ft8WfRows[i].edge) continue;
    ctx.fillStyle = ft8WfRows[i].edge === "tx" ? "#ff3030" : "#00c000";
    ctx.fillRect(0, i, w, 1);
  }
  if (!ft8tx) return;
  ctx.fillStyle = "#ffd84a";
  for (let i = 0, from = -1; i <= m; i++) {             // one rectangle per slot, not per row
    const ours = i < m && ft8WfRows[i].p === ft8tx.parity;
    if (ours && from < 0) from = i;
    else if (!ours && from >= 0) { ctx.fillRect(0, from, 3, i - from); from = -1; }
  }
}

/** TX (red) and RX (green) bands of 50 Hz over the waterfall, and the 500 Hz scale. */
function ft8WfMarks() {
  const box = $("ft8WfBox");
  if (!box.querySelector(".ft8wf-scale")) {
    box.insertAdjacentHTML("beforeend", `<div class="ft8wf-scale">${[500, 1000, 1500, 2000, 2500].map((f) =>
      `<span style="left:${f / FT8WF_HZ * 100}%">${f}</span>`).join("")}</div><i class="ft8wf-m rx"></i><i class="ft8wf-m tx"></i>`);
  }
  const t = ft8tx;
  box.title = t ? "Click: TX frequency (SYNC: RX too) · right click: RX frequency" : "";
  for (const m of box.querySelectorAll(".ft8wf-m")) m.hidden = !t;   // no radio on this VFO: no TX / RX bands
  if (!t) return;
  for (const [cls, hz] of [["tx", t.audio_hz], ["rx", t.rx_hz]]) {
    const m = box.querySelector(`.ft8wf-m.${cls}`);
    m.style.left = `${hz / FT8WF_HZ * 100}%`;
    m.style.width = `${50 / FT8WF_HZ * 100}%`;
    m.title = `${cls.toUpperCase()} ${hz} Hz`;
  }
  box.classList.toggle("sync", !!t.sync);
}

function ft8WfHz(e) {
  const r = $("ft8WfBox").getBoundingClientRect();
  return Math.round(Math.max(200, Math.min(2950, (e.clientX - r.left) / r.width * FT8WF_HZ - 25)));   // centre of the 50 Hz signal
}
var FT8_TX_MIN = 200, FT8_TX_MAX = 2650;   // TX inside the radio's TX passband (ft8tx.TX_MIN / TX_MAX; from the status)
const ft8TxClamp = (hz) => Math.max(FT8_TX_MIN, Math.min(FT8_TX_MAX, hz));
$("ft8WfBox").addEventListener("click", (e) => ft8tx && ft8TxCmd({ cmd: "audio_hz", hz: ft8TxClamp(ft8WfHz(e)), which: "tx" }));
$("ft8WfBox").addEventListener("contextmenu", (e) => { e.preventDefault(); if (ft8tx) ft8TxCmd({ cmd: "audio_hz", hz: ft8WfHz(e), which: "rx" }); });
$("ft8WfBox").addEventListener("mousemove", (e) => {
  const c = $("ft8WfCur"), r = $("ft8WfBox").getBoundingClientRect(), hz = ft8WfHz(e);
  c.hidden = false;
  c.style.left = `${hz / FT8WF_HZ * 100}%`;
  c.style.width = `${50 / FT8WF_HZ * 100}%`;
  c.innerHTML = `<span>${hz} Hz</span>`;
  c.classList.toggle("flip", e.clientX - r.left > r.width - 60);
});
$("ft8WfBox").addEventListener("mouseleave", () => { $("ft8WfCur").hidden = true; });

// ---------- the small waterfall enlarged: a bubble beside it after the mouse rests on it a moment ----------
// The same rows drawn again bigger (no extra data), with the TX / RX bands, the 500 Hz scale and the mouse's 50 Hz band;
// drawn only while it is shown. It works like the small one: click = TX frequency, right click = RX. It stays while the
// mouse is on the small waterfall or on the bubble (a short way between them allowed).
const FT8WF_ZOOM_MS = 400, FT8WF_ZOOM_W = 1.6, FT8WF_ZOOM_H = 4;   // the bubble: 1.6 x wider, 4 x taller
const FT8WF_ZOOM_LEAVE_MS = 350;
let ft8WfZoomOn = false, ft8WfZoomT = 0, ft8WfZoomHz = null;
const ft8WfZoomBox = document.createElement("div");
ft8WfZoomBox.className = "ft8wf-zoom";
ft8WfZoomBox.hidden = true;
ft8WfZoomBox.title = "Click: TX frequency (SYNC: RX too) · right click: RX frequency";
ft8WfZoomBox.innerHTML = "<canvas></canvas><canvas></canvas>";   // the waterfall, the marks over it
document.body.append(ft8WfZoomBox);
function ft8WfZoomHzAt(e) {
  const r = ft8WfZoomBox.getBoundingClientRect();
  return Math.round(Math.max(200, Math.min(2950, (e.clientX - r.left) / r.width * FT8WF_HZ - 25)));
}
ft8WfZoomBox.addEventListener("mouseenter", () => clearTimeout(ft8WfZoomT));
ft8WfZoomBox.addEventListener("mousemove", (e) => { ft8WfZoomHz = ft8WfZoomHzAt(e); ft8WfZoomMarks(); });
ft8WfZoomBox.addEventListener("mouseleave", () => { ft8WfZoomHz = null; ft8WfZoomT = setTimeout(ft8WfZoomHide, FT8WF_ZOOM_LEAVE_MS); });
ft8WfZoomBox.addEventListener("click", (e) => ft8tx && ft8TxCmd({ cmd: "audio_hz", hz: ft8TxClamp(ft8WfZoomHzAt(e)), which: "tx" }));
ft8WfZoomBox.addEventListener("contextmenu", (e) => { e.preventDefault(); if (ft8tx) ft8TxCmd({ cmd: "audio_hz", hz: ft8WfZoomHzAt(e), which: "rx" }); });

function ft8WfZoomShow() {
  const r = $("ft8WfBox").getBoundingClientRect(), vw = innerWidth, vh = innerHeight;
  const w = Math.round(Math.min(r.width * FT8WF_ZOOM_W, 1000, vw - 16));
  const h = Math.round(Math.min(Math.max(r.height * FT8WF_ZOOM_H, 200), vh * 0.45));
  // above the waterfall when it fits, else below; centred on it, kept inside the window
  const top = r.top - h - 8 >= 8 ? r.top - h - 8 : Math.min(r.bottom + 8, vh - h - 8);
  const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, vw - w - 8));
  Object.assign(ft8WfZoomBox.style, { left: `${left}px`, top: `${Math.max(8, top)}px`, width: `${w}px`, height: `${h}px` });
  ft8WfZoomBox.hidden = false;
  ft8WfZoomOn = true;
  ft8WfRedraw();
}
function ft8WfZoomHide() {
  clearTimeout(ft8WfZoomT);
  ft8WfZoomOn = false;
  ft8WfZoomBox.hidden = true;
}
/** The TX / RX bands, the 500 Hz scale and the mouse's band of the bubble, on a canvas over its waterfall. */
function ft8WfZoomMarks() {
  const cv = ft8WfZoomBox.lastChild, ctx = cv.getContext("2d"), k = window.devicePixelRatio || 1;
  const w = ft8WfZoomBox.clientWidth, h = ft8WfZoomBox.clientHeight, W = Math.round(w * k), H = Math.round(h * k);
  if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
  ctx.clearRect(0, 0, W, H);
  ctx.save();
  ctx.scale(k, k);
  const x = (hz) => hz / FT8WF_HZ * w, bw = 50 / FT8WF_HZ * w;
  const band = (hz, stroke, fill, dash) => {
    ctx.setLineDash(dash || []);
    ctx.strokeStyle = stroke; ctx.lineWidth = 2;
    if (fill) { ctx.fillStyle = fill; ctx.fillRect(x(hz), 0, bw, h); }
    ctx.strokeRect(x(hz) + 1, -2, bw - 2, h + 4);
    ctx.setLineDash([]);
  };
  const t = ft8tx;
  if (t) {
    if (!t.sync) band(t.rx_hz, "#3ddc84", null, [6, 4]);
    band(t.audio_hz, "#ff4b3c", "rgba(255, 75, 60, .14)");
  }
  ctx.font = "11px ui-monospace, Consolas, monospace";
  ctx.textBaseline = "bottom";
  for (const hz of [500, 1000, 1500, 2000, 2500]) {
    ctx.fillStyle = "rgba(255, 255, 255, .3)"; ctx.fillRect(Math.round(x(hz)), h - 14, 1, 14);
    ctx.fillStyle = "rgba(255, 255, 255, .65)"; ctx.fillText(String(hz), x(hz) + 3, h - 1);
  }
  if (ft8WfZoomHz != null) {
    band(ft8WfZoomHz, "rgba(255, 255, 255, .85)", "rgba(255, 255, 255, .1)");
    const s = `${ft8WfZoomHz} Hz`, tw = ctx.measureText(s).width + 6;
    const lx = x(ft8WfZoomHz) + bw + 4 + tw > w ? x(ft8WfZoomHz) - tw - 4 : x(ft8WfZoomHz) + bw + 4;
    ctx.textBaseline = "top";
    ctx.fillStyle = "rgba(0, 0, 0, .7)"; ctx.fillRect(lx, 2, tw, 15);
    ctx.fillStyle = "#fff"; ctx.font = "700 11px ui-monospace, Consolas, monospace"; ctx.fillText(s, lx + 3, 3);
  }
  ctx.restore();
}
$("ft8WfBox").addEventListener("mouseenter", () => {
  clearTimeout(ft8WfZoomT);
  if (!ft8WfZoomOn) ft8WfZoomT = setTimeout(ft8WfZoomShow, FT8WF_ZOOM_MS);
});
$("ft8WfBox").addEventListener("mousemove", (e) => { ft8WfZoomHz = ft8WfHz(e); if (ft8WfZoomOn) ft8WfZoomMarks(); });
$("ft8WfBox").addEventListener("mouseleave", () => {
  clearTimeout(ft8WfZoomT);
  ft8WfZoomHz = null;
  if (ft8WfZoomOn) ft8WfZoomT = setTimeout(ft8WfZoomHide, FT8WF_ZOOM_LEAVE_MS);   // time to move onto the bubble
});
document.addEventListener("visibilitychange", () => { if (document.hidden) ft8WfZoomHide(); });

// ---------- the FT8 map: the station we call, with the great circle path to it (dashed) ----------
/** Centre of a 4 (or 6) character locator. */
function ft8TxLoc(g) {
  g = (g || "").toUpperCase();
  if (!/^[A-R]{2}\d{2}/.test(g)) return null;
  let lon = (g.charCodeAt(0) - 65) * 20 - 180 + Number(g[2]) * 2 + 1;
  let lat = (g.charCodeAt(1) - 65) * 10 - 90 + Number(g[3]) + 0.5;
  if (/^[A-R]{2}\d{2}[A-X]{2}/.test(g)) {
    lon += -1 + (g.charCodeAt(4) - 65) * (5 / 60) + 2.5 / 60;
    lat += -0.5 + (g.charCodeAt(5) - 65) * (2.5 / 60) + 1.25 / 60;
  }
  return { lat, lon };
}

/** Points of the great circle a -> b (spherical interpolation), longitudes unwrapped so the line does not jump at ±180°. */
function ft8TxGreatCircle(a, b, n = 96) {
  const r = Math.PI / 180, v = (p) => [Math.cos(p.lat * r) * Math.cos(p.lon * r), Math.cos(p.lat * r) * Math.sin(p.lon * r), Math.sin(p.lat * r)];
  const p = v(a), q = v(b);
  const d = Math.acos(Math.max(-1, Math.min(1, p[0] * q[0] + p[1] * q[1] + p[2] * q[2])));
  if (d < 1e-6) return [[a.lat, a.lon], [b.lat, b.lon]];
  const out = [];
  let prev = null;
  for (let i = 0; i <= n; i++) {
    const f = i / n, s1 = Math.sin((1 - f) * d) / Math.sin(d), s2 = Math.sin(f * d) / Math.sin(d);
    const x = s1 * p[0] + s2 * q[0], y = s1 * p[1] + s2 * q[1], z = s1 * p[2] + s2 * q[2];
    let lon = Math.atan2(y, x) / r;
    const lat = Math.atan2(z, Math.hypot(x, y)) / r;
    if (prev != null) while (lon - prev > 180) lon -= 360;
    if (prev != null) while (lon - prev < -180) lon += 360;
    prev = lon;
    out.push([lat, lon]);
  }
  return out;
}

function ft8TxMapPath(layer, qth) {
  const t = ft8tx;
  if (!t || !t.dx || !qth || ["done", "idle"].includes(t.state)) return;
  const s = typeof ft8St !== "undefined" ? ft8St.get(t.dx) : null;
  const pos = s && s.lat != null ? { lat: s.lat, lon: s.lon } : ft8TxLoc(t.dx_grid);
  if (!pos) return;
  const path = ft8TxGreatCircle(qth, pos);
  L.polyline(path, { color: "#ff9f1a", weight: 2.2, dashArray: "8 6", opacity: 0.95, interactive: false }).addTo(layer);
  const end = path[path.length - 1];
  L.circleMarker(end, { radius: 11, color: "#ff9f1a", weight: 2, fill: false, className: "ft8tx-ring", interactive: false }).addTo(layer);
  L.marker(end, { interactive: false, icon: L.divIcon({ className: "ft8tx-maplbl", html: `<span>${escHtml(t.dx)}</span>`, iconSize: null }) }).addTo(layer);
}

// ---------- the list of the stations heard beside the map: hidden by default ----------
function ft8ListShow(on) {
  const box = $("ft8MapList");
  box.classList.toggle("ft8-list-off", !on);
  $("ft8ListKey").classList.toggle("on", on);
  store("ft8List", on ? "1" : "0");
  if (typeof ft8Map !== "undefined" && ft8Map) setTimeout(() => ft8Map.invalidateSize(), 50);
}
$("ft8ListKey").addEventListener("click", () => ft8ListShow($("ft8MapList").classList.contains("ft8-list-off")));
ft8ListShow(recall("ft8List") === "1");

// ---------- SETTINGS › FT-897 › FT8; its level and the Output are in TX LEVEL (static/txlevel.js) ----------
async function ft8TxSetLoad() {
  try {
    const d = await ft8TxApi(null, "/api/ft8tx/settings?devices=1");
    const c = d.cfg || {};
    const list = (d.devices || []).map((x) => [x.name, `${x.name} · ${x.rate / 1000} kHz`]);
    if (c.device && !list.some((x) => x[0] === c.device)) list.unshift([c.device, `${c.device} · not found`]);
    const sel = $("ft8TxDev");
    sel.innerHTML = [["", "—"], ...list].map(([v, t]) => `<option value="${escHtml(v)}" title="${escHtml(t)}">${escHtml(t)}</option>`).join("");
    sel.value = c.device || "";
    sel.title = sel.selectedOptions[0]?.textContent || "";
    $("ft8TxGain").value = c.gain_db;
    ft8GainOut();
    $("ft8TxRetries").value = c.retries;
    $("ft8TxWatchdog").value = c.watchdog_min || 2;
    $("ft8TxAutoCqMin").value = c.auto_cq_min || 5;
    ft8TxText("ft8TxSetSt", d.devices_error ? d.devices_error : c.device ? "" : "no output chosen", !!d.devices_error || !c.device);
    $("txCardB").classList.toggle("lit", !!c.device);
  } catch (e) { ft8TxText("ft8TxSetSt", e.message, true); }
}
$("ft8TxDev").addEventListener("change", (e) => { e.target.title = e.target.selectedOptions[0]?.textContent || ""; });
$("ft8TxSave").addEventListener("click", async () => {
  const msg = $("ft8TxSetMsg");
  try {
    await ft8TxApi({ retries: Number($("ft8TxRetries").value),
      watchdog_min: Number($("ft8TxWatchdog").value), auto_cq_min: Number($("ft8TxAutoCqMin").value) },
      "/api/ft8tx/settings");
    msg.textContent = "Saved";
    ft8TxSetLoad();
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  setTimeout(() => { msg.textContent = ""; }, 3000);
});

// TEMP diagnostic (2026-12-07, FT8 map marks invisible over RDP): a click on the map's info line writes the Leaflet
// state into the note under the map, for a screenshot. Remove once the cause is found.
$("ft8MapInfo").addEventListener("click", () => {
  if (typeof ft8Map === "undefined" || !ft8Map) return;
  const box = ft8Map.getContainer().getBoundingClientRect();
  const tri = [...document.querySelectorAll("#ft8Map .ft8-tri")];
  const inBox = tri.filter((e) => { const r = e.getBoundingClientRect(); return r.width && r.left >= box.left && r.right <= box.right && r.top >= box.top && r.bottom <= box.bottom; });
  const pane = (n) => { const p = ft8Map.getPane(n); const cs = getComputedStyle(p); return `${n}:${p.childElementCount}/${cs.display}/${cs.visibility}/${p.style.transform || "-"}`; };
  const one = tri[0] ? `${tri[0].style.transform} ${getComputedStyle(tri[0]).visibility} ${getComputedStyle(tri[0]).display} ${Math.round(tri[0].getBoundingClientRect().left - box.left)},${Math.round(tri[0].getBoundingClientRect().top - box.top)}` : "-";
  $("ft8MapNote").textContent = `DIAG z${ft8Map.getZoom()} c${ft8Map.getCenter().lat.toFixed(1)},${ft8Map.getCenter().lng.toFixed(1)} ` +
    `anim${ft8Map._animatingZoom ? 1 : 0} cls[${ft8Map.getContainer().className.replace(/leaflet-/g, "")}] size${ft8Map.getSize().x}x${ft8Map.getSize().y} ` +
    `box${Math.round(box.width)}x${Math.round(box.height)} po${ft8Map.getPixelOrigin().x},${ft8Map.getPixelOrigin().y} ${pane("mapPane")} ${pane("markerPane")} ` +
    `${pane("overlayPane")} ${pane("tooltipPane")} tri${tri.length} inbox${inBox.length} st${ft8Map.hasLayer(ft8MapLay.st) ? 1 : 0} ` +
    `mode${typeof pskhMode !== "undefined" ? pskhMode : "?"} first[${one}] dpr${devicePixelRatio} hid${document.hidden ? 1 : 0}`;
});
