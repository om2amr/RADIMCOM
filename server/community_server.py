#!/usr/bin/env python3
"""RADIMCOM community server: registration API (/api/v1), admin pages (/admin) and the admin command line.

    community_server.py                              runs the server (behind a proxy with HTTPS)
    community_server.py admin list                   all users
    community_server.py admin approve <userid>       prints the key
    community_server.py admin block|unblock|delete <userid>
    community_server.py admin vip|unvip <userid>     may listen through the relay
    community_server.py admin add-admin <name>       new password and TOTP secret (also for a lost login)

Configuration: COMMUNITY_CONFIG or /etc/community-server/config.ini. Needs flask, waitress and paho-mqtt.
"""
import ipaddress
import os
import secrets
import socket
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import community_admin
from community_account import BrokerError, user_acls
from community_core import Core, Refused, load_config
from community_debug import Debug
from community_relay import Relay
from community_watch import Watch

VERSION = "1.0"
HERE = os.path.dirname(os.path.abspath(__file__))


MAX_PORTS, PORT_WAIT_S = 8, 3
port_checks = threading.Semaphore(2)        # at most two at a time: the others keep their threads


def port_open(ip, port):
    try:
        with socket.create_connection((ip, port), timeout=PORT_WAIT_S):
            return True
    except OSError:
        return False


def secret_key(data):
    """Signs the admin sessions; made at the first start."""
    path = os.path.join(data, "secret_key")
    if not os.path.exists(path):
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read()


def create_app(core, watch, debug=None, relay=None):
    relay = relay or Relay(core)
    app = Flask(__name__)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)          # the proxy sets both headers itself
    app.config.update(SECRET_KEY=secret_key(core.data), MAX_CONTENT_LENGTH=8192, SESSION_COOKIE_NAME="rcadmin",
                      SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_PATH="/admin")
    with open(os.path.join(HERE, "terms.txt"), encoding="utf-8") as f:
        terms = f.read()

    def body():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise Refused(400, "a JSON object is expected")
        return d

    def me():
        kind, _, token = request.headers.get("Authorization", "").partition(" ")
        return core.by_token(token.strip() if kind == "Bearer" else "")

    @app.errorhandler(Refused)
    def refused(e):
        return (community_admin.error_page(e) if request.path.startswith("/admin") else jsonify(error=e.text)), e.code

    @app.errorhandler(BrokerError)
    @app.errorhandler(OSError)
    def broker_down(e):
        app.logger.error("broker: %s", e)
        return refused(Refused(503, "the broker does not answer, try again later"))

    @app.errorhandler(HTTPException)
    def http_error(e):
        return refused(Refused(e.code, e.name))

    @app.after_request
    def headers(r):
        r.headers["Cache-Control"] = "no-store"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; form-action 'self'; "
                                                "frame-ancestors 'none'; base-uri 'none'")
        return r

    @app.get("/api/v1/info")
    def info():
        s = core.cfg["server"]
        return jsonify(version=VERSION, mqtt={"host": s["mqtt_host"], "port": int(s["mqtt_port"]), "tls": True},
                       decoders=core.decoders(), terms=terms)

    @app.post("/api/v1/register")
    def register():
        core.limits.take("register", request.remote_addr, 5, 3600)
        return jsonify(core.register(body(), request.remote_addr)), 202

    @app.get("/api/v1/register/<uid>")
    def register_status(uid):
        core.limits.take("status", request.remote_addr, 120, 3600)
        return jsonify(core.status(uid, request.args))

    @app.post("/api/v1/activate")
    def activate():
        core.limits.take("activate", request.remote_addr, 20, 3600)
        return jsonify(core.activate(body(), request.remote_addr))

    @app.get("/api/v1/me")
    def me_get():
        u = me()
        topics = [a["topic"] for a in user_acls(u["userid"]) if a["acltype"] == "publishClientSend"]
        return jsonify(userid=u["userid"], status=u["status"], created=u["created"], last_seen=u["last_seen"], email=u["email"],
                       note=u["note"], callsign=bool(u["callsign"]), topics=topics)

    @app.patch("/api/v1/me")
    def me_patch():
        core.me_change(me()["userid"], body())
        return me_get()

    @app.delete("/api/v1/me")
    def me_delete():
        uid = me()["userid"]
        core.delete(uid, uid)
        return jsonify(userid=uid, status="DELETED")

    @app.post("/api/v1/me/password")
    def me_password():
        uid = me()["userid"]
        core.limits.take("password", uid, 10, 3600)
        return jsonify(core.me_password(uid))

    @app.post("/api/v1/me/portcheck")
    def me_portcheck():
        """{"ports": [5555]}: can the internet reach these ports of the member? Only of the address the request comes from."""
        uid = me()["userid"]
        ports = body().get("ports")
        if not isinstance(ports, list) or len(ports) > MAX_PORTS or not all(type(p) is int and 0 < p < 65536 for p in ports):
            raise Refused(400, f"ports: a list of at most {MAX_PORTS} port numbers")
        try:
            ip = ipaddress.ip_address(request.remote_addr or "")
        except ValueError:
            raise Refused(400, "unknown address") from None
        if not ip.is_global:
            raise Refused(400, "not a public address")
        core.limits.take("portcheck", uid, 60, 3600)
        if not ports:
            return jsonify(ip=str(ip), ports={}, relay=relay.on)
        if not port_checks.acquire(blocking=False):
            raise Refused(503, "busy, try again later")
        try:
            with ThreadPoolExecutor(MAX_PORTS) as ex:
                return jsonify(ip=str(ip), relay=relay.on, ports=dict(zip(map(str, ports), ex.map(lambda p: port_open(str(ip), p), ports))))
        finally:
            port_checks.release()

    @app.post("/api/v1/me/relay")
    def me_relay():
        """{"vfo": "<host>/<vfo>", "listener": userid}: the session through which that member may reach this VFO (community_relay.py)."""
        uid, d = me()["userid"], body()
        core.limits.take("relay session", uid, 240, 3600)
        return jsonify(id=relay.session(uid, d.get("vfo"), d.get("listener")))

    @app.post("/api/v1/me/reset")
    def me_reset():
        core.limits.take("reset", request.remote_addr, 5, 3600)
        return jsonify(core.ask_reset(body(), request.remote_addr)), 202

    community_admin.register(app, core, watch, debug or Debug(), relay)
    return app


