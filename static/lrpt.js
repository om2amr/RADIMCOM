// ---------- DECODERS › WEATHER › METEOR-M (lrpt.py + lib\lrpt\lrpt_rx2.exe: pictures of the Meteor-M satellites) ----------
// Loaded after app.js and uses its globals ($, st, active, escHtml, store, recall, adError); app.js calls lrptStatus /
// lrptState / lrptReset / lrptLoad from its state, events and VFO switch. Blocks in the STATION style (.sdg-b), the
// picture under them: its rows are fetched as they come, only while the page is shown. The borders are lines on a canvas
// of their own, so they switch on and off without the server. A picture of a northbound pass is turned by CSS. 3D, the
// picture on the globe: lrptglobe.js (lrptg…).

var lrptInfo = null;
const LRPT_W = 1568;
const lrptPic = { pic: "live", id: "", view: "", key: "", rows: 0, lines: [], linesTo: 0, qth: null, busy: false, info: null };
const lrptOpt = { view: recall("lrptView") || "auto", borders: recall("lrptBorders") !== "0", stretch: recall("lrptStretch") !== "0" };

const LRPT_PHASE = { off: "off", waiting: "no Meteor-M over the horizon", "not tuned": "VFO not on 137 MHz: switch ON again to tune it",
  searching: "searching for the signal", receiving: "receiving", "80k": "80k signal: not decoded", error: "error" };
const LRPT_PHASE_TIP = { "80k": "The satellite sends in its other mode, 80 kBd; the decoder can only do 72 kBd" };

function lrptStatus(s) {
  if (s) $("lrptOn").checked = !!s.lrpt;
}

function lrptState(i) {
  if (!i) return;
  lrptInfo = i;
  lrptRender();
  if (lrptPic.pic === "live") lrptDraw();
}

const lrptHm = (t, s) => new Date(t * 1000).toLocaleTimeString("sk-SK", { hour: "2-digit", minute: "2-digit", ...(s ? { second: "2-digit" } : {}) });
const lrptUtc = (t) => new Date(t * 1000).toISOString().slice(11, 19);
const lrptShown = () => $("lrptCard").offsetParent !== null;

