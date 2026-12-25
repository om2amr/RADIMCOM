"""GRAVES (meteor.py): is a short echo a piece of a satellite's line, although too weak for the detector around it?

A satellite passes the meteor band in ~5-25 s, but its echo fades in and out (the beam of GRAVES, its rotation), and the
detector (~9 Hz bins, a threshold for single pings) may see only its strongest half second: that looks like a meteor. The
rest is there in the fine waterfall (meteor_fine.py, 1 Hz x 16 ms), too weak cell by cell. So the power is added up along
the straight lines through the echo (track-before-detect, as meteor_head.py), before and after it, never in it.

  - The slopes: only falling ones, -RATE_MIN ... -RATE_MAX Hz/s. The range to a satellite passing by has its minimum, its
    second derivative is v^2 / R > 0, so its Doppler only falls (meteor_phys.py). A trail does not move that fast.
  - The noise: the same line moved to the other frequencies of the band, at the same time (the median and the MAD of
    these decoys: CFAR), so nothing is assumed about the statistics of the cells.
  - Every cell is limited to CAP_DB and the line must be lit in most of its BLOCK_S blocks: another meteor lying on it
    by chance is one block, a satellite is many.
  - Cells nearer than SKIP_HZ to the echo's Doppler are left out: its own trail, still there or coming, is flat.
"""
import numpy as np

import meteor_phys as mp

REACH_S = 8.0                   # the line is followed at most this far before and after the echo
LENS = (0.0, 1.0, 2.0, 4.0, REACH_S)      # the lengths tried on each side
SLOPE_STEP = 3.0                # Hz/s
CAP_DB = 12.0
SMOOTH_HZ = 5                   # the width of the line (cells of 1 Hz)
DECOY_HZ = 4                    # the decoys: every this many Hz over the band
ANCHOR_HZ = 10                  # the line passes the middle of the echo within this of its Doppler
SKIP_HZ = 12.0
SKIP_S = 0.15                   # and this long around the echo
BLOCK_S = 0.25
BLOCK_CAP = 5.0                 # one block counts at most this many sigmas
BLOCKS_MIN = 4                  # blocks lit at least …
BLOCKS_PART = 0.6               # … and this part of those of the line
Z_MIN = 9.5                     # sigmas over the decoys (noise and meteors alone: see tests/test_meteor_line.py) …
Z_OWN = 7.5                     # … or this, when the echo itself drifts along the line
EXT_S = 15.0                    # extend: a satellite found is followed at most this far before and after its track …
EXT_BLOCK_S = 0.5
EXT_CAP = 4.0                   # one block counts at most this many sigmas
EXT_LIT = 2.0                   # the curve ends at the last block this many sigmas over the decoys
EXT_LENS = (3, 4, 6, 8, 12)     # the stretches looked at (blocks)
EXT_SLOPES = np.arange(-8.0, 8.5, 1.0)      # Hz/s from the slope at the end of the track
EXT_CURVES = np.arange(-4.0, 4.5, 1.0)      # Hz/s²
Z_EXT = 8.0
Z_NEXT = 5.5                    # … or this for a stretch right at the end of the track (no place to be looked for)


