"use strict";
// WSPR and HFDL GLOBES (DECODERS › WSPR, DECODERS › HFDL › MAP): their maps as the globe of globe.js, over the Leaflet
// maps #wsprMap and #hfdlMap (which stay under it without their tiles). Built when the map is first drawn.
// Uses app.js globals: $, escHtml, satFetch, ft8Spread, ft8GridOn, wsprSt, wsprSel, wsprQth, wsprMap, wsprPopup,
// wsprSelect, renderWsprMap, hfdlAc, hfdlSel, hfdlMap, hfdlMapLayers, hfdlStations, hfdlLast, hfdlAcList, hfdlPos,
// hfdlTrack, hfdlHeading, hfdlPopup, hfdlSelect, renderHfdlMap, HFDL_OLD_S; globe.js: Globe; ft8globe.css: .fg-tri.

/** Takes the tiles and the other overlays (the precipitation radar, the locator grid) off a Leaflet map under a globe:
 *  nothing downloaded or drawn for it; keep = its layer groups of marks, which its code still fills. */
function dgNoTiles(map, keep) {
  if (!map) return;
  const off = [];
  map.eachLayer((l) => { if (l instanceof L.TileLayer || (l instanceof L.LayerGroup && !keep.includes(l))) off.push(l); });
  for (const l of off) map.removeLayer(l);
}
const dgTri = (c) => `<b class="fg-tri" style="color:${c}">▲</b>`;
const DG_SUN = "globe: drag to turn, wheel to zoom · light gray band = gray line (sun 0 to −6°), darker to −18° = night · land © Natural Earth";

// ---------- WSPR ----------

const wsprGlobe = new Globe($("wsprMap"), {
  view: "wsprGlobeView",
  home: () => wsprQth,
  qth: () => wsprQth,
  grid: () => ft8GridOn,                          // GRID of the FT8 map, as the WSPR map had it
  allZoom: 3,
  items: () => {
    const now = Date.now() / 1000;
    return [...wsprSt.values()].filter((s) => s.lat != null).map((s) => {
      const sel = s.call === wsprSel, snr = s.snr;
      return { key: s.call, label: s.call, lat: ft8Spread(s)[0], lon: ft8Spread(s)[1], sel, rank: sel ? 2 : 0, ts: s.ts,
        col: sel ? "#ff4b3c" : "#4ade80", lblCol: "rgba(74,222,128,0.7)", lblTxt: "#d9ffe6", old: now - s.ts > 1800,
        fresh: s.fresh && Date.now() - s.fresh < 20000,
        chip: Number.isFinite(snr) ? { t: `${snr < 0 ? "-" : "+"}${String(Math.abs(snr)).padStart(2, "0")}`,
          col: snr >= -10 ? "#4ade80" : snr >= -20 ? "#f5b942" : "#ff7b7b" } : null };
    });
  },
  pick: (key) => wsprSelect(key, false),
  blank: () => { if (wsprSel != null) { wsprSel = null; renderWsprMap(); } },
  pop: (key) => { const s = wsprSt.get(key); return s ? wsprPopup(s) : ""; },
  note: (m) => { $("wsprMapNote").textContent = m; },
});

/** Called at the end of every redraw of the WSPR map (app.js drawWsprMap). */
async function wsprGlobeDraw() {
  if (!wsprGlobe.ok) return;
  if (!wsprGlobe.el) {
    if (!(await wsprGlobe.build())) return;
    dgNoTiles(wsprMap, wsprMapLay ? [wsprMapLay.path, wsprMapLay.st] : []);
  }
  if (wsprGlobe.popKey && wsprGlobe.popKey !== wsprSel) wsprGlobe.popKey = null;
  if (wsprGlobe.popKey) wsprGlobe.popFill(); else wsprGlobe.pop.hidden = true;
  $("wsprMapNote").innerHTML = `${dgTri("#4ade80")} = WSPR station · ${dgTri("#ff4b3c")} = selected · filled chip = our report (SNR we hear the station with) · ` +
    `pale = not heard for 30 min · position = centre area of the locator · ${DG_SUN}`;
  wsprGlobe.later();
}

/** Called by wsprSelect (a click on a station or on a row of the list): its popup, the globe turned to it when asked. */
function wsprGlobeSelect(call, pan) {
  if (!wsprGlobe.el) return;
  wsprGlobe.popup(call, pan);
}

// ---------- HFDL ----------

let dgHfdlQth = null;
const DG_HFDL_LIFT = 40;                          // the flight level drawn × 40: FL350 = 10.7 km → 430 km above the globe

/** Height drawn above the globe (km) of an HFDL aircraft: its flight level (from ADS-B) × DG_HFDL_LIFT, 0 = unknown / on
 *  the ground (then it stays on the ground, with no stem). */
const dgHfdlAlt = (ac) => (ac && ac.found && !ac.ground && ac.alt_ft > 0 ? ac.alt_ft * 0.0003048 * DG_HFDL_LIFT : 0);

