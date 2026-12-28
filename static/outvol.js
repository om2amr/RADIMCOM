// SETTINGS › FT-897 › TX LEVEL › Volume: the Windows volume of the radio's output (outvol.py). It scales FT8, MIC
// and TUNE after RADIMCOM's own levels, so the TX meter does not see it; "Optimal" is the lowest volume that still
// gives full PO with TONE, kept per output. Asked every 2 s only while SETTINGS › FT-897 is open (rigPanelOpen, rig.js);
// nothing runs otherwise. Uses the globals $, vbase and rigPanelOpen of app.js / rig.js.

const OUTVOL_POLL_MS = 2000, OUTVOL_OK_DB = 1.0;   // within ±1 dB of the optimum = green
let outVolData = null;

/** The volume is up by itself: MIC armed in FM (outvol.FmVolume). A server older than this page does not say it. */
function outVolUp() {
  const d = outVolData || {};
  if (d.fm_up !== undefined) return !!d.fm_up;
  const h = txNowVfo();
  return !!(h && h.s.mode === "FM" && h.s.mictx && h.s.mictx.armed && d.db != null && d.db > -0.5 && d.optimal_db != null && d.optimal_db < -1);
}

async function outVolApi(body) {
  const r = await fetch(vbase + "/api/outvol", body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

const outVolFmt = (db) => (db == null ? "—" : `${db.toFixed(1).replace("-", "−")} dB`);

function outVolShow(d) {
  outVolData = d;
  const sl = $("outVol"), opt = $("outVolOpt"), ok = d && d.db != null && !d.error;
  const up = outVolUp();
  sl.disabled = !ok || up;                    // FM: it moves by itself, not by hand
  if (ok && document.activeElement !== sl) {
    sl.min = Math.ceil(d.min_db * 2) / 2;     // whole 0.5 dB steps from the card's range (e.g. -65.2 → -65.0)
    sl.max = Math.floor(d.max_db * 2) / 2;
    sl.value = d.db;
  }
  if (document.activeElement !== opt) opt.value = d && d.optimal_db != null ? d.optimal_db : "";
  outVolPaint(ok ? (document.activeElement === sl ? Number(sl.value) : d.db) : null);
  $("outVolUse").disabled = !(ok && d.optimal_db != null) || up;
  const msg = $("outVolMsg");
  if (d && d.error) { msg.textContent = d.error; msg.title = d.error; }
  else if (msg.dataset.keep !== "1") { msg.textContent = d && d.mute ? "MUTED in Windows" : ""; msg.title = msg.textContent; }
}

/** The value in the colour of its distance from the optimum. */
function outVolPaint(db) {
  const out = $("outVolV"), o = outVolData && outVolData.optimal_db;
  const up = db != null && outVolUp();
  out.textContent = outVolFmt(db) + (up ? " · FM" : "");
  out.classList.remove("ov-ok", "ov-hi", "ov-lo");
  let tip = "Windows volume of the output";
  if (up) {
    out.classList.add("ov-ok");
    tip = "0 dB by itself: MIC is armed in FM (the CTCSS / DCS tone needs it, the voice is lowered by as much). Back in every other mode and with MIC off";
  } else if (db != null && o != null) {
    const d = db - o;
    out.classList.add(Math.abs(d) <= OUTVOL_OK_DB ? "ov-ok" : d > 0 ? "ov-hi" : "ov-lo");
    tip += Math.abs(d) <= OUTVOL_OK_DB ? ": at the optimal value" : d > 0 ? `: ${d.toFixed(1)} dB over the optimum (the radio's input overdriven, no more power)` : `: ${(-d).toFixed(1)} dB under the optimum (less power)`;
  }
  out.title = tip;
}

function outVolMsg(text) {
  const msg = $("outVolMsg");
  msg.textContent = msg.title = text;
  msg.dataset.keep = "1";
  setTimeout(() => { msg.dataset.keep = ""; if (outVolData) outVolShow(outVolData); }, 3000);
}

async function outVolLoad() {
  try { outVolShow(await outVolApi()); } catch (e) { outVolShow({ error: e.message }); }
}

async function outVolPost(body, done) {
  try {
    outVolShow(await outVolApi(body));
    if (done) outVolMsg(done);
  } catch (e) { outVolMsg(e.message); }
}

$("outVol").addEventListener("input", (e) => outVolPaint(Number(e.target.value)));
$("outVol").addEventListener("change", (e) => outVolPost({ db: Number(e.target.value) }));
$("outVolOpt").addEventListener("change", (e) => outVolPost({ optimal_db: e.target.value === "" ? null : Number(e.target.value) }, "Optimal saved"));
$("outVolUse").addEventListener("click", () => outVolPost({ apply_optimal: true }, "Set to the optimal value"));
setInterval(() => { if (typeof rigPanelOpen === "function" && rigPanelOpen()) outVolLoad(); }, OUTVOL_POLL_MS);
