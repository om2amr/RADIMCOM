"""The MQTT client of the station (paho-mqtt): one connection for the whole station, run by the launcher.

Other modules of the launcher use it through a small API, so they all share the one connection:

    import mqtt
    mqtt.subscribe("home/wx/#", callback)     # callback(topic, payload_bytes, retained); the topic may have + / #
    mqtt.unsubscribe("home/wx/#", callback)
    mqtt.publish("radimcom/om0abc/x", "text", retain=False)   # False while not connected
    mqtt.state()                              # {"status", "error", "since", ...} for the pages

The settings are one for the station (data\\mqtt.json: server, port, user, password, tls, on); other modules keep their
own keys in the same file (mqttwx.py: "weather") and read / write them with load_cfg() / save_part().

Cost: nothing runs while no server is set or the connection is off (paho is not even imported). Connected, paho runs
one network thread that waits on the socket (CPU ~0 %); a reconnect after a failure waits 2 s growing to 60 s.
"""
import json
import os
import threading
import time
import uuid

from flask import jsonify, request

from paths import data

CFG_FILE = data("mqtt.json")
CONN_KEYS = ("server", "port", "user", "password", "tls", "on")
KEEPALIVE_S = 60

_lock = threading.RLock()
_subs = {}          # topic filter -> [callbacks]
_client = None      # paho client while the connection is wanted
_state = {"status": "off", "error": "", "since": None, "rx": 0, "tx": 0}
_conn = None        # the connection settings the client was made with


# ---------- settings (data\mqtt.json, shared with the users of the connection) ----------

def load_cfg():
    try:
        with open(CFG_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_part(key, value):
    """One key of data\\mqtt.json (e.g. "weather"), the others kept."""
    with _lock:
        d = load_cfg()
        d[key] = value
        _write(d)


def _write(d):
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, CFG_FILE)


def conn_cfg(d=None):
    """The connection settings, with their defaults (port 1883, or 8883 with TLS)."""
    d = load_cfg() if d is None else d
    tls = bool(d.get("tls"))
    try:
        port = int(d.get("port") or (8883 if tls else 1883))
    except (TypeError, ValueError):
        port = 8883 if tls else 1883
    return {"server": str(d.get("server") or "").strip(), "port": port, "user": str(d.get("user") or ""),
            "password": str(d.get("password") or ""), "tls": tls, "on": bool(d.get("on", True))}


def set_conn(j):
    """SETTINGS › MQTT: the connection from the page. An empty password keeps the stored one (the page never gets it)."""
    with _lock:
        d = load_cfg()
        old = conn_cfg(d)
        c = conn_cfg({**old, **{k: j[k] for k in CONN_KEYS if k in j}, "password": j.get("password") or old["password"]})
        if j.get("clear_password"):
            c["password"] = ""
        if not 0 < c["port"] < 65536:
            raise ValueError("the port must be 1–65535")
        d.update(c)
        _write(d)
    apply()


# ---------- the connection ----------

def make_client(c, client_id):
    """A paho client for the settings c (connect_async / loop_start left to the caller)."""
    import paho.mqtt.client as pm
    cl = pm.Client(callback_api_version=pm.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    if c["user"]:
        cl.username_pw_set(c["user"], c["password"] or None)
    if c["tls"]:
        cl.tls_set()            # the CA certificates of the system; the server name is checked
    cl.reconnect_delay_set(2, 60)
    return cl


def apply():
    """(Re)connect after a change of the settings, or stop when there is no server / it is off."""
    global _client, _conn
    c = conn_cfg()
    key = tuple(c[k] for k in CONN_KEYS)
    with _lock:
        if key == _conn and (_client is not None) == (c["on"] and bool(c["server"])):
            return
        old, _client, _conn = _client, None, key
        _state.update(status="off" if not c["server"] else "idle" if not c["on"] else "connecting", error="", since=None)
    if old is not None:
        threading.Thread(target=_stop, args=(old,), name="mqtt-stop", daemon=True).start()
    if not (c["on"] and c["server"]):
        return
    try:
        cl = make_client(c, f"radimcom-{uuid.uuid4().hex[:10]}")
    except Exception as e:            # paho missing, bad TLS setup …
        _state.update(status="error", error=str(e))
        return
    cl.on_connect = _on_connect
    cl.on_disconnect = _on_disconnect
    cl.on_message = _on_message
    with _lock:
        _client = cl
    try:
        cl.connect_async(c["server"], c["port"], KEEPALIVE_S)
        cl.loop_start()
    except Exception as e:
        _state.update(status="error", error=f"{c['server']}:{c['port']}: {e}")


def _stop(cl):
    try:
        cl.disconnect()
        cl.loop_stop()
    except Exception:
        pass


def _on_connect(cl, _u, _flags, rc, _props):
    if cl is not _client:
        return
    if rc.is_failure:
        _state.update(status="error", error=f"refused: {rc}", since=None)
        return
    _state.update(status="connected", error="", since=time.time())
    with _lock:
        topics = list(_subs)
    for t in topics:
        cl.subscribe(t)


def _on_disconnect(cl, _u, _flags, rc, _props):
    if cl is not _client:
        return
    _state.update(status="connecting", since=None, error="" if not rc.is_failure else f"disconnected: {rc}")


def _on_message(cl, _u, msg):
    if cl is not _client:
        return
    import paho.mqtt.client as pm
    _state["rx"] += 1
    with _lock:
        todo = [cb for f, cbs in _subs.items() if pm.topic_matches_sub(f, msg.topic) for cb in cbs]
    for cb in todo:
        try:
            cb(msg.topic, msg.payload, bool(msg.retain))
        except Exception as e:
            print(f"MQTT: {msg.topic}: {e}")


# ---------- the API for the other modules ----------

def subscribe(topic, cb):
    with _lock:
        cbs = _subs.setdefault(topic, [])
        new = not cbs
        if cb not in cbs:
            cbs.append(cb)
        cl = _client
    if new and cl is not None and _state["status"] == "connected":
        cl.subscribe(topic)


def unsubscribe(topic, cb):
    with _lock:
        cbs = _subs.get(topic, [])
        if cb in cbs:
            cbs.remove(cb)
        gone = not cbs and topic in _subs
        if gone:
            del _subs[topic]
        cl = _client
    if gone and cl is not None and _state["status"] == "connected":
        cl.unsubscribe(topic)


def publish(topic, payload, retain=False, qos=0):
    cl = _client
    if cl is None or _state["status"] != "connected":
        return False
    cl.publish(topic, payload, qos=qos, retain=retain)
    _state["tx"] += 1
    return True


def state():
    c = conn_cfg()
    return {"server": c["server"], "port": c["port"], "user": c["user"], "has_password": bool(c["password"]),
            "tls": c["tls"], "on": c["on"], **_state}


def register(app):
    @app.route("/api/mqtt", methods=["GET"])
    def api_mqtt():
        """SETTINGS › MQTT: the connection of the station and its state (never the password)."""
        return jsonify(state())

    @app.route("/api/mqtt", methods=["POST"])
    def api_mqtt_set():
        try:
            set_conn(request.get_json(force=True) or {})
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(state())

    apply()
