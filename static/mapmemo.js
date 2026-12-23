// ===== Map memory: 10 stored map setups (vector maps, base map, A/D map, ADS-B range, station, weather, own layers,
// the look of aircraft / radiosondes / ships) =====
// The Maps bar under the COMPOSITE map (under Tracks and Tracker): one key per memory recalls it (grey = empty),
// "Save actual" stores the setup shown now into a memory chosen in a small window (asks before overwriting).
// Kept in this browser (like the map settings), the same in all its tabs and windows. Loaded before app.js;
// app.js registers the bar (COM_BARS) and calls mapMemoBarHtml() / mapMemoClick().

const MAP_MEMO_KEY = "mapMemos", MAP_MEMO_N = 10;
// the keys of the map settings a memory holds (the rest stays as it is: the tracks, Sources / Sharing, STCA, the list
// beside the map); a memory stored before a key was added here leaves that setting as it is when recalled
const MAP_MEMO_OPT = new RegExp("^(base|baseColor|baseUrl|dark|sea|stIcon|cSt|ad|adMax|adUnit|adFine|adOpa|adFineOpa|cAd|cAdFine|rng|[cofp]Rng\\d+" +
  "|precip|span|opa|cld|cldOpa|lay" +   // the weather and the own layers
  // the look of the aircraft, radiosondes (s_) and ships (w_): symbol, label, trails, vector, colours, no position /
  // hide; a memory can be a whole design (ATC radar) (…Shr: the same for the objects from Sharing)
  "|sym|symSel|symRem|symShr|symCm|([sw]_)?((icon|font|lbl|bg|trails|pred|noUnits|lblShow|lblNote|stale|cStale|drop|cIcon|cText|cTrail|cTrailDn|cPred)(Sel|Rem|Shr|Cm)?|lblTok|lblLine)" +
  "|s_c(Up|Down|Land|Burst))$");   // the landing prediction of the radiosondes

// a ready design: memory 4 "ATC radar" (as a radar display of air traffic control: dark plain background, range rings
// in NM, small square targets with radar echoes behind and a 1 min speed vector, a label without background:
// callsign ▲▼ / FL speed / type). Put once, only into an empty memory (4, else the first empty one).
const MAP_MEMO_ATC = {
  name: "ATC radar",
  o: {
    base: "solid", baseColor: "#17232b", dark: true, sea: false, rng: false,
    ad: true, adMax: 150, adUnit: "nm", adOpa: 0.2, cAd: "#4a6676", adFine: false,
    sym: "box", icon: 0.75, iconSel: 1, font: 1, fontSel: 1.2, bg: 0, bgSel: 0.3, noUnits: true, noUnitsSel: true,
    lbl: ["name", "alt", "spd", "type"], lblSel: ["name", "alt", "spd", "type", "vs", "sq", "reg", "ad"],
    lblTok: ["name", "|", "alt", "spd", "|", "type", "vs", "sq", "|", "reg", "|", "ad"],
    trails: "e1", trailsSel: "e2", pred: 1, predSel: 2,   // history: radar echoes (one per antenna turn), as ATC has
    // the targets cyan (not lost among the grey map and its waypoints), the label light, the selected one yellow
    cIcon: "#5ce8ff", cText: "#d4e4ec", cTrail: "#3fc4e0", cTrailDn: "#3fc4e0", cPred: "#5ce8ff",
    cIconSel: "#ffd84a", cTextSel: "#ffd84a", cTrailSel: "#c9a63a", cPredSel: "#ffd84a",
    // the aircraft from adsb.fi (Sharing) look the same as our own
    symShr: "box", iconShr: 0.75, fontShr: 1, bgShr: 0, noUnitsShr: true, lblShr: ["name", "alt", "spd", "type"],
    trailsShr: "e1", predShr: 1, cIconShr: "#5ce8ff", cTextShr: "#d4e4ec", cTrailShr: "#3fc4e0", cTrailDnShr: "#3fc4e0",
    cPredShr: "#5ce8ff",
  },
  // the vector maps: only the colours of these parts changed (the rest of the vector maps, names on, as they are):
  // the waypoints and reporting points (symbol and name) in a light blue: seen, but not louder than the traffic
  vmStyle: Object.fromEntries(["wpt.enroute", "wpt.terminal", "point.RP", "point.RP_OPT"].map((k) => [k, { fc: "#99c8ff", lc: "#99c8ff" }])),
};
// once per version of the design (MAP_MEMO_ATC_V): a memory still named "ATC radar" (ours) gets the new one
const MAP_MEMO_ATC_V = "6";
(function mapMemoSeedAtc() {
  try {
    const had = localStorage.getItem("mapMemoAtcSeed");
    if (had && had.split(":")[1] === MAP_MEMO_ATC_V) return;
    let v = JSON.parse(localStorage.getItem(MAP_MEMO_KEY) || "null");
    v = Array.isArray(v) ? v : [];
    const free = (i) => !(v[i] && typeof v[i] === "object" && v[i].o);
    const ours = v.findIndex((m) => m && m.name === MAP_MEMO_ATC.name);
    let i = ours >= 0 ? ours : had ? -1 : free(3) ? 3 : -1;   // already put once and deleted / renamed: not again
    for (let j = 0; !had && i < 0 && j < MAP_MEMO_N; j++) if (free(j)) i = j;
    if (i >= 0) {
      while (v.length < MAP_MEMO_N) v.push(null);
      v[i] = { ...JSON.parse(JSON.stringify(MAP_MEMO_ATC)), at: Date.now() };
      localStorage.setItem(MAP_MEMO_KEY, JSON.stringify(v));
    }
    localStorage.setItem("mapMemoAtcSeed", `${i >= 0 ? i + 1 : "none"}:${MAP_MEMO_ATC_V}`);
  } catch { /* no storage */ }
})();

