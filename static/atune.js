// ---------- ATUNE: the tuning carrier over the whole ham band, so that an automatic tuner learns it (atune.py) ----------
// Loaded after app.js and mictx.js; uses their globals ($, active, ptt, adError, micTx, micApi, tuneBusy, tuneRender).
// A right click on the TUNE key switches TUNE / ATUNE (back to TUNE with every load of the page: a click must not start a
// run over the band by a forgotten choice). In ATUNE a click asks and starts, the key shows the point (3/13); another
// click, SPACE or PTT stops it. The server keys the radio; this page only says that it is still here (no answer = TX off).
let atuneOn = false;       // the key is ATUNE
let atuneRun = null;       // {v, timer, polling, st} while the server runs it
let atuneLast = "";        // how the last run ended

/** From mictx.js tuneRender(): true = the key is ATUNE, its text and tooltip are done here. */
function atuneRender(k) {
  const s = atuneRun && atuneRun.st, on = !!atuneRun;
  k.textContent = on ? (s && s.n ? `${s.i}/${s.n}` : "…") : atuneOn ? "ATUNE" : "TUNE";
  k.classList.toggle("atune", atuneOn || on);
  if (!atuneOn && !on) return false;
  k.classList.toggle("on", on);
  k.setAttribute("aria-pressed", on ? "true" : "false");
  k.title = on ? `ATUNE ${s ? `${s.band}: ${s.msg}` : "starting"} — click, SPACE or PTT stops it`
    : !micTx ? "ATUNE: select the VFO the FT-897 follows (SETTINGS › FT-897)"
    : "ATUNE: click to send a tuning carrier step by step over the whole ham band of the VFO, so that an automatic tuner (LDG AT-200Pro) " +
      "stores its settings; busy frequencies are avoided\nRight click: TUNE (one carrier here)" + (atuneLast ? `\nLast: ${atuneLast}` : "");
  return true;
}

/** From the click of the TUNE key: true = handled here. */
function atuneClick() {
  if (atuneRun) { atuneStop(); return true; }
  if (!atuneOn) return false;
  atuneStart();
  return true;
}

async function atuneStart() {
  if (ptt || tuneBusy) return;
  if (!micTx) { adError("ATUNE: the FT-897 does not follow this VFO (SETTINGS › FT-897)"); return; }
  const v = active;
  try {
    const p = (await micApi(v.base, "/api/atune?plan=1")).plan;
    const f = (hz) => (hz / 1e6).toFixed(3);
    if (!confirm(`ATUNE ${p.band}: the radio will transmit a carrier on ${p.n} frequencies, ${f(p.lo)}–${f(p.hi)} MHz, up to 10 s each.\n\n` +
      "On the tuner: Auto mode, the Auto Tune Threshold at 1.1 (set it back to about 2.0 afterwards).\nOn the radio: power 10–25 W.\n\nStart?")) return;
    if (ptt || atuneRun || active !== v) return;
    const st = await micApi(v.base, "/api/atune", { cmd: "start" });
    atuneRun = { v, st, timer: setInterval(atunePoll, 500) };
  } catch (e) {
    adError(String(e.message).startsWith("ATUNE") ? e.message : `ATUNE: ${e.message}`);
  }
  tuneRender();
}

async function atunePoll() {
  const r = atuneRun;
  if (!r || r.polling) return;
  r.polling = true;
  try {
    r.st = await micApi(r.v.base, "/api/atune", { cmd: "alive" });
    if (!r.st.running && atuneRun === r) {
      clearInterval(r.timer);
      atuneRun = null;
      atuneLast = r.st.msg + (r.st.manual && r.st.manual.length ? "\nBy hand: tune the VFO there, TUNE here (a carrier), then hold Tune on the tuner over 2.5 s" : "");
      const hand = r.st.state === "done" && r.st.manual.length;   // the points recommended for tuning by hand
      if (r.st.state === "error" || hand) adError(`ATUNE ${r.st.msg}`);
    }
  } catch { /* the next poll; the server ends the run itself without us */ } finally {
    r.polling = false;
    tuneRender();
  }
}

function atuneStop() {
  if (atuneRun) micApi(atuneRun.v.base, "/api/atune", { cmd: "stop" }).catch(() => {});
}

if ($("tuneKey")) $("tuneKey").addEventListener("contextmenu", (e) => {
  e.preventDefault();
  e.stopPropagation();
  if (atuneRun || (ptt && ptt.tune)) return;
  atuneOn = !atuneOn;
  tuneRender();
});
// SPACE and PTT stop a run, and do not transmit with the same press
document.addEventListener("keydown", (e) => {
  if (!atuneRun || e.code !== "Space" || e.target.closest("input, select, textarea")) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  atuneStop();
}, true);
document.addEventListener("pointerdown", (e) => {
  if (!atuneRun || !e.target.closest("#pttKey")) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  atuneStop();
}, true);
