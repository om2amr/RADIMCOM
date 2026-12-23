"""The other members of the community (community_users.py): the messages of strangers are checked, only known fields go on."""
import json
import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import community_users as cu  # noqa: E402

UID, TOPIC = "Dano-1459", "radimcom/v1/community/Dano-1459/device/radimcom/station-state"
VFO = {"vfo": "A", "on": True, "dev": {"type": "rtl", "model": "Blog V4", "range_hz": [5e5, 1.766e9]},
       "ant": {"name": "X-50", "type": "collinear", "ranges": [[144e6, 146e6]], "pol": "V", "rotor": False},
       "freq_hz": 145825000, "mode": "FM", "bw_hz": 12500, "squelch_db": -60, "gain": {"mode": "manual", "db": 38.6},
       "sample_rate": 2048000, "decoders": ["packet"], "s_dbfs": -52.0}
MSG = {"v": 1, "ts": "2026-12-18T10:00:00Z", "uid": UID, "sw": "1.5", "listed": True, "nick": "Dano", "loc": {"prec": "grid6", "grid": "JN88WQ"},
       "qth": "Town", "msg": "hello", "uptime_s": 60, "vfos": [VFO]}


def status(host):
    return cu.topic_of(UID, host, "status")


class Clean(unittest.TestCase):
    def test_good(self):
        r = cu.clean(UID, MSG)
        self.assertEqual((r["nick"], r["qth"], r["msg"], r["loc"]["grid"]), ("Dano", "Town", "hello", "JN88WQ"))
        v = r["vfos"][0]
        self.assertEqual((v["freq_hz"], v["mode"], v["decoders"], v["ant"]["ranges"]), (145825000, "FM", ["packet"], [[144e6, 146e6]]))

    def test_satellite(self):
        self.assertEqual(cu.clean_vfo({"vfo": "A", "on": True, "sat": "ISS\n" + "x" * 99, "freq_hz": 145800000, "mode": "FM"})["sat"], "ISS " + "x" * 56)
        self.assertEqual([cu.clean_vfo({**VFO, "sat": x})["sat"] for x in (None, 5, ["ISS"])], ["", "", ""])

    def test_invalid_is_dropped(self):
        for bad in ([], None, {}, {**MSG, "uid": "Eva-0001"}, {**MSG, "ts": "yesterday"}, {**MSG, "ts": 5}, {**MSG, "ts": "2026-12-18T10:00:00"}):
            with self.subTest(bad=bad):
                self.assertIsNone(cu.clean(UID, bad))

    def test_wrong_fields(self):
        v = {**VFO, "freq_hz": float("inf"), "mode": "<b>", "bw_hz": "x", "gain": 5, "decoders": ["pocsag", "adsb", {}], "ant": {"ranges": [[2, 1], "x"]},
             "dev": [], "s_dbfs": True, "evil": 1}
        r = cu.clean(UID, {**MSG, "nick": ["x"], "msg": "a\x00\n" * 500, "uptime_s": -1, "vfos": [v, 5, {}] + [VFO] * 50, "evil": 1})
        self.assertEqual((r["nick"], r["uptime_s"]), ("Dano", None))
        self.assertLessEqual(len(r["msg"]), 140)
        self.assertTrue(r["msg"].isprintable())
        c = r["vfos"][0]
        self.assertEqual([c[k] for k in ("freq_hz", "mode", "bw_hz", "gain", "s_dbfs", "decoders")], [None, None, None, None, None, ["adsb"]])
        self.assertEqual(c["ant"]["ranges"], [])
        self.assertLessEqual(len(r["vfos"]), cu.MAX_VFOS)
        self.assertNotIn("evil", json.dumps(r))
        json.dumps(r, allow_nan=False)

    def test_place(self):
        p = cu.clean_place({"prec": "grid4", "grid": "jn88", "lat": 1, "lon": 1})          # the lat / lon of the sender do not count
        self.assertEqual((p["lat"], p["lon"], p["box"]), (48.5, 17.0, [48.0, 16.0, 49.0, 18.0]))
        self.assertEqual(cu.clean_place({"prec": "exact", "lat": 48.68771, "lon": 17.87654})["grid"], "JN88WQ")
        for bad in (None, {"prec": "hidden"}, {"prec": "grid6", "grid": "ZZ99ZZ"}, {"prec": "grid6", "grid": "JN88"},
                    {"prec": "grid4", "grid": 5}, {"prec": "exact", "lat": 91, "lon": 0}):
            with self.subTest(bad=bad):
                self.assertEqual(cu.clean_place(bad), {})


