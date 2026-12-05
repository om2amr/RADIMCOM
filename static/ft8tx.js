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

/** A command; a refusal is shown in the status chip of the TX bar (with the reason in the tooltip). */
async function ft8TxCmd(body) {
  try {
    ft8TxRender(await ft8TxApi(body));
  } catch (e) {
    ft8TxText("ft8TxSt", e.message, true);
  }
}

function ft8TxStatus(s) {
  ft8tx = s.ft8tx || null;
  $("ft8Tx").hidden = !ft8tx;
  if (ft8tx) ft8TxRender(ft8tx);
  else ft8TxProgStop();
  // the map draws the path to the station we call: again when it changes or the QSO ends
  const dx = ft8tx && ft8tx.dx && !["done", "idle"].includes(ft8tx.state) ? ft8tx.dx : null;
  if (dx !== ft8TxDxDrawn) {
    ft8TxDxDrawn = dx;
    if (typeof renderFt8Map === "function") renderFt8Map();
  }
}

const FT8TX_STEP = { cq: "CQ", call: "Tx1 · GRID", report: "Tx2 · REPORT", rreport: "Tx3 · R+REPORT", rr73: "Tx4 · RR73",
  "73": "Tx5 · 73", done: "DONE", idle: "GAVE UP" };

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
  const tx = !!t.tx, armed = !!t.armed;
  const bar = $("ft8TxB");
  bar.classList.toggle("bad", tx);
  bar.classList.toggle("warn", armed && !tx);
  // status chip: TX now / armed / why it cannot / why it went off
  let chip = "OFF", err = false;
  if (tx) chip = "TRANSMITTING";
  else if (t.busy) chip = "KEYING…";
  else if (armed) chip = `ON${t.watchdog_left != null ? ` · watchdog ${Math.floor(t.watchdog_left / 60)}:${String(t.watchdog_left % 60).padStart(2, "0")}` : ""}`;
  else if (t.why) { chip = t.why; err = true; }
  else if (t.why_off) { chip = t.why_off; err = t.why_off.startsWith("error"); }
  ft8TxText("ft8TxSt", chip, err);
  $("ft8TxEnable").classList.toggle("on", armed);
  $("ft8TxTune").classList.toggle("on", t.kind === "tune" && (armed || t.busy));
  $("ft8TxCq").classList.toggle("on", t.state === "cq" && armed);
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
  $("ft8TxAuto").classList.toggle("on", !!t.auto_answer);
  const next = t.busy && t.tx_msg ? t.tx_msg : t.next_msg;
  ft8TxText("ft8TxNext", next ? `${t.busy ? "▶ " : "NEXT "}${next}` : "");
  $("ft8TxNext").classList.toggle("tx", !!t.busy);
  // QSO: the partner in the title, the messages as a table (time, TX / our SNR, message)
  $("ft8QsoB").classList.toggle("lit", !!t.dx && !["done", "idle"].includes(t.state));
  const km = t.dx_km != null ? `${t.dx_km.toLocaleString("en")} km` : "";
  ft8TxText("ft8QsoDx", t.dx ? `${t.dx}${t.dx_grid ? ` · ${t.dx_grid}` : ""}${km ? ` · ${km}` : ""} · ${t.rst_sent || "—"} / ${t.rst_rcvd || "—"}` : "");
  $("ft8QsoDx").title = t.dx ? `${t.dx} ${t.dx_grid || ""}${km ? ` ${km}` : ""} · report sent ${t.rst_sent || "—"} / received ${t.rst_rcvd || "—"}` : "";
  ft8TxText("ft8QsoSt", t.state ? `${FT8TX_STEP[t.state] || t.state}${t.tries && !["cq", "done", "idle"].includes(t.state) ? ` · ${t.tries}/${t.retries}` : ""}` : "");
  $("ft8QsoHist").innerHTML = (t.history || []).slice().reverse().map((h) => {
    const snr = h.snr != null ? `${h.snr > 0 ? "+" : ""}${h.snr}` : "";
    const me = h.dir === "rx" && t.my_call && h.msg.split(/\s+/)[0] === t.my_call;   // calling us: red, ours (TX): yellow
    const data = me && h.slot ? ` data-msg="${escHtml(h.msg)}" data-snr="${h.snr ?? 0}" data-time="${escHtml(h.slot)}" data-df="${h.df ?? ""}"` : "";
    return `<div class="${h.dir}${me ? " me" : ""}"${data} title="${escHtml(`${ft8Utc(h.t)} ${h.dir.toUpperCase()} ${h.msg}${snr ? ` ${snr} dB` : ""}`)}">` +
      `<span>${ft8Utc(h.t)}</span><span>${h.dir === "tx" ? "TX" : h.dir === "note" ? "··" : snr || "RX"}</span>` +
      `<span class="hz">${h.df ?? ""}</span><span>${escHtml(h.msg)}</span></div>`;
  }).join("") || `<div class="muted">CQ, or double click a decode to call that station</div>`;
  // QSO LOG (folded by default)
  $("ft8LogKey").textContent = `QSO LOG${t.n_logged ? ` ${t.n_logged}` : ""}`;
  ft8TxText("ft8LogN", t.n_logged > (t.logged || []).length ? `newest ${(t.logged || []).length} of ${t.n_logged}` : `${t.n_logged || 0} QSO`);
  $("ft8Log").innerHTML = (t.logged || []).map((l) => {
    const d = `${l.date.slice(0, 4)}-${l.date.slice(4, 6)}-${l.date.slice(6, 8)}`, tm = `${l.time.slice(0, 2)}:${l.time.slice(2, 4)}`;
    const f = l.freq_hz ? `${(l.freq_hz / 1e6).toFixed(3)}` : "";
    const km = l.km != null ? `${l.km.toLocaleString("en")} km` : "";
    const full = `${d} ${tm} UTC ${l.call} ${l.grid}${km ? ` ${km}` : ""} sent ${l.sent} rcvd ${l.rcvd}${f ? ` ${f} MHz` : ""}`;
    return `<div class="log" title="${escHtml(full)}"><span>${d.slice(5)} ${tm}</span><span>${escHtml(l.call)}</span>` +
      `<span>${escHtml(`${l.sent}/${l.rcvd} ${l.grid}${km ? ` ${km}` : ""}`)}</span><span>${f}</span></div>`;
  }).join("") || `<div class="muted">No QSO yet</div>`;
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
  const w = tr.dataset.msg.split(/\s+/), t = ft8tx;
  tr.classList.toggle("to-me", !!(t && t.my_call && w[0] === t.my_call));
  tr.classList.toggle("from-dx", !!(t && t.dx && w[1] === t.dx && w[0] !== t.my_call));
  tr.classList.toggle("at-rx", !!(t && Math.abs(Number(tr.dataset.df) - t.rx_hz) <= 25));
  const worked = ft8Worked[tr.dataset.band];
  for (const sp of tr.querySelectorAll("td.msg .t-call")) {
    const on = !!worked && worked.has(sp.textContent.replace(/[<>]/g, ""));
    sp.classList.toggle("worked", on);
    sp.title = on ? `${sp.textContent}: QSO in the log on ${tr.dataset.band}` : "";
  }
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