/** The memories: an array of MAP_MEMO_N, each null (empty) or {name, at, o: {map settings}, vm: {vector maps}}. */
function mapMemos() {
  let v = null;
  try { v = JSON.parse(localStorage.getItem(MAP_MEMO_KEY) || "null"); } catch { v = null; }
  return Array.from({ length: MAP_MEMO_N }, (_, i) => (Array.isArray(v) && v[i] && typeof v[i] === "object" && v[i].o ? v[i] : null));
}
const mapMemoName = (m, i) => (m && m.name) || `MapMemo ${i + 1}`;

/** The setup shown now. */
function mapMemoTake() {
  const o = Object.fromEntries(Object.entries(mapOpts).filter(([k]) => MAP_MEMO_OPT.test(k)));
  const v = vmOpt(), vm = { on: !!v.on, ...Object.fromEntries(VM_VIEW_KEYS.map((k) => [k, v[k]])) };
  return { o, vm: JSON.parse(JSON.stringify(vm)) };
}

function mapMemoSave(i, name) {
  const list = mapMemos();
  list[i] = { name: String(name || "").trim().slice(0, 30) || `MapMemo ${i + 1}`, at: Date.now(), ...mapMemoTake() };
  try { localStorage.setItem(MAP_MEMO_KEY, JSON.stringify(list)); } catch { /* no storage */ }
}

/** Recalls memory i: the map settings in this browser, the vector maps view on the server (all windows follow). */
function mapMemoRecall(i) {
  const m = mapMemos()[i];
  if (!m) return;
  const o = Object.fromEntries(Object.entries(mapRemFill(m.o || {})).filter(([k]) => MAP_MEMO_OPT.test(k)));
  if (Object.keys(o).length) mapOptsSet(o);
  if (m.vm) vmSet({ ...Object.fromEntries(VM_VIEW_KEYS.filter((k) => k in m.vm).map((k) => [k, m.vm[k]])), on: m.vm.on !== false });
  if (m.vmStyle && typeof m.vmStyle === "object") {   // a design (ATC radar): only some parts of the vector maps restyled
    const style = { ...(vmOpt().style || {}) };
    for (const [k, v] of Object.entries(m.vmStyle)) if (/^[\w.-]{1,80}$/.test(k) && v && typeof v === "object") style[k] = { ...(style[k] || {}), ...v };
    vmSet({ style });
  }
  if (typeof vmRefillAll === "function") vmRefillAll();   // an open settings window shows it
}

