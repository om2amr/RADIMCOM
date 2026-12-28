// ---------- DVK – digital voice keyer: the DVK key (TX group, over PTT) and SETTINGS › TRANSCEIVER › DVK (dvk.py) ----------
// Loaded after app.js and mictx.js; uses their globals ($, vbase, active, ptt, pttSend, pttUp, renderTx, adError,
// hovered, escHtml, recall, micTx, micApi, MIC_WORKLET_URL, MIC_DEV_KEY). app.js calls dvkRender() with every status of
// the active VFO and dvkEnd(p) from pttUp() when the held PTT was the DVK's.
// The key: a click sends the message marked in KEY (the server feeds it to MIC TX's chain while this page keys PTT, as
// TUNE does: app.js's ptt object with dvk: true), another click, PTT or SPACE stops it. A right click switches DVK /
// DVK LOOP; LOOP sends it again after the pause until stopped, at most DVK_LOOP_MAX_S.
// Recording: the microphone of this page (SETTINGS › FT-897 › MIC › Input) at MIC TX's capture rate, kept as it came; PLAY: the
// server renders it as MIC / AM / USB / LSB / FM (micsetup.playback, as MIC CHECK's PLAY). Nothing runs while idle.

const DVK_LOOP_MAX_S = 600;
let dvk = null;            // the last /api/dvk: {items, sel, loop, pause_s, playing, left_s, error, max_s}
let dvkBusy = false;       // the radio is being keyed for a message
let dvkLoop = null;        // {timer, tick, until} while DVK LOOP waits between two messages
let dvkLoopStart = 0;      // when the loop was started (performance.now), 0 = no loop running
let dvkMark = "";          // the row marked for PLAY (default: the KEY one)
let dvkRecCap = null;      // {ctx, stream, chunks, n, rate, peak, raf, name} while recording
let dvkAudio = null;       // the PLAY preview

const dvkSelItem = () => (dvk && dvk.items.find((i) => i.id === dvk.sel)) || null;
const dvkWait = (ms) => new Promise((r) => setTimeout(r, ms));

/** The DVK key: lit while sending, blinking in the pause of DVK LOOP, grey without the radio on this VFO. */
function dvkRender() {
  const k = $("dvkKey");
  if (!k) return;
  const on = !!(ptt && ptt.dvk), loop = !!(dvk && dvk.loop), it = dvkSelItem();
  k.textContent = loop ? "DVK LOOP" : "DVK";
  k.classList.toggle("on", on || dvkBusy);
  k.classList.toggle("dvk-wait", !!dvkLoop && !on);
  k.classList.toggle("idle", !micTx);
  k.setAttribute("aria-pressed", on || dvkLoop ? "true" : "false");
  const what = it ? `“${it.name}” (${it.seconds} s)${it.desc ? `: ${it.desc}` : ""}` : "— no message recorded yet (SETTINGS › TRANSCEIVER › DVK)";
  const t = !micTx ? "DVK: digital voice keyer — select the VFO the FT-897 follows (SETTINGS › FT-897)"
    : on ? `DVK: sending ${what}${dvk && dvk.left_s ? `, ${dvk.left_s} s left` : ""} — click, PTT or SPACE stops it`
    : dvkLoop ? `DVK LOOP: pause, the message again in ${Math.max(0, Math.ceil((dvkLoop.until - performance.now()) / 1000))} s — click, PTT or SPACE stops the loop`
    : `DVK${loop ? " LOOP" : ""}: click to send ${what}${loop ? `, again after ${dvk.pause_s} s until stopped (at most ${DVK_LOOP_MAX_S / 60} min)` : ""}` +
      `\nRight click: ${loop ? "DVK (once)" : "DVK LOOP (again and again)"}`;
  if (k.title !== t && !hovered(k)) k.title = t;
}

async function dvkStart() {
  if (ptt || dvkBusy) return;
  if (!micTx) { dvkLoopStop(); adError("DVK: the FT-897 does not follow this VFO (SETTINGS › FT-897)"); return; }
  if (!dvkSelItem()) { dvkLoopStop(); adError("DVK: no message — record one in SETTINGS › TRANSCEIVER › DVK"); return; }
  const v = active;
  dvkBusy = true;
  dvkRender();
  try {
    dvk = await micApi(v.base, "/api/dvk", { cmd: "play" });
    // the monitor: the message as a receiver in the sending mode hears it, loaded now, played with the voice (dvkPoll)
    const mon = dvk.mode && dvk.sel ? new Audio(`${v.base}/api/dvk/play?id=${dvk.sel}&what=${dvk.mode === "freedv" ? "mic" : dvk.mode}&t=${Date.now()}`) : null;
    if (mon) mon.preload = "auto";
    let r = null;
    for (let i = 0; i < 20; i++) {             // the radio goes to DIG / PKT first (~0.1–0.5 s), as TUNE
      r = await pttSend(v, true);
      if (r && !r.error) break;
      if (!r || !/being switched|not known|not connected/.test(r.error)) break;
      await dvkWait(200);
    }
    if (!r || r.error) throw new Error(r ? r.error : "no answer");
    if (ptt || active !== v) { pttSend(v, false); throw new Error("stopped"); }
    ptt = { v, dvk: true, mon, timer: setInterval(() => pttSend(v, true), 300), poll: setInterval(() => dvkPoll(v), 250) };
    renderTx();
  } catch (e) {
    micApi(v.base, "/api/dvk", { cmd: "stop" }).catch(() => {});
    dvkLoopStop();
    if (e.message !== "stopped") adError(`DVK: ${e.message}`);
  } finally {
    dvkBusy = false;
    dvkRender();
  }
}

