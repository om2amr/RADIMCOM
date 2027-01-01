"""dvk.py: the list (add, select, edit, delete), the preview (MIC / AM / USB / LSB / FM) and the sending thread with a
fake MicTx and radio (nothing is transmitted)."""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dvk  # noqa: E402
import mictx  # noqa: E402


class Follow:
    cfg = {"alc_max": 3, "tune_drive": True}
    def __init__(self):
        self.voice = False
        self.tx_req = False
        self.cw_tx = False
        self.mode = "USB"

    def get_vfo(self):
        return 14.2e6, self.mode

    def air_mode(self):
        return self.mode

    def transmitting(self):
        return self.tx_req


class Stream:
    def __init__(self):
        self.out, self.gain = [], 1.0

    def buffered_s(self):
        return 0.0

    def splice(self):
        pass

    def write(self, x):
        self.out.append(np.asarray(x))

    def close(self):
        pass


class Dvk(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.follow = Follow()
        self.stream = Stream()
        self.mic = mictx.MicTx(os.path.join(self.dir, "mictx.json"), self.follow, lambda: "card",
                               stream_factory=lambda dev, g: self.stream, card_rate=lambda dev: 48000)
        self.d = dvk.Dvk(self.dir, self.mic)
        t = np.arange(16000 * 2) / 16000
        self.pcm = (0.1 * np.sin(2 * np.pi * 440 * t) * 32767).astype("<i2").tobytes()

    def tearDown(self):
        self.d.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_list(self):
        a = self.d.add(self.pcm, 16000, "CQ", "Mic 1")
        b = self.d.add(self.pcm, 16000)
        s = self.d.status()
        self.assertEqual([i["id"] for i in s["items"]], [a, b])
        self.assertEqual(s["sel"], a)
        self.assertEqual(s["items"][0]["seconds"], 2.0)
        self.d.edit({"cmd": "set", "sel": b, "loop": True, "pause_s": 500})
        self.d.edit({"cmd": "edit", "id": b, "name": "QRZ", "desc": "CQ CQ de test"})
        s = self.d.status()
        self.assertEqual((s["sel"], s["loop"], s["pause_s"]), (b, True, dvk.PAUSE_MAX))
        self.assertEqual(s["items"][1]["desc"], "CQ CQ de test")
        self.d.edit({"cmd": "delete", "id": b})
        s = self.d.status()
        self.assertEqual((len(s["items"]), s["sel"]), (1, a))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "dvk", b + ".wav")))
        with self.assertRaises(ValueError):
            self.d.add(self.pcm[:1000], 16000)

    def test_preview(self):
        a = self.d.add(self.pcm, 16000)
        for what in dvk.WHAT:
            wav = self.d.preview(a, what)
            self.assertEqual(wav[:4], b"RIFF", what)
            self.assertGreater(len(wav), 16000 * 2 * 2 - 100, what)

    def test_send(self):
        self.d.add(self.pcm, 16000)
        self.d.play()
        self.assertTrue(self.mic.armed and self.d.armed_me)
        self.follow.tx_req = True       # the page keys PTT
        t0 = time.monotonic()
        while self.d.playing and time.monotonic() - t0 < 5:
            time.sleep(0.05)
        self.assertFalse(self.d.playing)
        self.assertEqual(self.d.error, "")
        n = sum(len(x) for x in self.stream.out)
        self.assertAlmostEqual(n / 48000, 2.0, delta=0.1)    # the whole message, x3 to the card's rate
        self.d.stop()
        self.assertFalse(self.mic.armed)                     # MIC disarmed again: the DVK armed it

    def test_own_gain_not_the_live_mic(self):
        """Mic is set for the live microphone: the DVK goes out equally strong whatever Mic is; the live Mic is back after."""
        t = np.arange(16000 * 2) / 16000
        x = 0.02 * np.sin(2 * np.pi * 440 * t) * (t % 0.5 < 0.35)      # "words" and pauses
        self.d.add((x * 32767).astype("<i2").tobytes(), 16000)
        rms = []
        for mic_db in (-8.0, 8.0):
            self.mic.set_settings({"mic_db": mic_db})
            self.stream.out.clear()
            self.d.play()
            self.assertAlmostEqual(self.mic.dvk_mic_db, -20 - 20 * np.log10(0.08 / np.sqrt(2)), delta=0.6)
            self.follow.tx_req = True
            t0 = time.monotonic()
            while self.d.playing and time.monotonic() - t0 < 5:
                time.sleep(0.02)
            self.follow.tx_req = False
            self.d.stop()
            self.assertIsNone(self.mic.dvk_mic_db)
            self.assertEqual(self.mic.cfg["mic_db"], mic_db)
            rms.append(np.sqrt(np.mean(np.concatenate(self.stream.out) ** 2)))
        self.assertAlmostEqual(20 * np.log10(rms[0] / rms[1]), 0.0, delta=0.1)

    def test_tone_is_not_sent_instead(self):
        """TONE / 2-TONE left lit: DVK sends the message, not the tone."""
        self.d.add(self.pcm, 16000)
        self.mic.tone = self.mic.two_tone = True
        self.d.play()
        self.assertFalse(self.mic.tone)
        self.assertIsNotNone(self.mic.dvk_level)
        self.d.stop()
        self.assertIsNone(self.mic.dvk_level)

    def test_stop_and_mode(self):
        self.d.add(self.pcm, 16000)
        self.follow.mode = "AM"
        with self.assertRaises(ValueError):
            self.d.play()
        self.follow.mode = "LSB"
        self.d.play()
        self.follow.tx_req = True
        time.sleep(0.4)
        self.follow.tx_req = False      # PTT released
        time.sleep(0.2)
        self.assertFalse(self.d.playing)
        self.d.stop()
        self.assertFalse(self.mic.armed)


if __name__ == "__main__":
    unittest.main()