/** The keys of the Maps bar. */
function mapMemoBarHtml() {
  return mapMemos().map((m, i) => `<button type="button" data-tb="mm" data-mm="${i}"${m ? "" : " disabled"} ` +
    `title="${m ? `Recall ${escHtml(mapMemoName(m, i))} (stored ${new Date(m.at || 0).toLocaleString()}); right click: rename / delete` : "Empty: Save actual stores the maps shown now"}">${escHtml(mapMemoName(m, i))}</button>`).join("") +
    `<button type="button" data-tb="mminfo" class="mm-info${vmInfoOn() ? " on" : ""}" title="The info of a point or area of the vector maps under the mouse (on / off)">Map info ${vmInfoOn() ? "ON" : "OFF"}</button>` +
    `<button type="button" data-tb="mmedit" class="mm-edit${vmEditOn() ? " on" : ""}" title="The right click card of a point or area of the vector maps: own name, note, hide (on / off)">Map edit ${vmEditOn() ? "ON" : "OFF"}</button>` +
    `<button type="button" data-tb="mmsave" title="Store the maps shown now (vector maps, base map, A/D map, ADS-B range) into a memory">Save actual</button>` +
    `<button type="button" data-tb="mmexp" title="Save chosen memories into a .json file">Export</button>` +
    `<button type="button" data-tb="mmimp" title="Load memories from a .json file (Export) into chosen memories">Import</button>`;
}

/** A key of the Maps bar pressed (from the click handler of the bars in app.js). */
function mapMemoClick(b) {
  if (b.dataset.tb === "mm") { mapMemoRecall(+b.dataset.mm); return; }
  if (b.dataset.tb === "mmsave") mapMemoDialog(b);
  else if (b.dataset.tb === "mmexp") mapMemoExport(b);
  else if (b.dataset.tb === "mminfo") { vmInfoSet(!vmInfoOn()); mapMemoRedraw(); }
  else if (b.dataset.tb === "mmedit") { vmEditSet(!vmEditOn()); mapMemoRedraw(); }
  else if (b.dataset.tb === "mmimp") mapMemoImportPick(b);
}

/** A small window over the map above the bars (one at a time; the same key again closes it). */
function mapMemoWin(btn, kind, html) {
  const wrap = btn.closest(".com-bars"), box = wrap && wrap.parentElement;
  if (!box) return null;
  const had = box.querySelector(":scope > .mm-dlg");
  if (had) { had.remove(); if (had.dataset.kind === kind) return null; }
  const dlg = document.createElement("div");
  dlg.className = "mm-dlg";
  dlg.dataset.kind = kind;
  dlg.innerHTML = html;
  box.appendChild(dlg);
  dlg.style.bottom = `${wrap.offsetHeight + 6}px`;
  L.DomEvent.disableClickPropagation(dlg);
  L.DomEvent.disableScrollPropagation(dlg);
  dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") dlg.remove(); });
  return dlg;
}
const mapMemoRedraw = () => { if (typeof renderComTbar === "function" && comMap) { if (comMap._bars) comMap._bars._html = ""; renderComTbar(); } };

