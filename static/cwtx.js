// ---------- DECODERS › CW › CW TX (experimental, cwtx.py): text sent as Morse by the FT-897 ----------
// Loaded after app.js; uses its globals ($, vbase, cwInfo, fmtKHz). app.js calls cwTxStatus(s) with every status of the
// selected VFO; the block is shown on the VFO that holds the radio (status "cwtx"). The server sends a keyed tone
// through the radio's DATA input (DIG); the progress line is animated here from the text's character times.

let cwTx = null;             // the last "cwtx" of the status
let cwTxErr = null;          // {text, until}: the last refused command, shown for CWTX_ERR_MS
let cwTxRaf = 0, cwTxOff = 0;   // the progress animation; the server's clock minus ours
const CWTX_ERR_MS = 10000;

async function cwTxCmd(body) {
  try {
    const r = await fetch(vbase + "/api/cwtx", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    cwTxErr = null;
    cwTxRender(d);
  } catch (e) {
    cwTxErr = { text: e.message, until: Date.now() + CWTX_ERR_MS };
    if (cwTx) cwTxRender(cwTx);
  }
}

function cwTxStatus(s) {
  const t = s.cwtx || null;
  $("cwTx").hidden = !t;
  if (t) cwTxRender(t);
  else cwTx = null;
}

function cwTxRender(t) {
  cwTx = t;
  const busy = !!t.busy, armed = !!t.armed;
  $("cwTxArm").classList.toggle("on", armed);
  $("cwTxSend").disabled = !armed || busy;
  $("cwTxStop").disabled = !busy;
  $("cwTxText").maxLength = t.max_chars || 400;
  const w = $("cwTxWpm");
  w.min = t.wpm_min || 5; w.max = t.wpm_max || 45;
  if (document.activeElement !== w) w.value = t.wpm;
  if (document.activeElement !== $("cwTxAt")) $("cwTxAt").value = t.tx_at || "vfo";
  if (!$("cwTxText").value && t.text && document.activeElement !== $("cwTxText")) $("cwTxText").value = t.text;
  const b = $("cwTx");
  b.classList.toggle("lit", armed && !busy);
  b.classList.toggle("warn", busy);
  // the status: the error, the reason TX cannot go, the carrier while sending, the reach of the tone while armed
  let info = "", tip = "", bad = false;
  if (cwTxErr && Date.now() < cwTxErr.until) { info = cwTxErr.text; bad = true; }
  else if (busy && t.job) {
    const j = t.job;
    info = `TX ${fmtKHz(j.tx_hz, 2)} kHz · ${j.wpm} WPM · ${Math.round(j.dur_s)} s`;
    tip = `Carrier ${fmtKHz(j.tx_hz, 2)} kHz = the radio's dial + a ${Math.round(j.tone)} Hz tone · ${j.dur_s} s on the air`
      + (j.bad ? ` · not sent (no Morse code): ${j.bad}` : "");
  } else if (armed && t.why) { info = t.why; bad = true; }
  else if (armed) {
    info = t.lo ? `reach ${fmtKHz(t.lo, 2)}–${fmtKHz(t.hi, 2)} kHz` : "";
    tip = "The carrier can be anywhere in this range without retuning the radio (the tone 300–2550 Hz over its dial)";
    if (t.result && t.result.startsWith("error")) { info = t.result; bad = true; }
  } else info = "off";
  const el = $("cwTxInfo");
  el.textContent = info;
  el.title = tip || info;
  el.classList.toggle("err", bad);
  if (busy && t.job) {
    if (t.now) cwTxOff = t.now * 1000 - Date.now();
    if (!cwTxRaf) cwTxRaf = requestAnimationFrame(cwTxFrame);
  } else {
    cwTxProg(null);
  }
}

/** The text going out: the characters already sent lit, the rest dim; the window follows the position. */
function cwTxProg(j, n) {
  const p = $("cwTxProg");
  if (!j) { p.textContent = ""; p.title = ""; return; }
  const from = Math.max(0, n - 40);
  p.innerHTML = `${from ? "…" : ""}<span class="sent">${escHtml(j.text.slice(from, n))}</span>${escHtml(j.text.slice(n))}`;
  p.title = j.text;
}

function cwTxFrame() {
  cwTxRaf = 0;
  const t = cwTx;
  if (!t || !t.busy || !t.job) return;
  const j = t.job;
  const el = j.t0 ? (Date.now() + cwTxOff) / 1000 - j.t0 : -1;
  let k = 0;
  while (k < j.starts_s.length && j.starts_s[k] <= el) k++;
  cwTxProg(j, k ? j.ends[k - 1] : 0);
  cwTxRaf = requestAnimationFrame(cwTxFrame);
}

function cwTxSend() {
  const text = $("cwTxText").value.trim();
  if (!text) return;
  const body = { cmd: "send", text, wpm: +$("cwTxWpm").value };
  if ($("cwTxAt").value === "station") {
    if (!cwInfo || cwInfo.freq_hz == null) {
      cwTxErr = { text: "no followed station (click a row of the table)", until: Date.now() + CWTX_ERR_MS };
      if (cwTx) cwTxRender(cwTx);
      return;
    }
    body.tx_hz = cwInfo.freq_hz;
  }
  cwTxCmd(body);
}

$("cwTxArm").addEventListener("click", () => cwTxCmd({ cmd: "arm", on: !(cwTx && cwTx.armed) }));
$("cwTxSend").addEventListener("click", cwTxSend);
$("cwTxStop").addEventListener("click", () => cwTxCmd({ cmd: "stop" }));
$("cwTxWpm").addEventListener("change", () => cwTxCmd({ cmd: "set", wpm: +$("cwTxWpm").value }));
$("cwTxAt").addEventListener("change", () => cwTxCmd({ cmd: "set", tx_at: $("cwTxAt").value }));
$("cwTxText").addEventListener("keydown", (e) => {
  e.stopPropagation();       // letters and SPACE are the page's shortcuts (SPACE = PTT) elsewhere
  if (e.key === "Enter") { e.preventDefault(); cwTxSend(); }
  else if (e.key === "Escape") { e.preventDefault(); cwTxCmd({ cmd: "stop" }); }
});
