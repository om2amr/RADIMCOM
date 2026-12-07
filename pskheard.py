"""HEARD BY: who heard our own signal, from PSK Reporter (https://pskreporter.info).

RADIMCOM sends its own decodes to PSK Reporter (spotting.py); this is the other direction: the reception reports other
stations sent about our callsign. They come from the public query interface

    https://retrieve.pskreporter.info/query?senderCallsign=CALL&flowStartSeconds=-86400&rronly=1&noactive=1

(XML, one <receptionReport receiverCallsign= receiverLocator= senderLocator= frequency= flowStartSeconds= mode= sNR=
receiverDXCC= receiverRegion= /> per report). PSK Reporter asks not to query more often than every 5 minutes, so the
answer is cached for the whole station and read again at most every FETCH_EVERY_S, and only when somebody asks
(the HEARD BY block of FT8 TX is open): nothing runs while it is closed. Only the callsign is sent.

The reports of the last 24 h are merged per receiver and band: the newest report, its SNR, the best SNR and the count.

    register(app)      adds GET /api/pskheard?call=CALL (the launcher, and app.py for a receiver without it)
"""
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import hamlog

URL = "https://retrieve.pskreporter.info/query"
FETCH_EVERY_S = 300         # PSK Reporter: not more often than every 5 minutes
WINDOW_S = 86400            # the reports of the last 24 h
TIMEOUT_S = 30
CALL_RE = re.compile(r"[A-Z0-9]{1,4}(/?[A-Z0-9]{1,6}){1,3}")

_lock = threading.Lock()
_cache = {}                 # call -> {"fetched": t, "ok": t, "error": "", "rows": [...], "my_grid": ""}


def _fetch(call):
    q = urllib.parse.urlencode({"senderCallsign": call, "flowStartSeconds": -WINDOW_S, "rronly": 1, "noactive": 1})
    req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": "RADIMCOM"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return r.read()


def parse(xml_bytes, here=None):
    """The XML answer → rows merged per receiver and band, newest first."""
    root = ET.fromstring(xml_bytes)
    merged, my_grid = {}, ""
    for e in root.iter("receptionReport"):
        a = e.attrib
        rx = (a.get("receiverCallsign") or "").upper()
        if not rx:
            continue
        try:
            ts = int(a.get("flowStartSeconds") or 0)
            hz = int(a.get("frequency") or 0)
        except ValueError:
            continue
        snr = a.get("sNR")
        snr = int(snr) if snr not in (None, "") and re.fullmatch(r"-?\d+", snr) else None
        my_grid = my_grid or (a.get("senderLocator") or "")
        band = hamlog.band_of(hz / 1e6) if hz else ""
        key = (rx, band)
        m = merged.get(key)
        if m is None:
            m = merged[key] = {"call": rx, "grid": (a.get("receiverLocator") or "").upper(), "band": band, "mode": a.get("mode") or "",
                               "ts": ts, "hz": hz, "snr": snr, "best": snr, "n": 0,
                               "cty": a.get("receiverDXCC") or "", "region": a.get("receiverRegion") or ""}
        m["n"] += 1
        if ts > m["ts"]:
            m.update(ts=ts, hz=hz, snr=snr, mode=a.get("mode") or m["mode"])
        if snr is not None and (m["best"] is None or snr > m["best"]):
            m["best"] = snr
    if here is None and my_grid:
        here = hamlog._latlon(my_grid)
    rows = sorted(merged.values(), key=lambda r: -r["ts"])
    for r in rows:
        km, az = hamlog.km_az(r["grid"], here)
        r["km"], r["az"] = (round(km), round(az)) if km is not None else (None, None)
        p = hamlog._latlon(r["grid"])
        r["lat"], r["lon"] = (round(p[0], 4), round(p[1], 4)) if p else (None, None)
    return rows, my_grid.upper()


def heard(call):
    """The cached reports of the call, read again from PSK Reporter when older than FETCH_EVERY_S."""
    call = (call or "").strip().upper()
    if not CALL_RE.fullmatch(call):
        raise ValueError("no valid callsign (SETTINGS › GENERAL › SPOTS)")
    with _lock:
        c = _cache.setdefault(call, {"fetched": 0.0, "ok": 0.0, "error": "", "rows": [], "my_grid": ""})
        if time.time() - c["fetched"] >= FETCH_EVERY_S:
            c["fetched"] = time.time()          # also after a failure: no faster retries than PSK Reporter allows
            try:
                here, _ = hamlog._here()
                c["rows"], c["my_grid"] = parse(_fetch(call), here)
                c["ok"], c["error"] = time.time(), ""
            except Exception as e:      # noqa: BLE001 – network / server: the old rows stay
                c["error"] = str(e)[:200]
        return {"call": call, "rows": c["rows"], "my_grid": c["my_grid"], "fetched": c["fetched"], "ok": c["ok"],
                "error": c["error"], "next": c["fetched"] + FETCH_EVERY_S, "source": "PSK Reporter"}


def register(app):
    from flask import jsonify, request

    @app.route("/api/pskheard")
    def api_pskheard():
        """Who heard our signal (PSK Reporter reception reports of the last 24 h), cached 5 min for the station."""
        try:
            return jsonify(heard(request.args.get("call") or hamlog.my_call()))
        except ValueError as e:
            return jsonify({"error": str(e), "rows": []}), 400
