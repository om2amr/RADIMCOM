// ---------- DECODERS › CELLS (cellscan.py: what GSM / LTE / NB-IoT cells broadcast about themselves) ----------
// Loaded after app.js and uses its globals ($, st, active, tune, …); app.js calls cellscanStatus / cellscanAdd /
// cellscanState / cellscanReset / cellscanLoad from its state, events and VFO switch.

var cellList = new Map();         // key -> cell
var cellInfo = null;
var cellStaleS = 900;
var cellTimer = null;

function cellscanStatus(s) {
  if (s) $("cellscanOn").checked = !!s.cellscan;
}

function cellscanState(i) {
  if (!i) return;
  cellInfo = i;
  const sw = i.sweep;
  for (const b of $("cellscanBands").querySelectorAll("button[data-b]")) {
    b.classList.toggle("active", !!sw && (sw.band === b.dataset.b || (b.dataset.b === "all" && !!sw.all)));
  }
  $("cellscanStop").hidden = !sw;
  let t = "off";
  if (i.enabled) {
    const what = { waiting: "waiting for the samples", idle: "no mobile band here: press a SWEEP key", capture: "recording", lte: "LTE…", nbiot: "NB-IoT…", gsm: "GSM…", rest: "resting" };
    t = sw ? `SWEEP ${sw.all ? "ALL · " : ""}${sw.band} MHz · ${sw.step} / ${sw.steps}` : what[i.phase] || i.phase;
    if (!sw && i.last_scan && i.phase !== "idle") t += ` · last scan ${(i.last_scan.center_hz / 1e6).toFixed(1)} MHz`;
  }
  const el = $("cellscanInfo");
  el.textContent = cellNote || (i.error ? `${t} · ${i.error}` : t);
  el.title = i.last_scan ? `${i.scans} scans, the last one took ${i.last_scan.secs} s of work` : "";
}

function cellNet(c) {
  if (c.mcc) return `${escHtml(c.op || "")}${c.op && !/^\d/.test(c.op) ? ` <span class="muted">${escHtml(c.mcc)}-${escHtml(c.mnc)}</span>` : ""}`;
  if (c.tech === "LTE") {
    const n = [...cellList.values()].find((x) => x.tech === "NB-IoT" && x.mcc && cellHost(x) === c);
    if (n) return `<span class="muted" title="Not read from this cell: the network of the NB-IoT carrier ${(n.freq_hz / 1e6).toFixed(4)} MHz that belongs to it (the same cell id)">≈ ${escHtml(n.op)}</span>`;
  }
  const why = c.tech === "GSM" ? "System Information 3 / 4 not received yet"
    : c.tech === "NB-IoT" ? "SIB1-NB not received yet"
    : "The network is in SIB1, sent over the whole bandwidth of the carrier: more than the dongle receives";
  return `<span class="muted" title="${why}">–</span>`;
}

/** The LTE carrier an NB-IoT carrier belongs to: the same cell id, inside its width (with the guard bands). */
function cellHost(c) {
  return [...cellList.values()].find((l) => l.tech === "LTE" && l.pci === c.pci && l.bw_mhz && Math.abs(l.freq_hz - c.freq_hz) < l.bw_mhz * 0.5e6);
}

