// DECODERS tab: the decoders sorted into categories (HAM, AIR, SEA, WEATHER, UTILITY) and groups inside them.
// The "home" page shows one panel per category in the STATION look (.sdg-b, its own colour and icon, like the sources of
// RCTRL › SETTINGS); each decoder is a tile in it (band, what it gives, a LED: green = running). A click on a tile opens
// that decoder, a click on the panel head opens its running decoder, else the one last opened in it, else its first.
// On a decoder page the key row shows only the decoders of its category and a ◀ DECODERS key back to the panels;
// that key carries the green bar / dot of a decoder running / with a new message in another category.
// Costs nothing while idle: it only re-renders with renderDecTab() (app.js), on a page or decoder change.

const DEC_CATS = [
  { id: "ham", title: "HAM", note: "Amateur digital modes, packet, satellites", color: "#e07cff", ico: "ant", groups: [
    ["WEAK SIGNAL", ["ft8", "wspr", "q65", "msk144"]], ["TEXT", ["cw", "rtty"]], ["IMAGE", ["sstv"]], ["DATA · SAT", ["packet", "bpsk"]]] },
  { id: "air", title: "AIR", note: "Aircraft: positions and datalink", color: "#6cc6ff", ico: "air", groups: [
    ["POSITION", ["adsb"]], ["DATALINK", ["acars", "vdl2", "hfdl"]]] },
  { id: "sea", title: "SEA", note: "Ships and maritime safety", color: "#2fd4b4", ico: "sea", groups: [
    ["POSITION", ["ais"]], ["SAFETY", ["navtex"]]] },
  { id: "wx", title: "WEATHER", note: "Radiosondes, weather charts and satellite pictures", color: "#d4e157", ico: "wx", groups: [
    ["SONDES", ["sonde"]], ["CHARTS", ["wefax", "lrpt"]]] },
  { id: "util", title: "UTILITY", note: "Pagers, sensors, radar, mobile cells, TETRA, GPS", color: "#ff8a65", ico: "util", groups: [
    ["PAGING", ["pocsag"]], ["SENSORS", ["ism"]], ["RADAR", ["meteor"]], ["MOBILE", ["cellscan", "tetra"]], ["GNSS", ["gnss"]]] },
];
for (const c of DEC_CATS) c.keys = c.groups.flatMap(([, k]) => k);
// the tile of a decoder: where it is heard, what it gives
const DEC_INFO = {
  ft8: ["HF – 6 m", "15 s weak signal, QSO, TX"], wspr: ["HF", "2 min beacons, propagation"],
  q65: ["VHF – µW", "EME, scatter; JT65 too"], msk144: ["6 m · 2 m", "Meteor scatter"],
  cw: ["HF – VHF", "Skimmer, every station in view"], rtty: ["HF", "Baudot: ham, DWD weather"],
  sstv: ["14.230 · ISS 145.800", "Slow-scan pictures"], packet: ["144.800 · satellites", "AX.25, APRS map"],
  bpsk: ["Satellites", "FUNcube, BPSK telemetry"],
  adsb: ["1090 MHz", "Aircraft positions, map"], acars: ["VHF 131 MHz", "Airline messages"],
  vdl2: ["VHF 136 MHz", "Digital ACARS"], hfdl: ["HF 2 – 22 MHz", "Aircraft datalink over HF"],
  ais: ["161.975 · 162.025", "Ships, map"], navtex: ["518 · 490 kHz", "Maritime safety messages"],
  sonde: ["400 – 406 MHz", "Radiosondes: track, landing"], wefax: ["HF · DWD 7880 kHz", "Weather charts"],
  lrpt: ["137.9 · 137.1 MHz", "Meteor-M satellite pictures"],
  pocsag: ["VHF · UHF", "Pager messages"], ism: ["433 · 868 MHz", "Weather stations, sensors"],
  meteor: ["143.050 MHz", "Meteor echoes of GRAVES"],
  cellscan: ["700 – 960 MHz", "GSM, LTE, NB-IoT: cell info"],
  tetra: ["380 – 470 MHz", "TETRA: cell, clear calls, SDS"],
  gnss: ["1575.42 MHz", "GPS: position, time, satellites"],
};
// line icons of the category panels (16 × 16, as SDG_ICO)
const DEC_CAT_ICO = {
  ant: '<path d="M8 6.5v8M5.2 14.5h5.6"/><circle cx="8" cy="5" r="1.2"/><path d="M5.2 2.4a3.8 3.8 0 0 0 0 5.2M10.8 2.4a3.8 3.8 0 0 1 0 5.2"/>',
  air: '<path d="M8 1.6c.6 0 .9.7.9 1.5v3.4l5 2.7v1.4l-5-1.4v2.6l1.5 1.1v1.1L8 13.4l-2.4.6v-1.1l1.5-1.1V9.2l-5 1.4V9.2l5-2.7V3.1c0-.8.3-1.5.9-1.5z"/>',
  sea: '<circle cx="8" cy="3.2" r="1.4"/><path d="M8 4.6v9.6M5.4 6.8h5.2M2.6 9.4a5.4 5.4 0 0 0 10.8 0M2.6 9.4l-1.1 1.1M13.4 9.4l1.1 1.1"/>',
  wx: '<path d="M4.6 12.4h7a2.7 2.7 0 0 0 .3-5.4 3.9 3.9 0 0 0-7.5-.7 3.1 3.1 0 0 0 .2 6.1z"/>',
  util: '<rect x="2.5" y="3" width="11" height="10" rx="1.5"/><path d="M5 6.5h6M5 9.5h3.5"/>',
};
const decCatOf = (key) => DEC_CATS.find((c) => c.keys.includes(key));
const decCatTitle = (key) => (DEC_PAGES.find((p) => p.key === key) || { title: key }).title;
const decCatLast = {};   // the page last opened in each category (decCatLast_<id>, one for all VFOs)
for (const c of DEC_CATS) decCatLast[c.id] = recall(`decCatLast_${c.id}`);

