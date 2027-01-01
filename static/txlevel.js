// SETTINGS › FT-897 › TX LEVEL: every level of the transmitted audio in one place, saved at once (no SAVE key), and NOW:
// the way of the audio to the radio in the mode the VFO is in. The levels themselves stay where they were: mictx.js
// (SSB, FM, FREEDV, AUTO LEVEL, DRIVE), ft8tx.js (FT8, Output), rig.js (Max ALC), outvol.js (Volume).
// Loaded after rig.js, mictx.js, ft8tx.js and before outvol.js. Drawn once a second only while the page is open, from what
// the page already has (the VFO's status, the sliders, outVolData, micDrive): no request of its own.

function txLevMsg(text) {
  const el = $("txLevMsg");
  el.textContent = el.title = text || "";
  clearTimeout(txLevMsg.t);
  if (text) txLevMsg.t = setTimeout(() => { el.textContent = el.title = ""; }, 3000);
}

/** One slider / switch of the page saved at once. */
async function txLevSave(path, body, reload) {
  try {
    await rigApi(path, body);
    txLevMsg("Saved");
  } catch (e) {
    txLevMsg(`Not saved: ${e.message}`);
    if (reload) reload();                      // the control back to what the server has
  }
}
for (const [id, key] of [["micTxSsb", "ssb_db"], ["micTxFm", "fm_db"], ["micTxFdv", "fdv_level_db"]]) {
  $(id).addEventListener("change", (e) => txLevSave("/api/mictx/settings", { [key]: Number(e.target.value) }, micTxSetLoad));
}
$("micTxAuto").addEventListener("change", (e) => txLevSave("/api/mictx/settings", { auto_level: e.target.checked }, micTxSetLoad));
const ft8GainOut = () => { $("ft8TxGainV").textContent = `${minusSign(Number($("ft8TxGain").value))} dB`; };
$("ft8TxGain").addEventListener("input", ft8GainOut);
$("ft8TxGain").addEventListener("change", (e) => txLevSave("/api/ft8tx/settings", { gain_db: Number(e.target.value) }, ft8TxSetLoad));
$("ft8TxDev").addEventListener("change", async (e) => {
  await txLevSave("/api/ft8tx/settings", { device: e.target.value });
  ft8TxSetLoad();
  outVolLoad();
});
$("rigAlcMax").addEventListener("change", (e) => {
  const back = () => { if (rigCfg) $("rigAlcMax").value = rigCfg.alc_max ?? 3; };
  const n = Math.round(Number(e.target.value));
  if (!rigCfg || e.target.value === "" || !(n >= 0 && n <= 15)) { back(); return; }
  // the whole saved setting goes with it (the server replaces it whole): not the unsaved inputs of RADIO
  txLevSave("/api/rig", { ...rigCfg, alc_max: n, tx_ack: rigCfg.ptt !== "off" }, back);
});
$("rigTuneDrive").addEventListener("change", (e) => {
  const back = () => { if (rigCfg) $("rigTuneDrive").checked = rigCfg.tune_drive !== false; };
  if (!rigCfg) return;
  txLevSave("/api/rig", { ...rigCfg, tune_drive: e.target.checked, tx_ack: rigCfg.ptt !== "off" }, back);
});

/** The status of the VFO that holds the radio, and its name. */
function txNowVfo() {
  const of = (v) => (v === active ? st || v.st : v.st) || {};
  const v = vfos.find((x) => of(x).mictx || of(x).ft8tx);
  return v ? { name: v.name, s: of(v) } : null;
}

function txNowRender() {
  const h = txNowVfo(), box = $("txNow");
  const set = (html, state) => {
    if (box.dataset.html !== html) { box.dataset.html = html; box.innerHTML = html; }
    if ($("txNowSt").textContent !== state) $("txNowSt").textContent = $("txNowSt").title = state;
  };
  if (!h) { set(`<span class="note">The FT-897 follows no VFO.</span>`, ""); return; }
  const s = h.s, m = s.mictx || {}, t = s.ft8tx || {}, vol = outVolData || {};
  const db = (x) => `${minusSign(+Number(x).toFixed(1))} dB`;
  const it = (name, value, tip, cls) => `<span class="txn-i ${cls || ""}" title="${escHtml(tip)}"><i>${escHtml(name)}</i><b>${escHtml(value)}</b></span>`;
  const drive = () => {
    const d = micDrive;
    return it(d && d.band ? `DRIVE ${d.band}` : "DRIVE", d && d.set ? db(d.db) : "not set", "DRIVE of the band (SSB, FREEDV, FT8, CW, TUNE; not FM)");
  };
  const steps = [];
  let cut = 0, sends = true;
  if (s.ft8) {
    steps.push(it(t.mode || "FT8", t.gain_db != null ? db(t.gain_db) : "—", "The level of the FT8 / LQ8 tones"), drive());
    cut = t.alc_cut;
  } else if (s.mode === "FM") {
    if (m.sub) steps.push(it("TONE", m.sub, "The CTCSS / DCS tone: its deviation is fixed, the FM voice slider does not move it"));
    steps.push(it("FM VOICE", db($("micTxFm").value), "The level of the voice in FM; the tone does not change with it"));
  } else if (s.mode === "USB" || s.mode === "LSB") {
    steps.push(it("SSB", db($("micTxSsb").value), "The level of the voice in USB / LSB"), drive());
    cut = m.alc_cut;
  } else if (s.mode === "FREEDV") {
    steps.push(it("FREEDV", db($("micTxFdv").value), "The level of FreeDV"), drive());
    cut = m.alc_cut;
  } else if (s.mode === "CW") steps.push(it("CW", t.gain_db != null ? db(t.gain_db) : "—", "CW TX goes out at the level of FT8"), drive());
  else sends = false;
  if (sends) {
    if (cut) steps.push(it("ALC", `−${cut} dB`, "Lowered by itself: the ALC of the radio was over Max ALC", "txn-w"));
    const up = outVolUp();
    steps.push(it("SOUND CARD", vol.db == null ? "—" : `${db(vol.db)}${up ? " · AUTO" : ""}`,
      up ? "0 dB by itself: MIC is armed in FM. Back in every other mode"
        : s.mode === "FM" && !s.ft8 ? "Goes to 0 dB by itself when MIC is armed" : "The Windows volume of the radio's output"));
  }
  const what = s.ft8 ? t.mode || "FT8" : s.mode || "";
  set(sends ? steps.join(`<span class="txn-a">→</span>`) + `<span class="txn-a">→</span><span class="txn-r">FT-897</span>`
    : `<span class="note">Nothing is transmitted in ${escHtml(what)}.</span>`, `VFO ${h.name} · ${what}${m.armed ? " · MIC ON" : ""}`);
}
setInterval(() => { if (typeof rigPanelOpen === "function" && rigPanelOpen() && !document.querySelector('[data-set-subpanel="rig:level"]').hidden) txNowRender(); }, 1000);
