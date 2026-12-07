"""catlog.py: the FT-897 CAT exchanges decoded into words (SETTINGS › DEBUG › CAT), the ring and since().

Run: python -m unittest tests.test_catlog
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import catlog  # noqa: E402
import rig897  # noqa: E402


def one(tx, rx, want="ack"):
    log = catlog.CatLog()
    log.add({"t": 1.0, "ms": 2.5, "tx": bytes(tx), "rx": bytes(rx), "want": want})
    return log.since(0)[0][0]


class TestDescribe(unittest.TestCase):
    def test_set_freq_ack(self):
        d = one(rig897.frame(rig897.CMD_SET_FREQ, rig897.freq_to_bcd(145_400_000)), b"\x00")
        self.assertEqual(d["tx"], "14 54 00 00 01")
        self.assertEqual(d["cmd"], "SET FREQUENCY")
        self.assertEqual(d["args"], "145.400 000 MHz")
        self.assertEqual((d["reply"], d["ok"], d["poll"]), ("OK", True, False))

    def test_no_ack_and_f0(self):
        self.assertFalse(one(rig897.frame(0x08), b"")["ok"])
        d = one(rig897.frame(0x08), b"\xf0")
        self.assertIn("F0", d["reply"])
        self.assertFalse(d["ok"])

    def test_read_freq_mode(self):
        d = one(rig897.frame(0x03), rig897.freq_to_bcd(14_074_000) + b"\x0a", 5)
        self.assertEqual(d["reply"], "14.074 000 MHz  DIG")
        self.assertTrue(d["poll"])
        self.assertFalse(one(rig897.frame(0x03), b"\x01\x40", 5)["ok"])       # short: timeout

    def test_status_bytes(self):
        self.assertIn("S9, squelch OPEN", one(rig897.frame(0xE7), b"\x09", 1)["reply"])
        self.assertIn("S9+20 dB", one(rig897.frame(0xE7), b"\x0b", 1)["reply"])
        self.assertIn("not transmitting", one(rig897.frame(0xF7), b"\xff", 1)["reply"])
        r = one(rig897.frame(0xF7), b"\x22", 1)["reply"]                        # seen on the radio: keyed, split
        self.assertEqual(r, "TRANSMITTING, PO 2/15, split on, SWR ok")

    def test_params(self):
        self.assertEqual(one(rig897.frame(0x07, b"\x08\x00\x00\x00"), b"\x00")["args"], "FM")
        self.assertEqual(one(rig897.frame(0x0B, b"\x06\x70\x06\x70"), b"\x00")["args"], "TX 67.0 Hz, RX 67.0 Hz")
        self.assertEqual(one(rig897.frame(0x0A, b"\x2a\x00\x00\x00"), b"\x00")["args"], "CTCSS on")
        self.assertEqual(one(rig897.frame(0x09, b"\x49\x00\x00\x00"), b"\x00")["args"], "plus (+)")
        self.assertIn("UNKNOWN 0x55", one(rig897.frame(0x55), b"\x00")["cmd"])

    def test_notes_ring_since(self):
        log = catlog.CatLog(maxlen=3)
        for i in range(5):
            log.note(f"n{i}", ok=True)
        entries, last = log.since(0)
        self.assertEqual([e["text"] for e in entries], ["n2", "n3", "n4"])
        self.assertEqual(last, 5)
        self.assertEqual(log.since(4)[0][0]["text"], "n4")
        log.clear()
        self.assertEqual(log.since(0), ([], 5))


if __name__ == "__main__":
    unittest.main()
