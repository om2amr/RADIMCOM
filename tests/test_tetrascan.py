"""TETRA SCAN (tetrascan.py): carriers found in a made spectrum, and a run over a pretended receiver."""
import os
import sys
import time
import types
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tetrascan  # noqa: E402

FS, N, CENTER = 2_048_000.0, 32768, 424_000_000.0


def spectrum(signals, seed=1, looks=25):
    """signals: (Hz, width Hz, dB over the noise). Averaged noise like that of the receiver."""
    rng = np.random.default_rng(seed)
    f = CENTER - FS / 2 + np.arange(N) * FS / N
    p = np.full(N, 1e-9)
    for hz, width, db in signals:
        p[np.abs(f - hz) < width / 2] += 1e-9 * 10 ** (db / 10)
    return p * rng.gamma(looks, 1 / looks, N)


def find(signals, **kw):
    return tetrascan.find_carriers(spectrum(signals, **kw), CENTER - FS / 2, FS / N, CENTER - 950e3, CENTER + 950e3)


class FindTest(unittest.TestCase):
    def test_carriers(self):
        want = [423_350_000, 423_900_000, 423_925_000, 424_325_000, 424_506_250]
        for seed in range(5):
            self.assertEqual(find([(want[0], 20000, 30), (want[1], 20000, 12), (want[2], 20000, 20), (want[3], 20000, 9),
                                   (want[4], 20000, 45)], seed=seed), want)

    def test_other_signals(self):
        self.assertEqual(find([]), [])
        self.assertEqual(find([(424_100_000, 200, 40), (424_200_000, 8000, 30), (424_300_000, 11000, 30)]), [])

    def test_reflections(self):
        """A notch in the carrier, as measured on 423.35 and 424.325 MHz."""
        p = spectrum([(423_350_000, 20000, 20)])
        f = CENTER - FS / 2 + np.arange(N) * FS / N - 423_350_000
        for at in (-3000, 0, 3500):
            q = np.where(abs(f - at) < 1200, p / 10 ** 1.6, np.where((f > at) & (f < 10000), p * 4, p))
            self.assertEqual(tetrascan.find_carriers(q, CENTER - FS / 2, FS / N, CENTER - 950e3, CENTER + 950e3), [423_350_000])

    def test_a_strong_narrow_signal(self):
        """TETRAPOL, 48 dB over the noise: the curve measured on 391.275 MHz (dB at each 1172 Hz from -9.4 kHz)."""
        curve = [3, 11, 16, 27, 40, 48, 53, 55, 54, 51, 45, 34, 17, 14, 6, 1, 1]
        f = CENTER - FS / 2 + np.arange(N) * FS / N - 423_350_000
        p = spectrum([]) * 10 ** (np.interp(f, np.arange(-8, 9) * 1172, curve, 0, 0) / 10)
        self.assertEqual(tetrascan.find_carriers(p, CENTER - FS / 2, FS / N, CENTER - 950e3, CENTER + 950e3), [])

    def test_a_wide_signal(self):
        self.assertEqual(find([(424_000_000, 300_000, 20)]), [])

    def test_a_slightly_wrong_clock(self):
        self.assertEqual(find([(423_900_800, 20000, 25)]), [423_900_000])


class Dec:
    """tetra.Tetra as far as SCAN needs it: the cell of a carrier is known at once."""

    def __init__(self, cells):
        self.enabled, self.scan, self.said, self.where = True, None, [], cells
        self.net = types.SimpleNamespace(dial=0.0, locked=False)
        self.cells = types.SimpleNamespace(list=lambda: [])
        self._placed, self.hz = None, None

    @property
    def placed(self):
        return (self.hz, self.where[self.hz]) if self.where.get(self.hz) else None

    @placed.setter
    def placed(self, v):
        pass

    def info(self):
        return dict(self.scan)

    def on_event(self, kind, data):
        self.said.append((kind, data))


