"""FT8 candidate search of ft8.py (all frequencies at once): the same candidates as PyFT8's own loop, much faster."""
import time
import unittest

import numpy as np

import ft8
import ft8tx

FS = 12000


def grid_with(messages, seed=5):
    """The decoder's grid after one 15 s slot of noise and the messages [(text, frequency, start s, amplitude)]."""
    x = np.random.default_rng(seed).normal(0, 1.0, 15 * FS)
    for text, f_hz, at, amp in messages:
        w = ft8tx.waveform(ft8tx.symbols(text), f_hz, fs=FS).astype(np.float64)
        w *= amp / np.sqrt(np.mean(w[np.abs(w) > 0] ** 2))
        i = int(at * FS)
        x[i:i + len(w)] += w[:len(x) - i]
    g = ft8._Grid(ft8.MAX_FREQ)
    g.tfgrid_ptr = ft8.pft8.HPC - 1
    g.feed((x * 300).astype(np.float32))
    return g


@unittest.skipIf(ft8.IMPORT_ERROR, "PyFT8 not available")
class TestSearch(unittest.TestCase):
    def test_same_as_the_library(self):
        g = grid_with([("CQ OM0ABC JN88", 700.0, 0.5, 0.3), ("CQ OM0ABD JN98", 1503.1, 0.9, 1.0), ("CQ OM0ABE KN08", 2621.9, 0.2, 0.1)])
        d = ft8._Decoder(g, lambda m: None)
        d.running = False
        t = time.perf_counter()
        new = d.search(1000, "260101_000000")
        t1 = time.perf_counter()
        old = ft8.pft8.Receiver.search(d, 1000, "260101_000000")
        t2 = time.perf_counter()
        self.assertGreater(len(old), 20)
        key = lambda c: (c["f0_idx"], c["h0_idx"])
        self.assertEqual(sorted(map(key, new)), sorted(map(key, old)))
        by = {key(c): c for c in new}
        for c in old:
            n = by[key(c)]
            self.assertEqual(set(n), set(c))
            self.assertAlmostEqual(float(n["score"]), float(c["score"]), places=3)
            for k in ("cs", "fHz", "dt", "abs_t0"):
                self.assertEqual(n[k], c[k])
            for a, b in zip(n["p_idx"], c["p_idx"]):
                np.testing.assert_array_equal(a, b)
        self.assertEqual([c["h0_idx"] for c in new], sorted(c["h0_idx"] for c in new))   # the earliest signal first
        self.assertLess((t1 - t) * 3, t2 - t1)


if __name__ == "__main__":
    unittest.main()
