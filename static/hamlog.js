// ---------- HAMLOG tab (LOG key, group MENU; hamlog.py): one log of the station ----------
// Loaded after app.js; uses its globals ($, store, recall, escHtml, setBodyTab, bodyTab, st, vbase, TAB_CLOSERS) and
// callcty.js (callCountry, callCtyHtml). app.js calls hlTabShown() / renderHlKey() / hlOpened() from setBodyTab.
// The page asks the launcher (/api/hamlog…) only while the tab is open: the list and statistics every HL_POLL_MS (new
// FT8 QSOs of RADIMCOM come in by themselves), the clock of the form every second.

var hlRows = [], hlFound = 0, hlTotal = 0, hlBusy = false, hlMore = true;
var hlStatsD = null, hlCty = null, hlCtyConf = new Set();         // statistics; {country: Set("band|mode")} of the log (NEW ONE / BAND / MODE)
var hlEdit = null;                          // the QSO being edited (a row of the list), null = a new one
var hlStart = null;                         // UTC start of the QSO (taken when typing the call starts)
var hlAuto = {};                            // fields filled from the call's earlier QSOs (replaced when the call changes)
var hlCallT = null, hlQT = null, hlTick = null, hlLastCall = "", hlCfg = null;
var hlFreqTyped = false, hlRigBusy = false;  // FREQ typed by hand (not followed then); a /api/rig question running
var hlModeTyped = false;                     // MODE chosen by hand (not followed then)
const HL_POLL_MS = 15000, HL_PAGE = 200;
const HL_RST = { SSB: ["59", "59"], FREEDV: ["59", "59"], FM: ["59", "59"], AM: ["59", "59"], CW: ["599", "599"], RTTY: ["599", "599"], PSK31: ["599", "599"],
  SSTV: ["595", "595"], PKT: ["", ""] };   // the rest (FT8, FT4, JT65, Q65, MSK144, JS8): dB reports, left empty
const HL_BANDS_MHZ = [["160m", 1.8, 2], ["80m", 3.5, 4], ["60m", 5.06, 5.45], ["40m", 7, 7.3], ["30m", 10.1, 10.15], ["20m", 14, 14.35],
  ["17m", 18.068, 18.168], ["15m", 21, 21.45], ["12m", 24.89, 24.99], ["10m", 28, 29.7], ["6m", 50, 54], ["4m", 70, 71], ["2m", 144, 148],
  ["70cm", 420, 450], ["23cm", 1240, 1300], ["13cm", 2300, 2450], ["3cm", 10000, 10500]];
const HL_BAND_ORDER = HL_BANDS_MHZ.map((b) => b[0]);

const hlBandOf = (mhz) => (HL_BANDS_MHZ.find(([, lo, hi]) => mhz >= lo && mhz <= hi) || [""])[0];
// the DXCC entity of a call; GB (special event stations) is "United Kingdom" in callcty.js, not an entity: unknown
const hlCtyKey = (call) => { const v = callCountry(call); return v && v.name !== "United Kingdom" ? v.name : ""; };
const hlUtc = (d = new Date()) => ({ date: d.toISOString().slice(0, 10), time: d.toISOString().slice(11, 19) });
const hlTs = (ts) => (ts ? new Date(ts * 1000).toISOString() : "");
const hlQrzUrl = (call) => `https://www.qrz.com/db/${encodeURIComponent(String(call || "").toUpperCase())}`;

