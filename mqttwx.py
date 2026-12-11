"""MQTT WEATHER: the weather station of the user, read over the MQTT connection of the station (mqtt.py).

    weather station --MQTT--> mqtt.py (one connection) --> Weather._msg (parse, history) --> /api/mqtt/weather
                                                                                          (AD under the S-meter,
                                                                                           SETTINGS › NETWORK › MQTT)

Five quantities, each from its own topic: temperature (°C), humidity (%), pressure (hPa), wind speed (m/s or km/h, as
the station sends it) and wind direction (°). A payload is a plain number or JSON; a JSON key per topic ("sensor.temp"
for a nested one), or empty = the usual names are tried (temperature / temp, humidity / hum …).

History: the last HIST values of each quantity, at most one a minute (≈ the last 30 min), kept in data\\mqttwx_hist.json
so the trend survives a restart. Trend: the slope of a straight line through them, times their time span; inside the
dead band → (steady), else ↑ / ↓. Wind direction has no trend.

Settings in data\\mqtt.json under "weather": {"topics": {q: {"topic", "key"}}, "wind_unit": "m/s" | "km/h"}.
Cost: a few dicts and 5 × 30 numbers; work only when a message arrives.
"""
import collections
import json
import os
import threading
import time
import uuid

from flask import jsonify, request

import mqtt
from paths import data

HIST_FILE = data("mqttwx_hist.json")
QUANT = ("temp", "hum", "press", "wind", "wdir")
GUESS = {"temp": ("temperature", "temp", "temp_c", "tempc"),
         "hum": ("humidity", "hum", "rh"),
         "press": ("pressure", "press", "baro", "barometer", "pres"),
         "wind": ("wind_speed", "windspeed", "wind_speed_ms", "speed", "wind", "ws"),
         "wdir": ("wind_direction", "winddir", "wind_dir", "direction", "dir", "wd")}
DEAD = {"temp": 0.2, "hum": 1.0, "press": 0.3, "wind": 0.5}     # the dead band of the trend (wind in m/s)
RANGE = {"temp": (-80, 70), "hum": (0, 100), "press": (300, 1100), "wind": (0, 400), "wdir": (0, 360)}
HIST = 30
HIST_EVERY_S = 60
STALE_S = 900       # a value older than this is not shown in the AD
TEST_S = 8          # TEST: how long to wait for the messages


def _lookup(obj, key):
    """obj["a"]["b"] for the key "a.b" (also a list index), None when it is not there."""
    for part in key.split("."):
        if isinstance(obj, dict):
            obj = obj.get(part, obj.get(part.lower()))
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip().replace(",", "."))
        except ValueError:
            return None
    return None


def _guess(obj, q, depth=0):
    """The first of the usual names of quantity q in a JSON object (searched also one or two levels deeper)."""
    if not isinstance(obj, dict) or depth > 2:
        return None
    low = {str(k).lower(): v for k, v in obj.items()}
    for name in GUESS[q]:
        if name in low and _num(low[name]) is not None:
            return _num(low[name])
    for v in obj.values():
        r = _guess(v, q, depth + 1)
        if r is not None:
            return r
    return None


VALUE_KEYS = ("value", "val", "reading", "state")


def _named(obj, names):
    """One quantity per message, its name in a field and the number beside it ({"sensor": "pressure", "value": 978.2}):
    the number when a string field of obj is one of names, else None (a message of another quantity)."""
    if not isinstance(obj, dict):
        return None
    low = {str(k).lower(): v for k, v in obj.items()}
    num = next((low[k] for k in VALUE_KEYS if k in low and _num(low[k]) is not None), None)
    if num is None:
        return None
    names = {n.lower() for n in names}
    return _num(num) if any(isinstance(v, str) and v.strip().lower() in names for v in low.values()) else None


def parse(payload, q, key=""):
    """The value of quantity q from an MQTT payload (bytes or str): a number, or JSON with the key / a usual name, or
    a message of one quantity with its name in a field ({"sensor": "pressure", "value": 978.2}; the key = that name).
    Pressure in Pa (> 2000) becomes hPa. None when nothing fits or the value is out of range."""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "replace")
    s = payload.strip()
    v = _num(s)
    if v is None:
        try:
            obj = json.loads(s)
        except ValueError:
            return None
        if not isinstance(obj, (dict, list)):
            v = _num(obj)
        elif key:
            v = _num(_lookup(obj, key))
            if v is None:
                v = _named(obj, (key,))
        else:
            v = _named(obj, GUESS[q])
            if v is None:
                v = _guess(obj, q)
    if v is None or v != v:
        return None
    if q == "press" and v > 2000:
        v /= 100.0
    if q == "wdir":
        v %= 360.0
    lo, hi = RANGE[q]
    return v if lo <= v <= hi else None


