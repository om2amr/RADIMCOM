"use strict";
// HOVER LINE: while the frequency bubble under the mouse is shown (hoverMove in app.js), a green line marks that
// frequency over the whole waterfall and up through the spectrum: straight in the 2D spectrum, along the floor of the
// surface (slanted to the back, in its perspective) in the 3D SPECTRUM (spectrum3d.js). Drawn by drawOverlays in app.js
// with the other marks. Loaded after app.js, uses its globals (hoverF, freqToX, spec3dActive, spec3dFloor).
// The colour is chosen in WATERFALL SETTINGS (HOVER LINE), kept in this browser.
// Cost: nothing while no bubble is shown; then one line on each overlay when it is drawn anyway.

const HOVER_LINE_DEF = "#3cf07c";
let hoverLineColor = /^#[0-9a-f]{6}$/i.test(recall("hoverLineColor") || "") ? recall("hoverLineColor") : HOVER_LINE_DEF;
$("wfCfg").querySelector(".wf-cfg-panel").insertAdjacentHTML("beforeend",
  `<label class="wf-cfg-row" title="HOVER LINE: the colour of the line that marks the frequency of the bubble under the mouse over the waterfall and the spectrum">` +
  `<span>Hover line</span><span class="hl-pick"><input type="color" id="hoverLineColor" value="${hoverLineColor}">` +
  `<button type="button" class="key small" id="hoverLineDef" title="Default colour (green)">↺</button></span></label>`);
function hoverLineSet(c) {
  hoverLineColor = c;
  $("hoverLineColor").value = c;
  store("hoverLineColor", c);
  if (hoverF != null) drawOverlays();
}
$("hoverLineColor").addEventListener("input", (e) => hoverLineSet(e.target.value));
$("hoverLineDef").addEventListener("click", (e) => { e.preventDefault(); hoverLineSet(HOVER_LINE_DEF); });

/** The line of the hover frequency on one overlay (w, h in CSS px); spectrum: the overlay over the 2D / 3D spectrum. */
function drawHoverLine(ctx, w, h, spectrum) {
  if (hoverF == null) return;
  const x = freqToX(hoverF, w);
  if (x < 0 || x > w) return;
  ctx.save();
  ctx.strokeStyle = hoverLineColor;
  ctx.globalAlpha = 0.85;
  ctx.lineWidth = 1;
  ctx.setLineDash([]);
  ctx.beginPath();
  if (spectrum && typeof spec3dActive === "function" && spec3dActive() && typeof spec3dFloor === "function") {
    // over the surface at its noise level, from the front row to the back one; under it straight down to the bottom
    const [[fx, fy], [bx, by]] = spec3dFloor(x / w);
    ctx.moveTo(x, h);
    ctx.lineTo(fx * w, fy * h);
    ctx.lineTo(bx * w, by * h);
  } else {
    const xs = Math.round(x) + 0.5;
    ctx.moveTo(xs, 0);
    ctx.lineTo(xs, h);
  }
  ctx.stroke();
  ctx.restore();
}
