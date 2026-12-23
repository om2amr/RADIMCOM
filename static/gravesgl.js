// DECODERS › GRAVES › LIVE: the small waterfall drawn with WebGL2 (the 2D canvas path in app.js stays as the fallback).
// The ring of columns (column k at x = k mod n, as in mtWfBuild) is one R8 texture of nb × n raw bins (one texture row per column, 0..255 = 0..30 dB
// over the floor): a new column uploads only its own 1 × nb texels. Every frame one full-screen triangle; the shader
// takes the max of the bins of each screen row (a thin line is never skipped), the colour scale (mtWfLo / mtWfHi, the
// wide-spectrum factor), the scheme (a 256 × 1 LUT texture), the grid under the noise and the smooth sub-pixel scroll.
// A new scheme or scale only changes uniforms / the LUT, nothing is built again.
// Hooks in app.js: mtWfBuild -> mtGlBuild(keys), mtWfDrawFrame -> mtGlDraw(...), mtWfDraw -> mtGlClear().
// Loaded before app.js: the canvas must get its WebGL2 context before anything asks it for a 2D one.

var mtGl = null;                  // { gl, prog, u, cols, lut, grid, n, nb, lutRef, gridSig } once WebGL2 works
var mtGlFailed = false;           // WebGL2 not there (or the shader did not build): the 2D path for good

const MT_GL_VS = `#version 300 es
void main() {
  vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;
const MT_GL_FS = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D uCols;   // nb x n raw bins (R8): texture row x = the column at ring place x (an upload is one row)
uniform sampler2D uLut;    // 256 x 1 colours of the scheme
uniform sampler2D uGrid;   // R x 1 brightness added by the grid (0 / 16 / 30)
uniform int uN, uNb, uR;
uniform float uH, uLeft, uNew, uColPx, uK, uLo, uSc, uGridV;
uniform bool uFine;
uniform vec3 uBg;
out vec4 o;
vec3 colOf(float c, int qa, int qb, float g) {
  if (c >= uNew || c < 0.0) return uBg;               // after the newest column: nothing yet
  int x = int(mod(c, float(uN)));
  float m = 0.0;
  for (int q = qa; q < qb; q++) m = max(m, texelFetch(uCols, ivec2(q, x), 0).r);
  float v = floor(clamp((m * 30.0 * uK - uLo) * uSc, 0.0, 255.0));
  vec3 rgb = texelFetch(uLut, ivec2(int(v), 0), 0).rgb;
  return v < uGridV ? min(rgb + g, vec3(1.0)) : rgb;  // the grid only where there is no signal
}
void main() {
  int r = clamp(int(floor(gl_FragCoord.y * float(uR) / uH)), 0, uR - 1);   // row from the bottom: Doppler up
  int qa = (r * uNb + uR - 1) / uR, qb = max(qa + 1, ((r + 1) * uNb + uR - 1) / uR);
  float g = texelFetch(uGrid, ivec2(r, 0), 0).r;
  float kf = uLeft + gl_FragCoord.x / uColPx;          // the column under this pixel (relative to the ring's start)
  if (kf >= uNew) { o = vec4(uBg, 1.0); return; }
  if (uFine) {                                        // columns of several pixels: moved by parts of a pixel, smooth
    float t = kf - 0.5, c0 = floor(t);
    o = vec4(mix(colOf(c0, qa, qb, g), colOf(c0 + 1.0, qa, qb, g), t - c0), 1.0);
  } else {
    o = vec4(colOf(floor(kf), qa, qb, g), 1.0);
  }
}`;

/** The WebGL2 state of the canvas, null when it cannot have one (then the 2D path). */
function mtGlOn(cv) {
  if (mtGl) return mtGl.gl.isContextLost() ? null : mtGl;
  if (mtGlFailed || !cv) return null;
  const gl = cv.getContext("webgl2", { alpha: false, antialias: false, depth: false, stencil: false, premultipliedAlpha: false });
  if (!gl) { mtGlFailed = true; return null; }
  try {
    mtGl = mtGlInit(gl);
  } catch (e) {
    console.warn("GRAVES waterfall: WebGL2 failed, 2D canvas instead", e);
    mtGlFailed = true;                   // the canvas keeps its WebGL context: a fresh one is put in its place
    const nc = cv.cloneNode(false);
    cv.replaceWith(nc);
    return null;
  }
  cv.addEventListener("webglcontextlost", (e) => e.preventDefault());
  cv.addEventListener("webglcontextrestored", () => {
    mtGl = mtGlInit(gl);
    if (typeof mtWf !== "undefined") mtWf.img = null;     // built again with the next answer
  });
  return mtGl;
}

function mtGlInit(gl) {
  const sh = (type, src) => {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  };
  const prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, MT_GL_VS));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, MT_GL_FS));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
  const u = {};
  for (const k of ["uCols", "uLut", "uGrid", "uN", "uNb", "uR", "uH", "uLeft", "uNew", "uColPx", "uK", "uLo", "uSc", "uGridV", "uFine", "uBg"]) u[k] = gl.getUniformLocation(prog, k);
  const tex = () => {
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    for (const p of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, p, gl.NEAREST);
    for (const p of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, p, gl.CLAMP_TO_EDGE);
    return t;
  };
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.useProgram(prog);
  gl.uniform1i(u.uCols, 0); gl.uniform1i(u.uLut, 1); gl.uniform1i(u.uGrid, 2);
  return { gl, prog, u, cols: tex(), lut: tex(), grid: tex(), n: 0, nb: 0, lutRef: null, gridSig: "", vao: gl.createVertexArray() };
}

