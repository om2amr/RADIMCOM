// ---------- DRM mode: Digital Radio Mondiale with Dream (drm.py, lib\drm\dream.exe) – the DRM tab ----------
// Loaded after app.js and uses its globals ($, st, active, vbase, escHtml, fmtMHz, sdgBlk, setBodyTab, renderAd,
// adDabInfo, tune). app.js calls drmStatus / drmAdd / drmReset / drmLoad from its state, events and VFO switch, and
// drmSdgBlock for the DRM block of SETTINGS › RADIMCOM.
// The tab: blocks like SETTINGS › RADIMCOM (SYNC SIGNAL MODE CODING CHANNEL SERVICE / TEXT SERVICES), the stations heard.
// The AD shows the station like a DAB station (its window: tag, name, SNR, running text).

var drmModeWas = null;     // DRM mode of this VFO in the last state: selecting DRM opens the DRM tab, a restored state does not
var drmAdSet = false;      // the AD's DAB window shows the DRM station now (cleared when the mode goes)
var drmGridHtml = "";
var DRM_MAX_ROWS = 300;
var DRM_SYNC = [["time", "TIME", "time synchronisation"], ["frame", "FRAME", "frame synchronisation"],
  ["fac", "FAC", "fast access channel: mode, bandwidth, services"], ["sdc", "SDC", "service description channel: names, codec, multiplex"],
  ["msc", "MSC", "main service channel: the audio frames (CRC)"]];

/** The audio service Dream plays: the selected one, else the first audio service (like drm.selected_service). */
function drmSvc(i) {
  const svcs = i.svc || [];
  return svcs.find((x) => x.i === i.sel && x.audio) || svcs.find((x) => x.audio) || null;
}

/** "AAC+SBR stereo 20.9 kbps" */
function drmAudioText(x) {
  if (!x || !x.audio) return x ? `data ${x.kbps ? x.kbps.toFixed(1) + " kbps" : ""}`.trim() : "";
  return `${x.codec || "?"}${x.sbr ? "+SBR" : ""} ${x.stereo ? "stereo" : "mono"}${x.kbps ? ` ${x.kbps.toFixed(1)} kbps` : ""}`;
}

/** The state of Dream as one word for the head and the STATION block. */
function drmPhase(i) {
  if (!i || i.error) return ["error", "bad"];
  if (!i.running) return ["starting", ""];
  if (i.msc === "O") return ["audio", "lit"];
  if (i.xhe) return ["xHE-AAC", "warn"];
  if (i.fac === "O") return ["no audio", "warn"];
  if (i.time === "O") return ["sync", "warn"];
  return ["no DRM signal", ""];
}

const drmChip = (v, label, tip) => `<i class="sdg-c${v === "O" ? " on" : v === "*" ? " warn" : v === "X" ? " bad" : ""}" ` +
  `title="${escHtml(`${label}: ${tip} – ${v === "O" ? "OK" : v === "*" ? "data error" : v === "X" ? "CRC error" : "not yet"}`)}">${label}</i>`;
const drmNum = (v, d = 1) => (v == null ? "–" : Number(v).toFixed(d));
const drmSpan = (t, cls = "") => `<span${cls ? ` class="${cls}"` : ""} title="${escHtml(t)}">${escHtml(t)}</span>`;

