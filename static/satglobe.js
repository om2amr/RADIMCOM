"use strict";
// SATELLITES › MAP › GLOBE (satglobe.js): the satellites above the Earth at their altitude, on the globe of globe.js; the
// flat map stays the other choice (keys MAP / GLOBE, satMapDraw of app.js draws the one chosen, once a second).
// True scale at ×1; ALTITUDE raises the low orbits in the drawing only, never the numbers or the footprints.
// Uses app.js globals: $, store, recall, satMapData, satMapSel, satMapAtTime, satCircle, satShort, renderSatMapChips,
// satMapDraw, amsatInfo, SAT_EARTH_KM; globe.js: Globe, GLOBE_RAD.

const SATG_LEO_KM = 2000, SATG_JOIN_KM = 20000;     // ALTITUDE: in full up to the first, none from the second
const SATG_MOON_KM = 100000;                        // above: the Moon, no line down and no orbit (far outside the picture)
let satGlobe = null;                                // made when GLOBE is first chosen; its element moves to each new page
let satgOn = recall("satMapGlobe") === "1";
let satgFollow = recall("satGlobeFollow") === "1";
let satgLift = Math.max(1, Math.min(5, Number(recall("satGlobeLift")) || 1));
let satgPos = [];                                   // the satellites now: {sat, p (satMapAtTime), chosen, seen}

const satGlobeOn = () => satgOn && !(satGlobe && !satGlobe.ok);

/** The altitude drawn (km): × satgLift for the low orbits, then back to the true one by SATG_JOIN_KM; it always grows with
 *  the true altitude, so the order of the orbits stays. */
function satgAlt(km) {
  if (satgLift === 1 || km >= SATG_JOIN_KM) return km;
  if (km <= SATG_LEO_KM) return km * satgLift;
  const a = SATG_LEO_KM * satgLift;
  return a + (SATG_JOIN_KM - a) * (km - SATG_LEO_KM) / (SATG_JOIN_KM - SATG_LEO_KM);
}

// ---------- drawing: points in the view frame of Globe.vec (Earth radii, x right, y up, z to us) ----------

/** > 0 = not hidden by the Earth: in front of its centre plane, or beside its disc. */
const satgSee = (p) => Math.max(p[2], Math.hypot(p[0], p[1]) - 1);

