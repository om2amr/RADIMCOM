// ---------- QRM – local interference remover (noisecancel.py; inside called NC, the API keys nc_*): the QRM key
// (AUDIO, id ncKey), its card in SETTINGS › VFO › RX CHAIN and its quick group under TX CONTROL (right
// click on the QRM key; an AF group of afset.js) ----------
// Loaded after app.js; uses its globals ($, st, send, wheelStep) and, after the page is parsed, those of afset.js
// (afsGroup, AFS_GROUPS, afsOpen, afsNoRoom). app.js calls ncStatus(s) with every status of the selected VFO.
// The status: nc (on), nc_ref (the reference VFO), nc_refs (the VFOs that can be it), nc_deep_db (DEEP depth, 0 = off),
// nc_deep (depth > 0), nc_deep_khz, nc_deep_auto (QRM finds both, they are then what it uses now), nc_ref_gain (RF gain of the reference while borrowed), nc_ref_gains (its steps), nc_info
// (while on: state, locked, bins, db, lag_ms, lo_hz, steps, late, comb_khz, deep_db, cpu, ref_peak_db).

const NC_TIP = "QRM – local interference remover: the antenna of another VFO (SETTINGS › VFO › RX CHAIN › QRM) hears the " +
  "local interference of the station too; its samples, matched in time and phase, are subtracted over the whole band, " +
  "so the waterfall, the audio and the decoders are clean. Only the lines of a comb (a switching supply, its spacing " +
  "found by QRM) heard steadily on both antennas are taken out, stations between them stay; DEEP also turns down what " +
  "is left of the lines and their humps (0 … 30 dB, never under the floor). The reference VFO is borrowed while QRM is on (tuned " +
  "here, its decoders off) and given back as it was. Costs about 16 % of one CPU core while on (DEEP about 5 % more). " +
  "Right click: QRM quick settings";
const NC_KHZ_MIN = 1, NC_KHZ_MAX = 15, NC_DB_FULL = 30;    // DEEP width; the bars' full scale
const NC_CUT_MAX = 30;                                      // DEEP depth 0 … 30 dB (0 = off)

function ncFmt(v, digits, unit) {
  return v == null || !isFinite(v) ? "–" : `${Number(v).toFixed(digits)}${unit}`;
}
const ncKhz = (s) => Math.round(Math.min(NC_KHZ_MAX, Math.max(NC_KHZ_MIN, Number(s?.nc_deep_khz) || 2)));
const ncCut = (s) => Math.round(Math.min(NC_CUT_MAX, Math.max(0, Number(s?.nc_deep_db ?? NC_CUT_MAX) || 0)));
const ncCutText = (db) => (db ? `−${db} dB` : "off");
// REF gain: a slider over the gain steps of the reference dongle (index), the value in dB
const ncGains = (s) => (s?.nc_ref_gains?.length ? s.nc_ref_gains : [0]);
function ncGainIdx(s) {
  const g = ncGains(s), v = Number(s?.nc_ref_gain) || 0;
  let best = 0;
  g.forEach((x, k) => { if (Math.abs(x - v) < Math.abs(g[best] - v)) best = k; });
  return best;
}
/** AUTO: QRM sets the REF gain and the DEEP depth and width itself; one of them moved by hand = AUTO off. */
const ncAuto = (s) => s?.nc_ref_gain_auto !== false && !!s?.nc_deep_auto;
/** ADC peak of the reference: amber from −3 dBFS, red at −1 (it clips). */
function ncAdcText(i) {
  const p = i.ref_peak_db;
  return p == null ? "–" : `${p.toFixed(1)} dBFS${p > -1 ? " CLIP" : ""}`;
}

