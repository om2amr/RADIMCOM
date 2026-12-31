// ---------- COMPOSITE DECODER: MAP of a decoder page = the COMPOSITE map with one kind only (cod_map.js) ----------
// No second map: the COMPOSITE pane (#comPane: map, lists, settings, details) moves into the card of the page while its
// MAP view is shown and goes back after. comCat (app.js) limits it to aircraft / radiosondes / ships; the settings are
// those of the COMPOSITE map (the same keys in the browser), only its view (centre, zoom) is kept per page.
// SOURCES of its settings = the sources of the decoder page (cod_<page>_off) and the network of that kind.
// Cost: nothing while no MAP view is shown; then the reading of the COMPOSITE map (every 5 s), no own timer.

(() => {
  const PAGES = {
    adsb: { cat: "air", box: "adsbMapBox" },
    sonde: { cat: "sonde", box: "sondeMapBox" },
    ais: { cat: "ship", box: "aisMapBox" },
  };
  const NETS = [["shAfi", "air", "adsbfi"], ["shSh", "sonde", "sondehub"], ["shAis", "ship", "aisstream"]];   // the sharing network of each kind
  const SRC = { air: ["adsb", "fr24"], sonde: ["sonde"], ship: ["ais"] };   // the decoders of a kind (COM_SRC)
  const offKey = () => `cod_${Object.keys(PAGES).find((k) => PAGES[k].cat === comCat)}_off`;
  const offSet = () => { try { return new Set(JSON.parse(recall(offKey()) || "[]")); } catch { return new Set(); } };
  let list = new Map(), home = null;          // id -> { label, src, n } of the last read; where #comPane belongs

  /** comPoll (app.js): only the decoders of the kind stay; their sources are noted before the switched-off ones are taken out. */
  window.codMapCat = (feeds) => {
    const want = SRC[comCat], next = new Map();
    const note = (id, label, src, n) => next.set(id, { label, src, n: n + (next.get(id)?.n || 0) });
    for (const [key, d] of feeds) {
      // a receiver that stopped keeps its aircraft for a while (fr24.py): not on this map after a minute
      const items = d.items.filter((i) => want.includes(i.src) && d.sources.includes(i.src) && (i.src !== "fr24" || Date.now() / 1000 - i.t < 60));
      const sources = d.sources.filter((s) => want.includes(s));   // the decoders switched on; the history of the others is left out
      if (!sources.length) { feeds.delete(key); continue; }
      feeds.set(key, { ...d, items, sources, hist_sources: [], gs: [] });
      if (key === "~fr24") for (const i of items) note("rx:" + i.rx, i.rx, "fr24", 1);
      else {
        const [, host, serial] = key.split(" ");
        note(d.codId || "vfo:" + key, d.codId ? `${host} · ${serial}` : key ? `VFO ${key}` : "VFO", sources[0], items.length);
      }
    }
    list = next;
  };

  /** SOURCES in the map settings (srcHtml of app.js); share = the block of the network of this kind. */
  window.codMapSrcHtml = (share) => {
    const off = offSet();
    const rows = [...list].sort((a, b) => a[1].label.localeCompare(b[1].label, undefined, { numeric: true })).map(([id, s]) =>
      `<label title="${escHtml(s.label)}"><input type="checkbox" data-codsrc="${escHtml(id)}"${off.has(id) ? "" : " checked"}> ` +
      `<span class="map-opts-dot" style="background: ${(COM_SRC[s.src] || ["", "#fff"])[1]}"></span>${escHtml(s.label)} <small class="muted">${s.n}</small></label>`);
    return '<div class="map-opts-sub3">Local decoders</div>' + (rows.join("") || '<p class="map-opts-note">No decoder of this kind runs.</p>') +
      '<div class="map-opts-sub3">Sharing <small>from other stations</small></div>' + share;
  };

  /** A source switched here or by a chip of the page: the map reads again. */
  window.codMapChanged = () => { if (comCat) comPoll(); };

  /** A source of the decoder page on / off (as its chip). */
  function setSrc(id, on) {
    const off = offSet(), key = offKey();
    if (on) off.delete(id); else off.add(id);
    try { localStorage.setItem(key, JSON.stringify([...off])); } catch { /* this page only */ }   // also in the map alone
    const reload = window.codOffReload && codOffReload[key.slice(4, -4)];
    if (reload) reload();                     // the chips and the tables of the page
    comPoll();
  }
  document.addEventListener("change", (e) => {
    const id = e.target.dataset && e.target.dataset.codsrc;
    if (id != null && comCat) setSrc(id, e.target.checked);
  });

  // ----- the Sources bar at the bottom left of the map (comsrc.js; full screen and map alone only): the keys of a decoder page -----
  window.codMapSrcKeys = (srcKey) => {
    const off = offSet();
    return [...list].sort((a, b) => a[1].label.localeCompare(b[1].label, undefined, { numeric: true })).map(([id, s]) =>
      srcKey("src", id, !off.has(id), s.src, `${s.label} (${s.n})`, `${s.label}: show / hide its objects (also in SOURCES of the decoder page)`));
  };
  window.codMapSetSrc = setSrc;

  // SONDE: the sonde picker and its profile float over the map (the map keeps the whole width): a PROFILE key on the
  // map opens and closes the window, it is dragged by its title; nothing of it is drawn while it is closed
  const prof = $("sondeProfBox"), profHead = document.createElement("div");
  let profOpen = recall("codProfOpen") === "1", profKey = null;
  profHead.className = "cod-prof-head";
  profHead.innerHTML = '<b>SONDE PROFILE</b><button type="button" class="com-stats-x" title="Close">✕</button>';
  prof.prepend(profHead);
  const profDraw = () => { if (profOpen) renderSondeProfile(); };
  // in the window also the sondes that are on this map only (Sharing; all of them in a tab of its own): lent for one draw
  const profOrig = window.renderSondeProfile;
  window.renderSondeProfile = () => {
    const lent = [];
    if (comCat === "sonde") for (const m of comMerged) {
      if (!m.sonde || (m.sonde.pts || []).length < 2 || sondes.has(m.sonde.serial)) continue;
      sondes.set(m.sonde.serial, m.sonde);
      lent.push(m.sonde.serial);
    }
    try { profOrig(); } finally { for (const k of lent) sondes.delete(k); }
  };
  const profAt = (x, y) => {                                   // kept inside the map
    const m = $("comMap");
    prof.style.left = `${Math.max(0, Math.min(x, m.clientWidth - prof.offsetWidth))}px`;
    prof.style.top = `${Math.max(0, Math.min(y, m.clientHeight - profHead.offsetHeight - 4))}px`;
  };
  function profPlace() {
    const m = $("comMap"), want = comCat === "sonde" && comMap && profOpen;
    if (profKey) profKey.classList.toggle("on", profOpen);
    if (comCat === "sonde" && comMap && !profKey) {
      const c = L.control({ position: "topright" });
      c.onAdd = () => {
        profKey = L.DomUtil.create("button", "cod-prof-key");
        profKey.type = "button";
        profKey.textContent = "PROFILE";
        profKey.title = "Temperature, humidity, wind and altitude of the selected sonde";
        profKey.classList.toggle("on", profOpen);
        L.DomEvent.disableClickPropagation(profKey);
        profKey.addEventListener("click", () => { profShow(!profOpen); });
        return profKey;
      };
      c.addTo(comMap);
    }
    if (want && prof.parentElement !== m) {
      L.DomEvent.disableClickPropagation(prof);
      L.DomEvent.disableScrollPropagation(prof);
      m.append(prof);
      prof.classList.add("cod-float");
      let p = null;
      try { p = JSON.parse(recall("codProfPos") || "null"); } catch { /* the default place */ }
      profAt(...(p || [m.clientWidth - prof.offsetWidth - 10, 50]));
      renderSondeProfile();
    } else if (!want && prof.parentElement === m) {
      prof.classList.remove("cod-float");
      prof.style.left = prof.style.top = "";
      $("sondeMap").parentElement.after(prof);                 // back to its place in the card of DECODERS
    }
  }
  function profShow(on) { profOpen = on; store("codProfOpen", on ? "1" : "0"); profPlace(); }
  profHead.querySelector("button").addEventListener("click", () => profShow(false));
  profHead.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    e.preventDefault();
    const dx = e.clientX - prof.offsetLeft, dy = e.clientY - prof.offsetTop;
    const move = (ev) => profAt(ev.clientX - dx, ev.clientY - dy);
    const up = () => {
      profHead.removeEventListener("pointermove", move);
      profHead.removeEventListener("pointerup", up);
      store("codProfPos", JSON.stringify([prof.offsetLeft, prof.offsetTop]));
    };
    try { profHead.setPointerCapture(e.pointerId); } catch { /* an older browser */ }
    profHead.addEventListener("pointermove", move);
    profHead.addEventListener("pointerup", up);
  });
  new MutationObserver(profPlace).observe($("comPane"), { attributes: true, attributeFilter: ["data-cat", "hidden"] });
  const sondeMapOrig = window.renderSondeMap;
  window.renderSondeMap = () => (comCat === "sonde" ? Promise.resolve(profDraw()) : sondeMapOrig());
  const sondeProfile = (serial) => {
    sondeSel = serial;
    store("sondeSel", serial);
    profDraw();
  };
  let lastSel = null;
  const comDraw = window.renderComMap;
  window.renderComMap = async () => {
    await comDraw();
    if (comCat !== "sonde") return;
    if (!profKey) profPlace();
    if (MAP_ONLY) profDraw();                                  // no card draws it there
    if (comSel === lastSel) return;
    lastSel = comSel;
    const m = comSel && comMerged.find((x) => x.id === comSel);
    if (!m || !m.sonde || (m.sonde.pts || []).length < 2) return;
    sondeProfile(m.sonde.serial);
    if (!profOpen) profShow(true);                             // a sonde picked on the map or in the list opens it
  };
  const sondePick = window.sondeSelect;
  window.sondeSelect = (serial, ...a) => {
    if (comCat !== "sonde" || !serial) return sondePick(serial, ...a);
    sondeProfile(serial);
    comSelect(`sonde:${serial}`, true);
  };
  if (MAP_ONLY) return;                       // the map alone in a new tab: app.js sets comCat from its address

  // ----- the sharing network of the page as the last chip of its SOURCES: the same switch as in the map -----
  window.codShareChip = (key) => {
    const net = PAGES[key] && NETS.find(([, cat]) => cat === PAGES[key].cat);
    if (!net) return "";
    const [opt, cat, src] = net, name = COM_SRC[src][0], on = !!mapOpts[opt];
    const n = on && comCat === cat ? comMerged.filter((m) => m.srcs.includes(src)).length : null;   // counted while the map is shown
    return `<button type="button" class="ism-chip cod-chip cod-share${on ? " on run" : ""}" data-share="${opt}" ` +
      `title="${escHtml(`${name}: a network, not a decoder (objects heard by other stations, Sharing) · click: show / hide it on the map`)}">` +
      `<i></i>${escHtml(name)} <small>net</small>${n == null ? "" : ` <b>${n}</b>`}</button>`;
  };
  function shareChips() {                       // the chips painted again (a switch in the map, a new count)
    for (const b of document.querySelectorAll("#codPane [data-share]")) {
      const key = b.closest("[data-cod-page]")?.dataset.codPage, html = codShareChip(key);
      if (html && b.outerHTML !== html) b.outerHTML = html;
    }
  }
  window.codShareToggle = (key) => {
    const net = NETS.find(([, cat]) => cat === PAGES[key].cat), on = !mapOpts[net[0]];
    mapOptsSet({ [net[0]]: on });
    if (net[0] === "shAis" && on) mapKeysGet();
    comShareLoad(true).then(() => { if (comMap && comCat) { renderComMap(); if (comMap._optsSources) comMap._optsSources(true); } });
  };
  mapOptSubs.add(shareChips);

  /** The kind shown changed: the data, the marks, the settings window and the view. */
  async function setCat(cat) {
    const was = comCat;
    comCat = cat;
    const pane = $("comPane");
    if (cat) pane.dataset.cat = cat; else delete pane.dataset.cat;
    comSel = null;
    comMulti.clear();
    comTrackMenuClose();
    // coming from the COMPOSITE map its data is here already: shown at once, filtered; else empty until the next read
    const have = new Map(comFeeds);
    list = new Map();
    if (cat && !was) { codMapCat(have); codMapFilter(have); comFeeds = have; } else comFeeds = new Map();
    const view = mapViewSaved(cat ? `cod_${cat}` : "com");
    comFitted = !!view;
    if (comMap) {
      if (view) comMap.setView([view.lat, view.lon], view.z, { animate: false });
      comMap._optsCat();
      if (cat) renderComMap();                  // the marks of the other kinds off at once
    }
    const open = !!cat || bodyTab === "com";
    if (open && comTimer) comPoll(); else comShown(open);
    if (cat && !comMap && await comMapOpen()) {          // the first map of this window: its view over the COMPOSITE one
      const v = mapViewSaved(`cod_${comCat}`);
      if (v) { comFitted = true; comMap.setView([v.lat, v.lon], v.z, { animate: false }); }
    }
  }

  /** Moves #comPane into the MAP box of the shown page, or back. */
  window.codMapSync = (leaving) => {
    const p = leaving ? null : PAGES[codShownPage], box = p && $(p.box), pane = $("comPane");
    if (box && !box.hidden && box.closest("#codPane")) {
      if (!home) { home = document.createComment("comPane"); pane.before(home); }
      if (pane.parentElement !== box) {
        pane.parentElement.classList.remove("com-here");
        box.append(pane);
        box.classList.add("com-here");             // hides the card's own map (cod_map.css)
      }
      if (pane.hidden) pane.hidden = false;
      if (comCat !== p.cat) setCat(p.cat);
    } else if (home) {
      pane.parentElement.classList.remove("com-here");
      home.replaceWith(pane);
      home = null;
      pane.hidden = bodyTab !== "com";
      setCat(null);
    }
  };
  const watch = new MutationObserver(() => codMapSync());   // the view keys of the card; a tab change hides #comPane
  for (const el of [...Object.values(PAGES).map((p) => $(p.box)), $("comPane")]) watch.observe(el, { attributes: true, attributeFilter: ["hidden"] });
  new ResizeObserver(() => { if (comMap && $("comMap").offsetWidth) comMap.invalidateSize(); }).observe($("comMap"));

  // while the COMPOSITE map stands in for the map of a card, that one is not drawn; a track picked in its table goes there
  const own = (name, cat) => { const orig = window[name]; window[name] = (...a) => (comCat === cat ? Promise.resolve() : orig(...a)); };
  own("renderAdsbMap", "air");
  const comMapOrig = window.renderComMap;
  window.renderComMap = async () => {
    await comMapOrig();
    shareChips();
  };
  own("renderAisMap", "ship");
  const pick = (name, cat, id) => {
    const orig = window[name];
    window[name] = (key, ...a) => { if (comCat !== cat) return orig(key, ...a); comSelect(id(key), true); };
  };
  pick("adsbSelect", "air", (icao) => `air:${String(icao).toUpperCase()}`);
  pick("aisSelect", "ship", (mmsi) => `ais:${mmsi}`);
})();