/** The ring texture as mtWfBuild's image: keys = the new columns only, null = all again (a new span, size, band). */
function mtGlBuild(keys) {
  const g = mtGl, gl = g.gl;
  const first = mtWf.cols.values().next().value, nb = first ? first.length : 128;
  const W = Math.max(1, Math.round(mtSpan() / mtWf.b)), n = W + 16 + Math.max(8, Math.ceil(W / 4));
  const xOf = (k) => ((k % n) + n) % n;
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, g.cols);
  const put = (k, col) => gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, xOf(k), nb, 1, gl.RED, gl.UNSIGNED_BYTE, col);
  const R = Math.max(1, Math.min(nb, mtWfRows()));
  if (keys && mtWf.img && g.n === n && g.nb === nb && mtWf.img.height === R) {
    const blank = new Uint8Array(nb);
    for (const k of [...keys].sort((a, c) => a - c)) {
      const col = mtWf.cols.get(k);
      if (!col || col.length !== nb) continue;
      if (k > mtWf.newest + 1) {             // columns that never came (a pause): empty, not what was there a ring ago
        for (let j = k - mtWf.newest - 1 >= n ? k - n : mtWf.newest + 1; j < k; j++) put(j, blank);
      }
      put(k, col);
      mtWf.newest = Math.max(mtWf.newest, k);
    }
    return;
  }
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, nb, n, 0, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array(n * nb));
  let newest = -Infinity;
  for (const k of mtWf.cols.keys()) newest = Math.max(newest, k);
  for (const [k, col] of mtWf.cols) if (k > newest - n && col.length === nb) put(k, col);
  g.n = n; g.nb = nb;
  mtWf.img = { width: n, height: R, gl: true };
  mtWf.nb = nb;
  mtWf.newest = Number.isFinite(newest) ? newest : -Infinity;
}

/** One frame: left = the (fractional) column at the left edge, colPx = screen pixels per column. */
function mtGlDraw(w, h, left, colPx) {
  const g = mtGl, gl = g.gl, u = g.u;
  gl.viewport(0, 0, w, h);
  const bg = [mtLut[0] / 255, mtLut[1] / 255, mtLut[2] / 255];
  if (!mtWf.img || !mtWf.img.gl || !g.n) { gl.clearColor(bg[0], bg[1], bg[2], 1); gl.clear(gl.COLOR_BUFFER_BIT); return; }
  if (g.lutRef !== mtLut) {                  // another scheme
    const rgb = new Uint8Array(256 * 3);
    rgb.set(mtLut.subarray(0, 768));
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, g.lut);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, 256, 1, 0, gl.RGB, gl.UNSIGNED_BYTE, rgb);
    g.lutRef = mtLut;
  }
  const R = Math.max(1, Math.min(g.nb, h)), sig = `${g.nb}:${R}:${mtWf.hz}`;
  if (g.gridSig !== sig) {                   // the grid lines for these rows and this band
    const rows = mtWfGrid(g.nb, R), add = new Uint8Array(R);
    for (let r = 0; r < R; r++) add[r] = MT_GRID_ADD[rows[r]];
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, g.grid);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, R, 1, 0, gl.RED, gl.UNSIGNED_BYTE, add);
    g.gridSig = sig;
  }
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, g.cols);
  gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, g.lut);
  gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, g.grid);
  gl.useProgram(g.prog);
  // the ring from kBase on (whole rings): small numbers for the shader's floats (k itself is ~10^10)
  const kBase = Math.floor(left / g.n) * g.n, fine = colPx > 1.3;
  // about a pixel a column (long views): the image moves by whole screen pixels, as the 2D path (by parts of a pixel
  // the columns under the pixels change every frame: it shimmers)
  const L = fine ? left - kBase : -Math.round((kBase - left) * colPx) / colPx;
  gl.uniform1i(u.uN, g.n); gl.uniform1i(u.uNb, g.nb); gl.uniform1i(u.uR, R);
  gl.uniform1f(u.uH, h); gl.uniform1f(u.uLeft, L); gl.uniform1f(u.uNew, mtWf.newest + 1 - kBase);
  gl.uniform1f(u.uColPx, colPx);
  gl.uniform1f(u.uK, mtWf.wide === "1" || mtWf.wide === "1000" ? MT_WIDE_K : 1);
  gl.uniform1f(u.uLo, mtWfLo); gl.uniform1f(u.uSc, 255 / Math.max(1, mtWfHi - mtWfLo));
  gl.uniform1f(u.uGridV, MT_GRID_V); gl.uniform1i(u.uFine, fine ? 1 : 0);
  gl.uniform3f(u.uBg, bg[0], bg[1], bg[2]);
  gl.bindVertexArray(g.vao);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
}

/** The canvas size in device pixels, kept by a ResizeObserver: reading clientWidth every frame forced a layout of the
 *  page (~0.9 ms a frame, the bubbles and the chart move every frame), more than all the drawing. */
var mtWfSz = null;
function mtWfSize(cv) {
  if (!mtWfSz || mtWfSz.cv !== cv) {
    const dpr = () => window.devicePixelRatio || 1;
    mtWfSz = { cv, w: Math.max(1, Math.round(cv.clientWidth * dpr())), h: Math.max(1, Math.round(cv.clientHeight * dpr())) };
    const sz = mtWfSz;
    new ResizeObserver((es) => {
      const r = es[es.length - 1].contentRect;
      sz.w = Math.max(1, Math.round(r.width * dpr())); sz.h = Math.max(1, Math.round(r.height * dpr()));
    }).observe(cv);
  }
  return [mtWfSz.w, mtWfSz.h];
}

/** After a reset: an empty waterfall. */
function mtGlClear() {
  const gl = mtGl.gl;
  gl.viewport(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight);
  gl.clearColor(mtLut[0] / 255, mtLut[1] / 255, mtLut[2] / 255, 1);
  gl.clear(gl.COLOR_BUFFER_BIT);
}