function ncStatus(s) {
  const refs = s.nc_refs || [], on = !!s.nc, i = s.nc_info || {};
  const key = $("ncKey");
  key.disabled = !refs.length;
  key.classList.toggle("on", on);
  key.classList.toggle("nc-wait", on && !i.locked);     // blinking amber until the lines are found
  key.title = !refs.length ? "QRM needs a second VFO with its own dongle and antenna (vfos.json)"
    : `${NC_TIP}. Reference: VFO ${s.nc_ref}` + (on ? ` – ${i.state || "starting"}` : "");
  // the card
  $("ncOn").checked = on;
  $("ncOn").disabled = !refs.length;
  const sel = $("ncRef");
  const want = refs.join(",");
  if (sel.dataset.refs !== want) {
    sel.dataset.refs = want;
    sel.replaceChildren(...refs.map((n) => new Option(`VFO ${n}`, n)));
  }
  if (document.activeElement !== sel) sel.value = s.nc_ref || "";
  sel.disabled = !refs.length;
  const set = (id, text, tip) => {
    const el = $(id);
    if (el.textContent !== text) el.textContent = text;
    el.title = tip || text;
  };
  const card = $("ncSetting");
  card.classList.toggle("nc-lit", on && !!i.locked);
  card.classList.toggle("nc-amber", on && !i.locked);
  set("ncState", on ? (i.state || "starting") : "off");
  set("ncComb", on && i.comb_khz ? `every ${ncFmt(i.comb_khz, 2, " kHz")}` : "–",
    "Spacing of the comb found: only bins within 1.5 kHz of its lines are subtracted");
  const gi = ncGainIdx(s), gs = ncGains(s), gIn = $("ncRefGain");
  gIn.max = gs.length - 1;
  if (document.activeElement !== gIn) gIn.value = gi;
  gIn.disabled = !refs.length;
  $("ncRefAuto").checked = ncAuto(s);
  $("ncRefAuto").disabled = !refs.length;
  set("ncRefGainV", `${gs[gi]} dB`, `RF gain of VFO ${s.nc_ref} while borrowed` +
    (s.nc_ref_gain_auto !== false ? " (AUTO: set by QRM)" : " (by hand)"));
  set("ncRefAdc", on ? ncAdcText(i) : "–", "A/D peak of the reference VFO over the last second: keep it below about −1 dBFS (CLIP = too much REF gain)");
  const pk = on ? i.ref_peak_db : null;
  $("ncRefAdc").classList.toggle("nc-warn", pk != null && pk > -3 && pk <= -1);
  $("ncRefAdc").classList.toggle("nc-bad", pk != null && pk > -1);
  const khz = ncKhz(s), cut = ncCut(s);
  if (document.activeElement !== $("ncDeepCut")) $("ncDeepCut").value = cut;
  $("ncDeepCut").disabled = !refs.length;
  set("ncDeepCutV", ncCutText(cut), cut ? `DEEP turns the rest of the comb down by up to ${cut} dB` : "DEEP off");
  if (document.activeElement !== $("ncDeepKhz")) $("ncDeepKhz").value = khz;
  $("ncDeepKhz").disabled = !refs.length || !cut;
  set("ncDeepKhzV", `${khz} kHz`, `DEEP works ±${khz} kHz around each comb line`);
  set("ncDeepDb", !cut ? "off" : on && i.deep_db != null ? `−${ncFmt(i.deep_db, 1, " dB")} of the rest` : "–",
    `DEEP: how much of what the subtraction left of the comb (lines + humps ±${khz} kHz) it takes now`);
  set("ncDb", on && i.locked ? ncFmt(i.db, 1, " dB") : "–",
    "Expected suppression of the adapted lines (power-weighted, from their coherence)");
  set("ncBins", on ? String(i.bins ?? 0) : "–", "Adapted 1 kHz bins (lines / noise taken out)");
  set("ncLag", on ? ncFmt(i.lag_ms, 3, " ms") : "–", "Time offset of the reference samples");
  set("ncLo", on ? ncFmt(i.lo_hz, 2, " Hz") : "–", "LO offset between the two dongles (tracked)");
  set("ncSteps", on ? String(i.steps ?? 0) : "–", "Timing steps of the two dongles followed (2 samples, ~1 a second at 1 ppm)");
  set("ncCpu", on ? ncFmt(i.cpu, 1, " %") : "–", "CPU of QRM in this VFO, % of one core (5 s mean)");
}

