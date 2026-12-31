// SETTINGS tab in the style of DECODERS: a "home" page with one panel per category (STATION, RECEIVERS, NETWORK,
// TRANSCEIVER, SYSTEM) in the STATION look (.sdg-b, its own colour and icon) and a tile per settings page (its name, what
// it is for, its sub-pages). A click on a tile opens that page (by clicking its key, so every listener of the key runs),
// a click on the panel head opens the page last opened in it. On a page the key row shows ◀ SETTINGS, the category name
// and only the pages of that category. Reuses the tile styles of deccat.css. Costs nothing while idle: it only
// re-renders from showSetTab() (app.js) on a page change.

const SET_CATS = [
  { id: "sta", title: "STATION-WIDE", note: "Your station, look, antennas, overview of RADIMCOM", color: "#7fd88a", ico: "home", groups: [
    ["STATION", ["my"]], ["LOOK · OVERVIEW", ["gen", "sta"]], ["WEATHER", ["wx"]], ["CALENDAR", ["cal"]]] },
  { id: "rx", title: "RECEIVERS", note: "SDR sources and the settings of each VFO", color: "#3fd6e6", ico: "rx", groups: [
    ["SOURCES", ["src"]], ["PER VFO", ["vfo"]]] },
  { id: "net", title: "NETWORK", note: "Share the dongles, take in other receivers", color: "#8c8cff", ico: "net", groups: [
    ["SHARE", ["rtl", "spy"]], ["FEED", ["fr24"]], ["COMMUNITY", ["cmty", "mqtt"]]] },
  { id: "trx", title: "TRANSCEIVER", note: "The FT-897 over CAT, TX", color: "#ff6b6b", ico: "trx", groups: [
    ["CAT · TX", ["rig"]], ["VOICE", ["dvk"]]] },
  { id: "sys", title: "SYSTEM", note: "Logs, data files, profiler", color: "#ffb547", ico: "sys", groups: [
    ["DATA", ["logs"]], ["PROFILER", ["dbg"]]] },
];
for (const c of SET_CATS) c.keys = c.groups.flatMap(([, k]) => k);
// what each page is for (the second line of its tile); the third line lists its sub-pages, read from the page itself
const SET_INFO = {
  my: "Callsign, operator, QTH, locator, antenna",
  gen: "Skins, S-meter, tuning, spots, antennas", sta: "Overview of RADIMCOM, its state",
  wx: "Weather in the AD: MQTT or Open-Meteo", cal: "Meteor showers, ham contests",
  src: "Dongle / rtl_tcp / SpyServer of each VFO", vfo: "Dongle, audio and TX of one VFO",
  rtl: "Dongles to other programs over rtl_tcp", spy: "Dongles to SDR#, SDR++ as a SpyServer",
  fr24: "Local ADS-B receiver (SBS)", mqtt: "MQTT server, your weather in the AD", cmty: "Your account, what you share with the others", rig: "CAT follow, FT8 TX, HUNT, MIC TX, TX MON",
  dvk: "Digital voice keyer: recorded messages",
  logs: "Browse, export, import; which logs run", dbg: "Where the time goes: page and servers",
};
const SET_CAT_ICO = {
  home: '<path d="M2.5 7.5L8 3l5.5 4.5M4 6.5v6.5h8V6.5"/><path d="M6.8 13v-3.2h2.4V13"/>',
  rx: '<rect x="2" y="5" width="12" height="7" rx="1.2"/><path d="M4.5 8.5h3M10.5 8.5h1M6 5l4-3"/>',
  net: '<circle cx="8" cy="3.5" r="1.5"/><circle cx="3.5" cy="12.5" r="1.5"/><circle cx="12.5" cy="12.5" r="1.5"/><path d="M7.2 4.8L4.3 11.2M8.8 4.8l2.9 6.4M5 12.5h6"/>',
  trx: '<path d="M8 6.5v8M5.2 14.5h5.6"/><circle cx="8" cy="5" r="1.2"/><path d="M5.2 2.4a3.8 3.8 0 0 0 0 5.2M10.8 2.4a3.8 3.8 0 0 1 0 5.2"/>',
  sys: '<rect x="2.5" y="2.5" width="11" height="11" rx="1.5"/><path d="M5 6h6M5 8.5h6M5 11h3.5"/>',
};
const setCatOf = (key) => SET_CATS.find((c) => c.keys.includes(key));
const setCatLast = {};   // the page last opened in each category
for (const c of SET_CATS) setCatLast[c.id] = recall(`setCatLast_${c.id}`);
const setKeyOf = (k) => document.querySelector(`#setTabs [data-set-tab="${k}"]`);

