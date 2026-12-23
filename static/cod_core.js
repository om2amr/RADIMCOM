// ---------- COMPOSITE DECODER: the frame of the decoder pages (cod_core.js, cod_core.css) ----------
// A page of a decoder is the decoder's own card of the DECODERS tab (the same window: its views, map, filter), moved
// into the COMPOSITE DECODER while the page is shown and fed with the data of all sources; above it the SOURCES: each
// one can be left out of the data (the decoder itself is not touched) and its statistics. Leaving the page puts the
// card back and loads the data of the VFO again. A decoder comes in with codHost({...}), see cod_air.js:
//   key, cat, title, note   the page in the tree (cat: ham, air, sea, wx, util)
//   card                    id of the card in index.html
//   enter(card) / leave()   add / take away what only this page has (a SOURCE column), leave() also reloads the VFO data
//   async feed(off)         read all sources, put the data of those not in `off` into the card, draw it and return
//                           [{ id, label, short, kind: "vfo" | "remote", on, keys: Set, msgs, last, signal, extra }]
// Loaded after cod.js and app.js. Nothing runs while no page is shown.

const COD_POLL_MS = 3000;

/** The SOURCES block: chips to leave a source out and a table of their statistics. onToggle(id). */
function codSourcesBlock(key, onToggle) {
  const esc = (s) => escHtml(String(s ?? ""));
  const el = document.createElement("div");
  el.className = "sdg-b k-dec cod-srcblock";
  el.innerHTML = `<b>SOURCES</b><div class="cod-src-line"><div class="cod-ism-chips"></div>
    <button class="key small cod-src-stats" title="Statistics of the sources">STATS</button></div>
    <div class="cod-src-table"><table class="cod-st"><colgroup><col style="width:24%"><col><col><col><col><col><col><col><col style="width:16%"></colgroup>
    <thead><tr><th>Source</th><th title="Running or not">State</th><th title="Objects (aircraft, sondes, devices) it has now">Objects</th>
    <th title="Objects no other source has">Only here</th><th title="Part of all objects of all sources that it has">Share</th>
    <th title="Messages / frames received by the decoder">Messages</th><th title="Messages per minute, over the last minute of this page">per min</th>
    <th title="Time since its newest object">Last</th><th title="Signal, decoder load">Info</th></tr></thead><tbody></tbody></table></div>`;
  let open = recall(`cod_${key}_stats`) === "1";
  const hist = new Map();                       // id -> [[time, messages], …] of the last minute
  const table = el.querySelector(".cod-src-table"), btn = el.querySelector(".cod-src-stats");
  const show = () => { table.hidden = !open; btn.classList.toggle("on", open); };
  show();
  btn.addEventListener("click", () => { open = !open; store(`cod_${key}_stats`, open ? "1" : "0"); show(); });
  el.querySelector(".cod-ism-chips").addEventListener("click", (e) => { const b = e.target.closest("[data-src]"); if (b) onToggle(b.dataset.src); else if (e.target.closest("[data-share]")) codShareToggle(key); });

  el.update = (list, off) => {
    // only the sources whose decoder is switched on (one left out by its chip stays: its decoder runs)
    const all = list.filter((s) => s.on).sort((a, b) => (a.kind === b.kind ? a.label.localeCompare(b.label, undefined, { numeric: true }) : a.kind === "vfo" ? -1 : 1));
    el.querySelector(".cod-ism-chips").innerHTML = all.map((s) =>
      `<button class="ism-chip cod-chip ${s.kind}${off.has(s.id) ? "" : " on"}${s.on ? " run" : ""}" data-src="${esc(s.id)}" ` +
      `title="${esc(`${s.label}: ${s.on ? "running" : "not running"} · click: show / hide its data (the decoder is not touched)`)}"><i></i>${esc(s.label)} <b>${s.keys.size}</b></button>`).join("")
      || '<span class="muted">No decoder is on.</span>';
    if (window.codShareChip) el.querySelector(".cod-ism-chips").insertAdjacentHTML("beforeend", codShareChip(key));   // the sharing network, last
    const count = new Map();
    for (const s of all) for (const k of s.keys) count.set(k, (count.get(k) || 0) + 1);
    const now = Date.now() / 1000;
    el.querySelector("tbody").innerHTML = all.map((s) => {
      const h = hist.get(s.id) || [];
      if (s.msgs != null) {
        if (h.length && s.msgs < h[h.length - 1][1]) h.length = 0;            // the decoder was cleared or restarted
        h.push([now, s.msgs]);
        while (h.length > 1 && now - h[0][0] > 60) h.shift();
        hist.set(s.id, h);
      }
      const rate = h.length > 1 && h[h.length - 1][0] - h[0][0] >= 5 ? (h[h.length - 1][1] - h[0][1]) * 60 / (h[h.length - 1][0] - h[0][0]) : null;
      const only = [...s.keys].filter((k) => count.get(k) === 1).length;
      const cells = [s.label, s.on ? "running" : "off", s.keys.size, only, count.size ? `${Math.round(100 * s.keys.size / count.size)} %` : "–",
        s.msgs != null ? s.msgs.toLocaleString("en-US") : "–", rate == null ? "–" : Math.round(rate),
        s.last ? codAge(s.last) : "–", [s.signal, s.extra].filter(Boolean).join(" · ") || "–"];
      return `<tr class="${off.has(s.id) ? "off" : ""}">${cells.map((v) => `<td title="${esc(v)}">${esc(v)}</td>`).join("")}</tr>`;
    }).join("");
  };
  return el;
}

