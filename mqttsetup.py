"""SETTINGS > MQTT: a remote broker or the one built into RADIMCOM (mqttbroker.py). The built-in broker is an optional
part of the installation; without its file this module offers the remote broker only. Nothing runs here."""
import threading
from urllib.parse import urlsplit

from flask import jsonify, request

import mqtt as stn

KEY = "broker"
DEFAULTS = {"on": False, "port": 1883, "user": "", "password": "", "lan": True}


# ---------- settings ----------

def cfg(d=None):
    d = (stn.load_cfg() if d is None else d).get(KEY)
    d = d if isinstance(d, dict) else {}
    try:
        port = int(d.get("port") or DEFAULTS["port"])
    except (TypeError, ValueError):
        port = DEFAULTS["port"]
    return {"on": bool(d.get("on", False)), "port": port, "user": str(d.get("user") or ""),
            "password": str(d.get("password") or ""), "lan": bool(d.get("lan", True))}


# ---------- the optional broker ----------

def _broker():
    """mqttbroker.py, or None when this installation was made without it."""
    try:
        import mqttbroker
    except ImportError:
        return None
    return mqttbroker


def apply():
    b = _broker()
    if b:
        b.apply()


def state():
    b = _broker()
    if b:
        return dict(b.state(), installed=True)
    c = cfg()
    return {"installed": False, "on": False, "port": c["port"], "user": c["user"], "has_password": bool(c["password"]),
            "lan": c["lan"], "status": "off", "error": "", "since": None, "clients": [], "retained": 0, "rx": 0, "tx": 0,
            "refused": 0}


# ---------- the mode: a remote broker or this one (SETTINGS > MQTT) ----------

LOOPBACK = ("localhost", "127.0.0.1", "::1")
_setup_lock = threading.Lock()


def _effective(d):
    """What a remote dongle would have to be told: the connection of the station and whether the LAN reaches the broker."""
    c, b = stn.conn_cfg(d), cfg(d)
    return (c["server"], c["port"], c["user"], c["password"], c["tls"], c["on"], b["on"], b["on"] and b["lan"])


def _remote(d):
    """The settings of the remote broker: the remembered ones while the local broker is on, else the station's own."""
    if not cfg(d)["on"]:
        return stn.conn_cfg(d)
    r = d.get("remote")
    return stn.conn_cfg(r if isinstance(r, dict) else {})


def setup_state():
    d = stn.load_cfg()
    r = _remote(d)
    r["has_password"] = bool(r.pop("password"))
    b = state()
    return {"mode": "local" if cfg(d)["on"] and b["installed"] else "remote", "remote": r, "station": stn.state(), "broker": b}


def _port(v, default):
    port = int(v or default)
    if not 0 < port < 65536:
        raise ValueError("the port must be 1–65535")
    return port


def set_setup(j):
    """SAVE of the block: {"mode": "local", port, user, password, lan} or {"mode": "remote", server, port, user, password,
    tls, on}. An empty password keeps the stored one of that mode. All or nothing: a broker that cannot start is undone."""
    mode = j.get("mode")
    if mode not in ("local", "remote"):
        raise ValueError("unknown mode")
    with _setup_lock:
        d = stn.load_cfg()
        before, was, b = _effective(d), stn.conn_cfg(d), cfg(d)
        user = str(j.get("user") or "").strip()
        if mode == "local":
            if not _broker():
                raise ValueError("the built-in broker is not installed: run the RADIMCOM setup again and tick it")
            port = _port(j.get("port"), DEFAULTS["port"])
            password = str(j.get("password") or "") or b["password"]
            if not (user and password):
                raise ValueError("the local broker needs a user name and a password")
            if not b["on"] and was["server"] and not (was["server"] in LOOPBACK and was["port"] == b["port"]):
                stn.save_part("remote", was)
            stn.save_part(KEY, {"on": True, "port": port, "user": user, "password": password, "lan": bool(j.get("lan", True))})
            apply()
            now = state()
            if now["status"] != "on":
                error = now["error"] or "the broker did not start"
                stn._write(d)
                apply()
                raise ValueError(error)
            conn = {"server": "127.0.0.1", "port": port, "user": user, "password": password, "tls": False, "on": True}
        else:
            tls = bool(j.get("tls"))
            conn = {"server": str(j.get("server") or "").strip(), "port": _port(j.get("port"), 8883 if tls else 1883),
                    "user": user, "password": str(j.get("password") or "") or _remote(d)["password"], "tls": tls,
                    "on": bool(j.get("on", True))}
            stn.save_part(KEY, {**b, "on": False})
            stn.save_part("remote", conn)
            apply()
        stn.set_conn({**conn, "clear_password": not conn["password"]})
        return {**setup_state(), "changed": before != _effective(stn.load_cfg()),
                "old": {"server": was["server"], "port": was["port"], "local": b["on"]}}


def register(app):
    @app.route("/api/mqtt/broker", methods=["GET"])
    def api_mqtt_broker():
        return jsonify(state())

    @app.route("/api/mqtt/setup", methods=["GET"])
    def api_mqtt_setup():
        """SETTINGS > MQTT: the mode, both forms (never a password) and the state of the station client and the broker."""
        return jsonify(setup_state())

    @app.route("/api/mqtt/setup", methods=["POST"])
    def api_mqtt_setup_set():
        origin = request.headers.get("Origin")          # only this RADIMCOM's pages change the broker
        if origin and urlsplit(origin).hostname != urlsplit(request.host_url).hostname:
            return jsonify(error="not allowed"), 403
        try:
            res = set_setup(request.get_json(force=True) or {})
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(res)

    apply()