async function hlApi(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

// ---------- the key and the tab ----------
function hlTabShown() { return recall("hlOn") === "1"; }
function setHlOn(on) {
  store("hlOn", on ? "1" : "0");
  if (on) setBodyTab("hl");
  else if (bodyTab === "hl") setBodyTab("scope");
  else renderHlKey();
}
function renderHlKey() {
  const on = hlTabShown();
  $("hlKey").classList.toggle("on", on);
  $("hlTab").hidden = !on;
}
$("hlKey").addEventListener("click", () => setHlOn(!(hlTabShown() && bodyTab === "hl")));
TAB_CLOSERS.hl = setHlOn;      // the red × of the tab (app.js adds the × only to the tabs it knows: added here)
{
  const x = document.createElement("span");
  x.className = "tab-x"; x.textContent = "×"; x.title = "Close the tab (switches its key off)";
  $("hlTab").append(x);
}

function hlOpened() {
  if (!$("hlFreq").value) hlFromRig(true);
  hlLoadCfg();
  hlLoad(true);
  hlLoadStats();
  if (hlView === "stats") hlViewRefresh();     // STATS left open: counted again (nothing is counted while the tab is closed)
  hlClock();
  if (!hlTick) hlTick = setInterval(hlClock, 1000);
  setTimeout(() => { if (!hlEdit && document.activeElement !== $("hlQ")) $("hlCall").focus(); });
}
// the clock of the form; stops by itself when the tab is closed
function hlClock() {
  if (bodyTab !== "hl" || document.hidden) {
    if (bodyTab !== "hl" && hlTick) { clearInterval(hlTick); hlTick = null; }
    return;
  }
  if ($("hlNow").classList.contains("on") && !hlEdit) {
    const u = hlUtc(hlStart || new Date());
    if ($("hlDate").value !== u.date) $("hlDate").value = u.date;
    if ($("hlTime").value !== u.time) $("hlTime").value = u.time;
  }
  // a new QSO follows the radio / VFO every 2 s until its call is typed (then the QSO is on that frequency)
  if (!hlEdit && !hlStart && !hlFreqTyped && Date.now() % 2000 < 1000) hlFromRig(true, true);
}
// only the statistics (small); the list again only when the number of QSOs changed (a new FT8 QSO, another page)
setInterval(() => { if (bodyTab === "hl" && !document.hidden) hlLoadStats(true); }, HL_POLL_MS);

// ---------- the form ----------
function hlSetMode(mode, rst = true) {
  const sel = $("hlMode");
  if (![...sel.options].some((o) => o.value === mode)) sel.add(new Option(mode, mode));
  sel.value = mode;
  if (rst) {
    const d = HL_RST[mode] || ["", ""];
    $("hlRstS").value = d[0];
    $("hlRstR").value = d[1];
  }
}
function hlSetFreq(mhz) {
  $("hlFreq").value = mhz ? (+mhz).toFixed(mhz >= 1000 ? 3 : 4).replace(/0+$/, "").replace(/\.$/, "") : "";
  $("hlBand").value = mhz ? hlBandOf(+mhz) : "";
}
/** Frequency and mode of the VFO window (what its display shows), else from the FT-897.
 * freqOnly: following it (every 2 s); the frequency / mode typed or chosen in the form by hand stays. */
async function hlFromRig(quiet = false, freqOnly = false) {
  if (freqOnly && hlRigBusy) return;
  let hz = null, mode = null, from = "";
  if (st && st.tune_hz) { hz = st.tune_hz; mode = st.mode; from = typeof active !== "undefined" && active && active.name ? `VFO ${active.name}` : "VFO"; }
  else {
    hlRigBusy = true;
    try {
      const d = await fetch(vbase + "/api/rig").then((r) => (r.ok ? r.json() : null));
      if (d && d.here && d.radio && d.radio.hz) { hz = d.radio.hz; mode = d.radio.mode; from = "FT-897"; }
    } catch (e) { /* no radio */ }
    finally { hlRigBusy = false; }
  }
  let sat = null;
  if (hz) {
    hlRigBusy = true;
    try { sat = await hlSatNow(hz); } finally { hlRigBusy = false; }
  }
  if (sat && sat.up) { hz = sat.up; from = `${from}, uplink of ${sat.name}`; }   // a satellite QSO: FREQ = the uplink
  if (!hz) { if (!quiet) hlMsg("no frequency: no radio and no VFO", true); return; }
  if (freqOnly) {
    if (hlEdit || hlFreqTyped) return;          // the form changed while asking
    hlSatSet(sat);
    if (document.activeElement !== $("hlFreq")) hlSetFreq(hz / 1e6);
    if (!hlModeTyped && document.activeElement !== $("hlMode")) hlRigMode(mode);
    return;
  }
  hlFreqTyped = false; hlModeTyped = false; hlSatTyped = false;
  hlSatSet(sat);
  hlSetFreq(hz / 1e6);
  hlRigMode(mode);
  if (!quiet) hlMsg(`from ${from}`);
}

// ---------- satellite QSO: the SAT row from the Doppler of the VFO (SATELLITES › TRACK), else from the rotor tracking ----------
const HL_SAT_LETTER = { "15m": "H", "10m": "A", "2m": "V", "70cm": "U", "23cm": "L", "13cm": "S", "6cm": "C", "3cm": "X" };
const HL_SAT_LOTW = { ISS: "ARISS" };      // short names (satShort) that LoTW knows by another name
let hlSatTyped = false;                    // the SAT row typed by hand: no longer filled
// amateur satellite segments (Hz): the rotor tracking counts only when the VFO is in one (not on HF beside a pass)
const HL_SAT_SEGS = [[29.3e6, 29.55e6], [145.8e6, 146e6], [435e6, 438e6], [1260e6, 1270e6], [2400e6, 2450e6], [10450e6, 10500e6]];
/** {name, rx, up} (Hz in the satellite's frame) of the satellite followed now, null without one. hz: the VFO frequency. */
async function hlSatNow(hz) {
  const name = (n) => { const s = satShort(n || "").toUpperCase(); return HL_SAT_LOTW[s] || s; };
  const d = await satFetch("/api/sat/doppler").catch(() => null);
  if (d && d.on && d.f_sat) return { name: name(d.name), rx: d.f_sat, up: d.f_up_sat || null };
  if (!HL_SAT_SEGS.some(([lo, hi]) => hz >= lo && hz <= hi)) return null;
  const r = typeof rotorBase === "function" ? await satFetch("/api/sat/rotor", undefined, rotorBase()).catch(() => null) : null;
  return r && r.on && r.name ? { name: name(r.name), rx: null, up: null } : null;
}
function hlMhzText(mhz) {
  return mhz ? (+mhz).toFixed(6).replace(/0+$/, "").replace(/\.$/, "") : "";
}
/** Fills the SAT row (not over what was typed); without a satellite it stays as it is (CLEAR empties it). */
function hlSatSet(sat) {
  if (!sat || hlSatTyped || hlEdit || [$("hlSat"), $("hlRx"), $("hlRxBand"), $("hlSatMode")].includes(document.activeElement)) return;
  $("hlSat").value = sat.name;
  const rx = sat.rx ? sat.rx / 1e6 : null, up = sat.up ? sat.up / 1e6 : null;
  $("hlRx").value = hlMhzText(rx);
  $("hlRxBand").value = rx ? hlBandOf(rx) : "";
  const a = up && HL_SAT_LETTER[hlBandOf(up)], b = rx && HL_SAT_LETTER[hlBandOf(rx)];
  $("hlSatMode").value = a && b ? `${a}/${b}` : "";
}
/** The log mode from the VFO / radio mode; a digital mode chosen in the form stays on USB / LSB / DIG. */
function hlRigMode(mode) {
  const m = String(mode || "").toUpperCase();
  const dig = ["FT8", "FT4", "LQ8", "RTTY", "PSK31", "JT65", "Q65", "MSK144", "JS8", "SSTV", "PKT"].includes($("hlMode").value);
  const map = { USB: "SSB", LSB: "SSB", CW: "CW", CWR: "CW", FM: "FM", NFM: "FM", AM: "AM", WFM: "FM", FREEDV: "FREEDV" };
  if (m === "DIG" || m === "PKT" || m === "DATA") { if (!dig) hlSetMode("FT8"); }
  else if (map[m] && !(dig && (m === "USB" || m === "LSB")) && $("hlMode").value !== map[m]) hlSetMode(map[m]);
}
function hlMsg(text, bad = false) {
  const el = $("hlMsg");
  el.textContent = text;
  el.title = text;
  el.classList.toggle("bad", bad);
  clearTimeout(el._t);
  if (text && !bad) el._t = setTimeout(() => { el.textContent = ""; }, 5000);
}
function hlFormGet() {
  const f = (id) => $(id).value.trim();
  const call = f("hlCall").toUpperCase(), mode = $("hlMode").value;
  const q = {
    call, qso_date: f("hlDate").replace(/-/g, ""), time_on: f("hlTime").replace(/:/g, "").padEnd(6, "0"),
    freq: f("hlFreq").replace(",", "."), band: f("hlBand").toLowerCase(), mode, rst_sent: f("hlRstS"), rst_rcvd: f("hlRstR"),
    tx_pwr: f("hlPwr"), name: f("hlName"), qth: f("hlQth"), gridsquare: f("hlGrid").toUpperCase(), comment: f("hlCmt"),
    sat_name: f("hlSat").toUpperCase(), freq_rx: f("hlRx").replace(",", "."), band_rx: f("hlRxBand").toLowerCase(),
    sat_mode: f("hlSatMode").toUpperCase(),
  };
  // a satellite QSO is PROP_MODE SAT; another propagation of an edited QSO stays, SAT goes with the satellite
  q.prop_mode = q.sat_name ? "SAT" : hlEdit && hlEdit.prop_mode !== "SAT" ? hlEdit.prop_mode || "" : "";
  if (!q.band_rx && q.freq_rx) q.band_rx = hlBandOf(+q.freq_rx);
  const v = callCountry(call);
  if (v) q.country = v.name;
  return q;
}
function hlFormClear(keepFreq = true) {
  hlEdit = null; hlStart = null; hlAuto = {}; hlLastCall = ""; hlFreqTyped = false; hlModeTyped = false; hlSatTyped = false;
  for (const id of ["hlCall", "hlName", "hlQth", "hlGrid", "hlCmt", "hlSat", "hlRx", "hlRxBand", "hlSatMode"]) $(id).value = "";
  hlSetMode($("hlMode").value);
  if (!keepFreq) hlSetFreq(null);
  $("hlNow").classList.add("on");
  $("hlNewTitle").textContent = "NEW QSO";
  $("hlNewB").classList.remove("warn");
  $("hlLog").textContent = "LOG QSO";
  $("hlDel").hidden = true;
  for (const tr of $("hlRows").querySelectorAll("tr.sel")) tr.classList.remove("sel");
  hlClock();
  hlCallChanged();
}
function hlFormFill(r) {
  hlEdit = r; hlAuto = {}; hlStart = null;
  $("hlCall").value = r.call || "";
  $("hlDate").value = r.qso_date ? `${r.qso_date.slice(0, 4)}-${r.qso_date.slice(4, 6)}-${r.qso_date.slice(6, 8)}` : "";
  const t = (r.time_on || "").padEnd(6, "0");
  $("hlTime").value = `${t.slice(0, 2)}:${t.slice(2, 4)}:${t.slice(4, 6)}`;
  $("hlNow").classList.remove("on");
  hlSetMode(r.mode || "SSB", false);
  $("hlFreq").value = r.freq ? String(+r.freq) : "";
  $("hlBand").value = r.band || "";
  $("hlRstS").value = r.rst_sent || ""; $("hlRstR").value = r.rst_rcvd || "";
  $("hlPwr").value = r.tx_pwr || ""; $("hlName").value = r.name || ""; $("hlQth").value = r.qth || "";
  $("hlGrid").value = r.gridsquare || ""; $("hlCmt").value = r.comment || "";
  $("hlSat").value = r.sat_name || ""; $("hlRx").value = r.freq_rx ? String(+r.freq_rx) : "";
  $("hlRxBand").value = r.band_rx || ""; $("hlSatMode").value = r.sat_mode || "";
  $("hlNewTitle").textContent = `EDIT QSO · ${r.source === "manual" ? "typed in" : r.source || ""}`;
  $("hlNewB").classList.add("warn");
  $("hlLog").textContent = "SAVE";
  $("hlDel").hidden = false;
  hlCallChanged();
}

async function hlSave() {
  const q = hlFormGet();
  if (!q.call) { hlMsg("enter the callsign", true); $("hlCall").focus(); return; }
  if (!q.band && q.freq) q.band = hlBandOf(+q.freq);
  if (!hlEdit) {
    if ($("hlNow").classList.contains("on")) {
      const u = hlUtc(hlStart || new Date());
      q.qso_date = u.date.replace(/-/g, ""); q.time_on = u.time.replace(/:/g, "");
    }
    const off = hlUtc();
    q.time_off = off.time.replace(/:/g, "");
  }
  try {
    const body = hlEdit ? { id: hlEdit.id, qso: { ...hlEdit, ...q } } : { qso: q };
    if (hlEdit) for (const k of ["id", "ts", "extra", "source", "added"]) delete body.qso[k];
    await hlApi("/api/hamlog/qso", body);
    hlMsg(hlEdit ? `${q.call} saved` : `${q.call} logged`);
    hlNeedAt = 0;                         // the FT8 roster reads the log again with the next decode
    if ($("hlPwr").value) store("hlPwr", $("hlPwr").value);
    hlFormClear();
    hlLoad(true);
    hlLoadStats();
    $("hlCall").focus();
  } catch (e) { hlMsg(e.message, true); }
}
async function hlDelete() {
  if (!hlEdit || !confirm(`Delete the QSO with ${hlEdit.call} (${hlEdit.qso_date} ${hlEdit.time_on}) from the log?`)) return;
  try {
    await hlApi("/api/hamlog/qso", { delete: true, id: hlEdit.id });
    hlMsg(`${hlEdit.call} deleted`);
    hlFormClear();
    hlLoad(true);
    hlLoadStats();
  } catch (e) { hlMsg(e.message, true); }
}

// ---------- the callsign: earlier QSOs, country, what is new ----------
function hlCallChanged() {
  const call = $("hlCall").value.trim().toUpperCase();
  $("hlQrz").href = call ? hlQrzUrl(call) : "https://www.qrz.com/";
  $("hlQrz").classList.toggle("dis", !call);
  if (call && !hlStart && !hlEdit && $("hlNow").classList.contains("on")) {
    hlStart = new Date();                       // the QSO starts now, on the frequency of now
    if (!hlFreqTyped) hlFromRig(true, true);
  }
  if (!call) hlStart = null;
  clearTimeout(hlCallT);
  hlCallT = setTimeout(() => hlCallInfo(call), call.length >= 3 ? 200 : 0);
}
async function hlCallInfo(call, fill = true) {
  if (call === hlLastCall && call) return;
  hlLastCall = call;
  const box = $("hlCallInfo");
  if (call.length < 3) { box.innerHTML = hlCallEmpty(); return; }
  let d;
  try { d = await hlApi(`/api/hamlog/call?c=${encodeURIComponent(call)}`); } catch (e) { box.innerHTML = `<span class="err">${escHtml(e.message)}</span>`; return; }
  if ($("hlCall").value.trim().toUpperCase() !== call) return;   // typed further meanwhile
  // the fields known from earlier QSOs: filled when empty or filled by an earlier call
  const kn = d.known || {};
  if (!hlEdit && fill) {
    for (const [id, k] of [["hlName", "name"], ["hlQth", "qth"], ["hlGrid", "gridsquare"]]) {
      const el = $(id);
      if (!el.value || hlAuto[id] === el.value) { el.value = kn[k] || ""; hlAuto[id] = el.value; }
    }
  }
  hlCallD = d;
  box.innerHTML = hlCallHtml(call, d);
  if (hlCfg && hlCfg.qrz_auto && hlCfg.has_qrz_password && /\d[A-Z]/.test(call)) {
    clearTimeout(hlQrzT);
    hlQrzT = setTimeout(() => hlQrz(call), 500);     // the call is still being typed: asked once it rests
  }
}

// ---------- QRZ.com lookup (hamlog.py qrz_lookup: cached 30 days on the server) ----------
var hlQrzD = null, hlQrzT = null, hlCallD = null;   // {call, data, err}; the last earlier-QSO answer
// QRZ.com writes many names in capitals: plain words get a capital first letter, SP-YOTA, OM0ABC, II stay as they are
const hlTitle = (s) => String(s || "").split(/(\s+)/).map((w) => (/^[\p{L}']{2,}$/u.test(w) && !/^(II|III|IV)$/.test(w)
  ? w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() : w)).join("");
const hlUniq = (a) => a.filter((v, i) => v && a.findIndex((x) => x && x.toLowerCase() === v.toLowerCase()) === i);
async function hlQrz(call, force = false) {
  if ($("hlCall").value.trim().toUpperCase() !== call) return;
  if (hlQrzD && hlQrzD.call === call && !force) return;
  hlQrzD = { call, busy: true };
  hlQrzRender();
  try {
    const d = await hlApi(`/api/hamlog/lookup?c=${encodeURIComponent(call)}${force ? "&force=1" : ""}`);
    hlQrzD = { call, data: d.data, cached: d.cached };
  } catch (e) { hlQrzD = { call, err: e.message }; }
  if ($("hlCall").value.trim().toUpperCase() !== call) return;
  const q = hlQrzD.data;
  if (q && !hlEdit) {
    // the empty fields (or those filled by an earlier call) from QRZ.com; what the log knew stays
    // NAME: the first name as hams use it; a club: its whole name (CLUB SP-YOTA)
    const first = (q.nickname || q.fname || "").split(/\s+/)[0];
    const club = /^(club|klub|radio|radioclub|radioklub|rk|arc|ars)$/i.test(first);
    const fill = { hlName: hlTitle(club ? [q.fname, q.name].filter(Boolean).join(" ") : first),
      hlQth: hlTitle(q.addr2 && q.addr2.toLowerCase() !== (q.country || "").toLowerCase() ? q.addr2 : ""), hlGrid: (q.grid || "").toUpperCase() };
    for (const [id, v] of Object.entries(fill)) {
      const el = $(id);
      if (v && (!el.value || (hlAuto[id] === el.value && !(hlCallD && hlCallD.n)))) { el.value = v; hlAuto[id] = v; }
    }
    // distance / heading from the grid; the fields just filled from QRZ.com are not refilled from the log (it emptied them)
    if (fill.hlGrid) { hlLastCall = ""; hlCallInfo(call, false); return; }
  }
  hlQrzRender();
}
function hlQrzHtml(call) {
  const z = hlQrzD && hlQrzD.call === call ? hlQrzD : null;
  if (!hlCfg || !hlCfg.has_qrz_password) return "";
  const btn = `<button class="key small hl-qrz-btn" data-qrz="${escHtml(call)}" title="Ask QRZ.com again (not from the cache)">⟳</button>`;
  if (!z) return `<div class="hl-ci-qrz"><span class="hl-ci-lbl">QRZ.COM</span><button class="key small hl-qrz-btn" data-qrz="${escHtml(call)}" title="Look the call up on QRZ.com">LOOK UP</button></div>`;
  if (z.busy) return `<div class="hl-ci-qrz"><span class="hl-ci-lbl">QRZ.COM</span><span class="muted">looking up…</span></div>`;
  if (z.err) return `<div class="hl-ci-qrz"><span class="hl-ci-lbl">QRZ.COM</span><span class="err" title="${escHtml(z.err)}">${escHtml(z.err)}</span>${btn}</div>`;
  const q = z.data;
  if (!q) return `<div class="hl-ci-qrz"><span class="hl-ci-lbl">QRZ.COM</span><span class="muted">${escHtml(call)} is not on QRZ.com</span>${btn}</div>`;
  const name = hlTitle([q.fname, q.name].filter(Boolean).join(" "));
  const place = hlUniq([hlTitle(q.addr2), q.state, q.country]).join(", ");
  const extra = [q.grid && `grid ${q.grid}`, q.qslmgr && `QSL ${q.qslmgr}`, q.lotw === "1" && "LoTW", q.eqsl === "1" && "eQSL", q.mqsl === "1" && "paper QSL",
    q.class && `class ${q.class}`].filter(Boolean).join(" · ");
  const tip = `QRZ.com${z.cached ? " (from the cache)" : ""}: ${name}\n${[q.addr1, q.addr2, q.state, q.zip, q.country].filter(Boolean).join(", ")}${q.email ? "\n" + q.email : ""}`;
  return `<div class="hl-ci-qrz" title="${escHtml(tip)}">${q.image ? `<img class="hl-qrz-img" src="${escHtml(q.image)}" alt="" onerror="this.remove()">` : ""}` +
    `<span class="hl-ci-lbl">QRZ.COM</span><b>${escHtml(name)}</b><span class="pl">${escHtml(place)}</span>${extra ? `<span class="ex">${escHtml(extra)}</span>` : ""}${btn}</div>`;
}
function hlQrzRender() {
  const call = $("hlCall").value.trim().toUpperCase();
  const old = $("hlCallInfo").querySelector(".hl-ci-qrz");
  const html = call.length >= 3 ? hlQrzHtml(call) : "";
  if (old) old.outerHTML = html || "<i hidden></i>";
  else if (html) { const head = $("hlCallInfo").querySelector(".hl-ci-head"); if (head) head.insertAdjacentHTML("afterend", html); }
}
$("hlCallInfo").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-qrz]");
  if (b) { e.stopPropagation(); hlQrz(b.dataset.qrz, true); }
}, true);
function hlCallEmpty() {
  return `<div class="hl-ci-empty">Type a callsign: its earlier QSOs, country, distance and what would be new appear here.</div>`;
}
/** Distance / bearing from the station to a grid (location of SETTINGS › LOCATION, via app.js's location if loaded). */
function hlKmAz(grid) {
  const g = String(grid || "").toUpperCase();
  if (!/^[A-R]{2}\d{2}([A-X]{2})?/.test(g) || !hlCfg || !hlCfg.my_grid) return null;
  const ll = (s) => {
    let lon = (s.charCodeAt(0) - 65) * 20 - 180 + (+s[2]) * 2, lat = (s.charCodeAt(1) - 65) * 10 - 90 + (+s[3]), w = 2, h = 1;
    if (s.length >= 6 && /[A-X]{2}/.test(s.slice(4, 6))) { w /= 24; h /= 24; lon += (s.charCodeAt(4) - 65) * w; lat += (s.charCodeAt(5) - 65) * h; }
    return [lat + h / 2, lon + w / 2];
  };
  const [a, b] = [ll(hlCfg.my_grid), ll(g)].map(([la, lo]) => [la * Math.PI / 180, lo * Math.PI / 180]);
  const dl = b[1] - a[1];
  const km = 6371 * 2 * Math.asin(Math.sqrt(Math.sin((b[0] - a[0]) / 2) ** 2 + Math.cos(a[0]) * Math.cos(b[0]) * Math.sin(dl / 2) ** 2));
  const az = (Math.atan2(Math.sin(dl) * Math.cos(b[0]), Math.cos(a[0]) * Math.sin(b[0]) - Math.sin(a[0]) * Math.cos(b[0]) * Math.cos(dl)) * 180 / Math.PI + 360) % 360;
  return { km: Math.round(km), az: Math.round(az) };
}
function hlCallHtml(call, d) {
  const band = $("hlBand").value.toLowerCase(), mode = $("hlMode").value;
  const cty = callCountry(call), ck = cty ? cty.name : "";
  const done = (hlCty && ck && hlCty.get(ck)) || new Set();
  // what this QSO would be new for: the country, the country on the band, on the band and mode; the call itself
  let news = "";
  if (ck && hlCty) {
    if (!done.size) news = `<i class="sdg-c bad" title="${escHtml(ck)} is not in the log yet">NEW COUNTRY</i>`;
    else if (band && ![...done].some((s) => s.startsWith(band + "|"))) news = `<i class="sdg-c warn" title="${escHtml(ck)} not yet on ${band}">NEW BAND</i>`;
    else if (band && !done.has(`${band}|${mode}`)) news = `<i class="sdg-c warn" title="${escHtml(ck)} not yet in ${mode} on ${band}">NEW MODE</i>`;
    // the country is done on this band and mode: WORKED only once this call is in the log (after LOG QSO), NEW before
    else if (d.qsos.length) news = `<i class="sdg-c on" title="${escHtml(call)} is in the log; ${escHtml(ck)} already in ${mode} on ${band || "this band"}">WORKED</i>`;
    else news = `<i class="sdg-c warn" title="${escHtml(call)} is not in the log yet (${escHtml(ck)} already in ${mode} on ${band || "this band"})">NEW</i>`;
  }
  // the same band and mode already in the log: DUPE; when it is only the QSO just made (FT8 of RADIMCOM logs itself
  // after RR73, a QSO logged here a moment ago): LOGGED with its time
  // (the QSO open in the form for editing is not a dupe of itself)
  const same = band ? d.qsos.filter((r) => r.band === band && r.mode === mode && !(hlEdit && r.id === hlEdit.id)) : [];
  const now = Date.now() / 1000, fresh = same.length && same.every((r) => now - r.ts < 1800);
  const dupe = same.length > 0 && !fresh;
  const logged = fresh ? same[0] : null;
  const grid = $("hlGrid").value.trim() || (d.known || {}).gridsquare;
  const ka = hlKmAz(grid);
  const head = `<div class="hl-ci-head"><a class="hl-ci-call" href="${hlQrzUrl(call)}" target="_blank" rel="noopener" title="${escHtml(call)} on QRZ.com">${escHtml(call)} <span>↗</span></a>` +
    `<span class="hl-ci-cty">${cty ? callCtyHtml(call) : "<span class='muted'>country unknown</span>"}</span>${news}` +
    (dupe ? `<i class="sdg-c bad" title="Already worked on this band in this mode (earlier QSO below)">DUPE ${band} ${escHtml(mode)}</i>` : "") +
    (logged ? `<i class="sdg-c on" title="This QSO is already in the log (${escHtml(logged.source === "manual" ? "typed in" : logged.source || "")}), no need to log it again">LOGGED ${escHtml((logged.time_on || "").slice(0, 2))}:${escHtml((logged.time_on || "").slice(2, 4))}</i>` : "") + `</div>`;
  const kn = d.known || {};
  const facts = [
    ka ? `<span title="Distance and beam heading from the station (${escHtml(hlCfg.my_grid)} → ${escHtml(grid)})"><b>${ka.km.toLocaleString("en")} km</b> · ${ka.az}°</span>` : "",
    kn.cont ? `<span title="Continent">${escHtml(kn.cont)}</span>` : "",
    kn.cqz ? `<span title="CQ zone">CQ ${escHtml(kn.cqz)}</span>` : "", kn.ituz ? `<span title="ITU zone">ITU ${escHtml(kn.ituz)}</span>` : "",
    kn.iota ? `<span title="IOTA">${escHtml(kn.iota)}</span>` : "",
  ].filter(Boolean).join("");
  let body;
  if (!d.n) body = `<div class="hl-ci-none">No QSO with ${escHtml(call)} in the log yet.</div>`;
  else {
    const first = hlTs(d.first).slice(0, 10), last = hlTs(d.last).slice(0, 10);
    const slots = HL_BAND_ORDER.filter((b) => d.bands.includes(b)).concat(d.bands.filter((b) => !HL_BAND_ORDER.includes(b)))
      .map((b) => `<i class="sdg-c${b === band ? " on" : ""}" title="Worked on ${b}: ${escHtml(d.slots.filter((s) => s.startsWith(b + "|")).map((s) => s.split("|")[1]).join(", "))}">${b}</i>`).join("");
    const rows = d.qsos.slice(0, 6).map((r) =>
      `<tr data-id="${r.id}" title="${escHtml(r.comment || "")}"><td>${escHtml(r.qso_date.slice(0, 4))}-${escHtml(r.qso_date.slice(4, 6))}-${escHtml(r.qso_date.slice(6, 8))}</td>` +
      `<td>${escHtml((r.time_on || "").slice(0, 2))}:${escHtml((r.time_on || "").slice(2, 4))}</td><td>${escHtml(r.band || "")}</td><td>${escHtml(r.mode || "")}</td>` +
      `<td>${escHtml(r.rst_sent || "")}/${escHtml(r.rst_rcvd || "")}</td><td class="nm">${escHtml(r.name || r.comment || "")}</td></tr>`).join("");
    body = `<div class="hl-ci-sum"><span>in the log: <b>${d.n}</b> earlier QSO${d.n > 1 ? "s" : ""}</span><span title="First QSO">first ${first}</span><span title="Last QSO">last ${last}</span>` +
      `<span title="Modes of the earlier QSOs">worked in ${escHtml(d.modes.join(" · "))}</span></div>` +
      `<div class="chips hl-ci-bands"><span class="hl-ci-lbl">BANDS WORKED</span>${slots}</div>` +
      `<div class="hl-ci-lbl">EARLIER QSOs <span>(click = show them in the log)</span></div>` +
      `<table class="hl-ci-tab"><tbody>${rows}</tbody></table>` + (d.n > 6 ? `<div class="hl-ci-more">+ ${d.n - 6} more: search the log</div>` : "");
  }
  return head + hlQrzHtml(call) + (facts ? `<div class="hl-ci-facts">${facts}</div>` : "") + body;
}

