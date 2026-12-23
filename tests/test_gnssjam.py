"""GNSS jamming watch (gnssjam.py) and its path through the ADS-B decoder."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import gnssjam as g  # noqa: E402


class Watch(unittest.TestCase):
    def test_quality(self):
        self.assertIsNone(g.quality({"nic": 8}))                 # version 0: no NACp, not counted
        self.assertEqual(g.quality({"nacp": 10, "nic": 8}), 0)
        self.assertEqual(g.quality({"nacp": 7, "nic": 8}), 1)
        self.assertEqual(g.quality({"nacp": 9, "nic": 5}), 1)
        self.assertEqual(g.quality({"nacp": 0, "nic": 0}), 2)
        self.assertEqual(g.quality({"nacp": 9, "nic": 4}), 2)

    def test_cells_and_windows(self):
        w = g.GnssWatch()
        t = 1_800_000_000.0
        w.add("A", 48.10, 17.10, {"nacp": 10, "nic": 8}, t - 7200)      # two hours ago: only in 24 h
        w.add("B", 48.12, 17.20, {"nacp": 0, "nic": 0}, t - 60)
        w.add("B", 48.13, 17.21, {"nacp": 10, "nic": 8}, t - 50)         # the worst of an aircraft stays
        w.add("C", 48.14, 17.22, {"nacp": 6, "nic": 8}, t - 40)
        w.add("D", 50.00, 20.00, {"nacp": 10, "nic": 8}, t - 30)
        h1 = sorted(w.cells(3600, t))
        self.assertEqual(h1, [[48.0, 16.875, 2, 1, 1], [50.0, 19.875, 1, 0, 0]])
        h24 = sorted(w.cells(86400, t))
        self.assertEqual(h24[0], [48.0, 16.875, 3, 1, 1])

    def test_old_buckets_dropped(self):
        w = g.GnssWatch()
        t = 1_800_000_000.0
        w.add("A", 48.1, 17.1, {"nacp": 10}, t - 2 * 86400)
        w.add("B", 48.1, 17.1, {"nacp": 10}, t)
        self.assertEqual(len(w.buckets), 1)

    def test_summary(self):
        w = g.GnssWatch()
        t = 1_800_000_000.0
        ac = [{"icao": "A", "flight": "RYR1", "last": t - 5, "st": {"nacp": 0, "nic": 0}},
              {"icao": "B", "flight": "", "last": t - 5, "st": {"nacp": 10, "nic": 8}},
              {"icao": "C", "flight": "", "last": t - 500, "st": {"nacp": 0}},          # not heard lately
              {"icao": "D", "flight": "", "last": t - 5, "st": {}}]                     # version 0
        s = w.info(ac, t)
        self.assertEqual((s["ok"], s["reduced"], s["degraded"], s["bad"]), (1, 0, 1, [["A", "RYR1", 2]]))


if __name__ == "__main__":
    unittest.main()
