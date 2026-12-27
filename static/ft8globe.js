"use strict";
// FT8 GLOBE (DECODERS › FT8, the STATIONS map): the stations heard (WE HEARD) or the receivers that heard us (HEARD US,
// pskheard.js) on the globe of globe.js, over the Leaflet map #ft8Map.
// Uses app.js globals: $, escHtml, ft8St, ft8Sel, ft8Qth, ft8Popup, ft8Spread, ft8RxOn, ft8GridOn, ft8Win, ft8Map,
// ft8Select, renderFt8Map; pskheard.js: pskhMode, pskhRows, pskhCls, pskhCol, pskhTipHtml; ft8tx.js: ft8tx,
// ft8TxAnswerCall, ft8TxLoc; globe.js: Globe.

const fg = { list: [], txSel: null, mode: "", infoSync: () => {} };
const fgTx = () => typeof pskhMode !== "undefined" && pskhMode === "tx";      // HEARD US
const fgChip = (snr) => (Number.isFinite(snr) ? { t: `${snr < 0 ? "-" : "+"}${String(Math.abs(snr)).padStart(2, "0")}`,
  col: snr >= 0 ? "#4ade80" : snr >= -12 ? "#f5b942" : "#ff7b7b" } : null);

const fgGlobe = new Globe($("ft8Map"), {
  view: "ft8GlobeView",
  home: () => ft8Qth,
  qth: () => ft8Qth,
  grid: () => ft8GridOn,
  items: fgItems,
  draw: (g, G) => fgTxPath(g, G),
  pick: (key) => {
    if (fgTx()) { fg.txSel = key; fgGlobe.popup(key); }   // HEARD US: the receiver's popup and the path to it
    else ft8Select(key, false);
  },
  blank: () => {                                  // like a click on the map
    if (fgTx()) fg.txSel = null;
    else if (ft8Sel != null) { ft8Sel = null; renderFt8Map(); }
  },
  dbl: (key) => { if (!fgTx() && typeof ft8TxAnswerCall === "function") ft8TxAnswerCall(key); },   // calls the station
  pop: (key) => {
    if (fgTx()) {
      const r = typeof pskhRows === "function" && pskhRows().find((x) => x.call === key);
      return r ? pskhTipHtml(r) : "";
    }
    const s = ft8St.get(key);
    return s ? ft8Popup(s) : "";
  },
  note: (m) => { $("ft8MapNote").textContent = m; },
});

/** The marks of the mode: WE HEARD = the stations we heard (triangles, spread in their square like on the map),
 *  HEARD US = the receivers that reported us to PSK Reporter (dots coloured by the SNR they heard us with). */
function fgItems() {
  if (fgTx()) {
    const rows = typeof pskhRows === "function" ? pskhRows() : [];
    return rows.filter((r) => r.lat != null).map((r) => {
      const sel = r.call === fg.txSel, col = pskhCol[pskhCls(r.snr)];
      return { key: r.call, label: r.call, lat: r.lat, lon: r.lon, shape: "dot", chip: fgChip(r.snr), col, lblCol: col,
        ring: sel ? "#ff4b3c" : null, sel, rank: sel ? 2 : 0, ts: r.ts };
    });
  }
  const now = Date.now() / 1000;
  return fg.list.map((s) => {
    const [lat, lon] = ft8Spread(s), sel = s.call === ft8Sel;
    return { key: s.call, label: s.call, lat, lon, chip: ft8RxOn ? fgChip(s.snr) : null, sel, rank: sel ? 2 : s.cq ? 1 : 0, ts: s.ts,
      col: sel ? "#ff4b3c" : s.cq ? "#4ade80" : "#5fd7ff", old: now - s.ts > Math.min(ft8Win / 2, 1800),
      lblCol: s.cq ? "rgba(74,222,128,0.7)" : "rgba(95,215,255,0.55)", lblTxt: s.cq ? "#d9ffe6" : null,
      fresh: s.fresh && Date.now() - s.fresh < 20000 };
  });
}

/** FT8 TX: the orange dashed great circle to the station we call, a ring and its call at the end (as ft8TxMapPath of
 *  ft8tx.js draws on the map), in WE HEARD and HEARD US. */
function fgTxPath(g, G) {
  const t = typeof ft8tx !== "undefined" ? ft8tx : null;
  if (!t || !t.dx || !ft8Qth || ["done", "idle"].includes(t.state)) return;
  const s = ft8St.get(t.dx);
  const loc = s && s.lat != null ? null : typeof ft8TxLoc === "function" ? ft8TxLoc(t.dx_grid) : null;
  const pos = s && s.lat != null ? ft8Spread(s) : loc ? [loc.lat, loc.lon] : null;   // at its triangle, else its locator
  if (!pos) return;
  G.path(g, ft8Qth, pos, null, "#ff9f1a", [8, 6], 2.2);
  const p = G.proj(pos[0], pos[1]);
  if (p.z <= 0) return;
  g.strokeStyle = "#ff9f1a"; g.lineWidth = 2;
  g.beginPath(); g.arc(p.x, p.y, 11, 0, 2 * Math.PI); g.stroke();
  g.font = "700 11px ui-monospace, Consolas, monospace"; g.textBaseline = "middle";
  const tw = g.measureText(t.dx).width + 8, x = Math.round(p.x + 12), y = Math.round(p.y - 30);
  g.fillStyle = "rgba(0,0,0,0.75)"; g.strokeStyle = "#ff9f1a"; g.lineWidth = 1;
  g.beginPath(); g.roundRect(x + 0.5, y + 0.5, tw, 15, 3); g.fill(); g.stroke();
  g.fillStyle = "#ffb347"; g.fillText(t.dx, x + 4, y + 8.5);
}

