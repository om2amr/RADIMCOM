"""rtltcp-managers (the Pis) and their decoders found through MQTT; their UDP broadcast (rtltcp.py) stays the fallback.

Runs in the launcher on the station's one MQTT connection (mqtt.py). Each manager 1.4.8+ publishes its address in
radimcom/v1/local/rtltcp/<host>/status every 30 s (a 1.5.2 manager is found by its broadcast until it is
updated): kept in data\\rtltcp_mqtt.json, which rtltcp.heard() reads in every VFO
server, so every decoder of that Pi (present or future) is reachable without the broadcast. A running ADS-B decoder is
also added to SETTINGS > ADS-B RECEIVERS at once. Without a broker nothing runs.

Cost: a few small messages per Pi every 30 s and one small file written for each status."""
import json
import subprocess
import os
import threading
import time

from flask import jsonify, request

import fr24
import mqtt
from paths import data

FILE = data("rtltcp_mqtt.json")
LOCAL = "radimcom/v1/local/rtltcp"      # 1.5.3: the local branch of the servers
STATUS_TOPIC = LOCAL + "/+/status"
ONLINE_TOPIC = LOCAL + "/+/online"
ADSB_TOPIC = LOCAL + "/+/adsb/+"
RESULT_TOPIC = LOCAL + "/+/cmd/result"
POWER_FILE = data("pi_power.json")      # per server (address): the socket of the Pi in Home Assistant (topic, payloads, delay)
FRESH_S = 90            # a retained status older than this is from a Pi that is gone
LIST_PORT = 1233

_lock = threading.Lock()
_wait = {}              # prefix of a Pi -> {"ev", "cmd", "res"} of the command that waits for its answer (1.4.10 managers)
_cmd_lock = threading.Lock()    # one command at a time: the answer says only the action and the dongle
_jobs = {}              # server address -> state of the last switching on / off (for the POWER dialog)
_gen, _gen_lock = {}, threading.Lock()      # server address -> number of the last key press (an older job stops)
CMD_WAIT_S = 6          # shorter than the 8 s rtltcp._via_mqtt waits for us
_pis = {}               # host name (from the topic) -> {ip, port, host, version, dongles, last_seen}


def _save():
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({p["ip"]: p for p in _pis.values()}, fh)
    os.replace(tmp, FILE)


def _json(payload):
    try:
        d = json.loads(payload)
        return d if isinstance(d, dict) else {}
    except (ValueError, TypeError):
        return {}


def on_status(topic, payload, retained):
    d = _json(payload)
    ip = str(d.get("ip") or "")
    if not ip or ip.startswith("127.") or len(ip) > 45:       # an older manager does not say where it is
        return
    try:
        if retained and abs(time.time() - float(d.get("time") or 0)) > FRESH_S:
            return
        p = {"ip": ip, "port": int(d.get("port") or LIST_PORT), "host": str(d.get("host") or "")[:64],
             "version": str(d.get("version") or "")[:16], "dongles": int(d.get("dongles") or 0), "last_seen": time.time(),
             "decoders": [x for x in d.get("decoders") or [] if isinstance(x, dict)][:16],
             "prefix": topic[:-len("/status")]}
    except (ValueError, TypeError):
        return
    with _lock:
        _pis[topic.split("/")[4]] = p
        _save()


def on_online(topic, payload, _retained):
    if payload == b"0":                                       # the last will: the Pi or its network went away
        with _lock:
            if _pis.pop(topic.split("/")[4], None):
                _save()


def on_adsb(topic, payload, retained):
    if retained:                                              # may be from a decoder that no longer runs; live every 30 s
        return
    d = _json(payload)
    with _lock:
        p = _pis.get(topic.split("/")[4])                     # only a Pi whose status is fresh
    port = d.get("sbs_port")
    if not p or time.time() - p["last_seen"] > FRESH_S or d.get("state") != "running" or not isinstance(port, int):
        return
    server = p["ip"] if p["port"] == LIST_PORT else f"{p['ip']}:{p['port']}"
    rx = fr24.auto_list(fr24.load_cfg(), server, p["ip"], port, f"ADS-B {p['host'] or p['ip']}")
    if rx is not None:
        fr24.save_cfg(rx)                                     # the VFO servers see the change of the file