/** While sending: the server says when the message has left the card (or why it stopped); then PTT off. */
async function dvkPoll(v) {
  const p = ptt;
  if (!p || !p.dvk || p.polling) return;
  p.polling = true;
  try {
    const d = await micApi(v.base, "/api/dvk");
    dvk = d;
    if (ptt === p && d.on_air && p.mon && !p.monOn) {
      p.monOn = true;
      p.mon.play().catch(() => {});
    }
    if (ptt !== p || d.playing) return;
    p.done = true;
    if (d.error) { dvkLoopStop(); adError(`DVK: ${d.error}`); }
    pttUp();
    if (!d.error) dvkLoopNext(v);
  } catch { /* the next poll */ } finally {
    p.polling = false;
    dvkRender();
  }
}

/** From app.js pttUp() when the held PTT was the DVK's: stopped by hand (not done) also ends the loop. */
function dvkEnd(p) {
  clearInterval(p.poll);
  if (!p.done && p.mon) p.mon.pause();      // stopped by hand: the monitor too (at the end it plays out)
  if (!p.done) dvkLoopStop();
  micApi(p.v.base, "/api/dvk", { cmd: "stop" }).catch(() => {});
  setTimeout(dvkRender, 0);
}

function dvkLoopNext(v) {
  if (!dvk || !dvk.loop || !dvkLoopStart) return;
  if (performance.now() - dvkLoopStart > DVK_LOOP_MAX_S * 1000) {
    dvkLoopStop();
    adError(`DVK LOOP: ended after ${DVK_LOOP_MAX_S / 60} min`);
    return;
  }
  const ms = (dvk.pause_s || 8) * 1000;
  dvkLoop = { until: performance.now() + ms, tick: setInterval(dvkRender, 500),
    timer: setTimeout(() => {
      clearInterval(dvkLoop.tick);
      dvkLoop = null;
      if (active !== v || !dvkLoopStart) { dvkLoopStop(); return; }
      dvkStart();
    }, ms) };
  dvkRender();
}

function dvkLoopStop() {
  if (dvkLoop) { clearTimeout(dvkLoop.timer); clearInterval(dvkLoop.tick); }
  dvkLoop = null;
  dvkLoopStart = 0;
  dvkRender();
}

async function dvkSet(body) {
  try {
    dvk = await micApi(vbase, "/api/dvk", body);
  } catch (e) { adError(`DVK: ${e.message}`); }
  dvkFill();
  dvkRender();
}

const dvkKeyEl = $("dvkKey");
if (dvkKeyEl) {
  dvkKeyEl.addEventListener("click", () => {
    if (ptt && ptt.dvk) { pttUp(); return; }   // stopped by hand: the loop ends too
    if (dvkLoop) { dvkLoopStop(); return; }
    if (ptt) return;                           // PTT or TUNE holds the radio
    dvkLoopStart = dvk && dvk.loop ? performance.now() : 0;
    dvkStart();
  });
  dvkKeyEl.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const loop = !(dvk && dvk.loop);
    if (!loop && dvkLoop) dvkLoopStop();       // the pause of a loop: no next message
    if (dvk) dvk.loop = loop;
    dvkRender();
    dvkSet({ cmd: "set", loop });
  });
}
// PTT or SPACE in the pause of DVK LOOP: the loop ends (and PTT transmits the microphone as usual)
document.addEventListener("keydown", (e) => {
  if (dvkLoop && e.code === "Space" && !e.target.closest("input, select, textarea")) dvkLoopStop();
}, true);
if ($("pttKey")) $("pttKey").addEventListener("pointerdown", () => { if (dvkLoop) dvkLoopStop(); }, true);

// ---------- SETTINGS › TRANSCEIVER › DVK ----------
async function dvkLoad() {
  try {
    dvk = await micApi(vbase, "/api/dvk");
  } catch { return; }
  dvkFill();
  dvkRender();
}

