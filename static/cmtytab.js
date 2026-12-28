// ---------- COMMUNITY tab and key: the other members of the community (community_users.py) ----------
// Loaded after app.js and community.js; uses their globals ($, store, recall, setBodyTab, bodyTab, TAB_CLOSERS, vfos, active,
// st, antById, antCovers, antRangeText, antLoad, satAsset, mapViewSaved, mapViewKeep, fmtMHz, fmtBw, showSetTab, cmtyKv).
// app.js calls cmtyBodyTab(tab) from setBodyTab. Texts of the members go into the page only by textContent / title.
// Cost: the tab open = one small request every 5 s (the list only when something changed); closed = one every 30 s for the key,
// and only with an active account.

const CMTY_POLL_MS = 5000, CMTY_KEY_MS = 30000, CMTY_ONLINE_S = 600;
const CMTY_MODES = ["AM", "FM", "WFM", "LSB", "USB", "CW"];              // the modes that can be taken over
const CMTY_MUTE = { vdl2: "VDL2", hfdl: "HFDL", adsb: "ADS-B", ais: "AIS", ism: "ISM" };      // these mute the audio of the VFO
const CMTY_HOLD = ["vdl2", "hfdl", "adsb", "ais", "ism", "dab"];         // these hold the dongle: off when the VFO is tuned away
const CMTY_DEC = { ft8: "FT8", packet: "PACKET", acars: "ACARS", vdl2: "VDL2", hfdl: "HFDL", adsb: "ADS-B", ais: "AIS", sonde: "SONDE", ism: "ISM" };
/** A/D (azimuth / distance) of a member, written as on the COMPOSITE map. */
function cmtyAd(km, az) {
  const nm = mapOpts.adUnit === "nm", v = nm ? km / 1.852 : km;
  return `${String(Math.round(az) % 360).padStart(3, "0")}°/${v < 10 ? v.toFixed(1) : Math.round(v)}${nm ? "NM" : "km"}`;
}

const CMTY_COLS = { nick: (u) => u.nick.toLowerCase(), km: (u) => u.km ?? 1e9, ts: (u) => -({ on: 9e9, pi: 8e9 }[cmtyState(u)] || cmtyTs(u)) };

const cmtyDet = {};
let cmtyD = { rev: 0, users: [], hidden: 0 }, cmtyK = {};                // the last answers: the tab, the key
let cmtySel = "", cmtyOne = null, cmtySort = recall("cmtySort") || "km";
let cmtyTick = null, cmtyKeyT = null, cmtyMap = null, cmtyLayer = null, cmtyMarks = new Map(), cmtyBusy = false;

$("cmtyPane").innerHTML = `
  <div class="cmty-bar">
    <span class="cmty-grp"><button class="key small" id="cmtyAll0" title="Members connected now: green = a RADIMCOM runs, amber = only a Raspberry Pi runs">ONLINE</button><button class="key small" id="cmtyAll1" title="Also the members that are not connected now, with the time they were last seen">ALL</button></span>
    <input id="cmtyFind" type="search" placeholder="Search…" spellcheck="false" autocomplete="off" title="Nick, place, locator or decoder">
    <span class="cmty-conn" id="cmtyConn"></span>
    <button class="key small" id="cmtySetup" title="SETTINGS › NETWORK › COMMUNITY: your account and what you share">SETUP</button>
  </div>
  <div class="cmty-ann" id="cmtyAnn" hidden></div>
  <div class="sdg-b cmty-none" id="cmtyNone" hidden><b>COMMUNITY</b><span class="v"></span><button class="key small accent">SETUP</button></div>
  <div class="cmty-main" id="cmtyMain">
    <div class="cmty-list"><table>
      <colgroup><col><col class="c-km"><col class="c-seen"><col class="c-n"><col class="c-dec"></colgroup>
      <thead><tr><th data-sort="nick" title="Sort by the nick">MEMBER</th><th data-sort="km" title="Azimuth / distance from your station; sort by the distance">A/D</th><th data-sort="ts" title="Sort by the time last seen">LAST SEEN</th><th title="VFOs running">VFO</th><th title="Decoders running">DECODERS</th></tr></thead>
      <tbody id="cmtyRows"></tbody></table><div class="cmty-empty" id="cmtyEmpty"></div></div>
    <div class="cmty-map" id="cmtyMap"></div>
  </div>
  <div class="cmty-det" id="cmtyDet" hidden></div>`;