def otp_uri(name, secret):
    return f"otpauth://totp/RADIMCOM%20community:{quote(name)}?secret={secret}&issuer=RADIMCOM%20community"


def command(core, argv):
    who = "command line"
    if argv == ["list"]:
        for u in core.rows("SELECT * FROM users ORDER BY userid"):
            print(f"{u['userid']:22} {u['status']:9} last seen {u['last_seen'] or '-'}")
    elif len(argv) == 2 and argv[0] == "approve":
        key, sent = core.issue_key(argv[1], who)
        print(f"key {key} ({'sent by e-mail' if sent else 'e-mail is not set up: give it to the user yourself'})")
    elif len(argv) == 2 and argv[0] in ("block", "unblock"):
        core.block(argv[1], who, argv[0] == "block")
    elif len(argv) == 2 and argv[0] == "delete":
        core.delete(argv[1], who)
    elif len(argv) == 2 and argv[0] in ("vip", "unvip"):
        core.vip(argv[1], who, argv[0] == "vip")
    elif len(argv) == 2 and argv[0] == "add-admin":
        password, secret = core.add_admin(argv[1], who)
        print(f"name      {argv[1]}\npassword  {password}\nTOTP key  {secret}\n          {otp_uri(argv[1], secret)}\n"
              "Add the TOTP key to an authenticator app in your phone (by hand, time based). The login page wants the 6 digits\n"
              "that the app shows, not this key.")
    else:
        sys.exit(__doc__)


def main(argv):
    core = Core(load_config(os.environ.get("COMMUNITY_CONFIG") or "/etc/community-server/config.ini"))
    if argv[:1] == ["admin"]:
        try:
            return command(core, argv[1:])
        except (Refused, BrokerError, OSError) as e:
            sys.exit(str(e))
    if argv:
        sys.exit(__doc__)
    from waitress import serve
    watch = Watch(core)
    watch.start()
    relay = Relay(core)
    relay.start()
    print(f"community server {VERSION} on {core.cfg['server']['listen']}", flush=True)
    # waitress would remove the headers of the proxy; ProxyFix needs them for the address of the user (limits, audit)
    serve(create_app(core, watch, relay=relay), listen=core.cfg["server"]["listen"], threads=4, clear_untrusted_proxy_headers=False)


if __name__ == "__main__":
    main(sys.argv[1:])