/** The table of the messages (not while a name or description is being typed: the typing would be lost). */
function dvkFill() {
  const tb = $("dvkList");
  if (!tb || !dvk) return;
  const pause = $("dvkPause");
  if (document.activeElement !== pause) pause.value = dvk.pause_s;
  const it = dvkSelItem();
  $("dvkSt").textContent = `${dvk.items.length} / ${dvk.max_items}${it ? ` · KEY: ${it.name}` : ""}`;
  $("dvkSt").title = it ? `The DVK key sends “${it.name}”${dvk.loop ? " in a loop" : ""}` : "";
  if (tb.contains(document.activeElement)) return;
  if (!dvk.items.some((i) => i.id === dvkMark)) dvkMark = dvk.sel;
  tb.innerHTML = dvk.items.length ? dvk.items.map((i) =>
    `<tr data-id="${i.id}"${i.id === dvkMark ? ' class="mark"' : ""}>` +
    `<td><input type="radio" name="dvkSel" title="The DVK key sends this one"${i.id === dvk.sel ? " checked" : ""}></td>` +
    `<td><input class="dvk-name" maxlength="40" value="${escHtml(i.name)}" title="${escHtml(i.name)}"></td>` +
    `<td class="dvk-len" title="${i.seconds} s, recorded ${escHtml(i.made || "")}">${i.seconds}</td>` +
    `<td><input class="dvk-desc" maxlength="500" value="${escHtml(i.desc || "")}" placeholder="what is said…" title="${escHtml(i.desc || "")}"></td>` +
    `<td><button class="key small dvk-del" title="Delete this message">✕</button></td></tr>`).join("")
    : '<tr class="dvk-empty"><td colspan="5">No message yet: ● REC records one.</td></tr>';
}

(() => {
  const tb = $("dvkList");
  if (!tb) return;
  tb.addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    if (e.target.closest(".dvk-del")) {
      const it = dvk.items.find((i) => i.id === tr.dataset.id);
      if (it && confirm(`Delete the DVK message “${it.name}”?`)) dvkSet({ cmd: "delete", id: it.id });
      return;
    }
    dvkMark = tr.dataset.id;                     // marked for PLAY
    for (const r of tb.querySelectorAll("tr")) r.classList.toggle("mark", r === tr);
  });
  tb.addEventListener("change", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    const id = tr.dataset.id, t = e.target;
    if (t.name === "dvkSel") dvkSet({ cmd: "set", sel: id });
    else if (t.classList.contains("dvk-name")) { t.blur(); dvkSet({ cmd: "edit", id, name: t.value }); }
    else if (t.classList.contains("dvk-desc")) { t.blur(); dvkSet({ cmd: "edit", id, desc: t.value }); }
  });
  tb.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input[type=text], input:not([type])")) e.target.blur(); });
  $("dvkPause").addEventListener("change", (e) => dvkSet({ cmd: "set", pause_s: +e.target.value }));
  $("dvkRec").addEventListener("click", () => (dvkRecCap ? dvkRecStop() : dvkRecStart()));
  $("dvkPlay").addEventListener("click", dvkPlay);
  const tab = document.querySelector('[data-set-tab="dvk"]');
  if (tab) tab.addEventListener("click", () => setTimeout(dvkLoad));
  vfoReady.then(dvkLoad);                         // the key's tooltip (the message it sends), LOOP or not
})();

