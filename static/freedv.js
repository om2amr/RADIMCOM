// ---------- FREEDV mode: ham digital voice RADE V2 / V1 (freedv.py, lib\freedv\freedv_rx.exe) – the FREEDV tab ----------
// Loaded after app.js and uses its globals ($, st, active, vbase, escHtml, fmtMHz, sdgBlk, setBodyTab, renderAd,
// adDabInfo, tune, ensureVfoFor). app.js calls fdvStatus / fdvAdd / fdvReset / fdvLoad from its state, events and VFO
// switch, and fdvSdgBlock for the FREEDV block of SETTINGS › RADIMCOM.
// The tab: blocks STATION VERSION SIGNAL TUNING OVER, the calling frequencies, the list of overs heard.
// The AD shows the callsign like the name of a DAB station.

var fdvModeWas = null;     // FREEDV mode of this VFO in the last state: selecting it opens the tab, a restored state does not
var fdvAdSet = false;      // the AD's DAB window shows our station now
var fdvGridHtml = "";
var FDV_MAX_ROWS = 300;

/** The state as one word. */
function fdvPhase(i) {
  if (i && i.tx) return ["transmitting", "bad"];
  if (!i || i.error) return ["error", "bad"];
  if (!i.running) return ["starting", ""];
  if (i.v) return ["voice", "lit"];
  if (i.mis) return [i.mis > 0 ? "tune up" : "tune down", "warn"];
  return ["no signal", ""];
}

