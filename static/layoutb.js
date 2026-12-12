// LAYOUT B of the head (redesign, A/B test against the original layout A; SETTINGS › GENERAL › SKINS › LAYOUT).
// B: the S-meter with the clock under it (digits as large as the frequency), one VFO window = the selected VFO, the
// keys A–H beside it, error messages in a window in the middle of the screen (OK), CPU / MEM in SETTINGS › DEBUG ›
// GLOBAL, keys without LEDs (layoutb.css). The page itself stays the same: B moves a few elements and styles the rest
// by html[data-layout="b"]; A is the page as it was. Loaded after app.js and uses its globals ($, vfos, active,
// selectVfo, setVfoMute, store, recall, renderVfoDisplays, renderVfoKeys).
// Cost: nothing while A is on; in B the keys A–H are redrawn with the VFO windows (8 buttons, changed only when their
// state changes) and the ADC list of DEBUG › GLOBAL once a second only while it is shown.

const LB_NAMES = [..."ABCDEFGH"];

/** Moves the elements between their place in A and in B. */
const lbMaster = document.querySelector(".r-master"), lbBrand = lbMaster.querySelector(".r-brandline");
const lbStep = document.querySelector('.r-keys > .kgroup[data-g="STEP"]');
function lbPlace(b) {
  const meter = document.querySelector(".r-glass > .meter-box"), aux = document.querySelector(".r-glass > .r-aux");
  const clock = $("clockBox"), err = $("adErr"), sys = $("sysLoad");
  if (b) {
    lbBrand.querySelector(".r-tag").after(clock);   // the clock under the logo, dot-matrix (lbDotClock)
    lbDotText = "";
    lbDotClock();
    meter.append($("mfd"));               // the AD (RDS, DAB, DSD, ATC, rotor) under the S-meter; satellite not (layoutb.css)
    document.body.append(err);           // error messages: a window in the middle of the screen
    $("lbSysSlot").append(sys);          // CPU / MEM: SETTINGS › DEBUG › GLOBAL
    // the master section: a column of its own at the right of the whole panel (head and lower part), POWER and
    // FULL SCREEN on top, the mixer, the speaker and RECORD under them; the logo into the head beside it
    document.querySelector(".r-top").append(lbBrand);
    lbMaster.prepend($("appPower"), $("appFull"));
    document.querySelector(".rig").append(lbMaster);
    // STEP: under VFO SELECT, as TUNE STEP
    lbGroup.append(lbStep);
    lbStep.querySelector(".klabel").textContent = "TUNE STEP";
    // MODE: right of VFO SELECT in one row, DIGI (DRM DAB DSD) under it
    lbModeCol.prepend(lbMode);
    lbDigiSync();
    // FILTER: right of TUNE STEP, as RX FILTER, the widths without "kHz"
    lbModeCol.append(lbFRow);
    lbFRow.append(lbFilter);
    lbFilter.querySelector(".klabel").textContent = "RX FILTER";
    lbBwSync();
    // GAIN, TUNE and BAND beside RX FILTER, one row with it (layoutb.css)
    lbFRow.append(lbGain, lbTune, lbBand);
    // AUDIO: a column of its own right of MODE, 6 rows of 3 (layoutb.css); S/M as ST with the stereo icon
    lbAudioCol.append(lbAudio);
    $("stereoKey").innerHTML = LB_ST_ICON + "ST";
    $("stereoKey").title = $("stereoKey").title.replace(/^S\/M:/, "ST:");
    // PROPAGATION, TRACKING, DEC right of AUDIO, one under the other
    lbPCol.append(lbProp, lbTrack, lbDec);
    $("lbAi").append($("atcKey"));        // ATC of DECODERS: the group AI right of DIGI
    lbProp.querySelector(".klabel").textContent = "PROPAGATION";
    lbDec.querySelector(".klabel").textContent = "DEC";   // one key since ATC went to AI: the group as wide as it
    lbSat.innerHTML = LB_SAT_B;
    // MEM and SCAN of MENU: a group of their own under DECODERS
    lbMemKeys.append($("memKey"), $("scanKey"));
    lbPCol.append(lbMem);
    // TX: its keys into the master column under RECORD, as TX CONTROL (MIC | TUNE, DVK and PTT wide under them)
    $("retroBtn").after(lbTxGh, $("micKey"), $("tuneKey"), $("dvkKey"), $("pttKey"));
    // LOG and the settings key of MENU, COM and COD of DECODE: between RECORD and TX CONTROL, as the group TOOLS,
    // HAMLOG | settings, COM | COD
    lbTxGh.before(lbMenuGh, $("hlKey"), $("setKey"), $("comKey"), $("codKey"));
    $("hlKey").textContent = "HAMLOG";
    // no VIEW key in B: the lower part is always shown (the row of keys is empty now and not drawn, layoutb.css)
    if (bodyHidden()) showBody(true, false);
    // KEYS hide (keyshide.js) is not used in B: the keys always shown, its key and strip hidden (layoutb.css); the
    // choice of A stays stored in keysShown
    document.documentElement.classList.remove("keys-off", "keys-peek");
    const keys = document.querySelector(".r-keys");
    keys.style.width = keys.style.top = "";
  } else {
    lbMenuGh.remove();
    document.querySelector('.r-keys > .kgroup[data-g="MENU"] > .keys').prepend($("setKey"));
    if (recall("keysShown") === "0" && !document.documentElement.classList.contains("keys-off")) {
      const kh = document.querySelector(".kh-hide");
      if (kh) kh.click();                    // A: hidden again as it was left there
    }
    $("bandKey").before($("hlKey"));
    $("decKey").after($("comKey"), $("codKey"), $("atcKey"));
    $("hlKey").textContent = "LOG";
    lbTxGh.remove();
    document.querySelector('.r-keys > .kgroup[data-g="TX"] > .keys').append($("dvkKey"), $("pttKey"), $("micKey"), $("tuneKey"));
    $("setKey").after($("memKey"), $("scanKey"));
    document.querySelector('.r-keys > .kgroup[data-g="TX"]').before(lbDec, lbTrack, lbProp);
    lbProp.querySelector(".klabel").textContent = "PROP";
    lbDec.querySelector(".klabel").textContent = "DECODE";
    lbSat.innerHTML = LB_SAT_A;
    document.querySelector('.r-keys > .kgroup[data-g="DECODE"]').before(lbAudio);
    $("stereoKey").textContent = "S/M";
    $("stereoKey").title = $("stereoKey").title.replace(/^ST:/, "S/M:");
    document.querySelector('.r-keys > .kgroup[data-g="AUDIO"]').before(lbGain, lbTune);
    document.querySelector('.r-keys > .kgroup[data-g="GAIN"]').before(lbFilter);
    lbFilter.querySelector(".klabel").textContent = "FILTER";
    $("bandwidths")._html = null;          // app.js draws the keys again with their units
    if (st) renderControls();
    lbFilter.before(lbMode);
    document.querySelector('.r-keys > .kgroup[data-g="TUNE"]').before(lbStep);
    lbStep.querySelector(".klabel").textContent = "STEP";
    aux.prepend(clock);
    clock.after($("mfd"));
    $("mfd").prepend(err);
    $("smeterText").after(sys);
    $("radioHead").querySelector(".r-top").after(lbMaster);
    lbMaster.prepend(lbBrand);
    lbBrand.prepend($("appPower"));
    lbBrand.after($("appFull"));
  }
}