const cmtyEl = (tag, cls, text, title) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  if (title) e.title = title;
  return e;
};
const cmtyDevUp = (d) => d.up && Date.now() / 1000 - d.ts <= CMTY_ONLINE_S;
/** A member (u.devs = the devices): "on" = a RADIMCOM runs, "pi" = only a Raspberry Pi runs (nobody may be at home), "" = offline. */
const cmtyState = (u) => (u.devs.some((d) => !d.pi && cmtyDevUp(d)) ? "on" : u.devs.some(cmtyDevUp) ? "pi" : "");
const cmtyTs = (u) => Math.max(...u.devs.map((d) => d.ts));
const cmtyPis = (u) => { const l = u.devs.filter((d) => d.pi); return l.length ? `Pi ${l.filter(cmtyDevUp).length}/${l.length}` : ""; };
const cmtyDate = (ts) => new Date(ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " UTC";
function cmtyAge(ts) {
  const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 3600 ? `${Math.ceil(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min ago`
    : s < 30 * 86400 ? `${Math.floor(s / 86400)} d ago` : cmtyDate(ts).slice(0, 10);
}
const cmtySeen = (u) => ({ on: ["now", cmtyPis(u)].filter(Boolean).join(" · "), pi: `only ${cmtyPis(u)}` }[cmtyState(u)] || cmtyAge(cmtyTs(u)));
const cmtyDevText = (d) => `${d.host}: ${cmtyDevUp(d) ? "online" : `offline, ${cmtyAge(d.ts)}`}`;
const cmtyDecs = (l) => l.map((d) => CMTY_DEC[d]).join(" ");

// ---------- the key and the tab (one switch for the whole station, as COM) ----------
function setCmtyOn(on) {
  store("cmtyOn", on ? "1" : "0");
  if (on) setBodyTab("cmty");
  else if (bodyTab === "cmty") setBodyTab("scope");
  else renderCmtyKey();
}
function cmtyBodyTab(tab) {
  if (tab === "cmty") store("cmtyOn", "1");
  $("cmtyPane").hidden = tab !== "cmty";
  renderCmtyKey();
  if (tab === "cmty") cmtyOpened();
  else if (cmtyTick) { clearInterval(cmtyTick); cmtyTick = null; }
}
/** Lit = connected to the broker; blinking = an announcement not seen yet. */
let cmtyAdWas = 0;                                          // the announcement in the additional display, 0 = none
function renderCmtyKey() {
  const k = cmtyK, key = $("cmtyKeyB"), news = cmtyAnnNew();
  $("cmtyTab").hidden = recall("cmtyOn") !== "1";
  key.classList.toggle("on", k.status === "connected");
  key.classList.toggle("cmty-blink", !!news);
  if (cmtyAdWas !== (news ? k.ann.ts : 0)) { cmtyAdWas = news ? k.ann.ts : 0; renderAd(); }
  key.title = `COMMUNITY: the COMMUNITY tab – the other stations with RADIMCOM: who is online, where, what their VFOs receive; their settings can be copied to your VFO\n\n` +
    (news ? `Announcement: ${k.ann.text}` : !k.active ? "No account yet: SETUP in the tab" : k.connect === false ? "Disconnected by you: CONNECT in SETUP" : k.status === "connected" ? "Connected" : `Not connected${k.error ? `: ${k.error}` : ""}`);
}
/** The additional display under the S-meter (renderAd in app.js): an announcement not seen yet, until OK or the tab is opened. */
const cmtyAnnNew = () => !!cmtyK.ann && recall("cmtyAnnSeen") !== String(cmtyK.ann.ts);
function cmtyAdOn() { return cmtyAnnNew(); }
function cmtyAdRender() { $("adNewsText").textContent = $("adNewsText").title = cmtyK.ann.text; }
$("adNewsOk").addEventListener("click", () => { store("cmtyAnnSeen", String(cmtyK.ann.ts)); renderCmtyKey(); });

async function cmtyKeyLoad() {
  if (document.hidden || cmtyTick) return;                  // the open tab asks by itself
  try { cmtyKeyState(await mqttApi("/api/community/users")); } catch { /* the launcher restarts: the next time */ }
}
/** The state for the key: from its own question, the tab, or the settings page (community.js). */
function cmtyKeyState(d) {
  cmtyK = { ...cmtyK, ...d };
  if (cmtyK.active && !cmtyKeyT) cmtyKeyT = setInterval(cmtyKeyLoad, CMTY_KEY_MS);
  if (!cmtyK.active && cmtyKeyT) { clearInterval(cmtyKeyT); cmtyKeyT = null; }
  renderCmtyKey();
}

// ---------- the list ----------
function cmtyOpened() {
  cmtyPoll();
  cmtyMapOpen();
  if (!cmtyTick) cmtyTick = setInterval(() => { if (!document.hidden) cmtyPoll(); }, CMTY_POLL_MS);
}
async function cmtyPoll() {
  if (cmtyBusy) return;
  cmtyBusy = true;
  try {
    const d = await mqttApi(`/api/community/users?rev=${cmtyD.rev}`);
    const news = !!d.users;
    cmtyD = { ...cmtyD, ...d };
    if (d.ann) store("cmtyAnnSeen", String(d.ann.ts));
    cmtyKeyState({ active: d.active, connect: d.connect, status: d.status, error: d.error, ann: d.ann });
    renderCmtyBar();
    renderCmtyRows();                                       // also without news: the ages
    if (news) { renderCmtyMap(); if (cmtySel) cmtyLoadOne(); }
    else { const k = cmtyMine().map((x) => cmtyVst(x).cmty_serial || "").join("|"); if (k !== cmtyDet._src) { cmtyDet._src = k; if (cmtyOne) renderCmtyDet(); } }
  } catch (e) {
    $("cmtyConn").textContent = e.message;
    $("cmtyConn").className = "cmty-conn err";
  }
  cmtyBusy = false;
}

function renderCmtyBar() {
  const d = cmtyD, all = recall("cmtyAll") === "1", ok = d.status === "connected";
  $("cmtyAll0").classList.toggle("active", !all);
  $("cmtyAll1").classList.toggle("active", all);
  const why = !d.active ? "An account is needed: choose a nick and register" : d.connect === false ? "You are disconnected from the server: CONNECT is in SETUP" : !d.receive ? "Receiving of the members is switched off" : "";
  $("cmtyNone").hidden = !why;
  $("cmtyMain").hidden = !!why;
  $("cmtyDet").hidden = !!why || !cmtyOne;
  $("cmtyNone").querySelector(".v").textContent = why;
  const c = $("cmtyConn"), states = d.users.map(cmtyState), on = states.filter((s) => s === "on").length, pi = states.filter((s) => s === "pi").length;
  c.className = `cmty-conn${ok ? " ok" : d.error ? " err" : ""}`;
  c.textContent = !d.active || d.connect === false ? "" : ok ? `● ${on} online${pi ? ` · ${pi} only Pi` : ""}${d.share ? "" : " · you are not shown"} · ↑ ${d.tx_h} ↓ ${d.rx_h} msg/h` : d.error || d.status;
  c.title = ok ? `${on} of ${d.users.length} members online${pi ? `, ${pi} with only a Raspberry Pi running` : ""}${d.hidden ? `, ${d.hidden} more do not want to be listed` : ""}\nMessages in the last hour: ${d.tx_h} sent, ${d.rx_h} received` +
    (d.share ? "" : "\nYour station is not shared (SETUP)") : c.textContent;
  $("cmtyAnn").hidden = !d.ann;
  if (d.ann) {
    $("cmtyAnn").textContent = `${d.ann.ts ? `${cmtyDate(d.ann.ts)} · ` : ""}${d.ann.text}`;
    $("cmtyAnn").title = d.ann.text;
  }
}

function cmtyShown() {
  const q = $("cmtyFind").value.trim().toLowerCase(), all = recall("cmtyAll") === "1", by = CMTY_COLS[cmtySort] || CMTY_COLS.km;
  return cmtyD.users.filter((u) => (all || cmtyState(u)) && (!q || `${u.uid} ${u.nick} ${u.qth} ${u.grid || ""} ${cmtyDecs(u.decoders)}`.toLowerCase().includes(q)))
    .map((u) => [by(u), u]).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1].uid < b[1].uid ? -1 : 1)).map((x) => x[1]);
}
function renderCmtyRows() {
  for (const h of $("cmtyMain").querySelectorAll("th[data-sort]")) h.classList.toggle("on", h.dataset.sort === cmtySort);
  const list = cmtyShown(), body = $("cmtyRows");
  const html = list.map((u) => [u.uid, cmtyState(u), u.uid === cmtySel, u.uid === cmtyD.uid, u.nick, u.qth, u.grid, u.km, u.az, cmtySeen(u), u.vfos, u.decoders].join("|")).join("\n");
  if (body._key !== html) {                                 // nothing to see changed: the rows stay
    body._key = html;
    body.replaceChildren(...list.map((u) => {
      const tr = cmtyEl("tr", `${{ on: "up", pi: "up pi" }[cmtyState(u)] || ""}${u.uid === cmtySel ? " sel" : ""}`);
      tr.dataset.uid = u.uid;
      const who = cmtyEl("td", "c-who", null, `${u.uid}${u.qth ? `\n${u.qth}` : ""}${u.grid ? `\n${u.grid}` : ""}`);
      who.append(cmtyEl("i", "cmty-dot"), cmtyEl("b", "", u.nick), cmtyEl("small", "", u.uid === cmtyD.uid ? "you" : u.qth || u.grid || ""));
      const decs = cmtyDecs(u.decoders);
      tr.append(who, cmtyEl("td", "", u.km == null ? "—" : cmtyAd(u.km, u.az), u.km == null ? "The position is hidden" : ""),
        cmtyEl("td", "", cmtySeen(u), u.devs.map(cmtyDevText).join("\n")), cmtyEl("td", "", u.vfos || "—"), cmtyEl("td", "", decs || "—", decs));
      return tr;
    }));
  }
  $("cmtyEmpty").textContent = list.length ? "" : cmtyD.status !== "connected" ? "Not connected." : cmtyD.users.length ? ($("cmtyFind").value ? "Nobody found." : "Nobody is online now: ALL shows the others.") : "No members yet.";
}