// ---------- statistics ----------
async function hlLoadStats(poll = false) {
  try { hlStatsD = await hlApi("/api/hamlog/stats"); } catch (e) { $("hlStats").innerHTML = `<span class="err">${escHtml(e.message)}</span>`; return; }
  if (poll && hlStatsD.total === hlTotal) return;                 // nothing new
  if (poll) { hlLoad(false, true); if (hlView === "stats") hlViewRefresh(); }
  hlCty = new Map();
  hlCtyConf = new Set();
  for (const [call, band, mode, conf] of hlStatsD.worked) {
    const k = hlCtyKey(call);
    if (!k) continue;
    if (!hlCty.has(k)) hlCty.set(k, new Set());
    hlCty.get(k).add(`${band}|${mode}`);
    if (conf) hlCtyConf.add(k);
  }
  hlRenderStats();
  hlFillFilters();
  hlQslRender();
  if (hlLastCall) { const c = hlLastCall; hlLastCall = ""; hlCallInfo(c, false); }   // NEW / WORKED again with the new counts
}
function hlRenderStats() {
  const s = hlStatsD;
  if (!s) return;
  const bars = (obj, order) => {
    const ent = Object.entries(obj).sort((a, b) => (order ? order.indexOf(a[0]) - order.indexOf(b[0]) : b[1] - a[1]));
    const max = Math.max(1, ...ent.map((e) => e[1]));
    return ent.slice(0, 8).map(([k, n]) => `<div class="hl-bar" title="${escHtml(k)}: ${n} QSOs"><span>${escHtml(k)}</span><i style="width:${(n / max * 100).toFixed(1)}%"></i><em>${n}</em></div>`).join("");
  };
  const bandOrd = [...HL_BAND_ORDER, ...Object.keys(s.bands).filter((b) => !HL_BAND_ORDER.includes(b))];
  const best = s.best ? `<span title="The longest QSO: ${escHtml(s.best.call)} ${escHtml(s.best.gridsquare || "")} on ${escHtml(s.best.band || "")} ${escHtml(s.best.mode || "")}">BEST DX <b>${(+s.best.distance).toLocaleString("en")} km</b> ${escHtml(s.best.call)}</span>` : "";
  $("hlStats").innerHTML =
    `<div class="hl-kpis"><div title="QSOs in the log"><b>${s.total.toLocaleString("en")}</b><span>QSOs</span></div>` +
    `<div title="Different callsigns"><b>${s.calls.toLocaleString("en")}</b><span>CALLS</span></div>` +
    `<div title="Countries (DXCC entities by the callsign prefix): ${hlCty.size} worked, ${hlCtyConf.size} confirmed"><b>${hlCty.size}</b><span>COUNTRIES</span></div>` +
    `<div title="Confirmed QSOs (LoTW, eQSL, QRZ.com logbook, paper QSL): ${s.confirmed} of ${s.total}; confirmed countries: ${hlCtyConf.size}"><b class="cf">${s.confirmed.toLocaleString("en")}</b><span>CONFIRMED</span></div>` +
    `<div title="QSOs today (UTC)"><b>${s.today}</b><span>TODAY</span></div></div>` +
    `<div class="hl-bars"><div>${bars(s.bands, bandOrd)}</div><div>${bars(s.modes)}</div></div>` +
    `<div class="hl-stline">${best}${s.first ? `<span title="The oldest and newest QSO">${hlTs(s.first).slice(0, 10)} … ${hlTs(s.last).slice(0, 10)}</span>` : ""}</div>`;
}
function hlFillFilters() {
  const s = hlStatsD;
  const fill = (id, keys, all) => {
    const sel = $(id), v = sel.value;
    sel.replaceChildren(new Option(all, ""), ...keys.map((k) => new Option(k, k)));
    sel.value = keys.includes(v) ? v : "";
  };
  fill("hlFBand", [...HL_BAND_ORDER.filter((b) => s.bands[b]), ...Object.keys(s.bands).filter((b) => b !== "?" && !HL_BAND_ORDER.includes(b))], "ALL BANDS");
  fill("hlFMode", Object.keys(s.modes).filter((m) => m !== "?").sort(), "ALL MODES");
  fill("hlFSrc", Object.keys(s.sources).map((k) => k), "ALL SOURCES");
  for (const o of $("hlFSrc").options) if (o.value === "manual") o.textContent = "typed in";
}

