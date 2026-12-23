// ---------- the sondes and ships of the Raspberry Pi decoders (cod_pi.js) ----------
// Read once for both users: the pages of the COMPOSITE DECODER (cod_air.js, cod_ais.js) and the COMPOSITE MAP
// (piComFeeds, asked by comPoll of app.js). ADS-B of the Pis is not here: fr24.py already has it (ADS-B RECEIVERS).
// sondes: /api/sondepi; ships: the "ais" part of status.json of the managers
// (/api/rtltcp/servers), which holds the 20 stations heard last: what was seen is kept here while the page lives.
// Nothing runs by itself: asked only when a page or the map asks, at most every 2.5 s.

window.codPi = (() => {
  const KEEP_S = 6 * 3600;                       // as the history of the COMPOSITE MAP
  const NAV = ["under way using engine", "at anchor", "not under command", "restricted manoeuvrability", "constrained by draught",
    "moored", "aground", "engaged in fishing", "under way sailing", "reserved (HSC)", "reserved (WIG)", "towing astern",
    "pushing ahead / towing alongside", "reserved", "AIS-SART / MOB / EPIRB", ""];
  const TYPES = { 30: "Fishing", 31: "Towing", 32: "Towing (long / wide)", 33: "Dredging / underwater ops", 34: "Diving ops",
    35: "Military ops", 36: "Sailing", 37: "Pleasure craft", 50: "Pilot vessel", 51: "Search and rescue vessel", 52: "Tug",
    53: "Port tender", 54: "Anti-pollution equipment", 55: "Law enforcement", 58: "Medical transport", 59: "Noncombatant ship" };
  const shipType = (c) => (!c ? "" : TYPES[c] || ({ 2: "Wing in ground", 4: "High speed craft", 6: "Passenger", 7: "Cargo", 8: "Tanker", 9: "Other" })[Math.floor(c / 10)] || "");

  const sonde = { at: 0, job: null, since: {}, src: new Map(), frames: [], station: null };
  const ais = { at: 0, job: null, src: new Map() };
  const once = (s, read) => {                    // one read at a time, and not again within 2.5 s
    if (!s.job && Date.now() - s.at > 2500) s.job = read().catch(() => {}).finally(() => { s.at = Date.now(); s.job = null; });
    return Promise.resolve(s.job).then(() => s);
  };

  // A Pi that is switched off answers only after the timeouts of the server (~7.5 s): the map and the pages do not wait for
  // it, they draw what was read until now and the answer comes with their next poll
  const WAIT_MS = 500;
  const soon = (p, s) => Promise.race([p, new Promise((r) => setTimeout(r, WAIT_MS))]).then(() => s);

  // the single messages of the Pis (MQTT, kept by the launcher: pi_msgs.py): every one once, the newest 500 of a dongle
  const msg = {};
  function msgs(kind) {
    const m = msg[kind] || (msg[kind] = { at: 0, job: null, n: 0, run: 0, list: [], sources: [] });
    return once(m, async () => {
      let d = await (await fetch(`/api/pimsgs?kind=${kind}&since=${m.n}`)).json();
      if (m.run && d.run !== m.run) { m.list.length = 0; d = await (await fetch(`/api/pimsgs?kind=${kind}&since=0`)).json(); }   // RADIMCOM restarted
      m.run = d.run; m.n = d.n; m.sources = d.sources;
      m.list.push(...d.msgs);
      if (m.list.length > 4000) m.list.splice(0, m.list.length - 4000);
    });
  }
  /** Is a message of this dongle (host from the MQTT topic, serial) one of the source s? */
  const mine = (s, x) => s.id.split("|")[1] === x.serial && x.host.toLowerCase().startsWith(s.host.toLowerCase());

  /** A frame of a Pi decoder into its sonde (as sondeUpdate of app.js does for a VFO). */
  function addFrame(src, f) {
    const serial = f.serial || `${f.type}-${((f.freq_hz || 0) / 1e6).toFixed(3)}`;
    const uid = `${serial}|${f.seq ?? f.frame ?? f.time}`;       // the same frame comes by MQTT and by REST
    if (src.seen.has(uid)) return false;
    src.seen.add(uid);
    if (src.seen.size > 6000) src.seen.delete(src.seen.values().next().value);
    let s = src.items.get(serial);
    if (!s) src.items.set(serial, s = { serial, type: f.type, first: f.time, last: 0, n: 0, pts: [], max_alt: null, burst: false });
    s.n++;
    s.last = Math.max(s.last, f.time);
    for (const k of ["frame", "batt", "sats", "freq_hz", "encrypted", "gps_time", "temp", "rh", "temp_h", "pres", "cal_n", "subtype"]) if (f[k] != null) s[k] = f[k];
    if (f.lat == null) return true;
    for (const k of ["lat", "lon", "alt", "vh", "dir", "vv"]) if (f[k] != null) s[k] = f[k];
    s.pos_time = f.time;
    s.max_alt = Math.max(s.max_alt ?? f.alt, f.alt);
    if (!s.burst && f.vv < -8 && s.max_alt - f.alt > 200 && s.max_alt > 5000) { s.burst = true; s.burst_alt = s.max_alt; }
    const last = s.pts[s.pts.length - 1];
    if (!last || f.time - last[3] >= 2) { s.pts.push([f.lat, f.lon, f.alt, f.time, f.temp ?? null, f.rh ?? null]); if (s.pts.length > 6000) s.pts.splice(1, 1); }
    return true;
  }

  async function readSondes() {
    const d = await satFetch(`/api/sondepi?since=${encodeURIComponent(JSON.stringify(sonde.since))}`);
    sonde.station = d.station || sonde.station;
    const seen = new Set();
    for (const srv of d.servers || []) for (const g of srv.dongles) {
      const id = `pi:${srv.addr}|${g.serial}`;
      let s = sonde.src.get(id);
      if (g.mode !== "sonde" && !s) continue;
      if (!s) sonde.src.set(id, s = { id, items: new Map(), seen: new Set() });
      seen.add(id);
      const a = g.sonde || {}, host = String(srv.host).split(".")[0];
      Object.assign(s, { host, label: `${srv.host} · ${g.serial}`, short: host, on: g.mode === "sonde" && !!g.running, msgs: a.messages ?? null,
        extra: [a.cpu_pct != null ? `decoder CPU ${a.cpu_pct} %` : "", srv.temp_c != null ? `${srv.temp_c} °C` : ""].filter(Boolean).join(" · ") });
      if (g.seq != null) sonde.since[`${srv.addr}|${g.serial}`] = g.seq;
      for (const f of g.frames || []) if (addFrame(s, f)) sonde.frames.push([f, id]);
    }
    const mq = await msgs("sonde").catch(() => null);
    if (mq) for (const x of mq.list) for (const s of sonde.src.values()) if (mine(s, x) && addFrame(s, x.d)) sonde.frames.push([x.d, s.id]);
    if (sonde.frames.length > 2000) sonde.frames.splice(0, sonde.frames.length - 2000);
    const old = Date.now() / 1000 - KEEP_S;
    for (const [id, s] of sonde.src) {
      if (!seen.has(id)) s.on = false;
      for (const [k, x] of s.items) if (x.last < old) s.items.delete(k);
    }
  }

  function addShip(s, r) {
    let m = s.items.get(r.mmsi);
    if (!m) s.items.set(r.mmsi, m = { mmsi: r.mmsi, pts: [], first: r.time, n: 0, country: "", cc: "", name: "", callsign: "", shiptype: "",
      dest: "", status: "", station: "ship" });
    for (const k of ["lat", "lon", "sog", "cog", "hdg", "name", "callsign", "dest", "draught", "alt", "country", "cc"]) if (r[k] != null && r[k] !== "") m[k] = r[k];
    if (r.shiptype != null && r.shiptype !== "") m.shiptype = typeof r.shiptype === "number" ? shipType(r.shiptype) : r.shiptype;   // status.json: codes
    if (r.status != null && r.status !== "") m.status = typeof r.status === "number" ? NAV[r.status] || "" : r.status;
    if (r.station && r.station !== "ship") m.station = r.station;
    else if (r.type === 4) m.station = "base station"; else if (r.type === 21) m.station = "aid to navigation"; else if (r.type === 9) m.station = "SAR aircraft";
    m.last = Math.max(m.last || 0, r.time);
    if (r.lat != null) {
      m.pos_time = r.time;
      const p = m.pts[m.pts.length - 1];
      if (!p || p.lat !== r.lat || p.lon !== r.lon) { m.pts.push({ lat: r.lat, lon: r.lon, t: r.time }); if (m.pts.length > 300) m.pts.shift(); }
    }
    return m;
  }

  async function readShips() {
    const d = await satFetch("/api/rtltcp/servers");
    const seen = new Set();
    for (const x of d.servers || []) {
      const st = x.status || {}, name = st.hostname || x.host || x.server;
      for (const dg of st.dongles || []) {
        if (dg.server !== "ais") continue;
        const a = dg.ais || {}, id = `pi:${x.server}|${dg.serial}`, host = String(name).split(".")[0];
        let s = ais.src.get(id);
        if (!s) ais.src.set(id, s = { id, items: new Map(), n: 0, msgList: [] });
        seen.add(id);
        Object.assign(s, { host, label: `${name} · ${dg.serial}`, short: host, on: a.state === "running", msgs: a.messages ?? null,
          extra: [a.cpu_pct != null ? `decoder CPU ${a.cpu_pct} %` : "", a.bad ? `${a.bad} bad` : ""].filter(Boolean).join(" · ") });
        for (const r of a.ships || []) { const m = addShip(s, r); if (r.n) m.n = Math.max(m.n, r.n); }
      }
    }
    const mq = await msgs("ais").catch(() => null);
    if (mq) for (const x of mq.list) for (const s of ais.src.values()) {
      if (!mine(s, x) || x.n <= s.n) continue;
      s.n = x.n;
      const m = addShip(s, x.d);
      if (!m.n) m.n = 1;
      s.msgList.push(x.d);
      if (s.msgList.length > 500) s.msgList.shift();
    }
    const old = Date.now() / 1000 - KEEP_S;
    for (const [id, s] of ais.src) {
      if (!seen.has(id)) s.on = false;
      for (const [k, m] of s.items) if (m.last < old) s.items.delete(k);
    }
  }

  return { sondes: () => soon(once(sonde, readSondes), sonde), ships: () => soon(once(ais, readShips), ais), soon, msgs, mine };
})();

