"""mictx.py: the LSB turn-over (a -> LSB_SHIFT_HZ - a, the other product far down), the ×3 to the card's rate, the FM
pre-emphasis, the flow of a transmission with a fake radio and a fake sound card, and rigfollow's voice map (USB / LSB
-> DIG, LSB LSB_SHIFT_HZ lower, FM -> PKT, PTT refused in other modes).

Run: python -m unittest tests.test_mictx
"""
import json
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
import rigfollow  # noqa: E402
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

SHIFT = rigfollow.LSB_SHIFT_HZ


class TestDsp(unittest.TestCase):
    def test_inverter(self):
        inv = mictx.Inverter(FS)
        y = blocks(inv.process, tone(1000, FS))[FS // 2:]
        self.assertAlmostEqual(level_db(y, SHIFT - 1000, FS), 20 * np.log10(0.3), delta=0.5)
        self.assertLess(level_db(y, SHIFT + 1000, FS), level_db(y, SHIFT - 1000, FS) - 60)      # the sum product
        self.assertLess(level_db(y, 1000, FS), level_db(y, SHIFT - 1000, FS) - 60)      # no tone left where it was

    def test_inverter_band_edges(self):
        for a in (300, 2700):
            y = blocks(mictx.Inverter(FS).process, tone(a, FS))[FS // 2:]
            self.assertAlmostEqual(level_db(y, SHIFT - a, FS), 20 * np.log10(0.3), delta=1.0)
            self.assertLess(level_db(y, SHIFT + a, FS), level_db(y, SHIFT - a, FS) - 55)

    def test_up(self):
        up = mictx.Up(FS * 3, 3000)
        y = blocks(up.process, tone(1000, FS))[FS * 3 // 2:]
        self.assertAlmostEqual(level_db(y, 1000, FS * 3), 20 * np.log10(0.3), delta=0.5)
        self.assertLess(level_db(y, FS - 1000, FS * 3), -80)                    # the first image

    def test_treble(self):
        lv = {}
        for hz in (150, 1000, 2200):
            eq = mictx.Presence(FS, 10.0)
            lv[hz] = level_db(blocks(eq.process, tone(hz, FS))[FS // 2:], hz, FS) - 20 * np.log10(0.3)
        self.assertAlmostEqual(lv[150], 0.0, delta=0.5)
        self.assertAlmostEqual(lv[2200], 10.0, delta=0.3)                   # the peak
        self.assertAlmostEqual(lv[2200] - lv[1000], 7.0, delta=1.0)        # the words over the body of the voice

    def test_preemphasis(self):
        lv = {}
        for hz in (300, 1000, 3000):
            pre = mictx.PreEmphasis(FS)
            lv[hz] = level_db(blocks(pre.process, tone(hz, FS))[FS // 2:], hz, FS) - 20 * np.log10(0.3)
        self.assertAlmostEqual(lv[1000], 0.0, delta=0.3)
        self.assertGreater(lv[3000] - lv[300], 14)


class TestVoiceLevel(unittest.TestCase):
    """AUTO LEVEL and the low cut, on "words" (a tone of 700 Hz, 0.35 s of every 0.5 s)."""

    def words(self, amp, seconds=6):
        t = np.arange(FS * seconds) / FS
        return amp * np.sin(2 * np.pi * 700 * t) * (t % 0.5 < 0.35) + 1e-5 * np.sin(2 * np.pi * 900 * t)

    def out_db(self, x, mode="USB", **cfg):
        s = mictx.build(dict(mictx.DEFAULTS, **cfg), FS, mode)
        y = blocks(lambda b: mictx.voice(s, b), x)
        return 10 * np.log10(np.mean(y[len(y) // 2:] ** 2))

    def test_low_cut(self):
        c = mictx.LowCut(FS, 200)
        at = lambda hz: level_db(blocks(c.process, tone(hz, FS))[FS // 2:], hz, FS) - 20 * np.log10(0.3)   # noqa: E731
        self.assertLess(at(100), -40)                       # the hum of the mains
        self.assertGreater(at(300), -1)

    def test_mic_gain_and_distance_do_not_matter(self):
        for mode in ("USB", "FM"):
            v = [self.out_db(self.words(a, 14), mode, mic_db=m) for a, m in ((0.05, 0.0), (0.05, -8.0), (0.05, 10.0), (0.015, 0.0))]
            self.assertLess(max(v) - min(v), 1.0, (mode, v))
            off = [self.out_db(self.words(a), mode, mic_db=0.0, auto_level=False, comp_db=0.0, clip_db=0.0, fm_comp_db=0.0)
                   for a in (0.05, 0.015)]
            self.assertGreater(off[0] - off[1], 9.0)

    def test_pause_stays_quiet(self):
        """DEXP moves with the level: what is a pause for it stays one after +20 dB of AUTO LEVEL."""
        for amp in (0.05, 0.015):
            s = mictx.build(dict(mictx.DEFAULTS, dexp_db=-50.0, dexp_depth_db=40.0), FS, "USB")
            y = blocks(lambda b: mictx.voice(s, b), self.words(amp))
            t = np.arange(len(y)) / FS
            p = y[(t > 3) & (t % 0.5 > 0.45)]
            self.assertLess(20 * np.log10(np.abs(p).max() + 1e-9), -50)

    def test_fm_ceiling(self):
        s = mictx.build(dict(mictx.DEFAULTS, fm_comp_db=20.0), FS, "FM")
        y = blocks(lambda b: mictx.voice(s, b), self.words(0.5))
        self.assertLessEqual(np.abs(y).max(), 0.9001)

    def test_up_keeps_the_peak(self):
        """The limited voice does not grow on the way to the card's rate."""
        x = mictx.PeakLimiter(FS, 0.8).process(tone(450, FS, amp=0.79) + tone(2300, FS, amp=0.3))
        y = blocks(mictx.Up(FS * 3, 3000).process, x)
        self.assertLess(np.abs(y).max(), 0.8 * 1.04)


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
        return 0.0                      # played at once: PTT off has nothing to wait for

    def splice(self):
        pass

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

    def test_fm_volume(self):
        """The card's volume is up while MIC is armed in FM, also before PTT; back in SSB and with MIC off."""
        import outvol
        f, mic = self.make("FM", 145_500_000.0)
        path, vol = os.path.join(self.dir.name, "outvol.json"), {"Realtek": -20.0}
        moves = []

        def set_db(name, db):
            vol[name] = db
            moves.append(db)
        mic.fm_volume = outvol.FmVolume(path, lambda name: {"db": vol[name]}, set_db)
        for mode, want in (("FM", 0.0), ("USB", -20.0)):
            self.vfo.mode = mode
            mic.arm(True)
            self.run_steps(f, 4)      # PTT only after the radio is read back in the mode
            self.assertEqual(vol["Realtek"], want, mode)
            f.ptt(True)
            self.run_steps(f, 2)
            mic.audio(self.pcm(), 16000)
            self.assertEqual(vol["Realtek"], want, mode)
            f.ptt(False)
            mic.release()
            self.run_steps(f, 2)
            self.assertEqual(vol["Realtek"], want, mode)
            mic.arm(False)
            self.assertEqual(vol["Realtek"], -20.0, mode)
        self.assertEqual(moves, [0.0, -20.0])
        self.vfo.mode = "FM"
        mic.arm(True)
        self.vfo.mode = "USB"               # the mode changes with MIC armed: the volume follows
        time.sleep(0.8)
        self.assertEqual(vol["Realtek"], -20.0)
        self.vfo.mode = "FM"
        time.sleep(0.8)
        self.assertEqual(vol["Realtek"], 0.0)
        mic.arm(False)
        self.assertEqual(vol["Realtek"], -20.0)

    def test_fm_voice_stays(self):
        """The volume raised for the CTCSS tone does not raise the voice: its level on the card is as without it."""
        import outvol
        rms = {}
        for start in (0.0, -20.0):
            f, mic = self.make("FM", 145_500_000.0)
            mic.vfo_cfg = lambda: {"ctcss": True, "ctcss_hz": 88.5}
            vol = {"Realtek": start}
            mic.fm_volume = outvol.FmVolume(os.path.join(self.dir.name, "v.json"), lambda name: {"db": vol[name]},
                                            lambda name, db: vol.update({name: db}))
            mic.arm(True)
            self.run_steps(f)
            f.ptt(True)
            self.run_steps(f, 2)
            for _ in range(20):
                mic.audio(self.pcm(), 16000)
            out = np.concatenate(self.streams[-1].out)[24000:]
            rms[start] = (level_db(out, 1000, 48000) + vol["Realtek"], level_db(out, 88.5, 48000) + vol["Realtek"])
            f.ptt(False)
            mic.release()
            mic.arm(False)
        self.assertAlmostEqual(rms[-20.0][0], rms[0.0][0] - 20.0, delta=0.5)     # the voice: as the volume was set
        self.assertAlmostEqual(rms[-20.0][1], rms[0.0][1], delta=1.0)            # the tone: full

    def test_fm_level_is_the_voice(self):
        """The FM slider moves the voice, also during the over, and not the CTCSS tone."""
        f, mic = self.make("FM", 145_500_000.0)
        mic.vfo_cfg = lambda: {"ctcss": True, "ctcss_hz": 88.5}
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        self.run_steps(f, 2)
        got = []
        for db in (0.0, -8.0):
            mic.set_settings({"fm_db": db, "auto_level": False, "nr": ""})
            n = len(self.streams[-1].out)
            for _ in range(30):
                mic.audio(self.pcm(), 16000)
            out = np.concatenate(self.streams[-1].out[n:])[36000:] * self.streams[-1].gain
            got.append((level_db(out, 1000, 48000), level_db(out, 88.5, 48000)))
        self.assertAlmostEqual(got[1][0], got[0][0] - 8.0, delta=0.7)
        self.assertAlmostEqual(got[1][1], got[0][1], delta=0.7)

    def test_fm_volume_other_modes(self):
        """No other mode ever gets the volume of FM: MIC armed in it, or changed to it from FM, before and during PTT."""
        import outvol
        for mode in ("USB", "LSB", "FREEDV", "CW", "AM"):
            f, mic = self.make("FM", 145_500_000.0)
            vol = {"Realtek": -20.0}
            mic.fm_volume = outvol.FmVolume(os.path.join(self.dir.name, "v.json"), lambda name: {"db": vol[name]},
                                            lambda name, db: vol.update({name: db}))
            mic.arm(True)
            self.assertEqual(vol["Realtek"], 0.0)
            self.vfo.mode = mode
            if mode in ("USB", "LSB"):          # PTT at once after the change, before the 0.3 s look
                with mic.lock:
                    mic._start(mode)
                    self.assertEqual(vol["Realtek"], -20.0, mode)
                mic.stop()
            time.sleep(0.5)
            self.assertEqual(vol["Realtek"], -20.0, mode)
            mic.arm(False)
            mic.arm(True)                       # armed in this mode from the start
            time.sleep(0.4)
            self.assertEqual(vol["Realtek"], -20.0, mode)
            mic.arm(False)
            self.assertEqual(vol["Realtek"], -20.0, mode)

    def test_voice_map(self):
        f, mic = self.make("LSB", 7_100_000.0)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])
        mic.arm(True)
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        self.assertEqual(self.radio.hz, 7_100_000 - SHIFT)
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

    def test_new_press_after_tx_ended(self):
        """The radio stopped while PTT was held (HIGH SWR): WAIT until released; the page then sends no block, only
        /api/mictx/stop, and the next press goes on the air again (seen 2026-12-17: WAIT on every press after it)."""
        f, mic = self.make("USB")
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        self.assertTrue(mic.audio(self.pcm(), 16000)["on_air"])
        f.rig.stop_tx("HIGH SWR")
        self.clock.t += mictx.STALE_S + 0.1
        self.assertFalse(mic.audio(self.pcm(), 16000)["on_air"])     # ended: WAIT while held
        f.ptt(False)
        mic.release()                                                 # the page's PTT up
        f.ptt(True)
        self.assertTrue(mic.audio(self.pcm(), 16000)["on_air"])      # a new press: on the air again

    def test_card_changed_while_armed(self):
        """A new output chosen while MIC is armed: the next block asks the page for the new rate, the voice then goes
        to the new card and the old one is closed (seen 2026-12-06: the voice kept going to Remote Audio)."""
        f, mic = self.make("USB")
        dev = {"name": "Realtek"}
        mic.device_fn = lambda: dev["name"]
        mic.card_rate = lambda d: 48000 if d == "Realtek" else 44100
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        mic.audio(self.pcm(), 16000)
        dev["name"] = "USB Audio CODEC"
        with self.assertRaises(ValueError):                           # the page still sends at the old rate
            mic.audio(self.pcm(), 16000)
        self.assertEqual(mic.status()["in_rate"], 14700)
        mic.audio(self.pcm(n=735), 14700)
        self.assertEqual([s.device for s in self.streams], ["Realtek", "USB Audio CODEC"])
        self.assertTrue(self.streams[0].closed)
        self.assertTrue(self.streams[1].out)
        f.ptt(False)

    def test_peak_limiter(self):
        """Peaks over the ceiling (the LSB inverter, seen +1.8 dB) are held under it; a signal under it passes as is."""
        lim = mictx.PeakLimiter(16000, ceiling=0.9)
        quiet = tone(1000, 800, amp=0.5)
        self.assertTrue(np.array_equal(lim.process(quiet), quiet))
        rng = np.random.default_rng(1)
        loud = np.concatenate([tone(700, 800, amp=1.3), rng.normal(0, 0.5, 800), tone(1500, 4000, amp=0.6)])
        out = np.concatenate([lim.process(loud[i:i + 800]) for i in range(0, len(loud), 800)])
        self.assertLessEqual(np.max(np.abs(out)), 0.9 + 1e-9)
        self.assertGreater(np.max(np.abs(out[:800])), 0.85)                # limited, not cut down further
        self.assertAlmostEqual(np.max(np.abs(out[-400:])), 0.6, delta=0.01)   # the gain is back (release 50 ms, 4x)

    def test_ssb_envelope(self):
        """SSB (ssbproc): the envelope of what goes to the radio never passes TONE_PEAK (= the PEP set with TONE), in
        USB and LSB; LSB turns 1 kHz into 2 kHz (shift 3 kHz); more Clip = more average power at the same PEP."""
        import ssbproc
        from scipy.signal import hilbert
        rng = np.random.default_rng(2)
        t = np.arange(FS * 2) / FS
        voice = (rng.normal(0, 0.3, len(t)) * (0.2 + np.abs(np.sin(2 * np.pi * 3 * t)))      # syllables
                 + 0.4 * np.sin(2 * np.pi * 400 * t) * (np.sin(2 * np.pi * 2 * t) > 0))
        avg = {}
        for clip in (0.0, 6.0):
            for lsb in (None, 3000):
                p = ssbproc.SsbProc(FS, 300, 2700, comp_db=10, clip_db=clip, ceiling=mictx.TONE_PEAK, lsb_shift_hz=lsb)
                y = np.concatenate([p.out(p.analytic(voice[i:i + 800])) for i in range(0, len(voice), 800)])
                env = np.abs(hilbert(y[FS // 4:]))[200:-200]
                self.assertLessEqual(np.max(env), mictx.TONE_PEAK * 1.02, (clip, lsb))
                avg[clip] = np.mean(y[FS // 4:] ** 2)
        self.assertGreater(10 * np.log10(avg[6.0] / avg[0.0]), 1.5)            # Clip adds talk power
        p = ssbproc.SsbProc(FS, 300, 2700, lsb_shift_hz=3000)
        y = p.out(0.5 * np.exp(2j * np.pi * 1000 * np.arange(4000) / FS))
        f = np.fft.rfftfreq(4000, 1 / FS)[np.argmax(np.abs(np.fft.rfft(y * np.hanning(4000))))]
        self.assertAlmostEqual(f, 2000, delta=5)

    def test_tone_ssb(self):
        """TONE in USB: a 1 kHz sine of TONE_PEAK goes to the card (the envelope the PEP is set with)."""
        f, mic = self.make("USB")
        mic.arm(True)
        self.run_steps(f)
        mic.tone = True
        f.ptt(True)
        for _ in range(10):
            mic.audio(self.pcm(), 16000)
        out = np.concatenate(self.streams[0].out)[3000:]
        self.assertAlmostEqual(np.max(np.abs(out)), mictx.TONE_PEAK, delta=0.02)
        f.ptt(False)

    def test_two_tone(self):
        """2-TONE in USB and LSB (Clip on: SsbProc's output, and Clip 0: the Inverter): two equal tones at TWO_TONE_HZ
        (LSB: SHIFT - f), the envelope's peak = TONE's PEP, no 3rd-order products of our own."""
        f1, f2 = mictx.TWO_TONE_HZ
        for mode, clip in (("USB", 3.0), ("LSB", 3.0), ("LSB", 0.0)):
            f, mic = self.make(mode)
            mic.set_settings(dict(mic.cfg, clip_db=clip))
            mic.arm(True)
            self.run_steps(f)
            mic.tone, mic.two_tone = True, True
            f.ptt(True)
            for _ in range(40):
                mic.audio(self.pcm(), 16000)
            out = np.concatenate(self.streams[-1].out)[48000 // 2:]
            # the card's audio is real: a product at -500 Hz (2 f1 - f2) is heard at 500 Hz
            at = (lambda hz: abs(SHIFT - hz)) if mode == "LSB" else (lambda hz: abs(hz))
            a, b = level_db(out, at(f1), 48000), level_db(out, at(f2), 48000)
            self.assertAlmostEqual(a, b, delta=0.5, msg=f"{mode} clip {clip}")
            self.assertAlmostEqual(a, 20 * np.log10(mictx.TONE_PEAK / 2), delta=1.0, msg=f"{mode} clip {clip}")
            self.assertLess(np.max(np.abs(out)), mictx.TONE_PEAK + 0.03)
            for imd in (2 * f1 - f2, 2 * f2 - f1):              # -500 / 3100 Hz: 3rd order, 1200 Hz out of each tone
                self.assertLess(level_db(out, at(imd), 48000), a - 50, msg=f"{mode} clip {clip} IMD {imd}")
            self.assertTrue(mic.status()["two"])
            f.ptt(False)

    def test_dexp(self):
        """DEXP: a pause (room noise under the threshold) after speech goes down by the depth, in SSB and FM; depth 0
        leaves it; noise over the threshold is not touched."""
        rng = np.random.default_rng(5)
        voice = tone(400, FS, amp=0.3) + tone(1100, FS, amp=0.2)          # 1 s of a loud "voice"
        noise = rng.normal(0, 10 ** (-72 / 20), 3 * FS)                   # 3 s of room noise at -72 dBFS RMS
        # FM's MicChain: its power envelope falls ~1.4 dB per 50 ms block, the gate closes ~1.3 s after loud speech
        # (its 1 ms peaks ~ -62 dBFS: under the -50 dBFS threshold, over a -80 one)
        x = np.concatenate([voice, noise])
        for mode in ("USB", "FM"):
            out = {}
            for depth in (0.0, 20.0, 40.0):
                c = dict(mictx.DEFAULTS, dexp_db=-50.0, dexp_depth_db=depth)
                s = mictx.build(c, FS, mode)
                y = blocks(lambda b: mictx.voice(s, b), x)
                tail = y[int(3.0 * FS):]                                  # 2 s into the pause: the gate is closed
                out[depth] = 20 * np.log10(np.sqrt(np.mean(tail ** 2)) + 1e-12)
            self.assertAlmostEqual(out[0] - out[20], 20, delta=1.5, msg=f"{mode} {out}")
            self.assertAlmostEqual(out[0] - out[40], 40, delta=2.0, msg=f"{mode} {out}")
            # the noise over the threshold stays (FM's detector is the RMS, -72 dBFS; SSB's the 1 ms peak, ~ -62)
            c = dict(mictx.DEFAULTS, dexp_db=-80.0, dexp_depth_db=40.0)
            s = mictx.build(c, FS, mode)
            y = blocks(lambda b: mictx.voice(s, b), x)[int(3.0 * FS):]
            self.assertAlmostEqual(20 * np.log10(np.sqrt(np.mean(y ** 2)) + 1e-12), out[0], delta=1.5, msg=mode)

    def test_not_a_card(self):
        import ft8qso
        import txaudio
        for n in ("Remote Audio", "Primary Sound Driver", "Microsoft Sound Mapper - Output"):
            self.assertFalse(txaudio.is_card(n))
            with self.assertRaises(ValueError):
                ft8qso.clean({"device": n}, ft8qso.DEFAULTS)
        self.assertTrue(txaudio.is_card("Realtek HD Audio 2nd output (Realtek(R) Audio)"))
        self.assertEqual(ft8qso.clean({"device": ""}, ft8qso.DEFAULTS)["device"], "")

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
        self.run_steps(f, 4)      # PTT only after the radio is read back in the mode
        self.assertEqual(self.radio.mode, rig897.MODES["PKT"])
        n = len(self.streams[0].out)
        f.ptt(True)
        time.sleep(0.12)
        self.assertEqual(len(self.streams[0].out), n)                 # FM: the bare carrier
        f.ptt(False)
        mic.tune(False)
        self.assertFalse(mic.armed or mic.tuning)
        self.assertTrue(self.streams[0].closed)

    def test_tune_sets_drive_switch(self):
        """TUNE SETS DRIVE off: no search with the TUNE key; that of a search before is not shown again."""
        import txauto
        import txdrive
        f, mic = self.make("USB")
        with tempfile.TemporaryDirectory() as d:
            drive = txdrive.Drive(os.path.join(d, "d.json"), f, [])
            mic.auto = txauto.AlcTune(f, drive)
            for on in (True, False):
                f.cfg = dict(f.cfg, tune_drive=on)
                mic.tune(True)
                self.assertIs(mic.auto.busy(), on)
                self.assertEqual(mic.auto.state["state"], "wait" if on else "")
                mic.auto.state = dict(mic.auto.state, state="done")
                mic.tune(False)
                self.assertEqual(mic.auto.state["state"], "")

    def satellite(self, mode, inverting=True):
        """MIC TX's fake station on a linear satellite: downlink 435.850 in `mode`, uplink 145.900."""
        f, mic = self.make(mode, 435_850_000.0)
        f.get_uplink = lambda: (145_900_000, inverting)
        return f, mic

    def sent_tone(self, mic, hz=1000):
        """The voice (a tone of hz) through MIC TX: (level at hz, level at SHIFT - hz) of what goes to the card."""
        x = tone(hz, 16000, amp=0.3)
        for i in range(0, len(x), 800):
            pcm = (x[i:i + 800] * 32767 / mictx.HEADROOM).astype("<i2").tobytes()
            self.assertTrue(mic.audio(pcm, 16000)["on_air"])
        out = np.concatenate(self.streams[-1].out)
        out = out[len(out) // 2:]
        return level_db(out, hz, 48000), level_db(out, SHIFT - hz, 48000)

    def test_inverting_satellite_voice(self):
        """VFO in USB on an inverting transponder: the uplink is LSB = the radio in DIG SHIFT lower AND the voice turned
        over, also when the correction ends or the VFO's mode changes during the transmission; then USB again."""
        f, mic = self.satellite("USB")
        mic.arm(True)
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 435_850_000)
        f.ptt(True)
        self.assertEqual((self.radio.hz, self.radio.mode), (145_900_000 - SHIFT, rig897.MODES["DIG"]))
        self.assertEqual(f.air_mode(), "LSB")
        f.get_uplink = lambda: None
        straight, turned = self.sent_tone(mic)
        self.assertEqual(mic.session["mode"], "LSB")              # TX MON turns it back by this
        self.assertGreater(turned, straight + 30)
        f.ptt(False)
        mic.release()
        self.assertEqual(f.air_mode(), "USB")
        self.run_steps(f)
        self.assertEqual((self.radio.hz, self.radio.mode), (435_850_000, rig897.MODES["DIG"]))

    def test_satellite_voice_other_cases(self):
        """VFO in LSB, inverting: the uplink is USB, not shifted, not turned over. VFO in USB, not inverting: USB."""
        for mode, inverting in (("LSB", True), ("USB", False)):
            f, mic = self.satellite(mode, inverting)
            mic.arm(True)
            self.run_steps(f)
            f.ptt(True)
            self.assertEqual((self.radio.hz, self.radio.mode), (145_900_000, rig897.MODES["DIG"]))
            straight, turned = self.sent_tone(mic)
            self.assertGreater(straight, turned + 30)
            f.ptt(False)
            mic.arm(False)
            f.close()

    def test_inverting_satellite_tune(self):
        """TUNE on an inverting transponder: the 1 kHz tone is turned over too."""
        f, mic = self.satellite("USB")
        mic.tune(True)
        self.run_steps(f)
        f.ptt(True)
        end = time.time() + 5
        while sum(len(b) for b in self.streams[0].out) < 24000 and time.time() < end:
            time.sleep(0.02)
        mic.tune(False)
        f.ptt(False)
        out = np.concatenate(self.streams[0].out)
        out = out[len(out) // 2:]
        self.assertGreater(level_db(out, SHIFT - 1000, 48000), level_db(out, 1000, 48000) + 30)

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
        self.run_steps(f, 4)      # PTT only after the radio is read back in the mode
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
        self.assertGreater(level_db(out, SHIFT - 800, 48000), level_db(out, 800, 48000) + 50)          # the card: turned over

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

    def test_level_learnt_is_kept(self):
        """AUTO LEVEL per microphone: kept over the overs, in the file, and right after a change of Mic."""
        f, mic = self.make("USB")
        mic.mic_name = "Mic 1"
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        for _ in range(80):
            mic.audio(self.pcm(), 16000)
        mic.stop()
        g = mic.vlevels["Mic 1"].gain
        self.assertLess(g, -3)                                          # 0.3 of a sine is louder than -20 LUFS
        self.assertAlmostEqual(mic.level_saved["Mic 1"], g, delta=0.5)
        self.assertAlmostEqual(mic.last["auto_db"], g, delta=0.1)
        mic.set_settings({"mic_db": 6.0})
        self.assertAlmostEqual(mic._voice_level().gain, g - 6, delta=0.01)
        again = mictx.MicTx(self.cfgpath, f, lambda: "Realtek", stream_factory=None, card_rate=lambda d: 48000)
        again.mic_name, again.rate_in = "Mic 1", 16000
        self.assertAlmostEqual(again._voice_level().gain, g - 6, delta=0.5)

    def test_drive_and_a_level_moved_on_the_air(self):
        f, mic = self.make("USB")
        drive = [-6.0]
        mic.drive_fn = lambda: drive[0]
        mic.set_settings({"ssb_db": -2.0, "fm_db": -1.0, "fdv_level_db": -9.0})
        self.assertEqual([mic._level_db(m) for m in ("USB", "FREEDV", "FM")], [-8.0, -15.0, -1.0])
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        mic.audio(self.pcm(), 16000)
        s = mic.session
        self.assertAlmostEqual(20 * np.log10(self.streams[0].gain), -8.0, delta=0.01)
        mic.set_settings({"ssb_db": -4.0})
        self.assertIs(mic.session, s)                                   # the same chain, no gap
        self.assertAlmostEqual(20 * np.log10(self.streams[0].gain), -10.0, delta=0.01)
        mic.set_settings({"comp_db": 3.0})
        self.assertIsNone(mic.session)

    def test_tune_two_tones(self):
        """TUNE with the 2-TONE key lit sends the two tones; ATUNE (steady) always the carrier."""
        for steady in (False, True):
            f, mic = self.make("USB")
            mic.tone = mic.two_tone = True
            mic.tune(True, steady=steady)
            self.run_steps(f)
            f.ptt(True)
            end = time.time() + 5
            while sum(len(b) for b in self.streams[0].out) < 24000 and time.time() < end:
                time.sleep(0.02)
            mic.tune(False)
            f.ptt(False)
            out = np.concatenate(self.streams[0].out)[:24000]
            one, two = level_db(out, 1000, 48000), level_db(out, mictx.TWO_TONE_HZ[0], 48000)
            self.assertEqual(two > one + 20, not steady)
            self.assertAlmostEqual(np.abs(out).max(), mictx.TONE_PEAK, delta=0.02)
            f.close()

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

    def test_freedv_level_of_an_older_file(self):
        """Until 1.6beta3 FREEDV was saved against SSB (fdv_db): the same level to the radio after the update."""
        self.make()
        for old, want in (({"ssb_db": 0.0, "fdv_db": -9.0}, -9.0), ({"ssb_db": -6.0, "fdv_db": -9.0}, -15.0),
                          ({"ssb_db": -40.0, "fdv_db": -20.0}, -40.0), ({"ssb_db": 0.0}, -25.0),
                          ({"ssb_db": -6.0, "fdv_db": -9.0, "fdv_level_db": -8.0}, -8.0)):
            with open(self.cfgpath, "w", encoding="utf-8") as fh:
                json.dump(old, fh)
            self.assertEqual(mictx.load(self.cfgpath)["fdv_level_db"], want, old)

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