(() => {
  // the key row: the keys sorted by category (no separators: one category is shown at a time), ◀ DECODERS first
  const row = $("decPages");
  const keys = Object.fromEntries([...row.querySelectorAll("button[data-page]")].map((b) => [b.dataset.page, b]));
  const back = document.createElement("button");
  back.id = "decCatBack";
  back.className = "key small dec-back";
  back.textContent = "◀ DECODERS";
  back.title = "Back to all decoders (the categories)";
  back.addEventListener("click", () => setDecPage("home"));
  const cat = document.createElement("span");
  cat.id = "decCatName";
  cat.className = "dec-cat-name";
  row.replaceChildren(back, cat, ...DEC_CATS.flatMap((c) => c.keys.map((k) => keys[k]).filter(Boolean)));

  // the category panels of the home page, under the key row; a panel grows with its number of tiles
  const box = document.createElement("div");
  box.id = "decCats";
  box.className = "dec-cats";
  box.hidden = true;
  box.innerHTML = DEC_CATS.map((c) => {
    const n = c.keys.length;
    return `<section class="sdg-b dcat" data-cat="${c.id}" style="--bc:${c.color};--n:${n}">` +
      `<div class="dcat-head" title="Open ${c.title}"><i class="sdg-ico"><svg viewBox="0 0 16 16">${DEC_CAT_ICO[c.ico]}</svg></i>` +
      `<b>${c.title}</b><small>${c.note}</small></div>` +
      `<div class="dcat-groups">${c.groups.map(([g, ks]) => `<div class="dgrp" style="--n:${ks.length}"><small>${g}</small><div class="dgrp-t">` +
        ks.map((k) => { const [band, what] = DEC_INFO[k] || ["", ""];
          return `<button class="dtile" data-page="${k}"><span class="dt-h"><b>${decCatTitle(k)}</b><i class="dt-led"></i></span>` +
            `<span class="dt-band" title="${band}">${band}</span><span class="dt-what" title="${what}">${what}</span></button>`; }).join("") +
      `</div></div>`).join("")}</div></section>`;
  }).join("");
  box.addEventListener("click", (e) => {
    const t = e.target.closest("[data-page]");
    if (t) { setDecPage(t.dataset.page); return; }
    const h = e.target.closest(".dcat-head");
    if (!h) return;
    const c = DEC_CATS.find((x) => x.id === h.parentElement.dataset.cat);
    setDecPage(c.keys.find((x) => decRunning(x)) || (c.keys.includes(decCatLast[c.id]) ? decCatLast[c.id] : c.keys[0]));
  });
  document.querySelector("#decPane .dec-head").after(box);
})();

/** Called at the end of renderDecTab(): the category panels (home) or the keys of the open category. */
function renderDecCats() {
  const home = decPage === "home", cat = decCatOf(decPage);
  if (cat && decCatLast[cat.id] !== decPage) { decCatLast[cat.id] = decPage; store(`decCatLast_${cat.id}`, decPage); }
  $("decCats").hidden = !home;
  $("decPane").querySelector(".dec-head").hidden = home;
  $("decCatName").textContent = cat ? cat.title : "";
  $("decCatName").style.color = cat ? cat.color : "";
  let otherRun = false, otherNew = false;
  for (const b of $("decPages").querySelectorAll("button[data-page]")) {
    const mine = !!cat && cat.keys.includes(b.dataset.page);
    b.hidden = !mine;
    if (!mine) { otherRun = otherRun || decRunning(b.dataset.page); otherNew = otherNew || decNewPages.has(b.dataset.page); }
  }
  const back = $("decCatBack");
  back.classList.toggle("running", otherRun);
  back.classList.toggle("new", otherNew);
  if (!home) return;
  for (const p of $("decCats").children) {
    let run = false;
    for (const t of p.querySelectorAll(".dtile")) {
      const k = t.dataset.page, na = decUnavailable(k), r = decRunning(k);
      run = run || r;
      t.classList.toggle("run", r);
      t.classList.toggle("new", decNewPages.has(k));
      t.classList.toggle("na", !!na);
      t.title = na || (r ? `${decCatTitle(k)} is running (only one decoder at a time)` : `Open ${decCatTitle(k)}`);
    }
    p.classList.toggle("lit", run);
  }
}
renderDecTab();
