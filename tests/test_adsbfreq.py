"""TX offset of Mode S transponders (adsbfreq.py) through the whole ADS-B decoder."""

import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import adsb  # noqa: E402
import adsbfreq  # noqa: E402
from test_adsb import IDENT, POS_EVEN, POS_ODD, VEL_GS, synth  # noqa: E402


def run(fs, foff, dc=0j, noise=0.02, block=2 * 65536 + 6, reps=10):
    raw = synth([IDENT, POS_EVEN, POS_ODD, VEL_GS] * reps, fs, foff=foff, dc=dc, noise=noise)
    d = adsb.AdsbDecoder(lambda k, v: None, lambda i: None)
    dm = adsb.Demod(fs)
    rt = adsbfreq.RawTail()
    for i in range(0, len(raw), block):       # odd block size: messages are cut at the block boundaries too
        b = raw[i:i + block]
        rt.push(b)
        d._block(dm, adsb.MAG_LUT[b.view(np.uint16)], time.time(), rt)
    return d, {a["icao"]: a for a in d.aircraft_list(False)}


class TxOffset(unittest.TestCase):
    def test_offsets(self):
        for fs in (2.4e6, 2.0e6, 2.5e6):
            for f in (150e3, -320e3, 12e3):
                d, ac = run(fs, f, reps=40)
                self.assertGreater(d.count, 80)
                for a in ac.values():
                    self.assertIsNotNone(a["foff"], f"{fs} {f}")
                    # one message ± ~5 kHz (pulses of 1–2 samples, 8-bit samples), the median of the last 48 ± ~1 kHz
                    self.assertAlmostEqual(a["foff"], f / 1000, delta=2.5, msg=f"{fs / 1e6} MS/s {f / 1e3} kHz")

    def test_dc_of_the_dongle(self):
        d, ac = run(2.4e6, 140e3, dc=0.04 + 0.03j)
        for a in ac.values():
            self.assertAlmostEqual(a["foff"], 140.0, delta=3.0)

    def test_noisy(self):
        d, ac = run(2.4e6, -75e3, noise=0.06, reps=60)   # one message ± ~12 kHz: the median of 48 settles it
        got = [a["foff"] for a in ac.values() if a["foff_n"] >= 20]
        self.assertTrue(got)
        for v in got:
            self.assertAlmostEqual(v, -75.0, delta=5.0)

    def test_without_raw(self):
        """The old path (no raw samples) still decodes, only without an offset."""
        raw = synth([IDENT, VEL_GS] * 5, 2.4e6)
        d = adsb.AdsbDecoder(lambda k, v: None, lambda i: None)
        dm = adsb.Demod(2.4e6)
        d._block(dm, adsb.MAG_LUT[raw.view(np.uint16)], time.time())
        self.assertGreater(d.count, 5)
        self.assertTrue(all(a["foff"] is None for a in d.aircraft_list(False)))


if __name__ == "__main__":
    unittest.main()
