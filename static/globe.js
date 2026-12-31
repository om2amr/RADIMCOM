"use strict";
// GLOBE (globe.js): the maps of the decoders as a globe turned with the mouse, with day, night and the gray line (the
// twilight band) of this moment; used by ft8globe.js (FT8), decglobe.js (WSPR, HFDL) and satglobe.js (satellites).
// WebGL2: the land (Natural Earth, world.js) is drawn once into a texture; the GPU projects it and shades every pixel by
// the sun, so the CPU only makes a rotation matrix and draws the few marks on a 2D canvas over it. Drawn only on a
// change (drag, zoom, new data of the decoder), no animation loop; nothing while its tab is hidden.
// An overlay over the Leaflet map of the decoder (the host element), which stays under it (its selection logic) without
// its tiles; without WebGL2 the globe is left out and the map shows as before.
// Uses app.js globals: uiScale, store, recall, satAsset, satSubsolar; world.js: WORLD_LAND, WORLD_BORDERS.

const GLOBE_TEX_W = 2048, GLOBE_ZMIN = 0.8, GLOBE_ZMAX = 25, GLOBE_ZVEC = 2.5, GLOBE_RAD = Math.PI / 180;
let globeVec = null;     // the coasts and borders as vectors (sharp above GLOBE_ZVEC, where the texture gets blurred), shared
const GLOBE_PLANE_D = "M12 2c.6 0 1 .9 1 2v5.2l8 4.6v2l-8-2.5v4.9l2.2 1.6V21L12 20.2 8.8 21v-1.2L11 18.2v-4.9l-8 2.5v-2l8-4.6V4c0-1.1.4-2 1-2z";
const GLOBE_PLANE = typeof Path2D === "function" ? new Path2D(GLOBE_PLANE_D) : null;

// ---------- WebGL: the sphere, its shading by the sun, the locator fields ----------

const GLOBE_VS = `#version 300 es
void main() { vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2); gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0); }`;

const GLOBE_FS = `#version 300 es
precision highp float;
uniform sampler2D uTex;
uniform mat3 uRot;      // view -> Earth
uniform vec2 uC;        // the centre of the globe, device pixels from the bottom left
uniform float uR;       // its radius, device pixels
uniform vec3 uSun;      // the direction of the sun in the Earth frame
uniform float uGrid;    // 1 = the WW locator fields (20 x 10 degrees)
out vec4 o;
const float PI = 3.14159265;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
void main() {
  vec2 q = (gl_FragCoord.xy - uC) / uR;
  float r = length(q);
  // the sky: a few fixed stars, the glow of the atmosphere around the limb
  vec3 sky = vec3(0.010, 0.020, 0.036);
  float h = hash(floor(gl_FragCoord.xy / 2.0));
  if (h > 0.9975) sky += vec3(0.50, 0.56, 0.66) * (h - 0.9975) / 0.0025;
  sky += vec3(0.22, 0.52, 0.85) * 0.55 * exp(-max(r - 1.0, 0.0) / 0.035);
  // the Earth: no branch before the texture, the derivatives stay defined
  float z = sqrt(max(0.0, 1.0 - r * r));
  vec3 e = uRot * vec3(q / max(r, 1.0), z);
  float lat = asin(clamp(e.z, -1.0, 1.0)), lon = atan(e.y, e.x);
  vec2 uv = vec2(lon / (2.0 * PI) + 0.5, 0.5 - lat / PI);
  // the mip level without a seam at 180 degrees: the smaller of the two u derivatives (Tarini)
  float u2 = fract(uv.x + 0.5) - 0.5;
  vec2 gx = vec2(dFdx(uv.x), dFdx(uv.y)), gy = vec2(dFdy(uv.x), dFdy(uv.y));
  float gx2 = dFdx(u2), gy2 = dFdy(u2);
  if (abs(gx2) < abs(gx.x)) gx.x = gx2;
  if (abs(gy2) < abs(gy.x)) gy.x = gy2;
  vec3 col = textureGrad(uTex, uv, gx, gy).rgb;
  // the WW locator fields
  vec2 f = vec2(degrees(lon) / 20.0, degrees(lat) / 10.0);
  vec2 d = abs(fract(f + 0.5) - 0.5) / max(fwidth(f), vec2(1e-5));
  if (abs(degrees(lat)) > 80.0) d.x = 1e3;
  col = mix(col, vec3(0.56, 0.71, 0.85), (1.0 - smoothstep(0.4, 1.4, min(d.x, d.y))) * 0.30 * uGrid);
  // the sun: day, the gray line (sun 0 to -6 degrees), twilight to -18 degrees, night
  float el = degrees(asin(clamp(dot(e, uSun), -1.0, 1.0)));
  float light = 0.48 + 0.52 * smoothstep(-18.0, 3.0, el);
  col *= light;
  col = mix(col, col * vec3(0.70, 0.82, 1.25), 1.0 - smoothstep(-18.0, -2.0, el));
  float gray = smoothstep(-7.0, -5.0, el) * (1.0 - smoothstep(-0.5, 1.0, el));
  col += vec3(0.42, 0.40, 0.34) * 0.22 * gray;
  // the sphere: a bit darker towards the limb, a bluish rim of the atmosphere
  col *= 0.78 + 0.22 * z;
  col += vec3(0.20, 0.45, 0.80) * 0.45 * pow(1.0 - z, 3.0);
  float inside = 1.0 - smoothstep(1.0 - 1.2 / uR, 1.0 + 0.6 / uR, r);
  o = vec4(mix(sky, col, inside), 1.0);
}`;