(() => {
  const row = $("setTabs");
  const back = document.createElement("button");
  back.id = "setCatBack";
  back.className = "key small dec-back";
  back.textContent = "◀ SETTINGS";
  back.title = "Back to all settings (the categories)";
  back.addEventListener("click", () => { showSetTab("home"); store("setTab", "home"); });
  const cat = document.createElement("span");
  cat.id = "setCatName";
  cat.className = "set-cat-name";
  const keys = SET_CATS.flatMap((c) => c.keys.map(setKeyOf)).filter(Boolean);
  const rest = [...row.querySelectorAll("button[data-set-tab]")].filter((b) => !keys.includes(b));   // a page not in a category
  row.replaceChildren(back, cat, ...keys, ...rest);

  const box = document.createElement("div");
  box.id = "setCats";
  box.className = "dec-cats set-cats";
  box.hidden = true;
  const title = (k) => { const b = setKeyOf(k); return b ? b.textContent.trim() : k.toUpperCase(); };
  const subs = (k) => [...document.querySelectorAll(`[data-set-sub^="${k}:"]`)].map((b) => b.textContent.trim()).join(" · ");
  box.innerHTML = SET_CATS.map((c) => {
    const n = c.keys.length;
    return `<section class="sdg-b dcat" data-cat="${c.id}" style="--bc:${c.color};--n:${n}">` +
      `<div class="dcat-head" title="Open ${c.title}"><i class="sdg-ico"><svg viewBox="0 0 16 16">${SET_CAT_ICO[c.ico]}</svg></i>` +
      `<b>${c.title}</b><small title="${c.note}">${c.note}</small></div>` +
      `<div class="dcat-groups">${c.groups.map(([g, ks]) => `<div class="dgrp" style="--n:${ks.length}"><small>${g}</small><div class="dgrp-t">` +
        ks.map((k) => {
          const what = SET_INFO[k] || "", sub = subs(k);
          return `<button class="dtile" data-set-open="${k}" title="Open ${title(k)}"><span class="dt-h"><b>${title(k)}</b></span>` +
            `<span class="dt-band" title="${what}">${what}</span><span class="dt-what" title="${sub}">${sub}</span></button>`;
        }).join("") +
      `</div></div>`).join("")}</div></section>`;
  }).join("");
  box.addEventListener("click", (e) => {
    const t = e.target.closest("[data-set-open]");
    if (t) { setKeyOf(t.dataset.setOpen)?.click(); return; }
    const h = e.target.closest(".dcat-head");
    if (!h) return;
    const c = SET_CATS.find((x) => x.id === h.parentElement.dataset.cat);
    setKeyOf(c.keys.includes(setCatLast[c.id]) ? setCatLast[c.id] : c.keys[0])?.click();
  });
  row.closest(".amsat-head").after(box);
})();

