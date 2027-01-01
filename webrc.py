"""WebRC: RADIMCOM on a public server for invited users, in the browser, without a dongle (SpyServers as the receivers).

    python webrc.py                                  the gateway (the settings in webrc.json of its data folder)
    python webrc.py adduser <name>                   a new access code of a user (shown once, only its hash is stored)
    python webrc.py deluser <name>
    python webrc.py addserver sdr://host[:port] "<name>"     a receiver for the list (asked once for its range)
    python webrc.py delserver <id>

Each user has one VFO: an own receiver process (app.py --vfo A) with an own data folder (RADIMCOM_DATA), listening only on
127.0.0.1. The page is the normal one; it reaches the process only through this gateway under /v/. The API of RADIMCOM has
no login and was made for a home network (files, settings, transmitting, switching off), so nothing passes unless it is
listed here: ALLOW (paths) and SET_KEYS (settings of /api/set). What is not available stays on the page, dark
(static/webrc.js).

Cost: the gateway ~35 MB and well under 1 % of a core (it copies the streams); a user = one VFO process, nothing runs
while nobody listens: a process without an open page ends after idle_s.
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import zlib

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("RADIMCOM_DATA", os.path.join(BASE_DIR, "data", "webrc"))

from flask import Flask, Response, jsonify, request, send_from_directory, session  # noqa: E402

from paths import BASE, data  # noqa: E402

CONFIG = data("webrc.json")
DEFAULTS = {"host": "127.0.0.1", "port": 8030, "first_port": 8441, "max_sessions": 1, "idle_s": 120, "max_rate": 1300000, "users": {}, "servers": []}
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,31}")
VFO_TIMEOUT_S = 30           # the event stream sends a ping every 15 s
STOP_WAIT_S = 8
KEEP_FILES = (".json", ".bak")      # what stays of a user's folder after the session (memories, location, settings)

# the decoders made in Python that work with a narrow I/Q; the others need a whole band or a program built for Linux
DECODERS = ("ft8", "msk144", "cw", "rtty", "sstv", "packet", "bpsk", "acars", "ais", "navtex", "sonde", "wefax")
MODES = ("AM", "FM", "WFM", "LSB", "USB", "CW")
# the keys of /api/set that pass (checked by app.py as always)
SET_KEYS = frozenset(DECODERS) | frozenset((
    "ft8_proto", "tune_hz", "center_hz", "view_hz", "zoom", "mode", "bandwidth", "gain", "smart_agc", "squelch", "squelch_mode",
    "stereo_on", "notch", "notch_db", "notch_tau_s", "audio_agc", "dyn", "dyn_lim", "dyn_exp", "dyn_exp_auto", "dyn_exp_fast",
    "dyn_exp_db", "dyn_exp_sens", "dyn_exp_hold_ms", "alc_fast", "alc_link", "alc_plus", "alc_hang_ms", "alc_fast_hang_ms",
    "alc_decay_ms", "alc_fast_decay_ms", "agc_smooth", "dnr", "dnr_algo", "dnr_level", "nb", "nb_wf", "nb_level", "nb_width_us",
    "sam", "sam_sb", "hum", "hum_base", "hum_width", "tnf", "tnf_clear", "tnf_click", "tnf_width", "apf", "apf_width", "bin",
    "afi", "afi_hz", "autotune", "autotune_go", "autotune_from", "auto_sql", "auto_sql_db", "ctcss", "ctcss_hz", "dcs", "dcs_code", "tsq_tx",
    "lpf", "lpf_hz", "hpf", "hpf_hz", "dc_remove", "dc_hz", "dc_db", "spur_on", "spur_learn", "spur_clear", "spur_db", "spur_edge",
    "spur_hz", "spur_shift", "wf_comp", "ais_center", "sonde_types"))
# what passes to the VFO process: path -> methods
G, GP, GD = ("GET",), ("GET", "POST"), ("GET", "DELETE")
ALLOW = {
    "api/state": G, "api/events": G, "api/audio": G, "api/mpx": G, "api/events/pause": ("POST",), "api/set": ("POST",),
    "api/ft8": GD, "api/ft8/stations": GD, "api/msk144": GD, "api/bpsk": GD, "api/navtex": GD, "api/cw": GP, "api/rtty": GP,
    "api/packet": GP, "api/sstv": GP, "api/sstv/image.png": G, "api/wefax": GP, "api/wefax/image.png": G, "api/acars": GP,
    "api/cpdlc": GP, "api/ais": GP, "api/sonde": GP, "api/sonde/sites": G, "api/positions": G,
    "api/memories": GP, "api/memory_groups": GP, "api/location": GP, "api/station": GP, "api/antennas": G,
    "api/satellites": G, "api/sat/passes": G, "api/sat/pass": G, "api/sat/map": G, "api/sat/transmitters": G, "api/sat/bands": G,
    "api/sat/doppler": G, "api/sat/setup": GP, "api/sat/amsat": G,
}
MEMORY_RE = re.compile(r"api/memories/[A-Za-z0-9_-]{1,40}")     # PATCH / DELETE of one memory, never preview / import (they read files)
MEMORY_NOT = ("preview", "import", "import_entries", "import_json", "bulk")
PASS_HEADERS = ("Content-Type", "Cache-Control", "X-Sample-Rate", "X-Channels")


def allowed(path, method):
    if method in ALLOW.get(path, ()):
        return True
    return method in ("PATCH", "DELETE") and bool(MEMORY_RE.fullmatch(path)) and path.rsplit("/", 1)[1] not in MEMORY_NOT


def clean_set(body):
    """(the settings that pass, "" or why the request is refused). A key that is not available may only be switched off."""
    if not isinstance(body, dict):
        return {}, "a JSON object is expected"
    out = {}
    for k, v in body.items():
        if k in SET_KEYS:
            out[k] = v
        elif v:
            return {}, f"{str(k)[:30]}: only in RADIMCOM at home"
    if "mode" in out and out["mode"] not in MODES:
        return {}, f"{str(out['mode'])[:10]}: only in RADIMCOM at home"
    return out, ""


# ---------- settings ----------
_cfg_lock = threading.Lock()
_cfg = {"mtime": None, "v": dict(DEFAULTS)}


def load_cfg():
    """webrc.json, read again when it changed (adduser / addserver work without a restart)."""
    with _cfg_lock:
        try:
            m = os.stat(CONFIG).st_mtime_ns
            if m != _cfg["mtime"]:
                with open(CONFIG, encoding="utf-8") as f:
                    _cfg["v"] = dict(DEFAULTS, **json.load(f))
                _cfg["mtime"] = m
        except FileNotFoundError:
            _cfg["v"] = dict(DEFAULTS)
        except (OSError, ValueError) as e:
            print(f"webrc.json: {e}")          # the last good settings stay
        return _cfg["v"]


def _write(path, text):
    tmp = path + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_cfg(cfg):
    _write(CONFIG, json.dumps(cfg, indent=2, ensure_ascii=False))


def code_hash(code):
    return hashlib.sha256(code.strip().encode()).hexdigest()      # the code is 128 random bits: no slow hash needed


def user_of_code(code):
    h = code_hash(str(code or "")[:100])
    found = None
    for name, u in load_cfg()["users"].items():
        if hmac.compare_digest(h, str(u.get("code", ""))):
            found = name
    return found


def secret_key():
    path = data("webrc_secret")
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except FileNotFoundError:
        _write(path, secrets.token_hex(32))
        return secret_key()


# ---------- the receiver processes ----------
class Refused(Exception):
    pass


class Session:
    def __init__(self, user, server, port, proc):
        self.user, self.server, self.port, self.proc = user, server, port, proc
        self.since = self.seen = time.monotonic()
        self.streams = 0
        self.bytes = 0

    def alive(self):
        return self.proc.poll() is None


class Sessions:
    """One receiver process per user."""

    def __init__(self, spawn=None):
        self.lock = threading.RLock()
        self.by_user = {}
        self.spawn = spawn or self._spawn

    @staticmethod
    def user_dir(user):
        if not NAME_RE.fullmatch(user):
            raise Refused("bad user name")
        return data("users", user)

    @staticmethod
    def _spawn(folder):
        # one BLAS thread: the threads of all the processes would fight for the two cores of a small server
        # (RADIMCOM_SERVER_LOG: only its failed requests are printed, serverlog.attach)
        env = dict(os.environ, RADIMCOM_DATA=folder, RADIMCOM_SERVER_LOG="-", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                   MALLOC_ARENA_MAX="2")
        return subprocess.Popen([sys.executable, os.path.join(BASE, "app.py"), "--vfo", "A"], stdin=subprocess.PIPE, cwd=BASE, env=env)

    def get(self, user):
        with self.lock:
            s = self.by_user.get(user)
            return s if s and s.alive() else None

    def start(self, user, server):
        cfg = load_cfg()
        with self.lock:
            s = self.get(user)
            if s and s.server["id"] == server["id"]:
                return s
            self.stop(user)
            live = [x for x in self.by_user.values() if x.alive()]
            if len(live) >= cfg["max_sessions"]:
                raise Refused("all places are taken, try later")
            if any(x.server["addr"] == server["addr"] for x in live):
                raise Refused("somebody already listens on this receiver, pick another one")
            used = {x.port for x in live}
            port = next(p for p in range(cfg["first_port"], cfg["first_port"] + 1000) if p not in used)
            folder = self.user_dir(user)
            self.prepare(folder, server, port)
            s = self.by_user[user] = Session(user, server, port, self.spawn(folder))
            print(f"session of {user} started: {server['name']}")
            return s

    @staticmethod
    def prepare(folder, server, port):
        """vfos.json and config_A.json of the process; the settings of the user stay, another receiver = its own frequency."""
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "config_A.json")
        try:
            with open(path, encoding="utf-8") as f:
                c = json.load(f)
        except (OSError, ValueError):
            with open(os.path.join(BASE, "installer", "config.json"), encoding="utf-8") as f:
                c = json.load(f)
        if c.get("webrc_server") != server["id"]:
            hz = float(server.get("tune_hz") or 0)
            c.update(webrc_server=server["id"], tune_hz=hz, center_hz=hz, zoom=1, mode=server.get("mode") or default_mode(hz))
        for k in ("cmty_rates", "spy_full_iq", "logs"):
            c.pop(k, None)
        if server.get("rates"):              # the widest band the CPU of the server keeps up with
            c["sample_rate"] = max((r for r in server["rates"] if r <= load_cfg()["max_rate"]), default=min(server["rates"]))
        c.update(host="127.0.0.1", port=port, device=0, tx_enabled=False, smart_agc=False, update_check=False,
                 lo_offset_hz=0.0, upconv="off")
        _write(path, json.dumps(c, indent=2, ensure_ascii=False))
        v = {"name": "A", "driver": "spyserver", "serial": server["addr"], "port": port, "config": "config_A.json",
             "note": server["name"], "init": {}}
        _write(os.path.join(folder, "vfos.json"), json.dumps({"port": 0, "host": "127.0.0.1", "vfos": [v]}))

    def stop(self, user):
        with self.lock:
            s = self.by_user.pop(user, None)
        if not s:
            return
        try:
            s.proc.stdin.close()               # app.py ends as with the launcher closed, the settings saved
        except OSError:
            pass
        try:
            s.proc.wait(STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            s.proc.kill()
            s.proc.wait(5)
        self.tidy(self.user_dir(user))
        print(f"session of {user} ended after {(time.monotonic() - s.since) / 60:.0f} min, {s.bytes / 1e6:.1f} MB sent")

    @staticmethod
    def tidy(folder):
        """Pictures, logs and caches of the decoders do not pile up on the server; the settings of the user stay."""
        try:
            names = os.listdir(folder)
        except OSError:
            return
        for n in names:
            p = os.path.join(folder, n)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif not n.endswith(KEEP_FILES):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def reap(self, now=None):
        """Ends the sessions without an open page for idle_s and those whose process or user is gone."""
        now = time.monotonic() if now is None else now
        cfg = load_cfg()
        with self.lock:
            gone = [u for u, s in self.by_user.items() if not s.alive() or u not in cfg["users"]
                    or (s.streams == 0 and now - s.seen > cfg["idle_s"])]
        for u in gone:
            self.stop(u)

    def stop_all(self):
        for u in list(self.by_user):
            self.stop(u)


def default_mode(hz):
    """A mode that gives a sound on the first frequency of a receiver."""
    return "USB" if hz < 30e6 else "WFM" if 87.5e6 <= hz <= 108e6 else "AM" if 108e6 < hz < 137e6 else "FM"


# ---------- the gateway ----------
def make_app(sessions):
    app = Flask(__name__, static_folder="static")
    app.config.update(MAX_CONTENT_LENGTH=256 * 1024, SECRET_KEY=secret_key(), SESSION_COOKIE_NAME="webrc",
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=30 * 86400,
                      SESSION_COOKIE_SECURE=bool(load_cfg().get("https")))

    def user():
        u = session.get("u")
        rec = load_cfg()["users"].get(u)
        # a new code of the user ends the old logins
        return u if rec and hmac.compare_digest(str(session.get("k", "")), str(rec.get("code", ""))[:16]) else None

    @app.before_request
    def guard():
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin and origin.split("://", 1)[-1] != request.host:
                return jsonify({"error": "wrong origin"}), 403
        if request.path.startswith("/static/") or request.path in ("/", "/webrc/login", "/favicon.ico"):
            return None
        return None if user() else (jsonify({"error": "log in first"}), 401)

    @app.after_request
    def headers(r):
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"      # the map tiles want a referrer
        return r

    @app.route("/")
    def index():
        u = user()
        if not u or not sessions.get(u) or "receivers" in request.args:
            r = send_from_directory(app.static_folder, "webrc.html")
        else:
            with open(os.path.join(app.static_folder, "index.html"), encoding="utf-8") as f:
                html = f.read()
            html = html.replace("</head>", '<link rel="stylesheet" href="/static/webrc.css">\n</head>', 1)
            i = html.rindex("</body>")
            r = Response(html[:i] + '<script src="/static/webrc.js"></script>\n' + html[i:], mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.route("/webrc/login", methods=["POST"])
    def login():
        name = user_of_code((request.get_json(silent=True) or {}).get("code"))
        if not name:
            return jsonify({"error": "unknown access code"}), 403
        session.clear()
        session.permanent = True
        session["u"], session["k"] = name, load_cfg()["users"][name]["code"][:16]
        return jsonify({"user": name})

    @app.route("/webrc/logout", methods=["POST"])
    def logout():
        sessions.stop(user())
        session.clear()
        return jsonify({"ok": True})

    @app.route("/webrc/info")
    def info():
        s = sessions.get(user())
        busy = {x.server["id"] for x in list(sessions.by_user.values()) if x.alive() and x is not s}
        return jsonify({"user": user(), "server": s.server["id"] if s else None, "server_name": s.server["name"] if s else "",
                        "decoders": DECODERS, "modes": MODES,
                        "servers": [dict({k: v.get(k) for k in ("id", "name", "device", "min_hz", "max_hz", "tune_hz")},
                                         busy=v["id"] in busy) for v in load_cfg()["servers"]]})

    @app.route("/webrc/source", methods=["POST"])
    def source():
        want = (request.get_json(silent=True) or {}).get("id")
        server = next((v for v in load_cfg()["servers"] if v["id"] == want), None)
        if not server:
            return jsonify({"error": "unknown receiver"}), 404
        try:
            s = sessions.start(user(), server)
        except Refused as e:
            return jsonify({"error": str(e)}), 409
        return jsonify({"server": s.server["id"]})

    @app.route("/webrc/stop", methods=["POST"])
    def stop():
        sessions.stop(user())
        return jsonify({"ok": True})

    @app.route("/api/vfos")
    def vfos():
        s = sessions.get(user())
        return jsonify([{"name": "A", "port": 0, "base": "/v", "serial": "", "note": s.server["name"] if s else "",
                         "chain": None, "rotor": False}])

    @app.route("/api/dxcluster")
    def dx():
        import dxcluster
        return jsonify(dxcluster.spots())

    @app.route("/v/<path:sub>", methods=["GET", "POST", "PATCH", "DELETE"])
    def vfo(sub):
        if not allowed(sub, request.method):
            return jsonify({"error": "only in RADIMCOM at home"}), 403
        s = sessions.get(user())
        if not s:
            return jsonify({"error": "no receiver is running"}), 503
        body = request.get_data() if request.method in ("POST", "PATCH") else None
        if sub == "api/set":
            changes, why = clean_set(request.get_json(force=True, silent=True))
            if why:
                return jsonify({"error": why}), 403
            body = json.dumps(changes).encode()
        elif sub == "api/sonde" and body is not None:          # its other commands record I/Q to the disk of the server
            if (request.get_json(force=True, silent=True) or {}).get("action") not in ("clear", "forget"):
                return jsonify({"error": "only in RADIMCOM at home"}), 403
        return forward(s, sub, body)

    return app


def forward(s, sub, body):
    """The request to the VFO process of the session, its answer streamed back; counts the data and the open streams."""
    s.seen = time.monotonic()
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=VFO_TIMEOUT_S)
    q = request.query_string.decode("latin-1")
    try:
        c.request(request.method, "/" + sub + ("?" + q if q else ""), body=body,
                  headers={"Content-Type": "application/json"} if body is not None else {})
        r = c.getresponse()
    except (OSError, http.client.HTTPException) as e:
        c.close()
        return jsonify({"error": f"the receiver is starting ({type(e).__name__})"}), 503
    head = {k: r.headers[k] for k in PASS_HEADERS if k in r.headers}
    if sub not in ("api/events", "api/audio"):
        try:
            b = r.read()
        except (OSError, http.client.HTTPException):
            return jsonify({"error": "the receiver does not answer"}), 502
        finally:
            c.close()
        s.bytes += len(b)
        return Response(b, r.status, headers=head)

    # The events (waterfall rows as base64, the state of the VFO as JSON) are text: compressed as one stream they take about a
    # quarter, the browser unpacks them by itself. Every piece is flushed, so nothing waits. Measured 0.46 -> 0.11 Mbit/s;
    # rows sent as binary differences would save only 0.02 more. The audio (PCM) would save next to nothing.
    z = zlib.compressobj(6, zlib.DEFLATED, 31) if sub == "api/events" and "gzip" in request.accept_encodings else None
    if z:
        head.update({"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})

    def gen():
        s.streams += 1
        try:
            while True:
                b = r.read1(65536)
                if not b:
                    break
                if z:
                    b = z.compress(b) + z.flush(zlib.Z_SYNC_FLUSH)
                s.bytes += len(b)
                yield b
        except (OSError, http.client.HTTPException):
            pass
        finally:
            s.streams -= 1
            s.seen = time.monotonic()
            c.close()

    head["X-Accel-Buffering"] = "no"
    return Response(gen(), r.status, headers=head)


# ---------- command line ----------
def add_server(cfg, addr, name):
    import spyserver
    p = spyserver.probe(addr)
    if not p["rates"]:
        raise SystemExit("this server does not give a band wide enough for RADIMCOM")
    i, s = p["info"], p["sync"]
    e = {"id": secrets.token_hex(4), "name": name[:60], "addr": p["where"], "device": p["name"], "min_hz": i["min_hz"],
         "max_hz": i["max_hz"], "tune_hz": s["iq_hz"] or s["device_hz"], "control": bool(s["can_control"]), "rates": list(p["rates"])}
    cfg["servers"] = [v for v in cfg["servers"] if v["addr"] != e["addr"]] + [e]
    return e


def command(args):
    cfg = dict(load_cfg())
    if args[0] == "adduser" and len(args) == 2 and NAME_RE.fullmatch(args[1]):
        code = secrets.token_urlsafe(16)
        cfg["users"] = dict(cfg["users"], **{args[1]: {"code": code_hash(code)}})
        print(f"access code of {args[1]}: {code}")
    elif args[0] == "deluser" and len(args) == 2:
        cfg["users"] = {k: v for k, v in cfg["users"].items() if k != args[1]}
    elif args[0] == "addserver" and len(args) == 3:
        print(json.dumps(add_server(cfg, args[1], args[2]), indent=2))
    elif args[0] == "delserver" and len(args) == 2:
        cfg["servers"] = [v for v in cfg["servers"] if v["id"] != args[1]]
    else:
        raise SystemExit(__doc__)
    save_cfg(cfg)


def main():
    os.umask(0o077)
    if len(sys.argv) > 1:
        command(sys.argv[1:])
        return
    import logging
    import signal
    logging.getLogger("werkzeug").setLevel(logging.ERROR)     # no list of who asked for what
    sessions = Sessions()

    def loop():
        while True:
            time.sleep(10)
            try:
                sessions.reap()
            except Exception as e:  # noqa: BLE001 - the next round tries again
                print(f"reaper: {e!r}")

    def end(*_):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, end)
    threading.Thread(target=loop, name="reaper", daemon=True).start()
    cfg = load_cfg()
    print(f"WebRC: http://{cfg['host']}:{cfg['port']}, {len(cfg['users'])} users, {len(cfg['servers'])} receivers", flush=True)
    try:
        make_app(sessions).run(host=cfg["host"], port=cfg["port"], threaded=True, use_reloader=False)
    finally:
        sessions.stop_all()


if __name__ == "__main__":
    main()
