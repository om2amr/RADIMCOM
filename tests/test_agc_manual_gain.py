"""AGC (automatic gain of the tuner): the last gain set by hand is kept, so AGC off can go back to it."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sdr  # noqa: E402

GAINS = [0.0, 16.6, 19.7, 49.6]


class ManualGain(unittest.TestCase):
    def setUp(self):
        self.cfg = {"device": 0, "mode": "AM", "bandwidth": {}, "center_hz": 145e6, "tune_hz": 145e6, "sample_rate": 2400000,
                    "squelch": {}, "gain": 16.6, "smart_agc": False}
        self.rx = sdr.Receiver(self.cfg, *[lambda *a: None] * 3)
        self.rx.gains, self.dev = GAINS, mock.MagicMock()

    def apply(self, **changes):
        self.rx.pending = changes
        self.rx._apply_pending(self.dev)

    def test_kept_when_agc_goes_on(self):
        self.apply(gain="auto")
        self.assertEqual((self.cfg["gain"], self.cfg["gain_manual"]), ("auto", 16.6))
        self.assertEqual(self.rx.state()["gain_manual"], 16.6)
        self.apply(gain="auto")                             # a second time: nothing is lost
        self.assertEqual(self.cfg["gain_manual"], 16.6)

    def test_slider_ends_agc(self):
        self.apply(gain="auto")
        self.apply(gain=19.7)
        self.dev.set_gain.assert_called_with(19.7)
        self.apply(gain="auto")
        self.assertEqual(self.cfg["gain_manual"], 19.7)

    def test_gain_of_agc_plus_is_not_a_manual_one(self):
        self.apply(gain="auto")
        self.apply(smart_agc=True)                          # AGC+ starts in the middle of the gains
        self.assertNotEqual(self.cfg["gain"], "auto")
        self.apply(gain="auto")
        self.assertEqual((self.cfg["gain_manual"], self.cfg["smart_agc"]), (16.6, False))

    def test_manual_gain_before_agc_plus(self):
        self.apply(gain="auto")
        self.apply(gain=49.6)
        self.apply(smart_agc=True)
        self.cfg["gain"] = 19.7                             # a step of AGC+
        self.apply(gain="auto")
        self.assertEqual(self.cfg["gain_manual"], 49.6)

    def test_none_before_the_first_one(self):
        self.cfg["gain"] = "auto"
        self.apply(gain="auto")
        self.assertIsNone(self.rx.state()["gain_manual"])

    def test_chained_vfo_gets_it(self):
        self.apply(gain="auto")
        self.assertEqual(self.rx._share_meta()["gain_manual"], 16.6)


if __name__ == "__main__":
    unittest.main()
