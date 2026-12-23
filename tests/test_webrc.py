"""WebRC (webrc.py): only listed paths and settings pass, one VFO per user, the processes end by themselves."""
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import paths  # noqa: E402

_env = os.environ.get("RADIMCOM_DATA")
import webrc  # noqa: E402
if _env is None:
    os.environ.pop("RADIMCOM_DATA", None)        # not for the tests that start processes of their own


class FakeProc:
    def __init__(self):
        self.code, self.stdin = None, self

    def close(self):
        self.code = 0

    def poll(self):
        return self.code

    def wait(self, _t=None):
        return self.code


class Vfo(http.server.BaseHTTPRequestHandler):
    """Stands in for app.py: answers with what it got."""

    def _do(self):
        n = int(self.headers.get("Content-Length") or 0)
        b = json.dumps({"path": self.path, "method": self.command, "body": self.rfile.read(n).decode(),
                        "cookie": self.headers.get("Cookie")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    do_GET = do_POST = do_PATCH = do_DELETE = _do

    def log_message(self, *_a):
        pass


class WebRcTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (paths.DATA, webrc.CONFIG)
        paths.DATA = self.tmp.name
        webrc.CONFIG = os.path.join(self.tmp.name, "webrc.json")
        webrc._cfg.update(mtime=None, v=dict(webrc.DEFAULTS))
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Vfo)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        servers = [{"id": i, "name": i.upper(), "addr": f"{i}.example:5555", "tune_hz": hz, "min_hz": 0, "max_hz": 30000000, "device": "HF+"}
                   for i, hz in (("s1", 7100000), ("s2", 98000000))]
        self.cfg = dict(webrc.DEFAULTS, first_port=self.srv.server_port, max_sessions=2, servers=servers,
                        users={n: {"code": webrc.code_hash(n + "-code")} for n in ("eva", "jan", "ivo")})
        webrc.save_cfg(self.cfg)
        self.folders = []
        self.sessions = webrc.Sessions(spawn=lambda f: self.folders.append(f) or FakeProc())
        self.app = webrc.make_app(self.sessions)
        self.c = self.login("eva")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        paths.DATA, webrc.CONFIG = self.old
        self.tmp.cleanup()

    def login(self, name):
        c = self.app.test_client()
        self.assertEqual(c.post("/webrc/login", json={"code": name + "-code"}).status_code, 200)
        return c

    def start(self, c, sid):
        return c.post("/webrc/source", json={"id": sid}).status_code

    def test_login_needed(self):
        c = self.app.test_client()
        self.assertEqual(c.post("/webrc/login", json={"code": "x"}).status_code, 403)
        self.assertEqual(c.post("/webrc/login", json={"code": None}).status_code, 403)
        for p in ("/webrc/info", "/v/api/state", "/api/vfos"):
            self.assertEqual(c.get(p).status_code, 401, p)

    def test_removed_user_is_out(self):
        webrc.save_cfg(dict(self.cfg, users={}))
        webrc._cfg["mtime"] = None
        self.assertEqual(self.c.get("/webrc/info").status_code, 401)

    def test_only_listed_paths(self):
        self.assertEqual(self.start(self.c, "s1"), 200)
        for m, p in (("GET", "api/data/list"), ("GET", "api/iqplay/browse"), ("POST", "api/quit"), ("POST", "api/tx"), ("POST", "api/rig"),
                     ("POST", "api/spotting"), ("POST", "api/sat/amsat/reports"), ("POST", "api/sat/doppler"), ("POST", "api/memories/preview"),
                     ("PATCH", "api/memories/preview"), ("DELETE", "api/memories/bulk"), ("GET", "api/state/../data/list"), ("POST", "api/state")):
            self.assertEqual(self.c.open("/v/" + p, method=m, json={}).status_code, 403, p)
        r = self.c.get("/v/api/state?x=1")
        self.assertEqual((r.status_code, r.json["path"]), (200, "/api/state?x=1"))
        self.assertIsNone(r.json["cookie"])
        self.assertNotIn("Access-Control-Allow-Origin", r.headers)
        self.assertEqual(self.c.patch("/v/api/memories/ab12", json={}).status_code, 200)

    def test_set_keys(self):
        self.start(self.c, "s1")
        r = self.c.post("/v/api/set", json={"tune_hz": 7e6, "rec": False, "wspr": False})
        self.assertEqual(json.loads(r.json["body"]), {"tune_hz": 7e6})
        for bad in ({"rec_iq": True}, {"tx_enabled": True}, {"spy_full_iq": True}, {"adsb": True}, {"mode": "DSD"}, [1], {"iq_share": {"a": 1}}):
            self.assertEqual(self.c.post("/v/api/set", json=bad).status_code, 403, bad)

    def test_sonde_records_nothing(self):
        self.start(self.c, "s1")
        self.assertEqual(self.c.post("/v/api/sonde", json={"action": "rec_iq", "secs": 60}).status_code, 403)
        self.assertEqual(self.c.post("/v/api/sonde", json={"action": "clear"}).status_code, 200)

    def test_foreign_origin(self):
        r = self.c.post("/webrc/source", json={"id": "s1"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_one_vfo_per_user_and_places(self):
        self.assertEqual(self.start(self.c, "s1"), 200)
        self.assertEqual(self.start(self.c, "s2"), 200)           # another receiver replaces the first
        self.assertEqual(len(self.sessions.by_user), 1)
        jan, ivo = self.login("jan"), self.login("ivo")
        self.assertEqual(self.start(jan, "s2"), 409)              # one connection to a SpyServer
        self.assertEqual(self.start(jan, "s1"), 200)
        self.assertEqual(self.start(ivo, "s1"), 409)              # full
        self.assertEqual(self.start(self.c, "nix"), 404)
        self.assertEqual(len({s.port for s in self.sessions.by_user.values()}), 2)

    def test_events_are_compressed(self):
        self.start(self.c, "s1")
        r = self.c.get("/v/api/events?cid=a", headers={"Accept-Encoding": "gzip, br"})
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertEqual(json.loads(zlib.decompressobj(31).decompress(r.data))["path"], "/api/events?cid=a")
        for path, enc in (("/v/api/events", "identity"), ("/v/api/audio", "gzip")):      # not asked for / the sound as it is
            r = self.c.get(path, headers={"Accept-Encoding": enc})
            self.assertNotIn("Content-Encoding", r.headers)
            self.assertEqual(json.loads(r.data)["path"], path[2:])

    def test_config_of_the_process(self):
        self.cfg["servers"][0]["rates"] = [2500000, 1250000, 625000]
        webrc.save_cfg(self.cfg)
        self.start(self.c, "s1")
        path = os.path.join(self.folders[0], "config_A.json")
        with open(path, encoding="utf-8") as f:
            c = json.load(f)
        self.assertEqual((c["host"], c["tune_hz"], c["mode"], c["tx_enabled"]), ("127.0.0.1", 7100000, "USB", False))
        self.assertEqual(c["sample_rate"], 1250000)               # not the widest: max_rate
        c.update(tune_hz=7050000, spy_full_iq=True, logs={"ft8": True})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(c, f)
        self.sessions.stop("eva")
        self.start(self.c, "s1")                                  # the same receiver: the frequency of the user stays
        with open(path, encoding="utf-8") as f:
            c = json.load(f)
        self.assertEqual(c["tune_hz"], 7050000)
        self.assertNotIn("spy_full_iq", c)
        self.assertNotIn("logs", c)

    def test_idle_session_ends_and_tidies(self):
        self.start(self.c, "s1")
        s = self.sessions.by_user["eva"]
        os.makedirs(os.path.join(self.folders[0], "sstv"))
        s.streams = 1
        self.sessions.reap(now=s.seen + 9999)
        self.assertIn("eva", self.sessions.by_user)               # somebody listens
        s.streams = 0
        self.sessions.reap(now=s.seen + 10)
        self.assertIn("eva", self.sessions.by_user)
        self.sessions.reap(now=s.seen + 9999)
        self.assertNotIn("eva", self.sessions.by_user)
        self.assertEqual(sorted(os.listdir(self.folders[0])), ["config_A.json", "vfos.json"])

    def test_page(self):
        self.assertIn(b"Access code", self.c.get("/").data)
        self.start(self.c, "s1")
        page = self.c.get("/").data
        self.assertIn(b"/static/webrc.js", page)
        self.assertLess(page.index(b"/static/app.js"), page.index(b"/static/webrc.js"))
        self.assertEqual(self.c.get("/api/vfos").json[0]["base"], "/v")


if __name__ == "__main__":
    unittest.main()
