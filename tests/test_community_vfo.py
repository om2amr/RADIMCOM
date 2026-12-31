"""community_vfo.py: two members and a broker in memory; the owner's VFO is a real SpyShare (spyshare.py) on this PC. And RETURN
of sources.py. No internet, no dongle.

Run: python -m unittest tests.test_community_vfo
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import community  # noqa: E402
import community_users as cu  # noqa: E402
import community_vfo as cv  # noqa: E402
import setup_sdr  # noqa: E402
import sources  # noqa: E402

DANO, EVA, IVO = "Dano-1459", "Eva-0001", "Ivo-0002"
SRC = f"cmty:{DANO}/shack/A"
TICKET = "0123456789abcdef" * 2
SID = "fedcba9876543210" * 2


class Broker:
    """Hands each message to the members whose subscription fits, as mosquitto does."""

    def __init__(self):
        self.members, self.log = [], []

    def publish(self, topic, payload, qos=0, retain=False):
        self.log.append((topic, json.loads(payload), retain))
        t = topic.split("/")
        for com, subs in self.members:
            for s in subs:
                s = s.split("/")
                if len(s) == len(t) and all(a in ("+", b) for a, b in zip(s, t)):
                    com.vfo.message(com.client, topic, payload.encode(), False)


def member(broker, uid, device, **cfg):
    c = dict(community.DEFAULTS, userid=uid, device=device, status="ACTIVE", share=True, receive=True, **cfg)
    com = SimpleNamespace(cfg=c, client=broker, conn={"status": "connected"}, vfos_fn=lambda: [{"name": "A", "port": 1}], users=cu.Users(),
                          wake=threading.Event(), checks=[], save=c.update)
    com._save = lambda **k: c.update(k)
    com.open, com.sessions = True, []

    def api(method, path, body=None, token=False):
        if path == "me/relay":
            if com.relay is not True:
                raise community.ApiError(com.relay, "refused")
            com.sessions.append(body)
            return {"id": SID}
        com.checks.append(body["ports"])
        return {"ip": com.ip, "ports": {str(p): com.open for p in body["ports"]}, "relay": com.relay}
    com.api, com.ip, com.relay = api, "62.65.54.1", False
    com.vfo = cv.CommunityVfo(com)
    broker.members.append((com, com.vfo.topics(uid, device, com.vfo.shares(), True)))
    return com


class Asking(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(cv, "ASK_S", 0.5)
        p.start()
        self.addCleanup(p.stop)
        self.b = Broker()
        self.dano = member(self.b, DANO, "shack")
        self.eva, self.ivo = member(self.b, EVA, "pc"), member(self.b, IVO, "pc")
        self.eva.ip = self.ivo.ip = "85.1.2.3"
        self.calls, self.answer = [], {"ok": True, "port": 5555, "ticket": TICKET}

        def vfo(name, path, body):
            self.calls.append((name, path, body))
            return self.answer
        self.dano.vfo._vfo = vfo
        for c in (self.dano, self.eva, self.ivo):
            self.addCleanup(c.vfo.pool.shutdown)

    def test_ticket(self):
        seen = []
        real = self.ivo.vfo.message
        self.ivo.vfo.message = lambda *a: (seen.append(a), real(*a))
        self.assertEqual(self.eva.vfo.ticket(SRC), ("62.65.54.1:5555", TICKET))
        self.assertEqual(self.calls, [("A", "ticket", {"uid": EVA, "nick": "Eva"})])
        self.assertFalse(seen)                                     # a third member gets none of it
        self.assertFalse([1 for _, _, retain in self.b.log if retain])
        self.eva.vfo.ticket(SRC)                                   # again soon: the same answer
        self.assertEqual(len(self.b.log), 2)
        self.eva.vfo.kept.clear()
        self.eva.ip = self.dano.ip                                 # behind the same router: the address in the LAN
        self.eva.vfo.ports_at = None
        with mock.patch("spyshare.lan_ip", lambda: "192.168.1.5"):
            self.assertEqual(self.eva.vfo.ticket(SRC)[0], "192.168.1.5:5555")

    def why(self, com=None):
        with self.assertRaises(RuntimeError) as e:
            (com or self.eva).vfo.ask(SRC)
        return str(e.exception)

    def test_refused(self):
        self.answer = {"ok": False, "why": "full"}
        self.assertEqual(self.why(), cv.WHY["full"])
        self.answer = None                                          # the VFO does not run
        self.assertEqual(self.why(), cv.WHY["off"])
        self.answer = {"ok": True, "port": 5555, "ticket": TICKET}
        self.dano.vfo.block(EVA, True)
        self.assertIn(("A", "kick", {"uid": EVA}), self.calls)
        self.assertEqual(self.why(), cv.WHY["blocked"])
        self.assertTrue(self.ivo.vfo.ask(SRC)["ok"])
        self.dano.vfo.block(EVA, False)
        self.assertTrue(self.eva.vfo.ask(SRC)["ok"])
        self.dano.cfg["share_vfo"] = False
        self.assertEqual(self.why(), cv.WHY["off"])
        self.b.members = self.b.members[1:]                         # the owner is offline
        self.assertIn("does not answer", self.why())

    def test_requests_are_limited_and_old_ones_dropped(self):
        for _ in range(cv.PER_MIN):
            self.eva.vfo.ask(SRC)
        self.assertIn("does not answer", self.why())
        self.assertTrue(self.ivo.vfo.ask(SRC)["ok"])
        n = len(self.calls)
        topic = f"{cu.TOP}{DANO}/device/shack/vfo/A/req/{IVO}"
        for p in ('{"v": 1, "ts": "2020-01-01T00:00:00Z", "id": "x"}', "[]", "{", '{"id": 5}', "[" * 1900):
            self.dano.vfo.message(self.b, topic, p.encode(), False)
        self.assertEqual(len(self.calls), n)

    def test_answer_of_a_stranger(self):
        good = {"ok": True, "host": "62.65.54.1", "lan": "192.168.1.5", "port": 5555, "ticket": TICKET}
        self.assertEqual(cv.clean_answer(good), good)
        for bad in ({"host": "127.0.0.1"}, {"host": "192.168.1.1"}, {"host": "evil.example"}, {"port": "5555"}, {"port": 0}, {"port": True},
                    {"ticket": "x"}, {"ticket": TICKET + "\n"}):
            self.assertIsNone(cv.clean_answer({**good, **bad}), bad)
        self.assertEqual(cv.clean_answer({**good, "lan": "8.8.8.8"})["lan"], "")
        self.assertEqual(cv.clean_answer({"ok": False, "why": "<b>"}), {"ok": False, "why": "off"})

    def test_ports_for_the_members(self):
        st = [{"spy_cm": {"max": 2, "n": 1, "range_hz": [24000000, 1766000000], "port": 5555, "ctl": True}}]
        self.dano.vfo.rows([{"vfo": "A", "on": True}], st)
        self.dano.vfo.pool.submit(lambda: None).result()
        end = time.monotonic() + 3
        while self.dano.vfo.checking and time.monotonic() < end:
            time.sleep(.01)
        row = self.dano.vfo.rows([{"vfo": "A", "on": True}], st)[0]
        self.assertEqual(row["spy"], {"max": 2, "n": 1, "range_hz": [24000000, 1766000000], "ctl": True, "open": True, "relay": False})
        self.assertEqual(self.dano.checks, [[5555]])                 # asked once
        self.assertEqual(cu.clean_vfo(dict(row, dev={}))["spy"], row["spy"])
        self.assertNotIn("spy", self.dano.vfo.rows([{"vfo": "A", "on": True}], [{"spy_cm": None}])[0])

    def test_a_device_of_the_owner_gets_the_direct_answer_never_the_relay(self):
        """The relay of the server refuses the owner himself (404): his notebook behind a closed port gets the LAN address instead."""
        nb = member(self.b, DANO, "notebook")
        self.addCleanup(nb.vfo.pool.shutdown)
        nb.ip = self.dano.ip                                        # behind the same router
        self.dano.vfo.tunnels.serve = lambda *a: self.fail("a relay session for the owner")
        self.dano.open, self.dano.relay = False, True
        with mock.patch("spyshare.lan_ip", lambda: "192.168.1.5"):
            a = nb.vfo.ask(SRC)
            self.assertEqual(nb.vfo.ticket(SRC), ("192.168.1.5:5555", TICKET))
        self.assertEqual(a, {"ok": True, "host": "62.65.54.1", "lan": "192.168.1.5", "port": 5555, "ticket": TICKET})
        self.assertEqual(self.dano.sessions, [])
        self.assertNotIn("max_bw", self.calls[0][2])                # the whole band, not the one of the relay
        served = []
        self.dano.vfo.tunnels.serve = lambda *a: served.append(a)
        self.assertEqual(self.eva.vfo.ask(SRC)["relay"], SID)       # a stranger still goes over it
        self.assertEqual(served, [(SID, 5555)])

    def test_relay(self):
        served = []
        self.dano.vfo.tunnels.serve = lambda *a: served.append(a)
        self.dano.open, self.dano.relay = False, True
        self.assertEqual(self.eva.vfo.ticket(SRC), ("relay:" + SID, TICKET))
        self.assertEqual(self.dano.sessions, [{"vfo": "shack/A", "listener": EVA}])
        self.assertEqual(served, [(SID, 5555)])
        self.assertEqual(self.calls[-1][2]["max_bw"], cv.RELAY_BW)
        self.assertNotIn(self.dano.ip, json.dumps(self.b.log))          # the listener does not learn the address
        row = self.dano.vfo.rows([{"vfo": "A", "on": True}], [{"spy_cm": {"max": 2, "n": 0, "range_hz": [1, 2], "port": 5555, "ctl": True}}])[0]
        self.assertEqual((row["spy"]["open"], row["spy"]["relay"]), (False, True))
        self.dano.vfo.ports[5555] = True                                # forwarded since then: directly
        self.assertEqual(self.eva.vfo.ask(SRC)["host"], self.dano.ip)
        self.dano.vfo.ports[5555] = False
        self.dano.relay = 429                                           # (known as on from the last check)
        self.assertEqual(self.why(), cv.WHY["quota"])
        self.dano.relay = 403
        self.assertEqual(self.why(), cv.WHY["vip"])
        self.dano.relay = 503
        self.assertEqual(self.why(), cv.WHY["relay"])
        good = {"ok": True, "relay": SID, "ticket": TICKET}
        self.assertEqual(cv.clean_answer(dict(good, host="62.65.54.1")), good)
        for bad in ({"relay": "../x"}, {"relay": None}, {"ticket": ""}):
            self.assertIsNone(cv.clean_answer({**good, **bad}))

    def test_foreign_vfo_is_not_passed_on(self):
        row = community.vfo_row("B", {"status": "running", "tune_hz": 7e6, "mode": "USB", "cmty_src": "Dano · VFO A", "driver": "spyserver"})
        self.assertEqual(row, {"vfo": "B", "on": True, "via": "Dano · VFO A"})
        self.assertEqual(cu.clean_vfo(row)["via"], "Dano · VFO A")

    def test_listen_twice(self):
        self.eva.vfos_fn = lambda: [{"name": "A", "port": 1, "serial": SRC}]
        with self.assertRaisesRegex(RuntimeError, "VFO A listens to it already"):
            self.eva.vfo.listen(DANO, "shack", "A")
        self.assertFalse(self.calls)                                # the owner is not asked, the running connection stays

    def test_label(self):
        self.assertEqual(cv.label(SRC), "Dano · VFO A")
        self.assertEqual(cv.label("192.168.1.5:5555"), "")


class Listed(unittest.TestCase):
    """SDR SOURCES: every VFO of another member that may be listened to, a dongle of a Pi included (a Pi that is down is not)."""

    @staticmethod
    def vfo(letter, model="", ant=None, **spy):
        return {"vfo": letter, "on": True, "dev": {"model": model, "type": "rtl_tcp"}, "ant": ant,
                "spy": dict({"open": True, "relay": False, "n": 0, "max": 4}, **spy)}

    def vfo_of(self, devs, mine=()):
        """A CommunityVfo of "Me-0000" (device "radimcom"); the other member DANO has devs, "Me-0000" has mine."""
        users = SimpleNamespace(list=lambda _r: ([{"uid": "Me-0000"}, {"uid": DANO}], 1),
                                one=lambda uid: {"devs": list(mine) if uid == "Me-0000" else devs})
        v = cv.CommunityVfo.__new__(cv.CommunityVfo)
        v.com = SimpleNamespace(client=object(), conn={"status": "connected"}, users=users, vfos_fn=lambda: [],
                                cfg={"receive": True, "userid": "Me-0000", "device": "radimcom"})
        v.offers, v.kept = {}, {}
        return v

    def listed(self, devs, mine=()):
        return self.vfo_of(devs, mine)._listed()

    def test_my_other_devices_are_sources_this_one_is_not(self):
        mine = [{"host": "radimcom", "pi": False, "up": True, "vfos": [self.vfo("A", "RTL-SDR")]},
                {"host": "Pi-SDRPI3", "pi": True, "up": True, "vfos": [self.vfo("A")]},
                {"host": "notebook", "pi": False, "up": True, "vfos": [self.vfo("B", "Airspy")]}]
        res = self.listed([], mine)
        self.assertEqual([r["serial"] for r in res], ["cmty:Me-0000/Pi-SDRPI3/A", "cmty:Me-0000/notebook/B"])
        self.assertEqual([r["owner"] for r in res], ["MY DEVICE · Pi-SDRPI3 A", "MY DEVICE · notebook B"])
        self.assertEqual(self.vfo_of([]).owner(f"cmty:{DANO}/shack/C"), "Dano · VFO C")

    def test_listen_refuses_only_this_device(self):
        v = self.vfo_of([])
        with self.assertRaises(RuntimeError) as e:
            v.listen("Me-0000", "radimcom", "A")
        self.assertIn("this computer", str(e.exception))
        for uid, host in (("Me-0000", "Pi-SDRPI3"), ("Me-0000", "notebook"), (DANO, "radimcom")):     # not refused for being mine
            with self.assertRaises(RuntimeError) as e:
                v.listen(uid, host, "A")
            self.assertIn("not in the list", str(e.exception))

    def test_pi_dongles_are_listed(self):
        res = self.listed([{"host": "Pi-SDRPI3", "pi": True, "up": True, "vfos": [self.vfo("A", ant={"name": "vertical"}), self.vfo("B")]},
                           {"host": "shack", "pi": False, "up": True, "vfos": [self.vfo("C", "RTL-SDR")]}])
        self.assertEqual([r["serial"] for r in res], [f"cmty:{DANO}/Pi-SDRPI3/A", f"cmty:{DANO}/Pi-SDRPI3/B", f"cmty:{DANO}/shack/C"])
        self.assertEqual([r["name"] for r in res], ["Pi-SDRPI3 A · vertical", "Pi-SDRPI3 B", "RTL-SDR"])
        self.assertTrue(all(cv.SRC_RE.fullmatch(r["serial"]) for r in res))

    def test_a_device_that_is_down_or_a_closed_port_is_not(self):
        res = self.listed([{"host": "Pi-SDRPI1", "pi": True, "up": False, "vfos": [self.vfo("A")]},
                           {"host": "Pi-SDRPI3", "pi": True, "up": True, "vfos": [self.vfo("A", open=False), self.vfo("B", open=False, relay=True)]}])
        self.assertEqual([r["serial"] for r in res], [f"cmty:{DANO}/Pi-SDRPI3/B"])

    def test_my_own_device_behind_a_closed_port_is_not(self):
        """The relay never serves the owner: only an open port makes a device of mine a source in SDR SOURCES."""
        mine = [{"host": "Pi-SDRPI3", "pi": True, "up": True, "vfos": [self.vfo("A", open=False, relay=True), self.vfo("B")]}]
        self.assertEqual([r["serial"] for r in self.listed([], mine)], ["cmty:Me-0000/Pi-SDRPI3/B"])


class Return(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        path = lambda *p: os.path.join(d.name, *p)  # noqa: E731
        for p in (mock.patch.object(sources, "data", path), mock.patch.object(cv, "data", path),
                  mock.patch.object(cv, "RETURN_FILE", path("vfo_return.json")), mock.patch.object(sources.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)
        self.procs = SimpleNamespace(alive=lambda n: True, stop=lambda n: None)
        self.dev = {"driver": "rtl", "serial": "SDR1"}, {"driver": "rtl", "serial": "SDR2"}
        self.far = {"driver": "spyserver", "serial": SRC, "member": True, "init": {"tune_hz": 14074000.0, "center_hz": 14100000.0, "sample_rate": 2400000}}
        self.vfos, errors = sources.build([{"device": ["rtl", "SDR1"]}, {"device": ["rtl", "SDR2"], "ppm": 7}], self.dev)
        self.assertFalse(errors)
        for v, hz in zip(self.vfos, (145e6, 7e6)):
            self.write(v["config"], {"tune_hz": hz, "ppm": v["init"]["ppm"], "note": "mine"})

    def write(self, f, d):
        with open(os.path.join(self.dir, f), "w", encoding="utf-8") as h:
            json.dump(d, h)

    def put(self, rows, devs=()):
        new, errors = sources.build(rows, (*self.dev, self.far, *devs))
        self.assertFalse(errors)
        sources.apply(new, self.vfos, self.procs, [], os.path.join(self.dir, "vfos.json"), {})
        return new

    A = {"device": ["rtl", "SDR1"]}
    FAR = {"device": ["spyserver", SRC]}

    def test_there_and_back(self):
        old = self.vfos[1]
        self.vfos = self.put([self.A, self.FAR])
        self.assertEqual(self.vfos[1]["init"]["tune_hz"], 14074000.0)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "config_B.json")))       # starts from init
        self.assertEqual(sources.current(self.vfos, self.procs)[1]["ret"], "SDR2")
        self.write("config_B.json", {"tune_hz": 1})
        other = dict(self.far, serial=f"cmty:{EVA}/pc/B")
        self.vfos = self.put([self.A, {"device": ["spyserver", other["serial"]]}], [other])        # to another member: the first one stays
        new, cfg = sources.returned(self.vfos, "B")
        self.assertEqual(new[1], old)
        self.assertEqual(cfg, {"tune_hz": 7e6, "ppm": 7, "note": "mine"})
        with self.assertRaises(ValueError):
            sources.returned(self.vfos, "A")
        sources.apply(new, self.vfos, self.procs, [], os.path.join(self.dir, "vfos.json"), {})
        self.assertEqual(cv.returns(), {})

    def test_the_dongle_is_taken(self):
        self.vfos = self.put([{"device": ["rtl", "SDR2"]}, self.FAR])
        with self.assertRaisesRegex(ValueError, "used by VFO A"):
            sources.returned(self.vfos, "B")

    def test_a_vfo_made_for_listening(self):
        self.vfos = self.put([self.A, {"device": ["rtl", "SDR2"]}, self.FAR])
        self.assertEqual([v["name"] for v in sources.returned(self.vfos, "C")[0]], ["A", "B"])

    def test_not_on_the_vfo_of_the_radio(self):
        self.write("rig.json", {"vfo": "B", "port": "COM7"})
        _, errors = sources.build([self.A, self.FAR], (*self.dev, self.far))
        self.assertIn("FT-897", errors[0])


if __name__ == "__main__":
    unittest.main()
