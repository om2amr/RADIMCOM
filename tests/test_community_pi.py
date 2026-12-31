"""Community mode of the rtltcp-manager (rpi/community_pi.py): off by default, the envelope of a message, the precision of the
place, only the topics of this device (never the local branch radimcom/v1/local/...), the command whitelist."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rpi"))
sys.path.insert(1, ROOT)
import community_pi as cp  # noqa: E402


class FakeMgr:
    def __init__(self):
        self.lock = threading.RLock()
        self.state = [{"serial": "S1", "server": "adsb", "running": True}, {"serial": "S2", "server": "rtl433", "running": True},
                      {"serial": "S3", "server": "rtl_tcp", "running": True}]
        self.profiles, self.calls = {}, []

    def run_dongle(self, s, a):
        self.calls.append(("run", s, a))
        return 200, {"ok": True}

    def set_server(self, s, k):
        self.calls.append(("server", s, k))
        return 200, {"ok": True}

    def restart_dongle(self, s):
        self.calls.append(("restart", s))
        return 200, {}

    def set_profile(self, s, p):
        self.calls.append(("profile", s, p))
        self.profiles[s] = p
        return 200, {"ok": True}


def settings(**kw):
    return dict({"on": True, "server": "broker.example", "userid": "Dano-1459", "grid6": "JN88WQ", "prec": "grid6",
                 "decoders": ["adsb", "ism", "sonde"], "ctl_enabled": True}, **kw)


def command(com, verb, payload):
    com.q.clear()
    com.command(verb, json.dumps(payload).encode() if not isinstance(payload, bytes) else payload)
    return json.loads(com.q[-1][1])


class CommunityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)
        patch = mock.patch.object(cp, "COMMUNITY_FILE", str(self.tmp_path / "community.json"))
        patch.start()
        self.addCleanup(patch.stop)
        self.com = cp.Community(FakeMgr(), "1.5.2", lambda: "SDR PI.3", {"ISM_PRESETS": {"433.92": (433920000, False), "868.3": (868300000, True)}})
        self.com.mgr_log = lambda m: None

    def test_off_by_default_and_hooks_do_nothing(self):
        com = self.com
        assert com.cfg["on"] is False and com.cfg["decoders"] == [] and com.cfg["ctl_enabled"] is False
        com.ism("S2", {"model": "X"})
        com.sonde("S3", {"serial": "A"})
        assert not com.active and len(com.q) == 0
        assert com.public()["has_password"] is False

    def test_settings_are_checked(self):
        com = self.com
        assert com.set({"on": True, "server": "b", "userid": "Dano-1459"})[0] == 400          # no place
        assert com.set(settings(decoders=["cw"]))[0] == 400                                     # only adsb / ism / sonde
        assert com.set(settings(userid="a/b"))[0] == 400
        assert com.set(settings(prec="exact", grid6="XX"))[0] == 400
        code, res = com.set(settings(password="secret"))
        assert code == 200 and res["community"]["password"] == "" and res["community"]["has_password"] is True
        assert (os.stat(cp.COMMUNITY_FILE).st_mode & 0o777) in (0o600, 0o666)              # 0o666: Windows has no modes
        assert com.set({"password": ""})[0] == 200 and com.cfg["password"] == "secret"           # empty keeps it

    def test_place_precision(self):
        com = self.com
        com.set(settings(prec="grid6"))
        assert com.loc() == {"lat": 48.688, "lon": 17.875, "grid": "JN88WQ", "prec": "grid6"}
        com.set(settings(prec="grid4"))
        assert com.loc()["grid"] == "JN88" and com.loc()["prec"] == "grid4"
        com.set(settings(prec="hidden"))
        assert com.loc() == {"prec": "hidden"}
        com.set(settings(prec="exact", loc={"lat": 48.10412, "lon": 17.11234}))
        assert com.loc() == {"lat": 48.1041, "lon": 17.1123, "grid": "JN88WQ", "prec": "exact"}

    def test_envelope_and_station_fields(self):
        com = self.com
        com.set(settings())
        e = com.envelope("sonde", "S3", 403000000, {"serial": "W1", "dist_km": 3, "az": 10})
        assert e["v"] == 1 and e["uid"] == "Dano-1459" and e["dec"] == "sonde" and e["dev"] == "rtl_tcp" and e["freq_hz"] == 403000000
        assert e["vfo"] == "SDR_PI_3.S3" and e["sw"] == "rtltcp 1.5.2" and len(e["id"]) == 36 and e["ts"].endswith("Z")
        assert e["data"] == {"serial": "W1"}                       # dist / az would tell the place
        com.set(settings(prec="exact", loc={"lat": 1.0, "lon": 2.0}))
        assert com.envelope("ism", "S2", None, {"dist_km": 3})["data"] == {"dist_km": 3}

    def test_hooks_throttle_and_topics(self):
        com = self.com
        com.set(settings())
        com.active = True
        com.ism("S2", {"model": "A", "id": 1, "freq": 433.92, "rssi": -5})
        com.ism("S2", {"model": "A", "id": 1, "freq": 433.92, "rssi": -9})        # the same packet again within a minute
        com.sonde("S3", {"serial": "W1", "freq_hz": 403000000})
        com.sonde("S3", {"serial": "W1", "freq_hz": 403000000})                     # within 5 s
        topics = [q[0] for q in com.q]
        assert topics == ["radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/dec/ism", "radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/dec/sonde"]
        assert json.loads(com.q[0][1])["freq_hz"] == 433920000
        com.set(settings(decoders=["adsb"]))
        com.active = True
        com.q.clear()
        com.ism("S2", {"model": "B"})
        assert len(com.q) == 0                                      # not enabled

    def test_state_is_read_by_the_community_tab(self):
        import community_users
        com = self.com
        com.set(settings())
        users = community_users.Users()
        self.assertTrue(users.message(com.topics()["state"], json.dumps(com.snapshot()).encode()))
        self.assertTrue(users.message(com.topics()["status"], b"online"))
        self.assertIn("Pi-SDR_PI_3", users.users["Dano-1459"])

    def test_only_community_topics_are_sent(self):
        com = self.com
        class Sock:
            sent = []

            def sendall(self, b):
                self.sent.append(b)
        com.set(settings())
        for bad in ("radimcom/v1/local/rtltcp/MYPI/status", "radimcom/v1/community/Dano-1459/device/radimcom/status", "radimcom/rtltcp/MYPI/status", "homeassistant/x/config", "radimcom/v1x/a"):
            with self.assertRaises(ValueError):
                com._publish(Sock(), bad, "x", 0, False)
        assert not Sock.sent
        com._publish(Sock(), "radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/dec/adsb", "x", 0, False)
        com._publish(Sock(), "radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/cmd/ack", "x", 0, False)
        assert len(Sock.sent) == 2

    def test_commands_whitelist(self):
        com = self.com
        com.set(settings())
        m = com.mgr
        assert command(com, "start", {"serial": "S3", "id": "1"})["ok"] and m.calls[-1] == ("run", "S3", "start")
        assert command(com, "stop", {"serial": "S1", "target": "decoder", "decoder": "adsb"})["ok"] and m.calls[-1] == ("server", "S1", "rtl_tcp")
        assert command(com, "start", {"serial": "S3", "target": "decoder", "decoder": "ism"})["ok"] and m.calls[-1] == ("server", "S3", "rtl433")
        a = command(com, "set", {"serial": "S1", "gain": 30})
        assert a["ok"] and m.profiles["S1"]["adsb"]["gain"] == 30 and m.calls[-1] == ("restart", "S1")
        assert command(com, "set", {"serial": "S2", "preset": "868.3"})["ok"] and m.profiles["S2"]["ism"]["preset"] == "868.3"
        n = len(m.calls)
        for verb, payload in (("reboot", {}), ("poweroff", {}), ("update", {}), ("start", {"serial": "nope"}), ("set", {"serial": "S1", "gain": 99}),
                              ("stop", {"serial": "S1", "target": "power"}), ("set", {"serial": "S3", "gain": 10}), ("start", b"not json")):
            assert command(com, verb, payload)["ok"] is False, (verb, payload)
        assert len(m.calls) == n                                     # nothing was run
        assert com.q[-1][0] == "radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/cmd/ack"

    def test_commands_are_rate_limited(self):
        com = self.com
        com.set(settings())
        res = [command(com, "status", {})["status"] for _ in range(8)]
        assert res.count(200) == 6 and res.count(429) == 2

    def test_server_sets_the_rates(self):
        com = self.com
        com.set(settings(ctl_enabled=False))

        def packet(payload):                                     # a retained PUBLISH as the broker sends it
            body = cp._str("radimcom/v1/community/sys/config") + payload
            return b"\x31" + cp._len(len(body)) + body

        com._handle(packet(b'{"v": 1, "rates": {"adsb_s": 30, "sonde_s": 0, "ism_repeat_s": "1", "state_s": 9999}}'))
        self.assertEqual(com.rates, {"adsb_s": 30, "sonde_s": 2, "ism_repeat_s": 60, "state_s": 300})
        com._handle(packet(b""))
        self.assertEqual(com.rates, {k: v[0] for k, v in cp.RATES.items()})

    def test_position_age_counts_to_the_sending(self):
        com = self.com
        patch = mock.patch.object(cp, "ADSB_DIR", str(self.tmp_path))
        patch.start()
        self.addCleanup(patch.stop)
        (self.tmp_path / "S1").mkdir()
        com.set(settings())
        com.active = True
        ac = {"hex": "4ca2d1", "seen": 1, "messages": 5, "lat": 48.9, "lon": 17.3, "seen_pos": 2}
        (self.tmp_path / "S1" / "aircraft.json").write_text(json.dumps({"now": 1000.0, "aircraft": [ac]}))
        with mock.patch.object(cp.time, "time", return_value=1003.5):
            com.adsb_poll()
        self.assertEqual(json.loads(com.q[0][1])["data"]["ac"][0]["seen_pos"], 5.5)

    def test_whole_again_from_time_to_time(self):
        """A receiver that started listening later gets the values that do not change."""
        com, now, data = self.com, [1000.0], {"model": "X", "id": 1, "temperature_C": 3}
        with mock.patch.object(cp.time, "monotonic", lambda: now[0]):
            sent = []
            for _ in range(145):                      # heard every 50 s for 2 hours, never changes
                sent.append(com.fresh("ism", ("X", "1"), data))
                now[0] += 50
        self.assertEqual(([x for x in sent if x][-1], sum(x is not None for x in sent)), (data, 13))

    def test_what_was_sent_is_not_sent_again(self):
        com = self.com
        com.set(settings())
        com.active = True

        def ism(at, **kw):
            com.q.clear()
            with mock.patch.object(cp.time, "monotonic", return_value=at):
                com.ism("S2", dict({"model": "A", "id": 1, "rssi": -5}, **kw))
            return json.loads(com.q[0][1])["data"] if com.q else None

        self.assertEqual(ism(100.0, temperature_C=3.0, humidity=80)["humidity"], 80)
        self.assertIsNone(ism(200.0, temperature_C=3.0, humidity=80))                  # nothing new
        row = ism(300.0, temperature_C=3.5, humidity=80)
        self.assertEqual((row["model"], row["id"], row["temperature_C"]), ("A", 1, 3.5))
        self.assertNotIn("humidity", row)
        self.assertEqual(ism(300.0 + cp.FORGET_S + 1, temperature_C=3.5, humidity=80)["humidity"], 80)   # back after a long silence
        self.assertEqual(set(cp.FIELDS), set(cp.DECODERS))                             # a new decoder needs its row

    def test_aircraft_fields_are_sent_once(self):
        com = self.com
        data = {"icao": "AA", "call": "RYR1", "alt_ft": 1000, "n": 1}
        self.assertEqual(com.fresh("adsb", ("S1", "AA"), data), data)
        self.assertIsNone(com.fresh("adsb", ("S1", "AA"), dict(data, n=9)))
        self.assertEqual(com.fresh("adsb", ("S1", "AA"), dict(data, alt_ft=1100, n=12)), {"icao": "AA", "alt_ft": 1100, "n": 12})

    def test_an_old_position_is_not_sent_again(self):
        com = self.com
        patch = mock.patch.object(cp, "ADSB_DIR", str(self.tmp_path))
        patch.start()
        self.addCleanup(patch.stop)
        (self.tmp_path / "S1").mkdir()
        com.set(settings())
        com.active = True

        def poll(at, messages, seen_pos):
            ac = {"hex": "4ca2d1", "seen": 1, "messages": messages, "lat": 48.9, "lon": 17.3, "seen_pos": seen_pos}
            (self.tmp_path / "S1" / "aircraft.json").write_text(json.dumps({"aircraft": [ac]}))
            com.q.clear()
            with mock.patch.object(cp.time, "monotonic", return_value=at):
                com.adsb_poll()
            return json.loads(com.q[0][1])["data"]["ac"][0] if com.q else None

        self.assertNotIn("lat", poll(100.0, 5, 35.6))     # older than the interval
        self.assertIn("lat", poll(110.0, 9, 4.0))         # new since the last message
        self.assertIsNone(poll(120.0, 12, 14.0))          # the same position and nothing else: no message

    def test_adsb_summary_only_changed_aircraft(self):
        com, tmp_path = self.com, self.tmp_path
        patch = mock.patch.object(cp, "ADSB_DIR", str(tmp_path))
        patch.start()
        self.addCleanup(patch.stop)
        (tmp_path / "S1").mkdir()
        com.set(settings())
        com.active = True
        f = tmp_path / "S1" / "aircraft.json"
        f.write_text(json.dumps({"aircraft": [{"hex": "4ca2d1", "flight": "RYR12AB ", "alt_baro": 37000, "gs": 450, "seen": 1, "messages": 5, "lat": 48.9, "lon": 17.3, "seen_pos": 2}]}))
        com.adsb_poll()
        com.adsb_poll()                                              # nothing changed: nothing sent
        assert [q[0] for q in com.q] == ["radimcom/v1/community/Dano-1459/device/Pi-SDR_PI_3/dec/adsb"]
        ac = json.loads(com.q[0][1])["data"]["ac"]
        assert ac[0]["icao"] == "4CA2D1" and ac[0]["call"] == "RYR12AB" and ac[0]["lat"] == 48.9 and ac[0]["seen_pos"] == 2

    def test_a_request_of_my_own_uid_from_another_device_is_answered(self):
        """LISTEN of the member's notebook to the member's own Pi (same login): the request of the own uid is answered like any other."""
        com = self.com
        com.cfg["userid"] = "Dano-1459"
        seen = []
        com.answer = lambda letter, who, rid: seen.append((letter, who, rid))
        ts = cp._iso()
        for who in ("Dano-1459", "Eva-0001"):
            t = com.request(f"{com.device()}/vfo/A/req/{who}", json.dumps({"v": 1, "id": "r-" + who, "ts": ts}).encode())
            t.join(5)
        self.assertEqual(seen, [("A", "Dano-1459", "r-Dano-1459"), ("A", "Eva-0001", "r-Eva-0001")])
        self.assertIsNone(com.request(f"{com.device()}/vfo/A/req/not a uid", json.dumps({"v": 1, "id": "x", "ts": ts}).encode()))    # the rest is still checked
        self.assertIsNone(com.request(f"{com.device()}/vfo/A/req/Eva-0001", json.dumps({"v": 1, "id": "y", "ts": "2001-01-01T00:00:00"}).encode()))

    def test_my_own_uid_gets_the_lan_address_never_the_relay(self):
        """The relay of the server refuses the owner himself: his notebook behind a closed port of the Pi gets the direct answer."""
        com = self.com
        com.cfg["userid"] = "Dano-1459"
        com.ports, com.ports_at, com.ip, com.relay = {8000: False}, time.monotonic(), "85.1.2.3", True
        com._dongles = lambda: [("S3", 11031, True, {"member": {"port": 8000}}, "k")]
        com.letter = lambda serial: "A"
        com._ctl = lambda st, key, msg: {"ok": True, "port": 8000, "ticket": "t" * 32}
        asked = []
        com.api = lambda *a, **k: asked.append(a) or {"id": "s" * 32}
        with mock.patch.object(cp, "lan_ip", lambda: "192.168.1.9"):
            mine, other = com._answer("A", "Dano-1459"), com._answer("A", "Eva-0001")
        self.assertEqual(mine, {"ok": True, "host": "85.1.2.3", "lan": "192.168.1.9", "port": 8000, "ticket": "t" * 32})
        self.assertEqual(other, {"ok": True, "relay": "s" * 32, "ticket": "t" * 32})        # a member over the relay
        self.assertEqual(len(asked), 1)


class TestLocalTopics(unittest.TestCase):
    """rtltcp_manager 1.5.3: the local branch and what happens to the topics of older versions."""

    def mqtt(self, prefix=""):
        import rtltcp_manager as rm
        m = rm.Mqtt.__new__(rm.Mqtt)
        m.cfg, m.state = {"prefix": prefix}, {"tx": 0}
        patch = mock.patch.object(rm, "host_name", lambda: "pi1")       # os.uname() exists only on Linux
        patch.start()
        self.addCleanup(patch.stop)
        return rm, m

    def test_default_and_saved_old_prefixes(self):
        rm, m = self.mqtt()
        self.assertTrue(m.prefix().startswith("radimcom/v1/local/rtltcp/"))
        for old in ("radimcom/v1/lan/rtltcp/pi1", "radimcom/rtltcp/pi1"):
            self.assertEqual(rm.Mqtt.new_prefix(old), "")
        self.assertEqual(rm.Mqtt.new_prefix("home/pi1"), "home/pi1")

    def test_old_retained_messages_are_cleared_only_with_the_default_prefix(self):
        rm, m = self.mqtt()
        old = m.old_prefixes()
        self.assertEqual([p.rsplit("/", 1)[0] for p in old], ["radimcom/v1/lan/rtltcp", "radimcom/rtltcp"])
        self.assertEqual(self.mqtt("home/pi1")[1].old_prefixes(), [])

        class Sock:
            def __init__(self):
                self.sent = []

            def sendall(self, b):
                self.sent.append(b)

        def packet(topic, payload, retain):
            body = rm.mqtt_str(topic) + payload
            return bytes([0x30 | retain]) + rm.mqtt_len(len(body)) + body

        sock, got = Sock(), []
        m.command = lambda sub, p: got.append(sub)
        m._handle(sock, packet(old[0] + "/status", b'{"a":1}', 1) + packet(old[0] + "/online", b"", 1)
                  + packet(old[0] + "/cmd", b"{}", 0) + packet(m.prefix() + "/cmd", b"{}", 0))
        self.assertEqual(sock.sent, [b"\x31" + rm.mqtt_len(len(rm.mqtt_str(old[0] + "/status"))) + rm.mqtt_str(old[0] + "/status")])
        self.assertEqual(got, ["cmd"])                      # an old topic is never a command


if __name__ == "__main__":
    unittest.main()
