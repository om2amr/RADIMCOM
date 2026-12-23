"""Receiving from the Pis on the PC: fr24.py (several ADS-B receivers), pi_mqtt.py (status / online / adsb topics),
pi_msgs.py (single messages) and rtltcp.heard() (the Pis found through MQTT). No network, no broker: the topics are fed by hand."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import fr24  # noqa: E402
import pi_mqtt  # noqa: E402
import pi_msgs  # noqa: E402
import rtltcp  # noqa: E402

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


NMEA = "!AIVDM,1,1,,A,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def path(self, name):
        return os.path.join(self.dir.name, name)


class TestFr24Receivers(Tmp):
    def setUp(self):
        super().setUp()
        self.old = fr24.CFG_FILE
        fr24.CFG_FILE = self.path("fr24.json")
        self.addCleanup(setattr, fr24, "CFG_FILE", self.old)

    def test_parse_addr(self):
        self.assertEqual(fr24.parse_addr("http://192.168.1.10/"), ("192.168.1.10", fr24.DEFAULT_PORT))
        self.assertEqual(fr24.parse_addr("192.168.1.10:31003"), ("192.168.1.10", 31003))
        with self.assertRaises(ValueError):
            fr24.parse_addr("a b")
        with self.assertRaises(ValueError):
            fr24.parse_addr("host", 70000)

    def test_old_single_receiver_becomes_the_first(self):
        with open(fr24.CFG_FILE, "w", encoding="utf-8") as f:
            json.dump({"host": "10.0.0.5", "port": 30003, "on": True, "radar": "F-ABCD1"}, f)
        rx = fr24.load_cfg()
        self.assertEqual([(r["name"], r["host"], r["on"]) for r in rx], [("FR24", "10.0.0.5", True)])
        fr24.save_cfg(rx)                          # the first one is also in the old keys (a downgrade keeps it)
        d = load(fr24.CFG_FILE)
        self.assertEqual((d["host"], d["port"], d["on"]), ("10.0.0.5", 30003, True))
        self.assertEqual(len(d["receivers"]), 1)

    def test_auto_list_adds_once_and_follows_the_server(self):
        rx = fr24.auto_list([], "10.0.0.9", "10.0.0.9", 30003, "ADS-B pi")
        self.assertEqual(len(rx), 1)
        self.assertTrue(rx[0]["auto"] and rx[0]["on"])
        self.assertIsNone(fr24.auto_list(rx, "10.0.0.9", "10.0.0.9", 30003, "ADS-B pi"))    # nothing changes
        moved = fr24.auto_list(rx, "10.0.0.9", "10.0.0.9", 30004, "ADS-B pi")                # the port followed
        self.assertEqual(moved[0]["port"], 30004)
        rx[0]["on"] = False                                                                   # the user's tick stays
        self.assertFalse(fr24.auto_list(rx, "10.0.0.9", "10.0.0.9", 30004, "ADS-B pi")[0]["on"])
        own = [{"id": "r1", "name": "FR24", "host": "10.0.0.7", "port": 30003, "on": True, "auto": False, "server": "", "radar": ""}]
        self.assertIsNone(fr24.auto_list(own, "x", "10.0.0.7", 30003, "dup"))               # the user has it already

    def test_receiver_saved_by_name_is_not_added_again(self):
        with mock.patch.object(rtltcp.socket, "gethostbyname", lambda h: {"pi.local": "10.0.0.9"}[h]), mock.patch.dict(rtltcp._ips, clear=True):
            named = fr24.auto_list([], "pi.local", "pi.local", 30003, "ADS-B pi")
            self.assertIsNone(fr24.auto_list(named, "10.0.0.9", "10.0.0.9", 30003, "ADS-B pi"))
            addr = fr24.auto_list([], "10.0.0.9", "10.0.0.9", 30003, "ADS-B pi")
            self.assertIsNone(fr24.auto_list(addr, "pi.local", "pi.local", 30003, "ADS-B pi"))
            self.assertEqual(len(fr24.auto_list(addr, "10.0.0.8", "10.0.0.8", 30003, "other")), 2)

    def test_sbs_text(self):
        self.assertEqual(fr24.sbs_text({"flight": "OKABC", "alt": 36000, "lat": 48.1, "lon": 17.1}), "OKABC · 36000 ft · 48.1000, 17.1000")


class TestPiMqtt(Tmp):
    def setUp(self):
        super().setUp()
        self.old = (pi_mqtt.FILE, fr24.CFG_FILE)
        pi_mqtt.FILE, fr24.CFG_FILE = self.path("rtltcp_mqtt.json"), self.path("fr24.json")
        self.addCleanup(lambda: (setattr(pi_mqtt, "FILE", self.old[0]), setattr(fr24, "CFG_FILE", self.old[1]), pi_mqtt._pis.clear()))
        pi_mqtt._pis.clear()

    def status(self, host="pi3", **kw):
        d = {"ip": "192.168.1.50", "port": 1233, "host": host, "version": "1.5.2", "dongles": 1, "time": time.time()}
        d.update(kw)
        pi_mqtt.on_status(f"{pi_mqtt.LOCAL}/{host}/status", json.dumps(d).encode(), kw.pop("retained", False))

    def test_status_online_and_last_will(self):
        self.status()
        d = load(pi_mqtt.FILE)
        self.assertEqual(d["192.168.1.50"]["host"], "pi3")
        self.assertEqual(d["192.168.1.50"]["prefix"], f"{pi_mqtt.LOCAL}/pi3")
        pi_mqtt.on_online(f"{pi_mqtt.LOCAL}/pi3/online", b"0", True)      # the last will: the Pi is gone
        self.assertEqual(load(pi_mqtt.FILE), {})

    def test_old_retained_status_and_bad_ip_ignored(self):
        pi_mqtt.on_status(f"{pi_mqtt.LOCAL}/a/status", json.dumps({"ip": "10.0.0.2", "time": time.time() - 3600}).encode(), True)
        pi_mqtt.on_status(f"{pi_mqtt.LOCAL}/b/status", json.dumps({"ip": "127.0.0.1", "time": time.time()}).encode(), False)
        pi_mqtt.on_status(f"{pi_mqtt.LOCAL}/c/status", b"not json", False)
        self.assertEqual(pi_mqtt._pis, {})

    def test_running_adsb_decoder_becomes_a_receiver(self):
        self.status()
        pi_mqtt.on_adsb(f"{pi_mqtt.LOCAL}/pi3/adsb/SDR1", json.dumps({"state": "running", "sbs_port": 30003}).encode(), False)
        rx = fr24.load_cfg()
        self.assertEqual([(r["host"], r["port"], r["auto"]) for r in rx], [("192.168.1.50", 30003, True)])
        pi_mqtt.on_adsb(f"{pi_mqtt.LOCAL}/pi3/adsb/SDR1", json.dumps({"state": "running", "sbs_port": 30003}).encode(), True)  # retained: ignored
        self.assertEqual(len(fr24.load_cfg()), 1)

    def test_rtltcp_heard_reads_the_file(self):
        self.status()
        import paths
        old = paths.data
        paths.data = lambda name, _d=self.dir.name: os.path.join(_d, "rtltcp_mqtt.json" if name == "rtltcp_mqtt.json" else name)
        self.addCleanup(setattr, paths, "data", old)
        h = [x for x in rtltcp.heard() if x["host"] == "192.168.1.50"]
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]["server"], h[0]["kind"], h[0]["name"]), ("192.168.1.50", "manager", "pi3"))


class TestServersFound(unittest.TestCase):
    def test_server_saved_by_name_is_not_found_again(self):
        asked = []

        def dns(h):
            asked.append(h)
            if h != "pi.local":
                raise OSError("not found")
            return "10.0.0.9"
        around = [{"server": "10.0.0.9", "host": "10.0.0.9"}, {"server": "10.0.0.8", "host": "10.0.0.8"}]
        with mock.patch.object(rtltcp.socket, "gethostbyname", dns), mock.patch.object(rtltcp, "heard", lambda: around), \
                mock.patch.dict(rtltcp._ips, clear=True):
            for _ in range(2):
                self.assertEqual(rtltcp.servers_found({"rtltcp_servers": ["pi.local", "gone.local"]}), ["10.0.0.8"])
            self.assertEqual(sorted(asked), ["gone.local", "pi.local"])      # asked once, the answer is kept


class TestCommand(Tmp):
    """A command through MQTT: never again over HTTP once it was sent."""
    P = f"{pi_mqtt.LOCAL}/pi3"
    CMD = {"action": "restart", "serial": "S1"}

    def setUp(self):
        super().setUp()
        self.sent = []
        for p in (mock.patch.dict(pi_mqtt._pis, {"pi3": {"ip": "10.0.0.9", "host": "pi3", "version": "1.5.3", "prefix": self.P,
                                                         "last_seen": time.time()}}, clear=True),
                  mock.patch.object(pi_mqtt.mqtt, "state", lambda: {"status": "connected"}),
                  mock.patch.object(pi_mqtt.mqtt, "publish", self.publish)):
            p.start()
            self.addCleanup(p.stop)
        self.answers = []

    def publish(self, topic, payload):
        self.sent.append((topic, json.loads(payload)))
        for a in self.answers:
            pi_mqtt.on_result(self.P + "/cmd/result", json.dumps(a).encode(), False)
        return True

    def test_answer(self):
        self.answers = [{"action": "stop", "serial": "S1", "status": 200}, {"action": "restart", "serial": "S1", "status": 200, "ok": True}]
        self.assertEqual(pi_mqtt.command("10.0.0.9", self.CMD), self.answers[1])      # the late answer to "stop" is not it
        self.assertEqual(self.sent, [(self.P + "/cmd", self.CMD)])

    def test_no_answer_is_an_error_not_a_second_try(self):
        self.assertEqual(pi_mqtt.command("10.0.0.9", self.CMD, 0.05)["status"], 504)
        self.assertEqual(len(self.sent), 1)

    def test_old_manager_and_unknown_pi_use_http(self):
        self.assertIsNone(pi_mqtt.command("10.0.0.8", self.CMD))
        pi_mqtt._pis["pi3"]["version"] = "1.4.9"
        self.assertIsNone(pi_mqtt.command("10.0.0.9", self.CMD))
        self.assertEqual(self.sent, [])


class TestPiMsgs(unittest.TestCase):
    def setUp(self):
        pi_msgs._rings.clear()

    def test_ais_message_is_decoded_again(self):
        rec = pi_msgs._ais_record({"nmea": [NMEA], "channel": "A"})
        self.assertIsNotNone(rec)
        self.assertEqual(rec["channel"], "A")
        self.assertEqual(rec["freq_hz"], 161975000)
        self.assertIsNone(pi_msgs._ais_record({"nmea": ["!AIVDM,1"]}))

    def test_sonde_ring_numbers_and_limits(self):
        for i in range(3):
            pi_msgs._add("sonde", f"{pi_msgs.LOCAL}/pi3/sonde/SDR1", json.dumps({"serial": f"S{i}"}).encode(), False)
        pi_msgs._add("sonde", f"{pi_msgs.LOCAL}/pi3/sonde/SDR1", b'{"serial": "old"}', True)      # retained: ignored
        pi_msgs._add("sonde", f"{pi_msgs.LOCAL}/pi3/sonde/SDR1", b"junk", False)
        (key, r), = pi_msgs._rings.items()
        self.assertEqual(key, ("sonde", "pi3", "SDR1"))
        self.assertEqual([m[2]["serial"] for m in r["ring"]], ["S0", "S1", "S2"])
        self.assertEqual(r["total"], 3)


if __name__ == "__main__":
    unittest.main()
