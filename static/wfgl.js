"use strict";
// WebGL2 waterfalls (WATERFALL SETTINGS › WEBGL), one module for every waterfall of the app.
// A waterfall keeps its 2D canvas as the store of its picture (the source of truth: everything that reads or redraws
// the picture keeps working on it), but a new row no longer moves the whole picture down by a row (a copy of the whole
// canvas per row, most of the waterfall's browser CPU): the rows go into the canvas as a ring (WfRing), one line each,
// and a WebGL2 canvas in its place shows the ring from its newest line down (WfGL: the ring as a texture on the graphics
// card, one texture line uploaded per row, the picture drawn in one quad). Rare changes of the whole picture (zoom,
// a moved section, a new height, a replay) call flat() first: the ring is turned back so the newest row is on top again
// (two copies, once), the 2D code does its work as before, and the next frame uploads the whole picture once.
// Without WebGL2, or with WEBGL off, the waterfalls draw as before (2D, the picture moved down per row).
// Cost: on, per row one line of the 2D canvas and of the texture (~0.02 ms); one quad drawn on the graphics card every
// frame while a new row slides in (SMOOTH: with rows coming, all the time, 60 Hz). Memory: the texture = the size of the 2D canvas (RGBA, e.g. 2048 × 550 = 4.5 MB of video memory).

