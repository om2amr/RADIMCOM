"""sunnoise.py: the Sun position, the flux estimate and the G/T arithmetic of SUN NOISE.

Run: python -m unittest tests.test_sunnoise
"""
import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sunnoise  # noqa: E402


class SunNoise(unittest.TestCase):
    def test_sun_declination(self):
        # equinox 2024-03-20 03:06 UTC: declination 0; solstice 2024-06-20 20:51 UTC: +23.44
        for jd, dec in ((2460389.629, 0.0), (2460482.369, 23.44)):
            x, y, z = sunnoise.sun_geocentric(np.array([jd]))
            d = math.degrees(math.atan2(z[0], math.hypot(x[0], y[0])))
            self.assertAlmostEqual(d, dec, delta=0.05)
            self.assertAlmostEqual(math.sqrt(x[0] ** 2 + y[0] ** 2 + z[0] ** 2) / sunnoise.AU_KM, 1.0, delta=0.02)

    def test_noon_elevation(self):
        import sattrack
        setup = {"lat": 48.0, "lon": 17.0, "alt_m": 0}
        t = np.arange(1718877600, 1718877600 + 86400, 60.0)       # 2024-06-20 UTC
        lk = sattrack.look(sunnoise.SunSat(), t, setup)
        i = int(np.argmax(lk["el"]))
        self.assertAlmostEqual(float(lk["el"][i]), 90 - 48 + 23.44, delta=0.2)
        self.assertAlmostEqual(float(lk["az"][i]), 180.0, delta=2.0)

    def test_flux(self):
        self.assertAlmostEqual(sunnoise.sun_flux_sfu(2800, 70), 70.0, places=3)
        self.assertAlmostEqual(sunnoise.sun_flux_sfu(2800, 140), 140.0, places=3)
        a, b = sunnoise.sun_flux_sfu(144, 100), sunnoise.sun_flux_sfu(1296, 100)
        self.assertLess(a, b)

    def test_gt_round_trip(self):
        for gt in (-15.0, 0.0, 12.0):
            y = sunnoise.expected_y_sun(gt, 80.0, 1296e6)
            self.assertAlmostEqual(sunnoise.gt_sun(y, 80.0, 1296e6), gt, places=6)
        self.assertIsNone(sunnoise.gt_sun(0.0, 80, 144e6))
        # Moon: Y = 1 + G/T * T_moon * Omega / (4 pi)
        g = 10 ** 1.0
        y = 10 * math.log10(1 + g * sunnoise.MOON_TEMP_K * sunnoise.moon_solid_angle(384400) / (4 * math.pi))
        self.assertAlmostEqual(sunnoise.gt_moon(y, 384400), 10.0, places=6)

if __name__ == "__main__":
    unittest.main()
