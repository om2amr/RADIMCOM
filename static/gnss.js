// ---------- DECODERS › UTILITY › GPS (gnss.py + pocket_trk of PocketSDR: position, time, satellites) ----------
// Loaded after app.js and uses its globals ($, st, active, send, escHtml); app.js calls gnssStatus / gnssState /
// gnssReset / gnssLoad from its state, events and VFO switch. Blocks in the STATION style (.sdg-b), sized in advance:
// FIX, TIME, RECEIVER, the SKY plot and the SATELLITES table. Costs nothing while the page is not shown but the
// redraw of a 1 s event.

var gnssInfo = null;
var gnssAt = 0;                  // performance.now() of the last state (the UTC clock runs on from it)
var gnssTimer = null;

function gnssStatus(s) {
  if (s) $("gnssOn").checked = !!s.gnss;
}

const GNSS_PHASE = { off: "off", waiting: "waiting for the samples", "not on L1": "VFO not on 1575.42 MHz: switch ON again to tune it",
  starting: "starting the receiver", searching: "searching for satellites", tracking: "tracking, no fix yet", fix: "FIX", error: "error" };

function gnssState(i) {
  if (!i) return;
  gnssInfo = i;
  gnssAt = performance.now();
  gnssRender();
}

const gnssDeg = (v, p, n) => `${Math.abs(v).toFixed(6)}° ${v >= 0 ? p : n}`;
const gnssTime = (s) => new Date(s * 1000).toISOString().slice(11, 19);

function gnssRender() {
  const i = gnssInfo || { enabled: false, phase: "off", sats: [] };
  const fix = i.fix, on = i.enabled, ok = fix && fix.age < 10;
  const blk = (id, cls) => {   // only the state classes change: gnss-sky / gnss-sats place the block in the grid
    const b = $(id);
    for (const c of ["off", "lit", "warn", "bad"]) b.classList.toggle(c, c === cls);
    return b;
  };
  // FIX
  blk("gnssFix", !on ? "off" : ok ? "lit" : fix ? "warn" : "");
  $("gnssLat").textContent = fix ? gnssDeg(fix.lat, "N", "S") : "–";
  $("gnssLon").textContent = fix ? gnssDeg(fix.lon, "E", "W") : "–";
  $("gnssLoc").textContent = fix ? `${fix.loc} · ${Math.round(fix.h)} m` : "–";
  const acc = fix ? Math.round(Math.hypot(fix.sd_e, fix.sd_n)) : null;
  $("gnssAcc").textContent = fix ? `${fix.ns} sats · ±${acc} m${ok ? "" : ` · ${fix.age} s old`}` : "–";
  $("gnssAcc").title = fix ? `Standard deviation east ${fix.sd_e} m, north ${fix.sd_n} m, up ${fix.sd_u} m` : "";
  // TIME
  blk("gnssTimeB", !on ? "off" : ok ? "lit" : "");
  gnssClock();
  const off = i.pc_off;
  $("gnssPc").textContent = off == null ? "–" : `PC ${off >= 0 ? "+" : "−"}${Math.abs(off).toFixed(2)} s`;
  $("gnssPc").className = off != null && Math.abs(off) > 0.5 ? "v err" : "v";
  $("gnssSync").disabled = gnssSyncBusy || !ok || off == null;
  const ls = i.last_sync;
  $("gnssSyncInfo").textContent = gnssSyncBusy ? "setting…" : ls ? (ls.error ? "not set" : `set ${gnssTime(ls.t)}`) : "";
  $("gnssSyncInfo").title = ls ? (ls.error || `Moved by ${(-ls.off).toFixed(3)} s at ${gnssTime(ls.t)} UTC (${ls.how})`) : "";
  // RECEIVER
  const bad = i.phase === "error" || i.phase === "not on L1";
  blk("gnssRcv", !on ? "off" : bad ? "bad" : i.phase === "fix" ? "lit" : i.phase === "tracking" ? "warn" : "");
  const n = (i.sats || []).filter((s) => s.fd != null).length;
  $("gnssPhase").textContent = (GNSS_PHASE[i.phase] || i.phase) + (i.phase === "tracking" || i.phase === "fix" ? ` · ${n} tracked` : "");
  $("gnssPhase").title = i.error || "";
  $("gnssErr").textContent = i.error || (i.first_fix_s != null ? `first fix after ${i.first_fix_s} s` : i.run_s != null ? `running ${i.run_s} s` : "–");
  $("gnssErr").className = i.error ? "err" : "";
  $("gnssPpm").textContent = i.ppm == null ? "dongle clock –" : `dongle clock ${i.ppm >= 0 ? "+" : "−"}${Math.abs(i.ppm).toFixed(2)} ppm`;
  $("gnssDrop").textContent = i.dropped ? `${i.dropped} blocks dropped` : "";
  // SKY + SATELLITES
  blk("gnssSkyB", !on ? "off" : n ? "lit" : "");
  blk("gnssSatB", !on ? "off" : n ? "lit" : "");
  gnssSky(i.sats || []);
  gnssTable(i.sats || []);
}