// ---------- the log list ----------
function hlFilterArgs() {
  return `q=${encodeURIComponent($("hlQ").value.trim())}&band=${encodeURIComponent($("hlFBand").value)}` +
    `&mode=${encodeURIComponent($("hlFMode").value)}&src=${encodeURIComponent($("hlFSrc").value)}&qsl=${$("hlFQsl").value}`;
}
/** The confirmations of a QSO as letters: L LoTW, E eQSL, Q QRZ.com logbook, P paper. */
function hlQslTxt(r) {
  return [r.lotw_qsl_rcvd === "Y" && "L", r.eqsl_qsl_rcvd === "Y" && "E", r.qrz_qsl_rcvd === "Y" && "Q", r.qsl_rcvd === "Y" && "P"].filter(Boolean).join("");
}

// ---------- the MAP view: grid squares worked / confirmed (the filters of the list apply) ----------
var hlMap = null, hlMapLay = null, hlView = "list", hlMapBusy = false;
function hlSetView(v) {
  hlView = v;
  for (const b of document.querySelectorAll("[data-hl-view]")) b.classList.toggle("on", b.dataset.hlView === v);
  $("hlMapBox").hidden = v !== "map";
  $("hlStBox").hidden = v !== "stats";
  $("hlBody").hidden = v !== "list";
  hlViewRefresh();
}
/** The search / a filter / the number of QSOs changed: the MAP or STATS view drawn again (the list loads itself). */
function hlViewRefresh() {
  if (hlView === "map") hlDrawMap();
  else if (hlView === "stats" && typeof hlStatsDraw === "function") hlStatsDraw();   // hlstats.js
}
document.querySelector(".hl-views").addEventListener("click", (e) => {
  const b = e.target.closest("[data-hl-view]");
  if (b) hlSetView(b.dataset.hlView);
});
const hlGridBounds = (g) => {
  const lon = (g.charCodeAt(0) - 65) * 20 - 180 + (+g[2]) * 2, lat = (g.charCodeAt(1) - 65) * 10 - 90 + (+g[3]);
  return [[lat, lon], [lat + 1, lon + 2]];
};
async function hlDrawMap() {
  if (hlMapBusy) return;
  hlMapBusy = true;
  try {
    if (!hlMap) {
      await Promise.all([satAsset("/static/leaflet/leaflet.css"), satAsset("/static/leaflet/leaflet.js")]);
      hlMap = L.map($("hlMap"), { worldCopyJump: true, minZoom: 2 }).setView([48, 15], 4);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 10, className: "hfdl-dark",
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors',
      }).addTo(hlMap);
      hlMapLay = L.layerGroup().addTo(hlMap);
      mapViewKeep(hlMap, "hl");
      if (!MAP_ONLY) hlMapPopout();
    }
    setTimeout(() => hlMap.invalidateSize());
    const d = await hlApi(`/api/hamlog/grids?${hlFilterArgs()}`);
    hlMapLay.clearLayers();
    const ent = Object.entries(d.grids);
    const max = Math.max(1, ...ent.map(([, v]) => v[0]));
    let conf = 0;
    for (const [g, [n, c, calls]] of ent) {
      const ok = c > 0;
      if (ok) conf++;
      const col = ok ? "#3cf07c" : "#ffb547";
      L.rectangle(hlGridBounds(g), { color: col, weight: 1, opacity: .8, fillColor: col, fillOpacity: .18 + .42 * Math.sqrt(n / max) })
        .bindTooltip(`<b>${g}</b> · ${n} QSO${n > 1 ? "s" : ""}${ok ? ` · ${c} confirmed` : ""}<br>${calls.map(escHtml).join(" ")}${n > calls.length ? " …" : ""}`, { sticky: true })
        .on("click", () => { if (MAP_ONLY) return; $("hlQ").value = g; hlSetView("list"); hlLoad(true); })
        .addTo(hlMapLay);
    }
    if (d.here) {
      L.circleMarker(d.here, { radius: 6, color: "#000", weight: 2, fillColor: "#ff5a3c", fillOpacity: 1 })
        .bindTooltip(`QTH ${escHtml(d.my_grid || "")}`).addTo(hlMapLay);
    }
    const f = [$("hlFBand").value, $("hlFMode").value, $("hlFSrc").value && ($("hlFSrc").value === "manual" ? "typed in" : $("hlFSrc").value),
      $("hlFQsl").value && $("hlFQsl").selectedOptions[0].textContent.toLowerCase(), $("hlQ").value.trim() && `“${$("hlQ").value.trim()}”`].filter(Boolean);
    $("hlMapLegend").innerHTML = `<span><i class="sw w"></i>worked <b>${ent.length - conf}</b></span><span><i class="sw c"></i>confirmed <b>${conf}</b></span>` +
      `<span><b>${ent.length}</b> grid squares${f.length ? ` · ${escHtml(f.join(" · "))}` : " · all bands"}</span>${MAP_ONLY ? "" : '<span class="muted">click a square = its QSOs in the list</span>'}`;
  } catch (e) { $("hlMapLegend").textContent = `Map: ${e.message}`; }
  finally { hlMapBusy = false; }
}
/** □ key in the top right corner: the map in a new browser tab, with the search and the filters of this one. */
function hlMapPopout() {
  const Ctl = L.Control.extend({
    onAdd() {
      const bar = L.DomUtil.create("div", "leaflet-bar map-popout");
      const a = L.DomUtil.create("a", "", bar);
      a.href = "#";
      a.title = "Open the map in a new tab (with the search and the filters)";
      a.setAttribute("role", "button");
      a.innerHTML = '<svg viewBox="0 0 16 16"><path d="M9 2h5v5M14 2 7.5 8.5M12 9.5V14H2V4h4.5"/></svg>';
      L.DomEvent.disableClickPropagation(bar);
      L.DomEvent.on(a, "click", (e) => {
        L.DomEvent.preventDefault(e);
        window.open(`${location.pathname}?map=hl&${hlFilterArgs()}`, "_blank", "noopener");
      });
      return bar;
    },
  });
  new Ctl({ position: "topright" }).addTo(hlMap);
}
/** "?map=hl&q=…&band=…": the tab with the map alone (app.js mapOnlySetup), filters from the address, redrawn every minute. */
function hlMapOnly() {
  const u = new URLSearchParams(location.search);
  $("hlQ").value = u.get("q") || "";
  for (const [id, k] of [["hlFBand", "band"], ["hlFMode", "mode"], ["hlFSrc", "src"], ["hlFQsl", "qsl"]]) {
    const v = u.get(k) || "", sel = $(id);
    if (v && ![...sel.options].some((o) => o.value === v)) sel.add(new Option(v === "manual" ? "typed in" : v, v));
    sel.value = v;
  }
  hlSetView("map");
  setInterval(() => { if (!document.hidden) hlDrawMap(); }, 60000);
}
/** reset: from the top; quiet: a poll (only when the list is at the top and something new came) */
async function hlLoad(reset, quiet = false) {
  if (hlBusy) return;
  if (quiet && $("hlBody").scrollTop > 40) return;
  hlBusy = true;
  const off = reset || quiet ? 0 : hlRows.length;
  try {
    const d = await hlApi(`/api/hamlog?${hlFilterArgs()}&offset=${off}&limit=${HL_PAGE}`);
    if (quiet && d.total === hlTotal && d.found === hlFound) return;
    hlRows = reset || quiet ? d.rows : hlRows.concat(d.rows);
    hlCalls = reset || quiet ? d.calls || {} : { ...hlCalls, ...d.calls };
    hlFound = d.found; hlTotal = d.total;
    hlMore = hlRows.length < hlFound;
    hlRenderRows(!(reset || quiet));
  } catch (e) { if (!quiet) { $("hlEmpty").hidden = false; $("hlEmpty").textContent = `Log: ${e.message}`; } }
  finally { hlBusy = false; }
}
var hlCalls = {};            // {call: {band: QSOs}} of the calls in the list, over the whole log
/** The cells QSOs and BANDS of a row: how often and on which bands this station was worked (the band of the row lit). */
function hlWorkedHtml(r) {
  const per = hlCalls[r.call];
  if (!per) return `<td class="r wn"></td><td class="wb"></td>`;
  const at = (b) => { const i = HL_BAND_ORDER.indexOf(b); return i < 0 ? 99 : i; };
  const bands = Object.keys(per).filter(Boolean).sort((a, b) => at(a) - at(b));
  const n = Object.values(per).reduce((a, b) => a + b, 0);
  const tip = escHtml(`${r.call}: ${n} QSO${n > 1 ? "s" : ""} in the log\n${bands.map((b) => `${b}: ${per[b]}×`).join("\n")}`);
  return `<td class="r wn${n > 1 ? " more" : ""}" title="${tip}">${n}</td>` +
    `<td class="wb" title="${tip}">${bands.map((b) => (b === r.band ? `<b>${escHtml(b)}</b>` : escHtml(b))).join(" ")}</td>`;
}
function hlRowHtml(r) {
  const d = r.qso_date || "", t = r.time_on || "";
  const cty = callCountry(r.call);
  const src = r.source === "manual" ? "typed in" : r.source || "";
  const c = (v, cls = "", tip = v) => `<td${cls ? ` class="${cls}"` : ""}${tip ? ` title="${escHtml(tip)}"` : ""}>${escHtml(v || "")}</td>`;
  return `<tr data-id="${r.id}"${hlEdit && hlEdit.id === r.id ? ' class="sel"' : ""}>` +
    `<td class="dt">${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}</td><td class="tm">${t.slice(0, 2)}:${t.slice(2, 4)}</td>` +
    `<td class="cl"><a href="${hlQrzUrl(r.call)}" target="_blank" rel="noopener" title="${escHtml(r.call)} on QRZ.com">${escHtml(r.call)}</a></td>` +
    `<td class="cty"${cty ? ` title="${escHtml(cty.name)}"` : ""}>${cty ? callCtyHtml(r.call) : ""}</td>` +
    c(r.band, "bd", "") + c(r.mode, "md", r.submode ? `${r.mode} ${r.submode}` : "") + c(r.freq ? (+r.freq).toFixed(3) : "", "r fq", r.freq || "") +
    c(r.rst_sent, "rs", "") + c(r.rst_rcvd, "rs", "") + c(r.name, "nm") + c(r.qth, "qt") + c(r.gridsquare, "gr", "") +
    c(r.distance ? (+r.distance).toLocaleString("en") : "", "r km", r.ant_az ? `beam ${r.ant_az}°` : "") + hlWorkedHtml(r) + c(r.comment, "cm") + c(hlQslTxt(r), "qsl", [r.lotw_qsl_rcvd === "Y" && `LoTW${r.lotw_qslrdate ? " " + r.lotw_qslrdate : ""}`,
      r.eqsl_qsl_rcvd === "Y" && `eQSL${r.eqsl_qslrdate ? " " + r.eqsl_qslrdate : ""}`, r.qrz_qsl_rcvd === "Y" && "QRZ.com logbook",
      r.qsl_rcvd === "Y" && "paper QSL"].filter(Boolean).join(", ") || "not confirmed") + c(src, "src") +
    `<td class="del"><button class="hl-ed" data-edit="${r.id}" title="Edit this QSO in the form on the left (a second click: back to a new QSO)">✎</button><button class="hl-x" data-del="${r.id}" title="Delete this QSO from the log (asks first)">×</button></td></tr>`;
}
function hlRenderRows(append) {
  const tb = $("hlRows");
  if (append) tb.insertAdjacentHTML("beforeend", hlRows.slice(tb.rows.length).map(hlRowHtml).join(""));
  else tb.innerHTML = hlRows.map(hlRowHtml).join("");
  const filt = hlFound !== hlTotal;
  $("hlFound").textContent = filt ? `· ${hlFound.toLocaleString("en")} of ${hlTotal.toLocaleString("en")}` : `· ${hlTotal.toLocaleString("en")} QSOs`;
  $("hlEmpty").hidden = hlRows.length > 0;
  $("hlEmpty").textContent = hlTotal ? "No QSO matches the search." : "The log is empty: log a QSO above, or import the logs of this computer (IMP / EXP).";
  $("hlExport").href = `/api/hamlog/export.adi?${hlFilterArgs()}`;
  $("hlExport").title = `Download the ${hlFound.toLocaleString("en")} QSOs shown (search and filters apply) as an ADIF file (LoTW, eQSL, QRZ.com, Club Log)`;
}
$("hlBody").addEventListener("scroll", () => {
  const b = $("hlBody");
  if (hlMore && !hlBusy && b.scrollTop + b.clientHeight > b.scrollHeight - 300) hlLoad(false);
});
/** The red × of a row: asks, then deletes the QSO (also when it is open in the form). */
async function hlDeleteRow(id) {
  const r = hlRows.find((x) => String(x.id) === String(id));
  if (!r) return;
  const d = r.qso_date || "", t = r.time_on || "";
  if (!confirm(`Delete the QSO with ${r.call} from the log?\n\n${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)} ${t.slice(0, 2)}:${t.slice(2, 4)} UTC · ${r.band || ""} ${r.mode || ""}${r.source ? ` · ${r.source === "manual" ? "typed in" : r.source}` : ""}`)) return;
  try {
    await hlApi("/api/hamlog/qso", { delete: true, id: r.id });
    hlMsg(`${r.call} deleted`);
    if (hlEdit && hlEdit.id === r.id) hlFormClear();
    hlLastCall = "";
    hlCallChanged();
    hlLoad(true);
    hlLoadStats();
  } catch (err) { hlMsg(err.message, true); }
}
$("hlRows").addEventListener("click", (e) => {
  const x = e.target.closest("button[data-del]");
  if (x) { e.stopPropagation(); hlDeleteRow(x.dataset.del); return; }
  // only the ✎ key opens a QSO in the form: a click on the row itself leaves the form as it is
  const ed = e.target.closest("button[data-edit]");
  if (!ed) return;
  const tr = ed.closest("tr[data-id]");
  if (!tr) return;
  const r = hlRows.find((x) => String(x.id) === tr.dataset.id);
  if (!r) return;
  if (hlEdit && hlEdit.id === r.id) { hlFormClear(); return; }   // a second click: back to a new QSO
  for (const x of $("hlRows").querySelectorAll("tr.sel")) x.classList.remove("sel");
  tr.classList.add("sel");
  hlFormFill(r);
});
$("hlCallInfo").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-id]");
  if (!tr) return;
  $("hlQ").value = $("hlCall").value.trim().toUpperCase();
  hlLoad(true);
});
$("hlQ").addEventListener("input", () => { clearTimeout(hlQT); hlQT = setTimeout(() => { hlLoad(true); hlViewRefresh(); }, 250); });
for (const id of ["hlFBand", "hlFMode", "hlFSrc", "hlFQsl"]) $(id).addEventListener("change", () => { hlLoad(true); hlViewRefresh(); });

