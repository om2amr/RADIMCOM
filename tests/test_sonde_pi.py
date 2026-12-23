"""rpi/sonde_pi.py: a fixed frequency = one channel that stays there, without a search."""
import os
import sys
import unittest
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path += [ROOT, os.path.join(ROOT, "rpi")]
import sonde_ext                                  # noqa: E402
import sonde_pi                                   # noqa: E402


class Ext:
    def __init__(self, rate):
        self.fed, self.procs, self.dropped, self.closed = 0, {}, 0, False

    def process(self, base):
        self.fed += len(base)
        return []

    def close(self):
        self.closed = True


class Fixed(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(sonde_ext, "ExtChannel", Ext)
        p.start()
        self.addCleanup(p.stop)
        self.tuned = []

    def scanner(self, hz):
        return sonde_pi.Scanner({"freq_hz": hz}, self.tuned.append, lambda j: None)

    def run_noise(self, sc, seconds):
        rng = np.random.default_rng(1)
        x = (rng.standard_normal(sonde_pi.BLOCK) + 1j * rng.standard_normal(sonde_pi.BLOCK)).astype(np.complex64) * 0.01
        for _ in range(int(seconds * sonde_pi.FS / sonde_pi.BLOCK)):
            sc.block(x)

    def test_fixed_channel_from_the_start_and_stays(self):
        sc = self.scanner(403_500_000)
        self.assertEqual(self.tuned, [403_300_000])
        self.assertEqual(len(sc.chans), 1)
        ch = sc.chans[0]
        self.assertAlmostEqual(ch.hz, 403_500_000, delta=1000)
        self.run_noise(sc, sonde_pi.TRY_S + 5)           # no signal, far past the time a found channel gets
        self.assertEqual(sc.chans, [ch])
        self.assertGreater(ch.ext.fed, 0)
        self.assertFalse(ch.ext.closed)
        self.assertEqual(sc.muted, {})
        self.assertEqual(self.tuned, [403_300_000])

    def test_search_has_no_channel_in_noise(self):
        sc = self.scanner(0)
        self.run_noise(sc, 2)
        self.assertEqual(sc.chans, [])
        self.assertEqual(sc.center, sonde_pi.CENTERS[0])


if __name__ == "__main__":
    unittest.main()
