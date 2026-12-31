"""RADIMCOM community client (community.py): the userid, what the message holds and what it must never hold, the account
through the registration, off = nothing runs. The server and the VFOs are fakes; no network."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import community as cm  # noqa: E402

STATION = {"callsign": "OM0ABC/P", "name": "Secret Name", "qth": "Secret Town", "antenna": "", "locator": "JN88WQ",
           "lat": 48.68771, "lon": 17.87654, "alt_m": 210.0}
VFO = {"status": "running", "driver": "rtl_tcp", "serial": "SECRET-SERIAL", "src": "10.1.2.3:1234", "dev_info": {"usb": "Blog V4", "tuner": "R828D"},
       "range": [500000.0, 1766000000.0], "tune_hz": 145825000.0, "mode": "FM", "bandwidth": {"FM": 12500.0}, "gain": 38.6,
       "smart_agc": False, "squelch": -60.0, "sample_rate": 2048000, "antenna": "x", "smeter": -52.0, "trsp_sat": "",
       "packet": True, "pocsag": True, "cw": True, "dab": False, "adsb": False}
ANT = {"id": "x", "name": "X-50", "type": "collinear", "ranges": [[144e6, 146e6]], "pol": "V", "gain_dbi": 4.5, "height_m": 12,
       "outdoor": True, "rotor": False, "chain": "LNA", "note": "SECRET-NOTE"}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.states = {1: dict(VFO)}
        for p in (mock.patch.object(cm, "CFG_FILE", os.path.join(tmp.name, "community.json")),
                  mock.patch.object(cm.station, "load", lambda: dict(STATION)),
                  mock.patch.object(cm.antennas, "get", lambda a: dict(ANT) if a == "x" else None)):
            p.start()
            self.addCleanup(p.stop)
        self.com = self.new()

    def new(self):
        c = cm.Community(lambda: [{"name": "A", "port": 1, "note": "SECRET-VFO"}], lambda: "1.5")
        c._vfo_state = lambda port: self.states[port]
        return c

    def active(self, **k):
        login = {"host": "broker.example", "port": 8883, "tls": True, "user": "Dano-1459", "password": "SECRET-PW"}
        k.setdefault("receive", False)
        self.com._save(status="ACTIVE", userid="Dano-1459", nick="Dano", email="secret@example.org", mqtt=login, api_token="SECRET-TOKEN",
                       install_id="11111111-2222-3333-4444-555555555555", **k)


class Userid(unittest.TestCase):
    def test_stable(self):
        self.assertRegex(cm.userid("Dano", "JN88WQ"), r"^Dano-\d{4}$")
        self.assertEqual(cm.userid("Dano", "JN88WQ")[-4:], cm.userid("dano", "jn88wq")[-4:])
        self.assertNotEqual(cm.userid("Dano", "JN88WQ"), cm.userid("Dano", "JN88WR"))

    def test_nick(self):
        self.assertEqual(cm.nick_from_call("OM0ABC/P"), "OM0ABCP")


class Message(Base):
    def text(self, **k):
        self.active(**k)
        return json.dumps(self.com.message(self.com.read_vfos()))

    def test_no_secret(self):
        for prec in cm.PRECISIONS:
            t = self.text(prec=prec)
            for bad in ("SECRET", "Secret", "secret@", "10.1.2.3", "11111111"):
                self.assertNotIn(bad, t)
            self.assertEqual("48.6877" in t, prec == "exact")

    def test_position(self):
        p = {k: cm.place(48.68765, 17.87654, 210, k) for k in cm.PRECISIONS}
        self.assertEqual(p["hidden"], {"prec": "hidden"})
        self.assertEqual((p["grid4"]["grid"], p["grid6"]["grid"]), ("JN88", "JN88WQ"))
        self.assertGreater(abs(p["grid4"]["lon"] - 17.87654), 0.1)
        self.assertNotIn("alt", p["grid6"])

    def test_only_shared_decoders(self):
        row = cm.vfo_row("A", VFO)
        self.assertEqual(row["decoders"], ["packet"])
        self.assertEqual((row["freq_hz"], row["bw_hz"], row["squelch_db"]), (145825000, 12500, -60.0))
        self.assertNotIn("note", row["ant"])
        self.assertIsNone(cm.vfo_row("A", {**VFO, "dab": True})["mode"])
        self.assertIsNone(cm.vfo_row("A", {**VFO, "mode": "DSD"})["mode"])

    def test_satellite_and_stopped_vfo(self):
        sat = {**VFO, "trsp_sat": "ISS", "trsp_hz": 145800000, "tune_hz": 145803210.0}
        row = cm.vfo_row("A", sat)
        self.assertEqual((row["on"], row["sat"], row["freq_hz"], row["mode"]), (True, "ISS", 145800000, "FM"))
        self.assertFalse({"decoders", "s_dbfs", "bw_hz", "gain", "squelch_db"} & set(row))
        self.assertEqual(cm.signature([row]), cm.signature([cm.vfo_row("A", {**sat, "tune_hz": 145796800.0})]))     # Doppler: no change
        self.assertIsNone(cm.vfo_row("A", {**sat, "mode": "DSD"})["mode"])
        self.assertNotIn("sat", cm.vfo_row("A", VFO))
        self.assertEqual(cm.vfo_row("A", None), {"vfo": "A", "on": False})
        self.assertEqual(cm.vfo_row("A", {"status": "running"})["on"], True)            # an unusual state must not fail

    def test_not_listed_or_without_vfos(self):
        self.active(listed=False)
        self.assertEqual(set(self.com.message([])), {"v", "ts", "uid", "sw", "listed"})
        self.com._save(listed=True, share_vfo=False)
        self.assertNotIn("vfos", self.com.message([{"vfo": "A"}]))

    def test_what_is_a_change(self):
        sig = lambda **k: cm.signature([cm.vfo_row("A", {**VFO, **k})])
        self.assertEqual(sig(), sig(smeter=-10.0))
        self.assertNotEqual(sig(), sig(tune_hz=1e6))
        self.assertNotEqual(sig(), sig(gain=1.0))
        self.assertEqual(sig(smart_agc=True), sig(smart_agc=True, gain=1.0))


class Account(Base):
    def answer(self, *replies):
        """The server: each reply a dict or an ApiError; the requests are kept in self.asked."""
        self.asked, left = [], list(replies)

        def api(method, path, body=None, token=False, server=None):
            self.asked.append((method, path, body))
            x = left.pop(0)
            if isinstance(x, Exception):
                raise x
            return x
        self.com.api = api

    FORM = {"nick": "Dano", "email": "dano@example.org", "note": "hi", "terms": True}

    def test_whole_way(self):
        self.answer({"status": "PENDING"}, {"status": "APPROVED", "key_issued": True},
                    {"mqtt": {"host": "b", "port": 8883, "tls": True, "user": "Dano-1", "password": "PW"}, "api_token": "TOK"})
        self.com.register(self.FORM)
        self.assertEqual(self.com.cfg["status"], "PENDING")
        self.assertEqual(self.asked[0][2]["grid6"], "JN88WQ")
        self.com._check()
        self.assertEqual(self.com.cfg["status"], "APPROVED")
        with mock.patch.object(cm.mqtt, "make_client", return_value=mock.MagicMock()) as make:
            self.com.activate({"key": "AAAA-BBBB"})
        d = json.dumps(self.com.public())
        self.assertNotIn("PW", d)
        self.assertNotIn("TOK", d)
        self.assertFalse(self.com.cfg["share"])                      # the activation alone shares nothing
        make.return_value.will_set.assert_not_called()               # it only receives
        self.assertIsNone(self.com.thread)
        self.assertEqual(self.new().cfg, self.com.cfg)               # survives a restart

    def test_form_is_checked(self):
        self.answer()
        for bad in ({"nick": "Ďano"}, {"nick": "a"}, {"email": "x"}, {"terms": False}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.com.register({**self.FORM, **bad})
        self.assertEqual(self.asked, [])

    def test_lost_answer_keeps_the_installation(self):
        self.answer(cm.ApiError(0, "no answer"), {"status": "PENDING"})
        with self.assertRaises(cm.ApiError):
            self.com.register(self.FORM)
        self.com.register(self.FORM)
        self.assertEqual(self.asked[0][2]["install_id"], self.asked[1][2]["install_id"])

    def test_delete(self):
        self.active()
        self.answer(cm.ApiError(0, "no answer"), cm.ApiError(401, "not authorised"))
        with self.assertRaises(cm.ApiError):
            self.com.delete({})
        self.assertEqual(self.com.cfg["status"], "ACTIVE")
        self.com.delete({})
        self.assertEqual((self.com.cfg["status"], self.com.cfg["mqtt"], self.com.cfg["api_token"]), ("", None, ""))

    def test_https_only(self):
        with self.assertRaises(cm.ApiError):
            cm.Community.api(self.com, "GET", "info", server="http://example.org")


class Connection(Base):
    def test_off_means_nothing(self):
        with mock.patch.object(cm.mqtt, "make_client") as make:
            self.com.apply()
            self.active()
            self.com.apply()
            make.assert_not_called()
        self.assertIsNone(self.com.thread)
        self.com._save(status="PENDING")
        with self.assertRaises(ValueError):
            self.com.set({"share": True})

    def test_on_and_off(self):
        self.active()
        cl = mock.MagicMock()
        with mock.patch.object(cm.mqtt, "make_client", return_value=cl) as make:
            self.com.set({"share": True})
            self.com.set({"msg": "hello"})                           # no new connection for a text
            self.assertEqual(make.call_count, 1)
            self.assertEqual(cl.will_set.call_args[0], ("radimcom/v1/community/Dano-1459/device/radimcom/status", "offline"))
            self.com._on_connect(cl, None, None, mock.Mock(is_failure=False), None)
            for _ in range(100):
                if self.com.sent:
                    break
                cm.time.sleep(0.02)
            self.assertEqual(self.com.sent["msg"], "hello")
            t = self.com.thread
            self.com.set({"share": False})
            t.join(3)
            self.assertFalse(t.is_alive())
        topics = {c[0][0] for c in cl.publish.call_args_list}
        self.assertEqual(topics, {"radimcom/v1/community/Dano-1459/device/radimcom/station-state", "radimcom/v1/community/Dano-1459/device/radimcom/status"})
        self.assertEqual(cl.publish.call_args_list[-1][0][1], "offline")

    def test_device_name(self):
        self.active()
        for bad in ("Pi-x", "pi-x", "a b", "a/b", "+", "x" * 21):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.com.set({"device": bad})
        cl = mock.MagicMock()
        with mock.patch.object(cm.mqtt, "make_client", return_value=cl) as make:
            self.com.set({"share": True, "device": " "})
            self.assertEqual(self.com.cfg["device"], "radimcom")
            self.com.set({"device": "shack-2"})
            self.assertEqual(make.call_count, 2)                     # the last will has the new name
            self.assertEqual(cl.will_set.call_args[0][0], "radimcom/v1/community/Dano-1459/device/shack-2/status")
            for _ in range(100):
                if cl.disconnect.called:
                    break
                cm.time.sleep(0.02)
            old = {c[0][0].rsplit("/", 1)[1]: c[0][1] for c in cl.publish.call_args_list if "/radimcom/" in c[0][0]}
            self.assertEqual((old["status"], old["station-state"]), ("", ""))       # the old name leaves the list
            self.com.stop()

    def test_receive_only(self):
        self.active(receive=True)
        cl = mock.MagicMock()
        with mock.patch.object(cm.mqtt, "make_client", return_value=cl):
            self.com.apply()
            self.com._on_connect(cl, None, None, mock.Mock(is_failure=False), None)
            m = {"v": 1, "ts": "2026-12-18T10:00:00Z", "uid": "Eva-0001", "nick": "Eva", "loc": {"prec": "grid4", "grid": "JN89"}}
            cl.on_message(cl, None, mock.Mock(topic="radimcom/v1/community/Eva-0001/device/radimcom/station-state", payload=json.dumps(m).encode(), retain=True))
            d = self.com.tab(0)
            self.assertEqual([u["uid"] for u in d["users"]], ["Eva-0001"])
            self.assertEqual(d["device"], self.com.cfg["device"])     # the COMMUNITY tab does not offer LISTEN on this very device
            self.assertNotIn("users", self.com.tab(d["rev"]))        # nothing new
            self.assertNotIn("users", self.com.tab())                # the key
            self.com.set({"receive": False})
        cl.publish.assert_not_called()
        self.assertEqual([t for t, _ in cl.subscribe.call_args[0][0]], ["radimcom/v1/community/+/device/+/status", "radimcom/v1/community/+/device/+/station-state", "radimcom/v1/community/sys/announce"])
        self.assertIsNone(self.com.client)
        self.assertEqual(self.com.tab(0)["users"], [])

    def test_disconnect(self):
        self.active(receive=True, share=True)
        with mock.patch.object(cm.mqtt, "make_client", return_value=mock.MagicMock()) as make:
            self.com.apply()
            self.com.set({"connect": False})
            self.assertIsNone(self.com.client)
            self.com.set({"msg": "x"})                               # SAVE does not connect
            other = self.new()
            other.apply()                                            # nor a restart
            self.assertEqual(make.call_count, 1)
            self.assertEqual((other.cfg["share"], other.cfg["receive"]), (True, True))
            self.com.set({"connect": True})
            self.assertEqual(make.call_count, 2)
            self.com.stop()


if __name__ == "__main__":
    unittest.main()


class Decoded(Base):
    def test_off(self):
        """COD and the COM map get nothing, and nothing is subscribed, until the kind is chosen and connected."""
        self.assertEqual(self.com.decoded("adsb", 0), {"on": False, "n": 0, "msgs": []})
        self.active()
        self.com.set({"recv": ["ism", "cw"]})
        self.assertEqual(self.com.cfg["recv"], ["ism"])
        self.assertFalse(self.com.decoded("adsb", 0)["on"])
