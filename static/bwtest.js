// ---------- SETTINGS › FT-897 › BW TEST (bwtest.py): the radio's TX passband for the DATA audio, measured on the air ----------
// Loaded after app.js / rig.js and uses their globals ($, vbase, fitCanvas, rigApi, rigPanelOpen, rigMHz). rig.js calls
// bwTestLoad() when SETTINGS › FT-897 opens; the block is polled while it is open (fast while a test runs).

var bwTestTimer = null;
var bwTestLast = null;              // the last status

async function bwTestLoad() {
  try {
    bwTestRender(await rigApi("/api/bwtest"));
  } catch (e) { bwTestMsg(e.message, true); }
  const running = bwTestLast && !["idle", "done", "error"].includes(bwTestLast.state);
  clearTimeout(bwTestTimer);
  if (rigPanelOpen()) bwTestTimer = setTimeout(bwTestLoad, running ? 400 : 3000);
}

function bwTestMsg(text, err) {
  const el = $("bwTestMsg");
  el.textContent = text || "";
  el.title = text || "";
  el.classList.toggle("err", !!err);
}

function bwTestRender(d) {
  bwTestLast = d;
  const sel = $("bwTestRx"), vfos = d.vfos || [];
  if (sel.options.length !== vfos.length) {
    const keep = sel.value || (d.result && d.result.rx) || d.vfo;
    sel.innerHTML = vfos.map((v) => `<option value="${v}">VFO ${v}</option>`).join("");
    sel.value = vfos.includes(keep) ? keep : d.vfo;
  }
  const running = !["idle", "done", "error"].includes(d.state);
  $("bwTestRun").disabled = running || !d.here;
  $("bwTestStop").disabled = !running;
  const st = $("bwTestSt");
  st.textContent = running ? d.state.toUpperCase() : !d.here ? "not this VFO" : d.state === "error" ? "ERROR" : "";
  st.title = !d.here ? "Select the VFO the FT-897 follows to run the test" : st.textContent;
  st.classList.toggle("err", d.state === "error");
  bwTestMsg(d.msg, d.state === "error");
  const r = d.result;
  const set = (id, text) => { $(id).textContent = text; $(id).title = text; };
  set("bwTestWhen", r ? `${r.time} · VFO ${r.rx} · ${rigMHz(r.hz)}` : "never (defaults)");
  if (r && r.clip_tx != null) $("bwTestWhen").title += ` · the receiver clipped ${r.clip_tx} ppm during the sweep (${r.clip_before} ppm before) · the sweep ${r.snr_db} dB over the floor`;
  set("bwTestBand", r ? `${r.lo}–${r.hi} Hz (DATA audio)` : "—");
  set("bwTestShift", `${d.lsb_shift} Hz`);
  set("bwTestFt8", `${d.ft8_tx[0]}–${d.ft8_tx[1]} Hz · auto ${d.ft8_auto[0]}–${d.ft8_auto[1]} Hz`);
  bwTestDraw(r);
}

/** The curve 0–3.3 kHz, 0 to −20 dB; the −3 dB line; outside the passband darkened. */
function bwTestDraw(r) {
  const [ctx, w, h] = fitCanvas($("bwTestCanvas"));
  ctx.clearRect(0, 0, w, h);
  const F = 3300, DB = 20, x = (f) => f / F * w, y = (db) => Math.min(h - 1, -db / DB * (h - 12) + 2);
  ctx.font = "10px system-ui, sans-serif";
  ctx.fillStyle = "rgba(160, 180, 190, .5)";
  ctx.fillText("0", 2, h - 1);
  for (let f = 500; f < F; f += 500) {
    ctx.fillRect(Math.round(x(f)), 0, 1, h - 10);
    ctx.fillText(`${f / 1000}k`, x(f) - 6, h - 1);
  }
  ctx.strokeStyle = "rgba(255, 176, 0, .6)";
  ctx.setLineDash([3, 3]);
  ctx.beginPath(); ctx.moveTo(0, y(-3)); ctx.lineTo(w, y(-3)); ctx.stroke();
  ctx.setLineDash([]);
  if (!r || !r.curve || !r.curve.length) {
    ctx.fillStyle = "rgba(200, 210, 220, .7)";
    ctx.fillText("no measurement yet: RUN", 8, 14);
    return;
  }
  ctx.fillStyle = "rgba(0, 0, 0, .45)";
  ctx.fillRect(0, 0, x(r.lo), h - 10);
  ctx.fillRect(x(r.hi), 0, w - x(r.hi), h - 10);
  ctx.strokeStyle = "#4fd1ff";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  r.curve.forEach(([f, db], i) => (i ? ctx.lineTo(x(f), y(db)) : ctx.moveTo(x(f), y(db))));
  ctx.stroke();
}

$("bwTestRun").addEventListener("click", async () => {
  const rx = $("bwTestRx").value;
  if (!confirm("BW TEST transmits a sweep for ~4 s on the frequency of the VFO the radio follows.\n\n" +
               "1. A free frequency.\n2. A dummy load on the radio and low power set on it.\n\nTransmit now?")) return;
  try {
    bwTestRender(await rigApi("/api/bwtest", { cmd: "run", rx }));
  } catch (e) { bwTestMsg(e.message, true); }
  bwTestLoad();
});
$("bwTestStop").addEventListener("click", async () => {
  try { bwTestRender(await rigApi("/api/bwtest", { cmd: "stop" })); } catch (e) { bwTestMsg(e.message, true); }
});
