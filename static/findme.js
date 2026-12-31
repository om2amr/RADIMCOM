// ROTOR CONTROL › FIND_ME: the antenna turns all the way round and finds where the tuned signal is strongest (findme.py).
// The run is on the server, in the VFO it was started on; this page only shows it (asked once a second, and only while the
// page is open). Blocks: CONTROL, MAXIMUM, POLAR, the levels over the azimuth and over the elevation, SAVED.
// Loaded after app.js: uses active, vfos, st, bodyTab, rcPage, rcShowPage, rotorPost, fmtMHz, escHtml, recall, store, $.

var fmState = null;         // the last answer of /api/findme
var fmSaved = [];           // the saved results, the newest first
var fmPick = null;          // id of the saved result shown; null = the newest or the run
var fmBase = null;          // the VFO asked: where the run was started, else the active one
var fmBusy = false;
var fmErr = "";
var FM_MIN = -20;           // dB: the bottom of the charts
var FM_LEVELS = [[-3, "g", "0 to −3 dB"], [-6, "y", "to −6"], [-10, "o", "to −10"], [-Infinity, "r", "weaker"]];

function fmCls(db) { return "fm-" + FM_LEVELS.find((l) => db >= l[0])[1]; }
function fmDb(v) { return `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)} dB`; }
function fmOpen() { return bodyTab === "rot" && rcPage === "find" && !document.hidden; }
function fmRunning() { return !!fmState && fmState.state !== "idle"; }

/** The bars of an axis. now: the direction of the antenna; r: the result (bars, peak, second). */
function fmChart(axis, bars, r, now) {
  const host = $(axis === "az" ? "fmAzV" : "fmElV"), W = Math.max(240, host.clientWidth), H = Math.max(120, host.clientHeight), L = 40, R = 8, T = 16, B = 18, n = axis === "az" ? 72 : 19, end = axis === "az" ? 360 : 90, tick = axis === "az" ? (W < 460 ? 60 : 30) : 10;
  // azimuth: the first bar is north ± 2.5°, drawn half at each end
  const X = (d) => L + (d / end) * (W - L - R), Y = (db) => T + (Math.max(db, FM_MIN) / FM_MIN) * (H - T - B), bw = (5 / end) * (W - L - R) - 1.5;
  let s = "";
  for (const db of [0, -10, -20]) s += `<line class="fm-gl" x1="${L}" x2="${W - R}" y1="${Y(db)}" y2="${Y(db)}"/><text x="${L - 5}" y="${Y(db) + 4}" text-anchor="end">${db ? "−" + -db : "0 dB"}</text>`;
  for (let d = 0; d <= end; d += tick) s += `<text x="${X(d).toFixed(1)}" y="${H - 4}" text-anchor="${d === end ? "end" : "middle"}">${d}°</text>`;
  const bar = (d, db) => {
    const a = Math.max(X(d) - bw / 2, L), b = Math.min(X(d) + bw / 2, W - R), y = Math.min(Y(db), Y(FM_MIN) - 2);
    return b > a ? `<rect class="${fmCls(db)}" x="${a.toFixed(1)}" y="${y.toFixed(1)}" width="${(b - a).toFixed(1)}" height="${(Y(FM_MIN) - y).toFixed(1)}"/>` : "";
  };
  for (let k = 0; bars && k < n; k++) {
    const db = bars[k];
    if (db == null) continue;
    s += `<g><title>${k * 5}°: ${fmDb(db)}</title>${bar(k * 5, db)}${axis === "az" && k === 0 ? bar(360, db) : ""}</g>`;
  }
  if (now != null && now <= end) s += `<line class="fm-now" x1="${X(now).toFixed(1)}" x2="${X(now).toFixed(1)}" y1="${T}" y2="${H - B}"/>`;
  if (r && r.peak != null && !r.flat) {
    const x = X(r.peak);
    s += `<path class="fm-mark" d="M${x.toFixed(1)} ${T - 2}l-5 -8h10z"/><text class="fm-t" x="${(x > W - 60 ? x - 9 : x + 9).toFixed(1)}" y="${T - 4}" text-anchor="${x > W - 60 ? "end" : "start"}">${r.peak.toFixed(0)}°</text>`;
  }
  return `<svg class="fm-chart" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Level over the ${axis === "az" ? "azimuth" : "elevation"}">${s}</svg>`;
}

