// ---------- DECODERS › UTILITY › TETRA (tetra.py + tetra_rx: cell, timeslots, calls, messages; voice of clear calls) ----------
// Loaded after app.js and uses its globals ($, st, active, send, tune, escHtml, fmtMHz); app.js calls tetraStatus /
// tetraState / tetraCall / tetraSds / tetraReset / tetraLoad from its state, events and VFO switch. Blocks in the
// STATION style (.sdg-b). Costs only the redraw of a 1 s event.

var tetraInfo = null;
var tetraCalls = [], tetraMsgs = [], tetraCellList = [];
const TETRA_ROWS = 200;
const TETRA_NET = { 230: "Czechia", 231: "Slovakia", 232: "Austria", 216: "Hungary", 260: "Poland", 255: "Ukraine", 262: "Germany" };
const TETRA_ENC_TIP = { "": "Clear: not encrypted", ENC: "Air interface encryption: muted, RADIMCOM does not decrypt", E2E: "End-to-end encryption: muted, RADIMCOM does not decrypt",
  "ENC?": "Nothing is known about this call yet and the network uses encryption: muted" };

function tetraStatus(s) {
  if (!s) return;
  $("tetraOn").checked = !!s.tetra;
  $("tetraAfc").checked = s.tetra_afc !== false;
  if (document.activeElement !== $("tetraSlot")) $("tetraSlot").value = s.tetra_slot || "auto";
}

function tetraState(i) {
  if (!i) return;
  tetraInfo = i;
  tetraRender();
}

const tetraUtc = (t) => new Date(t * 1000).toISOString().slice(11, 19);
const tetraId = (v) => v == null ? "–" : String(v);
const tetraEnc = (e) => `<i class="sdg-c ${e ? "warn" : "on"}" title="${TETRA_ENC_TIP[e] || ""}">${e || "CLEAR"}</i>`;

const tetraSnrP = (v) => `${Math.max(0, Math.min(100, v / 30 * 100)).toFixed(0)}%`;      // the bar: 0 to 30 dB
const tetraSnrCls = (v) => v == null ? "none" : v < 9 ? "low" : "";
function tetraSnrSet(el, v) {
  el.style.setProperty("--p", v == null ? "0%" : tetraSnrP(v));
  for (const k of ["none", "low"]) el.classList.toggle(k, k === tetraSnrCls(v));
}

