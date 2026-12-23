"""sattrack.bands: which satellites have a frequency in the 2 m / 70 cm amateur band (filter of SATELLITES › SETUP).

Run: python -m unittest tests.test_sat_bands
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import moon  # noqa: E402
import sattrack  # noqa: E402


def tx(norad, down, up=None):
    return {"uuid": f"{norad}-{down}", "norad_cat_id": norad, "description": "", "type": "Transmitter", "downlink_low": down,
            "downlink_high": None, "uplink_low": up, "uplink_high": None, "mode": "FM", "invert": False, "baud": None}


class TestBands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "tx.json")
        for p in (mock.patch.object(sattrack, "TX_PATH", self.path),
                  mock.patch.object(sattrack, "_tx", {"mtime": None, "by_norad": {}, "last_try": 0.0, "error": ""})):
            p.start()
            self.addCleanup(p.stop)

    def test_bands(self):
        rows = [tx(1, 145_900_000), tx(2, 436_500_000), tx(3, 436_795_000, 145_850_000), tx(4, 137_100_000),
                tx(5, 2_400_000_000), tx(5, 435_000_000), tx(6, 401_500_000, 148_000_000)]
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(rows, f)
        d = sattrack.bands()
        self.assertEqual(d["bands"], {1: ["144"], 2: ["432"], 3: ["144", "432"], 5: ["432"], moon.MOON_ID: ["144", "432"]})
        self.assertTrue(d["fetched"])
        self.assertEqual(len(sattrack.transmitters(5)["transmitters"]), 2)     # the same data, still whole

    def test_no_data(self):
        with mock.patch.object(sattrack, "_tx_download", side_effect=OSError("offline")):
            d = sattrack.bands()
        self.assertIsNone(d["fetched"])
        self.assertEqual(d["error"], "offline")


if __name__ == "__main__":
    unittest.main()
