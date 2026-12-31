"""contest.py: serial numbers, dupes, X-QSO, score, Cabrillo / EDI (a temporary hamlog.sqlite, cty.dat of this computer)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import contest  # noqa: E402
import hamlog  # noqa: E402

T0 = 1781000000


def setup():
    d = tempfile.mkdtemp()
    hamlog.DB_PATH = os.path.join(d, "hamlog.sqlite")
    contest.CFG_PATH = os.path.join(d, "contest.json")
    contest.USER_TPL = os.path.join(d, "contests.json")
    hamlog.my_call = lambda: "OM2AMR"
    hamlog._here = lambda: ((48.9, 18.0), "JN88WQ")
    return d


def hl_count():
    c = hamlog._db()
    try:
        return c.execute("SELECT COUNT(*) FROM qso").fetchone()[0]
    finally:
        c.close()


def test_cty_and_wpx():
    assert contest.cty("OM2AMR")[4] == "OM"
    assert contest.cty("DL1ABC")[1] == "EU"
    assert contest.cty("W1AW")[1] == "NA"
    assert contest.cty("EA8/OM3ABC")[0].startswith("Canary")
    assert contest.cty("OM3ABC/MM") is None
    assert contest.wpx_prefix("OM2AMR") == "OM2"
    assert contest.wpx_prefix("OK/OM2AMR") == "OK0"
    assert contest.wpx_prefix("N8BJQ/7") == "N7"
    assert contest.wpx_prefix("9A1A") == "9A1"
    assert contest.wpx_prefix("KH6/N8BJQ") == "KH6"


def test_vhf_serial_per_band_x_and_edi():
    setup()
    run = contest.save_run({"tpl": "vhf-r1"})
    rid = run["id"]
    q = lambda call, khz, loc, ts: contest.save_qso(rid, {"call": call, "freq": khz, "mode": "SSB", "rst_s": "59",
                                                          "rst_r": "59", "nr_r": "5", "loc": loc, "ts": ts})
    a = q("OK1ABC", "144300", "JO70AA", T0)
    b = q("OK2XYZ", "144310", "JN89AA", T0 + 60)
    c = q("OE3ABC", "432200", "JN88AA", T0 + 120)
    d = q("OK1ABC", "144300", "JO70AA", T0 + 180)            # dupe on 2 m
    assert (a["nr_s"], b["nr_s"], c["nr_s"], d["nr_s"]) == (1, 2, 1, 3)
    assert a["exch_s"] == "001 JN88WQ"
    assert hl_count() == 4
    contest.set_x(rid, b["id"], True)
    assert hl_count() == 3
    s = contest.score(rid)
    assert s["total"]["x"] == 1 and s["total"]["dupes"] == 1 and s["total"]["qsos"] == 2
    assert s["rows"][0]["pts"] > 200
    e = contest.edi(rid, "2m")
    assert "[REG1TEST;1]" in e and "PBand=144 MHz" in e and "[QSORecords;2]" in e and ";D\r\n" in e
    nxt = contest.check(rid, "", "2m", "SSB")["next_nr"]
    assert nxt == 4                                         # the X-QSO's number is not given again
    contest.set_x(rid, b["id"], False)
    assert hl_count() == 4


def test_cqww_score_and_cabrillo():
    setup()
    rid = contest.save_run({"tpl": "cq-ww-ssb"})["id"]
    assert contest.get_run(rid)["exch_s"] == "15"
    for i, (call, z, khz) in enumerate((("DL1ABC", "14", "14200"), ("W1AW", "5", "14210"), ("OM3XX", "15", "14220"),
                                        ("DL1ABC", "14", "21200"), ("DL1ABC", "14", "14250"))):
        contest.save_qso(rid, {"call": call, "freq": khz, "mode": "SSB", "rst_s": "59", "rst_r": "59", "exch_r": z,
                               "ts": T0 + i * 60})
    s = contest.score(rid)
    pts = [r["pts"] for r in s["rows"]]
    assert pts == [1, 3, 0, 1, 0]                            # EU 1, NA 3, own country 0, other band 1, dupe 0
    assert s["total"]["points"] == 5
    # 20 m: zones 14, 5, 15 + countries DL, W, OM; 15 m: zone 14 + DL
    assert s["total"]["mults"] == 8 and s["total"]["score"] == 40
    chk = contest.check(rid, "DL1ABC", "20m", "SSB")
    assert chk["dupe"] and chk["exch"] == "14"
    chk = contest.check(rid, "JA1ABC", "20m", "SSB")
    assert not chk["dupe"] and chk["exch"] == "25" and "NEW COUNTRY" in chk["new"]
    cab = contest.cabrillo(rid)
    assert "CONTEST: CQ-WW-SSB" in cab and "CLAIMED-SCORE: 40" in cab
    assert "QSO: 14200 PH" in cab and "DL1ABC" in cab and cab.endswith("END-OF-LOG:\r\n")


def test_okom_and_wpx():
    setup()
    rid = contest.save_run({"tpl": "ok-om-dx-cw", "exch_s": "BAA"})["id"]
    a = contest.save_qso(rid, {"call": "OK1ABC", "freq": "7010", "mode": "CW", "rst_s": "599", "rst_r": "599",
                               "exch_r": "BPZ", "ts": T0})
    assert a["exch_s"] == "BAA" and a["nr_s"] == 1
    contest.save_qso(rid, {"call": "JA1ABC", "freq": "7012", "mode": "CW", "rst_s": "599", "rst_r": "599", "nr_r": "12",
                           "ts": T0 + 60})
    s = contest.score(rid)
    assert [r["pts"] for r in s["rows"]] == [3, 5]
    assert s["total"]["mults"] == 3                          # OK, DIST BPZ, Japan
    rid = contest.save_run({"tpl": "cq-wpx-cw"})["id"]
    contest.save_qso(rid, {"call": "DL1ABC", "freq": "7010", "mode": "CW", "rst_s": "599", "rst_r": "599", "nr_r": "1",
                           "ts": T0})
    contest.save_qso(rid, {"call": "DL2ABC", "freq": "14010", "mode": "CW", "rst_s": "599", "rst_r": "599", "nr_r": "2",
                           "ts": T0 + 60})
    s = contest.score(rid)
    assert [r["pts"] for r in s["rows"]] == [2, 1] and s["total"]["mults"] == 2
    assert [r["nr_s"] for r in s["rows"]] == [1, 2]


class EdiBandTest(unittest.TestCase):
    def test_band_names(self):
        setup()
        rid = contest.save_run({"tpl": "vhf-r1"})["id"]
        for khz in ("144300", "432200"):
            contest.save_qso(rid, {"call": "OK1ABC", "freq": khz, "mode": "SSB", "rst_s": "59", "rst_r": "59",
                                   "nr_r": "5", "loc": "JO70AA", "ts": T0})
        for val, b2, b70 in (("", "144", "432"), ("144", "144", "432"), ("145", "145", "435")):
            contest.save_run({"id": rid, "edi_band": val})
            self.assertIn(f"PBand={b2} MHz", contest.edi(rid, "2m"))
            self.assertIn(f"PBand={b70} MHz", contest.edi(rid, "70cm"))


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
            print("ok", k)
