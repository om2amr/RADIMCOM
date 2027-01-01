// ---------- SETTINGS › FT-897 (rigfollow.py): the Yaesu FT-897 follows the frequency and mode of a VFO over CAT ----------
// Loaded after app.js and uses its globals ($, vbase, bodyTab, escHtml). app.js calls rigSetStart when the page opens.
// One setting for the whole station (data\rig.json); any VFO answers /api/rig, the state comes from the VFO holding the port.

var rigTimer = null;               // page poll while the page is open
var rigFilled = false;             // the inputs were filled from the server (not again while the page is open)
var rigCfg = null;                 // the settings as saved (Max ALC of TX LEVEL is saved with them, static/txlevel.js)
var rigPttSaved = "off";           // PTT as saved: switching it on from OFF asks for the transmitting notice

async function rigApi(path, body) {
  const r = await fetch(vbase + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
  return d;
}

function rigPanelOpen() {
  const p = document.querySelector('[data-set-panel="rig"]');
  return bodyTab === "set" && p && !p.hidden && !document.hidden;
}

function rigSetStart() {
  rigFilled = false;
  if (typeof ft8TxSetLoad === "function") ft8TxSetLoad();   // FT8, its level and the sound card (static/ft8tx.js)
  if (typeof huntSetLoad === "function") huntSetLoad();     // HUNT priority block (static/ft8huntset.js)
  if (typeof micTxSetLoad === "function") micTxSetLoad();   // MIC TX block (static/mictx.js)
  if (typeof bwTestLoad === "function") bwTestLoad();       // BW TEST block (static/bwtest.js)
  if (typeof micChkLoad === "function") micChkLoad();       // MIC CHECK block (static/miccheck.js)
  rigLoad(true);
  if (!rigTimer) rigTimer = setInterval(() => { if (rigPanelOpen()) rigLoad(false); else { clearInterval(rigTimer); rigTimer = null; } }, 1000);
}

async function rigLoad(ports) {
  try {
    rigRender(await rigApi(ports ? "/api/rig?ports=1" : "/api/rig"));
  } catch (e) { rigSetText("rigSt", e.message, true); }
}

function rigSetText(id, text, err) {
  const el = $(id);
  el.textContent = text;
  el.title = text;
  el.classList.toggle("err", !!err);
}

/** 14074000 -> "14.074 000 MHz" (10 Hz steps of the radio). */
function rigMHz(hz) {
  if (hz == null) return "—";
  const s = (hz / 1e6).toFixed(6);
  const [i, f] = s.split(".");
  return `${i}.${f.slice(0, 3)} ${f.slice(3)} MHz`;
}

function rigOptions(sel, list, value) {
  sel.innerHTML = list.map(([v, t]) => `<option value="${escHtml(v)}">${escHtml(t)}</option>`).join("");
  sel.value = value;
}

function rigRender(d) {
  const c = d.cfg || {};
  if (d.cfg) rigCfg = d.cfg;
  rigPttSaved = c.ptt || "off";
  if (!rigFilled && d.ports) {
    rigFilled = true;
    rigOptions($("rigVfo"), [["", "OFF"], ...(d.vfos || []).map((n) => [n, `VFO ${n}`])], c.vfo || "");
    // "Silicon Labs CP210x USB to UART Bridge (COM5)" -> "COM5 · CP210x": the chip, not the whole driver name
    const chip = (s) => (s || "").replace(/\s*\(COM\d+\)\s*$/, "").replace(/^Silicon Labs\s+/, "").replace(/\s+USB to UART Bridge.*$/, "")
      .replace(/^USB Serial Port$/, "USB serial");
    const ports = d.ports.map((p) => [p.device, chip(p.description) ? `${p.device} · ${chip(p.description)}` : p.device]);
    if (c.port && !ports.some((p) => p[0] === c.port)) ports.unshift([c.port, `${c.port} · not found`]);
    rigOptions($("rigPort"), [["", "—"], ...ports], c.port || "");
    $("rigBaud").value = String(c.baud || 0);
    $("rigDig").value = c.dig || "auto";
    $("rigPtt").value = c.ptt || "off";
    $("rigMeter").value = c.meter || "pwr";
    $("rigAlcMax").value = c.alc_max ?? 3;
    $("rigTuneDrive").checked = c.tune_drive !== false;
    $("rigPpm").value = c.ppm || 0;
    $("rigRpt2").checked = c.rpt_2m !== false;
    $("rigRpt2Khz").value = c.rpt_2m_khz ?? -600;
    $("rigRpt70").checked = c.rpt_70 !== false;
    $("rigRpt70Khz").value = c.rpt_70_khz ?? -7600;
  }
  const st = { off: "OFF", connecting: "CONNECTING", connected: `ON · ${d.baud} Bd`, error: "ERROR",
    elsewhere: `VFO ${c.vfo}` }[d.status] || d.status;
  rigSetText("rigSt", d.status === "error" && d.error ? `${st}: ${d.error}` : st, d.status === "error");
  const cat = $("rigCatB");
  cat.classList.toggle("lit", d.status === "connected");
  cat.classList.toggle("warn", d.status === "connecting");
  cat.classList.toggle("bad", d.status === "error");
  const r = d.radio || {};
  const on = d.status === "connected" && r.hz != null, tx = !!d.tx;
  $("rigRadioB").classList.toggle("lit", on && !tx);
  $("rigRadioB").classList.toggle("bad", tx);
  rigSetText("rigRadioSt", tx ? "TX" : on ? (r.squelch_open ? "SQL OPEN" : "SQL CLOSED")
    : d.tx_reason ? `TX ended: ${d.tx_reason}` : "");
  $("rigHz").textContent = on ? rigMHz(r.hz) : "—";
  $("rigMode").textContent = on ? r.mode : "—";
  // S-meter in RX; while transmitting the radio's PO meter (0-15) and its HIGH SWR flag
  $("rigS").textContent = !on ? "—" : r.tx ? `PO ${r.po}${r.high_swr ? " · HIGH SWR" : ""}`
    : r.s_meter == null ? "—" : r.s_meter <= 9 ? `S${r.s_meter}` : `S9+${(r.s_meter - 9) * 10} dB`;
  $("rigS").classList.toggle("err", !!(r.tx && r.high_swr));
  const sent = d.sent_hz != null ? `${rigMHz(d.sent_hz)} ${d.sent_mode || ""}` : "—";
  rigSetText("rigSent", d.skipped ? `${sent} · ${d.skipped}` : sent, !!d.skipped);
}

$("rigSave").addEventListener("click", async () => {
  const msg = $("rigMsg");
  const ptt = $("rigPtt").value;
  // switching PTT on: the same transmitting notice as Enable TX of the LimeSDR (the server checks it was accepted)
  const txAck = ptt !== "off" && (rigPttSaved !== "off" || confirm(TX_ACK_TEXT));
  if (ptt !== "off" && !txAck) { $("rigPtt").value = "off"; msg.textContent = "PTT left OFF"; setTimeout(() => { msg.textContent = ""; }, 3000); return; }
  try {
    await rigApi("/api/rig", { vfo: $("rigVfo").value, port: $("rigPort").value, baud: Number($("rigBaud").value), dig: $("rigDig").value,
      ptt, tx_ack: txAck, meter: $("rigMeter").value, alc_max: (rigCfg && rigCfg.alc_max) ?? 3, tune_drive: !rigCfg || rigCfg.tune_drive !== false, ppm: Number($("rigPpm").value) || 0,
      rpt_2m: $("rigRpt2").checked, rpt_2m_khz: Number($("rigRpt2Khz").value), rpt_70: $("rigRpt70").checked,
      rpt_70_khz: Number($("rigRpt70Khz").value) });
    msg.textContent = "Saved";
    rigLoad(false);
  } catch (e) { msg.textContent = `Not saved: ${e.message}`; }
  setTimeout(() => { msg.textContent = ""; }, 3000);
});
