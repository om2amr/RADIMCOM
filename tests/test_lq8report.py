"""lq8report.py: the announcement for the live map of lq8.org, its pace and the answers (a small server on this PC; nothing
goes to the real one).

Run: python -m unittest tests.test_lq8report
"""
import http.server
import json
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lq8report  # noqa: E402
import spotting  # noqa: E402

T0 = 1_800_000_000 // 30 * 30          # an even slot


class Server(http.server.BaseHTTPRequestHandler):
    got, answer = [], (200, '{"ok":true}')

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.got.append((self.path, self.headers["User-Agent"], self.headers["Content-Type"], json.loads(body)))
        code, text = Server.answer
        self.send_response(code)
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *a):
        pass


class Announce(unittest.TestCase):
    def setUp(self):
        Server.got.clear()
        Server.answer = (200, '{"ok":true}')
        srv = http.server.HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_port}"
        self.urls = (base + "/a", base + "/b")
        p = mock.patch.object(lq8report, "URLS", self.urls)
        p.start()
        self.addCleanup(p.stop)
        self.now = T0
        self.log = []
        self.a = lq8report.Announcer("RADIMCOM 1.6beta4", self.log.append, lambda: self.now)

    def tx(self, band="20m", dial=14084000, hz=1200.4, dt=0):
        self.now += dt
        t = self.a.transmitted("OM0ABC", "JN88wq", band, dial, hz, self.now)
        if t:
            t.join(5)
        return t is not None

    def test_fields(self):
        self.tx()
        path, ua, ctype, d = Server.got[0]
        self.assertEqual((path, ua, ctype), ("/a", "RADIMCOM/1.6beta4", "application/json"))
        self.assertRegex(d.pop("inst"), r"^[0-9a-f]{16}$")
        self.assertEqual(d, {"v": 1, "call": "OM0ABC", "grid": "JN88", "band": "20m", "dial_hz": 14084000, "offset_hz": 1200,
                             "mode": "LQ8", "tx_ms": T0 * 1000, "app": "RADIMCOM-1.6beta4", "seq": 0})
        self.assertEqual(self.a.status()["sent"], 1)
        self.tx("40m", 7084000, dt=15)
        self.assertEqual((Server.got[1][3]["prev_band"], Server.got[1][3]["seq"]), ("20m", 1))
        self.assertEqual(len(Server.got), 2)                                    # one address is enough

    def test_pace(self):
        self.assertTrue(self.tx())
        self.assertFalse(self.tx(dt=290))                                     # the same frequency: 5 min
        self.assertTrue(self.tx(dt=10))
        self.assertFalse(self.tx(hz=900, dt=110))                             # another one: 2 min
        self.assertTrue(self.tx(hz=900, dt=10))
        self.assertTrue(self.tx("40m", 7084000, dt=15))                       # another band: at once
        inst = Server.got[-1][3]["inst"]
        self.assertTrue(self.tx("40m", 7084000, dt=3700))
        self.assertNotEqual(Server.got[-1][3]["inst"], inst)                  # after an hour a new number
        Server.answer = (200, '{"ok":true,"next_s":600}')
        self.tx(dt=15)
        self.assertFalse(self.tx(dt=590))                                     # the server asks for 10 min
        self.assertTrue(self.tx(dt=10))

    def test_refused(self):
        Server.answer = (403, '{"ok":false,"error":"unknown app"}')
        self.tx()
        self.assertEqual(len(Server.got), 1)                                    # no second address after a refusal
        s = self.a.status()
        self.assertEqual((s["sent"], s["failed"], s["error"]), (0, 1, "refused, HTTP 403: unknown app"))
        self.assertEqual(len(self.log), 1)
        self.assertFalse(self.tx(dt=30))                                      # and not at every transmission
        Server.answer = (200, "<html>")
        self.tx(dt=300)
        self.assertEqual(self.a.status()["failed"], 2)

    def test_no_connection(self):
        with mock.patch.object(lq8report, "URLS", ("http://127.0.0.1:9/", self.urls[1])), mock.patch.object(lq8report, "TIMEOUT_S", 1):
            self.tx()
        self.assertEqual([g[0] for g in Server.got], ["/b"])
        self.assertEqual((self.a.status()["sent"], self.a.status()["error"]), (1, ""))

    def test_only_when_switched_on(self):
        a = mock.Mock()
        for on, rx, n in ((False, "ok", 0), (True, None, 0), (True, "ok", 1)):
            with mock.patch.object(spotting, "_cfg", lambda: {"lq8org": on}), mock.patch.object(spotting, "_lq8", a), \
                    mock.patch.object(spotting, "_receiver", lambda: (rx and ("OM0ABC", "JN88wq"), "")):
                spotting.lq8_sent(14084000, 1200, T0)
            self.assertEqual(a.transmitted.call_count, n)
        a.transmitted.assert_called_with("OM0ABC", "JN88wq", "20m", 14084000, 1200, T0)


if __name__ == "__main__":
    unittest.main()