// ---------- recording (the microphone of this page, as MIC TX opens it) ----------
async function dvkRecStart() {
  if (dvkAudio) { dvkAudio.pause(); dvkAudio = null; }
  const rate = (micTx && micTx.in_rate) || 16000;
  const msg = $("dvkMsg");
  try {
    if (!window.isSecureContext || !navigator.mediaDevices) {
      throw new Error(`the browser gives the microphone only on localhost or HTTPS: open https://${location.hostname}:${Number(location.port || 80) + 1000}${location.pathname}`);
    }
    const dev = recall(MIC_DEV_KEY) || "";
    const audio = { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false };
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: dev ? { ...audio, deviceId: { exact: dev } } : audio });
    } catch (e) {
      if (!dev || e.name !== "OverconstrainedError" && e.name !== "NotFoundError") throw e;
      stream = await navigator.mediaDevices.getUserMedia({ audio });
    }
    const ctx = new AudioContext({ sampleRate: rate });
    await ctx.audioWorklet.addModule(MIC_WORKLET_URL);
    const node = new AudioWorkletNode(ctx, "mic-tap");
    const tr = stream.getAudioTracks()[0];
    const c = dvkRecCap = { ctx, stream, chunks: [], n: 0, rate, peak: 0, name: (tr && tr.label) || "" };
    node.port.onmessage = (e) => {
      if (dvkRecCap !== c) return;
      const x = e.data;
      c.chunks.push(x);
      c.n += x.length;
      for (let i = 0; i < x.length; i++) { const a = Math.abs(x[i]); if (a > c.peak) c.peak = a; }
      if (c.n >= rate * ((dvk && dvk.max_s) || 60)) dvkRecStop();
    };
    const mute = ctx.createGain();
    mute.gain.value = 0;
    ctx.createMediaStreamSource(stream).connect(node);
    node.connect(mute).connect(ctx.destination);
    $("dvkRec").classList.add("on");
    $("dvkRec").textContent = "■ STOP";
    $("dvkRecSt").textContent = "recording…";
    msg.textContent = c.name ? `microphone: ${c.name}` : "";
    msg.title = msg.textContent;
    const draw = () => {
      if (dvkRecCap !== c) return;
      const db = 20 * Math.log10(c.peak + 1e-9);
      const lvl = $("dvkLvl");
      lvl.style.width = `${Math.max(0, Math.min(100, (db + 60) / 60 * 100))}%`;
      lvl.classList.toggle("clip", c.peak >= 0.99);
      c.peak *= 0.85;
      $("dvkTime").textContent = `${(c.n / rate).toFixed(1)} s`;
      c.raf = requestAnimationFrame(draw);
    };
    draw();
  } catch (e) {
    dvkRecCap = null;
    msg.textContent = `REC: ${e.message}`;
    msg.title = msg.textContent;
  }
}

async function dvkRecStop() {
  const c = dvkRecCap;
  if (!c) return;
  dvkRecCap = null;
  cancelAnimationFrame(c.raf);
  for (const t of c.stream.getTracks()) t.stop();
  c.ctx.close();
  $("dvkRec").classList.remove("on");
  $("dvkRec").textContent = "● REC";
  $("dvkLvl").style.width = "0";
  $("dvkRecSt").textContent = "saving…";
  // ×1/4 (12 dB of headroom), as MIC TX's blocks (mictx.HEADROOM)
  const pcm = new Int16Array(c.n);
  let i = 0;
  for (const b of c.chunks) for (let j = 0; j < b.length && i < c.n; j++) pcm[i++] = Math.max(-32768, Math.min(32767, Math.round(b[j] * 8192)));
  const msg = $("dvkMsg");
  try {
    const r = await fetch(`${vbase}/api/dvk/rec?rate=${c.rate}&mic=${encodeURIComponent(c.name)}`, { method: "POST",
      headers: { "Content-Type": "application/octet-stream" }, body: pcm.buffer });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `HTTP ${r.status}`);
    dvk = d;
    dvkMark = d.new;
    msg.textContent = `recorded ${(c.n / c.rate).toFixed(1)} s — name it and write what is said`;
  } catch (e) { msg.textContent = `REC: ${e.message}`; }
  msg.title = msg.textContent;
  $("dvkRecSt").textContent = "";
  dvkFill();
  dvkRender();
  const row = document.querySelector(`#dvkList tr[data-id="${dvkMark}"] .dvk-desc`);
  if (row) row.focus();
}

/** PLAY of the marked row as heard in MIC / AM / USB / LSB / FM (a second click on the same key stops it). */
async function dvkPlay(e) {
  const b = e.target.closest("button[data-what]");
  if (!b) return;
  const keys = $("dvkPlay").querySelectorAll("button");
  const was = dvkAudio && dvkAudio.what;
  if (dvkAudio) { dvkAudio.pause(); dvkAudio = null; }
  keys.forEach((k) => k.classList.remove("on"));
  if (was === b.dataset.what) return;
  const msg = $("dvkMsg"), id = dvkMark || (dvk && dvk.sel);
  if (!id) { msg.textContent = "no message: ● REC first"; return; }
  const a = new Audio(`${vbase}/api/dvk/play?id=${id}&what=${b.dataset.what}&t=${Date.now()}`);
  a.what = b.dataset.what;
  dvkAudio = a;
  a.addEventListener("ended", () => { b.classList.remove("on"); msg.textContent = ""; if (dvkAudio === a) dvkAudio = null; });
  a.addEventListener("error", () => { b.classList.remove("on"); msg.textContent = "could not play it"; });
  try {
    await a.play();
    b.classList.add("on");
    const it = dvk.items.find((i) => i.id === id);
    msg.textContent = `${it ? it.name : ""} ${{ mic: "as recorded", am: "as an AM receiver hears it", usb: "as a USB receiver hears it", lsb: "as an LSB receiver hears it", fm: "as an FM receiver hears it" }[a.what]}`;
    msg.title = msg.textContent;
  } catch (err) { msg.textContent = err.message; }
}
