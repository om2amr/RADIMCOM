"""Run: python -m unittest tests.test_txmon

TX MON (txmon.py): the silence inside a transmission (the gaps of CW) is kept, the long one between overs is not."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cwtx  # noqa: E402
import txmon  # noqa: E402

RATE = 48000
BLOCK = 480


class TxMonTest(unittest.TestCase):
    def setUp(self):
        self.keep = txmon.KEEP_S
        txmon.KEEP_S = 60.0                     # the whole text in the ring
        self.addCleanup(setattr, txmon, "KEEP_S", self.keep)
        txmon._st.update(buf=np.zeros(0, np.int16), seq=0, off=0, quiet_s=float("inf"), inv=None, lsb=False)
        txmon.take(-1)                          # a page listens

    def feed(self, x):
        for i in range(0, len(x), BLOCK):
            txmon.take(txmon._st["seq"])
            txmon.feed(x[i:i + BLOCK], RATE)

    def test_cw_keeps_its_gaps(self):
        marks, _s, total = cwtx.timeline(cwtx.parse("CQ CQ DE OM0ABC K")[0], 20, RATE)
        self.feed(cwtx.render(marks, 0, total, 1400.0, RATE))
        self.assertAlmostEqual(txmon._st["seq"] / 12000, total / RATE, delta=0.02)

    def test_word_gap_at_the_slowest_speed(self):
        marks, _s, total = cwtx.timeline(cwtx.parse("E E")[0], cwtx.WPM_MIN, RATE)
        self.feed(cwtx.render(marks, 0, total, 1400.0, RATE))
        self.assertAlmostEqual(txmon._st["seq"] / 12000, total / RATE, delta=0.02)

    def test_silence_before_and_long_after_is_not_kept(self):
        self.feed(np.zeros(RATE, np.float32))
        self.assertEqual(txmon._st["seq"], 0)
        self.feed(np.full(RATE, 0.1, np.float32))
        self.feed(np.zeros(10 * RATE, np.float32))
        self.assertAlmostEqual(txmon._st["seq"] / 12000, 1 + txmon.SILENCE_S, delta=0.02)


if __name__ == "__main__":
    unittest.main()
