// A tree on the left of a tab (SATELLITES, DECODERS) in the STATION look, as the tree of SETTINGS (settree.js, its
// .st-* styles): group › page. The tree stands beside the pane (both absolute in .scope), shown while the pane is shown;
// the old key row of the pages is hidden, the tree opens the pages the same way the keys did.
// Costs nothing while idle: it is re-marked only when its tab renders (a page change, a decoder switched on / off).

/** opts: { id, pane, groups: () => [{ id, title, note, color, ico, key?, n?, items: [{ key, title, tip, n }] }],
 *  here: () => key, go: (key) => void, state: (key) => { run, nw, na, tip, led } (optional) }.
 *  A group of one page is a leaf itself (unless keep); a group with a key opens that page too when clicked;
 *  n = a number right in the row (spots, channels); led = the colour of a lit LED (a group of channels on a map). */
function tabTree(opts) {
  const pane = $(opts.pane), box = document.createElement("div"), nav = document.createElement("nav");
  box.className = "tt-box";
  box.id = opts.id;
  nav.className = "st-tree tt-tree";
  nav.setAttribute("role", "tree");
  nav.setAttribute("aria-label", opts.label || "Pages");
  box.append(nav);
  pane.before(box);
  pane.classList.add("tt-on");
  const openKey = `${opts.id}Open`;
  let open = recall(openKey) || "", sig = "";
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const ico = (g) => g.ico ? `<i class="st-ico"><svg viewBox="0 0 16 16">${g.ico}</svg></i>` : "";
  const num = (n) => `<b class="tt-n">${n ?? ""}</b>`;
  const leaf = (it, cls, ic = "") => `<div class="st-row ${cls}" data-tt="${esc(it.key)}" role="treeitem" tabindex="-1" title="${esc(it.tip || it.title)}">` +
    `<i class="st-led"></i>${ic}<span>${esc(it.title)}</span>${num(it.n)}</div>`;

  function build(groups) {
    nav.innerHTML = groups.map((g) => {
      if (g.items.length === 1 && !g.keep) {   // a group of one page: the group is the page
        const it = { ...g.items[0], title: g.title, tip: g.items[0].tip || g.note };
        return `<div class="st-cat" style="--bc:${g.color}"><div class="st-node">` + leaf(it, "st-l0 tt-l0", ico(g)) +`</div></div>`;
      }
      const o = opts.flat || open === g.id;   // flat: all groups open, no arrows (a short tree)
      return `<div class="st-cat" style="--bc:${g.color}"><div class="st-node${o ? " open" : ""}">` +
        `<div class="st-row st-l0 st-has" data-tg="${esc(g.id)}"${g.key ? ` data-tgk="${esc(g.key)}"` : ""} role="treeitem" tabindex="-1" aria-expanded="${o}" title="${esc(g.note || g.title)}">` +
        `<i class="st-chev" aria-hidden="true"></i>${ico(g)}<span>${esc(g.title)}</span>${num(g.n)}</div>` +
        `<div class="st-kids" role="group">${g.items.map((it) => leaf(it, "st-l1")).join("")}</div></div></div>`;
    }).join("");
  }
  if (opts.flat) nav.classList.add("tt-flat");
  function setOpen(id) {
    if (opts.flat) return;
    open = id;
    store(openKey, id);
    for (const r of nav.querySelectorAll("[data-tg]")) {
      const o = r.dataset.tg === id;
      r.parentElement.classList.toggle("open", o);
      r.setAttribute("aria-expanded", o);
    }
  }
  /** Rebuilds when the pages changed (AMSAT lists loaded), then marks the open page and the states. */
  function refresh() {
    const groups = opts.groups();
    const s = JSON.stringify(groups.map((g) => [g.id, g.items.map((i) => i.key + i.title)]));
    if (s !== sig) { sig = s; build(groups); }
    const here = opts.here();
    const g = groups.find((x) => x.key === here || x.items.some((i) => i.key === here));
    if (g && (g.items.length > 1 || g.keep) && open !== g.id && !box.dataset.user) setOpen(g.id);   // the branch of the open page
    const items = new Map(groups.flatMap((x) => x.items.map((i) => [i.key, i])));
    // the frame of the page in the colour of its group, its path as the title on the frame
    if (g) {
      const it = items.get(here), one = g.items.length === 1 && !g.keep;
      pane.style.setProperty("--tc", g.color);
      pane.dataset.ttTitle = one || !it ? g.title : `${g.title} › ${it.title}`;
    }
    for (const r of nav.querySelectorAll("[data-tg]")) {
      const x = groups.find((y) => y.id === r.dataset.tg);
      r.classList.toggle("sel", !!x && !!x.key && x.key === here);
      const n = r.querySelector(":scope > .tt-n");
      if (x && n.textContent !== String(x.n ?? "")) n.textContent = x.n ?? "";
    }
    for (const r of nav.querySelectorAll("[data-tt]")) {
      const k = r.dataset.tt, st = opts.state ? opts.state(k) : null, it = items.get(k), n = r.querySelector(":scope > .tt-n");
      if (it && n.textContent !== String(it.n ?? "")) n.textContent = it.n ?? "";
      r.classList.toggle("sel", k === here);
      r.classList.toggle("nostate", !st);
      if (!st) continue;
      r.classList.toggle("on", !!st.run);
      r.classList.toggle("tt-new", !!st.nw);
      r.classList.toggle("tt-na", !!st.na);
      r.style.setProperty("--lc", st.led || "");
      if (st.tip) r.title = st.tip;
    }
    // a closed group: lit when a page in it runs
    for (const r of nav.querySelectorAll("[data-tg]"))
      r.classList.toggle("tt-run", !!r.parentElement.querySelector(".st-kids .st-row.on"));
  }
  nav.addEventListener("click", (e) => {
    const t = e.target.closest("[data-tt]");
    if (t) { delete box.dataset.user; opts.go(t.dataset.tt); refresh(); return; }
    const g = e.target.closest("[data-tg]");
    if (!g) return;
    if (g.dataset.tgk && !e.target.closest(".st-chev")) {   // a group that is a page as well: opens it (the arrow only folds)
      delete box.dataset.user;
      setOpen(g.dataset.tg);
      opts.go(g.dataset.tgk);
      refresh();
      return;
    }
    box.dataset.user = "1";   // folded / unfolded by hand: kept until a page is picked
    setOpen(open === g.dataset.tg ? "" : g.dataset.tg);
  });
  // shown with its pane
  const show = () => { box.hidden = pane.hidden; if (!pane.hidden) refresh(); };
  new MutationObserver(show).observe(pane, { attributes: true, attributeFilter: ["hidden"] });
  show();
  return { refresh };
}

