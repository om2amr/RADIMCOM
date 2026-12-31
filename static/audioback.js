"use strict";
// The sound comes back by itself after a change of the sound devices of Windows (RDP connected or disconnected, a USB
// card plugged in). A page opened while Windows had no output (RADIMCOM started with RDP just disconnected) stayed
// silent until it was reloaded: its AudioContext did not move to the output that came later.
// Only the output of the context is closed and opened again (setSinkId); the gain nodes are not touched, so MAIN, CUE,
// MUTE and TX MON stay as they are. Nothing runs between the changes of the devices.

const AUDIOBACK_WAIT_MS = 1000;       // Windows reports one change as several events: act once, when they are over
const AUDIOBACK_RETRY_MS = 5000;      // no output to open yet: again after this time
let audioBackTimer = 0;

/** Opens the default output of `ctx` again. */
async function audioBackOpen(ctx) {
  if (!ctx || !ctx.setSinkId || ctx.state === "closed") return;
  const play = ctx.state === "running" || ctx.audioBack;   // audioBack: stopped below, then the output did not open
  ctx.audioBack = play;
  await ctx.setSinkId({ type: "none" });   // setSinkId("") alone does nothing: the context has "" already
  await ctx.setSinkId("");
  if (play) {                              // without this the clock of the context can stand still on the new output
    await ctx.suspend();
    await ctx.resume();
  }
  ctx.audioBack = false;
}

async function audioBackRun() {
  audioBackTimer = 0;
  const done = await Promise.allSettled([actx, txMon.ctx].map(audioBackOpen));   // app.js, txmon.js
  if (done.some((r) => r.status === "rejected")) audioBackPlan(AUDIOBACK_RETRY_MS);
}

function audioBackPlan(ms) {
  clearTimeout(audioBackTimer);
  audioBackTimer = setTimeout(audioBackRun, ms);
}

// no mediaDevices on a page opened over plain http from another computer: there it stays with the reload
if (navigator.mediaDevices) navigator.mediaDevices.addEventListener("devicechange", () => audioBackPlan(AUDIOBACK_WAIT_MS));
