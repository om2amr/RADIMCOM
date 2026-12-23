"""The relay for shared VFOs: server/community_relay.py and community_tunnel.py joined on this PC; the owner's VFO is a real SpyShare.
No internet, no dongle.

Run: python -m unittest tests.test_community_relay
"""
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
sys.path.insert(0, ROOT)
import community_relay  # noqa: E402
import community_tunnel as tunnel  # noqa: E402
import community_vfo  # noqa: E402
import spyserver  # noqa: E402
import compact  # noqa: E402
import spyshare  # noqa: E402
from community_core import Refused, sha  # noqa: E402
from tests import test_community_server as server, test_spyshare as spy  # noqa: E402

DANO, EVA, IVO = "Dano-1459", "Eva-0001", "Ivo-0002"


class Relayed(server.Base):
    CONFIG = {}

    def setUp(self):
        super().setUp()
        self.core.cfg["relay"].update(listen="127.0.0.1:0", **self.CONFIG)
        for uid in (DANO, EVA, IVO):
            with self.core.tx() as c:
                c.execute("INSERT INTO users (userid, status, api_token_hash, vip) VALUES (?, 'ACTIVE', ?, ?)", (uid, sha("token of " + uid), uid == EVA))
        for k, v in (("SPARE_WAIT_S", 1), ("SWEEP_S", 0.2), ("KEEPALIVE_S", 0.1)):
            p = mock.patch.object(community_relay, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.relay = community_relay.Relay(self.core)
        self.relay.start()
        self.assertTrue(self.relay.on)
        self.addCleanup(self.relay.stop)
        self.who = threading.local()                        # which member this thread is
        p = mock.patch.object(tunnel, "_account", lambda: (f"http://127.0.0.1:{self.relay.port}", "token of " + getattr(self.who, "uid", DANO)))
        p.start()
        self.addCleanup(p.stop)
        self.owner = tunnel.Owner()

    def as_(self, uid, fn, *a):
        self.who.uid = uid
        try:
            return fn(*a)
        finally:
            self.who.uid = DANO

    def echo(self):
        """A server that sends back what it gets; its port."""
        s = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(s.close)

        def one(c):
            with c:
                while d := c.recv(65536):
                    c.sendall(d)

        def run():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(c,), daemon=True).start()
        threading.Thread(target=run, daemon=True).start()
        return s.getsockname()[1]

    def open(self, uid, sid):
        s = self.as_(uid, tunnel.connect, sid)
        self.addCleanup(s.close)
        s.settimeout(5)
        return s

    def code(self, uid, sid):
        with self.assertRaises(tunnel.TunnelError) as e:
            self.as_(uid, tunnel._open, sid)
        return e.exception.code


