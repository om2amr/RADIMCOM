"""DECODERS › GRAVES › MAP: where the echoes of the last hours came from (static/mtmap.js draws them).

  - satellite: identified by its orbital elements (meteor_sat.py), so its positions during the echo are known (SGP4);
  - aircraft: identified on adsb.fi (meteor_air.py), its position moved along its track to the time of the echo;
  - meteor: one receiver and an unmodulated carrier give neither its distance nor its direction. Only the zone is known
    (the sector GRAVES lights at the height of the trails, over the horizon of the station) and, if it belonged to a
    shower, the band of the zone where a trail of that radiant reflects to us. Both are computed in the page.

Everything on request: nothing runs, and no work is added to an echo, while the page is closed. A place is computed once
(kept in memory, ~0.3 kB an echo).
"""
import math
import time

import numpy as np

import meteor_sat
from meteor_sat import EARTH_A_KM, EARTH_F

SAT_PTS = 9                     # points of a satellite's arc over its echo
MAX_H = 48.0                    # HISTORY keeps this long (meteor_hist.KEEP_H)
FT_KM = 0.3048e-3
KT_KM_S = 0.514444e-3


def geodetic(r):
    """ECEF (km) -> (lat, lon in degrees, km above the ellipsoid)."""
    x, y, z = (float(v) for v in r)
    e2 = EARTH_F * (2 - EARTH_F)
    p = math.hypot(x, y)
    la = math.atan2(z, p * (1 - e2))
    for _ in range(5):          # converges to < 1 m
        n = EARTH_A_KM / math.sqrt(1 - e2 * math.sin(la) ** 2)
        la = math.atan2(z + e2 * n * math.sin(la), p)
    n = EARTH_A_KM / math.sqrt(1 - e2 * math.sin(la) ** 2)
    h = p * math.cos(la) + z * math.sin(la) - n * (1 - e2 * math.sin(la) ** 2)      # also right at the poles
    return math.degrees(la), math.degrees(math.atan2(y, x)), h


def _lines():
    """The orbital elements on disk: {norad: (name, line 1, line 2)} (downloaded by the identification, not here)."""
    import sattrack
    out = {}
    for path in (meteor_sat.TLE_PATH, sattrack.TLE_PATH, *(q for _, q in meteor_sat.DEAD.values())):
        try:
            with open(path, encoding="ascii", errors="replace") as f:
                for k, v in meteor_sat._parse(f.read()).items():
                    out.setdefault(k, v)
        except OSError:
            pass
    return out


def sat_track(tle, t0, dur):
    """(name, line 1, line 2) -> [[lat, lon, km] …] from t0 over dur seconds, or None."""
    from sgp4.api import Satrec, SatrecArray
    times = np.linspace(t0, t0 + max(0.0, dur), SAT_PTS if dur > 0.5 else 2)
    try:
        err, r, _ = meteor_sat._ecef(SatrecArray([Satrec.twoline2rv(tle[1], tle[2])]), times)
    except (ValueError, IndexError):
        return None
    if err.any():
        return None
    return [[round(la, 3), round(lo, 3), round(h, 1)] for la, lo, h in map(geodetic, r[0])]


def plane_track(a, t0, dur):
    """The result of meteor_air.identify -> [[lat, lon, km] …] at the start and the end of the echo (one point, the
    position adsb.fi gave, for an echo archived without the speed and track), or None."""
    if a.get("lat") is None or a.get("lon") is None:
        return None
    km = round((a.get("alt_ft") or 0) * FT_KM, 1)
    if a.get("t") is None:
        return [[a["lat"], a["lon"], km]]
    out = []
    for t in (t0, t0 + dur):
        d, trk = a["gs"] * KT_KM_S * (t - a["t"]), math.radians(a["trk"])
        la = a["lat"] + math.degrees(d * math.cos(trk) / EARTH_A_KM)
        lo = a["lon"] + math.degrees(d * math.sin(trk) / (EARTH_A_KM * math.cos(math.radians(a["lat"]))))
        out.append([round(la, 4), round(lo, 4), km])
    return out


class Places:
    def __init__(self, counter):
        self.counter = counter
        self._cache = {}                # ts -> (norad / hex, the item or None: identified, but no elements any more)

    def _echoes(self, cut):
        """The echoes since cut from the archive and from the memory (not archived yet), each once."""
        c = self.counter
        by = {}
        hist = getattr(c, "hist", None)
        if hist:
            hist._load()
            with hist.lock:
                by.update((k, e) for k, e in hist.index.items() if k >= cut)
        with c.lock:
            by.update((round(float(e["ts"]), 2), e) for e in c.events if e["ts"] >= cut)
        return by

    def get(self, hours, now=None):
        """-> {"items": the echoes with a known place, "meteors", "unplaced": counts}."""
        now = now or time.time()
        by = self._echoes(now - min(MAX_H, max(0.1, hours)) * 3600)
        cache = {k: v for k, v in list(self._cache.items()) if k >= now - MAX_H * 3600}
        tles, items, meteors, unplaced = None, [], 0, 0
        for ts in sorted(by):
            e = by[ts]
            if e["kind"] in ("under", "over"):
                meteors += 1
                continue
            sat = e["kind"] == "sat"
            res = e.get("sat" if sat else "air") or {}
            if not res.get("norad" if sat else "hex"):
                unplaced += 1           # not identified (or not yet: asked again next time)
                continue
            who = res["norad" if sat else "hex"]        # a satellite may be named again later (_sat_rename)
            if ts not in cache or cache[ts][0] != who:
                dur = float(e.get("dur") or 0)
                if sat:
                    tles = _lines() if tles is None else tles
                    tle = tles.get(res["norad"])
                    pts = sat_track(tle, e["ts"], dur) if tle else None
                else:
                    pts = plane_track(res, e["ts"], dur)
                cache[ts] = who, pts and {"ts": e["ts"], "kind": e["kind"], "pts": pts, "hdg": None if sat else res.get("trk")}
            it = cache[ts][1]
            if it:
                items.append(dict(it, echo=e))
            else:
                unplaced += 1
        self._cache = cache
        return {"items": items, "meteors": meteors, "unplaced": unplaced}


def register(app, counter, station, tx, height_km):
    """GET /api/meteors/places?h=<hours>: the echoes with a known place; the sites and the sector of GRAVES for the zone."""
    from flask import jsonify, request
    places = Places(counter)

    @app.route("/api/meteors/places")
    def api_meteors_places():
        try:
            h = float(request.args.get("h", 1) or 1)
        except ValueError:
            return jsonify({"error": "h must be a number"}), 400
        if not math.isfinite(h):
            return jsonify({"error": "h must be a number"}), 400
        qth = station() if station else None
        return jsonify(dict(places.get(h), tx=list(tx), qth=list(qth[:2]) if qth else None, height_km=height_km,
                            sector={"az": meteor_sat.GRAVES_AZ, "el": meteor_sat.GRAVES_EL}))
    return places
