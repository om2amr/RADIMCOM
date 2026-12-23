// ---------- ADS-B › WIND and the EHS lines of an aircraft (ehs.py): Mode S Comm-B registers, wind aloft, TCAS RA ----------
// Loaded after app.js and uses its globals ($, escHtml, adsbAge, adsbView). app.js calls adsbWindTake from the adsb event
// and /api/adsb, renderAdsbWind for the WIND view and adsbEhsLines in the aircraft popup of the MAP.

var adsbWind = [];                 // layers from the server: {lo, hi, dir, kt, steady, oat, isa, n, nt, age}
var adsbWindT = 0;                 // when they came (the ages count on from there)

function adsbWindTake(list) {
  adsbWind = list || [];
  adsbWindT = Date.now() / 1000;
  if (adsbView === "wind") renderAdsbWind();
}

function renderAdsbWind() {
  const esc = escHtml;
  const max = Math.max(60, ...adsbWind.map((l) => l.kt));
  $("adsbWindRows").innerHTML = adsbWind.map((l) => {
    const fl = `FL${String(Math.round(l.lo / 100)).padStart(3, "0")}–${String(Math.round(l.hi / 100)).padStart(3, "0")}`;
    const ft = `${l.lo.toLocaleString("en-US")}–${l.hi.toLocaleString("en-US")} ft`;
    const steady = l.steady == null ? "" : `${Math.round(l.steady * 100)} %`;
    const temp = l.oat == null ? "" : `${l.oat > 0 ? "+" : ""}${l.oat.toFixed(1)}`;
    const isa = l.isa == null ? "" : `${l.isa > 0 ? "+" : ""}${l.isa.toFixed(1)}`;
    const age = adsbAge(adsbWindT - l.age);
    return `<tr><td title="${ft}">${fl}</td>` +
      `<td class="num">${String(l.dir).padStart(3, "0")}°</td><td class="num">${l.kt}</td>` +
      `<td><div class="wnd-in"><span class="wnd-arr" style="transform: rotate(${l.dir + 180}deg)" title="Blowing towards ${(l.dir + 180) % 360}°">↑</span>` +
      `<span class="wnd-bar" style="width: ${Math.round((l.kt / max) * 100)}%"></span></div></td>` +
      `<td class="num" title="How steady the samples are: 100 % = all of the same direction and speed">${steady}</td>` +
      `<td class="num">${temp}</td><td class="num" title="Difference from the standard atmosphere (ISA) in the middle of the layer">${isa}</td>` +
      `<td class="num" title="${l.n} wind samples, ${l.nt} temperature samples in the last 30 min">${l.n}</td><td class="num">${esc(age)}</td></tr>`;
  }).join("");
  $("adsbWindEmpty").hidden = adsbWind.length > 0;
}

const adsbRaRecent = (a) => !!(a.ra && Date.now() / 1000 - a.ra.t < 300);

/** Popup of an aircraft below its first line: the detail table and the table of its Comm-B registers. */
function adsbEhsLines(a) {
  const out = [adsbDetailTable(a)];
  const regs = adsbRegTable(a);
  if (regs) out.push(regs);
  return out;
}

// ---- the Comm-B registers of an aircraft: those its 1,7 lists (and any decoded), with the newest decoded value
const ADSB_BDS_SHORT = {
  "1,7": "capability", "2,0": "identification", "2,1": "registration", "3,0": "TCAS RA", "4,0": "selected altitude",
  "4,1": "next waypoint ID", "4,2": "next waypoint position", "4,3": "next waypoint info", "4,4": "meteo report",
  "4,5": "meteo hazards", "4,8": "VHF channels", "5,0": "track and turn", "5,1": "position coarse",
  "5,2": "position fine", "5,3": "air state vector", "5,4": "waypoint 1", "5,5": "waypoint 2", "5,6": "waypoint 3",
  "5,F": "parameter changes", "6,0": "heading and speed",
};
const ADSB_BDS_DEC = new Set(["1,7", "2,0", "3,0", "4,0", "4,4", "4,5", "5,0", "5,1", "5,2", "6,0"]);
const ADSB_BDS_NOFMT = new Set(["4,8", "5,4", "5,5", "5,6", "5,F"]);