/** A line through points, only the parts not hidden by the Earth, cut exactly at the limb. */
function satgLine(g, G, pts) {
  const X = (p) => G.cx + p[0] * G.R, Y = (p) => G.cy - p[1] * G.R;
  const at = (a, b, f) => [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
  g.beginPath();
  for (let i = 0; i < pts.length; i++) {
    const b = pts[i], on = satgSee(b) >= 0;
    if (i) {
      const a = pts[i - 1], was = satgSee(a) >= 0;
      if (was !== on) {
        let lo = 0, hi = 1;
        for (let k = 0; k < 8; k++) { const f = (lo + hi) / 2; if ((satgSee(at(a, b, f)) >= 0) === was) lo = f; else hi = f; }
        const c = at(a, b, lo);
        if (was) g.lineTo(X(c), Y(c)); else g.moveTo(X(c), Y(c));
      }
      if (on) g.lineTo(X(b), Y(b));
    } else if (on) g.moveTo(X(b), Y(b));
  }
  g.stroke();
}

/** The footprint on the ground: its edge, and its area closed along the limb where the rest is behind the Earth. */
function satgFootprint(g, G, p) {
  const radius = Math.acos(SAT_EARTH_KM / (SAT_EARTH_KM + Math.max(p.alt, 1)));
  const ring = satCircle(p.lat, p.lon, radius / GLOBE_RAD).pts.slice(0, -1).map(([lon, lat]) => G.vec(lat, lon));
  const n = ring.length, X = (q) => G.cx + q[0] * G.R, Y = (q) => G.cy - q[1] * G.R;
  const first = ring.findIndex((q, i) => q[2] > 0 && ring[(i + n - 1) % n][2] <= 0);
  if (first < 0) {
    if (ring[0][2] <= 0) return;                    // all of it behind
    g.beginPath();
    ring.forEach((q, i) => (i ? g.lineTo(X(q), Y(q)) : g.moveTo(X(q), Y(q))));
    g.closePath(); g.fill(); g.stroke();
    return;
  }
  // where the edge crosses the limb between a point on our side and one behind
  const cross = (a, b) => {
    const f = a[2] / (a[2] - b[2]), x = a[0] + (b[0] - a[0]) * f, y = a[1] + (b[1] - a[1]) * f, r = Math.hypot(x, y) || 1;
    return [x / r, y / r, 0];
  };
  const run = [cross(ring[first], ring[(first + n - 1) % n])];
  let i = first;
  for (; ring[i % n][2] > 0; i++) run.push(ring[i % n]);
  run.push(cross(ring[(i - 1) % n], ring[i % n]));
  const path = () => { g.beginPath(); run.forEach((q, k) => (k ? g.lineTo(X(q), Y(q)) : g.moveTo(X(q), Y(q)))); };
  // back along the limb on the side of the centre of the footprint (canvas angles: y down)
  const c = G.vec(p.lat, p.lon), ang = (q) => Math.atan2(-q[1], q[0]), full = 2 * Math.PI, mod = (a) => ((a % full) + full) % full;
  const a1 = ang(run[run.length - 1]), a2 = ang(run[0]);
  path();
  g.arc(G.cx, G.cy, G.R, a1, a2, mod(ang(c) - a1) > mod(a2 - a1));
  g.closePath(); g.fill();
  path(); g.stroke();
}

/** Under the marks: the footprints, the orbit of the chosen satellite, the lines down to the ground, the line of sight. */
function satgDraw(g, G) {
  const now = Date.now() / 1000;
  g.save();
  g.lineJoin = "round";
  for (const { p, chosen, seen } of satgPos) {
    g.lineWidth = chosen ? 2 : 1;
    g.strokeStyle = chosen ? "#b8d8ff" : seen ? "rgba(255,216,74,0.8)" : "rgba(170,180,194,0.5)";
    g.fillStyle = chosen ? "rgba(93,155,255,0.14)" : seen ? "rgba(255,216,74,0.08)" : "rgba(141,151,165,0.05)";
    satgFootprint(g, G, p);
  }
  for (const { sat, p, chosen, seen } of satgPos) {
    if (p.alt > SATG_MOON_KM) continue;
    const up = G.vec(p.lat, p.lon, satgAlt(p.alt)), down = G.vec(p.lat, p.lon);
    if (chosen) {
      const past = [], ahead = [];
      for (const s of sat.samples) (s[0] <= now ? past : ahead).push(G.vec(s[1], s[2], satgAlt(s[3])));
      g.lineWidth = 1.5; g.strokeStyle = "rgba(184,216,255,0.6)"; g.setLineDash([4, 4]);
      satgLine(g, G, [...past, up]);
      g.setLineDash([]); g.lineWidth = 2; g.strokeStyle = "#5d9bff";
      satgLine(g, G, [up, ...ahead]);
    }
    g.lineWidth = chosen ? 1.6 : 1;
    g.strokeStyle = g.fillStyle = chosen ? "#b8d8ff" : seen ? "rgba(255,216,74,0.75)" : "rgba(233,237,242,0.5)";
    satgLine(g, G, [down, up]);
    if (down[2] > 0) { g.beginPath(); g.arc(G.cx + down[0] * G.R, G.cy - down[1] * G.R, chosen ? 2.2 : 1.6, 0, 2 * Math.PI); g.fill(); }
    if (chosen && seen) {                           // the line of sight from the station
      const st = satMapData.setup;
      g.lineWidth = 1.2; g.strokeStyle = "rgba(255,90,60,0.85)"; g.setLineDash([5, 4]);
      satgLine(g, G, [G.vec(st.lat, st.lon, 0.5), up]);
      g.setLineDash([]);
    }
  }
  if (satgLift > 1) {
    g.font = "600 11px system-ui, sans-serif"; g.textBaseline = "bottom"; g.fillStyle = "#ffb454";
    g.fillText(`Altitude of low orbits ×${satgLift} (drawing only)`, 8, G.h - 7);
  }
  g.restore();
}

// ---------- the globe, the page ----------

function satgMake() {
  return new Globe($("satMapWrap"), {
    view: "satGlobeView",
    home: () => ({ lat: satMapData.setup.lat, lon: satMapData.setup.lon, zoom: 0.85 }),      // all of the Earth and the low orbits
    qth: () => satMapData && satMapData.setup,
    zmin: 0.12,                                     // the geostationary orbit (6.6 radii) fits in the picture
    allZoom: 0,
    items: () => satgPos.map(({ sat, p, chosen, seen }) => ({
      key: String(sat.norad), label: satShort(sat.name), lat: p.lat, lon: p.lon, alt: satgAlt(p.alt), shape: "dot",
      edge: chosen || p.alt > SATG_LEO_KM,          // out of the picture: an arrow at its edge
      rank: chosen ? 2 : seen ? 1 : 0, col: chosen ? "#b8d8ff" : seen ? "#ffd84a" : "#e9edf2",
      lblCol: chosen ? "#b8d8ff" : seen ? "rgba(255,216,74,0.7)" : null, lblTxt: chosen ? "#d9eaff" : null })),
    draw: satgDraw,
    pick: (key) => { satMapSel = Number(key); store("satMapSel", satMapSel); renderSatMapChips(); satMapDraw(); },
    drag: () => { if (satgFollow) { satgFollow = false; store("satGlobeFollow", ""); satgKeys(); } },
    note: (m) => { satgKeys(); satMapDraw(); amsatInfo(m, true); },      // no WebGL2: the flat map again, the reason above it
  });
}

/** Called by satMapDraw (app.js) instead of the flat map, each second and after each change. */
async function satGlobeDraw(now) {
  const wrap = $("satMapWrap"), room = $("amsatBody").clientHeight - 130, full = wrap.parentElement.clientWidth;
  const w = Math.max(320, Math.min(full - (full >= 900 ? 370 : 0), 2 * room)), h = Math.max(300, Math.min(w, room));   // the sizes of satMapSize, squarer when narrow
  wrap.style.width = `${w}px`; wrap.style.height = `${h}px`;
  $("satMapCanvas").hidden = $("satMapTip").hidden = true;
  satgPos = [];
  for (const sat of satMapData.sats) {
    const p = satMapAtTime(sat, now);
    if (p) satgPos.push({ sat, p, chosen: sat.norad === satMapSel, seen: p.el > 0 });
  }
  if (!satGlobe) satGlobe = satgMake();
  if (!satGlobe.el && !(await satGlobe.build())) return;
  const host = $("satMapWrap");                     // the page may have been built again while the globe was made
  if (!host || !satgOn) return;
  satGlobe.el.hidden = false;
  if (satGlobe.el.parentElement !== host) host.append(satGlobe.el);
  const sel = satgPos.find((s) => s.chosen);
  if (satgFollow && sel && !satGlobe.drag && !satGlobe.turning) {
    const v = satGlobe.v(), dlon = Math.abs(((sel.p.lon - v.lon + 540) % 360) - 180) * Math.cos(sel.p.lat * GLOBE_RAD);
    if (Math.hypot(sel.p.lat - v.lat, dlon) > 6) satGlobe.turnTo(sel.p.lat, sel.p.lon);      // another satellite: a short turn
    else { v.lat = Math.max(-85, Math.min(85, sel.p.lat)); v.lon = sel.p.lon; }
  }
  satGlobe.later();
}

/** The flat map is drawn: the globe away from over it. */
function satGlobeOff() {
  if (satGlobe && satGlobe.el) satGlobe.el.hidden = true;
  $("satMapCanvas").hidden = false;
  $("satMapWrap").style.height = "";
}

/** The VIEW block beside ON THE MAP (renderSatMap). */
const satgBlock = (ico) => `<div class="sdg-b k-map satg-view" id="satgView"><b>VIEW</b>${ico}<div class="satg-row">
    <button class="key small" data-satg="map" title="The flat map of the world">MAP</button>
    <button class="key small" data-satg="globe" title="The globe with the satellites above it at their altitude: drag to turn, wheel to zoom">GLOBE</button>
    <button class="key small" data-satg="follow" title="The globe turns with the chosen satellite; dragging the globe ends it">FOLLOW</button>
    <label title="Altitude of the low orbits (up to 2000 km) in the drawing: ×1 = true scale. The numbers and the footprints stay true.">ALT
      <input type="range" id="satgLift" min="1" max="5" step="0.5" value="${satgLift}"><span id="satgLiftV"></span></label></div></div>`;

function satgKeys() {
  const box = $("satgView");
  if (!box) return;
  const on = satGlobeOn(), no = !!(satGlobe && !satGlobe.ok), key = (k) => box.querySelector(`[data-satg="${k}"]`);
  key("map").classList.toggle("on", !on);
  key("globe").classList.toggle("on", on);
  key("globe").disabled = no;
  key("follow").classList.toggle("on", on && satgFollow);
  key("follow").disabled = $("satgLift").disabled = !on;
  $("satgLiftV").textContent = `×${satgLift}`;
}

$("amsatBody").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-satg]");
  if (!b || !satMapData) return;
  if (b.dataset.satg === "follow") { satgFollow = !satgFollow; store("satGlobeFollow", satgFollow ? "1" : ""); }
  else { satgOn = b.dataset.satg === "globe"; store("satMapGlobe", satgOn ? "1" : ""); }
  satgKeys();
  satMapDraw();
});
$("amsatBody").addEventListener("input", (e) => {
  if (e.target.id !== "satgLift") return;
  satgLift = Number(e.target.value);
  store("satGlobeLift", satgLift);
  satgKeys();
  if (satGlobe) satGlobe.later();
});
