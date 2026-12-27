"""LQ8 (lq8.py, lq8qso.py, ft8.py with proto LQ8): the messages against lq_lib's golden vectors, the QSO sequence, and
received audio (made by our own transmitter, with noise) through the FT8 decoder."""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ft8  # noqa: E402
import ft8qso  # noqa: E402
import ft8tx  # noqa: E402
import lq8  # noqa: E402
import lq8qso  # noqa: E402

# golden_vectors.json of lq_lib (MIT, Luis Quesada HB9IPH), 2026-12-27: canonical text, payload (10 bytes, hex)
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "lq8_golden.txt"), encoding="utf-8") as _f:
    GOLDEN = [ln.rstrip("\n").split("|") for ln in _f if ln.strip() and not ln.startswith("#")]
TONES = [2, 5, 6, 1, 3, 0, 4, 0, 0, 0, 1, 7, 2, 7, 0, 1, 3, 4, 2, 5, 0, 0, 0, 0, 0, 0, 1, 0, 5, 5, 3, 4, 0, 0, 3, 4, 2, 5,
         6, 1, 3, 0, 4, 4, 4, 5, 7, 7, 0, 5, 2, 3, 1, 4, 7, 1, 5, 1, 4, 4, 1, 6, 0, 7, 1, 6, 7, 0, 5, 1, 4, 1, 2, 5, 6, 1,
         3, 0, 4]          # GV_CQ_STD_01_LQ8: CQ HB9IPH JN47


def decode_slot(texts, noise=1.0, proto="LQ8", seed=1, syms=None):
    """Decodes of one slot with the given (text, audio Hz, SNR in 2500 Hz) signals, without waiting for the clock."""
    rng = np.random.default_rng(seed)
    x = rng.normal(0, noise, 15 * 12000).astype(np.float32)
    for text, hz, snr in texts:
        w = ft8tx.waveform(syms or (lq8qso if proto == "LQ8" else ft8tx).symbols(text), hz, fs=12000, amplitude=1.0)
        amp = np.sqrt(2 * noise ** 2 * 2500 / 6000 * 10 ** (snr / 10))
        x[6000:6000 + len(w)] += amp * w
    out = []
    grid = ft8._Grid(ft8.MAX_FREQ, proto)
    with mock.patch.object(ft8._Decoder, "_cycle", lambda self: None):
        dec = ft8._Decoder(grid, out.append, proto)
    grid.tfgrid_ptr = -1
    grid.feed(x * 300)
    t0 = 1_800_000_000 // 15 * 15
    clock = mock.Mock(wraps=time)
    clock.time = lambda: t0 + 14.9
    clock.sleep = lambda s: None
    with mock.patch.object(ft8.pft8, "time", clock), mock.patch.object(ft8, "time", clock):
        dec.search_and_decode()
    return [m for m in out if m.get("mtype") == "decode"]


