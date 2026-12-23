// ---------- DECODERS › CW › CW TX (experimental, cwtx.py): text sent as Morse by the FT-897 ----------
// Loaded after app.js; uses its globals ($, vbase, cwInfo, fmtKHz). app.js calls cwTxStatus(s) with every status of the
// selected VFO; the block is shown on the VFO that holds the radio (status "cwtx"). The server sends a keyed tone
// through the radio's DATA input (DIG); the progress line is animated here from the text's character times.

let cwTx = null;             // the last "cwtx" of the status
let cwTxErr = null;          // {text, until}: the last refused command, shown for CWTX_ERR_MS
let cwTxRaf = 0, cwTxOff = 0;   // the progress animation; the server's clock minus ours
const CWTX_ERR_MS = 10000;
const CWTX_KEYS = "{CALL} {MYCALL} {RST} {NAME} {QTH} {LOC}", CWTX_ROWS = 8;
let cwTxKeys = "";           // the ready texts the buttons were built from (JSON)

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

/** The buttons of the ready texts (cwtx.py TEXTS, or as edited): a click puts the text into the field, SEND sends it. */
function cwTxButtons(texts) {
  const key = JSON.stringify(texts);
  if (key === cwTxKeys) return;
  cwTxKeys = key;
  for (const k of $("cwTxPre").querySelectorAll("button")) k.remove();
  const add = (label, title, fn) => {
    const k = document.createElement("button");
    k.className = "key small";
    k.textContent = label;
    k.title = title;
    k.addEventListener("click", fn);
    $("cwTxPre").append(k);
  };
  for (const [label, tpl] of texts) add(label, `${tpl}\nPuts this text into the field; SEND or Enter sends it`, () => cwTxInsert(tpl));
  add("EDIT…", "Change the ready texts", () => { if ($("cwTxEdit").hidden) cwTxEditOpen(); else $("cwTxEdit").hidden = true; });
}

function cwTxEditOpen() {
  const texts = (cwTx && cwTx.texts) || [];
  $("cwTxEdit").innerHTML = Array.from({ length: CWTX_ROWS }, (_x, i) => {
    const [l, t] = texts[i] || ["", ""];
    return `<div class="cwtx-row" data-row><input class="cwtx-lab" maxlength="10" spellcheck="false" autocomplete="off" placeholder="label" value="${escHtml(l)}">` +
      `<input class="cwtx-text" maxlength="200" spellcheck="false" autocomplete="off" placeholder="(no button)" value="${escHtml(t)}"></div>`;
  }).join("") + `<div class="cwtx-row"><button class="key small" data-act="save" title="Keeps the texts (data\\cwtx.json, for every browser)">SAVE</button>` +
    `<button class="key small" data-act="close" title="Closes without saving">CANCEL</button>` +
    `<button class="key small" data-act="def" title="All the texts back as they were in the beginning; your own are lost">DEFAULTS</button>` +
    `<p class="note">Filled in: ${CWTX_KEYS}. A click on a CALL of the table uses the first text with {RST}.</p></div>`;
  $("cwTxEdit").hidden = false;
}

function cwTxFail(text) {
  cwTxErr = { text, until: Date.now() + CWTX_ERR_MS };
  if (cwTx) cwTxRender(cwTx);
}

/** The call of the followed station, "" when none was decoded. */
function cwTxHeard() {
  return (cwInfo && cwInfo.station && cwInfo.station.call) || "";
}

/** RST from the skimmer's SNR: an estimate, the other station's strength over our noise. */
function cwTxRstOf(snr) {
  return snr >= 20 ? "599" : snr >= 14 ? "579" : snr >= 8 ? "559" : "539";
}

/** The report when RST is empty: of the followed station, unless HIS CALL is somebody else; then 599. */
function cwTxRstAuto() {
  const heard = cwTxHeard(), his = $("cwTxHis").value.trim().toUpperCase();
  return heard && (!his || his === heard) ? cwTxRstOf(cwInfo.snr_db) : "599";
}

