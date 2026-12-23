"use strict";
// SETTINGS › RADIMCOM › AUDIO LATENCY (audiolat.py): how old the sound of the MAIN VFO is when it leaves the speaker,
// measured part by part along the whole way, from the dongle to the sound card.
//
// The server stamps each audio block (dongle block came, DSP took it, audio ready, sent to this page) and tells where
// the block ends in this page's /api/audio stream. pumpStream (app.js) tells this module where each chunk it received
// starts in the stream, when it came and when it will be played. The two are joined by the byte position; the clocks
// by the request itself (server time vs. the middle of the request, the fastest of the last ones: ± half its RTT).
// The first sample of a block is the oldest (it waited the whole block in the dongle): its age is what is shown.
//
// Runs only while the block is shown (SETTINGS › RADIMCOM open): it asks the server about once a second, and the
// server keeps stamps only for 5 s after the last question.

const ALAT_POLL_MS = 1000;       // a question to the server
const ALAT_ON_MS = 5000;         // pumpStream reports chunks this long after the last question
const ALAT_KEEP_MS = 60000;      // min / max of the last minute
const ALAT_NOW_MS = 3000;        // the shown value and the parts: the mean of the last 3 s
const ALAT_SYNC_KEEP = 20;       // clock offsets kept (the one of the fastest request is used)
const ALAT_PARTS = [
  ["block", "BLOCK", "#5aa9ff", "the dongle block: its first sample waits the whole block before the block is read (READ_SAMPLES / sample rate)"],
  ["readq", "DONGLE QUEUE", "#3fd6e6", "the block waits in the receiver's queue until the DSP takes it"],
  ["dsp", "DSP", "#8c8cff", "mixer, filters, demodulator and the audio chain of the block"],
  ["send", "SEND", "#ffb547", "the audio waits in the server's queue of this page until it is sent"],
  ["net", "NETWORK", "#ff8a65", "from the server to this page (HTTP, network)"],
  ["buf", "BUFFER", "#ffd84a", "the jitter buffer of this page (dropout protection)"],
  ["out", "SOUND CARD", "#74d98c", "the browser's audio output and the sound card"],
];

// The least jitter buffer of the page (pumpStream in app.js keeps at least this much sound queued; after a dropout it
// grows, then shrinks back to it). Chosen in the block, kept in this browser: less = sooner sound, more = fewer skips.
const ALAT_BUFS = [100, 150, 200, 300, 500];
const ALAT_BUF_DEF = 150;
function audioBufMin() {
  const v = +localStorage.getItem("audioBufMs");
  return (ALAT_BUFS.includes(v) ? v : ALAT_BUF_DEF) / 1000;
}
function audioBufSet(ms) {
  const old = audioBufMin();
  localStorage.setItem("audioBufMs", String(ms));
  const me = typeof audio !== "undefined" && audio;
  if (!me || me.jbuf == null) return;
  const add = ms / 1000 - old;
  me.jbuf = Math.max(ms / 1000, me.jbuf + add);
  if (alat.me === me) alat.jbuf = me.jbuf;          // not a dropout (audioLatPlay counts a grown buffer as one)
  // more: the queue is lengthened now by a short silence (else only after the next dropout); less: pumpStream plays
  // the surplus away a little faster (over 300 ms: cut out)
  if (add > 0 && me.playTime) me.playTime += add;
}
const alatBufSel = () => `<label class="alat-buf">BUFFER<select class="alat-sel" title="BUFFER: the least jitter buffer of this page. Less = sooner ` +
  `sound, more = fewer skips (dropouts) when the audio comes unevenly; after a dropout it grows by itself and shrinks ` +
  `back to this. Kept in this browser." onchange="audioBufSet(+this.value)">` +
  ALAT_BUFS.map((v) => `<option value="${v}"${v / 1000 === audioBufMin() ? " selected" : ""}>${v} ms</option>`).join("") +
  "</select></label>";

const alat = { at: 0, busy: false, me: null, base: null, chunks: [], seen: 0, rows: [], sync: [], off: null, rtt: null,
  jbuf: null, dry: [], cuts: [] };

SDG_ICO.lat = '<circle cx="8" cy="8.6" r="5.4"/><path d="M8 5.4v3.2l2.3 1.5M6.4 1.6h3.2"/>';   // a stopwatch

/** pumpStream: a chunk of the MAIN stream of handle me is scheduled. pos = its first byte in the stream, n bytes,
 *  ctxNow = ctx.currentTime when it came, start = the context time it starts at. */
