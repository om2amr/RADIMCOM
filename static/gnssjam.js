// ---------- ADS-B › GNSS jamming watch (gnssjam.py): the GNSS chip beside the ADS-B info and the GNSS JAM layer of the MAP ----------
// Loaded after app.js / adsbehs.js and uses their globals ($, escHtml, store, recall, adsbMap, setAdsbView, renderAdsbView).
// app.js calls gjTake with the "gnss" part of the adsb event and of /api/adsb, and gjMapDraw from renderAdsbMap.

let gjData = null;
let gjLayer = null;
let gjOn = recall("adsbJam") === "1";
let gjWin = recall("adsbJamWin") === "24h" ? "24h" : "1h";

function gjTake(d) {
  gjData = d;
  gjChip();
  if (gjOn && typeof adsbView !== "undefined" && adsbView === "map") gjMapDraw();
}

/** The chip: aircraft heard in the last minute that report NACp, how many with a reduced / degraded GNSS. */
function gjChip() {
  const el = $("adsbGnss"), d = gjData;
  const n = d ? d.ok + d.reduced + d.degraded : 0;
  el.hidden = !n;
  if (!n) return;
  const bad = d.reduced + d.degraded;
  el.textContent = `GNSS ${bad ? `${bad}/${n} LOW` : `OK ${n}`}`;
  el.className = `gj-chip ${d.degraded ? "gj-bad" : d.reduced ? "gj-warn" : "gj-ok"}`;
  const who = d.bad.map((b) => `${b[1] || b[0]} ${b[2] === 2 ? "degraded" : "reduced"}`).join(", ");
  el.title = `GNSS accuracy the aircraft heard in the last minute report (NACp, NIC): ${d.ok} OK, ${d.reduced} reduced, ` +
    `${d.degraded} degraded${who ? ` (${who})` : ""}. Many low ones in one area = GNSS jamming. Click: the GNSS JAM layer of the MAP`;
}

function gjColor(c) {
  const n = c[2], red = c[4], low = c[3] + c[4];
  if (red && red / n > 0.1) return "#ff4b3c";
  if (low && low / n > 0.02) return "#ffb347";
  return "#3fbf5f";
}

/** The GNSS JAM layer: grid cells of the last hour / 24 h, coloured as gpsjam.org (> 10 % degraded red, > 2 % low amber). */
function gjMapDraw() {
  if (typeof adsbMap === "undefined" || !adsbMap) return;
  if (!gjLayer) gjLayer = L.layerGroup().addTo(adsbMap);
  gjLayer.clearLayers();
  if (!gjOn || !gjData) return;
  for (const c of gjData[gjWin === "24h" ? "cells_24h" : "cells_1h"]) {
    const col = gjColor(c);
    L.rectangle([[c[0], c[1]], [c[0] + 0.25, c[1] + 0.375]], { color: col, weight: 0.5, opacity: 0.5, fillColor: col,
      fillOpacity: col === "#3fbf5f" ? 0.12 : 0.3 })
      .bindTooltip(`GNSS ${gjWin}: ${c[2]} aircraft · ${c[3]} reduced · ${c[4]} degraded`, { sticky: true }).addTo(gjLayer);
  }
}

$("adsbJam").checked = gjOn;
$("adsbJamWin").value = gjWin;
$("adsbJam").addEventListener("change", () => { gjOn = $("adsbJam").checked; store("adsbJam", gjOn ? "1" : "0"); gjMapDraw(); });
$("adsbJamWin").addEventListener("change", () => { gjWin = $("adsbJamWin").value; store("adsbJamWin", gjWin); gjMapDraw(); });
$("adsbGnss").addEventListener("click", () => {
  gjOn = $("adsbJam").checked = true;
  store("adsbJam", "1");
  setAdsbView("map");
});