// ---------- form events ----------
$("hlCall").addEventListener("input", () => {
  const el = $("hlCall"), p = el.selectionStart, v = el.value.toUpperCase().replace(/[^A-Z0-9/]/g, "");
  if (v !== el.value) { el.value = v; el.setSelectionRange(Math.min(p, v.length), Math.min(p, v.length)); }
  hlCallChanged();
});
$("hlGrid").addEventListener("input", () => { delete hlAuto.hlGrid; hlLastCall = ""; hlCallChanged(); });
$("hlFreq").addEventListener("input", () => {
  hlFreqTyped = true;
  const f = parseFloat($("hlFreq").value.replace(",", "."));
  $("hlBand").value = f ? hlBandOf(f) : "";
  hlLastCall = ""; hlCallChanged();
});
for (const id of ["hlSat", "hlRx", "hlRxBand", "hlSatMode"]) $(id).addEventListener("input", () => { hlSatTyped = true; });
$("hlRx").addEventListener("input", () => {
  const f = parseFloat($("hlRx").value.replace(",", "."));
  $("hlRxBand").value = f ? hlBandOf(f) : "";
});
$("hlMode").addEventListener("change", () => { hlModeTyped = true; hlSetMode($("hlMode").value); hlLastCall = ""; hlCallChanged(); });
for (const id of ["hlDate", "hlTime"]) $(id).addEventListener("input", () => $("hlNow").classList.remove("on"));
$("hlNow").addEventListener("click", () => {
  const on = !$("hlNow").classList.contains("on");
  $("hlNow").classList.toggle("on", on);
  if (on) { hlStart = $("hlCall").value.trim() ? new Date() : null; hlClock(); }
});
$("hlNewB").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.matches("input, select")) { e.preventDefault(); hlSave(); }
  else if (e.key === "Escape") { e.preventDefault(); hlFormClear(); $("hlCall").focus(); }
});
$("hlLog").addEventListener("click", hlSave);
$("hlDel").addEventListener("click", hlDelete);
$("hlClear").addEventListener("click", () => { hlFormClear(); $("hlCall").focus(); });
$("hlRig").addEventListener("click", () => hlFromRig());
$("hlQrz").addEventListener("click", (e) => { if (!$("hlCall").value.trim()) e.preventDefault(); });
$("hlPwr").value = recall("hlPwr") || "";

