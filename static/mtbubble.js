// DECODERS › GRAVES › LIVE: info bubbles over the small waterfall (2 minutes and shorter views).
// Each echo of the last span gets a bubble with a leader line to where it is on the waterfall: the kind (UNDER / OVER /
// HEAD, SAT, PLANE), its SNR and length; a meteor its estimated magnitude and meteoroid size (meteor_size.py), a
// satellite its name and where it is, an aircraft its flight, level and type. Switched in GRAVES › SETTINGS › BUBBLES
// (kept in the browser). Cheap: the bubbles are built only when the echoes change (a new one, an identification that
// came later, another span / size / width), every frame of the waterfall only moves their layer (one transform).
// Hooks in app.js: mtRender -> mtBubRender(d), mtReset -> mtBubRender(null), mtScopeShift -> mtBubShift(t1).

const MTB_MAX = 24;                     // at most this many echoes labelled (the newest)
const MTB_KINDS = ["met", "sat", "plane"];
var mtBub = { sig: "", ref: 0, span: 60, W: 0, seen: new Set() };
const mtBubWanted = () => recall("mtBub") === "1";
const mtBubOn = () => mtBubWanted() && mtSpan() <= 120;
function mtBubKinds() {
  const r = recall("mtBubKinds");
  return new Set(r == null ? MTB_KINDS : r.split(",").filter((k) => MTB_KINDS.includes(k)));
}
const mtBubKindOf = (e) => (e.kind === "under" || e.kind === "over" ? "met" : e.kind);

/** The layer over the waterfall canvas (made once): clipped at the edges, moved as one with the waterfall. */
function mtBubLayer() {
  let lay = document.getElementById("mtBubLay");
  if (lay) return lay;
  const cv = document.getElementById("mtWf");
  if (!cv) return null;
  lay = document.createElement("div");
  lay.id = "mtBubLay";
  lay.className = "mtb-layer";
  lay.hidden = true;
  lay.innerHTML = `<div class="mtb-mv" id="mtBubMv"></div>`;
  cv.after(lay);                         // under the gear and the Hz labels (they come later in the box)
  lay.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-ts]");
    if (!b || typeof mtDetOpen !== "function") return;
    store("mtTab", "hist");               // the detail is on HISTORY, beside the echoes
    mtTabShow();
    mtDetOpen(Number(b.dataset.ts));
  });
  return lay;
}