/** The UTC of the last fix, running on with the page clock between the events. */
function gnssClock() {
  const fix = gnssInfo && gnssInfo.fix;
  $("gnssUtc").textContent = fix ? `${gnssTime(fix.utc + fix.age + (performance.now() - gnssAt) / 1000)} UTC` : "–";
}

const gnssCn0Col = (c) => c == null ? "#8a929c" : c >= 40 ? "#74d98c" : c >= 35 ? "#d4e157" : c >= 30 ? "#ffb547" : "#ff6b5e";

function gnssSky(sats) {
  const cv = $("gnssSky"), dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  if (cv.width !== Math.round(W * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const cx = W / 2, cy = H / 2, R = Math.min(W, H) / 2 - 12;
  g.strokeStyle = "rgba(138,146,156,.35)";
  g.lineWidth = 1;
  for (const el of [0, 30, 60]) { g.beginPath(); g.arc(cx, cy, R * (90 - el) / 90, 0, 2 * Math.PI); g.stroke(); }
  g.beginPath(); g.moveTo(cx - R, cy); g.lineTo(cx + R, cy); g.moveTo(cx, cy - R); g.lineTo(cx, cy + R); g.stroke();
  g.fillStyle = "#8a929c";
  g.font = "600 10px system-ui, sans-serif";
  g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText("N", cx, cy - R - 7); g.fillText("S", cx, cy + R + 7); g.fillText("E", cx + R + 7, cy); g.fillText("W", cx - R - 7, cy);
  for (const s of sats) {
    if (s.el == null || s.az == null) continue;
    const r = R * (90 - Math.max(0, s.el)) / 90, a = s.az * Math.PI / 180;
    const x = cx + r * Math.sin(a), y = cy - r * Math.cos(a), col = gnssCn0Col(s.cn0);
    g.beginPath(); g.arc(x, y, 5, 0, 2 * Math.PI);
    if (s.used) { g.fillStyle = col; g.fill(); } else { g.strokeStyle = col; g.lineWidth = 1.5; g.stroke(); }
    g.fillStyle = "#c8d0d8"; g.font = "600 9px system-ui, sans-serif"; g.textAlign = "left";
    g.fillText(String(s.prn), x + 7, y);
    g.textAlign = "center";
  }
}

function gnssTable(sats) {
  const rows = [...sats].sort((a, b) => (b.cn0 || 0) - (a.cn0 || 0));
  const num = (v, d = 0) => v == null ? "–" : Number(v).toFixed(d);
  $("gnssRows").innerHTML = rows.map((s) => {
    const w = s.cn0 == null ? 0 : Math.max(0, Math.min(100, (s.cn0 - 20) / 30 * 100));
    return `<tr${s.fd == null ? ' class="muted"' : ""}><td class="num">G${String(s.prn).padStart(2, "0")}</td>` +
      `<td><span class="gnss-bar"><i style="width:${w.toFixed(0)}%;background:${gnssCn0Col(s.cn0)}"></i></span>${num(s.cn0, 1)}</td>` +
      `<td class="num">${s.fd == null ? "–" : (s.fd > 0 ? "+" : "") + s.fd}</td><td class="num">${num(s.el)}°</td><td class="num">${num(s.az)}°</td>` +
      `<td class="num">${num(s.lock)}</td><td>${s.nav ? "✓" : ""}</td><td>${s.used ? "✓" : ""}</td></tr>`;
  }).join("");
  $("gnssEmpty").hidden = rows.length > 0;
}

function gnssReset() {
  gnssInfo = null;
  gnssRender();
}

async function gnssLoad(v) {
  try {
    const r = await fetch(v.base + "/api/gnss").then((x) => x.json());
    if (v === active) gnssState(r);
  } catch (e) { /* an older server without GPS */ }
}

var gnssSyncBusy = false;
$("gnssSync").addEventListener("click", async () => {
  if (!active || gnssSyncBusy) return;
  gnssSyncBusy = true;
  gnssRender();
  try {
    const r = await fetch(active.base + "/api/gnss", { method: "POST", headers: { "Content-Type": "application/json" }, body: '{"sync": true}' }).then((x) => x.json());
    if (!r.ok) adError(`PC clock from GPS: ${r.error || "not set"}`);
    else adError(`PC clock set from GPS: it was ${Math.abs(r.off).toFixed(2)} s ${r.off < 0 ? "behind" : "ahead"} (${r.how})`);
  } catch { adError("PC clock from GPS: the VFO does not answer"); }
  gnssSyncBusy = false;
  gnssRender();
  if (typeof clockLoad === "function") clockLoad(true);   // the NTP chip of FT8 / WSPR measures again
});

$("gnssOn").addEventListener("change", () => {
  if (!st) return;
  st.gnss = $("gnssOn").checked;
  send({ gnss: st.gnss });
});
// the UTC clock of the TIME block runs on between the events (only while the page is shown)
gnssTimer = setInterval(() => { if (gnssInfo && gnssInfo.fix && !$("gnssCard").classList.contains("off-page") && !$("gnssCard").hidden) gnssClock(); }, 250);
window.addEventListener("resize", () => { if (gnssInfo) gnssSky(gnssInfo.sats || []); });