def find(times, rows, hz, t0, t1, dop, full_db=30.0):
    """times, rows (uint8, 0..full_db dB over the floor), hz: the fine waterfall around the echo from t0 to t1 at the
    Doppler dop -> the best line {"z", "slope" Hz/s, "f" Hz at "t", "a", "b" (from, to), "blocks", "lit"}, or None if
    there is nothing to look at. The caller compares z with Z_MIN and lit with BLOCKS_*."""
    keep = (times >= t0 - REACH_S) & (times <= t1 + REACH_S)
    t = times[keep]
    if len(t) < 30:
        return None
    v = np.minimum(rows[keep].astype(np.float32) * (full_db / 255.0), CAP_DB)
    c = np.cumsum(np.pad(v, ((0, 0), (SMOOTH_HZ // 2 + 1, SMOOTH_HZ // 2))), axis=1)
    v = (c[:, SMOOTH_HZ:] - c[:, :-SMOOTH_HZ]) / SMOOTH_HZ          # the mean over the width of the line
    nf, tc, step = len(hz), (t0 + t1) / 2, float(hz[1] - hz[0])
    dt = t - tc
    out = (t < t0 - SKIP_S) | (t > t1 + SKIP_S)
    v, t, dt = v[out], t[out], dt[out]
    blk = np.floor(np.where(dt < 0, t - (t0 - SKIP_S), t - (t1 + SKIP_S)) / BLOCK_S).astype(int)
    ub, st = np.unique(blk, return_index=True)
    cols = np.diff(np.r_[st, len(t)])
    if len(ub) < BLOCKS_MIN:
        return None

    def blocks(f0, s):
        """The mean of each block along the lines of s Hz/s through the bins f0 at tc (NaN: mostly left out)."""
        off = s * dt / step
        k = np.round(f0[None, :] + off[:, None]).astype(int)
        ok = (k >= 0) & (k < nf) & (np.abs(off) * step >= SKIP_HZ)[:, None]
        val = v[np.arange(len(t))[:, None], np.clip(k, 0, nf - 1)] * ok
        n = np.add.reduceat(ok, st, axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(n >= 0.5 * cols[:, None], np.add.reduceat(val, st, axis=0) / n, np.nan)
    k0 = int(round((dop - hz[0]) / step))
    f0 = k0 + np.arange(-ANCHOR_HZ, ANCHOR_HZ + 1, 2)
    # the noise of each block: the decoys over the whole band, at one middle slope (the smear of a line in a block
    # hardly changes it), their lines wrapped round the band so that every block has them all
    dec = np.arange(0, nf, DECOY_HZ)
    kd = np.mod(np.round(dec[None, :] - 50.0 * dt[:, None] / step).astype(int), nf)
    m = np.add.reduceat(v[np.arange(len(t))[:, None], kd], st, axis=0) / cols[:, None]
    med = np.median(m, axis=1, keepdims=True)
    sd = 1.4826 * np.median(np.abs(m - med), axis=1, keepdims=True)
    # every choice of the lengths before and after: one row of 0 / 1 per block
    w = np.array([((ub < 0) & (ub * BLOCK_S >= -la)) | ((ub >= 0) & ((ub + 1) * BLOCK_S <= lb)) for la in LENS for lb in LENS])
    ab = [(la, lb) for la in LENS for lb in LENS]
    wf, best = w.astype(np.float32), None
    for s in np.arange(mp.SAT_RATE_MIN, mp.SAT_RATE_MAX + SLOPE_STEP, SLOPE_STEP):
        z = (blocks(f0, -s) - med) / np.maximum(sd, 1e-6)
        n = wf @ np.isfinite(z).astype(np.float32)
        x = np.where(n >= BLOCKS_MIN, wf @ np.clip(np.nan_to_num(z), -BLOCK_CAP, BLOCK_CAP) / np.sqrt(np.maximum(n, 1)), -9.0)
        i, j = np.unravel_index(int(np.argmax(x)), x.shape)
        if n[i, j] >= BLOCKS_MIN and (best is None or x[i, j] > best["z"]):
            best = {"z": float(x[i, j]), "slope": -float(s), "f": float(hz[0] + step * f0[j]), "t": tc,
                    "a": t0 - ab[i][0], "b": t1 + ab[i][1], "blocks": int(n[i, j]), "lit": 0, "on": (w[i], z[:, j])}
    if best:
        w, z = best.pop("on")
        on = w & (np.nan_to_num(z) > 1.0)
        best["lit"] = int(on.sum())
        best["spans"] = [(float(t[i]), float(t[i + n - 1])) for i, n, k in zip(st, cols, on) if k]
    return best


def points(times, rows, hz, r, t0, t1, full_db=30.0, dt=0.1, tol=6.0):
    """The track of the line r (find) where it is lit and in the echo itself (t0 to t1): [(t, Hz, dB)], the strongest
    cell within tol Hz of the line every dt seconds."""
    out = []
    for a, b in sorted(r["spans"] + [(t0, t1)]):
        for x in np.arange(a, max(b, a + dt), dt):
            i = np.nonzero((times >= x) & (times < x + dt))[0]
            j = np.nonzero(np.abs(hz - (r["f"] + r["slope"] * (x + dt / 2 - r["t"]))) <= tol)[0]
            if len(i) and len(j) and (not out or x >= out[-1][0] + dt / 2):
                p = rows[i][:, j]
                m, k = np.unravel_index(int(np.argmax(p)), p.shape)
                out.append((float(times[i[m]]), float(hz[j[k]]), float(p[m, k]) * full_db / 255.0))
    return out


def is_line(r, own=None):
    """Is the best line r (find) a satellite's? own: the drift of the echo itself (Hz/s, its standard error) when it was
    long enough to measure: it must not contradict the line, and a fall like the line's is evidence too."""
    if not r or r["lit"] < BLOCKS_MIN or r["lit"] < BLOCKS_PART * r["blocks"]:
        return False
    lbf = mp.same_line(own[0], own[1], r["slope"]) if own else 0.0
    return lbf > -1.0 and r["z"] >= (Z_OWN if lbf > 1.0 else Z_MIN)


def smooth(pts, n=9):
    """The track of a satellite [(t, Hz, …)] as a smooth curve over its whole length, for the line drawn over it on the
    LIVE waterfall: a robust polynomial (points on a meteor crossed by the track are left out) -> [[t, Hz]], [] = none."""
    p = np.array(sorted((float(q[0]), float(q[1])) for q in pts)).reshape(-1, 2)
    if len(p) < 2 or p[-1, 0] - p[0, 0] < 0.05:
        return []
    t0, t1 = p[0, 0], p[-1, 0]
    x, f = 2 * (p[:, 0] - t0) / (t1 - t0) - 1, p[:, 1]
    w = np.ones(len(p))
    # reweighted (Cauchy): a point far off counts for nothing. First a straight line, so that a meteor at the end of the
    # track does not bend the curve to itself; a satellite is straight within a few Hz over 5 s
    for deg in (1, 1 if t1 - t0 < 5.0 or len(p) < 8 else 2 if t1 - t0 < 12.0 or len(p) < 16 else 3):
        for _ in range(12):
            c = np.polyfit(x, f, deg, w=np.sqrt(w))
            r = np.abs(f - np.polyval(c, x))
            lim = max(2.0 * float(np.median(r)), 3.0)
            w = 1.0 / (1.0 + (r / lim) ** 2)
    on = x[r <= 3 * lim]                # from the first to the last point on it
    g = np.linspace(on.min(), on.max(), 2 if deg == 1 else n)
    return [[round(float(t0 + (a + 1) * (t1 - t0) / 2), 2), round(float(b), 1)] for a, b in zip(g, np.polyval(c, g))]


def extend(times, rows, hz, line, full_db=30.0):
    """The curve of a satellite (smooth) followed on in the fine waterfall before its start and after its end, where it
    fades and comes back: from the end of the curve the paths f + s t + c t² / 2 (s near its slope there) are summed up
    over the decoys as in find; the best one with a stretch over Z_EXT is taken to the end of its last lit stretch.
    times, rows, hz: the waterfall from EXT_S before the curve to EXT_S after it (or less) -> the longer curve."""
    if len(line) < 2 or len(times) < 30:
        return line
    step, nf = float(hz[1] - hz[0]), len(hz)
    dec = np.arange(0, nf, DECOY_HZ)
    out = [list(p) for p in line]
    x, f = np.array(line, float).T
    for side in (-1, 1):
        i, j = (0, 1) if side < 0 else (-1, -2)
        te, fe, s0 = x[i], f[i], (f[i] - f[j]) / (x[i] - x[j])
        d = side * (times - te)
        keep = np.nonzero((d >= 0) & (d < EXT_S))[0]
        nb = int(len(keep) * float(np.median(np.diff(times))) / EXT_BLOCK_S)
        if nb < 2:
            continue
        keep = keep[np.argsort(d[keep])]
        blk = np.minimum((d[keep] / EXT_BLOCK_S).astype(int), nb - 1)
        dt = side * d[keep]
        v = np.minimum(rows[keep].astype(np.float32) * (full_db / 255.0), CAP_DB)
        c = np.cumsum(np.pad(v, ((0, 0), (SMOOTH_HZ // 2 + 1, SMOOTH_HZ // 2))), axis=1)
        v = (c[:, SMOOTH_HZ:] - c[:, :-SMOOTH_HZ]) / SMOOTH_HZ
        r = np.arange(len(dt))[:, None]
        st = np.nonzero(np.r_[True, np.diff(blk) > 0])[0]
        cols, ub = np.diff(np.r_[st, len(blk)]), blk[st]
        kd = np.mod(np.round(dec[None, :] + s0 * dt[:, None] / step).astype(int), nf)
        m = np.add.reduceat(v[r, kd], st, axis=0) / cols[:, None]
        med = np.median(m, axis=1)
        sd = np.maximum(1.4826 * np.median(np.abs(m - med[:, None]), axis=1), 1e-6)
        ds, cc = (a.ravel() for a in np.meshgrid(EXT_SLOPES, EXT_CURVES))
        ff = fe + (s0 + ds)[None, :] * dt[:, None] + 0.5 * cc[None, :] * (dt * dt)[:, None]
        k = np.round((ff - hz[0]) / step).astype(int)
        ok = (k >= 0) & (k < nf)
        z = np.add.reduceat(v[r, np.clip(k, 0, nf - 1)] * ok, st, axis=0) / cols[:, None]
        inside = np.logical_and.reduceat(ok, st, axis=0)
        z = np.where(inside, np.clip((z - med[:, None]) / sd[:, None], -EXT_CAP, EXT_CAP), 0.0)
        cs = np.concatenate([np.zeros((1, z.shape[1])), np.cumsum(z, axis=0)])
        best, wins = (0.0, 0), []
        for a in range(len(ub)):
            for n in EXT_LENS:
                if a + n <= len(ub):
                    q = (cs[a + n] - cs[a]) / np.sqrt(n) + (Z_EXT - Z_NEXT if a == 0 else 0.0)
                    wins.append((a, a + n, q))
                    g = int(np.argmax(q))
                    if q[g] > best[0]:
                        best = (float(q[g]), g)
        if best[0] < Z_EXT:
            continue
        g = best[1]
        lit = [b for a, n, q in wins if q[g] >= Z_EXT for b in range(a, n) if z[b, g] >= EXT_LIT]
        end = (ub[max(lit)] + 1) * EXT_BLOCK_S
        more = [[round(float(te + side * a), 2), round(float(fe + side * (s0 + ds[g]) * a + 0.5 * cc[g] * a * a), 1)]
                for a in np.linspace(0, end, 7)[1:]]
        out = more[::-1] + out if side < 0 else out + more
    return out