function tetraRender() {
  const i = tetraInfo || { enabled: false, slots: [], cell: {}, neighbours: [], active: [] };
  const c = i.cell || {}, on = i.enabled, lock = on && i.locked, hasCell = lock && c.mcc != null;
  const blk = (id, cls) => { for (const k of ["off", "lit", "warn", "bad"]) $(id).classList.toggle(k, k === cls); };
  const txt = (id, t, tip) => { $(id).textContent = t; $(id).title = tip || ""; };
  // CELL
  blk("tetraCell", !on ? "off" : hasCell ? "lit" : "");
  const land = TETRA_NET[c.mcc] || "";
  txt("tetraNet", hasCell ? `${c.mcc}-${c.mnc}${land ? ` ${land}` : ""}` : "–", "Mobile country code - network code");
  txt("tetraLa", hasCell ? `LA ${c.la ?? "–"} · colour ${c.cc}${c.hz ? ` · main ${fmtMHz(c.hz, 4)} MHz` : ""}` : "–",
    "Location area and colour code of the cell; its main carrier has the control channel in timeslot 1");
  txt("tetraUl", hasCell ? `uplink ${c.ul_hz ? `${fmtMHz(c.ul_hz, 4)} MHz` : "–"} · load ${c.load || "unknown"}` : "–",
    "Uplink frequency of the main carrier (the radios transmit there) and the load of the cell, as the cell announces them");
  txt("tetraPwr", hasCell && c.min_dbm != null ? `radio max ${c.ms_dbm ?? "–"} dBm · min RX ${c.min_dbm} dBm` : "–",
    "Highest transmit power allowed to a radio in this cell, and the weakest signal with which a radio may use the cell");
  const aie = (c.services || []).includes("air encryption"), seen = (i.enc_n || 0) + (i.clear_n || 0);
  txt("tetraSec", !hasCell ? "–" : (i.enc_n ? "encrypted" : aie ? "encryption offered" : "clear") + (c.sec_class ? ` · class ${c.sec_class}` : "") + (seen ? ` · ${Math.round(100 * (i.enc_n || 0) / seen)} % of PDUs` : ""),
    `Air interface encryption of this cell: ${i.enc_n || 0} encrypted, ${i.clear_n || 0} clear signalling PDUs since tuning here.`
    + (c.sec_class ? ` Security class ${c.sec_class} (1 = no encryption, 2 = static key, 3 = keys changing with each login); authentication ${c.auth ? "required" : "not required"}.`
      : " This cell has not announced its security class."));
  $("tetraSec").className = !hasCell ? "" : i.enc_n || aie ? "enc" : "clear";
  const services = (c.services || []).filter((s) => s !== "air encryption").join(", ");
  const audio = !on ? "" : !i.voice ? "speech codec not installed" : i.playing ? `hearing slot ${i.playing}` : "silent";
  txt("tetraServ", [hasCell ? services : "", audio].filter(Boolean).join(" · ") || "–",
    i.voice ? "Services of the cell; only clear calls are heard" : "The speech codec is not part of RADIMCOM: run install_tetra.bat in its folder");
  // SCAN
  const sc = i.scan || null;
  $("tetraScan").classList.toggle("on", !!(sc && sc.on));
  const found = sc ? `${sc.tetra} TETRA in ${sc.cells} cell${sc.cells === 1 ? "" : "s"}` : "";
  txt("tetraScanV", !on || !sc ? "" : sc.error ? `SCAN: ${sc.error}` : !sc.on ? `SCAN: ${sc.n ? `${sc.i} of ${sc.n} signals, ${found}` : "no carrier found"}`
    : (sc.steps > 1 ? `step ${sc.step}/${sc.steps} · ` : "") + (sc.hz ? `${sc.i}/${sc.n} · ${fmtMHz(sc.hz, 4)} · ${found}` : `looking for carriers…${sc.n ? ` · ${found}` : ""}`));
  $("tetraScanV").title = $("tetraScanV").textContent;
  // SIGNAL
  const all = (i.good || 0) + (i.bad || 0), err = all ? Math.round(100 * i.bad / all) : 0;
  blk("tetraSig", !on ? "off" : i.error ? "bad" : !lock ? "" : err > 20 ? "warn" : "lit");
  txt("tetraLock", i.error ? "error" : !on ? "off" : lock ? "LOCK" : i.running ? "searching" : "waiting", i.error || "");
  txt("tetraErr", i.error || (lock ? `${err} % of blocks bad${i.dropped ? ` · ${i.dropped} dropped` : ""}` : on ? "no TETRA carrier here" : "–"), i.error || "");
  $("tetraErr").className = i.error ? "err" : "";
  const off = lock ? Math.round(i.off_hz) : null;
  txt("tetraOff", off == null ? "–" : `offset ${off >= 0 ? "+" : "−"}${Math.abs(off)} Hz`,
    off == null || !i.dial ? "" : `${(off / i.dial * 1e6).toFixed(2)} ppm: the clock error of the dongle or the tuning; followed up to ±6 kHz`);
  tetraSnrSet($("tetraSnr"), lock ? i.snr : null);
  $("tetraSnrV").textContent = lock ? `${Math.round(i.snr)} dB` : "–";
  // SLOTS
  for (let k = 0; k < 4; k++) {
    const s = (i.slots || [])[k] || {}, call = s.call, b = $(`tetraTs${k + 1}`);
    for (const x of ["off", "lit", "warn"]) b.classList.toggle(x, x === (!on ? "off" : call ? (call.enc ? "warn" : "lit") : ""));
    b.classList.toggle("tetra-play", !!on && i.playing === k + 1);
    const v = b.querySelectorAll("span");
    v[0].textContent = call ? `→ ${tetraId(call.tgt)}` : s.use || "–";
    v[0].title = call ? `To ${call.group ? "group" : "radio"} ${tetraId(call.tgt)}` : "";
    v[1].innerHTML = call ? `from ${tetraId(call.src)} ${tetraEnc(call.enc)} ${Math.round(call.dur)} s` : "–";
    v[1].title = call ? `From radio ${tetraId(call.src)}, ${Math.round(call.dur)} s; ${TETRA_ENC_TIP[call.enc] || ""}` : "";
  }
  // THIS CELL: its main carrier, the others heard now or before (the table of cells), the calls on them. NEIGHBOURS
  const nb = i.neighbours || [], away = i.active || [];
  const chip = (hz, label, tip) => `<button class="key small${Math.abs(hz - i.dial) <= 8000 ? " on" : ""}" data-hz="${hz}" title="${escHtml(tip)}">${label}</button>`;
  const put = (id, html) => { if ($(id).dataset.html !== html) { $(id).dataset.html = html; $(id).innerHTML = html || "–"; } };
  const row = hasCell && c.hz ? tetraCellList.find((x) => x.la === c.la && x.hz === c.hz && x.mcc === c.mcc && x.mnc === c.mnc) : null;
  const own = hasCell && c.hz ? [...new Set([...(i.carriers || []), ...((row && row.carriers) || [])])].filter((hz) => hz !== c.hz && !away.some((a) => a.hz === hz)).sort((a, b) => a - b) : [];
  blk("tetraOwn", !on ? "off" : hasCell && c.hz ? "lit" : "");
  put("tetraOwnV", (hasCell && c.hz ? chip(c.hz, `main ${fmtMHz(c.hz, 4)}`, "The main carrier of this cell (control channel in slot 1): tune there") : "")
    + own.map((hz) => chip(hz, fmtMHz(hz, 4), "Another carrier of this cell: tune there. It may be silent while it has no traffic")).join("")
    + away.map((a) => chip(a.hz, `call ${tetraId(a.tgt)} ${fmtMHz(a.hz, 4)}`, `A call on another carrier of this cell, slot ${a.tn || "?"}, ${a.enc || "clear"}: tune there`)).join(""));
  blk("tetraNb", !on ? "off" : nb.length ? "lit" : "");
  put("tetraNbV", nb.map((n) => chip(n.hz, fmtMHz(n.hz, 4), `Neighbour cell${n.la != null ? `, LA ${n.la}` : ""}: tune there`)).join(""));
}