function lrptRender() {
  if (!lrptShown()) return;
  const i = lrptInfo || { enabled: false, phase: "off", next: [] }, s = i.stat, sat = i.sat, on = i.enabled;
  const blk = (id, cls) => { for (const c of ["off", "lit", "warn", "bad"]) $(id).classList.toggle(c, c === cls); };
  const set = (id, txt, title) => { const e = $(id); e.textContent = txt; e.title = title ?? txt; };
  const good = s && s.locked && s.rs >= 0;
  // SATELLITE
  blk("lrptSatB", !on ? "off" : i.phase === "error" || i.phase === "not tuned" ? "bad" : sat ? "lit" : "");
  set("lrptSat", sat ? sat.name : "–");
  set("lrptPos", sat ? `el ${sat.el.toFixed(0)}° · az ${sat.az.toFixed(0)}°` : "–");
  set("lrptPhase", i.error || LRPT_PHASE[i.phase] || i.phase, i.error || LRPT_PHASE_TIP[i.phase]);
  $("lrptPhase").className = i.error || i.phase === "not tuned" || i.phase === "80k" ? "err" : "";
  // SIGNAL
  blk("lrptSigB", !on || !sat ? "off" : good ? "lit" : s ? "warn" : "");
  set("lrptHz", i.hz ? `${(i.hz / 1e6).toFixed(1)} MHz` : "–");
  // no frames yet: both channels with their level instead of the SNR
  const w = on && sat && !good && i.watch && i.watch.some((c) => (s ? c.db != null : c.band)) ? i.watch : null, mhz = (c) => (c.hz / 1e6).toFixed(1);
  if (w && !i.hz) set("lrptHz", w.filter((c) => c.band).map(mhz).join(" / "));
  if (w) set("lrptSnr", w.map((c) => `${mhz(c).slice(-2)}: ${!c.band ? "off" : c.db == null ? "–" : c.db.toFixed(1)}`).join(" · ") + (w[w.length - 1].db == null ? "" : " dB"),
    w.map((c) => `${mhz(c)} MHz: ${!c.band ? "not in the band of the VFO, not watched" : c.db == null ? "not measured yet" : `${c.db.toFixed(1)} dB${c.fast ? ", 80 kBd (not decoded)" : ""}`}`).join("\n") +
    "\nThe lines of the signal over the noise, measured every 4 s until frames come; 3.5 dB and more is taken for a signal");
  else set("lrptSnr", s && s.snr != null ? `SNR ${s.snr.toFixed(1)} dB${s.vfos > 1 ? ` · ${s.vfos} VFOs` : ""}` : i.line_db != null ? `carrier ${i.line_db.toFixed(1)} dB` : "–",
    s ? "Signal to noise ratio of the symbols (Es/N0); about 1 dB is needed for a picture. VFOs: the signals of this many are added up"
      : "The lines of the signal over the noise: 3.5 dB and more is taken for a signal");
  const all = s ? s.good + s.bad : 0;
  set("lrptFr", s ? `${s.good} frames · ${all ? Math.round(100 * s.bad / all) : 0} % bad` : "–");
  set("lrptOff", s ? `offset ${i.resid + s.hz > 0 ? "+" : ""}${i.resid + s.hz} Hz` : "–", "What is left of the carrier offset after the Doppler correction: the clock error of the dongle");
  lrptSym(s ? s.sym : null, good);
  // PICTURE
  const p = lrptPic.pic === "live" ? i.pic : lrptPic.info;
  blk("lrptPicB", !p ? "off" : lrptPic.pic === "live" && !p.file ? "lit" : "");
  set("lrptPicT", p && p.t0 ? `${lrptUtc(p.t0)} – ${lrptUtc(p.t1)} UTC` : "–");
  set("lrptPicN", p ? `${p.rows * 8} lines · ${(p.missing * 100).toFixed(p.missing < .1 ? 1 : 0)} % lost` : "–");
  set("lrptPicC", p ? `channels ${p.ch.join(" ")}` : "–");
  set("lrptPicF", p ? (p.file && p.file !== "-" ? "saved" : p.file ? "not saved" : "saved after the pass") : "–", p && p.file);
  // NEXT PASSES
  blk("lrptNextB", on ? "" : "off");
  const nx = (i.next || []).filter((n) => n.los > (i.now || 0)).slice(0, 4);
  $("lrptNext").innerHTML = nx.length ? nx.map((n) =>
    `<span title="${escHtml(`${n.name}: ${lrptHm(n.aos, 1)} – ${lrptHm(n.los, 1)}, highest ${n.el.toFixed(0)}°`)}">` +
    `<i>${lrptHm(n.aos)}</i><i>${escHtml(n.name.split(" ").pop())}</i><i>${n.el.toFixed(0)}°</i></span>`).join("") : "<span>–</span>";
  lrptViews(p);
}

function lrptSym(sym, good) {
  const cv = $("lrptSym"), g = cv.getContext("2d"), n = cv.width;
  g.clearRect(0, 0, n, n);
  g.strokeStyle = "rgba(138,146,156,.35)";
  g.beginPath(); g.moveTo(n / 2, 0); g.lineTo(n / 2, n); g.moveTo(0, n / 2); g.lineTo(n, n / 2); g.stroke();
  if (!sym) return;
  g.fillStyle = good ? "#74d98c" : "#ffb547";
  for (let k = 0; k + 1 < sym.length; k += 2) g.fillRect(n / 2 + sym[k] / 128 * n / 2 - 1, n / 2 - sym[k + 1] / 128 * n / 2 - 1, 2, 2);
}

/** The views the channels of the picture allow. */
function lrptViews(p) {
  const v = p ? p.views : [], sel = $("lrptView");
  const auto = (v.find(([k]) => k === (p && p.auto)) || ["", ""])[1];
  const html = `<option value="auto">AUTO${auto ? ` (${escHtml(auto)})` : ""}</option>` + v.map(([k, t]) => `<option value="${k}">${escHtml(t)}</option>`).join("");
  if (sel.dataset.html !== html) { sel.dataset.html = html; sel.innerHTML = html; }
  sel.value = v.some(([k]) => k === lrptOpt.view) ? lrptOpt.view : "auto";
}

const lrptQuery = () => `pic=${encodeURIComponent(lrptPic.pic)}&view=${$("lrptView").value === "auto" ? "" : $("lrptView").value}&stretch=${lrptOpt.stretch ? 1 : 0}`;

function lrptClear() {
  Object.assign(lrptPic, { id: "", key: "", rows: 0, lines: [], linesTo: 0, qth: null });
  for (const id of ["lrptImg", "lrptLines"]) $(id).height = 0;
  $("lrptEmpty").hidden = false;
  $("lrptWrap").hidden = true;
  if (typeof lrptg !== "undefined") { lrptgClear(); lrptgNote(); }      // lrptglobe.js is loaded later
}