function ncToggle(on) {
  if (!st) return;
  st.nc = on;
  ncStatus(st);
  if (typeof renderAfSet === "function") renderAfSet();
  send({ nc: on });
}
let ncCutT = 0;
/** DEEP depth 0 … 30 dB (0 = off): shown at once, sent after the slider rests 150 ms. */
function ncSetCut(v) {
  if (!st) return;
  v = Math.round(Math.min(NC_CUT_MAX, Math.max(0, v)));
  if (v === ncCut(st)) return;
  st.nc_deep_db = v;
  st.nc_deep = v > 0;
  st.nc_deep_auto = false;                                  // moved by hand: AUTO off
  ncStatus(st);
  if (typeof renderAfSet === "function") renderAfSet();
  clearTimeout(ncCutT);
  ncCutT = setTimeout(() => send({ nc_deep_db: v }), 150);
}
let ncGainT = 0;
/** REF gain by the index of the gain step: shown at once, sent after the slider rests 150 ms. */
function ncSetGainIdx(k) {
  if (!st) return;
  const gs = ncGains(st);
  k = Math.round(Math.min(gs.length - 1, Math.max(0, k)));
  if (k === ncGainIdx(st)) return;
  const g = gs[k];
  st.nc_ref_gain = g;
  st.nc_ref_gain_auto = false;                              // moved by hand: AUTO off
  ncStatus(st);
  if (typeof renderAfSet === "function") renderAfSet();
  clearTimeout(ncGainT);
  ncGainT = setTimeout(() => send({ nc_ref_gain: g }), 150);
}
let ncKhzT = 0;
/** DEEP width 1 … 15 kHz: shown at once, sent after the slider rests 150 ms. */
function ncSetKhz(v) {
  if (!st) return;
  v = Math.round(Math.min(NC_KHZ_MAX, Math.max(NC_KHZ_MIN, v)));
  if (v === ncKhz(st)) return;
  st.nc_deep_khz = v;
  st.nc_deep_auto = false;
  ncStatus(st);
  if (typeof renderAfSet === "function") renderAfSet();
  clearTimeout(ncKhzT);
  ncKhzT = setTimeout(() => send({ nc_deep_khz: v }), 150);
}

$("ncKey").addEventListener("click", () => ncToggle(!(st && st.nc)));
$("ncOn").addEventListener("change", () => ncToggle($("ncOn").checked));
$("ncRef").addEventListener("change", () => send({ nc_ref: $("ncRef").value }));
$("ncDeepCut").addEventListener("input", () => ncSetCut(Number($("ncDeepCut").value)));
$("ncRefGain").addEventListener("input", () => ncSetGainIdx(Number($("ncRefGain").value)));
$("ncRefAuto").addEventListener("change", () => ncSetAuto($("ncRefAuto").checked));
/** AUTO (REF gain, DEEP depth and width) on, or off at the values shown now. */
function ncSetAuto(on) {
  if (!st) return;
  for (const t of [ncCutT, ncGainT, ncKhzT]) clearTimeout(t);   // a slider value not sent yet would turn it off again
  st.nc_ref_gain_auto = st.nc_deep_auto = on;
  ncStatus(st);
  if (typeof renderAfSet === "function") renderAfSet();
  send({ nc_ref_gain: on ? "auto" : ncGains(st)[ncGainIdx(st)], nc_deep_auto: on });
}
$("ncDeepKhz").addEventListener("input", () => ncSetKhz(Number($("ncDeepKhz").value)));

