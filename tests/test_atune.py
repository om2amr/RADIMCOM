"""atune.py: the points of a band, the segments left out, the busy check in raw RTL IQ, and whole runs with the real
rigfollow against the emulated FT-897 of test_rig897 (no radio, no sound card; the times shortened).

Run: python -m unittest tests.test_atune
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import atune  # noqa: E402
import rigfollow  # noqa: E402
from test_rig897 import FakeRadio, FakeSerial  # noqa: E402

BANDS = [(3_500_000, 3_800_000, "80 m"), (5_351_500, 5_366_500, "60 m"), (7_000_000, 7_200_000, "40 m"),
         (10_100_000, 10_150_000, "30 m"), (14_000_000, 14_350_000, "20 m"), (18_068_000, 18_168_000, "17 m"),
         (24_890_000, 24_990_000, "12 m"), (28_000_000, 29_700_000, "10 m"), (144_000_000, 146_000_000, "2 m")]
EDGE = 5000


def band_of(hz):
    return next((n for lo, hi, n in BANDS if lo + EDGE <= hz <= hi - EDGE), None)


def iq(center, tones=(), fs=1024000.0, dc=0.0, seconds=0.5):
    """Raw RTL blocks with noise, carriers on tones (Hz) and the dongle's DC."""
    n = int(fs * seconds)
    rng = np.random.default_rng(1)
    z = 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) + dc
    for f in tones:
        z = z + 0.1 * np.exp(2j * np.pi * (f - center) / fs * np.arange(n))
    raw = np.empty(2 * n, np.uint8)
    raw[0::2] = np.clip(np.round(z.real * 127.5 + 127.5), 0, 255)
    raw[1::2] = np.clip(np.round(z.imag * 127.5 + 127.5), 0, 255)
    return [(1000.0, raw, fs, float(center))]


class TestPlan(unittest.TestCase):
    def test_points(self):
        for hz, name, n in ((3.6e6, "80 m", 21), (7.1e6, "40 m", 8), (14.2e6, "20 m", 13), (28.5e6, "10 m", 30)):
            band, lo, hi, pts = atune.plan(hz, "USB", BANDS, EDGE)
            self.assertEqual((band, len(pts), pts[0], pts[-1]), (name, n, lo, hi))
            self.assertTrue(all(band_of(p) == name for p in pts))
            shift = rigfollow.VOICE_MAP["LSB"][1]              # the radio's dial in LSB is inside the band too
            self.assertTrue(all(band_of(p + shift) == name for p in atune.plan(hz, "LSB", BANDS, EDGE)[3]))
        for hz in (6.0e6, 145e6):
            with self.assertRaises(ValueError):
                atune.plan(hz, "USB", BANDS, EDGE)

    def test_candidates_stay_in_the_band_and_out_of_the_avoided(self):
        for lo0, hi0, name in BANDS[:-1]:
            for mode in ("USB", "LSB"):
                _, lo, hi, pts = atune.plan((lo0 + hi0) / 2, mode, BANDS, EDGE)
                got = [atune.candidates(p, lo, hi, mode) for p in pts]
                if (name, mode) != ("60 m", "LSB"):      # nothing left there beside FT8
                    self.assertTrue(any(got), (name, mode))
                for hz in (h for c in got for h in c):
                    self.assertEqual(band_of(hz), name)
                    self.assertFalse(atune.avoided(hz, mode))
        self.assertTrue(atune.avoided(14_074_000, "USB"))
        self.assertTrue(atune.avoided(14_099_000, "USB"))      # its carrier is on 14.100


class TestBusy(unittest.TestCase):
    def test_signal_only_in_its_own_channel(self):
        blocks = iq(7_000_000, tones=[7_101_500])
        self.assertGreater(atune.busy_db(blocks, 7_100_000, "USB"), atune.BUSY_DB)
        self.assertLess(atune.busy_db(blocks, 7_100_000, "LSB"), atune.BUSY_DB)
        self.assertGreater(atune.busy_db(blocks, 7_103_000, "LSB"), atune.BUSY_DB)

    def test_dc_of_the_dongle_is_no_signal(self):
        self.assertLess(atune.busy_db(iq(7_101_000, dc=0.2), 7_100_000, "USB"), atune.BUSY_DB)