/** Fetches the rows that came since and draws them; called on every state of a live picture and on every change. */
async function lrptDraw() {
  const p = lrptPic.pic === "live" ? lrptInfo && lrptInfo.pic : lrptPic.info;
  if (!lrptShown() || !active || lrptPic.busy) return;
  if (!p || !p.rows) { if (lrptPic.rows) lrptClear(); return; }
  const id = `${active.name}|${lrptPic.pic}|${p.t0}|${lrptQuery()}`;
  const same = lrptPic.id === id;
  if (same && lrptPic.rows >= p.rows) return;
  const v = active, base = v.base, name = lrptPic.pic;
  lrptPic.busy = true;
  try {
    // the last rows again: blocks of them may have come later, or a gap was filled
    let from = same ? Math.max(0, lrptPic.rows - 5) : 0, first = !same;
    for (;;) {
      const r = await fetch(`${base}/api/lrpt/rows?${lrptQuery()}&from=${from}${same && !first ? `&key=${encodeURIComponent(lrptPic.key)}` : ""}`);
      if (r.status !== 200) break;
      const [a, b, n] = r.headers.get("X-Rows").split(",").map(Number), buf = new Uint8Array(await r.arrayBuffer());
      if (v !== active || name !== lrptPic.pic) return;
      if (first && id.split("|")[2] !== (lrptPic.id || "").split("|")[2]) Object.assign(lrptPic, { lines: [], linesTo: 0, qth: null });
      lrptPut(a, b, n, buf, first);
      Object.assign(lrptPic, { id, key: r.headers.get("X-Key"), rows: b });
      first = false;
      if (b >= n) break;
      from = b;
    }
    if (lrptPic.rows > lrptPic.linesTo) {
      const from2 = Math.max(0, lrptPic.linesTo - 2);
      const d = await fetch(`${base}/api/lrpt/borders?pic=${encodeURIComponent(lrptPic.pic)}&from=${from2}`).then((x) => x.json());
      if (v !== active || name !== lrptPic.pic) return;
      lrptPic.lines.push(...d.lines);
      lrptPic.linesTo = d.to;
      lrptPic.qth = d.qth || lrptPic.qth;
    }
    lrptLines();
    if (typeof lrptg !== "undefined") lrptgUpdate();
  } catch (e) { console.warn("METEOR-M picture:", String(e)); /* the next state tries again */ } finally { lrptPic.busy = false; }
}

/** RGB lines of the rows a … b into the picture (n rows now). */
function lrptPut(a, b, n, rgb, clear) {
  const cv = $("lrptImg"), h = n * 8, g = cv.getContext("2d");
  if (cv.height !== h || clear) {
    let old = null;
    if (!clear && cv.height) {
      old = document.createElement("canvas");
      old.width = LRPT_W; old.height = cv.height;
      old.getContext("2d").drawImage(cv, 0, 0);
    }
    cv.width = LRPT_W; cv.height = h;
    if (old) g.drawImage(old, 0, 0);
  }
  const im = g.createImageData(LRPT_W, (b - a) * 8), d = im.data;
  for (let i = 0, j = 0; j < rgb.length; i += 4, j += 3) { d[i] = rgb[j]; d[i + 1] = rgb[j + 1]; d[i + 2] = rgb[j + 2]; d[i + 3] = 255; }
  g.putImageData(im, 0, a * 8);
  if (typeof lrptg !== "undefined") lrptgDirty(a);
  $("lrptEmpty").hidden = true;
  $("lrptWrap").hidden = false;
  const p = lrptPic.pic === "live" ? lrptInfo.pic : lrptPic.info, box = $("lrptBox");
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  $("lrptWrap").classList.toggle("up", !!p.north);
  if (lrptPic.pic === "live" && !p.north && atEnd) box.scrollTop = box.scrollHeight;     // follows the new lines
}

const LRPT_COL = ["#ffd84a", "#ff6b5e"];      // coast, state border

