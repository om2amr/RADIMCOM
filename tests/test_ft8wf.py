"""The FT8 audio waterfall of the page (ft8.Ft8Decoder._page_row)."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ft8  # noqa: E402


@unittest.skipIf(ft8.IMPORT_ERROR, "PyFT8 is not installed")
class PageRows(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.dec = ft8.Ft8Decoder(lambda *a: None)
        self.dec.on_page_row = lambda row, edge, parity: self.rows.append(row)
        self.addCleanup(self.dec.set_enabled, False)

    def feed(self, seconds):
        rng = np.random.default_rng(1)
        for _ in range(int(seconds / 0.064)):
            x = rng.standard_normal(2048) + 1j * rng.standard_normal(2048)
            self.dec.feed((x * 0.01).astype(np.complex64), 32000, 3573000)

    def test_rows_go_on_after_ft8_was_off_and_on(self):
        self.dec.set_enabled(True)
        self.feed(20)
        first = len(self.rows)
        self.assertGreater(first, 20)
        self.dec.set_enabled(False)
        self.dec.set_enabled(True)
        self.rows.clear()
        self.feed(8)
        self.assertGreater(len(self.rows), 5)


if __name__ == "__main__":
    unittest.main()
