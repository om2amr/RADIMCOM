// ---------- SETTINGS › FT-897 › MIC CHECK (miccheck.py): the microphone measured on 20 s of speech, its EQ ----------
// Loaded after mictx.js / rig.js and uses their globals ($, vbase, fitCanvas, rigApi, rigPanelOpen, micSend, micCap,
// micTestStart, micTestStop, micTxSetLoad). rig.js calls micChkLoad() when SETTINGS › FT-897 opens. CHECK runs TEST
// (the microphone to the server, nothing transmitted) and stops it again when it started it.

var micChkTimer = null;
var micChkOwnTest = false;          // CHECK started TEST itself: it ends it too
var micChkLast = { d: null, eq: [0, 0, 0, 0, 0] };   // the last state and the EQ the faders show
var micChkDrag = false;             // a fader is held: the polling does not move it

async function micChkLoad() {
  let d = null;
  try {
    d = await rigApi("/api/miccheck");
    micChkRender(d);
  } catch (e) { micChkMsg(e.message, true); }
  const running = d && ["run", "analyse"].includes(d.state);
  if (!running && micChkOwnTest) {
    micChkOwnTest = false;
    if (typeof micTestStop === "function") micTestStop();
  }
  clearTimeout(micChkTimer);
  if (rigPanelOpen()) micChkTimer = setTimeout(micChkLoad, running ? 300 : 3000);
}

function micChkMsg(text, err) {
  const el = $("micChkMsg");
  el.textContent = text || "";
  el.title = text || "";
  el.classList.toggle("err", !!err);
}

const micChkDb = (v) => `${v > 0 ? "+" : ""}${Math.round(v)}`;

function micChkRender(d) {
  const set = (id, text) => { $(id).textContent = text; $(id).title = text; };
  const r = d.result, running = ["run", "analyse"].includes(d.state);
  $("micChkRun").classList.toggle("on", running);
  $("micChkRun").textContent = running ? "STOP" : "CHECK";
  $("micChkApply").disabled = !r || running;
  $("micChkProg").style.width = `${running ? Math.min(100, d.seconds / d.of * 100) : r ? 100 : 0}%`;
  const st = $("micChkSt");
  st.textContent = running ? `${d.state.toUpperCase()} ${Math.round(d.seconds)} / ${d.of} s` : d.state === "error" ? "ERROR" : "";
  st.classList.toggle("err", d.state === "error");
  micChkMsg(d.msg, d.state === "error");
  set("micChkMic", (r && r.mic) || d.mic_now || "— (open the microphone: CHECK or TEST)");
  set("micChkLevel", r ? `${r.active_db} dBFS · peak ${r.peak_db} · SNR ${Math.round(r.active_db - r.noise_db)} dB · ${r.speech_s} s` : "—");
  const proposed = !!(r && !r.applied && r.mic === d.mic_now);
  const eq = proposed ? r.eq : d.eq_now;
  set("micChkEq", proposed ? "proposed · APPLY keeps it" : eq ? "in use" : d.mic_now ? "none (flat)" : "—");
  const su = r && r.setup;
  micChkLast = { d, eq: eq || [0, 0, 0, 0, 0], treble: proposed && su ? su.ssb.treble_db : d.treble_now || 0 };
  set("micChkSsb", su ? `Comp ${su.ssb.comp_db} · Clip ${su.ssb.clip_db} · Treble ${micChkDb(su.ssb.treble_db)} · talk ${micChkDb(su.ssb.gain_db)} dB` : "—");
  set("micChkFm", su ? `Comp ${su.fm.comp_db} · Treble ${micChkDb(su.fm.treble_db)} · level ${su.fm.talk_db.toFixed(0)} dB` : "—");
  if (su) {                         // the measures in the tooltips
    $("micChkSsb").title = `USB / LSB: Comp ${su.ssb.comp_db}, Clip ${su.ssb.clip_db} dB, Treble ${micChkDb(su.ssb.treble_db)} dB. Talk power ${su.ssb.talk_db.toFixed(1)} dB under the PEP, ${micChkDb(su.ssb.gain_db)} dB against no processing; distortion SDR ${su.ssb.sdr_db} dB; the room's noise ${su.ssb.gap_db} dB under the speech`;
    $("micChkFm").title = `FM: Comp ${su.fm.comp_db}, Treble ${micChkDb(su.fm.treble_db)} dB. The speech ${su.fm.talk_db.toFixed(1)} dB under the peak deviation; SDR ${su.fm.sdr_db} dB; the room's noise ${su.fm.gap_db} dB under the speech`;
  }
  $("micChkPlay").querySelectorAll("button").forEach((b) => { b.disabled = !r || running; });
  const box = $("micChkSl");
  box.classList.toggle("proposed", proposed);
  if (!micChkDrag) micChkSliders(micChkLast.eq, !d.mic_now || running);
  const bd = r && r.setup && r.setup.band;
  set("micChkGain", r ? `${micChkDb(r.mic_db)} dB${bd ? ` · band ${bd[0]}–${bd[1]} Hz` : ""}` : "—");
  const w = $("micChkWarn");
  const warn = r && r.warn && r.warn.length ? `⚠ ${r.warn.join(" · ")}` : "Speak 20 s as on the air · nothing is transmitted";
  w.textContent = warn;
  w.title = warn;
  w.classList.toggle("err", !!(r && r.warn && r.warn.length));
  micChkDraw(r, micChkLast.eq);
}

