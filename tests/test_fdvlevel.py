"""fdvlevel.py: the automatic level of the voice for the FreeDV encoder."""
import os
import sys
import unittest

import numpy as np
from scipy.signal import sosfilt

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import fdvlevel
import mictx

FS, N = 16000, 832


def voice(seconds, db, seed=0):
    """Noise in syllables (4 per second) with the given rms."""
    x = np.random.default_rng(seed).normal(size=int(seconds * FS))
    x *= 0.55 - 0.45 * np.cos(2 * np.pi * 4 * np.arange(len(x)) / FS)
    return x * 10 ** (db / 20) / x.std()


def run(chain, x):
    return np.concatenate([chain.process(x[i:i + N]) for i in range(0, len(x) - N, N)])


def loudness(y):
    z = sosfilt(fdvlevel.k_weighting(FS), y)
    return -0.691 + 10 * np.log10((z * z).mean())


class LevelerTest(unittest.TestCase):
    def test_meter_is_bs1770(self):
        for fs in (16000, 48000):
            s = np.sin(2 * np.pi * 997 * np.arange(fs) / fs)
            z = sosfilt(fdvlevel.k_weighting(fs), s)[fs // 2:]
            self.assertAlmostEqual(-0.691 + 10 * np.log10((z * z).mean()), -3.01, delta=0.1)

    def test_quiet_and_loud_voice_come_to_the_target(self):
        for db in (-38, -30, -22, -14):
            lv = fdvlevel.Leveler(FS)
            y = run(mictx.FdvVoice(FS, 0, lv), voice(25, db))
            self.assertAlmostEqual(loudness(y[-8 * FS:]), fdvlevel.TARGET_LUFS, delta=2.0, msg=db)
            self.assertLess(np.abs(y).max(), 1.0)

    def test_gain_stays_in_pauses_and_between_overs(self):
        lv = fdvlevel.Leveler(FS)
        run(mictx.FdvVoice(FS, 0, lv), voice(20, -32))
        g = lv.gain
        self.assertGreater(g, 5)
        c = mictx.FdvVoice(FS, 0, lv)                   # the next over: the right level from its first word
        self.assertAlmostEqual(20 * np.log10(run(c, voice(1, -32)).std()), -32 + g, delta=1.5)
        g = lv.gain
        run(mictx.FdvVoice(FS, 0, lv), voice(20, -65))  # only the room
        self.assertAlmostEqual(lv.gain, g, delta=0.2)

    def test_limits(self):
        lv = fdvlevel.Leveler(FS)
        run(mictx.FdvVoice(FS, 0, lv), voice(40, -44))
        self.assertLessEqual(lv.gain, fdvlevel.GAIN_MAX_DB)

    def test_one_leveler_per_microphone(self):
        c = dict(mictx.DEFAULTS)
        a = fdvlevel.Leveler(FS)
        self.assertIs(mictx.build(c, FS, "FREEDV", level=a)["chain"].level, a)
        self.assertFalse(isinstance(mictx.build(c, FS, "USB")["chain"], mictx.FdvVoice))


if __name__ == "__main__":
    unittest.main()