/** A ready text with its {…} filled in, into the text field; what is missing is said instead. */
async function cwTxInsert(tpl) {
  let s;
  try { s = await satFetch("/api/station"); } catch (e) { cwTxFail(e.message); return; }
  const plain = (x) => String(x || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim().toUpperCase();   // Košice -> KOSICE
  const v = { CALL: plain($("cwTxHis").value) || cwTxHeard(), MYCALL: plain(s.callsign), NAME: plain(s.name), QTH: plain(s.qth), LOC: plain(s.locator),
    RST: (plain($("cwTxRst").value) || cwTxRstAuto()).replace(/^599$/, "5NN") };
  const miss = Object.keys(v).find((k) => tpl.includes(`{${k}}`) && !v[k]);
  if (miss) {
    cwTxFail(miss === "CALL" ? "no call decoded: write it into HIS CALL" : `${miss === "MYCALL" ? "callsign" : miss} not set (SETTINGS › STATION)`);
    if (miss === "CALL") $("cwTxHis").focus();
    return;
  }
  cwTxErr = null;
  $("cwTxText").value = tpl.replace(/\{(\w+)\}/g, (_m, k) => v[k]);
  $("cwTxText").focus();       // Enter = SEND
  if (cwTx) cwTxRender(cwTx);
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
  cwTxButtons(t.texts || []);
  const heard = cwTxHeard();
  if ($("cwTxHis").placeholder !== heard) $("cwTxHis").placeholder = heard;
  const rst = cwTxRstAuto();
  if ($("cwTxRst").placeholder !== rst) $("cwTxRst").placeholder = rst;
  for (const r of cwRows.values()) {              // the calls of the table that a click takes over
    const td = r.cells[1], pick = !!td.dataset.call;
    if (td.classList.contains("cwtx-pick") === pick) continue;
    td.classList.toggle("cwtx-pick", pick);
    td.title = pick ? "Click: into HIS CALL and RST of CW TX, the report text into its field; the station is followed" : "";
  }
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
      cwTxFail("no followed station (click a row of the table)");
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
$("cwTxEdit").addEventListener("keydown", (e) => e.stopPropagation());
$("cwTxEdit").addEventListener("click", async (e) => {
  const act = e.target.dataset.act;
  if (act === "close") { $("cwTxEdit").hidden = true; return; }
  if (act !== "save" && act !== "def") return;
  const texts = act === "def" ? [] : [...$("cwTxEdit").querySelectorAll("[data-row]")].map((r) => [...r.querySelectorAll("input")].map((x) => x.value));
  await cwTxCmd({ cmd: "set", texts });
  if (!cwTxErr) $("cwTxEdit").hidden = true;       // refused: the reason is in the head, the edits stay
});
for (const id of ["cwTxHis", "cwTxRst"]) $(id).addEventListener("keydown", (e) => e.stopPropagation());
// A click on a CALL of the station table: that station into HIS CALL and RST, the report (the first text with {RST})
// into the text field, and the station followed (AT STATION). Nothing is sent. In the capture phase, so the row does not open or close; without the radio on this VFO the click opens the row as elsewhere.
$("cwStBody").addEventListener("click", (e) => {
  const td = e.target.closest("td.call"), call = td && td.dataset.call;
  if (!cwTx || !call || !cwInfo) return;
  const id = [...cwRows].find(([, r]) => r.tr === td.parentNode)?.[0];
  const c = cwInfo.channels.find((x) => x.id === id);
  if (!c) return;
  e.stopPropagation();
  $("cwTxHis").value = call;
  $("cwTxRst").value = cwTxRstOf(c.snr_db);
  const rep = (cwTx.texts || []).find(([, t]) => t.includes("{RST}"));
  if (rep) cwTxInsert(rep[1]);
  cwPost({ action: "follow", id });
}, true);
$("cwTxText").addEventListener("keydown", (e) => {
  e.stopPropagation();       // letters and SPACE are the page's shortcuts (SPACE = PTT) elsewhere
  if (e.key === "Enter") { e.preventDefault(); cwTxSend(); }
  else if (e.key === "Escape") { e.preventDefault(); cwTxCmd({ cmd: "stop" }); }
});