/** A mass in mg as µg / mg / g. */
function mtBubMass(mg) {
  if (!(mg > 0)) return "";
  if (mg < 1) return `${+(mg * 1000).toPrecision(2)} µg`;
  if (mg < 1000) return `${+mg.toPrecision(2)} mg`;
  return `${+(mg / 1000).toPrecision(2)} g`;
}
const mtBubSigned = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v)}`;

/** The inside of one bubble: [kind class, html, the whole text for the tooltip]. */
function mtBubHtml(e) {
  const k = MT_KIND[e.kind] || MT_KIND.under, chip = (cls, t, tip) => `<span class="mt-k ${cls}"${tip ? ` title="${mtEsc(tip)}"` : ""}>${t}</span>`;
  const head = `${chip(k[1], k[2], k[0])}`;
  const base = `${e.snr.toFixed(0)} dB · ${e.dur < 10 ? e.dur.toFixed(1) : Math.round(e.dur)} s`;
  if (e.kind === "sat" || e.kind === "plane") {
    const name = mtSatName(e) || (e.kind === "sat" ? "identifying…" : "");
    let sub = `${base} · ${mtBubSigned(e.doppler)} Hz`;
    if (e.kind === "sat" && e.sat && e.sat.norad) sub = `EL ${Math.round(e.sat.el)}° · AZ ${Math.round(e.sat.az)}° · ${e.sat.km} km`;
    if (e.kind === "plane" && e.air && e.air.hex) {
      const a = e.air;
      sub = [`FL${String(Math.round(a.alt_ft / 100)).padStart(3, "0")}`, a.type || "", `${a.km} km`].filter(Boolean).join(" · ");
    }
    return [`<div class="mtb-r1">${head}<b class="mtb-name">${mtEsc(name)}</b></div><div class="mtb-r2">${mtEsc(sub)}</div>`, mtSatName(e, true)];
  }
  // a meteor: the estimate of meteor_size.py (within a factor of a few), the eye and fireball limits for the fun of it
  const s = e.est, h = e.head;
  let r1 = head + (h ? chip("mt-head", "HEAD", "Head echo: the reflection from the meteoroid itself") : "") + `<span class="mtb-v">${base}</span>`;
  let r2 = `${mtBubSigned(e.doppler)} Hz`, tip = `${k[0]} ${e.time} UTC · ${e.snr} dB · ${e.dur} s · Doppler ${mtBubSigned(e.doppler)} Hz`;
  if (s) {
    const mag = `${mtBubSigned(s.mag)} mag`;
    r2 = `<b class="mtb-mag">${mag}</b> · ~${s.mm} mm · ${mtBubMass(s.mg)}`;
    if (s.mag <= -4) r2 += ` ${chip("mtb-fire", "FIREBALL", "Brighter than −4 mag (Venus): a fireball, seen even from a town")}`;
    else if (s.mag <= 5) r2 += ` ${chip("mtb-eye", "EYE", "Up to +5 mag: would be seen by the naked eye under a dark night sky")}`;
    tip += `\nEstimated: ${mag}, meteoroid ~${s.mm} mm (${s.mm_lo}–${s.mm_hi} mm), ${mtBubMass(s.mg)} (within a factor of a few)`;
  }
  if (h && h.slope) tip += `\nHead echo ${mtBubSigned(h.f0)} → ${mtBubSigned(h.f1)} Hz, ${(h.slope / 1000).toFixed(1)} kHz/s`;
  return [`<div class="mtb-r1">${r1}</div><div class="mtb-r2">${r2}</div>`, tip];
}

/** Builds the bubbles when the echoes, the span or the size change (d = mtData; null after a reset). */
function mtBubRender(d) {
  mtBubSetShow();
  const lay = mtBubLayer();
  if (!lay) return;
  const mv = document.getElementById("mtBubMv");
  if (!d || !mtBubOn()) {
    lay.hidden = true;
    if (mtBub.sig) { mv.innerHTML = ""; mtBub.sig = ""; }
    if (!d) mtBub.seen.clear();
    return;
  }
  lay.hidden = false;
  const W = lay.clientWidth, H = lay.clientHeight, span = mtSpan();
  const [lo, hi] = (mtWf.hz || "").split(":").map(Number);
  if (!W || !H || !(hi > lo)) return;                     // the page hidden, or no waterfall yet
  const kinds = mtBubKinds(), t0 = d.now - span - 2;
  const ev = d.events.filter((e) => e.ts + e.dur >= t0 && kinds.has(mtBubKindOf(e))).slice(-MTB_MAX);
  const sig = [span, W, H, mtWf.hz, [...kinds].join(), ev.map((e) => `${e.ts}:${JSON.stringify(e.sat || e.air || "")}:${e.head ? 1 : 0}`).join(",")].join("|");
  if (sig === mtBub.sig) return;
  mtBub.sig = sig;
  const ref = d.now;
  const xOf = (t) => ((t - (ref - span)) / span) * W;
  const yOf = (f) => ((hi - Math.max(lo, Math.min(hi, f))) / (hi - lo)) * H;
  // the bubbles, newest first (they get the best places), measured once together
  const items = ev.slice().reverse().map((e) => {
    const long = e.kind === "sat" || e.kind === "plane";
    const [html, tip] = mtBubHtml(e);
    return { e, x: xOf(long ? e.ts + e.dur / 2 : e.ts), y: yOf(e.doppler), out: e.doppler > hi ? -1 : e.doppler < lo ? 1 : 0, html, tip,
      cls: (MT_KIND[e.kind] || MT_KIND.under)[1] };
  });
  mv.innerHTML = items.map((it) => `<div class="mtb ${it.cls}${mtBub.seen.has(it.e.ts) ? "" : " new"}" data-ts="${it.e.ts}" title="${mtEsc(it.tip)}\nClick: the detail of this echo">${it.html}</div>`).join("");
  const els = [...mv.children], sz = els.map((el) => [el.offsetWidth, el.offsetHeight]);
  const placed = [], M = 3, GAP = 42, RING = 8;            // well above the trace; the ring around it, not over it
  const free = (r) => r.y >= 2 && r.y + r.h <= H - 2 &&
    placed.every((p) => r.x + r.w + M <= p.x || p.x + p.w + M <= r.x || r.y + r.h + M <= p.y || p.y + p.h + M <= r.y);
  let lines = "";
  items.forEach((it, i) => {
    const [w, h] = sz[i], el = els[i];
    const up = it.y > GAP + h + 4;                        // room above: the bubble over the echo, else under it
    let at = null;
    for (let k = 0; !at && k < 6; k++) {
      for (const side of up ? [-1, 1] : [1, -1]) {
        const y = side < 0 ? it.y - GAP - h - k * (h + 4) : it.y + GAP + k * (h + 4);
        for (const dx of [8 - w, -w * 0.55, -w - 16]) {     // right edge at the echo first: it enters with the echo
          const r = { x: it.x + dx, y, w, h };
          if (free(r)) { at = r; break; }
        }
        if (at) break;
      }
    }
    const c = `mtb-ln ${it.cls}`;
    lines += `<circle class="${c}" cx="${it.x.toFixed(1)}" cy="${it.y.toFixed(1)}" r="${it.out ? 4 : RING}"/>`;
    if (!at) { el.remove(); return; }                     // no room: only the ring (its tooltip on the ring is in the table)
    placed.push(at);
    el.style.left = `${at.x.toFixed(1)}px`;
    el.style.top = `${at.y.toFixed(1)}px`;
    // the leader: from the ring to the nearest point of the bubble
    const bx = Math.max(at.x, Math.min(at.x + w, it.x)), by = it.y < at.y ? at.y : at.y + h;
    lines += `<line class="${c}" x1="${it.x.toFixed(1)}" y1="${(it.y + (by > it.y ? RING : -RING)).toFixed(1)}" x2="${bx.toFixed(1)}" y2="${by.toFixed(1)}"/>`;
  });
  mv.insertAdjacentHTML("afterbegin", `<svg class="mtb-svg" width="${W}" height="${H}">${lines}</svg>`);
  for (const it of items) mtBub.seen.add(it.e.ts);
  if (mtBub.seen.size > 500) mtBub.seen = new Set(items.map((it) => it.e.ts));
  mtBub = { ...mtBub, ref, span, W };
  const c = typeof mtWfClock === "function" ? mtWfClock() : null;
  if (c != null) mtBubShift(c);
}

/** Every frame of the waterfall: the layer moved to its moment t1 (as the chart under it, mtScopeShift). */
function mtBubShift(t1) {
  if (!mtBub.sig) return;
  const mv = document.getElementById("mtBubMv");
  if (mv) mv.style.transform = `translateX(${(-((t1 - mtBub.ref) / mtBub.span) * mtBub.W).toFixed(2)}px)`;
}

/** GRAVES › SETTINGS › BUBBLES: the switch, the kinds, the state. */
function mtBubSetShow() {
  const b = document.getElementById("mtBubB");
  if (!b) return;
  const on = mtBubWanted(), kinds = mtBubKinds(), span = mtSpan();
  $("mtBubOn").checked = on;
  for (const x of b.querySelectorAll("[data-bubkind]")) x.checked = kinds.has(x.dataset.bubkind);
  const v = !on ? "off" : span > 120 ? `on · shown at 2 M and shorter (now ${MT_SPANS[span].toLowerCase()})` : "on";
  if ($("mtBubV").textContent !== v) $("mtBubV").textContent = v;
  b.classList.toggle("lit", on && span <= 120);
  b.classList.toggle("warn", on && span > 120);
}
$("mtBubOn").addEventListener("change", (e) => {
  store("mtBub", e.target.checked ? "1" : "0");
  mtBub.sig = "";
  mtBubRender(typeof mtData !== "undefined" ? mtData : null);
});
for (const x of document.querySelectorAll("#mtBubB [data-bubkind]")) {
  x.addEventListener("change", () => {
    store("mtBubKinds", [...document.querySelectorAll("#mtBubB [data-bubkind]")].filter((y) => y.checked).map((y) => y.dataset.bubkind).join(","));
    mtBub.sig = "";
    mtBubRender(typeof mtData !== "undefined" ? mtData : null);
  });
}
mtBubSetShow();