def trend(hist, q):
    """+1 / -1 / 0 from the least squares slope over the history [(t, v)…] (at least 3 values), None for wind direction."""
    if q == "wdir" or len(hist) < 3:
        return None
    t0 = hist[0][0]
    xs = [(t - t0) / 60.0 for t, _ in hist]
    ys = [v for _, v in hist]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return 0
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx     # per minute
    change = slope * (xs[-1] - xs[0])
    return 0 if abs(change) < DEAD[q] else (1 if change > 0 else -1)


def wx_cfg(d=None):
    d = (mqtt.load_cfg() if d is None else d).get("weather") or {}
    tp = d.get("topics") or {}
    return {"topics": {q: {"topic": str((tp.get(q) or {}).get("topic") or "").strip(),
                           "key": str((tp.get(q) or {}).get("key") or "").strip()} for q in QUANT},
            "wind_unit": "km/h" if d.get("wind_unit") == "km/h" else "m/s",
            "press_msl": bool(d.get("press_msl", True))}


def qth_alt():
    """Altitude of the QTH in m (SETTINGS › STATION), 0 when unknown."""
    try:
        import location
        return float(location.load().get("alt_m") or 0)
    except Exception:
        return 0.0


def to_msl(p, alt, t_c=None):
    """Station pressure (hPa) at alt m to sea level, the barometric formula with the temperature of the station
    (15 °C when unknown) – as a weather service reports it."""
    if not alt:
        return p
    t = 15.0 if t_c is None else t_c
    return p * (1 - 0.0065 * alt / (t + 0.0065 * alt + 273.15)) ** -5.257


