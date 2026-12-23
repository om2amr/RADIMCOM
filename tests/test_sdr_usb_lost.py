"""A dongle that falls off the USB: the receiver thread must survive a crash of the driver and open the dongle again."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sdr


class _Dongle:
    gains = []
    has_bias_tee = has_rtl_agc = False

    def reset_buffer(self):
        pass

    def read_async(self, on_block):
        pass

    def cancel_async(self):
        pass

    def close(self):
        raise OSError("exception: access violation writing 0x0000000000000024")


class UsbLost(unittest.TestCase):
    def test_retry_after_a_crash_in_close(self):
        rx = sdr.Receiver.__new__(sdr.Receiver)
        rx.cfg = {"driver": "rtl", "device": 0}
        rx.player, rx.opened, rx.sdr = None, 0, None
        rx._stop, rx._wake, rx.lock, rx.pending = threading.Event(), mock.Mock(), threading.Lock(), {}
        rx.on_status, rx._configure = mock.Mock(), mock.Mock()
        rx._loop = mock.Mock(side_effect=RuntimeError("dongle is not sending data"))
        logs, failed = [], []
        rx._log = logs.append

        def fail(err):
            failed.append(err)
            if len(failed) == 2:
                rx._stop.set()
        rx._failed = fail
        with mock.patch.object(sdr, "open_device", lambda cfg: _Dongle()), mock.patch.object(sdr.Receiver, "chained", False):
            rx._run()
        self.assertEqual(rx.opened, 2)
        self.assertEqual(failed, ["dongle is not sending data"] * 2)
        self.assertIn("closing the dongle failed", logs[0])


if __name__ == "__main__":
    unittest.main()