function adsbRegTable(a) {
  const got = a.bds || {}, esc = escHtml;
  const regs = [...new Set([...(a.gicb || []).filter((r) => !r.startsWith("0,")), ...Object.keys(got)])]
    .sort((x, y) => parseInt(x.replace(",", ""), 16) - parseInt(y.replace(",", ""), 16));
  if (!regs.length) return "";
  const rows = regs.map((r) => {
    const v = got[r];
    let val, cls = "", tip;
    if (v) { val = v[0]; tip = `${v[0]} · ${adsbAge(v[1])} ago`; }
    else if (ADSB_BDS_DEC.has(r)) { val = "supported · none received yet"; cls = "dt-none"; tip = "Decoded here when a radar asks for it and the reply is heard"; }
    else if (ADSB_BDS_NOFMT.has(r)) { val = "supported · format not public"; cls = "dt-none"; tip = "Its layout is only in the ICAO Doc 9871 tables (not public): not decoded"; }
    else { val = "supported · not decoded"; cls = "dt-none"; tip = "Not decoded here"; }
    return `<tr><td class="dt-r">${r}</td><td class="dt-k" title="${esc(ADSB_BDS[r] || "")}">${esc(ADSB_BDS_SHORT[r] || "")}</td>` +
      `<td class="dt-v ${cls}" title="${esc(tip)}">${esc(val)}</td></tr>`;
  }).join("");
  const tip = a.gicb ? adsbGicbTip(a.gicb) : "Registers decoded from the replies of this aircraft (it did not send its capability report 1,7)";
  const nDec = regs.filter((r) => got[r]).length;
  // a <details>: closed by default; open / closed is kept for all aircraft (the popup is drawn again with every update)
  return `<details class="adsb-rd"${adsbRegOpen ? " open" : ""}>` +
    `<summary title="${esc(tip)}">COMM-B REGISTERS${a.gicb ? "" : " (decoded)"} <span class="rd-n">${nDec} / ${regs.length}</span></summary>` +
    `<table class="adsb-dt adsb-rt"><colgroup><col class="rt-r"><col class="rt-k"><col></colgroup>${rows}</table></details>`;
}
// ---- the detail panel of the selected aircraft: a Leaflet control in the top right corner of the MAP (also in the map
// opened in its own tab), as high as the map leaves room for, with its own scroll bar. A click on a plane (or in the
// list) selects it, a click on the map or × closes it. Drawn again with every map update (renderAdsbMap).
let adsbDetailCtl = null;
function adsbDetailDraw() {
  if (typeof adsbMap === "undefined" || !adsbMap) return;
  if (!adsbDetailCtl || adsbDetailCtl._map !== adsbMap) {
    const Ctl = L.Control.extend({
      onAdd() {
        const box = L.DomUtil.create("div", "adsb-detail");
        const x = L.DomUtil.create("a", "adsb-detail-x", box);
        x.href = "#"; x.title = "Close"; x.textContent = "×";
        L.DomEvent.on(x, "click", (e) => { L.DomEvent.preventDefault(e); adsbSel = null; renderAdsbMap(); });
        this.inner = L.DomUtil.create("div", "adsb-detail-in", box);
        L.DomEvent.disableClickPropagation(box);
        L.DomEvent.disableScrollPropagation(box);
        return box;
      },
    });
    adsbDetailCtl = new Ctl({ position: "topright" }).addTo(adsbMap);
  }
  const box = adsbDetailCtl.getContainer(), a = adsbSel != null ? adsbAc.get(adsbSel) : null;
  box.hidden = !a;
  if (!a) return;
  adsbDetailCtl.inner.innerHTML = adsbPopup(a);      // the scroll position of the box stays (only its content is new)
  box.style.maxHeight = `${Math.max(140, adsbMap.getSize().y - box.offsetTop - 12)}px`;
}