function drmStatus(s) {
  const on = s.mode === "DRM" && !s.dab, wasOff = drmModeWas === false;
  drmModeWas = on;
  if (on && wasOff) setBodyTab("drm");
  const i = on ? s.drm : null;
  // the AD: the station like a DAB station (tag DRM, name, SNR, the text message running)
  const svc = i ? drmSvc(i) : null;
  const ad = svc && svc.label && i.fac === "O" ? { label: svc.label, type: "DRM", dls: svc.text || "", snr: i.snr } : null;
  if (ad || drmAdSet) {
    if (JSON.stringify(ad) !== JSON.stringify(adDabInfo)) { adDabInfo = ad; renderAd(); }
    drmAdSet = !!ad;
  }
  if (!i) return;
  const [phase, pcls] = drmPhase(i);
  $("drmInfo").innerHTML = `<span class="dsd-sig${pcls === "lit" ? " on" : ""}">${pcls === "lit" ? "●" : "○"} ${escHtml(phase)}</span>` +
    (i.dropped ? `<span class="dsd-dim" title="Input blocks dropped because Dream did not keep up">${i.dropped} dropped</span>` : "");
  const err = i.error || (!i.installed ? "DRM decoder is not installed (lib\\drm\\dream.exe)" : "");
  $("drmError").textContent = err;
  $("drmError").hidden = !err;
  const sig = i.signal === 1;
  const snr = sig ? i.snr : null;
  const blocks = [
    sdgBlk("SYNC", `<span class="chips">${DRM_SYNC.map(([k, l, t]) => drmChip(i[k], l, t)).join("")}</span>`,
      i.msc === "O" ? "lit" : i.time === "O" ? "warn" : "",
      "Dream's receiver: time and frame sync, then FAC, SDC and the audio (MSC); green = OK, amber = data error, red = CRC error"),
    sdgBlk("SIGNAL", `<span class="v">${snr == null ? "–" : `${drmNum(snr)} dB`}</span>` +
      drmSpan(sig ? `MER ${drmNum(i.mer)} · WMER ${drmNum(i.wmer)} dB` : "no signal"),
      snr == null ? "" : snr >= 15 ? "lit" : snr >= 9 ? "warn" : "bad",
      "SNR of the OFDM cells; MER / WMER of the audio channel (64-QAM needs about 15 dB, 16-QAM about 9 dB)"),
    sdgBlk("MODE", `<span class="v">${sig && i.mode ? `${escHtml(i.mode)} · ${i.bw || "?"} kHz` : "–"}</span>` +
      drmSpan(sig && i.il ? `interleaver ${i.il}` : "–"), sig && i.mode ? "lit" : "",
      "Robustness mode (A ground wave … D strong Doppler / delay), bandwidth, time interleaving"),
    sdgBlk("CODING", `<span class="v">${sig && i.mscq ? escHtml(i.mscq) : "–"}</span>` +
      drmSpan(sig && i.sdcq ? `SDC ${i.sdcq} · prot. ${i.prot || "?"}` : "–"), sig && i.mscq ? "lit" : "",
      "Modulation of the audio channel (MSC) and of the SDC, protection levels B / A"),
    sdgBlk("CHANNEL", `<span class="v">${sig && i.offset_hz != null ? `${i.offset_hz > 0 ? "+" : ""}${drmNum(i.offset_hz, 0)} Hz` : "–"}</span>` +
      drmSpan(sig ? `Doppler ${drmNum(i.doppler, 2)} Hz · delay ${drmNum(i.delay, 2)} ms` : "–"),
      !sig || i.offset_hz == null ? "" : Math.abs(i.offset_hz) > 500 ? "warn" : "lit",
      "Offset of the DRM signal from the tuned frequency (Dream follows it), Doppler spread and delay spread of the path"),
    drmServiceBlock(i, svc),
    sdgBlk("TEXT", `<span class="drm-text" title="${escHtml(svc && svc.text || "")}">${escHtml(svc && svc.text || "–")}</span>`,
      `drm-wide${svc && svc.text ? " lit" : ""}`, "Text message of the station (also running in the AD)"),
    sdgBlk("SERVICES", `<span class="chips">${(i.svc || []).map((x) =>
      `<i class="sdg-c${svc && x.i === svc.i ? " on" : ""}" title="${escHtml(`${x.i + 1}: ${x.label || x.id} – ${x.audio ? "audio" : "data"} ${drmAudioText(x)}`)}">` +
      `${x.i + 1} ${escHtml(x.label || x.id)}${x.audio ? "" : " · data"}</i>`).join("") || "<i class='sdg-c'>–</i>"}</span>` +
      drmSpan(sig ? `${i.na || 0} audio · ${i.nd || 0} data${i.utc ? ` · ${i.utc} UTC` : ""}` : "–"),
      `drm-svcs${(i.svc || []).length ? " lit" : ""}`, "Services of the multiplex (green = the one playing) and the time sent by the station"),
  ].join("");
  if (blocks !== drmGridHtml) { drmGridHtml = blocks; $("drmGrid").innerHTML = blocks; }
}