// ---------- the side block: DX SPOT, IMPORT / EXPORT ----------
function hlSide(page) {
  for (const b of document.querySelectorAll("[data-hl-side]")) b.classList.toggle("on", b.dataset.hlSide === page);
  for (const p of document.querySelectorAll("[data-hl-side-page]")) p.hidden = p.dataset.hlSidePage !== page;
  store("hlSide", page);
  if (page === "imp") hlLoadSrcs();
}
document.querySelector(".hl-side-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-hl-side]");
  if (b) hlSide(b.dataset.hlSide);
});
hlSide("spot");

// The passwords and keys never come to the page. A saved one shows as dots; a click empties the field for a new one, and a
// field left empty (or filled by the browser without a click) keeps what is saved.
const HL_DOTS = "••••••••";
const HL_PASS = { hlSpPass: ["cluster_password", "only if asked"], hlQrzPass: ["qrz_password", "QRZ.com password"] };
function hlPassShow(el) {
  if (document.activeElement === el) return;            // being typed
  const [k, hint] = HL_PASS[el.id] || [el.dataset.k, el.dataset.k === "qrzlog_key" ? "logbook API key" : "password"];
  const kept = !!(hlCfg && (hlCfg.has || {})[k]);
  el.value = kept ? HL_DOTS : "";
  el.placeholder = kept ? "saved, type a new one" : hint;
}
function hlPassBind(el, save) {
  let asked = false;                                    // the user has been in the field
  el.addEventListener("focus", () => { asked = true; if (el.value === HL_DOTS) el.value = ""; });
  el.addEventListener("blur", () => setTimeout(() => { if (!el.value) hlPassShow(el); }));
  el.addEventListener("change", async () => {
    const v = el.value.trim();
    if (asked && v && !v.includes("•")) await save(v);
    if (document.activeElement === el) el.blur();       // Enter: the dots show that it is saved
    hlPassShow(el);
  });
}