function audioLatPlay(me, base, pos, n, ctxNow, ctx, start) {
  if (Date.now() - alat.at > ALAT_ON_MS) return;
  if (alat.me !== me) {                            // a new stream (VFO change, reconnect): the byte positions start again
    Object.assign(alat, { me, base, chunks: [], seen: 0, jbuf: me.jbuf });
  }
  if (me.jbuf > alat.jbuf) alat.dry.push(Date.now());   // the buffer grew: the sound ran dry
  alat.jbuf = me.jbuf;
  const last = alat.chunks[alat.chunks.length - 1];
  if (last && pos > last.pos + last.n) alat.cuts.push(Date.now());   // pumpStream cut a surplus out
  const arr = performance.now();
  const out = ((ctx.outputLatency || 0) + (ctx.baseLatency || 0)) * 1000;
  // when the first sample leaves the speaker, on the page's clock
  let play = arr + (start - ctxNow) * 1000 + out;
  const ts = ctx.getOutputTimestamp && ctx.getOutputTimestamp();
  if (ts && ts.performanceTime > 0) play = ts.performanceTime + (start - ts.contextTime) * 1000;
  alat.chunks.push({ pos, n, arr, play, out });
  if (alat.chunks.length > 300) alat.chunks.splice(0, alat.chunks.length - 300);
}

async function audioLatPoll() {
  if (alat.busy) return;
  alat.busy = true;
  alat.at = Date.now();
  const base = (alat.me && alat.me === audio && alat.base) || vbase;
  try {
    const t0 = performance.now();
    const d = await (await fetch(`${base}/api/audio/latency?cid=${EV_ID}`)).json();
    const t1 = performance.now();
    alat.sync.push({ rtt: t1 - t0, off: d.now * 1000 - (t0 + t1) / 2 });   // server ms − page ms
    if (alat.sync.length > ALAT_SYNC_KEEP) alat.sync.shift();
    const best = alat.sync.reduce((a, b) => (b.rtt < a.rtt ? b : a));
    alat.off = best.off; alat.rtt = best.rtt;
    audioLatJoin(d.blocks || []);
  } catch (e) { /* the VFO restarts: the next question */ }
  alat.busy = false;
}

/** The server's stamped blocks joined with the chunks of the page: one row of parts per block. */
function audioLatJoin(blocks) {
  const off = alat.off, ch = alat.chunks;
  if (off == null || !ch.length || alat.me !== audio) return;
  for (const [end, len, tPut, tGet, tDsp, tSent, dur] of blocks) {
    if (end <= alat.seen) continue;
    const start = end - len;
    if (start < ch[0].pos) { alat.seen = end; continue; }     // the page reported it before it began to listen
    const c = ch.find((x) => x.pos <= start && start < x.pos + x.n);
    if (!c) {
      const tail = ch[ch.length - 1];
      if (tail.pos + tail.n > start) { alat.seen = end; continue; }   // its start was cut out (a surplus): not played
      break;                                                  // not played yet: the next question
    }
    alat.seen = end;
    const bps = len / dur;                                    // bytes per second of the stream
    const playOut = c.play + ((start - c.pos) / bps) * 1000;
    const sent = tSent * 1000 - off;
    const r = { t: Date.now(), block: dur * 1000, readq: (tGet - tPut) * 1000, dsp: (tDsp - tGet) * 1000,
      send: (tSent - tDsp) * 1000, net: c.arr - sent, out: c.out };
    r.buf = playOut - c.arr - c.out;
    r.total = playOut - ((tPut - dur) * 1000 - off);
    alat.rows.push(r);
  }
  const old = Date.now() - ALAT_KEEP_MS;
  while (alat.rows.length && alat.rows[0].t < old) alat.rows.shift();
  while (alat.dry.length && alat.dry[0] < old) alat.dry.shift();
  while (alat.cuts.length && alat.cuts[0] < old) alat.cuts.shift();
}

const alatMs = (v) => `${Math.max(0, Math.round(v))} ms`;

const ALAT_TIP0 = "AUDIO LATENCY: how old the sound of the MAIN VFO is when it leaves the speaker, measured along the whole way " +
  "(dongle, server, network, this page, sound card); the oldest sample of each block";

/** SETTINGS › RADIMCOM: sdgShared calls it every second while the page is open. The block has a line of its own
 *  under the STATION row (#alatRow; beside the others it jumped down at some widths), out of what renderSdg draws
 *  again every second: it is built once (again only between "not listening" and listening) and its values, colour
 *  and tooltips are set in place by audioLatFill, so a tooltip over it stays open. Returns "" for the STATION row. */
function audioLatBlk() {
  if (Date.now() - alat.at >= ALAT_POLL_MS) audioLatPoll();
  const row = $("alatRow"), kind = audio ? "on" : "off";
  if (row && (row.dataset.kind !== kind || !row.firstChild)) {
    row.dataset.kind = kind;
    row.innerHTML = audioLatHtml();
  }
  audioLatFill();
  return "";
}