// ---------- the clock of B: dot-matrix digits (5 × 7 dots), drawn from the time app.js puts on #clock ----------
const LB_FONT = {
  0: ["01110", "10001", "10011", "10101", "11001", "10001", "01110"], 1: ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
  2: ["01110", "10001", "00001", "00010", "00100", "01000", "11111"], 3: ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
  4: ["00010", "00110", "01010", "10010", "11111", "00010", "00010"], 5: ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
  6: ["00110", "01000", "10000", "11110", "10001", "10001", "01110"], 7: ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
  8: ["01110", "10001", "10001", "01110", "10001", "10001", "01110"], 9: ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
  ":": ["0", "0", "1", "0", "1", "0", "0"], "-": ["000", "000", "000", "111", "000", "000", "000"],
};
const lbDot = document.createElementNS("http://www.w3.org/2000/svg", "svg");
lbDot.setAttribute("class", "lb-dot");
lbDot.setAttribute("aria-hidden", "true");
$("clockBox").prepend(lbDot);
let lbDotText = "";
function lbDotClock() {
  if (document.documentElement.dataset.layout !== "b") return;
  const t = ($("clock").getAttribute("aria-label") || "--:--:--").split(" ")[0];
  if (t === lbDotText) return;
  lbDotText = t;
  let x = 0, s = "";
  for (const ch of t) {
    const g = LB_FONT[ch] || LB_FONT["-"];
    for (let r = 0; r < 7; r++) for (let c = 0; c < g[r].length; c++) {
      s += `<circle cx="${x + c + 0.5}" cy="${r + 0.5}" r=".38"${g[r][c] === "1" ? ' class="on"' : ""}/>`;
    }
    x += g[0].length + 1;
  }
  lbDot.setAttribute("viewBox", `0 0 ${x - 1} 7`);
  lbDot.innerHTML = s;
}
new MutationObserver(lbDotClock).observe($("clock"), { attributes: true, attributeFilter: ["aria-label"] });

