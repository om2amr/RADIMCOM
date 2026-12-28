// SATELLITES › SUN NOISE › SUN SCAN: the rotor calibration in azimuth and elevation from the noise of the sky.
// The antenna sweeps without stopping: in azimuth across the Sun at three elevations and in elevation through the Sun,
// each way there and back, in about 4 minutes. Every noise reading is put at the position (azimuth and elevation) and
// the time of its moment; the server fits the whole picture at once (suncal.py: Sun, galaxy, ground, noise along the
// horizon), so the galaxy beside the Sun, the noise of the town, the lag and the turning of the Earth do not pull the result.
// Loaded after app.js: uses its SUN NOISE globals (snRun, snScan, snCollect, snCfg, snSaveCfg, snGoto, snRotor,
// snBodyNow, snFetch, snSay, snSleep, snGainProblem, snRenderButtons, snRenderRotor, ...).

var SN_FAST_BIN = 2.5;          // degrees: the bins of the charts (the server makes its own)
var SN_FAST_OVER = 7;           // the rotor is sent this far past each end: it stops within its 5° tolerance, past the end
var SN_FAST_POLL_MS = 100;      // the rotor position is read this often during a sweep
var SN_ROW_STEP = 30;           // degrees between the elevations of the azimuth sweeps
var SN_EL_TOP = 85;             // the elevation sweep ends here at the latest
var SN_FIT_MS = 90000;          // the fit takes a few seconds; a slow PC may need more
var SN_CAL_HZ = 144700000;      // the 144.7 key: between the beacons / FT8 and the repeaters

function snFastWrap(d) { return ((d + 540) % 360) - 180; }

/** The sweeps [{axis, hold (null = the Sun's azimuth), from, to (azimuths from the Sun, elevations true)}]. */
function snScanPlan(sunEl, span) {
  const rows = sunEl < 48 ? [Math.max(0, sunEl - SN_ROW_STEP), sunEl, sunEl + SN_ROW_STEP] : [sunEl - 50, sunEl - 25, sunEl];
  const top = Math.min(SN_EL_TOP, sunEl + 45), a = -span - SN_FAST_OVER, b = -a, plan = [];
  rows.forEach((el, k) => plan.push({ axis: "az", hold: el, from: k % 2 ? b : a, to: k % 2 ? a : b }));
  // the antenna is high now: down through the Sun, up again, then the rows back in the other direction
  plan.push({ axis: "el", from: top, to: 0 }, { axis: "el", from: 0, to: top });
  for (let k = rows.length - 1; k >= 0; k--) plan.push({ axis: "az", hold: rows[k], from: k % 2 ? a : b, to: k % 2 ? b : a });
  return plan;
}

/** One sweep to the true position az / el. -> {rot: [[ms, az, el]], met: [[ms, dB]]} */
async function snFastSweep(axis, az, el, run) {
  const tgt = [Math.round((((az % 360) + 360) % 360) * 10) / 10, Math.round(Math.max(0, el) * 10) / 10];
  const r = await snFetch(rotorBase() + "/api/rotor", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ goto: tgt, source: "sat" }) });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `HTTP ${r.status}`);
  const rot = [], met = [], t0 = performance.now();
  let last = null, still = 0, moved = false, n = 0;
  snCollect = (db) => { if (Number.isFinite(db)) met.push([performance.now(), db]); };
  try {
    for (;;) {
      await snSleep(SN_FAST_POLL_MS, run);
      if (snFreq() !== run.f || active !== run.vfo) throw new Error("the frequency or the VFO changed");
      const a = performance.now(), i = await snRotor(), b = performance.now();
      if (!i || i.az == null || i.el == null) continue;
      if (i.fault) throw new Error(`rotor: ${i.fault}`);
      rot.push([(a + b) / 2, i.az, i.el]);
      if (++n % 5 === 0) { rotorInfo = snRot = i; snRenderRotor(); }
      const step = last == null ? 0 : Math.abs(axis === "az" ? snFastWrap(i.az - last.az) : i.el - last.el);
      if (step > 0.3) moved = true;
      still = last != null && step < 0.2 ? still + 1 : 0;
      last = i;
      const left = Math.abs(axis === "az" ? snFastWrap(i.az - tgt[0]) : i.el - tgt[1]);
      if (left <= SN_ROT_TOL && still >= 5) break;                  // at the end and standing for 0.5 s
      if (still >= 60) {                                            // 6 s without a move: an end stop, 0° elevation
        if (!moved) throw new Error("the rotor does not move");
        break;
      }
      if (performance.now() - t0 > 90000) throw new Error("a sweep took over 90 s");
    }
  } finally { snCollect = null; }
  return { rot, met };
}

