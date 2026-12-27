"""txaudio.py: the level meter and the AF FFT of the audio sent to the radio, with MIC TX armed beside FT8.

Run: python -m unittest tests.test_txaudio
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import txaudio  # noqa: E402

RATE = 48000


class TestStream(unittest.TestCase):
    """The jitter buffer of MIC TX, without a card: no click where the sound begins, ends, is spliced or changes level."""

    def setUp(self):
        find = txaudio.find
        txaudio.find = lambda name, kind: {"index": 0, "rate": RATE, "channels": 2, "name": name}
        self.addCleanup(setattr, txaudio, "find", find)
        self.s = txaudio.Stream("card")
        self.n = 0

    def tone(self, n):
        x = 0.8 * np.sin(2 * np.pi * 1100 / RATE * np.arange(self.n, self.n + n))
        self.n += n
        return x

    def clicks_db(self, y):
        """The worst 10 ms above 6 kHz against the tone."""
        y = np.concatenate((np.zeros(960), y, np.zeros(960)))
        f = np.fft.rfftfreq(480, 1 / RATE) > 6000
        w = np.blackman(480)
        p = [np.sum(np.abs(np.fft.rfft(y[i:i + 480] * w)) ** 2 * f) for i in range(0, len(y) - 480, 120)]
        ref = np.sum(np.abs(np.fft.rfft(self.tone(480) * w)) ** 2)
        return 10 * np.log10(max(p) / ref)

    def play(self, seconds=0.5, at=None, every=0):
        out = []
        for i in range(int(seconds / 0.05)):
            if at is not None and i >= 3 and (i == 3 or every):
                at(i)
            self.s.write(self.tone(2400))
            if self.s.priming and i < 3:
                continue
            out += [self.s.take(480) for _ in range(5)]
        out += [self.s.take(480) for _ in range(40)]
        return np.concatenate(out)

    def test_begin_and_end(self):
        y = self.play()
        self.assertLess(self.clicks_db(y), -55)
        self.assertEqual(self.s.underruns, 1)
        self.assertEqual(y[-1], 0.0)
        self.assertAlmostEqual(np.abs(y).max(), 0.8, delta=0.001)

    def test_level_moved(self):
        def move(i):
            self.s.gain = np.float32(0.5 if i % 2 else 1.0)
        self.assertLess(self.clicks_db(self.play(at=move, every=1)), -55)

    def test_splice_and_overfull(self):
        def jump(i):
            self.n += 777                           # another sound follows
            self.s.splice()
        self.assertLess(self.clicks_db(self.play(at=jump)), -55)
        self.setUp()
        self.s.write(self.tone(int(0.45 * RATE)))
        self.s.write(self.tone(int(0.1 * RATE)))    # over max_s: the oldest go
        y = np.concatenate([self.s.take(480) for _ in range(20)])
        self.assertLess(self.clicks_db(y), -50)


class TestMeasure(unittest.TestCase):
    def setUp(self):
        txaudio._meter.update(peak=0.0, held=0.0, at=0.0, src=None)
        txaudio._tail["x"] = np.zeros(0, np.float32)
        txaudio.spectrum()                      # the page asks: the samples are kept
        self.tone = (0.5 * np.sin(2 * np.pi * 200 / RATE * np.arange(txaudio.BLOCK))).astype(np.float32)
        self.silence = np.zeros(480, np.float32)

    def db_at(self, hz):
        s = txaudio.spectrum()
        return s["db"][int(round(hz / s["bin_hz"]))]

    def test_silence_of_an_armed_mic_is_not_cut_into_ft8(self):
        player, mic = object(), object()
        txaudio._measure(self.tone, RATE, player)
        clean = self.db_at(1500)
        for _ in range(3):
            txaudio._measure(self.silence, RATE, mic)
        self.assertLess(clean, -100)
        self.assertEqual(self.db_at(1500), clean)

    def test_silence_of_the_only_source_is_measured(self):
        mic = object()
        txaudio._measure(self.silence, RATE, mic)
        self.assertEqual(txaudio.level(), -60.0)
        txaudio._measure(self.tone, RATE, mic)
        txaudio._measure(self.silence, RATE, mic)
        self.assertEqual(len(txaudio._tail["x"]), txaudio.SPEC_N)
        self.assertEqual(float(np.max(np.abs(txaudio._tail["x"][-480:]))), 0.0)


if __name__ == "__main__":
    unittest.main()
