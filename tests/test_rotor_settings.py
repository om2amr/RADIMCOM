"""Tests of the station-wide rotor settings (rotor.py: load_settings, save_settings, migrate).

Run: python -m unittest tests.test_rotor_settings
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rotor  # noqa: E402


def write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class MigrateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.rot = os.path.join(self.dir.name, "rotor.json")
        self.cfgs = [os.path.join(self.dir.name, f"config_{n}.json") for n in "ABC"]

    def tearDown(self):
        self.dir.cleanup()

    def test_enabled_one_wins_and_all_are_cleaned(self):
        write(self.cfgs[0], {"mode": "FM", "rotor": {"enabled": False, "port": "COM3"}})
        write(self.cfgs[1], {"mode": "AM"})
        write(self.cfgs[2], {"mode": "USB", "rotor": {"enabled": True, "port": "COM11", "usb_serial": "X", "k3ng_az": 222.0}})
        self.assertEqual(rotor.migrate(self.rot, self.cfgs), "config_C.json")
        self.assertEqual(rotor.load_settings(self.rot), {"enabled": True, "port": "COM11", "usb_serial": "X", "k3ng_az": 222.0})
        self.assertEqual(read(self.cfgs[0]), {"mode": "FM"})
        self.assertEqual(read(self.cfgs[2]), {"mode": "USB"})

    def test_nothing_to_move(self):
        write(self.cfgs[0], {"mode": "FM"})
        self.assertIsNone(rotor.migrate(self.rot, self.cfgs))
        self.assertFalse(os.path.exists(self.rot))
        self.assertEqual(rotor.load_settings(self.rot), {})

    def test_existing_file_is_kept(self):
        rotor.save_settings(self.rot, {"enabled": False, "az_cal": [10.0, 460.0], "junk": 1})
        write(self.cfgs[0], {"rotor": {"enabled": True, "port": "COM5"}})
        self.assertIsNone(rotor.migrate(self.rot, self.cfgs))
        self.assertEqual(rotor.load_settings(self.rot), {"enabled": False, "az_cal": [10.0, 460.0]})
        self.assertIn("rotor", read(self.cfgs[0]))

    def test_damaged_file_reads_empty(self):
        with open(self.rot, "w", encoding="utf-8") as f:
            f.write("{bad")
        self.assertEqual(rotor.load_settings(self.rot), {})


class LinksTest(unittest.TestCase):
    """RCTRL › CONNECTION: the sources of the wanted AZ / EL connected to the rotor."""

    def test_missing_means_connected(self):
        self.assertEqual(rotor.links_of({}), {"sat": True, "mem": True, "map": True, "sonde": False, "meteor": True})
        self.assertEqual(rotor.links_of({"links": "bad"}), {"sat": True, "mem": True, "map": True, "sonde": False, "meteor": True})

    def test_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rotor.json")
            rotor.save_settings(p, {"enabled": True, "links": {"sat": True, "mem": False, "map": True}})
            self.assertEqual(rotor.links_of(rotor.load_settings(p)), {"sat": True, "mem": False, "map": True, "sonde": False, "meteor": True})


class TrackerLinkTest(unittest.TestCase):
    """A disconnected SAT TRACKER does not hold the rotor: hand commands are taken again."""

    def test_relink_releases_the_rotor(self):
        try:
            import satplan
        except ImportError as e:
            self.skipTest(f"satplan needs {e.name}")
        r = rotor.Rotor(opener=None)
        linked = [True]
        t = satplan.Tracker(r, linked=lambda: linked[0])
        t.on = True
        t.relink()
        self.assertTrue(r.tracker)
        linked[0] = False
        t.relink()
        self.assertFalse(r.tracker)
        self.assertFalse(t.info()["linked"])


class TrackerCalibrationTest(unittest.TestCase):
    """The plan holds K3NG azimuths: a calibration loaded after TRACK must not leave the command off the satellite."""

    def test_new_calibration_plans_again(self):
        try:
            import numpy as np
            import satplan
        except ImportError as e:
            self.skipTest(f"satplan needs {e.name}")
        now = 1000.0
        p = {"aos": now - 100.0, "los": now + 300.0}

        def look(sat, t, setup):
            return {"az": (300.0 + (t - now) * 0.2) % 360.0, "el": np.full(len(t), 15.0)}

        r = rotor.Rotor(opener=None)
        t = satplan.Tracker(r, clock=lambda: now)
        t.on, t.norad = True, 1
        with mock.patch.object(satplan.sattrack, "satellites", return_value={1: {"sat": None}}), \
                mock.patch.object(satplan.sattrack, "load_setup", return_value={}), \
                mock.patch.object(satplan.sattrack, "find_passes", return_value=[p]) as passes, \
                mock.patch.object(satplan.sattrack, "look", side_effect=look):
            t._tick()
            r.set_cal(2.8, 440.8)
            t._tick()
            self.assertAlmostEqual(t.now["cmd_az"], t.now["sat_az"], delta=1.0)
            t._tick()
            self.assertEqual(passes.call_count, 2)      # planned again once, not at every tick


class TrackerChosenPassTest(unittest.TestCase):
    """A later pass chosen in PASSES is planned, not the next one; after it the tracking goes on with the following pass."""

    def test_chosen_pass(self):
        try:
            import numpy as np
            import satplan
        except ImportError as e:
            self.skipTest(f"satplan needs {e.name}")
        clock = [1000.0]
        every = [{"aos": a, "los": a + 600.0} for a in (2000.0, 8000.0, 50000.0)]

        def find(sat, start, hours, setup):
            return [p for p in every if p["los"] > start]

        def look(sat, t, setup):
            return {"az": 100.0 + (t - t[0]) * 0.1, "el": np.full(len(t), 15.0)}

        with mock.patch.object(satplan.sattrack, "satellites", return_value={1: {"sat": None}}), \
                mock.patch.object(satplan.sattrack, "load_setup", return_value={}), \
                mock.patch.object(satplan.sattrack, "find_passes", side_effect=find), \
                mock.patch.object(satplan.sattrack, "look", side_effect=look):
            for aos, first in ((0.0, 2000.0), (8000.0, 8000.0), (8010.0, 8000.0)):     # 8010: AOS of slightly other elements
                clock[0] = 1000.0
                t = satplan.Tracker(rotor.Rotor(opener=None), clock=lambda: clock[0])
                t.on, t.norad, t.aos = True, 1, aos
                t._tick()
                self.assertEqual(t.pas["aos"], first)
            clock[0] = 8700.0
            t._tick()
            self.assertEqual(t.pas["aos"], 50000.0)


if __name__ == "__main__":
    unittest.main()
