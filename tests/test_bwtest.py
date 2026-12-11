"""bwtest.py: the sweep source, the analysis of a sweep heard in raw RTL IQ (a fake radio with a known passband), the busy
check, the edges and what follows from them, and applying a result to rigfollow / ft8tx."""
import os
import sys
import unittest

import numpy as np
from scipy.signal import butter, hilbert, resample_poly, sosfilt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bwtest  # noqa: E402
import ft8tx  # noqa: E402
import rigfollow  # noqa: E402

FS = 1024000.0
CENTER = 7_000_000.0
DIAL = 7_100_000.0


def rtl_blocks(audio, fs_a, t0=1000.0, noise=0.002, extra=None):
    """The audio as USB above DIAL in raw RTL bytes (uint8 I/Q), in blocks with arrival times."""
    a = resample_poly(audio, int(FS / fs_a), 1)
    z = hilbert(a) * np.exp(2j * np.pi * (DIAL - CENTER) * np.arange(len(a)) / FS)
    if extra is not None:
        z = z + extra(np.arange(len(a)))
    rng = np.random.default_rng(1)
    z = 0.3 * z + noise * (rng.standard_normal(len(z)) + 1j * rng.standard_normal(len(z)))
    raw = np.empty(2 * len(z), np.uint8)
    raw[0::2] = np.clip(np.round(z.real * 127.5 + 127.5), 0, 255)
    raw[1::2] = np.clip(np.round(z.imag * 127.5 + 127.5), 0, 255)
    blocks, n, t = [], 131072 * 2, t0
    for i in range(0, len(raw) - n + 1, n):
        t += n / 2 / FS
        blocks.append((t, raw[i:i + n], FS, CENTER))
    return blocks


class TestBwTest(unittest.TestCase):
    def test_sweep_source(self):
        src = bwtest.sweep_source(16000, 0.8)
        y = np.concatenate([src(800) for _ in range(int((bwtest.LEAD_S + bwtest.SWEEP_S) * 20) + 2)])
        self.assertTrue(src.done)
        self.assertAlmostEqual(float(np.max(np.abs(y))), 0.8, delta=0.01)
        self.assertEqual(float(np.max(np.abs(y[-400:]))), 0.0)          # silence after the sweep

    def test_analyse_finds_the_passband(self):
        fs_a = 16000
        src = bwtest.sweep_source(fs_a, 0.8)
        quiet = np.zeros(int(0.5 * fs_a))
        sweep = src(int((bwtest.LEAD_S + bwtest.SWEEP_S + 0.3) * fs_a))
        radio = butter(6, [300, 2500], "bandpass", fs=fs_a, output="sos")     # the fake radio: 300-2500 Hz
        audio = np.concatenate((quiet, sosfilt(radio, sweep)))
        blocks = rtl_blocks(audio, fs_a)
        t_key = blocks[0][0] - len(blocks[0][1]) / 2 / FS + 0.5
        self.assertLess(bwtest.busy_db(blocks[:3], DIAL), bwtest.BUSY_DB)     # the quiet start
        r = bwtest.analyse(blocks, DIAL, t_key)
        self.assertGreater(r["snr_db"], 30)
        self.assertAlmostEqual(r["lo"], 300, delta=100)      # the -3 dB edges to two 50 Hz steps (~1 dB)
        self.assertAlmostEqual(r["hi"], 2500, delta=100)
        self.assertFalse(bwtest.overloaded(r))

    def test_overloaded(self):
        self.assertTrue(bwtest.overloaded({"clip_before": 20, "clip_tx": 500}))
        self.assertFalse(bwtest.overloaded({"clip_before": 182, "clip_tx": 2}))      # VFO A 2026-12-11: the band clips

    def test_busy(self):
        fs_a = 16000
        tone = 0.5 * np.sin(2 * np.pi * 1200 * np.arange(fs_a) / fs_a)      # someone 1.2 kHz above the dial
        self.assertGreater(bwtest.busy_db(rtl_blocks(tone, fs_a), DIAL), bwtest.BUSY_DB)

    def test_not_covered(self):
        with self.assertRaises(ValueError):
            bwtest.analyse(rtl_blocks(np.zeros(16000), 16000), CENTER + FS, 0)

    def test_edges_and_derive(self):
        curve = [[f, 0.0 if 100 <= f <= 2700 else -8.0] for f in range(100, 3301, 50)]
        self.assertEqual(bwtest.edges(curve), (100, 2700))
        d = bwtest.derive(100, 2700, (300, 2700))
        self.assertEqual(d["lsb_shift"], 2900)                          # as measured by hand 2026-12-11
        self.assertEqual(d["ft8_tx"], [200, 2650])
        self.assertEqual(d["ft8_auto"], [200, 2550])
        self.assertEqual(d["mic_high"], 2700)

    def test_apply(self):
        keep = (rigfollow.LSB_SHIFT_HZ, dict(rigfollow.VOICE_MAP), ft8tx.TX_MIN, ft8tx.TX_MAX, ft8tx.TX_AUTO_MIN,
                ft8tx.TX_AUTO_MAX)
        try:
            bwtest.apply({"derived": {"lsb_shift": 2850, "ft8_tx": [250, 2600], "ft8_auto": [250, 2500]}})
            self.assertEqual(rigfollow.VOICE_MAP["LSB"], ("DIG", -2850))
            self.assertEqual((ft8tx.TX_MIN, ft8tx.TX_MAX, ft8tx.TX_AUTO_MAX), (250.0, 2600.0, 2500.0))
        finally:
            rigfollow.LSB_SHIFT_HZ = keep[0]
            rigfollow.VOICE_MAP.clear()
            rigfollow.VOICE_MAP.update(keep[1])
            ft8tx.TX_MIN, ft8tx.TX_MAX, ft8tx.TX_AUTO_MIN, ft8tx.TX_AUTO_MAX = keep[2:]


if __name__ == "__main__":
    unittest.main()