let adsbRegOpen = recall("adsbRegOpen") === "1";
// Toggled on mousedown, not on the click of <summary>: the popup is drawn again about every second, and a click whose
// mousedown and mouseup fall on two different drawings is never fired by the browser.
document.addEventListener("mousedown", (e) => {
  const s = e.button === 0 && e.target.closest && e.target.closest("details.adsb-rd > summary");
  if (!s) return;
  adsbRegOpen = !adsbRegOpen;
  store("adsbRegOpen", adsbRegOpen ? "1" : "0");
  s.parentElement.open = adsbRegOpen;
}, true);
document.addEventListener("click", (e) => {
  if (e.target.closest && e.target.closest("details.adsb-rd > summary")) e.preventDefault();   // mousedown did it
}, true);

// ---- Comm-B registers (BDS) of the capability report 1,7: what each holds; ✓ = decoded here (ehs.py, adsb.py)
const ADSB_BDS = {
  "0,5": "extended squitter: airborne position", "0,6": "extended squitter: surface position",
  "0,7": "extended squitter: status", "0,8": "extended squitter: identification and category",
  "0,9": "extended squitter: airborne velocity", "0,A": "extended squitter: event-driven information",
  "2,0": "✓ aircraft identification (call sign)", "2,1": "aircraft and airline registration",
  "4,0": "✓ selected vertical intention: MCP / FMS selected altitude, QNH",
  "4,1": "next waypoint identifier", "4,2": "next waypoint position", "4,3": "next waypoint: bearing, time, distance",
  "4,4": "✓ meteo routine report: wind, temperature, pressure, humidity",
  "4,5": "✓ meteo hazard report: turbulence, wind shear, microburst, icing, wake vortex, temperature, pressure",
  "4,8": "VHF channel report", "5,0": "✓ track and turn: roll, true track, ground speed, track rate, TAS",
  "5,1": "✓ position report (coarse)", "5,2": "✓ position report (fine): navigation source, altitude",
  "5,3": "air-referenced state vector: magnetic heading, IAS, Mach, TAS, vertical rate",
  "5,4": "waypoint 1", "5,5": "waypoint 2", "5,6": "waypoint 3",
  "5,F": "quasi-static parameter monitoring (which slow parameters changed)",
  "6,0": "✓ heading and speed: magnetic heading, IAS, Mach, vertical rates",
};
function adsbGicbTip(regs) {
  return "Registers the aircraft says it supports (Comm-B 1,7 capability report); the others are no longer looked for " +
    "in its replies. ✓ = decoded here\n" + regs.map((r) => `${r}  ${ADSB_BDS[r] || ""}`).join("\n");
}

