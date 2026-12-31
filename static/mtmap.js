"use strict";
// DECODERS › GRAVES › MAP (mtmap.js): where the echoes came from.
// Satellites and aircraft that were identified stand at the place they were over (/api/meteors/places, meteor_place.py).
// A meteor has no place: one receiver and an unmodulated carrier give no distance and no direction. Shown is the zone it
// must be in (the sector GRAVES lights at the height of the trails, over the horizon of the station), and for each active
// shower the band of it where a trail of its radiant reflects to us.
//
// The band: a trail reflects like a mirror, so it must be perpendicular to the bisector of the directions to GRAVES and
// to the station. Its direction is the radiant (IMO, hc.met of hamcal.js), corrected for the pull of the Earth.
// The zone is a mesh in azimuth and distance from GRAVES, its cells cut by linear fields (horizon, mirror angle).
// Cost: computed in the page while MAP is shown, the bands once a minute (a few ms); the page closed: nothing.
// Uses app.js globals: $, store, recall, mtEsc, mtShown, mtVfo, mtData, mtKindOk, mtTabShow, mtDetOpen, mtDet, mtSrcList,
// satAsset, mapViewSaved, mapViewKeep, mapLabelClicks; globe.js: globeUnit, GLOBE_RAD, GLOBE_PLANE_D; hamcal.js: hc; Leaflet.

const MTG_RE = 6371, MTG_NAZ = 90, MTG_NR = 24;      // the mesh: steps in azimuth and in distance
const MTG_TOL = 2;                                   // deg: spread of the radiants and of the trails around the mirror angle
const MTG_H = [-10, 10];                             // km: trails lie this much under / over the mean height
const MTG_BANDS = 3;                                 // the strongest active showers only
const MTG_COL = ["#ffb347", "#ff7ad9", "#7dff9a"];   // their colours
const MTG_REFRESH_MS = 60000, MTG_FLASH_MS = 1500;
const MTG_LABELS = 30;                               // more marks than this: the name only under the mouse
const MTG_SPANS = [1, 6, 24, 48];

const mtg = { map: null, lay: null, marks: new Map(), kept: false, zoneSig: "", markSig: "", d: null, at: 0, busy: false, run: null, sig: "", base: "", zone: null, zoneKey: "", bands: [], bandsKey: "",
  sel: null, met: null, seen: 0, flash: 0, err: "", lost: false, side: "" };
const mtgHours = () => (MTG_SPANS.includes(Number(recall("mtgSpan"))) ? Number(recall("mtgSpan")) : 1);
const mtgOn = (k) => recall(`mtg_${k}`) !== "0";     // sat, plane, met: shown unless switched off
const mtgShown = () => mtShown() && recall("mtTab") === "map" && !document.hidden;

// ---------- geometry: vectors from the centre of a round Earth, km ----------
const mtgDot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const mtgSub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const mtgScale = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
const mtgNorm = (a) => mtgScale(a, 1 / Math.hypot(a[0], a[1], a[2]));
const mtgPos = (la, lo, km = 0) => mtgScale(globeUnit(la, lo), MTG_RE + km);
const mtgClamp = (x) => Math.max(-1, Math.min(1, x));
/** The ground angle (rad) from a site to the point km high seen at the elevation el (deg). */
const mtgGround = (el, km) => Math.acos(MTG_RE / (MTG_RE + km) * Math.cos(el * GLOBE_RAD)) - el * GLOBE_RAD;

/** (lat, lon) + azimuth (deg) and ground angle (rad) -> [lat, lon]. */
function mtgGo(la, lo, az, c) {
  const p = la * GLOBE_RAD, a = az * GLOBE_RAD, s = Math.sin(p) * Math.cos(c) + Math.cos(p) * Math.sin(c) * Math.cos(a);
  return [Math.asin(mtgClamp(s)) / GLOBE_RAD, lo + Math.atan2(Math.sin(a) * Math.sin(c) * Math.cos(p), Math.cos(c) - Math.sin(p) * s) / GLOBE_RAD];
}