/** Switches the layout (a / b) and remembers it in this browser. */
function lbSet(l) {
  const b = l === "b";
  if (b) document.documentElement.dataset.layout = "b"; else delete document.documentElement.dataset.layout;
  store("layout", b ? "b" : "a");
  lbPlace(b);
  for (const k of $("lbPicks").children) {
    k.classList.toggle("on", k.dataset.layout === (b ? "b" : "a"));
    k.setAttribute("aria-pressed", k.dataset.layout === (b ? "b" : "a"));
  }
  renderVfoDisplays();
  renderVfoKeys();
  window.dispatchEvent(new Event("resize"));   // the spectrum and waterfall get another width
}
$("lbPicks").addEventListener("click", (e) => { const k = e.target.closest("[data-layout]"); if (k) lbSet(k.dataset.layout); });

// ---------- the keys A–H beside the VFO window ----------
const lbBox = document.createElement("div");
lbBox.className = "lb-vfos";
lbBox.id = "lbVfos";
lbBox.innerHTML = LB_NAMES.map((n) => `<button class="key" data-vfo="${n}">${n}</button>`).join("");
// on the panel beside the glass (shown only in B), under the legend VFO SELECT like the groups of function keys
const lbGroup = document.createElement("div");
lbGroup.className = "lb-vgroup";
lbGroup.innerHTML = `<span class="klabel">VFO SELECT</span>`;
lbGroup.append(lbBox);
document.querySelector(".r-glass").after(lbGroup);

// ---------- MODE and DIGI right of VFO SELECT ----------
// The MODE group itself moves here (app.js keeps drawing its keys in #modes and handles their clicks); DRM, DAB and
// DSD are hidden there and shown in DIGI as copies: a click on a copy clicks the hidden original, the state (lit,
// disabled, tooltip) is copied when #modes changes (app.js rewrites the keys, so they cannot be moved themselves).
const LB_DIGI = ["DRM", "DAB", "DSD"];
const lbMode = document.querySelector('.r-keys > .kgroup[data-g="MODE"]');
const lbModeCol = document.createElement("div");
lbModeCol.className = "lb-vgroup lb-mcol";
lbModeCol.innerHTML = `<div class="kgroup" data-g="DIGI"><span class="klabel">DIGI</span><div class="keys" id="lbDigi">` +
  LB_DIGI.map((m) => `<button data-p="${m}">${m}</button>`).join("") + `</div></div>` +
  `<div class="kgroup" data-g="AI"><span class="klabel">AI</span><div class="keys" id="lbAi"></div></div>`;   // AI right of DIGI: ATC (lbPlace)
