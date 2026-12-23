// ---------- MULTIWATCH: more demodulators in the band of one VFO (multiwatch.py) ----------
// Ctrl+click in the spectrum or waterfall adds a demodulator (Ctrl+click near one removes it), Alt+click on one in the
// spectrum mutes it. The first demodulator keeps its amber passband; the added ones carry their number (2, 3 …, kept while
// others are added, moved or removed) and are light green (even) / light blue (odd). SETTINGS › VFO › AUDIO › MULTIWATCH lists them with MUTE / SOLO / remove.

const MW_COLORS = ["#b9f27c", "#8fd3ff"];   // light green, light blue (not the memory green or the scan blue)
let mwSig = "", mwDyn = "";
let mwDrag = null, mwDragTimer = null;     // {id, hz} being dragged: drawn there until the status has caught up

function mwNum(c) { return c.id + 1; }     // the first demodulator is 1
function mwColor(c) { return MW_COLORS[mwNum(c) % MW_COLORS.length]; }
function mwInfo() { return st && st.mw ? st.mw : null; }

/** The added demodulators as passbands of the first one's width in their colour (spectrum: number tag at the top). */
function drawMwMarks(ctx, w, h, spectrum) {
  const m = mwInfo();
  if (!m || !m.ch.length) return;
  const [a, b] = passband();
  const lo = a - st.tune_hz, hi = b - st.tune_hz;
  ctx.save();
  ctx.font = "600 10px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  m.ch.forEach((c) => {
    const dragged = mwDrag && mwDrag.id === c.id;
    const hz = dragged ? mwDrag.hz : c.hz;
    if (c.in === false && !dragged) return;
    let x0 = freqToX(hz + lo, w), x1 = freqToX(hz + hi, w);
    if (x1 < 0 || x0 > w) return;
    if (x1 - x0 < 6) { const mid = (x0 + x1) / 2; x0 = mid - 3; x1 = mid + 3; }
    const col = mwColor(c), xm = Math.round(freqToX(hz, w)) + 0.5;
    const quiet = c.mute || (m.solo != null && m.solo !== c.hz);
    ctx.globalAlpha = !m.on || !m.ok ? 0.3 : quiet ? 0.4 : 1;
    ctx.fillStyle = col;
    ctx.globalAlpha *= spectrum ? 0.14 : 0.08;
    ctx.fillRect(x0, 0, x1 - x0, h);
    ctx.globalAlpha = !m.on || !m.ok ? 0.3 : quiet ? 0.4 : 1;
    ctx.strokeStyle = col;
    ctx.lineWidth = 1;
    ctx.setLineDash(spectrum ? [] : [4, 4]);
    ctx.beginPath(); ctx.moveTo(xm, 0); ctx.lineTo(xm, h); ctx.stroke();
    ctx.setLineDash([]);
    if (spectrum) {
      const label = String(mwNum(c)) + (c.mute ? "M" : "") + (mwAtuListen(c) ? " ATU" : "");
      const tw = Math.max(14, ctx.measureText(label).width + 6), y = h - 16;
      ctx.beginPath(); ctx.roundRect(xm - tw / 2, y, tw, 13, 3);
      if (c.open) { ctx.fillStyle = col; ctx.fill(); ctx.fillStyle = "#0a0d12"; }
      else { ctx.fillStyle = "rgba(10,13,18,.85)"; ctx.fill(); ctx.stroke(); ctx.fillStyle = col; }
      ctx.fillText(label, xm, y + 7);
    }
  });
  ctx.restore();
}

function mwAtuListen(c) { return !!(c && c.atu && c.atu.state === "listen"); }

/** The last ATU result of an added demodulator, as the passband label of the first one shows it. */
function mwAtuTxt(c) {
  const a = c && c.atu;
  if (!a || a.state === "listen") return "";
  if (a.state === "none") return "ATU: no signal";
  if (a.state === "left") return "ATU: the station it left, stays";
  const s = a.shift_hz || 0;
  return `ATU ${s > 0 ? "+" : s < 0 ? "−" : ""}${Math.abs(s)} Hz${a.how ? ` (${a.how})` : ""}`;
}

function mwNear(f) {
  const m = mwInfo();
  if (!m) return null;
  const tol = Math.max((st.bandwidth[st.mode] || 3000) / 2, 500);
  let best = null;
  for (const c of m.ch) if (Math.abs(c.hz - f) <= tol && (!best || Math.abs(c.hz - f) < Math.abs(best.hz - f))) best = c;
  return best;
}

