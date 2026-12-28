// ---------- SETTINGS › SPYSERVER (spyshare.py): a VFO shares the samples of its dongle with SDR# / SDR++ ----------
// Loaded after app.js and uses its globals ($, vfos, vbase, bodyTab, escHtml). app.js calls spyStart when the tab opens.
// One block per VFO: each VFO process runs its own SpyServer on its own port (/api/spyshare of that VFO). The INTERNET
// and DIRECTORY blocks ask the active VFO only (/api/spyshare/net: public IP, the Airspy directory, the station data).

var spy = { timer: null, filled: new Set(), built: "", st: new Map(), net: null, netAt: 0, stFilled: false, router: "mikrotik" };
var SPY_NET_S = 60;                 // the server caches the public IP and the directory for 60 s too
var SPY_NET_FAST_S = 15;            // while a VFO connects (on, not online yet): the directory is asked this often

function spyPanelOpen() {
  const p = document.querySelector('[data-set-panel="spy"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function spyVfos() { return vfos.filter((v) => v.name || vfos.length === 1); }

function spyStart() {
  spy.filled.clear();
  spy.stFilled = false;
  spy.netAt = 0;
  spyBuild();
  spyTick();
  if (!spy.timer) spy.timer = setInterval(() => { if (spyPanelOpen()) spyTick(); else { clearInterval(spy.timer); spy.timer = null; } }, 2000);
}

function spyId(v) { return (v.name || "x").replace(/[^A-Za-z0-9]/g, "_"); }

/** The blocks once (their inputs keep what the user types); spyTick fills the values. */
function spyBuild() {
  const list = spyVfos();
  const key = list.map((v) => v.name).join(",");
  if (spy.built === key && $("spyGrid").children.length) return;
  spy.built = key;
  $("spyGrid").innerHTML = list.map((v) => {
    const k = spyId(v);
    return `<div class="sdg-b spy-b off" id="spyB_${k}">
      <b><span>VFO ${escHtml(v.name || "")}</span><span class="spy-st" id="spySt_${k}">…</span></b>
      <div class="spy-ctl">
        <label class="switch" title="SpyServer of this VFO on / off"><input type="checkbox" id="spyOn_${k}"><span></span> On</label>
        <label title="TCP port of this VFO's SpyServer (forward the same port on the router)">Port <input type="number" id="spyPort_${k}" min="1" max="65535" step="1"></label>
        <label title="How many clients at once (each takes its upload: 2.4 MS/s in 8 bit ≈ 38 Mbit/s, a narrow channel much less)">Clients <input type="number" id="spyMax_${k}" min="1" max="8" step="1"></label>
        <label title="Maximum I/Q bandwidth a client gets, in kHz (empty = the whole band of the dongle). The clients see a device of the dongle rate / 2^n up to this, e.g. 300 kHz at 2.4 MS/s, 256 kHz at 2.048 MS/s: they cannot choose a wider band, and their FFT display shows this band too.">Max kHz <input type="number" id="spyBw_${k}" min="8" step="1" placeholder="all"></label>
      </div>
      <div class="spy-ctl">
        <label class="switch" title="On: the first client may move the centre of the dongle (only when its channel leaves the band) and set the gain if Gain is on, as the user of this VFO would. Off: the clients tune only inside the band this VFO receives."><input type="checkbox" id="spyCtl_${k}"><span></span> Control</label>
        <label class="switch" title="Announce this VFO in the Airspy SpyServer directory (the map and list in SDR#, airspy.com/directory) every 20 s while it is on"><input type="checkbox" id="spyList_${k}"><span></span> Directory</label>
        <label class="switch" title="The VFO tunes to the frequency of one client (the controlling one, else the first): its display shows what the remote listener hears. Without control it stays inside the band (the dongle does not move)."><input type="checkbox" id="spyFollow_${k}"><span></span> Follow</label>
        <label class="spy-cov" title="Frequency coverage offered to the clients and shown in the directory, in MHz (empty = the limit of the dongle). The clients cannot tune outside it and do not move the dongle there.">MHz <input type="number" id="spyFmin_${k}" min="0" step="any"> – <input type="number" id="spyFmax_${k}" min="0" step="any"></label>
      </div>
      <div class="spy-ctl">
        <label class="switch" title="On: the controlling client may set the gain of the dongle (this turns AGC+ to a fixed gain). Off: the clients get a device without gain steps, the gain of this VFO (AGC+) stays. The RTL AGC cannot be set over SpyServer at all."><input type="checkbox" id="spyGain_${k}"><span></span> Gain</label>
        <input id="spyAnt_${k}" class="spy-txt" maxlength="60" spellcheck="false" placeholder="antenna" title="Antenna shown in the directory (empty = the antenna of this VFO)">
        <input id="spyDesc_${k}" class="spy-txt wide" maxlength="120" placeholder="description" title="Description shown in the directory (empty = RADIMCOM VFO …)">
        <button class="key small accent" id="spySave_${k}">SAVE</button>
      </div>
      ${cmtySpyRow(k)}
      <span class="spy-addr" id="spyAddr_${k}"></span>
      <span class="spy-band" id="spyBand_${k}"></span>
      <span class="spy-band" id="spyDir_${k}"></span>
      <table class="spy-cl"><colgroup><col class="c-n"><col><col><col><col><col><col class="c-x"></colgroup>
        <thead><tr><th>Client</th><th>kS/s</th><th>MHz</th><th>Mbit/s</th><th>CPU</th><th>Lost</th><th></th></tr></thead>
        <tbody id="spyCl_${k}"></tbody></table>
    </div>`;
  }).join("");
  for (const v of list) {
    $(`spySave_${spyId(v)}`).onclick = () => spySave(v, {});
    cmtySpyWire(v, spyId(v));
    // the On switch takes effect at once (amber "connecting…", then green); the other fields wait for SAVE
    $(`spyOn_${spyId(v)}`).onchange = (e) => { const on = e.target.checked; spySave(v, { on }).then(() => { if (on) spy.netAt = 0; }); };
  }
}

async function spyFetch(url, body) {
  const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}
const spyApi = (v, body) => spyFetch(`${v.base}/api/spyshare`, body).then((d) => {
  if (d.foreign) d.chained = d.foreign;        // it listens to a VFO of the community: nothing of ours to share
  return d;
});
/** Somebody may connect: everybody or the members of the community. */
const spyUp = (d) => d.on || d.community;

async function spySave(v, over) {
  const k = spyId(v);
  const body = { on: $(`spyOn_${k}`).checked, port: +$(`spyPort_${k}`).value, control: $(`spyCtl_${k}`).checked,
    follow: $(`spyFollow_${k}`).checked, gain: $(`spyGain_${k}`).checked, max_clients: +$(`spyMax_${k}`).value, max_bw: Math.round((+$(`spyBw_${k}`).value || 0) * 1000),
    fmin_mhz: +$(`spyFmin_${k}`).value || 0, fmax_mhz: +$(`spyFmax_${k}`).value || 0, list: $(`spyList_${k}`).checked, antenna: $(`spyAnt_${k}`).value,
    description: $(`spyDesc_${k}`).value, community: $(`spyCm_${k}`).checked, cm_limit: +$(`spyCmLim_${k}`).value || 0, ...over };
  try { const d = await spyApi(v, body); spy.st.set(v.name, d); spyRender(v, d); spyNetRender(); } catch (e) { spyErr(v, e.message); }   // the chips follow the new settings at once
}

/** ALL ON / ALL OFF: every VFO that owns a dongle, with the rest of its settings as they are. */
async function spyAll(on) {
  for (const v of spyVfos()) {
    if (v.chain) continue;
    $(`spyOn_${spyId(v)}`).checked = on;
    await spySave(v, { on });
  }
}

function spyTick() {
  spyBuild();
  cmtySpyTick();
  for (const v of spyVfos()) spyApi(v).then((d) => { spy.st.set(v.name, d); spyRender(v, d); spyNetRender(); }, () => { spy.st.delete(v.name); spyErr(v, "not running"); });
  const every = spyConnecting() ? SPY_NET_FAST_S : SPY_NET_S;
  if (Date.now() - spy.netAt > every * 1000) {
    spy.netAt = Date.now();
    spyFetch(`${vbase}/api/spyshare/net?max_age=${every}`).then((d) => { spy.net = d; spyNetRender(); }, (e) => { $("spyNetInfo").textContent = e.message; });
  }
}

function spyErr(v, msg) {
  const k = spyId(v);
  const b = $(`spyB_${k}`);
  if (!b) return;
  b.className = "sdg-b spy-b off";
  $(`spySt_${k}`).textContent = msg;
  $(`spySt_${k}`).title = msg;
}

const spyMHz = (hz) => (hz / 1e6).toFixed(hz >= 1e9 ? 4 : 3);
const spyAgo = (t) => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 90 ? `${s} s` : `${Math.round(s / 60)} min`; };
function spyText(id, text, tip) { const e = $(id); e.textContent = text; e.title = tip == null ? text : tip; }

function spyRender(v, d) {
  const k = spyId(v);
  const b = $(`spyB_${k}`);
  if (!b) return;
  cmtySpyRender(k, d, !spy.filled.has(k));
  if (!spy.filled.has(k)) {
    spy.filled.add(k);
    $(`spyOn_${k}`).checked = !!d.on;
    $(`spyPort_${k}`).value = d.port;
    $(`spyMax_${k}`).value = d.max_clients;
    $(`spyBw_${k}`).value = d.max_bw ? d.max_bw / 1000 : "";
    $(`spyCtl_${k}`).checked = !!d.control;
    $(`spyList_${k}`).checked = d.list !== false;
    $(`spyFollow_${k}`).checked = d.follow !== false;
    $(`spyGain_${k}`).checked = !!d.gain;
    $(`spyAnt_${k}`).value = d.antenna || "";
    $(`spyDesc_${k}`).value = d.description || "";
    $(`spyFmin_${k}`).value = d.fmin_mhz || "";
    $(`spyFmax_${k}`).value = d.fmax_mhz || "";
  }
  const dr = d.dev_range || [0, 0];
  $(`spyFmin_${k}`).placeholder = dr[1] ? +(dr[0] / 1e6).toFixed(3) : "min";
  $(`spyFmax_${k}`).placeholder = dr[1] ? +(dr[1] / 1e6).toFixed(3) : "max";
  $(`spyAnt_${k}`).placeholder = d.antenna_vfo || "antenna";
  $(`spyDesc_${k}`).placeholder = `RADIMCOM${v.name ? " VFO " + v.name : ""}`;
  for (const id of ["spyOn_", "spyPort_", "spyMax_", "spyBw_", "spyCtl_", "spyList_", "spyFollow_", "spyGain_", "spyFmin_", "spyFmax_", "spyAnt_", "spyDesc_", "spySave_"]) $(id + k).disabled = !!d.chained;
  const [cls, st, tip] = spyState(d);
  spyText(`spySt_${k}`, st, tip);
  b.className = "sdg-b spy-b " + cls;
  const pub = spy.net && spy.net.public_ip;
  const addrs = [...(pub ? [pub] : []), ...(d.ips && d.ips.length ? d.ips : [location.hostname])].map((ip) => `sdr://${ip}:${d.port}`);
  spyText(`spyAddr_${k}`, d.chained ? "" : addrs.join("  ·  "), d.chained ? "" : `Address for SDR# / SDR++ (source SpyServer):\n${addrs.join("\n")}${pub ? "\n(the first one from the internet, the others in the LAN)" : ""}`);
  const rates = d.fs ? [...Array((d.stages || 0) + 1).keys()].slice(d.min_decim || 0).map((i) => d.fs / (1 << i)) : [];
  const band = d.fs ? `${spyMHz(d.center_hz)} MHz ± ${(d.fs / 2e6).toFixed(2)} MHz · I/Q ${rates.map((r) => r >= 1e6 ? (r / 1e6).toFixed(2) + "M" : (r / 1e3).toFixed(1) + "k").join(" ")}` +
    (d.fft_cpu ? ` · FFT ${d.fft_cpu.toFixed(1)} % CPU` : "") : "";
  const held = !d.chained && spyUp(d) && (d.control || d.follow !== false || d.community) && d.held;
  spyText(`spyBand_${k}`, d.chained ? "" : (held ? `⚠ Held by ${d.held} · ` : "") + band, d.chained ? "" : (held ? `${spyHeldTip(d.held)}\n` : "") +
    `Dongle band of this VFO and the sample rates a client can pick: ${band}`);
  spyText(`spyDir_${k}`, d.chained || !d.on ? "" : spyDirText(d));
  $(`spyDir_${k}`).classList.toggle("err", !!(d.on && d.list && d.dir_error));
  const rows = (d.clients || []).map((c) => {
    const who = `${c.member || c.name} · ${c.relay ? "relay" : c.addr}`;
    const fft = c.fft ? `FFT ${c.fft_pixels} px over ${(c.fft_span / 1e3).toFixed(1)} kHz, 15 frames/s` : "no FFT";
    const tip = `${who}\n${c.iq ? `I/Q ${c.format}` : "no I/Q"} · ${fft}${c.control ? " · controls the dongle" : ""}${c.streaming ? "" : " · not streaming"}` +
      `\nconnected ${new Date(c.since * 1000).toLocaleTimeString()}`;
    const rate = c.iq ? (c.rate / 1e3).toFixed(c.rate < 1e5 ? 1 : 0) : c.fft ? "FFT" : "–";
    return `<tr title="${escHtml(tip)}"><td>${c.control ? "★ " : ""}${escHtml(who)}</td><td>${rate}</td>` +
      `<td>${c.iq_hz ? spyMHz(c.iq_hz) : "centre"}</td><td>${c.mbps.toFixed(1)}</td><td>${c.cpu.toFixed(1)} %</td><td>${c.dropped}</td><td>${cmtySpyKeys(c)}</td></tr>`;
  });
  while (rows.length < 3) rows.push(`<tr class="empty"><td colspan="7">${rows.length || d.chained ? "" : "no client"}</td></tr>`);
  $(`spyCl_${k}`).innerHTML = rows.join("");
}

/** Why Control and Follow do nothing now (held = the reason from app.py spy_hold). */
function spyHeldTip(held) { return `This VFO is held by ${held}: the clients tune only inside the band, Control and Follow wait until it ends`; }

/** [block class, status text, tooltip] of a VFO: off = plain; on = amber "connecting…" until it listens and (with
 *  Directory ticked) the directory has reached its port; then green "online" (or its clients). Chained = greyed. */
function spyState(d) {
  if (d.chained) return ["off", d.foreign ? `listens to ${d.foreign}` : `uses the dongle of VFO ${d.chained}`];
  if (!spyUp(d)) return ["", "off", "SpyServer of this VFO is off"];
  if (d.error) return ["bad", d.error, d.error_tip || d.error];
  const n = (d.clients || []).length;
  const cl = n ? ` · ${n} / ${d.max_clients} client${d.max_clients > 1 ? "s" : ""}` : "";
  if (!d.listening) return ["warn", "connecting…", "The SpyServer of this VFO is starting"];
  if (!d.on) return ["lit", "only members" + cl, "Only members of the community get in, with a code; not announced anywhere"];
  if (!d.list) return ["lit", "listening" + cl, "Listening on its port (not announced in the directory: LAN or a known address)"];
  const e = spyDirEntry(d.port);
  if (e && e.online) return ["lit", "online" + cl, "ONLINE: the Airspy directory reached the port"];
  if (e) return ["warn", "not reachable" + cl, "Listed in the directory, but it cannot reach the port: forward it on the router (ROUTER SETUP)"];
  return ["warn", "connecting…" + cl, "Announced to the Airspy directory, waiting until it lists the VFO and reaches its port (1–2 min)"];
}

/** A VFO is on but not online yet: the page asks the directory more often meanwhile. */
function spyConnecting() {
  return spyVfos().some((v) => { const d = spy.st.get(v.name); return d && spyState(d)[0] === "warn"; });
}

/** The state of this VFO in the Airspy directory: our posts, and what the directory says (online = it reached the port). */
function spyDirEntry(port) { return spy.net && (spy.net.dir || []).find((e) => e.streamingPort === port); }
function spyDirText(d) {
  if (!d.list) return "Directory: not announced";
  if (d.dir_error) return `Directory: ${d.dir_error}`;
  if (d.relist) return `Directory: re-listing in ${d.relist} s (was Unavailable on the map; the directory then checks the port again)`;
  const e = spyDirEntry(d.port);
  const sent = d.dir_ok ? `announced ${spyAgo(d.dir_ok)} ago` : "announcing…";
  if (!e) return `Directory: ${sent} · not listed yet${spy.net && spy.net.public_ip ? "" : " (public IP unknown)"}`;
  if (!e.online) return `Directory: ${sent} · listed, NOT reachable: forward the port`;
  return `Directory: ${sent} · ONLINE · ${e.registered ? "AVAILABLE on the map" : "map: Unavailable, re-listed automatically within 10 min"}`;
}

// ----- INTERNET: public / LAN address, the port forwards, the router commands -----

function spyNetRender() {
  const n = spy.net;
  if (!n) return;
  if (!spy.stFilled) {
    spy.stFilled = true;
    $("spyOwner").value = n.station.owner || "";
    $("spyEmail").value = n.station.email || "";
    $("spyLoc").value = n.station.location || "";
    spy.router = n.station.router || "mikrotik";
    $("spyRouter").value = spy.router;
  }
  $("spyOwner").placeholder = n.defaults.owner || "anonymous";
  $("spyLoc").placeholder = n.defaults.location || "lat, lon";
  const lan = n.lan_ip || "?";
  spyText("spyPubIp", n.public_ip || n.ip_error || "?", `As the internet sees this network (api.ipify.org): ${n.public_ip || n.ip_error || "?"}`);
  spyText("spyLanIp", lan, `This PC in the LAN: ${lan}`);
  const own = spyVfos().map((v) => [v, spy.st.get(v.name)]).filter(([, d]) => d && !d.chained);   // VFOs with a dongle
  const on = own.filter(([, d]) => spyUp(d));
  // one chip per VFO with a dongle: its port and state (the same states as the border of its block below)
  const chips = own.map(([v, d]) => {
    const [cls, st, tip] = spyState(d);
    const c = !spyUp(d) ? "" : cls === "lit" ? "ok" : cls;
    const t = `VFO ${v.name || ""} · TCP ${d.port} → ${lan}:${d.port}\n${tip || st}`;
    return `<span class="spy-port ${c}" title="${escHtml(t)}"><b>${escHtml(v.name || "VFO")}</b>:${d.port}<i>${escHtml(st.split(" · ")[0].toUpperCase())}</i></span>`;
  });
  const html = chips.length ? chips.join("") : `<span class="spy-port empty">no VFO with its own dongle</span>`;
  if ($("spyFw").dataset.html !== html) { $("spyFw").innerHTML = html; $("spyFw").dataset.html = html; }
  const online = on.filter(([, d]) => spyState(d)[0] === "lit").length;
  spyText("spyNetInfo", `${on.length} of ${own.length} shared · ${online} online`);
  // the router and firewall commands for every VFO with a dongle, on or off: set up once, then only switched on here
  $("spyCmd").textContent = spyRouterText(own, lan);
  $("spyWin").textContent = spyWinText(own);
  const ports = own.map(([, d]) => d.port).join(", ");
  spyText("spyRtInfo", own.length ? `TCP ${ports} → ${lan}` : "no VFO with a dongle",
    own.length ? `Forward TCP ${ports} from the internet to this PC (${lan}); all VFOs with their own dongle, also those that are off` : "");
  spyText("spyPcInfo", own.length ? `${lan} · TCP ${ports} in` : lan, `This PC in the LAN: ${lan}; the firewall must let TCP ${ports || "–"} in`);
  spyText("spyFwInfo", own.length ? `TCP ${ports} → ${lan}` : "–",
    own.length ? `Forward TCP ${ports} on the router to this PC (${lan}); the commands: NETWORKING SETUP` : "");
  $("spyCmdNote").textContent = $("spyRouter").value === "other"
    ? "The WAN address of the router must be the public IP (with CGNAT, 100.64.x.x, ask the provider for a public one)."
    : "MikroTik: Terminal (WinBox / WebFig › New Terminal), paste all lines (the hairpin line lets LAN clients use the public address too). Remove old rules: /ip firewall nat remove [find comment~\"RADIMCOM SpyServer\"]";
  $("spyCmdNote").title = $("spyCmdNote").textContent;
  if (n.dir_error) spyText("spyDirInfo", n.dir_error);
  else spyText("spyDirInfo", `${(n.dir || []).length} server(s) of this public IP in the directory · checked ${n.age} s ago`);
}

/** Commands for the router only (pasted into its terminal as they are: one full command per line, plain ASCII). */
function spyRouterText(on, lan) {
  if (!on.length) return "No VFO with its own dongle is running.";
  if ($("spyRouter").value === "other") {
    return on.map(([v, d]) => `Port forwarding (virtual server, NAT): TCP, external port ${d.port} -> ${lan}, internal port ${d.port}   (VFO ${v.name || ""})`).join("\n") +
      `\nDHCP server: a static lease (reservation) for ${lan}, so this PC keeps its address.`;
  }
  // dst-address-type=local: traffic to any address of the router itself, so it works without an interface list WAN
  // and with a dynamic public IP; the lease is made static only when it is a dynamic one (no error otherwise)
  // hairpin: a client in the LAN may use the public address too (sdr://public:port); without it only the LAN address works there
  const net = /^\d+\.\d+\.\d+\.\d+$/.test(lan) ? lan.split(".").slice(0, 3).join(".") + ".0/24" : "";
  const ports = on.map(([, d]) => d.port).join(",");
  return on.map(([v, d]) => `/ip firewall nat add chain=dstnat dst-address-type=local protocol=tcp dst-port=${d.port} action=dst-nat to-addresses=${lan} to-ports=${d.port} comment="RADIMCOM SpyServer VFO ${v.name || ""}"`).join("\n") +
    (net ? `\n/ip firewall nat add chain=srcnat src-address=${net} dst-address=${lan} protocol=tcp dst-port=${ports} action=masquerade comment="RADIMCOM SpyServer hairpin"` : "") +
    `\n:foreach i in=[/ip dhcp-server lease find where address=${lan} dynamic] do={/ip dhcp-server lease make-static $i}`;
}
function spyWinText(on) {
  const ports = on.map(([, d]) => d.port);
  return ports.length ? `netsh advfirewall firewall add rule name="RADIMCOM SpyServer" dir=in action=allow protocol=TCP localport=${ports.join(",")}` : "";
}

async function spyStationSave() {
  try {
    const d = await spyFetch(`${vbase}/api/spyshare/station`, { owner: $("spyOwner").value, email: $("spyEmail").value, location: $("spyLoc").value, router: $("spyRouter").value });
    if (spy.net) { spy.net.station = d.station; spy.net.defaults = d.defaults; }
    $("spyLoc").value = d.station.location;
    spyText("spyStMsg", "saved · every VFO sends it with its next announcement (within 20 s)");
  } catch (e) { spyText("spyStMsg", e.message); }
}

// ----- VFO display: the remote icon top right while a SpyServer client is connected -----

/** A mast sending to both sides: a remote listener on this VFO. Cyan = listening, amber = it controls the dongle. */
var SPY_ICON = `<svg viewBox="0 0 24 20" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round">` +
  `<path d="M12 8.5L8.2 19M12 8.5l3.8 10.5M9.6 15h4.8"/><path d="M8.6 3.6a5 5 0 0 0 0 6.8M15.4 3.6a5 5 0 0 1 0 6.8"/>` +
  `<path d="M5.6 1a9 9 0 0 0 0 12M18.4 1a9 9 0 0 1 0 12"/></g><circle cx="12" cy="7" r="1.8" fill="currentColor"/></svg>`;

function spyVfoTag(row, s, online) {
  const tag = row.querySelector(".spy-tag");
  if (!tag) return;
  const p = online && s && s.spy;
  tag.hidden = !p;
  if (!p) return;
  const html = SPY_ICON + (p.n > 1 ? `<b>${p.n}</b>` : "");
  if (tag.dataset.html !== html) { tag.innerHTML = html; tag.dataset.html = html; }
  tag.classList.toggle("ctl", !!p.ctl);
  const tip = `SpyServer: ${p.n} / ${p.max} client${p.max > 1 ? "s" : ""} on port ${p.port}` +
    (p.held ? `\n${spyHeldTip(p.held)}` : "") +
    (p.lead ? `\n${p.follow && !p.held ? "VFO follows" : "first"}: ${p.lead}${p.hz ? ` · ${(p.hz / 1e6).toFixed(6)} MHz` : ""}` : "") +
    (p.ctl ? "\nit controls the dongle (centre, gain)" : "") + "\nclick: SETTINGS › SPYSERVER";
  if (tag.title !== tip && !(typeof hovered === "function" && hovered(tag))) tag.title = tip;
  if (!tag.onclick) tag.onclick = (e) => {
    e.stopPropagation();
    const b = document.querySelector('[data-set-tab="spy"]');
    if (typeof setBodyTab === "function") setBodyTab("set");
    if (b) b.click();
  };
}

$("spyAllOn").onclick = () => spyAll(true);
$("spyAllOff").onclick = () => spyAll(false);
$("spyStSave").onclick = spyStationSave;
/** NETWORKING SETUP: a sub-view with the router / PC commands in place of the VFO blocks (remembered in this browser). */
function spyRtShow(show) {
  $("spyRt").hidden = !show;
  $("spyMain").hidden = show;
  $("spyRtKey").classList.toggle("on", show);
  $("spyRtKey").setAttribute("aria-expanded", String(show));
}
$("spyRtKey").onclick = () => spyRtShow($("spyRt").hidden);
$("spyRouter").onchange = () => { spyNetRender(); spyStationSave(); };
function spyCopy(src, msg) {
  navigator.clipboard.writeText($(src).textContent).then(() => spyText(msg, "copied"), () => spyText(msg, "select and copy by hand"));
}
$("spyCopy").onclick = () => spyCopy("spyCmd", "spyCopyMsg");
$("spyWinCopy").onclick = () => spyCopy("spyWin", "spyWinMsg");