/** The short text of the Details column; everything is in the panel that a click on the row opens (cellDetailDraw). */
function cellDetails(c) {
  const out = [], f = c.freq_hz / 1e6;
  if (c.barred) out.push("BARRED");
  if (c.tech === "GSM") {
    if (c.gprs != null) out.push(c.gprs ? "GPRS" : "no GPRS");
    if (c.neigh && c.neigh.length) out.push(`${c.neigh.length} neighbours`);
    if (c.arfcns && c.arfcns.length) out.push(`TCH ${c.arfcns.join(", ")}`);
    if (c.rxlev_min != null) out.push(`min ${c.rxlev_min} dBm`);
  } else if (c.tech === "LTE") {
    if (c.bw_mhz) out.push(`${(f - c.bw_mhz / 2).toFixed(1)}–${(f + c.bw_mhz / 2).toFixed(1)} MHz`);
    else out.push("MIB not read");
    if (c.ports) out.push(`${c.ports} TX antenna${c.ports > 1 ? "s" : ""}`);
    out.push(`sector ${c.pci % 3}`);
  } else {
    if (c.plmns && c.plmns.length > 1) out.push(c.plmns.map((p) => p.op).join(" + "));
    if (c.ci != null) out.push(`eNB ${Math.floor(c.ci / 256)}/${c.ci % 256}`);
    const h = cellHost(c);
    if (h) out.push(`${cellInGuard(c, h) ? "guard band" : "inside"} of LTE ${(h.freq_hz / 1e6).toFixed(1)}`);
    else if (c.mode) out.push(c.mode);
  }
  return out.join(" · ");
}
const cellInGuard = (c, h) => Math.abs(h.freq_hz - c.freq_hz) > h.bw_mhz * 0.45e6;

// ---- the detail panel of a cell: opened by a click on its row, in the style of the aircraft detail of ADS-B (adsbehs.js,
// the styles adsb-detail / adsb-dt); closed by ×, Esc, a click elsewhere or on the same row
const CELL_COUNTRY = { 216: "Hungary", 230: "Czechia", 231: "Slovakia", 232: "Austria", 260: "Poland" };
const CELL_DUPLEX = { B1: -190, B3: -95, B7: -120, B8: -45, B20: 41, B28: -55, "GSM-900": -45, "DCS-1800": -95 };   // uplink − downlink, MHz
const CELL_RB = { 1.4: 6, 3: 15, 5: 25, 10: 50, 15: 75, 20: 100 };
const CELL_BAND = { B1: "2100 MHz", B3: "1800 MHz", B7: "2600 MHz", B8: "900 MHz", B20: "800 MHz", B28: "700 MHz", B32: "1500 MHz, downlink only" };
// what the items of the panel mean: the tooltip of each name, and of its value when that has none of its own
const CELL_HELP = {
  "Operator": "The network the cell belongs to, from its MCC-MNC",
  "MCC-MNC": "Code of the network: country (MCC) and operator in it (MNC). The phone compares it with its SIM",
  "Country": "From the MCC, the first three digits of the network code",
  "LAC": "Location area code: a group of cells. The network looks for a phone in the whole area, and the phone reports when it enters another one",
  "TAC": "Tracking area code: a group of cells. The network looks for a device in the whole area, and the device reports when it enters another one",
  "Cell id": "Number of this cell in the network of the operator",
  "BSIC": "Base station identity code: tells apart cells on the same channel. NCC = colour code of the network, BCC = of the station",
  "Base station": "eNB: number of the station (cell id / 256) and of the cell at it (the rest)",
  "PCI": "Physical cell id 0-503: tells apart neighbour cells on the same frequency; it is not unique in the network",
  "Group, sector": "Parts of the PCI: 3 × group + sector",
  "Channel": "Number of the radio channel: ARFCN of GSM, EARFCN of LTE and NB-IoT. The frequency follows from it",
  "Band": "Frequency band the channel belongs to",
  "Downlink": "Frequency the base station transmits on: this is what is received here",
  "Uplink": "Frequency the phones transmit on to the base station, at a fixed distance from the downlink",
  "Width": "Width of the carrier",
  "Occupies": "From - to: the whole carrier with its guard bands",
  "Placed": "Where the NB-IoT carrier sits: inside an LTE carrier, in its guard band, or standalone",
  "Level": "Strength over the quietest tenth of the received band. Not dBm: it depends on the gain and the antenna",
  "SNR": "Signal to noise ratio of the decoded bursts: above about 10 dB they are read without errors",
  "Sync quality": "How well the synchronisation signal fits the expected one: 1 = perfect",
  "Offset": "Received frequency minus the nominal one. Base stations are exact, so it is the error of the dongle's crystal (PPM)",
  "First seen": "When the scan found the cell first, since the list was cleared or the server started",
  "Last seen": "When the cell was received last",
  "Seen": "In how many scans the cell was received",
  "Barred": "A barred cell tells phones not to use it, e.g. during tests or maintenance",
  "Data": "Whether the cell offers packet data (GPRS)",
  "Min. level": "Lowest signal a phone must receive to use the cell",
  "Min. quality": "Lowest signal quality (NRSRQ) a device must receive to use the cell",
  "Hysteresis": "How much stronger a cell of another location area must be before an idle phone moves to it: stops moving to and fro",
  "Phone power": "Highest power a phone may use when it first calls the cell",
  "Device power": "Highest power a device may use in the cell",
  "Phones report": "How often an idle phone tells the network that it is still there (timer T3212)",
  "Emergency calls": "Whether every phone may make an emergency call here, also without a SIM of this network",
  "TX antennas": "Antenna ports the cell transmits from: 2 or more allow a more reliable or faster link (MIMO)",
  "SI version": "Number that changes whenever the cell changes its System Information",
  "PHICH": "Set-up of the channel on which LTE confirms the data sent by phones",
  "MIB": "Master information block: the first message of an LTE cell, with its width. Read = it was decoded here",
  "Networks": "All the networks that share this cell. Reserved = only for the operator's own use",
  "Traffic ARFCN": "Channels the cell uses for calls and data. Green = also found here as a cell; the frequency is in the tooltip of the number",
  "Neighbour ARFCN": "Channels of the neighbour cells the phones have to watch. Green = received here; the frequency is in the tooltip of the number",
  "SI received": "System Information messages decoded so far: 1 = channels of the cell, 2 = neighbours, 3 and 4 = network, area and rules for phones",
  "NB-IoT": "The NB-IoT carrier that belongs to this LTE cell (the same PCI)",
  "Same station": "Other NB-IoT cells of the same base station (eNB)",
};
let cellSel = null;               // key of the cell in the panel
const cellBox = document.createElement("div");
cellBox.className = "adsb-detail cell-detail";
cellBox.hidden = true;
cellBox.innerHTML = '<a class="adsb-detail-x" href="#">×</a><div></div>';
document.body.appendChild(cellBox);

