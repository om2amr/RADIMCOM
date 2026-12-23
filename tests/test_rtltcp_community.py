"""PC side of the community mode of an rtltcp-manager: the settings kept in data\\rtltcp_community.json and sent to the server
(rtltcp_community.py), and the UPDATE that carries rpi/community_pi.py with the manager."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import rtltcp  # noqa: E402
import rtltcp_community as rc  # noqa: E402


class CommunityPcTest(unittest.TestCase):
    def fake(self, reply=None):
        sent = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patch in (mock.patch.object(rc, "data", lambda name: os.path.join(tmp.name, name)),
                      mock.patch.object(rtltcp, "_post", lambda s, p, o, timeout=6, **k: sent.append((s, p, o)) or (reply or {"ok": True}))):
            patch.start()
            self.addCleanup(patch.stop)
        return sent

    def test_send_keeps_the_password_here(self):
        sent = self.fake()
        s = {"server": "b.example", "port": 8883, "user": "u", "password": "p", "userid": "Dano-1459", "grid6": "JN88WQ",
             "decoders": ["ism"], "bogus": 1}
        self.assertTrue(rc.apply("pi", "send", s)["ok"])
        body = sent[0][2]
        self.assertTrue(body["on"] is True and body["password"] == "p" and "bogus" not in body)
        self.assertTrue("password" not in rc.public() and rc.public()["has_password"] is True)
        rc.apply("pi", "send", dict(s, password=""))                  # an empty password keeps the saved one
        self.assertTrue(sent[1][2]["password"] == "p" and sent[1][2]["clear_password"] is False)

    def test_failed_send_is_not_saved_and_off(self):
        sent = self.fake({"error": "bad"})
        self.assertIn("error", rc.apply("pi", "send", {"server": "x", "userid": "A-1"}))
        self.assertEqual(rc.saved(), {})
        self.assertEqual(rc.apply("pi", "off", None), {"error": "bad"})
        self.assertEqual(sent[-1][2], {"on": False})
        self.assertEqual(rc.apply("pi", "nope", {}), {"error": "unknown action"})

    def test_station_account_is_sent_to_a_server(self):
        sent = self.fake()
        self.assertIsNone(rc.station_public())
        self.assertIn("error", rc.apply("pi", "station", {}))
        with open(rc.data("community.json"), "w", encoding="utf-8") as f:
            json.dump({"userid": "AB-0001", "prec": "grid4",
                       "mqtt": {"host": "c.example", "port": 8883, "tls": True, "user": "AB-0001", "password": "s"}}, f)
        self.assertTrue(rc.apply("pi", "station", {"decoders": ["ism"], "ctl_enabled": True, "server": "evil"})["ok"])
        body = sent[-1][2]
        self.assertEqual((body["server"], body["userid"], body["password"], body["prec"], body["decoders"], body["ctl_enabled"], body["on"]),
                         ("c.example", "AB-0001", "s", "grid4", ["ism"], True, True))
        self.assertNotIn("password", rc.station_public())

    def test_on_keeps_the_settings_of_the_server(self):
        sent = self.fake()
        self.assertTrue(rc.apply("pi", "on", None)["ok"])
        self.assertEqual(sent[-1][2], {"on": True})

    def test_update_carries_the_community_module(self):
        got = {}
        with mock.patch.object(rtltcp, "_post", lambda s, p, o, timeout=6, **k: got.update(o) or {"ok": True}):
            rtltcp.server_update("pi")
        self.assertEqual(set(got["files"]), {"community_pi.py"})
        self.assertIn("class Community", got["files"]["community_pi.py"])
        self.assertRegex(got["code"], r'(?m)^VERSION = "1\.[5-9]\.\d+"')


if __name__ == "__main__":
    unittest.main()