/** COMPOSITE MAP: the sondes and ships of the Pis as feeds of their own (one button each among the sources), in the
 *  shape of /api/positions of a VFO; comMerge joins the same serial / MMSI with what the VFOs hear. */
window.piComFeeds = async () => {
  const [so, sh] = await Promise.all([codPi.sondes(), codPi.ships()]);
  const feeds = new Map();
  const feed = (src, s, items) => {
    if (s.on || items.length) feeds.set(`~pi ${s.host} ${s.id.split("|")[1]} ${src}`, { codId: s.id, sources: s.on ? [src] : [], hist_sources: s.on ? [] : [src], items, gs: [] });
  };
  for (const s of so.src.values()) feed("sonde", s, [...s.items.values()].filter((x) => x.lat != null).map((x) => {
    const step = Math.max(1, Math.ceil(x.pts.length / 600));
    const pts = x.pts.filter((p, i) => i % step === 0 || i === x.pts.length - 1);
    const sondeData = { ...x, pts: pts.map((p) => [p[0], p[1], p[2], p[3]]) };
    if (so.station) { const a = sondeAzEl({ lat: so.station[0], lon: so.station[1], alt: 0 }, x); Object.assign(sondeData, { az: a.az, el: a.el, dist: a.km }); }
    return { src: "sonde", id: x.serial, label: `${x.serial} ${x.type || ""}`.trim(), lat: x.lat, lon: x.lon, alt_m: x.alt == null ? null : Math.round(x.alt),
      t: x.pos_time || x.last, trail: pts.map((p) => [p[0], p[1], p[3]]), burst: !!x.burst, sonde: sondeData };
  }));
  for (const s of sh.src.values()) feed("ais", s, [...s.items.values()].filter((m) => m.lat != null).map((m) => (
    { src: "ais", id: String(m.mmsi), label: m.name || m.callsign || String(m.mmsi), lat: m.lat, lon: m.lon, alt_m: null, t: m.pos_time || m.last,
      trail: m.pts.map((p) => [p.lat, p.lon, p.t]), track: m.hdg ?? m.cog, ship: { ...m, pts: undefined } })));
  return feeds;
};

/** COMPOSITE MAP (comPoll of app.js): a source switched off in SOURCES of a COMPOSITE DECODER page adds nothing to the
 *  map (its decoder goes on; switched on again, its objects are back with the next read). The choice is the pages' own
 *  (cod_<page>_off): "vfo:A", "rx:<ADS-B receiver>", "pi:<server>|<serial>". */
window.codMapFilter = (feeds) => {
  const off = {};
  for (const k of ["adsb", "ais", "sonde"]) {
    try { off[k] = new Set(JSON.parse(recall(`cod_${k}_off`) || "[]")); } catch { off[k] = new Set(); }
  }
  for (const [key, d] of feeds) {
    const items = d.items.filter((i) => {
      if (i.src === "fr24") return !off.adsb.has("rx:" + i.rx);
      const set = off[i.src];
      return !set || !set.has(d.codId || "vfo:" + key);
    });
    if (items.length !== d.items.length) feeds.set(key, { ...d, items });
  }
};