const cellArfcnMhz = (n) => (n >= 955 ? 935 + 0.2 * (n - 1024) : n >= 512 ? 1805.2 + 0.2 * (n - 512) : 935 + 0.2 * n);
/** ARFCNs as text, with the frequency in the tooltip; those found by the scan are green. */
function cellArfcns(list) {
  const known = new Map([...cellList.values()].filter((x) => x.tech === "GSM").map((x) => [Number(x.chan.split(" ")[1]), x]));
  return list.map((n) => {
    const k = known.get(n);
    return `<span class="${k ? "dt-on" : ""}" title="${cellArfcnMhz(n).toFixed(1)} MHz${k ? escHtml(` · received here: ${k.op || "?"}, cell ${k.ci ?? "?"}, ${k.level_db} dB`) : ""}">${n}</span>`;
  }).join(", ");
}

function cellDetailHtml(c) {
  const f = c.freq_hz / 1e6, gsm = c.tech === "GSM", nb = c.tech === "NB-IoT";
  const v = (x, unit = "", cls = "", tip = "") => (x == null ? null : [`${x}${unit}`, cls, tip]);
  const dup = CELL_DUPLEX[c.band], ppm = c.freq_off_hz != null ? c.freq_off_hz / c.freq_hz * 1e6 : null;
  const host = nb ? cellHost(c) : null;
  const child = c.tech === "LTE" ? [...cellList.values()].find((x) => x.tech === "NB-IoT" && cellHost(x) === c) : null;
  const utc = (t) => `${new Date(t * 1000).toISOString().slice(11, 19)}`;
  const bw = c.bw_mhz || (gsm ? 0.2 : nb ? 0.18 : null);
  const barred = c.barred == null ? null : c.barred ? ["BARRED", "dt-bad", "Phones must not camp on this cell"] : ["no", "dt-off"];
  // ---- left: whose cell, its radio carrier
  const left = [["NETWORK"],
    ["Operator", c.mcc ? [c.op] : child && child.mcc ? [`≈ ${child.op}`, "ext", "Not read from this cell: the network of the NB-IoT carrier that belongs to it"] : null],
    ["MCC-MNC", c.mcc ? [`${c.mcc}-${c.mnc}`] : null],
    ["Country", c.mcc ? v(CELL_COUNTRY[c.mcc]) : null]];
  if (gsm) left.push(["LAC", v(c.lac)], ["Cell id", v(c.ci)], ["BSIC", [`${c.pci} (NCC ${c.ncc}, BCC ${c.bcc})`, "", "Colour codes: of the network and of the cell"]]);
  else if (nb) left.push(["TAC", v(c.tac)], ["Cell id", v(c.ci)], ["Base station", c.ci == null ? null : [`eNB ${Math.floor(c.ci / 256)}, cell ${c.ci % 256}`]], ["PCI", [`${c.pci}`]]);
  else left.push(["PCI", [`${c.pci}`]], ["Group, sector", [`${Math.floor(c.pci / 3)}, ${c.pci % 3}`, "", "PCI = 3 × group + sector; the sectors of one site usually follow each other"]]);
  left.push(["CARRIER"],
    ["Channel", [c.chan]], ["Band", [CELL_BAND[c.band] ? `${c.band} · ${CELL_BAND[c.band]}` : c.band]],
    ["Downlink", [`${f.toFixed(nb ? 4 : 1)} MHz`]],
    ["Uplink", dup ? [`${(f + dup).toFixed(nb ? 4 : 1)} MHz`, "", `Phones transmit here: ${dup > 0 ? "+" : "−"}${Math.abs(dup)} MHz from the downlink${nb ? " (unless the cell says otherwise)" : ""}`] : null],
    ["Width", bw ? [bw < 1 ? `${bw * 1000} kHz` : `${bw} MHz`, "", CELL_RB[bw] && c.tech === "LTE" ? `${CELL_RB[bw]} resource blocks` : ""] : null]);
  if (c.tech === "LTE") left.push(["Occupies", c.bw_mhz ? [`${(f - bw / 2).toFixed(1)}–${(f + bw / 2).toFixed(1)} MHz`] : null]);
  if (nb) left.push(["Placed", host ? [`${cellInGuard(c, host) ? "guard band" : "inside"}, LTE ${(host.freq_hz / 1e6).toFixed(1)}`, "", "The LTE carrier with the same PCI"] : v(c.mode)]);
  // ---- right: how it is received, what it asks of the phones
  const right = [["RECEPTION"],
    ["Level", v(c.level_db, " dB", "", "Over the quietest tenth of the received band")],
    ["SNR", gsm ? v(c.snr_db, " dB") : null],
    ["Offset", ppm == null ? null : [`${c.freq_off_hz > 0 ? "+" : ""}${c.freq_off_hz} Hz · ${ppm > 0 ? "+" : ""}${ppm.toFixed(2)} ppm`, "", "The error of the dongle's crystal: base stations are exact"]],
    ["First seen", [`${utc(c.first)} UTC`]], ["Last seen", [`${utc(c.last)} UTC`]], ["Seen", [`${c.seen}×`]],
    ["CELL"]];
  if (!gsm) right.splice(2, 1, ["Sync quality", nb ? v(c.nsss_q, "", "", "Correlation with the NSSS, 1 = perfect") : v(c.sss_q, "", "", "Correlation with the SSS, 1 = perfect")]);
  if (gsm) {
    const p = c.txpwr_max, dbm = p == null ? null : c.band === "DCS-1800" ? (p <= 15 ? 30 - 2 * p : null) : p >= 2 && p <= 19 ? 43 - 2 * p : p < 2 ? 39 : 5;
    right.push(["Barred", barred], ["Data", c.gprs == null ? null : c.gprs ? ["GPRS", "dt-on"] : ["none", "dt-off"]],
      ["Min. level", v(c.rxlev_min, " dBm", "", "A phone uses the cell only above this level")],
      ["Hysteresis", v(c.hyst_db, " dB", "", "A cell of another area must be this much stronger")],
      ["Phone power", dbm == null ? null : [`max ${dbm} dBm`, "", `Highest power on access: level ${p}, ${(10 ** (dbm / 10) / 1000).toFixed(dbm < 30 ? 2 : 1)} W`]],
      ["Phones report", c.t3212_min == null ? null : [c.t3212_min ? `every ${+(c.t3212_min / 60).toFixed(1)} h` : "never", "", "T3212: how often an idle phone tells the network where it is"]],
      ["Emergency calls", c.no_emergency == null ? null : c.no_emergency ? ["restricted", "dt-warn", "Not allowed to every phone"] : ["allowed", "dt-on"]]);
  } else if (nb) {
    right.push(["Barred", barred], ["TX antennas", v(c.ports)],
      ["Min. level", v(c.rxlev_min, " dBm", "", "A device uses the cell only above this level (NRSRP)")],
      ["Min. quality", v(c.qual_min, " dB", "", "Lowest NRSRQ")], ["Device power", c.p_max == null ? null : [`max ${c.p_max} dBm`]],
      ["SI version", v(c.si_tag, "", "", "Changes when the cell changes its System Information")]);
  } else {
    right.push(["TX antennas", v(c.ports)], ["PHICH", c.phich ? [`Ng ${c.phich}, ${c.phich_ext ? "extended" : "normal"}`] : null],
      ["MIB", c.bw_mhz ? ["read", "dt-on"] : ["not read", "dt-warn", "The signal is too weak or disturbed"]]);
  }
  const cell = (r) => {
    if (!r) return "<td></td><td></td>";
    if (r.length === 1) return `<th colspan="2">${r[0]}</th>`;
    const [t, cls, tip] = r[1] && r[1][0] != null ? r[1] : ["–", "dt-none", "Not received yet"];
    const help = CELL_HELP[r[0]] || "";
    return `<td class="dt-k" title="${escHtml(help)}">${r[0]}</td><td class="dt-v ${cls || ""}" title="${escHtml(tip || help || t)}">${escHtml(t)}</td>`;
  };
  const rows = [];
  for (let i = 0; i < Math.max(left.length, right.length); i++) rows.push(`<tr>${cell(left[i])}${cell(right[i])}</tr>`);
  // ---- below, over the whole width: the lists
  const lists = [];
  if (c.plmns && c.plmns.length > 1) lists.push(["Networks", c.plmns.map((p) => `${escHtml(p.op)} <span class="dt-off">${escHtml(p.id)}${p.reserved ? " reserved for the operator" : ""}</span>`).join(", ")]);
  if (gsm) {
    if (c.arfcns && c.arfcns.length) lists.push(["Traffic ARFCN", cellArfcns(c.arfcns)]);
    if (c.neigh && c.neigh.length) lists.push(["Neighbour ARFCN", cellArfcns(c.neigh)]);
    if (c.si && c.si.length) lists.push(["SI received", escHtml(c.si.join(", "))]);
  }
  if (child) lists.push(["NB-IoT", `${(child.freq_hz / 1e6).toFixed(4)} MHz${child.ci != null ? `, eNB ${Math.floor(child.ci / 256)}` : ""}`]);
  if (nb && c.ci != null) {
    const same = [...cellList.values()].filter((x) => x !== c && x.tech === "NB-IoT" && x.ci != null && Math.floor(x.ci / 256) === Math.floor(c.ci / 256));
    if (same.length) lists.push(["Same station", same.map((x) => `${(x.freq_hz / 1e6).toFixed(4)} MHz ${escHtml(x.op || "")}, cell ${x.ci % 256}`).join("; ")]);
  }
  return `<div class="cd-head"><b class="cell-t cell-${c.tech.replace("-", "").toLowerCase()}">${c.tech}</b> <b>${f.toFixed(nb ? 4 : 1)} MHz</b>` +
    `<button class="key small" data-tune="${c.freq_hz}" title="Tune the VFO to this carrier">TUNE</button>` +
    '<button class="key small" data-mem title="Store this carrier as a memory: opens the form of a new channel, filled in">＋ MEM</button></div>' +
    `<table class="adsb-dt"><colgroup><col class="dt-ck"><col class="dt-cv"><col class="dt-ck"><col class="dt-cv"></colgroup>${rows.join("")}</table>` +
    (lists.length ? `<table class="adsb-dt cd-lists"><colgroup><col class="cd-k"><col></colgroup><tr><th colspan="2">LISTS</th></tr>` +
      `${lists.map(([k, t]) => `<tr><td class="dt-k" title="${escHtml(CELL_HELP[k] || "")}">${k}</td><td class="dt-v">${t}</td></tr>`).join("")}</table>` : "");
}