class Mic:
    """mictx.MicTx as ATUNE uses it."""
    def __init__(self, follow):
        self.follow, self.tuning, self.session = follow, False, None

    def tune(self, on, steady=False):
        self.tuning = self.follow.voice = self.follow.tune_hold = on


class Capture:
    def __init__(self, vfo, tones=()):
        self.vfo, self.tones = vfo, tones

    def start(self):
        pass

    def stop(self):
        return iq(round(self.vfo[0], -5) - 50_000, self.tones, seconds=0.15)


class TunerRadio(FakeRadio):
    """The radio with an automatic tuner: each time it is keyed HIGH SWR for tune_s, then a steady PO."""
    def __init__(self, tune_s=0.1, po=8):
        super().__init__(hz=7_100_000, mode=0x00, baud=38400)
        self.tune_s, self.po, self.t_key, self.keyed = tune_s, po, 0.0, []

    def handle(self, f, baud):
        was = self.ptt
        if self.ptt:
            self.meter = 0x43 if time.monotonic() - self.t_key < self.tune_s else self.po
        out = super().handle(f, baud)
        if self.ptt and not was:
            self.t_key = time.monotonic()
            self.keyed.append(self.hz)
        return out


class TestRun(unittest.TestCase):
    def setUp(self):
        p = mock.patch.multiple(atune, LISTEN_S=0.02, TX_MIN_S=0.15, TX_MAX_S=0.6, SETTLE_S=0.08, NO_PO_S=0.3,
                                POLL_S=0.01, KEY_S=0.03, STEPS={"40 m": 50})      # 5 points: short runs
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.multiple(rigfollow, STEP_S=0.01, POLL_S=0.03, SWR_POLL_S=0.01)
        p.start()
        self.addCleanup(p.stop)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def make(self, radio, hz=7_100_000.0, mode="LSB", tones=(), ppm=0.0):
        self.vfo = [hz, mode]
        path = os.path.join(self.dir.name, "rig.json")
        rigfollow.save(path, dict(rigfollow.DEFAULTS, vfo="A", port="COM5", baud=38400, ptt="cat", ppm=ppm))
        f = rigfollow.RigFollow(path, "A", lambda: (self.vfo[0], self.vfo[1], False),
                                opener=lambda dev, baud: FakeSerial(radio, baud), allowed=band_of).start()
        self.addCleanup(f.stop)
        self.wait(lambda: f.status == "connected" and f.radio.get("hz"))
        self.assertEqual(f.status, "connected")

        def set_freq(to):                  # as the receiver: taken with the next block of samples, not at once
            t = threading.Timer(0.04, lambda: self.vfo.__setitem__(0, to))
            t.start()
            self.addCleanup(t.join)
        at = atune.Atune(f, Mic(f), Capture(self.vfo, tones), set_freq, BANDS, EDGE)
        self.addCleanup(at.stop)
        return at

    def wait(self, cond, s=10.0, at=None):
        end = time.monotonic() + s
        while time.monotonic() < end and not cond():
            if at is not None:
                at.alive()
            time.sleep(0.005)
        self.assertTrue(cond())

    def test_whole_band(self):
        radio = TunerRadio()
        at = self.make(radio)
        at.start()
        with self.assertRaises(ValueError):
            at.start()
        self.wait(lambda: not at.running(), at=at)
        self.assertEqual((at.state, [p["res"] for p in at.points]), ("done", ["ok"] * 5), at.msg)
        self.assertEqual(len(radio.keyed), 5)
        shift = rigfollow.VOICE_MAP["LSB"][1]
        self.assertEqual(radio.keyed, [int(p["hz"]) + shift for p in at.points])   # keyed where the VFO was
        self.assertFalse(radio.ptt)
        self.wait(lambda: self.vfo[0] == 7_100_000.0)
        self.assertFalse(at.mic.tuning)

    def test_band_edges_with_the_calibration_of_the_radio(self):
        """Cal ppm moves the radio's dial: the first and the last point stay inside the band (7.1950 refused 2026-12-20)."""
        for ppm in (-1.5, 1.5, -50.0, 50.0):
            for mode in ("USB", "LSB"):
                with self.subTest(ppm=ppm, mode=mode):
                    radio = TunerRadio()
                    at = self.make(radio, mode=mode, ppm=ppm)
                    at.start()
                    self.wait(lambda: not at.running(), at=at)
                    self.assertEqual((at.state, len(radio.keyed)), ("done", 5), at.msg)
                    at.follow.stop()

    def test_busy_point_moves(self):
        radio = TunerRadio()
        mid = atune.plan(7.1e6, "LSB", BANDS, EDGE)[3][2]
        at = self.make(radio, tones=[mid - 1300.0])       # in the LSB channel of the middle point
        at.start()
        self.wait(lambda: not at.running(), at=at)
        self.assertEqual(at.state, "done", at.msg)
        self.assertEqual(at.points[2]["hz"], mid + 3000)

    def test_high_swr_stops_after_two(self):
        radio = TunerRadio(tune_s=99)
        at = self.make(radio)
        at.start()
        self.wait(lambda: not at.running(), at=at)
        self.assertEqual((at.state, len(radio.keyed)), ("error", 2))
        self.assertIn("HIGH SWR", at.msg)
        self.assertFalse(radio.ptt)

    def test_recommends_points_for_tuning_by_hand(self):
        """One hard part of the band does not end the run; its points and the one with less power are recommended."""
        radio = TunerRadio()
        at = self.make(radio)
        pts = at.preview(), atune.plan(7.1e6, "LSB", BANDS, EDGE)[3]
        shift = rigfollow.VOICE_MAP["LSB"][1]
        handle = radio.handle

        def hard(f, baud):
            k = [int(p) + shift for p in pts[1]].index(radio.hz) if radio.hz - shift in pts[1] else 0
            radio.tune_s, radio.po = (99 if k in (1, 2) else 0.02), (5 if k == 4 else 8)
            return handle(f, baud)
        radio.handle = hard
        at.start()
        self.wait(lambda: not at.running(), at=at)
        self.assertEqual(at.state, "done", at.msg)
        self.assertEqual([(m["hz"], m["why"]) for m in at.status()["manual"]],
                         [(pts[1][1], "HIGH SWR"), (pts[1][2], "HIGH SWR"), (pts[1][4], "low power")])
        self.assertIn("tune by hand: 7.055, 7.101 (HIGH SWR); 7.195 (low power)", at.msg)

    def test_no_power(self):
        radio = TunerRadio(tune_s=0, po=0)
        at = self.make(radio)
        at.start()
        self.wait(lambda: not at.running(), at=at)
        self.assertIn("no power", at.msg)
        self.assertEqual(len(radio.keyed), 1)

    def test_ends_while_keyed(self):
        """Stop, PTT released elsewhere, the VFO turned, the page gone: PTT off and never keyed again."""
        def turn(at):
            self.vfo[0] = 7_055_555.0
        for what, act in (("stopped", lambda at: at.stop()), ("released", lambda at: at.follow.ptt(False)),
                          ("changed", turn), ("gone", lambda at: setattr(at, "seen", at.seen - 60))):
            with self.subTest(what):
                radio = TunerRadio(tune_s=99)
                at = self.make(radio)
                at.start()
                self.wait(lambda: radio.ptt, at=at)
                act(at)
                self.wait(lambda: not at.running())
                self.assertIn(what, at.msg)
                self.assertFalse(radio.ptt)
                self.assertEqual(len(radio.keyed), 1)
                time.sleep(0.08)                # a tuning on its way would be taken by now
                self.assertEqual(self.vfo[0], 7_055_555.0 if what == "changed" else 7_100_000.0)
                at.follow.stop()

    def test_stopped_while_the_vfo_tunes(self):
        radio = TunerRadio()
        at = self.make(radio)
        at.start()
        self.wait(lambda: at.at != at.prev, at=at)       # the first tuning is on its way
        at.stop()
        self.wait(lambda: not at.running())
        time.sleep(0.1)
        self.assertEqual((self.vfo[0], radio.keyed, at.state), (7_100_000.0, [], "stopped"))

    def test_refused(self):
        at = self.make(TunerRadio(), mode="CW")
        with self.assertRaises(ValueError):
            at.start()
        self.vfo[1] = "LSB"
        at.busy_fn = lambda: "SCAN is running"
        with self.assertRaises(ValueError):
            at.start()
        self.assertFalse(any(t.name == "atune" for t in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()
