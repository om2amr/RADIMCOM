"""freedvrep.py: the FreeDV Reporter client against a server of this test (no internet, nothing reaches qso.freedv.org)."""
import json
import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import freedvrep

NEW = {"sid": "a", "last_update": "2026-12-26T20:32:46.617877+00:00", "callsign": "KB8CR", "grid_square": "EM79uf",
       "version": "FreeDV 3.0.0", "rx_only": False, "connect_time": "2026-12-25T09:01:28+00:00"}


class Server:
    """A WebSocket server for one client at a time."""

    def __init__(self, refuse=False):
        self.refuse, self.got, self.conns = refuse, [], 0
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        self.c = None                    # the client
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, text, split=False):
        p = text.encode()
        n = len(p)
        size = bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536 else bytes([127]) + struct.pack(">Q", n)
        if split:                        # a message in two frames, the second cut in the middle on the wire
            a, b = p[:5], p[5:]
            self.c.sendall(bytes([0x01, len(a)]) + a)
            raw = bytes([0x80, 126]) + struct.pack(">H", len(b)) + b
            self.c.sendall(raw[:3])
            time.sleep(0.05)
            self.c.sendall(raw[3:])
        else:
            self.c.sendall(bytes([0x81]) + size + p)

    def event(self, *e):
        self.send("42" + json.dumps(e))

    def run(self):
        while True:
            try:
                self.c, _ = self.s.accept()
            except OSError:
                return
            self.conns += 1
            f = self.c.makefile("rb")
            try:
                while f.readline().strip():
                    pass
                self.c.sendall(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")
                self.send('0{"sid":"x","pingInterval":5000,"pingTimeout":5000}')
                while True:
                    _, b1 = f.read(2)
                    n = b1 & 127
                    if n == 126:
                        n = struct.unpack(">H", f.read(2))[0]
                    m = f.read(4)
                    p = bytes(b ^ m[i % 4] for i, b in enumerate(f.read(n))).decode()
                    self.got.append(p)
                    if p.startswith("40"):
                        if self.refuse and '"report"' in p:
                            self.send('44{"message":"bad callsign"}')
                        else:
                            self.send('40{"sid":"me"}')
                            self.event("bulk_update", [["new_connection", NEW], ["freq_change", dict(NEW, freq=7174000, sideband="USB")]])
                            self.event("connection_successful")
            except (OSError, ValueError, struct.error):
                pass

    def auth(self):
        return [json.loads(p[2:]) for p in self.got if p.startswith("40")]

    def events(self, name):
        return [e[1] for e in (json.loads(p[2:]) for p in self.got if p.startswith("42")) if e[0] == name]

    def close(self):
        self.s.close()
        if self.c:
            self.c.close()


class Dec:
    enabled, tx = True, None


class ReporterTest(unittest.TestCase):
    def make(self, refuse=False, **cfg):
        self.srv = Server(refuse)
        self.addCleanup(self.srv.close)
        self.dec, self.cfg, self.hz, self.ver, self.not_here = Dec(), cfg, 7174000, 2, ""
        self.ident = ("OM2AMR", "JN88WQ")
        r = freedvrep.Reporter(self.dec, self.cfg, lambda: None, lambda: self.ident, lambda: self.hz, lambda hz: self.ver, lambda: False,
                               lambda: self.not_here, "RADIMCOM test", connect=lambda: freedvrep.WebSocket("127.0.0.1", self.srv.port, False))
        self.addCleanup(lambda: setattr(self.dec, "enabled", False))
        return r

    def until(self, fn, s=6):
        t = time.time()
        while time.time() - t < s:
            if fn():
                return
            time.sleep(0.02)
        self.fail("not in time")

    def test_nothing_runs_when_not_asked(self):
        r = self.make()
        r.wake()
        self.assertIsNone(r.thread)
        self.assertEqual(self.srv.conns, 0)

    def test_view_sends_nothing_about_us(self):
        r = self.make(freedv_msg="hello")
        r.asked = r.clock()
        r.wake()
        self.until(lambda: r.state == "connected")
        r.on_heard("OK1ABC", 2, 5)
        time.sleep(0.6)
        self.assertEqual(self.srv.auth(), [{"role": "view", "protocol_version": 2}])
        self.assertEqual([p for p in self.srv.got if p.startswith("42")], [])
        s = r.info()["stations"]
        self.assertEqual([(x["call"], x["freq"], x["sb"]) for x in s], [("KB8CR", 7174000, "USB")])
        self.assertTrue(6500 < s[0]["km"] < 8500, s[0]["km"])
        self.assertNotIn("stations", r.info(r.rev))

    def test_report(self):
        r = self.make(freedv_qrv=True, freedv_msg="dipole 30 W")
        r.wake()
        self.until(lambda: self.srv.events("message_update"))
        a = self.srv.auth()[0]
        self.assertEqual((a["role"], a["callsign"], a["grid_square"], a["rx_only"]), ("report", "OM2AMR", "JN88WQ", False))
        self.assertEqual(self.srv.events("freq_change"), [{"freq": 7174000, "sideband": "USB"}])
        self.assertEqual(self.srv.events("tx_report"), [{"mode": "RADEV2", "transmitting": False}])
        for hz in (7174100, 7174200, 14236000):                        # turning the dial: only where it stops
            self.hz = hz
            time.sleep(0.1)
        self.until(lambda: len(self.srv.events("freq_change")) == 2)
        self.assertEqual(self.srv.events("freq_change")[-1]["freq"], 14236000)
        r.on_heard("OK1ABC", 2, 4.6)
        r.on_heard("noise?", 2, 4.6)
        self.until(lambda: self.srv.events("rx_report"))
        self.assertEqual(self.srv.events("rx_report"), [{"callsign": "OK1ABC", "mode": "RADEV2", "snr": 5}])
        self.dec.tx = {"v": 2}
        self.until(lambda: self.srv.events("tx_report")[-1]["transmitting"])
        self.srv.send("2")
        self.until(lambda: "3" in self.srv.got)
        r.cfg["freedv_qrv"] = False                                    # QRV off: the station leaves the list
        self.until(lambda: r.thread is None)
        self.assertEqual(r.state, "off")

    def test_v1_below_10_mhz_is_lsb_3_khz_higher(self):
        r = self.make(freedv_qrv=True)
        self.ver = 1
        r.wake()
        self.until(lambda: self.srv.events("tx_report"))
        self.assertEqual(self.srv.events("freq_change"), [{"freq": 7177000, "sideband": "LSB"}])
        self.assertEqual(self.srv.events("tx_report")[0]["mode"], "RADEV1")

    def test_who_hears_us_and_a_message_in_parts(self):
        r = self.make(freedv_qrv=True)
        r.wake()
        self.until(lambda: r.state == "connected")
        now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        self.srv.send("42" + json.dumps(["rx_report", {"sid": "a", "last_update": now, "callsign": "OM2AMR", "snr": -2, "mode": "RADEV2",
                                                         "receiver_callsign": "KB8CR"}]), split=True)
        self.until(lambda: r.stations["a"]["h"] == "OM2AMR")
        s = r.info()["stations"][0]
        self.assertTrue(s["me"])
        self.assertEqual(s["h_snr"], -2)
        self.srv.event("rx_report", {"sid": "a", "last_update": now, "callsign": "", "snr": 0, "mode": ""})
        self.until(lambda: not r.stations["a"]["h"])
        self.srv.event("remove_connection", {"sid": "a"})
        self.until(lambda: not r.stations)

    def test_refused_station_only_looks(self):
        r = self.make(refuse=True, freedv_qrv=True)
        r.asked = r.clock()
        r.wake()
        self.until(lambda: r.state == "connected")
        self.assertEqual([a["role"] for a in self.srv.auth()], ["report", "view"])
        self.assertIn("bad callsign", r.info()["error"])
        self.assertFalse(r.info()["reporting"])

    def test_not_reported(self):
        r = self.make(freedv_qrv=True)
        self.not_here = "an IQ file is played"
        self.assertIsNone(r.target())
        self.not_here, self.ident = "", ("", "JN88WQ")
        self.assertIsNone(r.target())
        for loc in ("", "JJ00AA"):       # not filled in
            self.ident = ("OM2AMR", loc)
            self.assertIsNone(r.target())
        self.cfg["freedv_qrv"] = False
        with self.assertRaises(ValueError):
            r.set({"qrv": True})
        self.ident = ("OM2AMR", "JN88WQ")
        self.dec.enabled = False
        self.cfg["freedv_qrv"] = True
        self.assertIsNone(r.target())

    def test_connects_again(self):
        old, freedvrep.RETRY_S = freedvrep.RETRY_S, (0.1,)
        self.addCleanup(setattr, freedvrep, "RETRY_S", old)
        r = self.make(freedv_qrv=True)
        r.wake()
        self.until(lambda: r.state == "connected")
        self.srv.c.shutdown(socket.SHUT_RDWR)
        self.until(lambda: self.srv.conns == 2 and r.state == "connected" and len(self.srv.events("freq_change")) == 2)

    def test_callsigns(self):
        for c in ("OM2AMR", "OK1ABC/P", "VE3/KG6AOV", "2E0XYZ", "W1A"):
            self.assertTrue(freedvrep.CALL_RE.match(c), c)
        for c in ("", "NOCALL", "12345", "OM2AMR?", "A" * 20):
            self.assertFalse(freedvrep.CALL_RE.match(c), c)


if __name__ == "__main__":
    unittest.main()
