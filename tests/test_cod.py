"""COMPOSITE DECODER: /api/sondepi (the sonde decoder of a Pi, servers faked, no network) and the checks of the page files
(every file index.html loads exists, the order the scripts need, node --check of the new scripts when node is installed)."""
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402

import sonde_remote  # noqa: E402

STATUS = {"sonde_installed": True, "host": "pi1", "cpu_pct": 12, "temp_c": 50.5,
          "dongles": [{"serial": "A1", "server": "sonde", "running": True, "sonde": {"n": 3}},
                      {"serial": "B2", "server": "rtl_tcp", "running": True},
                      {"running": True}]}
FRAMES = {"seq": 7, "frames": [{"sn": "S1", "lat": 48.1, "lon": 17.1}]}


def fake_get(url):
    return FRAMES if "/decoder/messages" in url else STATUS


class TestSondeRemote(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        self.local = True
        sonde_remote.register(app, lambda: ["10.0.0.5"], lambda: (48.0, 17.0), lambda req: self.local)
        self.c = app.test_client()

    def test_frames_only_of_the_sonde_dongle_and_dongle_without_serial_skipped(self):
        with mock.patch.object(sonde_remote, "_get", fake_get):
            d = self.c.get("/api/sondepi").get_json()
        self.assertEqual(d["station"], [48.0, 17.0])
        dg = d["servers"][0]["dongles"]
        self.assertEqual([x["serial"] for x in dg], ["A1", "B2"])
        self.assertEqual(dg[0]["seq"], 7)
        self.assertEqual(dg[0]["frames"][0]["sn"], "S1")
        self.assertNotIn("frames", dg[1])

    def test_since_is_passed_to_the_server(self):
        seen = []
        def g(url):
            seen.append(url)
            return fake_get(url)
        with mock.patch.object(sonde_remote, "_get", g):
            self.c.get('/api/sondepi?since={"10.0.0.5|A1": 4}')
        self.assertTrue(any("since=4" in u for u in seen), seen)

    def test_server_without_the_decoder_or_down_is_left_out(self):
        with mock.patch.object(sonde_remote, "_get", lambda u: {"sonde_installed": False}):
            self.assertEqual(self.c.get("/api/sondepi").get_json()["servers"], [])
        with mock.patch.object(sonde_remote, "_get", side_effect=OSError("down")):
            self.assertEqual(self.c.get("/api/sondepi").get_json()["servers"], [])
        self.assertEqual(self.c.get("/api/sondepi?since=garbage").status_code, 200)

    def test_command_only_from_this_computer_and_for_known_servers(self):
        self.local = False
        self.assertEqual(self.c.post("/api/sondepi", json={"server": "10.0.0.5", "action": "stop"}).status_code, 403)
        self.local = True
        self.assertEqual(self.c.post("/api/sondepi", json={"server": "6.6.6.6", "action": "stop"}).status_code, 400)


class TestPageFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_every_loaded_static_file_exists(self):
        refs = re.findall(r'(?:src|href)="/static/([^"?#]+)"', self.html)
        self.assertTrue(refs)
        missing = [r for r in refs if not os.path.isfile(os.path.join(ROOT, "static", r))]
        self.assertEqual(missing, [])

    def test_script_order(self):
        order = re.findall(r'<script src="/static/([^"?#]+)"', self.html)
        i = {n: order.index(n) for n in ("cod.js", "cod_pi.js", "cod_map.js", "comsrc.js", "cod_core.js", "cod_ism.js", "cod_air.js", "cod_ais.js")}
        self.assertLess(i["cod.js"], i["cod_pi.js"])
        self.assertLess(i["cod_pi.js"], i["comsrc.js"])      # comsrc.js uses piComFeeds / codMapSrcKeys hooks of these two
        self.assertLess(i["cod_map.js"], i["comsrc.js"])
        for n in ("cod_core.js", "cod_ism.js", "cod_air.js", "cod_ais.js"):
            self.assertLess(i["cod.js"], i[n])
        css = re.findall(r'<link rel="stylesheet" href="/static/([^"?#]+)"', self.html)
        self.assertLess(css.index("comsrc.css"), css.index("cod.css"))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_new_scripts_parse(self):
        for n in ("cod.js", "cod_core.js", "cod_pi.js", "cod_map.js", "cod_air.js", "cod_ais.js", "cod_ism.js", "comsrc.js", "fr24.js", "mapmemo.js"):
            r = subprocess.run(["node", "--check", os.path.join(ROOT, "static", n)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, n + ": " + r.stderr)


if __name__ == "__main__":
    unittest.main()