/** A polygon of vertices {la, lo, …numbers} cut to where f(vertex) >= 0 (linear along its edges). */
function mtgCut(poly, f) {
  const out = [];
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i], b = poly[(i + 1) % poly.length], fa = f(a), fb = f(b);
    if (fa >= 0) out.push(a);
    if ((fa >= 0) !== (fb >= 0)) {
      const t = fa / (fa - fb), v = {};
      for (const k in a) v[k] = a[k] + (b[k] - a[k]) * t;
      out.push(v);
    }
  }
  return out;
}
/** The area of a polygon (km²; the cells are small). */
function mtgArea(poly) {
  let s = 0;
  for (let i = 0; i < poly.length; i++) { const a = poly[i], b = poly[(i + 1) % poly.length]; s += (b.lo - a.lo) * (b.la + a.la) / 2; }
  return Math.abs(s) * 111.2 ** 2 * Math.cos(poly[0].la * GLOBE_RAD);
}

/** The cells of the zone: {polys, area, edge: [[a, b] …] its outline, mid: [lat, lon]}. */
function mtgZone(tx, qth, sector, km) {
  const [az0, az1] = sector.az, near = mtgGround(sector.el[1], km), far = mtgGround(sector.el[0], km);
  const Q = globeUnit(...qth), horizon = Math.cos(mtgGround(0, km)), node = [];
  for (let i = 0; i <= MTG_NAZ; i++) for (let j = 0; j <= MTG_NR; j++) {
    const [la, lo] = mtgGo(tx[0], tx[1], az0 + (az1 - az0) * i / MTG_NAZ, near + (far - near) * j / MTG_NR);
    node.push({ la, lo, i, j, up: mtgDot(globeUnit(la, lo), Q) - horizon });
  }
  const z = { polys: [], area: 0, edge: [], mid: null }, at = (i, j) => node[i * (MTG_NR + 1) + j];
  let sla = 0, slo = 0;
  for (let i = 0; i < MTG_NAZ; i++) for (let j = 0; j < MTG_NR; j++) {
    const p = mtgCut([at(i, j), at(i, j + 1), at(i + 1, j + 1), at(i + 1, j)], (v) => v.up);
    if (p.length < 3) continue;
    const s = mtgArea(p);
    z.polys.push(p); z.area += s; sla += p[0].la * s; slo += p[0].lo * s;
    for (let k = 0; k < p.length; k++) {                // an edge on a border of the mesh or on the horizon
      const a = p[k], b = p[(k + 1) % p.length], on = (f) => Math.abs(f(a)) < 1e-9 && Math.abs(f(b)) < 1e-9;
      if (on((v) => v.up) || on((v) => v.i) || on((v) => v.i - MTG_NAZ) || on((v) => v.j) || on((v) => v.j - MTG_NR)) z.edge.push([a, b]);
    }
  }
  if (z.area) z.mid = [sla / z.area, slo / z.area];
  return z;
}

/** Where the meteors of a radiant come from at the place up (unit vector), at the unix time t: a unit vector (Earth
 *  frame), or null under the horizon. The Earth pulls the radiant towards the zenith (zenith attraction): the true
 *  zenith distance = z + 2 atan((V - Vg) / (V + Vg) tan(z / 2)), Vg² = V² - 11.2². */
function mtgRadiant(s, up, t) {
  const gmst = (280.46062 + 360.98564737 * (t / 86400 - 10957.5)) % 360, d = globeUnit(s.dec, s.ra - gmst);
  const zt = Math.acos(mtgClamp(mtgDot(d, up))), vg = Math.sqrt(Math.max(0, s.v * s.v - 11.2 ** 2)), k = (s.v - vg) / (s.v + vg);
  let z = zt;
  for (let i = 0; i < 8; i++) z = zt - 2 * Math.atan(k * Math.tan(z / 2));
  if (z >= Math.PI / 2) return null;
  const side = mtgSub(d, mtgScale(up, Math.cos(zt))), n = Math.hypot(...side);
  if (n < 1e-6) return up;
  return mtgNorm([0, 1, 2].map((i) => up[i] * Math.cos(z) + side[i] / n * Math.sin(z)));
}

/** The band of a shower: {polys, share (of the zone, 0…1), up (its radiant is over the horizon)}. */
function mtgBand(s, z, tx, qth, km, t) {
  const b = { code: s.code, name: s.name, polys: [], share: 0, up: false };
  const d = z.mid && mtgRadiant(s, globeUnit(...z.mid), t);
  if (!d) return b;
  b.up = true;
  const T = mtgPos(...tx), Q = mtgPos(...qth), tol = Math.sin(MTG_TOL * GLOBE_RAD);
  const mirror = (v, h) => {                            // sin of the angle between the trail and the mirror plane
    const P = mtgPos(v.la, v.lo, h), u = mtgNorm(mtgSub(T, P)), w = mtgNorm(mtgSub(Q, P));
    return mtgDot(mtgNorm([u[0] + w[0], u[1] + w[1], u[2] + w[2]]), d);
  };
  let area = 0;
  for (const poly of z.polys) {
    const vs = poly.map((v) => { const a = mirror(v, km + MTG_H[0]), c = mirror(v, km + MTG_H[1]); return { la: v.la, lo: v.lo, min: Math.min(a, c), max: Math.max(a, c) }; });
    const p = mtgCut(mtgCut(vs, (v) => tol - v.min), (v) => v.max + tol);
    if (p.length < 3) continue;
    b.polys.push(p); area += mtgArea(p);
  }
  b.share = area / z.area;
  return b;
}

