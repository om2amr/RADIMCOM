// WebRC (webrc.py): the page on the public server. What works only in RADIMCOM at home stays visible but dark: one list of
// selectors, a style for them and one listener that stops their clicks before the page gets them and says why. So the keys
// the page draws later are covered too and no other script has to know about WebRC. The gateway refuses the same things
// by itself (ALLOW, SET_KEYS); this file is only the look. Loaded last, only by the gateway.
"use strict";
(async () => {
  const HOME = "https://github.com/om2amr/RADIMCOM";
  const info = await fetch("/webrc/info").then((r) => r.json());
  const DEC = ["ft8", "wspr", "q65", "msk144", "cw", "rtty", "sstv", "packet", "bpsk", "adsb", "acars", "vdl2", "hfdl", "ais", "navtex", "sonde",
    "wefax", "pocsag", "ism", "meteor", "cellscan"];
  const ids = (s) => s.split(" ").map((x) => "#" + x);
  const OFF = [
    // keys: recording, transmitting, rotor, log, scanner, own hardware, propagation and calendar (not on the server yet)
    ...ids("recBtn recSqBtn recIqBtn iqPlayBtn retroBtn mwKey ncKey atcKey rctrlKey propKey dvkKey txMonKey pttKey micKey tuneKey hlKey " +
      "scanKey cmtyKeyB rotTab hlTab scanTab recsTab cmtyTab propTab ft8TxEnable ft8TxHalt ft8TxCq ft8TxCqDx ft8TxAutoCq ft8TxTune " +
      "ft8TxSend ft8TxAuto ft8TxHunt cwTxArm cwTxSend cwTxStop appPower"),
    ...["DAB", "DSD", "DRM", "FREEDV"].flatMap((m) => [`#modes [data-v="${m}"]`, `#lbDigi [data-p="${m}"]`]),
    ...DEC.filter((k) => !info.decoders.includes(k)).flatMap((k) => [`.dtile[data-page="${k}"]`, `#decPages [data-page="${k}"]`, `.tt-tree [data-tt="${k}"]`]),
    ...["src", "rtl", "spy", "fr24", "mqtt", "cmty", "rig", "dvk", "logs", "dbg", "wx", "cal", "sta"].flatMap((k) =>
      [`[data-set-tab="${k}"]`, `#setTree [data-st="p:${k}"]`, `#setTree [data-st^="s:${k}:"]`, `#setTree [data-st^="k:${k}"]`, `#setTree [data-st^="v:${k}:"]`]),
    ...["gen:spots", "gen:recs", "gen:backup", "vfo:tx"].flatMap((k) => [`[data-set-sub="${k}"]`, `#setTree [data-st="s:${k}"]`]),
    ...["track", "sun"].flatMap((k) => [`#amsatPages [data-page="${k}"]`, `.tt-tree [data-tt="${k}"]`]),     // the rotor
    "[data-clk-sync]", ".heard-key",
  ];
  const sel = OFF.join(",");
  const css = document.createElement("style");
  css.textContent = `:is(${sel}){opacity:.36!important;color:#6b7480!important;filter:grayscale(1);cursor:help!important}`;
  document.head.append(css);

  // ----- the bubble -----
  let tip = null, tipT = 0;
  function closeTip() { if (tip) tip.remove(); tip = null; clearTimeout(tipT); }
  function showTip(el) {
    closeTip();
    tip = document.createElement("div");
    tip.id = "wrcTip";
    tip.innerHTML = `<b>Only in RADIMCOM at home</b>This one needs RADIMCOM on your own PC, with your own dongle or radio. It is free: ` +
      `<a href="${HOME}" target="_blank" rel="noopener">get RADIMCOM</a>`;
    document.body.append(tip);
    const r = el.getBoundingClientRect(), t = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(r.left, innerWidth - t.width - 8))}px`;
    tip.style.top = `${r.bottom + t.height + 14 < innerHeight ? r.bottom + 6 : Math.max(8, r.top - t.height - 6)}px`;
    tipT = setTimeout(closeTip, 6000);
  }
  const stop = (e) => {
    const t = e.target instanceof Element ? e.target : null;
    if (t && t.closest("#wrcTip")) return;
    const el = t && t.closest(sel);
    if (!el) { if (e.type === "pointerdown") closeTip(); return; }
    if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
    e.stopImmediatePropagation();
    if (e.cancelable) e.preventDefault();
    if (e.type === "click" || e.type === "contextmenu" || e.type === "keydown") showTip(el);
  };
  for (const k of ["pointerdown", "mousedown", "pointerup", "mouseup", "touchstart", "click", "dblclick", "contextmenu", "wheel", "keydown"])
    window.addEventListener(k, stop, { capture: true, passive: false });

  // ----- the bar -----
  const bar = document.createElement("div");
  bar.id = "wrcBar";
  bar.innerHTML = `<b>WebRC</b><span class="wrc-rx"></span><button type="button" id="wrcRx">RECEIVERS</button><span class="wrc-sp"></span>` +
    `<a class="wrc-home" href="${HOME}" target="_blank" rel="noopener">Get RADIMCOM for your own PC, free</a><button type="button" id="wrcOut">LOG OUT</button>`;
  bar.querySelector(".wrc-rx").textContent = bar.querySelector(".wrc-rx").title = info.server_name;
  document.body.prepend(bar);
  document.documentElement.classList.add("wrc");
  document.documentElement.dataset.topbar = 26;      // app.js fitStage: the panel is so much lower
  window.dispatchEvent(new Event("resize"));
  bar.querySelector("#wrcRx").onclick = () => { location.href = "/?receivers"; };
  bar.querySelector("#wrcOut").onclick = async () => { await fetch("/webrc/logout", { method: "POST" }).catch(() => {}); location.href = "/"; };

  // ----- the session ended on the server (nobody listened, or it was restarted) -----
  let bad = 0;
  const watch = setInterval(async () => {
    const r = await fetch("/webrc/info").catch(() => null);
    const alive = r && r.ok && (await r.json()).server;
    bad = alive ? 0 : bad + 1;
    if (bad < 2) return;
    clearInterval(watch);
    const d = document.createElement("div");
    d.id = "wrcEnd";
    d.innerHTML = `<span>The receiver has stopped.</span><a href="/">START AGAIN</a>`;
    document.body.append(d);
  }, 20000);
})();
