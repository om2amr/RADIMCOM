"""findme.py: whole runs against a simulated rotor (K3NG's choice of the nearer side, its lag, the 5 degree tolerance) and a
simulated signal; no radio, no rotor, no waiting (the clock is simulated too).

Run: python -m unittest tests.test_findme
"""
import math
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import findme  # noqa: E402
import rotor  # noqa: E402

CAL = [-6.2, 431.8]

DIRS = []


def tearDownModule():
    for d in DIRS:
        d.cleanup()


class World:
    """The rotor, the VFO and the signal, moved on by sleep()."""

    def __init__(self, sources=((106.0, -40.0),), el=0.0, raw=70.0, lag=0.5, noise=-75.0, cal=CAL, smart=True):
        self.t, self.raw, self.el, self.cal, self.lag = 0.0, raw, el, cal, lag
        self.sources, self.noise, self.beam, self.source_el = sources, noise, 49.0, 20.0
        self.cmd_raw, self.cmd_el, self.target = raw, el, None
        self.real = rotor.Rotor()
        self.real.set_cal(*cal)
        self.past, self.fault, self.next_block = [], "", 0.0
        self.c = {"hz": 424.175e6, "mode": "FM", "gain": 49.6, "gains": [0.0, 20.7, 28.0, 37.2, 43.4, 49.6], "smart_agc": smart, "why": ""}
        self.used, self.on_tick, self.clip_over = [], None, 99.0
        self.dir = tempfile.TemporaryDirectory()
        DIRS.append(self.dir)
        self.fm = findme.FindMe(self, self.rotor, os.path.join(self.dir.name, "f.json"), "C", lambda: self.t, self.sleep)

    # the VFO
    def get(self):
        return dict(self.c)

    def update(self, ch):
        if "gain" in ch:
            self.c.update(gain=ch["gain"], smart_agc=False)
            self.used.append(ch["gain"])
        if ch.get("smart_agc"):
            self.c["smart_agc"] = True

    # the rotor
    def scale(self):
        return (self.cal[1] - self.cal[0]) / 450

    def rotor(self, body=None):
        if body:
            az, el = body["goto"]
            self.target = [az, el]
            self.real.raw = self.raw                     # the command as rotor.py makes it, the side as K3NG takes it
            (command, self.cmd_el), _ = self.real._plan_for((az, el))
            self.cmd_raw = self.real.k3ng_pick(command, self.raw)
        # what is read is old by the lag
        raw, el = next(((r, e) for t, r, e in reversed(self.past) if t <= self.t - self.lag), (self.raw, self.el))
        return {"az": (self.cal[0] + raw * self.scale()) % 360, "el": el, "k3ng_az": raw, "az_cal": self.cal, "connected": True, "fault": self.fault,
                "error": "", "tracker": False, "target": self.target, "on_target": abs(raw - self.cmd_raw) < 5}

    def signal(self):
        az = self.cal[0] + self.raw * self.scale()
        p = 10 ** (self.noise / 10)
        for at, db in self.sources:
            off = findme.wrap(az - at)
            loss = 12 * (off / self.beam) ** 2 + 12 * ((self.el - self.source_el) / self.beam) ** 2
            p += 10 ** ((db - min(loss, 25)) / 10)
        return 10 * math.log10(p)

    def sleep(self, s):
        end = self.t + s
        while self.t < end - 1e-9:
            self.t += 0.05
            for name, rate, tol in (("raw", 6.0, 3.0), ("el", 2.4, 1.0)):
                now, cmd = getattr(self, name), getattr(self, "cmd_" + name)
                if abs(cmd - now) > tol:
                    setattr(self, name, now + math.copysign(rate * 0.05, cmd - now))
            self.past.append((self.t, self.raw, self.el))
            if self.t >= self.next_block:
                self.next_block += 0.218
                db = self.signal()
                self.fm.feed(db, 0.01 if db + self.c["gain"] > self.clip_over else 0.0)
            if self.on_tick:
                self.on_tick(self)

    def run(self, **kw):
        self.fm.start(**kw)
        self.fm.thread.join(60)
        assert not self.fm.running()
        return self.fm


