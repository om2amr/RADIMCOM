"""Audio ALC of sdr.Channel: clicks do not hold the gain down, the gain stops at the noise floor, SLOW by default."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import sdr  # noqa: E402

FS = 32000


def chan():
    ch = sdr.Channel(FS)
    ch.configure("USB", 2700)
    return ch


def tone(sec, amp, f=1000.0):
    t = np.arange(int(sec * FS)) / FS
    return (amp * np.exp(2j * np.pi * f * t)).astype(np.complex64)


def run(ch, x):
    return np.concatenate([ch.process(x[i:i + 4096])[0] for i in range(0, len(x) - 4095, 4096)])


class AlcTest(unittest.TestCase):
    def test_slow_by_default(self):
        self.assertFalse(sdr.Channel(FS).alc_fast_on)
        ch = sdr.Channel(FS)
        sdr.channel_setup(ch, {}, "USB", 2700)        # a config without "alc_fast"
        self.assertFalse(ch.alc_fast_on)

    def test_click_does_not_hold_gain_down(self):
        ch = chan()
        x = tone(4.0, 0.01)
        k = int(2.0 * FS)
        x[k:k + 64] += 0.5                        # a 2 ms click 34 dB over the tone
        out = run(ch, x)
        before = np.sqrt(np.mean(out[k - 8000:k - 1000] ** 2))
        after = np.sqrt(np.mean(out[k + 1600:k + 8000] ** 2))   # 50 … 250 ms after it (old ALC: held down 600 ms)
        self.assertGreater(20 * np.log10(after / before), -2.0)

    def test_long_burst_is_a_signal(self):
        ch = chan()
        x = tone(4.0, 0.01)
        k = int(2.0 * FS)
        x[k:k + 3200] = tone(0.1, 0.3)[:3200]     # 100 ms of a much stronger signal: the gain stays down after it
        out = run(ch, x)
        before = np.sqrt(np.mean(out[k - 8000:k - 1000] ** 2))
        after = np.sqrt(np.mean(out[k + 4800:k + 8000] ** 2))
        self.assertLess(20 * np.log10(after / before), -10.0)

    def test_steady_tone_at_target(self):
        out = run(chan(), tone(6.0, 0.01))[4 * FS:]       # a carrier / FT8 / RTTY tone is no noise floor
        pk = np.abs(out[:len(out) // 120 * 120]).reshape(-1, 120).max(axis=1)
        self.assertGreater(20 * np.log10(np.median(pk) / sdr.AGC_TARGET), -1.5)

    def test_noise_held_under_target(self):
        rng = np.random.default_rng(1)
        x = (0.001 * (rng.standard_normal(6 * FS) + 1j * rng.standard_normal(6 * FS))).astype(np.complex64)
        ch = chan()
        out = run(ch, x)[4 * FS:]
        pk = np.abs(out[:len(out) // 120 * 120]).reshape(-1, 120).max(axis=1)
        lvl = 20 * np.log10(np.median(pk) / sdr.AGC_TARGET)
        self.assertLess(lvl, -4.0)                # old ALC: noise peaks at about the target
        self.assertGreater(lvl, -12.0)


if __name__ == "__main__":
    unittest.main()
