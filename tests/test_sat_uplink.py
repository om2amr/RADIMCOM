"""sattrack: the uplink that belongs to the downlink tuned (single frequency, linear and inverting transponders) and
its Doppler on the ground (Doppler.uplink).

Run: python -m unittest tests.test_sat_uplink
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sattrack  # noqa: E402


class TestUplink(unittest.TestCase):
    def test_uplink_sat(self):
        self.assertEqual(sattrack.uplink_sat(436_795_000, 436_795_000, 145_850_000, None, False), 145_850_000)
        self.assertIsNone(sattrack.uplink_sat(436_795_000, 436_795_000, 0, None, False))
        # linear, not inverting: 10 kHz up from the bottom on both
        self.assertEqual(sattrack.uplink_sat(145_810_000, 145_800_000, 435_500_000, 435_530_000, False), 435_510_000)
        # inverting: 10 kHz up from the bottom of the downlink = 10 kHz down from the top of the uplink
        self.assertEqual(sattrack.uplink_sat(145_810_000, 145_800_000, 435_500_000, 435_530_000, True), 435_520_000)

    def test_doppler_uplink(self):
        d = sattrack.Doppler(None, None, None, None)
        self.assertIsNone(d.uplink())                     # not running
        d.on, d.f_sat, d.span = True, 436_795_000.0, (436_795_000.0, None)
        d.up = {"lo": 145_850_000.0, "hi": None, "invert": False}
        self.assertIsNone(d.uplink())                     # no tick yet
        factor = 1 - (-5.0) / sattrack.C_KM_S             # approaching at 5 km/s: heard higher
        d.now = {"factor": factor}
        hz, inv = d.uplink()
        self.assertFalse(inv)
        self.assertAlmostEqual(hz, 145_850_000 / factor, delta=1)
        self.assertLess(hz, 145_850_000)                  # the uplink is sent lower, the satellite hears it higher
        self.assertAlmostEqual(hz * factor, 145_850_000, delta=1)


if __name__ == "__main__":
    unittest.main()