/** The azimuth bars as sectors, north up as on the satellite plot: the longer and greener, the stronger. */
function fmPolar(bars, r, now) {
  const at = (d, q) => { const a = d * Math.PI / 180; return `${(q * Math.sin(a)).toFixed(1)} ${(-q * Math.cos(a)).toFixed(1)}`; };
  let s = "";
  for (let k = 0; bars && k < 72; k++) {
    const db = bars[k];
    if (db == null) continue;
    const q = Math.max(3, 100 * (1 - Math.max(db, FM_MIN) / FM_MIN));
    s += `<path class="${fmCls(db)}" d="M0 0L${at(k * 5 - 2.2, q)}A${q.toFixed(1)} ${q.toFixed(1)} 0 0 1 ${at(k * 5 + 2.2, q)}Z"><title>${k * 5}°: ${fmDb(db)}</title></path>`;
  }
  const rings = [100, 50].map((q) => `<circle class="pg-ring" r="${q}"/>`).join("") + '<line class="pg-ring" x1="-100" x2="100"/><line class="pg-ring" y1="-100" y2="100"/>';
  if (r && r.peak != null && !r.flat) s += `<path class="fm-mark" transform="rotate(${r.peak})" d="M0 -101l-5 -8h10z"/>`;
  if (now != null) s += `<line class="fm-now" transform="rotate(${now})" y1="0" y2="-100"/>`;
  return `<svg class="fm-polar" viewBox="-124 -124 248 248" role="img" aria-label="Level in all directions, north up">${rings}${s}
    <text class="pg-lbl" y="-112">N</text><text class="pg-lbl" x="116" y="4">E</text><text class="pg-lbl" y="121">S</text><text class="pg-lbl" x="-116" y="4">W</text>
    <text class="fm-ring" x="3" y="-52">−10 dB</text></svg>`;
}

function fmBuild() {
  $("rcFindBox").innerHTML = `<div class="fm-grid">
    <div class="sdg-b fm-ctl"><b>CONTROL</b>
      <div class="fm-row"><button id="fmStart" class="key">START</button>
        <label class="wf-opt" title="After the round: the antenna to the azimuth found, then up to 90° and down again; about 1.5 min more"><input type="checkbox" id="fmEl">ELEVATION</label>
        <label class="wf-opt" title="The elevation of the antenna during the round (0 for a station on the ground)">ROUND AT <input id="fmAtEl" type="number" min="0" max="90" step="1">°</label></div>
      <div class="fm-bar"><i id="fmBar"></i></div>
      <span id="fmMsg"></span><span id="fmSrc"></span></div>
    <div class="sdg-b fm-max" id="fmMax"><b>MAXIMUM</b><div id="fmMaxV"></div></div>
    <div class="sdg-b fm-pol"><b>ALL DIRECTIONS</b><div id="fmPolarV"></div>
      <div class="fm-leg">${FM_LEVELS.map((l) => `<span><i class="fm-${l[1]}"></i>${l[2]}</span>`).join("")}</div></div>
    <div class="fm-charts"><div class="sdg-b fm-az"><b>LEVEL · AZIMUTH</b><div id="fmAzV"></div></div>
    <div class="sdg-b fm-elv"><b>LEVEL · ELEVATION</b><div id="fmElV"></div></div></div>
    <div class="sdg-b fm-sav"><b>SAVED</b><div id="fmSavV"></div></div>
  </div>`;
  $("fmEl").checked = recall("fmEl") === "1";
  $("fmAtEl").value = recall("fmAtEl") || "0";
  $("fmEl").addEventListener("change", (e) => { store("fmEl", e.target.checked ? "1" : "0"); fmRender(); });
  $("fmAtEl").addEventListener("change", (e) => {
    e.target.value = String(Math.min(90, Math.max(0, Math.round(+e.target.value) || 0)));
    store("fmAtEl", e.target.value);
  });
  $("fmStart").addEventListener("click", () => {
    if (fmRunning()) { fmPost({ stop: true }); return; }
    fmPick = null;
    fmBase = active ? active.base : "";
    fmPost({ start: true, el: $("fmEl").checked, at_el: +$("fmAtEl").value });
  });
  $("rcFindBox").addEventListener("click", (e) => {
    const go = e.target.closest("[data-fm-go]"), del = e.target.closest("[data-fm-del]"), row = e.target.closest("[data-fm-id]");
    if (go) rotorPost({ goto: go.dataset.fmGo.split(",").map(Number) });
    else if (del) { if (fmPick === +del.dataset.fmDel) fmPick = null; fmPost({ delete: +del.dataset.fmDel }); }
    else if (row && !fmRunning()) { fmPick = +row.dataset.fmId; fmRender(); }
  });
}