/** Once the globe is built: the changing texts of the FT8 head (cycle · messages, PSK REPORTER sent / waiting) and of the
 *  map bar (stations / heard by …) shown under the globe instead, two lines of a fixed height: their changing length no
 *  longer wraps those rows and changes the height of the whole block. The map under the globe gets no tiles. */
function fgSetup() {
  const info = document.createElement("div");
  info.className = "fg-info";
  info.innerHTML = '<div class="fg-i1"></div><div class="fg-i2"></div>';
  $("ft8MapNote").before(info);
  const head = $("ft8Card").querySelector(".ft8-head"), spot = head.querySelector('[data-spot-cnt="pskreporter"]');
  fg.infoSync = () => {
    const i1 = info.firstChild, i2 = info.lastChild, src = fgTx() ? $("ft8HeardInfo") : $("ft8MapInfo");
    i1.innerHTML = escHtml($("ft8Info").textContent) + (spot && !spot.hidden && spot.textContent.trim() ? ` · PSK ${spot.innerHTML}` : "");
    i1.title = `${$("ft8Info").title || $("ft8Info").textContent}${spot && spot.title ? `\nPSK: ${spot.title}` : ""}`;
    i2.textContent = src.textContent;
    i2.title = src.title || src.textContent;
    i2.classList.toggle("err", src.classList.contains("err"));
  };
  const mo = new MutationObserver(() => fg.infoSync());
  for (const n of [$("ft8MapInfo"), $("ft8HeardInfo"), $("ft8Info"), spot].filter(Boolean)) {
    mo.observe(n, { childList: true, characterData: true, subtree: true, attributes: true });
  }
  $("ft8MapBox").classList.add("fg-on");
  $("ft8Card").classList.add("fg-on");
  fg.infoSync();
  if (typeof ft8Map !== "undefined" && ft8Map) ft8Map.eachLayer((l) => { if (l instanceof L.TileLayer) ft8Map.removeLayer(l); });
}

// ---------- hooks of app.js and pskheard.js ----------

/** Called at the end of every redraw of the FT8 map (app.js drawFt8Map) with the stations that have a locator, and of
 *  HEARD US (pskheard.js pskhDraw, no list). */
async function ft8GlobeDraw(list) {
  if (!fgGlobe.ok) return;
  if (list) fg.list = list;
  if (!fgGlobe.el) {
    if (await fgGlobe.build()) { fgSetup(); ft8GlobeDraw(); }
    return;
  }
  const mode = fgTx() ? "tx" : "rx";
  if (mode !== fg.mode) { fg.mode = mode; fg.txSel = null; fgGlobe.popKey = null; fgGlobe.hover = null; fg.infoSync(); }
  if (mode === "rx" && fgGlobe.popKey && fgGlobe.popKey !== ft8Sel) fgGlobe.popKey = null;
  if (fgGlobe.popKey) fgGlobe.popFill(); else fgGlobe.pop.hidden = true;
  // the legend of the globe in place of the one of the map (the triangles in the colours of the marks)
  const tri = (c) => `<b class="fg-tri" style="color:${c}">▲</b>`;
  $("ft8MapNote").innerHTML = `${tri("#4ade80")} = calling CQ · ${tri("#5fd7ff")} = in a QSO · ${tri("#ff4b3c")} = selected · ` +
    "pale = not heard lately · position = centre area of the locator · globe: drag to turn, wheel to zoom · " +
    "light gray band = gray line (sun 0 to −6°), darker to −18° = night · land © Natural Earth";
  fgGlobe.later();
}

/** Called by ft8Select (a click on a station or on a row of the list): its popup; turn the globe to it when asked. */
function ft8GlobeSelect(call, pan) {
  if (!fgGlobe.el || fgTx()) return;
  const s = ft8St.get(call);
  if (!s || s.lat == null) return;
  fgGlobe.popKey = call;
  fgGlobe.popFill();
  if (pan) fgGlobe.turnTo(...ft8Spread(s));
  fgGlobe.later();
}

$("ft8GridKey").addEventListener("click", () => fgGlobe.later());
$("ft8MapMode").addEventListener("click", () => setTimeout(() => ft8GlobeDraw()));   // WE HEARD / HEARD US: at once