class Messages(unittest.TestCase):
    def test_golden_vectors(self):
        self.assertGreaterEqual(len(GOLDEN), 45)
        for text, hexa in GOLDEN:
            with self.subTest(text=text):
                n = int(hexa, 16) >> 3
                for d in (lq8._known, lq8._h24, lq8._h20, lq8._h16):
                    d.clear()
                for w in text.split():
                    if w[0] == "<" and not lq8.re.fullmatch(r"<[0-9a-f]+>", w):
                        lq8.learn(lq8.bare(w))
                if not lq8.re.search(r"<[0-9a-f]+>", text) and not text.count("<") == 3:
                    self.assertEqual(lq8.pack(text), n)
                shown = lq8.re.sub(r"<[0-9a-f]+>", "<...>", text)
                self.assertEqual(" ".join(lq8.unpack(n)), shown)

    def test_tones(self):
        self.assertEqual(lq8qso.symbols("CQ HB9IPH JN47"), TONES)

    def test_refused(self):
        for t in ("", "CQ", "OM0ABC OK1ABC JN88", "OM0ABC OK1ABC RR73", "OM0ABC OK1ABC JN88 R-05",
                  "THIS TEXT IS MUCH TOO LONG", "CQ TOOLONG OM0ABC JN88"):
            with self.subTest(t=t), self.assertRaises(ft8tx.MessageError):
                lq8qso.check_message(t)

    def test_weak(self):
        """From OSD: a call between two stations never heard is not taken, with one of them heard before it is."""
        n, free, cq = lq8.pack("OK7AAA DL7BBB JO62 -20"), lq8.pack("TNX 73 GL"), lq8.pack("CQ DL7BBB JO62")
        self.assertIsNone(lq8.unpack(n, weak=True))
        self.assertIsNone(lq8.unpack(free, weak=True))
        self.assertEqual(lq8.unpack(cq, weak=True), ("CQ", "DL7BBB", "JO62"))
        self.assertIsNone(lq8.unpack(n, weak=True))               # what OSD found teaches nothing
        lq8.learn("OK7AAA")
        self.assertEqual(lq8.unpack(n, weak=True), ("OK7AAA", "DL7BBB", "JO62", "-20"))

    def test_good91(self):
        """PyFT8's first step checks only the CRC: a call between unknown stations waits for the LDPC, a CQ passes."""
        def raw(text):
            syms = lq8qso.symbols(text)
            p = np.eye(8, dtype=np.float32)[syms[7:36] + syms[43:72]]
            with mock.patch.object(ft8._this, "lq8", True, create=True):
                return ft8.pft8.decode_raw91(p, 0)[0], ft8.pft8.decode(p * 9, 0)[0]
        self.assertEqual(raw("OK7CCC DL7DDD JO62 -20"), (None, ("OK7CCC", "DL7DDD", "JO62", "-20")))
        self.assertEqual(raw("CQ DL7EEE JO62")[0], ("CQ", "DL7EEE", "JO62"))
        self.assertEqual(raw("DL7EEE OK7FFF JN79 -20")[0], ("DL7EEE", "OK7FFF", "JN79", "-20"))    # the CQ was remembered

    def test_report_range(self):
        self.assertEqual(lq8.unpack(lq8.pack("OK1ABC OM0ABC JN88 +20"))[-1], "+05")
        self.assertEqual((lq8qso.Qso.report(30), lq8qso.Qso.report(-30)), ("+05", "-26"))

    def test_sender_and_directed(self):
        s = lambda t: lq8.sender_of(tuple(t.split()))  # noqa: E731
        self.assertEqual(s("CQ 4X4 HB9IPH JN47"), ("HB9IPH", "JN47"))
        self.assertEqual(s("CQ DX EG1SANTA"), ("EG1SANTA", None))
        self.assertEqual(s("OM0ABC OK1ABC JN79 -05"), ("OK1ABC", "JN79"))
        self.assertEqual(s("OM0ABC OK1ABC 73"), ("OK1ABC", None))
        self.assertEqual(s("<OM0ABC> R+05 <...> R-03 <K1DX>"), ("K1DX", None))
        self.assertEqual(s("<OM0ABC> <K1DX> 73"), ("K1DX", None))
        self.assertEqual(s("<OM0ABC> EA6/HB9IP 73"), ("EA6/HB9IP", None))
        self.assertEqual(lq8.sender_of(("TNX OM0ABC GL",)), (None, None))
        self.assertEqual(lq8.directed("<OK1ABC> R+05 <OM0ABC> R-03 <K1DX>", "OM0ABC"), "OM0ABC K1DX R-03")
        self.assertEqual(lq8.directed("<OK1ABC> <OM0ABC> <K1DX> 73", "OM0ABC"), "OM0ABC K1DX 73")
        self.assertEqual(lq8.directed("OM0ABC OK1ABC 73", "OM0ABC"), "OM0ABC OK1ABC 73")

    def test_parse(self):
        self.assertEqual(ft8tx.parse("OM0ABC OK1ABC JN79 -05"),
                         {"to": "OM0ABC", "from": "OK1ABC", "x": "-05", "grid": "JN79"})
        self.assertEqual(ft8tx.parse("CQ 4X4 HB9IPH JN47")["from"], "HB9IPH")


class Sequence(unittest.TestCase):
    def test_two_stations(self):
        a, b = lq8qso.Qso("OM0ABC", "JN88"), lq8qso.Qso("OK1ABC", "JN79")
        a.call_cq(0)
        cq = a.next_message()
        self.assertEqual(cq, "CQ OM0ABC JN88")
        b.answer(cq, -5, 0)
        m2 = b.next_message()
        self.assertEqual(m2, "OM0ABC OK1ABC JN79 -05")
        self.assertTrue(a.on_decode(m2, 2, 1))
        m3 = a.next_message()
        self.assertEqual(m3, "OK1ABC OM0ABC R+02")
        self.assertEqual((a.log["rst_sent"], a.log["rst_rcvd"], a.log["gridsquare"]), ("+02", "-05", "JN79"))
        self.assertTrue(b.on_decode(m3, -5, 0))
        self.assertEqual((b.log["rst_sent"], b.log["rst_rcvd"], b.log["gridsquare"]), ("-05", "+02", "JN88"))
        self.assertEqual((b.log["mode"], b.log["submode"]), ("MFSK", "LQ8"))
        m4 = b.next_message()
        self.assertEqual(m4, "OM0ABC OK1ABC 73")
        self.assertTrue(a.on_decode(m4, 2, 1))
        self.assertEqual(a.state, "done")
        self.assertIsNone(b.next_message())

    def test_lost_messages(self):
        a = lq8qso.Qso("OM0ABC", "JN88")
        a.call_cq(0)
        a.on_decode("OM0ABC OK1ABC JN79 -05", 2, 1)
        a.next_message()
        self.assertTrue(a.on_decode("OM0ABC OK1ABC JN79 -06", 2, 1))     # it did not get our R+report: again
        self.assertEqual(a.next_message(), "OK1ABC OM0ABC R+02")
        a.next_message()
        self.assertIsNone(a.next_message())                              # twice without its 73: over, logged
        self.assertEqual(a.state, "done")
        b = lq8qso.Qso("OK1ABC", "JN79", retries=2)
        b.answer("CQ OM0ABC JN88", -5, 0)
        b.next_message(), b.next_message()
        self.assertIsNone(b.next_message())
        self.assertIsNone(b.log)                                         # no answer: nothing logged
        c = lq8qso.Qso("OK1ABC", "JN79")
        c.answer("OK1ABC OM0ABC R+02", -4, 0, prev=b)                     # its late R+report: complete
        self.assertEqual((c.next_message(), c.log["rst_sent"], c.log["rst_rcvd"]), ("OM0ABC OK1ABC 73", "-05", "+02"))


