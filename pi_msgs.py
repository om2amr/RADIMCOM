"""The single messages of the Pi decoders from MQTT, for the COMPOSITE DECODER (static/cod_pi.js).

Runs in the launcher on the station's one MQTT connection (mqtt.py). An rtltcp-manager publishes every message once:
radimcom/v1/local/rtltcp/<host>/ais/<serial>/message (AIS), .../sonde/<serial> (radiosonde frame), .../ism/<serial> (rtl_433).
The newest KEEP of each kind and dongle are held in memory; /api/pimsgs?kind=ais|sonde|ism&since=N gives those after N.
An AIS message is decoded again from its NMEA sentences (ais.py), so it has the same fields as one of a VFO.

Cost: one JSON read per message and at most KEEP messages per kind and dongle in memory (about 1 MB per busy AIS
dongle); nothing without a broker."""
import collections
import json
import threading
import time

from flask import jsonify, request

import ais
import mqtt

KEEP = 500
MAX_DONGLES = 32
LOCAL = "radimcom/v1/local/rtltcp"      # 1.5.3
TOPICS = {"ais": LOCAL + "/+/ais/+/message", "sonde": LOCAL + "/+/sonde/+", "ism": LOCAL + "/+/ism/+"}

_lock = threading.Lock()
_rings = {}             # (kind, host, serial) -> {"ring": deque of (n, time, message), "total": int}
_n = 0                  # running number of all messages: what the page asks "since"
_started = int(time.time())     # a restarted launcher starts the numbers again: the page sees it by this


def _ais_record(d):
    """The record of ais.py from the NMEA sentences of a Pi message; None when it can't be read."""
    lines = d.get("nmea") or []
    lines = [lines] if isinstance(lines, str) else lines
    parts = [ln.split("*")[0].split(",") for ln in lines]
    if not parts or any(len(p) < 7 for p in parts):
        return None
    bits = ""
    for c in "".join(p[5] for p in parts):
        v = ord(c) - 48
        bits += format((v - 8 if v > 40 else v) & 63, "06b")
    fill = int(parts[-1][6] or 0)
    bits = bits[:len(bits) - fill] if fill else bits
    bits += "0" * (-len(bits) % 8)
    rec = ais.decode(bytes(int(bits[k:k + 8], 2) for k in range(0, len(bits), 8)))
    if rec is None:
        return None
    rec.update(time=d.get("time") or round(time.time(), 1), channel=d.get("channel") or parts[0][4], level=None,
               freq_hz=162025000 if (d.get("channel") or parts[0][4]) == "B" else 161975000, nmea=" ".join(lines))
    return rec


def _add(kind, topic, payload, retained):
    global _n
    if retained:
        return
    try:
        d = json.loads(payload)
        if not isinstance(d, dict):
            return
        if kind == "ais":
            d = _ais_record(d)
            if d is None:
                return
    except (ValueError, TypeError, IndexError):
        return
    part = topic.split("/")
    key = (kind, part[4][:64], part[6][:64])
    with _lock:
        r = _rings.get(key)
        if r is None:
            if len(_rings) >= MAX_DONGLES:
                return
            r = _rings[key] = {"ring": collections.deque(maxlen=KEEP), "total": 0}
        _n += 1
        r["total"] += 1
        r["ring"].append((_n, round(time.time(), 1), d))


def register(app):
    for kind, topic in TOPICS.items():
        mqtt.subscribe(topic, lambda t, p, retained, kind=kind: _add(kind, t, p, retained))

    @app.route("/api/pimsgs")
    def api_pimsgs():
        kind = request.args.get("kind", "")
        try:
            since = int(request.args.get("since") or 0)
        except ValueError:
            since = 0
        with _lock:
            sources = [{"host": h, "serial": s, "total": r["total"], "last": r["ring"][-1][1]}
                       for (k, h, s), r in _rings.items() if k == kind and r["ring"]]
            msgs = [{"n": n, "host": h, "serial": s, "rx": t, "d": d}
                    for (k, h, s), r in _rings.items() if k == kind for n, t, d in r["ring"] if n > since]
            last = _n
        msgs.sort(key=lambda m: m["n"])
        return jsonify({"run": _started, "n": last, "sources": sources, "msgs": msgs})
