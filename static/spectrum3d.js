"use strict";
// 3D SPECTRUM (SPECTRUM SETTINGS › 3D SPECTRUM): the spectrum as a surface in perspective, the newest row in front, the
// older ones running away to the back; the height is the level on the scale of the 2D spectrum (its dB bar), the colour
// the waterfall scheme over the waterfall colour range (with its contrast), so it matches the waterfall under it.
// The front row spans the whole width on the same frequency axis as the 2D spectrum, so the overlays (passband, marks,
// memories) and click / drag tuning stay as they are.
// WebGL2: the rows sit in a float texture on the graphics card (one row written per spectrum event, nothing else is
// uploaded); the grid, the perspective, the colours and the fog are drawn there. Each row keeps its centre and span, so
// a moved or zoomed view shows the history where it belongs. Loaded after app.js, uses its globals ($, st, spec, imgC,
// view, specScale, colorRange, LUT, wfCon, wfBg, store, recall).
// Cost: nothing while off (no canvas, no GL context work); on: one texture row a spectrum event and one draw a frame of the
// WebGL waterfall (60 Hz while it slides, spec3dFrame; else one a waterfall
// line; ~0.1 ms of the main thread each, measured), so the surface glides with the waterfall.

(() => {
  const ROWS_SET = [48, 64, 96, 128, 160];
  const P_D = 0.43, P_K = 3.3, HS = 1.3;          // the perspective and the height (uD, uK, uHs of the vertex shader)
  /** The line of a frequency over the surface at the level of the noise (the colour floor of the waterfall): x (0..1
   *  of the width at the front row) → [[x, y] front, [x, y] back] as parts of the canvas (y from the top), as the vertex
   *  shader puts them (hoverline.js). */
  window.spec3dFloor = (u) => {
    // the level: the median of the front row (its rows are the maximum of the events, a little above the waterfall's
    // colour floor), so the line lies on the surface up to its back edge; worked out only while the line is shown
    let h = 0, v = floor;
    if (acc && acc.length) { const s = Float32Array.from(acc).sort(); v = s[s.length >> 1]; }
    if (st && v != null) { const { lo, top } = specScale(); h = Math.max(0, Math.min(1, (v - lo) / (top - lo))); }
    const at = (d) => {
      const p = 1 / (1 + d * P_D);
      return [0.5 + (u - 0.5) * p, (1 - (-1 + (1 - p) * P_K + h * HS * p)) / 2];
    };
    return [at(0), at(1)];
  };
  let on = recall("spec3d") === "1";
  let rows = ROWS_SET.includes(Number(recall("spec3dRows"))) ? Number(recall("spec3dRows")) : 96;

  // ---------- the settings in SPECTRUM SETTINGS ----------
  const panel = $("specCfg").querySelector(".wf-cfg-panel");
  panel.insertAdjacentHTML("beforeend",
    `<label class="wf-cfg-row" title="3D SPECTRUM: the spectrum as a surface in perspective, the newest row in front and the older ones behind it; colours of the waterfall scheme. Needs WebGL2 (graphics card)"><span><input type="checkbox" id="spec3dOn"> 3D SPECTRUM</span><span id="spec3dNote" class="value"></span></label>` +
    `<div class="wf-cfg-row" title="DEPTH: how finely the 3D surface divides its history; the whole depth is the time of the shown waterfall, so a signal leaves the 3D view as it leaves the waterfall"><span>3D depth</span><span id="spec3dRowsText" class="value"></span></div>` +
    `<input id="spec3dRows" type="range" min="0" max="${ROWS_SET.length - 1}" step="1">`);
  const chk = $("spec3dOn"), depth = $("spec3dRows");
  chk.checked = on;
  depth.value = ROWS_SET.indexOf(rows);
  $("spec3dRowsText").textContent = `${rows} rows`;

  // ---------- WebGL ----------
  const cv = document.createElement("canvas");
  cv.className = "overlay spec3d";
  cv.style.pointerEvents = "none";
  cv.hidden = true;
  $("spectrum").after(cv);
  let gl = null, prog = null, lineProg = null, buf = null, ibuf = null, sbuf = null, idxCount = 0, M = 0, meshRows = 0;
  let dataTex = null, rowTex = null, lutTex = null, texN = 0, texR = 0;
  let head = -1, count = 0, lutSig = "";
  const rowInfo = new Float32Array(2);
  // The surface runs with the waterfall: its whole depth is the time of the shown waterfall height (WF_ROWS lines), so a
  // signal leaves the back of the 3D view as it leaves the bottom of the waterfall, at any waterfall speed.
  // The history moves with each waterfall line, by parts of a row (uFrac), so it glides as the waterfall does instead of
  // jumping a whole row every few events; a full row moves it one row back (the live front row copied into the next one).
  let acc = null, pend = 0, fresh = false;        // the front row being gathered (max of the events); waterfall lines since
  // With the WebGL waterfall's SMOOTH (wfgl.js) the lines slide in over a frame or two: the surface goes with the part
  // already slid in (pend − wfGl.sh) and is drawn every frame of the waterfall, so both move together at 60 Hz.
  const slid = () => pend - (window.wfGl && wfGl.ok ? wfGl.sh : 0);
  const smooth = () => !!(window.wfGl && wfGl.ok);
  /** Moves the history one row back for each full row of waterfall lines shown. */
  function advance() {
    if (head < 0 || !acc) return;
    const per = WF_ROWS / rows;
    try {
      for (let r = 0; slid() >= per && r < rows; r++) {
        pend -= per;
        head = (head + 1) % rows;
        count = Math.min(rows, count + 1);
        upload();                                 // the new front row starts as the last one; the next event replaces it
        fresh = true;
      }
      if (slid() >= per) pend = 0;
    } catch (e) { fail(e); }
  }
  window.spec3dLines = (h) => {
    if (!on || failed || head < 0 || !acc) return;
    pend += h;
    if (smooth()) return;                         // drawn by the waterfall's frames (spec3dFrame)
    advance();
    if (!wfInvisible()) drawSpectrum();           // a new waterfall line: the surface one step further back
  };
  /** A frame of the WebGL waterfall (wfgl.js): the surface glides back with it. */
  window.spec3dFrame = () => {
    if (!on || failed || head < 0 || !acc || wfInvisible()) return;
    advance();
    drawSpectrum();
  };
  function upload() {
    gl.bindTexture(gl.TEXTURE_2D, dataTex);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, head, acc.length, 1, gl.RED, gl.FLOAT, acc);
    gl.bindTexture(gl.TEXTURE_2D, rowTex);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, head, 0, 1, 1, gl.RG, gl.FLOAT, rowInfo);
  }
  let failed = false;

  const VS = `#version 300 es
  in vec2 aP;
  in float aS;    // 0 = the surface; the skirt (the floor colour, so no background shows under the surface): 1 = down to
                  // the bottom edge (under the front row), 2 / 3 = out to the left / right edge (beside the narrower back rows)
  uniform sampler2D uData; uniform sampler2D uRow;
  uniform float uHead, uR, uN, uCount, uViewC, uViewSpan, uD, uK, uHs, uLift, uFrac;
  uniform vec2 uH, uC;
  out float vT; out float vDepth; out float vH;
  void main() {
    float k = aP.y;
    float ri = mod(uHead - k + uR, uR);
    vec2 rc = texelFetch(uRow, ivec2(int(ri), 0), 0).rg;
    float v = -1e9;
    if (k < uCount && rc.y > 0.0) {
      float f = uViewC + (aP.x - 0.5) * uViewSpan;
      float u = (f - rc.x) / rc.y + 0.5;
      if (u >= 0.0 && u <= 1.0) {
        // the strongest of the points this vertex covers (a narrow carrier must not fall between two vertices)
        float step = max(1.0, uN * uViewSpan / rc.y / ${"${M}"}.0);
        float c0 = u * (uN - 1.0) - step * 0.5;
        for (int i = 0; i < 8; i++) {
          if (float(i) >= step) break;
          int col = int(clamp(c0 + float(i), 0.0, uN - 1.0));
          v = max(v, texelFetch(uData, ivec2(col, int(ri)), 0).r);
        }
      }
    }
    float h = clamp((v - uH.x) / (uH.y - uH.x), 0.0, 1.0);
    vT = clamp((v - uC.x) / uC.y, 0.0, 1.0);
    vH = h;
    // the front row stays in front; the older ones glide back by the part of a row the waterfall has moved (uFrac)
    float d = (k < 0.5 ? 0.0 : k - 1.0 + uFrac) / (uR - 1.0);
    float p = 1.0 / (1.0 + d * uD);
    vDepth = d;
    vec4 pos = vec4((aP.x * 2.0 - 1.0) * p, -1.0 + (1.0 - p) * uK + h * uHs * p + uLift, d * 2.0 - 1.0 - uLift * 0.5, 1.0);
    if (aS > 0.5) { vT = 0.0; vH = 1.0; }   // the lowest colour of the waterfall as it is (vH 1: not darkened)
    if (aS > 0.5 && aS < 1.5) pos.y = -1.0;
    else if (aS > 1.5 && aS < 2.5) pos.x = -1.0;
    else if (aS > 2.5) pos.x = 1.0;
    gl_Position = pos;
  }`;
  const FS = `#version 300 es
  precision highp float;
  in float vT; in float vDepth; in float vH;
  uniform sampler2D uLut; uniform vec3 uBg; uniform float uLine;
  out vec4 o;
  void main() {
    vec3 c = texture(uLut, vec2(vT, 0.5)).rgb;
    if (uLine > 0.5) c = mix(c, vec3(1.0), 0.25 + 0.35 * vH);      // the ridge lines a little lighter
    else c *= 0.72 + 0.28 * vH;                                   // the surface: low parts darker, the peaks full
    c = mix(c, uBg, vDepth * 0.6);                                // fog towards the back
    o = vec4(c, 1.0);
  }`;

  function compile(type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function link(vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl.VERTEX_SHADER, vs));
    gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
    gl.bindAttribLocation(p, 0, "aP");
    gl.bindAttribLocation(p, 1, "aS");
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    p.u = {};
    for (const n of ["uData", "uRow", "uLut", "uHead", "uR", "uN", "uCount", "uViewC", "uViewSpan", "uD", "uK", "uHs",
      "uLift", "uFrac", "uH", "uC", "uBg", "uLine"]) p.u[n] = gl.getUniformLocation(p, n);
    return p;
  }

  function init() {
    if (gl || failed) return !!gl;
    gl = cv.getContext("webgl2", { antialias: true, premultipliedAlpha: true, alpha: true });
    if (!gl) { failed = true; $("spec3dNote").textContent = "no WebGL2"; return false; }
    return true;
  }
  /** The grid: M columns × the rows of history; triangles of the surface, the vertices row by row (front first). */
  function buildMesh(m) {
    if (m === M && rows === meshRows && prog) return;
    M = m;
    meshRows = rows;
    prog = link(VS.replace("${M}", String(M)), FS);
    const v = new Float32Array(M * rows * 2);
    for (let k = 0, o = 0; k < rows; k++) for (let i = 0; i < M; i++) { v[o++] = i / (M - 1); v[o++] = k; }
    if (!buf) buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, v, gl.STATIC_DRAW);
    const idx = new Uint32Array((rows - 1) * (M - 1) * 6);
    let o = 0;
    for (let k = 0; k < rows - 1; k++) for (let i = 0; i < M - 1; i++) {
      const a = k * M + i, b = a + 1, c = a + M, d = c + 1;
      idx[o++] = a; idx[o++] = c; idx[o++] = b; idx[o++] = b; idx[o++] = c; idx[o++] = d;
    }
    if (!ibuf) ibuf = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibuf);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, idx, gl.STATIC_DRAW);
    idxCount = idx.length;
    // the skirt, three strips of (x, row, kind): under the front row, left and right of the side edges
    const s = [];
    for (let i = 0; i < M; i++) s.push(i / (M - 1), 0, 0, i / (M - 1), 0, 1);
    for (let k = 0; k < rows; k++) s.push(0, k, 0, 0, k, 2);
    for (let k = 0; k < rows; k++) s.push(1, k, 0, 1, k, 3);
    if (!sbuf) sbuf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, sbuf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(s), gl.STATIC_DRAW);
  }
  function texture() {
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return t;
  }
  /** The history textures for n points × rows (new ones empty when the size changes). */
  function sizeTex(n) {
    if (n === texN && rows === texR && dataTex) return;
    texN = n; texR = rows; head = -1; count = 0;
    if (!dataTex) { dataTex = texture(); rowTex = texture(); lutTex = texture(); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); }
    gl.bindTexture(gl.TEXTURE_2D, dataTex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R32F, n, rows, 0, gl.RED, gl.FLOAT, null);
    gl.bindTexture(gl.TEXTURE_2D, rowTex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG32F, rows, 1, 0, gl.RG, gl.FLOAT, new Float32Array(rows * 2));
  }
  /** The colours: the waterfall scheme through its contrast curve (built again only when either changes). */
  function lut() {
    const sig = `${wfScheme}|${wfCon[64]}|${wfCon[192]}`;
    if (sig === lutSig) return;
    lutSig = sig;
    const px = new Uint8Array(256 * 4);
    for (let i = 0; i < 256; i++) {
      const c = wfCon[i];
      px[i * 4] = LUT[c]; px[i * 4 + 1] = LUT[c + 1]; px[i * 4 + 2] = LUT[c + 2]; px[i * 4 + 3] = 255;
    }
    gl.bindTexture(gl.TEXTURE_2D, lutTex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, px);
  }

  /** A new spectrum row (app.js calls it once a spectrum event, before drawSpectrum). */
  window.spec3dPush = () => {
    if (!on || !spec || !st || !view || !init()) return;
    try {
      sizeTex(spec.length);                       // (a new size empties the history: head -1)
      // the history moves back in spec3dLines (with the waterfall lines); here the front row is gathered and written
      if (head < 0 || !acc || acc.length !== spec.length) {
        if (!acc || acc.length !== spec.length) acc = new Float32Array(spec.length);
        head = (head + 1) % rows; count = Math.min(rows, count + 1); pend = 0; fresh = true;
      }
      // a new row, or a moved or zoomed view starts the row again (the gathered maximum belongs to the old frequencies)
      if (fresh || rowInfo[0] !== Math.fround(imgC) || rowInfo[1] !== Math.fround(view.span)) acc.set(spec);
      else for (let i = 0; i < acc.length; i++) if (spec[i] > acc[i]) acc[i] = spec[i];
      fresh = false;
      rowInfo[0] = imgC; rowInfo[1] = view.span;
      upload();
    } catch (e) { fail(e); }
  };
  /** True while the 3D view replaces the 2D curve. */
  window.spec3dActive = () => on && !failed;

  function fail(e) {
    failed = true;
    cv.hidden = true;
    $("spec3dNote").textContent = "WebGL error";
    console.error("3D spectrum:", e);
  }

  /** Draws the surface over the background of the 2D spectrum (drawSpectrum calls it instead of the curve). */
  window.spec3dDraw = () => {
    if (!on || !init()) return;
    try {
      const sp = $("spectrum");
      if (cv.width !== sp.width || cv.height !== sp.height) { cv.width = sp.width; cv.height = sp.height; }
      cv.hidden = false;
      gl.viewport(0, 0, cv.width, cv.height);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (!spec || !st || !view || count === 0) return;
      sizeTex(spec.length);
      buildMesh(Math.max(64, Math.min(768, Math.round(cv.width / 2), spec.length)));
      lut();
      const { lo, top } = specScale(), [clo, crng] = colorRange();
      const bg = wfBg().slice(1).match(/../g).map((h) => parseInt(h, 16) / 255);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.useProgram(prog);
      const u = prog.u;
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, dataTex); gl.uniform1i(u.uData, 0);
      gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, rowTex); gl.uniform1i(u.uRow, 1);
      gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, lutTex); gl.uniform1i(u.uLut, 2);
      gl.uniform1f(u.uFrac, Math.max(0, Math.min(1, slid() / (WF_ROWS / rows))));
      gl.uniform1f(u.uHead, head); gl.uniform1f(u.uR, rows); gl.uniform1f(u.uN, spec.length); gl.uniform1f(u.uCount, count);
      // the section shown (viewNow: also the ZOOM GLIDE of app.js; each row is placed by its own centre / span)
      const vv = viewNow();
      gl.uniform1f(u.uViewC, vv.c); gl.uniform1f(u.uViewSpan, vv.span);
      // perspective: the back row 70 % as wide as the front one (the surface fills the width), its floor half way up;
      // the peaks of the front row to 65 % of the height
      gl.uniform1f(u.uD, P_D); gl.uniform1f(u.uK, P_K); gl.uniform1f(u.uHs, HS);
      gl.uniform2f(u.uH, lo, top); gl.uniform2f(u.uC, clo, crng);
      gl.uniform3f(u.uBg, bg[0], bg[1], bg[2]);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
      gl.disableVertexAttribArray(1);
      gl.vertexAttrib1f(1, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibuf);
      gl.uniform1f(u.uLine, 0); gl.uniform1f(u.uLift, 0);
      gl.drawElements(gl.TRIANGLES, idxCount, gl.UNSIGNED_INT, 0);   // the surface only: ridge lines over it disturbed
      // the skirt in the floor colour (behind the surface by depth, so the surface stays in front of it)
      gl.bindBuffer(gl.ARRAY_BUFFER, sbuf);
      gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 12, 0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 12, 8);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, M * 2);
      gl.drawArrays(gl.TRIANGLE_STRIP, M * 2, rows * 2);
      gl.drawArrays(gl.TRIANGLE_STRIP, M * 2 + rows * 2, rows * 2);
      gl.disableVertexAttribArray(1);
    } catch (e) { fail(e); }
  };

  function apply() {
    store("spec3d", on ? "1" : "0");
    if (!on) { cv.hidden = true; head = -1; count = 0; }
    drawSpectrum();
  }
  chk.addEventListener("change", () => { on = chk.checked; apply(); });
  depth.addEventListener("input", () => {
    rows = ROWS_SET[Number(depth.value)];
    store("spec3dRows", rows);
    $("spec3dRowsText").textContent = `${rows} rows`;
    if (gl && dataTex) { texN = 0; sizeTex(spec ? spec.length : 1); }
    drawSpectrum();
  });
})();
