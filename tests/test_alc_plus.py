"""ALC+ of sdr.Channel: follows QSB (SSB / CW by the recent peaks over the noise, AM by the carrier), and in a pause
with only noise it holds as the plain ALC (no noise pumped up)."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import sdr  # noqa: E402

FS = 32000
BLK = 4096


def chan(mode, plus):
    ch = sdr.Channel(FS)
    ch.configure(mode, 2700 if mode != "AM" else 6000)
    ch.alc_plus = plus
    return ch


def run(ch, x):
    n = len(x) // BLK * BLK
    return np.concatenate([ch.process(x[i:i + BLK])[0] for i in range(0, n, BLK)])


def fade(t, depth_db, hz):
    """QSB: the level goes down by depth_db and back, hz times a second."""
    return 10 ** (-depth_db / 20 * (0.5 - 0.5 * np.cos(2 * np.pi * hz * t)))


def noise(n, amp, seed=2):
    rng = np.random.default_rng(seed)
    return ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * amp / np.sqrt(2)).astype(np.complex64)


def syllables(t):
    """Speech-like on / off: syllables of 120 ms with 60 ms gaps, 5 to a word, 400 ms between words."""
    ph = t % (5 * 0.18 + 0.4)
    return ((ph < 5 * 0.18) & ((ph % 0.18) < 0.12)).astype(np.float32)


def db_windows(a, ms=20):
    w = int(FS * ms / 1000)
    r = np.sqrt(np.mean(a[:len(a) // w * w].reshape(-1, w) ** 2, axis=1))
    return 20 * np.log10(r + 1e-9)


class AlcPlusTest(unittest.TestCase):
    def test_ssb_qsb_followed(self):
        sec = 12.0
        t = np.arange(int(sec * FS)) / FS
        on = syllables(t)
        x = (0.05 * on * fade(t, 15.0, 0.5) * np.exp(2j * np.pi * 1000 * t)).astype(np.complex64) + noise(len(t), 0.0015)
        res = {}
        for plus in (False, True):
            y = run(chan("USB", plus), x)
            db = db_windows(y)
            onw = db_windows(on[:len(y)].astype(np.float32)) > -1          # windows wholly inside a syllable
            sel = db[3 * 50:][onw[3 * 50:]]                                # after 3 s of settling
            res[plus] = (np.percentile(sel, 90) - np.percentile(sel, 10))
        print(f"\nSSB, QSB 15 dB at 0.5 Hz: syllable level spread (p90-p10) ALC {res[False]:.1f} dB, ALC+ {res[True]:.1f} dB")
        self.assertLess(res[True], res[False] - 3.0)

    def test_pause_not_pumped(self):
        """After speech, 2 s of noise only: ALC+ leaves the noise as low as the plain ALC."""
        t = np.arange(int(6.0 * FS)) / FS
        on = syllables(t) * (t < 4.0)
        x = (0.05 * on * np.exp(2j * np.pi * 1000 * t)).astype(np.complex64) + noise(len(t), 0.0015)
        lv = {}
        for plus in (False, True):
            y = run(chan("USB", plus), x)
            lv[plus] = np.median(db_windows(y[int(4.3 * FS):int(5.9 * FS)]))
        print(f"\npause, noise only: ALC {lv[False]:.1f} dB, ALC+ {lv[True]:.1f} dB")
        self.assertLess(lv[True] - lv[False], 1.0)

    def test_am_qsb_followed_no_thump(self):
        sec = 10.0
        t = np.arange(int(sec * FS)) / FS
        env = 0.05 * (1 + 0.5 * np.sin(2 * np.pi * 400 * t)) * fade(t, 15.0, 2.0)
        x = env.astype(np.complex64) + noise(len(t), 0.001)
        res = {}
        for plus in (False, True):
            y = run(chan("AM", plus), x)[3 * FS:]
            db = db_windows(y, 50)
            spec = np.abs(np.fft.rfft(y)) ** 2
            f = np.fft.rfftfreq(len(y), 1 / FS)
            thump = 10 * np.log10(spec[(f > 0.5) & (f < 30)].sum() / spec[(f > 350) & (f < 450)].sum())
            res[plus] = (np.percentile(db, 90) - np.percentile(db, 10), thump)
        print(f"\nAM, QSB 15 dB at 2 Hz: level spread ALC {res[False][0]:.1f} dB, ALC+ {res[True][0]:.1f} dB; "
              f"fade thump (<30 Hz vs 400 Hz) ALC {res[False][1]:.1f} dB, ALC+ {res[True][1]:.1f} dB")
        self.assertLess(res[True][0], res[False][0] - 3.0)
        self.assertLess(res[True][1], res[False][1] - 6.0)

    def test_off_is_the_old_alc(self):
        t = np.arange(int(3.0 * FS)) / FS
        x = (0.05 * syllables(t) * np.exp(2j * np.pi * 1000 * t)).astype(np.complex64) + noise(len(t), 0.0015)
        a = run(chan("USB", False), x)
        ch = sdr.Channel(FS)
        ch.configure("USB", 2700)
        ch.alc_plus = False
        self.assertTrue(np.array_equal(a, run(ch, x)))


if __name__ == "__main__":
    unittest.main()