function audioLatHtml() {
  if (!audio) return sdgBlk("AUDIO LATENCY", `<span class="alat-mm">not listening</span>${alatBufSel()}`, "off k-lat", ALAT_TIP0);
  return sdgBlk("AUDIO LATENCY", '<span class="v alat-v">…</span><span class="alat-mm">measuring</span>' +
    `<span class="alat-bar">${ALAT_PARTS.map(([, , col]) => `<i style="background:${col}"></i>`).join("")}</span>` +
    `<span class="chips alat-dry">${sdgChip("DROPOUT", "warn", "the sound ran dry in the last minute: the buffer grew")}</span>` +
    `<span class="chips alat-cut">${sdgChip("CUT", "warn", "a surplus over the buffer was cut out of the sound in the last minute (a short skip)")}</span>` + alatBufSel(),
  "lit k-lat", ALAT_TIP0);
}

/** Sets a title in place: under the mouse tooltip.js has taken it off and watches it, so the open tooltip just changes. */
function alatTitle(el, t) {
  if (el.dataset.tip === t) return;
  // anything inside the block under the mouse (a part of the bar, a chip, BUFFER): tooltip.js took the block's title
  // off for it; set back now, the browser would show it as its own (white) tooltip, blinking with the black one
  if (el.classList.contains("k-lat") && el.querySelector(":hover")) return;
  el.dataset.tip = t;
  el.setAttribute("title", t);
}

function audioLatFill() {
  const b = document.querySelector("#alatRow .sdg-b.k-lat");
  if (!b || !audio) return;
  const rows = alat.rows, now = Date.now();
  const recent = rows.filter((r) => r.t > now - ALAT_NOW_MS);
  const v = b.querySelector(".alat-v"), mm = b.querySelector(".alat-mm"), segs = b.querySelectorAll(".alat-bar > i");
  const dryEl = b.querySelector(".alat-dry"), dry = alat.dry.length;
  if (!v || !mm || !dryEl) return;
  if (!recent.length) {
    v.textContent = "…"; mm.textContent = "measuring"; dryEl.style.display = "none";
    const cutEl = b.querySelector(".alat-cut");
    if (cutEl) cutEl.style.display = "none";
    b.classList.remove("warn", "bad");
    alatTitle(b, ALAT_TIP0);
    return;
  }
  const mean = (k) => recent.reduce((a, r) => a + r[k], 0) / recent.length;
  const tot = mean("total"), all = rows.map((r) => r.total);
  const lo = Math.min(...all), hi = Math.max(...all);
  const parts = ALAT_PARTS.map(([k, name, , what]) => ({ name, what, v: Math.max(0, mean(k)) }));
  const sum = parts.reduce((a, p) => a + p.v, 0) || 1;
  parts.forEach((p, i) => {
    if (!segs[i]) return;
    segs[i].style.flexGrow = (p.v / sum).toFixed(4);
    alatTitle(segs[i], `${p.name} ${alatMs(p.v)}: ${p.what}`);
  });
  v.textContent = alatMs(tot);
  mm.textContent = `1 min ${Math.round(lo)}–${alatMs(hi)}`;
  dryEl.style.display = dry ? "" : "none";
  const chip = dryEl.querySelector(".sdg-c");
  if (chip) chip.textContent = `DROPOUT ${dry}`;
  const cutEl = b.querySelector(".alat-cut"), cuts = alat.cuts.length;
  if (cutEl) {
    cutEl.style.display = cuts ? "" : "none";
    const c = cutEl.querySelector(".sdg-c");
    if (c) c.textContent = `CUT ${cuts}`;
  }
  b.classList.toggle("bad", tot > 600);
  b.classList.toggle("warn", tot <= 600 && (tot > 300 || dry > 0));
  const jb = alat.jbuf != null ? Math.round(alat.jbuf * 1000) : null;
  alatTitle(b, `${ALAT_TIP0}.\n\n` + parts.map((p) => `${p.name}  ${alatMs(p.v)}  – ${p.what}`).join("\n") +
    `\n\nTOTAL  ${alatMs(tot)} (mean of the last ${ALAT_NOW_MS / 1000} s); last minute ${alatMs(lo)} – ${alatMs(hi)}` +
    `\nBuffer target ${jb != null ? jb + " ms" : "–"}; dropouts in the last minute: ${dry}; surplus cut out: ${alat.cuts.length}×` +
    `\nClocks of the server and this page joined to ± ${alat.rtt != null ? (alat.rtt / 2).toFixed(1) : "–"} ms (half the fastest request)`);
}
