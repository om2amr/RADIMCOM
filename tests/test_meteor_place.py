"""GRAVES › MAP: where the satellite and aircraft echoes came from (meteor_place.py)."""
import collections
import os
import sys
import threading
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import meteor_place as mp  # noqa: E402
import meteor_sat as ms  # noqa: E402

ISS = ("ISS (ZARYA)", "1 25544U 98067A   26326.17166235  .00010101  00000+0  18757-3 0  9993",
       "2 25544  51.6321 238.2738 0007393  52.3454 307.8204 15.49546258596247")
EPOCH = 1795320431.6            # of these elements (2026-11-22)


class Counter:
    def __init__(self, events):
        self.events = collections.deque(events)
        self.lock = threading.Lock()


class PlaceTest(unittest.TestCase):
    def setUp(self):
        self._lines = mp._lines
        self.reads = 0

        def lines():
            self.reads += 1
            return {25544: ISS}
        mp._lines = lines

    def tearDown(self):
        mp._lines = self._lines

    def test_geodetic(self):
        """The inverse of meteor_sat._site, also at the pole, the equator and at the height of a satellite."""
        for la, lo, h in ((48.7, 17.9, 0.2), (-33.0, -70.5, 420.0), (0.0, 179.0, 10.0), (90.0, 0.0, 800.0), (47.3, 5.5, 35786.0)):
            got = mp.geodetic(ms._site(la, lo, h * 1000)[0])
            self.assertAlmostEqual(got[0], la, places=6)
            self.assertAlmostEqual(got[2], h, places=4)
            if la < 90:
                self.assertAlmostEqual(got[1], lo, places=6)

    def test_satellite_arc(self):
        """The ISS over 20 s: ~150 km of its orbit at 410-440 km."""
        pts = mp.sat_track(ISS, EPOCH + 600, 20.0)
        self.assertEqual(len(pts), mp.SAT_PTS)
        for la, _, h in pts:
            self.assertLess(abs(la), 51.9)
            self.assertTrue(400 < h < 445, h)
        a, b = (ms._site(p[0], p[1], p[2] * 1000)[0] for p in (pts[0], pts[-1]))
        self.assertAlmostEqual(float(np.linalg.norm(a - b)), 20 * 7.36, delta=4)      # 7.66 km/s less the turn of the Earth

    def test_aircraft_moved_to_the_echo(self):
        """450 kt to the east for 60 s = 13.9 km; without the speed (an older archive) the position as it is."""
        a = {"hex": "abc", "lat": 47.0, "lon": 9.0, "alt_ft": 35000, "t": 1000.0, "gs": 450, "trk": 90}
        p = mp.plane_track(a, 1060.0, 10.0)
        self.assertAlmostEqual(p[0][0], 47.0, places=3)
        self.assertAlmostEqual((p[0][1] - 9.0) * 111.3 * np.cos(np.radians(47)), 13.89, delta=0.1)
        self.assertGreater(p[1][1], p[0][1])
        self.assertEqual(p[0][2], 10.7)
        self.assertEqual(len(mp.plane_track({"hex": "abc", "lat": 47.0, "lon": 9.0, "alt_ft": 35000}, 1060.0, 10.0)), 1)

    def test_places(self):
        """Identified echoes get a place, the others are counted; the elements are read once, the window is kept."""
        t = EPOCH + 600
        ev = [{"ts": t - 7200, "kind": "under", "dur": 0.1}, {"ts": t - 60, "kind": "over", "dur": 2.0},
              {"ts": t - 50, "kind": "sat", "dur": 5.0, "sat": {"norad": 25544, "name": "ISS (ZARYA)"}},
              {"ts": t - 40, "kind": "sat", "dur": 5.0, "sat": {"norad": 99999, "name": "GONE"}},
              {"ts": t - 30, "kind": "sat", "dur": 5.0, "sat": {"norad": None, "why": "x"}},
              {"ts": t - 20, "kind": "plane", "dur": 5.0, "air": None},
              {"ts": t - 10, "kind": "plane", "dur": 5.0, "air": {"hex": "abc", "lat": 47.0, "lon": 9.0, "alt_ft": 35000}}]
        p = mp.Places(Counter(ev))
        r = p.get(1, now=t)
        self.assertEqual([i["kind"] for i in r["items"]], ["sat", "plane"])
        self.assertEqual((r["meteors"], r["unplaced"]), (1, 3))
        self.assertEqual(p.get(3, now=t)["meteors"], 2)
        self.assertEqual(self.reads, 1)


if __name__ == "__main__":
    unittest.main()