lbGroup.after(lbModeCol);
function lbDigiSync() {
  if (document.documentElement.dataset.layout !== "b") return;
  // B: SAM only in AM (in A a click on it also switches to AM); its sideband key only with SAM on (app.js)
  const sam = $("samKey");
  if (sam && st && !sam.disabled && (st.mode !== "AM" || st.dab)) sam.disabled = true;
  for (const k of $("lbDigi").children) {
    const o = $("modes").querySelector(`[data-v="${k.dataset.p}"]`);
    const cls = o ? o.className : "";
    if (k.className !== cls) k.className = cls;
    if (k.disabled !== !!(o && o.disabled)) k.disabled = !!(o && o.disabled);
    const tip = o ? o.title : "";
    if (k.title !== tip) k.title = tip;
  }
}
new MutationObserver(lbDigiSync).observe($("modes"), { childList: true, subtree: true, attributes: true });
// ---------- AUDIO right of MODE ----------
const lbAudio = document.querySelector('.r-keys > .kgroup[data-g="AUDIO"]');
const lbAudioCol = document.createElement("div");
lbAudioCol.className = "lb-vgroup lb-acol";
lbModeCol.after(lbAudioCol);
const LB_ST_ICON = `<svg class="st-icon" viewBox="0 0 30 20" aria-hidden="true"><circle cx="10.5" cy="10" r="8.6"/><circle cx="19.5" cy="10" r="8.6"/></svg>`;
// MUTE and CUE of the selected VFO: the last row of AUDIO, half as wide each, lit in their own red / orange (layoutb.css);
// the same as MUTE / CUE under the VFO window in A (hidden in A)
const lbMc = document.createElement("div");
lbMc.className = "lb-mc";
lbMc.innerHTML = '<button id="lbMuteKey" class="key">MUTE</button><button id="lbCueKey" class="key">CUE</button>';
lbAudio.querySelector(".keys").append(lbMc);
lbMc.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b || !active) return;
  if (b.id === "lbMuteKey") setVfoMute(active, !active.mute); else setCue(active, !active.cue);
});

// ---------- right of AUDIO: PROPAGATION, TRACKING, DECODERS, each in one row ----------
const lbProp = document.querySelector('.r-keys > .kgroup[data-g="PROP"]');
const lbTrack = document.querySelector('.r-keys > .kgroup[data-g="TRACKING"]');
const lbDec = document.querySelector('.r-keys > .kgroup[data-g="DECODE"]');
const lbPCol = document.createElement("div");
lbPCol.className = "lb-vgroup lb-pcol";
lbAudioCol.after(lbPCol);
// the satellite key: a smaller icon that fits the 22 px key (A keeps its own); a simple dish on a stand
const lbSat = $("satKey"), LB_SAT_A = lbSat.innerHTML;
const LB_SAT_B = `<svg class="sat-icon lb-sat" viewBox="0 1 18 16" aria-hidden="true"><path d="M2.5 3.5A9 9 0 0 0 12.5 13.5Z"/>` +
  `<path d="M7.5 8.5L11.8 4.2 M6.8 11.6L5.5 15 M2.5 15H8.5"/><circle cx="12.6" cy="3.4" r="1.1"/></svg>`;
// TX CONTROL: the heading of the TX keys in the master column (in B)
const lbTxGh = document.createElement("span");
lbTxGh.className = "r-gh lb-txgh";
lbTxGh.textContent = "TX CONTROL";
// TOOLS: the heading of HAMLOG | SETTINGS, COM | COD in the master column (in B)
const lbMenuGh = document.createElement("span");
lbMenuGh.className = "r-gh lb-txgh";
lbMenuGh.textContent = "TOOLS";
// MEM / SCAN: the two keys moved here from MENU (in B)
const lbMem = document.createElement("div");
lbMem.className = "kgroup";
lbMem.dataset.g = "LBMEM";
lbMem.innerHTML = `<span class="klabel">MEM / SCAN</span><div class="keys"></div>`;
const lbMemKeys = lbMem.querySelector(".keys");
// a key that opens a tab shows the hidden lower part again (as app.js does for the keys of .r-keys)
lbPCol.addEventListener("click", (e) => {
  const k = e.target.closest("[aria-controls]");
  if (k && bodyHidden()) showBody(true);
});

// ---------- BAND: a few bands in 3 columns ----------
// Copies of keys of the band row (#bandGroups, hidden in B, as its key BAND of MENU): a click clicks the original, so the
// band memory of app.js works as before. Momentary like the originals: nothing stays lit.
const LB_BANDS = [["1.8", "160 m"], ["3.5", "80 m"], ["7", "40 m"], ["10", "30 m"], ["14", "20 m"], ["18", "17 m"],
  ["21", "15 m"], ["24", "12 m"], ["28", "10 m"], ["AIR", "Airband"], ["144", "2 m FM"], ["430", "70 cm FM"],
  ["CB", "CB"], ["FMB", "FM BCAST"], ["PMR", "PMR446"]];
// in the row of RX FILTER, GAIN and TUNE (lbPlace), its right edge level with that of MODE
const lbBand = document.createElement("div");
lbBand.className = "kgroup";
lbBand.dataset.g = "LBBAND";
lbBand.innerHTML = `<span class="klabel">BAND</span><div class="keys" id="lbBands">` +
  LB_BANDS.map(([t, b]) => {
    const o = $("bandGroups").querySelector(`button[data-b="${b}"]`);
    return `<button data-b="${b}" title="${b}${o ? ": " + o.title : ""}">${t}</button>`;
  }).join("") + `</div>`;
