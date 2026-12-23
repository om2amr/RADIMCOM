"""MULTIWATCH (multiwatch.py): added demodulators hear their own signal, in their own place of the stereo field."""

import os
import sys
import types
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import multiwatch  # noqa: E402
import sdr  # noqa: E402

FS = 1_536_000.0
S = sdr.READ_SAMPLES
CENTER = 145_000_000.0


class FakeRx:
    def __init__(self, mode, bw):
        self.cfg = {"center_hz": CENTER, "tune_hz": CENTER + 100_000, "mode": mode, "bandwidth": {mode: bw},
                    "squelch": {}}
        self.fs = FS
        self.dec_cutoff = min(10000.0, FS / sdr.DECIM / 3)
        self.scan = types.SimpleNamespace(on=False)
        self.out_of_band = False

    def squelch_level(self, mode):
        return sdr.SQUELCH_OFF


def fm_block(i, carriers, rng):
    t = (np.arange(S) + i * S) / FS
    x = np.zeros(S, np.complex128)
    for off, tone in carriers:
        x += 0.1 * np.exp(1j * (2 * np.pi * off * t + 2500 / tone * np.sin(2 * np.pi * tone * t)))
    x += 0.003 * (rng.standard_normal(S) + 1j * rng.standard_normal(S))
    return x.astype(np.complex64)


def peak_hz(a, rate):
    sp = np.abs(np.fft.rfft(a * np.hanning(len(a))))
    sp[:5] = 0
    return np.argmax(sp) * rate / len(a)


