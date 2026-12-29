// TX row of the VFO window: while the VFO transmits (FT-897 PTT, MIC, FT8, TUNE), the RF GAIN row turns into TX and
// its bar shows the modulation: the peak of the audio going to the radio (s.tx_mod, dBFS, txaudio.level() on the
// server). Colours as the ADC bar: blue too quiet, green, amber close to full scale, red at full scale.
// Called by renderVfoDisplaysNow (app.js) after the RF GAIN row is drawn.

const TXM_LO = -40;               // dBFS at the left end of the bar
const TXM_QUIET = -30, TXM_HOT = -6, TXM_CLIP = -1;

function txmRow(row, s, txHere) {
  const foot = row.querySelector(".vfo-rf")?.closest(".vfo-foot");
  if (!foot) return;
  const lbl = foot.querySelector(".vfo-rf span"), rf = foot.querySelector(".vfo-rf input"), gain = foot.querySelector(".vfo-gain");
  let bar = foot.querySelector(".vfo-mod");
  if (!txHere) {
    if (foot.classList.contains("txm")) {
      foot.classList.remove("txm");
      lbl.textContent = "RF GAIN";
      rf.hidden = false;
      if (bar) bar.hidden = true;
      gain.classList.remove("hot", "clip", "quiet");
      foot.title = "";
    }
    return;
  }
  if (!bar) {
    bar = document.createElement("div");
    bar.className = "vfo-adc vfo-mod";
    rf.after(bar);                // inside the label (display: contents): the middle cell of the row's grid
  }
  foot.classList.add("txm");
  foot.classList.remove("clip");
  lbl.textContent = "TX MOD";
  rf.hidden = true;
  bar.hidden = false;
  const lvl = s.tx_mod, pos = (db) => `${(Math.max(0, Math.min(1, (db - TXM_LO) / -TXM_LO)) * 100).toFixed(1)}%`;
  bar.style.setProperty("--p", lvl == null ? "0%" : pos(lvl));
  bar.style.setProperty("--z1", pos(TXM_QUIET));
  bar.style.setProperty("--z2", pos(TXM_HOT));
  bar.style.setProperty("--z3", pos(TXM_CLIP));
  const zone = lvl == null ? "" : lvl > TXM_CLIP ? "clip" : lvl > TXM_HOT ? "hot" : lvl < TXM_QUIET ? "quiet" : "";
  gain.classList.remove("hot", "clip", "quiet");
  if (zone) gain.classList.add(zone);
  gain.textContent = lvl == null ? "---" : `${minusSign(lvl.toFixed(1))} dBFS`;
  // TUNE looks for the most power with the ALC at almost 0 (txauto.py): the DRIVE tried (amber) and found (green)
  const au = s.tx_auto;
  if (au && au.db != null && (au.state === "search" || au.state === "done")) {
    gain.classList.remove("hot", "clip", "quiet");
    if (au.state === "search") gain.classList.add("hot");
    gain.textContent = `${au.what || "DRV"} ${minusSign(au.db.toFixed(1))}`;       // FDV: TUNE of the FREEDV tab
    if (!hovered(foot)) foot.title = gain.title = au.state === "search" ? `TUNE looks for the most power with the ALC at ${au.max ? `${au.max} at most` : "0"}: ${au.what === "FDV" ? "FREEDV" : "DRIVE"} ${minusSign(au.db)} dB now`
      : `TUNE saved ${minusSign(au.msg)}`;
    return;
  }
  // after the Windows volume of the output (s.tx_vol, outvol.py): what the radio's DATA input gets
  const v = s.tx_vol;
  const after = lvl == null || !v ? ""
    : v.mute ? "\nWindows: the output is MUTED, the radio gets nothing"
    : `\nafter the Windows volume ${minusSign(v.db.toFixed(1))} dB: ~${minusSign((lvl + v.db).toFixed(1))} dBFS to the radio`;
  const cut = (s.mictx && s.mictx.alc_cut) || (s.ft8tx && s.ft8tx.alc_cut);      // less level because of the ALC (txauto.py)
  const tip = lvl == null ? "TX MOD: no audio is being sent to the radio (CAT / PTT only)"
    : `TX modulation: peak of the audio to the radio ${minusSign(lvl.toFixed(1))} dBFS${after}\n` + (cut ? `${cut} dB under the set level, because the ALC was too high\n` : "") +
      `blue under ${TXM_QUIET} dBFS too quiet, amber over ${TXM_HOT} dBFS, red at full scale (the sound card clips)`;
  if (!hovered(foot)) foot.title = gain.title = tip;
}

