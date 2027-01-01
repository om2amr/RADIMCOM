"""hamlog.py: ADIF in / out, duplicates merged, the followed ADIF read from where it stopped, typed-in QSOs, the call's
earlier QSOs, band and distance helpers. The log and its settings go to a temporary folder.

Run: python -m unittest tests.test_hamlog
"""
import os
import sys
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hamlog  # noqa: E402

REC = "<call:5>DL1AB <gridsquare:4>JO62 <mode:3>FT8 <rst_sent:3>-10 <rst_rcvd:3>-12 <qso_date:8>20261204 <time_on:6>143027 <freq:9>14.075548 <eor>\n"


class HamlogTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ft8 = os.path.join(self.dir, "ft8_qso.adi")
        self.patches = [mock.patch.object(hamlog, "DB_PATH", os.path.join(self.dir, "h.sqlite")),
                        mock.patch.object(hamlog, "CFG_PATH", os.path.join(self.dir, "h.json")),
                        mock.patch.object(hamlog, "OWN_FT8", self.ft8),
                        mock.patch.object(hamlog, "_here", lambda: ((48.69, 17.88), "JN88WQ")),
                        mock.patch.object(hamlog, "my_call", lambda: "OM0ABC")]
        for p in self.patches:
            p.start()
        hamlog._synced[0] = 0.0

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_qrz_refused_login_is_not_repeated(self):
        """QRZ.com blocks after a few wrong logins: the lookups send a refused one once, TEST LOGIN and a new login again."""
        sent, answer = [], {"error": "Username/password incorrect"}

        def get(params):
            sent.append("login" if "username" in params else "call")
            return {"session": dict(answer), "callsign": {"call": "OK1AAA", "fname": "Jan"}}
        self.addCleanup(hamlog._qrz.update, dict(hamlog._qrz))
        hamlog._qrz.update(key="", error="", wait=0.0)
        hamlog.save_cfg(dict(hamlog.load_cfg(), qrz_user="OM0ABC", qrz_password="x"))
        with mock.patch.object(hamlog, "_qrz_get", get):
            for call in ("OK1AAA", "OK1BBB", "OK1CCC"):
                with self.assertRaisesRegex(ValueError, "incorrect"):
                    hamlog.qrz_lookup(call)
            self.assertEqual(sent, ["login"])
            with self.assertRaises(ValueError):
                hamlog.qrz_test()
            self.assertEqual(sent, ["login"] * 2)
            answer.clear()
            answer["key"] = "k"
            hamlog.qrz_test()
            self.assertEqual(hamlog.qrz_lookup("OK1AAA")["data"]["fname"], "Jan")
            self.assertEqual(sent, ["login"] * 3 + ["call"])

    def test_parse_adif(self):
        recs = hamlog.parse_adif("header <adif_ver:5>3.1.4 <eoh>\n" + REC + "<CALL:4>OK1X<MODE:3>SSB<QSO_DATE:8>20261201<TIME_ON:4>1200<EOR>")
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0]["call"], "DL1AB")
        self.assertEqual(recs[1]["time_on"], "1200")

    def test_import_dup_merge(self):
        a, d = hamlog.add_many(hamlog.parse_adif(REC), "A")
        self.assertEqual((a, d), (1, 0))
        # the same QSO from another program, 60 s later and with a name: not added, the name filled in
        other = REC.replace("143027", "143127").replace("<eor>", "<name:4>Hans <eor>")
        a, d = hamlog.add_many(hamlog.parse_adif(other), "B")
        self.assertEqual((a, d), (0, 1))
        r = hamlog.query()["rows"][0]
        self.assertEqual(r["name"], "Hans")
        self.assertEqual(r["band"], "20m")
        self.assertEqual(r["station_callsign"], "OM0ABC")
        self.assertTrue(400 < int(r["distance"]) < 700)       # JN88 → JO62 (Berlin)

    def test_follow_reads_only_new_records(self):
        with open(self.ft8, "w") as f:
            f.write("RADIMCOM FT8 QSO log\n<adif_ver:5>3.1.4 <eoh>\n" + REC)
        self.assertEqual(hamlog.sync(force=True), 1)
        self.assertEqual(hamlog.sync(force=True), 0)
        with open(self.ft8, "a") as f:
            f.write(REC.replace("DL1AB", "G4XYZ").replace("JO62", "IO91"))
            f.write("<call:5>HALF1 <mode:3>FT8")               # a record being written: left for the next read
        self.assertEqual(hamlog.sync(force=True), 1)
        self.assertEqual(hamlog.query()["total"], 2)
        self.assertEqual(hamlog.query()["rows"][0]["source"], "RADIMCOM FT8")

    def test_typed_in_qso_and_call_info(self):
        q = hamlog.save_qso({"call": "om3xyz/p", "qso_date": "20261206", "time_on": "101500", "freq": "3.760", "mode": "SSB",
                             "rst_sent": "59", "rst_rcvd": "57", "name": "Jano", "gridsquare": "JN98"})
        self.assertEqual(q["call"], "OM3XYZ/P")
        self.assertEqual(q["band"], "80m")
        info = hamlog.call_info("OM3XYZ")              # the same base call without /P
        self.assertEqual(info["n"], 1)
        self.assertEqual(info["known"]["name"], "Jano")
        self.assertEqual(info["slots"], ["80m|SSB"])
        hamlog.save_qso(dict(q, comment="edited"), q["id"])
        self.assertEqual(hamlog.query(q="edited")["found"], 1)
        hamlog.delete_qso(q["id"])
        self.assertEqual(hamlog.query()["total"], 0)
        with self.assertRaises(ValueError):
            hamlog.save_qso({"call": "x", "qso_date": "20261206", "time_on": "1015"})

    def test_export_modes(self):
        hamlog.save_qso({"call": "DL1AB", "qso_date": "20261206", "time_on": "1015", "mode": "FT4", "freq": "14.080"})
        text, n = hamlog.export()
        self.assertEqual(n, 1)
        self.assertIn("<mode:4>MFSK", text)
        self.assertIn("<submode:3>FT4", text)
        back = hamlog.parse_adif(text)[0]
        self.assertEqual((back["mode"], back["submode"]), ("MFSK", "FT4"))

    def test_lq8(self):
        """MFSK / LQ8 in the ADIF, back from LoTW / QRZ as DATA / LQ8 it is the same QSO; eQSL gets MFSK alone."""
        q = hamlog.save_qso({"call": "OK1ABC", "qso_date": "20261227", "time_on": "1200", "mode": "LQ8", "freq": "14.0847"})
        text, _ = hamlog.export()
        self.assertIn("<mode:4>MFSK", text)
        self.assertIn("<submode:3>LQ8", text)
        for t in (text, text.replace("<mode:4>MFSK", "<mode:4>DATA")):
            self.assertEqual(hamlog.add_many(hamlog.parse_adif(t), "imp"), (0, 1))
        self.assertEqual(hamlog.query()["rows"][0]["mode"], "LQ8")
        asked = []
        with mock.patch.object(hamlog, "_http", lambda url, **k: asked.append(url) or "Result: 1 out of 1 records added"):
            self.assertEqual(hamlog.eqsl_upload_one({"eqsl_user": "U", "eqsl_password": "P"}, q), "added")
        sent = urllib.parse.unquote_plus(asked[0])
        self.assertIn("<mode:4>MFSK", sent)
        self.assertNotIn("<submode", sent)
        self.assertIn("<qslmsg:34>LQ8 digital mode - https://lq8.org", sent)
        self.assertEqual(q["mode"], "LQ8")                              # the log keeps LQ8
        back = text.replace("<submode:3>LQ8 ", "")                      # from eQSL: MFSK alone, the same QSO
        self.assertEqual(hamlog.add_many(hamlog.parse_adif(back), "imp"), (0, 1))
        self.assertEqual(hamlog.apply_confirmations(hamlog.parse_adif(back), "eQSL"), {"n": 1, "matched": 1, "added": 0})
        r = hamlog.query()["rows"][0]
        self.assertEqual((r["mode"], r["eqsl_qsl_rcvd"]), ("LQ8", "Y"))
        self.assertEqual(hamlog.add_many(hamlog.parse_adif(back.replace("<mode:4>MFSK", "<mode:3>FT8")), "imp"), (1, 0))

    def test_freedv(self):
        hamlog.save_qso({"call": "IW1AWV", "qso_date": "20261226", "time_on": "2155", "mode": "FREEDV", "freq": "3.622"})
        text, _ = hamlog.export()
        self.assertIn("<mode:12>DIGITALVOICE", text)
        self.assertIn("<submode:6>FREEDV", text)
        self.assertEqual(hamlog.add_many(hamlog.parse_adif(text), "imp"), (0, 1))      # back again: the same QSO
        self.assertEqual(hamlog.query()["rows"][0]["mode"], "FREEDV")

    def test_satellite_qso(self):
        q = hamlog.save_qso({"call": "ok1abc", "qso_date": "20261218", "time_on": "1200", "freq": "145.850", "mode": "FM",
                             "sat_name": "so-50", "freq_rx": "436.795", "sat_mode": "v/u"})
        self.assertEqual((q["prop_mode"], q["sat_name"], q["band"], q["band_rx"], q["sat_mode"]), ("SAT", "SO-50", "2m", "70cm", "V/U"))
        text, _ = hamlog.export()
        for tag in ("<prop_mode:3>SAT", "<sat_name:5>SO-50", "<freq_rx:7>436.795", "<band_rx:4>70cm", "<sat_mode:3>V/U"):
            self.assertIn(tag, text)
        # an imported satellite QSO keeps its RX frequency in the columns
        hamlog.add_many(hamlog.parse_adif(text.replace("OK1ABC", "OK2DEF")), "imp")
        self.assertEqual(hamlog.query(q="OK2DEF")["rows"][0]["freq_rx"], "436.795")

    def test_confirmations_and_worked(self):
        hamlog.add_many(hamlog.parse_adif(REC), "JTDX")
        # a LoTW report: our QSO (mode DATA, 2 min off) and one missing from the log
        lotw = ("ARRL Logbook of the World Status Report\n<PROGRAMID:4>LoTW\n<eoh>\n"
                "<CALL:5>DL1AB <BAND:3>20M <MODE:4>DATA <QSO_DATE:8>20261204 <TIME_ON:6>143200 <QSL_RCVD:1>Y <QSLRDATE:10>2026-12-05 "
                "<CQZ:2>14 <DXCC:3>230 <eor>\n"
                "<CALL:5>JA1XX <BAND:3>40M <MODE:3>FT8 <QSO_DATE:8>20261101 <TIME_ON:6>201500 <QSL_RCVD:1>Y <GRIDSQUARE:4>PM95 <eor>\n")
        recs = hamlog.parse_adif(lotw)
        for r in recs:
            r["lotw_qsl_rcvd"] = "Y"
            r.pop("qsl_rcvd")
        res = hamlog.apply_confirmations(recs, "LoTW")
        self.assertEqual((res["matched"], res["added"]), (1, 1))
        r = hamlog.query(q="DL1AB")["rows"][0]
        self.assertEqual((r["lotw_qsl_rcvd"], r["cqz"], r["mode"]), ("Y", "14", "FT8"))   # our mode kept, the zone filled
        self.assertEqual(hamlog.stats()["confirmed"], 2)
        w = {(x[0], x[1]): x for x in hamlog.worked()["rows"]}
        self.assertEqual(w[("DL1AB", "20m")][2:], ["JO62", 1])
        g = hamlog.grids()["grids"]
        self.assertEqual(g["JO62"][:2], [1, 1])
        self.assertEqual(hamlog.grids(band="40m")["grids"].keys(), {"PM95"})

    def test_eqsl_upload_round(self):
        """AUTO UPLOAD sends only the QSOs logged since it was switched on, marks them Y / I, stops at a fatal error."""
        hamlog.add_many(hamlog.parse_adif(REC), "old")                 # logged before AUTO UPLOAD: never sent
        t0 = int(time.time())
        hamlog.save_cfg({**hamlog.load_cfg(), "eqsl_auto": True, "eqsl_since": t0, "eqsl_user": "U", "eqsl_password": "P"})
        now = time.gmtime()
        day, hm = time.strftime("%Y%m%d", now), time.strftime("%H%M%S", now)
        for call, band in (("OK1AA", "20m"), ("OK1BB", "40m"), ("OK1CC", "99m")):
            hamlog.save_qso({"call": call, "qso_date": day, "time_on": hm, "band": band, "mode": "FT8"})
        answers = {"OK1AA": "added", "OK1BB": "dup", "OK1CC": "bad: Warning: Bad Band/Freq: 99M"}
        sent = []

        def up(cfg, row):
            sent.append((row["call"], hamlog._adif_record(row, hamlog.EQSL_FIELDS)))
            return answers[row["call"]]
        inbox = []
        p = mock.patch.object(hamlog, "qsl_download", lambda which: inbox.append(which))
        p.start()
        self.addCleanup(p.stop)
        # only the "time" of hamlog: time.sleep itself is shared, without it the threads left by other tests spin
        no_wait = mock.Mock(wraps=time, sleep=lambda s: None)
        with mock.patch.object(hamlog, "eqsl_upload_one", up), mock.patch.object(hamlog, "time", no_wait):
            res = hamlog.eqsl_upload_round()
            self.assertEqual(inbox, ["eqsl"])                        # the inbox first (never downloaded before)
            self.assertEqual([c for c, _ in sent], ["OK1AA", "OK1BB", "OK1CC"])
            self.assertIn("<mode:3>FT8", sent[0][1])
            self.assertEqual((res["added"], res["dup"], res["bad"], res["queued"]), (1, 1, 1, 0))
            flags = {r["call"]: r["eqsl_qsl_sent"] for r in hamlog.query()["rows"]}
            self.assertEqual(flags, {"OK1AA": "Y", "OK1BB": "Y", "OK1CC": "I", "DL1AB": None})
            sent.clear()
            hamlog.eqsl_upload_round()                                   # nothing left to send
            self.assertEqual(sent, [])
            # an old QSO gets an eQSL received (E): sent, which confirms it
            c = hamlog._db()
            c.execute("UPDATE qso SET eqsl_qsl_rcvd='Y' WHERE call='DL1AB'")
            c.commit()
            c.close()
            answers["DL1AB"] = "added"
            hamlog.eqsl_upload_round()
            self.assertEqual([c for c, _ in sent], ["DL1AB"])
        hamlog.save_qso({"call": "OK1DD", "qso_date": day, "time_on": hm, "band": "20m", "mode": "FT4"})

        def down(cfg, row):
            raise ValueError("eQSL: Error: The system is down until 20:00")
        with mock.patch.object(hamlog, "eqsl_upload_one", down):
            res = hamlog.eqsl_upload_round()
        self.assertIn("down", res["error"])
        self.assertEqual(res["queued"], 1)                               # kept for the next round

    def test_qsos_and_bands_of_a_station_in_the_list(self):
        """Counted over the whole log, whatever the filter; /P belongs to the same station."""
        for i, (call, band) in enumerate((("OK1AA", "20m"), ("OK1AA", "20m"), ("OK1AA/P", "2m"), ("OK1AAB", "40m"))):
            hamlog.save_qso({"call": call, "qso_date": f"2026120{i + 1}", "time_on": "1200", "band": band, "mode": "SSB"})
        self.assertEqual(hamlog.query()["calls"], {"OK1AA": {"20m": 2, "2m": 1}, "OK1AA/P": {"20m": 2, "2m": 1}, "OK1AAB": {"40m": 1}})
        self.assertEqual(hamlog.query(band="2m")["calls"], {"OK1AA/P": {"20m": 2, "2m": 1}})

    def test_helpers(self):
        self.assertEqual(hamlog.band_of(7.074), "40m")
        self.assertEqual(hamlog.band_of(145.5), "2m")
        self.assertEqual(hamlog.band_of(99), "")
        km, az = hamlog.km_az("RE68", (48.69, 17.88))
        self.assertTrue(17000 < km < 18500)
        self.assertEqual(hamlog.km_az("XX", (0, 0)), (None, None))


if __name__ == "__main__":
    unittest.main()