function fmTake(d) {
  const was = fmRunning();
  fmState = d;
  if (d.saved) fmSaved = d.saved;
  return was && !fmRunning();          // the run has just ended
}

async function fmPost(body) {
  fmErr = "";
  try {
    const r = await fetch(fmBase + "/api/findme", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const d = await r.json();
    if (r.ok) fmTake(d); else fmErr = d.error || `HTTP ${r.status}`;
  } catch (e) { fmErr = "Receiver is not reachable"; }
  fmRender();
}

/** The run of the VFO asked; when it has none, the active VFO is asked (it may run one started from another page). */
async function fmPoll(saved) {
  if (!fmOpen() || fmBusy) return;
  fmBusy = true;
  try {
    if (fmBase == null || !fmRunning()) {
      const base = active ? active.base : "";
      saved = saved || base !== fmBase;
      fmBase = base;
    }
    const ask = (s) => fetch(fmBase + "/api/findme" + (s ? "?saved=1" : "")).then((r) => r.json());
    if (fmTake(await ask(saved))) fmTake(await ask(true));
  } catch (e) { if (fmRunning()) fmErr = "Receiver is not reachable"; } finally { fmBusy = false; }
  fmRender();
}

function fmMaxHtml(r) {
  if (!r) return '<div class="fm-big"><span>AZ <b>–</b></span></div><span>START turns the antenna once round and back,</span><span>about 3 minutes, on the signal that is tuned.</span>';
  const a = r.az, e = r.el, el = e && e.peak != null && !e.flat ? e.peak : r.at_el;
  const go = (az, h, txt) => `<button class="key small" data-fm-go="${(Math.round(az * 10) / 10) % 360},${Math.round(h * 10) / 10}"${fmRunning() ? " disabled" : ""} title="Turn the antenna there">${txt}</button>`;
  const ok = a.peak != null && !a.flat, d = [...(r.doubts.az || []), ...(r.doubts.el || []).map((x) => "elevation: " + x)];
  let s = `<div class="fm-big"><span>AZ <b>${ok ? a.peak.toFixed(0) + "°" : "–"}</b></span>${e ? `<span>EL <b>${e.peak != null && !e.flat ? e.peak.toFixed(0) + "°" : "–"}</b></span>` : ""}${ok ? go(a.peak, el, "TURN THERE") : ""}</div>`;
  if (a.level != null) s += `<span>level <b>${fmDb(a.level)}</b>${a.width ? ` · beam <b>${a.width}°</b>` : ""}${a.rms != null ? ` · passes agree <b>± ${a.rms.toFixed(1)} dB</b>` : ""}</span>`;
  if (ok && a.second) s += `<div class="fm-row"><span>second <b>${a.second.at.toFixed(0)}°</b> · ${fmDb(a.second.db)}</span>${go(a.second.at, r.at_el, "TURN THERE")}</div>`;
  for (const x of d) s += `<span class="fm-warn" title="${escHtml(x)}">${escHtml(x)}</span>`;
  return s;
}

function fmRender() {
  const box = $("rcFindBox");
  if (box.hidden) return;
  if (!box.firstElementChild) fmBuild();
  const s = fmState, run = fmRunning(), meas = !!s && s.state === "run";
  const r = meas ? s.result : fmSaved.find((x) => x.id === fmPick) || (s && s.result) || fmSaved[0] || null;
  $("fmStart").textContent = run ? "STOP" : "START";
  $("fmStart").classList.toggle("on", run);
  $("fmStart").disabled = !!s && s.state === "back";
  $("fmStart").title = run ? "Stop: the antenna goes back to where it was" : "Turn the antenna once round and back and find where the tuned signal is strongest. AGC+ is held meanwhile; then the antenna turns to the maximum.";
  $("fmEl").disabled = $("fmAtEl").disabled = run;
  if (run) $("fmEl").checked = s.with_el; else $("fmEl").checked = recall("fmEl") === "1";
  box.querySelector(".fm-ctl").classList.toggle("lit", run);
  $("fmBar").style.width = `${run ? Math.round(100 * (meas ? s.done : 1)) : 0}%`;
  const err = fmErr || (!run && s && s.error) || "", msg = $("fmMsg");
  msg.textContent = err || (run ? s.msg + (meas && s.pos ? ` · ${s.pos[s.axis === "az" ? 0 : 1]}°` : "") + (meas && s.level != null ? ` · ${fmDb(s.level)}` : "") : "ready");
  msg.className = err ? "fm-warn" : "v";
  msg.title = err;
  const vfo = run ? s.vfo : active && active.name;
  const src = r && !meas ? `shown: ${fmtMHz(r.hz, 4)} MHz ${r.mode}${r.vfo ? ` · VFO ${r.vfo}` : ""} · ${new Date(r.t * 1000).toLocaleString()}` : `${vfo ? `VFO ${vfo} · ` : ""}${run && s.hz ? `${fmtMHz(s.hz, 4)} MHz ${s.mode}` : st ? `${fmtMHz(st.tune_hz, 4)} MHz ${st.mode}` : ""}`;
  $("fmSrc").textContent = src;
  $("fmSrc").title = src;

  const live = meas && s.live, now = run && s.pos ? s.pos : [null, null];
  const az = meas && !r ? (s.axis === "az" ? live || null : null) : r && r.az.bars, el = meas && s.axis === "el" ? live || null : r && r.el && r.el.bars;
  fmPut("fmMaxV", meas && !r ? '<div class="fm-big"><span>AZ <b>…</b></span></div><span>measuring</span>' : fmMaxHtml(r));
  $("fmMax").classList.toggle("lit", !meas && !!r && !(r.doubts.az || []).length);
  $("fmMax").classList.toggle("warn", !meas && !!r && !!(r.doubts.az || []).length);
  fmPut("fmPolarV", fmPolar(az, r && r.az, now[0]));
  fmPut("fmAzV", fmChart("az", az, r && r.az, meas && s.axis === "az" ? now[0] : null));
  fmPut("fmElV", fmChart("el", el, r && r.el, meas && s.axis === "el" ? now[1] : null));
  const rows = fmSaved.map((x) => `<tr data-fm-id="${x.id}" class="${r && x.id === r.id ? "now" : ""}"><td class="c-t">${new Date(x.t * 1000).toLocaleString([], { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit", hour12: false })}</td>
    <td class="c-f">${fmtMHz(x.hz, 3)}</td><td class="c-a">${x.az.peak != null && !x.az.flat ? x.az.peak.toFixed(0) + "°" : "–"}</td><td class="c-a">${x.el && x.el.peak != null && !x.el.flat ? x.el.peak.toFixed(0) + "°" : "–"}</td>
    <td title="${escHtml(x.antenna || "")}">${escHtml(x.vfo || "–")}</td><td class="c-x"><button class="key small" data-fm-del="${x.id}" title="Delete this result">✕</button></td></tr>`).join("");
  fmPut("fmSavV", rows ? `<table><thead><tr><th class="c-t">Time</th><th class="c-f">MHz</th><th class="c-a">AZ</th><th class="c-a">EL</th><th>VFO</th><th class="c-x"></th></tr></thead><tbody>${rows}</tbody></table>` : '<span class="muted">No results yet.</span>');
}

/** Only a change is written: a click or a tooltip is not lost under the update of every second. */
function fmPut(id, html) {
  const el = $(id);
  if (el._html !== html) { el._html = html; el.innerHTML = html; }
}

ttAfter("rcShowPage", () => { if (rcPage === "find") { fmRender(); fmPoll(true); } });
setInterval(() => fmPoll(false), 1000);
