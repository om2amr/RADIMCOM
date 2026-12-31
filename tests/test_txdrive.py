"""txdrive.py: DRIVE per band, its file and the band of the frequency on the air.

Run: python -m unittest tests.test_txdrive
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import txdrive  # noqa: E402

BANDS = [(3_500_000, 3_800_000, "80 m"), (28_000_000, 29_700_000, "10 m"), (144_000_000, 146_000_000, "2 m")]


class Follow:
    vfo, radio, tx, target = 3_700_000, None, False, None

    def get_vfo(self):
        return self.vfo, "USB", False

    def radio_hz(self):
        return self.radio

    def transmitting(self):
        return self.tx

    def tx_target(self):
        return self.target


class TestDrive(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, txdrive.FILE)
        self.f = Follow()
        self.d = txdrive.Drive(self.path, self.f, BANDS)

    def test_per_band(self):
        self.assertEqual(self.d.db(), 0.0)
        self.d.set("80 m", -6.5)
        self.assertEqual(self.d.db(), -6.5)
        self.f.vfo = 28_720_000
        self.assertEqual(self.d.db(), 0.0)
        self.assertEqual(self.d.info()["bands"], {"80 m": -6.5})
        self.f.vfo = 100_000_000
        self.assertEqual((self.d.band(), self.d.db()), ("", 0.0))

    def test_band_on_the_air(self):
        """A satellite's uplink before PTT; while keyed the radio's own frequency, without it the VFO's."""
        self.d.set("2 m", -3.0)
        self.f.target = (145_900_000, "LSB", "satellite uplink")
        self.assertEqual(self.d.db(), -3.0)
        self.f.target, self.f.tx, self.f.radio = None, True, 145_900_000
        self.assertEqual(self.d.db(), -3.0)
        self.f.radio = None
        self.assertEqual(self.d.band(), "80 m")

    def test_file(self):
        self.d.set("80 m", -5)
        other = txdrive.Drive(self.path, self.f, BANDS)          # another VFO's server
        self.assertEqual(other.db(), -5.0)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"80 m": -99, "11 km": -3}, fh)
        os.utime(self.path, ns=(1, 1))
        self.assertEqual(other.load(), {"80 m": -20.0})
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.assertEqual(other.db(), -20.0)                      # the last good value stays, not full drive

    def test_refused(self):
        for band, db in (("11 km", -3), ("80 m", 3), ("80 m", -21)):
            with self.assertRaises(ValueError):
                self.d.set(band, db)


if __name__ == "__main__":
    unittest.main()