lbBand.querySelector(".keys").addEventListener("click", (e) => {
  const k = e.target.closest("[data-b]"), o = k && $("bandGroups").querySelector(`button[data-b="${k.dataset.b}"]`);
  if (o) o.click();
});

// RX FILTER: the group FILTER moved here; its keys get the width in kHz without the unit (300 Hz → 0.3), the whole
// width in the tooltip. app.js compares its own copy of the keys, so the changed text does not make it draw them again.
const lbFilter = document.querySelector('.r-keys > .kgroup[data-g="FILTER"]');
const lbFRow = document.createElement("div");      // the row RX FILTER, GAIN, TUNE, BAND at the bottom of the MODE column
lbFRow.className = "lb-frow";
const lbGain = document.querySelector('.r-keys > .kgroup[data-g="GAIN"]'), lbTune = document.querySelector('.r-keys > .kgroup[data-g="TUNE"]');
function lbBwSync() {
  if (document.documentElement.dataset.layout !== "b") return;
  for (const k of $("bandwidths").children) {
    const hz = Number(k.dataset.v);
    if (!hz) continue;
    const t = (hz / 1000).toLocaleString(LOCALE, { maximumFractionDigits: 1 });
    if (k.textContent !== t) { k.textContent = t; k.title = fmtBw(hz); }
  }
}
new MutationObserver(lbBwSync).observe($("bandwidths"), { childList: true });
$("lbDigi").addEventListener("click", (e) => {
  const k = e.target.closest("[data-p]"), o = k && $("modes").querySelector(`[data-v="${k.dataset.p}"]`);
  if (o) o.click();
});

/** Draws the keys A–H from the VFOs (called by renderVfoKeys in app.js). A VFO without a dongle or remote source
 *  (not set up, or "no source") is grey and does nothing. Lit = the selected VFO, green = its squelch open, red = it
 *  transmits. */
function lbVfoKeys() {
  if (document.documentElement.dataset.layout !== "b") return;
  for (const k of lbBox.children) {
    const n = k.dataset.vfo, v = vfos.find((x) => x.name === n);
    const s = v && (v === active ? st || v.st : v.st), row = v && v.row;
    const off = !v || !!(s && s.status === "no source");
    const on = !!v && v === active, busy = !!row && row.classList.contains("busy"), tx = !!row && row.classList.contains("tx");
    const rec = !!row && row.classList.contains("vfo-recording"), recW = !!row && row.classList.contains("vfo-rec-writing");   // recording: red, blinks while writing
    const cls = `key${on ? " on" : ""}${busy ? " busy" : ""}${tx ? " tx" : ""}${v && !v.online ? " offline" : ""}${rec ? " vfo-rec-on" : ""}${recW ? " vfo-rec-w" : ""}`;
    if (k.className !== cls) k.className = cls;
    if (k.disabled !== off) k.disabled = off;
    const tip = !v ? `VFO ${n}: no SDR assigned (SETTINGS › SDR SOURCES)` : off ? `VFO ${n}: no source (SETTINGS › SDR SOURCES)` : lbVfoTip(v, s, on, busy, tx);
    if (k.title !== tip) k.title = tip;
  }
  // MUTE / CUE of AUDIO: the state of the selected VFO
  const nm = active ? `VFO ${active.name}` : "the VFO", mute = !!(active && active.mute), cue = !!(active && active.cue);
  const m = $("lbMuteKey"), c = $("lbCueKey");
  m.classList.toggle("on", mute);
  c.classList.toggle("on", cue);
  m.disabled = c.disabled = !active;
  const mt = mute ? `MUTE on: ${nm} is silent in this browser, as MAIN and as CUE (click to hear it again)`
    : `MUTE: silence ${nm} in this browser (MAIN and CUE); the receiver, decoders and recording go on`;
  const ct = cue ? `CUE on: ${nm} stays audible at CUE level while another VFO is selected (click to turn off)`
    : `CUE: keep hearing ${nm} at CUE level when another VFO is selected`;
  if (m.title !== mt) m.title = mt;
  if (c.title !== ct) c.title = ct;
}
/** The tooltip of a key A–H (lines, tooltip.js keeps them): the VFO and its state, frequency / mode / filter, the memory
 *  or band of its window, the gain and REC, the decoders on. From what the page has of the VFO (no request). */