const codAge = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`; };
const codVfoList = () => (typeof vfos !== "undefined" && vfos.length ? vfos.filter((v) => v.online) : [{ name: "", base: vbase }]);
const codVfoSrc = (v, on) => ({ id: "vfo:" + v.name, label: v.name ? `VFO ${v.name}` : "VFO", short: v.name || "VFO", kind: "vfo", on, keys: new Set(), msgs: null, last: 0 });
/** The tags of the SOURCE column. */
const codTags = (list) => (list || []).filter((s, i, a) => a.findIndex((o) => o.kind === s.kind && o.short === s.short) === i).map(   // one tag a member, also with two of their stations
  (s) => `<span class="cod-src ${s.kind}">${escHtml(s.short)}</span>`).join(" ");

/** A message list of a decoder page: the same message from more sources is one row, its SOURCE cell gets all their tags.
 *  seen: Map of the page; key: what makes two messages the same; t: its time; win: how far apart (s) two sources may
 *  report it; add(): puts a new row at the top of the list and returns it (the SOURCE cell is put in front here). */
function codMergeRow(seen, key, t, src, win, add) {
  let list = seen.get(key);
  if (!list) {
    seen.set(key, list = []);
    if (seen.size > 6000) seen.delete(seen.keys().next().value);
  }
  if (list.some((o) => o.at.has(src.id) && Math.abs(o.at.get(src.id) - t) < 1)) return;   // the same one again (next poll)
  let o = list.find((x) => !x.at.has(src.id) && Math.abs(x.t - t) <= win);
  if (!o) {
    const row = add(), td = document.createElement("td");
    td.className = "cod-col";
    row.prepend(td);
    list.push(o = { t, td, at: new Map(), srcs: [] });
    if (list.length > 100) list.shift();
  }
  o.at.set(src.id, t);
  o.srcs.push(src);
  o.srcs.sort((x, y) => x.short.localeCompare(y.short));      // the same order in every row
  o.td.innerHTML = codTags(o.srcs);
  o.td.title = o.srcs.map((x) => x.label).join("\n");
}

/** A decoder page made of its own card. */
function codHost(cfg) {
  const off = new Set();
  const save = `cod_${cfg.key}_off`;
  try { for (const id of JSON.parse(recall(save) || "[]")) off.add(id); } catch { /* an old value */ }
  const S = { timer: null, busy: false, again: false, shown: false, mark: null, sources: [], block: null, watch: null };

  // the sources left out changed in the map settings (cod_map.js), here or in another window
  function reload() {
    off.clear();
    try { for (const id of JSON.parse(recall(save) || "[]")) off.add(id); } catch { /* an old value */ }
    if (S.block) S.block.update(S.sources, off);
    if (S.shown) tick();
  }
  (window.codOffReload ||= {})[cfg.key] = reload;
  window.addEventListener("storage", (e) => { if (e.key === save) reload(); });

  async function tick() {
    if (S.busy) { S.again = true; return; }
    S.busy = true;
    try {
      do {
        S.again = false;
        const list = await cfg.feed(off, () => S.shown);
        if (!S.shown) return;
        S.sources = list;
        S.block.update(list, off);
        codRefresh();
      } while (S.again && S.shown);
    } finally { S.busy = false; }
  }

  const page = {
    key: cfg.key, cat: cfg.cat, title: cfg.title, note: cfg.note,
    html: () => '<div class="cod-host"></div>',
    opened(box) {
      const host = box.firstElementChild, card = $(cfg.card);
      if (!S.block) {
        S.block = codSourcesBlock(cfg.key, (id) => {
          if (off.has(id)) off.delete(id); else off.add(id);
          store(save, JSON.stringify([...off]));
          S.block.update(S.sources, off);
          tick();
          if (window.codMapChanged) codMapChanged();
        });
        host.append(S.block);
      }
      S.shown = true;
      S.mark = document.createComment(cfg.card);        // where the card belongs in DECODERS
      card.before(S.mark);
      host.append(card);
      const keep = () => { if (card.hidden) card.hidden = false; if (card.classList.contains("off-page")) card.classList.remove("off-page"); };   // only a real change: an unchanged one would call keep() again, for ever
      keep();
      S.watch = new MutationObserver(keep);             // a VFO switch hides it by the state of that VFO
      S.watch.observe(card, { attributes: true, attributeFilter: ["hidden", "class"] });
      cfg.enter(card);
      if (window.codMapSync) codMapSync();            // MAP: the COMPOSITE map in the card (cod_map.js)
      tick();
      S.timer = setInterval(tick, COD_POLL_MS);
    },
    closed() {
      S.shown = false;
      clearInterval(S.timer);
      S.timer = null;
      S.watch.disconnect();
      if (window.codMapSync) codMapSync(true);
      const card = $(cfg.card);
      codColsReset(card);                              // DECODERS keeps its own column widths
      S.mark.replaceWith(card);
      cfg.leave(card);
    },
    state() {
      const n = S.sources.filter((s) => s.on).length;
      return { run: n > 0, tip: n ? `${n} decoder${n === 1 ? "" : "s"} running` : "no decoder running" };
    },
  };
  const i = COD_PAGES.findIndex((p) => p.key === cfg.key);       // in the place of a placeholder of cod.js
  if (i >= 0) COD_PAGES.splice(i, 1, page); else COD_PAGES.push(page);
  return { off, shown: () => S.shown };
}

// ----- column widths of every table of the COMPOSITE DECODER: drag the right edge of a header, double click = default -----
// Works on any table with a header inside #codPane (the pages of today and later ones), nothing to add per decoder.
// The widths are kept per page and table in localStorage. A card that goes back to DECODERS gets its own widths back.
(() => {
  const EDGE = 6, MIN = 34, LAST_MIN = 90;
  let drag = null;
  const headCells = (t) => [...t.tHead.rows[0].cells];
  const key = (t) => `cod_cols_${t.closest("[data-cod-page]")?.dataset.codPage}_${t.className.replace(/ ?cod-sized/, "")}_${headCells(t).length}`;
  const usable = (t) => t && t.tHead && t.tHead.rows.length && t.offsetWidth > 0;
  function cols(t) {                                  // one <col> per header cell, made where the table has none
    let g = t.querySelector(":scope > colgroup");
    if (!g) { g = document.createElement("colgroup"); g.dataset.codMade = "1"; t.prepend(g); }
    while (g.children.length < headCells(t).length) { const c = document.createElement("col"); c.dataset.codMade = "1"; g.append(c); }
    return [...g.children];
  }
  function set(t, widths) {
    cols(t).forEach((c, i) => {
      if (!("codWas" in c.dataset)) c.dataset.codWas = c.style.width;
      c.style.width = widths[i] ? `${widths[i]}px` : "";
    });
    t.classList.add("cod-sized");
    t.style.width = `${widths.reduce((a, b) => a + b, 0)}px`;
  }
  function reset(t) {
    for (const c of t.querySelectorAll(":scope > colgroup > col")) {
      if (c.dataset.codMade) c.remove(); else if ("codWas" in c.dataset) c.style.width = c.dataset.codWas;
      delete c.dataset.codWas;
    }
    t.querySelector(":scope > colgroup[data-cod-made]")?.remove();
    t.classList.remove("cod-sized");
    t.style.width = "";
  }
  /** The kept widths on every table that is shown now and doesn't have them yet. */
  function apply(root) {
    for (const t of root.querySelectorAll("table")) {
      if (!usable(t) || t.classList.contains("cod-sized")) continue;
      try {
        const w = JSON.parse(recall(key(t)) || "null");
        if (Array.isArray(w) && w.length === headCells(t).length) set(t, w);
      } catch { /* an old value */ }
    }
  }
  window.codColsReset = (root) => root.querySelectorAll("table.cod-sized").forEach(reset);

  const atEdge = (e) => {
    const th = e.target.closest?.("#codPane thead th");
    if (!th) return null;
    const r = th.getBoundingClientRect(), k = r.width / th.offsetWidth || 1;          // the page is scaled
    if (e.clientX > r.right - EDGE * k) return { th, k };
    if (e.clientX < r.left + EDGE * k && th.previousElementSibling) return { th: th.previousElementSibling, k };
    return null;
  };
  document.addEventListener("pointerdown", (e) => {
    const hit = e.button === 0 && atEdge(e);
    if (!hit) return;
    e.preventDefault(); e.stopPropagation();
    const t = hit.th.closest("table"), widths = headCells(t).map((c) => c.offsetWidth);
    set(t, widths);
    drag = { t, i: hit.th.cellIndex, x: e.clientX, k: hit.k, w: widths[hit.th.cellIndex], widths, last: widths[widths.length - 1] };
  }, true);
  document.addEventListener("pointermove", (e) => {
    if (drag) {
      drag.widths[drag.i] = Math.max(MIN, Math.round(drag.w + (e.clientX - drag.x) / drag.k));
      const end = drag.widths.length - 1;            // the last column takes up the difference while it can
      if (drag.i !== end) drag.widths[end] = Math.max(Math.min(LAST_MIN, drag.last), drag.last - (drag.widths[drag.i] - drag.w));
      set(drag.t, drag.widths);
      return;
    }
    const th = e.target.closest?.("#codPane thead th");
    if (th) th.style.cursor = atEdge(e) ? "col-resize" : "";
    const td = e.target.closest?.("#codPane td");       // a cut cell shows all of it
    if (td && !td.title && td.scrollWidth > td.clientWidth) td.title = td.textContent;
  }, true);
  let dragged = 0;
  document.addEventListener("pointerup", () => {
    if (!drag) return;
    store(key(drag.t), JSON.stringify(drag.widths));
    drag = null; dragged = Date.now();
  }, true);
  document.addEventListener("click", (e) => {          // the end of a drag must not sort the table
    if (e.target.closest?.("#codPane thead") && (Date.now() - dragged < 300 || atEdge(e))) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  document.addEventListener("dblclick", (e) => {
    const hit = atEdge(e);
    if (!hit) return;
    e.preventDefault(); e.stopPropagation();
    const t = hit.th.closest("table");
    store(key(t), "null");
    reset(t);
  }, true);
  setInterval(() => { const p = document.getElementById("codPane"); if (p && !p.hidden && !drag) apply(p); }, 700);
})();