const tetraNetTd = (n) => `<td title="${escHtml(n || "")} ${TETRA_NET[(n || "").split("-")[0]] || ""}">${escHtml(n || "–")}</td>`;

function tetraTables() {
  $("tetraRows").innerHTML = tetraCalls.map((c) =>
    `<tr${c.enc ? ' class="muted"' : ""}><td>${tetraUtc(c.t)}</td><td class="num">${fmtMHz(c.hz, 4)}</td>${tetraNetTd(c.net)}<td class="num">${c.tn || "–"}</td>` +
    `<td class="num" title="${c.group ? "Group" : "Radio"}">${tetraId(c.tgt)}</td><td class="num">${tetraId(c.src)}</td>` +
    `<td class="num">${c.voice || !c.here ? `${c.dur.toFixed(0)} s` : "–"}</td><td title="${TETRA_ENC_TIP[c.enc] || ""}${c.data ? "; circuit data" : ""}${c.here ? "" : "; on another carrier"}">${tetraEnc(c.enc)}${c.data ? " data" : ""}${c.here ? "" : " away"}</td></tr>`).join("");
  $("tetraEmpty").hidden = tetraCalls.length > 0;
  $("tetraSdsRows").innerHTML = tetraMsgs.map((m) =>
    `<tr><td>${tetraUtc(m.t)}</td>${tetraNetTd(m.net)}<td class="num">${tetraId(m.src)}</td><td class="num">${tetraId(m.tgt)}</td><td>${escHtml(m.kind)}</td>` +
    `<td class="msg" title="${escHtml(m.text)}">${escHtml(m.text)}</td></tr>`).join("");
  $("tetraSdsEmpty").hidden = tetraMsgs.length > 0;
}