class RunTest(unittest.TestCase):
    def setUp(self):
        for k, v in (("AVG_S", 0.1), ("SETTLE_S", 0.01), ("LOCK_S", 0.1), ("STEP_S", 0.01)):
            self.addCleanup(setattr, tetrascan, k, getattr(tetrascan, k))
            setattr(tetrascan, k, v)
        self.dec = Dec({423_350_000.0: "a", 424_325_000.0: "a", 423_900_000.0: "b"})
        p = [spectrum([(hz, 20000, 25) for hz in (423_350_000, 423_900_000, 424_325_000, 424_600_000)], seed=s) for s in range(2)]
        test = self

        class Receiver:
            cfg = {"tune_hz": 424_111_000.0, "center_hz": CENTER}
            scan = types.SimpleNamespace(on=False)
            fs = FS
            follows = False

            @property
            def wf_power(self):
                return p[int(time.monotonic() * 50) % 2]

            def _usable(self):
                return FS

            def tune_range(self):
                return 24e6, 1700e6
        self.rx = Receiver()
        self.tuned = []
        self.by_hand, self.fixed = None, False

        def tune(hz, center):
            test.tuned.append(hz)
            test.rx.cfg.update(tune_hz=hz)
            if not test.fixed:
                test.rx.cfg["center_hz"] = center
            test.dec.hz = hz
            if test.by_hand and len(test.tuned) == 2:
                test.rx.cfg["tune_hz"] = test.by_hand
        self.busy = None
        self.scan = tetrascan.Scan(self.dec, self.rx, tune, lambda: self.busy)

    def run_it(self, whole=False):
        self.rx.follows = not whole
        self.assertIsNone(self.scan.start())
        self.scan._thread.join(10)
        self.assertFalse(self.scan._thread.is_alive())

    def test_run_and_back(self):
        self.run_it()
        self.assertEqual(self.tuned, [423_350_000, 423_900_000, 424_325_000, 424_600_000, 424_111_000])
        s = self.dec.scan
        self.assertEqual((s["on"], s["n"], s["tetra"], s["cells"], s["error"]), (False, 4, 3, 2, None))
        self.assertEqual(self.dec.said[-1][0], "tetracells")

    def test_tuned_by_hand_ends_it(self):
        self.by_hand = 430_000_000.0
        tetrascan.TUNE_WAIT_S, old = 0.1, tetrascan.TUNE_WAIT_S
        self.addCleanup(setattr, tetrascan, "TUNE_WAIT_S", old)
        self.run_it()
        self.assertEqual((len(self.tuned), self.rx.cfg["tune_hz"]), (2, 430_000_000.0))       # not taken back

    def test_whole_band(self):
        """390-400 and 420-430 MHz in steps, nothing between them: every carrier once, also one at the seam of two steps; then the VFO and its band back."""
        half = FS / 2 * 0.95
        n = int(np.ceil(10e6 / (2 * half)))
        seam = round((390e6 + 10e6 / n) / 25e3) * 25e3
        air = [390_100_000.0, seam, 423_350_000.0, 424_325_000.0, 429_900_000.0, 430_100_000.0, 410_000_000.0]
        self.dec.where = {hz: f"c{i // 2}" for i, hz in enumerate(air)}
        cfg = self.rx.cfg

        def power(rx):
            f = cfg["center_hz"] - FS / 2 + np.arange(N) * FS / N
            p = np.full(N, 1e-9)
            for hz in air:
                p[np.abs(f - hz) < 10000] = 3e-7
            return p * np.random.default_rng(int(time.monotonic() * 50)).gamma(25, 1 / 25, N)
        type(self.rx).wf_power = property(power)
        self.run_it(whole=True)
        s = self.dec.scan
        self.assertEqual([hz for hz in self.tuned if hz in air], air[:5])
        self.assertEqual((s["n"], s["tetra"], s["cells"], s["step"], s["steps"], s["error"]), (5, 5, 3, 2 * n, 2 * n, None))
        self.assertEqual((cfg["tune_hz"], cfg["center_hz"]), (424_111_000, CENTER))

    def test_a_band_that_cannot_move(self):
        self.fixed = True
        self.run_it(whole=True)
        self.assertIn("cannot be moved", self.dec.scan["error"])
        self.assertEqual(self.rx.cfg["tune_hz"], 424_111_000)
        self.rx.tune_range = lambda: (0.0, 30e6)
        self.assertIn("cannot receive", self.scan.start())

    def test_refused(self):
        self.busy = "FIND_ME"
        self.assertEqual(self.scan.start(), "FIND_ME is running")
        self.dec.enabled = False
        self.assertIn("TETRA", self.scan.start())


if __name__ == "__main__":
    unittest.main()
