"""station.py: SETTINGS › STATION made once from the files of older versions (location.json, the callsign and antenna of
spotting.json), the checks of save(), location.load() / save() as views of it.

Run: python -m unittest tests.test_station
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import location  # noqa: E402
import station  # noqa: E402


class Station(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.path = os.path.join(d, "station.json")
        self.patches = [mock.patch.object(station, "STATION_PATH", self.path),
                        mock.patch.object(station, "OLD_SPOTTING_PATH", os.path.join(d, "spotting.json")),
                        mock.patch.object(location, "LOCATION_PATH", os.path.join(d, "location.json")),
                        mock.patch.object(location, "OLD_SAT_SETUP_PATH", os.path.join(d, "sat_setup.json")),
                        mock.patch.dict(station._cache, {"mtime": None, "s": None})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def write(self, name, obj):
        with open(os.path.join(self.tmp.name, name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def test_made_from_the_old_files(self):
        self.write("location.json", {"lat": 48.67589, "lon": 17.85586, "locator": "JN88WQ", "alt_m": 165.0})
        self.write("spotting.json", {"callsign": "OM0ABC", "antenna": "EFHW", "pskreporter": True})
        s = station.load()
        self.assertEqual((s["callsign"], s["antenna"], s["locator"], s["lat"], s["alt_m"], s["name"]),
                         ("OM0ABC", "EFHW", "JN88WQ", 48.67589, 165.0, ""))
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(location.load(), {"lat": 48.67589, "lon": 17.85586, "locator": "JN88WQ", "alt_m": 165.0})

    def test_new_installation(self):
        s = station.load()
        self.assertEqual((s["callsign"], s["lat"], s["lon"], s["locator"]), ("", 0.0, 0.0, "JJ00AA"))

    def test_save_checks_and_cleans(self):
        s = station.save({"callsign": " om0abc/p ", "name": "  Jan   Novak ", "qth": "Brunovce", "locator": "jn88wq"})
        self.assertEqual((s["callsign"], s["name"], s["qth"], s["locator"]), ("OM0ABC/P", "Jan Novak", "Brunovce", "JN88WQ"))
        self.assertAlmostEqual(s["lat"], 48.6875)
        for bad in ({"callsign": "ABC"}, {"lat": 95}, {"alt_m": 10000}, {"locator": "XX"}):
            with self.assertRaises(ValueError):
                station.save(bad)
        self.assertEqual(station.load()["callsign"], "OM0ABC/P")
        loc = location.save({"lat": 48.1, "lon": 17.1})
        self.assertEqual((loc["lat"], loc["locator"]), (48.1, "JN88NC"))
        self.assertEqual(station.load()["name"], "Jan Novak")      # the location view leaves the rest


if __name__ == "__main__":
    unittest.main()
