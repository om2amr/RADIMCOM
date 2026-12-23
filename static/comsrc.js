// ---------- COMPOSITE map (also in the decoder pages): the Sources bar and the STATS window of the sources (comsrc.js) ----------
// The Sources bar (bottom left of the map, as Tracks / Tracker / Maps) is there in full screen and in a map window of its own,
// where the SOURCES of the settings window are not at hand: one key per VFO decoder / ADS-B receiver (a click switches it
// on / off on the map, as in the settings) and per sharing network, and the Stats key, which opens a window over the map.
// The STATS window: one row per source (objects, "only here", share of all objects, messages, messages per minute, the
// newest object) in a draggable window with an X. The objects come from the data the map has already; the message counters
// are asked from the decoders only while the window is open (every 5 s). Loaded after app.js; app.js calls
// comSrcBarHtml() / comSrcBarClick() from the bars of the map.

(() => {
  const BAR_NETS = [["shAfi", "air", "adsbfi"], ["shSh", "sonde", "sondehub"], ["shAis", "ship", "aisstream"]];

  // ----- the Sources bar -----
  const srcKey = (tb, k, on, src, text, title) => `<button type="button" data-tb="${tb}" data-k="${escHtml(k)}" class="com-src${on ? " on" : ""}" ` +
    `aria-pressed="${on}" title="${escHtml(title)}"><span class="map-opts-dot" style="--sc: ${(COM_SRC[src] || ["", "#fff"])[1]}"></span>${escHtml(text)}</button>`;
  window.comSrcBarHtml = () => {
    const keys = ['<button type="button" data-tb="src" data-k="*stats" class="com-stats-key" title="Statistics of the sources in a window over the map">Stats</button>'];
    if (comCat) keys.push(...codMapSrcKeys(srcKey));   // the sources of the decoder page (cod_map.js)
    else for (const [vfo, d] of comFeeds) for (const src of [...d.sources, ...(d.hist_sources || [])]) {
      const k = comKey(vfo, src), n = d.items.filter((i) => i.src === src).length, hist = !d.sources.includes(src);
      const where = vfo && vfo[0] !== "~" ? `VFO ${vfo} · ` : vfo.startsWith("~pi ") ? `${vfo.split(" ")[1]} · ` : "";
      const text = `${where}${(COM_SRC[src] || [src.toUpperCase()])[0]} (${n})${hist ? " · history" : ""}`;
      keys.push(srcKey("src", k, !comOff.has(k), src, text, hist ? `${text}: this decoder does not run now, positions of the last 6 hours` : `${text}: live + the last 6 hours`));
    }
    for (const [opt, cat, src] of BAR_NETS) if (comCatOk(cat))
      keys.push(srcKey("share", opt, !!mapOpts[opt], src, COM_SRC[src][0], `${COM_SRC[src][0]}: objects heard by other stations (Sharing)`));
    return keys.join("");
  };
  window.comSrcBarClick = (b) => {
    const k = b.dataset.k, on = !b.classList.contains("on");
    if (k === "*stats") { toggle(); return; }
    if (b.dataset.tb === "share") {
      mapOptsSet({ [k]: on });
      if (k === "shAis" && on) mapKeysGet();
      comShareLoad(true).then(() => { renderComMap(); if (comMap._optsSources) comMap._optsSources(true); });
    } else if (comCat) codMapSetSrc(k, on);
    else {
      if (on) comOff.delete(k); else comOff.add(k);
      comOffSave();
      renderComSrcs();
    }
    renderComMap();
  };

  // ----- the STATS window -----
  const EVERY_MS = 5000;
  const NETS = { shAfi: ["adsbfi", "air"], shSh: ["sondehub", "sonde"], shAis: ["aisstream", "ship"] };
  const KIND = { ais: "ship", sonde: "sonde" };        // the other sources hear aircraft
  let snap = new Map(), box = null, timer = null, busy = false;
  const msgHist = new Map();                           // source id -> [[t, messages]…] of the last minute

  // the feeds of the last read, before the switched-off sources of the decoder pages are taken out of them
  const filter = window.codMapFilter;
  window.codMapFilter = (feeds) => { snap = new Map(feeds); if (filter) filter(feeds); };

  const age = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`; };
  const offPages = () => {
    const off = new Set();
    for (const k of ["adsb", "ais", "sonde"]) {
      try { for (const id of JSON.parse(recall(`cod_${k}_off`) || "[]")) off.add(`${k} ${id}`); } catch { /* an old value */ }
    }
    return off;
  };

  /** One row per source: of each feed and decoder (each ADS-B receiver on its own), then the sharing networks. */
  function rows() {
    const out = new Map(), off = offPages();
    const row = (id, label, more) => {
      let r = out.get(id);
      if (!r) out.set(id, r = { id, label, state: "running", keys: new Set(), last: 0, msgs: null, info: "", ...more });
      return r;
    };
    for (const [key, d] of snap) {
      for (const src of [...d.sources, ...(d.hist_sources || [])]) {
        if (key === "~fr24") continue;
        const where = key.startsWith("~pi ") ? `${key.split(" ")[1]} · ${key.split(" ")[2]}` : key ? `VFO ${key}` : "VFO";
        const r = row(`${key} ${src}`, `${where} · ${(COM_SRC[src] || [src.toUpperCase()])[0]}`, { key, src, codId: d.codId || "vfo:" + key });
        if (!d.sources.includes(src)) r.state = "history";
        const page = src === "fr24" ? "adsb" : src;
        if (off.has(`${page} ${r.codId}`) || (!comCat && comOff.has(comKey(key, src)))) r.state = "hidden";
      }
      for (const i of d.items) {
        const r = key === "~fr24"
          ? row(`~fr24 ${i.rx}`, i.rx, { src: "fr24", rx: i.rx, state: off.has(`adsb rx:${i.rx}`) || (!comCat && comOff.has(comKey(key, "fr24"))) ? "hidden" : "running" })
          : out.get(`${key} ${i.src}`);
        if (!r) continue;
        r.keys.add(`${KIND[i.src] || "air"}:${i.src === "sonde" ? comSondeSn(i.id) : String(i.id).toUpperCase()}`);
        r.last = Math.max(r.last, i.t || 0);
      }
    }
    for (const [opt, [src, cat]] of Object.entries(NETS)) {
      if (!comCatOk(cat) || !mapOpts[opt]) continue;
      const r = row(src, COM_SRC[src][0], { src, info: "sharing" });
      for (const m of comMerged) {
        if (!m.srcs.includes(src)) continue;
        r.keys.add(`${cat}:${cat === "sonde" ? comSondeSn(m.sonde.serial) : String(cat === "air" ? m.air.hex || m.id : m.ship.mmsi).toUpperCase()}`);
        r.last = Math.max(r.last, m.t || 0);
      }
    }
    return [...out.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
  }

  /** The message counters of the decoders (only while the window is open). */
  async function counters(list) {
    const jobs = [], vfo = list.filter((r) => r.key && r.key[0] !== "~" && r.state !== "history");
    for (const r of vfo) {
      const v = vfos.find((x) => x.name === r.key), api = r.src;
      jobs.push(satFetch(`/api/${api}`, undefined, v ? v.base : vbase).then((d) => {
        r.msgs = d.count ?? d.ok ?? null;
        r.info = d.offset_hz != null ? `offset ${Math.round(d.offset_hz)} Hz` : d.bad ? `${d.bad} bad` : "";
      }).catch(() => {}));
    }
    if (list.some((r) => r.rx)) jobs.push(satFetch("/api/fr24?peek=1").then((d) => {
      for (const r of list) {
        const x = r.rx && d.receivers.find((y) => y.name === r.rx);
        if (!x) continue;
        r.msgs = x.count;
        r.info = x.rate ? `${x.rate} msg/s` : "";
        if (x.status !== "connected" && r.state === "running") r.state = "off";
      }
    }).catch(() => {}));
    if (list.some((r) => r.key && r.key.startsWith("~pi "))) jobs.push(satFetch("/api/rtltcp/servers").then((d) => {
      for (const s of d.servers || []) for (const g of s.status?.dongles || []) {
        for (const r of list) {
          if (r.codId !== `pi:${s.server}|${g.serial}`) continue;
          const a = g[r.src] || {};
          r.msgs = a.messages ?? null;
          r.info = a.cpu_pct != null ? `decoder CPU ${a.cpu_pct} %` : "";
        }
      }
    }).catch(() => {}));
    await Promise.all(jobs);
  }

  function draw(list) {
    const all = new Map(), now = Date.now() / 1000;
    for (const r of list) for (const k of r.keys) all.set(k, (all.get(k) || 0) + 1);
    box.querySelector("tbody").innerHTML = list.map((r) => {
      let rate = null;
      if (r.msgs != null) {
        const h = msgHist.get(r.id) || [];
        if (h.length && r.msgs < h[h.length - 1][1]) h.length = 0;       // the decoder was cleared or restarted
        h.push([now, r.msgs]);
        while (h.length > 1 && now - h[0][0] > 60) h.shift();
        msgHist.set(r.id, h);
        if (h.length > 1 && now - h[0][0] >= 4) rate = (r.msgs - h[0][1]) * 60 / (now - h[0][0]);
      }
      const only = [...r.keys].filter((k) => all.get(k) === 1).length;
      const cells = [r.label, r.state, r.keys.size, only, all.size ? `${Math.round(100 * r.keys.size / all.size)} %` : "–",
        r.msgs != null ? r.msgs.toLocaleString("en-US") : "–", rate == null ? "–" : Math.round(rate), r.last ? age(r.last) : "–", r.info || "–"];
      return `<tr class="${r.state === "running" ? "" : "off"}">${cells.map((v) => `<td title="${escHtml(String(v))}">${escHtml(String(v))}</td>`).join("")}</tr>`;
    }).join("") || '<tr><td colspan="9" class="muted">No source.</td></tr>';
    // it grows with its values and does not shrink back with each reading
    box.style.minWidth = `min(100%, ${box.offsetWidth}px)`;
    place(box.offsetLeft, box.offsetTop);
  }

  const shownHere = () => MAP_ONLY || document.fullscreenElement === $("comPane");

  async function tick() {
    if (!box) return;
    if (!shownHere()) { close(); return; }
    if (busy) return;
    busy = true;
    try {
      const list = rows();
      await counters(list);
      if (box) draw(list);
    } finally { busy = false; }
  }

  function close() {
    clearInterval(timer);
    timer = null;
    if (box) box.remove();
    box = null;
    msgHist.clear();
  }

  /** The window stays inside the map. */
  function place(x, y) {
    const map = comMap.getContainer();
    box.style.left = `${Math.max(0, Math.min(map.clientWidth - box.offsetWidth, x))}px`;
    box.style.top = `${Math.max(0, Math.min(map.clientHeight - 40, y))}px`;
  }

  function open() {
    box = L.DomUtil.create("div", "com-stats", comMap.getContainer());
    L.DomEvent.disableClickPropagation(box);
    L.DomEvent.disableScrollPropagation(box);
    box.addEventListener("contextmenu", (e) => e.stopPropagation());
    const head = ["Source", "State", "Objects", "Only", "Share", "Msgs", "Per min", "Last", "Info"];
    const tip = ["", "", "Objects of the source on the map (live + the last 6 hours)", "Only here: objects no other source has", "Of all objects of all sources", "Messages decoded", "Messages per minute", "Age of the newest position", ""];
    box.innerHTML = `<div class="com-stats-head"><b>SOURCE STATS</b><button type="button" class="com-stats-x" title="Close">✕</button></div>` +
      `<div class="com-stats-body"><table><thead><tr>${head.map((h, i) => `<th title="${tip[i] || h}">${h}</th>`).join("")}</tr></thead><tbody></tbody></table></div>`;
    box.querySelector(".com-stats-x").addEventListener("click", close);
    const bar = box.querySelector(".com-stats-head");
    bar.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      e.preventDefault();
      try { bar.setPointerCapture(e.pointerId); } catch { /* an older browser */ }
      const dx = e.clientX - box.offsetLeft, dy = e.clientY - box.offsetTop;
      const move = (ev) => place(ev.clientX - dx, ev.clientY - dy);
      const up = () => {
        bar.removeEventListener("pointermove", move);
        bar.removeEventListener("pointerup", up);
        store("comStatsPos", JSON.stringify([box.offsetLeft, box.offsetTop]));
      };
      bar.addEventListener("pointermove", move);
      bar.addEventListener("pointerup", up);
    });
    let pos = null;
    try { pos = JSON.parse(recall("comStatsPos") || "null"); } catch { /* the default place */ }
    place(...(Array.isArray(pos) ? pos : [44, 8]));
    timer = setInterval(tick, EVERY_MS);
    tick();
  }

  function toggle() { if (box) close(); else if (comMap) open(); }
  document.addEventListener("fullscreenchange", () => { if (box && !shownHere()) close(); });
})();