/** The five faders show `eq` (dB); disabled without an open microphone or while a check runs. */
function micChkSliders(eq, disabled) {
  $("micChkSl").querySelectorAll("input").forEach((s) => {
    const v = eq[+s.dataset.i] || 0;
    s.value = Math.round(v);
    s.disabled = disabled;
    s.previousElementSibling.textContent = micChkDb(v);
  });
}

const micChkFaders = () => [...$("micChkSl").querySelectorAll("input")].map((s) => +s.value);

/** The EQ's response in dB at f: RBJ peaking bands as miccheck.peaking / response_db (Q 1); treble: + the Treble
 *  presence peak (mictx.Presence: 2.2 kHz, Q 0.9). */
function micChkEqDb(eq, f, treble = 0, fs = 48000) {
  let re = 1, im = 0;
  const bands = [250, 500, 1000, 2000, 3150].map((f0, i) => [f0, eq[i], 1.0]).concat([[2200, treble, 0.9]]);
  bands.forEach(([f0, g, q]) => {
    if (!g) return;
    const A = 10 ** (g / 40), w0 = 2 * Math.PI * f0 / fs, al = Math.sin(w0) / (2 * q), c = Math.cos(w0);
    const b = [1 + al * A, -2 * c, 1 - al * A], a = [1 + al / A, -2 * c, 1 - al / A];
    const w = 2 * Math.PI * f / fs;
    const ev = (k) => [k[0] + k[1] * Math.cos(w) + k[2] * Math.cos(2 * w), -(k[1] * Math.sin(w) + k[2] * Math.sin(2 * w))];
    const [br, bi] = ev(b), [ar, ai] = ev(a), den = ar * ar + ai * ai;
    const hr = (br * ar + bi * ai) / den, hi = (bi * ar - br * ai) / den;
    [re, im] = [re * hr - im * hi, re * hi + im * hr];
  });
  return 10 * Math.log10(re * re + im * im);
}

/** Log frequency 150–4000 Hz, ±18 dB around 0 at 1 kHz: the microphone (grey), the standard (amber), with EQ (cyan). */
function micChkDraw(r, eq) {
  const [ctx, w, h] = fitCanvas($("micChkCanvas"));
  ctx.clearRect(0, 0, w, h);
  const F0 = 150, F1 = 4000, DB = 18;
  const x = (f) => Math.log(f / F0) / Math.log(F1 / F0) * w, y = (db) => (h - 10) / 2 - db / DB * ((h - 12) / 2);
  ctx.font = "10px system-ui, sans-serif";
  ctx.fillStyle = "rgba(160, 180, 190, .5)";
  for (const f of [250, 500, 1000, 2000, 3000]) {
    ctx.fillRect(Math.round(x(f)), 0, 1, h - 10);
    ctx.fillText(f >= 1000 ? `${f / 1000}k` : `${f}`, x(f) - 8, h - 1);
  }
  ctx.fillRect(0, Math.round(y(0)), w, 1);
  if (eq && eq.some((g) => g)) {                     // the EQ itself (green)
    ctx.strokeStyle = "rgba(60, 240, 124, .75)"; ctx.lineWidth = 1.2;
    ctx.beginPath();
    for (let px = 0; px <= w; px += 2) {
      const f = F0 * (F1 / F0) ** (px / w), v = y(micChkEqDb(eq, f));
      px ? ctx.lineTo(px, v) : ctx.moveTo(px, v);
    }
    ctx.stroke();
  }
  if (!r) {
    ctx.fillStyle = "rgba(200, 210, 220, .7)";
    ctx.fillText("no check yet: CHECK and speak 20 s", 8, 14);
    return;
  }
  const line = (vals, color, dash) => {
    ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.setLineDash(dash || []);
    ctx.beginPath();
    r.bands.forEach((f, i) => (i ? ctx.lineTo(x(f), y(vals[i])) : ctx.moveTo(x(f), y(vals[i]))));
    ctx.stroke();
    ctx.setLineDash([]);
  };
  line(r.ref, "rgba(255, 176, 0, .8)", [4, 3]);
  line(r.meas, "rgba(200, 210, 220, .55)");
  // the SSB voice: this microphone with the faders' EQ and Treble, 0 dB at 1 kHz as the measured curve
  const e = eq || [0, 0, 0, 0, 0], tr = micChkLast.treble || 0;
  const i1k = r.bands.indexOf(1000), k = micChkEqDb(e, 1000, tr);
  const after = r.meas.map((m, i) => m + micChkEqDb(e, r.bands[i], tr) - k - (i1k >= 0 ? r.meas[i1k] : 0));
  line(after, "#4fd1ff");
}