// ---------- SATELLITES ----------
(() => {
  const SAT_ICO = {
    track: '<path d="M4.6 7C3.2 12.6 8.4 18.8 15 17.4Z" transform="scale(.66)"/><circle cx="10" cy="5" r="1.4"/><path d="M11.6 2.2a3.4 3.4 0 0 1 2.2 2.2"/>',
    sun: '<circle cx="8" cy="8" r="2.8"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4"/>',
    list: '<path d="M5.5 4h8M5.5 8h8M5.5 12h8"/><circle cx="2.8" cy="4" r=".6"/><circle cx="2.8" cy="8" r=".6"/><circle cx="2.8" cy="12" r=".6"/>',
    gear: '<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v2M8 12.2v2M1.8 8h2M12.2 8h2M3.6 3.6l1.4 1.4M11 11l1.4 1.4M3.6 12.4L5 11M11 5l1.4-1.4"/>',
  };
  const t = tabTree({
    id: "satTree", pane: "amsatPane", label: "Satellite pages",
    groups: () => {
      const keys = [...$("amsatPages").querySelectorAll("button[data-page]")].map((b) => ({ key: b.dataset.page, title: b.textContent }));
      const pick = (ks) => keys.filter((k) => ks.includes(k.key));
      const amsat = keys.filter((k) => !SAT_LOCAL_PAGES.some((p) => p.key === k.key));
      return [
        { id: "trk", title: "TRACKING", note: "Passes, map and tracking (Doppler, rotor)", color: "#5d9bff", ico: SAT_ICO.track, items: pick(["passes", "map", "track"]) },
        { id: "sun", title: "SUN NOISE", note: "The sun as a noise source: the receive system measured", color: "#ffca28", ico: SAT_ICO.sun, items: pick(["sun"]) },
        { id: "ams", title: "AMSAT LISTS", note: "The lists of amsat.org: linear, FM, image and other satellites", color: "#2fd4b4", ico: SAT_ICO.list, keep: true,
          items: amsat.length ? amsat : [] },
        { id: "set", title: "SETUP", note: "The station, the orbital elements and the satellites of the timeline", color: "#9aa4b0", ico: SAT_ICO.gear, items: pick(["setup"]) },
      ].filter((g) => g.items.length);
    },
    here: () => amsatPage,
    go: (k) => $("amsatPages").querySelector(`button[data-page="${CSS.escape(k)}"]`)?.click(),
  });
  const orig = renderSatPageButtons;
  renderSatPageButtons = function () { orig.apply(this, arguments); t.refresh(); };
  t.refresh();
})();

