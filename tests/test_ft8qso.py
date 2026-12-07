"""ft8qso.py: CQ -> an answer -> reports -> RR73 -> logged, answering a CQ, SEND once, HALT, the refusals and the ADIF
file, with a fake radio (rigfollow-like), a fake sound card and slots shortened to fractions of a second.

Run: python -m unittest tests.test_ft8qso
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ft8qso  # noqa: E402
import ft8tx  # noqa: E402


class FakeRig:
    def __init__(self):
        self.tx_on, self.tx_reason = False, ""

    def keepalive(self):
        pass


class FakeFollow:
    def __init__(self):
        self.rig = FakeRig()
        self.radio = {"hz": 14_074_000, "mode": "DIG"}
        self.keys = []
        self.refuse = ""

    def why_no_tx(self):
        return self.refuse

    def transmitting(self):
        return self.rig.tx_on

    def radio_hz(self):
        return self.radio["hz"]

    def ptt(self, on):
        if on and self.refuse:
            raise ValueError(self.refuse)
        self.rig.tx_on = bool(on)
        self.keys.append(on)


class FakePlayer:
    rate = 12000

    def __init__(self):
        self.last_end = ""
        self.played = []
        self.dur = 0.15                     # seconds one message "plays"
        self._stop = threading.Event()

    def play(self, audio, start_at=None, on_done=None):
        self.played.append(len(audio))
        self._stop.clear()

        def run():
            end = "stopped" if self._stop.wait(self.dur) else "done"
            self.last_end = end
            on_done(end)
        threading.Thread(target=run, daemon=True).start()

    def stop(self, wait=True):
        self._stop.set()


@unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
class TestStation(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        # a slot comes only when the test lets one go (self.go), so the QSO does not run ahead of the decodes
        self.go = threading.Event()
        self.go.set()
        for p in (mock.patch.object(ft8tx, "next_start", lambda now, parity, *a:
                                    (now + 0.05, 0.0) if self.go.is_set() else (now + 5.0, 0.0)),
                  mock.patch.object(ft8qso, "my_station", lambda: ("OM2AMR", "JN88")),
                  # the fake card plays 0.15 s: PTT must not wait for the end of the real 12.64 s of audio
                  mock.patch.object(ft8tx.Sender, "TAIL_S", -12.6)):
            p.start()
            self.addCleanup(p.stop)
        self.follow = FakeFollow()
        self.decoder = mock.Mock(enabled=True)
        self.player = FakePlayer()
        self.st = ft8qso.Ft8Station(os.path.join(self.dir, "ft8tx.json"), os.path.join(self.dir, "logs", "q.adi"),
                                    self.follow, self.decoder, lambda: None, player_factory=lambda d, g: self.player)
        self.st.set_settings({"device": "CABLE Input", "audio_hz": 1200})
        self.sent = []
        orig = ft8tx.Sender.send

        def spy(s, message, parity, on_done=None, tx_hz=None, **kw):
            r = orig(s, message, parity, on_done, tx_hz, **kw)
            self.sent.append(message)
            self.go.clear()                 # one slot per release
            return r
        p = mock.patch.object(ft8tx.Sender, "send", spy)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: self.st.command({"cmd": "halt"}))

    def wait_sent(self, n, timeout=5.0):
        """Lets slots go until n messages went out and the last one ended."""
        t = time.time() + timeout
        while time.time() < t:
            s = self.st.sender
            if len(self.sent) >= n and not (s and s.busy):
                return
            if len(self.sent) < n and not (s and s.busy):
                self.go.set()
            time.sleep(0.02)
        self.fail(f"only {self.sent} sent")

    def decode(self, msg, snr=-10, t="12:00:15"):
        self.st.on_decode({"msg": msg, "snr": snr, "time": t})

    def test_cq_qso_logged(self):
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "CQ OM2AMR JN88")
        self.decode("OM2AMR OK1ABC JO70", -12)
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR -12")
        self.decode("OM2AMR DL1XX -03")                       # someone else: ignored, but shown
        self.decode("OM2AMR OK1ABC R-05")
        self.wait_sent(4)
        self.assertIn("OK1ABC OM2AMR RR73", self.sent)
        self.assertEqual(self.st.logged[0]["call"], "OK1ABC")
        self.assertEqual(self.st.logged[0]["rcvd"], "-05")
        self.decode("OM2AMR OK1ABC 73")
        time.sleep(0.4)
        self.assertFalse(self.st.armed)
        with open(self.st.adif_path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("<call:6>OK1ABC", text)
        self.assertIn("<freq:9>14.075200", text)
        self.assertEqual(text.count("<eor>"), 1)
        self.assertRegex(text, r"<distance:\d>\d+ ")                # km from our locator to JO70
        self.assertEqual(self.follow.keys[-1], False)
        self.assertTrue(all(n == int(79 * 0.16 * 12000) for n in self.player.played))
        # the LOG block after a restart
        st2 = ft8qso.Ft8Station(self.st.path, self.st.adif_path, self.follow, self.decoder, lambda: None)
        self.assertEqual(st2.logged[0]["call"], "OK1ABC")
        self.assertAlmostEqual(st2.logged[0]["freq_hz"], 14_075_200)
        self.assertEqual(st2.worked(), {"20m": ["OK1ABC"]})          # struck out in the decode table on 20 m

    def test_answer_cq(self):
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.assertEqual(self.st.parity, 1)
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "OK1ABC OM2AMR JN88")
        self.decode("OM2AMR OK1ABC -15", t="12:00:30")
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR R-07")
        self.decode("OM2AMR OK1ABC RR73", t="12:01:00")
        self.wait_sent(3)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR 73")
        time.sleep(0.4)
        self.assertFalse(self.st.armed)
        self.assertEqual(self.st.why_off, "QSO complete")
        self.assertEqual(self.st.logged[0]["sent"], "-07")

    def test_late_rrr_after_last_try_logged(self):
        """R+report sent `retries` times, we gave up; the partner's RRR comes a cycle late: still logged, nothing sent."""
        self.st.set_settings({"device": "CABLE Input", "audio_hz": 1200, "retries": 2})
        self.st.command({"cmd": "answer", "msg": "CQ EM35UARL", "snr": -20, "time": "12:00:00"})
        self.wait_sent(1)
        self.decode("OM2AMR <EM35UARL> -13", t="12:00:30")
        self.wait_sent(3)
        self.assertEqual(self.sent[-1], "<EM35UARL> OM2AMR R-20")
        self.go.set()                                   # our next slot: no answer after 2 tries, TX off
        time.sleep(0.4)
        self.assertFalse(self.st.armed)
        self.assertEqual(self.st.logged, [])
        self.decode("OM2AMR EM35UARL RRR", t="12:01:45")
        self.assertEqual(self.st.logged[0]["call"], "EM35UARL")
        self.assertEqual((self.st.logged[0]["sent"], self.st.logged[0]["rcvd"]), ("-20", "-13"))
        self.assertFalse(self.st.armed)
        self.assertEqual(len(self.sent), 3)
        self.decode("OM2AMR EM35UARL RRR", t="12:02:15")  # repeated: logged once
        with open(self.st.adif_path, encoding="utf-8") as f:
            self.assertEqual(f.read().count("<eor>"), 1)

    def test_call_again_after_give_up(self):
        """No answer after `retries` calls: given up; a double click on the station (its CQ, or our call to it in the
        QSO window) calls it again from the start."""
        self.st.set_settings({"device": "CABLE Input", "audio_hz": 1200, "retries": 2})
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(2)
        self.go.set()
        time.sleep(0.4)
        self.assertFalse(self.st.armed)
        self.assertEqual(self.st.qso.state, "idle")
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -9, "time": "12:01:00"})
        self.assertTrue(self.st.armed)
        self.wait_sent(3)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR JN88")
        self.decode("OM2AMR OK1ABC -15", t="12:01:30")
        self.wait_sent(4)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR R-09")
        self.wait_sent(5)
        self.go.set()                                          # 2 x R-09 without RR73: given up again
        time.sleep(0.4)
        self.assertEqual(self.st.qso.state, "idle")
        notes = [h["msg"] for h in self.st.history if h["dir"] == "note"]
        self.assertIn("gave up", notes[-1])
        # a double click on a line of the QSO window: goes on with R-09, not from the start
        self.st.command({"cmd": "again"})
        self.assertTrue(self.st.armed)
        self.wait_sent(6)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR R-09")
        self.assertEqual(self.st.parity, 1)                    # our own slot kept
        self.st.command({"cmd": "halt"})
        with self.assertRaisesRegex(ValueError, "no given up QSO"):
            self.st.command({"cmd": "again"})                  # halted while running: nothing given up

    def test_send_once_and_halt(self):
        self.st.command({"cmd": "send", "msg": "ok1abc om2amr 73", "parity": 1})
        self.wait_sent(1)
        time.sleep(0.3)
        self.assertEqual(self.sent, ["OK1ABC OM2AMR 73"])
        self.assertFalse(self.st.armed)
        self.st.command({"cmd": "cq", "parity": 0})
        time.sleep(0.1)
        self.st.command({"cmd": "halt"})
        time.sleep(0.3)
        self.assertFalse(self.st.armed)
        self.assertFalse(self.follow.rig.tx_on)

    def test_refusals(self):
        with self.assertRaises(ft8tx.MessageError):
            self.st.command({"cmd": "send", "msg": "HELLO WORLD"})
        self.follow.refuse = "21.5000 MHz is outside the allowed TX bands"
        with self.assertRaisesRegex(ValueError, "outside"):
            self.st.command({"cmd": "cq"})
        self.follow.refuse = ""
        self.follow.radio["mode"] = "USB"
        with self.assertRaisesRegex(ValueError, "not DIG"):
            self.st.command({"cmd": "cq"})
        self.follow.radio["mode"] = "DIG"
        self.decoder.enabled = False
        with self.assertRaisesRegex(ValueError, "decoder is off"):
            self.st.command({"cmd": "cq"})
        with self.assertRaises(ValueError):
            self.st.set_settings({"audio_hz": 3100})

    def test_ptt_refused_turns_tx_off(self):
        self.st.command({"cmd": "cq", "parity": 0})
        self.follow.refuse = "TX ended"
        t = time.time() + 3
        while self.st.armed and time.time() < t:
            time.sleep(0.02)
        # the first CQ may have gone before the refusal; the next one is refused and TX goes off
        self.assertFalse(self.st.armed)
        self.assertTrue(self.st.why_off.startswith("error"))

    def test_sync_and_split(self):
        self.assertTrue(self.st.cfg["sync"])
        self.st.command({"cmd": "audio_hz", "hz": 800, "which": "tx"})
        self.assertEqual((self.st.cfg["audio_hz"], self.st.rx_hz), (800, 800))       # SYNC: both
        self.st.command({"cmd": "sync", "on": False})
        self.st.command({"cmd": "audio_hz", "hz": 1700, "which": "rx"})
        self.assertEqual((self.st.cfg["audio_hz"], self.st.rx_hz), (800, 1700))      # SPLIT: only RX
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00", "df": 2100})
        self.assertEqual((self.st.cfg["audio_hz"], self.st.rx_hz), (800, 2100))      # answering moves RX only
        self.st.command({"cmd": "halt"})
        self.st.command({"cmd": "sync", "on": True})
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00", "df": 1234})
        self.assertEqual((self.st.cfg["audio_hz"], self.st.rx_hz), (1234, 1234))     # SYNC: TX goes there too
        self.assertEqual(ft8qso.load(self.st.path)["audio_hz"], 1234)
        with self.assertRaises(ValueError):
            self.st.command({"cmd": "audio_hz", "hz": 3000})
        # a station answering our CQ: RX goes to it, TX stays in SPLIT
        self.st.command({"cmd": "halt"})
        self.st.command({"cmd": "sync", "on": False})
        self.st.command({"cmd": "cq", "parity": 0})
        self.st.on_decode({"msg": "OM2AMR DL1XX JO62", "snr": -9, "time": "12:00:15", "df": 1890})
        self.assertEqual((self.st.cfg["audio_hz"], self.st.rx_hz), (1234, 1890))
        self.st.on_decode({"msg": "OM2AMR SP1ZZ JO73", "snr": -9, "time": "12:00:15", "df": 600})   # not our partner
        self.assertEqual(self.st.rx_hz, 1890)

    def test_dx_busy_with_another_station(self):
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(1)
        self.decode("DL1XX OK1ABC -05")                 # the DX sends someone else a report: we wait
        self.go.set()
        time.sleep(0.5)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(any(h["dir"] == "note" for h in self.st.history))
        self.assertEqual(self.st.qso.sent, 1)            # a skipped slot is no try
        self.decode("DL1XX OK1ABC RR73")                # it ends that QSO: we call again (tail-ending)
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR JN88")

    def test_dx_busy_decoded_during_our_tx_stops_it(self):
        """The DX's report to another station decoded only after our next call started (decodes come 13-17 s after
        their slot): that call is stopped (WSJT-X auto stop) and does not count as a try."""
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(1)
        self.player.dur = 3.0
        self.go.set()
        t = time.time() + 3
        while not (len(self.sent) == 2 and self.player.played[1:]) and time.time() < t:
            time.sleep(0.02)
        self.assertEqual(self.st.qso.sent, 2)
        t0 = time.time()
        self.decode("DL1XX OK1ABC -05")
        self.assertLess(time.time() - t0, 1.0)
        self.assertFalse(self.st.sender.busy)
        self.assertEqual(self.st.sender.result, "stopped")
        self.assertEqual(self.st.qso.sent, 1)
        self.assertTrue(self.st.armed)
        self.assertTrue(any(h["dir"] == "note" and "TX stopped" in h["msg"] for h in self.st.history))
        self.player.dur = 0.15
        self.go.set()
        time.sleep(0.5)
        self.assertEqual(len(self.sent), 2)              # the next slot is skipped too (_dx_busy)

    def test_dx_calls_another_with_grid_we_call_on(self):
        """The DX only calls another station with its grid (no QSO yet, it may not answer): we do not give up."""
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(1)
        self.decode("DL1XX OK1ABC JO70")
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR JN88")
        self.decode("DL1XX OK1ABC R-11")                # now that QSO runs: we wait
        n = len(self.sent)
        time.sleep(0.5)
        self.assertLessEqual(len(self.sent), n + 1)     # at most the slot already on its way

    def test_answer_busy_dx_waits(self):
        self.st.command({"cmd": "answer", "msg": "DL1XX OK1ABC -05", "snr": -7, "time": "12:00:00"})
        time.sleep(0.4)
        self.assertEqual(self.sent, [])
        self.decode("CQ OK1ABC JO70")
        self.wait_sent(1)

    def test_answer_from_the_qso_window(self):
        """A message to us in the QSO window keeps its slot and Audio Hz: answering it goes on from its step."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.st.on_decode({"msg": "OM2AMR DL1XX -05", "snr": -9, "time": "12:00:15", "df": 1777})
        h = [x for x in self.st.history if x["dir"] == "rx"][-1]
        self.assertEqual((h["slot"], h["df"]), ("12:00:15", 1777))
        self.st.command({"cmd": "halt"})
        self.st.command({"cmd": "answer", "msg": h["msg"], "snr": h["snr"], "time": h["slot"], "df": h["df"]})
        self.assertEqual(self.st.qso.message(), "DL1XX OM2AMR R-09")
        self.assertEqual(self.st.parity, 0)

    def finish_qso(self):
        """CQ, OK1ABC answers, RR73 out, its 73 in: QSO done and TX off."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.decode("OM2AMR OK1ABC JO70", -12)
        self.wait_sent(2)
        self.decode("OM2AMR OK1ABC R-05")
        self.wait_sent(3)
        self.decode("OM2AMR OK1ABC 73")
        time.sleep(0.3)
        self.assertEqual(self.st.qso.state, "done")
        self.assertFalse(self.st.armed)

    def test_auto_answer_after_a_qso(self):
        """A station calls us after the QSO ended: answered by itself (TX on), the partner's late 73 is not."""
        self.finish_qso()
        self.decode("OM2AMR OK1ABC 73")
        self.assertFalse(self.st.armed)
        self.st.on_decode({"msg": "OM2AMR LY5J -11", "snr": -7, "time": "12:01:15", "df": 1500})
        self.assertTrue(self.st.armed)
        self.assertEqual(self.st.qso.message(), "LY5J OM2AMR R-07")
        self.assertEqual(self.st.parity, 0)
        self.assertEqual(sum(1 for h in self.st.history if h["msg"] == "OM2AMR LY5J -11"), 1)   # one line, not two
        self.st.command({"cmd": "halt"})

    def test_no_auto_answer_after_halt_or_switched_off(self):
        self.finish_qso()
        self.st.command({"cmd": "halt"})
        self.decode("OM2AMR LY5J -11", t="12:01:15")
        self.assertFalse(self.st.armed)
        self.st.command({"cmd": "cq", "parity": 0})
        self.st.command({"cmd": "auto_answer", "on": False})
        self.st.command({"cmd": "halt"})
        self.st.user_off = False                      # as if TX ended by itself: only the switch keeps it off
        self.decode("OM2AMR LY5J -11", t="12:01:15")
        self.assertFalse(self.st.armed)

    def test_cq_takes_the_first_caller(self):
        """Two stations answer the CQ in one slot: the first decoded one is worked, a bare 73 does not count."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.st.on_decode({"msg": "OM2AMR G4AAA 73", "snr": -3, "time": "12:00:15", "df": 900})
        self.st.on_decode({"msg": "OM2AMR DL1XX JO62", "snr": -9, "time": "12:00:15", "df": 1777})
        self.st.on_decode({"msg": "OM2AMR F5ZZZ JN18", "snr": -1, "time": "12:00:15", "df": 1200})
        self.assertEqual(self.st.qso.message(), "DL1XX OM2AMR -09")
        self.assertEqual(self.st.rx_hz, 1777)
        self.st.command({"cmd": "halt"})

    def test_answer_arms_tx(self):
        """A double click answers with TX off: it switches TX on by itself."""
        self.assertFalse(self.st.armed)
        self.st.command({"cmd": "answer", "msg": "CQ DL1XX JO62", "snr": -9, "time": "12:00:15", "df": 1777})
        self.assertTrue(self.st.armed)
        self.st.command({"cmd": "halt"})

    def test_tx1_report(self):
        self.st.command({"cmd": "skip_grid", "on": True})
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "OK1ABC OM2AMR -07")
        self.decode("OM2AMR OK1ABC R-11")
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR RR73")
        self.assertEqual(self.st.logged[0]["rcvd"], "-11")

    def test_tune(self):
        self.st.command({"cmd": "tune", "on": True})
        time.sleep(0.05)
        self.assertEqual(self.st.kind, "tune")
        self.st.command({"cmd": "tune", "on": False})
        time.sleep(0.3)
        self.assertEqual(self.st.kind, "idle")
        self.assertFalse(self.follow.rig.tx_on)
        self.assertEqual(self.player.played[0], int(ft8qso.TUNE_MAX_S * 12000))


if __name__ == "__main__":
    unittest.main()
