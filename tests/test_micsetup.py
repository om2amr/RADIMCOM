"""micsetup.py: the choice rules (SDR, noise lifted, the gentlest within TIE_DB, FM target), a search on speech with
syllables (the chosen candidate really passes), PLAY's audio, the FM de-emphasis, and MIC CHECK's APPLY / PLAY API with
the whole chain."""
import io
import os
import sys
import unittest

import numpy as np
from scipy.io import wavfile
from scipy.signal import freqz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import miccheck  # noqa: E402
import micsetup  # noqa: E402
import mictx  # noqa: E402
from test_miccheck import speech  # noqa: E402

FS = 16000


def syllables(seconds=14, level=0.1, seed=5):
    """Speech-like: the standard spectrum in syllables of 120-300 ms, their levels spread ±8 dB, short gaps and pauses."""
    rng = np.random.default_rng(seed)
    x = speech(seconds, level=1.0, seed=seed)
    env = np.zeros(len(x))
    t = 0
    while t < len(x):
        n = int(rng.uniform(0.12, 0.3) * FS)
        env[t:t + n] = 10 ** (rng.uniform(-8, 8) / 20) * np.hanning(min(n, len(x) - t))
        t += n + int(rng.choice([0.04, 0.04, 0.08, 0.6]) * FS)
    y = x * env
    return y / np.sqrt(np.mean(y[env > 0.05] ** 2)) * level + 3e-4 * rng.standard_normal(len(y))


class TestChoose(unittest.TestCase):
    def test_ssb_most_talk_power(self):
        rows = [{"comp_db": 0, "clip_db": 3, "talk_db": -8.0, "sdr_db": 20, "gap_db": 25},
                {"comp_db": 0, "clip_db": 4.5, "talk_db": -7.2, "sdr_db": 16, "gap_db": 25},
                {"comp_db": 6, "clip_db": 4.5, "talk_db": -6.9, "sdr_db": 16, "gap_db": 22},
                {"comp_db": 9, "clip_db": 4.5, "talk_db": -6.8, "sdr_db": 16, "gap_db": 21},   # 0.1 dB more: not worth it
                {"comp_db": 6, "clip_db": 8, "talk_db": -6.0, "sdr_db": 10, "gap_db": 22},     # too rough
                {"comp_db": 15, "clip_db": 4.5, "talk_db": -6.5, "sdr_db": 16, "gap_db": 15}]  # the room's noise
        r = micsetup.choose(rows, "USB")
        self.assertEqual((r["comp_db"], r["clip_db"]), (6, 4.5))

    def test_noisy_room(self):
        rows = [{"comp_db": 0, "clip_db": 3, "talk_db": -9, "sdr_db": 20, "gap_db": 17},
                {"comp_db": 6, "clip_db": 3, "talk_db": -8, "sdr_db": 19, "gap_db": 14},
                {"comp_db": 0, "clip_db": 8, "talk_db": -7, "sdr_db": 10, "gap_db": 18}]      # rough
        self.assertEqual(micsetup.choose(rows, "USB")["comp_db"], 0)      # the quietest clean one

    def test_fm_target(self):
        rows = [{"comp_db": c, "talk_db": -22 + 0.7 * c, "sdr_db": 30, "gap_db": 28} for c in (0, 3, 6, 9, 12, 15)]
        self.assertEqual(micsetup.choose(rows, "FM")["comp_db"], 12)   # the first at or over -14 dB
        low = [dict(r, talk_db=r["talk_db"] - 10) for r in rows]
        self.assertEqual(micsetup.choose(low, "FM")["comp_db"], 15)    # never reached: the loudest

    def test_nothing_passes(self):
        rows = [{"comp_db": 3, "clip_db": 3, "talk_db": -7, "sdr_db": 5, "gap_db": 5},
                {"comp_db": 0, "clip_db": 1.5, "talk_db": -8, "sdr_db": 5, "gap_db": 5}]
        self.assertEqual(micsetup.choose(rows, "USB")["comp_db"], 0)