// The sub-pages of a page (GENERAL, VFO, DATA/LOG, DEBUG) the same way: "<page>:home" shows one panel with a tile per
// sub-page; on a sub-page its key row starts with ◀ <PAGE> back to the tiles.
const SET_SUB_GROUPS = {
  gen: [["LOOK · HANDLING", ["gen:skins", "gen:meter", "gen:wheel"]], ["ANTENNAS · SPOTS", ["gen:ant", "gen:spots"]],
    ["FILES", ["gen:recs", "gen:backup"]]],
};
const SET_SUB_INFO = {
  "gen:skins": "Finish of the panel, paint colour", "gen:meter": "S-meter layout, for all VFOs",
  "gen:wheel": "Wheel speed, mode on the bands",
  "gen:spots": "PSK Reporter, WSPRnet reporting", "gen:ant": "Antennas of the station, their ranges",
  "gen:recs": "Folder of the recordings, PRE-REC", "gen:backup": "Backup, restore, factory reset",
  "vfo:dongle": "Antenna to S-meter, in signal order", "vfo:audio": "NB, noise reduction, the audio chain",
  "vfo:tx": "Transmit of this VFO",
  "logs:files": "Browse, read, delete, export, import", "logs:logging": "Which logs are written, on which VFO",
  "logs:history": "The whole station, live",
  "dbg:global": "Where RADIMCOM spends its time", "dbg:atc": "ATC speech to text, each transmission",
  "dbg:cat": "FT-897 CAT commands and replies",
  "rig:cat": "Follow, port, PTT, calibration", "rig:level": "Every TX level, DRIVE, the sound card",
  "rig:mic": "Microphone, processing, MIC CHECK", "rig:fm": "Compressor, treble, pre-emphasis",
  "rig:ft8": "Retries, watchdog, HUNT", "rig:test": "TX MON, BW TEST",
  "cal:met": "Showers of the year, next peak (IMO)", "cal:con": "World-wide and OK / OM, this weekend",
};
const setSubRows = [...$("settingsCard").querySelectorAll(".set-subtabs")].filter((r) => r.querySelector("[data-set-sub]"));
const setSubPage = (row) => row.querySelector("[data-set-sub]").dataset.setSub.split(":")[0];
for (const row of setSubRows) {
  const page = setSubPage(row), cat = setCatOf(page), name = setKeyOf(page)?.textContent.trim() || page.toUpperCase();
  const btns = [...row.querySelectorAll("[data-set-sub]")];
  const back = document.createElement("button");
  back.className = "key small dec-back set-sub-back";
  back.textContent = `◀ ${name}`;
  back.title = `Back to all pages of ${name}`;
  back.addEventListener("click", () => { showSetSub(`${page}:home`); store(`setSub_${page}`, `${page}:home`); });
  row.prepend(back);
  const groups = SET_SUB_GROUPS[page] || [["", btns.map((b) => b.dataset.setSub)]];
  const box = document.createElement("div");
  box.className = "dec-cats set-cats set-sub-cats";
  box.dataset.page = page;
  box.hidden = true;
  box.innerHTML = `<section class="sdg-b dcat" style="--bc:${cat ? cat.color : "var(--accent)"};--n:${btns.length}">` +
    `<div class="dcat-head"><b>${name}</b><small>${SET_INFO[page] || ""}</small></div>` +
    `<div class="dcat-groups">${groups.map(([g, ks]) => `<div class="dgrp" style="--n:${ks.length}">${g ? `<small>${g}</small>` : ""}<div class="dgrp-t">` +
      ks.map((k) => {
        const b = btns.find((x) => x.dataset.setSub === k), t = b ? b.textContent.trim() : k, what = SET_SUB_INFO[k] || b?.title || "";
        return `<button class="dtile" data-sub-open="${k}" title="Open ${t}"><span class="dt-h"><b>${t}</b></span>` +
          `<span class="dt-band" title="${what}">${what}</span></button>`;
      }).join("") + `</div></div>`).join("")}</div></section>`;
  box.addEventListener("click", (e) => {
    const t = e.target.closest("[data-sub-open]");
    if (t) row.querySelector(`[data-set-sub="${t.dataset.subOpen}"]`)?.click();
  });
  row.after(box);
  row.subBox = box;
  // a sub-page key hidden by the state (TX of a VFO that cannot transmit): its tile too
  const syncHidden = () => { for (const b of btns) { const t = box.querySelector(`[data-sub-open="${b.dataset.setSub}"]`); if (t) t.hidden = b.hidden; } };
  new MutationObserver(syncHidden).observe(row, { subtree: true, attributes: true, attributeFilter: ["hidden"] });
  syncHidden();
  // never opened (or left on the tiles) → the tiles
  const saved = recall(`setSub_${page}`);
  if (!saved || saved === `${page}:home`) showSetSub(`${page}:home`);
}

/** Called at the end of showSetTab() (app.js): the category panels (home) or the keys of the open category. */
function renderSetCats() {
  const open = document.querySelector("#settingsCard [data-set-panel]:not([hidden])");
  const page = open ? open.dataset.setPanel : "home", home = !open, cat = setCatOf(page);
  if (cat && setCatLast[cat.id] !== page) { setCatLast[cat.id] = page; store(`setCatLast_${cat.id}`, page); }
  $("setCats").hidden = !home;
  $("setTabs").closest(".amsat-head").hidden = home;
  $("setCatName").textContent = cat ? cat.title : "";
  $("setCatName").style.color = cat ? cat.color : "";
  for (const b of $("setTabs").querySelectorAll("button[data-set-tab]")) {
    const c = setCatOf(b.dataset.setTab);
    b.hidden = !!c && c !== cat;
  }
  for (const row of setSubRows) {
    const page = setSubPage(row);
    const sub = !!document.querySelector(`#settingsCard [data-set-subpanel^="${page}:"]:not([hidden])`);
    row.hidden = !sub;
    if (row.subBox) row.subBox.hidden = sub;
  }
}
renderSetCats();
