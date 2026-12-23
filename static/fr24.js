// ---------- ADS-B RECEIVERS (fr24.py): the FR24 receiver, dump1090 / readsb boxes, Pi decoders: BaseStation streams ----------
// Loaded after app.js and uses its globals ($, vbase, bodyTab, escHtml, renderAdsbInfo, renderAdsbView, onAdsb).
// app.js calls fr24SetStart when SETTINGS › ADS-B RECEIVERS opens, fr24ComFeed from the COMPOSITE poll (a feed of its
// own, "~fr24", source "fr24") and fr24AdsbTag in the ADS-B aircraft table. The server holds the connection to the
// receiver only while these ask (fr24.py IDLE_S) or the ADS-B decoder has FR24 ticked.

var FR24_TRAIL_S = 1800;           // trail kept on the COMPOSITE map (the server keeps 30 min of points too)
var fr24Timer = null;              // SETTINGS page poll
var fr24Rxs = [];                  // the receivers as the server has them (SETTINGS › ADS-B RECEIVERS)
var fr24Tr = new Map();            // hex -> [[lat, lon, t, (emergency squawk)]…] joined over the COMPOSITE polls
var fr24Since = 0;                 // server time of the last COMPOSITE answer: only newer trail points are asked
var fr24Radar = "";                // FR24 radar code of the receiver (F-LZPP1…), read by the server from its status page

/** "FR24 F-LZPP1": the name of the source everywhere (COMPOSITE keys, popups, details; ADS-B map and list). */
function fr24Name() { return fr24Radar ? `FR24 ${fr24Radar}` : "ADS-B"; }
function fr24TakeRadar(d) {
  fr24Radar = (d && d.radar) || "";
  if (typeof COM_SRC !== "undefined" && COM_SRC.fr24) COM_SRC.fr24[0] = fr24Name();
}