/** A memory of the cell; recalling it also switches CELLS on, without a sweep. */
function cellMemory(c) {
  const nb = [...cellList.values()].find((x) => x.tech === "NB-IoT" && x.op && cellHost(x) === c);
  const op = c.op || (nb ? nb.op : ""), mhz = (c.freq_hz / 1e6).toFixed(c.tech === "NB-IoT" ? 4 : 1);
  const note = [c.chan, c.band, c.mcc ? `${c.mcc}-${c.mnc}` : "", c.lac != null ? `LAC ${c.lac}` : c.tac != null ? `TAC ${c.tac}` : "",
    c.ci != null ? `cell ${c.ci}` : "", `${c.id_name} ${c.pci}`].filter(Boolean).join(", ");
  return { name: [c.tech, op, mhz].filter(Boolean).join(" "), groups: ["CELLS"], freq_hz: Math.round(c.freq_hz), mode: "WFM", bw: 200000,
    decoder: "cellscan", note };
}
/** ＋ MEM of the panel: the form of a new channel (MEMORIES) filled with the cell. */
function cellToMemory(c) {
  if (!c) return;
  const m = cellMemory(c);
  cellDetailClose();
  memOpenEditor(m);
}
/** ＋ ADD ALL: every cell of the table (the filter counts) as a memory, one per carrier (the strongest cell); carriers
 *  already stored are left out. */