// CELLS: every cell heard or announced (data\\tetra_cells.json, all VFOs). The note is in the tooltip of the row; ✎
// opens it in the row (Enter saves, Esc leaves it), and the table is not redrawn while it is typed
var tetraNoteKey = null;
function tetraCells(list) {
  tetraCellList = list || [];
  if (document.activeElement && document.activeElement.matches("[data-tnote]")) return;
  const la = new Map(tetraCellList.map((c) => [c.key, c.la]));
  const c0 = tetraInfo && tetraInfo.locked && tetraInfo.cell || {}, two = (n) => String(n).padStart(2, "0");
  $("tetraCellRows").innerHTML = tetraCellList.map((c) => {
    const d = c.t ? new Date(c.t * 1000) : null, land = TETRA_NET[c.mcc] || "", nb = (c.nb || []).map((k) => la.get(k) ?? k.split("-")[2]).join(" ");
    const when = d ? `${two(d.getUTCDate())}.${two(d.getUTCMonth() + 1)}. ${two(d.getUTCHours())}:${two(d.getUTCMinutes())}` : "–";
    const tip = (c.note ? `${c.note}\n` : "") + [`LA ${c.la}${c.cc != null ? `, colour ${c.cc}` : ""}, ${c.mcc}-${c.mnc}${land ? ` ${land}` : ""}`, `main ${fmtMHz(c.hz, 4)} MHz`,
      (c.carriers || []).length ? `other carriers ${c.carriers.map((h) => fmtMHz(h, 4)).join(", ")}` : "",
      d ? `heard ${when} UTC` : "not heard here, only announced by a neighbour cell", nb ? `neighbours LA ${nb}` : "", "click: tune"].filter(Boolean).join("; ");
    const now = c0.la === c.la && c0.hz === c.hz && c0.mcc === c.mcc && c0.mnc === c.mnc;
    return `<tr data-key="${escHtml(c.key)}" data-hz="${c.hz}" title="${escHtml(tip)}"${now ? ' class="now"' : d ? "" : ' class="muted"'}><td class="num" style="color:${tetraColor(c)}">${c.la}</td>` +
      `<td>${c.mcc}-${c.mnc}</td><td class="num">${fmtMHz(c.hz, 4)}</td>${c.key === tetraNoteKey ? `<td colspan="2"><input data-tnote value="${escHtml(c.note || "")}" placeholder="note, e.g. the place…" maxlength="80" title="Enter: save, Esc: leave it as it was"></td>` : `<td>${c.snr != null ? `<div class="tetra-snr ${tetraSnrCls(c.snr)}" style="--p:${tetraSnrP(c.snr)}"><i class="tetra-bar"></i><span>${Math.round(c.snr)} dB</span></div>` : "–"}</td><td>${nb || "–"}</td>`}` +
      `<td><button class="x pen${c.note ? " has" : ""}" title="${escHtml(c.note ? `Edit the note: ${c.note}` : "Add a note, e.g. the place of the transmitter")}">✎</button></td>` +
      `<td><button class="x" title="Delete this cell from the table (it comes back when heard again)">✕</button></td></tr>`;
  }).join("");
  $("tetraCellEmpty").hidden = tetraCellList.length > 0;
  if (st) drawOverlays();
}

// The carriers of the cells in the spectrum while TETRA is on: a strip of the width of the carrier and a tag with the
// location area, one colour for each cell (also in the table); the tag of the main carrier is filled. A cell that is only
// announced by a neighbour is pale. app.js draws them (drawOverlays) and asks tetraMarkAt for the mouse.
var tetraMarkBoxes = [];
const tetraColor = (c) => `hsl(${Math.round((c.la * 137.508 + c.mnc * 61) % 360)}, 85%, 68%)`;      // the golden angle: neighbouring numbers far apart

function drawTetraMarks(ctx, w, h) {
  tetraMarkBoxes = [];
  if (!st || !st.tetra || !tetraCellList.length) return;
  const v = viewNow(), f0 = v.c - v.span / 2 - 12500, f1 = v.c + v.span / 2 + 12500, at = new Map();
  for (const c of tetraCellList) {
    for (const hz of [c.hz, ...(c.carriers || [])]) {
      const o = at.get(hz);           // a frequency used by two cells: the one heard last
      if (hz >= f0 && hz <= f1 && (!o || (c.t || 0) > (o.c.t || 0))) at.set(hz, { hz, c, main: hz === c.hz });
    }
  }
  ctx.save();
  ctx.font = "600 10px system-ui, sans-serif";
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  for (const m of [...at.values()].sort((a, b) => a.hz - b.hz)) {
    const x0 = freqToX(m.hz - 12500, w), x1 = Math.max(freqToX(m.hz + 12500, w), x0 + 3), x = Math.round((x0 + x1) / 2) + 0.5, col = tetraColor(m.c);
    const pale = m.c.t ? 1 : 0.5;
    ctx.fillStyle = ctx.strokeStyle = col;
    ctx.globalAlpha = 0.13 * pale;
    ctx.fillRect(x0, 0, x1 - x0, h);
    ctx.globalAlpha = pale;
    ctx.fillRect(x0, h - 4, x1 - x0, 4);
    tetraMarkBoxes.push({ m, x0: x0 - 2, x1: x1 + 2, y0: h - 8, y1: h });
    const label = `LA ${m.c.la}`, tw = ctx.measureText(label).width + 8, bx = Math.min(Math.max(x - tw / 2, 2), w - tw - 2);
    const y0 = specBotPlace(bx, tw, h);
    if (y0 == null) continue;
    ctx.setLineDash([2, 2]);
    ctx.beginPath(); ctx.moveTo(x, h - 4); ctx.lineTo(x, y0 + 13); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = m.main ? col : "rgba(8,12,14,.88)";
    ctx.beginPath(); ctx.roundRect(bx, y0, tw, 13, 3); ctx.fill(); ctx.stroke();
    ctx.fillStyle = m.main ? "#0a0d12" : col;
    ctx.fillText(label, bx + 4, y0 + 7);
    tetraMarkBoxes.push({ m, x0: bx, x1: bx + tw, y0, y1: y0 + 13 });
  }
  ctx.restore();
}
function tetraMarkAt(x, y) {
  return tetraMarkBoxes.find((b) => x >= b.x0 && x <= b.x1 && y >= b.y0 && y <= b.y1)?.m || null;
}
function tetraMarkTip({ hz, c, main }) {
  return `TETRA cell LA ${c.la}, ${c.mcc}-${c.mnc}${TETRA_NET[c.mcc] ? ` ${TETRA_NET[c.mcc]}` : ""} · ${fmtMHz(hz, 4)} MHz, ${main ? "main carrier" : `another carrier of it (main ${fmtMHz(c.hz, 4)})`}`
    + `${c.note ? ` · ${c.note}` : ""}${c.t ? "" : " · only announced by a neighbour cell"} · click: tune`;
}