class Received(unittest.TestCase):
    def test_audio(self):
        got = decode_slot([("CQ OM0ABC JN88", 700, -10), ("OM0ABC OK1ABC JN79 -05", 1500, -15), ("TNX 73 GL", 2200, -8)])
        self.assertEqual({" ".join(m["msg_tuple"]) for m in got}, {"CQ OM0ABC JN88", "OM0ABC OK1ABC JN79 -05", "TNX 73 GL"})
        snr = {m["msg_tuple"][0]: int(m["their_snr"]) for m in got}
        self.assertAlmostEqual(snr["CQ"], -10, delta=3)

    def test_other_mode_not_decoded(self):
        self.assertEqual(decode_slot([("CQ OM0ABC JN88", 700, 0)], proto="FT8", syms=lq8qso.symbols("CQ OM0ABC JN88")), [])
        self.assertEqual(decode_slot([("CQ OM0ABC JN88", 700, 0)], syms=ft8tx.symbols("CQ OM0ABC JN88")), [])


class Station(unittest.TestCase):
    """ft8qso.Ft8Station with the decoder switched to LQ8."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = [1_800_000_000 // 30 * 30 + 13.0]
        follow = mock.Mock(radio={"mode": "DIG"}, cw_tx=False)
        follow.why_no_tx.return_value = ""
        follow.radio_hz.return_value = 14084000
        dec = mock.Mock(enabled=True, proto="LQ8", stations={})
        self.adi = os.path.join(tmp.name, "logs", "q.adi")
        self.st = ft8qso.Ft8Station(os.path.join(tmp.name, "s.json"), self.adi, follow, dec, lambda: None,
                                    clock=lambda: self.now[0])
        self.st.cfg["device"] = "card"
        for p in (mock.patch.object(ft8qso, "my_station", lambda: ("OM0ABC", "JN88")),
                  mock.patch.object(ft8qso.Ft8Station, "_run", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def rx(self, msg, **kw):
        self.st.on_decode(dict({"msg": msg, "snr": -7, "time": "12:00:00", "df": 1200}, **kw))

    def test_answer_and_log(self):
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JN79", "snr": -7, "time": "12:00:00", "df": 1200})
        self.assertEqual(self.st._next_message(), "OK1ABC OM0ABC JN88 -07")
        self.rx("<OM0ABC> R+03 <...> R-10 <OK1ABC>")             # its answer to two stations at once
        self.assertEqual(self.st._next_message(), "OK1ABC OM0ABC 73")
        with open(self.adi, encoding="utf-8") as f:
            rec = f.read()
        for part in ("<mode:4>MFSK", "<submode:3>LQ8", "<rst_sent:3>-07", "<rst_rcvd:3>+03", "<gridsquare:4>JN79"):
            self.assertIn(part, rec)

    def test_announced_after_a_transmission(self):
        """The live map of lq8.org: only a whole LQ8 transmission, not a stopped one and not FT8."""
        self.st.on_lq8_sent = mock.Mock()
        self.st.sender = mock.Mock(audio_hz=1200.0, start_at=1_800_000_000.0, busy=False)
        self.st._sent("stopped")
        self.st.decoder.proto = "FT8"
        self.st._sent("sent")
        self.st.on_lq8_sent.assert_not_called()
        self.st.decoder.proto = "LQ8"
        self.st._sent("sent")
        self.st.on_lq8_sent.assert_called_once_with(14084000, 1200.0, 1_800_000_000.0)

    def test_free_text_is_no_call(self):
        self.st.command({"cmd": "cq", "parity": 0})
        self.rx("OM0ABC OK1ABC -05", free=True)
        self.assertEqual(self.st.qso.state, "cq")

    def test_busy_partner(self):
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JN79", "snr": -7, "time": "12:00:00", "df": 1200})
        self.rx("DL1ABC OK1ABC R-05")                            # its last message to the other: we may call
        self.assertFalse(self.st._dx_busy())
        self.rx("DL1ABC OK1ABC JN79 -05")                        # it calls the other: wait
        self.assertTrue(self.st._dx_busy())

    def test_mode_change_stops_tx(self):
        self.st.command({"cmd": "cq", "parity": 0})
        self.st.mode_changed()
        self.assertFalse(self.st.armed)
        self.assertIsNone(self.st.qso)


if __name__ == "__main__":
    unittest.main()
