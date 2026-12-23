// ---------- COMPOSITE DECODER › UTILITY › ISM (cod_ism.js, cod_ism.css) ----------
// The ISM devices (433 / 868 MHz, rtl_433) heard on ALL VFOs and by the ISM decoders of the remote dongles (SETTINGS ›
// REMOTE DONGLES: rtltcp-manager 1.4.1+), joined into one list: the same device heard by two or more sources is one card
// with its sources listed. Views as the ISM card of DECODERS: MESSAGES (all messages of all sources, a SOURCE column), DEVICES
// (a section per type, the cards side by side), TIMELINE, and the device page; type chips, filter, HIDDEN, 1 / 6 / 24 h, pin / name / hide (names are station-wide: data\ism_devices.json).
// Loaded after cod.js and app.js; uses their globals ($, store, recall, vfos, vbase, satFetch, escHtml, ISM_CATS, ISM_CAT,
// ismCat, ismCard, ismSections, ismDetHead, ismChartBox, ismChartsClear, renderIsmCharts, ismName, ismNames, ismIsPinned, ismIsHidden, ismSetName, ismAge, ismDur, ismInterval,
// ismDistance, ismDistText, ismHm, ismRange).
// Cost: nothing while the page is not shown. Shown: every 5 s one small request per VFO (/api/ism?devices=1: the devices
// and names, no message rows) and every 10 s one for the remote servers (/api/rtltcp/servers, the same the REMOTE DONGLES
// page asks); the cards are drawn again with each answer (a few hundred devices at most); a timer of 1 s for the ages.
// The remote decoders send the last 20 devices heard, with the last values only (no curve): their cards show the
// activity of the VFOs only where a VFO hears the device as well.
// The device page draws the charts of DECODERS (uPlot) from the history of all sources: one request per VFO that hears the
// device when it opens and after each new message of it, the charts drawn again then and once a minute.