let cellNote = "", cellNoteTimer = null;
function cellSay(t) {
  clearTimeout(cellNoteTimer);
  cellNote = t;
  cellscanState(cellInfo || {});
  cellNoteTimer = setTimeout(() => { cellNote = ""; cellscanState(cellInfo || {}); }, 6000);
}
async function cellAddAll() {
  const cur = await memApi("/api/memories", undefined, "GET");
  if (!cur.ok) { cellSay(cur.error); return; }
  const near = (a, b) => Math.abs(a.freq_hz - b.freq_hz) < 5000;       // the measured NB-IoT carrier moves by some Hz
  const take = [];
  let there = 0;
  for (const c of cellShown().sort((a, b) => (b.level_db ?? -99) - (a.level_db ?? -99))) {
    if (take.some((x) => near(x, c))) continue;
    if (cur.data.some((m) => m.decoder === "cellscan" && near(m, c))) { there++; continue; }
    take.push(c);
  }
  const old = there ? ` ${there} already stored.` : "";
  if (!take.length) { cellSay(`Nothing to add.${old}`); return; }
  if (!confirm(`Add ${take.length} cell${take.length > 1 ? "s" : ""} to MEMORIES, group CELLS?${old}`)) return;
  const r = await memApi("/api/memories/import_entries", { entries: take.sort((a, b) => a.freq_hz - b.freq_hz).map(cellMemory), groups: [] });
  cellSay(r.ok ? `${r.data.added.length} added to MEMORIES.` : r.error);
  if (r.ok) await memChanged();
}