/** The showers active at the time t, the strongest first. */
function mtgShowers(t) {
  const list = (typeof hc !== "undefined" && hc.met && hc.met.showers) || [];
  return list.filter((s) => t * 1000 >= Date.parse(s.start) && t * 1000 <= Date.parse(s.end) && s.ra != null)
    .sort((a, b) => (b.zhr ?? 0) - (a.zhr ?? 0)).slice(0, MTG_BANDS);
}

/** The zone (once per station) and the bands (once a minute, or at the time of the meteor chosen). */
function mtgCompute() {
  const d = mtg.d;
  if (!d || !d.qth) { mtg.zone = null; mtg.bands = []; mtg.zoneKey = mtg.bandsKey = ""; return; }
  const zk = JSON.stringify([d.tx, d.qth, d.sector, d.height_km]);
  if (zk !== mtg.zoneKey) { mtg.zoneKey = zk; mtg.bandsKey = ""; mtg.zone = mtgZone(d.tx, d.qth, d.sector, d.height_km); }
  const t = mtg.met ? mtg.met.ts : Math.floor(Date.now() / MTG_REFRESH_MS) * MTG_REFRESH_MS / 1000, sh = mtgShowers(t);
  const bk = `${t}|${sh.map((s) => s.code)}`;
  if (bk === mtg.bandsKey) return;
  mtg.bandsKey = bk;
  mtg.bands = sh.map((s, i) => ({ ...mtgBand(s, mtg.zone, d.tx, d.qth, d.height_km, t), col: MTG_COL[i] }));
}

// ---------- the map ----------
const mtgMid = (it) => it.pts[it.pts.length >> 1];
const mtgItems = () => (mtg.d ? mtg.d.items : []).filter((it) => mtgOn(it.kind));
const mtgSel = () => mtgItems().find((it) => String(it.ts) === mtg.sel);
const mtgLL = (v) => [v.la, v.lo];

async function mtgMapOpen() {
  await Promise.all([satAsset("/static/leaflet/leaflet.css"), satAsset("/static/leaflet/leaflet.js")]);
  if (mtg.map) return;
  const map = mtg.map = L.map($("mtgMap"), { minZoom: 2 }).setView([46.8, 10.5], 6);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 12, className: "hfdl-dark",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors' }).addTo(map);
  mtg.kept = !!mapViewSaved("graves");
  mapViewKeep(map, "graves");
  mapLabelClicks(map);
  mtg.lay = { zone: L.layerGroup().addTo(map), path: L.layerGroup().addTo(map), marks: L.layerGroup().addTo(map) };
  map.on("click", () => mtgPick(null));
  new ResizeObserver(() => map.invalidateSize()).observe($("mtgMap"));
}

/** The zone and the bands, drawn again only when they changed. All cells of one are one path: no seams between them. */
function mtgDrawZone() {
  const d = mtg.d, on = mtgOn("met") && mtg.zone && mtg.zone.area > 0, hot = !!mtg.met || performance.now() < mtg.flash;
  const sig = on ? `${mtg.zoneKey}|${mtg.bandsKey}|${hot}` : "";
  if (sig === mtg.zoneSig) return;
  mtg.zoneSig = sig;
  const lay = mtg.lay.zone.clearLayers();
  if (!on) return;
  const fill = (polys, col, op) => L.polygon(polys.map((p) => [p.map(mtgLL)]), { stroke: false, fillColor: col, fillOpacity: op, fillRule: "nonzero", smoothFactor: 0, noClip: true, interactive: false }).addTo(lay);
  fill(mtg.zone.polys, "#ffeb78", hot ? 0.38 : 0.14);
  L.polyline(mtg.zone.edge.map((e) => e.map(mtgLL)), { color: "#ffeb78", weight: hot ? 2.5 : 1.2, smoothFactor: 0, noClip: true, interactive: false }).addTo(lay);
  for (const b of mtg.bands) if (b.polys.length) fill(b.polys, b.col, 0.5);
  if (!mtg.kept) {                                      // the first time: the zone, GRAVES and the station
    mtg.kept = true;
    mtg.map.fitBounds(L.latLngBounds([...mtg.zone.edge.flat().map(mtgLL), d.tx, d.qth]).pad(0.1));
  }
}