function globeShader(gl, type, src) {
  const s = gl.createShader(type);
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(`globe shader: ${gl.getShaderInfoLog(s)}`);
  return s;
}

/** The land, the coasts and the borders on an equirectangular canvas, uploaded as a texture with mipmaps. */
function globeTexture(gl) {
  const W = GLOBE_TEX_W, H = W / 2, c = document.createElement("canvas");
  c.width = W; c.height = H;
  const g = c.getContext("2d"), X = (v) => ((v / 10 + 180) / 360) * W, Y = (v) => ((90 - v / 10) / 180) * H;
  g.fillStyle = "#0b1d2e"; g.fillRect(0, 0, W, H);
  g.lineJoin = "round";
  g.fillStyle = "#2a4542"; g.strokeStyle = "#7aa89a"; g.lineWidth = 1.3;
  for (const ring of WORLD_LAND) {
    g.beginPath();
    for (let i = 0; i < ring.length; i += 2) (i ? g.lineTo : g.moveTo).call(g, X(ring[i]), Y(ring[i + 1]));
    g.closePath(); g.fill(); g.stroke();
  }
  g.strokeStyle = "rgba(140,180,168,0.55)"; g.lineWidth = 0.8;
  for (const line of WORLD_BORDERS) {
    g.beginPath();
    for (let i = 0; i < line.length; i += 2) (i ? g.lineTo : g.moveTo).call(g, X(line[i]), Y(line[i + 1]));
    g.stroke();
  }
  const t = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, t);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
  gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const an = gl.getExtension("EXT_texture_filter_anisotropic");      // sharper towards the limb
  if (an) gl.texParameterf(gl.TEXTURE_2D, an.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(4, gl.getParameter(an.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
  return t;
}

const globeUnit = (la, lo) => [Math.cos(la * GLOBE_RAD) * Math.cos(lo * GLOBE_RAD), Math.cos(la * GLOBE_RAD) * Math.sin(lo * GLOBE_RAD), Math.sin(la * GLOBE_RAD)];

/** Each ring / line of world.js with its centre (unit vector) and angular radius, made once: lets the vector coasts
 *  draw only what is in the view. */
function globeVecPrep() {
  globeVec = [];
  for (const [src, border] of [[WORLD_LAND, false], [WORLD_BORDERS, true]]) {
    for (const ring of src) {
      const c = [0, 0, 0];
      for (let i = 0; i < ring.length; i += 2) { const p = globeUnit(ring[i + 1] / 10, ring[i] / 10); c[0] += p[0]; c[1] += p[1]; c[2] += p[2]; }
      const n = Math.hypot(c[0], c[1], c[2]) || 1;
      c[0] /= n; c[1] /= n; c[2] /= n;
      let cmin = 1;
      for (let i = 0; i < ring.length; i += 2) { const p = globeUnit(ring[i + 1] / 10, ring[i] / 10); cmin = Math.min(cmin, p[0] * c[0] + p[1] * c[1] + p[2] * c[2]); }
      globeVec.push({ ring, border, c, r: Math.acos(Math.max(-1, Math.min(1, cmin))) });
    }
  }
}

/** Distance (km) and azimuth (°) from a to b, great circle. */
function globeDistAz(a, lat, lon) {
  const r = GLOBE_RAD, f1 = a.lat * r, f2 = lat * r, dl = (lon - a.lon) * r;
  const d = Math.acos(Math.min(1, Math.sin(f1) * Math.sin(f2) + Math.cos(f1) * Math.cos(f2) * Math.cos(dl))) * 6371;
  const az = (Math.atan2(Math.sin(dl) * Math.cos(f2), Math.cos(f1) * Math.sin(f2) - Math.sin(f1) * Math.cos(f2) * Math.cos(dl)) / r + 360) % 360;
  return { km: Math.round(d), az: Math.round(az) };
}

/**
 * One globe over a Leaflet map element. Options (o):
 *   view: the localStorage key of its view; home(): {lat, lon, zoom} of the first view (else 50 N 15 E, 1.2);
 *   items(): the marks, [{key, lat, lon, col, shape: "tri" | "dot" | "plane" | "gs", hdg (plane, degrees), sel, old,
 *     fresh, rank (higher on top), ts, label, tip (its label only under the mouse), chip: {t, col}, lblCol, lblTxt,
 *     ring (colour of a ring around it),
 *     track: [[lat, lon] …], trackCol, trackW, alt (km above the ground), edge (out of the picture: an arrow at its
 *     edge)}];
 *   qth(): {lat, lon} or null; grid(): the locator fields on; allZoom: from this zoom every label shows (else only
 *   the one under the mouse); draw(g, G): own lines drawn under the marks; gl(gl, G): own WebGL drawing on the Earth (it
 *   puts the program of the globe back); vec(g, G): a clip for the vector coasts; time(): the time of the sun (else now);
 *   pick(key): a click on a mark; blank(): a click beside the marks or × of the popup; dbl(key): a double click on a
 *   mark or on its open popup; drag(): the user began to turn it; zmin: the lowest zoom; pop(key): the HTML of the popup of a mark (null = none); note(msg): where an error goes.
 */
class Globe {
  constructor(host, o) {
    Object.assign(this, { host, o, el: null, gl: null, ov: null, loc: null, pop: null, popKey: null, hover: null, drag: null,
      raf: 0, anim: 0, building: false, failed: false, w: 0, h: 0, cx: 0, cy: 0, R: 0, hits: [], items: [] });
    try { const v = JSON.parse(recall(o.view) || "null"); this.view = v && Number.isFinite(v.lat) ? v : null; } catch { this.view = null; }
  }

  get ok() { return !this.failed; }

  /** Builds it on the first call (async: world.js); true once it is there. */
  async build() {
    if (this.el) return true;
    if (this.failed || this.building) return false;
    this.building = true;
    try {
      await satAsset("/static/world.js");
      const el = document.createElement("div");
      el.className = "globe";
      el.innerHTML = '<canvas class="gb-gl"></canvas><canvas class="gb-ov"></canvas>' +
        '<div class="gb-pop" hidden><button class="gb-x" title="Close">×</button><div class="gb-pc"></div></div>';
      const gl = el.querySelector(".gb-gl").getContext("webgl2", { antialias: false, alpha: false });
      if (!gl) throw new Error("WebGL2 is not available here: the globe cannot be drawn");
      const prog = gl.createProgram();
      gl.attachShader(prog, globeShader(gl, gl.VERTEX_SHADER, GLOBE_VS));
      gl.attachShader(prog, globeShader(gl, gl.FRAGMENT_SHADER, GLOBE_FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(`globe: ${gl.getProgramInfoLog(prog)}`);
      gl.useProgram(prog);
      const loc = {};
      for (const n of ["uTex", "uRot", "uC", "uR", "uSun", "uGrid"]) loc[n] = gl.getUniformLocation(prog, n);
      globeTexture(gl);
      Object.assign(this, { el, gl, loc, ov: el.querySelector(".gb-ov"), pop: el.querySelector(".gb-pop") });
      this.host.append(el);
      this.mouse();
      new ResizeObserver(() => this.later()).observe(el);
      this.later();
      return true;
    } catch (e) {
      this.failed = true;                        // the map stays, the reason under it
      if (this.o.note) this.o.note(e.message);
      return false;
    } finally { this.building = false; }
  }

  mouse() {
    const el = this.el, cv = this.ov;
    // Leaflet under it must not see the mouse (it would pan / zoom the hidden map)
    for (const ev of ["mousedown", "pointerdown", "touchstart", "click", "dblclick", "wheel", "contextmenu"]) el.addEventListener(ev, (e) => e.stopPropagation());
    cv.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      cv.setPointerCapture(e.pointerId);
      this.anim++; this.turning = false;             // a turn under way ends
      this.drag = { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, moved: false };
      cv.classList.add("grab");
    });
    cv.addEventListener("pointermove", (e) => {
      const d = this.drag;
      if (!d) {
        const key = this.hit(e);
        cv.style.cursor = key ? "pointer" : "";
        if (key !== this.hover) { this.hover = key; this.later(); }      // its label as a tooltip
        return;
      }
      if (!d.moved && Math.abs(e.clientX - d.x0) + Math.abs(e.clientY - d.y0) > 4) { d.moved = true; if (this.o.drag) this.o.drag(); }
      const k = 1 / this.R / GLOBE_RAD / uiScale, v = this.v();
      v.lon = ((v.lon - (e.clientX - d.x) * k + 540) % 360) - 180;
      v.lat = Math.max(-85, Math.min(85, v.lat + (e.clientY - d.y) * k));
      d.x = e.clientX; d.y = e.clientY;
      this.later();
    });
    cv.addEventListener("pointerup", (e) => {
      const d = this.drag;
      if (!d) return;
      this.drag = null;
      cv.classList.remove("grab");
      if (d.moved) { this.keep(); return; }
      const key = this.hit(e);
      if (key) { if (this.o.pick) this.o.pick(key); else this.popup(key); } else this.unpick();
    });
    cv.addEventListener("pointerleave", () => { if (this.hover) { this.hover = null; this.later(); } });
    cv.addEventListener("pointercancel", () => { this.drag = null; cv.classList.remove("grab"); });
    cv.addEventListener("dblclick", (e) => { const key = this.hit(e); if (key && this.o.dbl) this.o.dbl(key); });
    cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      const v = this.v();
      v.zoom = Math.max(this.o.zmin ?? GLOBE_ZMIN, Math.min(GLOBE_ZMAX, v.zoom * Math.exp(-e.deltaY * 0.0015)));
      this.later();
      clearTimeout(this.keepT);
      this.keepT = setTimeout(() => this.keep(), 600);
    }, { passive: false });
    this.pop.querySelector(".gb-x").addEventListener("click", () => this.unpick());
    this.pop.addEventListener("dblclick", (e) => {     // the open popup: a double click acts on its mark (links stay links)
      if (e.target.closest("a") || !this.popKey || !this.o.dbl) return;
      window.getSelection()?.removeAllRanges();
      this.o.dbl(this.popKey);
    });
  }

  /** A click beside the marks / × of the popup: the popup closed, the decoder drops its selection. */
  unpick() {
    const had = this.popKey;
    this.popKey = null;
    if (this.pop) this.pop.hidden = true;
    if (this.o.blank) this.o.blank(had);
    this.later();
  }

  v() {
    if (!this.view) { const h = this.o.home && this.o.home(); this.view = { lat: h ? h.lat : 50, lon: h ? h.lon : 15, zoom: (h && h.zoom) || 1.2 }; }
    return this.view;
  }
  keep() { store(this.o.view, JSON.stringify(this.view)); }

  /** The mark under the mouse (its symbol or its label), or null. */
  hit(e) {
    if (!this.ov) return null;
    const b = this.ov.getBoundingClientRect(), s = uiScale, x = (e.clientX - b.left) / s, y = (e.clientY - b.top) / s;   // window -> layout px (a scaled page)
    let best = null, bd = 81;
    for (const h of this.hits) {
      if (h.box && x >= h.box[0] && x <= h.box[2] && y >= h.box[1] && y <= h.box[3]) return h.key;
      const d = (h.x - x) ** 2 + (h.y - y) ** 2;
      if (d < bd) { bd = d; best = h.key; }
    }
    return best;
  }

  /** Redraw at the next frame (at most one per frame). */
  later() {
    if (!this.raf && this.el) this.raf = requestAnimationFrame(() => { this.raf = 0; this.draw(); });
  }

  /** (lat, lon, km above the ground) -> [x right, y up, z to us] in Earth radii from its centre. */
  vec(lat, lon, alt = 0) {
    const v = this.v(), p0 = v.lat * GLOBE_RAD, p = lat * GLOBE_RAD, dl = (lon - v.lon) * GLOBE_RAD, cp = Math.cos(p), k = 1 + alt / 6371;
    return [k * cp * Math.sin(dl), k * (Math.cos(p0) * Math.sin(p) - Math.sin(p0) * cp * Math.cos(dl)),
      k * (Math.sin(p0) * Math.sin(p) + Math.cos(p0) * cp * Math.cos(dl))];
  }

  /** (lat, lon, alt) -> CSS pixels of the overlay and z (> 0 = seen: on our side, or raised and beside the limb). */
  proj(lat, lon, alt = 0) {
    const [x, y, z] = this.vec(lat, lon, alt), out = alt ? Math.hypot(x, y) - 1 : 0;
    return { x: this.cx + x * this.R, y: this.cy - y * this.R, z: out > 0 ? Math.max(z, Math.min(1, out * 20)) : z };
  }

  /** A mark out of the picture: its point moved to the edge, in its direction (it.p.dir, for the arrow). */
  toEdge(p) {
    const m = 12, dx = p.x - this.cx, dy = p.y - this.cy, k = Math.min((this.cx - m) / Math.abs(dx || 1e-9), (this.cy - m) / Math.abs(dy || 1e-9));
    if (k < 1) { p.x = this.cx + dx * k; p.y = this.cy + dy * k; p.dir = Math.atan2(dx, -dy); }
  }

  draw() {
    if (!this.el || this.el.hidden) return;
    const w = this.el.clientWidth, h = this.el.clientHeight, dpr = window.devicePixelRatio || 1;
    if (!w || !h) return;                          // its tab hidden: nothing
    const v = this.v();
    Object.assign(this, { w, h, cx: w / 2, cy: h / 2, R: v.zoom * 0.46 * Math.min(w, h) });
    const gl = this.gl, glc = gl.canvas, W = Math.round(w * dpr), H = Math.round(h * dpr);
    for (const c of [glc, this.ov]) if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    const la = v.lat * GLOBE_RAD, lo = v.lon * GLOBE_RAD, sl = Math.sin(la), cl = Math.cos(la), so = Math.sin(lo), co = Math.cos(lo);
    const sun = satSubsolar(this.o.time ? this.o.time() : Date.now() / 1000), sa = sun.lat * GLOBE_RAD, sb = sun.lon * GLOBE_RAD;
    gl.viewport(0, 0, W, H);
    gl.uniformMatrix3fv(this.loc.uRot, false, [-so, co, 0, -sl * co, -sl * so, cl, cl * co, cl * so, sl]);
    gl.uniform2f(this.loc.uC, this.cx * dpr, H - this.cy * dpr);
    gl.uniform1f(this.loc.uR, this.R * dpr);
    gl.uniform3f(this.loc.uSun, Math.cos(sa) * Math.cos(sb), Math.cos(sa) * Math.sin(sb), Math.sin(sa));
    gl.uniform1f(this.loc.uGrid, this.o.grid && this.o.grid() ? 1 : 0);
    gl.uniform1i(this.loc.uTex, 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    if (this.o.gl) this.o.gl(gl, this);
    this.overlay(dpr);
  }

  /** The coasts and borders in view as sharp lines (zoomed in). */
  vecDraw(g) {
    if (!globeVec) globeVecPrep();
    const v = this.v(), vc = globeUnit(v.lat, v.lon);
    const d = Math.hypot(this.w, this.h) / 2 / this.R, view = d >= 1 ? Math.PI / 2 : Math.asin(d);   // the angle the view reaches from its centre
    for (const border of [false, true]) {
      g.strokeStyle = border ? "rgba(140,180,168,0.5)" : "rgba(122,168,154,0.85)";
      g.lineWidth = border ? 0.8 : 1.1;
      g.beginPath();
      for (const it of globeVec) {
        if (it.border !== border) continue;
        if (Math.acos(Math.max(-1, Math.min(1, vc[0] * it.c[0] + vc[1] * it.c[1] + vc[2] * it.c[2]))) > view + it.r) continue;
        const r = it.ring;
        let on = false;
        for (let i = 0; i < r.length; i += 2) {
          const p = this.proj(r[i + 1] / 10, r[i] / 10);
          if (p.z <= 0) { on = false; continue; }
          if (on) g.lineTo(p.x, p.y); else g.moveTo(p.x, p.y);
          on = true;
        }
      }
      g.stroke();
    }
  }

  overlay(dpr) {
    const g = this.ov.getContext("2d"), v = this.v(), o = this.o, qth = o.qth ? o.qth() : null;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, this.w, this.h);
    const fade = (z) => Math.max(0, Math.min(1, z / 0.1));
    if (v.zoom >= GLOBE_ZVEC) { g.save(); if (o.vec) o.vec(g, this); this.vecDraw(g); g.restore(); }
    // the field labels of the locator grid (JN…), in the lower left corner of each field like on the map
    if (o.grid && o.grid()) {
      g.font = "600 11px system-ui, sans-serif"; g.fillStyle = "#8fb4d8"; g.textBaseline = "bottom";
      for (let i = 0; i < 18; i++) {
        for (let j = 0; j < 18; j++) {
          const p = this.proj(j * 10 - 90, i * 20 - 180);
          if (p.z < 0.15) continue;
          g.globalAlpha = 0.45 * fade(p.z - 0.15);
          g.fillText(String.fromCharCode(65 + i, 65 + j), p.x + 3, p.y - 3);
        }
      }
      g.globalAlpha = 1;
    }
    // the marks: by rank, the newer ones on top
    const items = (o.items ? o.items() : []).sort((a, b) => (a.rank || 0) - (b.rank || 0) || (a.ts || 0) - (b.ts || 0));
    for (const it of items) { it.p = this.proj(it.lat, it.lon, it.alt); if (it.edge) this.toEdge(it.p); }
    this.items = items;
    // the tracks (HFDL: the positions sent by the aircraft)
    for (const it of items) if (it.track && it.track.length > 1) this.line(g, it.track, it.trackCol || "#fff", it.trackW || 1.5);
    // the great circle from the QTH to the selected one, its distance and azimuth in the middle
    const sel = items.find((it) => it.sel);
    if (sel && qth) this.path(g, qth, [sel.lat, sel.lon], globeDistAz(qth, sel.lat, sel.lon));
    if (o.draw) o.draw(g, this);
    this.hits = [];
    for (const it of items) {
      const p = it.p;
      if (p.z <= 0) continue;
      g.globalAlpha = (it.old ? 0.45 : 1) * fade(p.z);
      g.fillStyle = it.col; g.strokeStyle = "rgba(0,0,0,0.8)"; g.lineWidth = 1.6; g.lineJoin = "round";
      if (it.fresh) { g.shadowColor = "#fff"; g.shadowBlur = 6; }
      if (it.shape === "plane" && GLOBE_PLANE) {
        // the heading turned to the screen: the angle of the north at this point plus the heading
        const n = this.proj(Math.min(89.9, it.lat + 0.2), it.lon, it.alt), north = Math.atan2(n.x - p.x, p.y - n.y);
        g.save();
        g.translate(p.x, p.y); g.rotate(north + (it.hdg || 0) * GLOBE_RAD); g.scale(0.85, 0.85); g.translate(-12, -12);
        g.lineWidth = 1.6; g.stroke(GLOBE_PLANE); g.fill(GLOBE_PLANE);
        g.restore();
      } else if (p.dir != null) {
        g.save();
        g.translate(p.x, p.y); g.rotate(p.dir);
        g.beginPath(); g.moveTo(0, -8); g.lineTo(6, 4); g.lineTo(-6, 4); g.closePath(); g.stroke(); g.fill();
        g.restore();
      } else {
        g.beginPath();
        if (it.shape === "dot") g.arc(p.x, p.y, 5, 0, 2 * Math.PI);
        else {
          const s = it.shape === "gs" ? 4.5 : 6;
          g.moveTo(p.x, p.y - s); g.lineTo(p.x + s, p.y + s * 5 / 6); g.lineTo(p.x - s, p.y + s * 5 / 6); g.closePath();
        }
        g.stroke(); g.fill();
      }
      g.shadowBlur = 0;
      if (it.ring) { g.strokeStyle = it.ring; g.lineWidth = 2; g.beginPath(); g.arc(p.x, p.y, 8.5, 0, 2 * Math.PI); g.stroke(); }
      this.hits.push({ key: it.key, x: p.x, y: p.y, box: null });
    }
    g.globalAlpha = 1;
    // the QTH
    if (qth) {
      const q = this.proj(qth.lat, qth.lon);
      if (q.z > 0) {
        g.fillStyle = "#ff5a3c"; g.strokeStyle = "#000"; g.lineWidth = 2;
        g.beginPath(); g.arc(q.x, q.y, 5, 0, 2 * Math.PI); g.stroke(); g.fill();
        g.strokeStyle = "rgba(255,90,60,0.45)"; g.lineWidth = 1.5;
        g.beginPath(); g.arc(q.x, q.y, 9, 0, 2 * Math.PI); g.stroke();
      }
    }
    // the labels: all of them from the zoom allZoom (the top ones first; one that would overlap a label already drawn is
    // left out), else only the one under the mouse, as a tooltip
    // (a mark with tip: true only under the mouse, also then)
    const boxes = [], all = v.zoom >= (o.allZoom ?? GLOBE_ZMAX) - 0.01, hov = this.hover && items.find((it) => it.key === this.hover);
    const lbl = all ? items.filter((it) => !it.tip && it !== hov) : [];
    if (hov) lbl.push(hov);                        // the last = the first drawn: the one under the mouse always shows
    g.font = "700 10px ui-monospace, 'Cascadia Mono', Consolas, monospace"; g.textBaseline = "middle";
    for (let k = lbl.length - 1; k >= 0; k--) {
      const s = lbl[k], p = s.p, under = s === hov && (!all || s.tip);
      if (!s.label || p.z < 0.12) continue;
      const ch = s.chip, cw = g.measureText(s.label).width, rw = ch ? g.measureText(ch.t).width + 6 : 0;
      // the tooltip under the mouse goes above the mark (the pointer covers what is below it)
      const bw = cw + rw + 8, bh = 14;
      let bx = Math.round(p.x - bw / 2), by = Math.round(under ? p.y - 11 - bh : p.y + 8);
      if (s.alt && p.x > 0 && p.x < this.w && p.y > 0 && p.y < this.h) {     // a satellite near the edge: its label stays inside, at the bottom above it
        bx = Math.max(2, Math.min(this.w - bw - 3, bx));
        if (by + bh > this.h - 2) by = Math.round(p.y - 11 - bh);
      }
      const box = [bx, by, bx + bw, by + bh];
      if (boxes.some((b) => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) continue;
      boxes.push(box);
      g.globalAlpha = fade(p.z - 0.12);
      g.fillStyle = s.sel ? "rgba(60,10,8,0.9)" : "rgba(8,12,16,0.82)";
      g.strokeStyle = s.sel ? "#ff4b3c" : s.lblCol || "rgba(255,255,255,0.35)";
      g.lineWidth = 1;
      g.beginPath(); g.roundRect(bx + 0.5, by + 0.5, bw, bh, 3); g.fill(); g.stroke();
      g.fillStyle = !s.sel && s.lblTxt ? s.lblTxt : "#fff";
      g.fillText(s.label, bx + 4, by + bh / 2 + 1);
      if (ch) {
        g.fillStyle = ch.col;
        g.beginPath(); g.roundRect(bx + 6 + cw, by + 2.5, rw - 2, bh - 4, 2); g.fill();
        g.fillStyle = "#0b0f14"; g.fillText(ch.t, bx + 8 + cw, by + bh / 2 + 1);
      }
      const hit = this.hits.find((h) => h.key === s.key);
      if (hit) hit.box = box;
    }
    g.globalAlpha = 1;
    this.popPlace();
  }

  /** Points [[lat, lon] …] as a line, only the part on the side we see (short steps: straight between them). */
  line(g, pts, col, lw, dash = []) {
    g.strokeStyle = col; g.lineWidth = lw; g.setLineDash(dash); g.globalAlpha = 0.7;
    g.beginPath();
    let on = false;
    for (const [la, lo] of pts) {
      const p = this.proj(la, lo);
      if (p.z <= 0) { on = false; continue; }
      if (on) g.lineTo(p.x, p.y); else g.moveTo(p.x, p.y);
      on = true;
    }
    g.stroke(); g.setLineDash([]); g.globalAlpha = 1;
  }

  /** A great circle from a ({lat, lon}) to b ([lat, lon]), only the part on the side we see; its distance label in the middle. */
  path(g, a, b, da, col = "#ff4b3c", dash = [5, 4], lw = 1.6) {
    const A = globeUnit(a.lat, a.lon), B = globeUnit(b[0], b[1]);
    const om = Math.acos(Math.max(-1, Math.min(1, A[0] * B[0] + A[1] * B[1] + A[2] * B[2])));
    if (om < 1e-6) return;
    const n = Math.max(8, Math.ceil(om / GLOBE_RAD / 2)), pts = [];
    for (let i = 0; i <= n; i++) {
      const t = i / n, ka = Math.sin((1 - t) * om) / Math.sin(om), kb = Math.sin(t * om) / Math.sin(om);
      const x = ka * A[0] + kb * B[0], y = ka * A[1] + kb * B[1], z = ka * A[2] + kb * B[2];
      pts.push(this.proj(Math.asin(z) / GLOBE_RAD, Math.atan2(y, x) / GLOBE_RAD));
    }
    g.strokeStyle = col; g.lineWidth = lw; g.setLineDash(dash);
    g.beginPath();
    let on = false;
    for (const p of pts) {
      if (p.z <= 0) { on = false; continue; }
      if (on) g.lineTo(p.x, p.y); else g.moveTo(p.x, p.y);
      on = true;
    }
    g.stroke(); g.setLineDash([]);
    const m = pts[n >> 1];
    if (da && m.z > 0.1) {
      const t = `${da.km.toLocaleString("en")} km · ${da.az}°`;
      g.font = "600 11px ui-monospace, 'Cascadia Mono', Consolas, monospace"; g.textBaseline = "middle";
      const tw = g.measureText(t).width + 10;
      g.fillStyle = "rgba(60,10,8,0.88)"; g.strokeStyle = "#ff4b3c"; g.lineWidth = 1;
      g.beginPath(); g.roundRect(Math.round(m.x - tw / 2) + 0.5, Math.round(m.y - 8) + 0.5, tw, 16, 3); g.fill(); g.stroke();
      g.fillStyle = "#ffd9d4"; g.fillText(t, Math.round(m.x - tw / 2) + 5, Math.round(m.y) + 1);
    }
  }

  /** The popup of a mark (o.pop gives its HTML), turned to it when asked; null = closed. */
  popup(key, pan = false) {
    if (!this.el) return;
    this.popKey = key;
    this.popFill();
    if (pan && this.popKey) {
      const it = this.o.items().find((i) => i.key === key);
      if (it) this.turnTo(it.lat, it.lon);
    }
    this.later();
  }

  popFill() {
    const html = this.popKey && this.o.pop ? this.o.pop(this.popKey) : "";
    if (!html) { this.popKey = null; this.pop.hidden = true; return; }
    this.pop.querySelector(".gb-pc").innerHTML = html;
  }

  /** Above its mark; hidden behind the globe. */
  popPlace() {
    const pop = this.pop, it = this.popKey && this.items.find((i) => i.key === this.popKey), p = it && it.p;
    if (!p || p.z <= 0.05) { pop.hidden = true; return; }
    pop.hidden = false;
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    pop.style.left = `${Math.round(Math.max(4, Math.min(this.w - pw - 4, p.x - pw / 2)))}px`;
    pop.style.top = `${Math.round(Math.max(4, p.y - ph - 12))}px`;
  }

  /** A short turn to (lat, lon), 0.4 s. */
  turnTo(lat, lon) {
    const v = this.v(), lat0 = v.lat, lon0 = v.lon, dlon = ((lon - lon0 + 540) % 360) - 180, t0 = performance.now(), id = ++this.anim;
    this.turning = true;
    const step = (t) => {
      if (this.anim !== id) return;
      const k = Math.min(1, (t - t0) / 400), e = k * (2 - k);
      v.lat = lat0 + (Math.max(-85, Math.min(85, lat)) - lat0) * e;
      v.lon = ((lon0 + dlon * e + 540) % 360) - 180;
      this.draw();
      if (k < 1) requestAnimationFrame(step); else { this.turning = false; this.keep(); }
    };
    requestAnimationFrame(step);
  }
}
