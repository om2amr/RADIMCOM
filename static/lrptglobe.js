"use strict";
// DECODERS › METEOR-M › 3D (lrptglobe.js): the picture of the pass laid on the globe of globe.js, where the camera saw it.
// The server gives a net of points on the Earth (/api/lrpt/mesh: every 4 rows, every 14 pixels) and which blocks came; the
// GPU stretches the picture of lrpt.js over it, so nothing is resampled and a turn of the globe costs no CPU. Lost blocks
// are transparent: the map of the globe shows there. The borders are the lines of lrpt.js (10 m data) put on the same net.
// Switched off: no texture, no request. Uses globals of app.js ($, st, active, store, recall), lrpt.js (lrptPic, lrptOpt,
// lrptInfo, lrptQuery, lrptShown, lrptDraw, LRPT_W) and globe.js (Globe, globeShader, GLOBE_RAD).

const LRPTG_VS = `#version 300 es
layout(location = 0) in vec3 aP;      // a point on the Earth, unit vector
layout(location = 1) in vec2 aT;      // pixel, line of the picture
uniform mat3 uRot; uniform vec2 uC, uSize, uOff, uTexSize; uniform float uR;
out vec2 vT; out float vZ;
void main() {
  vec3 v = aP * uRot;                 // Earth -> view: x right, y up, z to us
  gl_Position = vec4((uC + v.xy * uR + uOff) / uSize * 2.0 - 1.0, 1.0 - v.z, 1.0);      // behind the limb: z > 1, clipped
  vT = aT / uTexSize; vZ = v.z;
}`;
const LRPTG_FS = `#version 300 es
precision highp float;
uniform sampler2D uTex; uniform vec4 uCol;      // uCol.a = 0: the picture, else lines of this colour
in vec2 vT; in float vZ; out vec4 o;
void main() {
  vec4 t = texture(uTex, vT);                   // premultiplied: lost blocks are 0 0 0 0
  float k = 0.80 + 0.20 * clamp(vZ, 0.0, 1.0);  // a bit darker towards the limb, as the globe
  o = uCol.a > 0.0 ? uCol : vec4(t.rgb * k, t.a);
}`;

const lrptg = { on: recall("lrpt3d") === "1", globe: null, gl: null, busy: false, again: false, err: "" };

/** The data of the picture on the GPU and what of it is there. */
function lrptgClear() {
  Object.assign(lrptg, { id: "", rows: 0, ks: [], C: 0, V: null, cover: null, dirty: 0, lines: [[], []], done: 0, qth: null, km: 0, idx: 0 });
  const g = lrptg.gl;
  if (g && g.tex) { g.c.deleteTexture(g.tex); g.tex = null; g.h = 0; }
  if (lrptg.globe) lrptg.globe.later();
}
lrptgClear();

/** lrpt.js drew the picture again from this row on. */
function lrptgDirty(row) { lrptg.dirty = Math.min(lrptg.dirty, row); }

function lrptgInit(c) {
  const own = c.getParameter(c.CURRENT_PROGRAM), p = c.createProgram();      // own = the program of the globe
  c.attachShader(p, globeShader(c, c.VERTEX_SHADER, LRPTG_VS));
  c.attachShader(p, globeShader(c, c.FRAGMENT_SHADER, LRPTG_FS));
  c.linkProgram(p);
  if (!c.getProgramParameter(p, c.LINK_STATUS)) throw new Error(`METEOR-M globe: ${c.getProgramInfoLog(p)}`);
  const loc = {};
  for (const n of ["uRot", "uC", "uSize", "uOff", "uTexSize", "uR", "uTex", "uCol"]) loc[n] = c.getUniformLocation(p, n);
  const g = lrptg.gl = { c, p, own, loc, tex: null, h: 0, vao: c.createVertexArray(), pos: c.createBuffer(), uv: c.createBuffer(), ix: c.createBuffer(),
    ln: [0, 1].map(() => ({ vao: c.createVertexArray(), buf: c.createBuffer(), n: 0 })) };
  c.bindVertexArray(g.vao);
  for (const [i, b, n] of [[0, g.pos, 3], [1, g.uv, 2]]) { c.bindBuffer(c.ARRAY_BUFFER, b); c.enableVertexAttribArray(i); c.vertexAttribPointer(i, n, c.FLOAT, false, 0, 0); }
  c.bindBuffer(c.ELEMENT_ARRAY_BUFFER, g.ix);
  for (const l of g.ln) { c.bindVertexArray(l.vao); c.bindBuffer(c.ARRAY_BUFFER, l.buf); c.enableVertexAttribArray(0); c.vertexAttribPointer(0, 3, c.FLOAT, false, 0, 0); }
  c.bindVertexArray(null);
}