const fdvLen = (s) => (s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)}:${String(Math.round(s) % 60).padStart(2, "0")}`);
const fdvHz = (v) => `${v > 0 ? "+" : ""}${Math.round(v)} Hz`;

function fdvStatus(s) {
  const on = s.mode === "FREEDV" && !s.dab, wasOff = fdvModeWas === false;
  fdvModeWas = on;
  if (on && wasOff) setBodyTab("freedv");
  const i = on ? s.freedv : null;
  const ad = i && i.tx ? { label: i.tx.call, type: `RADE V${i.tx.v}`, dls: "", snr: null } : i && i.v ? { label: i.call || "FreeDV", type: `RADE V${i.v}`, dls: "", snr: i.snr } : null;
  if (ad || fdvAdSet) {
    if (JSON.stringify(ad) !== JSON.stringify(adDabInfo)) { adDabInfo = ad; renderAd(); }
    fdvAdSet = !!ad;
  }
  if (!i) return;
  const [phase, pcls] = fdvPhase(i);
  $("fdvInfo").innerHTML = `<span class="dsd-sig${pcls === "lit" ? " on" : ""}${i.tx ? " fdv-tx" : ""}">${pcls === "lit" || i.tx ? "●" : "○"} ${escHtml(phase)}</span>` +
    (i.dropped ? `<span class="dsd-dim" title="Input blocks dropped because the decoder did not keep up">${i.dropped} dropped</span>` : "");
  const err = i.error || (!i.installed ? "FreeDV decoder is not installed (lib\\freedv\\freedv_rx.exe)" : "");
  $("fdvError").textContent = err;
  $("fdvError").hidden = !err;
  for (const b of $("fdvVers").children) b.classList.toggle("active", b.dataset.ver === i.version);
  for (const b of $("fdvFreqs").children) b.classList.toggle("active", Math.abs(s.tune_hz - Number(b.dataset.f)) <= 100);
  const v1 = i.lsb ? "LSB" : "USB";
  const blocks = (i.tx ? [       // our own over (fdvtx.py): red, the same five blocks
    sdgBlk("STATION", `<span class="v" title="${escHtml(i.tx.call)}">${escHtml(i.tx.call)}</span><span>our callsign goes out</span>`, "bad",
      "SETTINGS › STATION. V2 repeats it during the over, V1 sends it at the end"),
    sdgBlk("VERSION", `<span class="v">RADE V${i.tx.v}</span><span>${i.version === "auto" ? "AUTO" : "chosen"} · ${i.tx.v === 2 ? "USB" : v1}</span>`, "bad",
      "AUTO answers in the version of the last station heard on this frequency (10 minutes), otherwise V2"),
    sdgBlk("SIGNAL", `<span class="v">–</span><span>transmitting</span>`, "", ""),
    sdgBlk("TUNING", `<span class="v">–</span><span>transmitting</span>`, "", ""),
    sdgBlk("OVER", `<span class="v">${fdvLen(i.tx.s)}</span><span>transmitting</span>`, "bad", "Length of our over. After PTT is released the end of the over still goes out, about half a second"),
  ] : [
    sdgBlk("STATION", `<span class="v" title="${escHtml(i.call || "")}">${escHtml(i.call || "–")}</span><span>${i.v || !i.call ? (i.v && !i.call ? "callsign not received yet" : i.v ? "talking now" : "–") : "last station"}</span>`,
      i.v && i.call ? "lit" : "", "Callsign sent with the voice. V2 repeats it during the over, V1 sends it only at the end"),
    sdgBlk("VERSION", `<span class="v">${i.v ? `RADE V${i.v}` : "–"}</span><span>${i.v ? (i.v === 2 ? "FreeDV 3.0+ · USB" : `FreeDV 2.x · ${v1}`) : i.version === "auto" ? "listens to V2 + V1" : `listens to ${i.version.toUpperCase()}`}</span>`,
      i.v ? "lit" : "", `Version of the signal received. V1 is expected in ${v1} on this band, V2 always in USB`),
    sdgBlk("SIGNAL", `<span class="v">${i.v ? `${Number(i.snr).toFixed(1)} dB` : "–"}</span><span>SNR in 3 kHz</span>`,
      !i.v ? "" : i.snr >= 3 ? "lit" : i.snr >= -2 ? "warn" : "bad", "SNR in 3 kHz; V2 is understandable down to about −2 dB on a fading path, V1 to about 0 dB"),
    sdgBlk("TUNING", `<span class="v">${i.v ? fdvHz(i.off) : i.mis ? (i.mis > 0 ? "▲" : "▼") : "–"}</span><span>${i.v ? "followed by AFC" : i.mis ? (i.mis > 0 ? "signal is higher" : "signal is lower") : "–"}</span>`,
      i.v ? "lit" : i.mis ? "warn" : "", "Offset of the signal from the tuned frequency. V2 is caught within about ±90 Hz, V1 within ±50 Hz"),
    sdgBlk("OVER", `<span class="v">${i.over_s != null ? fdvLen(i.over_s) : "–"}</span><span>${i.v ? "receiving" : "–"}</span>`, i.v ? "lit" : "", "Length of this over"),
  ]).join("");
  if (blocks !== fdvGridHtml) { fdvGridHtml = blocks; $("fdvGrid").innerHTML = blocks; }
}

/** The FREEDV block of SETTINGS › RADIMCOM (between DEMOD and AUDIO, like DSD). */
function fdvSdgBlock(s) {
  const i = s.freedv || {};
  const [phase, pcls] = fdvPhase(i);
  return sdgBlk("FREEDV", `<span class="v">${escHtml(i.v && i.call ? i.call : phase)}</span>` +
    (i.error ? `<span class="err">${escHtml(i.error)}</span>` : `<span>${i.v ? `V${i.v} · ${Number(i.snr).toFixed(1)} dB` : "RADE"}</span>`),
    `${pcls === "bad" ? "lit bad" : pcls === "warn" ? "lit warn" : "lit"} k-dec sdg-dsd`,
    "FreeDV decoder (RADE V2 / V1): the channel baseband in, the decoded voice out; LPF / HPF and the output take its voice");
}

function fdvAdd(r) {
  const tr = document.createElement("tr");
  tr.dataset.f = r.freq_hz;
  tr.innerHTML = `<td>${new Date(r.t * 1000).toISOString().slice(11, 19)}</td>` +
    `<td class="dsd-f" title="Tune here">${fmtMHz(r.freq_hz, 4)}</td>` +
    `<td title="${escHtml(r.call || "The callsign was not received")}"><b>${escHtml(r.call || "–")}</b></td>` +
    `<td>V${r.v}</td><td>${Number(r.snr).toFixed(1)} dB</td><td>${fdvHz(r.off)}</td><td>${fdvLen(r.dur)}</td><td></td>`;
  const tb = $("fdvRows");
  tb.prepend(tr);
  while (tb.rows.length > FDV_MAX_ROWS) tb.lastChild.remove();
  $("fdvEmpty").hidden = true;
}

function fdvReset() {
  fdvModeWas = null;
  fdvGridHtml = "";
  $("fdvGrid").innerHTML = "";
  $("fdvRows").innerHTML = "";
  $("fdvEmpty").hidden = false;
  if (typeof fdvRepReset === "function") fdvRepReset();
  if (fdvAdSet) { adDabInfo = null; fdvAdSet = false; renderAd(); }
}

async function fdvLoad(v) {
  try {
    const d = await fetch(vbase + "/api/freedv").then((r) => r.json());
    if (v !== active) return;
    $("fdvFreqs").innerHTML = (d.freqs || []).map((f) => `<button data-f="${f}" title="FreeDV calling frequency: V2 ${fmtMHz(f, 4)} MHz USB&#10;V1 ${f < 10e6 && !(f > 5.2e6 && f < 5.5e6) ? `${fmtMHz(f + 3000, 4)} MHz LSB (the same signal; leave the VFO on ${fmtMHz(f, 4)})` : `${fmtMHz(f, 4)} MHz USB`}">${fmtMHz(f, f % 1000 ? 4 : 3)}</button>`).join("");
    $("fdvRows").innerHTML = "";
    for (const r of d.history || []) fdvAdd(r);
    $("fdvEmpty").hidden = !!(d.history || []).length;
  } catch { /* an older receiver without the FREEDV mode */ }
}

const fdvPost = (body) => fetch(vbase + "/api/freedv", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).catch(() => {});

// SPEC + WF: the spectrum and the waterfall in the top third of the tab, the layout of HAMLOG (contest.css). They are
// drawn as always (no extra CPU). On until switched off.
var fdvScopeSplit = false;         // shown now: read by app.js drawMemTags
function fdvSplitApply() {
  const on = recall("fdvSplit") !== "0";
  $("fdvSplit").classList.toggle("on", on);
  $("freedvPane").parentElement.classList.toggle("fdv-split", on);
  fdvScopeSplit = on && !$("freedvPane").hidden;
  window.dispatchEvent(new Event("resize"));     // the waterfall gets its new number of rows
}
$("fdvSplit").addEventListener("click", () => {
  store("fdvSplit", recall("fdvSplit") === "0" ? "1" : "0");
  fdvSplitApply();
});
new MutationObserver(fdvSplitApply).observe($("freedvPane"), { attributes: true, attributeFilter: ["hidden"] });
fdvSplitApply();

$("fdvClear").addEventListener("click", () => {
  fdvPost({ clear: true });
  $("fdvRows").innerHTML = "";
  $("fdvEmpty").hidden = false;
});
$("fdvVers").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ver]");
  if (b) fdvPost({ version: b.dataset.ver });
});
// a calling frequency / the frequency of a row: the VFO goes there, the mode stays FREEDV
$("fdvFreqs").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-f]");
  if (!b || !st) return;
  const v = active, hz = Number(b.dataset.f);
  await ensureVfoFor(hz);
  if (!st) return;
  tune(hz);
  if (v !== active) { st.mode = "FREEDV"; renderControls(); send({ mode: "FREEDV" }); }
});
// QSO ▸ HAMLOG: the QSO of now in the NEW QSO form of HAMLOG (hamlog.js), checked and logged there (Enter). The station is
// the last one whose callsign was received; its first over (pauses up to 30 min) is the start of the QSO.
const FDV_QSO_LAST_S = 3600, FDV_QSO_PAUSE_S = 1800;
function fdvQso(d) {
  const overs = (d.history || []).filter((r) => r.call), now = Date.now() / 1000;
  if (d.v && d.call) overs.push({ t: now - (d.over_s || 0), dur: d.over_s || 0, freq_hz: st.tune_hz, call: d.call, v: d.v, snr: d.snr });
  const last = overs.pop();
  if (!last || now - last.t - last.dur > FDV_QSO_LAST_S) return null;
  let start = last.t;
  for (const r of overs.reverse()) {
    if (r.call !== last.call || Math.abs(r.freq_hz - last.freq_hz) > 1000) continue;     // another station between the overs
    if (start - r.t - r.dur > FDV_QSO_PAUSE_S) break;
    start = r.t;
  }
  return { ...last, start };
}
$("fdvLogQso").addEventListener("click", async () => {
  let d = {};
  try { d = await fetch(vbase + "/api/freedv").then((r) => r.json()); } catch { /* the form opens without the station */ }
  if (!st) return;
  const q = fdvQso(d), typed = $("hlCall").value.trim().toUpperCase();
  if (typed && !hlEdit && q && typed === q.call) { setHlOn(true); return; }     // already in the form: what was typed stays
  if (typed && !confirm(`HAMLOG has an unfinished QSO with ${typed} in the form. Replace it?`)) return;
  hlFormClear();
  hlSetFreq((q ? q.freq_hz : st.tune_hz) / 1e6);
  hlSetMode("FREEDV");
  if (q) {
    hlFreqTyped = hlModeTyped = true;               // the QSO stays on its frequency when the VFO is tuned away
    hlStart = new Date(q.start * 1000);
    $("hlCall").value = q.call;
    $("hlCmt").value = `RADE V${q.v}, SNR ${Number(q.snr).toFixed(0)} dB`;
    hlCallChanged();
  }
  setHlOn(true);
  hlMsg(q ? "from FREEDV" : "type the call", !q);
});
$("fdvRows").addEventListener("click", (e) => {
  const td = e.target.closest("td.dsd-f"), tr = td && td.parentElement;
  if (tr && st && tr.dataset.f && Number(tr.dataset.f) !== st.tune_hz) tune(Number(tr.dataset.f));
});