// ---------- DECODERS ----------
(() => {
  const OVERVIEW = { id: "all", title: "OVERVIEW", note: "All decoders in their categories: band, what each gives, which runs", color: "#9aa4b0",
    ico: '<rect x="2" y="2" width="5" height="5" rx="1"/><rect x="9" y="2" width="5" height="5" rx="1"/><rect x="2" y="9" width="5" height="5" rx="1"/><rect x="9" y="9" width="5" height="5" rx="1"/>',
    items: [{ key: "home", title: "OVERVIEW" }] };
  const t = tabTree({
    id: "decTree", pane: "decPane", label: "Decoders",
    groups: () => [OVERVIEW, ...DEC_CATS.map((c) => ({ id: c.id, title: c.title, note: c.note, color: c.color, ico: DEC_CAT_ICO[c.ico], keep: true,
      items: c.keys.map((k) => { const [band, what] = DEC_INFO[k] || ["", ""]; return { key: k, title: decCatTitle(k), tip: `${decCatTitle(k)}: ${what} (${band})` }; }) }))],
    here: () => decPage,
    go: (k) => setDecPage(k),
    state: (k) => {
      if (k === "home") return null;
      const na = decUnavailable(k), run = decRunning(k);
      return { run, nw: decNewPages.has(k), na: !!na, tip: na || `${decCatTitle(k)}${run ? " is running (only one decoder at a time)" : ""}` };
    },
  });
  const orig = renderDecCats;
  renderDecCats = function () { orig.apply(this, arguments); t.refresh(); };
  t.refresh();
})();

/** Wraps a global function of app.js: after it runs, fn runs (the tree marks itself). */
function ttAfter(name, fn) {
  const orig = window[name];
  window[name] = function () { const r = orig.apply(this, arguments); fn(); return r; };
}
const TT_ICO = {
  list: '<path d="M5.5 4h8M5.5 8h8M5.5 12h8"/><circle cx="2.8" cy="4" r=".6"/><circle cx="2.8" cy="8" r=".6"/><circle cx="2.8" cy="12" r=".6"/>',
  folder: '<path d="M2 4.5h4l1.5 1.5H14v7H2z"/>',
  imp: '<path d="M8 2v8M5 7l3 3 3-3M3 12.5h10"/>',
  exp: '<path d="M8 10V2M5 5l3-3 3 3M3 12.5h10"/>',
  scan: '<path d="M2 8h12M5 5l-3 3 3 3M11 5l3 3-3 3"/>',
  res: '<path d="M2.5 13.5h11M4 13V8M7 13V4M10 13V9.5M13 13V6"/>',
  globe: '<circle cx="8" cy="8" r="5.8"/><path d="M2.2 8h11.6M8 2.2c1.8 1.8 1.8 9.8 0 11.6M8 2.2c-1.8 1.8-1.8 9.8 0 11.6"/>',
  map: '<path d="M2 4l4-1.5 4 1.5 4-1.5v9.5L10 13.5 6 12 2 13.5z"/><path d="M6 2.5V12M10 4v9.5"/>',
  gear: '<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v2M8 12.2v2M1.8 8h2M12.2 8h2M3.6 3.6l1.4 1.4M11 11l1.4 1.4M3.6 12.4L5 11M11 5l1.4-1.4"/>',
};

