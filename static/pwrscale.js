// PWR scale of the S-meters (FT-897 held by the VFO transmits): the radio's PO meter (CAT 0xF7, integer 0-15, s.rig_po)
// is turned into watts with the table measured on the real radio (FT8 TUNE at the set power, 40 m, 2026-12-11), and
// the needle / bar of every meter style shows the watts on a printed W scale. Shared by app.js, m.js and txmeter.js.
// Cost: a table look-up per status, no timers, nothing runs while the radio does not transmit.

// [PO, W]: 5 and 8 were not measured (the power cannot be set between the steps): straight line between the neighbours.
// Above 100 W the line goes on to PO 15 = 150 W, only to keep the needle sane; the scale ends at 100 W.
const PWR_CAL = [[0, 0], [2, 5], [3, 10], [4, 20], [5, 30], [6, 40], [7, 60], [8, 70], [9, 80], [10, 100], [15, 150]];
const PWR_MARKS = [0, 5, 10, 25, 50, 100];     // the printed W scale
const PWR_MAX = 100;

function pwrWatts(po) {
  if (po == null || !(po > 0)) return 0;
  for (let i = 1; i < PWR_CAL.length; i++) {
    const [p1, w1] = PWR_CAL[i];
    if (po <= p1) {
      const [p0, w0] = PWR_CAL[i - 1];
      return w0 + (w1 - w0) * (po - p0) / (p1 - p0);
    }
  }
  return PWR_CAL[PWR_CAL.length - 1][1];
}

/** Position on the meter scale 0..1 for watts: the square root, so that 5 W and 10 W are still far from 0 W. */
function pwrPos(w) { return Math.max(0, Math.min(1, Math.sqrt(Math.max(0, w) / PWR_MAX))); }

/** Watts from a VFO status while the radio held by this VFO transmits, else null (rig_po exists only then). */
function pwrOf(s) { return s && "rig_po" in s ? pwrWatts(s.rig_po) : null; }

function pwrText(w) { return `${Math.round(w)} W`; }

const pwrLabel = (w) => (w === PWR_MAX ? `${w}W` : w);
const pwrFx = (v) => v.toFixed(2);

/** The W scale on an arc: ticks from radius r to r-5, the numbers at r-14 (pt(position, radius) of the meter arc). */
function pwrArcSvg(pt, r, color, cls = "unit") {
  let s = "";
  for (const w of PWR_MARKS) {
    const p = pwrPos(w), [x0, y0] = pt(p, r), [x1, y1] = pt(p, r - 5);
    s += `<line x1="${pwrFx(x0)}" y1="${pwrFx(y0)}" x2="${pwrFx(x1)}" y2="${pwrFx(y1)}" stroke="${color}" stroke-width="1.2"/>`;
    if (w) { const [tx, ty] = pt(p, r - 14); s += `<text class="${cls}" x="${pwrFx(tx)}" y="${pwrFx(ty)}" fill="${color}">${pwrLabel(w)}</text>`; }
  }
  return s;
}

/** The W scale on a straight meter from x0 to x1: ticks y0..y1, the numbers at ly. */
function pwrStraightSvg(x0, x1, y0, y1, ly, color, cls = "unit") {
  let s = "";
  for (const w of PWR_MARKS) {
    const x = x0 + pwrPos(w) * (x1 - x0);
    s += `<line x1="${pwrFx(x)}" y1="${y0}" x2="${pwrFx(x)}" y2="${y1}" stroke="${color}" stroke-width="1.2"/>`;
    if (w) s += `<text class="${cls}" x="${pwrFx(x)}" y="${ly}" fill="${color}">${pwrLabel(w)}</text>`;
  }
  return s;
}
