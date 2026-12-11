"""The station (SETTINGS › STATION), one place for the whole station: callsign, operator name, QTH (place), Maidenhead
locator / latitude / longitude / altitude, antenna. File data\\station.json, shared by all VFOs.

Every module reads these from here: location.load() / save() (satellites, maps, distances, weather, FT8) are views of
the location part, spotting.py (PSK Reporter, WSPRnet) takes the callsign and the antenna, HAMLOG, FT8 TX and the
SpyServer directory the callsign, the logo shows the callsign. Until station.json exists it is made once from the files
of older versions: location.json (location.py; itself from sat_setup.json) and the callsign / antenna of spotting.json.

Cost: the file is read again only when its modification time changes (one os.stat per call), a few kB of memory.
"""
import json
import os
import re
import threading

import location
from paths import data

STATION_PATH = data("station.json")
OLD_SPOTTING_PATH = data("spotting.json")     # the callsign and the antenna were there up to 1.4beta3

DEFAULTS = {"callsign": "", "name": "", "qth": "", "antenna": "",
            "locator": "", "lat": location.DEFAULT_LAT, "lon": location.DEFAULT_LON, "alt_m": location.DEFAULT_ALT_M}
TEXT_MAX = {"name": 40, "qth": 60, "antenna": 60}
LOC_KEYS = ("lat", "lon", "locator", "alt_m")

CALL_RE = re.compile(r"^(?=.*\d)(?=.*[A-Z])[A-Z0-9/]{3,12}$")
_lock = threading.RLock()          # save() → load() → _migrate() on a first start
_cache = {"mtime": None, "s": None}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        return {}


def _clean(s):
    """All fields with their types; the locator follows latitude / longitude when it is missing."""
    out = dict(DEFAULTS)
    for k in ("callsign", "name", "qth", "antenna", "locator"):
        out[k] = " ".join(str(s.get(k) or "").split())
    out["callsign"], out["locator"] = out["callsign"].upper(), out["locator"].upper()
    try:
        out["lat"], out["lon"] = float(s["lat"]), float(s["lon"])
    except (KeyError, TypeError, ValueError):
        out["locator"] = ""
    try:
        out["alt_m"] = float(s.get("alt_m", DEFAULTS["alt_m"]))
    except (TypeError, ValueError):
        pass
    out["locator"] = out["locator"] or location.latlon_to_locator(out["lat"], out["lon"])
    return out


def _write(s):
    tmp = f"{STATION_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=2, ensure_ascii=False)
    os.replace(tmp, STATION_PATH)
    _cache["mtime"] = None


def _migrate():
    """station.json from the files of older versions (written once)."""
    s = dict(location.load_file())
    old = _read(OLD_SPOTTING_PATH)
    s["callsign"], s["antenna"] = old.get("callsign", ""), old.get("antenna", "")
    s = _clean(s)
    try:
        _write(s)
    except OSError:
        pass
    return s


def load():
    """The whole station: {"callsign", "name", "qth", "antenna", "locator", "lat", "lon", "alt_m"} (a copy)."""
    try:
        mtime = os.stat(STATION_PATH).st_mtime_ns
    except OSError:
        with _lock:
            return dict(_migrate())
    if _cache["mtime"] != mtime:
        _cache["s"], _cache["mtime"] = _clean(_read(STATION_PATH)), mtime
    return dict(_cache["s"])


def callsign():
    return load()["callsign"]


def location_part():
    """{"lat", "lon", "locator", "alt_m"}: what location.load() gives."""
    s = load()
    return {k: s[k] for k in LOC_KEYS}


def save(changes):
    """Checks and saves the changed fields ("locator" wins over "lat" / "lon"); returns the whole station.
    ValueError with the reason if a value is wrong."""
    with _lock:
        s = load()
        if "callsign" in changes:
            call = str(changes["callsign"] or "").strip().upper()
            if call and not CALL_RE.match(call):
                raise ValueError("a callsign has 3 to 12 letters, digits or /, with at least one letter and one digit")
            s["callsign"] = call
        for k, n in TEXT_MAX.items():
            if k in changes:
                s[k] = " ".join(str(changes[k] or "").split())[:n]
        if changes.get("locator"):
            s["lat"], s["lon"] = location.locator_to_latlon(changes["locator"])
            s["locator"] = changes["locator"].strip().upper()
        elif "lat" in changes or "lon" in changes:
            lat, lon = float(changes.get("lat", s["lat"])), float(changes.get("lon", s["lon"]))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("latitude -90 to 90, longitude -180 to 180")
            s["lat"], s["lon"], s["locator"] = round(lat, 5), round(lon, 5), location.latlon_to_locator(lat, lon)
        if "alt_m" in changes:
            alt = float(changes["alt_m"])
            if not -500 <= alt <= 9000:
                raise ValueError("altitude -500 to 9000 m")
            s["alt_m"] = alt
        _write(s)
        return dict(s)


def register(app, same_host):
    from flask import jsonify, request

    @app.route("/api/station", methods=["GET", "POST"])
    def api_station():
        """SETTINGS › STATION. POST any of the fields of load(); "locator" wins over "lat" / "lon"."""
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "the station can be changed only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            try:
                return jsonify(save({k: body[k] for k in DEFAULTS if k in body}))
            except (TypeError, ValueError) as e:
                return jsonify({"error": str(e)}), 400
        return jsonify(load())