function cellDetailDraw() {
  const c = cellSel && cellList.get(cellSel);
  cellBox.hidden = !c;
  if (!c) { cellSel = null; return; }
  const html = cellDetailHtml(c), inner = cellBox.lastElementChild;
  if (cellBox._html !== html) { inner.innerHTML = html; cellBox._html = html; }
}
/** Opens the panel of a cell next to the mouse, whole on the screen. */
function cellDetailOpen(key, x, y) {
  cellSel = key;
  cellDetailDraw();
  cellMark();
  if (!cellSel) return;
  cellBox.style.left = cellBox.style.top = "0px";
  const r = cellBox.getBoundingClientRect(), k = r.width / cellBox.offsetWidth || 1;      // k: a zoomed page
  cellBox.style.left = `${Math.max(4, Math.min(x + 14, window.innerWidth - r.width - 8)) / k}px`;
  cellBox.style.top = `${Math.max(4, Math.min(y + 14, window.innerHeight - r.height - 8)) / k}px`;
}
function cellDetailClose() {
  cellSel = null;
  cellBox.hidden = true;
  cellMark();
}
function cellMark() {
  for (const tr of $("cellscanRows").rows) tr.classList.toggle("sel", tr.dataset.k === cellSel);
}
cellBox.addEventListener("click", (e) => {
  if (e.target.closest(".adsb-detail-x")) { e.preventDefault(); cellDetailClose(); return; }
  const b = e.target.closest("[data-tune]");
  if (b) tune(Number(b.dataset.tune));
  else if (e.target.closest("[data-mem]")) cellToMemory(cellList.get(cellSel));
});
document.addEventListener("pointerdown", (e) => {
  if (cellSel && !cellBox.contains(e.target) && !(e.target.closest && e.target.closest("#cellscanRows tr"))) cellDetailClose();
}, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && cellSel) cellDetailClose(); });