class Tunnel(Relayed):
    def test_bytes_go_both_ways_and_are_counted(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.assertEqual(self.relay.session(DANO, "pc/A", EVA), sid)
        self.assertNotEqual(self.relay.session(DANO, "pc/B", EVA), sid)
        self.owner.serve(sid, self.echo())
        data = os.urandom(200000)
        for n in (1, 2):                                        # the next spare follows
            s = self.open(EVA, sid)
            threading.Thread(target=s.sendall, args=(data,), daemon=True).start()
            got = b""
            while len(got) < len(data):
                got += s.recv(65536)
            self.assertEqual(got, data)
            self.assertTrue(spy.wait(lambda: self.relay.used(EVA) == n * len(data)))
            s.close()
        self.assertTrue(spy.wait(lambda: not self.relay.fresh))          # in the database
        self.assertEqual((self.relay.used(EVA), self.relay.used(DANO), self.relay.used()), (400000, 0, 400000))
        self.assertTrue(spy.wait(lambda: self.relay.state()["listeners"] == 0))

    def test_state_lists_who_listens(self):
        """The RELAY page of the admin."""
        self.assertEqual(self.relay.state()["rows"], [])
        sid = self.relay.session(DANO, "pc/B", EVA)
        self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.echo())
        s = self.open(EVA, sid)
        s.sendall(bytes(50000))
        self.assertTrue(spy.wait(lambda: self.relay.state()["rows"][0]["mb"] == 0.05))
        a, b = self.relay.state()["rows"]
        self.assertEqual((a["listener"], a["owner"], a["vfo"], a["on"], a["min"]), (EVA, DANO, "pc/B", True, 0))
        self.assertGreater(a["mbps"], 0)
        self.assertTrue(spy.wait(lambda: self.relay.state()["rows"][0]["mbps"] == 0))     # nothing flows any more
        self.assertEqual((b["vfo"], b["on"], b["ready"], b["mb"]), ("pc/A", False, False, 0))
        s.close()
        self.assertTrue(spy.wait(lambda: not any(r["on"] for r in self.relay.state()["rows"])))
        self.assertTrue(spy.wait(lambda: any(r["ready"] for r in self.relay.state()["rows"])))

    def test_only_the_two_members(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.echo())
        self.assertEqual(self.code(IVO, sid), 404)
        self.assertEqual(self.code("nobody", sid), 401)
        self.assertEqual(self.code(EVA, "0" * 32), 404)
        for vfo, who in (("pc", EVA), ("../A", EVA), (None, EVA), ("pc/A", DANO), ("pc/A", "Nobody-0000"), ("pc/A", None)):
            with self.assertRaises(Refused):
                self.relay.session(DANO, vfo, who)
        with socket.create_connection(("127.0.0.1", self.relay.port), timeout=5) as s:
            s.sendall(b"GET / HTTP/1.1\r\n\r\n")
            self.assertTrue(s.recv(100).startswith(b"HTTP/1.1 400"))

    def test_owner_is_away(self):
        self.assertEqual(self.code(EVA, self.relay.session(DANO, "pc/A", EVA)), 504)

    def test_sharing_switched_off(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, spy.free_port())                  # nobody listens there
        self.assertEqual(self.open(EVA, sid).recv(1), b"")

    def test_blocked_member_is_cut(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.echo())
        s = self.open(EVA, sid)
        s.sendall(b"x")
        self.assertEqual(s.recv(1), b"x")
        self.core.block(EVA, "boss", True)
        self.assertEqual(s.recv(1), b"")
        self.assertTrue(spy.wait(lambda: not self.owner.ports))         # the owner stops too

    def test_only_a_vip_listens(self):
        with self.assertRaises(Refused) as e:
            self.relay.session(DANO, "pc/A", IVO)
        self.assertEqual(e.exception.code, 403)
        self.assertEqual([self.relay.allowed(self.core.user(u)) for u in (DANO, EVA)], [False, True])
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.echo())
        s = self.open(EVA, sid)
        self.core.vip(EVA, "boss", False)                      # taken away while somebody listens
        self.assertEqual(s.recv(1), b"")
        self.assertFalse(self.relay.allowed(self.core.user(EVA)))

    def test_old_session_ends(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, 1)
        with mock.patch.object(community_relay, "IDLE_S", 0.3):
            self.assertTrue(spy.wait(lambda: not self.relay.sessions and not self.owner.ports))

    def test_api(self):
        self.core.cfg["server"]["data"] = self.core.data
        app = server.community_server.create_app(self.core, self.watch, self.debug, self.relay)
        self.web = app.test_client()
        d = self.api("POST", "me/relay", {"vfo": "pc/A", "listener": EVA}, token="token of " + DANO)
        self.assertEqual(self.relay.sessions[d["id"]].listener, EVA)
        self.api("POST", "me/relay", {"vfo": "pc/A", "listener": EVA}, token="x", code=401)
        self.api("POST", "me/relay", {"vfo": "pc/A"}, token="token of " + DANO, code=400)

    def test_switched_off(self):
        self.core.cfg["relay"]["listen"] = ""
        r = community_relay.Relay(self.core)
        r.start()
        self.assertFalse(r.on)
        with self.assertRaises(Refused):
            r.session(DANO, "pc/A", EVA)