/** Export: the used memories with a checkbox each (all checked); Export saves them as mapmemo.json. */
function mapMemoExport(btn) {
  const list = mapMemos(), used = list.map((m, i) => [m, i]).filter(([m]) => m);
  const dlg = mapMemoWin(btn, "exp", `<div class="mm-dlg-h">Export <button type="button" class="mm-x" data-mmd="x" title="Close">✕</button></div>` +
    (used.length ? `<div class="mm-dlg-list">${used.map(([m, i]) => `<label><span><input type="checkbox" data-mmi="${i}" checked> ${i + 1}: ${escHtml(mapMemoName(m, i))}</span></label>`).join("")}</div>` +
      `<div class="mm-dlg-act"><button type="button" data-mmd="all">All / none</button><button type="button" data-mmd="ok">Export</button><button type="button" data-mmd="x">Cancel</button></div>`
      : `<p class="mm-dlg-note">No memory stored yet.</p>`));
  if (!dlg) return;
  dlg.addEventListener("click", (e) => {
    e.stopPropagation();
    const a = e.target.closest("button[data-mmd]");
    if (!a) return;
    const boxes = [...dlg.querySelectorAll("input[data-mmi]")];
    if (a.dataset.mmd === "x") dlg.remove();
    else if (a.dataset.mmd === "all") { const on = !boxes.every((x) => x.checked); boxes.forEach((x) => { x.checked = on; }); }
    else if (a.dataset.mmd === "ok") {
      const memos = boxes.filter((x) => x.checked).map((x) => ({ slot: +x.dataset.mmi + 1, ...list[+x.dataset.mmi] }));
      if (!memos.length) return;
      const blob = new Blob([JSON.stringify({ radimcom: "mapmemo", version: 1, exported: new Date().toISOString(), memos }, null, 1)], { type: "application/json" });
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url;
      link.download = `mapmemo_${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      dlg.remove();
    }
  });
}

/** Import: a .json file of Export is chosen, then each of its memories gets a checkbox and the memory it goes into. */
function mapMemoImportPick(btn) {
  const inp = document.createElement("input");
  inp.type = "file";
  inp.accept = ".json,application/json";
  inp.addEventListener("change", () => {
    const f = inp.files && inp.files[0];
    if (!f) return;
    f.text().then((t) => {
      let d = null;
      try { d = JSON.parse(t); } catch { d = null; }
      const memos = d && Array.isArray(d.memos) ? d.memos.filter((m) => m && typeof m === "object" && m.o && typeof m.o === "object") : [];
      mapMemoImport(btn, memos, f.name);
    });
  });
  inp.click();
}
function mapMemoImport(btn, memos, fname) {
  const list = mapMemos();
  const target = (j) => `<select data-mmt="${j}">${list.map((m, i) => `<option value="${i}"${i === Math.min(MAP_MEMO_N, Math.max(1, +memos[j].slot || j + 1)) - 1 ? " selected" : ""}>` +
    `→ ${i + 1}: ${escHtml(m ? mapMemoName(m, i) : "(empty)")}</option>`).join("")}</select>`;
  const dlg = mapMemoWin(btn, "imp", `<div class="mm-dlg-h">Import <small>${escHtml(fname)}</small> <button type="button" class="mm-x" data-mmd="x" title="Close">✕</button></div>` +
    (memos.length ? `<div class="mm-dlg-list">${memos.map((m, j) => `<label><span><input type="checkbox" data-mmj="${j}" checked> ${escHtml(String(m.name || `MapMemo ${j + 1}`).slice(0, 30))}</span>${target(j)}</label>`).join("")}</div>` +
      `<div class="mm-dlg-ask" hidden></div>` +
      `<div class="mm-dlg-act"><button type="button" data-mmd="ok">Import</button><button type="button" data-mmd="x">Cancel</button></div>`
      : `<p class="mm-dlg-note">No map memory in this file.</p>`));
  if (!dlg) return;
  const ask = dlg.querySelector(".mm-dlg-ask"), act = dlg.querySelector(".mm-dlg-act");
  const chosen = () => [...dlg.querySelectorAll("input[data-mmj]")].filter((x) => x.checked).map((x) => [+x.dataset.mmj, +dlg.querySelector(`select[data-mmt="${x.dataset.mmj}"]`).value]);
  const write = () => {
    const cur = mapMemos();
    for (const [j, i] of chosen()) {
      const m = memos[j];
      cur[i] = { name: String(m.name || "").trim().slice(0, 30) || `MapMemo ${i + 1}`, at: +m.at || Date.now(),
        o: Object.fromEntries(Object.entries(m.o).filter(([k]) => MAP_MEMO_OPT.test(k))), vm: m.vm && typeof m.vm === "object" ? m.vm : null };
    }
    try { localStorage.setItem(MAP_MEMO_KEY, JSON.stringify(cur)); } catch { /* no storage */ }
    dlg.remove();
    mapMemoRedraw();
  };
  dlg.addEventListener("change", () => { if (ask) { ask.hidden = true; act.hidden = false; } });
  dlg.addEventListener("click", (e) => {
    e.stopPropagation();
    const a = e.target.closest("button[data-mmd]");
    if (!a) return;
    const k = a.dataset.mmd;
    if (k === "x") { dlg.remove(); return; }
    if (k === "no") { ask.hidden = true; act.hidden = false; return; }
    if (k === "yes") { write(); return; }
    if (k !== "ok") return;
    const c = chosen(), into = c.map(([, i]) => i);
    if (!c.length) return;
    if (new Set(into).size < into.length) { ask.innerHTML = "Two memories go into the same place: choose another."; ask.hidden = false; return; }
    const used = into.filter((i) => mapMemos()[i]);
    if (!used.length) { write(); return; }
    ask.innerHTML = `Overwrite ${used.map((i) => escHtml(mapMemoName(mapMemos()[i], i))).join(", ")}? <button type="button" data-mmd="yes">Overwrite</button><button type="button" data-mmd="no">No</button>`;
    ask.hidden = false;
    act.hidden = true;
  });
}

/** The small "Save actual" window: which memory, its name; an empty one is written at once, a used one asks first. */
function mapMemoDialog(btn) {
  const wrap = btn.closest(".com-bars"), box = wrap && wrap.parentElement;   // over the map (not in the bars: they are drawn again)
  if (!box) return;
  let dlg = box.querySelector(":scope > .mm-dlg");
  if (dlg) { dlg.remove(); return; }
  const list = mapMemos(), first = Math.max(0, list.findIndex((m) => !m));
  dlg = document.createElement("div");
  dlg.className = "mm-dlg";
  dlg.innerHTML = `<div class="mm-dlg-h">Save actual <button type="button" class="mm-x" data-mmd="x" title="Close">✕</button></div>` +
    `<label>Memory <select data-mmd="i">${list.map((m, i) => `<option value="${i}"${i === first ? " selected" : ""}>${i + 1}: ${escHtml(m ? mapMemoName(m, i) : "(empty)")}</option>`).join("")}</select></label>` +
    `<label>Name <input type="text" data-mmd="name" maxlength="30" value="${escHtml(mapMemoName(list[first], first))}"></label>` +
    `<div class="mm-dlg-ask" hidden></div>` +
    `<div class="mm-dlg-act"><button type="button" data-mmd="ok">OK</button><button type="button" data-mmd="x">Cancel</button></div>`;
  box.appendChild(dlg);
  dlg.style.bottom = `${wrap.offsetHeight + 6}px`;
  L.DomEvent.disableClickPropagation(dlg);
  L.DomEvent.disableScrollPropagation(dlg);
  const sel = dlg.querySelector('[data-mmd="i"]'), name = dlg.querySelector('[data-mmd="name"]'), ask = dlg.querySelector(".mm-dlg-ask");
  const act = dlg.querySelector(".mm-dlg-act");
  const done = () => { dlg.remove(); if (typeof renderComTbar === "function") { if (comMap && comMap._bars) comMap._bars._html = ""; renderComTbar(); } };
  sel.addEventListener("change", () => { const i = +sel.value; name.value = mapMemoName(mapMemos()[i], i); ask.hidden = true; act.hidden = false; });
  const ok = () => {
    const i = +sel.value, m = mapMemos()[i];
    if (!m) { mapMemoSave(i, name.value); done(); return; }
    ask.innerHTML = `Overwrite ${escHtml(mapMemoName(m, i))}? <button type="button" data-mmd="yes">Overwrite</button><button type="button" data-mmd="no">No</button>`;
    ask.hidden = false;
    act.hidden = true;
  };
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); ok(); } else if (e.key === "Escape") dlg.remove(); });
  dlg.addEventListener("click", (e) => {
    e.stopPropagation();
    const a = e.target.closest("[data-mmd]");
    if (!a || a.tagName !== "BUTTON") return;
    const k = a.dataset.mmd;
    if (k === "x") dlg.remove();
    else if (k === "ok") ok();
    else if (k === "yes") { mapMemoSave(+sel.value, name.value); done(); }
    else if (k === "no") { ask.hidden = true; act.hidden = false; }
  });
  name.focus();
  name.select();
}

/** Right click on a used memory key: a small window to rename the memory or delete it (asked first; an emptied memory
 *  gets its default name back). */
function mapMemoDelete(btn, ev) {
  const i = +btn.dataset.mm, m = mapMemos()[i];
  if (!m) return;
  const dlg = mapMemoWin(btn, `mem${i}`, `<div class="mm-dlg-h">Memory ${i + 1} <button type="button" class="mm-x" data-mmd="x" title="Close">✕</button></div>` +
    `<label>Name <input type="text" data-mmd="name" maxlength="30" value="${escHtml(mapMemoName(m, i))}"></label>` +
    `<div class="mm-dlg-ask" hidden></div>` +
    `<div class="mm-dlg-act"><button type="button" data-mmd="ren">Rename</button><button type="button" data-mmd="del">Delete</button><button type="button" data-mmd="x">Cancel</button></div>`);
  if (!dlg) return;
  const box = dlg.parentElement, br = box.getBoundingClientRect(), k = br.width / (box.offsetWidth || br.width) || 1;   // k: a scaled page
  const x = ((ev ? ev.clientX : btn.getBoundingClientRect().left) - br.left) / k;   // at the mouse, above the bars, inside the map
  dlg.style.left = `${Math.max(4, Math.min(box.offsetWidth - dlg.offsetWidth - 4, x - 20))}px`;
  const name = dlg.querySelector('[data-mmd="name"]'), ask = dlg.querySelector(".mm-dlg-ask"), act = dlg.querySelector(".mm-dlg-act");
  const store = (f) => {
    const list = mapMemos();
    list[i] = f(list[i]);
    try { localStorage.setItem(MAP_MEMO_KEY, JSON.stringify(list)); } catch { /* no storage */ }
    dlg.remove();
    mapMemoRedraw();
  };
  const rename = () => store((x) => (x ? { ...x, name: name.value.trim().slice(0, 30) || `MapMemo ${i + 1}` } : x));
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); rename(); } });
  dlg.addEventListener("click", (e) => {
    e.stopPropagation();
    const a = e.target.closest("button[data-mmd]");
    if (!a) return;
    const k = a.dataset.mmd;
    if (k === "x") dlg.remove();
    else if (k === "ren") rename();
    else if (k === "del") {   // asked first: it cannot be undone
      ask.innerHTML = `Delete ${escHtml(mapMemoName(m, i))}? <button type="button" data-mmd="yes">Delete</button><button type="button" data-mmd="no">No</button>`;
      ask.hidden = false;
      act.hidden = true;
    } else if (k === "yes") store(() => null);
    else if (k === "no") { ask.hidden = true; act.hidden = false; }
  });
  name.focus();
  name.select();
}
// capture: the bars stop the right click from reaching the map (and the page) in the bubble phase
document.addEventListener("contextmenu", (e) => {
  const b = e.target.closest && e.target.closest('.com-bars button[data-tb="mm"]');
  if (!b) return;
  e.preventDefault();
  mapMemoDelete(b, e);
}, true);

// another tab or window stored a memory: its keys show it
window.addEventListener("storage", (e) => {
  if ((e.key === MAP_MEMO_KEY || e.key === "vmMapInfo" || e.key === "vmMapEdit") && typeof renderComTbar === "function" && typeof comMap !== "undefined" && comMap) renderComTbar();
});