function mtgIcon(it) {
  const sat = it.kind === "sat";
  return sat || it.hdg == null
    ? L.divIcon({ className: "mtg-dot", html: `<i style="background:${sat ? "#c79bff" : "#6cb8ff"}"></i>`, iconSize: [12, 12], iconAnchor: [6, 6] })
    : L.divIcon({ className: "mtg-plane", html: `<svg viewBox="0 0 24 24" style="transform:rotate(${Math.round(it.hdg)}deg)"><path d="${GLOBE_PLANE_D}"/></svg>`, iconSize: [22, 22], iconAnchor: [11, 11] });
}
/** The marks, made again only with new data or another choice of kinds. */
function mtgDrawMarks() {
  const d = mtg.d, items = mtgItems(), sig = d ? `${mtg.at}|${mtgOn("sat")}|${mtgOn("plane")}` : "";
  if (sig === mtg.markSig) return;
  mtg.markSig = sig;
  mtg.marks.clear();
  const lay = mtg.lay.marks.clearLayers(), few = items.length <= MTG_LABELS;
  if (!d) return;
  const lbl = (perm) => ({ permanent: perm, direction: "bottom", offset: [0, 5], className: "ft8-label" });
  L.circleMarker(d.tx, { radius: 6, color: "#000", weight: 2, fillColor: "#ffeb78", fillOpacity: 1 }).bindTooltip("GRAVES 143.050 MHz", lbl(true)).addTo(lay);
  if (d.qth) L.circleMarker(d.qth, { radius: 6, color: "#000", weight: 2, fillColor: "#ff5a3c", fillOpacity: 1 }).bindTooltip("QTH").addTo(lay);
  for (const it of items) {
    const m = mtgMid(it), key = String(it.ts), pts = it.pts.map((p) => [...p]);
    for (const p of pts) p[1] = m[1] + ((p[1] - m[1] + 540) % 360) - 180;      // an arc over 180° stays in one piece
    if (pts.length > 1) L.polyline(pts.map((p) => [p[0], p[1]]), { color: it.kind === "sat" ? "#c79bff" : "#6cb8ff", weight: 3, interactive: false }).addTo(lay);
    const mk = L.marker([m[0], m[1]], { icon: mtgIcon(it) })
      .bindTooltip(mtEsc(mtgName(it)), lbl(few)).addTo(lay);
    mk.on("click", () => mtgPick(key));
    mtg.marks.set(key, mk);
  }
  mtgDrawPath();
}
/** The echo chosen: a ring around it, GRAVES → it → the station. */
function mtgDrawPath() {
  const lay = mtg.lay.path.clearLayers(), s = mtgSel(), d = mtg.d;
  if (!s) return;
  const m = mtgMid(s);
  L.circleMarker([m[0], m[1]], { radius: 12, color: "#ff4b3c", weight: 2, fill: false, interactive: false }).addTo(lay);
  if (!d.qth) return;
  L.polyline([d.tx, [m[0], m[1]], d.qth], { color: "#ff4b3c", weight: 1.8, dashArray: "5 4", interactive: false }).addTo(lay);
}
/** The echo chosen (null = none): its data in the block beside the map. */
function mtgPick(key) {
  mtg.sel = key; mtg.lost = false;
  if (mtg.lay) mtgDrawPath();
  mtgNote();
}