$("micChkRun").addEventListener("click", async () => {
  const st = await rigApi("/api/miccheck").catch(() => null);
  if (st && ["run", "analyse"].includes(st.state)) {
    await rigApi("/api/miccheck", { cmd: "stop" }).catch(() => {});
    micChkLoad();
    return;
  }
  if (!(micSend && micSend.test)) {
    await micTestStart();
    if (!(micSend && micSend.test)) { micChkMsg("the microphone did not open", true); return; }
    micChkOwnTest = true;
  }
  try {
    micChkRender(await rigApi("/api/miccheck", { cmd: "start", mic: (micCap && micCap.name) || "" }));
  } catch (e) { micChkMsg(e.message, true); }
  micChkLoad();
});
$("micChkApply").addEventListener("click", async () => {
  try {
    micChkRender(await rigApi("/api/miccheck", { cmd: "apply" }));
    if (typeof micTxSetLoad === "function") micTxSetLoad();      // the Mic slider shows the new gain
  } catch (e) { micChkMsg(e.message, true); }
});
// PLAY: the check's recording as it came / through the SSB / FM chain (the server renders it, ~0.5 s); again = stop
var micChkAudio = null;
$("micChkPlay").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-what]");
  if (!b) return;
  const keys = $("micChkPlay").querySelectorAll("button");
  const was = micChkAudio && micChkAudio.what;
  if (micChkAudio) { micChkAudio.pause(); micChkAudio = null; }
  keys.forEach((k) => k.classList.remove("on"));
  if (was === b.dataset.what) return;
  const msg = $("micChkPlayMsg");
  msg.textContent = "preparing…";
  const a = new Audio(`${vbase}/api/miccheck/play?what=${b.dataset.what}&t=${Date.now()}`);
  a.what = b.dataset.what;
  micChkAudio = a;
  a.addEventListener("ended", () => { b.classList.remove("on"); msg.textContent = ""; if (micChkAudio === a) micChkAudio = null; });
  a.addEventListener("error", () => { b.classList.remove("on"); msg.textContent = "could not play it"; });
  try {
    await a.play();
    b.classList.add("on");
    msg.textContent = { mic: "the microphone as it came", usb: "as a USB receiver hears it", lsb: "as an LSB receiver hears it", fm: "as an FM receiver hears it" }[a.what];
  } catch (err) { msg.textContent = err.message; }
});

// a fader: the graph follows while dragging, the EQ is saved for the open microphone when it is let go
$("micChkSl").addEventListener("pointerdown", () => { micChkDrag = true; });
$("micChkSl").addEventListener("input", (e) => {
  const s = e.target;
  s.previousElementSibling.textContent = micChkDb(+s.value);
  micChkLast.eq = micChkFaders();
  micChkDraw(micChkLast.d && micChkLast.d.result, micChkLast.eq);
});
$("micChkSl").addEventListener("change", async () => {
  micChkDrag = true;
  try {
    const d = await rigApi("/api/miccheck", { cmd: "set", mic: (micCap && micCap.name) || "", eq: micChkFaders() });
    micChkDrag = false;
    micChkRender(d);
  } catch (e) { micChkDrag = false; micChkMsg(e.message, true); }
});
window.addEventListener("pointerup", () => setTimeout(() => { micChkDrag = false; }, 1500));   // a click with no change
$("micChkReset").addEventListener("click", async () => {
  try {
    micChkRender(await rigApi("/api/miccheck", { cmd: "reset", mic: (micCap && micCap.name) || "" }));
  } catch (e) { micChkMsg(e.message, true); }
});
