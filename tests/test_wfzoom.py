"""Waterfall line squeezing (wf_squeeze), any zoom (zoom_of) and the deep zoom from the channel (Receiver._deep_rows)."""
import os
import sys
import types
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sdr  # noqa: E402

FS = 1.536e6
RATE = FS / sdr.DECIM


def db(x):
    return 10 * np.log10(np.mean(x))


class SqueezeTest(unittest.TestCase):
    def test_noise_floor_stays(self):
        p = np.random.default_rng(1).exponential(size=(50, 32768)).astype(np.float32)
        out = sdr.wf_squeeze(p)
        self.assertEqual(out.shape, (50, sdr.WF_BINS))
        self.assertLess(abs(db(out) - db(p)), 1.0)       # +0.4 dB measured

    def test_carrier_not_diluted(self):
        p = np.random.default_rng(2).exponential(size=(50, 32768)).astype(np.float32)
        p[:, 16 * 700 + 5] += 100.0                       # 20 dB over the noise of one bin, in point 700
        out = sdr.wf_squeeze(p)
        mean = p.reshape(50, sdr.WF_BINS, 16).mean(axis=2)
        self.assertGreater(db(out[:, 700]) - db(mean[:, 700]), 5.0)    # the old mean diluted it 16×

    def test_flat_level_and_stretch(self):
        p = np.full((2, 32768), 3.0, np.float32)
        self.assertTrue(np.allclose(sdr.wf_squeeze(p), 3.0))
        q = np.arange(1024, dtype=np.float32)[None, :]
        out = sdr.wf_squeeze(q)
        self.assertEqual(out.shape, (1, sdr.WF_BINS))
        self.assertTrue(np.array_equal(out[0, ::2], q[0]))
        self.assertTrue(np.array_equal(out[0, 1::2], q[0]))

    def test_uneven_points(self):
        p = np.ones((1, 5000), np.float32)
        p[0, 4999] = 50.0
        out = sdr.wf_squeeze(p)
        self.assertEqual(out.shape, (1, sdr.WF_BINS))
        self.assertGreater(out[0, -1], 10.0)


class ZoomOfTest(unittest.TestCase):
    def test_values(self):
        self.assertEqual(sdr.zoom_of({}), 1.0)
        self.assertEqual(sdr.zoom_of({"zoom": 4}), 4.0)
        self.assertEqual(sdr.zoom_of({"zoom": 3.4}), 3.4)
        self.assertEqual(sdr.zoom_of({"zoom": 5000}), float(sdr.ZOOM_MAX))
        self.assertEqual(sdr.zoom_of({"zoom": 0.2}), 1.0)
        self.assertEqual(sdr.zoom_of({"zoom": "x"}), 1.0)


def fake_rx(zoom):
    win = np.hanning(sdr.WF_DEEP).astype(np.float32)
    rx = types.SimpleNamespace(cfg={"zoom": zoom}, deep_job=None, deep_buf=None, deep_tune=None, win_deep=win,
                               wf_norm_deep=1.0 / win.sum() ** 2, rows=[], fs=FS, dec_cutoff=min(10000.0, RATE / 3),
                               sdr=types.SimpleNamespace())
    rx.on_row = lambda row, c, span, full, fc, fs, n: rx.rows.append((row, c, span, n))
    return rx


def block(rx, tune, carrier_hz, k):
    """One block of channel samples (READ_SAMPLES / DECIM) of a carrier, mixed to tune, through _deep_rows.
    Mixed as _loop does: the carrier's phase in absolute time, the mixer's phase carried on over a tuning step."""
    n = sdr.READ_SAMPLES // sdr.DECIM
    t = (np.arange(n) + k * n) / RATE
    step = -2 * np.pi * (tune - 7_000_000.0) / RATE
    ph0 = getattr(rx, "mix_phase", 0.0)
    rx.mix_phase = ph0 + step * n
    mix = np.exp(1j * (ph0 + step * np.arange(n)))
    base = (0.1 * np.exp(2j * np.pi * (carrier_hz - 7_000_000.0) * t) * mix).astype(np.complex64)
    rx.deep_job = (b"", sdr.WF_SEGMENTS, 0.0, 7_000_000.0, FS)
    sdr.Receiver._deep_rows(rx, base, tune)


class DeepZoomTest(unittest.TestCase):
    def test_carrier_place_and_level(self):
        rx = fake_rx(256)
        tune, f = 7_074_000.0, 7_074_500.0
        for k in range(6):
            block(rx, tune, f, k)
        row, c, span, n = rx.rows[-1]
        self.assertEqual(n, sdr.WF_SEGMENTS)
        self.assertAlmostEqual(span, FS / 256, delta=FS / 256 * 0.01)
        vals = np.frombuffer(row, np.uint8).reshape(n, -1)
        self.assertEqual(vals.shape[1], sdr.WF_BINS)
        j = int(np.argmax(vals[-1]))
        f_peak = c - span / 2 + (j + 0.5) * span / sdr.WF_BINS
        self.assertLess(abs(f_peak - f), 2 * span / sdr.WF_BINS + RATE / sdr.WF_DEEP)
        level = sdr.WF_DB_MIN + vals[-1, j] * sdr.WF_DB_STEP
        self.assertLess(abs(level - 20 * np.log10(0.1)), 2.0)          # sine-normalised: -20 dB, as the band's FFT

    def test_tuning_step_moves_the_kept_samples(self):
        rx = fake_rx(512)
        f = 7_074_500.0
        for k in range(6):
            block(rx, 7_074_000.0, f, k)
        rx.rows.clear()
        block(rx, 7_074_200.0, f, 6)                     # first block after a 200 Hz step
        row, c, span, n = rx.rows[-1]
        vals = np.frombuffer(row, np.uint8).reshape(n, -1)
        j = int(np.argmax(vals[0]))                     # the oldest row of the block: mostly samples from before the step
        f_peak = c - span / 2 + (j + 0.5) * span / sdr.WF_BINS
        self.assertLess(abs(f_peak - f), 10.0)
        self.assertGreater(sdr.WF_DB_MIN + vals[0, j] * sdr.WF_DB_STEP, -22.0)   # not smeared by the old mixing
        rx2 = fake_rx(512)                              # the same without turning the kept samples: smeared / moved
        for k in range(6):
            block(rx2, 7_074_000.0, f, k)
        rx2.deep_tune = 7_074_200.0                     # as if the step had been seen already
        rx2.rows.clear()
        block(rx2, 7_074_200.0, f, 6)
        v2 = np.frombuffer(rx2.rows[-1][0], np.uint8).reshape(n, -1)
        self.assertLess(v2[0, j], vals[0, j] - 4)

    def test_when_deep(self):
        rx = fake_rx(1)
        self.assertFalse(sdr.Receiver._deep_zoom(rx, 64))
        self.assertTrue(sdr.Receiver._deep_zoom(rx, 128))           # 6 kHz half width under 0.75 × 8 kHz
        rx.sdr.narrow = True
        self.assertFalse(sdr.Receiver._deep_zoom(rx, 512))         # SpyServer without Full IQ: its own FFT lines
        rx = fake_rx(1)
        rx.fs, rx.dec_cutoff = 3.2e6, 10000.0
        self.assertFalse(sdr.Receiver._deep_zoom(rx, 128))         # 12.5 kHz: wider than the channel


if __name__ == "__main__":
    unittest.main()
