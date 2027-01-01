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

import numpy as np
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
    cfg = {"alc_max": 3, "tune_drive": True}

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
        self.pos = 0                        # samples handed to the card (txaudio.Player.pos)
        self.replaced = []

    def replace(self, audio):
        self.replaced.append(len(audio))

    def play(self, audio, start_at=None, on_done=None):
        self.played.append(len(audio))
        self.pos = 0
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

    def test_tx_on_disarms_mic(self):
        self.st.mic_off = mock.Mock()
        self.st.command({"cmd": "cq", "parity": 0})
        self.st.mic_off.assert_called_once_with()

    def test_cq_qso_logged(self):
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "CQ OM2AMR JN88")
        self.decode("OM2AMR OK1ABC JO70", -12)
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "OK1ABC OM2AMR -12")
        self.decode("OM2AMR DL1XX -03")                       # someone else: not taken over the QSO, it waits
        self.decode("OM2AMR OK1ABC R-05")
        self.wait_sent(4)
        self.assertIn("OK1ABC OM2AMR RR73", self.sent)
        self.assertEqual(self.st.logged[0]["call"], "OK1ABC")
        self.assertEqual(self.st.logged[0]["rcvd"], "-05")
        self.st.pending[0]["t"] -= ft8qso.PENDING_S + 1       # ... long ago: not answered any more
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

    def test_caller_during_a_qso_answered_when_it_gives_up(self):
        """Another station calls us while we call one that does not answer: when we give up, it is answered by AUTO
        ANSWER at once (2026-12-08: F1HSY lost after 5B4AMX)."""
        self.st.set_settings({"device": "CABLE Input", "audio_hz": 1200, "retries": 2})
        self.st.command({"cmd": "answer", "msg": "CQ OK1ABC JO70", "snr": -7, "time": "12:00:00"})
        self.wait_sent(1)
        self.decode("OM2AMR LY5J KO24", t="12:00:30")
        self.assertEqual(self.st.qso.dx, "OK1ABC")                # not taken over the running QSO ...
        self.assertTrue(any("LY5J waits" in h["msg"] for h in self.st.history if h["dir"] == "note"))
        self.wait_sent(2)
        self.go.set()                                            # ... OK1ABC given up: LY5J answered
        t = time.time() + 3
        while self.st.qso.dx != "LY5J" and time.time() < t:
            time.sleep(0.02)
        self.assertEqual(self.st.qso.dx, "LY5J")
        self.assertTrue(self.st.armed)
        self.st.command({"cmd": "halt"})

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

    def _report_going_again(self):
        """CQ, F1POK answers, our report goes, then goes again (3 s long) before its R-15 is decoded."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.decode("OM2AMR F1POK JN27", -10, t="12:00:15")
        self.wait_sent(2)
        self.assertEqual(self.sent[-1], "F1POK OM2AMR -10")
        self.player.dur = 3.0
        self.go.set()
        t = time.time() + 3
        while not (len(self.sent) == 3 and self.player.played[2:]) and time.time() < t:
            time.sleep(0.02)
        self.assertEqual(self.sent[-1], "F1POK OM2AMR -10")    # the report again: R-15 not decoded yet

    def test_late_report_switches_our_tx(self):
        """The partner's R-15 decoded only after our report went out again (seen 2026-12-08 with F1POK, -24 dB): the
        rest of the transmission becomes RR73, PTT stays on (WSJT-X m_restart)."""
        self._report_going_again()
        keys = list(self.follow.keys)
        self.player.pos = int(1.5 * 12000)                    # 1.5 s of the report handed to the card
        self.decode("OM2AMR F1POK R-15", -24, t="12:00:45")   # ... now, during our slot
        self.assertTrue(self.st.sender.busy)                   # not stopped ...
        self.assertEqual(self.follow.keys, keys)               # ... PTT not touched
        self.assertEqual(self.player.replaced, [int(79 * 0.16 * 12000)])
        self.assertEqual(self.st.sender.message, "F1POK OM2AMR RR73")
        self.assertEqual(self.st.qso.sent, 1)                  # RR73 counted as sent, logged
        self.assertIsNotNone(self.st.qso.log)
        self.assertTrue(any(h["dir"] == "note" and "TX switched" in h["msg"] for h in self.st.history))
        self.player.dur = 0.15
        self.wait_sent(4, timeout=8.0)
        self.assertEqual(self.sent[-1], "F1POK OM2AMR RR73")   # its repeat in the next slot

    def test_too_late_to_switch(self):
        """Most of the report went out already (RR73 differs from it from ~4 s on): it plays on, RR73 next slot."""
        self._report_going_again()
        self.player.pos = int(8.0 * 12000)
        self.decode("OM2AMR F1POK R-15", -24, t="12:00:45")
        self.assertTrue(self.st.sender.busy)
        self.assertEqual(self.player.replaced, [])
        self.assertEqual(self.st.sender.message, "F1POK OM2AMR -10")
        self.player.dur = 0.15
        self.wait_sent(4)
        self.assertEqual(self.sent[3], "F1POK OM2AMR RR73")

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

    def test_clear_window(self):
        """CLR: a running QSO stays; one that ended is not shown any more, but its late 73 is still not answered."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.st.clear_window()
        self.assertEqual(self.st.status()["state"], "cq")
        self.assertTrue(self.st.armed)
        self.finish_qso()
        self.assertEqual(self.st.status()["dx"], "OK1ABC")
        self.st.clear_window()
        s = self.st.status()
        self.assertEqual(s["history"], [])
        self.assertNotIn("dx", s)
        self.assertEqual(s["n_logged"], 1)
        self.decode("OM2AMR OK1ABC 73")
        self.assertFalse(self.st.armed)
        self.st.on_decode({"msg": "OM2AMR LY5J -11", "snr": -7, "time": "12:01:15", "df": 1500})
        self.assertEqual(self.st.status()["dx"], "LY5J")    # the next QSO is shown again
        self.st.command({"cmd": "halt"})

    def test_auto_cq_again_after_a_qso(self):
        """AUTO CQ: CQ at once, a QSO, its 73: CQ again (CQ DX kept); 5 min by default instead of the watchdog."""
        self.assertEqual(self.st.cfg["auto_cq_min"], 5)
        self.st.command({"cmd": "cq", "dx": True, "parity": 0})
        self.st.command({"cmd": "auto_cq", "on": True})
        self.assertTrue(self.st.status()["auto_cq"]["on"])
        self.assertAlmostEqual(self.st.status()["auto_cq"]["left"], 300, delta=2)
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "CQ DX OM2AMR JN88")
        self.decode("OM2AMR W1ABC FN42", -12)
        self.wait_sent(2)
        self.decode("OM2AMR W1ABC R-05")
        self.wait_sent(3)
        self.assertEqual(self.sent[-1], "W1ABC OM2AMR RR73")
        self.decode("OM2AMR W1ABC 73")
        self.assertTrue(self.st.armed)                  # CQ again
        self.wait_sent(4)
        self.assertEqual(self.sent[-1], "CQ DX OM2AMR JN88")
        self.st.last_action -= 3600                     # no watchdog while AUTO CQ runs
        self.wait_sent(5)
        self.assertTrue(self.st.armed)
        self.st.command({"cmd": "halt"})
        self.assertFalse(self.st.status()["auto_cq"]["on"])

    def test_callers_at_once_worked_one_by_one(self):
        """Three stations answer one CQ: the first is worked, the other two are queued and answered one after the other
        as QSOs end, also 4 min later; one heard more than 5 min ago is left out."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        for c, g in (("OK1ABC", "JO70"), ("LY5J", "KO24"), ("SP9X", "KN09"), ("DL1XX", "JO31")):
            self.decode(f"OM2AMR {c} {g}", -12)
        self.assertEqual(self.st.qso.dx, "OK1ABC")
        self.assertEqual([p["call"] for p in self.st.pending], ["LY5J", "SP9X", "DL1XX"])
        self.decode("OM2AMR LY5J KO24", -9)                   # it calls again: keeps its place, no second entry
        self.assertEqual([p["call"] for p in self.st.pending], ["LY5J", "SP9X", "DL1XX"])
        self.st.pending[1]["t"] -= 240                        # SP9X: 4 min ago, still answered
        self.st.pending[2]["t"] -= ft8qso.PENDING_S + 1       # DL1XX: over 5 min, moved on
        self.wait_sent(2)
        self.decode("OM2AMR OK1ABC R-05")
        self.wait_sent(3)
        self.decode("OM2AMR OK1ABC 73")
        self.assertEqual(self.st.qso.dx, "LY5J")              # the next caller at once
        self.assertEqual(self.st.qso.message(), "LY5J OM2AMR -09")
        self.wait_sent(4)
        self.decode("OM2AMR LY5J R-11", t="12:00:15")
        self.wait_sent(5)
        self.decode("OM2AMR LY5J 73", t="12:00:15")
        self.assertEqual(self.st.qso.dx, "SP9X")
        self.assertEqual(self.st.pending, [])                 # DL1XX timed out
        self.st.command({"cmd": "halt"})

    def test_auto_cq_after_giving_up_and_time_out(self):
        self.st.set_settings({"retries": 1})
        self.st.command({"cmd": "auto_cq", "on": True, "parity": 0})
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "CQ OM2AMR JN88")
        self.decode("OM2AMR OK1ABC JO70", -12)
        self.wait_sent(2)                               # the report once, no answer: given up ...
        self.wait_sent(3)
        self.assertEqual(self.sent[2], "CQ OM2AMR JN88")   # ... CQ again in the same slot
        self.st.auto_cq_until = time.time() - 1        # time out: the CQ ends, AUTO CQ off
        self.go.set()
        time.sleep(0.5)
        self.assertFalse(self.st.armed)
        st = self.st.status()
        self.assertFalse(st["auto_cq"]["on"])
        self.assertIn("AUTO CQ off after 5 min", st["why_off"])

    def test_auto_cq_and_hunt_exclusive(self):
        self.st.hunter = mock.Mock(on=False)
        self.st.command({"cmd": "auto_cq", "on": True, "parity": 0})
        self.st.hunter.on = True
        self.st.command({"cmd": "hunt", "on": True})
        self.assertFalse(self.st.auto_cq_on())

    def test_auto_answer_during_the_courtesy_rr73(self):
        """The QSO is logged at the first RR73, which then goes once more: a new caller in that time is answered, not
        dropped as a stray message of the QSO (2026-12-07: UT8SQ after IU5HIU)."""
        self.st.command({"cmd": "cq", "parity": 0})
        self.wait_sent(1)
        self.decode("OM2AMR OK1ABC JO70", -12)
        self.wait_sent(2)
        self.decode("OM2AMR OK1ABC R-05")
        self.wait_sent(3)                               # RR73 out: logged, no 73 from it yet
        self.assertEqual(self.st.qso.state, "rr73")
        self.assertIsNotNone(self.st.qso.log)
        self.st.on_decode({"msg": "OM2AMR LY5J KO24", "snr": -7, "time": "12:01:15", "df": 1500})
        self.assertEqual(self.st.qso.dx, "LY5J")
        self.assertTrue(self.st.armed)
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

    def test_too_much_alc(self):
        """ALC over 3 in a message: less level at once, and the next message starts with it."""
        s = self.st._sender()
        self.st.guard.clock = iter(range(100)).__next__
        self.assertFalse(self.st.alc_reading(9))            # nothing on the air
        busy = type("S", (), {"busy": True, "message": "CQ OM2AMR JN88", "player": s.player})()
        self.st.sender = busy
        self.st.follow.cat = type("C", (), {"note": lambda *a: None})()
        for alc in (3, 3, 5, 5):
            self.assertTrue(self.st.alc_reading(alc))
        self.assertEqual((self.st.guard.cut(), s.player.trim_db), (1.0, -1.0))
        busy.message = "TUNE"
        self.assertFalse(self.st.alc_reading(9))
        self.st.sender = s
        self.st._sender()
        self.assertEqual(self.st.player_key[1], self.st.cfg["gain_db"] - 1.0)
        self.st._sender(guard=False)                        # TUNE: the set level
        self.assertEqual(self.st.player_key[1], self.st.cfg["gain_db"])

    def test_tune_finds_drive_in_mid_band(self):
        """TX at the edge of the radio's passband: TUNE looks for DRIVE at 1 kHz all the same (seen 2026-12-28 at 2700 Hz)."""
        class Auto:
            apply, stopped = None, False

            def start(self, apply, over=None):
                self.apply, self.over = apply, over

            def stop(self):
                self.stopped = True

        auto, sent = Auto(), []
        self.st.auto = auto
        self.st.cfg["audio_hz"] = 2600
        s = self.st._sender()
        s.play = lambda audio, *a, **k: sent.append(audio)
        self.st._tune()
        x = sent[0][:s.player.rate]                         # 1 s: 1 bin = 1 Hz
        self.assertEqual(int(np.argmax(np.abs(np.fft.rfft(x)))), 1000)
        auto.apply(-6.0)                                    # the level is moved in the tone that plays
        self.assertEqual(s.player.trim_db, -6.0)
        self.st._tune_done("stopped")
        self.assertTrue(auto.stopped)
        auto.apply = None
        self.st.follow.cfg = {"alc_max": 3, "tune_drive": False}    # TUNE SETS DRIVE off: the tone only
        self.st._tune()
        self.assertEqual(len(sent), 2)
        self.assertIsNone(auto.apply)

    def test_tune_ends_after_the_search(self):
        class Auto:
            over, state = None, {}

            def start(self, apply, over=None):
                self.over = over

            def stop(self):
                pass

        def until(ok):
            end = time.monotonic() + 3
            while not ok() and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(ok())

        auto = self.st.auto = Auto()
        radio = self.follow.radio = {"high_swr": True}
        with unittest.mock.patch.multiple(ft8qso, TUNE_SHOW_S=0.05, TUNE_SWR_S=0.05):
            for proto in ("FT8", "LQ8"):
                with self.subTest(proto), unittest.mock.patch.object(self.st, "_lq8", lambda: proto == "LQ8"):
                    radio["high_swr"], auto.over = True, None
                    self.st.command({"cmd": "tune", "on": True})
                    until(lambda: auto.over)
                    threading.Thread(target=auto.over, daemon=True).start()
                    time.sleep(0.25)
                    self.assertEqual(self.st.kind, "tune")          # HIGH SWR: the tuner still works
                    radio["high_swr"] = False
                    until(lambda: self.st.kind == "idle" and not self.st.sender.busy)
                    self.assertFalse(self.follow.rig.tx_on)
                    old = auto.over
                    auto.over = None
                    self.st.command({"cmd": "tune", "on": True})
                    until(lambda: auto.over)
                    old()                                           # the end of the TUNE before does not touch this one
                    self.assertEqual(self.st.kind, "tune")
                    self.st.command({"cmd": "tune", "on": False})
                    until(lambda: not self.st.sender.busy)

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
