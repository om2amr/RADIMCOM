// ---------- FREEDV tab: the stations of FreeDV Reporter (https://qso.freedv.org) and our own one there (key QRV) ----------
// Server side: freedvrep.py. Loaded after freedv.js. Asks every 2 s only while the FREEDV tab is shown; without a page asking
// and with QRV off the server is not connected. The list comes only when it has changed (rev).
var fdvRep = { rev: -1, rows: [], html: "", timer: 0, d: null };

const FDV_BANDS = [[1.8, 2], [3.5, 4], [5.25, 5.45], [7, 7.3], [10.1, 10.15], [14, 14.35], [18.068, 18.168], [21, 21.45], [24.89, 24.99], [28, 29.7], [50, 54], [144, 148], [430, 440]];
const fdvBand = (hz) => FDV_BANDS.findIndex(([a, b]) => hz >= a * 1e6 && hz <= b * 1e6);
const fdvAgo = (t) => { const s = Math.max(0, Date.now() / 1000 - t); return s < 60 ? "now" : s < 3600 ? `${Math.floor(s / 60)} min` : s < 86400 ? `${Math.floor(s / 3600)} h` : `${Math.floor(s / 86400)} d`; };
/** The dial of this VFO for a station's one: V1 in LSB has the same signal 3 kHz higher, the VFO goes in USB. */
const fdvDial = (r) => (r.sb === "LSB" ? r.freq - 3000 : r.freq);
const fdvVer = (m) => (/^RADEV\d$/.test(m) ? m.slice(4) : m);

function fdvRepRender() {
  const d = fdvRep.d;
  if (!d) return;
  $("fdvQrv").classList.toggle("on", d.qrv);
  $("fdvQrv").title = "QRV: this station is in the public list of qso.freedv.org (callsign, first 4 characters of the locator, frequency, transmitting, stations heard) while the VFO is in FREEDV" + (d.why ? `\nNot now: ${d.why}` : "");
  const msg = $("fdvMsg");
  if (document.activeElement !== msg) msg.value = d.msg;
  const band = recall("fdvRepBand") !== "0", mine = st ? fdvBand(st.tune_hz) : -1;
  $("fdvRepBand").classList.toggle("on", band);
  const all = fdvRep.rows.filter((r) => !r.own && r.freq);
  const rows = band && mine >= 0 ? all.filter((r) => fdvBand(r.freq) === mine) : all;
  const heard = fdvRep.rows.filter((r) => r.me);
  const bad = d.qrv && d.why ? d.why : d.error;
  const info = bad ? [`QRV: ${bad}`, "bad"].map((x, i) => (i || d.qrv ? x : bad)) : d.state !== "connected" ? [d.state === "off" ? "off" : "connecting…", ""]
    : heard.length ? [`${heard.length} hear${heard.length > 1 ? "" : "s"} you`, "lit"] : [d.reporting ? "you are in the list" : "only watching", d.reporting ? "lit" : ""];
  const el = $("fdvRepInfo");
  el.textContent = info[0];
  el.className = `fdv-rep-info ${info[1]}`;
  el.title = heard.length && !bad ? heard.map((r) => `${r.call}  ${r.h_snr} dB${r.km != null ? `  ${r.km} km` : ""}`).join("\n") : info[0];
  $("fdvRepN").textContent = d.state === "connected" ? `${rows.length} / ${all.length}` : "";
  const q = d.qsy;
  $("fdvQsy").hidden = !q;
  if (q) {
    $("fdvQsy").dataset.f = fdvDial({ freq: q.freq, sb: q.sb });
    $("fdvQsy").textContent = `${q.call} asks you to ${fmtMHz(q.freq, 4)} ${q.sb}${q.msg ? `: ${q.msg}` : ""}`;
    $("fdvQsy").title = `${$("fdvQsy").textContent}\nClick: tune there`;
  }
  // who hears us first, then by frequency and callsign: the rows stay where they are
  rows.sort((a, b) => b.me - a.me || a.freq - b.freq || (a.call < b.call ? -1 : 1));
  const html = rows.map((r) => {
    const e = escHtml, st2 = r.tx ? "TX" : r.rx_only ? "RX only" : "RX";
    const h = r.h ? `${r.h} ${r.h_snr ?? ""}` : "";
    return `<tr class="${r.me ? "me" : ""}${r.tx ? " tx" : ""}" data-f="${fdvDial(r)}">` +
      `<td title="${e(r.call)} · ${e(r.ver)}"><b>${e(r.call)}</b></td>` +
      `<td title="${e(r.loc)}${r.km != null ? ` · ${r.km} km` : ""}">${r.km != null ? r.km : "–"}</td>` +
      `<td class="dsd-f" title="Tune here${r.sb === "LSB" ? ` (V1 LSB: the VFO goes to ${fmtMHz(r.freq - 3000, 4)}, the same signal)` : ""}">${fmtMHz(r.freq, 4)}</td>` +
      `<td title="${e(r.mode)}">${e(fdvVer(r.mode) || "–")}</td>` +
      `<td title="${r.last_tx ? `Last transmission ${fdvAgo(r.last_tx)}` : "No transmission yet"}">${st2}</td>` +
      `<td title="${r.h ? `${e(r.call)} received ${e(r.h)}, SNR ${r.h_snr ?? "?"} dB, ${fdvAgo(r.h_t)}` : "Nothing decoded on this frequency"}">${r.h ? `${e(h)} dB` : "–"}</td>` +
      `<td title="${e(r.msg)}">${e(r.msg)}</td></tr>`;
  }).join("");
  if (html !== fdvRep.html) { fdvRep.html = html; $("fdvRepRows").innerHTML = html; }
  $("fdvRepEmpty").hidden = rows.length > 0;
  $("fdvRepEmpty").textContent = d.state !== "connected" ? (d.error || "Connecting to qso.freedv.org…") : all.length ? "No station on this band. BAND off: all bands." : "No stations.";
}

