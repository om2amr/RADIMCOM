"""mictx.py: the LSB turn-over (a -> 3000 - a, the other product far down), the ×3 to the card's rate, the FM
pre-emphasis, the flow of a transmission with a fake radio and a fake sound card, and rigfollow's voice map (USB / LSB
-> DIG, LSB 3 kHz lower, FM -> PKT, PTT refused in other modes).

Run: python -m unittest tests.test_mictx
"""
import os
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mictx  # noqa: E402
import rig897  # noqa: E402
from test_rigfollow import Base  # noqa: E402

FS = 16000


def tone(hz, n, fs=FS, amp=0.3):
    return amp * np.sin(2 * np.pi * hz * np.arange(n) / fs)


def level_db(x, hz, fs):
    """Level of the tone hz in x (dB of its amplitude), from a windowed FFT."""
    win = np.hanning(len(x))
    mag = np.abs(np.fft.rfft(x * win)) * 2 / win.sum()
    i = int(round(hz * len(x) / fs))
    return 20 * np.log10(mag[max(i - 2, 0):i + 3].max() + 1e-12)


def blocks(proc, x, n=800):
    return np.concatenate([proc(x[i:i + n]) for i in range(0, len(x), n)])


class TestDsp(unittest.TestCase):
    def test_inverter(self):
        inv = mictx.Inverter(FS)
        y = blocks(inv.process, tone(1000, FS))[FS // 2:]
        self.assertAlmostEqual(level_db(y, 2000, FS), 20 * np.log10(0.3), delta=0.5)
        self.assertLess(level_db(y, 4000, FS), level_db(y, 2000, FS) - 60)      # the sum product
        self.assertLess(level_db(y, 1000, FS), level_db(y, 2000, FS) - 60)      # no tone left where it was

    def test_inverter_band_edges(self):
        for a in (300, 2700):
            y = blocks(mictx.Inverter(FS).process, tone(a, FS))[FS // 2:]
            self.assertAlmostEqual(level_db(y, 3000 - a, FS), 20 * np.log10(0.3), delta=1.0)
            self.assertLess(level_db(y, 3000 + a, FS), level_db(y, 3000 - a, FS) - 55)

    def test_up(self):
        up = mictx.Up(FS * 3, 3000)
        y = blocks(up.process, tone(1000, FS))[FS * 3 // 2:]
        self.assertAlmostEqual(level_db(y, 1000, FS * 3), 20 * np.log10(0.3), delta=0.5)
        self.assertLess(level_db(y, FS - 1000, FS * 3), -80)                    # the first image

    def test_treble(self):
        lv = {}
        for hz in (150, 2500):
            eq = mictx.PreEmphasis(FS, mictx.TREBLE_F1, mictx.TREBLE_F1 * 10 ** (6 / 20), norm_hz=100.0)
            lv[hz] = level_db(blocks(eq.process, tone(hz, FS))[FS // 2:], hz, FS) - 20 * np.log10(0.3)
        self.assertAlmostEqual(lv[150], 0.0, delta=0.5)
        self.assertGreater(lv[2500], 4.0)

    def test_preemphasis(self):
        lv = {}
        for hz in (300, 1000, 3000):
            pre = mictx.PreEmphasis(FS)
            lv[hz] = level_db(blocks(pre.process, tone(hz, FS))[FS // 2:], hz, FS) - 20 * np.log10(0.3)
        self.assertAlmostEqual(lv[1000], 0.0, delta=0.3)
        self.assertGreater(lv[3000] - lv[300], 14)


class TestSubTone(unittest.TestCase):
    """The CTCSS tone and DCS code generated for TX are recognised by RADIMCOM's own tone squelch (tonesq.py) under
    voice, and a wrong tone / code / polarity is not."""

    def decode(self, sub, **want):
        import tonesq
        tsq = tonesq.ToneSquelch()
        rng = np.random.default_rng(1)
        hits = []
        for i in range(60):                                             # 3 s in 50 ms blocks
            v = 0.5 * np.sin(2 * np.pi * 1000 * (i * 800 + np.arange(800)) / FS) + 0.02 * rng.standard_normal(800)
            hits.append(tsq.process(v + sub.make(800), FS, **want))
        return any(hits[-20:])

    def test_ctcss(self):
        self.assertTrue(self.decode(mictx.SubTone(FS, ctcss_hz=88.5), ctcss_hz=88.5))
        self.assertFalse(self.decode(mictx.SubTone(FS, ctcss_hz=88.5), ctcss_hz=100.0))

    def test_dcs(self):
        self.assertTrue(self.decode(mictx.SubTone(FS, dcs_code="023N", invert=False), dcs_code="023N"))
        self.assertFalse(self.decode(mictx.SubTone(FS, dcs_code="023N", invert=False), dcs_code="023I"))
        self.assertFalse(self.decode(mictx.SubTone(FS, dcs_code="754N", invert=False), dcs_code="023N"))
        # for the air: the card + the radio turn it over again (measured 2026-12-05)
        self.assertTrue(self.decode(mictx.SubTone(FS, dcs_code="023N"), dcs_code="023I"))

    def test_from_vfo(self):
        self.assertIsNone(mictx.sub_tone(FS, {"ctcss": False, "dcs": False}))
        self.assertEqual(mictx.sub_tone(FS, {"ctcss": True, "ctcss_hz": 77.0}).label, "CTCSS 77.0")
        self.assertEqual(mictx.sub_tone(FS, {"dcs": True, "dcs_code": "131I"}).label, "DCS 131I")


class FakeStream:
    def __init__(self, device, gain_db):
        self.device, self.gain_db, self.out, self.closed = device, gain_db, [], False
        self.gain, self.underruns = 1.0, 0

    def write(self, x):
        self.out.append(np.asarray(x))

    def buffered_s(self):
        return 0.1

    def close(self):
        self.closed = True


class TestFlow(Base):
    def make(self, mode="USB", hz=14_200_000.0):
        self.vfo.hz, self.vfo.mode = hz, mode
        f = self.follower(ptt="cat")
        self.streams = []

        def factory(dev, gain):
            self.streams.append(FakeStream(dev, gain))
            return self.streams[-1]
        self.cfgpath = os.path.join(self.dir.name, "mictx.json")
        mic = mictx.MicTx(self.cfgpath, f, lambda: "Realtek", stream_factory=factory, card_rate=lambda d: 48000,
                          clock=self.clock)
        return f, mic

    def pcm(self, hz=1000, n=800):
        return (tone(hz, n, amp=0.3) * 32767 / mictx.HEADROOM).astype("<i2").tobytes()

    def test_voice_map(self):
        f, mic = self.make("LSB", 7_100_000.0)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])
        mic.arm(True)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        self.assertEqual(self.radio.hz, 7_097_000)
        self.vfo.mode = "FM"
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["PKT"])
        self.assertEqual(self.radio.hz, 7_100_000)
        mic.arm(False)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["FM"])

    def test_refused_in_am(self):
        f, mic = self.make("AM")
        mic.arm(True)
        self.run_steps(f)
        self.assertIn("USB, LSB or FM", f.why_no_tx())

    def test_transmission(self):
        f, mic = self.make("USB")
        mic.arm(True)
        self.assertEqual(mic.rate_in, 16000)
        self.run_steps(f)
        self.assertFalse(mic.audio(self.pcm(), 16000)["on_air"])     # PTT not held: nothing goes out
        self.assertEqual(len(self.streams), 1)                        # the card is open from arming (silence)
        self.assertEqual(self.streams[0].out, [])
        f.ptt(True)
        for _ in range(10):
            m = mic.audio(self.pcm(), 16000)
        self.assertTrue(m["on_air"])
        peak_bin = int(np.argmax(m["spec"]))
        self.assertAlmostEqual(peak_bin * m["bin_hz"], 1000, delta=m["bin_hz"])
        out = np.concatenate(self.streams[0].out)
        self.assertEqual(len(out), 10 * 800 * 3)
        self.assertAlmostEqual(level_db(out[len(out) // 2:], 1000, 48000), m["peak_db"], delta=3)
        f.ptt(False)
        self.assertFalse(mic.audio(self.pcm(), 16000)["on_air"])
        self.assertFalse(self.streams[0].closed)                      # stays open (silence) while armed
        self.assertEqual(mic.last["blocks"], 10)                      # the last transmission, kept for checking
        self.assertAlmostEqual(mic.last["in_peak_db"], 20 * np.log10(0.3), delta=0.2)
        self.assertTrue(os.path.exists(os.path.join(self.dir.name, "mictx_last.wav")))
        mic.arm(False)
        self.assertTrue(self.streams[0].closed)                       # closed with MIC off
        self.assertEqual(len(self.streams), 1)                        # one stream for the whole armed time

    def test_tune(self):
        """TUNE arms MIC itself (the radio to DIG / PKT), sends a steady 1 kHz in USB, only the carrier in FM, and
        disarms again; the microphone is not sent meanwhile."""
        import time
        f, mic = self.make("USB")
        mic.tune(True)
        self.assertTrue(mic.armed and mic.status()["tune"])
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        f.ptt(True)
        time.sleep(0.15)
        self.assertFalse(mic.audio(self.pcm(300), 16000)["on_air"])   # the microphone goes nowhere
        out = np.concatenate(self.streams[0].out)
        self.assertGreater(len(out), 3000)
        self.assertAlmostEqual(level_db(out, 1000, 48000), 20 * np.log10(mictx.TONE_PEAK), delta=1.5)
        f.ptt(False)
        self.vfo.mode = "FM"
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["PKT"])
        n = len(self.streams[0].out)
        f.ptt(True)
        time.sleep(0.12)
        self.assertEqual(len(self.streams[0].out), n)                 # FM: the bare carrier
        f.ptt(False)
        mic.tune(False)
        self.assertFalse(mic.armed or mic.tuning)
        self.assertTrue(self.streams[0].closed)

    def test_listen(self):
        """TEST with listening: "mon" = the voice as a receiver in the chosen mode hears it (LSB: turned over and
        back, so the tone is where it was)."""
        f, mic = self.make("USB")
        mic.set_test(True)
        for mode in ("USB", "LSB", "FM"):
            mon = []
            for _ in range(20):
                m = mic.audio(self.pcm(800), 16000, test=True, mode=mode, listen=True)
                mon.append(np.frombuffer(__import__("base64").b64decode(m["mon"]), "<i2") / 32768)
            self.assertEqual(m["mode"], mode)
            x = np.concatenate(mon)[-8000:]
            self.assertGreater(level_db(x, 800, FS), level_db(x, 2200, FS) + 40, mode)
        self.assertNotIn("mon", mic.audio(self.pcm(800), 16000, test=True))
        self.assertEqual(self.streams, [])

    def test_tone(self):
        """TONE: a steady 1 kHz at the voice's peak instead of the microphone; off with disarming."""
        f, mic = self.make("USB")
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        mic.tone = True
        for _ in range(10):
            m = mic.audio(self.pcm(300), 16000)
        self.assertAlmostEqual(int(np.argmax(m["spec"])) * m["bin_hz"], 1000, delta=m["bin_hz"])
        self.assertAlmostEqual(m["peak_db"], 20 * np.log10(mictx.TONE_PEAK), delta=0.2)
        out = np.concatenate(self.streams[0].out)[-24000:]
        self.assertLess(level_db(out, 2000, 48000), level_db(out, 1000, 48000) - 60)   # clean, continuous phase
        mic.arm(False)
        self.assertFalse(mic.tone)

    def test_fm_sends_tsq_tone(self):
        """FM with TSQ-C on: 88.5 Hz goes to the card under the voice; USB never carries it."""
        f, mic = self.make("FM", 145_500_000.0)
        vcfg = {"ctcss": True, "ctcss_hz": 88.5}
        mic.vfo_cfg = lambda: vcfg
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        for _ in range(20):
            m = mic.audio(self.pcm(1000), 16000)
        self.assertEqual(m["sub"], "CTCSS 88.5")
        out = np.concatenate(self.streams[0].out)[-48000:]
        self.assertAlmostEqual(level_db(out, 88.5, 48000), 20 * np.log10(mictx.SUB_LEVEL), delta=2.0)  # 88.5 Hz between bins
        f.ptt(False)
        mic.audio(self.pcm(), 16000)
        self.vfo.mode = "USB"
        self.run_steps(f)
        f.ptt(True)
        m = mic.audio(self.pcm(), 16000)
        self.assertNotIn("sub", m)

    def test_lsb_turned_over(self):
        f, mic = self.make("LSB")
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        for _ in range(20):
            m = mic.audio(self.pcm(800), 16000)
        self.assertAlmostEqual(int(np.argmax(m["spec"])) * m["bin_hz"], 800, delta=m["bin_hz"])  # the meter: as spoken
        out = np.concatenate(self.streams[0].out)[-24000:]
        self.assertGreater(level_db(out, 2200, 48000), level_db(out, 800, 48000) + 50)          # the card: turned over

    def test_test_mode(self):
        """TEST: measured without arming, PTT or the card; the radio keeps its own mode."""
        f, mic = self.make("LSB")
        self.run_steps(f)
        mic.set_test(True)
        self.assertEqual(mic.rate_in, 16000)
        for _ in range(10):
            m = mic.audio(self.pcm(800), 16000, test=True)
        self.assertTrue(m["test"])
        self.assertFalse(m["on_air"])
        self.assertEqual(m["mode"], "LSB")
        self.assertAlmostEqual(m["in_db"], 20 * np.log10(0.3), delta=0.3)
        self.assertAlmostEqual(int(np.argmax(m["spec"])) * m["bin_hz"], 800, delta=m["bin_hz"])
        self.assertEqual(self.streams, [])
        self.assertFalse(f.voice)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])
        mic.set_settings({"mic_db": -10})
        self.assertIsNone(mic.test)                                   # rebuilt with the new gain
        m2 = mic.audio(self.pcm(800), 16000, test=True)
        self.assertEqual(m2["in_db"], m["in_db"])                      # IN is the microphone itself, before the gain

    def test_wrong_rate_and_settings(self):
        f, mic = self.make()
        mic.arm(True)
        with self.assertRaises(ValueError):
            mic.audio(self.pcm(), 44100)
        with self.assertRaises(ValueError):
            mic.set_settings({"low_hz": 900, "high_hz": 2000})
        mic.set_settings({"ssb_db": -6, "preemph": True})
        self.assertEqual(mictx.load(self.cfgpath)["ssb_db"], -6.0)
        self.assertTrue(mictx.load(self.cfgpath)["preemph"])

    def test_cost(self):
        """Time of one 50 ms block (16 kHz, LSB: the whole chain) — printed, for the changelog."""
        f, mic = self.make("LSB")
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        pcm = self.pcm(1000)
        t = time.perf_counter()
        for _ in range(200):
            mic.audio(pcm, 16000)
        ms = (time.perf_counter() - t) / 200 * 1000
        print(f"\nMIC TX block of 50 ms: {ms:.2f} ms = {ms / 50 * 100:.1f} % of one core")
        self.assertLess(ms, 10)


if __name__ == "__main__":
    unittest.main()