// ---- detail table of an aircraft (map popup): fixed rows, filled where the aircraft sent the data (adsbstatus.py, ehs.py)
const ADSB_NACP = [null, "10 NM", "4 NM", "2 NM", "1 NM", "0.5 NM", "0.3 NM", "0.1 NM", "0.05 NM", "30 m", "10 m", "3 m"];
const ADSB_NACV = [null, "10 m/s", "3 m/s", "1 m/s", "0.3 m/s"];
const ADSB_SIL = [null, "1e-3", "1e-5", "1e-7"];
const ADSB_GVA = [null, "150 m", "45 m", null];
const ADSB_SDA = ["unknown", "minor", "major", "hazardous"];
const ADSB_VER = ["0 · DO-260", "1 · DO-260A", "2 · DO-260B"];
const adsbSgn = (v, d = 0) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`;
const adsbSelAlt = (v) => (Math.abs(v - Math.round(v / 100) * 100) <= 32 ? Math.round(v / 100) * 100 : v);
const adsbRc = (m) => (m == null ? "unknown" : m < 100 ? `< ${+m.toFixed(1)} m` : `< ${+(m / 1852).toFixed(2)} NM`);

/** GNSS state from NIC / NACp: [text, class, tooltip]; null without them. */
function adsbGnss(st) {
  if (st.nic == null && st.nacp == null) return null;
  const tip = "From NIC and NACp of the aircraft's own position: very low values with a good receiver are a sign of GNSS jamming or spoofing";
  if ((st.nacp != null && st.nacp < 5) || (st.nic != null && st.nic < 5)) return ["DEGRADED", "dt-bad", tip];
  if ((st.nacp != null && st.nacp < 8) || (st.nic != null && st.nic < 6)) return ["reduced", "dt-warn", tip];
  return ["OK", "dt-on", tip];
}

function adsbDetailTable(a) {
  const st = a.st || {}, esc = escHtml;
  const yn = (v, on = "ON", off = "off") => (v == null ? null : v ? [on, "dt-on"] : [off, "dt-off"]);
  const val = (v, tip) => (v == null ? null : [String(v), "", tip]);
  const modes = (k) => (st.ap == null ? null : yn(st[k]));
  const isa = a.oat != null && a.alt != null ? a.oat - (15 - 1.98 * Math.min(a.alt, 36089) / 1000) : null;
  const tcas = st.ra_active ? ["RA active", "dt-bad"] : st.tcas === 0 ? ["OFF", "dt-warn", "The aircraft reports its TCAS not operational"]
    : st.tcas === 1 || st.tcas_op === 1 ? ["operational", "dt-on"] : st.tcas_op === 0 ? ["none", "dt-off"] : null;
  // FLIGHT / AIRCRAFT: what the popup had as lines of text (app.js adsbPopup keeps only the first line)
  const p = adsbPos(a), net = a.net || {}, netOnly = !!(p && p.net);
  const ext = (txt, tip) => [txt, "ext", tip];
  const altTxt = adsbAlt(a) ? (a.ground ? "ground" : `${adsbAlt(a)} ft`) : null;
  const tnow = Date.now() / 1000;
  const spi = a.spi_t != null && tnow - a.spi_t < 30, chg = a.alert_t != null && tnow - a.alert_t < 30;
  const alert = a.emergency ? [a.emergency.toUpperCase(), "dt-bad"]
    : adsbRaRecent(a) ? [`TCAS RA: ${a.ra.text}`, "dt-bad", `${a.ra.threat ? `threat ${a.ra.threat} · ` : ""}${adsbAge(a.ra.t)} ago`]
    : spi || chg ? [[spi ? "IDENT" : "", chg ? "squawk changed" : ""].filter(Boolean).join(" · "), "dt-warn",
      `${spi ? `IDENT (SPI): the pilot pressed IDENT for the controller, ${adsbAge(a.spi_t)} ago. ` : ""}` +
      `${chg ? `Alert: the squawk was changed, ${adsbAge(a.alert_t)} ago. ` : ""}The transponder holds the flag about 18 s`]
    : ["none", "dt-off"];
  const flight = [
    ["FLIGHT"],
    ["Squawk", a.squawk ? [a.squawk, adsbSqEmerg(a) ? "dt-bad" : "", a.emergency || ""] : null],
    ["Altitude", altTxt ? [altTxt, "", a.alt == null && a.alt_geo != null ? "GNSS height (no barometric altitude)" : ""]
      : netOnly && net.alt != null ? ext(`${net.alt.toLocaleString("en-US")} ft`, `From ${net.src}: not received here`) : null],
    ["Vertical rate", a.vrate == null ? null : [`${adsbSgn(a.vrate)} ft/min`]],
    ["Ground speed", adsbSpd(a) ? [`${adsbSpd(a)} kt`] : netOnly && net.gs != null ? ext(`${Math.round(net.gs)} kt`, `From ${net.src}`) : null],
    ["Track", adsbTrk(a) ? [adsbTrk(a)] : null],
    ["Position", !p ? null : p.net ? ext(`${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`, `From ${p.src}: not received here · ${adsbAge(p.t)} ago`)
      : [`${p.lat.toFixed(4)}, ${p.lon.toFixed(4)}`, "", `${adsbAge(p.t)} ago`]],
    ["Distance", !p || p.dist == null ? null : [`${Math.round(p.dist)} km · ${p.az}°`, p.net ? "ext" : "", "Distance and azimuth from the station"]],
    ["Alert", alert],
  ];
  const links = `<a href="${adsbGlobe(a.icao)}" target="_blank" rel="noopener" title="globe.adsb.fi">adsb.fi</a>` +
    `<a class="dt-l2" href="${adsbLol(a)}" target="_blank" rel="noopener" title="adsb.lol">adsb.lol</a>`;
  const aircraft = [
    ["AIRCRAFT"],
    ["Registration", net.found && net.reg ? [net.reg, "", "From adsb.fi (looked up once)"] : null],
    ["Type", net.found && net.type ? [net.type] : null],
    ["Model", net.found && net.desc ? [net.desc] : null],
    ["Category", a.category ? [a.category, "", a.cat ? `Emitter category ${a.cat}` : ""] : null],
    ["Signal", a.level == null ? null : [`${a.level.toFixed(0)} dBFS`, "", "Level of the last message"]],
    ["Messages", [`${a.n}${a.fr24 ? ` · ${fr24Name()} too` : ""}`, "", a.fr24 ? `${a.n ? "Also" : "Only"} heard by the local ${fr24Name()} receiver` : ""]],
    ["Last message", [`${adsbUtc(a.last)} · ${adsbAge(a.last)}`, "", "UTC · time since it"]],
    ["Links", ["adsb.fi adsb.lol", "", "globe.adsb.fi and adsb.lol: the aircraft on the public maps", links]],
  ];
  const left = [
    ...flight,
    ["AUTOPILOT"],
    ["Autopilot", modes("ap")], ["Altitude hold", modes("alt_hold")], ["VNAV", modes("vnav")], ["LNAV", modes("lnav")],
    ["Approach", modes("app")],
    ["Selected alt", a.sel_alt == null ? null : [`${adsbSelAlt(a.sel_alt).toLocaleString("en-US")} ft${st.sel_src ? ` ${st.sel_src}` : ""}`,
      "", `Sent as ${a.sel_alt} ft: ADS-B (TC29) has a step of 32 ft, shown at the nearest hundred when within it`]],
    ["Selected hdg", st.sel_hdg == null ? null : [`${String(Math.round(st.sel_hdg) % 360).padStart(3, "0")}°`]],
    ["QNH", a.qnh == null ? null : [`${a.qnh} hPa`]],
    ["AIR DATA"],
    ["IAS", val(a.ias != null ? `${a.ias} kt` : null)], ["TAS", val(a.tas != null ? `${a.tas} kt` : null)],
    ["Mach", val(a.mach != null ? a.mach.toFixed(3) : null)],
    ["Heading", val(a.hdg != null ? `${String(Math.round(a.hdg) % 360).padStart(3, "0")}°` : null)],
    ["Roll", val(a.roll != null ? `${adsbSgn(a.roll, 1)}°` : null)],
    ["Wind", a.wind ? [`${String(a.wind[0]).padStart(3, "0")}°/${a.wind[1]} kt`, "", `${adsbAge(a.wind[2])} ago`] : null],
    ["OAT", a.oat == null ? null : [`${adsbSgn(a.oat)} °C${isa != null ? ` · ISA ${adsbSgn(isa)}` : ""}`]],
    ["GNSS − baro", st.geo_diff == null ? null : [`${adsbSgn(st.geo_diff)} ft`, "", "GNSS height minus barometric altitude"]],
  ];
  const right = [
    ...aircraft,
    ["SYSTEMS"],
    ["ADS-B version", st.version == null ? null : [ADSB_VER[st.version] || String(st.version)]],
    ["TCAS", tcas], ["1090ES IN", yn(st.es_in, "yes", "no")], ["UAT IN", yn(st.uat_in, "yes", "no")],
    ["Antenna", st.single_ant == null ? null : [st.single_ant ? "single" : "diversity"]],
    ["IDENT", st.ident == null ? null : st.ident ? ["ACTIVE", "dt-warn"] : ["off", "dt-off"]],
    ["Heading ref", st.hrd == null ? null : [st.hrd ? "magnetic" : "true north"]],
    ["TX offset", a.foff == null ? null : [`${adsbTxoText(a.foff)} kHz`, "", `Transponder on ${(1090 + a.foff / 1000).toFixed(4)} MHz · median of ${a.foff_n} messages`]],
    ["ACCURACY"],
    ["GNSS", adsbGnss(st)],
    ["NIC", st.nic == null ? null : [`${st.nic} · Rc ${adsbRc(st.rc)}`, "", "Navigation integrity: the position is within Rc"]],
    ["NACp", st.nacp == null ? null : [`${st.nacp} · ${ADSB_NACP[st.nacp] ? `EPU < ${ADSB_NACP[st.nacp]}` : "unknown"}`, "", "Position accuracy (95 %)"]],
    ["NACv", st.nacv == null ? null : [`${st.nacv} · ${ADSB_NACV[st.nacv] ? `< ${ADSB_NACV[st.nacv]}` : "unknown"}`, "", "Velocity accuracy (95 %)"]],
    ["SIL", st.sil == null ? null : [`${st.sil} · ${ADSB_SIL[st.sil] ? `≤ ${ADSB_SIL[st.sil]}/${st.sil_supp ? "sample" : "h"}` : "unknown"}`, "", `Probability of exceeding Rc ${st.sil_supp ? "per sample" : "per hour"}`]],
    ["GVA", st.gva == null ? null : [`${st.gva} · ${ADSB_GVA[st.gva] ? `≤ ${ADSB_GVA[st.gva]}` : "unknown"}`, "", "Geometric (GNSS) altitude accuracy"]],
    ["NIC baro", st.nic_baro == null ? null : [st.nic_baro ? "cross-checked" : "not checked"]],
    ["SDA", st.sda == null ? null : [`${st.sda} · ${ADSB_SDA[st.sda]}`, "", "System design assurance: failure condition the ADS-B system is built for"]],
  ];
  const cell = (r) => {
    if (!r) return "<td></td><td></td>";
    if (r.length === 1) return `<th colspan="2">${r[0]}</th>`;
    const v = r[1];
    if (!v) return `<td class="dt-k">${r[0]}</td><td class="dt-v dt-none">–</td>`;
    return `<td class="dt-k">${r[0]}</td><td class="dt-v ${v[1] || ""}" title="${esc(v[2] ? `${v[0]} · ${v[2]}` : v[0])}">${v[3] || esc(v[0])}</td>`;
  };
  let h = "";
  for (let i = 0; i < left.length; i++) h += `<tr${left[i] && left[i].length === 1 ? ' class="dt-sec"' : ""}>${cell(left[i])}${cell(right[i])}</tr>`;
  return `<table class="adsb-dt"><colgroup><col class="dt-ck"><col class="dt-cv"><col class="dt-ck"><col class="dt-cv"></colgroup>${h}</table>`;
}

/** TX offset of the transponder (adsbfreq.py): signed kHz, the AIRCRAFT cell. */
const adsbTxoText = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(1)}`;
function adsbTxoCell(a) {
  if (a.foff == null) return "<td></td>";
  return `<td class="num" title="Transponder on ${(1090 + a.foff / 1000).toFixed(4)} MHz · median of ${a.foff_n} messages">${adsbTxoText(a.foff)}</td>`;
}