const hfdlGlobe = new Globe($("hfdlMap"), {
  view: "hfdlGlobeView",
  home: () => dgHfdlQth || { lat: 45, lon: 0 },
  qth: () => dgHfdlQth,
  allZoom: 0,                                     // the labels always, as on the map (an overlapping one left out)
  items: () => {
    const heard = new Set((hfdlLast.heard || []).map((h) => h.id)), now = Date.now() / 1000, out = [];
    // ground stations: green = heard, grey = not heard
    for (const s of hfdlStations) {
      if (s.lat == null || s.lon == null) continue;
      const h = heard.has(s.id);
      out.push({ key: `gs:${s.id}`, label: s.name, lat: s.lat, lon: s.lon, shape: "gs", col: h ? "#3cf07c" : "#6b7380", rank: h ? -1 : -2, tip: true,
        lblCol: h ? "rgba(60,240,124,0.6)" : null });
    }
    // aircraft with a position: turned to the heading, label = flight + type, the white track of the positions sent over HFDL
    for (const a of hfdlAcList()) {
      const p = a.pts.length && hfdlPos(a);
      if (!p) continue;
      const sel = a.key === hfdlSel, type = a.ac && a.ac.found && a.ac.type;
      out.push({ key: a.key, label: `${a.flight || a.reg || a.hex}${type ? ` ${type}` : ""}`, lat: p.lat, lon: p.lon, shape: "plane",
        alt: dgHfdlAlt(a.ac), hdg: hfdlHeading(a) ?? 0, sel, rank: sel ? 3 : 1, ts: a.last,
        col: sel ? "#ff4b3c" : now - a.last > HFDL_OLD_S ? "#8a929c" : "#ffd84a",
        track: hfdlTrack(a).map((q) => [q.lat, q.lon]), trackCol: sel ? "#ff4b3c" : "#fff", trackW: sel ? 2.5 : 1.5 });
    }
    return out;
  },
  // the stem of a raised aircraft: from its point on the ground (the end of its track, a dot) up to it, as the satellites
  draw: (g, G) => {
    g.lineWidth = 1.2;
    for (const it of G.items) {
      if (!it.alt || it.p.z <= 0) continue;
      const d = G.proj(it.lat, it.lon);
      if (d.z <= 0) continue;
      g.strokeStyle = g.fillStyle = it.sel ? "rgba(255,75,60,0.9)" : "rgba(255,216,74,0.7)";
      g.beginPath(); g.moveTo(d.x, d.y); g.lineTo(it.p.x, it.p.y); g.stroke();
      g.beginPath(); g.arc(d.x, d.y, 1.8, 0, 2 * Math.PI); g.fill();
    }
  },
  pick: (key) => (key.startsWith("gs:") ? hfdlGlobe.popup(key) : hfdlSelect(key, false)),
  blank: () => { if (hfdlSel != null) { hfdlSel = null; renderHfdlMap(); } },
  pop: (key) => {
    if (key.startsWith("gs:")) {
      const s = hfdlStations.find((x) => `gs:${x.id}` === key);
      if (!s) return "";
      const h = (hfdlLast.heard || []).some((x) => x.id === s.id);
      return `<b>${escHtml(s.name)}</b>${h ? " · heard" : ""}<br>${s.freqs_khz.map(Math.round).join(" ")} kHz`;
    }
    const a = hfdlAc.get(key);
    return a ? hfdlPopup(a) : "";
  },
  note: (m) => { $("hfdlMapNote").textContent = m; },
});

/** Called at the end of every redraw of the HFDL map (app.js renderHfdlMap). */
async function hfdlGlobeDraw() {
  if (!hfdlGlobe.ok) return;
  if (!hfdlGlobe.el) {
    try {
      const s = await satFetch("/api/location");
      if (s && Number.isFinite(s.lat) && Number.isFinite(s.lon) && (s.lat || s.lon)) dgHfdlQth = { lat: s.lat, lon: s.lon };
    } catch { /* server unreachable: no QTH */ }
    if (!(await hfdlGlobe.build())) return;
    dgNoTiles(hfdlMap, hfdlMapLayers ? [hfdlMapLayers.gs, hfdlMapLayers.tracks, hfdlMapLayers.planes] : []);
  }
  if (hfdlGlobe.popKey && !hfdlGlobe.popKey.startsWith("gs:") && hfdlGlobe.popKey !== hfdlSel) hfdlGlobe.popKey = null;
  if (hfdlGlobe.popKey) hfdlGlobe.popFill(); else hfdlGlobe.pop.hidden = true;
  const n = hfdlGlobe.o.items().filter((i) => i.shape === "plane").length;
  $("hfdlMapNote").innerHTML = `${n} aircraft with a position · ${dgTri("#3cf07c")} HFDL ground stations (green = heard) · ` +
    `white trail = positions sent over HFDL · aircraft raised by its FL from ADS-B (height not to scale: × ${DG_HFDL_LIFT}) · red = selected · grey = no message for an hour · ${DG_SUN}`;
  hfdlGlobe.later();
}

/** Called by hfdlSelect (the map list, AIRCRAFT position link, a click on an aircraft): its popup, turned to it. */
function hfdlGlobeSelect(key, pan) {
  if (!hfdlGlobe.el) return;
  hfdlGlobe.popup(key, pan);
}

$("ft8GridKey").addEventListener("click", () => wsprGlobe.later());