(() => {
  const POLL_MS = 5000, REMOTE_EVERY = 2, SAME_PKT_S = 1.5, MAX_ROWS = 500;
  const S = {
    view: ["msgs", "devs", "tl"].includes(recall("codIsmView")) ? recall("codIsmView") : "msgs",
    msgs: [], alias: new Map(),
    catsOff: new Set(), srcOff: new Set(), hidden: false, filter: "", sel: "",
    src: new Map(),        // source id -> { id, label, kind, devs: [normalised device], on: decoder running, err }
    merged: [], tick: 0, timer: null, clock: null, box: null, busy: false, loaded: false,
    charts: null, hist: new Map(), detJob: null, detSig: "",   // the device page: its chart box, "vfo:A|device key" -> { last, hist }
  };
  try { S.catsOff = new Set(JSON.parse(recall("codIsmCatsOff") || "[]")); } catch { /* an old value */ }
  try { S.srcOff = new Set(JSON.parse(recall("codIsmSrcOff") || "[]")); } catch { /* an old value */ }

  const $q = (id) => (S.box ? S.box.querySelector("#" + id) : null);
  const esc = (s) => escHtml(String(s ?? ""));

  // ---------- the page ----------
  const html = () => `<div class="cod-ism">
    <div id="codIsmSrcSlot"></div>
    <span class="muted" id="codIsmSrcNote"></span>
    <div class="cod-grid cod-ism-top">
      <div class="sdg-b k-dec" id="codIsmStatB"><b>OVERVIEW</b>
        <div class="cod-kv" id="codIsmKv"></div></div>
    </div>
    <div class="ism-bar cod-ism-bar">
      <div class="ism-cats" id="codIsmCats"></div>
      <div class="bands" id="codIsmViews">
        <button class="key small on" data-view="msgs" title="All received messages of all sources, the latest activity on top; the SOURCE column says which VFO or remote decoder heard it (a packet heard by two sources is one row)">MESSAGES</button>
        <button class="key small" data-view="devs" title="A card for each device, the sources that hear it on the card: its latest values, the curve of temperature and humidity, battery, signal, how often it sends. Pin, name or hide a device with the keys on its card.">DEVICES</button>
        <button class="key small" data-view="tl" title="When each device sent (all sources together): at 1 h a dot for each message, at 6 h / 24 h a block for each 5 minutes with messages">TIMELINE</button>
        <button class="key small ism-devtab" id="codIsmDevTab" data-view="dev" hidden></button>
      </div>
      <div class="bands" id="codIsmRange" title="Time shown: the curves and activity on the cards, the timeline">
        <button class="key small" data-h="1">1 h</button><button class="key small" data-h="6">6 h</button><button class="key small" data-h="24">24 h</button>
      </div>
      <label class="wf-opt" title="Also show the devices hidden with ⊘ on their card"><input type="checkbox" id="codIsmHidden">HIDDEN</label>
      <input id="codIsmFilter" class="pkt-filter" type="search" placeholder="filter" title="Show only devices containing this text (model, name, ID, source, values)">
      <span class="muted cod-ism-count" id="codIsmCount"></span>
    </div>
    <div class="ft8 ism cod-msgs" id="codIsmMsgBox"><div class="ft8-table">
      <table class="ft8-tbl"><colgroup><col class="c-utc"><col class="c-freq"><col class="c-dev"><col class="c-id"><col class="c-ch"><col class="c-level"><col class="c-src"><col></colgroup>
        <thead><tr><th>UTC</th><th title="Frequency in MHz">Freq</th><th>Device</th><th title="Device ID sent in the message">ID</th><th title="Channel set on the device">Ch</th><th title="Signal level and signal to noise ratio; the tooltip has the modulation">RSSI / SNR</th><th title="The VFO or the remote decoder that heard the message">Source</th><th>Data</th></tr></thead>
        <tbody id="codIsmRows"></tbody></table>
      <div class="ft8-empty" id="codIsmMsgEmpty"></div></div></div>
    <div class="ism-devs" id="codIsmDevBox"><div class="ism-secs" id="codIsmGrid"></div>
      <div class="ft8-empty" id="codIsmEmpty"></div></div>
    <div class="ism-tl" id="codIsmTlBox" hidden><div class="ism-tl-axis" id="codIsmTlAxis"></div><div id="codIsmTlRows"></div>
      <div class="ft8-empty" id="codIsmTlEmpty"></div></div>
    <div class="ism-det" id="codIsmDetBox" hidden><div class="ism-det-top"><div class="ism-det-head" id="codIsmDetHead"></div></div>
      <div id="codIsmDetBody"></div><div class="ism-det-charts" id="codIsmDetCharts"></div></div>
  </div>`;

  // ---------- data ----------
  /** A device of a VFO (ism.py) or of a remote decoder (rtltcp-manager "devs": m, id, ch, c, t, f / v) as one shape. */
  const fromVfo = (d) => ({ ...d });
  const fromRemote = (r, preset) => ({
    key: `${r.m}|${r.id}|${r.ch || ""}`, model: r.m, dev_id: r.id, channel: r.ch || "", first: r.first || r.t, last: r.t, n: r.c || 1,
    fields: r.f || r.v || {}, times: [], series: [], act: [], snr: r.snr ?? null, rssi: r.rssi ?? null,
    freq_hz: Math.round((parseFloat(preset) || 433.92) * 1e6), new: false,
  });

  async function pollVfos(full) {
    const list = (typeof vfos !== "undefined" && vfos.length ? vfos.filter((v) => v.online) : [{ name: "", base: vbase }]);
    const got = await Promise.all(list.map(async (v) => {
      try { return [v, await satFetch(full ? "/api/ism" : "/api/ism?devices=1", undefined, v.base)]; } catch { return [v, null]; }
    }));
    for (const id of [...S.src.keys()]) if (id.startsWith("vfo:") && !list.some((v) => "vfo:" + v.name === id)) S.src.delete(id);
    for (const [v, d] of got) {
      const id = "vfo:" + v.name;
      if (!d) { const o = S.src.get(id); if (o) o.err = true; continue; }
      const o0 = S.src.get(id);
      if (d.names && typeof ismNames !== "undefined") ismNames = d.names;       // station-wide, the same on every VFO
      S.src.set(id, { id, label: v.name ? `VFO ${v.name}` : "VFO", short: v.name || "VFO", kind: "vfo", on: !!d.enabled, err: false,
        devs: (d.devices || []).map(fromVfo), msgs: d.messages || (full ? [] : (o0 ? o0.msgs : [])), tip: `${d.count ?? 0} messages` });
    }
  }

  /** A message of rtl_433 as it comes by MQTT -> a row of MESSAGES. */
  function fromMqtt(x, known) {
    const j = x.d, skip = ["time", "model", "id", "channel", "rssi", "snr", "noise", "freq", "freq1", "freq2", "mod", "protocol", "mic"];
    const fields = Object.fromEntries(Object.entries(j).filter(([k]) => !skip.includes(k)));
    const mhz = Number(j.freq || j.freq1);
    return { last: x.rx, time: x.rx, model: j.model, dev_id: j.id ?? "", channel: j.channel ?? "", fields, n: 1, rssi: j.rssi, snr: j.snr,
      freq_hz: mhz ? Math.round(mhz * 1e6) : (known && known[0] ? known[0].freq_hz : 433920000),
      text: Object.entries(fields).slice(0, 8).map(([k, v]) => `${k}=${v}`).join(" · ") };
  }

  // The managers report only the 20 devices heard last: the devices of a Pi are built here from all its single messages
  // (MQTT), with the same history as ism.py keeps. Kept while the page lives; a day without a message drops a device.
  const agg = new Map();                        // source id -> { n: newest message taken, run, devs: key -> device }
  const PI_DEVS_MAX = 300;
  function piDevices(id, run, list) {
    let a = agg.get(id);
    if (!a || a.run !== run) agg.set(id, a = { n: 0, run, devs: new Map() });
    for (const x of list) {
      if (x.n <= a.n) continue;
      a.n = x.n;
      const m = fromMqtt(x);
      if (!m.model) continue;
      const key = `${m.model}|${m.dev_id}|${m.channel}`, now = x.rx;
      let d = a.devs.get(key);
      if (!d) d = { key, model: m.model, dev_id: m.dev_id, channel: m.channel, first: now, last: 0, n: 0, fields: {}, times: [], series: [], act: [], hist: [], new: false };
      a.devs.delete(key); a.devs.set(key, d);              // the most recently heard last
      if (a.devs.size > PI_DEVS_MAX) a.devs.delete(a.devs.keys().next().value);
      const repeat = now - d.last < SAME_PKT_S && m.text === d.text;       // one packet is sent several times
      Object.assign(d, { last: now, text: m.text, freq_hz: m.freq_hz, rssi: m.rssi ?? null, snr: m.snr ?? null,
        mod: x.d.mod || "", protocol: x.d.protocol ?? "", mic: x.d.mic || "" });
      Object.assign(d.fields, m.fields);
      if (repeat) continue;
      d.n++;
      d.times.push(now);
      while (d.times.length > 400 || now - d.times[0] > 3600) d.times.shift();
      const vals = ["temperature_C", "humidity"].map((k) => (typeof m.fields[k] === "number" ? m.fields[k] : null));
      const t = Math.floor(now / 300) * 300;
      if (vals.some((v) => v != null)) {
        if (d.series.length && d.series[d.series.length - 1][0] === t) d.series[d.series.length - 1] = [t, ...vals];
        else d.series.push([t, ...vals]);
        while (now - d.series[0][0] > 86400) d.series.shift();
      }
      // the charts of the device page: the latest numbers of each minute and its message count, as ism.py keeps them
      const min = Math.floor(now / 60) * 60, h = d.hist, n0 = h.length && h[h.length - 1][0] === min ? h.pop()[1] : 0;
      h.push([min, n0 + 1, m.rssi ?? null, m.snr ?? null, Object.fromEntries(Object.entries(m.fields).filter(([, v]) => typeof v === "number"))]);
      while (now - h[0][0] > 86400) h.shift();
      if (d.act.length && d.act[d.act.length - 1][0] === t) d.act[d.act.length - 1][1]++;
      else d.act.push([t, 1]);
      while (now - d.act[0][0] > 86400) d.act.shift();
    }
    const old = Date.now() / 1000 - 86400;
    for (const [k, d] of a.devs) if (d.last < old) a.devs.delete(k);
    return a.devs;
  }
  /** The devices of status.json (counted since the decoder started) together with those built from the messages. */
  function joinPiDevs(status, built) {
    const out = new Map(status.map((d) => [d.key, d]));
    for (const [key, d] of built) {
      const o = out.get(key);
      out.set(key, !o ? { ...d } : { ...o, ...d, n: Math.max(o.n, d.n), first: Math.min(o.first, d.first),
        fields: d.last >= o.last ? { ...o.fields, ...d.fields } : { ...d.fields, ...o.fields }, last: Math.max(o.last, d.last) });
    }
    return [...out.values()];
  }

  async function pollRemote() {
    let d;
    try { d = await satFetch("/api/rtltcp/servers"); } catch { return; }
    const seen = new Set();
    for (const x of d.servers || []) {
      const st = x.status || {}, host = st.hostname || x.host || x.server;
      for (const dg of st.dongles || []) {
        if (dg.server !== "rtl433") continue;
        const a = dg.ism || {}, id = `rx:${x.server}|${dg.serial}`;
        seen.add(id);
        S.src.set(id, { id, label: `${host} · ${dg.serial}`, short: String(host).split(".")[0], kind: "remote", on: a.state === "running",
          err: !!dg.error, devs: (a.devs || []).map((r) => fromRemote(r, a.preset)),
          msgs: (a.recent || []).map((r) => (typeof rtlIsmRowOld === "function" ? rtlIsmRowOld(r) : r)).map((r) => ({ ...r, freq_hz: r.freq_hz || Math.round((parseFloat(a.preset) || 433.92) * 1e6) })), tip: `${a.preset || "433.92"} MHz · ${a.messages ?? 0} messages` });
      }
    }
    // the single messages from MQTT (cod_pi.js): all of them instead of the last few of status.json
    const mq = await codPi.msgs("ism").catch(() => null);
    if (mq) for (const id of seen) {
      const s = S.src.get(id), [server, serial] = id.slice(3).split("|");
      const host = String((d.servers || []).map((x) => (x.server === server ? (x.status || {}).hostname || x.host : "")).find(Boolean) || server).split(".")[0];
      const mine = mq.list.filter((x) => x.serial === serial && x.host.toLowerCase().startsWith(host.toLowerCase()));
      if (mine.length) s.msgs = mine.slice(-500).map((x) => fromMqtt(x, s.msgs));
      s.devs = joinPiDevs(s.devs, piDevices(id, mq.run, mine));
    }
    for (const id of [...S.src.keys()]) if (id.startsWith("rx:") && !seen.has(id)) S.src.delete(id);
  }

  /** The other members of the community (cod_cm.js): one source; the name of the member is in the Source column. */
  async function pollCommunity() {
    const d = window.codCm ? await codCm.read("ism") : null;
    if (!d || !d.on) { S.src.delete("cm"); return; }
    const c = codCm.chip();
    const list = d.log.map((e) => ({ n: e.n, rx: e.rx, d: e.d }));
    S.src.set("cm", { ...c, on: true, err: false, devs: [...piDevices("cm", 0, list).values()].map((x) => ({ ...x })),
      msgs: d.log.map((e) => ({ ...fromMqtt({ rx: e.rx, d: e.d }), cm: codCm.member(c, e) })), tip: "from other members" });
  }

  /** The devices of all sources that are on, one per device: the same key, or the same model + ID + channel. */
  function merge() {
    const byKey = new Map(), alias = new Map();
    const srcs = [...S.src.values()].filter((s) => !S.srcOff.has(s.id)).sort((a, b) => (a.kind === b.kind ? 0 : a.kind === "vfo" ? -1 : 1));
    for (const s of srcs) for (const d of s.devs) {
      const ak = `${d.model}|${d.dev_id}|${d.channel || ""}`;
      const key = byKey.has(d.key) ? d.key : alias.get(ak) || d.key;
      let m = byKey.get(key);
      if (!m) { m = { key, parts: [] }; byKey.set(key, m); }
      alias.set(ak, key);
      m.parts.push({ s, d });
    }
    S.merged = [...byKey.values()].map(joinParts);
    S.alias = alias;
    mergeMsgs(srcs);
  }

  /** The messages of all sources on, newest first; one packet heard by two sources (same device and text within 1.5 s) is one row. */
  function mergeMsgs(srcs) {
    const rows = [];
    for (const s of srcs) for (const m of s.msgs || []) rows.push({ m, s, t: m.last || m.time || 0 });
    rows.sort((a, b) => b.t - a.t);
    const out = [], last = new Map(), theirs = rows.filter((r) => r.m.cm);
    for (const r of rows) {
      if (r.m.cm) continue;
      const k = `${r.m.model}|${r.m.dev_id}|${r.m.channel || ""}|${r.m.text}`, o = last.get(k);
      if (o && Math.abs(o.t - r.t) <= SAME_PKT_S && !r.m.raw) { if (!o.srcs.includes(r.s)) o.srcs.push(r.s); continue; }
      const row = { ...r, srcs: [r.s] };
      last.set(k, row);
      out.push(row);
      if (out.length >= MAX_ROWS) break;
    }
    // the community after the own: a packet heard here too (the same device at that time) only adds the member's tag
    const dev = (m) => `${m.model}|${m.dev_id}|${m.channel || ""}`, byDev = new Map();
    for (const o of out) (byDev.get(dev(o.m)) || byDev.set(dev(o.m), []).get(dev(o.m))).push(o);
    for (const r of theirs) {
      const o = (byDev.get(dev(r.m)) || []).find((x) => Math.abs(x.t - r.t) <= codCm.SAME_S.ism);
      if (o) { if (!o.srcs.includes(r.m.cm)) o.srcs.push(r.m.cm); continue; }
      const row = { ...r, s: r.m.cm, srcs: [r.m.cm] };
      out.push(row);
      (byDev.get(dev(r.m)) || byDev.set(dev(r.m), []).get(dev(r.m))).push(row);
    }
    S.msgs = out.sort((a, b) => b.t - a.t).slice(0, MAX_ROWS);
  }

  function joinParts(m) {
    const own = m.parts.filter((p) => p.s.id !== "cm").map((p) => p.d);
    const parts = m.parts.map((p) => (p.s.id === "cm" && own.length ? { s: p.s, d: codCm.ismPart(p.d, own) } : p))
      .sort((a, b) => !!a.d.older - !!b.d.older || b.d.last - a.d.last);      // the freshest first, the own before the community
    const top = parts[0].d, fields = {};
    for (let i = parts.length - 1; i >= 0; i--) Object.assign(fields, parts[i].d.fields || {});   // the freshest wins
    const times = [].concat(...parts.map((p) => p.d.times || [])).sort((a, b) => a - b)
      .filter((t, i, a) => !i || t - a[i - 1] > SAME_PKT_S);                // one packet heard by two sources = one
    const act = new Map();
    for (const p of parts) for (const [t, c] of p.d.act || []) act.set(t, Math.max(act.get(t) || 0, c));
    const series = new Map();
    for (const p of parts.slice().reverse()) for (const r of p.d.series || []) series.set(r[0], r);
    const best = (k) => { const v = parts.map((p) => p.d[k]).filter((x) => typeof x === "number"); return v.length ? Math.max(...v) : null; };
    return { key: m.key, model: top.model, dev_id: top.dev_id, channel: top.channel, first: Math.min(...parts.map((p) => p.d.first)),
      last: top.last, n: parts.reduce((s, p) => s + (p.d.n || 0), 0), fields, times, freq_hz: top.freq_hz, snr: best("snr"), rssi: best("rssi"),
      mod: top.mod, protocol: top.protocol, mic: top.mic, new: parts.some((p) => p.d.new),
      act: [...act].sort((a, b) => a[0] - b[0]), series: [...series.values()].sort((a, b) => a[0] - b[0]), parts };
  }

  // ---------- drawing ----------
  const catOf = (d) => ismCat(d.model, d.fields);
  const searchText = (d) => `${d.model} ${ismName(d.key, d.model)} ${d.dev_id} ${d.channel} ${d.parts.map((p) => p.s.label).join(" ")} ${Object.values(d.fields || {}).join(" ")}`.toLowerCase();
  const pass = (d, cat) => !S.catsOff.has(cat) && (S.hidden || !ismIsHidden(d.key)) && (!S.filter || searchText(d).includes(S.filter));

  function list() {
    const order = Object.fromEntries(ISM_CATS.map(([k], i) => [k, i]));
    return S.merged.map((d) => ({ d, cat: catOf(d), name: ismName(d.key, d.model) })).filter((x) => pass(x.d, x.cat))
      .sort((a, b) => (ismIsPinned(b.d.key) - ismIsPinned(a.d.key)) || (order[a.cat] - order[b.cat]) || a.name.localeCompare(b.name)
        || String(a.d.dev_id).localeCompare(String(b.d.dev_id), undefined, { numeric: true }));
  }

  const srcTags = (d) => {
    const tip = d.parts.map((p) => `${p.s.label}: ${ismAge(p.d.last)}, ×${p.d.n}${p.d.snr != null ? `, SNR ${Number(p.d.snr).toFixed(1)} dB` : ""}`).join("\n");
    return `<div class="cod-srcs" title="${esc(tip)}">${d.parts.map((p, i) =>
      `<span class="cod-src ${p.s.kind}${i ? "" : " top"}">${esc(p.s.short)}</span>`).join("")}</div>`;
  };
  const card = (d) => ismCard(d).replace(/<\/div>$/, srcTags(d) + "</div>");

  function renderSrcs() {
    const all = [...S.src.values()];
    S.block.update(all.map((s) => {
      const snr = s.devs.map((d) => d.snr).filter((x) => typeof x === "number");
      return { id: s.id, label: s.label, short: s.short, kind: s.kind, on: s.on && !s.err, keys: new Set(s.devs.map((d) => `${d.model}|${d.dev_id}|${d.channel || ""}`)),
        msgs: s.devs.reduce((p, d) => p + (d.n || 0), 0), last: s.devs.length ? Math.max(...s.devs.map((d) => d.last)) : 0,
        signal: snr.length ? `SNR ${(snr.reduce((p, q) => p + q, 0) / snr.length).toFixed(0)} dB avg` : "", extra: s.err ? "not answering" : s.tip };
    }), S.srcOff);
    const running = all.filter((s) => s.on).length;
    $q("codIsmSrcNote").textContent = !all.length ? "No source yet."
      : running ? "" : "No ISM decoder is running: turn ISM on in a VFO or start the ISM decoder of a dongle.";
    $q("codIsmSrcNote").hidden = !$q("codIsmSrcNote").textContent;
  }

  function renderKv() {
    const m = S.merged, multi = m.filter((d) => d.parts.length > 1).length, now = Date.now() / 1000;
    const msgs = m.reduce((s, d) => s + d.n, 0), last = m.length ? Math.max(...m.map((d) => d.last)) : 0;
    const recent = m.filter((d) => now - d.last < 900).length;
    $q("codIsmKv").innerHTML = `<span>Devices</span><span class="v">${m.length}</span><span>Heard now</span><span title="Heard in the last 15 minutes">${recent}</span>` +
      `<span>By 2+ sources</span><span title="Devices joined from more sources">${multi}</span><span>Messages</span><span title="Sum of the sources (a packet heard by two sources counts twice)">${msgs.toLocaleString("en-US")}</span>` +
      `<span>Last</span><span>${last ? ismAge(last) : "–"}</span>`;
  }

  function renderCats() {
    const n = {};
    for (const d of S.merged) { const c = catOf(d); n[c] = (n[c] || 0) + 1; }
    $q("codIsmCats").innerHTML = ISM_CATS.filter(([k]) => (k === "raw" ? S.rawN || S.catsOff.has(k) : n[k] || S.catsOff.has(k))).map(([k, icon, label]) =>
      `<button class="ism-chip${S.catsOff.has(k) ? "" : " on"}" data-cat="${k}" title="${label}: show / hide${k === "raw" ? " (RAW rows: switch RAW on in the ISM card of a VFO)" : ""}">${icon} ${label} <b>${k === "raw" ? S.rawN || 0 : n[k] || 0}</b></button>`).join("");
  }

  function renderDevs() {
    const l = list(), box = $q("codIsmGrid");
    box.innerHTML = ismSections(l, card);
    const e = $q("codIsmEmpty");
    e.hidden = l.length > 0;
    e.textContent = S.merged.length ? "No device passes the filter." : S.src.size ? "No devices yet. Many sensors send only once a minute or less often." : "Waiting for the sources…";
    $q("codIsmCount").textContent = l.length === S.merged.length ? "" : `${l.length} of ${S.merged.length}`;
  }

  /** MESSAGES: the rows of ISM card of DECODERS (ismRow), with the SOURCE column. */
  function renderMsgs() {
    const utc = (t) => new Date(t * 1000).toISOString().slice(11, 19);
    let shown = 0, raw = 0;
    const html = S.msgs.map(({ m, srcs, t }) => {
      const cat = m.raw ? "raw" : ismCat(m.model, m.fields);
      if (m.raw) raw++;
      const key = m.dev || S.alias.get(`${m.model}|${m.dev_id}|${m.channel || ""}`) || `${m.model}|${m.dev_id}|${m.channel || ""}`;
      const name = ismName(key, m.model);
      if (S.catsOff.has(cat) || (ismIsHidden(key) && !S.hidden)) return "";
      if (S.filter && !`${name} ${m.model} ${m.dev_id} ${m.channel} ${m.text} ${srcs.map((s) => s.label).join(" ")}`.toLowerCase().includes(S.filter)) return "";
      shown++;
      const level = m.rssi == null ? "-" : `${Number(m.rssi).toFixed(1)} / ${Number(m.snr).toFixed(1)} dB`;
      const pulses = m.raw && typeof ismPulseSvg === "function" ? ismPulseSvg(m.view, m.text) : "";
      return `<tr${m.raw ? ' class="raw"' : ""}><td title="${m.n > 1 ? `first ${utc(m.time)} UTC, last ${utc(t)} UTC` : ""}">${utc(t)}</td><td>${fmtMHz(m.freq_hz, 3)}</td>` +
        `<td class="dev" title="${esc(m.model)}${m.protocol ? ` · rtl_433 protocol ${esc(m.protocol)}` : ""} · ${ISM_CAT[cat].label}"><span class="ism-ico">${ISM_CAT[cat].icon}</span>${esc(name)}${name !== m.model ? ` <small>${esc(m.model)}</small>` : ""}</td>` +
        `<td class="id" title="${esc(m.dev_id)}">${esc(m.dev_id || "-")}</td><td>${esc(m.channel || "-")}</td>` +
        `<td title="${esc(m.mod)}">${typeof ismBars === "function" ? ismBars(m.snr) : ""} ${level}</td>` +
        `<td class="src" title="${esc(srcs.map((s) => s.label).join("\n"))}">${srcs.map((s) => `<span class="cod-src ${s.kind}">${esc(s.short)}</span>`).join(" ")}</td>` +
        `<td class="data" title="${esc(`${m.text}${m.raw ? "\nNot decoded" : m.mic ? `\nCheck: ${m.mic}` : ""}`)}">${m.mic ? `<span class="ism-mic" title="Message check passed: ${esc(m.mic)}">✓</span>` : ""}` +
        `${m.n > 1 ? `<span class="rep" title="Same message received ${m.n} times, each within 1 min of the previous one">×${m.n}</span> ` : ""}${pulses}${esc(m.text)}` +
        `${m.view ? `<a class="pdv" href="${esc(m.view)}" target="_blank" rel="noopener" title="Show the pulses at triq.org/pdv">⧉</a>` : ""}` +
        `</td></tr>`;
    }).join("");
    $q("codIsmRows").innerHTML = html;
    const e = $q("codIsmMsgEmpty");
    e.hidden = shown > 0;
    e.textContent = S.msgs.length ? "No message passes the filter." : "No messages yet. Many sensors send only once a minute or less often. A remote decoder sends its last 20 messages only.";
    $q("codIsmCount").textContent = shown === S.msgs.length ? "" : `${shown} of ${S.msgs.length}`;
    S.rawN = raw;
  }

  function renderTl() {
    const R = ismRange * 3600, now = Date.now() / 1000, t0 = now - R;
    const l = list().filter((x) => x.d.last >= t0).sort((a, b) => (ismIsPinned(b.d.key) - ismIsPinned(a.d.key)) || (b.d.last - a.d.last));
    let ticks = "";
    for (let k = 6; k >= 0; k--) { const ago = (k * R) / 6; ticks += `<span style="left:${((6 - k) / 6) * 100}%">${!k ? "now" : ismRange === 1 ? `−${ago / 60} min` : `−${ago / 3600} h`}</span>`; }
    $q("codIsmTlAxis").innerHTML = ticks;
    const pc = (t) => (((t - t0) / R) * 100).toFixed(2);
    $q("codIsmTlRows").innerHTML = l.map(({ d, cat, name }) => {
      const iv = ismInterval(d.times);
      let dots = "";
      if (ismRange === 1 && d.times.length) dots = d.times.filter((t) => t >= t0).map((t) => `<i style="left:${pc(t)}%"></i>`).join("");
      else if (ismRange !== 1 && d.act.length) {
        const a = d.act.filter((p) => p[0] + 300 > t0), max = Math.max(1, ...a.map((p) => p[1])), w = ((300 / R) * 100).toFixed(3);
        dots = a.map(([t, c]) => `<b style="left:${pc(Math.max(t, t0))}%;width:${w}%;opacity:${(0.3 + 0.7 * (c / max)).toFixed(2)}" title="${ismHm(t)}–${ismHm(t + 300)} UTC: ${c} message${c === 1 ? "" : "s"}"></b>`).join("");
      } else dots = `<i style="left:${pc(d.last)}%" title="Heard ${ismAge(d.last)} (a remote decoder: no history)"></i>`;   // no times from a remote decoder
      return `<div class="ism-tl-row cat-${cat}" data-key="${esc(d.key)}"><span class="ism-tl-name" title="${esc(d.model)}${d.dev_id ? ` · ID ${esc(d.dev_id)}` : ""} · ${esc(d.parts.map((p) => p.s.label).join(", "))} · show its page">` +
        `${ISM_CAT[cat].icon} ${esc(name)}${d.dev_id ? ` <small>${esc(d.dev_id)}</small>` : ""}</span><div class="ism-tl-track">${dots}</div>` +
        `<span class="ism-tl-int" title="Typical time between its messages">${iv ? `↻ ${ismDur(iv)}` : "–"}</span></div>`;
    }).join("");
    $q("codIsmTlEmpty").hidden = l.length > 0;
    $q("codIsmTlEmpty").textContent = `No device heard in the last ${ismRange === 1 ? "hour" : ismRange + " hours"}.`;
  }

  /** The page of one device: its values, a row for each source that hears it, and the charts of the device tab of DECODERS. */
  function renderDet() {
    const d = S.merged.find((x) => x.key === S.sel);
    if (!d) { setView("devs"); return; }
    const cat = catOf(d);
    $q("codIsmDetHead").innerHTML = ismDetHead(d.key, d);
    const rows = d.parts.map((p) => `<tr><td title="${esc(p.s.label)}"><span class="cod-src ${p.s.kind}">${esc(p.s.short)}</span> ${esc(p.s.label)}</td><td class="r">${ismAge(p.d.last)}</td><td class="r">${p.d.n}</td>` +
      `<td class="r">${p.d.rssi != null ? Number(p.d.rssi).toFixed(1) : "–"}</td><td class="r">${p.d.snr != null ? Number(p.d.snr).toFixed(1) : "–"}</td><td class="r">${ismAge(p.d.first)}</td></tr>`).join("");
    $q("codIsmDetBody").innerHTML = `<div class="sdg-b k-dec cod-det-srcs"><b>SOURCES · ${d.parts.length}</b><table class="cod-st"><thead><tr><th>Source</th><th class="r">Last</th><th class="r">Msgs</th><th class="r" title="dBFS">RSSI</th><th class="r" title="dB">SNR</th><th class="r">First</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    const t = $q("codIsmDevTab");
    t.hidden = false;
    t.innerHTML = `${ISM_CAT[cat].icon} ${esc(ismName(d.key, d.model))} <span class="ism-tab-x" title="Close">✕</span>`;
    detCharts(d, cat);
  }

  /** The charts of the open device from the history of all its sources. A VFO is asked for it (/api/ism?dev=) when the page
   *  opens and after a new message of the device only; a remote decoder and the community have it from their messages. */
  async function detCharts(d, cat) {
    const job = S.detJob = {};
    const got = await Promise.all(d.parts.map(async ({ s, d: p }) => {
      if (s.kind !== "vfo" || !s.id.startsWith("vfo:")) return p.hist || [];
      const id = `${s.id}|${p.key}`, was = S.hist.get(id);
      if (was && was.last === p.last) return was.hist;
      const v = vfos.find((x) => "vfo:" + x.name === s.id);
      try {
        const r = await satFetch(`/api/ism?dev=${encodeURIComponent(p.key)}`, undefined, v ? v.base : vbase);
        S.hist.set(id, { last: p.last, hist: r.hist || [] });
      } catch { /* the VFO is gone: what it had before */ }
      return (S.hist.get(id) || { hist: [] }).hist;
    }));
    if (job !== S.detJob || S.view !== "dev" || S.sel !== d.key) return;       // closed, another device or a newer poll
    // the same minute from more sources is one point: one packet heard by two of them counts once, the strongest signal
    const min = new Map(), most = (a, b) => (a == null ? b : b == null ? a : Math.max(a, b));
    d.parts.forEach(({ s }, i) => {
      for (const [t, n, rssi, snr, f] of got[i]) {
        if (s.id === "cm" && (min.has(t) || min.has(t - 60) || min.has(t + 60)) && d.parts.length > 1) continue;   // heard here too
        const o = min.get(t);
        min.set(t, o ? [t, Math.max(o[1], n), most(o[2], rssi), most(o[3], snr), { ...f, ...o[4] }] : [t, n, rssi, snr, f]);
      }
    });
    const hist = [...min.values()].sort((a, b) => a[0] - b[0]);
    const sig = `${d.key}|${ismRange}|${cat}|${hist.length}|${d.parts.map((p) => p.d.last).join()}|${Math.floor(Date.now() / 60000)}`;
    if (sig === S.detSig) return;                                             // nothing new: nothing is drawn
    S.detSig = sig;
    if (!hist.length) ismChartsClear(S.charts, '<div class="ft8-empty">No history yet: a remote decoder sends only the last values, the charts are made from its messages (MQTT).</div>');
    else renderIsmCharts(S.charts, { key: d.key, hist }, ismInterval(d.times), cat);
  }
  /** The device page is left: its charts and history go. */
  function detClear() {
    S.detJob = null;
    S.detSig = "";
    S.hist.clear();
    ismChartsClear(S.charts);
  }

  function setView(v) {
    if (v === "dev" && !S.sel) v = "devs";
    detClear();
    S.view = v;
    if (v !== "dev") { S.sel = ""; $q("codIsmDevTab").hidden = true; store("codIsmView", v); }
    for (const b of $q("codIsmViews").children) b.classList.toggle("on", b.dataset.view === S.view);
    $q("codIsmMsgBox").hidden = v !== "msgs";
    $q("codIsmDevBox").hidden = v !== "devs";
    $q("codIsmTlBox").hidden = v !== "tl";
    $q("codIsmDetBox").hidden = v !== "dev";
    render();
    if (v === "msgs" && S.timer) poll(false);        // the messages are asked only while this view is shown
  }

  function render() {
    if (!S.box) return;
    renderSrcs(); renderKv();
    for (const b of $q("codIsmRange").children) b.classList.toggle("on", Number(b.dataset.h) === ismRange);
    $q("codIsmRange").hidden = S.view === "msgs";
    if (S.view === "msgs") renderMsgs();
    else if (S.view === "devs") renderDevs();
    else if (S.view === "tl") renderTl();
    else renderDet();
    renderCats();
    if (typeof codRefresh === "function") codRefresh();
  }

  async function poll(remote) {
    if (S.busy) return;
    S.busy = true;
    // a Pi that is off answers late: the VFOs do not wait for it, its devices come with a later poll
    if (remote && !S.remote) S.remote = pollRemote().catch(() => {}).finally(() => { S.remote = null; });
    try { await Promise.all([pollVfos(S.view === "msgs"), remote && codPi.soon(S.remote), pollCommunity()]); } finally { S.busy = false; }
    S.loaded = true;
    merge();
    render();
  }

  function wire(box) {
    S.box = box;
    S.block = codSourcesBlock("ism", (id) => {                 // the SOURCES of all decoder pages (cod_core.js)
      if (S.srcOff.has(id)) S.srcOff.delete(id); else S.srcOff.add(id);
      store("codIsmSrcOff", JSON.stringify([...S.srcOff]));
      merge(); render();
    });
    $q("codIsmSrcSlot").append(S.block);
    S.charts = ismChartBox($q("codIsmDetCharts"));
    $q("codIsmCats").addEventListener("click", (e) => {
      const b = e.target.closest("[data-cat]");
      if (!b) return;
      if (S.catsOff.has(b.dataset.cat)) S.catsOff.delete(b.dataset.cat); else S.catsOff.add(b.dataset.cat);
      store("codIsmCatsOff", JSON.stringify([...S.catsOff]));
      render();
    });
    $q("codIsmViews").addEventListener("click", (e) => {
      if (e.target.closest(".ism-tab-x")) { e.stopPropagation(); setView("devs"); return; }
      const b = e.target.closest("button[data-view]");
      if (b) setView(b.dataset.view);
    });
    $q("codIsmRange").addEventListener("click", (e) => {
      const b = e.target.closest("[data-h]");
      if (!b) return;
      ismRange = Number(b.dataset.h);
      store("ismRange", String(ismRange));
      render();
    });
    $q("codIsmHidden").addEventListener("change", (e) => { S.hidden = e.target.checked; render(); });
    $q("codIsmFilter").addEventListener("input", (e) => { S.filter = e.target.value.trim().toLowerCase(); render(); });
    const act = async (key, a) => {
      const cur = ismNames[key] || {}, d = S.merged.find((x) => x.key === key);
      if (a === "pin") await ismSetName(key, { pin: !cur.pin });
      else if (a === "hide") await ismSetName(key, { hide: !cur.hide });
      else if (a === "name") {
        const name = prompt(`Name of ${d ? d.model : "the device"}${d && d.dev_id ? ` ID ${d.dev_id}` : ""} (empty = the model name):`, cur.name || "");
        if (name !== null) await ismSetName(key, { name });
      }
      render();
    };
    $q("codIsmGrid").addEventListener("click", (e) => {
      const c = e.target.closest(".ism-dev");
      if (!c) return;
      const b = e.target.closest("[data-act]");
      if (b) act(c.dataset.key, b.dataset.act);
      else { S.sel = c.dataset.key; setView("dev"); }
    });
    $q("codIsmTlRows").addEventListener("click", (e) => {
      const r = e.target.closest(".ism-tl-name");
      if (r) { S.sel = r.parentElement.dataset.key; setView("dev"); }
    });
    $q("codIsmDetHead").addEventListener("click", (e) => { const b = e.target.closest("[data-act]"); if (b && S.sel) act(S.sel, b.dataset.act); });
    setView(S.view);
  }

  // ---------- the page in the tree ----------
  COD_PAGES.push({
    key: "ism", cat: "util", title: "ISM",
    note: "ISM: the sensors and devices of 433 / 868 MHz heard on all VFOs and by the ISM decoders of the remote dongles, joined into one list",
    html,
    opened(box) {
      if (!S.box) wire(box);
      S.tick = 0;
      poll(true);
      S.timer = setInterval(() => poll(++S.tick % REMOTE_EVERY === 0), POLL_MS);
      S.clock = setInterval(() => {                      // the ages on the cards each second
        for (const el of S.box.querySelectorAll(".ism-age")) el.textContent = ismAge(Number(el.dataset.t));
      }, 1000);
    },
    closed() { clearInterval(S.timer); clearInterval(S.clock); S.timer = S.clock = null; },
    state() {
      const n = [...S.src.values()].filter((s) => s.on).length;
      return { run: n > 0, tip: n ? `${n} ISM decoder${n === 1 ? "" : "s"} running` : "no ISM decoder running" };
    },
  });
  const i = COD_PAGES.findIndex((p) => p.key === "ism" && !p.opened);       // the placeholder of cod.js goes
  if (i >= 0) COD_PAGES.splice(i, 1);
})();
