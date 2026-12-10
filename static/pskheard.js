// HEARD US (DECODERS › FT8, the map bar key PSK REPORTER: off = WE HEARD, on = HEARD US): where our signal was heard, from PSK Reporter (pskheard.py,
// GET /api/pskheard, cached 5 min for the whole station). In HEARD US the FT8 map shows the receivers that reported our
// callsign, as round marks coloured by the SNR they heard us with, for the time window of the map (10 min … 24 h),
// in place of the stations we heard. Asked once a minute while it is shown; nothing runs in WE HEARD.
// Uses app.js / ft8tx.js globals: $, store, recall, escHtml, ft8Map, ft8Win, ft8Shown, ft8Ago, ft8MapLay, ft8tx.

var pskhData = null, pskhLay = null, pskhAt = 0, pskhBusy = false;
var pskhMode = recall("ft8MapMode") === "tx" ? "tx" : "rx";
const PSKH_POLL_MS = 60000;

const pskhShown = () => pskhMode === "tx" && ft8Shown() && $("ft8MapBox").offsetParent !== null;
const pskhCls = (snr) => (snr == null ? "s-lo" : snr >= 0 ? "s-hi" : snr >= -12 ? "s-mid" : "s-lo");
const pskhSnr = (snr) => (snr == null ? "" : `${snr < 0 ? "-" : "+"}${String(Math.abs(snr)).padStart(2, "0")}`);
const pskhCol = { "s-hi": "#4ade80", "s-mid": "#f5b942", "s-lo": "#ff7b7b" };

function pskhSetMode(m) {
  pskhMode = m;
  store("ft8MapMode", m);
  const k = $("ft8MapMode").firstElementChild;       // one key PSK REPORTER: off = our stations, on = PSK Reporter
  k.dataset.mm = m;
  k.classList.toggle("on", m === "tx");
  $("ft8MapBox").classList.toggle("heard-us", m === "tx");
  pskhLayers();
  if (m === "tx") pskhLoad(true);
}
$("ft8MapMode").addEventListener("click", (e) => { if (e.target.closest("[data-mm]")) pskhSetMode(pskhMode === "tx" ? "rx" : "tx"); });

/** Our stations (WE HEARD) or the receivers (HEARD US) on the map. */
function pskhLayers() {
  if (typeof ft8Map === "undefined" || !ft8Map || typeof L === "undefined" || !ft8MapLay) return;
  if (!pskhLay) pskhLay = L.layerGroup();
  const tx = pskhMode === "tx";
  // (the path to the station of the running QSO stays in both)
  if (tx) ft8Map.removeLayer(ft8MapLay.st); else if (!ft8Map.hasLayer(ft8MapLay.st)) ft8MapLay.st.addTo(ft8Map);
  if (tx) { if (!ft8Map.hasLayer(pskhLay)) pskhLay.addTo(ft8Map); pskhDraw(); } else ft8Map.removeLayer(pskhLay);
}

async function pskhLoad(force = false) {
  if (pskhBusy || !pskhShown() || (!force && Date.now() - pskhAt < PSKH_POLL_MS - 2000)) return;
  pskhBusy = true;
  pskhAt = Date.now();
  try {
    const call = (typeof ft8tx !== "undefined" && ft8tx && ft8tx.my_call) || "";
    const r = await fetch(`/api/pskheard${call ? `?call=${encodeURIComponent(call)}` : ""}`);
    const d = await r.json();
    pskhData = r.ok ? d : { rows: (pskhData && pskhData.rows) || [], error: d.error || `HTTP ${r.status}` };
  } catch (e) { pskhData = { rows: (pskhData && pskhData.rows) || [], error: e.message }; }
  finally { pskhBusy = false; }
  pskhLayers();
}

/** The amateur band of the active VFO's dial ("20m"), "" off the bands: WE HEARD and HEARD US show only that band. */
function ft8BandNow() {
  return typeof ft8TxBand === "function" && typeof st !== "undefined" && st ? ft8TxBand(st.tune_hz || 0) : "";
}

