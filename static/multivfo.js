"use strict";
// MULTI VFO: the spectrum and waterfall of up to 4 VFOs at once. A right click on a VFO key adds the VFO to the view or
// takes it away (the selected VFO always stays); its key is navy blue while shown. The places (slots) stay where they
// are: a click on a tile selects its VFO, the main spectrum (with all its controls) moves to that place and the VFO left
// becomes a tile. The tiles only show: scale, spectrum, waterfall, passband, frequency / mode / filter.
// The server sends the rows of every VFO to the page anyway (the history for a VFO switch, app.js v.rows), so a tile costs
// only its drawing: nothing on the server and the network, nothing at all while it is not seen (another tab, minimised).

(() => {
  const MAX = 4, N = 2048;                     // N: points of a waterfall line (sdr.WF_BINS)
  const RECTS = {                              // x, y, w, h in % of the scope
    2: [[0, 0, 100, 50], [0, 50, 100, 50]],
    3: [[0, 0, 100, 50], [0, 50, 50, 50], [50, 50, 50, 50]],
    4: [[0, 0, 50, 50], [50, 0, 50, 50], [0, 50, 50, 50], [50, 50, 50, 50]],
  };
  const scope = document.querySelector(".scope");
  let slots = null;                            // names of the VFOs shown, by place; null until the VFOs are known
  let cur = null;                              // the selected VFO as last seen here
  let shown = false;                           // the view is on the screen now (2+ VFOs, SPECTRUM tab)
  const tiles = [];                            // at most 3, kept and used again (each has its WebGL context)
  let raf = 0, specAt = 0;

  const el = (cls, tag = "div") => { const e = document.createElement(tag); e.className = cls; return e; };
  const badge = el("mv-badge main");
  badge.hidden = true;
  document.querySelector(".waterfall-wrap").append(badge);
  const frames = [0, 1, 2, 3].map(() => { const f = el("mv-frame"); f.hidden = true; scope.append(f); return f; });

  const vfoOf = (name) => vfos.find((v) => v.name === name);
  const scale = () => Math.max(1, Math.min(3, window.devicePixelRatio || 1)) * uiScale;

  // ---------- a tile ----------
  class Tile {
    constructor() {
      const b = this.box = el("mv-tile");
      b.innerHTML = `<canvas class="axis"></canvas><div class="mv-body"><div class="mv-spec"><canvas></canvas></div>` +
        `<div class="mv-wf"><canvas></canvas></div><div class="mv-pass"></div><div class="mv-tune"></div><div class="mv-lbl"></div>` +
        `<div class="mv-badge"></div><div class="mv-off" hidden><span></span><small></small></div></div>`;
      const q = (s) => b.querySelector(s);
      this.axis = q(".axis"); this.sp = q(".mv-spec canvas"); this.cv = q(".mv-wf canvas"); this.wrap = q(".mv-wf");
      this.pass = q(".mv-pass"); this.tune = q(".mv-tune"); this.lbl = q(".mv-lbl"); this.bdg = q(".mv-badge"); this.off = q(".mv-off");
      this.cv.width = N; this.cv.height = 1;
      scope.append(b);
      this.gl = new WfGL(this.cv, () => LUT);
      this.ctx = this.cv.getContext("2d");
      this.row = new ImageData(N, 1);
      this.v = null; this.q = [];
      this.onWf = (e) => this.event(JSON.parse(e.data));
      this.onState = () => { if (shown) this.info(); };
      b.addEventListener("click", () => { if (this.v) selectVfo(this.v); });
      // another size: the axis and the picture again (once a frame while the window is being resized)
      new ResizeObserver(() => { if (this.v && shown) { this.sig = ""; this.stale = true; later(); } }).observe(b);
    }
    set(v) {
      if (v === this.v) return;
      if (this.v) {
        this.v.bus.removeEventListener("wf", this.onWf);
        for (const k of ["status", "down"]) this.v.bus.removeEventListener(k, this.onState);
      }
      this.v = v;
      this.q.length = 0;
      this.view = this.fl = this.spec = this.acc = null;
      this.play = 0; this.jit = 30; this.sig = "";
      this.stale = true;                       // the picture is built from the history of the VFO
      this.box.hidden = !v;
      if (!v) return;
      v.bus.addEventListener("wf", this.onWf);
      for (const k of ["status", "down"]) v.bus.addEventListener(k, this.onState);
    }
    /** The colour floor from the average of the rows of an event: its 20 % point, smoothed (as wfFloorAdd). */
    floorAdd(all, n) {
      const w = all.length / n, hist = new Uint32Array(256);
      for (let j = 0; j < w; j++) {
        let s = 0;
        for (let i = 0; i < n; i++) s += all[i * w + j];
        hist[(s / n) | 0]++;
      }
      let p = 0;
      for (let k = Math.floor(w * 0.2); p < 255 && k >= hist[p]; p++) k -= hist[p];
      this.fl = this.fl === null ? p : this.fl * 0.95 + p * 0.05;
    }
    /** Bottom of the waterfall colours and their range in units of the rows (as colorRange). */
    range() {
      const step = this.v.st.wf.db_step;
      return [this.fl + (Number($("wfShift").value) - 3) / step, Number($("wfRange").value) / step];
    }
    /** Adds a row (its own centre and span) to the sums of the points of this view. */
    add(acc, a, c, span) {
      const V = this.view, m = a.length;
      if (m === N && Math.abs(span - V.span) < 1) {
        const off = Math.round(((c - V.c) / span) * N);
        for (let j = Math.max(0, off), e = Math.min(N, N + off); j < e; j++) { acc.sum[j] += a[j - off]; acc.cnt[j]++; }
      } else {
        const k = (V.span / span) * (m / N), i0 = ((V.c - V.span / 2 - (c - span / 2)) / span) * m;
        for (let j = 0; j < N; j++) {
          const i = Math.floor(i0 + (j + 0.5) * k);
          if (i >= 0 && i < m) { acc.sum[j] += a[i]; acc.cnt[j]++; }
        }
      }
      acc.rows++;
    }
    colours(acc, d, o) {
      const [lo, rng] = this.range();
      for (let j = 0; j < N; j++, o += 4) {
        const c = acc.cnt[j] ? wfCon[Math.max(0, Math.min(255, Math.round(((acc.sum[j] / acc.cnt[j] - lo) / rng) * 255)))] : 0;
        d[o] = LUT[c]; d[o + 1] = LUT[c + 1]; d[o + 2] = LUT[c + 2]; d[o + 3] = 255;
      }
    }
    /** The whole picture from the rows the page keeps of the VFO: shown (again), another zoom, another size. */
    build() {
      const v = this.v, last = v.rows[v.rows.length - 1];
      this.stale = false;
      this.q.length = 0; this.play = 0; this.acc = null;
      const H = Math.max(60, Math.min(2400, Math.round((this.wrap.clientHeight || 200) * scale())));
      this.gl.flat();
      if (this.cv.height !== H) this.cv.height = H;
      this.ctx.fillStyle = wfBg();
      this.ctx.fillRect(0, 0, N, H);
      if (!last || !v.st || !v.st.wf) { this.view = null; this.info(); return; }
      if (!this.view || Math.abs(this.view.span - last.span) >= 1) this.spec = null;
      this.view = { c: last.c, span: last.span };
      if (this.fl === null) this.floorAdd(b64Bytes(last.row), last.n || 1);
      const rate = wfSpeed / 2, every = rate < 1 ? Math.round(1 / rate) : 1, h = Math.max(1, rate);
      const img = this.ctx.getImageData(0, 0, N, H), d = img.data;
      let acc = newAcc(), y = 0;
      for (let k = v.rows.length - 1; k >= 0 && y < H; k--) {      // newest first
        const ev = v.rows[k], n = ev.n || 1;
        const own = Math.abs(ev.span - last.span) < 1 || !ev.full;
        const all = b64Bytes(own ? ev.row : ev.full), w = all.length / n;
        for (let i = n - 1; i >= 0 && y < H; i--) {
          this.add(acc, all.subarray(i * w, (i + 1) * w), own ? ev.c : ev.fc, own ? ev.span : ev.fspan);
          if (acc.rows < every) continue;
          this.colours(acc, d, y * N * 4);
          for (let z = 1; z < h && y + z < H; z++) d.copyWithin((y + z) * N * 4, y * N * 4, (y + 1) * N * 4);
          y += h;
          acc = newAcc();
        }
      }
      this.ctx.putImageData(img, 0, 0);
      this.gl.later();
      this.info();
    }
    /** The section moved: the picture and the curve with it, by whole points. */
    move(c) {
      const V = this.view, dx = Math.round(((c - V.c) / V.span) * N);
      if (!dx) return;
      this.gl.flat();
      const H = this.cv.height, img = this.ctx.getImageData(0, 0, N, H);
      this.ctx.fillStyle = wfBg();
      this.ctx.fillRect(0, 0, N, H);
      this.ctx.putImageData(img, -dx, 0);
      V.c += (dx * V.span) / N;
      this.acc = null;
      if (this.spec) this.spec = this.spec.map((_, j) => this.spec[j + dx] ?? this.fl);
    }
    /** Rows of the VFO came (a "wf" event; v.rows has them already). Played out evenly a little later, as onRows. */
    event(ev) {
      if (!shown || wfInvisible()) { this.stale = true; this.q.length = 0; return; }
      if (!this.v.st || !this.v.st.wf) return;
      const n = ev.n || 1, all = b64Bytes(ev.row), w = all.length / n;
      this.floorAdd(all, n);
      if (this.stale || !this.view || Math.abs(ev.span - this.view.span) >= 1) this.build();
      else if (Math.abs(ev.c - this.view.c) > this.view.span / N / 2) this.move(ev.c);
      const now = performance.now(), dt = 1000 / ((this.v.st.wf.rows_per_s || 15.625) * n);
      const lag = Math.min(400, 40 + 3 * this.jit), miss = now + lag - this.play;
      if (!this.play || Math.abs(miss) > 600) { this.play = now + lag; this.jit = 30; }
      else { this.jit += 0.05 * (Math.abs(miss) - this.jit); this.play += 0.03 * miss; }
      for (let i = 0; i < n; i++) this.q.push({ a: all.subarray(i * w, (i + 1) * w), c: ev.c, span: ev.span, n, due: this.play + i * dt });
      this.play += n * dt;
      later();
    }
    /** One row into the waterfall and the curve. */
    line({ a, c, span, n }) {
      if (Math.abs(span - this.view.span) >= 1 || a.length !== N) return;
      const rate = wfSpeed / 2, every = rate < 1 ? Math.round(1 / rate) : 1, h = Math.min(Math.max(1, rate), this.cv.height);
      this.add(this.acc = this.acc || newAcc(), a, c, span);
      if (this.acc.rows >= every) {
        this.colours(this.acc, this.row.data, 0);
        this.acc = null;
        if (!this.gl.put(this.row, h)) {       // WEBGL off: the picture moved down in 2D
          const H = this.cv.height;
          this.ctx.drawImage(this.cv, 0, 0, N, H - h, 0, h, N, H - h);
          for (let y = 0; y < h; y++) this.ctx.putImageData(this.row, 0, y);
        }
      }
      const off = Math.round(((c - this.view.c) / span) * N), k = 1 - Math.pow(0.6, 1 / n);
      if (!this.spec) this.spec = Float32Array.from(a);
      const s = this.spec;
      for (let j = Math.max(0, off), e = Math.min(N, N + off); j < e; j++) s[j] += k * (a[j - off] - s[j]);
      this.dirty = true;
    }
    /** The curve with its grid: background and colours of SPECTRUM SETTINGS (no photo, glow or 3D). */
    curve() {
      this.dirty = false;
      const [g, w, h] = fitCanvas(this.sp), s = this.spec, sc = specColors(), V = this.view;
      const bg = g.createLinearGradient(0, 0, 0, h);
      sc.bg.forEach((c, i) => bg.addColorStop([0, 0.6, 1][i], c));
      g.fillStyle = bg;
      g.fillRect(0, 0, w, h);
      if (!s || !V || !this.v.st) return;
      const wf = this.v.st.wf, lo = this.range()[0] + (specZero - 3) / wf.db_step, top = lo + 55 / wf.db_step;
      const y = (x) => h - ((x - lo) / (top - lo)) * h, f0 = V.c - V.span / 2, st0 = niceStep(V.span);
      g.lineWidth = 1;
      g.strokeStyle = "rgba(255,255,255,.11)";
      g.fillStyle = "rgba(225,225,225,.55)";
      g.font = "10px ui-monospace, Consolas, monospace";
      g.beginPath();
      for (let f = Math.ceil(f0 / st0) * st0; f <= f0 + V.span; f += st0) {
        const x = Math.round(((f - f0) / V.span) * w) + 0.5;
        g.moveTo(x, 0); g.lineTo(x, h);
      }
      const dLo = wf.db_min + lo * wf.db_step, dHi = wf.db_min + top * wf.db_step, dS = h < 130 ? 20 : 10;
      for (let db = Math.ceil(dLo / dS) * dS; db < dHi; db += dS) {
        const yy = Math.round(y((db - wf.db_min) / wf.db_step)) + 0.5;
        g.moveTo(0, yy); g.lineTo(w, yy);
        g.fillText(`${db} dB`, 6, yy - 3);
      }
      g.stroke();
      g.beginPath();
      for (let i = 0; i < N; i++) g.lineTo((i / (N - 1)) * w, y(s[i]));
      g.strokeStyle = sc.line;
      g.lineWidth = 1.3;
      g.stroke();
      g.lineTo(w, h); g.lineTo(0, h); g.closePath();
      g.fillStyle = hexA(sc.line, 0.18);
      g.fill();
    }
    /** Scale, passband, label, state: drawn only when something of it changed. */
    info() {
      const v = this.v, s = v.st, V = this.view;
      const bad = !v.online ? ["OFFLINE", v.st ? "connection to the VFO server lost" : "waiting for the receiver"]
        : !s ? ["WAIT", "waiting for the receiver"] : s.error ? ["NO SDR", s.error]
        : s.status === "no source" ? ["NO SDR", "no SDR assigned to this VFO"]
        : s.status !== "running" ? [String(s.status || "wait").toUpperCase(), ""] : null;
      const bw = s && (s.bandwidth && s.bandwidth[s.mode] || 3000), mode = s && (s.dab ? "DAB" : s.mode);
      const sig = [v.name, bad, V && V.c, V && V.span, s && s.tune_hz, bw, mode, specShowBandplan, this.box.clientWidth].join("|");
      if (sig === this.sig) return;
      this.sig = sig;
      this.bdg.textContent = `VFO ${v.name}`;
      this.off.hidden = !bad;
      if (bad) {
        this.off.children[0].textContent = bad[0];
        this.off.children[1].textContent = this.off.children[1].title = bad[1];
      }
      const view = V || (s && s.sample_rate ? { c: s.center_hz, span: s.sample_rate } : null);
      this.drawAxis(view);
      if (!V || bad) { this.spec = null; this.curve(); }
      const f = s && s.tune_hz, x = view && f ? (((f - view.c) / view.span) + 0.5) * 100 : -1;
      const seen = x >= 0 && x <= 100;
      this.pass.hidden = this.tune.hidden = this.lbl.hidden = !seen;
      if (!seen) return;
      const usb = mode === "USB" || mode === "FREEDV";
      const a = usb ? 300 : mode === "LSB" ? -bw : -bw / 2, b = usb ? bw : mode === "LSB" ? -300 : bw / 2;
      this.pass.style.left = `${x + (a / view.span) * 100}%`;
      this.pass.style.width = `${((b - a) / view.span) * 100}%`;
      this.tune.style.left = `${x}%`;
      const { txt, unit } = freqDigits(f);
      this.lbl.textContent = `${txt.trim()} ${unit}\n${mode}${s.dab ? "" : ` · ${fmtBw(bw)}`}`;
      this.lbl.style.left = `clamp(60px, ${x}%, calc(100% - 60px))`;
    }
    drawAxis(V) {
      const [g, w, h] = fitCanvas(this.axis), base = h - AXIS_STRIP;
      g.clearRect(0, 0, w, h);
      if (!V) return;
      const f0 = V.c - V.span / 2, f1 = f0 + V.span, X = (f) => ((f - f0) / V.span) * w;
      g.font = "bold 10px system-ui, sans-serif";
      g.textAlign = "center";
      g.textBaseline = "middle";
      for (const [a, b, label, kind] of specShowBandplan ? BANDPLAN : []) {
        if (b < f0 || a > f1) continue;
        const [bg, strip, ink] = BANDPLAN_STYLES[kind], x0 = Math.max(0, X(a)), x1 = Math.min(w, X(b));
        g.fillStyle = bg; g.fillRect(x0, 0, x1 - x0, base);
        g.fillStyle = strip; g.fillRect(x0, base, x1 - x0, AXIS_STRIP);
        if (x1 - x0 > g.measureText(label).width + 8) { g.fillStyle = ink; g.fillText(label, (x0 + x1) / 2, h - AXIS_STRIP / 2 + 0.5); }
      }
      const s = niceStep(V.span), dec = s >= 1e5 ? 1 : s >= 1e4 ? 2 : s >= 1e3 ? 3 : 4;
      g.font = "13px ui-monospace, Consolas, monospace";
      g.strokeStyle = "rgba(255,255,255,.4)";
      g.fillStyle = "#d6d8dc";
      for (let f = Math.ceil(f0 / s) * s; f <= f1; f += s) {
        const x = Math.round(X(f)) + 0.5;
        g.beginPath(); g.moveTo(x, base - 5); g.lineTo(x, base); g.stroke();
        if (x > 30 && x < w - 30) g.fillText(fmtMHz(f, dec), x, base / 2);
      }
    }
  }
  const newAcc = () => ({ sum: new Float32Array(N), cnt: new Uint16Array(N), rows: 0 });

  // ---------- one animation frame loop for all tiles, only while rows wait ----------
  function later() { if (!raf) raf = requestAnimationFrame(frame); }
  function frame() {
    raf = 0;
    if (!shown || wfInvisible()) return;
    const now = performance.now(), curves = now - specAt >= SPEC_MS;
    let more = false;
    if (curves) specAt = now;
    for (const t of tiles) {
      if (!t.v) continue;
      try {
        if (t.stale) t.build();
        while (t.q.length && t.q[0].due <= now) t.line(t.q.shift());
        if (t.dirty && curves) t.curve();
      } catch (e) { t.q.length = 0; console.error("multi VFO:", e); }   // one bad row must not stop the others
      more = more || t.q.length > 0 || t.dirty;
    }
    if (more) later();
  }

  // the window resized: the page may only be scaled otherwise (uiScale), which no ResizeObserver sees
  window.addEventListener("resize", () => {
    for (const t of tiles) if (t.v) { t.sig = ""; t.stale = true; }
    if (shown) later();
  });

  // ---------- the places ----------
  function place(e, [x, y, w, h]) {
    e.style.left = `${x}%`; e.style.top = `${y}%`; e.style.width = `${w}%`; e.style.height = `${h}%`;
  }
  /** Puts the selected VFO and the tiles into their places, or ends the view. */
  function layout() {
    const on = !MAP_ONLY && !!slots && slots.length > 1 && bodyTab === "scope", rects = on ? RECTS[slots.length] : [];
    const before = scope.classList.contains("mv") ? scope.style.cssText : "";
    shown = window.mvShown = on;
    scope.classList.toggle("mv", on);
    badge.hidden = !on;
    // a VFO that stays keeps its tile (its picture need not be built again)
    const want = on ? slots.filter((n) => n !== cur) : [];
    for (const t of tiles) if (t.v && !(want.includes(t.v.name) && vfoOf(t.v.name) === t.v)) t.set(null);
    for (const n of want) {
      let t = tiles.find((x) => x.v && x.v.name === n);
      if (!t) {
        t = tiles.find((x) => !x.v);
        if (!t) tiles.push(t = new Tile());
        t.set(vfoOf(n));
      }
      place(t.box, rects[slots.indexOf(n)]);
      later();
    }
    frames.forEach((f, i) => {
      f.hidden = !rects[i];
      if (!rects[i]) return;
      place(f, rects[i]);
      f.classList.toggle("l", rects[i][0] > 0);
      f.classList.toggle("t", rects[i][1] > 0);
    });
    if (on) {
      badge.textContent = `VFO ${cur}`;
      rects[slots.indexOf(cur)].forEach((p, i) => scope.style.setProperty(`--mv-${"xywh"[i]}`, `${p}%`));
    }
    if ((on ? scope.style.cssText : "") !== before) {   // the main spectrum has another place or size
      resizeWaterfall();
      requestAnimationFrame(() => requestAnimationFrame(() => { drawSpectrum(); drawOverlays(); }));   // fitCanvas knows the new size by then
    }
  }
  /** The keys A–H in the head (layoutb.js). */
  function keys() {
    for (const k of document.querySelectorAll("#lbVfos .key")) {
      k.toggleAttribute("data-mv", !!slots && slots.length > 1 && k.dataset.vfo !== cur && slots.includes(k.dataset.vfo));
    }
  }
  /** The VFOs or the selected VFO changed (called often, by renderVfoKeys): the slots follow. */
  function sync() {
    if (MAP_ONLY || !active || !active.name || vfos.some((v) => !v.bus)) return;   // no bus yet: the page is starting
    const was = `${cur}|${slots}`;
    if (!slots) slots = (recall("mvSlots") || "").split(",").filter(Boolean).slice(0, MAX);
    slots = slots.filter((n) => vfoOf(n));
    if (!slots.includes(active.name)) {        // not shown: it takes the place of the VFO left
      const i = slots.indexOf(cur);
      if (slots.length) slots[Math.max(0, i)] = active.name; else slots.push(active.name);
    }
    cur = active.name;
    if (`${cur}|${slots}` !== was) { save(); layout(); }
    keys();
  }
  const save = () => store("mvSlots", slots.length > 1 ? slots.join(",") : "");

  function toggle(name) {
    sync();
    if (!slots || !vfoOf(name) || name === cur) return;
    if (slots.includes(name)) slots = slots.filter((n) => n !== name);
    else if (slots.length >= MAX) { adError(`${MAX} VFOs are shown already: right click on a blue VFO key takes one away`); return; }
    else {
      slots.push(name);
      if (bodyTab !== "scope") setBodyTab("scope");
    }
    save();
    layout();
    keys();
  }
  $("lbVfos").addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const k = e.target.closest(".key");
    if (k && !k.disabled) toggle(k.dataset.vfo);
  });

  // ---------- called by app.js ----------
  window.mvKeys = sync;                                    // renderVfoKeys, selectVfo
  window.mvBodyTab = () => { if (slots) layout(); };       // setBodyTab
  /** selectVfo: while the view is shown the SPECTRUM tab stays (a decoder of the VFO does not open its tab). */
  window.mvKeepTab = () => (shown ? "scope" : undefined);
  sync();
})();
