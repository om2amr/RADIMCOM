"""suncal.py: the rotor calibration from a simulated scan, with the galaxy, side lobes and town noise on the horizon.

Run: python -m unittest tests.test_suncal
"""
import math
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import suncal  # noqa: E402

SETUP = {"lat": 48.4, "lon": 17.6, "alt_m": 150}
T0 = 1798455900.0             # 2026-12-28 11:05 UTC: the Sun 18 degrees high, the centre of the Galaxy 10 degrees beside it
F_MHZ = 144.7


def simulate(err_az, err_el, width=38.0, lag=0.4, town=(), seed=1):
    """The sweeps of static/snfast.js with a rotor that reads err_az / err_el too high. town: [(azimuth, K)]."""
    rng = np.random.default_rng(seed)
    saz, sel = (float(v[0]) for v in suncal.sun_track([T0], SETUP))
    ra, dec, omega, temp = suncal.sky_cells(F_MHZ)
    rows, top, plan = [0.0, sel, sel + 30], sel + 45, []
    for k, e in enumerate(rows):
        plan.append(("az", e, 1 if k % 2 == 0 else -1))
    plan += [("el", 0, -1), ("el", 0, 1)]
    for k, e in reversed(list(enumerate(rows))):
        plan.append(("az", e, -1 if k % 2 == 0 else 1))
    out, t = [], T0
    for axis, hold, way in plan:
        speed = 5.5 if axis == "az" else 2.3
        n = int((114.0 if axis == "az" else top) / speed * 3)
        u = np.linspace(0, 1, n) if way > 0 else np.linspace(1, 0, n)
        ts = t + np.arange(n) / 3.0
        az = saz - 57 + 114 * u if axis == "az" else np.full(n, saz + 2.0)
        el = np.full(n, hold) if axis == "az" else top * u
        p = suncal.unit(az + (lag * way * speed if axis == "az" else 0) - err_az, el + (lag * way * speed if axis == "el" else 0) - err_el)
        sky_az, sky_el = suncal.to_azel(ra, dec, float(ts.mean()), SETUP["lat"], SETUP["lon"])
        sun = suncal.sun_track(ts, SETUP)

        def pattern(c):
            return suncal.beam(c, width) + 0.02 * suncal.lobes(c, width)
        g = pattern(p @ suncal.unit(sky_az, sky_el).T) * omega
        total = g.sum(axis=1)
        k = 120 + (g @ np.where(sky_el > 0, temp, 290.0)) / total
        k += pattern(np.sum(p * suncal.unit(*sun), axis=1)) * suncal.sun_temp(10.0, F_MHZ, total)
        for a, kelvin in town:
            k += kelvin * pattern(p @ suncal.unit(a, 1.0))
        out.append({"axis": axis, "dir": way, "t": ts, "az": (az + rng.normal(0, 0.5, n)) % 360,
                    "el": np.maximum(0, el + rng.normal(0, 0.4, n)), "db": 10 * np.log10(k) + rng.normal(0, 0.04, n)})
        t = float(ts[-1]) + 10
    return out


class SunCal(unittest.TestCase):
    def test_sky_map(self):
        ra, dec, omega, t = suncal.sky_cells(408.0)
        self.assertAlmostEqual(float(omega.sum()), 4 * math.pi, delta=0.02)
        i = int(np.argmax(np.where(np.abs(dec) < 35, t, 0)))
        self.assertAlmostEqual(ra[i], 266.4, delta=5)            # the centre of the Galaxy, Sgr A
        self.assertAlmostEqual(dec[i], -29.0, delta=5)
        # to_azel against the ephemeris: the Sun of that moment, RA / Dec from its position
        import sunnoise
        x, y, z = (float(v[0]) for v in sunnoise.sun_geocentric(np.array([T0 / 86400 + 2440587.5])))
        az, el = suncal.to_azel(np.array([math.degrees(math.atan2(y, x))]), np.array([math.degrees(math.atan2(z, math.hypot(x, y)))]),
                                T0, SETUP["lat"], SETUP["lon"])
        sun = suncal.sun_track([T0], SETUP)
        self.assertAlmostEqual(float(az[0]), float(sun[0][0]), delta=0.2)
        self.assertAlmostEqual(float(el[0]), float(sun[1][0]), delta=0.2)

    def test_error_found_beside_the_galaxy(self):
        r = suncal.calibrate(simulate(7.0, -4.0), F_MHZ * 1e6, 8.0, SETUP)
        self.assertTrue(r["ok"], r.get("why"))
        self.assertAlmostEqual(r["az"], 7.0, delta=1.5)
        self.assertAlmostEqual(r["el"], -4.0, delta=1.5)
        self.assertAlmostEqual(r["lag_s"], 0.4, delta=0.3)
        self.assertAlmostEqual(r["width"], 38, delta=5)
        self.assertEqual({s["axis"] for s in r["sweeps"]}, {"az", "el"})

    def test_town_noise_does_not_pull_it(self):
        r = suncal.calibrate(simulate(0.0, 0.0, town=((235.0, 900.0), (150.0, 400.0), (290.0, 700.0))), F_MHZ * 1e6, 8.0, SETUP, 38)
        self.assertLess(abs(r["az"]), max(3.0, 2.5 * r["az_sigma"]))
        self.assertLess(abs(r["el"]), max(3.0, 2.5 * r["el_sigma"]))

    def test_refuses_noise(self):
        sw = simulate(0.0, 0.0)
        for s in sw:
            s["db"] = np.random.default_rng(2).normal(0, 0.1, len(s["db"]))
        self.assertFalse(suncal.calibrate(sw, F_MHZ * 1e6, 8.0, SETUP)["ok"])
        self.assertFalse(suncal.calibrate(sw[:3], F_MHZ * 1e6, 8.0, SETUP)["ok"])

    def test_own_process(self):
        sw = [{k: v if isinstance(v, (str, int)) else [float(x) for x in v] for k, v in s.items()} for s in simulate(3.0, 2.0)]
        r = suncal.run({"sweeps": sw, "f": F_MHZ * 1e6, "sfu": 8.0, "setup": SETUP, "width": None})
        self.assertTrue(r["ok"], r.get("why"))
        self.assertAlmostEqual(r["az"], 3.0, delta=1.5)


if __name__ == "__main__":
    unittest.main()
