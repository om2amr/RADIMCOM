"""gnss.py: the log of pocket_trk parsed into satellites, fix, clock drift; the IQ conversion to CS8."""
import os
import socket
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gnss  # noqa: E402

# lines as pocket_trk 0.23 writes them (PocketSDR b7e4013, a recording of 2026-12-22)
CH = "$CH,73.040,11,1,G11,L1CA,11,72.413,41.6,0.176586486,-2540.148,-182457.530,0,1,1,0,0,0.038,0.018,1,223034919,2450,2,11,0,0,0"
SAT = "$SAT,73.040,2026,12,22,13,57,15.000,G11,1,1,41.6,53.9,32.5,0.274"
SAT_UNUSED = "$SAT,73.040,2026,12,22,13,57,15.000,G21,0,1,36.5,82.8,7.8,0.000"
POS = "$POS,{t:.3f},2026,12,22,13,57,15.000,48.676306867,17.855888712,275.398,5,5,36.555,3.964,54.203,{b:.9f}"


class GnssParse(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.g = gnss.Gnss(on_event=lambda k, d: self.events.append((k, d)))

    def test_channel_and_sat(self):
        self.g.parse(CH)
        self.g.parse(SAT)
        self.g.parse(SAT_UNUSED)
        rows = {r["prn"]: r for r in self.g.info()["sats"]}
        self.assertEqual(set(rows), {11, 21})
        r = rows[11]
        self.assertAlmostEqual(r["cn0"], 41.6)
        self.assertEqual(r["fd"], -2540)
        self.assertEqual(r["lock"], 72)
        self.assertTrue(r["nav"])
        self.assertTrue(r["used"])
        self.assertEqual((r["az"], r["el"]), (53.9, 32.5))
        self.assertFalse(rows[21]["used"])
        self.assertIsNone(rows[21]["fd"])            # in the solution's list, not tracked: no Doppler

    def test_fix_and_locator(self):
        self.g.parse(POS.format(t=73.04, b=0.0054))
        fix = self.g.info()["fix"]
        self.assertEqual(fix["loc"][:6], "JN88WQ")
        self.assertEqual(fix["ns"], 5)
        self.assertAlmostEqual(fix["lat"], 48.676307, places=6)
        self.assertEqual(fix["utc"], 1797947835 - gnss.GPS_UTC_S)   # 2026-12-22 13:57:15 GPST

    def test_drift_ppm(self):
        self.assertIsNone(self.g.drift_ppm())
        for k in range(30):                               # +0.42 ppm: the bias grows 0.42 µs a second
            self.g.parse(POS.format(t=47.04 + k, b=0.005437 + 0.42e-6 * k))
        self.assertAlmostEqual(self.g.drift_ppm(), 0.42, places=2)

    def test_signal_lost(self):
        self.g.parse(CH)
        self.g.parse("$LOG,80.000,L1CA,11,SIGNAL LOST (25.0,0.50)")
        self.assertEqual(self.g.info()["sats"], [])

    def test_bad_line_ignored(self):
        self.g.parse("$CH,broken")
        self.g.parse("garbage")
        self.assertEqual(self.g.info()["sats"], [])


class GnssClock(unittest.TestCase):
    def setUp(self):
        self.g = gnss.Gnss()
        self.g.key = (2.048e6, 1575.84e6)
        # blocks of 0.05 s, the first ended at sample 102400 and came at PC time 1000.0
        for n in range(1, 41):
            self.g.marks.append((n * 102400, 1000.0 + 0.05 * (n - 1)))

    def test_pc_time_of_a_sample(self):
        self.assertAlmostEqual(self.g._pc_time(0.5), 1000.45)              # the end of block 10
        self.assertAlmostEqual(self.g._pc_time(0.475), 1000.425)           # half way into block 10
        self.assertIsNone(self.g._pc_time(0.01))                           # in the oldest block: its start unknown
        self.assertIsNone(self.g._pc_time(5.0))                            # not sent yet

    def test_offset_from_pos(self):
        # the epoch 13:57:15.000 GPST tagged in the receiver time (bias 5 ms): GPS time 13:57:14.995
        gpst = 1797947835.0 - 0.005
        self.g.parse(POS.format(t=0.5, b=0.005))
        self.assertAlmostEqual(self.g.pc_off, 1000.45 - (gpst - gnss.GPS_UTC_S), places=6)

    def test_sync_moves_the_clock_back_by_the_offset(self):
        import clocksync
        moved = []
        real = clocksync.adjust
        clocksync.adjust = lambda off: (moved.append(off), ("set directly", None))[1]
        try:
            self.assertFalse(self.g.sync_pc()["ok"])                       # no fix yet
            self.g.parse(POS.format(t=0.5, b=0.005))
            self.g.pc_off = -0.76                                          # the PC is 0.76 s behind
            r = self.g.sync_pc()
        finally:
            clocksync.adjust = real
        self.assertTrue(r["ok"])
        self.assertEqual(moved, [0.76])
        self.assertIsNone(self.g.pc_off)                                   # measured again after the quiet time
        self.assertEqual(self.g.last_sync["how"], "set directly")


class GnssControl(unittest.TestCase):
    def test_not_on_l1(self):
        g = gnss.Gnss()
        g.set_enabled(True)
        g.feed_raw(np.zeros(16, np.uint8), 2.048e6, 1090e6)
        for _ in range(40):
            if g.phase == "not on L1":
                break
            time.sleep(0.05)
        self.assertEqual(g.phase, "not on L1")
        self.assertIsNone(g.proc)
        g.shutdown()

    def test_apply_saves_and_tunes(self):
        g, cfg, tuned = gnss.Gnss(), {}, []
        g.tuner = lambda: tuned.append(1)
        self.assertFalse(g.apply({"other": 1}, cfg))
        self.assertTrue(g.apply({"gnss": True}, cfg))
        self.assertTrue(cfg["gnss"])
        self.assertEqual(tuned, [1])
        self.assertTrue(g.apply({"gnss": False}, cfg))
        self.assertEqual(g.phase, "off")
        g.shutdown()

    def test_sender_cs8(self):
        g = gnss.Gnss()
        a, b = socket.socketpair()
        g.gen = 7
        t = threading.Thread(target=g._sender, args=(a, 7), daemon=True)
        t.start()
        g.q.put((np.array([0, 127, 128, 255], np.uint8), 0.0))               # RTL: unsigned
        g.q.put((np.array([0.5 - 1j, 1 + 0j], np.complex64), 0.0))           # Lime / Airspy: complex
        b.settimeout(2)
        got = b""
        while len(got) < 8:
            got += b.recv(64)
        g.gen = 8
        self.assertEqual(list(np.frombuffer(got[:4], np.int8)), [-128, -1, 0, 127])
        self.assertEqual(list(np.frombuffer(got[4:8], np.int8)), [64, -127, 127, 0])
        a.close(), b.close()


if __name__ == "__main__":
    unittest.main()
