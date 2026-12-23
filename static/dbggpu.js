// SETTINGS › DEBUG › GPU TEST: what in the page loads the GPU process of the RADIMCOM window (it paints and composes the
// page; a page cannot see that work, only its own scripts). The test opens the SPECTRUM tab, switches one thing off at a
// time (hidden, without its glow, not updated) and reads the CPU time of the window's processes (/api/sysload, client
// parts, sysload.py). What the GPU process saves without a thing is what the thing costs.
// The savings do not add up: things that share a layer are painted again together.
// Only in the RADIMCOM window: the processes of another browser are not known. Cost: nothing until the button is pressed.
"use strict";

(() => {
  const SETTLE_MS = 1200;                 // /api/sysload repeats its last answer for 1 s: no reading from before the change
  const STEP_MS = 4000;
  const hide = (...sel) => `:is(${sel.join(",")}), :is(${sel.join(",")}) * { visibility: hidden !important; }`;
  const noGlow = (...sel) => `:is(${sel.join(",")}), :is(${sel.join(",")}) * { filter: none !important; }`;
  const LOGO = [".r-logo", ".r-call"];
  const BASE = "everything on";
  const STEPS = [
    [BASE],
    ["logo: hidden", hide(...LOGO)],
    ["logo: without its glow", noGlow(...LOGO)],
    ["clock: hidden", hide(".lb-dot")],
    ["clock: without its glow", noGlow(".lb-dot")],
    ["VFO window: hidden", hide("#vfoList")],
    ["VFO window: not updated", null, "renderVfoDisplaysNow"],
    ["VFO window: without its glow", noGlow("#vfoList")],
    [BASE],
    ["S-meter: hidden", hide("#smeter")],
    ["level meter: hidden", hide(".vu")],
    ["spectrum: hidden", hide("#spectrum", "#specOverlay")],
    ["spectrum: not drawn", null, "drawSpectrum"],
    ["waterfall: hidden", hide("#waterfall", "#waterfallGl", "#wfOverlay")],
    [BASE],
    ["whole page: without glows (filter)", "* { filter: none !important; backdrop-filter: none !important; }"],
    ["whole page: without shadows", "* { box-shadow: none !important; text-shadow: none !important; }"],
    ["whole page: without CSS animations", "*, *::before, *::after { animation: none !important; transition: none !important; }"],
    ["whole page: hidden", "body, body * { visibility: hidden !important; } #dbgGpuNote { visibility: visible !important; }"],
    [BASE],
  ];
  const btn = dbgEl("dbgGpu");
  let running = false;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  /** CPU seconds of the window's processes so far: { t, gpu, page }. */
  async function read() {
    const r = await dbg.fetch0("/api/sysload");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const p = (await r.json()).procs, parts = (p && p.client && p.client.parts) || [];
    const of = (name) => parts.find((x) => x.name === name);
    const gpu = of("GPU process"), page = of("page");
    if (!gpu || !page || p.t == null) throw new Error("the server does not tell the processes of the window apart: restart RADIMCOM");
    return { t: p.t, gpu: gpu.cpu_s, page: page.cpu_s };
  }

  /** One step: the thing off, its measurement in % of one core, the thing on again (also after an error). */
  async function step([, css, fn], style) {
    const old = fn && window[fn];
    try {
      style.textContent = css || "";
      if (fn) window[fn] = () => {};
      await wait(SETTLE_MS);
      const a = await read();
      await wait(STEP_MS);
      const b = await read(), dt = b.t - a.t;
      if (!(dt > 0)) throw new Error("no new measurement from the server");
      return { gpu: (100 * (b.gpu - a.gpu)) / dt, page: (100 * (b.page - a.page)) / dt };
    } finally {
      style.textContent = "";
      if (fn) window[fn] = old;
    }
  }

  function report(res) {
    const p = (v, n) => String(v).padStart(n), avg = (l, k) => l.reduce((s, x) => s + x[k], 0) / l.length;
    const base = res.filter((r) => r.name === BASE), g0 = avg(base, "gpu"), p0 = avg(base, "page");
    const noise = Math.max(...base.map((r) => r.gpu)) - Math.min(...base.map((r) => r.gpu));
    const rows = res.filter((r) => r.name !== BASE).sort((a, b) => a.gpu - b.gpu);
    return [`GPU TEST · SPECTRUM tab · ${new Date().toLocaleTimeString()} · % of ONE core · what the window saves without a thing`,
      `${"switched off".padEnd(38)} ${p("GPU process", 12)} ${p("saves", 7)} ${p("page", 7)} ${p("saves", 7)}`,
      `${`(${BASE}, average of ${base.length})`.padEnd(38)} ${p(g0.toFixed(1), 12)} ${p("", 7)} ${p(p0.toFixed(1), 7)}`,
      ...rows.map((r) => `${r.name.padEnd(38)} ${p(r.gpu.toFixed(1), 12)} ${p((g0 - r.gpu).toFixed(1), 7)} ${p(r.page.toFixed(1), 7)} ${p((p0 - r.page).toFixed(1), 7)}`),
      `Savings under ${Math.max(3, noise).toFixed(0)} say nothing ("${BASE}" itself differed by ${noise.toFixed(1)}). The savings do not add up.`];
  }

  async function run() {
    if (running) return;
    if (!document.documentElement.classList.contains("app-shell")) {
      dbg.gpu = ["GPU TEST: only in the RADIMCOM window (RADIMCOM.exe) – the processes of another browser are not known to the server"];
      return dbgShow(true);
    }
    running = btn.disabled = true;
    const style = document.createElement("style"), note = document.createElement("div"), res = [];
    note.id = "dbgGpuNote";
    document.head.append(style);
    document.body.append(note);
    try {
      await read();                        // an old server: said before anything is switched off
      setBodyTab("scope", false);
      for (const [i, s] of STEPS.entries()) {
        note.textContent = `GPU TEST ${i + 1} / ${STEPS.length} · ${s[0]} · another tab stops it`;
        const m = await step(s, style);
        if (document.hidden || bodyTab !== "scope") throw new Error("stopped (another tab or a hidden window)");
        res.push({ name: s[0], ...m });
      }
      dbg.gpu = report(res);
    } catch (e) {
      dbg.gpu = [`GPU TEST: ${e.message || e}`];
    } finally {
      style.remove();
      note.remove();
      running = btn.disabled = false;
      if (bodyTab === "scope") setBodyTab("set", false);
      dbgShow(true);
    }
  }
  btn.addEventListener("click", run);
})();