/** A click in the spectrum / waterfall: Ctrl = add / remove, Alt (spectrum only) on a demodulator = mute.
 *  Returns true when MULTIWATCH took the click. */
function mwPointer(e, f, spectrum) {
  if (!st || !st.mw) return false;
  if (e.ctrlKey || e.metaKey) {   // ⌘ on a Mac: Ctrl+click there is the right click (context menu)
    if (!st.mw.ok) { adError(`MULTIWATCH: not in ${st.mode} (FM narrow, AM, LSB, USB, CW)`); return true; }
    const near = mwNear(f);
    if (!near && st.mw.ch.length >= st.mw.max) { adError(`MULTIWATCH: ${st.mw.max} demodulators at most`); return true; }
    send({ mw_click: near ? near.hz : Math.round(f / stepHz) * stepHz });
    return true;
  }
  if (e.altKey && spectrum) {
    const near = mwNear(f);
    if (!near) return false;
    send({ mw_mute: near.hz });
    return true;
  }
  return false;
}

/** The added demodulator whose passband (at least ±5 px) is under x in the spectrum, or null. */
function mwAt(x, w) {
  const m = mwInfo();
  if (!m || !m.ch.length) return null;
  const [a, b] = passband();
  let best = null, bestD = Infinity;
  for (const c of m.ch) {
    if (c.in === false) continue;
    const xm = freqToX(c.hz, w);
    const x0 = Math.min(freqToX(c.hz + a - st.tune_hz, w), xm - 5), x1 = Math.max(freqToX(c.hz + b - st.tune_hz, w), xm + 5);
    if (x >= x0 && x <= x1 && Math.abs(x - xm) < bestD) { best = c; bestD = Math.abs(x - xm); }
  }
  return best;
}

/** Pointer down in the spectrum on an added demodulator (no Ctrl / Alt / Shift): the drag that moves it, or null. */
function mwGrab(e, r) {
  if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return null;
  const c = mwAt(e.clientX - r.left, r.width);
  return c ? { mw: c.id, x0: e.clientX, hz0: c.hz, tune0: st.tune_hz, moved: false } : null;
}

/** Dragging an added demodulator: it moves with the mouse (in the shown section) and is heard on the way. */
function mwDragMove(drag, e, r) {
  const dx = e.clientX - drag.x0;
  if (!drag.moved && Math.abs(dx) < 4) return;
  drag.moved = true;
  const v = viewNow();
  let hz = Math.round((drag.hz0 + dx / r.width * v.span) / stepHz) * stepHz;
  hz = Math.min(Math.max(hz, Math.ceil((v.c - v.span / 2) / stepHz) * stepHz), Math.floor((v.c + v.span / 2) / stepHz) * stepHz);
  if (mwDrag && mwDrag.id === drag.mw && mwDrag.hz === hz) return;
  mwDrag = { id: drag.mw, hz };
  clearTimeout(mwDragTimer);
  mwDragTimer = setTimeout(() => { mwDrag = null; drawOverlays(); }, 700);
  drawOverlays();
  send({ mw_move: { id: drag.mw, hz, from: drag.hz0 } });   // from: ATU does not pull it back onto the station it left
}

/** The CPU was too slow for NF, DNR, HUM and NTH EXP on all: the highest numbers go without them (multiwatch.py). */
function mwShed(m) { return m.running && m.full != null && m.full < m.ch.length; }

function mwPanTxt(p) {
  if (p == null || Math.abs(p) < 0.05) return "C";
  return (p < 0 ? "L" : "R") + Math.round(Math.abs(p) * 100);
}

