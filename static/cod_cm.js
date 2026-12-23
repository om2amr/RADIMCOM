// ---------- COMMUNITY data in the COMPOSITE DECODER and on the COM map (cod_cm.js) ----------
// Reads /api/community/dec (community_dec.py, launcher): {n, on, msgs: [envelope, …]}, envelope = the MQTT message
// {uid, vfo, ts, loc, freq_hz, dec, data}. n = the number to ask from next time, on = receiving of this decoder is on.
// A station sends only what is new (rtltcp-manager 1.5.4): a message holds what names the object and what changed, so
// the values are merged here. Nothing is read while nobody asks: the pages and the map call codCm.read().

(function (root) {
  const KEEP_S = { adsb: 60, sonde: 3600, ism: 3600 };     // an object silent this long is dropped
  const PTS_MAX = 2000;                                    // points of one sonde track
  const LOG_MAX = 500, RETRY_S = 60, ADSB_POS_S = 60;      // no API (RADIMCOM without it): asked again after RETRY_S
  const id = {
    adsb: (d) => d.icao,
    sonde: (d) => d.serial,
    ism: (d) => (d.model == null ? null : `${d.model}|${d.id ?? ""}|${d.channel ?? ""}`),
  };

  /** A store of one decoder: add(messages) merges them, list(now) = the objects heard lately. */
  function store(kind) {
    const log = [];
    let seq = 0;
    const objs = new Map();                                // uid|vfo|object -> {uid, vfo, data, t, posT, pts}
    function one(m, d) {
      const name = d && id[kind](d);
      const t = Date.parse(m.ts) / 1000;
      if (name == null || name === "" || !Number.isFinite(t)) return;
      const key = `${m.uid}|${m.vfo}|${name}`;
      let o = objs.get(key);
      if (!o) objs.set(key, o = { uid: String(m.uid), vfo: String(m.vfo), data: {}, t, posT: null, pts: [], n: 0, loc: null });
      Object.assign(o.data, d);
      o.t = Math.max(o.t, t);
      o.n += 1;
      o.anon = !!m.anon;                                   // not in the list of members: no name shown
      if (kind !== "adsb") { log.push({ n: ++seq, rx: t, uid: o.uid, vfo: o.vfo, anon: o.anon, d: { ...o.data } }); if (log.length > LOG_MAX) log.shift(); }
      o.loc = m.loc || o.loc;
      o.freq_hz = m.freq_hz ?? o.freq_hz;
      if (typeof d.lat === "number" && typeof d.lon === "number") {     // a new position: its time, and the track of a sonde
        o.posT = t - (typeof d.seen_pos === "number" ? d.seen_pos : 0);
        if (kind === "sonde") {
          o.pts.push([d.lat, d.lon, o.data.alt ?? null, o.posT]);
          if (o.pts.length > PTS_MAX) o.pts.shift();
        }
      }
    }
    return {
      add(msgs) {
        for (const m of msgs || []) {
          if (!m || m.dec !== kind || !m.data) continue;
          for (const d of kind === "adsb" ? m.data.ac || [] : [m.data]) one(m, d);
        }
      },
      list(now = Date.now() / 1000) {
        for (const [key, o] of objs) if (now - o.t > KEEP_S[kind]) objs.delete(key);
        return [...objs.values()];
      },
      log: () => log,
      clear: () => { objs.clear(); log.length = 0; },
    };
  }

  const kinds = {};
  const getJson = async (url) => {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  };
  const NONE = () => ({ on: false, items: [], log: [] });
  /** The community objects of one decoder now: {on, items, log}. fetcher(url) -> the JSON of the API. */
  async function read(kind, fetcher = getJson) {
    const k = kinds[kind] ||= { since: 0, store: store(kind), failed: 0, job: null };
    if (k.job) return k.job;                               // a page and the map asking at once: one request
    if (Date.now() - k.failed < RETRY_S * 1000) return NONE();
    k.job = (async () => {
      let r;
      try { r = await fetcher(`/api/community/dec?kind=${kind}&since=${k.since}`); } catch { k.failed = Date.now(); return NONE(); }
      if (!r || !r.on) { k.since = 0; k.store.clear(); return NONE(); }
      if (r.n < k.since) k.store.clear();                  // the launcher restarted
      k.since = r.n;
      k.store.add(r.msgs);
      return { on: true, items: k.store.list(), log: k.store.log() };
    })();
    try { return await k.job; } finally { k.job = null; }
  }

  // ---------- as the pages and the map take it ----------
  const ID = "cm", LABEL = "COMMUNITY";
  /** The one chip COMMUNITY of a page (SOURCES). */
  const chip = () => ({ id: ID, label: LABEL, short: LABEL, kind: "remote", on: true, keys: new Set(), msgs: 0, last: 0, extra: "" });
  /** The tag of the Source column: the member who heard it; keys and id are those of the chip. */
  const member = (c, o) => ({ ...c, short: o.anon ? "anonym" : o.uid, label: o.anon ? `${LABEL} · anonym` : `${LABEL} · ${o.uid} · ${o.vfo}` });
  /** An aircraft in the shape the ADS-B window uses (fr24.py). */
  function aircraft(o, now = Date.now() / 1000) {
    const d = o.data, pos = d.lat != null && o.posT != null && now - o.posT < ADSB_POS_S;
    return { icao: d.icao, flight: d.call || "", alt: d.alt_ft ?? null, gs: d.gs_kt ?? null, track: d.trk ?? null, squawk: d.sq || "",
      level: d.level ?? null, lat: pos ? d.lat : null, lon: pos ? d.lon : null, pos_time: pos ? o.posT : null, last: o.t, n: d.n || 0 };
  }
  /** A sonde in the shape the RADIOSONDE window uses. */
  const sonde = (o) => ({ ...o.data, freq_hz: o.freq_hz ?? o.data.freq_hz, last: o.t, first: o.pts.length ? o.pts[0][3] : o.t, pos_time: o.posT ?? o.t,
    n: o.n, pts: o.pts.slice() });

  // ---------- heard here as well: the own receivers go first ----------
  // Community data comes later than the own and carries the sender's time (or clock error), so "newer" alone is no
  // proof: it counts only when it is this much newer than what the own receivers have (the same packet for ISM).
  const SAME_S = { adsb: 30, sonde: 30, ism: 5 };
  /** An ISM device as the community has it, beside the own parts of it: packets heard here too are taken out. */
  function ismPart(d, own) {
    const mine = own.flatMap((p) => [...(p.times || []), p.last]);
    const other = (t) => !mine.some((m) => Math.abs(m - t) <= SAME_S.ism);
    const times = (d.times || []).filter(other), series = (d.series || []).filter((r) => other(r[0]));
    return { ...d, times, series, n: times.length, act: times.length ? d.act : [],
      older: d.last <= Math.max(...own.map((p) => p.last)) + SAME_S.ism };
  }

  root.codCm = { store, read, chip, member, aircraft, sonde, ismPart, SAME_S };

  /** COM map (comPoll of app.js): aircraft and sondes of the community as feeds of their own, one button each. */
  root.codCmComFeeds = async (cat, others = new Map()) => {
    const feeds = new Map(), own = new Map();              // src:id -> the time of the own receivers
    for (const d of others.values()) for (const i of d.items || []) {
      const k = `${i.src === "sonde" ? "sonde" : "adsb"}:${String(i.id).toUpperCase()}`;
      if (i.src === "sonde" || i.air) own.set(k, Math.max(own.get(k) || 0, i.t));
    }
    // heard here too and not clearly newer: it only adds its source and what the own data lacks (app.js comMerge)
    const behind = (i) => {
      const t = own.get(`${i.src}:${String(i.id).toUpperCase()}`);
      if (t == null || i.t - t >= SAME_S[i.src]) return i;
      return { ...i, t: Math.min(i.t, t - 0.001), trail: [], ...(i.air ? { air: { ...i.air, n: 0 } } : {}) };
    };
    const feed = (key, src, items) => { if (items.length) feeds.set(`~pi COMMUNITY ${key}`, { codId: ID, sources: [src], hist_sources: [], items: items.map(behind), gs: [] }); };
    if (!cat || cat === "air") {
      const { items } = await read("adsb");
      feed("air", "adsb", items.map((o) => aircraft(o)).filter((a) => a.lat != null).map((a) => ({ src: "adsb", id: a.icao, label: a.flight || a.icao,
        lat: a.lat, lon: a.lon, alt_m: a.alt == null ? null : Math.round(a.alt * 0.3048), t: a.pos_time, trail: [], track: a.track,
        air: { hex: a.icao, reg: "", flight: a.flight, type: "", desc: "", alt_ft: a.alt, gs_kt: a.gs, squawk: a.squawk, ground: false, track: a.track, vs_fpm: null, gs: "", n: a.n } })));
    }
    if (!cat || cat === "sonde") {
      const { items } = await read("sonde");
      feed("sonde", "sonde", items.map(sonde).filter((x) => x.lat != null).map((x) => ({ src: "sonde", id: x.serial,
        label: `${x.serial} ${x.type || ""}`.trim(), lat: x.lat, lon: x.lon, alt_m: x.alt == null ? null : Math.round(x.alt), t: x.last,
        trail: x.pts.map((p) => [p[0], p[1], p[3]]), burst: false, sonde: x })));
    }
    return feeds;
  };
})(typeof window !== "undefined" ? window : globalThis);
