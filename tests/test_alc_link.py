"""AGC+ LINK (alclink.py): a tuner gain step of AGC+ found in the raw samples and handed to the ALC at its sample, so
the audio level does not dip (lower gain) or jump (higher gain) while the ALC would find it out by itself."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import alclink  # noqa: E402
import sdr  # noqa: E402

FS_IN = 1_536_000
N = sdr.READ_SAMPLES
FS = FS_IN / sdr.DECIM


def run(step_db, link, mode="USB", at=20 * N + 50_000, dnr=False, blocks=45, seed=1):
    """A carrier 1 kHz above the tuned frequency in wideband noise; the tuner gain steps by step_db at raw sample
    `at` (AGC+ set it one block earlier). Returns the audio in dB per 10 ms (RMS) and the step positions found."""
    rng = np.random.default_rng(seed)
    dec = sdr.Decimator(FS_IN, cutoff=0.45 * FS)
    ch = sdr.Channel(FS)
    ch.configure(mode, 2700 if mode != "AM" else 6000)
    ch.nr_on = dnr
    lk = alclink.GainStepLink()
    t = np.arange(N) / FS_IN
    out, found = [], []
    g0 = 30.0
    for b in range(blocks):
        n0 = b * N
        noise = (rng.standard_normal(N) + 1j * rng.standard_normal(N)) * 0.01
        if mode == "AM":
            sig = 0.05 * (1 + 0.5 * np.sin(2 * np.pi * 400 * (t + n0 / FS_IN))) * np.exp(2j * np.pi * 0 * t)
        else:
            sig = 0.03 * np.exp(2j * np.pi * 1000 * (t + n0 / FS_IN))
        g = np.where(np.arange(n0, n0 + N) >= at, 10 ** (step_db / 20), 1.0)
        iq = ((noise + sig) * g).astype(np.complex64)
        set_db = g0 + (step_db if n0 + N >= at - N else 0.0)     # AGC+ set it a block before it lands
        base = dec.process(iq)
        hit = lk.block(iq, set_db)
        if hit is not None:
            found.append(n0 + hit[0])
            if link:
                pos, db = hit
                ch.gain_step(pos / dec.d + (dec.t - 1) - (dec.t * dec.d - 1) / (2 * dec.d), db)
        out.append(ch.process(base)[0])
    a = np.concatenate(out)
    w = int(FS / 100)
    rms = np.sqrt(np.mean(a[:len(a) // w * w].reshape(-1, w) ** 2, axis=1))
    return 20 * np.log10(rms + 1e-9), found


def around(db, at, before_s, after_s):
    """The 10 ms windows from before_s before the step (in the audio, with ~10 ms of delays) to after_s after it."""
    i = int(at / FS_IN * 100)
    return db[i + int(before_s * 100):i + int(after_s * 100)]


class AlcLinkTest(unittest.TestCase):
    def test_step_found_where_it_lands(self):
        at = 20 * N + 50_000
        for step in (-10.0, 10.0, -3.0):
            _, found = run(step, True, at=at, blocks=22)
            self.assertEqual(len(found), 1, step)
            self.assertLess(abs(found[0] - at), alclink.CHUNK + 1, step)

    def test_lower_gain_no_dip(self):
        at = 20 * N + 50_000
        db0, _ = run(-10.0, False, at=at)
        db1, _ = run(-10.0, True, at=at)
        ref = np.median(around(db1, at, -0.4, -0.05))   # settled level just before the step
        off, on = around(db0, at, 0.05, 1.0), around(db1, at, 0.05, 1.0)
        print(f"\nlower gain 10 dB: worst dip without the link {np.min(off) - ref:.1f} dB, with it {np.min(on) - ref:.1f} dB")
        self.assertLess(np.min(off) - ref, -6.0)         # the ALC alone holds it down
        self.assertGreater(np.min(on) - ref, -1.5)

    def test_higher_gain_no_jump(self):
        at = 20 * N + 50_000
        db0, _ = run(10.0, False, at=at)
        db1, _ = run(10.0, True, at=at)
        ref = np.median(around(db1, at, -0.4, -0.05))
        off, on = around(db0, at, -0.05, 1.0), around(db1, at, -0.05, 1.0)
        print(f"\nhigher gain 10 dB: without the link {np.min(off) - ref:.1f} … {np.max(off) - ref:.1f} dB, "
              f"with it {np.min(on) - ref:.1f} … {np.max(on) - ref:.1f} dB")
        self.assertLess(np.max(np.abs(on - ref)), 1.5)

    def test_with_dnr_and_am(self):
        at = 20 * N + 50_000
        """Against the same run without a step (DNR learns a steady carrier as noise by itself after ~1.5 s)."""
        for mode, dnr in (("USB", True), ("AM", False), ("CW", False)):
            for step in (-10.0, 10.0):
                same, _ = run(0.0, True, mode=mode, at=at, dnr=dnr)
                d0 = around(run(step, False, mode=mode, at=at, dnr=dnr)[0] - same, at, 0.0, 1.0)
                d1 = around(run(step, True, mode=mode, at=at, dnr=dnr)[0] - same, at, 0.0, 1.0)
                print(f"\n{mode}{' DNR' if dnr else ''} gain {step:+.0f} dB, vs no step: without the link "
                      f"{np.min(d0):.1f} … {np.max(d0):.1f} dB, with it {np.min(d1):.1f} … {np.max(d1):.1f} dB")
                self.assertLess(np.max(np.abs(d1)), 2.0)

    def test_no_step_no_hit(self):
        """A gain set that never lands (or a 0 dB change) is not found in noise."""
        lk = alclink.GainStepLink()
        rng = np.random.default_rng(3)
        hits = 0
        for b in range(20):
            iq = ((rng.standard_normal(N) + 1j * rng.standard_normal(N)) * 0.01).astype(np.complex64)
            hits += lk.block(iq, 30.0 if b < 2 else 36.0) is not None
        self.assertEqual(hits, 0)


if __name__ == "__main__":
    unittest.main()