class TestGap(unittest.TestCase):
    def test_tails_of_words_are_not_the_room(self):
        """A quiet room (60 dB down) with word tails of 100 ms in the pauses: the gap is the room's, not the tails'."""
        t = np.arange(16000 * 8) / 16000
        env = np.where(t % 1 < 0.5, 1.0, np.maximum(10 ** (-(t % 1 - 0.5) * 20 / 0.1 * 1.0), 1e-3))
        x = 0.3 * env * np.sin(2 * np.pi * 700 * t)
        sp, pause = micsetup.frames(x, 16000)
        self.assertGreater(micsetup.measure(x, x, sp, pause, 1.0, False)[2], 45)


class TestBand(unittest.TestCase):
    def test_band(self):
        self.assertEqual(micsetup.band(5.0, 2750), (200, 2750))
        self.assertEqual(micsetup.band(25.0, 2750), (300, 2750))           # mains hum
        self.assertEqual(micsetup.band(5.0, None), (200, micsetup.HIGH_DEF_HZ))
        self.assertEqual(micsetup.band(5.0, 3400), (200, 3000))            # MIC TX's limit

    def test_lsb_shift_follows_the_band(self):
        import json
        import tempfile
        import bwtest
        import rigfollow
        import ft8tx
        old_path, old_shift = bwtest.PATH, rigfollow.LSB_SHIFT_HZ
        old_ft8 = (ft8tx.TX_MIN, ft8tx.TX_MAX, ft8tx.TX_AUTO_MIN, ft8tx.TX_AUTO_MAX)
        try:
            with tempfile.TemporaryDirectory() as d:
                bwtest.PATH = os.path.join(d, "bwtest.json")
                with open(bwtest.PATH, "w") as fh:
                    json.dump({"lo": 100, "hi": 2750, "derived": bwtest.derive(100, 2750, (300, 2700))}, fh)
                # passband centre 1425 + voice centre 1475 -> 2900
                self.assertEqual(bwtest.voice_band(200, 2750), 2900)
                self.assertEqual(rigfollow.LSB_SHIFT_HZ, 2900)
                self.assertEqual(bwtest.saved()["derived"]["lsb_shift"], 2900)
                self.assertEqual(bwtest.voice_band(300, 2750), 2950)
            bwtest.PATH = None
            self.assertIsNone(bwtest.voice_band(200, 2750))              # no BW TEST: nothing changes
        finally:
            bwtest.PATH = old_path
            bwtest.apply({"derived": {"lsb_shift": old_shift}})
            ft8tx.TX_MIN, ft8tx.TX_MAX, ft8tx.TX_AUTO_MIN, ft8tx.TX_AUTO_MAX = old_ft8


