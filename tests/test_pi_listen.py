"""LISTEN to a dongle of a Pi (rtltcp-manager 1.5.5): the request of a member answered by rpi/community_pi.py, the ticket from the
SpyServer of the dongle (rpi/spyshare_pi.py, spyshare.py), a client without a ticket only from the LAN, the owner before the
members, the token sent only on demand (rtltcp_community.py). A real TCP connection on this PC, no dongle, no server."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rpi"))
sys.path.insert(1, ROOT)
sys.path.insert(2, os.path.join(ROOT, "tests"))
import community_pi as cp  # noqa: E402
import rtltcp  # noqa: E402
import rtltcp_community as rc  # noqa: E402
import rtltcp_manager  # noqa: E402
import spyserver  # noqa: E402
import spyshare  # noqa: E402
import spyshare_pi  # noqa: E402
import test_community_pi as base_pi  # noqa: E402
from tests import test_community_relay as relay_test  # noqa: E402
import test_spyshare as base  # noqa: E402

UID, DANO, EVA = "BJ-0001", "Dano-1459", "Eva-2000"


class SharedDongle(base.Base):
    """The SpyServer of a dongle as spyshare_pi.py sets it up, and the manager side that asks it."""

    def setUp(self):
        super().setUp()
        self.share.set({"community": True, "max_clients": 2})
        self.ctl = spyshare_pi.community(self.share, self.cfg["spyshare"]["port"], "k1")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(cp, "COMMUNITY_FILE", os.path.join(tmp.name, "community.json"))
        patch.start()
        self.addCleanup(patch.stop)
        mgr = base_pi.FakeMgr()
        mgr.community_dongles = lambda: [("S3", self.cfg["spyshare"]["port"], True,
                                          {"ctl_port": self.ctl, "member": self.share.member_state(), "center_hz": base.CENTER}, "k1")]
        self.com = cp.Community(mgr, "1.5.5", lambda: "SDRPI1")
        code, res = self.com.set(base_pi.settings(userid=UID, api_server="https://c.example", api_token="t0k", ctl_enabled=False))
        self.assertEqual(code, 200, res)
        self.reachable = True
        self.calls = []

        def api(path, body):
            self.calls.append((path, body))
            if path == "me/portcheck":
                return {"ip": "203.0.113.7", "relay": True, "ports": {str(p): self.reachable for p in body["ports"]}}
            return {"id": "ab" * 16}
        self.com.api = api

    def ask(self, who=DANO, letter="A", mid="r1"):
        self.com.q.clear()
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        t = self.com.request(f"{self.com.device()}/vfo/{letter}/req/{who}", json.dumps({"v": 1, "ts": ts, "id": mid}).encode())
        if t is None:
            return None
        t.join(5)
        topic, payload, qos, retain = self.com.q[-1]
        self.assertEqual((topic, qos, retain), (f"{self.com.device()}/vfo/{letter}/ans/{who}", 1, False))
        return json.loads(payload)

    def test_row_of_the_members(self):
        self.com.shared()
        self.assertTrue(base.wait(lambda: not self.com.checking))
        row = next(r for r in self.com.vfos() if r["vfo"] == "SDRPI1.S3")
        self.assertEqual(row["name"], "A")
        self.assertTrue(row["spy"]["open"])
        self.assertEqual(row["spy"]["max"], 2)
        import community_users
        clean = community_users.clean_vfo(row)
        self.assertEqual((clean["vfo"], clean["spy"]["open"]), ("A", True))

    def test_ticket_directly(self):
        a = self.ask()
        self.assertEqual((a["ok"], a["host"], a["port"]), (True, "203.0.113.7", self.cfg["spyshare"]["port"]))
        self.assertIn(a["ticket"], self.share.tickets)
        self.assertEqual(self.share.tickets[a["ticket"]]["max_bw"], 0)

    def test_over_the_relay_when_the_port_is_closed(self):
        self.reachable = False
        import community_tunnel
        with mock.patch.object(community_tunnel.Owner, "serve") as serve, mock.patch.object(community_tunnel, "_account"):
            a = self.ask()
        self.assertEqual(a["relay"], "ab" * 16)
        self.assertNotIn("host", a)
        serve.assert_called_once_with("ab" * 16, self.cfg["spyshare"]["port"])
        self.assertEqual(self.share.tickets[a["ticket"]]["max_bw"], spyshare_pi.RELAY_BW)
        self.assertEqual(self.calls[-1][1], {"vfo": "Pi-SDRPI1/A", "listener": DANO})

    def test_refused(self):
        self.com.cfg["blocked"] = [DANO]
        self.assertEqual(self.ask()["why"], "blocked")
        self.assertEqual(self.ask(EVA, "B")["why"], "off")
        self.assertIsNone(self.ask("not a userid"))

    def test_own_account(self):
        self.assertTrue(self.ask(UID)["ok"])                  # another device of the same member

    def test_wrong_key_gives_nothing(self):
        d = self.com._ctl({"ctl_port": self.ctl}, "k2", {"op": "ticket", "uid": DANO, "nick": "Dano"})
        self.assertFalse(d["ok"])
        self.assertFalse(self.share.tickets)

    def test_without_a_token_nothing_is_shared(self):
        self.com.set({"clear_api_token": True})
        self.assertEqual(self.com.shared(), {})

    def test_another_server_drops_the_token(self):
        self.com.set({"api_server": "https://other.example"})
        self.assertEqual(self.com.cfg["api_token"], "")
        self.com.set({"api_token": "t0k"})
        self.com.set({"server": "evil.example"})
        self.assertEqual(self.com.cfg["api_token"], "")
        self.assertNotIn("t0k", json.dumps(self.com.public()))
        self.assertEqual(self.com.set({"api_server": "http://c.example"})[0], 400)


class LanFirst(base.Base):
    def setUp(self):
        super().setUp()
        self.share.set({"community": True, "max_clients": 2})
        self.share.lan_first = True
        self.lan = True
        patch = mock.patch.object(spyshare, "from_lan", lambda a: self.lan)
        patch.start()
        self.addCleanup(patch.stop)

    def listen(self, ticket=""):
        c = spyserver.probe(f"127.0.0.1:{self.cfg['spyshare']['port']}", ticket=ticket)
        return c

    def connect(self, ticket=""):
        s = spyserver.SpyServerSdr(16384, f"127.0.0.1:{self.cfg['spyshare']['port']}", ticket=ticket)
        self.addCleanup(s.close)
        return s

    def hello(self):
        return [c for c in self.share.clients if c.hello]

    def test_stranger_from_outside_gets_nothing(self):
        self.lan = False
        with self.assertRaises(RuntimeError):
            self.listen()
        self.lan = True
        self.listen()

    def test_owner_on_the_lan_before_the_member(self):
        k = self.share.ticket(DANO, "Dano")["ticket"]
        self.lan = False
        self.connect(k)
        self.assertTrue(base.wait(lambda: len(self.hello()) == 1 and self.hello()[0].can_control))
        self.lan = True
        self.connect()
        self.assertTrue(base.wait(lambda: len(self.hello()) == 2))
        self.assertTrue(base.wait(lambda: [c.can_control for c in self.hello()] == [False, True]))

    def test_full_the_member_makes_room_for_the_owner(self):
        for uid in (DANO, EVA):
            self.lan = False
            self.connect(self.share.ticket(uid, uid)["ticket"])
            self.assertTrue(base.wait(lambda: any(c.member and c.member["uid"] == uid for c in self.hello())))
        self.lan = True
        self.connect()
        self.assertTrue(base.wait(lambda: sorted(bool(c.member) for c in self.hello()) == [False, True]))
        self.assertEqual(next(c.member["uid"] for c in self.hello() if c.member), DANO)

    def test_addresses(self):
        mock.patch.stopall()
        for a, lan in (("192.168.100.5:5000", True), ("10.0.0.2", True), ("127.0.0.1:1", False), ("8.8.8.8:1", False), ("x", False)):
            self.assertEqual(spyshare.from_lan(a), lan, a)


class ManagerAndPc(unittest.TestCase):
    def test_profile(self):
        self.assertTrue(rtltcp_manager.clean_spy({"engine": "radimcom", "community": True})["community"])
        self.assertFalse(rtltcp_manager.clean_spy({"engine": "airspy", "community": True})["community"])

    def test_listen_sends_the_token_and_does_not_keep_it(self):
        sent = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "community.json"), "w") as f:
            json.dump({"userid": UID, "server": "https://c.example", "api_token": "t0k", "blocked": [DANO],
                       "mqtt": {"host": "b.example", "port": 8883, "tls": True, "user": UID, "password": "p"}}, f)
        for p in (mock.patch.object(rc, "data", lambda n: os.path.join(tmp.name, n)),
                  mock.patch.object(rtltcp, "_post", lambda s, path, o, timeout=6, **k: sent.append(o) or {"ok": True})):
            p.start()
            self.addCleanup(p.stop)
        self.assertTrue(rc.apply("pi", "listen", {"decoders": ["ism"]})["ok"])
        self.assertEqual((sent[0]["api_server"], sent[0]["api_token"], sent[0]["blocked"]), ("https://c.example", "t0k", [DANO]))
        with open(os.path.join(tmp.name, rc.FILE)) as f:
            self.assertNotIn("t0k", f.read())
        rc.apply("pi", "nolisten", None)
        self.assertEqual(sent[1], {"clear_api_token": True})

    def test_a_web_page_cannot_command_the_manager(self):
        """DNS rebinding: the page of a stranger under a name that points at this Pi; its browser sends Origin with a POST."""
        got, made = [], []

        class Server(rtltcp_manager.ThreadingHTTPServer):
            def __init__(self, *a):
                super().__init__(*a)
                made.append(self)
        mgr = mock.Mock(cfg={"BIND": "127.0.0.1", "HTTP_PORT": 0})
        mgr.update = lambda code, files: got.append(code) or (200, {"ok": True})
        with mock.patch.object(rtltcp_manager, "ThreadingHTTPServer", Server), mock.patch.object(rtltcp_manager, "log", lambda *a: None):
            threading.Thread(target=rtltcp_manager.Manager.http, args=(mgr,), daemon=True).start()
            for _ in range(200):
                if made:
                    break
                time.sleep(0.01)
            self.addCleanup(made[0].server_close)
            self.addCleanup(made[0].shutdown)
            for head, code in (({"Origin": "http://evil.example:8080", "Host": "evil.example:8080"}, 403), ({"Origin": "null"}, 403), ({}, 200)):
                c = http.client.HTTPConnection("127.0.0.1", made[0].server_address[1], timeout=5)
                c.request("POST", "/update", json.dumps({"code": "x"}), {"Content-Type": "application/json", **head})
                self.assertEqual(c.getresponse().status, code, head)
                c.close()
        self.assertEqual(got, ["x"])                 # only the program without an Origin (RADIMCOM)


class OverRelay(relay_test.Relayed):
    """The whole way of a VIP listener: the request, the ticket of the Pi, the real relay, the SpyServer of the dongle, samples."""

    def test_vip_hears_the_dongle_of_the_pi(self):
        owner, listener = relay_test.DANO, relay_test.EVA
        rig = SharedDongle("test_row_of_the_members")
        rig.setUp()
        self.addCleanup(rig.doCleanups)
        rig.share.lan_first = True
        com, url = rig.com, f"http://127.0.0.1:{self.relay.port}"
        self.assertEqual(com.set({"userid": owner, "api_server": url, "api_token": "token of " + owner})[0], 200)

        def api(path, body):
            if path == "me/portcheck":
                return {"ip": "203.0.113.7", "relay": True, "ports": {str(p): False for p in body["ports"]}}
            return {"id": self.relay.session(owner, body["vfo"], body["listener"])}
        com.api = api
        real = relay_test.tunnel._account
        self.addCleanup(setattr, relay_test.tunnel, "_account", real)
        a = rig.ask(listener)
        self.assertTrue(a["ok"] and a["relay"], a)
        theirs = relay_test.tunnel._account                   # what spyshare_pi set for its own connections
        self.assertEqual(theirs(), (url, "token of " + owner))
        relay_test.tunnel._account = lambda: theirs() if threading.current_thread().name == "cmty-relay" \
            else (url, "token of " + listener)
        c = spyserver.SpyServerSdr(16384, "relay:" + a["relay"], ticket=a["ticket"])
        self.addCleanup(c.close)
        c.set_sample_rate(base.FS)
        c.set_center_freq(base.CENTER)
        c.set_iq_bw(400000)                                   # WFM: more than the relay gives
        got = []

        def read():
            try:
                c.read_async(lambda b: got.append(len(b)))
            except (RuntimeError, OSError):
                pass
        threading.Thread(target=read, daemon=True).start()
        self.assertTrue(base.wait(lambda: len(got) >= 3, 10), "no samples over the relay")
        info = rig.share.info()["clients"][0]
        self.assertEqual((info["member"], info["relay"], info["rate"]), (listener, True, 150000))     # I/Q within the relay's limit


if __name__ == "__main__":
    unittest.main()
