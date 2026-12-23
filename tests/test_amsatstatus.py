"""amsatstatus: AMSAT status of the satellites and our report, against a stand-in for the AMSAT API (nothing is sent out).

Run: python -m unittest tests.test_amsatstatus
"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amsatstatus as a  # noqa: E402

SATS = {7530: {"name": "OSCAR 7 (AO-7)"}, 25544: {"name": "ISS (ZARYA)"}, 62391: {"name": "LASARSAT"},
        64890: {"name": "GEOSCAN 2 (RS92S2)"}, 1: {"name": "TWIN (RS1S)"}, 2: {"name": "TWIN B (RS1S)"}}
CAT = [("AO-7_[V/a]", 7530), ("AO-7_[U/v]", 7530), ("ISS_[Crew]", 25544), ("LASARsat_[UHF_Digi]", None),
       ("RS92S2_[SSDV]", None), ("RS1S_[FM]", None), ("GONE_[FM]", 99999)]


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TestHeader(unittest.TestCase):
    def test_user_agent(self):
        answer = mock.MagicMock()
        answer.__enter__.return_value = mock.Mock(read=lambda n: b'{"data": []}', headers={})
        with mock.patch.object(a.urllib.request, "urlopen", return_value=answer) as u:
            a._request("catalog.php")
        self.assertRegex(u.call_args[0][0].get_header("User-agent"), r"^RADIMCOM/\S+ \(\+https://github\.com/om2amr/RADIMCOM\)$")


class TestAmsatStatus(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls, self.now = [], int(time.time())
        self.rows = [("AO-7_[V/a]", "Heard", 600), ("AO-7_[U/v]", "Not Heard", 1200), ("LASARsat_[UHF_Digi]", "Telemetry Only", 60)]
        self.me = {"callsign": "N0CALL", "locator": "JN88WQ"}
        for p in (mock.patch.object(a, "PATH", os.path.join(tmp.name, "s.json")),
                  mock.patch.object(a, "_state", {"mtime": None, "d": None, "last_try": 0.0, "error": "", "view": None, "view_key": None}),
                  mock.patch.object(a, "_request", self.request), mock.patch.object(a.sattrack, "satellites", lambda: SATS),
                  mock.patch.object(a.station, "load", lambda: self.me),
                  mock.patch.object(a.station, "callsign", lambda: self.me["callsign"])):
            p.start()
            self.addCleanup(p.stop)

    def report(self, name, report, ago):
        return {"name": name, "observation_time": iso(self.now - ago), "report": report, "callsign": "W1AW", "grid_square": None}

    def request(self, path, body=None):
        self.calls.append((path, body))
        if body is not None:
            return {"data": {k: body[k] for k in ("name", "observation_time", "report", "callsign", "grid_square")}}
        if path == "catalog.php":
            return {"data": [{"name": n, "display_name": n.replace("_", " "), "norad_cat_id": i} for n, i in CAT]}
        if "cursor" not in path:         # two pages
            return {"data": [self.report(*self.rows[0])], "meta": {"next_cursor": "X", "since": iso(0)}}
        return {"data": [self.report(*r) for r in self.rows[1:]], "meta": {"next_cursor": None}}

    def test_status(self):
        d = a.load()
        self.assertIs(d["not_heard"], True)                                # the page enables NOT HEARD only with this
        self.assertEqual(set(d["sats"]), {7530, 25544, 62391, 64890})      # by number, by name; two TWINs: not guessed
        self.assertEqual({k: d["sats"][7530][k] for k in ("st", "h", "t", "n", "last")},
                         {"st": "mixed", "h": 1, "t": 0, "n": 1, "last": self.now - 600})
        self.assertEqual(d["sats"][62391]["st"], "tlm")
        self.assertEqual(d["sats"][25544]["st"], "")
        self.assertEqual([r["name"] for r in a.reports(7530)], ["AO-7 [V/a]", "AO-7 [U/v]"])
        self.assertEqual(len(self.calls), 3)                               # catalog + 2 pages, then from the file
        self.assertEqual([a.status(*x) for x in ((3, 0, 1), (0, 2, 1), (0, 0, 1), (0, 0, 0))], ["heard", "tlm", "not", ""])

    def test_offline(self):
        with mock.patch.object(a, "_request", side_effect=OSError("offline")) as r:
            d = a.load()
            a.load()
            self.assertEqual(r.call_count, 1)                              # not again at once
        self.assertEqual((d["sats"], d["fetched"], d["error"]), ({}, None, "offline"))

    def test_submit(self):
        a.load()
        self.calls.clear()
        t = self.now - 120
        sent = a.submit("AO-7_[V/a]", t)
        self.assertEqual(self.calls, [("reports.php", {"name": "AO-7_[V/a]", "report": "Heard", "callsign": "N0CALL",
                                                      "grid_square": "JN88WQ", "observation_time": iso(t)})])
        self.assertEqual((sent["call"], sent["t"]), ("N0CALL", t))
        a.submit("AO-7_[V/a]", t)                                          # the same 15 minutes: a correction
        self.assertEqual([r["call"] for r in a.reports(7530)], ["N0CALL", "W1AW", "W1AW"])
        self.assertEqual(a.load()["sats"][7530]["h"], 2)
        a.submit("ISS_[Crew]", t)
        self.assertEqual(self.calls[-1][1]["report"], "Crew Active")
        a.submit("ISS_[Crew]", t, heard=False)                             # corrects the one before
        self.assertEqual(self.calls[-1][1]["report"], "Not Heard")
        self.assertEqual([a.load()["sats"][25544][k] for k in "hn"], [0, 1])

    def test_submit_refused(self):
        a.load()
        self.calls.clear()
        for name, t in (("NOPE", self.now), ("AO-7_[V/a]", self.now - 3 * 3600), ("AO-7_[V/a]", self.now + 600), ("AO-7_[V/a]", float("nan"))):
            with self.assertRaises(ValueError):
                a.submit(name, t)
        self.me = {"callsign": "", "locator": "JN88WQ"}
        with self.assertRaises(ValueError):
            a.submit("AO-7_[V/a]", self.now)
        self.assertEqual(self.calls, [])
        self.me = {"callsign": "N0CALL", "locator": "JN88WQ"}
        answer = io.BytesIO(json.dumps({"error": {"message": "bad grid"}}).encode())
        with mock.patch.object(a, "_request", side_effect=urllib.error.HTTPError("u", 422, "x", {}, answer)):
            with self.assertRaisesRegex(ValueError, "bad grid"):
                a.submit("AO-7_[V/a]", self.now)


if __name__ == "__main__":
    unittest.main()
