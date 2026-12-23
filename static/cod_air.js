// ---------- COMPOSITE DECODER › AIR › ADS-B and WEATHER › RADIOSONDE (cod_air.js) ----------
// The ADS-B and SONDE cards of DECODERS with the data of all VFOs and of the decoders on the Raspberry Pis
// (rtltcp-manager) joined; cod_core.js moves the card into the page and shows the SOURCES. Nothing new is read from the
// Pis: ADS-B comes from the ADS-B receivers RADIMCOM already connects (fr24.py, /api/fr24: the Pi decoders are added
// there by themselves), the sondes from /api/sondepi; both also from the decoders
// of the VFOs (/api/adsb, /api/sonde). While a page is shown the live events of the current VFO are not put into the
// card (the page reads every 3 s); the decoder keys of that VFO (ON, CLR, LOG) are hidden there.

(() => {
  const vfoGet = async (path) => Promise.all(codVfoList().map(async (v) => {
    try { return [v, await satFetch(path, undefined, v.base)]; } catch { return [v, null]; }
  }));
  function addCol(table, col, th) {             // the SOURCE column of a table of the card, first
    const c = document.createElement("col"), h = document.createElement("th");
    c.className = "cod-col"; h.className = "cod-col"; h.textContent = th; h.title = "Who heard it (the sources on)";
    table.querySelector("colgroup").prepend(c);
    table.tHead.rows[0].prepend(h);
  }
  function cell(tr, html, title) {
    const td = document.createElement("td");
    td.className = "cod-col"; td.innerHTML = html; td.title = title || "";
    tr.prepend(td);
  }
  const titles = (l) => (l || []).map((s) => s.label).join("\n");
  const dropCols = (card) => { for (const e of card.querySelectorAll(".cod-col")) e.remove(); };

  // ---------- ADS-B ----------
  let adsbOn = false, remoteAt = 0;
  const who = new Map();                        // icao -> sources
  const seenMsgs = new Map();                   // message -> its row(s), codMergeRow
  let msgOff = "", frSeq = 0, frRun = 0;          // the messages of the receivers already fetched (/api/fr24?msgs=)
  // the servers of rtltcp-manager that have an ADS-B decoder (running or set up on a dongle): only their receivers are
  // listed while not connected; kept in the browser, so that a Pi switched off is still shown (as off)
  const FR_OLD_S = 60;                          // an aircraft of a receiver is dropped this long after its last message
  let adsbSrv = new Set();
  try { adsbSrv = new Set(JSON.parse(recall("cod_adsb_srv") || "[]")); } catch { /* an old value */ }
  function noteServers(d) {
    for (const x of d.servers || []) {
      const st = x.status;
      if (!st || !st.dongles) continue;          // not answering: what was known stays
      const has = (st.decoders || []).some((k) => k.kind === "adsb") ||
        st.dongles.some((g) => g.server === "adsb" || (g.profile?.start_decoders || []).includes("adsb"));
      if (has) adsbSrv.add(x.server); else adsbSrv.delete(x.server);
    }
    store("cod_adsb_srv", JSON.stringify([...adsbSrv]));
  }
  const origAc = window.renderAdsbAcTable, origOn = window.onAdsb;
  window.onAdsb = (d) => { if (!adsbOn) origOn(d); };
  window.renderAdsbAcTable = () => {
    origAc();
    if (!adsbOn) return;
    for (const tr of $("adsbAcRows").rows) cell(tr, codTags(who.get(tr.dataset.icao)), titles(who.get(tr.dataset.icao)));
  };
  const clearMsgs = () => { seenMsgs.clear(); adsbResume(); $("adsbMsgRows").innerHTML = ""; $("adsbMsgEmpty").hidden = false; };

  async function feedAdsb(off, shown) {
    const got = await vfoGet("/api/adsb");
    // a new Pi ADS-B decoder becomes a receiver when the server list is read (fr24.auto_add): once a minute
    if (Date.now() - remoteAt > 60000) { remoteAt = Date.now(); satFetch("/api/rtltcp/servers").then(noteServers).catch(() => { remoteAt = 0; }); }
    let fr = null;
    const cm = window.codCm ? await codCm.read("adsb") : null;
    const key = [...off].sort().join();          // a source switched on / off builds MESSAGES anew
    if (key !== msgOff) frSeq = 0;
    try { fr = await satFetch(`/api/fr24?ac=1&msgs=${frSeq}`); } catch { /* no receivers */ }
    if (!shown()) return [];
    const src = [], ac = new Map(), msgs = [];
    const add = (s, a) => {
      s.keys.add(a.icao);
      s.last = Math.max(s.last, a.last || 0);
      if (off.has(s.id)) return;
      let x = ac.get(a.icao);
      if (!x) ac.set(a.icao, x = { d: {}, srcs: [], last: 0, n: 0, pts: [] });
      if (s.id === "cm" && x.srcs.length && (a.last || 0) - x.last < codCm.SAME_S.adsb) {   // heard here too: only what lacks
        for (const [k, v] of Object.entries(a)) if (v != null && v !== "" && (x.d[k] == null || x.d[k] === "")) x.d[k] = v;
        x.srcs.push(s);
        return;
      }
      const newer = (a.last || 0) >= x.last;
      for (const [k, v] of Object.entries(a)) if (k !== "trail" && v != null && v !== "" && (newer || x.d[k] == null || x.d[k] === "")) x.d[k] = v;
      x.last = Math.max(x.last, a.last || 0);
      x.n += a.n || 0;
      if ((a.trail || []).length > x.pts.length) x.pts = a.trail.map((p) => [p[0], p[1], p[2]]);
      x.srcs.push(s);
    };
    for (const [v, d] of got) {
      if (!d) continue;
      const s = codVfoSrc(v, !!d.enabled);
      s.msgs = d.count ?? null;
      const mine = (d.enabled && d.aircraft || []).filter((a) => a.n > 0);     // a decoder switched off adds nothing; n 0 = only the receiver heard it (FR24 ticked)
      for (const a of mine) add(s, a);
      const lv = mine.map((a) => a.level).filter((x) => typeof x === "number");
      if (lv.length) s.signal = `${Math.round(lv.reduce((p, q) => p + q, 0) / lv.length)} dB avg`;
      if (d.enabled && !off.has(s.id)) for (const m of d.messages || []) msgs.push([m, s]);
      src.push(s);
    }
    const rxs = new Map();
    for (const r of (fr && fr.receivers) || []) {
      // a receiver added by itself (a Pi) that has no ADS-B decoder is no source
      if (!r.on || (r.auto && r.status !== "connected" && !adsbSrv.has(r.server))) continue;
      const s = { id: "rx:" + r.name, label: r.name, short: r.name.replace(/^ADS-B /, "").split(".")[0], kind: "remote",
        on: r.status === "connected", keys: new Set(), msgs: r.count, last: 0, extra: r.rate ? `${r.rate} msg/s` : "" };
      src.push(s);
      rxs.set(r.name, s);
    }
    for (const a of (fr && fr.aircraft) || []) {
      const s = rxs.get(a.src);
      if (s && s.on && fr.t - a.last < FR_OLD_S) add(s, a);   // nothing old from a receiver that stopped
    }
    if (cm && cm.on) {                           // the other members: one chip, their names in the Source column
      const s = codCm.chip();
      src.push(s);
      for (const o of cm.items) {
        const a = codCm.aircraft(o), m = codCm.member(s, o);
        add(m, a);
        s.last = Math.max(s.last, a.last);
        s.msgs += a.n;
      }
    }
    // the single messages of the receivers; another receiver process (VFO switched) numbers them anew
    if (fr && fr.msg_run) {
      if (frSeq && fr.msg_run !== frRun) frSeq = 0;              // numbered anew: all of them with the next poll
      else {
        frSeq = fr.msg_n;
        for (const m of fr.messages || []) {
          const s = rxs.get(m.src);
          if (s && !off.has(s.id)) msgs.push([m, s]);
        }
      }
      frRun = fr.msg_run;
    }
    who.clear();
    adsbAc.clear();
    for (const [icao, x] of ac) {
      const a = x.d;
      if (a.net && a.net.found == null && (a.net.reg || a.net.type)) a.net = { ...a.net, found: true };
      adsbAc.set(icao, { ...a, icao, n: x.n, last: x.last, pts: x.pts });
      who.set(icao, x.srcs);
    }
    // MESSAGES: only the new ones are added (a click holds the list still); a source switched on / off builds it anew
    if (key !== msgOff) { msgOff = key; clearMsgs(); }
    msgs.sort((p, q) => p[0].time - q[0].time);
    for (const [m, s] of msgs.slice(-ADSB_MAX_MSGS)) codMergeRow(seenMsgs, m.hex || m.icao + m.text, m.time, s, 2, () => {
      addAdsbMsgs([m]);
      return $("adsbMsgRows").rows[0];
    });
    renderAdsbView();
    return src;
  }
  codHost({
    key: "adsb", cat: "air", title: "ADS-B", card: "adsbCard",
    note: "ADS-B: the window of the decoder with the aircraft of all VFOs, the Raspberry Pis and the other ADS-B receivers joined",
    feed: feedAdsb,
    enter(card) {
      adsbOn = true; msgOff = ""; frSeq = 0;
      card.classList.add("cod-hosted");
      addCol(card.querySelector(".adsb-ac-table"), 0, "Source");
      addCol(card.querySelector(".adsb-msg-table"), 0, "Source");
      clearMsgs();
      if (adsbView === "map") setTimeout(renderAdsbView, 50);
    },
    leave(card) {
      adsbOn = false;
      card.classList.remove("cod-hosted");
      dropCols(card);
      card.hidden = !(typeof st !== "undefined" && st && st.adsb);
      clearMsgs();
      adsbAc.clear();
      renderAdsbView();
      adsbLoad();
    },
  });

  // ---------- radiosondes ----------
  let sondeOn = false, qth = null, offKey = "";
  const swho = new Map();                       // serial -> sources
  const seenFrames = new Map();                 // frame -> its row(s), codMergeRow
  const origTable = window.renderSondeTable, origFrame = window.addSondeFrame, origUpdate = window.sondeUpdate;
  window.addSondeFrame = (f) => { if (!sondeOn) origFrame(f); };
  window.sondeUpdate = (f) => { if (!sondeOn) origUpdate(f); };
  window.renderSondeTable = () => {
    origTable();
    if (!sondeOn) return;
    for (const tr of $("sondeRows").rows) {
      if (tr.classList.contains("hist")) cell(tr, '<span class="muted">log</span>');
      else cell(tr, codTags(swho.get(tr.dataset.serial)), titles(swho.get(tr.dataset.serial)));
    }
  };
  const clearFrames = () => { seenFrames.clear(); $("sondeFrameRows").innerHTML = ""; $("sondeFrameEmpty").hidden = false; };

  async function feedSonde(off, shown) {
    const got = await vfoGet("/api/sonde");
    const pi = await codPi.sondes();
    const cm = window.codCm ? await codCm.read("sonde") : null;
    const src = [], parts = new Map(), frames = [];
    const add = (s, x) => {
      if (x.from_log === true) { if (!off.has(s.id)) parts.set(x.serial, [...(parts.get(x.serial) || []), [x, s]]); return; }   // only history: not counted
      s.keys.add(x.serial);
      s.last = Math.max(s.last, x.last || 0);
      if (off.has(s.id)) return;
      if (!parts.has(x.serial)) parts.set(x.serial, []);
      parts.get(x.serial).push([x, s]);
    };
    if (pi.station) qth = { lat: pi.station[0], lon: pi.station[1], alt: 0 };
    for (const s of pi.src.values()) src.push({ id: s.id, label: s.label, short: s.short, kind: "remote", on: s.on, keys: new Set(), msgs: s.msgs, last: 0, extra: s.extra });
    if (!shown()) return [];
    for (const [v, r] of got) {
      if (!r) continue;
      const s = codVfoSrc(v, !!r.enabled);
      s.msgs = r.ok ?? null;
      for (const x of r.sondes || []) if (r.enabled || x.from_log === true) add(s, x);   // switched off: only its history
      if (r.enabled && !off.has(s.id)) for (const f of r.frames || []) frames.push([f, s]);
      src.push(s);
    }
    for (const s of src) if (s.kind === "remote" && s.on) {
      for (const x of pi.src.get(s.id).items.values()) add(s, x);
      if (!off.has(s.id)) for (const [f, id] of pi.frames) if (id === s.id) frames.push([f, s]);
    }
    if (cm && cm.on) {
      const s = codCm.chip();
      src.push(s);
      for (const o of cm.items) {
        const x = codCm.sonde(o), m = codCm.member(s, o);
        add(m, x);
        s.last = Math.max(s.last, x.last);
        s.msgs += x.n;
        if (!off.has(s.id) && x.frame != null) frames.push([{ ...o.data, time: o.t, freq_hz: x.freq_hz }, m]);
      }
    }
    swho.clear();
    sondes.clear();
    for (const [serial, list] of parts) {
      const own = list.filter(([, s]) => s.id !== "cm"), ownT = Math.max(0, ...own.map(([x]) => x.last || 0));
      const behind = ([x, s]) => s.id === "cm" && own.length > 0 && x.last - ownT < codCm.SAME_S.sonde;   // heard here too
      list.sort((p, q) => behind(q) - behind(p) || (p[0].last || 0) - (q[0].last || 0));   // the newest wins, own first
      const m = Object.assign({}, ...list.map(([x]) => Object.fromEntries(Object.entries(x).filter(([, v]) => v != null))));
      const pts = [].concat(...list.filter((p) => !behind(p)).map(([x]) => x.pts || [])).sort((p, q) => p[3] - q[3]);
      m.pts = pts.filter((p, i) => !i || p[3] - pts[i - 1][3] >= 1);          // one frame heard twice = one point
      m.n = (own.length ? own : list).reduce((p, [x]) => p + (x.n || 0), 0);   // frames heard by both count once
      m.first = Math.min(...list.map(([x]) => x.first || x.last));
      m.max_alt = Math.max(...list.map(([x]) => x.max_alt ?? x.alt ?? 0)) || null;
      if (!list.every(([x]) => x.from_log === true) && m.from_log === true) delete m.from_log;
      if (m.az == null && qth && m.lat != null) {
        const a = sondeAzEl(qth, m);
        m.az = a.az; m.el = a.el; m.dist = a.km;
      }
      sondes.set(serial, m);
      swho.set(serial, list.map(([, s]) => s));
    }
    const key = [...off].sort().join();
    if (key !== offKey) { offKey = key; clearFrames(); }
    frames.sort((p, q) => p[0].time - q[0].time);
    for (const [f, s] of frames.slice(-SONDE_MAX_FRAMES)) {
      const [key, win] = f.frame != null ? [`${f.serial}|${f.frame}`, 60] : [`${f.serial}|${f.lat}|${f.lon}|${f.alt}`, 3];
      codMergeRow(seenFrames, key, f.time, s, win, () => { origFrame(f); return $("sondeFrameRows").rows[0]; });
    }
    renderSondeView();
    const sel = sondeSel && sondes.get(sondeSel);
    if (sel && sel.lat != null) sondeRotFollow(sel);                          // SONDE TRACKER goes on while shown here
    return src;
  }
  codHost({
    key: "sonde", cat: "wx", title: "RADIOSONDE", card: "sondeCard",
    note: "Radiosondes: the window of the decoder with the sondes of all VFOs and of the Raspberry Pis joined by serial",
    feed: feedSonde,
    enter(card) {
      sondeOn = true; offKey = "";
      card.classList.add("cod-hosted");
      addCol(card.querySelector(".sonde-table"), 0, "Source");
      addCol(card.querySelector(".sonde-frame-table"), 0, "Source");
      clearFrames();
      setSondeView(sondeView, false);
    },
    leave(card) {
      sondeOn = false;
      card.classList.remove("cod-hosted");
      dropCols(card);
      card.hidden = !(typeof st !== "undefined" && st && st.sonde);
      sondeReset();
      sondeLoad();
    },
  });
})();
