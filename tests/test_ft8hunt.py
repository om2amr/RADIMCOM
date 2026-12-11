"""ft8hunt.py: country / continent of a call, the CQ DX rule (and its memory: the RR73 of a CQ DX station later), the
log's NEW DXCC / BAND / GRID / CALL, the clean TX frequency, and HUNT picking a CQ, answering it split and logging the
QSO logged (fake radio and sound card of tests.test_ft8qso, nothing transmitted).

Run: python -m unittest tests.test_ft8hunt
"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ft8hunt  # noqa: E402
import ft8qso  # noqa: E402
import ft8tx  # noqa: E402
from tests import test_ft8qso as base  # noqa: E402


class TestCountry(unittest.TestCase):
    def test_continents(self):
        for call, cont in (("OM3ABC", "EU"), ("EA8ABC", "AF"), ("UA9ABC", "AS"), ("R9XX", "AS"), ("UA3ABC", "EU"),
                           ("W1AW", "NA"), ("TA1ABC", "EU"), ("TA2ABC", "AS"), ("CT3ABC", "AF"), ("CT1ABC", "EU"),
                           ("JA1ABC", "AS"), ("VK2ABC", "OC"), ("PY2ABC", "SA"), ("G4ABC", "EU"), ("OX3XR", "NA")):
            self.assertEqual(ft8hunt.continent(call), cont, call)
        self.assertEqual(ft8hunt.dxcc_key("EA8/OM3ABC"), "Canary Islands")
        self.assertEqual(ft8hunt.dxcc_key("OM3ABC/P"), "Slovakia")


class TestDxRule(unittest.TestCase):
    def test_cq_refusal(self):
        r = ft8hunt.cq_refusal
        self.assertIn("in EU like us", r("DX", "DL1ABC", 600, "OM2AMR"))
        self.assertIn("in EU like us", r("DX", "CT1ABC", 2300, "OM2AMR"))     # far, but Europe
        self.assertIn("only 1100 km", r("DX", "3V8ABC", 1100, "OM2AMR"))      # Africa, but near
        self.assertEqual(r("DX", "JA1ABC", 9000, "OM2AMR"), "")
        self.assertEqual(r("DX", "EA8ABC", 3300, "OM2AMR"), "")
        self.assertIn("CQ NA only", r("NA", "W1AW", 7000, "OM2AMR"))
        self.assertEqual(r("EU", "W1AW", 7000, "OM2AMR"), "")
        self.assertEqual(r("POTA", "DL1ABC", 600, "OM2AMR"), "")
        self.assertEqual(r("TEST", "DL1ABC", 600, "OM2AMR"), "")              # a double click: fine
        self.assertIn("CQ TEST", r("TEST", "DL1ABC", 600, "OM2AMR", strict=True))   # HUNT: not

    def test_dx_list_remembers(self):
        now = [1000.0]
        dx = ft8hunt.DxList(lambda: now[0])
        dx.feed("CQ DX DL1ABC JO62", 600, "OM2AMR")
        dx.feed("CQ DX JA1ABC PM95", 9000, "OM2AMR")
        self.assertIn("CQ DX", ft8hunt.dx_refusal("OK1XYZ DL1ABC RR73", None, "OM2AMR", dx))   # tail-ending: no
        self.assertIn("CQ DX", ft8hunt.dx_refusal("CQ DL1ABC JO62", None, "OM2AMR", dx))
        self.assertEqual(ft8hunt.dx_refusal("OM2AMR DL1ABC -10", None, "OM2AMR", dx), "")      # it calls us: fine
        self.assertEqual(ft8hunt.dx_refusal("OK1XYZ JA1ABC RR73", None, "OM2AMR", dx), "")
        now[0] += ft8hunt.DX_KEEP_S + 1
        self.assertEqual(ft8hunt.dx_refusal("OK1XYZ DL1ABC RR73", None, "OM2AMR", dx), "")


class TestWorked(unittest.TestCase):
    def test_need(self):
        d = tempfile.mkdtemp()
        db = os.path.join(d, "hamlog.sqlite")
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE qso (call TEXT, band TEXT, gridsquare TEXT)")
        c.executemany("INSERT INTO qso VALUES (?, ?, ?)", [("DL1ABC", "20m", "JO62QM"), ("OK1ABC", "40m", "JO70"),
                                                          ("JA1ABC", "40m", "PM95")])
        c.commit()
        c.close()
        w = ft8hunt.Worked(db, os.path.join(d, "none.adi"))
        w.load()
        self.assertEqual(w.need("DL1ABC", "JO62", "20m"), "b4")
        self.assertEqual(w.need("DL2XYZ", "JO62", "20m"), "call")
        self.assertEqual(w.need("DL2XYZ", "JO31", "20m"), "grid")
        self.assertEqual(w.need("OK1ABC", "JO70", "20m"), "band")        # Czechia not yet on 20 m
        self.assertEqual(w.need("VK2ABC", "QF56", "20m"), "dxcc")
        self.assertEqual(w.need("DL1ABC", "JO62", "40m"), "band")
        self.assertEqual(w.need("JA2XYZ", "PM95", "40m"), "call")


class TestOccupancy(unittest.TestCase):
    def test_choose(self):
        now = [0.0]
        o = ft8hunt.Occupancy(lambda: now[0])
        busy = [b for f0 in range(int(ft8hunt.ft8tx.TX_AUTO_MIN), int(ft8hunt.ft8tx.TX_AUTO_MAX) - 150, 100)   # the top 150 Hz never
                for b in range(int(f0 / 6.25), int(f0 / 6.25) + 8)]                            # busy: a place to move to
        busy = [b for b in busy if not 1580 <= b * 6.25 <= 1700]        # 1500..1700 Hz: only one slot ago ...
        for k in range(8):                                                # 4 slots of each parity
            row = bytearray(ft8hunt.NBINS)
            for b in busy:
                row[b] = 40
            for _ in range(10):
                now[0] += 1.5
                o.on_row(bytes(row), False, k % 2)
            o.on_row(bytes(ft8hunt.NBINS), True, (k + 1) % 2)
        hz, quiet = o.choose(0, 1000)
        self.assertTrue(1562 <= hz <= 1631, hz)                           # ... the only gap: 50 Hz + 12.5 Hz guards
        self.assertGreater(quiet, 0)
        now[0] += ft8hunt.CLEAN_S + 1
        o.on_row(bytes(ft8hunt.NBINS), True, 0)
        self.assertEqual(o.choose(0, 1612)[0], 1612)                      # clean long enough: stays
        o.on_decode(1612, 0)
        self.assertNotEqual(o.choose(0, 1612)[0], 1612)                   # someone decoded there: moves
        self.assertEqual(o.choose(0, 1612, auto=False)[0], 1612)          # AUTO Hz off: stays anyway
        self.assertEqual(o.choose(0, 1612, retry=True, auto=False)[0], 1612)

    def test_retry_looks_at_the_other_parity(self):
        now = [10000.0]
        o = ft8hunt.Occupancy(lambda: now[0])
        o.since = 0.0
        o.last[:] = 0.0                                                   # all quiet for long in both parities
        self.assertEqual(o.choose(0, 1500, retry=True)[0], 1500)
        o.on_decode(1490, 1)                                              # a station in the OTHER parity on us
        self.assertEqual(o.choose(0, 1500)[0], 1500)                      # a new call: our parity quiet, stays
        hz = o.choose(0, 1500, retry=True)[0]                             # no answer: its partner is over us
        self.assertTrue(hz >= 1490 + 50 + 6.25 or hz + 50 + 6.25 <= 1490, hz)   # beside its 50 Hz + guard
        now[0] += ft8hunt.RETRY_OTHER_S + 1
        self.assertEqual(o.choose(0, 1500, retry=True)[0], 1500)          # quiet there again: stays


class TestHunt(base.TestStation):
    """HUNT on the fake station of tests.test_ft8qso (shortened slots)."""

    def setUp(self):
        super().setUp()
        db = os.path.join(self.dir, "hamlog.sqlite")
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE qso (call TEXT, band TEXT, gridsquare TEXT)")
        c.executemany("INSERT INTO qso VALUES (?, ?, ?)", [("DL1ABC", "20m", "JO62"), ("DL5XX", "20m", "JO31")])
        c.commit()
        c.close()
        self.h = ft8hunt.Hunter(self.st, db)
        self.st.hunter = self.h
        self.h.occ.since = time.time() - 120
        self.decoder._km = lambda call: {"DL7DX": 500, "JA1ABC": 9000}.get(call)

    def slot_text(self, k):
        return time.strftime("%H:%M:%S", time.gmtime(k * 15))

    def test_double_click_cq_dx_refused_once(self):
        k = int(time.time() // 15)
        body = {"cmd": "answer", "msg": "CQ DX DL7DX JO62", "snr": -5, "time": self.slot_text(k)}
        with self.assertRaisesRegex(ValueError, "CQ DX and is in EU"):
            self.st.command(body)
        self.st.command(body)                                    # again: called anyway
        self.assertEqual(self.st.qso.dx, "DL7DX")

    def test_hunt_picks_the_rarer_country_first(self):
        self.h.on = True
        self.h.until = time.time() + 600
        self.h.worked.load()
        self.h._logged = self.st.n_logged
        k = int(time.time() // 15)
        t = self.slot_text(k - 4)
        for c in ("JA1AAA", "JA2BBB", "JA3CCC", "JA4DDD"):              # Japan heard often, Mongolia once
            self.st.on_decode({"msg": f"CQ {c} PM95", "snr": -10, "time": t, "df": 500})
        t = self.slot_text(k)
        self.st.on_decode({"msg": "CQ JA1ABC PM95", "snr": 5, "time": t, "df": 1900})
        self.st.on_decode({"msg": "CQ JT1CO ON48", "snr": -19, "time": t, "df": 1500})
        self.h.tick(k)
        self.assertEqual(self.st.qso.dx, "JT1CO")                # both NEW DXCC: the rarer before the stronger
        self.assertIn("1 heard / 7 d", self.h.note)

    def test_hunt_priority_from_settings(self):
        self.h.on = True
        self.h.until = time.time() + 600
        self.h.worked.load()
        self.h._logged = self.st.n_logged
        k = int(time.time() // 15)

        def pick(order, by, slot):
            self.st.cfg = ft8qso.clean({"hunt_order": order, "hunt_by": by}, self.st.cfg)
            self.st.qso, self.st.armed, self.h.tried = None, False, {}   # the last call given up
            t = self.slot_text(slot)
            for msg, snr in (("CQ DL5XY JO31", 9), ("CQ JA1ABC PM95", 5), ("CQ JT1CO ON48", -19)):
                self.st.on_decode({"msg": msg, "snr": snr, "time": t, "df": 1500,
                                   "km": self.decoder._km(msg.split()[-1])})
            self.h.tick(slot)
            return self.st.qso.dx if self.st.qso else None

        self.assertEqual(pick("dxcc,call", "snr", k), "JA1ABC")       # NEW DXCC, the stronger first
        self.assertEqual(pick("dxcc,call", "km", k + 1), "JA1ABC")    # ... the farther first (Japan > Mongolia)
        self.assertEqual(pick("call,dxcc", "rare", k + 2), "DL5XY")   # NEW CALL set before NEW DXCC
        self.assertIsNone(pick("band", "rare", k + 3))                # only NEW BAND: none of them
        with self.assertRaises(ValueError):
            ft8qso.clean({"hunt_order": ""}, self.st.cfg)
        with self.assertRaises(ValueError):
            ft8qso.clean({"hunt_order": "dxcc,dxcc"}, self.st.cfg)
        with self.assertRaises(ValueError):
            ft8qso.clean({"hunt_by": "loud"}, self.st.cfg)

    def test_hunt_skips_calls_of_the_list(self):
        path = os.path.join(self.dir, "ft8_hunt_skip.json")
        self.h.skip_path = path
        self.h.on = True
        self.h.until = time.time() + 600
        self.h.worked.load()
        self.h._logged = self.st.n_logged
        self.st.command({"cmd": "hunt_skip", "call": "<JA1ABC>", "on": True})
        self.assertEqual(ft8hunt.Hunter(self.st, os.path.join(self.dir, "x.sqlite"), skip_path=path).skip, {"JA1ABC"})
        self.assertEqual(self.st.status()["hunt"]["skip"], ["JA1ABC"])
        k = int(time.time() // 15)
        t = self.slot_text(k)
        self.st.on_decode({"msg": "CQ JA1ABC PM95", "snr": 5, "time": t, "df": 1900})
        self.st.on_decode({"msg": "CQ JT1CO ON48", "snr": -19, "time": t, "df": 1500})
        self.h.tick(k)
        self.assertEqual(self.st.qso.dx, "JT1CO")                # JA1ABC is on the list
        with self.assertRaises(ValueError):
            self.st.command({"cmd": "hunt_skip", "call": "CQ", "on": True})
        self.st.command({"cmd": "hunt_skip", "call": "*", "on": False})
        self.assertEqual(self.h.skip, set())

    def test_hunt_hears_our_slot_before_a_new_call(self):
        """Our last TX was in the slot before (the parity the answer would go in): that slot was not heard, HUNT waits;
        one heard slot of it later the call goes."""
        self.h.on = True
        self.h.until = time.time() + 600
        self.h.worked.load()
        self.h._logged = self.st.n_logged
        k = int(time.time() // 15)
        self.st.last_tx_slot = k - 1
        self.st.on_decode({"msg": "CQ JA1ABC PM95", "snr": 5, "time": self.slot_text(k), "df": 1900})
        self.h.tick(k)
        self.assertIsNone(self.st.qso)
        self.assertIn("listening to our slot", self.h.note)
        self.st.last_tx_slot = k - 2
        self.st.on_decode({"msg": "CQ JA1ABC PM95", "snr": 5, "time": self.slot_text(k), "df": 1900})
        self.h.tick(k)
        self.assertEqual(self.st.qso.dx, "JA1ABC")

    def test_rarity_merges_processes(self):
        path = os.path.join(self.dir, "ft8_rarity.json")
        a, b = ft8hunt.Rarity(path), ft8hunt.Rarity(path)
        a.feed("CQ JT1CO ON48")
        b.feed("CQ JT1AB ON48")
        a.save()
        b.save()                                                 # b does not overwrite a's call
        self.assertEqual(ft8hunt.Rarity(path).count("JT1XX"), 2)
        self.assertEqual(ft8hunt.Rarity(path).count("QQ0QQ"), ft8hunt.RARE_UNKNOWN)

    def test_hunt_picks_new_dxcc_split_and_logs_a(self):
        self.h.on = True                                         # start() without its thread: tick() by hand
        self.h.until = time.time() + 600
        self.h.worked.load()
        self.h._logged = self.st.n_logged
        k = int(time.time() // 15)
        t = self.slot_text(k)
        for msg, snr, df in (("CQ DL1ABC JO62", 0, 700), ("CQ DL5XY JO31", -3, 900),   # worked / new call (grid worked)
                             ("CQ DX DL7DX JO62", 5, 1100),                            # CQ DX, Europe: not
                             ("CQ JA1ABC PM95", -18, 1900), ("CQ TEST OK1TS JO70", 9, 2100)):
            self.st.on_decode({"msg": msg, "snr": snr, "time": t, "df": df, "km": self.decoder._km(msg.split()[-2])})
        self.h.tick(k)
        self.assertEqual(self.st.qso.dx, "JA1ABC")               # NEW DXCC before the stronger NEW CALL
        self.assertIn("NEW DXCC JA1ABC", self.h.note)
        self.assertEqual(self.st.rx_hz, 1900)                    # listening on its frequency ...
        self.assertNotEqual(self.st.cfg["audio_hz"], 1900)       # ... transmitting apart (SYNC is on)
        self.wait_sent(1)
        self.assertEqual(self.sent[0], "JA1ABC OM2AMR JN88")
        p = 1 - ft8tx.slot_parity(k * 15)
        t2 = self.slot_text(k + 2 if p == (k + 1) % 2 else k + 1)
        self.st.on_decode({"msg": "OM2AMR JA1ABC -15", "snr": -17, "time": t2, "df": 1900})
        self.wait_sent(2)
        self.st.on_decode({"msg": "OM2AMR JA1ABC RR73", "snr": -17, "time": t2, "df": 1900})
        self.wait_sent(3)
        time.sleep(0.4)
        with open(self.st.adif_path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("<call:6>JA1ABC", text)
        self.assertNotIn("<comment:", text)                    # HUNT QSOs carry no comment
        self.assertTrue(self.st.hunt_free())
        self.h.tick(k + 4)                                       # the QSO is counted, the log read again
        self.assertEqual(self.h.n_qso, 1)
        self.assertEqual(self.h.worked.need("JA1ABC", "PM95", "20m"), "b4")
        self.h.stop()


if __name__ == "__main__":
    unittest.main()