/** The cells the filter leaves, by frequency. */
function cellShown() {
  const f = $("cellscanFilter").value.trim().toUpperCase();
  return [...cellList.values()].sort((a, b) => a.freq_hz - b.freq_hz).filter((c) =>
    !f || `${c.tech} ${c.chan} ${c.band} ${c.op || ""} ${c.mcc || ""}-${c.mnc || ""} ${(c.plmns || []).map((p) => `${p.op} ${p.id}`).join(" ")} ${c.lac ?? c.tac ?? ""} ${c.ci ?? ""} ${c.id_name} ${c.pci} ${(c.freq_hz / 1e6).toFixed(4)}`.toUpperCase().includes(f));
}

function cellRender() {
  cellTimer = null;
  const now = Date.now() / 1000, rows = cellShown();
  $("cellscanAddAll").disabled = !rows.length;
  $("cellscanRows").innerHTML = rows.map((c) => {
    const ppm = c.freq_off_hz != null ? c.freq_off_hz / c.freq_hz * 1e6 : null;
    const bw = c.bw_mhz ? `${c.bw_mhz} MHz` : c.tech === "LTE" ? "–" : c.tech === "GSM" ? "200 kHz" : "180 kHz";
    const bwTip = c.ports ? `${c.ports} antenna port${c.ports > 1 ? "s" : ""}, PHICH Ng ${c.phich}` : "";
    const chan = `${c.chan} · ${c.band}`;
    const det = cellDetails(c);
    return `<tr data-k="${escHtml(c.key)}" class="${now - c.last > cellStaleS ? "cell-stale" : ""}${c.key === cellSel ? " sel" : ""}">` +
      `<td><span class="cell-t cell-${c.tech.replace("-", "").toLowerCase()}">${escHtml(c.tech)}</span></td>` +
      `<td class="num fq">${(c.freq_hz / 1e6).toFixed(c.tech === "NB-IoT" ? 4 : 1)}</td>` +
      `<td title="${escHtml(chan)}">${escHtml(chan)}</td><td>${cellNet(c)}</td>` +
      `<td class="num">${c.lac ?? c.tac ?? "–"}</td><td class="num">${c.ci ?? "–"}</td>` +
      `<td class="num" title="${escHtml(c.id_name)}${c.ncc != null ? `: NCC ${c.ncc}, BCC ${c.bcc}` : ""}">${c.pci}</td>` +
      `<td class="num" title="${escHtml(bwTip)}">${bw}</td><td class="num">${c.level_db != null ? c.level_db.toFixed(0) : "–"}</td>` +
      `<td class="num">${ppm != null ? `${ppm > 0 ? "+" : ""}${ppm.toFixed(2)}` : "–"}</td>` +
      `<td>${escHtml(det)}</td>` +
      `<td class="utc">${new Date(c.last * 1000).toISOString().slice(11, 19)}</td></tr>`;
  }).join("");
  cellDetailDraw();
  $("cellscanEmpty").hidden = cellList.size > 0;
  const n = { GSM: 0, LTE: 0, "NB-IoT": 0 };
  for (const c of cellList.values()) n[c.tech]++;
  $("cellscanCount").textContent = cellList.size ? Object.entries(n).filter(([, v]) => v).map(([k, v]) => `${k} ${v}`).join(" · ") : "";
}