const mtgName = (it) => (it.kind === "sat" ? it.echo.sat.name : it.echo.air.flight || it.echo.air.reg || it.echo.air.hex.toUpperCase());
/** The block beside the map: the satellite or aircraft chosen. */
function mtgSide() {
  const it = mtgSel(), el = $("mtgSel");
  let html = `<div class="ft8-empty">Click a satellite or an aircraft on the map: its data here.</div>`;
  if (it) {
    const e = it.echo, m = mtgMid(it), P = mtgPos(...m), sat = it.kind === "sat", r = e.sat || e.air || {};
    const km = (s) => `${Math.round(Math.hypot(...mtgSub(P, mtgPos(...s)))).toLocaleString("en")} km`;
    const row = (k, v, tip = "") => `<span>${k}</span><b${tip ? ` title="${mtEsc(tip)}"` : ""}>${mtEsc(v)}</b>`;
    html = `<div class="mtg-name ${it.kind}" title="${mtEsc(mtgName(it))}">${mtEsc(mtgName(it))}</div><div class="mtg-rows">` +
      (sat ? row("NORAD", r.norad) + row("TYPE", { deb: "debris", rb: "rocket body", dead: "dead satellite" }[r.type] || "satellite") : row("TYPE", r.type || "–", r.desc || "")) +
      row("TIME", `${e.time} UTC`) + row("SIGNAL", `${e.snr.toFixed(1)} dB`) + row("LENGTH", `${e.dur.toFixed(1)} s`) +
      row("PLACE", `${m[0].toFixed(2)}° ${m[1].toFixed(2)}°`, "Latitude and longitude of the point under it") +
      row("HEIGHT", sat ? `${Math.round(m[2])} km` : `${m[2].toFixed(1)} km`) +
      row("GRAVES", km(mtg.d.tx), "Distance from the transmitter") + (mtg.d.qth ? row("HERE", km(mtg.d.qth), "Distance from the station") : "") + `</div>` +
      (r.others ? `<div class="mtg-unsure">Not sure: ${r.others} other${r.others > 1 ? "s" : ""} fit almost as well</div>` : r.sure === false ? `<div class="mtg-unsure">Not sure: a loose fit</div>` : "") +
      `<button type="button" class="key small" data-mtg-det="${e.ts}" title="The detail of this echo on HISTORY">DETAIL</button>`;
  }
  if (mtg.side !== html) { mtg.side = html; el.innerHTML = html; }
}

/** The line under the map: what is shown and what is not; the block beside it. */
function mtgNote() {
  mtgSide();
  const d = mtg.d, el = $("mtgNote");
  let t = mtg.err || (d ? "" : "loading…");
  if (d && !mtg.err) {
    const n = (k) => d.items.filter((i) => i.kind === k).length;
    const parts = [`${n("sat")} satellites, ${n("plane")} aircraft at their place`];
    if (d.unplaced) parts.push(`${d.unplaced} not identified`);
    parts.push(`${d.meteors} meteors: somewhere in the yellow zone`);
    if (!d.qth) parts.push("no zone: set the location of the station (SETTINGS › STATION)");
    else if (mtg.zone && !mtg.zone.area) parts.push("the zone lit by GRAVES is under the horizon here");
    if (mtg.lost) parts.unshift("The place of this echo is not known (not identified, or older than 48 hours)");
    t = parts.join(" · ");
  }
  if (el.textContent !== t) el.textContent = t;
  el.title = t;
  const sh = mtgOn("met") && mtg.zone && mtg.zone.area ? mtg.bands : [];
  const m = mtg.met;
  const html = (m ? `<span class="mtg-m">METEOR ${mtEsc(m.time)} UTC <button type="button" class="key small" id="mtgNow" title="Back to now">×</button></span>` : "") +
    sh.map((b) => {
      const s = !b.up ? "radiant down" : b.share < 0.0005 ? "no echo" : `${b.share < 0.01 ? "<1" : Math.round(b.share * 100)} %`;
      const tip = `${b.name}: ` + (!b.up ? "its radiant is under the horizon there, none of its meteors now" :
        b.share < 0.0005 ? "no trail of this radiant can reflect GRAVES to us from the zone at this time" :
        `a trail of this shower reflects to us only from the coloured band, ${s} of the zone. Only if the meteor belonged to the shower: which one it was is not known`);
      return `<span class="mtg-sh" style="--c:${b.col}" title="${mtEsc(tip)}"><i></i>${mtEsc(b.code)} ${mtEsc(s)}</span>`;
    }).join("");
  if ($("mtgSh").innerHTML !== html) $("mtgSh").innerHTML = html;
}