async function fr24Api(path, body) {
  const r = await fetch(vbase + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

// ----- SETTINGS › ADS-B RECEIVERS -----

function fr24PanelOpen() {
  const p = document.querySelector('[data-set-panel="fr24"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function fr24SetStart() {
  fr24SetLoad();
  if (!fr24Timer) fr24Timer = setInterval(() => { if (fr24PanelOpen()) fr24SetLoad(); else { clearInterval(fr24Timer); fr24Timer = null; } }, 2000);
}

async function fr24SetLoad() {
  try {
    fr24SetRender(await fr24Api("/api/fr24"));
  } catch (e) { $("fr24Info").textContent = e.message; }
}

const fr24Age = (s) => { const a = Math.round(Date.now() / 1000 - s); return a < 120 ? `${a} s` : a < 7200 ? `${Math.round(a / 60)} min` : `${Math.round(a / 3600)} h`; };

function fr24SetRender(d) {
  fr24TakeRadar(d);
  const rxs = fr24Rxs = d.receivers || [], e = escHtml;
  const nOn = rxs.filter((r) => r.on).length, nCon = rxs.filter((r) => r.on && r.status === "connected").length;
  $("fr24Info").textContent = !rxs.length ? "no receiver set up" : `${nOn} of ${rxs.length} in use${nOn ? ` · ${nCon} connected` : ""}`;
  $("fr24Info").classList.toggle("err", d.status === "error");
  // one STATION block per receiver: tick, name (AUTO = added by a Raspberry Pi), state, address, messages, aircraft,
  // EDIT / remove; those set up by hand first (in the order added), those found on the servers (AUTO) under them
  const blk = (r) => {
    const st = !r.on ? ["OFF", "", "off"] : r.status === "connected" ? ["CONNECTED", "ok", "lit"] :
      r.status === "error" ? ["ERROR", "bad", "bad"] : [r.status.toUpperCase(), "warn", "warn"];
    const addr = `${r.host}:${r.port}`, nm = r.radar ? `${r.name} · ${r.radar}` : r.name;
    const info = r.on && r.status === "error" ? `<em class="err" title="${e(r.error || "")}">${e(r.error || "no connection")}</em>`
      : `<em>${r.on && r.since ? `connected for ${fr24Age(r.since)}` : r.on ? "…" : "not used"}</em>`;
    return `<div class="sdg-b fr24-b ${st[2]}${r.auto ? " fr24-found" : ""}" data-rx="${e(r.id)}">` +
      `<b><input type="checkbox" data-fr24-on${r.on ? " checked" : ""} title="Use this receiver">` +
      `<span class="fr24-nm" title="${e(nm)}${r.auto ? ` · found on ${e(r.server)} (its ADS-B decoder) · Double-click: show it in REMOTE DONGLES` : ""}">${e(nm)}</span>` +
      `<span class="rtl-tag ${st[1]}">${st[0]}</span></b>` +
      `<div class="fr24-body"><div class="fr24-kv"><span>Address</span><em title="${e(addr)}">${r.auto ? e(addr) : `<a href="http://${e(r.host)}/" target="_blank" rel="noopener">${e(addr)}</a>`}</em>` +
      `<span>Messages</span><em>${r.on ? `${r.rate || 0}/s` : "–"}</em>` +
      `<span>Aircraft</span><em title="aircraft (with a position) last heard by this receiver">${r.on ? `${r.aircraft || 0} (${r.with_pos || 0} with a position)` : "–"}</em>` +
      `<span>State</span>${info}` +
      (r.auto ? `<span>Server</span><em title="ADS-B decoder of the rtltcp-manager on ${e(r.server)}">${e(r.server)}</em>` : "") + `</div>` +
      `<div class="fr24-keys">${r.auto ? "" : `<button class="key small" data-fr24-edit title="Edit ${e(r.name)}">EDIT</button>`}` +
      `<button class="key small" data-fr24-del title="Remove ${e(r.name)}${r.auto ? " (it is added again while its decoder runs; untick it to leave it out)" : ""}">✕</button></div></div></div>`;
  };
  const man = rxs.filter((r) => !r.auto), aut = rxs.filter((r) => r.auto);
  $("fr24Rx").innerHTML = (man.length ? `<div class="fr24-grid">${man.map(blk).join("")}</div>` : "") +
    (aut.length ? `<span class="sdg-sec" title="Added by the rtltcp-manager of a Raspberry Pi whose ADS-B decoder runs (REMOTE DONGLES)">FOUND ON SERVERS</span>` +
      `<div class="fr24-grid">${aut.map(blk).join("")}</div>` : "");
  const w = d.web || {};
  const rows = [
    ["Radar code", w.radar ? `<b class="fr24-c">${e(w.radar)}</b>${w.feeding ? ` · feeding FR24: ${e(w.feeding)}` : ""}` : ""],
    ["Messages", d.on ? `${d.rate || 0}/s · ${(d.count || 0).toLocaleString("en-US")} since the server start` : ""],
    ["Aircraft", d.on ? `${d.aircraft || 0} (${d.with_pos || 0} with a position), all receivers together${w.ac ? ` · the FR24 receiver itself counts ${e(w.ac)}` : ""}` : ""],
    ["FR24 receiver", [w.status && `status ${w.status}`, w.gps && `GPS antenna ${w.gps}`, w.sats && `${w.sats} satellites`, w.temp, w.uptime && `up ${w.uptime}`].filter(Boolean).map(e).join(" · ")],
  ].filter((r) => r[1]);
  $("fr24Stat").innerHTML = rows.map(([k, v]) => `<tr><th>${k}</th><td>${v}</td></tr>`).join("");
}

/** Saves the whole list (the server checks it) and shows it as the server keeps it. */
async function fr24SaveRxs(list, ok) {
  const msg = $("fr24Msg");
  try {
    fr24SetRender(await fr24Api("/api/fr24/receivers", { receivers: list.map(({ id, name, host, port, on }) => ({ id, name, host, port, on })) }));
    fr24Tr.clear();
    fr24Since = 0;
    msg.textContent = ok || "Saved";
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  setTimeout(() => { msg.textContent = ""; }, 3000);
}
$("fr24Rx").addEventListener("change", (ev) => {
  const tr = ev.target.closest("[data-rx]");
  if (!tr || !ev.target.matches("[data-fr24-on]")) return;
  fr24SaveRxs(fr24Rxs.map((r) => r.id === tr.dataset.rx ? { ...r, on: ev.target.checked } : r));
});
$("fr24Rx").addEventListener("click", (ev) => {
  const tr = ev.target.closest("[data-rx]");
  if (!tr) return;
  if (ev.target.closest("[data-fr24-edit]")) fr24DlgOpen(fr24Rxs.find((r) => r.id === tr.dataset.rx));
  else if (ev.target.closest("[data-fr24-del]")) fr24SaveRxs(fr24Rxs.filter((r) => r.id !== tr.dataset.rx), "Removed");
  else if (!ev.target.closest("input, button, a") && tr.classList.contains("fr24-found")) {
    // a double-click on a receiver found on a server (two clicks within 400 ms: the block may be drawn again between
    // them, so the browser's dblclick may not come): REMOTE DONGLES shows the dongle of its ADS-B decoder
    const now = Date.now(), last = fr24LastClick;
    fr24LastClick = { id: tr.dataset.rx, t: now };
    if (!last || last.id !== tr.dataset.rx || now - last.t > 400) return;
    fr24LastClick = null;
    window.getSelection()?.removeAllRanges();
    const r = fr24Rxs.find((x) => x.id === tr.dataset.rx);
    if (r && typeof srcsShowRemote === "function") fr24ShowFound(r);
  }
});
let fr24LastClick = null;
/** REMOTE DONGLES with the dongle of the receiver's ADS-B decoder flashed, its small window unfolded. The serial comes
 *  from the servers' status that REMOTE DONGLES loads: waited for (max 12 s) when the tab was not open yet. */
async function fr24ShowFound(r) {
  let ser = fr24DecSerial(r.server);
  if (!ser) {
    document.querySelector('[data-set-tab="rtl"]')?.click();
    for (let i = 0; i < 60 && !ser; i++) {
      await new Promise((ok) => setTimeout(ok, 200));
      ser = fr24DecSerial(r.server);
      if ((rtl.data?.servers || []).some((x) => x.server === r.server && x.status)) break;
    }
  }
  if (ser) rtlAdsbHide.delete(`${ser}@${r.server}`);
  srcsShowRemote(`|${ser}@${r.server}`);
}
/** The serial of the dongle that runs the ADS-B decoder of a server, from the last REMOTE DONGLES poll ("" = not known:
 *  then REMOTE DONGLES shows the server's card). */
function fr24DecSerial(server) {
  const s = (typeof rtl !== "undefined" && rtl.data && rtl.data.servers || []).find((x) => x.server === server);
  const d = ((s && s.status && s.status.decoders) || []).find((x) => x.kind === "adsb");
  return d ? d.serial : "";
}

// ----- the form of one receiver set up by hand (ADD NEW ADS-B RECEIVER, EDIT): the fields of the former FR24 RECEIVER -----
let fr24DlgId = null;               // id of the receiver edited, null = a new one
function fr24DlgOpen(r) {
  const f = $("fr24Form"), web = $("fr24DlgWeb");
  fr24DlgId = r ? r.id : null;
  $("fr24DlgTitle").textContent = r ? `ADS-B RECEIVER · ${r.name}` : "NEW ADS-B RECEIVER";
  f.elements.name.value = r ? r.name : "";
  f.elements.host.value = r ? r.host : "";
  f.elements.port.value = r ? r.port : 30003;
  f.elements.on.checked = r ? r.on : true;
  web.hidden = !r;
  if (r) web.href = `http://${r.host}/`;
  $("fr24DlgMsg").textContent = "";
  $("fr24Dlg").hidden = false;
  f.elements[r ? "name" : "host"].focus();
}
$("fr24New").addEventListener("click", () => fr24DlgOpen(null));
$("fr24DlgCancel").addEventListener("click", () => { $("fr24Dlg").hidden = true; });
$("fr24Dlg").addEventListener("keydown", (ev) => { if (ev.key === "Escape") $("fr24Dlg").hidden = true; });
$("fr24Form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target, el = f.elements;
  const x = { name: el.name.value.trim(), host: el.host.value.trim(), port: Number(el.port.value) || 30003, on: el.on.checked };
  const list = fr24DlgId ? fr24Rxs.map((r) => r.id === fr24DlgId ? { ...r, ...x } : r) : [...fr24Rxs, x];
  try {
    fr24SetRender(await fr24Api("/api/fr24/receivers", { receivers: list.map(({ id, name, host, port, on }) => ({ id, name, host, port, on })) }));
    fr24Tr.clear();
    fr24Since = 0;
    $("fr24Dlg").hidden = true;
    $("fr24Msg").textContent = fr24DlgId ? "Saved" : "Added";
    setTimeout(() => { $("fr24Msg").textContent = ""; }, 3000);
  } catch (e) { $("fr24DlgMsg").textContent = `Not saved: ${e.message}`; }
});

// ----- COMPOSITE: the aircraft of the receiver as a feed of their own -----

/** The aircraft of the receiver with their trails joined over the polls: s = {tr: Map, since} of one user (the
 *  COMPOSITE, the ADS-B map). [] with s.off when no receiver is set up, null when the server does not answer. */
async function fr24Pull(s) {
  let d;
  try { d = await fr24Api(`/api/fr24?ac=1&since=${s.since ? s.since - 2 : 0}`); } catch { return null; }
  fr24TakeRadar(d);
  s.off = !d.host || !d.on;
  s.err = d.status === "error" ? d.error : "";
  if (s.off) { s.tr.clear(); s.since = 0; return []; }
  s.since = d.t;
  const seen = new Set();
  for (const a of d.aircraft || []) {
    seen.add(a.icao);
    const tr = s.tr.get(a.icao) || [];
    for (const p of a.trail || []) if (!tr.length || p[2] > tr[tr.length - 1][2]) tr.push(p);
    while (tr.length && d.t - tr[0][2] > FR24_TRAIL_S) tr.shift();
    s.tr.set(a.icao, tr);
    a.trail = tr;
  }
  for (const k of [...s.tr.keys()]) if (!seen.has(k)) s.tr.delete(k);
  return d.aircraft || [];
}

/** {sources, hist_sources, items, gs} in the shape of /api/positions, or null when no receiver is set up. */
async function fr24ComFeed() {
  const s = { tr: fr24Tr, since: fr24Since };
  const list = await fr24Pull(s);
  fr24Since = s.since;
  if (!list || s.off) return null;
  const items = [];
  for (const a of list) {
    const tr = a.trail;
    if (a.lat == null) continue;
    items.push({ src: "fr24", rx: a.src, id: a.icao, label: a.flight || a.icao, lat: a.lat, lon: a.lon, alt_m: a.alt == null ? null : Math.round(a.alt * 0.3048),
      t: a.pos_time || a.last, trail: tr, track: a.track,
      air: { hex: a.icao, reg: (a.net && a.net.reg) || "", flight: a.flight || "", type: (a.net && a.net.type) || "", desc: (a.net && a.net.desc) || "", alt_ft: a.alt, gs_kt: a.gs, squawk: a.squawk || "",
        ground: !!a.ground, track: a.track, vs_fpm: a.vrate ?? null, gs: "", n: a.n || 0 } });
  }
  return { sources: ["fr24"], hist_sources: [], items, gs: [] };
}

// ----- DECODERS › ADS-B: FR24 ticked = the aircraft of the receiver join those decoded here -----

/** The F after the ICAO address: also (white) or only (cyan) heard by the ADS-B RECEIVER. */
function fr24AdsbTag(a) {
  if (!a.fr24) return "";
  return a.n ? `<span class="fr24-tag" title="Also heard by the local ${fr24Name()} receiver">F</span>`
    : `<span class="fr24-tag only" title="Only the local ${fr24Name()} receiver hears it (not decoded here)">F</span>`;
}

$("adsbFr24").addEventListener("change", async () => {
  const on = $("adsbFr24").checked;
  try {
    const d = await fr24Api("/api/adsb", { action: "fr24", on });
    renderAdsbInfo(d);
    if (on && d.fr24_rx && !d.fr24_rx.host) $("adsbStatus").textContent = "FR24: add a receiver in SETTINGS › ADS-B RECEIVERS";
    if (!on) renderAdsbView();
  } catch (e) { $("adsbStatus").textContent = `FR24: ${e.message}`; }
});

// ----- DECODERS › ADS-B › MAP: ADS-B RECEIVER = the aircraft of the receiver as a layer of their own (cyan) -----
// Independent of FR24 above (that one joins them into the decoder on the server): this one only draws, also while
// the decoder has nothing; an aircraft the decoder already shows is not drawn twice.

var fr24MapOn = recall("adsbFr24Map") === "1";
var fr24MapS = { tr: new Map(), since: 0, off: false, err: "" };
var fr24MapAc = [], fr24MapAt = 0;

async function fr24MapLoad() {
  if (!fr24MapOn || Date.now() - fr24MapAt < 4000) return;
  fr24MapAt = Date.now();
  const list = await fr24Pull(fr24MapS);
  if (list) fr24MapAc = list;
}

function fr24MapPopup(a) {
  const esc = escHtml, c = icaoCountry(a.icao);
  const lines = [`<b>${esc(a.flight || a.icao)}</b> ICAO ${a.icao}${c ? ` · ${esc(c.name)}` : ""}`];
  const n = a.net || {}, rt = [n.reg, n.type, n.desc].filter(Boolean).join(" · ");
  if (rt) lines.push(`${esc(rt)} <span class="muted">(${esc(n.src || "adsb.fi")})</span>`);
  const nav = [a.squawk ? `squawk ${a.squawk}` : "", adsbAlt(a) ? `${adsbAlt(a)} ft` : "", a.vrate != null ? `${a.vrate > 0 ? "+" : ""}${a.vrate} ft/min` : "",
    adsbSpd(a) ? `${adsbSpd(a)} kt` : "", adsbTrk(a)].filter(Boolean).join(" · ");
  if (nav) lines.push(esc(nav));
  if (a.emergency) lines.push(`<span class="sq-emerg">${esc(a.emergency.toUpperCase())}</span>`);
  lines.push(`position ${a.lat.toFixed(4)}, ${a.lon.toFixed(4)} (${adsbAge(a.pos_time)} ago)${a.dist_km != null ? ` · ${Math.round(a.dist_km)} km, ${a.az}°` : ""}`);
  lines.push(`<span class="fr24-c">local ${fr24Name()} receiver</span> · ${a.n} msgs · <a href="${adsbGlobe(a.icao)}" target="_blank" rel="noopener">globe.adsb.fi</a>`);
  return lines.join("<br>");
}

/** Called by renderAdsbMap: draws the layer (or empties it when off). Returns the number drawn. The marks stay and
 *  are only moved (like those of the decoder): a new mark on each redraw would close the open bubble at once.
 *  The selection is the one of the decoder map (adsbSel): red, its bubble open; a click on the map drops it. */
async function fr24MapDraw() {
  if (!adsbMapLayers) return 0;
  if (!adsbMapLayers.fr24) {
    adsbMapLayers.fr24 = { tracks: L.layerGroup(), planes: L.layerGroup().addTo(adsbMap), marks: new Map() };
  }
  const lay = adsbMapLayers.fr24;
  if (fr24MapOn) await fr24MapLoad();
  lay.tracks.clearLayers();
  // the trails inside those of the decoder: the Trails switch of the map (mapPrecip) hides them all; renderAdsbMap
  // empties that group on each redraw, so this one goes back in every time
  if (!adsbMapLayers.tracks.hasLayer(lay.tracks)) lay.tracks.addTo(adsbMapLayers.tracks);
  const keep = new Set(), now = Date.now() / 1000;
  if (fr24MapOn) {
    for (const a of fr24MapAc) {
      const own = adsbAc.get(a.icao);
      if (a.lat == null || (own && adsbPos(own))) continue;   // the decoder shows it already
      keep.add(a.icao);
      const sel = a.icao === adsbSel;
      if (a.trail.length > 1) L.polyline(a.trail.map((p) => [p[0], p[1]]), { color: sel ? "#ff4b3c" : "#5ee6e6", weight: sel ? 2.5 : 1.5, opacity: sel ? 0.9 : 0.45, interactive: false }).addTo(lay.tracks);
      const old = now - a.last > ADSB_OLD_S;
      const cls = `hfdl-plane adsb-plane fr24${sel ? " sel" : ""}${old ? " old" : ""}${adsbEmerg(a) ? " emerg" : ""}${a.ground ? " ground" : ""}`;
      const svg = `<svg viewBox="0 0 24 24" style="transform: rotate(${Math.round(a.track ?? 0)}deg)"><path d="M12 2c.6 0 1 .9 1 2v5.2l8 4.6v2l-8-2.5v4.9l2.2 1.6V21L12 20.2 8.8 21v-1.2L11 18.2v-4.9l-8 2.5v-2l8-4.6V4c0-1.1.4-2 1-2z"/></svg>`;
      const alt = adsbAlt(a);
      let mk = lay.marks.get(a.icao);
      if (!mk) {
        mk = L.marker([a.lat, a.lon]).bindPopup("").bindTooltip("", { permanent: true, direction: "bottom", offset: [0, 8], className: "ais-label" }).addTo(lay.planes);
        mk.on("click", () => { adsbSel = a.icao; renderAdsbMap().then(() => { const m = lay.marks.get(a.icao); if (m && !m.isPopupOpen()) m.openPopup(); }); });
        lay.marks.set(a.icao, mk);
      }
      mk.setLatLng([a.lat, a.lon]);
      const key = cls + Math.round(a.track ?? 0);   // a new icon only when it changes (it is a new element)
      if (mk._fr24Key !== key) { mk._fr24Key = key; mk.setIcon(L.divIcon({ className: cls, html: svg, iconSize: [22, 22], iconAnchor: [11, 11] })); }
      mk.setTooltipContent(`${escHtml(a.flight || a.icao)}${alt ? `<br>${alt}` : ""}`);
      mk.setPopupContent(fr24MapPopup(a));
    }
  }
  for (const [k, mk] of lay.marks) if (!keep.has(k)) { mk.remove(); lay.marks.delete(k); }
  fr24MapShown = fr24MapAc.filter((a) => keep.has(a.icao)).sort((x, y) => (adsbEmerg(y) - adsbEmerg(x)) || (y.last - x.last));
  return keep.size;
}
var fr24MapShown = [];   // the aircraft drawn by the layer now (for the list beside the map)

/** Rows of the list right of the map: the aircraft of the layer, after those of the decoder (cyan). */
function fr24MapListHtml() {
  if (!fr24MapOn || !fr24MapShown.length) return "";
  const now = Date.now() / 1000;
  return `<div class="ais-ml-head fr24-c">${fr24MapShown.length} more from the ${fr24Name()} receiver</div>` +
    fr24MapShown.map((a) => {
      const c = icaoCountry(a.icao);
      return `<div class="ais-ml adsb-ml fr24-ml${a.icao === adsbSel ? " sel" : ""}${now - a.last > ADSB_OLD_S ? " old" : ""}${adsbEmerg(a) ? " emerg" : ""}" data-fr24="${a.icao}">` +
        `${c && c.cc ? `<img src="${flagUrl(c.cc)}" alt="" title="${escHtml(c.name)}">` : "<span></span>"}` +
        `<b>${escHtml(a.flight || a.icao)}</b><span class="mmsi">${a.icao}</span><span class="stype">${adsbAlt(a)}</span>` +
        `<span>${a.dist_km == null ? "" : `${Math.round(a.dist_km)} km`}</span><span class="age">${adsbAge(a.last)}</span></div>`;
    }).join("");
}

$("adsbMapList").addEventListener("click", (e) => {
  const r = e.target.closest("[data-fr24]");
  if (!r) return;
  const icao = r.dataset.fr24;
  adsbSel = icao;
  renderAdsbMap().then(() => {
    const mk = adsbMapLayers && adsbMapLayers.fr24 && adsbMapLayers.fr24.marks.get(icao);
    if (!mk) return;
    adsbMap.setView(mk.getLatLng(), Math.max(adsbMap.getZoom(), 8));
    mk.openPopup();
  });
});

/** The part of the map note about the layer. */
function fr24MapNote(n) {
  if (!fr24MapOn) return "";
  if (fr24MapS.off) return " · ADS-B RECEIVERS: none in use (SETTINGS › ADS-B RECEIVERS)";
  return ` · cyan = ${fr24Name()} receiver (${n} more aircraft${fr24MapS.err ? `, ${fr24MapS.err}` : ""})`;
}

$("adsbFr24Map").checked = fr24MapOn;
$("adsbFr24Map").addEventListener("change", () => {
  fr24MapOn = $("adsbFr24Map").checked;
  store("adsbFr24Map", fr24MapOn ? "1" : "0");
  fr24MapAt = 0;
  const lay = adsbMapLayers && adsbMapLayers.fr24;
  if (!fr24MapOn && lay && lay.marks) {   // off: away at once, not only at the next redraw
    lay.tracks.clearLayers();
    for (const mk of lay.marks.values()) mk.remove();
    lay.marks.clear();
    fr24MapAc = [];
  }
  renderAdsbMap();
});
// the decoder's own 5 s redraw runs only while it has aircraft: the layer keeps moving without them too
setInterval(() => { if (fr24MapOn && !adsbAc.size && adsbView === "map" && !$("adsbCard").hidden) renderAdsbMap(); }, 5000);

// the radar code at once (from data/fr24.json, without connecting): the names are right before the first poll
vfoReady.then(() => fr24Api("/api/fr24?peek=1")).then(fr24TakeRadar).catch(() => { /* an older server */ });