/** The picture (the canvas of lrpt.js) from its row a on into the texture, lost blocks transparent. */
function lrptgTexture(a) {
  const g = lrptg.gl, c = g.c, cv = $("lrptImg"), h = lrptg.rows * 8;
  c.activeTexture(c.TEXTURE1);
  if (!g.tex || g.h < h) {                      // room for more rows of a live pass
    if (g.tex) c.deleteTexture(g.tex);
    g.h = lrptPic.pic === "live" ? Math.ceil(h / 1024) * 1024 : h;
    g.tex = c.createTexture();
    c.bindTexture(c.TEXTURE_2D, g.tex);
    c.texStorage2D(c.TEXTURE_2D, 1 + Math.floor(Math.log2(Math.max(LRPT_W, g.h))), c.RGBA8, LRPT_W, g.h);
    c.texParameteri(c.TEXTURE_2D, c.TEXTURE_MIN_FILTER, c.LINEAR_MIPMAP_LINEAR);
    c.texParameteri(c.TEXTURE_2D, c.TEXTURE_WRAP_S, c.CLAMP_TO_EDGE);
    c.texParameteri(c.TEXTURE_2D, c.TEXTURE_WRAP_T, c.CLAMP_TO_EDGE);
    const an = c.getExtension("EXT_texture_filter_anisotropic");
    if (an) c.texParameterf(c.TEXTURE_2D, an.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(4, c.getParameter(an.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
    a = 0;
  }
  c.bindTexture(c.TEXTURE_2D, g.tex);
  const g2 = cv.getContext("2d");
  for (let r = a; r < lrptg.rows; r += 128) {   // in pieces: no big copy at once
    const n = Math.min(128, lrptg.rows - r), im = g2.getImageData(0, r * 8, LRPT_W, n * 8), d = new Uint32Array(im.data.buffer);
    for (let k = 0; k < n; k++) for (let b = 0; b < 14; b++) {
      if (lrptg.cover[(r + k) * 14 + b]) continue;
      for (let y = 0; y < 8; y++) { const at = (k * 8 + y) * LRPT_W + b * 112; d.fill(0, at, at + 112); }
    }
    c.texSubImage2D(c.TEXTURE_2D, 0, 0, r * 8, LRPT_W, n * 8, c.RGBA, c.UNSIGNED_BYTE, new Uint8Array(im.data.buffer));
  }
  c.generateMipmap(c.TEXTURE_2D);
  c.activeTexture(c.TEXTURE0);
}

/** The net: its points, their place in the picture, the triangles. */
function lrptgNet() {
  const g = lrptg.gl, c = g.c, C = lrptg.C, R = lrptg.ks.length, uv = new Float32Array(R * C * 2), ix = new Uint32Array((R - 1) * (C - 1) * 6);
  for (let r = 0, i = 0; r < R; r++) for (let q = 0; q < C; q++) { uv[i++] = q * lrptg.px; uv[i++] = lrptg.ks[r] * 8; }
  for (let r = 0, i = 0; r < R - 1; r++) for (let q = 0; q < C - 1; q++) {
    const a = r * C + q;
    ix[i++] = a; ix[i++] = a + 1; ix[i++] = a + C; ix[i++] = a + 1; ix[i++] = a + C + 1; ix[i++] = a + C;
  }
  c.bindVertexArray(g.vao);
  c.bindBuffer(c.ARRAY_BUFFER, g.pos); c.bufferData(c.ARRAY_BUFFER, lrptg.V, c.STATIC_DRAW);
  c.bindBuffer(c.ARRAY_BUFFER, g.uv); c.bufferData(c.ARRAY_BUFFER, uv, c.STATIC_DRAW);
  c.bufferData(c.ELEMENT_ARRAY_BUFFER, ix, c.STATIC_DRAW);
  c.bindVertexArray(null);
  lrptg.idx = ix.length;
}

/** Pixel, line of the picture -> unit vector on the Earth, null beside the picture. */
function lrptgAt(x, y) {
  const { ks, C, V, px, step } = lrptg, R = ks.length, end = ks[R - 1] * 8;
  if (R < 2 || x < 0 || x > LRPT_W || y < 0 || y > end) return null;
  const r = Math.min(R - 2, Math.floor(y / 8 / step)), fy = (y / 8 - ks[r]) / (ks[r + 1] - ks[r]), q = Math.min(C - 2, Math.floor(x / px)), fx = x / px - q;
  const a = (r * C + q) * 3, b = a + C * 3, o = [0, 0, 0];
  for (let i = 0; i < 3; i++) o[i] = (V[a + i] * (1 - fx) + V[a + 3 + i] * fx) * (1 - fy) + (V[b + i] * (1 - fx) + V[b + 3 + i] * fx) * fy;
  const n = Math.hypot(o[0], o[1], o[2]);
  return [o[0] / n, o[1] / n, o[2] / n];
}
const lrptgLatLon = (e) => [Math.asin(e[2]) / GLOBE_RAD, Math.atan2(e[1], e[0]) / GLOBE_RAD];

/** The new lines of lrpt.js as pairs of points on the Earth. */
function lrptgLines() {
  const all = lrptPic.lines, g = lrptg.gl, c = g.c;
  if (lrptg.rows < lrptPic.linesTo) return;     // lines past the net: after the next rows
  if (all.length < lrptg.done) { lrptg.lines = [[], []]; lrptg.done = 0; }
  if (all.length === lrptg.done && lrptg.done) return;
  for (; lrptg.done < all.length; lrptg.done++) {
    const l = all[lrptg.done], out = lrptg.lines[l[0]];
    let was = null;
    for (let i = 1; i < l.length; i += 2) {
      const p = lrptgAt(l[i], l[i + 1]);
      if (p && was) out.push(was[0], was[1], was[2], p[0], p[1], p[2]);
      was = p;
    }
  }
  g.ln.forEach((l, k) => { c.bindBuffer(c.ARRAY_BUFFER, l.buf); c.bufferData(c.ARRAY_BUFFER, new Float32Array(lrptg.lines[k]), c.STATIC_DRAW); l.n = lrptg.lines[k].length / 3; });
}

/** What is new of the picture onto the globe; called by lrptDraw after each change. */
async function lrptgUpdate() {
  const G = lrptg.globe;
  if (!lrptg.on || !lrptShown() || !active) return;
  if (lrptg.busy) { lrptg.again = true; return; }
  lrptg.busy = true;
  try {
    if (!G.el && !(await G.build())) return;
    if (!lrptg.gl) lrptgInit(G.gl);
    const id = lrptPic.id, v = active;
    if (!lrptPic.rows || !id) { if (lrptg.rows) lrptgClear(); lrptgNote(); return; }
    const fresh = lrptg.id !== id, pass = id.split("|").slice(0, 3).join("|");
    if (fresh || lrptg.dirty < lrptg.rows || lrptg.rows < lrptPic.rows) {
      const from = fresh ? 0 : Math.floor(Math.max(0, Math.min(lrptg.dirty, lrptg.rows - 5)) / 4) * 4;
      lrptg.dirty = Infinity;                   // from here on only what is drawn during the request
      const r = await fetch(`${v.base}/api/lrpt/mesh?${lrptQuery()}&from=${from}`);
      if (v !== active || id !== lrptPic.id || !lrptg.on) { lrptg.dirty = 0; lrptg.again = lrptg.on; return; }
      if (r.status !== 200) { lrptg.dirty = 0; lrptg.err = r.status === 404 ? "3D works after the next restart of the server" : "No orbital elements were saved with this picture"; lrptgNote(); return; }
      const d = lrptg.dirty;
      if (fresh) lrptgClear();
      lrptgPut(await r.arrayBuffer());
      lrptg.id = id; lrptg.err = ""; lrptg.dirty = d;
      if (pass !== lrptg.pass) {                // another picture: the globe turned to its middle
        lrptg.pass = pass;
        const e = lrptgAt(LRPT_W / 2, lrptg.rows * 4);
        if (e) G.turnTo(...lrptgLatLon(e));
      }
    }
    lrptgLines();
    lrptgNote();
    G.later();
  } catch (e) { console.warn("METEOR-M globe:", String(e)); /* the next state tries again */ } finally {
    lrptg.busy = false;
    if (lrptg.again) { lrptg.again = false; setTimeout(lrptgUpdate, 0); }
  }
}

/** An answer of /api/lrpt/mesh: the rows from a on put behind those already there. */
function lrptgPut(buf) {
  const [a, b, R, C, step, px] = new Int32Array(buf, 0, 6), [lat, lon, km] = new Float32Array(buf, 24, 3);
  const n = R * C * 3, V = new Float32Array(buf, 36, n), cov = new Uint8Array(buf, 36 + n * 4), at = a / step;
  const V2 = new Float32Array((at + R) * C * 3), c2 = new Uint8Array(b * 14);
  if (at) { V2.set(lrptg.V.subarray(0, at * C * 3)); c2.set(lrptg.cover.subarray(0, a * 14)); }
  V2.set(V, at * C * 3); c2.set(cov, a * 14);
  const ks = lrptg.ks.slice(0, at);
  for (let k = a; k < b; k += step) ks.push(k);
  ks.push(b);
  // the picture may be a row behind: only what the canvas has
  Object.assign(lrptg, { V: V2, cover: c2, ks, C, step, px, km, qth: { lat, lon }, rows: Math.min(b, $("lrptImg").height / 8) });
  lrptgNet();
  lrptgTexture(a);
}

/** The globe drew itself: the picture and its borders on top of it (still under the marks). */
function lrptgPaint(c, G) {
  const g = lrptg.gl;
  if (!g || !g.tex || !lrptg.idx) return;
  const dpr = c.canvas.width / G.w, v = G.v(), W = c.canvas.width, H = c.canvas.height, u = g.loc;
  const la = v.lat * GLOBE_RAD, lo = v.lon * GLOBE_RAD, sl = Math.sin(la), cl = Math.cos(la), so = Math.sin(lo), co = Math.cos(lo);
  c.useProgram(g.p);
  c.activeTexture(c.TEXTURE1); c.bindTexture(c.TEXTURE_2D, g.tex);
  c.uniform1i(u.uTex, 1);
  c.uniformMatrix3fv(u.uRot, false, [-so, co, 0, -sl * co, -sl * so, cl, cl * co, cl * so, sl]);
  c.uniform2f(u.uC, G.cx * dpr, H - G.cy * dpr);
  c.uniform2f(u.uSize, W, H);
  c.uniform2f(u.uTexSize, LRPT_W, g.h);
  c.uniform1f(u.uR, G.R * dpr);
  c.uniform2f(u.uOff, 0, 0);
  c.uniform4f(u.uCol, 0, 0, 0, 0);
  c.enable(c.BLEND); c.blendFunc(c.ONE, c.ONE_MINUS_SRC_ALPHA);
  c.bindVertexArray(g.vao);
  c.drawElements(c.TRIANGLES, lrptg.idx, c.UNSIGNED_INT, 0);
  if (lrptOpt.borders) {                        // a dark edge around the lines, as in the flat picture
    const far = v.zoom < 1.6, dark = far ? 0.25 : 0.55, col = [[1, .847, .29], [1, .42, .37]], a = far ? 0.6 : 1;
    for (const [dx, dy] of [[-1, 0], [1, 0], [0, -1], [0, 1], [0, 0]]) {
      const top = !dx && !dy;
      c.uniform2f(u.uOff, dx, dy);
      g.ln.forEach((l, k) => {
        if (!l.n) return;
        if (top) c.uniform4f(u.uCol, col[k][0] * a, col[k][1] * a, col[k][2] * a, a); else c.uniform4f(u.uCol, 0, 0, 0, dark);
        c.bindVertexArray(l.vao);
        c.drawArrays(c.LINES, 0, l.n);
      });
    }
  }
  c.disable(c.BLEND);
  c.bindVertexArray(null);
  c.activeTexture(c.TEXTURE0);
  c.useProgram(g.own);
}

/** The coarse coasts of the globe are left out inside the pass: there are the fine ones. */
function lrptgClip(g, G) {
  const { ks, C, V } = lrptg, R = ks.length, v = G.v();
  if (R < 2) return;
  g.beginPath();
  g.rect(0, 0, G.w, G.h);
  const pt = (r, q, first) => {
    const i = (r * C + q) * 3, [la, lo] = lrptgLatLon([V[i], V[i + 1], V[i + 2]]);
    let [x, y, z] = G.vec(la, lo);
    if (z < 0) { const n = Math.hypot(x, y) || 1; x /= n; y /= n; }
    g[first ? "moveTo" : "lineTo"](G.cx + x * G.R, G.cy - y * G.R);
  };
  for (let r = 0; r < R; r++) pt(r, 0, !r);
  for (let q = 1; q < C; q++) pt(R - 1, q);
  for (let r = R - 2; r >= 0; r--) pt(r, C - 1);
  for (let q = C - 2; q > 0; q--) pt(0, q);
  g.closePath();
  g.clip("evenodd");
}

/** The satellite over the last line of a pass being received, its rays to both ends of the line. */
const lrptgFlying = () => lrptPic.pic === "live" && lrptInfo && lrptInfo.phase === "receiving" && lrptInfo.pic && !lrptInfo.pic.file && lrptg.ks.length > 1;

function lrptgRays(g, G) {
  if (!lrptgFlying()) return;
  const y = lrptg.ks[lrptg.ks.length - 1] * 8, mid = lrptgAt(LRPT_W / 2, y), s = G.proj(...lrptgLatLon(mid), lrptg.km);
  g.strokeStyle = "rgba(184,216,255,0.7)"; g.lineWidth = 1;
  for (const x of [0, LRPT_W]) {
    const p = G.proj(...lrptgLatLon(lrptgAt(x, y)));
    if (p.z > 0 && s.z > 0) { g.beginPath(); g.moveTo(s.x, s.y); g.lineTo(p.x, p.y); g.stroke(); }
  }
}

lrptg.globe = new Globe($("lrptGlobe"), {
  view: "lrptGlobeView",
  home: () => ({ lat: 48, lon: 15, zoom: 1.4 }),
  qth: () => lrptg.qth,
  time: () => (lrptPic.pic !== "live" && lrptPic.info ? lrptPic.info.t0 : Date.now() / 1000),      // day and night of the pass
  gl: lrptgPaint,
  vec: lrptgClip,
  draw: lrptgRays,
  allZoom: 0,
  items: () => {
    if (!lrptgFlying()) return [];
    const [lat, lon] = lrptgLatLon(lrptgAt(LRPT_W / 2, lrptg.ks[lrptg.ks.length - 1] * 8));
    return [{ key: "sat", label: lrptInfo.pic.name, lat, lon, alt: lrptg.km, shape: "dot", col: "#b8d8ff", lblCol: "#b8d8ff" }];
  },
  pick: () => {},
  note: (m) => { lrptg.err = m; lrptgNote(); },
});

function lrptgNote() {
  const t = lrptg.err || (lrptPic.rows ? "" : "No picture yet. Switch METEOR-M ON: it receives every pass over the horizon by itself.");
  $("lrptGlobeNote").textContent = t;
  $("lrptGlobeNote").hidden = !t;
}

function lrptgSet(on) {
  lrptg.on = on;
  store("lrpt3d", on ? "1" : "");
  $("lrpt3d").checked = on;
  $("lrptGlobe").hidden = !on;
  $("lrptBox").hidden = on;
  lrptg.err = "";
  if (on) lrptgUpdate(); else lrptgClear();
}
$("lrpt3d").addEventListener("change", (e) => { lrptgSet(e.target.checked); lrptDraw(); });
$("lrptBorders").addEventListener("change", () => { if (lrptg.on) lrptg.globe.later(); });
// the page was opened: what came meanwhile
new ResizeObserver(() => { if (lrptg.on && lrptShown()) { lrptRender(); lrptDraw(); lrptgUpdate(); } }).observe($("lrptGlobe"));
lrptgSet(lrptg.on);