// ---------- the page ----------
/** Called with every new state of the GRAVES page (mtRender) and when MAP is opened. */
function mtgUpdate() {
  if (!mtg.busy) mtg.run = mtgLoad();
  return mtg.run;
}
async function mtgLoad() {
  if (!mtgShown()) return;
  const v = mtVfo();
  if (!v) return;
  mtg.busy = true;
  try {
    if (!mtg.map) await mtgMapOpen();
    // a new meteor: the zone lights up for a moment
    const ev = (mtData && mtData.events) || [], last = ev.findLast((e) => mtKindOk(e, "met"));
    if (last && last.ts > mtg.seen) {
      if (mtg.seen && v.base === mtg.base) { mtg.flash = performance.now() + MTG_FLASH_MS; setTimeout(mtgDrawZone, MTG_FLASH_MS + 20); }
      mtg.seen = last.ts;
    }
    // the places again after a new or newly identified echo, else once a minute (the window moves on)
    const e = ev[ev.length - 1], key = `${v.base}|${mtgHours()}`, sig = `${key}|${ev.length}|${e ? e.ts : ""}|${ev.filter((x) => x.sat || x.air).length}|${ev.filter((x) => x.sat && x.sat.span).length}`;
    if (sig !== mtg.sig || Date.now() - mtg.at > MTG_REFRESH_MS) {
      if (v.base !== mtg.base) { mtg.d = null; mtg.sel = null; mtg.base = v.base; }
      mtg.sig = sig; mtg.at = Date.now();               // also after an error: asked again in a minute, not every second
      const r = await fetch(`${v.base}/api/meteors/places?h=${mtgHours()}`);
      if (v !== mtVfo()) return;
      if (!r.ok) throw new Error(r.status === 404 ? "MAP works after the next restart of the server" : `HTTP ${r.status}`);
      mtg.d = await r.json();
      mtg.err = "";
    }
  } catch (x) {
    mtg.err = String(x.message || x);
  } finally { mtg.busy = false; }
  mtgRefresh();
}
function mtgRefresh() {
  mtgCompute();
  mtgNote();
  if (mtg.lay) { mtgDrawZone(); mtgDrawMarks(); }
}

/** MAP of the detail (HISTORY): this echo on the map; a meteor: its zone and the bands at its time. */
async function mtgShow(e) {
  const met = mtKindOk(e, "met"), old = (Date.now() / 1000 - e.ts) / 3600;
  mtg.met = met ? e : null;
  mtg.sel = met ? null : String(e.ts);
  store(`mtg_${met ? "met" : e.kind}`, "1");
  if (!met && old > mtgHours()) store("mtgSpan", String(MTG_SPANS.find((h) => h > old) || 48));
  mtgKeys();
  store("mtTab", "map");
  mtg.sig = "";
  mtTabShow();
  await mtg.run;                                        // one under way may be for the hours chosen before
  await mtgUpdate();
  if (!mtg.lay) return;
  const s = mtgSel(), mk = s && mtg.marks.get(mtg.sel);
  if (mk) { const key = String(s.ts); mtgPick(key); mtg.map.fitBounds(L.latLngBounds([mk.getLatLng(), mtg.d.tx, mtg.d.qth || mtg.d.tx]).pad(0.25), { maxZoom: 6, animate: false }); }
  else if (met && mtg.zone && mtg.zone.mid) mtg.map.setView(mtg.zone.mid, mtg.map.getZoom(), { animate: false });
  mtg.lost = !met && !s;
  mtgNote();
}

function mtgKeys() {
  for (const b of $("mtgSpan").querySelectorAll("button")) b.classList.toggle("on", Number(b.dataset.h) === mtgHours());
  for (const c of document.querySelectorAll("[data-mtg]")) c.checked = mtgOn(c.dataset.mtg);
}
$("mtgSpan").addEventListener("click", (e) => {
  const b = e.target.closest("[data-h]");
  if (!b) return;
  store("mtgSpan", b.dataset.h);
  mtgKeys(); mtgUpdate();
});
for (const c of document.querySelectorAll("[data-mtg]")) c.addEventListener("change", () => { store(`mtg_${c.dataset.mtg}`, c.checked ? "1" : "0"); mtgRefresh(); });
$("mtgSh").addEventListener("click", (e) => { if (e.target.closest("#mtgNow")) { mtg.met = null; mtgRefresh(); } });
$("mtgSel").addEventListener("click", (e) => {
  const a = e.target.closest("[data-mtg-det]");
  if (!a) return;
  store("mtTab", "hist");
  mtTabShow();
  mtDetOpen(Number(a.dataset.mtgDet));
});
$("mtDetMap").addEventListener("click", () => {      // also of an echo whose detail is gone
  const e = mtDet && (mtDet.d ? mtDet.d.echo : (mtSrcList(mtData) || []).find((x) => x.ts === mtDet.ts));
  if (e) mtgShow(e);
});
$("mtTabs").addEventListener("click", () => mtgUpdate());
mtgKeys();
mtgUpdate();