class Weather:
    def __init__(self):
        self.lock = threading.Lock()
        self.cfg = wx_cfg()
        self.now = {}                     # q -> (time, value, raw payload)
        self.hist = {q: collections.deque(maxlen=HIST) for q in QUANT}
        self._subs = {}                   # q -> (topic, callback)
        self._save_t = 0.0
        self._load_hist()
        self._subscribe()

    # ----- settings and subscriptions -----

    def set_cfg(self, j):
        old = self.cfg
        c = wx_cfg({"weather": j})
        mqtt.save_part("weather", c)
        with self.lock:
            self.cfg = c
            for q in QUANT:               # another topic or key: the old values do not belong to it
                if (c["topics"][q]["topic"], c["topics"][q]["key"]) != (old["topics"][q]["topic"], old["topics"][q]["key"]):
                    self.now.pop(q, None)
                    self.hist[q].clear()
            if c["wind_unit"] != old["wind_unit"]:
                self.now.pop("wind", None)
                self.hist["wind"].clear()
            if c["press_msl"] != old["press_msl"]:   # the history of the other kind of pressure would make a false trend
                self.now.pop("press", None)
                self.hist["press"].clear()
        self._subscribe()
        self._save_hist(force=True)

    def _subscribe(self):
        for q, (t, cb) in list(self._subs.items()):
            mqtt.unsubscribe(t, cb)
        self._subs = {}
        for q in QUANT:
            t = self.cfg["topics"][q]["topic"]
            if t:
                cb = (lambda q: lambda topic, payload, _r: self._msg(q, payload))(q)
                self._subs[q] = (t, cb)
                mqtt.subscribe(t, cb)

    def configured(self):
        return any(self.cfg["topics"][q]["topic"] for q in QUANT)

    # ----- values -----

    def _msg(self, q, payload):
        v = parse(payload, q, self.cfg["topics"][q]["key"])
        raw = payload.decode("utf-8", "replace")[:200] if isinstance(payload, bytes) else str(payload)[:200]
        now = time.time()
        with self.lock:
            if v is None:
                # another quantity on a shared topic (or junk): the last good value stays; the raw text only while
                # nothing good came yet (SETTINGS › MQTT shows what arrives)
                if self.now.get(q, (0, None))[1] is None:
                    self.now[q] = (now, None, raw)
                return
            if q == "press" and self.cfg["press_msl"]:
                t = self.now.get("temp", (0, None))[:2]
                v = to_msl(v, qth_alt(), t[1] if t[1] is not None and now - t[0] < STALE_S else None)
            self.now[q] = (now, v, raw)
            h = self.hist[q]
            if h and now - h[-1][0] < HIST_EVERY_S:
                return
            h.append((round(now, 1), round(v, 2)))
        self._save_hist()

    def _load_hist(self):
        try:
            with open(HIST_FILE, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            return
        if bool(d.get("press_msl")) != self.cfg["press_msl"]:
            d.pop("press", None)          # kept as the other kind of pressure (before the sea level setting)
        for q in QUANT:
            for p in (d.get(q) or [])[-HIST:]:
                if isinstance(p, list) and len(p) == 2:
                    self.hist[q].append((float(p[0]), float(p[1])))
            if self.hist[q]:              # the last stored value stands for "now" until a new one comes (with its age)
                t, v = self.hist[q][-1]
                self.now[q] = (t, v, "")

    def _save_hist(self, force=False):
        if not force and time.time() - self._save_t < 50:
            return
        self._save_t = time.time()
        with self.lock:
            d = {q: [list(p) for p in self.hist[q]] for q in QUANT if self.hist[q]}
            d["press_msl"] = self.cfg["press_msl"]
        try:
            tmp = HIST_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(tmp, HIST_FILE)
        except OSError:
            pass

    def info(self, full=False):
        now = time.time()
        out = {}
        with self.lock:
            for q in QUANT:
                if not self.cfg["topics"][q]["topic"]:
                    continue
                t, v, raw = self.now.get(q, (None, None, ""))
                d = {"v": v, "age": None if t is None else round(now - t), "trend": trend(list(self.hist[q]), q)}
                if q == "wind" and d["trend"] is not None and self.cfg["wind_unit"] == "km/h":
                    # the dead band is in m/s: recount the trend in km/h
                    d["trend"] = trend([(a, b / 3.6) for a, b in self.hist[q]], q)
                if full:
                    d.update(raw=raw, n=len(self.hist[q]), topic=self.cfg["topics"][q]["topic"])
                out[q] = d
        fresh = any(d["v"] is not None and d["age"] is not None and d["age"] < STALE_S for d in out.values())
        st = mqtt.state()
        return {"configured": self.configured() and bool(st["server"]) and st["on"], "fresh": fresh,
                "wind_unit": self.cfg["wind_unit"], "values": out, "mqtt": st["status"]}


def test(conn_j, wx_j):
    """TEST: a separate short connection with the settings typed on the page (not yet saved), the topics subscribed,
    TEST_S seconds of what arrives: per quantity the last raw payload and the parsed number."""
    old = mqtt.conn_cfg()
    c = mqtt.conn_cfg({**old, **{k: conn_j[k] for k in mqtt.CONN_KEYS if k in conn_j},
                       "password": conn_j.get("password") or (old["password"] if conn_j.get("server", old["server"]) == old["server"] else "")})
    w = wx_cfg({"weather": wx_j})
    if not c["server"]:
        return {"ok": False, "error": "no server set", "values": {}}
    got, done, res = {}, threading.Event(), {"ok": False, "error": ""}
    topics = {q: w["topics"][q] for q in QUANT if w["topics"][q]["topic"]}
    try:
        cl = mqtt.make_client(c, f"radimcom-test-{uuid.uuid4().hex[:8]}")
    except Exception as e:
        return {"ok": False, "error": str(e), "values": {}}

    def on_connect(cl_, _u, _f, rc, _p):
        if rc.is_failure:
            res["error"] = f"refused: {rc}"
            done.set()
            return
        res["ok"] = True
        for t in {x["topic"] for x in topics.values()}:
            cl_.subscribe(t)
        if not topics:
            done.set()

    def on_message(_cl, _u, msg):
        import paho.mqtt.client as pm
        for q, x in topics.items():
            if pm.topic_matches_sub(x["topic"], msg.topic):
                raw = msg.payload.decode("utf-8", "replace")
                v = parse(raw, q, x["key"])
                if v is not None and q == "press" and w["press_msl"]:
                    t = got.get("temp", {}).get("v")
                    v = to_msl(v, qth_alt(), t)
                if v is not None or q not in got or got[q]["v"] is None:   # a good value is not replaced by another quantity
                    got[q] = {"raw": raw[:200], "v": v, "topic": msg.topic, "retained": bool(msg.retain)}
        if len(got) == len(topics) and all(g["v"] is not None for g in got.values()):
            done.set()

    cl.on_connect, cl.on_message = on_connect, on_message
    t0 = time.time()
    try:
        cl.connect(c["server"], c["port"], 30)
        cl.loop_start()
        done.wait(TEST_S)
    except Exception as e:
        res["error"] = f"{c['server']}:{c['port']}: {e}"
    finally:
        try:
            cl.disconnect()
            cl.loop_stop()
        except Exception:
            pass
    if not res["ok"] and not res["error"]:
        res["error"] = "no answer from the server"
    return {**res, "values": got, "waited": round(time.time() - t0, 1), "topics": len(topics)}


def register(app):
    wx = Weather()

    @app.route("/api/mqtt/weather", methods=["GET"])
    def api_mqtt_weather():
        """The weather for the AD (the page asks every ~20 s); ?full=1 adds the raw payloads (SETTINGS › MQTT)."""
        d = wx.info(full=bool(request.args.get("full")))
        if request.args.get("full"):
            d["cfg"] = wx.cfg
            d["alt"] = qth_alt()
        return jsonify(d)

    @app.route("/api/mqtt/weather", methods=["POST"])
    def api_mqtt_weather_set():
        try:
            wx.set_cfg(request.get_json(force=True) or {})
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        d = wx.info(full=True)
        d["cfg"] = wx.cfg
        return jsonify(d)

    @app.route("/api/mqtt/test", methods=["POST"])
    def api_mqtt_test():
        j = request.get_json(force=True) or {}
        return jsonify(test(j.get("conn") or {}, j.get("weather") or {}))

    return wx
