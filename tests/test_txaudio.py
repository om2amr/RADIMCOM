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
