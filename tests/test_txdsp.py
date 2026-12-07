"""txdsp.py: the passband (300-2700 Hz), the gate on silence, the compressor's level evening, the limiter's ceiling,
block-size independence and the CPU cost.

Run: python -m unittest tests.test_txdsp
"""
import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import txdsp  # noqa: E402

FS = 48000


def tone(f, db, s=1.0):
    t = np.arange(int(s * FS)) / FS
    return 10 ** (db / 20) * np.sqrt(2) * np.sin(2 * np.pi * f * t)


def run(chain, x, block=480):
    return np.concatenate([chain.process(x[i:i + block]) for i in range(0, len(x), block)])


def rms_db(x):
    return 10 * np.log10(np.mean(np.asarray(x, float) ** 2) + 1e-20)


class TestMicChain(unittest.TestCase):
    def test_passband(self):
        out = {}
        for f in (100, 1000, 2500, 4000):
            y = run(txdsp.MicChain(FS, ratio=1.0, makeup_db=0, gate_db=-90), tone(f, -30))
            out[f] = rms_db(y[FS // 2:])
        self.assertGreater(out[1000], -31.5)
        self.assertGreater(out[2500], -33)
        self.assertLess(out[100], out[1000] - 25)     # hum and rumble out
        self.assertLess(out[4000], out[1000] - 40)    # nothing outside the SSB channel

    def test_gate(self):
        rng = np.random.default_rng(1)
        hiss = rng.normal(0, 10 ** (-70 / 20), FS)
        y = run(txdsp.MicChain(FS, gate_db=-50), hiss)
        self.assertLess(rms_db(y[FS // 2:]), -100)

    def test_compressor_evens_levels(self):
        quiet = run(txdsp.MicChain(FS), tone(800, -35))
        loud = run(txdsp.MicChain(FS), tone(800, -5))
        d_in, d_out = 30, rms_db(loud[FS // 2:]) - rms_db(quiet[FS // 2:])
        self.assertLess(d_out, d_in / 2)               # 30 dB in, much less out

    def test_ceiling(self):
        y = run(txdsp.MicChain(FS, makeup_db=30, ceiling=0.8), tone(1000, 0))
        self.assertLessEqual(np.max(np.abs(y)), 0.8 + 1e-6)
        clipped = np.mean(np.abs(y[FS // 2:]) >= 0.8 - 1e-6)
        self.assertLess(clipped, 0.01)                 # the hard clip only catches the low-pass overshoot

    def test_block_size_independent(self):
        x = tone(700, -20) + tone(1900, -26)
        a = run(txdsp.MicChain(FS, ratio=1.0, gate_db=-90), x, block=480)
        b = run(txdsp.MicChain(FS, ratio=1.0, gate_db=-90), x, block=4096)
        self.assertLess(np.max(np.abs(a[FS // 4:] - b[FS // 4:])), 1e-3)

    def test_cpu(self):
        chain = txdsp.MicChain(FS)
        x = tone(1000, -20, s=10.0)
        t0 = time.process_time()
        run(chain, x)
        share = (time.process_time() - t0) / 10.0
        print(f"\nMicChain: {share * 100:.2f} % of one core at {FS} Hz, 10 ms blocks")
        self.assertLess(share, 0.05)


if __name__ == "__main__":
    unittest.main()