# ---------- control of the Pis through MQTT (rtltcp-manager 1.4.10+) ----------

def on_result(topic, payload, retained):
    if retained:
        return
    w, res = _wait.get(topic[:-len("/cmd/result")]), _json(payload)
    if w and all(str(res.get(k) or "") == str(w["cmd"].get(k) or "") for k in ("action", "serial")):   # not a late answer to another one
        w["res"] = res
        w["ev"].set()


def _pi_of(host):
    from rtltcp import ip_of
    ip = ip_of(host)                                          # the server may be saved by its name
    with _lock:
        for p in _pis.values():
            if p["ip"] == ip and time.time() - p["last_seen"] <= FRESH_S:
                return dict(p)
    return None


def command(host, cmd, timeout=CMD_WAIT_S):
    """Sends one command {"action", "serial", ...} to the manager of the Pi with this address and waits for its answer.
    None = not sent (no connection, the Pi is not known through MQTT, an older manager that does not answer): the caller
    uses HTTP. Sent but not answered in time = an error, never None: over HTTP the command would run twice."""
    from rtltcp import version_tuple
    p = _pi_of(host)
    if not p or not p.get("prefix") or version_tuple(p["version"]) < (1, 4, 10) or mqtt.state().get("status") != "connected":
        return None
    with _cmd_lock:
        w = _wait[p["prefix"]] = {"ev": threading.Event(), "cmd": cmd, "res": None}
        try:
            if not mqtt.publish(f"{p['prefix']}/cmd", json.dumps(cmd)):
                return None
            if w["ev"].wait(timeout):
                return w["res"]
        finally:
            _wait.pop(p["prefix"], None)
    return {"action": cmd.get("action"), "status": 504,
            "error": f"sent, but {p['host'] or p['ip']} has not answered in {timeout:g} s: look at its state before trying again"}


def _cmd_api(app):
    import rtltcp

    def host_of(server):
        try:
            return rtltcp.split_server(str(server))[0]
        except ValueError:
            return ""

    @app.route("/api/pimqtt/cmd", methods=["POST"])
    def api_pimqtt_cmd():
        """{"server", "cmd": {...}}: one command of the manager through MQTT; handled false = use HTTP."""
        if request.remote_addr not in ("127.0.0.1", "::1") or _other_page():
            return jsonify(error="not allowed"), 403
        b = request.get_json(force=True, silent=True) or {}
        cmd = b.get("cmd")
        res = command(host_of(b.get("server")), cmd) if isinstance(cmd, dict) else None
        return jsonify(handled=res is not None, result=res)