class MultiWatchTest(unittest.TestCase):
    def test_two_demods_left_and_right(self):
        rx = FakeRx("FM", 12500)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": CENTER - 200_000})
        mw.apply({"mw_click": CENTER + 300_000})
        rng = np.random.default_rng(1)
        silent = np.zeros(S // sdr.DECIM, np.float32)
        out = np.concatenate([mw.process(fm_block(i, [(-200_000, 700.0), (300_000, 1500.0)], rng), silent,
                                         "FM", 12500, 0.0, False) for i in range(6)][2:])
        rate = FS / sdr.DECIM
        self.assertAlmostEqual(peak_hz(out[:, 0], rate), 700, delta=15)
        self.assertAlmostEqual(peak_hz(out[:, 1], rate), 1500, delta=15)
        self.assertAlmostEqual(mw.pans["main"], multiwatch.PAN * 100_000 / (FS / 2), places=6)   # where it is shown

    def test_pan_follows_the_shown_section(self):
        rx = FakeRx("USB", 2700)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": CENTER - 200_000})
        mw.apply({"mw_click": CENTER + 110_000})
        rx.cfg["zoom"] = 8                                   # 192 kHz shown, from CENTER + 4 kHz to CENTER + 196 kHz
        rx.view_start, rx.view_key = (FS / 2 + 4_000) / (FS / sdr.WF_FFT), (8, CENTER)
        silent = np.zeros(S // sdr.DECIM, np.float32)
        rng = np.random.default_rng(3)
        mw.process(fm_block(0, [], rng), silent, "USB", 2700, 0.0, False)
        P = multiwatch.PAN
        self.assertAlmostEqual(mw.pans["main"], 0.0, places=2)          # in the middle of the section
        self.assertAlmostEqual(mw.pans[CENTER + 110_000], P * 10 / 96, places=2)
        self.assertEqual(mw.pans[CENTER - 200_000], -P)                 # outside it: at the edge

    def test_click_mute_solo_remove_limit(self):
        rx = FakeRx("USB", 2700)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": rx.cfg["tune_hz"]})          # on the first demodulator: refused
        self.assertEqual(rx.cfg["mw"]["ch"], [])
        mw.apply({"mw_click": CENTER})
        self.assertTrue(rx.cfg["mw"]["on"])
        mw.apply({"mw_mute": CENTER + 300})
        self.assertTrue(rx.cfg["mw"]["ch"][0]["mute"])
        mw.apply({"mw_solo": CENTER - 200})
        self.assertEqual(rx.cfg["mw"]["solo"], CENTER)
        mw.apply({"mw_click": CENTER + 500})               # near: removed, the solo with it
        self.assertEqual(rx.cfg["mw"]["ch"], [])
        self.assertIsNone(rx.cfg["mw"]["solo"])
        for k in range(multiwatch.MAX + 3):
            mw.apply({"mw_click": CENTER - 500_000 + k * 20_000})
        self.assertEqual(len(rx.cfg["mw"]["ch"]), multiwatch.MAX)

    def test_add_memories(self):
        rx = FakeRx("USB", 2700)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": CENTER - 100_000})
        mw.apply({"mw_on": False})
        mw.apply({"mw_add": [rx.cfg["tune_hz"], CENTER - 100_200, CENTER + 50_000, CENTER + 50_100]})
        m = rx.cfg["mw"]
        self.assertTrue(m["on"])                            # first demodulator, an existing one, a twin: skipped
        self.assertEqual([d["hz"] for d in m["ch"]], [CENTER - 100_000, CENTER + 50_000])
        self.assertEqual(len({d["id"] for d in m["ch"]}), 2)
        mw.apply({"mw_add": [CENTER - 600_000 + k * 20_000 for k in range(multiwatch.MAX + 3)]})
        self.assertEqual(len(m["ch"]), multiwatch.MAX)
        self.assertEqual(multiwatch.parse({"mw_add": ["145000000"]}), {"mw_add": [145e6]})

    def test_audio_processing_as_the_first_one(self):
        """BPF, NF … of the VFO act on an added demodulator: it sounds as the first one's Channel on the same signal."""
        rng = np.random.default_rng(3)
        silent = np.zeros(S // sdr.DECIM, np.float32)

        def tones(**keys):
            rx = FakeRx("USB", 2700)
            rx.cfg.update(keys)
            mw = multiwatch.MultiWatch(rx)
            mw.apply({"mw_click": CENTER - 200_000})
            out = []
            for i in range(30):
                t = (np.arange(S) + i * S) / FS
                x = sum(0.05 * np.exp(2j * np.pi * (-200_000 + f) * t) for f in (600.0, 2000.0))
                x = x + 0.001 * (rng.standard_normal(S) + 1j * rng.standard_normal(S))
                out.append(mw.process(x.astype(np.complex64), silent, "USB", 2700, 0.0, False))
            a = np.concatenate(out[15:]).mean(axis=1)
            sp = np.abs(np.fft.rfft(a * np.hanning(len(a))))
            return [20 * np.log10(sp[int(round(f * len(a) * sdr.DECIM / FS)) + np.arange(-3, 4)].max() + 1e-9)
                    for f in (600.0, 2000.0)]

        low, high = tones()
        self.assertAlmostEqual(low, high, delta=2)
        low, high = tones(lpf=True, lpf_hz=1000.0)
        self.assertGreater(low - high, 40)
        low, high = tones(hpf=True, hpf_hz=1200.0)
        self.assertGreater(high - low, 25)
        plain, notched = tones(), tones(notch=True, audio_agc=False)
        off = tones(audio_agc=False)
        self.assertGreater(off[0] - notched[0], 10)             # NF takes the steady tones out
        self.assertGreater(plain[0], notched[0])

    def test_overload_guard(self):
        rx = FakeRx("USB", 2700)
        mw = multiwatch.MultiWatch(rx)
        mw.demods = [None] * 10
        on, off = ((True, False, False, False), "USB", 2700.0, 10), ((False,) * 4, "USB", 2700.0, 10)
        for load in (0.9, 0.9, 0.9, 0.2, 0.9):             # the first block after a change does not count
            mw._shed(on, load)
        self.assertEqual(mw.full, multiwatch.MAX)
        mw._shed(on, 1.0)
        self.assertEqual(mw.full, 5)
        mw._shed(off, 0.9)                                      # keys changed: all again
        for _ in range(5):
            mw._shed(off, 0.9)
        self.assertEqual(mw.full, multiwatch.MAX)               # nothing costly on: nothing to take away

    def test_numbers_stay(self):
        """Adding, moving or removing one leaves the numbers of the others; a new one takes the lowest free number."""
        rx = FakeRx("FM", 12500)
        mw = multiwatch.MultiWatch(rx)
        ids = lambda: {d["hz"] - CENTER: d["id"] for d in rx.cfg["mw"]["ch"]}
        for off in (-100_000, 200_000, 300_000, -300_000):      # the last one below all others
            mw.apply({"mw_click": CENTER + off})
        self.assertEqual(ids(), {-100_000: 1, 200_000: 2, 300_000: 3, -300_000: 4})
        mw.apply({"mw_move": {"id": 1, "hz": CENTER + 400_000}})
        mw.apply({"mw_click": CENTER + 200_000})
        self.assertEqual(ids(), {400_000: 1, 300_000: 3, -300_000: 4})
        mw.apply({"mw_click": CENTER - 200_000})
        self.assertEqual([d["id"] for d in mw.info()["ch"]], [1, 2, 3, 4])
        self.assertEqual(ids()[-200_000], 2)
        rx.cfg["mw"]["ch"] = [{"hz": CENTER + 1e5, "mute": False, "id": 9}, {"hz": CENTER + 2e5, "mute": False, "id": 4}]
        multiwatch.MultiWatch(rx)                               # an older list with gaps: closed at the start
        self.assertEqual(ids(), {200_000: 1, 100_000: 2})

    def test_move_keeps_the_demodulator(self):
        rx = FakeRx("FM", 12500)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": CENTER - 200_000})
        mw.apply({"mw_solo": CENTER - 200_000})
        silent = np.zeros(S // sdr.DECIM, np.float32)
        rng = np.random.default_rng(2)
        mw.process(fm_block(0, [(-200_000, 700.0)], rng), silent, "FM", 12500, 0.0, False)
        d0 = mw.demods[0]
        ident = rx.cfg["mw"]["ch"][0]["id"]
        mw.apply({"mw_move": {"id": ident, "hz": CENTER + 250_000}})
        out = np.concatenate([mw.process(fm_block(i, [(250_000, 1200.0)], rng), silent, "FM", 12500, 0.0, False)
                              for i in range(1, 6)][2:])
        self.assertIs(mw.demods[0], d0)                     # the same Channel: AGC and squelch go on
        self.assertEqual(rx.cfg["mw"]["solo"], CENTER + 250_000)
        self.assertAlmostEqual(peak_hz(out.mean(axis=1), FS / sdr.DECIM), 1200, delta=15)

    def test_holds_only_with_a_demodulator(self):
        """The MW key alone, without a demodulator, must not hold the dongle against a SpyServer client (app.spy_hold)."""
        mw = multiwatch.MultiWatch(FakeRx("AM", 8000))
        self.assertFalse(mw.holds())
        mw.apply({"mw_on": True})
        self.assertFalse(mw.holds())
        mw.apply({"mw_click": CENTER - 200_000})
        self.assertTrue(mw.holds())
        mw.apply({"mw_on": False})
        self.assertFalse(mw.holds())

    def test_off_passes_audio_through(self):
        rx = FakeRx("WFM", 200000)
        mw = multiwatch.MultiWatch(rx)
        rx.cfg["mw"] = {"on": True, "ch": [{"hz": CENTER, "mute": False}], "solo": None}
        a = np.ones(S // sdr.DECIM, np.float32)
        self.assertIs(mw.process(np.zeros(S, np.complex64), a, "WFM", 200000, 0.0, True), a)
        self.assertFalse(mw.info()["ok"])

    def test_rec_sq_one_file_per_demodulator(self):
        import tempfile
        import time
        import recorder
        if recorder.lameenc is None:
            self.skipTest("lameenc not installed")
        n = 25600                                            # 0.8 s at 32 kHz: two blocks are longer than MW_MIN_S
        loud = (np.sin(np.arange(n) * 0.3) * 8000).astype("<i2").repeat(2).tobytes()
        quiet = bytes(len(loud))
        with tempfile.TemporaryDirectory() as d:
            rec = recorder.Recorder(d)
            rec.set("squelch", True)
            for i in range(4):                               # MW 2 talks (and is dragged half way), MW 3 and the first one silent
                hz2 = 144_800_000 if i < 2 else 144_900_000
                rec.feed(loud, 32000, 145_000_000, "FM", (quiet, [(1, hz2, loud), (2, 145_300_000, quiet)]))
            rec.feed(quiet, 32000, 145_000_000, "FM", (quiet, [(1, 144_900_000, quiet), (2, 145_300_000, quiet)]))
            end = time.monotonic() + 5
            while not rec.q.empty() and time.monotonic() < end:
                time.sleep(0.02)
            time.sleep(0.3)
            rec.stop_all()
            names = sorted(f for _, _, fs in os.walk(d) for f in fs if f.endswith(".mp3"))
            self.assertEqual(len(names), 2, names)           # not the mix, not the silent ones
            # (a memory on that frequency puts its name before the frequency)
            for hz in ("144.800000MHz_FM_", "144.900000MHz_FM_"):
                self.assertTrue(any(hz in f and f.endswith("_SQ.mp3") for f in names), names)

    def test_rec_parts_taken_once(self):
        rx = FakeRx("FM", 12500)
        mw = multiwatch.MultiWatch(rx)
        mw.apply({"mw_click": CENTER - 200_000})
        silent = np.zeros(S // sdr.DECIM, np.float32)
        mw.process(fm_block(0, [], np.random.default_rng(3)), silent, "FM", 12500, 0.0, False)
        main, parts = mw.rec_parts()
        self.assertEqual(len(main), len(silent) * 4)         # 16-bit stereo
        self.assertEqual([p[:2] for p in parts], [(rx.cfg["mw"]["ch"][0]["id"], CENTER - 200_000)])
        self.assertIsNone(mw.rec_parts())                    # an out-of-band block after it gets nothing old

    def test_atu_moves_onto_the_am_carrier(self):
        import time
        rx = FakeRx("AM", 8000)
        rx.cfg["autotune"] = True
        pending = []
        rx.update = pending.append                           # Receiver.update: applied before the next block
        mw = multiwatch.MultiWatch(rx)
        car = -200_000.0
        mw.apply({"mw_click": CENTER + car + 400})
        rng = np.random.default_rng(4)
        silent = np.zeros(S // sdr.DECIM, np.float32)
        for i in range(30):
            t = (np.arange(S) + i * S) / FS
            x = 0.05 * (1 + 0.6 * np.sin(2 * np.pi * 900 * t)) * np.exp(2j * np.pi * car * t)
            x = (x + 0.002 * (rng.standard_normal(S) + 1j * rng.standard_normal(S))).astype(np.complex64)
            while pending:
                mw.apply(pending.pop(0))
            mw.process(x, silent, "AM", 8000, 0.0, False)
            if rx.cfg["mw"]["ch"][0]["hz"] != CENTER + car + 400:
                break
            time.sleep(0.01)                                 # the analysis runs in its own thread
        self.assertAlmostEqual(rx.cfg["mw"]["ch"][0]["hz"], CENTER + car, delta=5)
        self.assertEqual(mw.info()["ch"][0]["atu"]["state"], "done")

    def test_parse(self):
        self.assertEqual(multiwatch.parse({"mw_click": "145000000", "mw_on": 1, "mw_solo": None}),
                         {"mw_click": 145e6, "mw_on": True, "mw_solo": None})
        with self.assertRaises(ValueError):
            multiwatch.parse({"mw_mute": "x"})


if __name__ == "__main__":
    unittest.main()