function lrptLines() {
  const cv = $("lrptLines"), img = $("lrptImg"), g = cv.getContext("2d");
  cv.width = LRPT_W; cv.height = img.height;
  if (!lrptOpt.borders || !img.height) return;
  const w = Math.max(1, LRPT_W / (img.clientWidth || LRPT_W));     // about one pixel of the screen
  g.lineJoin = "round";
  for (const [col, lw] of [["rgba(0,0,0,.55)", w * 2.6], [null, w * 1.1]]) {
    for (const kind of [0, 1]) {
      g.strokeStyle = col || LRPT_COL[kind];
      g.lineWidth = lw;
      g.beginPath();
      for (const l of lrptPic.lines) {
        if (l[0] !== kind) continue;
        g.moveTo(l[1], l[2]);
        for (let k = 3; k < l.length; k += 2) g.lineTo(l[k], l[k + 1]);
      }
      g.stroke();
    }
  }
  if (lrptPic.qth) {
    const [x, y] = lrptPic.qth;
    g.strokeStyle = "#fff"; g.lineWidth = w * 1.6;
    g.beginPath(); g.arc(x, y, 6 * w, 0, 2 * Math.PI); g.stroke();
    g.fillStyle = "#fff"; g.beginPath(); g.arc(x, y, 1.6 * w, 0, 2 * Math.PI); g.fill();
  }
}

async function lrptSaved() {
  if (!active) return;
  try {
    const r = await fetch(active.base + "/api/lrpt/saved").then((x) => x.json());
    const txt = (n) => { const m = n.match(/_(\d{4})(\d\d)(\d\d)_(\d\d)(\d\d)\d\d_(.*)$/); return `${m[6].replace("_", " ")} · ${+m[3]}. ${+m[2]}. ${m[4]}:${m[5]}`; };
    $("lrptSel").innerHTML = '<option value="live">LIVE</option>' + r.saved.map((n) => `<option value="${n}" title="${n} (UTC)">${txt(n)}</option>`).join("");
    if (lrptPic.pic !== "live" && !r.saved.includes(lrptPic.pic)) lrptPick("live");
    $("lrptSel").value = lrptPic.pic;
    $("lrptDel").disabled = lrptPic.pic === "live";
  } catch (e) { /* an older server without METEOR-M */ }
}

async function lrptPick(name) {
  lrptPic.pic = $("lrptSel").value = name;
  lrptPic.info = null;
  lrptClear();
  if (name !== "live") {
    const r = await fetch(`${active.base}/api/lrpt/pic?pic=${encodeURIComponent(name)}`).then((x) => x.json()).catch(() => null);
    if (lrptPic.pic !== name) return;
    lrptPic.info = r && r.rows ? r : null;
  }
  $("lrptDel").disabled = name === "live";
  lrptRender();
  lrptDraw();
}

function lrptReset() {
  lrptInfo = null;
  Object.assign(lrptPic, { pic: "live", info: null });
  $("lrptSel").innerHTML = '<option value="live">LIVE</option>';
  lrptClear();
  lrptRender();
}

async function lrptLoad(v) {
  try {
    const r = await fetch(v.base + "/api/lrpt").then((x) => x.json());
    if (v !== active) return;
    await lrptSaved();
    lrptState(r);
  } catch (e) { /* an older server without METEOR-M */ }
}

$("lrptOn").addEventListener("change", () => {
  if (!st) return;
  st.lrpt = $("lrptOn").checked;
  send({ lrpt: st.lrpt });
});
$("lrptBorders").checked = lrptOpt.borders;
$("lrptStretch").checked = lrptOpt.stretch;
$("lrptBorders").addEventListener("change", (e) => { lrptOpt.borders = e.target.checked; store("lrptBorders", e.target.checked ? "1" : "0"); lrptLines(); });
$("lrptStretch").addEventListener("change", (e) => { lrptOpt.stretch = e.target.checked; store("lrptStretch", e.target.checked ? "1" : "0"); lrptDraw(); });
$("lrptView").addEventListener("change", (e) => { lrptOpt.view = e.target.value; store("lrptView", e.target.value); lrptDraw(); });
$("lrptSel").addEventListener("pointerdown", () => lrptSaved());
$("lrptSel").addEventListener("change", (e) => lrptPick(e.target.value));
$("lrptPng").addEventListener("click", () => {
  if (!active || !lrptPic.rows) return;
  const a = document.createElement("a");
  a.href = `${active.base}/api/lrpt/png?${lrptQuery()}&borders=${lrptOpt.borders ? 1 : 0}`;
  a.download = "";
  a.click();
});
$("lrptDel").addEventListener("click", async () => {
  const name = lrptPic.pic;
  if (!active || name === "live" || !confirm(`Delete the picture ${name}?`)) return;
  await fetch(active.base + "/api/lrpt/saved", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delete: name }) });
  await lrptPick("live");
  lrptSaved();
});
// the page was opened or resized: draw what came meanwhile, the lines again in the width of the screen
new ResizeObserver(() => { if (lrptShown()) { lrptRender(); lrptDraw(); lrptLines(); } }).observe($("lrptBox"));
