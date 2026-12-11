"""SETTINGS › STATION-WIDE › WEATHER: which weather the AD under the S-meter shows, and the online source.

    OFF     nothing
    MQTT    your own weather station (mqttwx.py)
    ONLINE  Open-Meteo for the QTH of the station (https://open-meteo.com, CC-BY 4.0): the "best match" model,
            in Central Europe ICON-D2 (DWD, 2 km, new run every 3 h) with 15-minute values
    AUTO    MQTT while its values are fresh, else ONLINE

The online values: one request (current + the last 45 min of 15-minute values for the trend) when a page asks and
the kept answer is older than ONLINE_EVERY_S. Nothing is downloaded while no page asks or the source is not ONLINE /
AUTO. Only the position of the station (rounded to 0.01°, ~1 km) goes out. Settings in data\\weather.json.
"""
import json
import os
import threading
import time
import urllib.parse
import urllib.request

from flask import jsonify, request

from paths import data

CFG_FILE = data("weather.json")
URL = "https://api.open-meteo.com/v1/forecast"
ONLINE_EVERY_S = 900          # Open-Meteo has a new 15-minute value this often
RETRY_S = 300                 # after a failed download
TIMEOUT_S = 15
SOURCES = ("off", "mqtt", "online", "auto")
# quantity -> Open-Meteo variable
VARS = {"temp": "temperature_2m", "hum": "relative_humidity_2m", "press": "pressure_msl", "wind": "wind_speed_10m",
        "wdir": "wind_direction_10m"}
# WMO weather codes (Open-Meteo weather_code) -> short text
WMO = {0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "rime fog", 51: "light drizzle",
       53: "drizzle", 55: "dense drizzle", 56: "freezing drizzle", 57: "freezing drizzle", 61: "light rain", 63: "rain",
       65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
       77: "snow grains", 80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers",
       86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm, hail", 99: "thunderstorm, heavy hail"}

_lock = threading.Lock()
_online = {"t": 0.0, "try": 0.0, "data": None, "error": "", "pos": None}


def load_cfg():
    try:
        with open(CFG_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    src = d.get("ad") if d.get("ad") in SOURCES else "mqtt"
    return {"ad": src, "wind_unit": "km/h" if d.get("wind_unit") == "km/h" else "m/s"}


def save_cfg(j):
    old = load_cfg()
    c = {"ad": j.get("ad") if j.get("ad") in SOURCES else old["ad"],
         "wind_unit": "km/h" if j.get("wind_unit", old["wind_unit"]) == "km/h" else "m/s"}
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(c, fh, indent=2)
    os.replace(tmp, CFG_FILE)
    if c["wind_unit"] != old["wind_unit"]:
        with _lock:
            _online["t"] = 0.0        # the next request downloads in the new unit
    return c


def _qth():
    import location
    q = location.load()
    lat, lon = q.get("lat"), q.get("lon")
    return None if lat is None or lon is None else (round(float(lat), 2), round(float(lon), 2))


def _fetch(pos, unit):
    v = ",".join(VARS.values())
    q = urllib.parse.urlencode({"latitude": pos[0], "longitude": pos[1], "current": v + ",weather_code,wind_gusts_10m",
                                "minutely_15": ",".join(VARS[k] for k in ("temp", "hum", "press", "wind")),
                                "past_minutely_15": 3, "forecast_minutely_15": 1, "timezone": "GMT", "timeformat": "unixtime",
                                "wind_speed_unit": "kmh" if unit == "km/h" else "ms"})
    req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": "RADIMCOM"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return json.load(r)


def online(unit):
    """The Open-Meteo answer for the QTH, downloaded again when older than ONLINE_EVERY_S (or the QTH moved)."""
    pos = _qth()
    now = time.time()
    with _lock:
        fresh = _online["data"] is not None and _online["pos"] == pos and now - _online["t"] < ONLINE_EVERY_S
        if fresh or not pos or now - _online["try"] < RETRY_S and _online["pos"] == pos and _online["error"]:
            return dict(_online), pos
        _online["try"] = now
    try:
        d = _fetch(pos, unit)
        with _lock:
            _online.update(t=now, data=d, error="", pos=pos)
    except Exception as e:
        with _lock:
            _online.update(error=str(e), pos=pos)
    with _lock:
        return dict(_online), pos


def online_values(unit, full=False):
    """{configured, fresh, values, ...} in the shape of mqttwx.info(): the current values, the trend from the
    15-minute values of the last 45 min."""
    import mqttwx
    o, pos = online(unit)
    d = o["data"]
    out = {"source": "online", "configured": bool(pos), "fresh": False, "wind_unit": unit, "values": {},
           "error": o["error"] if pos else "no QTH set (SETTINGS › STATION)"}
    if not d:
        return out
    cur, m15 = d.get("current") or {}, d.get("minutely_15") or {}
    now = time.time()
    t_cur = cur.get("time") or o["t"]
    for q, var in VARS.items():
        v = cur.get(var)
        if v is None:
            continue
        times, vals = m15.get("time") or [], m15.get(var) or []
        hist = [(t, x) for t, x in zip(times, vals) if x is not None and t <= t_cur]
        tr = mqttwx.trend(hist, q) if q != "wind" or unit == "m/s" else mqttwx.trend([(t, x / 3.6) for t, x in hist], q)
        out["values"][q] = {"v": float(v), "age": max(0, round(now - t_cur)), "trend": tr}
    out["fresh"] = bool(out["values"]) and now - t_cur < 2 * ONLINE_EVERY_S + 600
    code = cur.get("weather_code")
    out["sky"] = WMO.get(code, "") if code is not None else ""
    if cur.get("wind_gusts_10m") is not None:
        out["gust"] = float(cur["wind_gusts_10m"])
    if full:
        out.update(pos=pos, elevation=d.get("elevation"), grid=[d.get("latitude"), d.get("longitude")],
                   fetched=o["t"], model="best match (ICON-D2 2 km in Central Europe)")
    return out


def register(app, wx):
    """wx: the MQTT WEATHER of mqttwx.register()."""

    def ad_info(full=False):
        c = load_cfg()
        src = c["ad"]
        if src == "off":
            return {"source": "off", "choice": src, "configured": False, "fresh": False, "values": {}}
        if src in ("mqtt", "auto"):
            m = wx.info()
            if src == "mqtt" or (m["configured"] and m["fresh"]):
                return dict(m, source="mqtt", choice=src)
        return dict(online_values(c["wind_unit"], full), choice=src)

    @app.route("/api/weather", methods=["GET"])
    def api_weather():
        """The weather for the AD from the source chosen in SETTINGS › WEATHER (the page asks every ~20 s).
        ?full=1 (the settings page): also the settings, the MQTT and the online values side by side."""
        if not request.args.get("full"):
            return jsonify(ad_info())
        c = load_cfg()
        return jsonify(ad=ad_info(), cfg=c, mqtt=wx.info(), online=online_values(c["wind_unit"], True)
                       if c["ad"] in ("online", "auto") or request.args.get("online") else None)

    @app.route("/api/weather", methods=["POST"])
    def api_weather_set():
        try:
            save_cfg(request.get_json(force=True) or {})
        except (OSError, ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(ok=True)
