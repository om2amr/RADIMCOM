// DECODERS › GRAVES › LIVE: a fine line along the whole track of each satellite, over the waterfall.
// The server gives the smooth curve of the track with the echo (e.line, meteor_line.smooth) and ~15 s
// later follows it on where the satellite faded and came back (meteor_line.extend); an echo without one gets a
// straight line from its first to its last Doppler. Switched in GRAVES › SETTINGS › BUBBLES (SAT LINE, kept in the
// browser, on by default). Cheap: drawn only when the satellites, the span or the size change, every frame of the
// waterfall only moves the layer (one transform), as the bubbles. Hooks in app.js: mtRender -> mtSlRender(d),
// mtReset -> mtSlRender(null), mtScopeShift -> mtSlShift(t1).

var mtSl = { sig: "", ref: 0, span: 60, W: 0 };
const mtSlOn = () => recall("mtSatLine") !== "0";

/** The layer over the waterfall canvas (made once), under the bubbles. */
function mtSlLayer() {
  let lay = document.getElementById("mtSlLay");
  const cv = document.getElementById("mtWf");
  if (lay || !cv) return lay;
  lay = document.createElement("div");
  lay.id = "mtSlLay";
  lay.className = "mtb-layer";
  lay.innerHTML = `<svg class="mtb-svg mtsl" id="mtSlMv"></svg>`;
  cv.after(lay);
  return lay;
}

function mtSlRender(d) {
  $("mtSatLine").checked = mtSlOn();
  const lay = mtSlLayer();
  if (!lay) return;
  const mv = document.getElementById("mtSlMv");
  if (!d || !mtSlOn()) {
    if (mtSl.sig) { mv.innerHTML = ""; mtSl.sig = ""; }
    return;
  }
  const W = lay.clientWidth, H = lay.clientHeight, span = mtSpan();
  const [lo, hi] = (mtWf.hz || "").split(":").map(Number);
  if (!W || !H || !(hi > lo)) return;                     // the page hidden, or no waterfall yet
  const ev = d.events.filter((e) => e.kind === "sat" && e.ts + e.dur >= d.now - span - 2);
  const sig = [span, W, H, mtWf.hz, ev.map((e) => `${e.ts}:${e.line ? [e.line[0], e.line.at(-1)] : ""}`).join()].join("|");
  if (sig === mtSl.sig) return;
  const x = (t) => ((t - (d.now - span)) / span) * W, y = (f) => ((hi - f) / (hi - lo)) * H;
  mv.setAttribute("width", W);
  mv.setAttribute("height", H);
  mv.innerHTML = ev.map((e) => {
    const p = e.line && e.line.length > 1 ? e.line : e.f0 != null ? [[e.ts, e.f0], [e.ts + e.dur, e.f1]] : [];
    return `<polyline points="${p.map(([t, f]) => `${x(t).toFixed(1)},${y(f).toFixed(1)}`).join(" ")}"/>`;
  }).join("");
  mtSl = { sig, ref: d.now, span, W };
  const c = mtWfClock(mtWfFrameMs || performance.now());
  if (c != null) mtSlShift(c);
}

/** Every frame of the waterfall: the layer moved to its moment t1. */
function mtSlShift(t1) {
  if (!mtSl.sig) return;
  const mv = document.getElementById("mtSlMv");
  if (mv) mv.style.transform = `translateX(${(-((t1 - mtSl.ref) / mtSl.span) * mtSl.W).toFixed(2)}px)`;
}

$("mtSatLine").checked = mtSlOn();
$("mtSatLine").addEventListener("change", (e) => {
  store("mtSatLine", e.target.checked ? "1" : "0");
  mtSlRender(mtData);
});