class Limits(Relayed):
    CONFIG = {"max_kbps": "800", "member_gb": "0.0002"}              # 100 kB/s, 200 kB a month

    def test_rate_and_quota(self):
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.echo())
        s = self.open(EVA, sid)
        threading.Thread(target=lambda: s.sendall(bytes(5000000)), daemon=True).start()
        t, n = time.monotonic(), 0
        try:
            while d := s.recv(65536):
                n += len(d)
        except OSError:
            pass
        self.assertGreater(time.monotonic() - t, 0.8)               # the burst of one second, then the rate
        self.assertLess(n, 450000)
        with self.assertRaises(Refused) as e:
            self.relay.session(DANO, "pc/A", EVA)
        self.assertEqual(e.exception.code, 429)
        self.core.vip(IVO, "boss", True)
        self.relay.session(DANO, "pc/A", IVO)                       # another VIP still may


class Vfo(Relayed, spy.Base):
    """The whole way: SpyServer client -> tunnel -> relay -> tunnel -> SpyShare."""

    def setUp(self):
        Relayed.setUp(self)
        spy.Base.setUp(self)

    def block(self):
        return np.random.default_rng(1).integers(100, 156, 2 * 240000, np.uint8)         # long enough for the FFT

    def feed(self):
        raw = self.block()
        while not self.stop.wait(0.1):
            self.share.publish(raw, spy.FS, self.rx.cfg["center_hz"])

    def _read(self, c, blocks):
        try:
            c.read_async(blocks.append)
        except (RuntimeError, OSError) as e:
            self.error = repr(e)

    def test_listen(self):
        self.cfg["spyshare"].update(on=False, community=True, control=False)
        sid = self.relay.session(DANO, "pc/A", EVA)
        self.owner.serve(sid, self.cfg["spyshare"]["port"])
        t = self.share.ticket(EVA, "Eva", community_vfo.RELAY_BW)["ticket"]
        p = self.as_(EVA, lambda: spyserver.probe("relay:" + sid, ticket=t))
        self.assertIn(spy.FS, p["rates"])                           # the waterfall: the whole band
        self.assertEqual(p["iq_rates"], [])
        c = self.as_(EVA, lambda: spyserver.SpyServerSdr(16384, "relay:" + sid, ticket=t))
        self.addCleanup(c.close)
        c.set_sample_rate(spy.FS)
        c.set_center_freq(spy.CENTER)
        c.set_iq_bw(400000)                                         # WFM: more than the relay gives
        blocks = []
        threading.Thread(target=lambda: self._read(c, blocks), daemon=True).start()
        self.assertTrue(spy.wait(lambda: len(blocks) > 5 and c.fft_new, 10), getattr(self, "error", None))
        me = self.share.info()["clients"][0]
        self.assertEqual((me["member"], me["relay"], me["rate"]), (EVA, True, 150000))
        self.assertEqual(me["format"], "compact")                   # compact.py
        c.set_iq_bw(24000, 6000)
        self.assertTrue(spy.wait(lambda: self.share.info()["clients"][0]["rate"] < 10000))
        c.ask_compact, c.div = False, 0                              # an older listener: wide in 8 bits, as much data as 75 kS/s in 16
        self.share.clients[0]._setting(compact.SET_COMPACT, 0)
        for bw, fmt in ((400000, spyserver.FORMAT_UINT8), (24000, spyserver.FORMAT_INT16)):
            c.set_iq_bw(bw)
            self.assertTrue(spy.wait(lambda: self.share.info()["clients"][0]["format"] == spyshare.FMT_NAME[fmt]))
        self.share.clients[0]._setting(spyserver.SET_IQ_DECIMATION, 0)          # a client that does not keep the limit
        self.assertEqual(self.share.info()["clients"][0]["rate"], 150000)
        self.share.kick(uid=EVA)
        self.assertTrue(spy.wait(lambda: self.relay.state()["listeners"] == 0))


def load_tests(loader, _tests, _pattern):
    """Only the classes of this file, not the imported ones."""
    return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (Tunnel, Limits, Vfo))


if __name__ == "__main__":
    unittest.main()
