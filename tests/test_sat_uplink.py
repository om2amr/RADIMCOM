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

    def test_single_uplink_stays(self):
        """A single uplink does not move with a downlink trimmed by hand."""
        for hi in (None, 145_850_000):
            self.assertEqual(sattrack.uplink_sat(436_798_000, 436_795_000, 145_850_000, hi, False), 145_850_000)

    def test_tx_block(self):
        d = sattrack.Doppler(None, None, None, None)
        self.assertEqual(d.tx_block(), "")                # not running
        d.on, d.norad, d.name = True, 44909, "RS-44"
        d.f_sat, d.span = 435_640_000.0, (435_610_000.0, 435_670_000.0)
        self.assertIn("no uplink", d.tx_block())
        d.up = {"lo": 145_935_000.0, "hi": 145_995_000.0, "invert": True}
        self.assertIn("not calculated", d.tx_block())
        d.now = {"factor": 1.0}
        for f_sat, ok in ((435_640_000.0, True), (435_610_000.0, True), (435_670_050.0, True),
                          (435_609_000.0, False), (435_690_000.0, False)):
            d.f_sat = f_sat
            self.assertEqual(d.tx_block() == "", ok, f_sat)
        d.span, d.up = (436_795_000.0, None), {"lo": 145_850_000.0, "hi": None, "invert": False}
        d.f_sat = 436_798_000.0                           # FM trimmed by hand
        self.assertEqual(d.tx_block(), "")
        d.norad, d.up = sattrack.moon.MOON_ID, None       # EME: simplex
        self.assertEqual(d.tx_block(), "")

    def test_up_mode(self):
        """The page's "Transmit on": USB / LSB swapped on an inverting transponder only, nothing without an uplink."""
        mode = ["USB"]
        d = sattrack.Doppler(None, None, lambda: mode[0], None)
        d.f_sat, d.span = 145_860_000.0, (145_855_000.0, 145_875_000.0)
        self.assertIsNone(d.info()["up_mode"])
        for invert, want in ((True, {"USB": "LSB", "LSB": "USB", "CW": "CW", "FM": "FM"}), (False, {"USB": "USB", "LSB": "LSB"})):
            d.up = {"lo": 435_100_000.0, "hi": 435_120_000.0, "invert": invert}
            for mode[0], up in want.items():
                self.assertEqual(d.info()["up_mode"], up)


if __name__ == "__main__":
    unittest.main()