class Runs(unittest.TestCase):
    def back(self, w, raw=70.0, el=0.0):
        self.assertAlmostEqual(w.raw, raw, delta=6)
        self.assertAlmostEqual(w.el, el, delta=3)
        self.assertTrue(w.c["smart_agc"])
        self.assertEqual(findme.RESTORE, {})

    def test_azimuth(self):
        w = World()
        f = w.run()
        self.assertEqual(f.error, "")
        az = f.result["az"]
        self.assertAlmostEqual(az["peak"], 106, delta=2)
        self.assertAlmostEqual(az["width"], 49, delta=4)
        self.assertAlmostEqual(az["lag"], 0.5, delta=0.2)
        self.assertNotIn(None, az["bars"])
        self.assertEqual(f.result["doubts"]["az"], [])
        self.assertEqual(w.used, [43.4])                # 6 dB under AGC+
        self.back(w, 115.4)                             # K3NG azimuth of 106 degrees
        self.assertEqual([r["id"] for r in f.saved()], [f.result["id"]])
        self.assertLess(w.t, 240)

    def test_elevation(self):
        w = World()
        w.source_el = 40.0
        f = w.run(el=True)
        self.assertEqual(f.error, "")
        self.assertAlmostEqual(f.result["el"]["peak"], 40, delta=3)
        self.back(w, 115.4, 40.0)

    def test_north_and_the_overlap(self):
        """A maximum across north, a start in the overlap of K3NG and a stop east of north."""
        for cal, raw in ((CAL, 400.0), ([11.4, 449.2], 20.0), ([0.0, 450.0], 445.0)):
            w = World(sources=((359.0, -40.0),), cal=cal, raw=raw)
            f = w.run()
            self.assertEqual(f.error, "")
            self.assertAlmostEqual(findme.wrap(f.result["az"]["peak"] - 359), 0, delta=3)
            self.assertAlmostEqual(findme.wrap(cal[0] + w.raw * w.scale() - 359), 0, delta=6)

    def test_starts_at_the_nearer_end(self):
        """The first move is to the nearer end; a maximum in the overlap is taken on the side where the round ended."""
        for raw, first, at, end in ((300.0, 384.0, 106.0, 115.4), (300.0, 384.0, 30.0, 407.1), (440.0, 384.0, 106.0, 115.4),
                                    (120.0, 6.4, 30.0, 37.2)):
            w, start = World(sources=((at, -40.0),), raw=raw), []
            w.on_tick = lambda w: w.fm.msg == "azimuth: to the start" and start.append(w.raw)
            f = w.run()
            self.assertEqual(f.error, "")
            self.assertAlmostEqual(start[-1], first, delta=6)
            self.assertGreaterEqual(min(start), min(raw, first) - 6)
            self.assertLessEqual(max(start), max(raw, first) + 6)
            self.assertAlmostEqual(findme.wrap(f.result["az"]["peak"] - at), 0, delta=3)
            self.assertAlmostEqual(w.raw, end, delta=6)

    def test_second_direction(self):
        f = World(sources=((106.0, -40.0), (198.0, -41.7))).run()
        self.assertAlmostEqual(f.result["az"]["second"]["at"], 198, delta=5)
        self.assertAlmostEqual(f.result["az"]["second"]["db"], -1.7, delta=0.7)
        self.assertIn("nearly as strong", f.result["doubts"]["az"][0])

    def test_no_direction(self):
        w = World(sources=())
        f = w.run(el=True)
        self.back(w)                                    # no maximum: where it was
        self.assertTrue(f.result["az"]["flat"])
        self.assertIsNone(f.result["el"])               # nothing to raise the antenna at

    def test_keyed(self):
        w = World()
        w.on_tick = lambda w: w.sources and w.t > 110 and setattr(w, "sources", ())      # gone before the way back
        f = w.run()
        self.assertIn("differ", " ".join(f.result["doubts"]["az"]))

    def test_overload(self):
        w = World()
        w.clip_over = -5.0                                # clips at 43.4, not at 28.0
        w.sources, w.source_el = ((106.0, -40.0),), 0.0
        f = w.run()
        self.assertEqual((f.error, w.used), ("", [43.4, 28.0]))
        self.assertAlmostEqual(f.result["az"]["peak"], 106, delta=2)
        self.back(w, 115.4)

    def ends(self, act, at=60.0, **kw):
        w = World(**kw)
        hit = []
        w.on_tick = lambda w: w.t > at and not hit and (hit.append(1), act(w))
        f = w.run()
        self.assertEqual(f.saved(), [])
        return w, f

    def test_stop(self):
        w, f = self.ends(lambda w: w.fm.stop())
        self.assertEqual(f.error, "stopped")
        self.back(w)

    def test_interrupted(self):
        w, f = self.ends(lambda w: w.c.update(smart_agc=True))
        self.assertIn("gain", f.error)
        self.back(w)
        w, f = self.ends(lambda w: w.c.update(hz=145e6))
        self.assertIn("tuned", f.error)
        self.back(w)

    def test_rotor_taken_over(self):
        """STOP of the rotor, another target or a fault: the gain goes back, the antenna is left alone."""
        for act, text in ((lambda w: setattr(w, "target", None), "stopped"), (lambda w: w.rotor({"goto": [200, 10]}), "something else"),
                          (lambda w: setattr(w, "fault", "position jumped"), "jumped")):
            w, f = self.ends(act)
            self.assertIn(text, f.error)
            self.assertTrue(w.c["smart_agc"])
            self.assertGreater(abs(w.raw - 70), 6)

    def test_refused(self):
        w = World()
        w.c["why"] = "SCAN is running"
        with self.assertRaises(ValueError):
            w.fm.start()
        w.c["why"], w.fault = "", "stuck"
        with self.assertRaises(ValueError):
            w.fm.start()
        self.assertEqual(w.fm.state, "idle")

    def test_saved_config(self):
        findme.RESTORE["smart_agc"] = True
        self.addCleanup(findme.RESTORE.clear)
        self.assertTrue(findme.saved_cfg({"smart_agc": False, "gain": 40.2})["smart_agc"])


class Measured(unittest.TestCase):
    def test_bars(self):
        """Power is averaged, not dB; a bar without readings stays empty."""
        rot = [(t, t * 6.0) for t in np.arange(0, 61, 0.2)]
        met = [(t, -40.0 if int(t * 10) % 2 else -60.0) for t in np.arange(0, 50, 0.1)]
        c = findme.curve({"met": met, "rot": rot}, "az", 0.0)
        self.assertAlmostEqual(10 * math.log10(c[20]), -43, delta=1.5)
        self.assertTrue(np.isnan(c[65]))


if __name__ == "__main__":
    unittest.main()