// ---------- the quick group under TX CONTROL: right click on the QRM key ----------
// QRM on / off, the DEEP depth and width (sliders, mouse wheel), the comb found and what the subtraction / DEEP take out now.
function ncAfGroup() {
  if (typeof afsGroup !== "function" || typeof AFS_GROUPS !== "object") return;
  const g = afsGroup("nc", "QRM", `<div class="afs-tgs afs-tgs2">
  <button type="button" data-nc="nc" title="QRM on / off: the comb of the station subtracted with the reference antenna">QRM</button>
  <button type="button" data-nc="auto" title="AUTO: QRM sets REF (as high as the A/D of the reference takes without clipping), DEEP (the lines just down to the floor) and WID (as wide as their humps) itself. Moving one of them = by hand">AUTO</button></div>
<div class="afs-sl" data-v="gain" title="REF gain: RF gain of the reference VFO while borrowed, by hand (its AGC+ off); the interference well above its floor, its A/D below −1 dBFS (REF line). Mouse wheel = one gain step"><span>REF</span><input type="range" min="0" step="1"><b></b></div>
<div class="afs-sl" data-v="cut" title="DEEP depth: what is left of the comb lines and their humps turned down by up to 0 … 30 dB (0 = off), never under the floor; 30 = a notch, a station there is lost too (mouse wheel = 1 dB)"><span>DEEP</span><input type="range" min="0" max="${NC_CUT_MAX}" step="1"><b></b></div>
<div class="afs-sl" data-v="khz" title="DEEP width: ± kHz around each comb line, 1 … 15 (mouse wheel = 1 kHz)"><span>WID</span><input type="range" min="${NC_KHZ_MIN}" max="${NC_KHZ_MAX}" step="1"><b></b></div>
<div class="afs-line" title="Spacing of the comb found"><span>COMB</span><b class="afs-nc-comb"></b></div>
<div class="afs-line" title="SUB: expected suppression of the comb lines by the subtraction (from their coherence with the reference)"><span>SUB</span><div class="afs-bar"><i class="afs-nc-bar"></i></div><b class="afs-nc-db"></b></div>
<div class="afs-line" title="DEEP: how much of what the subtraction left (lines + humps) the notch takes"><span>DEEP</span><div class="afs-bar"><i class="afs-nc-dbar"></i></div><b class="afs-nc-ddb"></b></div>`);
  const box = g.box;
  const sl = {
    gain: { row: box.querySelector('[data-v="gain"]'), get: ncGainIdx, set: ncSetGainIdx },
    cut: { row: box.querySelector('[data-v="cut"]'), get: ncCut, set: ncSetCut },
    khz: { row: box.querySelector('[data-v="khz"]'), get: ncKhz, set: ncSetKhz },
  };
  for (const s of Object.values(sl)) s.inp = s.row.querySelector("input");
  function render() {
    if (!box.isConnected || !st) return;
    const on = !!st.nc, i = st.nc_info || {}, khz = ncKhz(st), cut = ncCut(st), refs = st.nc_refs || [];
    for (const b of box.querySelectorAll("[data-nc]")) {
      b.classList.toggle("on", b.dataset.nc === "nc" ? on : ncAuto(st));
      b.disabled = !refs.length;
    }
    for (const [k, s] of Object.entries(sl)) {
      if (document.activeElement !== s.inp) s.inp.value = s.get(st);
      s.inp.disabled = !refs.length || (k === "khz" && !cut);
    }
    sl.gain.inp.max = ncGains(st).length - 1;
    sl.gain.row.querySelector("b").textContent = `${ncGains(st)[ncGainIdx(st)]}`;
    const pk = on ? i.ref_peak_db : null;
    sl.gain.row.querySelector("b").classList.toggle("nc-bad", pk != null && pk > -1);
    sl.cut.row.querySelector("b").textContent = cut ? `−${cut}` : "off";
    sl.khz.row.querySelector("b").textContent = `±${khz}k`;
    box.querySelector(".afs-nc-comb").textContent = on && i.comb_khz ? ncFmt(i.comb_khz, 2, " kHz") : "–";
    const db = on && i.locked ? i.db || 0 : 0, ddb = on && cut ? i.deep_db || 0 : 0;
    box.querySelector(".afs-nc-bar").style.width = `${Math.min(100, db / NC_DB_FULL * 100)}%`;
    box.querySelector(".afs-nc-db").textContent = !on ? "off" : i.notch ? "–" : i.locked ? `−${db.toFixed(0)} dB` : "…";
    box.querySelector(".afs-nc-dbar").style.width = `${Math.min(100, ddb / NC_DB_FULL * 100)}%`;
    box.querySelector(".afs-nc-ddb").textContent = !cut ? "off" : !on || i.deep_db == null ? "–" : `−${ddb.toFixed(0)} dB`;
    box.classList.toggle("idle", !on);
  }
  box.querySelector(".afs-tgs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-nc]");
    if (!b || !st || b.disabled) return;
    if (b.dataset.nc === "nc") ncToggle(!st.nc); else ncSetAuto(!ncAuto(st));
  });
  for (const s of Object.values(sl)) {
    s.inp.addEventListener("input", () => s.set(Number(s.inp.value)));
    s.row.addEventListener("wheel", (e) => {
      e.preventDefault();
      const dir = wheelStep(e);
      if (st && dir && !s.inp.disabled) s.set(s.get(st) + dir);
    }, { passive: false });
  }
  AFS_GROUPS.nc = { g, key: "ncKey", render, start: render, stop: () => {} };
  $("ncKey").addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (!afsOpen("nc")) afsNoRoom($("ncKey"));
  });
}
// afset.js comes after this file: register when the whole page is parsed (before afset.js restores the open groups)
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ncAfGroup, { once: true });
else ncAfGroup();