function fdvRepTake(d) {
  if (d.stations) { fdvRep.rows = d.stations; fdvRep.rev = d.rev; }
  fdvRep.d = d;
  fdvRepRender();
}

async function fdvRepPoll() {
  clearTimeout(fdvRep.timer);
  if ($("freedvPane").hidden || document.hidden) { fdvRep.timer = 0; return; }
  const base = vbase;
  if (st && st.mode === "FREEDV") {
    try {
      const d = await micApi(base, `/api/freedv/reporter?rev=${fdvRep.rev}`);
      if (base === vbase) fdvRepTake(d);
    } catch { /* an older receiver, or none */ }
  }
  clearTimeout(fdvRep.timer);
  fdvRep.timer = setTimeout(fdvRepPoll, 2000);
}
new MutationObserver(fdvRepPoll).observe($("freedvPane"), { attributes: true, attributeFilter: ["hidden"] });
document.addEventListener("visibilitychange", fdvRepPoll);

/** Another VFO: its own connection and list. */
function fdvRepReset() {
  Object.assign(fdvRep, { rev: -1, rows: [], html: "", d: null });
  $("fdvRepRows").innerHTML = "";
  $("fdvRepInfo").textContent = $("fdvRepN").textContent = "";
  $("fdvQrv").classList.remove("on");
  $("fdvQsy").hidden = true;
  fdvRepPoll();
}

async function fdvRepSend(body) {
  try { fdvRepTake(await micApi(vbase, "/api/freedv/reporter", body)); } catch (e) { adError(e.message); }
}
$("fdvQrv").addEventListener("click", () => fdvRepSend({ qrv: !(fdvRep.d && fdvRep.d.qrv) }));
$("fdvMsg").addEventListener("change", () => fdvRepSend({ message: $("fdvMsg").value }));
$("fdvMsg").addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });
$("fdvRepBand").addEventListener("click", () => { store("fdvRepBand", recall("fdvRepBand") === "0" ? "1" : "0"); fdvRepRender(); });
async function fdvRepTune(hz) {
  if (!hz || !st) return;
  const v = active;
  await ensureVfoFor(hz);
  if (!st) return;
  tune(hz);
  if (v !== active) { st.mode = "FREEDV"; renderControls(); send({ mode: "FREEDV" }); }
}
$("fdvRepRows").addEventListener("click", (e) => {
  const td = e.target.closest("td.dsd-f");
  if (td) fdvRepTune(Number(td.parentElement.dataset.f));
});
$("fdvQsy").addEventListener("click", () => fdvRepTune(Number($("fdvQsy").dataset.f)));
fdvRepPoll();
