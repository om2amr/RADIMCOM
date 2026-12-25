// DECODERS › GRAVES › HISTORY: the echoes of the last 48 hours (meteor_hist.py) in pages of MTH_N, newest first,
// in the ECHOES table (source 48 H); the detail of the one clicked beside it. The kinds and the min SNR are filtered by
// the server (a page is always full). The first page is fetched again every MTH_REFRESH_MS while it is shown (new
// echoes come on top); an older page stays as it is until NEWER / OLDER or another filter.
// Hooks in app.js: mtSrcList -> mtHistList() for the source "live" (48 H).

const MTH_N = 100, MTH_REFRESH_MS = 5000;
var mtHist = { page: 0, pages: 1, total: 0, events: null, key: "", sig: "", at: 0, busy: false, err: "" };
/** The echoes of the page shown, oldest first (as the other sources), null while the first page loads. */
function mtHistList() { return mtHist.events; }
const mthShown = () => mtShown() && recall("mtTab") === "hist" && mtView.src === "live" && !document.hidden;

async function mthLoad(force = false) {
  const v = mtVfo();
  if (!v || mtHist.busy) return;
  const min = Number($("mtMinSnr").value) || 0, kind = mtFilt();
  const key = `${v.base}|${kind}|${min}|${mtHist.page}`;
  if (!force && key === mtHist.key && (mtHist.page > 0 || Date.now() - mtHist.at < MTH_REFRESH_MS)) return;
  mtHist.busy = true;
  try {
    const j = await fetch(v.base + `/api/meteors/hist?page=${mtHist.page}&n=${MTH_N}&kind=${encodeURIComponent(kind)}&min=${min}`).then((r) => r.json());
    if (v !== mtVfo()) return;
    if (!Array.isArray(j.events)) throw new Error(j.error || "no answer");
    const ev = j.events.slice().reverse();
    const sig = JSON.stringify(ev.map((e) => [e.ts, e.det, e.sat && [e.sat.name, e.sat.sure, e.sat.span], e.air && e.air.hex, !!e.head]));
    const changed = key !== mtHist.key || sig !== mtHist.sig || j.page !== mtHist.page;
    Object.assign(mtHist, { page: j.page, pages: j.pages, total: j.total, at: Date.now(), err: j.error || "",
      key: `${v.base}|${kind}|${min}|${j.page}` });
    if (changed) {
      mtHist.events = ev;
      mtHist.sig = sig;
      mtView.ver++;                       // the table again (mtTable: another key)
      if (mtData) mtTable(mtData);
    }
  } catch (x) {
    mtHist.err = `history: ${x.message || x}`;
    if (!mtHist.events) mtHist.events = [];
  } finally {
    mtHist.busy = false;
    mthShow();
  }
}
/** The pager: shown with 48 H only. */
function mthShow() {
  const on = mtView.src === "live";
  $("mtPg").hidden = !on;
  if (!on) return;
  $("mtPgNew").disabled = mtHist.page <= 0;
  $("mtPgOld").disabled = mtHist.page >= mtHist.pages - 1;
  const t = mtHist.err || `${mtHist.page + 1} / ${mtHist.pages} · ${mtHist.total} in 48 h`;
  if ($("mtPgT").textContent !== t) $("mtPgT").textContent = t;
  $("mtPgT").title = mtHist.err ? mtHist.err : `Page ${mtHist.page + 1} of ${mtHist.pages}, ${MTH_N} echoes a page, newest first; ` +
    `${mtHist.total} echoes of the kinds shown in the last 48 hours (each with its detail and sound, kept on disk)`;
}
function mthGo(page) {
  mtHist.page = Math.max(0, Math.min(mtHist.pages - 1, page));
  mthLoad(true);
}
$("mtPgNew").addEventListener("click", () => mthGo(mtHist.page - 1));
$("mtPgOld").addEventListener("click", () => mthGo(mtHist.page + 1));
// another kind, min SNR or source: from the first page (app.js has drawn the old page with the new filter meanwhile)
$("mtFilt").addEventListener("click", (e) => { if (e.target.closest("[data-kind]")) mthGo(0); });
$("mtMinSnr").addEventListener("input", () => mthGo(0));
$("mtSrc").addEventListener("click", (e) => { if (e.target.closest("[data-src]")) { mthShow(); if (mtView.src === "live") mthGo(0); } });
$("mtDay").addEventListener("change", () => mthShow());
$("mtTabs").addEventListener("click", () => { if (mthShown()) mthLoad(true); });
setInterval(() => { if (mthShown()) mthLoad(); }, 1000);
mthShow();