// PO row of the VFO window: while the FT-897 held by this VFO transmits, the ADC row (meaningless then) shows the
// radio's PO meter (s.rig_po, 0-15 as its own meter, read once a second with the TX status) and its HIGH SWR flag
// (s.rig_high_swr: the FT-897 CAT gives no SWR value, only this flag). Called after renderVfoAdc, which restores the
// bar, the value and the tooltip of the ADC row by itself; this only puts back the label.
// With TX meter = ALC (SETTINGS › FT-897) the row is the radio's ALC meter instead (s.rig_alc 0-15, there only then; CAT
// 0xBD, 5 times a second): green 0, amber from 1 up. HIGH SWR shows in its value too.
const TXP_FULL = 15;
const TXA_FULL = 10;              // ALC at the right end of the bar

let txaSeen = 0;                 // the failed search of the level already told
function txpRow(row, s, txHere) {
  const au = s.tx_auto;
  if (au && au.state === "fail" && au.t > txaSeen) {
    if (Date.now() / 1000 - au.t < 60) adError(au.msg);
    txaSeen = au.t;
  }
  const foot = row.querySelector(".vfo-adcrow");
  if (!foot) return;
  const lbl = foot.querySelector(".vfo-lbl"), bar = foot.querySelector(".vfo-adc"), val = foot.querySelector(".vfo-adcv");
  if (!txHere) {
    if (foot.classList.contains("txp")) {
      foot.classList.remove("txp", "swr");
      lbl.textContent = "ADC";
    }
    return;
  }
  foot.classList.add("txp");
  const isAlc = "rig_alc" in s, alc = s.rig_alc;
  lbl.textContent = isAlc ? "ALC" : "PWR";
  const po = s.rig_po, high = !!s.rig_high_swr;
  foot.classList.toggle("swr", high);
  // the lit part snapped to the gap between segments (period 7 px, as renderVfoAdc); all segments red (transmitting)
  const wpx = Math.round(bar._w || bar.clientWidth) || 100;
  const px = po == null ? 0 : Math.max(0, Math.round((isAlc ? Math.min(1, (alc || 0) / TXA_FULL) : pwrPos(pwrWatts(po))) * wpx / 7) * 7 - 1);   // watts on the PWR scale (pwrscale.js)
  bar.style.setProperty("--p", `${px}px`);
  bar.style.setProperty("--z1", "0px");
  bar.style.setProperty("--z2", "0px");
  bar.style.setProperty("--z3", isAlc ? "100%" : "0px");       // ALC: all segments amber
  if (isAlc) {
    val.className = `vfo-adcv${high ? " clip" : alc > 0 ? " hot" : alc == null ? "" : " ok"}`;
    val.textContent = high ? "HIGH SWR" : alc ?? "---";
    const tip = (alc == null ? "ALC: no value from the radio (it comes about a second after PTT)"
      : `FT-897 ALC meter: ${alc}${alc ? "" : " (the ALC does nothing)"}`) +
      `, PWR ${po == null ? "---" : pwrText(pwrWatts(po))}, ${high ? "HIGH SWR (check the antenna / tuner)" : "SWR OK"}\n` +
      "FT8, LQ8 and FREEDV: keep the ALC at 2 at most (lower DRIVE or the level), else the signal gets wider. A voice may move it a little.";
    if (!hovered(foot)) foot.title = tip;
    return;
  }
  val.className = `vfo-adcv${high ? " clip" : po == null ? "" : " ok"}`;
  val.textContent = po == null ? "---" : high ? "HIGH SWR" : "SWR OK";
  const tip = po == null ? "PWR: waiting for the radio's TX status (read once a second)"
    : `FT-897 while transmitting: PWR ${pwrText(pwrWatts(po))} (PO meter ${po} / ${TXP_FULL}), ${high ? "HIGH SWR (the radio flags a high SWR: check the antenna / tuner)" : "SWR OK"}\n` +
      "The radio's CAT gives no SWR value, only the HIGH SWR flag.";
  if (!hovered(foot)) foot.title = tip;
}

// HIGH SWR (rigfollow.py): the radio's flag, set for SWR_GRACE_S, ended a transmission and TX is blocked. The message goes under the
// clock (adError); its OK tells the VFO holding the radio (/api/rig/swr_ok) that TX may go again. Called per VFO window.
let swrShown = null;              // {t, v, msg} of the message shown
function swrFault(v, s) {
  const f = s.rig_swr_fault;
  if (f && (!swrShown || swrShown.t !== f.t)) {
    swrShown = { t: f.t, v, msg: f.msg };
    adError(f.msg);
  } else if (!f && swrShown && swrShown.v === v && s.rig_tx_what !== undefined) {
    const i = adErrors.indexOf(swrShown.msg);       // accepted elsewhere (another page): gone here too
    if (i >= 0) { adErrors.splice(i, 1); renderAd(); }
    swrShown = null;
  }
}
document.addEventListener("click", (e) => {      // capture: before app.js takes the message away
  if (!swrShown || !e.target.closest("#adErrOk") || $("adErrText").textContent !== swrShown.msg) return;
  const v = swrShown.v;
  swrShown = { t: swrShown.t, v, msg: null };      // the same fault is not shown again while the OK is on its way
  fetch(v.base + "/api/rig/swr_ok", { method: "POST" }).catch(() => {});
}, true);