/** The rows of the map window (ft8Win) on the band of the dial, newest first. */
function pskhRows() {
  const now = Date.now() / 1000, band = ft8BandNow();
  return pskhData ? pskhData.rows.filter((r) => now - r.ts <= ft8Win && (!band || r.band === band)) : [];
}

/** The text of a receiver: the map tooltip, the globe popup (ft8globe.js). */
const pskhTipHtml = (r) => `<b>${escHtml(r.call)}</b>${r.grid ? ` ${escHtml(r.grid)}` : ""} heard us <span class="ft8-rx ${pskhCls(r.snr)}">${pskhSnr(r.snr)}</span>` +
  `${r.n > 1 ? ` (best ${pskhSnr(r.best)}, ${r.n}×)` : ""}<br>${escHtml(r.band)} ${escHtml(r.mode)}` +
  `${r.km != null ? ` · ${r.km.toLocaleString("en")} km` : ""} · ${ft8Ago(r.ts)} ago${r.cty ? `<br>${escHtml([r.region, r.cty].filter(Boolean).join(", "))}` : ""}`;

function pskhDraw() {
  const d = pskhData, info = $("ft8HeardInfo");
  if (!pskhLay) return;
  pskhLay.clearLayers();
  if (typeof ft8GlobeDraw === "function") ft8GlobeDraw();   // the globe (ft8globe.js)
  if (!d) { info.textContent = "asking PSK Reporter…"; return; }
  const rows = pskhRows();
  for (const r of rows) {
    if (r.lat == null) continue;
    L.circleMarker([r.lat, r.lon], { radius: 5, weight: 1.5, color: "#000", fillColor: pskhCol[pskhCls(r.snr)], fillOpacity: .9 })
      .bindTooltip(pskhTipHtml(r))
      .addTo(pskhLay);
  }
  const win = ft8Win >= 3600 ? `${ft8Win / 3600} h` : `${ft8Win / 60} min`;
  const ctys = new Set(rows.map((r) => r.cty).filter(Boolean));
  const best = rows.reduce((b, r) => (r.km != null && (!b || r.km > b.km) ? r : b), null);
  info.classList.toggle("err", !!d.error);
  const band = ft8BandNow();
  info.textContent = d.error ? `PSK Reporter: ${d.error}` : rows.length
    ? `${band ? `${band} · ` : ""}heard by ${rows.length} · ${ctys.size} countr${ctys.size === 1 ? "y" : "ies"}${best ? ` · best ${best.km.toLocaleString("en")} km ${best.call}` : ""}`
    : `nobody reported us${band ? ` on ${band}` : ""} in ${win}`;
  info.title = `${d.call ? `${d.call}${d.my_grid ? ` from ${d.my_grid}` : ""}: ` : ""}${info.textContent}\n` +
    `PSK Reporter, read ${d.ok ? ft8Ago(d.ok) + " ago" : "-"} (again at most every 5 min)\nround marks = receivers, green ≥ 0 dB, amber ≥ −12 dB, red below`;
}

$("ft8Win").addEventListener("click", () => setTimeout(() => { if (pskhMode === "tx") pskhDraw(); }));   // another time window

// the map is made late (the first time FT8 is shown): its layers set when it appears, then a poll while shown;
// another band on the dial redraws WE HEARD / HEARD US at once (the next decodes come only ~15 s later)
let pskhBand = null;
setInterval(() => {
  const band = ft8BandNow();
  if (band !== pskhBand) {
    pskhBand = band;
    if (pskhMode === "tx") pskhDraw(); else if (typeof ft8Shown === "function" && ft8Shown()) renderFt8Map();
  }
  if (pskhMode !== "tx" || document.hidden) return;
  if (typeof ft8Map !== "undefined" && ft8Map && ft8MapLay && (!pskhLay || !ft8Map.hasLayer(pskhLay) || ft8Map.hasLayer(ft8MapLay.st))) pskhLayers();
  pskhLoad();
}, 5000);

pskhSetMode(pskhMode);
