"""webguard.py: the pages of RADIMCOM and programs may use the API, the pages of strangers may not.

Run: python -m unittest tests.test_webguard
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from flask import Flask, jsonify

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import iqplay  # noqa: E402
import webguard  # noqa: E402

PC = "192.168.1.5:8441"


class Guard(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        p = mock.patch.object(webguard, "data", lambda *n: os.path.join(self.dir.name, *n))
        p.start()
        self.addCleanup(p.stop)
        self.calls = 0
        app = Flask(__name__)
        webguard.register(app, cors=True)

        @app.route("/api/set", methods=["GET", "POST"])
        def api_set():
            self.calls += 1
            return jsonify(ok=True)

        @app.route("/")
        def page():
            return "page"

        iqplay.register(app, None, None, None)
        self.web = app.test_client()

    def ask(self, host=PC, path="/api/set", method="POST", **headers):
        h = {k.replace("_", "-"): v for k, v in headers.items()}
        return self.web.open(path, method=method, headers={"Host": host, **h})

    def allow(self, *names):
        with open(os.path.join(self.dir.name, "vfos.json"), "w", encoding="utf-8") as f:
            json.dump({"allowed_hosts": list(names)}, f)

    def test_own_page_from_the_port_of_the_launcher(self):
        for page, host in (("http://192.168.1.5:8434", PC), ("https://192.168.1.5:9434", "192.168.1.5:9441"), ("http://localhost:8434", "localhost:8441"),
                           ("http://localhost:8434", "127.0.0.1:8441"), ("http://radim-pc:8434", "radim-pc:8441"), ("http://pc.local:8434", "pc.local:8441"),
                           ("http://[::1]:8434", "[::1]:8441"), ("http://RADIM-PC:8434", "radim-pc:8441")):
            r = self.ask(host, Origin=page)
            self.assertEqual((r.status_code, r.headers.get("Access-Control-Allow-Origin")), (200, page), page)
            self.assertIn("Origin", r.headers["Vary"])

    def test_programs_send_no_origin(self):
        self.assertEqual(self.ask().status_code, 200)
        self.assertEqual(self.ask("127.0.0.1:8441").status_code, 200)

    def test_page_of_a_stranger(self):
        for origin in ("https://evil.example", "http://192.168.1.77", "null", "", "http://192.168.1.5.evil.example", "http://[bad"):
            for method in ("GET", "POST", "OPTIONS"):
                r = self.ask(method=method, Origin=origin)
                self.assertEqual(r.status_code, 403, (origin, method))
                self.assertNotIn("Access-Control-Allow-Origin", r.headers)
        self.assertEqual(self.calls, 0)

    def test_picture_or_link_on_a_foreign_page(self):
        site = {"Sec_Fetch_Site": "cross-site"}
        self.assertEqual(self.ask(method="GET", Sec_Fetch_Mode="no-cors", Sec_Fetch_Dest="image", **site).status_code, 403)
        self.assertEqual(self.ask(method="GET", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document", **site).status_code, 403)
        self.assertEqual(self.ask(method="GET", path="/", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="document", **site).status_code, 200)
        self.assertEqual(self.ask(method="GET", path="/", Sec_Fetch_Mode="navigate", Sec_Fetch_Dest="iframe", **site).status_code, 403)
        self.assertEqual(self.ask(method="GET", Sec_Fetch_Site="same-site", Sec_Fetch_Mode="cors").status_code, 200)

    def test_dns_rebinding(self):
        for host in ("evil.example:8441", "evil.example.:8441", "192.168.1.5.nip.io:8441", "local:8441.evil.example"):
            self.assertEqual(self.ask(host, method="GET").status_code, 403, host)
            self.assertEqual(self.ask(host, Origin="http://" + host).status_code, 403, host)
        self.assertEqual(self.calls, 0)

    def test_allowed_hosts(self):
        self.allow("Radio.Example.org")
        self.assertEqual(self.ask("radio.example.org", Origin="https://radio.example.org").status_code, 200)
        self.assertEqual(self.ask(Origin="https://radio.example.org").status_code, 200)       # its pages may use the API
        self.assertEqual(self.ask("other.example.org", Origin="https://other.example.org").status_code, 403)

    def test_damaged_vfos_json(self):
        for text in ("", "[]", '{"allowed_hosts": 5}', '{"allowed_hosts": [1, null]}'):
            with open(os.path.join(self.dir.name, "vfos.json"), "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(webguard.allowed_hosts(), set(), text)

    def test_network_share_only_for_our_page(self):
        with mock.patch.object(iqplay, "browse", lambda d: {"dir": d}):
            for share in ("\\\\nas\\iq", "//nas/iq", "\\/nas/iq"):
                q = {"path": "/api/iqplay/browse?dir=" + share, "method": "GET"}
                self.assertEqual(self.ask(**q).status_code, 403, share)
                self.assertEqual(self.ask(Referer="https://evil.example/", **q).status_code, 403, share)
                self.assertEqual(self.ask(Origin="http://192.168.1.5:8434", **q).status_code, 200, share)
                self.assertEqual(self.ask(Referer="http://192.168.1.5:8441/", **q).status_code, 200, share)
            self.assertEqual(self.ask(path="/api/iqplay/browse?dir=C:\\", method="GET").status_code, 200)


if __name__ == "__main__":
    unittest.main()