// a double click on a message to us in the QSO window answers it (the same as on its decode)
$("ft8QsoHist").addEventListener("dblclick", (e) => {
  const r = e.target.closest("[data-msg]");
  if (!r || !ft8tx) return;
  window.getSelection()?.removeAllRanges();
  ft8TxCmd({ cmd: "answer", msg: r.dataset.msg, snr: Number(r.dataset.snr), time: r.dataset.time, df: r.dataset.df === "" ? null : Number(r.dataset.df) });
});

$("ft8Rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-msg]");
  if (!tr || !ft8tx || !e.shiftKey) return;
  window.getSelection()?.removeAllRanges();
  ft8TxCmd({ cmd: "audio_hz", hz: Number(tr.dataset.df), which: "tx" });
});
$("ft8TxEnable").addEventListener("click", () => ft8TxCmd({ cmd: "enable", on: !(ft8tx && ft8tx.armed) }));
$("ft8TxHalt").addEventListener("click", () => ft8TxCmd({ cmd: "halt" }));
$("ft8TxCq").addEventListener("click", () => ft8TxCmd({ cmd: "cq", parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxTune").addEventListener("click", () => ft8TxCmd({ cmd: "tune", on: !(ft8tx && ft8tx.kind === "tune" && (ft8tx.armed || ft8tx.busy)) }));
$("ft8TxSend").addEventListener("click", () => ft8TxCmd({ cmd: "send", msg: $("ft8TxMsg").value, parity: ft8tx ? ft8tx.parity : 0 }));
$("ft8TxSync").addEventListener("click", () => ft8TxCmd({ cmd: "sync", on: !(ft8tx && ft8tx.sync) }));
$("ft8TxSkip").addEventListener("click", () => ft8TxCmd({ cmd: "skip_grid", on: !(ft8tx && ft8tx.skip_grid) }));
$("ft8TxAuto").addEventListener("click", () => ft8TxCmd({ cmd: "auto_answer", on: !(ft8tx && ft8tx.auto_answer) }));
$("ft8TxMsg").addEventListener("keydown", (e) => { if (e.key === "Enter") $("ft8TxSend").click(); e.stopPropagation(); });
document.querySelector("#ft8Tx .ft8tx-par").addEventListener("click", (e) => {
  const b = e.target.closest("[data-par]");
  if (b) ft8TxCmd({ cmd: "parity", parity: Number(b.dataset.par) });
});
for (const [id, which] of [["ft8TxHz", "tx"], ["ft8RxHz", "rx"]]) {
  $(id).addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") e.target.blur(); });
  $(id).addEventListener("change", () => ft8TxCmd({ cmd: "audio_hz", hz: Number($(id).value), which }));
}
$("ft8LogKey").addEventListener("click", () => {
  const show = $("ft8LogB").hidden;
  $("ft8LogB").hidden = !show;
  $("ft8LogKey").classList.toggle("on", show);
  store("ft8QsoLog", show ? "1" : "0");
});
if (recall("ft8QsoLog") === "1") $("ft8LogKey").click();

// ---------- the audio waterfall 0-3 kHz (rows from ft8.py every 0.5 s: 480 bins of 6.25 Hz, 0.25 dB steps) ----------
const FT8WF_HZ = 3000;
const FT8WF_LUT = (() => {     // 0..30 dB above the noise: black -> blue -> cyan -> yellow -> red
  const stops = [[0, 0, 0, 0], [0.25, 10, 30, 110], [0.5, 0, 170, 210], [0.75, 240, 230, 60], [1, 255, 60, 40]];
  const lut = new Uint8ClampedArray(256 * 3);
  for (let i = 0; i < 256; i++) {
    const x = Math.min(1, i / 120);   // 120 steps = 30 dB
    let k = 1;
    while (k < stops.length - 1 && stops[k][0] < x) k++;
    const [x0, r0, g0, b0] = stops[k - 1], [x1, r1, g1, b1] = stops[k], f = (x - x0) / (x1 - x0 || 1);
    lut.set([r0 + (r1 - r0) * f, g0 + (g1 - g0) * f, b0 + (b1 - b0) * f], i * 3);
  }
  return lut;
})();

// Two 15 s cycles: 60 rows of 0.5 s (+1 sliding in) in a small canvas of their own, one pixel per bin and row. Like the
// GRAVES waterfall it moves smoothly: every animation frame draws it shifted by the part of a row that has passed since
// the newest row came, so it does not jump by whole rows. The row times are smoothed (the events come with a jitter).
const FT8WF_ROWS = 60, FT8WF_ROW_S = 0.5;
let ft8WfOff = null, ft8WfAt = 0, ft8WfRaf = 0;
let ft8WfN = 0, ft8WfEdges = [];      // rows received, the row numbers with a slot edge (red line)
let ft8WfPar = [];                    // slot parity of each row, newest first (the TX slot strip on the left edge)

function ft8WfRow(b64, edge, parity) {
  const box = $("ft8WfBox");
  if (!ft8tx || box.offsetParent === null) return;      // hidden: nothing drawn
  const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  if (!ft8WfOff || ft8WfOff.width !== bin.length) {
    ft8WfOff = document.createElement("canvas");
    ft8WfOff.width = bin.length;
    ft8WfOff.height = FT8WF_ROWS + 1;
  }
  const oc = ft8WfOff.getContext("2d");
  oc.drawImage(ft8WfOff, 0, 1);                         // older rows move down, the oldest falls out
  const img = oc.createImageData(bin.length, 1);
  for (let x = 0; x < bin.length; x++) {
    const v = bin[x] * 3;
    img.data.set([FT8WF_LUT[v], FT8WF_LUT[v + 1], FT8WF_LUT[v + 2], 255], x * 4);
  }
  oc.putImageData(img, 0, 0);
  ft8WfN++;
  if (edge) ft8WfEdges.push(ft8WfN);
  ft8WfEdges = ft8WfEdges.filter((n) => ft8WfN - n <= FT8WF_ROWS);
  ft8WfPar.unshift(parity);
  ft8WfPar.length = Math.min(ft8WfPar.length, FT8WF_ROWS + 1);
  // the time of this row: the last one + 0.5 s, pulled gently towards the arrival (hard only after a pause)
  const now = performance.now() / 1000, want = ft8WfAt + FT8WF_ROW_S;
  ft8WfAt = Math.abs(now - want) > 0.3 ? now : want + 0.1 * (now - want);
  if (!ft8WfRaf) ft8WfRaf = requestAnimationFrame(ft8WfFrame);
}

function ft8WfFrame() {
  ft8WfRaf = 0;
  const box = $("ft8WfBox");
  if (!ft8tx || !ft8WfOff || box.offsetParent === null || document.hidden) return;   // again with the next row
  ft8WfRaf = requestAnimationFrame(ft8WfFrame);
  const cv = $("ft8Wf"), w = box.clientWidth, h = box.clientHeight;
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  const rowH = h / FT8WF_ROWS;
  const f = Math.max(0, Math.min(1, (performance.now() / 1000 - ft8WfAt) / FT8WF_ROW_S));
  const ctx = cv.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  // the newest row slides in from the top during its 0.5 s, the oldest slides out at the bottom
  ctx.drawImage(ft8WfOff, 0, 0, ft8WfOff.width, FT8WF_ROWS + 1, 0, -(1 - f) * rowH, w, (FT8WF_ROWS + 1) * rowH);
  // our TX slots (EVEN / ODD): a yellow strip on the very left edge beside their rows
  ctx.fillStyle = "#ffd84a";
  for (let i = 0; i < ft8WfPar.length; i++) {
    if (ft8WfPar[i] !== ft8tx.parity) continue;
    const y0 = -(1 - f) * rowH + i * rowH;
    ctx.fillRect(0, Math.floor(y0), 3, Math.ceil(y0 + rowH) - Math.floor(y0));
  }
  // slot edges: a red line under the first row of the new slot, moving with the rows
  if (ft8WfEdges.length) {
    ctx.strokeStyle = "rgba(255, 48, 48, .8)";
    ctx.lineWidth = 0.6;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    for (const n of ft8WfEdges) {
      const y = Math.round(-(1 - f) * rowH + (ft8WfN - n + 1) * rowH) + 0.5;
      if (y >= 0 && y < h) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
    }
    ctx.stroke();
    ctx.setLineDash([]);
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
$("ft8WfBox").addEventListener("click", (e) => ft8TxCmd({ cmd: "audio_hz", hz: ft8WfHz(e), which: "tx" }));
$("ft8WfBox").addEventListener("contextmenu", (e) => { e.preventDefault(); ft8TxCmd({ cmd: "audio_hz", hz: ft8WfHz(e), which: "rx" }); });
$("ft8WfBox").addEventListener("mousemove", (e) => {
  const c = $("ft8WfCur"), r = $("ft8WfBox").getBoundingClientRect(), hz = ft8WfHz(e);
  c.hidden = false;
  c.style.left = `${hz / FT8WF_HZ * 100}%`;
  c.style.width = `${50 / FT8WF_HZ * 100}%`;
  c.innerHTML = `<span>${hz} Hz</span>`;
  c.classList.toggle("flip", e.clientX - r.left > r.width - 60);
});
$("ft8WfBox").addEventListener("mouseleave", () => { $("ft8WfCur").hidden = true; });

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

// ---------- SETTINGS › FT-897 › FT8 TX AUDIO ----------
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
    $("ft8TxRetries").value = c.retries;
    ft8TxText("ft8TxSetSt", d.devices_error ? d.devices_error : c.device ? "" : "no output chosen", !!d.devices_error || !c.device);
    $("ft8TxSetB").classList.toggle("lit", !!c.device);
  } catch (e) { ft8TxText("ft8TxSetSt", e.message, true); }
}
$("ft8TxDev").addEventListener("change", (e) => { e.target.title = e.target.selectedOptions[0]?.textContent || ""; });
$("ft8TxSave").addEventListener("click", async () => {
  const msg = $("ft8TxSetMsg");
  try {
    await ft8TxApi({ device: $("ft8TxDev").value, gain_db: Number($("ft8TxGain").value), retries: Number($("ft8TxRetries").value) },
      "/api/ft8tx/settings");
    msg.textContent = "Saved";
    ft8TxSetLoad();
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  setTimeout(() => { msg.textContent = ""; }, 3000);
});
