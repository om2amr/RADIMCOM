"""A gain step must not switch the tuner to the manual mode again: librtlsdr sets it to 0 dB then (a hole in the sound)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rtltcp  # noqa: E402
import sdr  # noqa: E402


class FakeLib:
    def __init__(self):
        self.calls = []

    def rtlsdr_set_tuner_gain_mode(self, dev, manual):
        self.calls.append(("mode", manual))

    def rtlsdr_set_tuner_gain(self, dev, gain):
        self.calls.append(("gain", gain))


WANT = [("mode", 1), ("gain", 166), ("gain", 197), ("gain", 229), ("mode", 0), ("mode", 1), ("gain", 166)]


class GainSteps(unittest.TestCase):
    def steps(self, dev):
        for gain in (16.6, 19.7, 22.9, "auto", 16.6):
            dev.set_gain(gain)

    def test_usb(self):
        dev = sdr.RtlSdr.__new__(sdr.RtlSdr)
        dev.lib, dev.dev = FakeLib(), None
        self.steps(dev)
        self.assertEqual(dev.lib.calls, WANT)

    def test_rtl_tcp(self):
        dev = rtltcp.RtlTcpSdr.__new__(rtltcp.RtlTcpSdr)
        calls, names = [], {rtltcp.SET_GAIN_MODE: "mode", rtltcp.SET_GAIN: "gain"}
        dev._cmd = lambda cmd, value: calls.append((names[cmd], value))
        self.steps(dev)
        self.assertEqual(calls, WANT)


if __name__ == "__main__":
    unittest.main()