/** The noise readings of a sweep with the time and the rotor position of their moment -> {t, az, el, db} for the server. */
function snFastPlace(sw) {
  const out = { t: [], az: [], el: [], db: [] }, { rot, met } = sw, unix = Date.now() - performance.now();
  let j = 0;
  for (const [t, db] of met) {
    if (rot.length < 2 || t < rot[0][0] || t > rot[rot.length - 1][0]) continue;
    while (j < rot.length - 2 && rot[j + 1][0] < t) j++;
    const [ta, za, ea] = rot[j], [tb, zb, eb] = rot[j + 1], f = tb === ta ? 0 : (t - ta) / (tb - ta);
    out.t.push((unix + t) / 1000);
    out.az.push((za + snFastWrap(zb - za) * f + 360) % 360);
    out.el.push(ea + (eb - ea) * f);
    out.db.push(db);
  }
  return out;
}

/** A sweep for the chart before the fit is done: means in bins, against the Sun. */
function snFastChart(axis, hold, p, sun) {
  const bins = new Map();
  p.db.forEach((db, k) => {
    const x = axis === "az" ? snFastWrap(p.az[k] - sun.az) : p.el[k], key = Math.round(x / SN_FAST_BIN), b = bins.get(key) || { x: 0, db: 0, n: 0 };
    b.x += x; b.db += db; b.n++;
    bins.set(key, b);
  });
  const v = [...bins.values()].filter((b) => b.n > 1).sort((a, b) => a.x / a.n - b.x / b.n);
  return { axis, el: hold, x: v.map((b) => b.x / b.n), db: v.map((b) => b.db / b.n) };
}

/** 144.7: the receiver to a clean part of 2 m (the noise is read over the whole band around it). */
async function snTuneCal() {
  if (snRun) return;
  await ensureVfoFor(SN_CAL_HZ);
  if (!st) return;
  if (st.mode !== "FM") { st.mode = "FM"; renderControls(); }
  tune(SN_CAL_HZ);
  send({ mode: "FM", center_hz: SN_CAL_HZ });
  snLoad();
}

async function snFastStart() {
  if (snRun) return;
  const c = snSaveCfg(), bad = snGainProblem(), ant = st && antById(st.antenna);
  if (bad) { snSay(bad, true); return; }
  if (ant && !ant.rotor) { snSay(`the antenna of this VFO (${ant.name}) is not on the rotor: choose the VFO with the rotor antenna`, true); return; }
  if (antCovers(ant, snFreq()) === false) snSay(`${fmtMHz(snFreq(), 3)} MHz is outside the range of ${ant.name}: its beam may squint there, better use 144.7`, true);
  const run = { why: "", cycles: [], f: snFreq(), vfo: active, scan: true };
  run.abort = (why) => { run.why = why; if (run.onAbort) run.onAbort(); };
  snRun = run;
  snScan = { f: run.f, t: Date.now() / 1000, sweeps: [], res: null, err: "" };
  snRenderButtons();
  snRenderScan();
  try {
    const sun0 = await snBodyNow(c), info = await snRotor();
    if (!info || info.el == null) throw new Error("the rotor gives no elevation");
    const plan = snScanPlan(sun0.el, c.scan_span), data = [];
    for (let k = 0; k < plan.length; k++) {
      const s = plan[k], sun = await snBodyNow(c);
      const from = s.axis === "az" ? [sun.az + s.from, s.hold] : [sun.az, s.from], to = s.axis === "az" ? [sun.az + s.to, s.hold] : [sun.az, s.to];
      const name = `${s.axis.toUpperCase()} sweep ${k + 1}/${plan.length}${s.axis === "az" ? ` at EL ${s.hold.toFixed(0)}°` : ""}`;
      snSay(`${name}: to the start`);
      await snGoto(from[0], from[1], run);
      snSay(name);
      const p = snFastPlace(await snFastSweep(s.axis, to[0], to[1], run));
      if (snGainProblem()) throw new Error(snGainProblem());
      if (p.db.length < 30) throw new Error("too few noise readings in a sweep: is the active VFO running?");
      data.push({ axis: s.axis, dir: Math.sign(s.to - s.from), ...p });
      snScan.sweeps.push(snFastChart(s.axis, s.hold, p, sun));
      snRenderScan();
    }
    snSay("working out the beam, the Sun and the galaxy…");
    const r = await snFetch(rotorBase() + "/api/sunnoise/calibrate", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ f: run.f, sfu: c.sfu || null, width: c.beam || null, now: Date.now() / 1000, sweeps: data }) }, SN_FIT_MS);
    const res = await r.json();
    if (!r.ok) throw new Error(res.error || `HTTP ${r.status}`);
    snScan.res = res;
    if (res.sweeps) snScan.sweeps = res.sweeps;
    const ri = await snRotor() || {};
    snScan.cal = ri.az_cal || null;
    snScan.elOff = ri.el_off != null ? ri.el_off : null;
    snSay(res.ok ? `scan done: AZ ${snDeg(res.az)} ± ${res.az_sigma}°, EL ${snDeg(res.el)} ± ${res.el_sigma}°, beam ${res.width}°, lag ${res.lag_s} s`
      : `scan done, not usable: ${res.why}`, !res.ok);
  } catch (e) {
    snScan.err = e.message;
    snSay(`scan ended: ${e.message}`, true);
    if (run.why === "stopped") rotorPost({ stop: true });
  } finally {
    snRun = null;
    snCollect = null;
    snRenderButtons();
    snRenderScan();
  }
}