function cellscanAdd(c) {
  cellList.set(c.key, c);
  if (!cellTimer) cellTimer = setTimeout(cellRender, 250);
}

function cellscanReset() {
  cellList.clear();
  cellRender();
}

async function cellscanLoad(v) {
  try {
    const r = await fetch(v.base + "/api/cellscan").then((x) => x.json());
    if (v !== active) return;
    cellStaleS = r.stale_s || cellStaleS;
    const all = (r.bands || []).length > 1 ? '<button data-b="all" title="SWEEP of all the bands this VFO receives, one after another (it also runs when CELLS is switched on)">ALL</button>' : "";
    $("cellscanBands").innerHTML = all + (r.bands || []).map((b) =>
      `<button data-b="${escHtml(b.id)}" title="SWEEP ${escHtml(b.label)}: steps the VFO over the whole band and tunes it back">${escHtml(b.id)}</button>`).join("");
    $("cellscanSweep").hidden = !(r.bands || []).length;
    cellList = new Map((r.list || []).map((c) => [c.key, c]));
    cellRender();
    cellscanState(r);
  } catch { /* server unreachable */ }
}

async function cellscanPost(body) {
  const r = await fetch(active.base + "/api/cellscan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .then((x) => x.json()).catch(() => ({ error: "server unreachable" }));
  if (r.error) $("cellscanInfo").textContent = r.error;
}

$("cellscanOn").addEventListener("change", () => {
  if (!st) return;
  st.cellscan = $("cellscanOn").checked;
  send($("cellscanOn").dataset.mem ? { cellscan: st.cellscan, cellscan_sweep: false } : { cellscan: st.cellscan });
});
$("cellscanBands").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-b]");
  if (!b || !st || !active) return;
  if (!st.cellscan) {                                       // a band key switches the decoder on too
    st.cellscan = $("cellscanOn").checked = true;
    decOnlyThis("cellscan");
    renderDecTab();
    await fetch(active.base + "/api/set", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"cellscan": true}' }).catch(() => {});
  }
  cellscanPost({ sweep: b.dataset.b });
});
$("cellscanStop").addEventListener("click", () => active && cellscanPost({ sweep: null }));
$("cellscanFilter").addEventListener("input", cellRender);
$("cellscanAddAll").addEventListener("click", cellAddAll);
$("cellscanClear").addEventListener("click", () => {
  cellscanReset();
  if (active) fetch(active.base + "/api/cellscan", { method: "DELETE" }).catch(() => {});
});
$("cellscanRows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-k]");
  if (!tr) return;
  if (tr.dataset.k === cellSel) cellDetailClose();
  else cellDetailOpen(tr.dataset.k, e.clientX, e.clientY);
});