def _power_load():
    try:
        with open(POWER_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _power_cfg(host):
    c = _power_load().get(host) or {}
    p = _pi_of(host)
    topic = c.get("topic") or (f"{p['prefix']}/socket/set" if p and p.get("prefix") else "")
    try:
        delay = max(0, min(600, int(c.get("delay_s", 15))))
    except (TypeError, ValueError):
        delay = 15
    return {"topic": topic, "on": str(c.get("on") or "ON"), "off": str(c.get("off") or "OFF"), "delay_s": delay}


def _ping(host):
    """One ICMP echo (the real ping); without ping.exe / ping the TCP connect to the manager port."""
    try:
        if os.name == "nt":
            r = subprocess.run(["ping", "-n", "1", "-w", "1000", host], capture_output=True, text=True, timeout=5,
                               creationflags=0x08000000)
            return r.returncode == 0 and "TTL=" in r.stdout.upper()
        return subprocess.run(["ping", "-c", "1", "-W", "1", host], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        import rtltcp
        return rtltcp.tcp_ping(host, LIST_PORT, count=1, timeout=1.0) is not None


def _job(host, **kw):
    j = _jobs.setdefault(host, {})
    j.update(kw, at=time.time())


def _alive(host):
    """True when the Pi answers: up to three pings, then the manager port. One lost ping never means "off"."""
    import rtltcp
    return any(_ping(host) for _ in range(3)) or rtltcp.tcp_ping(host, LIST_PORT, count=1, timeout=1.0) is not None


def _new_run(host):
    """A new press of SWITCH ON / SHUT DOWN: whatever still runs for this Pi is cancelled. -> its number"""
    with _gen_lock:
        _gen[host] = _gen.get(host, 0) + 1
        return _gen[host]


def _switch(host, gen, topic, payload):
    """Publishes to the socket only while nobody pressed another key since. -> sent / failed / cancelled"""
    with _gen_lock:
        if _gen.get(host) != gen:
            return "cancelled"
        return "sent" if mqtt.publish(topic, payload) else "failed"


def _wait_down(host, gen):
    """True when the Pi stopped answering (three checks in a row), False when it still answers after 4 minutes,
    None when another key was pressed meanwhile."""
    time.sleep(5)
    t0, fails = time.time(), 0
    while time.time() - t0 < 240 and fails < 3:
        if _gen.get(host) != gen:
            return None
        fails = 0 if _alive(host) else fails + 1
        time.sleep(2)
    return fails >= 3


def _off_job(host, cfg, was_up, gen):
    """After the poweroff command: wait until the Pi no longer answers, then (after the delay) switch the socket off.
    was_up False: the Pi did not answer at all and the user confirmed that the power is to be cut."""
    if was_up:
        _job(host, state="shutting down", msg="waiting until the Pi stops answering ping")
        down = _wait_down(host, gen)
        if down is None:
            return
        if not down:
            _job(host, state="error", msg="the Pi still answers ping after 4 minutes: the socket was NOT switched off")
            return
        for k in range(cfg["delay_s"], 0, -1):
            if _gen.get(host) != gen:
                return
            _job(host, state="delay", msg=f"no ping; socket off in {k} s")
            time.sleep(1)
    res = _switch(host, gen, cfg["topic"], cfg["off"])
    if res == "sent":
        _job(host, state="off", msg=f"socket switched off ({cfg['topic']} = {cfg['off']})")
    elif res == "failed":
        _job(host, state="error", msg="no MQTT connection: the socket was NOT switched off")


def _restart_job(host, cfg, gen):
    """SWITCH ON while the Pi is shutting down: the poweroff cannot be taken back, so wait until it halted, then switch
    the socket off and on again (that starts the Pi)."""
    _job(host, state="restarting", msg="shutdown under way: the Pi is started again when it has halted")
    down = _wait_down(host, gen)
    if down is None:
        return
    if down:
        time.sleep(cfg["delay_s"])
        res = _switch(host, gen, cfg["topic"], cfg["off"])
        if res == "failed":
            _job(host, state="error", msg="no MQTT connection: the Pi has halted, press SHUT DOWN and then SWITCH ON")
        if res != "sent":
            return
        time.sleep(5)
        res = _switch(host, gen, cfg["topic"], cfg["on"])
        if res == "failed":
            _job(host, state="error", msg="no MQTT connection: the socket is OFF, press SWITCH ON again")
        if res != "sent":                       # cancelled: the newer key press reports its own state
            return
    _on_job(host, gen)


def _on_job(host, gen):
    t0 = time.time()
    _job(host, state="starting", msg="socket on; waiting for ping")
    while time.time() - t0 < 300 and _gen.get(host) == gen:
        if _ping(host):
            _job(host, state="on", msg=f"the Pi answers ping after {int(time.time() - t0)} s")
            return
        time.sleep(3)
    if _gen.get(host) == gen:
        _job(host, state="error", msg="the socket is on but the Pi does not answer ping after 5 minutes")


def _other_page():
    """True for a request of a foreign web page (its browser sends its Origin); no Origin = a page of this RADIMCOM
    reading, or one of its own processes."""
    from urllib.parse import urlsplit
    origin = request.headers.get("Origin")
    return bool(origin) and urlsplit(origin).hostname != urlsplit(request.host_url).hostname


def _power_api(app):
    """SETTINGS › REMOTE DONGLES › POWER (local): the socket of a Pi in Home Assistant, switched through MQTT."""
    import rtltcp

    def host_of(server):
        try:
            return rtltcp.split_server(str(server))[0]
        except ValueError:
            return ""

    @app.route("/api/pimqtt/power", methods=["GET", "POST"])
    def api_pimqtt_power():
        """SETTINGS › REMOTE DONGLES › POWER: switch a Pi on / off (Home Assistant switches the socket through MQTT)."""
        if request.method == "POST" and _other_page():
            return jsonify(error="not allowed"), 403
        b = request.get_json(force=True, silent=True) or {} if request.method == "POST" else request.args
        host = host_of(b.get("server"))
        if not host:
            return jsonify(error="no server"), 400
        cfg = _power_cfg(host)
        if request.method == "POST" and b.get("action"):
            act = str(b.get("action"))
            if act == "save":
                d = _power_load()
                d[host] = {"topic": str(b.get("topic") or "").strip()[:200], "on": str(b.get("on") or "ON")[:50],
                           "off": str(b.get("off") or "OFF")[:50], "delay_s": b.get("delay_s", 15)}
                tmp = POWER_FILE + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(d, fh, indent=1)
                os.replace(tmp, POWER_FILE)
                cfg = _power_cfg(host)
            elif act in ("on", "off"):
                if not cfg["topic"] or "#" in cfg["topic"] or "+" in cfg["topic"]:
                    return jsonify(error="set the topic of the socket first (SAVE)"), 400
                if mqtt.state().get("status") != "connected":
                    return jsonify(error="MQTT is not connected (SETTINGS › MQTT)"), 502
                if act == "on":
                    going_down = (_jobs.get(host) or {}).get("state") in ("shutting down", "delay", "restarting")
                    gen = _new_run(host)
                    if not mqtt.publish(cfg["topic"], cfg["on"]):
                        return jsonify(error="could not publish"), 502
                    if going_down:
                        _job(host, state="restarting", msg="shutdown under way")
                        threading.Thread(target=_restart_job, args=(host, cfg, gen), daemon=True).start()
                    else:
                        threading.Thread(target=_on_job, args=(host, gen), daemon=True).start()
                else:
                    if (_jobs.get(host) or {}).get("state") in ("shutting down", "delay"):
                        return jsonify(error="already shutting down"), 409
                    res = command(host, {"action": "poweroff"})          # the poweroff command first: MQTT, else HTTP
                    if res is None:
                        res = rtltcp.server_power(str(b.get("server")), "poweroff")
                    elif res.get("status") != 200:
                        res = {"error": res.get("error", "refused")}
                    was_up = not res.get("error")
                    if not was_up:
                        if _alive(host):
                            return jsonify(error=f"poweroff: {res['error']}"), 502
                        if b.get("force") is not True:                   # never cut the power without asking
                            return jsonify(error="the Pi does not answer: nothing was switched off", unreachable=True), 409
                    threading.Thread(target=_off_job, args=(host, cfg, was_up, _new_run(host)), daemon=True).start()
            else:
                return jsonify(error="unknown action"), 400
        j = _jobs.get(host) or {}
        return jsonify(ok=True, cfg=cfg, up=_ping(host) if request.method == "GET" else None, job=j,
                       mqtt=mqtt.state().get("status"))


def register(app=None):
    if app is not None:
        _cmd_api(app)
        _power_api(app)
    mqtt.subscribe(RESULT_TOPIC, on_result)
    mqtt.subscribe(STATUS_TOPIC, on_status)
    mqtt.subscribe(ONLINE_TOPIC, on_online)
    mqtt.subscribe(ADSB_TOPIC, on_adsb)
