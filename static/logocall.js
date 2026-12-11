// The station callsign under the logo, drawn in the letters of the RADIMCOM logo: geometric strokes in a box of
// height 100 (stroke 18, miter joins, clipped to 0…100 like the logo). Letters R A D I M C O are the paths of the logo
// itself; the other letters, digits and "/" are drawn in the same way. Coloured gold (the PROP / DX keys) by style.css.

/** [path, advance]: the centre line of the stroke and the step to the next character. */
const LOGO_GLYPHS = {
  A: ["M2 104L36 -4L70 104M18 70H54", 88],
  B: ["M8 0V100M8 8H40A21 21 0 0 1 40 50H8M8 50H44A21 21 0 0 1 44 92H8", 90],
  C: ["M84 26A42 42 0 1 0 84 74", 108],
  D: ["M8 0V100M8 8H40A42 42 0 0 1 40 92H8", 108],
  E: ["M8 0V100M8 8H66M8 50H58M8 92H66", 86],
  F: ["M8 0V100M8 8H66M8 50H58", 84],
  G: ["M84 26A42 42 0 1 0 92 50H54", 112],
  H: ["M8 0V100M76 0V100M8 50H76", 104],
  I: ["M8 0V100", 34],
  J: ["M64 0V63A28 28 0 0 1 8 63", 92],
  K: ["M8 0V100M70 -4L8 60M30 42L72 104", 90],
  L: ["M8 0V100M8 92H64", 82],
  M: ["M8 100V0L46 66L84 0V100", 108],
  N: ["M8 100V0L76 100V0", 104],
  O: ["M8 50A42 42 0 1 0 92 50A42 42 0 1 0 8 50", 118],
  P: ["M8 0V100M8 8H42A23 23 0 0 1 42 54H8", 86],
  Q: ["M8 50A42 42 0 1 0 92 50A42 42 0 1 0 8 50M60 64L94 104", 118],
  R: ["M8 0V100M8 8H42A23 23 0 0 1 42 54H8M36 54L68 104", 90],
  S: ["M76 22C70 10 58 8 44 8C24 8 12 16 12 29C12 44 26 48 44 50C62 52 78 56 78 71C78 84 66 92 44 92C28 92 14 88 8 76", 96],
  T: ["M0 8H80M40 0V100", 90],
  U: ["M8 0V58A34 34 0 0 0 76 58V0", 104],
  V: ["M2 -4L36 104L70 -4", 88],
  W: ["M8 0V100L46 34L84 100V0", 108],
  X: ["M4 -4L72 104M72 -4L4 104", 92],
  Y: ["M2 -4L38 52L74 -4M38 52V100", 92],
  Z: ["M4 8H72L8 92H76", 92],
  0: ["M8 50A34 42 0 1 0 76 50A34 42 0 1 0 8 50", 102],
  1: ["M14 28L44 8V100", 72],
  2: ["M10 34A32 26 0 1 1 70 46L10 92H78", 96],
  3: ["M8 8H44A21 21 0 0 1 44 50H26M44 50A21 21 0 0 1 44 92H8", 84],
  4: ["M58 100V0L6 66H80", 96],
  5: ["M72 8H14L10 48H42A22 22 0 0 1 42 92H8", 88],
  6: ["M68 14C46 4 12 12 12 64M12 64A28 28 0 1 0 68 64A28 28 0 1 0 12 64", 94],
  7: ["M4 8H74L28 100", 88],
  8: ["M21 29A21 21 0 1 0 63 29A21 21 0 1 0 21 29M17 71A25 21 0 1 0 67 71A25 21 0 1 0 17 71", 92],
  9: ["M16 86C38 96 72 88 72 36M72 36A28 28 0 1 0 16 36A28 28 0 1 0 72 36", 94],
  "/": ["M4 104L60 -4", 72],
  "-": ["M8 50H50", 66],
};
const LOGO_GAP = 20;            // the logo: each letter 20 units right of its stroke box (R 0…68, A at 90)

/** Draws the callsign into el (an empty element keeps its height); unknown characters are left out. */
function logoCallDraw(el, call) {
  call = String(call || "").toUpperCase();
  if (el.dataset.call === call) return;                // drawn once per change, not on every refresh
  el.dataset.call = call;
  let x = 0, d = "";
  for (const ch of call) {
    const g = LOGO_GLYPHS[ch];
    if (!g) continue;
    d += `<path transform="translate(${x})" d="${g[0]}"/>`;
    x += g[1];
  }
  if (!d) { el.innerHTML = ""; return; }
  const w = x - LOGO_GAP + 8;                          // the last stroke reaches 9 past its centre line
  el.innerHTML = `<svg viewBox="-4 -8 ${w} 116" width="${w}" height="116" aria-hidden="true">` +   // size = aspect ratio for CSS
    `<defs><clipPath id="logoCallClip"><rect x="-10" y="0" width="10000" height="100"/></clipPath></defs>` +
    `<g class="r-call-letters"><g fill="none" stroke-width="18" stroke-linejoin="miter" stroke-miterlimit="10" clip-path="url(#logoCallClip)">${d}</g></g></svg>`;
}