async function tetraCellEdit(key, body) {
  if (!active) return;
  const v = active;
  const r = await fetch(v.base + "/api/tetra", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ cell: key, ...body }) }).catch(() => null);
  if (v === active && (!r || !r.ok)) alert("The change of the cell was not saved.");
}
$("tetraCellRows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-key]");
  if (!tr || e.target.matches("input")) return;
  if (e.target.closest(".pen")) {
    tetraNoteKey = tr.dataset.key;
    tetraCells(tetraCellList);
    const n = $("tetraCellRows").querySelector("[data-tnote]");
    if (n) { n.focus(); n.select(); }
  } else if (e.target.closest(".x")) tetraCellEdit(tr.dataset.key, { delete: true });
  else tune(Number(tr.dataset.hz));
});
$("tetraCellRows").addEventListener("change", (e) => {
  if (!e.target.matches("[data-tnote]")) return;
  const key = e.target.closest("tr").dataset.key, c = tetraCellList.find((x) => x.key === key);
  if (!c || (c.note || "") === e.target.value) return;
  c.note = e.target.value;
  tetraCellEdit(key, { note: e.target.value });
});
$("tetraCellRows").addEventListener("keydown", (e) => {
  if (!e.target.matches("[data-tnote]") || (e.key !== "Enter" && e.key !== "Escape")) return;
  if (e.key === "Escape") { e.stopPropagation(); e.target.value = e.target.defaultValue; }
  e.target.blur();
});
$("tetraCellRows").addEventListener("focusout", (e) => {
  if (!e.target.matches("[data-tnote]")) return;
  tetraNoteKey = null;
  setTimeout(() => tetraCells(tetraCellList), 250);      // not under a click on another row, which would be lost
});

function tetraCall(c) { tetraCalls.unshift(c); tetraCalls.length = Math.min(tetraCalls.length, TETRA_ROWS); tetraTables(); }
function tetraSds(m) { tetraMsgs.unshift(m); tetraMsgs.length = Math.min(tetraMsgs.length, TETRA_ROWS); tetraTables(); }

function tetraReset() {
  tetraInfo = null; tetraCalls = []; tetraMsgs = [];
  tetraRender(); tetraTables(); tetraCells([]);
}

async function tetraLoad(v) {
  try {
    const r = await fetch(v.base + "/api/tetra").then((x) => x.json());
    if (v !== active) return;
    tetraCalls = r.calls || []; tetraMsgs = r.sds || [];
    tetraState(r); tetraTables(); tetraCells(r.cells);
  } catch (e) { /* an older server without TETRA */ }
}

$("tetraOn").addEventListener("change", () => {
  if (!st) return;
  st.tetra = $("tetraOn").checked;
  send({ tetra: st.tetra });
});
$("tetraAfc").addEventListener("change", () => send({ tetra_afc: $("tetraAfc").checked }));
$("tetraSlot").addEventListener("change", () => send({ tetra_slot: $("tetraSlot").value }));
for (const id of ["tetraOwnV", "tetraNbV"]) $(id).addEventListener("click", (e) => {
  const b = e.target.closest("button[data-hz]");
  if (b) tune(Number(b.dataset.hz));
});
$("tetraScan").addEventListener("click", async () => {
  const v = active;
  if (!v) return;
  const on = !(tetraInfo && tetraInfo.scan && tetraInfo.scan.on);
  const r = await fetch(v.base + "/api/tetra/scan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on }) }).then((x) => x.json()).catch(() => ({ error: "no answer from the server" }));
  if (v === active && r.error) { $("tetraScanV").textContent = `SCAN: ${r.error}`; $("tetraScanV").title = r.error; }
});
$("tetraClear").addEventListener("click", async () => {
  if (!active) return;
  await fetch(active.base + "/api/tetra", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"clear": true}' }).catch(() => {});
  tetraCalls = []; tetraMsgs = [];
  tetraTables();
});
tetraRender();