function snDeg(v) { return `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}°`; }

/** What APPLY would write: only an axis whose error is over twice its uncertainty. null = nothing. */
function snScanFix() {
  const r = snScan && snScan.res;
  if (!r || !r.ok || snRun) return null;
  const cal = snScan.cal, off = snScan.elOff, r1 = (v) => Math.round(v * 10) / 10, fix = {};
  if (cal && Math.abs(r.az) > 2 * r.az_sigma) fix.az_cal = [r1(cal[0] - r.az), r1(cal[1] - r.az)];
  if (off != null && Math.abs(r.el) > 2 * r.el_sigma) fix.el_off = r1(off - r.el);
  return fix.az_cal || fix.el_off != null ? fix : null;
}

/** One chart: the readings of its sweeps (dots) and the fit (lines), one colour for each elevation. */
function snScanChart(axis, W, H) {
  const sw = snScan.sweeps.filter((s) => s.axis === axis), all = snScan.sweeps.flatMap((s) => s.db);
  if (!sw.length) return "";
  const lo = Math.min(...all), hi = Math.max(lo + 0.5, ...all), xs = sw.flatMap((s) => s.x), L = 30, B = 16;
  const x0 = Math.min(...xs) - 2, x1 = Math.max(...xs) + 2;
  const X = (x) => (L + (x - x0) / (x1 - x0) * (W - L - 4)).toFixed(1), Y = (db) => (4 + (1 - (db - lo) / (hi - lo)) * (H - B - 8)).toFixed(1);
  const step = x1 - x0 > 90 && W < 420 ? 20 : 10, tk = [];
  for (let t = Math.ceil(x0 / step) * step; t <= x1; t += step) tk.push(t);
  const grid = tk.map((t) => `<line class="sn-grid" x1="${X(t)}" x2="${X(t)}" y1="4" y2="${H - B}"/><text x="${X(t)}" y="${H - 4}" text-anchor="middle">${axis === "az" && t > 0 ? "+" : ""}${t}°</text>`).join("");
  const els = snScanRows();
  const cls = (s) => (axis === "el" ? "sn-r1" : `sn-r${els.findIndex((e) => Math.abs(e - s.el) < 10)}`);
  const marks = sw.map((s) => s.x.map((x, k) => `<circle class="${cls(s)}" cx="${X(x)}" cy="${Y(s.db[k])}" r="1.8"/>`).join("") +
    (s.fit ? `<polyline class="sn-line ${cls(s)}" points="${s.x.map((x, k) => `${X(x)},${Y(s.fit[k])}`).join(" ")}"/>` : "")).join("");
  const sun = axis === "az" ? 0 : snScan.res && snScan.res.sun_el != null ? snScan.res.sun_el : snInfo && snInfo.sun.el;
  const sunL = sun != null && sun > x0 && sun < x1 ? `<line class="sn-peak" x1="${X(sun)}" x2="${X(sun)}" y1="4" y2="${H - B}"/>` : "";
  return `<svg class="sn-chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}"><text x="2" y="12">+${(hi - lo).toFixed(1)}</text><text x="2" y="${H - B}">0 dB</text>${grid}${sunL}${marks}</svg>`;
}
/** The elevations of the azimuth sweeps, low to high. */
function snScanRows() {
  const out = [];
  for (const s of snScan.sweeps) if (s.axis === "az" && !out.some((e) => Math.abs(e - s.el) < 10)) out.push(s.el);
  return out.sort((a, b) => a - b);
}