(() => {
  let on = recall("wfGl") !== "0";
  const all = [];                                  // the waterfalls using the module: { setOn(b) }

  /** A 2D canvas used as a ring of rows: line `head` holds the newest row, the older ones follow below it (wrapping). */
  class WfRing {
    constructor(cv) { this.cv = cv; this.ctx = cv.getContext("2d"); this.head = 0; this.tmp = null; }
    /** h lines of a one-line ImageData on top of the ring (the oldest h lines dropped). */
    put(row, h, line) {
      const H = this.cv.height;
      for (let y = 0; y < h; y++) {
        this.head = (this.head - 1 + H) % H;
        this.ctx.putImageData(row, 0, this.head);
        if (line) line(this.head);
      }
    }
    /** Turns the ring back so the newest row is line 0 again (before any other work on the picture). */
    flat() {
      if (!this.head) return false;
      const cv = this.cv, W = cv.width, H = cv.height, k = this.head;
      this.head = 0;
      if (k >= H) return true;                      // the canvas got smaller (cleared): nothing to keep
      const t = this.tmp || (this.tmp = document.createElement("canvas"));
      if (t.width !== W || t.height !== H) { t.width = W; t.height = H; }
      const tc = t.getContext("2d");
      tc.drawImage(cv, 0, k, W, H - k, 0, 0, W, H - k);
      tc.drawImage(cv, 0, 0, W, k, 0, H - k, W, k);
      this.ctx.drawImage(t, 0, 0);
      return true;
    }
  }

  const VS = `#version 300 es
  in vec2 aP;
  void main() { gl_Position = vec4(aP, 0.0, 1.0); }`;
  // A waterfall wider (2048 points) than its place on the screen is squeezed here, not by the browser (which blends
  // neighbours: a one-point carrier faded): each screen column shows the strongest of its points (PEAK). Which is the
  // strongest is told by uRank, colour -> index in the palette (32 × 32 × 32, nearest palette colour), so palettes whose
  // top end is darker (Turbo, Navy) are not misread by their brightness. Without a palette: every point, as before.
  const FS = `#version 300 es
  precision highp float;
  precision highp sampler3D;
  uniform sampler2D uTex; uniform sampler3D uRank;
  uniform int uHead; uniform int uH; uniform int uW; uniform int uOut; uniform bool uPeak; uniform float uSh;
  uniform float uU0; uniform float uUs; uniform vec3 uBg;   // ZOOM GLIDE: screen 0..1 -> picture uU0 + s × uUs
  out vec4 o;
  float rank(vec3 c) { return texture(uRank, c * (31.0 / 32.0) + 1.0 / 64.0).r; }
  vec4 pick(int x0, int x1, int y) {
    vec4 best = texelFetch(uTex, ivec2(x0, y), 0);
    if (uPeak) {
      float br = rank(best.rgb);
      for (int x = x0 + 1; x < x1 && x < x0 + 32; x++) {
        vec4 c = texelFetch(uTex, ivec2(x, y), 0);
        float r = rank(c.rgb);
        if (r > br) { br = r; best = c; }
      }
    }
    return best;
  }
  void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    int x0, x1;
    if (uUs == 1.0 && uU0 == 0.0) { x0 = p.x * uW / uOut; x1 = max(x0 + 1, (p.x + 1) * uW / uOut); }
    else {   // ZOOM GLIDE: the picture stretched / squeezed to the zoom shown, outside it the background
      float t0 = uU0 + float(p.x) / float(uOut) * uUs, t1 = uU0 + float(p.x + 1) / float(uOut) * uUs;
      if (t1 <= 0.0 || t0 >= 1.0) { o = vec4(uBg, 1.0); return; }
      x0 = clamp(int(floor(t0 * float(uW))), 0, uW - 1);
      x1 = clamp(int(floor(t1 * float(uW))), x0 + 1, uW);
    }
    // SMOOTH: the picture is drawn uSh lines higher (uSh: the part of the newest rows not slid in yet), between two lines
    // blended, so it moves a little every frame instead of a whole line now and then
    float yy = min(float(uH - 1 - p.y) + uSh, float(uH - 1));   // screen line from the top (+ shift) -> ring line
    int y0 = int(floor(yy));
    float fr = yy - float(y0);
    vec4 a = pick(x0, x1, (y0 + uHead) % uH);
    o = fr > 0.004 ? mix(a, pick(x0, x1, (min(y0 + 1, uH - 1) + uHead) % uH), fr) : a;
  }`;

  /** colour (5 bits each) -> index of the nearest colour of the palette lut (256 × RGB), for uRank. ~30 ms, once. */
  function rankTable(lut) {
    const out = new Uint8Array(32 * 32 * 32);
    for (let b = 0, i = 0; b < 32; b++) {
      for (let g = 0; g < 32; g++) {
        for (let r = 0; r < 32; r++, i++) {
          const R = (r * 255) / 31, G = (g * 255) / 31, B = (b * 255) / 31;
          let best = 0, bd = Infinity;
          for (let k = 0; k < 256; k++) {
            const dr = lut[k * 3] - R, dg = lut[k * 3 + 1] - G, db = lut[k * 3 + 2] - B, d = dr * dr + dg * dg + db * db;
            if (d < bd) { bd = d; best = k; }
          }
          out[i] = best;
        }
      }
    }
    return out;
  }

  /** A waterfall shown by WebGL2: the 2D canvas `src` stays the store (as a ring), a GL canvas is shown in its place.
   *  palette: () => the palette's LUT (256 × RGB) for the PEAK squeeze, null = none (every point, the browser scales). */
  class WfGL {
    constructor(src, palette = null) {
      this.src = src;
      this.palette = palette; this.lutSeen = null;
      this.ring = new WfRing(src);
      this.cv = null; this.gl = null; this.ok = false;
      this.full = true; this.texW = 0; this.texH = 0; this.raf = 0;
      // SMOOTH: a new row does not push the picture down by a whole line at once; it slides in over the time of one line
      // (lineMs, measured from the rows coming), drawn every frame (60 Hz) while some of it is still to slide (sh lines)
      this.sh = 0; this.lineMs = 0; this.putAt = 0; this.frameAt = 0;
      this.mapFn = null;                                // ZOOM GLIDE: () => [u0, us, [r, g, b]] or null (set by app.js)
      this.frame = () => {
        this.raf = 0; this.slide(); this.draw();
        if (this === window.wfGl && typeof spec3dFrame === "function") spec3dFrame();   // the 3D SPECTRUM glides with it
        if (this.sh > 0) this.later();
      };
      all.push(this);
      this.setOn(on);
    }
    setOn(b) {
      if (!b) {
        this.ring.flat();                           // the 2D path draws on a picture with the newest row on top
        if (this.cv) this.cv.style.display = "none";
        this.src.style.display = "";
        this.ok = false;
        return;
      }
      if (!this.cv) {
        const cv = this.cv = document.createElement("canvas");
        cv.id = this.src.id ? this.src.id + "Gl" : "";
        cv.className = this.src.className;
        cv.style.cssText = this.src.style.cssText;
        this.src.after(cv);
        cv.addEventListener("webglcontextlost", (e) => { e.preventDefault(); this.ok = false; });
        cv.addEventListener("webglcontextrestored", () => { this.init(); this.later(); });
        // PEAK: the canvas has as many points as its place on the screen; a new size is drawn at once
        // (its width kept here: clientWidth read every frame could make the browser lay out the page again)
        if (this.palette && window.ResizeObserver) {
          new ResizeObserver(() => { this.cssW = cv.clientWidth; this.later(); }).observe(cv);
        }
      }
      this.init();
      if (!this.ok) { this.setOn(false); return; }  // no WebGL2: the 2D path
      this.cv.style.display = "";
      this.src.style.display = "none";
      this.full = true;
      this.later();
    }
    init() {
      this.ok = false;
      const gl = this.gl = this.gl || this.cv.getContext("webgl2", { alpha: false, antialias: false, depth: false, preserveDrawingBuffer: true });
      if (!gl || gl.isContextLost()) return;
      const sh = (type, s) => {
        const o = gl.createShader(type);
        gl.shaderSource(o, s); gl.compileShader(o);
        if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o));
        return o;
      };
      try {
        const p = gl.createProgram();
        gl.attachShader(p, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, FS));
        gl.bindAttribLocation(p, 0, "aP");
        gl.linkProgram(p);
        if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
        gl.useProgram(p);
        this.uHead = gl.getUniformLocation(p, "uHead"); this.uH = gl.getUniformLocation(p, "uH");
        this.uW = gl.getUniformLocation(p, "uW"); this.uOut = gl.getUniformLocation(p, "uOut");
        this.uPeak = gl.getUniformLocation(p, "uPeak"); this.uSh = gl.getUniformLocation(p, "uSh");
        this.uU0 = gl.getUniformLocation(p, "uU0"); this.uUs = gl.getUniformLocation(p, "uUs"); this.uBg = gl.getUniformLocation(p, "uBg");
        gl.uniform1i(gl.getUniformLocation(p, "uTex"), 0);
        gl.uniform1i(gl.getUniformLocation(p, "uRank"), 1);
        this.rank = gl.createTexture();                  // colour -> palette index (PEAK), filled by draw()
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_3D, this.rank);
        for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_3D, k, gl.NEAREST);
        for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, gl.TEXTURE_WRAP_R]) gl.texParameteri(gl.TEXTURE_3D, k, gl.CLAMP_TO_EDGE);
        this.lutSeen = null;
        gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
        this.tex = gl.createTexture();
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, this.tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
        this.texW = this.texH = 0;
        this.full = true;
        this.ok = true;
      } catch (e) {
        console.warn("wfgl: WebGL2 waterfall off:", e.message);
      }
    }
    /** Is the waterfall drawn by WebGL now (else the caller draws in 2D as before)? */
    on() { return this.ok; }
    /** A new row (one-line ImageData) h lines high on top of the waterfall. false: not drawn here (2D path). */
    put(row, h) {
      if (!this.ok) return false;
      const gl = this.gl, sub = !this.full && this.texW === this.src.width && this.texH === this.src.height;
      this.ring.put(row, h, sub ? (y) => gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, y, row.width, 1, gl.RGBA, gl.UNSIGNED_BYTE, row.data) : null);
      const now = performance.now(), iv = now - this.putAt;
      if (this.putAt && iv < 1000) this.lineMs = this.lineMs ? this.lineMs * 0.9 + (0.1 * iv) / h : iv / h;
      this.putAt = now;
      if (!this.raf) this.frameAt = now;               // the slide starts now (not from a frame long ago)
      this.sh = Math.min(this.sh + h, h + 1);           // at most one line behind the rows that came
      this.later();
      return true;
    }
    /** SMOOTH: what is left to slide in after the time since the last frame (a little faster while more is left, so
     *  rows that come early or late neither pile up nor leave it standing long). */
    slide() {
      const now = performance.now(), dt = now - (this.frameAt || now);
      this.frameAt = now;
      if (!(this.lineMs > 0)) { this.sh = 0; return; }
      this.sh = Math.max(0, this.sh - (dt * (0.85 + 0.15 * this.sh)) / this.lineMs);
    }
    /** Before any other work on the 2D picture: the newest row back on top; the whole picture uploaded in the next frame. */
    flat() {
      if (!this.ok) return;
      this.ring.flat();
      this.full = true;
      this.sh = 0;                                      // the whole picture changes: nothing slides
      this.later();
    }
    later() { if (!this.raf && this.ok) this.raf = requestAnimationFrame(this.frame); }
    draw() {
      if (!this.ok) return;
      const gl = this.gl, s = this.src, W = s.width, H = s.height;
      if (!W || !H) return;
      if (this.full || this.texW !== W || this.texH !== H) {
        if (this.ring.head >= H) this.ring.head = 0;
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, s);
        this.texW = W; this.texH = H; this.full = false;
      }
      // PEAK: as many columns as screen points when that is fewer than the waterfall's points
      const lut = this.palette && this.palette();
      if (lut && lut !== this.lutSeen) {
        gl.activeTexture(gl.TEXTURE1);
        gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8, 32, 32, 32, 0, gl.RED, gl.UNSIGNED_BYTE, rankTable(lut));
        gl.activeTexture(gl.TEXTURE0);
        this.lutSeen = lut;
      }
      if (this.cssW === undefined) this.cssW = this.cv.clientWidth;
      const px = Math.round(this.cssW * (window.devicePixelRatio || 1) * (typeof uiScale === "number" ? uiScale : 1));
      const out = lut && px > 0 && px < W ? px : W;
      if (this.cv.width !== out || this.cv.height !== H) { this.cv.width = out; this.cv.height = H; }
      gl.viewport(0, 0, out, H);
      gl.uniform1i(this.uHead, this.ring.head);
      gl.uniform1i(this.uH, H);
      gl.uniform1i(this.uW, W);
      gl.uniform1i(this.uOut, out);
      gl.uniform1i(this.uPeak, out < W ? 1 : 0);
      gl.uniform1f(this.uSh, this.sh);
      // ZOOM GLIDE (app.js wfGlideMap): [u0, us, bg] while the zoom shown is not yet the zoom of the rows, else null
      const m = this.mapFn && this.mapFn();
      gl.uniform1f(this.uU0, m ? m[0] : 0);
      gl.uniform1f(this.uUs, m ? m[1] : 1);
      if (m) gl.uniform3f(this.uBg, ...m[2]);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
  }
  window.WfRing = WfRing;
  window.WfGL = WfGL;
  window.wfGlWanted = () => on;

  // ---------- the switch in WATERFALL SETTINGS (for all waterfalls) ----------
  $("wfCfg").querySelector(".wf-cfg-panel").insertAdjacentHTML("beforeend",
    `<label class="wf-cfg-row" title="WEBGL: the waterfalls are drawn by the graphics card (WebGL2): a new row no longer moves the whole picture, so they need less CPU of the browser. Off: the 2D drawing as before (for comparison, or if the graphics card makes trouble). For all waterfalls of this browser"><span><input type="checkbox" id="wfGlOn"> WEBGL</span><span id="wfGlNote" class="value"></span></label>`);
  const note = () => {
    const w = all[0];
    $("wfGlNote").textContent = !on ? "2D" : w && !w.ok ? "no WebGL2" : "GPU";
  };
  $("wfGlOn").checked = on;
  $("wfGlOn").addEventListener("change", (e) => {
    on = e.target.checked;
    store("wfGl", on ? "1" : "0");
    for (const w of all) w.setOn(on);
    if (typeof wfFullRing === "function") wfFullRing(on);
    note();
  });

  // the main waterfall (app.js draws its rows through window.wfGl)
  window.wfGl = new WfGL(wfCanvas, () => LUT);   // its palette (app.js) for the PEAK squeeze
  note();
})();