function drmServiceBlock(i, svc) {
  const xhe = !!i.xhe && (!svc || !svc.codec);
  const lang = svc ? [svc.lang, (svc.country || "").toUpperCase(), svc.prog].filter((x) => x && x !== "No language specified" && x !== "No programme type").join(" · ") : "";
  return sdgBlk("SERVICE", `<span class="v drm-label">${escHtml(svc && svc.label || "–")}</span>` +
    drmSpan(xhe ? "xHE-AAC: not decoded by Dream 2.1.1" : svc ? drmAudioText(svc) : "–", xhe ? "err" : "") + drmSpan(lang || "–"),
    `drm-svc${xhe ? " warn" : svc && i.msc === "O" ? " lit" : svc ? " warn" : ""}`,
    "The station played: name, audio codec and bit rate, language, country, programme type");
}

/** The DRM block of SETTINGS › RADIMCOM (between DEMOD and AUDIO, like DSD). */
function drmSdgBlock(s) {
  const i = s.drm || {};
  const [phase, pcls] = drmPhase(i);
  const svc = drmSvc(i);
  return sdgBlk("DRM", `<span class="v">${escHtml(svc && svc.label && i.fac === "O" ? svc.label : phase)}</span>` +
    (i.error ? `<span class="err">${escHtml(i.error)}</span>` : `<span>${i.snr != null && i.signal ? `SNR ${drmNum(i.snr)} dB` : "Dream"}</span>`),
    `${pcls === "bad" ? "lit bad" : pcls === "warn" ? "lit warn" : "lit"} k-dec sdg-dsd`,
    "DRM decoder (Dream): the channel baseband in, the decoded audio out; LPF / HPF and the output take its audio");
}

function drmAdd(r, quiet) {
  const tr = document.createElement("tr");
  tr.dataset.f = r.freq_hz;
  tr.innerHTML = `<td>${new Date(r.t * 1000).toISOString().slice(11, 19)}</td>` +
    `<td class="dsd-f" title="Tune here">${fmtMHz(r.freq_hz, 4)}</td>` +
    `<td title="${escHtml(`${r.label} (${r.id || ""}) ${r.lang || ""} ${r.country || ""}`)}"><b>${escHtml(r.label)}</b></td>` +
    `<td>${r.new && r.snr != null ? `${drmNum(r.snr)} dB` : ""}</td>` +
    `<td>${r.new ? `${escHtml(r.mode || "?")} ${r.bw || "?"}k` : ""}</td>` +
    `<td>${r.new ? escHtml(`${r.codec || "?"} ${r.kbps ? r.kbps.toFixed(1) : ""}`) : ""}</td>` +
    `<td class="alias" title="${escHtml(r.text || "")}">${escHtml(r.text || "")}</td>`;
  const tb = $("drmRows");
  tb.prepend(tr);
  while (tb.rows.length > DRM_MAX_ROWS) tb.lastChild.remove();
  $("drmEmpty").hidden = true;
}

function drmReset() {
  drmModeWas = null;
  drmGridHtml = "";
  $("drmGrid").innerHTML = "";
  $("drmRows").innerHTML = "";
  $("drmEmpty").hidden = false;
  if (drmAdSet) { adDabInfo = null; drmAdSet = false; renderAd(); }
}

async function drmLoad(v) {
  try {
    const d = await fetch(vbase + "/api/drm").then((r) => r.json());
    if (v !== active) return;
    $("drmRows").innerHTML = "";
    for (const r of d.history || []) drmAdd(r, true);
    $("drmEmpty").hidden = !(d.history || []).length;
  } catch { /* an older receiver without the DRM mode */ }
}

$("drmClear").addEventListener("click", async () => {
  try { await fetch(vbase + "/api/drm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clear: true }) }); } catch { }
  $("drmRows").innerHTML = "";
  $("drmEmpty").hidden = false;
});

// a click on the frequency of a row tunes the VFO there (the mode stays DRM)
$("drmRows").addEventListener("click", (e) => {
  const td = e.target.closest("td.dsd-f"), tr = td && td.parentElement;
  if (!tr || !st || !tr.dataset.f) return;
  const hz = Number(tr.dataset.f);
  if (hz && hz !== st.tune_hz) tune(hz);
});