// ---------- the map ----------
async function cmtyMapOpen() {
  if (!cmtyMap) {
    try {
      await Promise.all([satAsset("/static/leaflet/leaflet.css"), satAsset("/static/leaflet/leaflet.js")]);
    } catch (e) { $("cmtyMap").textContent = e.message; return; }
    if (cmtyMap) return;
    cmtyMap = L.map($("cmtyMap"), { worldCopyJump: true, minZoom: 2 }).setView([50, 10], 4);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 14, className: "hfdl-dark",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors' }).addTo(cmtyMap);
    cmtyMap._kept = !!mapViewSaved("cmty");
    mapViewKeep(cmtyMap, "cmty");
    cmtyLayer = L.layerGroup().addTo(cmtyMap);
    new ResizeObserver(() => { if (!$("cmtyMap").hidden) cmtyMap.invalidateSize(); }).observe($("cmtyMap"));
  }
  cmtyMap.invalidateSize();
  renderCmtyMap();
}
/** A square for a locator (the place is only that exact) with a dot in its middle; the exact position only the dot. */
function renderCmtyMap() {
  if (!cmtyMap) return;
  cmtyLayer.clearLayers();
  cmtyMarks.clear();
  const list = cmtyShown().filter((u) => u.lat != null).reverse();
  for (const u of list) {
    const me = u.uid === cmtyD.uid, color = me ? "#ff5a3c" : { on: "#3ddc6e", pi: "#ffb02e" }[cmtyState(u)] || "#8a93a0", sel = u.uid === cmtySel;
    const pick = () => cmtyPick(u.uid);
    if (u.box) L.rectangle([[u.box[0], u.box[1]], [u.box[2], u.box[3]]], { color: sel ? "#fff" : color, weight: sel ? 2 : 1, fillColor: color, fillOpacity: .12 }).on("click", pick).addTo(cmtyLayer);
    const m = L.circleMarker([u.lat, u.lon], { radius: sel ? 8 : 6, color: sel ? "#fff" : "#000", weight: 2, fillColor: color, fillOpacity: 1 }).on("click", pick).addTo(cmtyLayer);
    m.bindTooltip(cmtyEl("span", "", `${me ? "You" : u.nick}${u.km == null || me ? "" : ` · ${cmtyAd(u.km, u.az)}`}`));
    cmtyMarks.set(u.uid, m);
  }
  if (!cmtyMap._kept && list.length) {                      // the first time: all of them
    cmtyMap._kept = true;
    cmtyMap.fitBounds(L.latLngBounds(list.map((u) => [u.lat, u.lon])).pad(0.2), { maxZoom: 8 });
  }
}