/** MW key and the MULTIWATCH block; redraws the marks when the list or a squelch changes. */
function renderMw() {
  const m = mwInfo();
  if (!m) return;
  const key = $("mwKey");
  key.disabled = !m.ok;
  key.classList.toggle("on", m.ok && m.on && m.ch.length > 0);
  const sig = JSON.stringify([m.ch.map((c) => [c.id, c.hz, c.mute]), m.solo, st.tune_hz]);
  const dyn = JSON.stringify([m.on, m.ok, m.ch.map((c) => [c.open, c.in, mwAtuListen(c)])]);
  if (sig !== mwSig) {
    mwSig = sig;
    const row = (n, hz, col, id, mute, solo) =>
      `<tr data-hz="${id}"><td class="mw-n" style="color:${col}">${n}</td>` +
      `<td class="mw-f">${(hz / 1e6).toFixed(4)}</td><td class="mw-db"></td><td class="mw-pan"></td>` +
      `<td>${id === "main" ? "" : `<button class="key small mw-mute${mute ? " on" : ""}" title="Mute this demodulator (Alt+click on it in the spectrum)">M</button>`}</td>` +
      `<td><button class="key small mw-solo${solo ? " on" : ""}" title="Solo: hear only this demodulator">S</button></td>` +
      `<td>${id === "main" ? "" : `<button class="key small mw-del" title="Remove (Ctrl+click on it in the spectrum)">✕</button>`}</td></tr>`;
    $("mwList").innerHTML = `<table class="mw-tab"><tbody>` +
      row(1, st.tune_hz, "#ffb547", "main", false, m.solo === "main") +
      m.ch.map((c) => row(mwNum(c), c.hz, mwColor(c), c.hz, c.mute, m.solo === c.hz)).join("") + `</tbody></table>`;
  }
  for (const tr of $("mwList").querySelectorAll("tr")) {
    const id = tr.dataset.hz;
    const c = id === "main" ? null : m.ch.find((x) => String(x.hz) === id);
    const db = id === "main" ? (Number.isFinite(st.smeter) ? st.smeter : null) : c && c.db;
    const open = id === "main" ? st.squelch_open : c && c.open;
    const out = c && c.in === false;
    const dbCell = tr.querySelector(".mw-db");
    const listen = mwAtuListen(c);
    dbCell.textContent = out ? "out" : listen ? "ATU…" : db == null ? "–" : `${Math.round(db)} dB`;
    dbCell.title = out ? "Outside the band the dongle receives now" : listen ? "ATU listens for the carrier" : "Channel level (dBFS)";
    const fCell = tr.querySelector(".mw-f"), at = mwAtuTxt(c);
    fCell.title = fCell.textContent + " MHz" + (at ? ` · ${at}` : "");
    tr.classList.toggle("mw-open", !!open && m.running);
    tr.querySelector(".mw-pan").textContent = m.running ? mwPanTxt(id === "main" ? m.main_pan : c && c.pan) : "";
  }
  $("mwInfo").textContent = !m.ok ? `not in ${st.mode}` : !m.ch.length ? "none (Ctrl+click in the spectrum)"
    : !m.on ? `${m.ch.length} added, off` : m.running ? `${m.ch.length} + 1 · ${m.ms.toFixed(1)} ms/block · ${m.cpu.toFixed(1)} % CPU${mwShed(m) ? " · CPU LIMIT" : ""}`
    : `${m.ch.length} added, waiting`;
  $("mwInfo").title = $("mwInfo").textContent + (mwShed(m) ? ` (too much for the CPU: ${m.full
    ? `no NF, DNR, HUM and NTH EXP from number ${mwNum(m.ch[m.full])} up` : "NF, DNR, HUM and NTH EXP only on number 1"})` : "");
  if (sig + dyn !== mwDyn) { mwDyn = sig + dyn; drawOverlays(); }
}

$("mwKey").addEventListener("click", (e) => {
  const m = mwInfo();
  if (!m) return;
  if (e.ctrlKey || e.metaKey) { mwAddMems(m); return; }
  send({ mw_on: !m.on });
});

/** Ctrl+MW key: MULTIWATCH on, plus a demodulator on every memory shown in the spectrum now (the same ones
 *  drawMemTags draws; not on the first demodulator, not twice, up to the maximum). */
function mwAddMems(m) {
  const v = viewNow(), f0 = v.c - v.span / 2, f1 = v.c + v.span / 2;
  const tol = Math.max((st.bandwidth[st.mode] || 3000) / 2, 500);
  const hz = specShowMems ? [...new Set(mems.filter((x) => x.tag !== false && x.freq_hz >= f0 && x.freq_hz <= f1)
    .map((x) => x.freq_hz))].filter((f) => Math.abs(f - st.tune_hz) > tol && !mwNear(f)) : [];
  const free = m.max - m.ch.length;
  if (hz.length > free) adError(`MULTIWATCH: ${m.max} demodulators at most, ${hz.length - free} memories left out`);
  send(hz.length ? { mw_on: true, mw_add: hz } : { mw_on: true });
}
$("mwList").addEventListener("click", (e) => {
  const b = e.target.closest("button"), tr = e.target.closest("tr");
  const m = mwInfo();
  if (!b || !tr || !m) return;
  const id = tr.dataset.hz === "main" ? "main" : Number(tr.dataset.hz);
  if (b.classList.contains("mw-mute")) send({ mw_mute: id });
  else if (b.classList.contains("mw-solo")) send({ mw_solo: m.solo === id ? null : id });
  else if (b.classList.contains("mw-del")) send({ mw_click: id });
});
$("mwClear").addEventListener("click", () => send({ mw_clear: true }));