class Members(unittest.TestCase):
    def setUp(self):
        self.u = cu.Users()

    def put(self, m=MSG, topic=TOPIC, retained=True):
        return self.u.message(topic, m if isinstance(m, bytes) else json.dumps(m).encode(), retained)

    def test_list(self):
        self.assertTrue(self.put())
        self.assertTrue(self.put(b"online", status("radimcom")))
        (row,), hidden = self.u.list((48.68771, 17.87654))
        self.assertEqual((row["uid"], row["devs"][0]["up"], row["vfos"], row["decoders"], hidden), (UID, True, 1, ["packet"], 0))
        self.assertLess(row["km"], 5)
        self.assertEqual(self.u.one(UID)["devs"][0]["vfos"][0]["vfo"], "A")
        self.assertIsNone(self.u.one("Eva-0001"))
        self.assertIsNone(self.u.list(None)[0][0]["km"])

    def test_time(self):
        self.put()
        self.assertLess(self.u.one(UID)["devs"][0]["ts"], cu.when("2026-12-18T10:00:01Z"))           # retained: the time of the sender
        self.put(retained=False)
        self.assertAlmostEqual(self.u.one(UID)["devs"][0]["ts"], time.time(), delta=5)                # heard now
        self.assertLessEqual(cu.when("2099-01-01T00:00:00Z"), time.time())

    def test_not_listed(self):
        self.put({k: MSG[k] for k in ("v", "ts", "uid", "sw")} | {"listed": False, "nick": "Dano"})
        self.assertEqual(self.u.list(None), ([], 1))
        self.assertIsNone(self.u.one(UID))

    def test_deleted(self):
        self.put()
        rev = self.u.rev
        self.put(b"")
        self.assertEqual(self.u.list(None), ([], 0))
        self.assertGreater(self.u.rev, rev)

    def test_bad_messages(self):
        rev = self.u.rev
        for m, t in ((b"{", TOPIC), (b"\xff\xfe", TOPIC), (b"[" * 60000, TOPIC), (b"x" * 70000, TOPIC), (b"5", TOPIC), (MSG, cu.topic_of("a b", "radimcom", "station-state")),
                     (MSG, TOPIC + "/x"), (MSG, cu.topic_of(UID, "a b", "station-state")), (MSG, cu.topic_of(UID, "radimcom", "cmd")), (MSG, f"radimcom/v1/community/{UID}"),
                     (MSG, cu.topic_of("Eva-0001", "radimcom", "station-state")), (MSG, "other")):
            with self.subTest(topic=t, m=m[:5] if isinstance(m, bytes) else ""):
                self.assertFalse(self.put(m, t))
        self.assertEqual((self.u.users, self.u.rev), ({}, rev))

    def test_announcement(self):
        for m, want in (({"v": 1, "ts": "2026-12-18T10:00:00Z", "text": "Server\nmaintenance"}, "Server maintenance"), ({"text": ""}, None), (b"", None), ([], None)):
            self.assertTrue(self.put(m, cu.ANNOUNCE))
            self.assertEqual(self.u.ann and self.u.ann["text"], want)

    def test_no_more_than_the_limit(self):
        self.u.users = {str(i): {} for i in range(cu.MAX_USERS)}
        self.assertFalse(self.put())

    def test_more_devices(self):
        pi = {**{k: MSG[k] for k in ("v", "ts", "uid", "loc")}, "sw": "rtltcp 1.6", "host": "Pi-shack", "vfos": [
            {"vfo": "Pi-shack.1", "name": "ADS-B", "on": True, "dev": {"type": "rtl_tcp"}, "server": "adsb", "decoders": ["adsb"]}]}
        self.put(pi, cu.topic_of(UID, "Pi-shack", "station-state"))
        self.put(b"online", status("Pi-shack"))
        (row,), _ = self.u.list(None)                                                       # only the Pi: the nick from the userid
        self.assertEqual((row["nick"], [(d["host"], d["pi"], d["up"]) for d in row["devs"]]), ("Dano", [("Pi-shack", True, True)]))
        self.assertEqual(self.u.one(UID)["devs"][0]["vfos"][0]["server"], "adsb")
        self.put()
        self.put(b"offline", status("radimcom"))
        (row,), _ = self.u.list(None)
        self.assertEqual([d["host"] for d in row["devs"]], ["radimcom", "Pi-shack"])        # the person comes from the RADIMCOM
        self.assertEqual((row["qth"], row["vfos"], row["decoders"]), ("Town", 1, ["adsb"]))  # but only what runs is counted
        self.put(b"online", status("radimcom"))
        self.assertEqual(self.u.list(None)[0][0]["decoders"], ["packet", "adsb"])
        self.put(b"")                                                                       # renamed: the two topics are cleared
        self.put(b"", status("radimcom"))
        self.assertEqual([d["host"] for d in self.u.one(UID)["devs"]], ["Pi-shack"])
        self.put({k: MSG[k] for k in ("v", "ts", "uid", "sw")} | {"listed": False})         # the Pi does not give the member away
        self.assertEqual(self.u.list(None), ([], 1))

    def test_devices_have_a_limit(self):
        for i in range(cu.MAX_DEVICES):
            self.assertTrue(self.put(topic=cu.topic_of(UID, f"pc{i}", "station-state")))
        self.assertFalse(self.put())


if __name__ == "__main__":
    unittest.main()
