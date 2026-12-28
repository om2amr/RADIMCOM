"""outvol.py: the volume of the radio's output during an FM over (FmVolume), with a fake Windows volume.

Run: python -m unittest tests.test_outvol
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import outvol  # noqa: E402


class TestFmVolume(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "outvol.json")
        outvol.save(self.path, {"optimal": {"card": -20.0}})
        self.vol = {"card": -20.0}

    def make(self):
        return outvol.FmVolume(self.path, lambda n: {"db": self.vol[n]}, lambda n, db: self.vol.update({n: db}))

    def test_up_and_back(self):
        v = self.make()
        v.up("card")
        v.up("card")
        self.assertEqual(self.vol["card"], 0.0)
        self.assertEqual(outvol.load(self.path), {"optimal": {"card": -20.0}, "restore": {"card": -20.0}})
        v.back()
        v.back()
        self.assertEqual(self.vol["card"], -20.0)
        self.assertEqual(outvol.load(self.path), {"optimal": {"card": -20.0}})

    def test_crash(self):
        self.make().up("card")
        self.make().recover()
        self.assertEqual(self.vol["card"], -20.0)
        self.assertNotIn("restore", outvol.load(self.path))

    def test_moved_by_hand(self):
        v = self.make()
        v.up("card")
        self.vol["card"] = -8.0
        v.back()
        self.assertEqual(self.vol["card"], -8.0)

    def test_already_up(self):
        self.vol["card"] = 0.0
        v = self.make()
        v.up("card")
        v.back()
        self.assertEqual(self.vol["card"], 0.0)

    def test_missing_card(self):
        with self.assertRaises(KeyError):
            self.make().up("other")
        self.assertNotIn("restore", outvol.load(self.path))


class TestApi(unittest.TestCase):
    """/api/outvol while MIC is armed in FM: said to the page (fm_up), not moved by hand."""

    def test_fm_up(self):
        from unittest import mock

        from flask import Flask
        up, moved = [True], []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "outvol.json")
            outvol.save(path, {"optimal": {"Card": -20.0}, "restore": {"Card": -20.0}})
            app = Flask(__name__)
            state = lambda *a: {"db": 0.0, "min_db": -65.0, "max_db": 0.0, "mute": False}
            with mock.patch.object(outvol, "get", state), \
                    mock.patch.object(outvol, "set_db", lambda n, db: moved.append(db) or state()):
                outvol.register(app, path, lambda: "Card", lambda r: True, fm_up=lambda: up[0])
                c = app.test_client()
                self.assertTrue(c.get("/api/outvol").get_json()["fm_up"])
                for body in ({"db": -10}, {"apply_optimal": True}):
                    self.assertEqual(c.post("/api/outvol", json=body).status_code, 400)
                self.assertEqual(moved, [])
                self.assertEqual(c.post("/api/outvol", json={"optimal_db": -19}).status_code, 200)
                self.assertEqual(outvol.load(path)["restore"], {"Card": -20.0})
                up[0] = False
                self.assertFalse(c.post("/api/outvol", json={"db": -10}).get_json()["fm_up"])
                self.assertEqual(moved, [-10.0])


if __name__ == "__main__":
    unittest.main()
