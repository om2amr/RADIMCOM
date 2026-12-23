// ---------- COMPOSITE DECODER › SEA › AIS (cod_ais.js) ----------
// The AIS card of DECODERS with the ships of all VFOs and of the AIS decoders of the Raspberry Pis joined by MMSI
// (cod_core.js). SHIPS, MAP and MESSAGES have both: the messages of a Pi come one by one by MQTT (cod_pi.js).

(() => {
  let on = false, offKey = null;
  const who = new Map(), seen = new Map();      // mmsi -> sources; message -> its row(s), codMergeRow
  const origAdd = window.addAis, origShips = window.renderAisShipTable;
  window.addAis = (m) => { if (!on) origAdd(m); };
  window.renderAisShipTable = () => {
    origShips();
    if (!on) return;
    for (const tr of $("aisShipRows").rows) {
      const l = who.get(+tr.dataset.mmsi) || [];
      const td = document.createElement("td");
      td.className = "cod-col"; td.innerHTML = codTags(l); td.title = l.map((s) => s.label).join("\n");
      tr.prepend(td);
    }
  };
  const clearMsgs = () => { seen.clear(); aisResume(); $("aisRows").innerHTML = ""; $("aisEmpty").hidden = false; };

  async function feed(off, shown) {
    const got = await Promise.all(codVfoList().map(async (v) => {
      try { return [v, await satFetch("/api/ais", undefined, v.base)]; } catch { return [v, null]; }
    }));
    const pi = await codPi.ships();
    if (!shown()) return [];
    const src = [], parts = new Map(), msgs = [];
    const add = (s, x) => {
      s.keys.add(x.mmsi);
      s.last = Math.max(s.last, x.last || 0);
      if (off.has(s.id)) return;
      if (!parts.has(x.mmsi)) parts.set(x.mmsi, []);
      parts.get(x.mmsi).push([x, s]);
    };
    for (const [v, d] of got) {
      if (!d) continue;
      const s = codVfoSrc(v, !!d.enabled);
      s.msgs = d.count ?? null;
      const track = new Map();
      for (const m of d.messages || []) if (m.lat != null) {
        if (!track.has(m.mmsi)) track.set(m.mmsi, []);
        track.get(m.mmsi).push({ lat: m.lat, lon: m.lon, t: m.time });
      }
      if (d.enabled) for (const x of d.ships || []) add(s, { ...x, pts: track.get(x.mmsi) || (x.lat != null ? [{ lat: x.lat, lon: x.lon, t: x.pos_time }] : []) });
      if (d.enabled && !off.has(s.id)) for (const m of d.messages || []) msgs.push([m, s]);
      src.push(s);
    }
    for (const p of pi.src.values()) {
      const s = { id: p.id, label: p.label, short: p.short, kind: "remote", on: p.on, keys: new Set(), msgs: p.msgs, last: 0, extra: p.extra };
      if (p.on) for (const x of p.items.values()) add(s, x);
      if (p.on && !off.has(s.id)) for (const m of p.msgList) msgs.push([m, s]);       // single messages from MQTT
      src.push(s);
    }
    who.clear();
    aisShips.clear();
    for (const [mmsi, list] of parts) {
      list.sort((p, q) => (p[0].last || 0) - (q[0].last || 0));               // the newest wins
      const m = Object.assign({}, ...list.map(([x]) => Object.fromEntries(Object.entries(x).filter(([, v]) => v != null && v !== ""))));
      m.pts = [].concat(...list.map(([x]) => x.pts || [])).sort((p, q) => p.t - q.t)
        .filter((p, i, a) => !i || p.lat !== a[i - 1].lat || p.lon !== a[i - 1].lon).slice(-300);
      m.n = list.reduce((p, [x]) => p + (x.n || 0), 0);
      aisShips.set(mmsi, m);
      who.set(mmsi, list.map(([, s]) => s));
    }
    const key = [...off].sort().join();
    if (key !== offKey) { offKey = key; clearMsgs(); }
    msgs.sort((p, q) => p[0].time - q[0].time);
    for (const [m, s] of msgs) codMergeRow(seen, `${m.mmsi}|${m.type}|${m.nmea || m.text}`, m.time, s, 3, () => {
      const keep = aisShips.get(m.mmsi);
      origAdd({ ...m, ship: null });
      if (keep) aisShips.set(m.mmsi, keep);
      return $("aisRows").rows[0];
    });
    renderAisView();
    return src;
  }
  codHost({
    key: "ais", cat: "sea", title: "AIS", card: "aisCard",
    note: "AIS: the window of the decoder with the ships of all VFOs and of the AIS decoders of the Raspberry Pis joined by MMSI",
    feed,
    enter(card) {
      on = true; offKey = null;
      card.classList.add("cod-hosted");
      for (const t of card.querySelectorAll(".ais-ship-table, .ais-table")) {
        const h = document.createElement("th"), c = document.createElement("col");
        h.className = c.className = "cod-col"; h.textContent = "Source";
        t.tHead.rows[0].prepend(h);
        const cg = t.querySelector("colgroup");
        if (cg) cg.prepend(c);
      }
      clearMsgs();
      setAisView(aisView);
    },
    leave(card) {
      on = false;
      card.classList.remove("cod-hosted");
      for (const e of card.querySelectorAll(".cod-col")) e.remove();
      card.hidden = !(typeof st !== "undefined" && st && st.ais);
      aisReset();
      aisLoad();
    },
  });
})();
