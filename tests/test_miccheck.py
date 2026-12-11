"""miccheck.py: a "speech" with the standard spectrum (noise shaped by ANSI S3.5, with pauses) through a neutral and
a bright microphone: the measured spectrum, the fitted EQ (flat / cutting the highs), the Mic proposal, clipping, and
the EQ in the MIC TX chain (mictx clean / _build)."""
import os
import sys
import unittest

import numpy as np
from scipy.signal import firwin2, lfilter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import miccheck  # noqa: E402

FS = 16000


def speech(seconds=24, level=0.05, bright_db=0.0, seed=3):
    """Noise with the ANSI speech spectrum (+ bright_db above ~2 kHz), 0.6 s on / 0.25 s off."""
    f = [0] + list(miccheck.ANSI_F[:-1]) + [FS / 2]
    lv = [miccheck.ANSI_NORMAL[0]] + list(miccheck.ANSI_NORMAL[:-1]) + [miccheck.ANSI_NORMAL[-1]]
    g = [10 ** ((v - 25.0 + (bright_db if fr >= 2000 else 0)) / 20) for fr, v in zip(f, lv)]
    h = firwin2(513, [x / (FS / 2) for x in f], g)
    rng = np.random.default_rng(seed)
    x = lfilter(h, 1, rng.standard_normal(int(seconds * FS)))
    gate = (np.arange(len(x)) / FS) % 0.85 < 0.6
    x = x / np.std(x[gate]) * level * gate + 1e-4 * rng.standard_normal(len(x))
    return x


def run(x):
    c = miccheck.Check()
    c.start("Test mic")
    for i in range(0, len(x), 800):
        c.feed(x[i:i + 800], FS)
        if c.state != "run":
            break
    return miccheck.analyse(c), c


class TestMicCheck(unittest.TestCase):
    def test_neutral_microphone(self):
        r, c = run(speech())
        self.assertIn(c.state, ("analyse", "done"))           # the analysis thread may be finished already
        dev = np.abs(np.array(r["meas"]) - np.array(r["ref"]))[[i for i, f in enumerate(r["bands"]) if 250 <= f <= 3150]]
        self.assertLess(dev.max(), 3.0)                       # measured as the standard
        self.assertLess(max(abs(g) for g in r["eq"]), 3.0)    # nearly no EQ
        self.assertAlmostEqual(r["active_db"], 20 * np.log10(0.05), delta=1.5)
        self.assertAlmostEqual(r["mic_db"], miccheck.TARGET_DB - r["active_db"], delta=1.0)
        self.assertEqual(r["clip_ppm"], 0)
        self.assertEqual(r["warn"], [])

    def test_bright_microphone(self):
        r, _ = run(speech(bright_db=8.0))
        g = dict(zip(r["eq_f"], r["eq"]))
        self.assertLess(g[3150], -4.0)                        # the highs cut
        self.assertLess(g[2000], -1.0)                        # the 8 dB step ramps in from 1.6 kHz
        after = np.array(r["after"]) - np.array(r["ref"])
        sel = [i for i, f in enumerate(r["bands"]) if 315 <= f <= 3150]
        self.assertLess(np.abs(after[sel]).max(), 3.0)       # with the EQ as the standard

    def test_clipping_warned(self):
        r, _ = run(np.clip(speech(level=0.6), -1, 1))
        self.assertGreater(r["clip_ppm"], 20)
        self.assertTrue(any("clips" in w for w in r["warn"]))

    def test_clipping_lowered_in_windows(self):
        import time
        import types
        calls = []
        fake = types.ModuleType("winmic")
        fake.lower = lambda name, by: calls.append((name, by)) or (20.0, 20.0 - by, "Microphone (Test)")
        sys.modules["winmic"] = fake
        try:
            c = miccheck.Check()
            c.start("Microphone (Test) (1234:5678)", local=True)
            x = np.clip(speech(level=0.6), -1, 1)
            for i in range(0, len(x), 800):
                c.feed(x[i:i + 800], FS)
                if c.state != "run":
                    break
            for _ in range(100):
                if c.rounds:
                    break
                time.sleep(0.05)
            self.assertEqual(c.state, "run")                  # lowered and listening again
            self.assertEqual(calls[0][0], "Microphone (Test) (1234:5678)")
            self.assertAlmostEqual(calls[0][1], 20 * np.log10(0.6) + 20, delta=2.0)   # active level to −20 dBFS
            self.assertIn("lowered in Windows +20 → +", c.msg)
            c.start("x", local=False)                         # a page on another PC: only the warning
            for i in range(0, len(x), 800):
                c.feed(x[i:i + 800], FS)
                if c.state != "run":
                    break
            for _ in range(100):
                if c.state == "done":
                    break
                time.sleep(0.05)
            self.assertEqual(len(calls), 1)
            self.assertIn("lower it in Windows by ~", c.result["warn"][0])
        finally:
            del sys.modules["winmic"]

    def test_too_little_speech(self):
        c = miccheck.Check()
        c.start("")
        x = 1e-4 * np.random.default_rng(1).standard_normal(int(21 * FS))
        for i in range(0, len(x), 800):
            c.feed(x[i:i + 800], FS)
        with self.assertRaises(ValueError):
            miccheck.analyse(c)

    def test_eq_filter(self):
        eq = miccheck.MicEq(FS, [0, 0, 0, 6.0, 0])
        t = np.arange(FS) / FS
        y = eq.process(np.sin(2 * np.pi * 2000 * t))[FS // 2:]
        self.assertAlmostEqual(20 * np.log10(np.sqrt(2) * np.std(y)), 6.0, delta=0.3)
        self.assertIsNone(miccheck.make_eq(FS, [0, 0, 0, 0, 0]))

    def test_faders_api(self):
        from flask import Flask

        class Mic:
            cfg, mic_name, check = {"eq": {}}, "USB mic", miccheck.Check()

            def set_settings(self, c):
                self.cfg = c

        app, mic = Flask("t"), Mic()
        miccheck.register(app, mic, lambda req: True)
        cl = app.test_client()
        mic.check.result = {"mic": "USB mic", "eq": [1, 1, 1, 1, 1], "mic_db": 0}
        d = cl.post("/api/miccheck", json={"cmd": "set", "eq": [3, -2, 0, 20, -6]}).get_json()
        self.assertEqual(d["eq_now"], [3.0, -2.0, 0.0, miccheck.EQ_MAX, -6.0])   # clamped, for the open microphone
        self.assertTrue(d["result"]["applied"])
        self.assertEqual(d["result"]["eq"], d["eq_now"])                          # APPLY keeps the faders
        self.assertEqual(cl.post("/api/miccheck", json={"cmd": "set", "eq": [1, 2]}).status_code, 400)
        mic.mic_name = ""
        self.assertEqual(cl.post("/api/miccheck", json={"cmd": "set", "eq": [0] * 5}).status_code, 400)

    def test_settings_per_microphone(self):
        import mictx
        c = mictx.clean({"eq": {"USB mic": [1, 2, 3, 4, 99]}}, dict(mictx.DEFAULTS))
        self.assertEqual(c["eq"]["USB mic"], [1.0, 2.0, 3.0, 4.0, miccheck.EQ_MAX])
        with self.assertRaises(ValueError):
            mictx.clean({"eq": ["x"]}, dict(mictx.DEFAULTS))


if __name__ == "__main__":
    unittest.main()