class TestSetup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.x = syllables()
        cls.cfg = dict(mictx.DEFAULTS)
        cls.r = micsetup.setup(cls.x, FS, cls.cfg, [0, 0, 0, 0, 0], 0.0)

    def test_choice_passes(self):
        s, f = self.r["ssb"], self.r["fm"]
        self.assertIn(s["clip_db"], micsetup.SSB_CLIP)
        self.assertGreaterEqual(s["sdr_db"], micsetup.MIN_SDR["USB"])
        self.assertGreaterEqual(s["gap_db"], micsetup.MIN_GAP_DB)
        self.assertGreater(s["gain_db"], 2.0)                   # more talk power than the plain chain
        self.assertEqual(s["treble_db"], micsetup.TREBLE_SSB)
        self.assertGreaterEqual(f["sdr_db"], micsetup.MIN_SDR["FM"])
        self.assertEqual(f["treble_db"], micsetup.TREBLE_FM)
        print(f"\nsetup on speech with syllables: SSB {s}, FM {f}, {self.r['cpu_s']} s of CPU")

    def test_more_clip_more_talk_more_distortion(self):
        rows = [r for r in self.r["ssb_rows"] if r["comp_db"] == 0]
        talk, sdr = [r["talk_db"] for r in rows], [r["sdr_db"] for r in rows]
        self.assertEqual(talk, sorted(talk))
        self.assertEqual(sdr, sorted(sdr, reverse=True))

    def test_playback(self):
        for what in ("mic", "ssb", "usb", "lsb", "fm"):
            y = micsetup.playback(self.x, FS, dict(self.cfg, preemph=True), None, what)
            self.assertAlmostEqual(len(y), len(self.x), delta=FS * 0.06)
            self.assertLessEqual(np.abs(y).max(), 1.0)
        self.assertAlmostEqual(np.abs(micsetup.playback(self.x, FS, self.cfg, None, "mic")).max(), mictx.TONE_PEAK)

    def test_radio_filter(self):
        """The radio flat 100-2750 Hz, -20 dB at 2900: USB keeps a as the radio, LSB turns its place over."""
        curve = [[f, 0.0 if f <= 2750 else -20.0] for f in range(100, 3301, 50)]
        h_db = lambda h, f: 20 * np.log10(abs(freqz(h, 1, [f], fs=FS)[1][0]))   # noqa: E731
        usb = micsetup.radio_filter(FS, curve)
        self.assertAlmostEqual(h_db(usb, 1000), 0, delta=0.5)
        self.assertLess(h_db(usb, 3100), -15)
        lsb = micsetup.radio_filter(FS, curve, shift=2900)
        self.assertAlmostEqual(h_db(lsb, 1000), 0, delta=0.5)          # radio at 1900 Hz
        self.assertLess(h_db(lsb, 3000), -25)                         # radio at -100 Hz: nothing
        self.assertLess(h_db(lsb, 0), -15)                             # radio at 2900 Hz: over its edge
        self.assertLess(h_db(lsb, 100), -6)                            # 2800 Hz: the FIR's ~60 Hz resolution
        y = micsetup.playback(self.x, FS, self.cfg, None, "lsb", curve, 2900)
        self.assertEqual(len(y), len(self.x))

    def test_deemphasis(self):
        b, a = micsetup.deemphasis(FS)
        h = 20 * np.log10(np.abs(freqz(b, a, [300.0, 1000.0, 3000.0], fs=FS)[1]))
        self.assertAlmostEqual(h[1], 0.0, delta=0.05)
        self.assertGreater(h[0], 7.0)
        self.assertLess(h[2], -7.0)


class TestApi(unittest.TestCase):
    def test_apply_and_play(self):
        from flask import Flask

        class Mic:
            cfg, mic_name = dict(mictx.DEFAULTS), "USB mic"

            def set_settings(self, c):
                self.cfg = mictx.clean(c, self.cfg)

        mic = Mic()
        mic.check = miccheck.Check()
        mic.check.cfg_fn = lambda: mic.cfg
        mic.check.start("USB mic")
        x = syllables(seconds=21)
        for i in range(0, len(x), 800):
            mic.check.feed(x[i:i + 800], FS)
            if mic.check.state != "run":
                break
        for _ in range(600):
            if mic.check.state in ("done", "error"):
                break
            import time
            time.sleep(0.1)
        self.assertEqual(mic.check.state, "done", mic.check.msg)
        st = mic.check.result["setup"]
        app = Flask("t")
        miccheck.register(app, mic, lambda req: True)
        cl = app.test_client()
        wav = cl.get("/api/miccheck/play?what=lsb")
        self.assertEqual(wav.status_code, 200)
        fs, y = wavfile.read(io.BytesIO(wav.data))
        self.assertEqual(fs, FS)
        self.assertGreater(len(y), FS * 15)
        d = cl.post("/api/miccheck", json={"cmd": "apply"}).get_json()
        self.assertTrue(d["result"]["applied"])
        self.assertEqual(mic.cfg["clip_db"], st["ssb"]["clip_db"])
        self.assertEqual(mic.cfg["comp_db"], st["ssb"]["comp_db"])
        self.assertEqual(mic.cfg["treble_db"], micsetup.TREBLE_SSB)
        self.assertEqual(mic.cfg["fm_comp_db"], st["fm"]["comp_db"])
        self.assertEqual(mic.cfg["eq"]["USB mic"], mic.check.result["eq"])
        self.assertEqual([mic.cfg["low_hz"], mic.cfg["high_hz"]], st["band"])
        self.assertEqual(cl.get("/api/miccheck/play?what=x").status_code, 400)


if __name__ == "__main__":
    unittest.main()