// ---------- MEMORIES: CHANNELS › all / favourites / (no group) / each group, GROUPS, IMPORT, EXPORT ----------
// The tree replaces the page keys and the group select and "★ only" of the CHANNELS bar (both stay in the DOM, set by the tree).
(() => {
  const C = "#ffca28";
  const t = tabTree({
    id: "memTree", pane: "memPane", label: "Memories",
    groups: () => {
      const per = new Map();
      let fav = 0, none = 0;
      for (const m of mems) {
        const gs = memGroupsOf(m);
        if (m.fav) fav++;
        if (!gs.length) none++;
        for (const g of gs) per.set(g, (per.get(g) || 0) + 1);
      }
      return [
        { id: "ch", title: "CHANNELS", key: "mc:", n: mems.length, keep: true, color: C, ico: TT_ICO.list, note: "All channels; below: the favourites and one group",
          items: [{ key: "mc:fav", title: "★ FAVOURITES", n: fav }, ...(none ? [{ key: "mc:none", title: "(NO GROUP)", n: none }] : []),
            ...memAllGroups().map((g) => ({ key: "mc:g:" + g, title: g, n: per.get(g) || 0 }))] },
        { id: "grp", title: "GROUPS", color: "#2fd4b4", ico: TT_ICO.folder, note: "The groups: rename, notes, delete", items: [{ key: "m:groups", title: "GROUPS" }] },
        { id: "imp", title: "IMPORT", color: "#6cc6ff", ico: TT_ICO.imp, note: "Channels from a file (CSV, CHIRP, SDR# …)", items: [{ key: "m:import", title: "IMPORT" }] },
        { id: "exp", title: "EXPORT", color: "#e07cff", ico: TT_ICO.exp, note: "The export list and its files", items: [{ key: "m:export", title: "EXPORT", n: medExp.rows.length || "" }] },
      ];
    },
    here: () => {
      if (medTab !== "channels") return "m:" + medTab;
      const g = $("medGroup").value;
      return $("medFav").checked ? "mc:fav" : !g ? "mc:" : g === NO_GROUP ? "mc:none" : "mc:g:" + g;
    },
    go: (k) => {
      if (k.startsWith("m:")) { showMedTab(k.slice(2)); return; }
      const sel = $("medGroup");
      medFilterSelect(sel, true);
      sel.value = k === "mc:none" ? NO_GROUP : k.startsWith("mc:g:") ? k.slice(5) : "";
      $("medFav").checked = k === "mc:fav";
      medPage = 0;
      if (medTab !== "channels") showMedTab("channels"); else renderMedChannels();
    },
  });
  ttAfter("renderMed", t.refresh);
  ttAfter("renderMedChannels", t.refresh);
})();

// ---------- SCAN: WHAT TO SCAN (the four tiles) and RESULTS (CHANNELS, ACTIVITY, HEATMAP) ----------
// The tiles and the page keys are hidden (the tree clicks them); the card of the chosen source stays.
(() => {
  const t = tabTree({
    id: "scanTree", pane: "scanPane", label: "Scan", flat: true,
    groups: () => [
      { id: "src", title: "WHAT TO SCAN", keep: true, color: "#ffca28", ico: TT_ICO.scan, note: "The source of the scan: a click chooses it",
        items: [...$("scanSrc").querySelectorAll("button[data-src]")].map((b) => ({ key: "s:" + b.dataset.src, title: b.querySelector("b").textContent,
          n: b.querySelector(".scan-tile-n b").textContent, tip: b.title })) },
      { id: "res", title: "RESULTS", keep: true, color: "#2fd4b4", ico: TT_ICO.res, note: "What the scan heard",
        items: [...$("scanPages").querySelectorAll("button[data-scan-page]")].map((b) => ({ key: "p:" + b.dataset.scanPage,
          title: b.firstChild.textContent.trim(), n: b.querySelector("span")?.textContent.trim() || "" })) },
    ],
    here: () => "p:" + scanPage,
    go: (k) => {
      if (k.startsWith("s:")) $("scanSrc").querySelector(`button[data-src="${k.slice(2)}"]`)?.click();
      else setScanPage(k.slice(2));
    },
    state: (k) => {
      if (!k.startsWith("s:")) return null;
      const b = $("scanSrc").querySelector(`button[data-src="${k.slice(2)}"]`), on = !!b && b.classList.contains("on");
      const run = on && !!(st && st.scan && st.scan.on);
      return { run: on, led: run ? "var(--green)" : "", tip: (b ? b.title : "") + (run ? " · scanning now" : on ? " · chosen" : "") };
    },
  });
  ttAfter("scanTilesShown", t.refresh);
  ttAfter("setScanPage", t.refresh);
})();