function snRenderScan() {
  const box = document.getElementById("snScanR");
  if (!box) return;
  $("snScanB").classList.toggle("lit", !!snScan);
  if (!snScan) {     // the block stays in place, ready for the result
    box.innerHTML = `<span class="v">no scan yet</span><small>SCAN sweeps the antenna across the Sun in azimuth and elevation, about 4 minutes:
      the errors of the rotor calibration, with charts and APPLY.</small>`;
    return;
  }
  // the charts are as wide as the block, drawn in real pixels; again when the block changes its width
  if (!box._ro) {
    box._ro = new ResizeObserver(() => { if (box.clientWidth !== box._w) { box._w = box.clientWidth; requestAnimationFrame(snRenderScan); } });
    box._ro.observe(box);
  }
  const W = Math.max(220, box.clientWidth - 14), r = snScan.res;
  const H = box.clientHeight && box.clientHeight < 330 ? 52 : 92;       // the wide layout: both charts in the height of the rotor block
  const val = (name, v, s) => `<span>${name} <b>${snDeg(v)}</b> <i>± ${s.toFixed(1)}°</i></span>`;
  let head = "", fix = null;
  if (snRun && snRun.scan) head = `<span class="v">${r ? "" : "scanning…"}</span>`;
  else if (snScan.err) head = `<span class="warn">${escHtml(snScan.err)}</span>`;
  if (r && r.az != null) head = `<div class="sn-big">${val("AZ", r.az, r.az_sigma)}${val("EL", r.el, r.el_sigma)}</div>`;
  if (r && !r.ok) head += `<small class="warn">not usable: ${escHtml(r.why)}</small>`;
  if (r && r.ok) {
    fix = snScanFix();
    head += `<small title="The fit follows the readings within ± ${r.rms_db.toFixed(2)} dB">+ = reads too high · beam ${r.width}° · lag ${r.lag_s} s</small>`;
    if (fix) {
      const f1 = (v) => v.toFixed(1), t = [];
      if (fix.az_cal) t.push(`AZ calibration ${snScan.cal.map(f1).join(" / ")} → ${fix.az_cal.map(f1).join(" / ")}`);
      if (fix.el_off != null) t.push(`EL offset ${f1(snScan.elOff)} → ${f1(fix.el_off)}`);
      head += `<div class="sn-apply"><button class="key small" id="snApply">APPLY TO ROTOR CALIBRATION</button><small>${t.join(" · ")}</small></div>`;
    } else if (snScan.applied) head += "<small>applied: scan again to check it</small>";
    else if (!snRun) head += "<small>within the uncertainty: no correction needed</small>";
  }
  const rows = snScanRows();
  const legend = "at EL " + rows.map((e, k) => `<i class="sn-r${k}">● ${e.toFixed(0)}°</i>`).join(" ");
  const az = snScanChart("az", W, H), el = snScanChart("el", W, H);
  box.innerHTML = head + (az ? `<div class="sn-scan-ax"><b>AZIMUTH <small>${legend}</small></b>${az}</div>` : "") +
    (el ? `<div class="sn-scan-ax"><b>ELEVATION</b>${el}</div>` : "") +
    `<small>${fmtMHz(snScan.f, 3)} MHz · ${new Date(snScan.t * 1000).toLocaleString()}</small>`;
  if (fix) $("snApply").addEventListener("click", snScanApply);
}

/** Writes the correction into the rotor calibration (the AZ scale stays), after a confirmation. */
async function snScanApply() {
  const fix = snScanFix(), r = snScan && snScan.res;
  if (!fix) return;
  const f1 = (v) => v.toFixed(1), t = [];
  if (fix.az_cal) t.push(`AZ calibration (true azimuth at K3NG 0 / 450): ${snScan.cal.map(f1).join(" / ")} → ${fix.az_cal.map(f1).join(" / ")}`);
  if (fix.el_off != null) t.push(`EL offset (true elevation = K3NG elevation + offset): ${f1(snScan.elOff)} → ${f1(fix.el_off)}`);
  if (!confirm(`Correct the rotor calibration?\n\n${t.join("\n")}\n\nMeasured: AZ ${snDeg(r.az)} ± ${r.az_sigma}°, EL ${snDeg(r.el)} ± ${r.el_sigma}°.\n` +
    "The old values stay in the SUN NOISE log; RCTRL › SETTINGS shows and edits the calibration.")) return;
  for (const x of t) snSay(x);
  await rotorPost(fix);
  snScan.cal = snScan.elOff = null;          // applied: the button goes, a new scan checks it
  snScan.applied = true;
  snRot = await snRotor() || snRot;
  snRenderRotor();
  snRenderScan();
}

snRenderScan();       // the page may have been drawn before this file was loaded