// ---------- one member ----------
function cmtyPick(uid) {
  cmtySel = uid === cmtySel ? "" : uid;
  cmtyOne = null;
  $("cmtyDet").hidden = true;
  renderCmtyRows();
  renderCmtyMap();
  if (!cmtySel) return;
  const m = cmtyMarks.get(uid);
  if (m && !cmtyMap.getBounds().contains(m.getLatLng())) cmtyMap.panTo(m.getLatLng());
  cmtyLoadOne();
}
async function cmtyLoadOne() {
  const uid = cmtySel;
  let u = null;
  try { u = await mqttApi(`/api/community/user/${encodeURIComponent(uid)}`); } catch { /* gone from the list */ }
  if (uid !== cmtySel) return;
  cmtyOne = u;
  if (!u) cmtySel = "";
  renderCmtyDet();
}
const cmtyUp = (s) => (s < 3600 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.floor(s / 3600)} h` : `${Math.floor(s / 86400)} d`);
const cmtyGain = (g) => (!g ? "" : g.mode === "auto" ? `auto${g.db == null ? "" : ` (${g.db} dB)`}` : g.db == null ? "" : `${g.db} dB`);
const cmtyAntText = (a) => [a.name || a.type, antRangeText(a), a.pol].filter(Boolean).join(" · ");

function renderCmtyDet() {
  const u = cmtyOne, box = $("cmtyDet");
  box.hidden = !u;
  if (!u) return;
  const row = cmtyD.users.find((x) => x.uid === u.uid) || {}, me = u.uid === cmtyD.uid;
  const one = u.devs.length === 1 && u.devs[0];             // one device: its line is in the block of the member
  const who = cmtyEl("div", `sdg-b cmty-who${{ on: " lit", pi: " warn" }[cmtyState(u)] || ""}`), h = cmtyEl("b", "", u.uid, u.uid), kv = cmtyEl("div", "mqtt-kv");
  cmtyKv(kv, [["Place", [u.qth, u.loc.grid].filter(Boolean).join(" · ") || "hidden"], ["A/D", row.km == null || me ? "" : cmtyAd(row.km, row.az)],
    ["Last seen", cmtySeen(u)], ["Running", one && one.uptime_s && cmtyDevUp(one) ? cmtyUp(one.uptime_s) : ""], [one && one.pi ? "Software" : "RADIMCOM", one && one.sw]]);
  who.append(h);
  if (u.msg) who.append(cmtyEl("span", "cmty-msg", u.msg));
  who.append(kv);
  const card = (d, v) => {
    const c = cmtyEl("div", `sdg-b cmty-vfo${v.on && (!d.pi || cmtyDevUp(d)) ? "" : " off"}`), t = cmtyEl("b"), dev0 = d.pi ? v.server : v.dev.model || v.dev.type;
    const here = me && d.host === cmtyD.device;                // a VFO of this very computer: it cannot listen to itself; another device of mine can
    const dev = me && !here ? `${dev0 || ""} · MY DEVICE` : dev0;
    const name = d.pi ? v.vfo : `VFO ${v.vfo}`;             // a Pi has dongles, not VFOs
    t.append(cmtyEl("span", "", name, name), cmtyEl("span", "cmty-dev", dev, dev));
    const f = cmtyEl("div", "cmty-f");
    if (d.pi) f.append(cmtyEl("span", "", !cmtyDevUp(d) ? "offline" : v.on ? "running" : "off"));
    else f.append(cmtyEl("strong", "", v.freq_hz ? fmtMHz(v.freq_hz, 4) : "—"), cmtyEl("span", "", !v.on ? "off" : !v.freq_hz ? "not shared" : [v.mode, v.bw_hz && v.mode ? fmtBw(v.bw_hz) : ""].filter(Boolean).join(" · ")));
    const k = cmtyEl("div", "mqtt-kv");
    const g = v.sat || !v.freq_hz ? [["Satellite", v.sat], ["Antenna", v.ant ? cmtyAntText(v.ant) : ""], ["Decoder", cmtyDecs(v.decoders)]] : [["Antenna", v.ant ? cmtyAntText(v.ant) + (v.ant.rotor ? " · rotor" : "") : "—"], ["Decoder", cmtyDecs(v.decoders) || "—"],
      ["Gain", cmtyGain(v.gain) || "—"], ["Squelch", v.squelch_db == null ? "off" : `${v.squelch_db} dB`], ["Signal", v.s_dbfs == null ? "—" : `${v.s_dbfs} dBFS`]];
    cmtyKv(k, v.via ? [["Listens to", v.via]] : g);
    if (v.via) f.lastChild.textContent = "";                // the VFO of another member: nothing of it is here
    c.append(t, f, k);
    if (!here && v.freq_hz && !d.pi) { const r = cmtyCopyRow(u, d, v); c.append(r); if (r.dataset.src) c.classList.add("warn"); }
    else if (!here && d.pi && v.spy) {                          // a dongle of a Pi: no frequency to copy, only LISTEN (or its STOP while it is a source)
      const src = cmtySrcOf(u, d, v);
      if (src.length) { const r = cmtyEl("div", "cmty-copy"); cmtySrcRows(r, src); c.append(r); c.classList.add("warn"); } else c.append(cmtyListenKey(u, d, v));
    }
    return c;
  };
  box.replaceChildren(who, ...u.devs.flatMap((d) => {
    const l = (d.vfos || []).map((v) => card(d, v));
    if (!l.length) l.push(cmtyEl("div", "cmty-empty", !d.vfos ? "The VFOs of this device are not shared." : d.pi ? "No dongle." : "No VFO."));
    if (one) return l;
    const b = cmtyEl("div", `cmty-host${cmtyDevUp(d) ? (d.pi ? " pi" : " up") : ""}`, null, cmtyDevText(d));
    b.append(cmtyEl("i", "cmty-dot"), cmtyEl("b", "", d.host), cmtyEl("span", "", [cmtyDevUp(d) ? (d.uptime_s ? `running ${cmtyUp(d.uptime_s)}` : "online") : `offline, ${cmtyAge(d.ts)}`, d.sw].filter(Boolean).join(" · ")));
    return [b, ...l];
  }));
}

// ---------- COPY TO: their VFO -> my VFO, by the same request as tuning by hand (/api/set of the VFO); FOLLOW keeps it so ----------
const cmtyVst = (v) => (v === active ? st || v.st : v.st) || {};
const cmtyFits = (v, hz) => { const r = cmtyVst(v).range; return !!r && hz >= r[0] && hz <= r[1]; };
/** The best VFO: it can tune there, its antenna covers it, nothing runs on it. */
function cmtyBest(list, hz) {
  const score = (v) => {
    const s = cmtyVst(v), c = antCovers(antById(s.antenna), hz);
    return (cmtyFits(v, hz) ? 8 : 0) + (c === true ? 4 : c === false ? -2 : 0) - (Object.keys(CMTY_DEC).concat("dab", "wspr", "cw", "rtty").some((k) => s[k] === true) ? 1 : 0) + (v === active ? .5 : 0);
  };
  return list.slice().sort((a, b) => score(b) - score(a))[0];
}
const cmtyKey = (u, d, v) => `${u.uid}|${d.host}|${v.vfo}`;
const cmtySig = (v) => `${v.freq_hz}|${v.mode || ""}|${v.bw_hz || ""}`;
const cmtyCopyTo = new Map();                               // the VFO chosen in a card (the card is drawn again when the list changes)
let cmtyFol = (() => { try { return JSON.parse(recall("cmtyFollow") || "{}") || {}; } catch { return {}; } })();   // key -> { to: my VFO, sig: last copied }
const cmtyFolSave = () => store("cmtyFollow", JSON.stringify(cmtyFol));
const cmtyMine = () => vfos.filter((x) => x.base != null && x.st);
async function cmtyPost(x, body) {
  const r = await fetch(`${x.base}/api/set`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
}
/** Their VFO onto mine: frequency, mode, filter (and the decoder when asked). */
async function cmtyApply(x, v, withDec) {
  const a = {}, held = CMTY_HOLD.filter((k) => cmtyVst(x)[k] === true && !(withDec && k === v.decoders[0]));
  if (!cmtyFits(x, v.freq_hz)) throw new Error(`VFO ${x.name} cannot tune to ${fmtMHz(v.freq_hz, 3)} MHz`);
  for (const k of held) a[k] = false;
  a.tune_hz = v.freq_hz;
  if (CMTY_MODES.includes(v.mode)) { a.mode = v.mode; if (v.bw_hz) a.bandwidth = v.bw_hz; }
  await cmtyPost(x, a);
  const dec = withDec && v.decoders[0];
  if (dec) {
    await cmtyPost(x, dec === "ais" ? { ais_center: true } : dec === "ism" && [433920000, 868300000].includes(v.freq_hz) ? { ism: true, ism_hz: v.freq_hz } : { [dec]: true });
    const s = await fetch(`${x.base}/api/state`).then((r) => r.json());
    if (s[dec] !== true) throw new Error(`${CMTY_DEC[dec]} cannot run on VFO ${x.name}; the rest was set`);
  }
}
/** My VFOs that use this shared VFO as their source (SETTINGS › SDR SOURCES; the label is the one of the source there). */
const cmtySrcOf = (u, d, v) => cmtyMine().filter((x) => (cmtyVst(x).cmty_serial || "") === `cmty:${u.uid}/${d.host}/${v.vfo}`);     // the whole source: two devices of a member may have the same letter
/** "■ SOURCE OF VFO x" + STOP of every VFO of mine that listens to this shared VFO (a card of a VFO and of a dongle of a Pi). */
function cmtySrcRows(box, src) {
  box.dataset.src = "1";
  for (const x of src) {
    const r = cmtyEl("div", "cmty-srcrow"), stop = cmtyEl("button", "key small", "✕ STOP", `VFO ${x.name}: stop listening and go back to its own source and settings`);
    stop.addEventListener("click", () => cmtyReturn(x.name));
    const bps = cmtyVst(x).net_bps, est = !bps && cmtyVst(x).sample_rate ? cmtyVst(x).sample_rate * 16 : 0;     // received bytes/s; else 8 bit I/Q
    const rate = bps ? `${(bps * 8 / 1e6).toFixed(1)} Mb/s` : est ? `~${(est / 1e6).toFixed(1)} Mb/s` : "";
    r.append(cmtyEl("span", "", `■ SOURCE OF VFO ${x.name}`), cmtyEl("span", "cmty-rate", rate, bps ? "Received from the SpyServer now" : "Estimated: sample rate × 8 bit I/Q (nothing measured yet)"), stop);
    box.append(r);
  }
}
/** The block of a card under its values: MY VFO [A][B]..., [TUNE f mode] [FOLLOW], [USE AS SDR SOURCE] or, while it is the source, SOURCE OF VFO x + STOP. */
function cmtyCopyRow(u, d, v) {
  const key = cmtyKey(u, d, v), mine = cmtyMine(), box = cmtyEl("div", "cmty-copy"), src = cmtySrcOf(u, d, v);
  if (!mine.length) return box;
  const fol = cmtyFol[key], want = cmtyCopyTo.get(key) || (fol && fol.to) || (src[0] && src[0].name);
  let to = mine.find((x) => x.name === want) || cmtyBest(mine, v.freq_hz);
  const seg = cmtyEl("div", "cmty-seg"), segs = new Map();
  seg.append(cmtyEl("span", "cmty-cl", "MY VFO"));
  for (const L of "ABCDEFGH") {
    const x = mine.find((m) => m.name === L);
    if (!x) { const g = cmtyEl("button", "key small", L, `VFO ${L}: no SDR assigned`); g.disabled = true; seg.append(g); continue; }
    const b = cmtyEl("button", "key small", x.name, src.includes(x) ? `VFO ${x.name}: this shared VFO is its source` : `VFO ${x.name}: the one that TUNE and FOLLOW work on`);
    b.addEventListener("click", () => {
      to = x;
      cmtyCopyTo.set(key, x.name);
      if (cmtyFol[key]) { cmtyFol[key] = { to: x.name, sig: "" }; cmtyFolSave(); cmtyFollowStart(); }
      paint();
    });
    segs.set(x, b);
    seg.append(b);
  }
  const tune = cmtyEl("button", "key small", `TUNE ${fmtMHz(v.freq_hz, 4)}${v.mode ? ` ${v.mode}` : ""}`, "Copy the frequency, mode, filter (and decoder) of this VFO to the chosen VFO now");
  const fk = cmtyEl("button", "key small cmty-fol");
  const acts = cmtyEl("div", "cmty-act", null);
  acts.append(tune, fk);
  const paint = () => {
    for (const [x, b] of segs) { b.classList.toggle("on", x === to); b.classList.toggle("cmty-srcseg", src.includes(x)); }
    const on = !!cmtyFol[key];
    fk.classList.toggle("on", on);
    tune.disabled = on;
    tune.title = on ? "FOLLOW is on: the chosen VFO is set by every change of this VFO by itself" : "Copy the frequency, mode, filter (and decoder) of this VFO to the chosen VFO now";
    fk.textContent = on ? "● FOLLOWING" : "FOLLOW";
    fk.title = on ? `VFO ${cmtyFol[key].to} follows every change of this VFO (frequency, mode, filter). Click: stop` : "The chosen VFO follows every change of this VFO (frequency, mode, filter); your own tuning stays until the next change here";
  };
  tune.addEventListener("click", async () => {
    tune.disabled = true;
    try {
      await cmtyApply(to, v, true);
      if (cmtyFol[key]) { cmtyFol[key] = { to: to.name, sig: cmtySig(v) }; cmtyFolSave(); }
      cmtySay(`VFO ${to.name}: set as VFO ${v.vfo} of ${u.nick}`);
    } catch (e) { cmtySay(e.message); }
    tune.disabled = false;
  });
  fk.addEventListener("click", () => {
    if (cmtyFol[key]) delete cmtyFol[key]; else cmtyFol[key] = { to: to.name, sig: "" };
    cmtyFolSave();
    cmtyFollowStart();
    paint();
  });
  box.append(seg, acts);
  if (src.length) cmtySrcRows(box, src);
  else if (v.spy) box.append(cmtyListenKey(u, d, v));
  else box.append(cmtyEl("div", "cmty-use"));
  paint();
  return box;
}
/** Follow: one small request per followed member every 5 s; nothing runs while no VFO follows. */
let cmtyFolT = null, cmtyFolBusy = false;
function cmtyFollowStart() {
  const on = Object.keys(cmtyFol).length > 0;
  if (on && !cmtyFolT) { cmtyFolT = setInterval(cmtyFollowTick, CMTY_POLL_MS); cmtyFollowTick(); }
  else if (on) cmtyFollowTick();
  else if (cmtyFolT) { clearInterval(cmtyFolT); cmtyFolT = null; }
}
async function cmtyFollowTick() {
  if (cmtyFolBusy) return;
  cmtyFolBusy = true;
  try {
    const keys = Object.keys(cmtyFol), uids = [...new Set(keys.map((k) => k.split("|")[0]))];
    for (const uid of uids) {
      let u = null;
      try { u = await mqttApi(`/api/community/user/${encodeURIComponent(uid)}`); } catch { /* gone or no answer: nothing is changed */ }
      if (!u) continue;
      for (const key of keys.filter((k) => k.split("|")[0] === uid)) {
        const e = cmtyFol[key], [, host, vf] = key.split("|");
        if (!e) continue;                                   // switched off meanwhile
        const d = u.devs.find((x) => x.host === host), v = d && (d.vfos || []).find((x) => x.vfo === vf), x = cmtyMine().find((m) => m.name === e.to);
        if (!d || !v || !x || !cmtyDevUp(d) || !v.on || !v.freq_hz || cmtySig(v) === e.sig) continue;     // offline, gone or unchanged: the state stays
        try { await cmtyApply(x, v, false); e.sig = cmtySig(v); cmtyFolSave(); } catch { e.sig = cmtySig(v); cmtyFolSave(); }     // cannot tune there: not asked again until it changes
      }
    }
  } finally { cmtyFolBusy = false; }
}
function cmtySay(text) {
  const n = cmtyEl("div", "cmty-say", text);
  $("cmtyPane").append(n);
  setTimeout(() => n.remove(), 4000);
}

// ---------- wiring ----------
function cmtySetupOpen() { setBodyTab("set"); showSetTab("cmty"); }
$("cmtyKeyB").addEventListener("click", () => setCmtyOn(!(recall("cmtyOn") === "1" && bodyTab === "cmty")));
$("cmtySetup").addEventListener("click", cmtySetupOpen);
$("cmtyNone").querySelector("button").addEventListener("click", cmtySetupOpen);
const cmtyFilter = () => { renderCmtyBar(); renderCmtyRows(); renderCmtyMap(); };
$("cmtyAll0").addEventListener("click", () => { store("cmtyAll", "0"); cmtyFilter(); });
$("cmtyAll1").addEventListener("click", () => { store("cmtyAll", "1"); cmtyFilter(); });
$("cmtyFind").addEventListener("input", cmtyFilter);
$("cmtyRows").addEventListener("click", (e) => { const tr = e.target.closest("tr"); if (tr) cmtyPick(tr.dataset.uid); });
$("cmtyMain").querySelector("thead").addEventListener("click", (e) => {
  const h = e.target.closest("th[data-sort]");
  if (h) { cmtySort = h.dataset.sort; store("cmtySort", cmtySort); renderCmtyRows(); }
});
TAB_CLOSERS.cmty = setCmtyOn;
{
  const x = cmtyEl("span", "tab-x", "×", "Close the tab (switches its key off)");
  $("cmtyTab").append(x);
}
renderCmtyKey();
if (!MAP_ONLY) {
  cmtyKeyLoad();
  cmtyFollowStart();
  if (bodyTab === "cmty") cmtyBodyTab("cmty");              // app.js restored the tab before this file was loaded
}