async function hlLoadCfg(changes) {
  try { hlCfg = await hlApi("/api/hamlog/config", changes); } catch (e) { hlSpOut(e.message, false); return; }
  if (!changes) {
    $("hlSpHost").value = hlCfg.cluster_host || "";
    $("hlSpPort").value = hlCfg.cluster_port || "";
    $("hlSpLogin").value = hlCfg.cluster_login || "";
    $("hlSpLogin").placeholder = hlCfg.my_call || "your call";
    hlPassShow($("hlSpPass"));
    $("hlQrzUser").value = hlCfg.qrz_user || "";
    hlPassShow($("hlQrzPass"));
    $("hlQrzAuto").checked = !!hlCfg.qrz_auto;
    for (const el of document.querySelectorAll(".hl-qsl input[data-k]")) {
      if (el.type === "password") hlPassShow(el);
      else el.value = hlCfg[el.dataset.k] || "";
    }
  }
  hlQslRender();
  const login = hlCfg.cluster_login || hlCfg.my_call;
  $("hlSpNode").textContent = `${hlCfg.cluster_host}:${hlCfg.cluster_port}${login ? ` as ${login}` : ""}`;
  $("hlSpNode").title = `DX cluster node ${hlCfg.cluster_host} port ${hlCfg.cluster_port}, login ${login || "(none: enter it in NODE…)"}`;
  $("hlSpNode").classList.toggle("bad", !login);
}
for (const [id, k] of [["hlSpHost", "cluster_host"], ["hlSpPort", "cluster_port"], ["hlSpLogin", "cluster_login"]]) {
  $(id).addEventListener("change", () => hlLoadCfg({ [k]: $(id).value.trim() }));
}
hlPassBind($("hlSpPass"), (v) => hlLoadCfg({ cluster_password: v }));
// A click on TEST LOGIN right after typing sends the save and the test at once: the test waits for the save, else it would
// try the old password.
let hlQrzSaving = Promise.resolve();
const hlQrzSave = (changes) => (hlQrzSaving = hlQrzSaving.then(() => hlLoadCfg(changes)));
$("hlQrzUser").addEventListener("change", () => hlQrzSave({ qrz_user: $("hlQrzUser").value.trim() }));
hlPassBind($("hlQrzPass"), (v) => hlQrzSave({ qrz_password: v }));
$("hlQrzAuto").addEventListener("change", () => hlLoadCfg({ qrz_auto: $("hlQrzAuto").checked }));
$("hlQrzTest").addEventListener("click", async () => {
  const st = $("hlQrzSt");
  st.textContent = "Logging in…";
  st.classList.remove("bad", "ok");
  try {
    await hlQrzSaving;
    const d = await hlApi("/api/hamlog/lookup?test=1");
    st.textContent = `LOGIN OK · ${d.sub === "non-subscriber" ? "no XML subscription: name, town, country" : `XML subscription until ${d.sub}: full data`}` +
      (d.count ? ` · ${d.count} lookups in 24 h` : "");
    st.classList.add("ok");
  } catch (e) { st.textContent = e.message; st.classList.add("bad"); }
});
// QSL: the logins of LoTW / eQSL / QRZ.com logbook, DOWNLOAD, the result of the last download of each
function hlQslRender() {
  if (!hlCfg) return;
  const when = (t) => (t ? new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ") : "");
  for (const row of document.querySelectorAll(".hl-qsl[data-qsl]")) {
    const l = (hlCfg.qsl_last || {})[row.dataset.qsl], st = row.querySelector(".st");
    if (st.classList.contains("busy")) continue;
    const down = !!row.querySelector("[data-qsl-get]");        // HamQSO: only an upload
    if (down) st.textContent = l ? `last ${when(l.at)} UTC: ${l.n} confirmations, ${l.matched} QSOs marked, ${l.added} added` : "not downloaded yet";
    if (down) st.title = st.textContent;             // cut with … when it does not fit
    if (down) st.classList.remove("bad");
    // AUTO UPLOAD: its switch and the uploader's last result
    const auto = row.querySelector("[data-qsl-auto]"), up = row.querySelector(".hl-qsl-up .up");
    if (!auto || !up) continue;
    const on = !!hlCfg[`${row.dataset.qsl}_auto`], u = (hlCfg.qsl_up || {})[row.dataset.qsl] || {};
    auto.checked = on;
    const txt = !on ? (down ? "off: only the DOWNLOAD of confirmations" : "off") : u.error ? `upload: ${u.error}` :
      `upload: ${u.added || 0} sent, ${down ? `${u.dup || 0} already there, ${u.bad || 0} refused, ` : ""}${u.queued || 0} queued` +
      (u.at ? ` · last ${when(u.at)} UTC ${u.last || ""}` : " · waiting for a new QSO");
    up.textContent = txt;
    up.title = txt;
    up.classList.toggle("bad", !!u.error);
  }
  const s = hlStatsD;
  $("hlQslSum").textContent = s ? `Confirmed: ${s.confirmed.toLocaleString("en")} of ${s.total.toLocaleString("en")} QSOs · ${hlCtyConf.size} of ${hlCty ? hlCty.size : 0} countries. ` +
    "Only the new confirmations since the last download are asked for." : "";
}
for (const el of document.querySelectorAll(".hl-qsl input[data-k]")) {
  const save = (v) => hlLoadCfg({ [el.dataset.k]: v });
  if (el.type === "password") hlPassBind(el, save);
  else el.addEventListener("change", () => save(el.value.trim()));
}
for (const el of document.querySelectorAll("[data-qsl-auto]")) {
  el.addEventListener("change", () => hlLoadCfg({ [`${el.dataset.qslAuto}_auto`]: el.checked }));
}
// the uploader's result, refreshed while the QSL page is shown (the inputs are left alone)
setInterval(async () => {
  if (bodyTab !== "hl" || document.querySelector('[data-hl-side-page="qsl"]').hidden || !hlCfg || !(hlCfg.eqsl_auto || hlCfg.hamqso_auto)) return;
  try { hlCfg = await hlApi("/api/hamlog/config"); hlQslRender(); } catch (e) { /* the next round */ }
}, 20000);
$("hlHamqsoTest").addEventListener("click", async (e) => {
  const st = e.target.parentElement.querySelector(".st");
  st.classList.remove("bad");
  try {
    await hlApi("/api/hamlog/hamqso_test", {});
    st.textContent = "test sent: look at the Status card in HamQSO";
  } catch (err) { st.textContent = err.message; st.classList.add("bad"); }
  st.title = st.textContent;
});
document.querySelector('[data-hl-side-page="qsl"]').addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-qsl-get]");
  if (!b) return;
  const st = b.parentElement.querySelector(".st");
  b.disabled = true;
  st.classList.add("busy"); st.classList.remove("bad");
  st.textContent = "downloading… (LoTW can take a minute)";
  try {
    const d = await hlApi("/api/hamlog/qsl", { service: b.dataset.qslGet });
    st.classList.remove("busy");
    hlMsg(`${d.service}: ${d.n} confirmations, ${d.matched} QSOs marked, ${d.added} added`);
    hlNeedAt = 0;
    await hlLoadCfg();
    hlLoad(true); hlLoadStats();
  } catch (err) {
    st.classList.remove("busy");
    st.textContent = err.message; st.title = err.message; st.classList.add("bad");
  } finally { b.disabled = false; }
});
$("hlSpCfgKey").addEventListener("click", () => {
  $("hlSpCfg").hidden = !$("hlSpCfg").hidden;
  $("hlSpCfgKey").classList.toggle("on", !$("hlSpCfg").hidden);
});
function hlSpOut(text, ok) {
  const el = $("hlSpOut");
  el.hidden = !text;
  el.textContent = text;
  el.classList.toggle("bad", ok === false);
  el.classList.toggle("ok", ok === true);
}
/** SPOT ▸: the spot of the QSO in the form (frequency in kHz, call, mode and report as the comment). */
$("hlSpotGo").addEventListener("click", () => {
  const q = hlFormGet();
  hlSide("spot");
  if (q.freq) $("hlSpKhz").value = (+q.freq * 1000).toFixed(1);
  if (q.call) $("hlSpCall").value = q.call;
  $("hlSpCmt").value = [q.mode, q.rst_rcvd && /^[+-]?\d+$/.test(q.rst_rcvd) && /FT|JT|Q65|MSK|JS8/.test(q.mode) ? `${q.rst_rcvd} dB` : "", q.name ? `op ${q.name}` : ""]
    .filter(Boolean).join(" ").slice(0, 30);
  $("hlSpCmt").focus();
});
async function hlSpot(test) {
  const khz = parseFloat($("hlSpKhz").value.replace(",", ".")), call = $("hlSpCall").value.trim().toUpperCase();
  if (!test) {
    if (!khz || !call) { hlSpOut("Enter the frequency (kHz) and the DX call.", false); return; }
    if (!confirm(`Send the spot to the DX cluster ${hlCfg ? hlCfg.cluster_host : ""}?\n\nDX ${khz.toFixed(1)} ${call} ${$("hlSpCmt").value.trim()}\n\nIt goes out to everyone on the cluster network.`)) return;
  }
  const key = test ? $("hlSpTest") : $("hlSpSend");
  key.disabled = true;
  hlSpOut(test ? "Logging in…" : "Sending the spot…");
  try {
    const d = await hlApi("/api/hamlog/spot", { khz, call, comment: $("hlSpCmt").value.trim(), test });
    hlSpOut(`${d.ok ? (test ? "LOGIN OK" : "SPOT SENT") : "THE NODE ANSWERED"} · ${d.node} as ${d.login}\n${d.text}`, d.ok);
  } catch (e) { hlSpOut(e.message, false); }
  finally { key.disabled = false; }
}
$("hlSpSend").addEventListener("click", () => hlSpot(false));
$("hlSpTest").addEventListener("click", () => hlSpot(true));
for (const id of ["hlSpKhz", "hlSpCall", "hlSpCmt"]) $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") hlSpot(false); });
$("hlSpCall").addEventListener("input", () => { $("hlSpCall").value = $("hlSpCall").value.toUpperCase(); });

async function hlLoadSrcs() {
  const box = $("hlSrcs");
  if (!box.childElementCount) box.innerHTML = `<span class="muted">Looking for logs on this computer…</span>`;
  let d;
  try { d = await hlApi("/api/hamlog/sources"); } catch (e) { box.innerHTML = `<span class="err">${escHtml(e.message)}</span>`; return; }
  const when = (t) => (t ? new Date(t * 1000).toISOString().slice(0, 10) : "");
  box.innerHTML = d.sources.map((s) => {
    const own = s.name === "RADIMCOM FT8";
    const imp = s.imported ? `imported ${when(s.imported.at)}: +${s.imported.added}` : "";
    const n = s.n == null ? "" : `${s.n} QSO${s.n === 1 ? "" : "s"}`;
    return `<div class="hl-src${s.n === 0 ? " empty" : ""}" title="${escHtml(s.name)}\n${escHtml(s.path)}${s.mtime ? `\nchanged ${when(s.mtime)}` : ""}">` +
      `<span class="nm">${escHtml(s.name)}</span><span class="n">${n}</span><span class="imp">${own ? "followed by itself" : escHtml(imp)}</span>` +
      (own ? "" : `${s.kind === "adif" ? `<label class="hl-follow" title="FOLLOW: its new QSOs come into HAMLOG by themselves (read when the tab is open)"><input type="checkbox" data-follow="${escHtml(s.path)}"${s.follow ? " checked" : ""}>FOLLOW</label>` : "<span></span>"}` +
        `<button class="key small" data-imp="${escHtml(s.path)}"${s.n === 0 ? " disabled" : ""} title="Import its QSOs (those already in the log are skipped, their empty fields filled)">IMPORT</button>`) + `</div>`;
  }).join("") || `<span class="muted">No log of another program found.</span>`;
}
$("hlSrcs").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-imp]");
  if (!b) return;
  b.disabled = true;
  b.textContent = "…";
  try {
    const d = await hlApi("/api/hamlog/import", { path: b.dataset.imp });
    hlMsg(`${d.name}: ${d.added} new, ${d.dup} already in the log`);
  } catch (err) { hlMsg(err.message, true); }
  hlLoadSrcs(); hlLoad(true); hlLoadStats();
});
$("hlSrcs").addEventListener("change", async (e) => {
  const c = e.target.closest("input[data-follow]");
  if (!c) return;
  try { await hlApi("/api/hamlog/import", { path: c.dataset.follow, follow: c.checked }); } catch (err) { hlMsg(err.message, true); }
});
$("hlFile").addEventListener("change", async () => {
  const f = $("hlFile").files[0];
  $("hlFile").value = "";
  if (!f) return;
  try {
    const d = await hlApi("/api/hamlog/import", { adif: await f.text(), name: f.name });
    hlMsg(`${f.name}: ${d.added} new, ${d.dup} already in the log (${d.n} read)`);
  } catch (e) { hlMsg(`${f.name}: ${e.message}`, true); }
  hlLoad(true); hlLoadStats();
});