// ---------- DX CLUSTER: HF / VHF / UHF › the bands with spots ----------
var dxBandPick = "";   // a band picked in the tree ("" = the whole range); read by renderDx (app.js)
(() => {
  const RANGES = [["hf", "HF", "#ffca28"], ["vhf", "VHF", "#2fd4b4"], ["uhf", "UHF", "#6cc6ff"]];
  const bandsOf = (r) => {
    const m = new Map();
    for (const s of dxSpots) if (dxRangeOf(s.khz) === r) {
      const b = s.band || "?", x = m.get(b) || { n: 0, k: s.khz };
      x.n++; x.k = Math.min(x.k, s.khz); m.set(b, x);
    }
    return [...m].sort((a, b) => a[1].k - b[1].k);
  };
  const t = tabTree({
    id: "dxTree", pane: "dxPane", label: "DX cluster",
    groups: () => RANGES.map(([r, title, color]) => {
      const bands = bandsOf(r);
      return { id: r, title, key: "r:" + r, keep: true, color, ico: TT_ICO.globe, n: bands.reduce((a, [, x]) => a + x.n, 0) || "",
        note: `All spots on ${title}; below: one band`, items: bands.map(([b, x]) => ({ key: `b:${r}:${b}`, title: b, n: x.n, tip: `Only the spots on ${b}` })) };
    }),
    here: () => (dxBandPick ? `b:${dxRange}:${dxBandPick}` : "r:" + dxRange),
    go: (k) => {
      const [kind, r, b] = k.split(":");
      dxRange = r;
      store("dxRange", r);
      dxBandPick = kind === "b" ? b : "";
      renderDx();
    },
  });
  const orig = renderDx;
  renderDx = function () {
    if (dxBandPick && !dxSpots.some((s) => s.band === dxBandPick && dxRangeOf(s.khz) === dxRange)) dxBandPick = "";   // its spots aged out
    orig.apply(this, arguments);
    t.refresh();
  };
})();

// ---------- ROTOR CONTROL: MAP › the groups of channels on the map (shown / hidden), SETTINGS ----------
// The tree replaces the page keys and the GROUPS list beside the map (it stays in the DOM, the tree flips its checkboxes).
(() => {
  let colors = new Map();   // group -> colour, from the last groups()
  const t = tabTree({
    id: "rcTree", pane: "rotPane", label: "Rotor control",
    groups: () => {
      const gs = rcGroups();
      colors = new Map(gs.map((g) => [g.name, g.color]));
      return [
        { id: "map", title: "MAP", key: "map", keep: true, color: "#2fd4b4", ico: TT_ICO.map, note: "The map: a click turns the rotor; below: the groups of channels shown on it",
          items: [{ key: "all", title: "SHOW ALL", tip: "Show all groups on the map" }, { key: "none", title: "HIDE ALL", tip: "Hide all groups" },
            ...gs.map((g) => ({ key: "g:" + g.name, title: g.name, n: g.count }))] },
        { id: "find", title: "FIND_ME", color: "#3cf07c", ico: TT_ICO.res, note: "The direction of the tuned signal: the antenna turns all the way round", items: [{ key: "find", title: "FIND_ME" }] },
        { id: "set", title: "SETTINGS", color: "#9aa4b0", ico: TT_ICO.gear, note: "The sources that move the rotor and the rotor controller", items: [{ key: "set", title: "SETTINGS" }] },
      ];
    },
    here: () => rcPage,
    go: (k) => {
      if (k === "map" || k === "find" || k === "set") { $("rcPages").querySelector(`button[data-rc-page="${k}"]`)?.click(); return; }
      if (k === "all" || k === "none") { $("rcOvs").querySelector(`button[data-rc-all="${k === "all" ? 1 : 0}"]`)?.click(); return; }
      const box = [...$("rcOvs").querySelectorAll("input[data-rc-grp]")].find((x) => x.dataset.rcGrp === k.slice(2));
      if (box) { box.checked = !box.checked; box.dispatchEvent(new Event("change", { bubbles: true })); }
    },
    state: (k) => {
      if (!k.startsWith("g:")) return null;
      const on = rcGrpOn(k.slice(2));
      return { run: on, led: colors.get(k.slice(2)) || "", tip: `${k.slice(2)}: ${on ? "shown on the map, a click hides it" : "hidden, a click shows it"}` };
    },
  });
  ttAfter("rcRenderToggles", t.refresh);
  ttAfter("rcShowPage", t.refresh);
})();
