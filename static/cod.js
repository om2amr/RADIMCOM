// ---------- COMPOSITE DECODER tab (COD key: group TOOLS in layout B, DECODE in A) ----------
// One tab for decoders that join the data of all VFOs (as the COMPOSITE MAP does for positions): a tree of pages on the
// left (tabtree.js, as DECODERS), one page on the right. The pages are placeholders for now (ISM, ADS-B).
// Loaded after app.js and tabtree.js; uses their globals ($, store, recall, setBodyTab, bodyTab, tabKey, MAP_ONLY,
// TAB_CLOSERS, tabTree, DEC_CAT_ICO). app.js calls codBodyTab(tab) from setBodyTab.
// Cost: nothing while the tab is closed; a page does its work (requests, timers, drawing) only between its opened()
// and closed().
//
// HOW TO ADD OR BUILD A PAGE (template)
// 1. One entry in COD_PAGES below: key (unique, short), cat (the DECODERS category it goes under in the tree: ham,
//    air, sea, wx, util), title (in the tree and on the frame), note (tooltip), and the functions of the page:
//      html()        the HTML of the page, once, when the tab is first opened: STATION blocks (.sdg-b in a .cod-grid)
//      opened(box)   the page is shown now: start polling / timers here (box = the page element)
//      closed(box)   the page is hidden now (another page, another tab): stop everything started in opened()
//      state()       optional: { run, tip } for the LED of the page in the tree (run = lit green)
// 2. The code of a bigger page goes into a file of its own (static/cod_<key>.js, its CSS in static/cod_<key>.css),
//    loaded after this file in index.html; it pushes its entry: COD_PAGES.push({ key: …, … }) before codInit() runs
//    (codInit runs on DOMContentLoaded, so any script tag after cod.js is in time).
// 3. The server part: a module of its own (cod_<key>.py with register(app) and /api/cod/<key>/…), registered in app.py
//    with the few lines the other modules use. Ask the server only while the page is shown (opened → closed).
// 4. Text never overflows its block: cut it with … and put the whole text into title="…".
// 5. Call codRefresh() when the state of a page changed (its LED in the tree).

// cat = the category of DECODERS (DEC_CATS of deccat.js: ham, air, sea, wx, util): the tree shows the pages under it,
// in the order, colour and icon of DECODERS
const COD_PAGES = [
  { key: "adsb", cat: "air", title: "ADS-B",
    note: "ADS-B: the aircraft from the ADS-B decoders of all VFOs (and FR24), joined into one list",
    html: () => codPlaceholder("ADS-B", "The aircraft from the ADS-B decoders of all VFOs, one list") },
  { key: "ism", cat: "util", title: "ISM",
    note: "ISM: the sensors and devices of 433 / 868 MHz heard on all VFOs, joined into one list",
    html: () => codPlaceholder("ISM", "The devices of 433 / 868 MHz from the ISM decoders of all VFOs, one list") },
];

/** A placeholder page: one STATION block that says what will be there. */
function codPlaceholder(title, what) {
  return `<div class="cod-grid"><div class="sdg-b cod-ph"><b>${title}</b><span class="v">Not built yet</span>` +
    `<span title="${what}">${what}</span></div></div>`;
}

let codPage = recall("codPage") || "", codShownPage = "", codTree = null;

// ---------- the key and the tab (one switch for the whole station, as COM) ----------
function codTabShown() { return recall("codOn") === "1"; }
function setCodOn(on) {
  store("codOn", on ? "1" : "0");
  if (on) setBodyTab("cod");
  else if (bodyTab === "cod") setBodyTab("scope");
  else renderCodKey();
}
function renderCodKey() {
  const on = codTabShown();
  $("codKey").classList.toggle("on", on);
  $("codTab").hidden = !on;
}
/** Called by setBodyTab (app.js) on every tab change. */
function codBodyTab(tab) {
  if (tab === "cod") store("codOn", "1");
  $("codPane").hidden = tab !== "cod";
  renderCodKey();
  codShow();
}
$("codKey").addEventListener("click", () => setCodOn(!(codTabShown() && bodyTab === "cod")));
TAB_CLOSERS.cod = setCodOn;      // the red × of the tab (app.js adds the × only to the tabs it knows: added here)
{
  const x = document.createElement("span");
  x.className = "tab-x"; x.textContent = "×"; x.title = "Close the tab (switches its key off)";
  $("codTab").append(x);
}

// ---------- the pages ----------
const codDef = (k) => COD_PAGES.find((p) => p.key === k);
const codBox = (k) => $("codPane").querySelector(`[data-cod-page="${CSS.escape(k)}"]`);

/** Opens a page (from the tree). */
function setCodPage(k) {
  if (!codDef(k)) return;
  codPage = k;
  store("codPage", k);
  codShow();
}
/** Shows the open page while the tab is shown; calls closed() / opened() of the pages that change. */
function codShow() {
  if (!codDef(codPage)) codPage = COD_PAGES[0] ? COD_PAGES[0].key : "";
  const want = $("codPane").hidden ? "" : codPage;
  if (want === codShownPage) return;
  const was = codDef(codShownPage);
  if (was) { codBox(was.key).hidden = true; if (was.closed) was.closed(codBox(was.key)); }
  codShownPage = want;
  const p = codDef(want);
  if (!p) return;
  let box = codBox(p.key);
  if (!box) {
    box = document.createElement("div");
    box.className = "cod-page";
    box.dataset.codPage = p.key;
    box.innerHTML = p.html ? p.html() : "";
    $("codPane").append(box);
  }
  box.hidden = false;
  if (p.opened) p.opened(box);
  codRefresh();
}
function codRefresh() { if (codTree) codTree.refresh(); }

function codInit() {
  codTree = tabTree({
    id: "codTree", pane: "codPane", label: "Composite decoder",
    groups: () => DEC_CATS.map((c) => ({ id: c.id, title: c.title, note: c.note, color: c.color, ico: DEC_CAT_ICO[c.ico], keep: true,
      items: COD_PAGES.filter((p) => p.cat === c.id).map((p) => ({ key: p.key, title: p.title, tip: p.note })) })).filter((g) => g.items.length),
    here: () => codPage,
    go: setCodPage,
    state: (k) => { const p = codDef(k); return p && p.state ? p.state() : null; },
  });
  renderCodKey();
  // the tab saved as open on this VFO: app.js restored the tabs before this file was loaded
  if (!MAP_ONLY && recall(tabKey()) === "cod" && codTabShown() && bodyTab !== "cod") setBodyTab("cod", false);
  else codShow();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", codInit); else codInit();