function lbVfoTip(v, s, on, busy, tx) {
  const state = tx ? "transmitting" : !v.online ? "offline" : s && s.error ? s.error
    : s && s.status && s.status !== "running" ? s.status : busy ? "squelch open" : on ? "selected" : "";     // paused, opening dongle …
  const lines = [`VFO ${v.name}${v.note ? ` · ${v.note}` : ""}${state ? ` · ${state}` : ""}`];
  if (!s) return lines.join("\n");
  const mode = s.dab ? "DAB" : s.mode, bw = s.bandwidth && s.bandwidth[s.mode];
  lines.push(`${fmtMHz(s.tune_hz, 6)} MHz · ${mode}${bw && !s.dab ? ` · ${fmtBw(bw)}` : ""}`);
  const mem = v.row && v.row.querySelector(".vfo-memname");     // the memory / band / transponder of its window
  if (mem && mem.textContent) lines.push(mem.textContent);
  const rec = s.recording && (s.recording.cont?.on || s.recording.squelch?.on) || s.iq_rec?.on;
  const gain = s.gain === "auto" || s.gain == null ? "tuner AGC" : `RF ${Number(s.gain).toFixed(1)} dB`;
  lines.push(`${s.smart_agc ? `AGC+ · ${gain}` : gain}${rec ? " · REC" : ""}`);
  const dec = DEC_LAYOUT.filter((d) => d.key && s[d.key]).map((d) => d.title);
  if (dec.length) lines.push(`Decoders: ${dec.join(", ")}`);
  return lines.join("\n");
}
lbBox.addEventListener("click", (e) => {
  const k = e.target.closest("button");
  const v = k && !k.disabled && vfos.find((x) => x.name === k.dataset.vfo);
  if (v && v !== active) selectVfo(v);
});

// MUTE in the VFO window (B, between REC and CUE): a click switches MUTE of the selected VFO (CUE is clicked there in A as well)
$("vfoList").addEventListener("click", (e) => {
  if (document.documentElement.dataset.layout !== "b" || !e.target.closest(".vfo-row.active .vfo-mute")) return;
  e.stopPropagation();
  if (active) setVfoMute(active, !active.mute);
}, true);

// ---------- DEBUG › GLOBAL: the ADC bars of all VFOs (from their windows, also hidden ones) ----------
function lbAdc() {
  const box = $("lbAdc");
  if (document.hidden || !box.offsetParent) return;          // only while it is shown
  const list = vfos.filter((v) => v.name && v.row);
  if (box.childElementCount !== list.length || [...box.children].some((r, i) => r.dataset.vfo !== list[i].name)) {
    box.innerHTML = list.map((v) => `<div class="vfo-foot lb-adcrow" data-vfo="${v.name}"><span class="vfo-lbl">VFO-${v.name}</span>` +
      `<div class="vfo-adc"></div><span class="vfo-adcv"></span></div>`).join("");
  }
  list.forEach((v, i) => {
    const r = box.children[i], src = v.row.querySelector(".vfo-adcrow"), s = v === active ? st || v.st : v.st;
    if (!src || !s) return;
    const a = s.agc || {}, lvl = a.head != null ? -a.head : s.adc_peak != null ? Number(s.adc_peak) : null;
    const t = a.target ?? 17, w = a.window ?? 3, pct = (db) => `${(Math.max(0, Math.min(1, (db + 40) / 40)) * 100).toFixed(1)}%`;
    const bar = r.querySelector(".vfo-adc"), val = r.querySelector(".vfo-adcv"), sv = src.querySelector(".vfo-adcv");
    bar.style.setProperty("--p", lvl == null ? "0%" : pct(lvl));
    bar.style.setProperty("--z1", pct(-(t + w + 6)));
    bar.style.setProperty("--z2", pct(-(t - w)));
    bar.style.setProperty("--z3", pct(-1));
    // the value and its colour as the VFO window works them out (also PWR / SWR while it transmits)
    val.className = sv.className;
    val.textContent = sv.textContent;
    r.title = src.title;
  });
}
setInterval(lbAdc, 1000);

lbSet(recall("layout") === "a" ? "a" : "b");   // NEW RC (b) is the default, OLD RC (a) only when chosen