// ---------- FT8 call roster (DECODERS › FT8, NEEDED / ALERT): each sending station against HAMLOG ----------
// /api/hamlog/worked (one row per call, band and grid) read when the first decode comes, then every 5 min and after a
// QSO is logged; each decode row is then only looked up in three maps.
var hlNeed = null, hlNeedAt = 0, hlNeedBusy = false;
const hlBeeped = new Map();          // "call|band" → time of the last beep
async function hlNeedLoad() {
  if (hlNeedBusy) return;
  hlNeedBusy = true;
  hlNeedAt = Date.now();
  try {
    const d = await hlApi("/api/hamlog/worked");
    const cty = new Map(), calls = new Map(), grids = new Map();
    const add = (m, k, b) => { if (!k) return; if (!m.has(k)) m.set(k, new Set()); m.get(k).add(b); };
    for (const [call, band, grid] of d.rows) {
      add(cty, hlCtyKey(call), band);
      add(calls, call, band);
      add(grids, grid, band);
    }
    hlNeed = { cty, calls, grids, n: d.n };
    for (const tr of document.querySelectorAll("#ft8Rows tr[data-msg]")) hlFt8Mark(tr);
  } catch (e) { /* no launcher: no marks */ }
  finally { hlNeedBusy = false; }
}
/** What a decode's sender would be for the log on its band: {k: dxcc|band|grid|call|b4|"", text, tip}. */
function hlNeedOf(msg, band) {
  const [, from] = ft8Calls(msg);
  if (!from || /[<.]/.test(from) || !hlNeed || !band) return { k: "" };
  const w = msg.trim().split(/\s+/), last = /^[+-]\d{2}$/.test(w[3]) ? w[2] : w[w.length - 1];   // LQ8: "TO FROM GRID -05"
  const grid = /^[A-R]{2}\d{2}$/.test(last) && last !== "RR73" ? last : "";
  const ck = hlCtyKey(from), cb = ck && hlNeed.cty.get(ck), call = hlNeed.calls.get(from), gb = grid && hlNeed.grids.get(grid);
  if (ck && !cb) return { k: "dxcc", text: "NEW DXCC", tip: `${from}: ${ck} is not in the log yet` };
  if (ck && !cb.has(band)) return { k: "band", text: "NEW BAND", tip: `${from}: ${ck} not yet on ${band} (worked on ${[...cb].join(", ")})` };
  // the station itself already on this band: worked before (struck out), also when its grid is new (a rover)
  if (call && call.has(band)) return { k: "b4", tip: `${from}: worked before on ${band}${grid && (!gb || !gb.has(band)) ? ` (its grid ${grid} is new on ${band})` : ""}` };
  if (grid && (!gb || !gb.has(band))) return { k: "grid", text: "NEW GRID", tip: `${from}: grid ${grid} not yet on ${band}` };
  // only a station free to call (CQ, or ending a QSO with RR73 / RRR / RR / 73): not every row
  if (!call) return w[0] === "CQ" || /^(RR73|RRR|RR|73)$/.test(w[w.length - 1]) ? { k: "call", text: "NEW CALL", tip: `${from}: not in the log yet` } : { k: "" };
  return { k: "", tip: `${from}: worked before on ${[...call].join(", ")}` };
}
function hlFt8Mark(tr, fresh = false) {
  const on = $("ft8Need").checked;
  const old = tr.querySelector(".hl-need");
  if (old) old.remove();
  tr.classList.remove("need-dxcc", "need-band", "need-grid", "need-call");
  for (const sp of tr.querySelectorAll("td.msg .t-call.hl-b4")) sp.classList.remove("hl-b4");
  if (!on) return;
  const msg = tr.dataset.msg || "", n = hlNeedOf(msg, tr.dataset.hlBand);
  if (!n.k) return;
  const [, from] = ft8Calls(msg);
  if (n.k === "b4") {
    for (const sp of tr.querySelectorAll("td.msg .t-call")) if (sp.textContent === from) { sp.classList.add("hl-b4"); sp.title = n.tip; }
    return;
  }
  tr.classList.add(`need-${n.k}`);
  const td = tr.querySelector("td.msg");
  if (td) td.insertAdjacentHTML("afterbegin", `<i class="hl-need n-${n.k}" title="${escHtml(n.tip)}">${n.text}</i>`);
  // ALERT: a CQ that would be a new country or a new band for one
  if (fresh && $("ft8NeedAlert").checked && /^CQ\b/.test(msg) && (n.k === "dxcc" || n.k === "band")) {
    const key = `${from}|${tr.dataset.hlBand}`, t = Date.now();
    if (!hlBeeped.has(key) || t - hlBeeped.get(key) > 900000) { hlBeeped.set(key, t); hlBeep(n.k === "dxcc" ? 2 : 1); }
  }
}
// ---------- FT8 map: the station's popup (app.js ft8Popup) with its earlier QSOs from HAMLOG ----------
// /api/hamlog/call asked when a popup opens (cached HL_POP_MS per call), the popup updated when the answer comes.
const HL_POP_MS = 30000;
const hlPopC = new Map();    // call -> {at, d, err, busy}
function hlFt8PopHtml(call, freqHz, grid) {
  call = String(call || "").toUpperCase();
  if (!/\d/.test(call) || call.length < 3) return "";
  const band = hlBandOf((freqHz || 0) / 1e6);
  let c = hlPopC.get(call);
  if (!c || (!c.busy && Date.now() - c.at > HL_POP_MS)) hlPopLoad(call);
  c = hlPopC.get(call);
  // NEW DXCC / BAND / GRID / CALL as in the FT8 list (the roster), from the station's call and grid
  const n = hlNeedOf(`CQ ${call}${grid ? ` ${grid}` : ""}`, band);
  const tag = n.text ? `<i class="hl-need n-${n.k}" title="${escHtml(n.tip)}">${n.text}</i> ` : "";
  let body;
  if (!c || (c.busy && !c.d)) body = `<span class="muted">reading the log…</span>`;
  else if (c.err && !c.d) body = `<span class="err">${escHtml(c.err)}</span>`;
  else if (!c.d.n) body = `<b class="hl-pop-new">not worked yet</b>`;
  else {
    const q = c.d.qsos[0] || {}, bands = c.d.bands.slice().sort((a, b) => HL_BAND_ORDER.indexOf(a) - HL_BAND_ORDER.indexOf(b));
    const onBand = band && bands.includes(band);
    body = `<b class="hl-pop-b4">worked ${c.d.n}×</b> · ` +
      bands.map((b) => (b === band ? `<b class="hl-pop-here">${escHtml(b)}</b>` : escHtml(b))).join(" ") +
      `${band && !onBand ? ` · <b class="hl-pop-new">new on ${escHtml(band)}</b>` : ""}<br>` +
      `last ${hlTs(q.ts).slice(0, 10)} ${escHtml(q.band || "")} ${escHtml(q.mode || "")}${q.rst_sent || q.rst_rcvd ? ` · ${escHtml(q.rst_sent || "–")} / ${escHtml(q.rst_rcvd || "–")}` : ""}` +
      `${q.qsl_rcvd === "Y" || q.lotw_qsl_rcvd === "Y" || q.eqsl_qsl_rcvd === "Y" || q.qrz_qsl_rcvd === "Y" ? " · QSL ✓" : ""}`;
  }
  return `<div class="hl-pop">${tag}<span class="hl-pop-k">HAMLOG</span> ${body}</div>`;
}
async function hlPopLoad(call) {
  const old = hlPopC.get(call);
  hlPopC.set(call, { ...(old || {}), busy: true, at: Date.now() });
  let e = { at: Date.now() };
  try { e.d = await hlApi(`/api/hamlog/call?c=${encodeURIComponent(call)}`); } catch (x) { e.err = x.message; if (old && old.d) e.d = old.d; }
  hlPopC.set(call, e);
  if (hlPopC.size > 300) hlPopC.delete(hlPopC.keys().next().value);
  const mk = typeof ft8MapLay !== "undefined" && ft8MapLay && ft8MapLay.marks.get(call);
  if (mk && mk.isPopupOpen()) mk.getPopup().update();
}

var hlFt8Logged = null;     // the QSO count of FT8 TX (ft8tx.js ft8WorkedN) the roster was read at
function hlFt8Row(tr, d, fresh) {
  tr.dataset.msg = d.msg;
  tr.dataset.hlBand = hlBandOf(d.freq_hz / 1e6);
  // the end of a QSO (RR73 / RRR / RR / 73): its sender is free now, the ONLY CQ/73 filter keeps it
  tr.classList.toggle("free", /\s(RR73|RRR|RR|73)$/.test(d.msg.trim()));
  if (!$("ft8Need").checked) return;
  // a QSO just logged by FT8 TX (its count changed): read the log again now, not after 5 min
  const nLog = typeof ft8WorkedN !== "undefined" ? ft8WorkedN : null;
  if (nLog !== hlFt8Logged) { hlFt8Logged = nLog; hlNeedAt = 0; }
  if (!hlNeed || Date.now() - hlNeedAt > 300000) hlNeedLoad();
  if (hlNeed) hlFt8Mark(tr, fresh);
}
var hlAudio = null;
/** n short beeps (WebAudio, nothing to load). */
function hlBeep(n) {
  try {
    hlAudio = hlAudio || new AudioContext();
    for (let i = 0; i < n; i++) {
      const o = hlAudio.createOscillator(), g = hlAudio.createGain(), t = hlAudio.currentTime + i * 0.18;
      o.frequency.value = 1320;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.25, t + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
      o.connect(g).connect(hlAudio.destination);
      o.start(t); o.stop(t + 0.13);
    }
  } catch (e) { /* no audio */ }
}
$("ft8Need").checked = recall("ft8Need") !== "0";
$("ft8NeedAlert").checked = recall("ft8NeedAlert") === "1";
$("ft8Need").addEventListener("change", () => {
  store("ft8Need", $("ft8Need").checked ? "1" : "0");
  if ($("ft8Need").checked && !hlNeed) hlNeedLoad();
  for (const tr of document.querySelectorAll("#ft8Rows tr[data-msg]")) hlFt8Mark(tr);
});
// ONLY filters of the FT8 table: classes on #ft8Rows, the rows are hidden by style.css (nothing is computed per decode)
function hlFt8Only(save = true) {
  const rows = $("ft8Rows");
  let kinds = false;
  for (const cb of $("ft8Only").querySelectorAll("input[data-fo]")) {
    rows.classList.toggle(`fo-${cb.dataset.fo}`, cb.checked);
    if (cb.checked && cb.dataset.fo !== "cq") kinds = true;
    if (save) store(`ft8Only.${cb.dataset.fo}`, cb.checked ? "1" : "0");
  }
  rows.classList.toggle("fo-new", kinds);
  // the NEW kinds come from NEEDED: switched on with them
  if (kinds && !$("ft8Need").checked) { $("ft8Need").checked = true; $("ft8Need").dispatchEvent(new Event("change")); }
}
for (const cb of $("ft8Only").querySelectorAll("input[data-fo]")) cb.checked = recall(`ft8Only.${cb.dataset.fo}`) === "1";
hlFt8Only(false);
$("ft8Only").addEventListener("change", () => hlFt8Only());
$("ft8Need").addEventListener("change", () => {   // NEEDED off: the NEW filters off too (they would hide every row)
  if ($("ft8Need").checked) return;
  for (const cb of $("ft8Only").querySelectorAll("input[data-fo]")) if (cb.dataset.fo !== "cq") cb.checked = false;
  hlFt8Only();
});
$("ft8NeedAlert").addEventListener("change", () => {
  store("ft8NeedAlert", $("ft8NeedAlert").checked ? "1" : "0");
  if ($("ft8NeedAlert").checked) hlBeep(1);       // the click unlocks the audio of the page (and lets you hear it)
});

$("hlCallInfo").innerHTML = hlCallEmpty();
hlSetMode("SSB");
renderHlKey();
// the tab saved as open on this VFO: app.js restored the tabs before this file was loaded
if (!MAP_ONLY && typeof tabKey === "function" && recall(tabKey()) === "hl" && hlTabShown() && bodyTab !== "hl") setBodyTab("hl", false);
