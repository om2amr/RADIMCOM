"""HAMLOG: one station log for every QSO (FT8 TX, typed-in SSB / CW / FM …, imported logs) and spots to a DX cluster.

The log is data\\hamlog.sqlite (one table "qso"), its settings data\\hamlog.json. Nothing runs in the background: the
work is done when the page asks (the HAMLOG tab, LOG key). Each question for the list first takes the new records of
the followed ADIF files (RADIMCOM's own FT8 log data\\logs\\ft8_qso.adi, and any other ADIF switched to FOLLOW), read
from where the last read stopped, at most every SYNC_EVERY_S.

Imports (IMPORT in the tab, or an ADIF file dropped there): logs found on this computer (Swisslog .mdb through the
Microsoft Access driver of Windows, N1MM Logger+ .s3db, WSJT-X / JTDX / JS8Call / fldigi ADIF) and any ADIF file.
A QSO already in the log (same call, band, mode, within DUP_S) is not added again, so an import can be repeated.

DX cluster spot: a short telnet session to a DX Spider / CC Cluster / AR-Cluster node: login with the callsign (and the
password when the node asks for one), "DX <kHz> <call> <comment>", "bye". Only on a click; the node's answer is shown.
A node that greets us with "Unknown Name" gets set/name, set/qth (QRZ.com) and set/qra (the station's locator) once.

    register(app)   adds /api/hamlog… to a Flask app (the launcher, and app.py for a receiver without it)
"""
import datetime
import glob
import json
import math
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time

import paths

DB_PATH = paths.data("hamlog.sqlite")
CFG_PATH = paths.data("hamlog.json")
OWN_FT8 = paths.data("logs", "ft8_qso.adi")
SYNC_EVERY_S = 5
DUP_S = 180                 # the same call, band and mode within this is the same QSO (other programs round the time)
PAGE_MAX = 1000

# the columns of the log (ADIF names where ADIF has one); "extra" keeps the other ADIF fields of an import as JSON
COLS = ("call", "qso_date", "time_on", "time_off", "freq", "band", "mode", "submode", "rst_sent", "rst_rcvd", "name",
        "qth", "gridsquare", "country", "dxcc", "cont", "cqz", "ituz", "iota", "distance", "ant_az", "tx_pwr",
        "comment", "notes", "qsl_sent", "qsl_rcvd", "lotw_qsl_sent", "lotw_qsl_rcvd", "eqsl_qsl_sent", "eqsl_qsl_rcvd",
        "station_callsign", "operator", "my_gridsquare", "sat_name", "prop_mode", "contest_id", "srx_string",
        "stx_string", "lotw_qslrdate", "eqsl_qslrdate", "qrz_qsl_rcvd", "state", "freq_rx", "band_rx", "sat_mode")
# a satellite QSO (ADIF): prop_mode SAT, sat_name as LoTW names it, freq / band = uplink, freq_rx / band_rx = downlink
# a confirmed QSO (IFNULL: NOT of it must be true for a QSO without any QSL field)
CONF_SQL = ("(IFNULL(lotw_qsl_rcvd,'')='Y' OR IFNULL(eqsl_qsl_rcvd,'')='Y' OR IFNULL(qsl_rcvd,'')='Y' "
            "OR IFNULL(qrz_qsl_rcvd,'')='Y')")
EDITABLE = set(COLS)
DEFAULTS = {"cluster_host": "dxc.ve7cc.net", "cluster_port": 23, "cluster_login": "", "cluster_password": "",
            "qrz_user": "", "qrz_password": "", "qrz_auto": True, "follow": [], "imported": {},
            "lotw_user": "", "lotw_password": "", "qrzlog_key": "", "eqsl_user": "", "eqsl_password": "", "qsl_last": {},
            "eqsl_auto": False, "eqsl_since": 0, "qsl_up": {}, "hamqso_port": "", "hamqso_auto": False, "hamqso_since": 0}
SECRETS = ("cluster_password", "qrz_password", "lotw_password", "qrzlog_key", "eqsl_password", "hamqso_port")
QRZ_URL = "https://xmldata.qrz.com/xml/current/"
QRZ_KEEP_S = 30 * 86400       # a callsign looked up again after this
QRZ_MISS_S = 86400            # "not found" remembered this long
QRZ_REFUSED_S = 1800          # a refused login is not sent again by the lookups for this long: QRZ.com blocks after a few
# band edges (MHz) for the band of a frequency
BANDS = (("2190m", .1357, .1378), ("630m", .472, .479), ("160m", 1.8, 2.0), ("80m", 3.5, 4.0), ("60m", 5.06, 5.45),
         ("40m", 7.0, 7.3), ("30m", 10.1, 10.15), ("20m", 14.0, 14.35), ("17m", 18.068, 18.168), ("15m", 21.0, 21.45),
         ("12m", 24.89, 24.99), ("10m", 28.0, 29.7), ("6m", 50.0, 54.0), ("4m", 70.0, 71.0), ("2m", 144.0, 148.0),
         ("1.25m", 222.0, 225.0), ("70cm", 420.0, 450.0), ("33cm", 902.0, 928.0), ("23cm", 1240.0, 1300.0),
         ("13cm", 2300.0, 2450.0), ("9cm", 3300.0, 3500.0), ("6cm", 5650.0, 5925.0), ("3cm", 10000.0, 10500.0))
# ADIF mode / submode of the modes typed in the tab (the rest is its own ADIF mode)
ADIF_MODE = {"FT4": ("MFSK", "FT4"), "LQ8": ("MFSK", "LQ8"), "JS8": ("MFSK", "JS8"), "Q65": ("MFSK", "Q65"), "PSK31": ("PSK", "PSK31"),
             "PSK63": ("PSK", "PSK63"), "USB": ("SSB", "USB"), "LSB": ("SSB", "LSB"),
             "FREEDV": ("DIGITALVOICE", "FREEDV")}

_lock = threading.RLock()
_synced = [0.0]


# ---------- helpers ----------

def band_of(mhz):
    try:
        f = float(mhz)
    except (TypeError, ValueError):
        return ""
    for name, lo, hi in BANDS:
        if lo <= f <= hi:
            return name
    return ""


def _latlon(grid):
    """Maidenhead (4, 6 or 8 characters) → (lat, lon) of the middle of the square, or None."""
    g = (grid or "").strip().upper()
    if not re.fullmatch(r"[A-R]{2}\d{2}([A-X]{2}(\d{2})?)?", g):
        return None
    lon, lat = (ord(g[0]) - 65) * 20 - 180, (ord(g[1]) - 65) * 10 - 90
    lon, lat, w, h = lon + int(g[2]) * 2, lat + int(g[3]), 2.0, 1.0
    if len(g) >= 6:
        w, h = w / 24, h / 24
        lon, lat = lon + (ord(g[4]) - 65) * w, lat + (ord(g[5]) - 65) * h
    if len(g) == 8:
        w, h = w / 10, h / 10
        lon, lat = lon + int(g[6]) * w, lat + int(g[7]) * h
    return lat + h / 2, lon + w / 2


def km_az(grid, here):
    """(km, azimuth °) from here (lat, lon) to the grid, or (None, None)."""
    p = _latlon(grid)
    if not p or not here:
        return None, None
    la1, lo1, la2, lo2 = map(math.radians, (here[0], here[1], p[0], p[1]))
    d = 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return round(6371.0 * d), round((math.degrees(math.atan2(y, x)) + 360) % 360)


def _here():
    try:
        import location
        q = location.load()
        return (q["lat"], q["lon"]), (q.get("locator") or "").upper()
    except Exception:       # noqa: BLE001 – no location set
        return None, ""


def my_call():
    try:
        import station
        return station.callsign()
    except Exception:       # noqa: BLE001
        return ""


def _ts(date, time_on):
    """'20261204', '1430' / '143027' (UTC) → epoch s, or None."""
    d, t = re.sub(r"\D", "", str(date or "")), re.sub(r"\D", "", str(time_on or ""))
    if len(d) != 8:
        return None
    t = (t + "000000")[:6] if len(t) >= 4 else "000000"
    try:
        return int(datetime.datetime.strptime(d + t, "%Y%m%d%H%M%S").replace(tzinfo=datetime.timezone.utc).timestamp())
    except ValueError:
        return None


def load_cfg():
    c = dict(DEFAULTS)
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            c.update(json.load(f))
    except (OSError, ValueError):
        pass
    return c


def save_cfg(c):
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CFG_PATH)


# ---------- the database ----------

def _db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS qso (id INTEGER PRIMARY KEY, ts INTEGER, "
              + ", ".join(f"{k} TEXT" for k in COLS) + ", extra TEXT, source TEXT, added INTEGER)")
    have = {r[1] for r in c.execute("PRAGMA table_info(qso)")}
    for k in COLS:
        if k not in have:                   # a column added in a later version
            c.execute(f"ALTER TABLE qso ADD COLUMN {k} TEXT")
    if "hamqso_sent" not in have:           # when the QSO went to HamQSO (hamqso.py); not an ADIF field, so not in COLS
        c.execute("ALTER TABLE qso ADD COLUMN hamqso_sent INTEGER")
    c.execute("CREATE INDEX IF NOT EXISTS qso_call ON qso(call)")
    c.execute("CREATE INDEX IF NOT EXISTS qso_ts ON qso(ts)")
    c.execute("CREATE TABLE IF NOT EXISTS callbook (call TEXT PRIMARY KEY, data TEXT, t INTEGER)")   # QRZ.com answers
    return c


def _clean(f, here=None, my_grid=""):
    """An ADIF-like dict → the row to store (upper-case calls, band from freq, distance / azimuth from the grid)."""
    r = {k: str(f[k]).strip() for k in COLS if f.get(k) not in (None, "")}
    for k in ("call", "gridsquare", "mode", "submode", "station_callsign", "operator", "my_gridsquare", "cont", "iota",
              "sat_name", "sat_mode", "prop_mode"):
        if k in r:
            r[k] = r[k].upper()
    for b, fq in (("band", "freq"), ("band_rx", "freq_rx")):
        if b in r:
            r[b] = r[b].lower()
        if r.get(fq) and not r.get(b):
            r[b] = band_of(r[fq])
    if r.get("sat_name") and not r.get("prop_mode"):
        r["prop_mode"] = "SAT"
    if r.get("mode") == "MFSK" and r.get("submode") in ("FT4", "JS8", "Q65", "LQ8"):
        r["mode"], r["submode"] = r["submode"], ""        # shown as FT4 / JS8 / Q65, written back as MFSK on export
    if r.get("mode") == "DATA" and r.get("submode") == "LQ8":   # LQ8 as LoTW and QRZ.com take it (2026-12)
        r["mode"], r["submode"] = "LQ8", ""
    if r.get("mode") == "DIGITALVOICE" and r.get("submode") == "FREEDV":
        r["mode"], r["submode"] = "FREEDV", ""
    if r.get("mode") == "SSB" and r.get("submode") in ("USB", "LSB"):
        r["submode"] = ""
    if r.get("gridsquare") and (not r.get("distance") or not r.get("ant_az")) and here:
        km, az = km_az(r["gridsquare"], here)
        if km is not None:
            r.setdefault("distance", str(km))
            r.setdefault("ant_az", str(az))
    if my_grid and not r.get("my_gridsquare"):
        r["my_gridsquare"] = my_grid
    return {k: v for k, v in r.items() if v != ""}


def _find_dup(c, r, ts):
    if not r.get("call") or ts is None:
        return None
    mode = r.get("mode", "")
    # an LQ8 QSO comes back from eQSL / POTA as MFSK without a submode
    also = {"LQ8": "MFSK", "MFSK": "LQ8"}.get(mode, mode) if not r.get("submode") else mode
    row = c.execute("SELECT id FROM qso WHERE call=? AND IFNULL(band,'')=? AND (IFNULL(mode,'')=? OR (mode=? AND IFNULL(submode,'')=''))"
                    " AND ABS(ts-?)<=? LIMIT 1", (r["call"], r.get("band", ""), mode, also, ts, DUP_S)).fetchone()
    return row["id"] if row else None


def add_many(records, source):
    """ADIF-like dicts → the log; returns (added, duplicates)."""
    here, grid = _here()
    me = my_call()
    added = dup = 0
    with _lock:
        c = _db()
        try:
            for f in records:
                r = _clean(f, here, grid)
                ts = _ts(r.get("qso_date"), r.get("time_on"))
                if not r.get("call") or ts is None:
                    continue
                old = _find_dup(c, r, ts)
                if old:
                    dup += 1
                    # the same QSO from another log: only its empty fields are filled (name, grid, QSL confirmations …)
                    keys = [k for k in r if k not in ("call", "qso_date", "time_on", "band", "mode")]
                    if keys:
                        sets = ", ".join(f"{k}=COALESCE(NULLIF({k}, ''), ?)" for k in keys)
                        c.execute(f"UPDATE qso SET {sets} WHERE id=?", [*[r[k] for k in keys], old])
                    continue
                if me and not r.get("station_callsign"):
                    r["station_callsign"] = me
                extra = {k: v for k, v in f.items() if k not in COLS and v not in (None, "") and not k.startswith("_")}
                keys = list(r)
                c.execute(f"INSERT INTO qso (ts, {', '.join(keys)}, extra, source, added) VALUES (?, {', '.join('?' * len(keys))}, ?, ?, ?)",
                          [ts, *[r[k] for k in keys], json.dumps(extra, ensure_ascii=False) if extra else None, source, int(time.time())])
                added += 1
            c.commit()
        finally:
            c.close()
    return added, dup


def save_qso(fields, qid=None):
    """A QSO typed in the tab: new (qid None) or edited. Returns the stored row."""
    here, grid = _here()
    r = _clean({k: v for k, v in fields.items() if k in EDITABLE}, here, grid)
    ts = _ts(r.get("qso_date"), r.get("time_on"))
    if not r.get("call") or not re.fullmatch(r"[A-Z0-9/]{3,15}", r["call"]):
        raise ValueError("enter a valid callsign")
    if ts is None:
        raise ValueError("enter the date and time (UTC)")
    with _lock:
        c = _db()
        try:
            if qid:
                keys = [k for k in COLS]
                c.execute(f"UPDATE qso SET ts=?, {', '.join(f'{k}=?' for k in keys)} WHERE id=?",
                          [ts, *[r.get(k) for k in keys], int(qid)])
            else:
                me = my_call()
                if me and not r.get("station_callsign"):
                    r["station_callsign"] = me
                keys = list(r)
                cur = c.execute(f"INSERT INTO qso (ts, {', '.join(keys)}, source, added) VALUES (?, {', '.join('?' * len(keys))}, 'manual', ?)",
                                [ts, *[r[k] for k in keys], int(time.time())])
                qid = cur.lastrowid
            c.commit()
            return dict(c.execute("SELECT * FROM qso WHERE id=?", (int(qid),)).fetchone())
        finally:
            c.close()


def delete_qso(qid):
    with _lock:
        c = _db()
        try:
            c.execute("DELETE FROM qso WHERE id=?", (int(qid),))
            c.commit()
        finally:
            c.close()


def _where(q="", band="", mode="", source="", qsl=""):
    w, a = [], []
    if qsl in ("y", "n"):
        w.append(CONF_SQL if qsl == "y" else f"NOT {CONF_SQL}")
    for t in (q or "").upper().split():
        w.append("(call LIKE ? OR UPPER(IFNULL(name,'')) LIKE ? OR UPPER(IFNULL(qth,'')) LIKE ? OR UPPER(IFNULL(comment,'')) LIKE ? "
                 "OR IFNULL(gridsquare,'') LIKE ? OR UPPER(IFNULL(country,'')) LIKE ? OR qso_date LIKE ?)")
        a += [f"%{t}%"] * 6 + [f"{re.sub(r'[^0-9]', '', t) or '#'}%"]
    if band:
        w.append("band=?")
        a.append(band.lower())
    if mode:
        w.append("mode=?")
        a.append(mode.upper())
    if source:
        w.append("source=?")
        a.append(source)
    return (" WHERE " + " AND ".join(w)) if w else "", a


def query(q="", band="", mode="", source="", offset=0, limit=200, qsl=""):
    sync()
    where, args = _where(q, band, mode, source, qsl)
    limit = max(1, min(PAGE_MAX, int(limit)))
    c = _db()
    try:
        total = c.execute("SELECT COUNT(*) FROM qso").fetchone()[0]
        n = c.execute(f"SELECT COUNT(*) FROM qso{where}", args).fetchone()[0]
        rows = [dict(r) for r in c.execute(f"SELECT * FROM qso{where} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                                           [*args, limit, max(0, int(offset))])]
        calls = _call_bands(c, {r["call"] for r in rows if r["call"]})
    finally:
        c.close()
    return {"rows": rows, "total": total, "found": n, "calls": calls}


def _base(call):
    return max(call.split("/"), key=len)


def _call_bands(c, calls):
    """{call: {band: QSOs}} over the whole log (not only the filtered part); OK1AA, OK1AA/P and EA8/OK1AA count as one station."""
    per = {_base(k): {} for k in calls}
    for call, band, n in c.execute("SELECT call, IFNULL(band,''), COUNT(*) FROM qso WHERE call IS NOT NULL GROUP BY call, band"):
        d = per.get(_base(call))
        if d is not None:
            d[band] = d.get(band, 0) + n
    return {k: per[_base(k)] for k in calls}


def call_info(call):
    """Earlier QSOs with a callsign (also /P, EA8/… variants of the same base call) and what is known about it."""
    call = (call or "").strip().upper()
    if len(call) < 3:
        return {"call": call, "qsos": []}
    base = _base(call)
    sync()                 # a QSO just made by FT8 TX counts too (at most every SYNC_EVERY_S)
    c = _db()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM qso WHERE call=? OR call LIKE ? OR call LIKE ? ORDER BY ts DESC LIMIT 500",
                                           (call, f"%/{base}", f"{base}/%"))]
    finally:
        c.close()
    rows = [r for r in rows if r["call"] == call or base in r["call"].split("/")]
    known = {}
    for k in ("name", "qth", "gridsquare", "iota", "cqz", "ituz", "cont"):
        v = next((r[k] for r in rows if r.get(k) and r["call"] == call), None) or next((r[k] for r in rows if r.get(k)), None)
        if v:
            known[k] = v
    return {"call": call, "qsos": rows[:50], "n": len(rows),
            "first": rows[-1]["ts"] if rows else None, "last": rows[0]["ts"] if rows else None,
            "bands": sorted({r["band"] for r in rows if r.get("band")}), "modes": sorted({r["mode"] for r in rows if r.get("mode")}),
            "slots": sorted({f"{r.get('band') or ''}|{r.get('mode') or ''}" for r in rows}), "known": known}


def stats():
    sync()
    day = int(datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    c = _db()
    try:
        one = lambda sql, *a: c.execute(sql, a).fetchone()[0]   # noqa: E731
        grp = lambda col: {r[0] or "?": r[1] for r in c.execute(f"SELECT {col}, COUNT(*) FROM qso GROUP BY {col} ORDER BY 2 DESC")}  # noqa: E731
        out = {"total": one("SELECT COUNT(*) FROM qso"), "calls": one("SELECT COUNT(DISTINCT call) FROM qso"),
               "today": one("SELECT COUNT(*) FROM qso WHERE ts>=?", day),
               "first": one("SELECT MIN(ts) FROM qso"), "last": one("SELECT MAX(ts) FROM qso"),
               "bands": grp("band"), "modes": grp("mode"), "sources": grp("source"),
               "km_max": one("SELECT MAX(CAST(distance AS INTEGER)) FROM qso"),
               "best": None}
        # "worked" below: the calls with their bands, modes and confirmation; the page counts countries (callcty.js)
        out["confirmed"] = one(f"SELECT COUNT(*) FROM qso WHERE {CONF_SQL}")
        out["worked"] = [[r[0], r[1] or "", r[2] or "", r[3]] for r in c.execute(
            f"SELECT call, band, mode, MAX({CONF_SQL}) FROM qso GROUP BY call, band, mode")]
        b = c.execute("SELECT call, distance, band, mode, gridsquare FROM qso WHERE distance IS NOT NULL ORDER BY CAST(distance AS INTEGER) DESC LIMIT 1").fetchone()
        if b:
            out["best"] = dict(b)
        out["days"] = [[r[0], r[1]] for r in c.execute(
            "SELECT qso_date, COUNT(*) FROM qso WHERE ts>=? GROUP BY qso_date ORDER BY qso_date", (day - 29 * 86400,))]
    finally:
        c.close()
    return out


def worked():
    """For the FT8 call roster: {"n", "rows": [[call, band, grid4, confirmed]]} – one row per call, band and grid."""
    sync(force=True)       # asked right after an FT8 QSO was logged: the new record must be in (one stat when nothing is new)
    c = _db()
    try:
        n = c.execute("SELECT COUNT(*) FROM qso").fetchone()[0]
        rows = [[r[0], r[1] or "", r[2] or "", r[3]] for r in c.execute(
            f"SELECT call, band, UPPER(SUBSTR(IFNULL(gridsquare,''),1,4)), MAX({CONF_SQL}) FROM qso GROUP BY 1, 2, 3")]
    finally:
        c.close()
    return {"n": n, "rows": rows}


def grids(q="", band="", mode="", source="", qsl=""):
    """For the map: {GRID4: [QSOs, confirmed QSOs, [calls…≤6]]} of the QSOs the filters show."""
    where, args = _where(q, band, mode, source, qsl)
    where = (where + " AND " if where else " WHERE ") + "LENGTH(gridsquare)>=4"
    c = _db()
    try:
        out = {}
        for g, call, conf in c.execute(f"SELECT UPPER(SUBSTR(gridsquare,1,4)), call, {CONF_SQL} FROM qso{where}", args):
            if not re.fullmatch(r"[A-R]{2}\d{2}", g):
                continue
            e = out.setdefault(g, [0, 0, []])
            e[0] += 1
            e[1] += 1 if conf else 0
            if call not in e[2] and len(e[2]) < 6:
                e[2].append(call)
    finally:
        c.close()
    here, grid = _here()
    return {"grids": out, "my_grid": grid, "here": here}


# ---------- QSL confirmations: LoTW, QRZ.com logbook, eQSL ----------

def _user_agent():
    """QRZ.com asks API clients for an identifiable ApplicationName/version user agent (QRZ Logbook API guide)."""
    import update_check
    return f"RADIMCOM/{update_check.own_version() or 'dev'}"


def _http(url, data=None, timeout=60):
    import urllib.request
    req = urllib.request.Request(url, data=data, headers={"User-Agent": _user_agent()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _fetch_lotw(cfg, since):
    import urllib.parse
    if not cfg.get("lotw_user") or not cfg.get("lotw_password"):
        raise ValueError("enter the LoTW login and password")
    q = urllib.parse.urlencode({"login": cfg["lotw_user"], "password": cfg["lotw_password"], "qso_query": 1, "qso_qsl": "yes",
                                "qso_qsldetail": "yes", "qso_mydetail": "yes", "qso_qslsince": since or "1900-01-01"})
    text = _http("https://lotw.arrl.org/lotwuser/lotwreport.adi?" + q, timeout=180)
    if "<eoh>" not in text.lower():
        raise ValueError("LoTW: " + ("wrong login or password" if re.search(r"password|incorrect", text, re.I) else "no ADIF in the answer"))
    recs = parse_adif(text)
    for r in recs:
        r["lotw_qsl_rcvd"] = "Y"
        if r.get("qslrdate"):
            r["lotw_qslrdate"] = r["qslrdate"]
        r.pop("qsl_rcvd", None)          # LoTW's QSL_RCVD means its own confirmation, not a paper card
    return recs


def _fetch_qrzlog(cfg, since):
    import html
    import urllib.error
    import urllib.parse
    if not cfg.get("qrzlog_key"):
        raise ValueError("enter the QRZ.com logbook API key (QRZ.com › My Logbook › Settings)")
    out, after = [], 0
    for _ in range(50):                 # pages of 250
        body = urllib.parse.urlencode({"KEY": cfg["qrzlog_key"], "ACTION": "FETCH",
                                       "OPTION": f"STATUS:CONFIRMED,MAX:250,AFTERLOGID:{after}"}).encode()
        try:
            text = _http("https://logbook.qrz.com/api", body)
        except urllib.error.HTTPError as e:       # 401 / 403 carry QRZ's REASON in the body (e.g. no subscription)
            text = e.read().decode("utf-8", "replace")
        ans = urllib.parse.parse_qs(text, keep_blank_values=True)
        if (ans.get("RESULT") or [""])[0] != "OK":
            reason = (ans.get("REASON") or ans.get("RESULT") or ["no answer"])[0]
            if re.search(r"no log|not found|count", reason, re.I) and out:
                break
            raise ValueError(f"QRZ.com logbook: {reason}")
        recs = parse_adif(html.unescape((ans.get("ADIF") or [""])[0]))
        if not recs:
            break
        for r in recs:
            r["qrz_qsl_rcvd"] = "Y"
        out += recs
        ids = [int(x) for x in re.findall(r"\d+", (ans.get("LOGIDS") or [""])[0])]
        if len(recs) < 250 or not ids:
            break
        after = max(ids)
    return out


def _fetch_eqsl(cfg, since):
    import urllib.parse
    if not cfg.get("eqsl_user") or not cfg.get("eqsl_password"):
        raise ValueError("enter the eQSL login and password")
    q = urllib.parse.urlencode({"UserName": cfg["eqsl_user"], "Password": cfg["eqsl_password"],
                                "RcvdSince": (since or "1900-01-01").replace("-", "")})
    page = _http("https://www.eqsl.cc/qslcard/DownloadInBox.cfm?" + q)
    m = re.search(r'href="\.\./(downloadedfiles/[^"]+\.adi)"', page, re.I)
    if not m:
        err = re.search(r"Error:[^<]*", page)
        if err and re.search(r"no records|nothing", err.group(0), re.I):
            return []
        raise ValueError("eQSL: " + (err.group(0) if err else "no ADIF link in the answer"))
    recs = parse_adif(_http("https://www.eqsl.cc/" + m.group(1)))
    for r in recs:
        r["eqsl_qsl_rcvd"] = "Y"
        r["eqsl_qslrdate"] = r.pop("qslrdate", None) or r.get("rcvd_date")
        r.pop("qsl_rcvd", None)
    return recs


QSL_SOURCES = {"lotw": ("LoTW", _fetch_lotw), "qrzlog": ("QRZ.com logbook", _fetch_qrzlog), "eqsl": ("eQSL", _fetch_eqsl)}


def apply_confirmations(recs, source):
    """Marks the QSOs of the log the confirmations belong to (same call, band, within 30 min; the mode is not compared:
    LoTW groups modes) and fills their empty fields; a confirmation without a QSO in the log is added as a QSO.
    Returns {"n", "matched", "added"}."""
    here, grid = _here()
    flag = {"LoTW": "lotw_qsl_rcvd", "eQSL": "eqsl_qsl_rcvd"}.get(source, "qrz_qsl_rcvd")
    matched, new = 0, []
    with _lock:
        c = _db()
        try:
            for f in recs:
                r = _clean(f, here, "")
                ts = _ts(r.get("qso_date"), r.get("time_on"))
                if not r.get("call") or ts is None:
                    continue
                row = c.execute("SELECT id FROM qso WHERE call=? AND IFNULL(band,'')=? AND ABS(ts-?)<=1800 ORDER BY ABS(ts-?) LIMIT 1",
                                (r["call"], r.get("band", ""), ts, ts)).fetchone()
                if not row:
                    new.append(f)
                    continue
                matched += 1
                keys = [k for k in r if k not in ("call", "qso_date", "time_on", "time_off", "band", "mode", "submode", "freq",
                                                  "station_callsign", "my_gridsquare", "operator", flag)]
                sets = ", ".join([f"{flag}='Y'"] + [f"{k}=COALESCE(NULLIF({k}, ''), ?)" for k in keys])
                c.execute(f"UPDATE qso SET {sets} WHERE id=?", [*[r[k] for k in keys], row["id"]])
            c.commit()
        finally:
            c.close()
    added, _ = add_many(new, source) if new else (0, 0)
    return {"n": len(recs), "matched": matched, "added": added}


# ---------- QSL upload: eQSL ----------
# eQSL.cc "ADIF Real-time Interface" (https://www.eqsl.cc/qslcard/ImportADIF.txt, revised 01 Mar 2026): one QSO per
# call as the URL parameter ADIFData (header with PROGRAMID, the record ending in <EOR>), EQSL_USER / EQSL_PSWD as
# extra URL parameters, over https. The answer page holds "Result: x out of y records added", per record warnings
# ("Warning: … Bad record: Duplicate", "Warning: … Bad Mode: …") and fatal "Error: …" lines (wrong login, system down).
EQSL_URL = "https://www.eQSL.cc/qslcard/ImportADIF.cfm"
EQSL_FIELDS = ("call", "qso_date", "time_on", "band", "freq", "mode", "submode", "rst_sent", "prop_mode", "sat_name",
               "gridsquare")
UPLOAD_EVERY_S = 60           # the uploader looks for new QSOs this often while AUTO UPLOAD is on
UPLOAD_MAX = 20               # QSOs per round (a backlog goes out over a few rounds)
INBOX_EVERY_S = 6 * 3600      # the eQSL inbox is downloaded this often while AUTO UPLOAD is on
_uploader = {"thread": None}


def _adif_record(row, fields):
    """One QSO of the log → one ADIF record of the given fields (the modes typed in as FT4 / USB … as ADIF mode + submode)."""
    f = {k: row.get(k) for k in fields if row.get(k) not in (None, "")}
    if f.get("mode") in ADIF_MODE:
        f["mode"], f["submode"] = ADIF_MODE[f["mode"]]
    return "".join(f"<{k}:{len(str(v))}>{v} " for k, v in f.items()) + "<eor>"


def eqsl_upload_one(cfg, row):
    """Uploads one QSO to eQSL.cc. Returns "added", "dup" or "bad: <warning>"; raises ValueError on a fatal error
    (login, system down: the QSO stays queued)."""
    import urllib.error
    import urllib.parse
    if not cfg.get("eqsl_user") or not cfg.get("eqsl_password"):
        raise ValueError("enter the eQSL login and password")
    fields = EQSL_FIELDS
    if row.get("mode") == "LQ8":                   # not in eQSL's list yet: MFSK without a submode (lq8.org, 2026-12)
        # what it really was goes on the card as its message (COMMENT is not printed by eQSL)
        row = dict(row, mode="MFSK", qslmsg="LQ8 digital mode - https://lq8.org")
        fields = [k for k in EQSL_FIELDS if k != "submode"] + ["qslmsg"]
    adif = f"<adif_ver:5>3.1.4 <programid:8>RADIMCOM <eoh> {_adif_record(row, fields)}"
    q = urllib.parse.urlencode({"ADIFData": adif, "EQSL_USER": cfg["eqsl_user"], "EQSL_PSWD": cfg["eqsl_password"]})
    try:
        page = _http(f"{EQSL_URL}?{q}", timeout=60)
    except urllib.error.HTTPError as e:            # 500 / 503: maintenance, try again later
        raise ValueError(f"eQSL: HTTP {e.code}, try again later") from None
    text = re.sub(r"<[^>]+>", "\n", page)
    err = re.search(r"Error:[^\n]*", text)
    if err:
        raise ValueError("eQSL: " + err.group(0).strip())
    m = re.search(r"Result:\s*(\d+)\s+out of\s+(\d+)\s+records added", text)
    if m and int(m.group(1)) >= 1:
        return "added"
    if re.search(r"Bad record:\s*Duplicate", text, re.I):
        return "dup"
    warn = re.search(r"Warning:[^\n]*", text)
    if warn:
        return "bad: " + warn.group(0).strip()
    raise ValueError("eQSL: no result in the answer")


def eqsl_pending(cfg, limit=UPLOAD_MAX):
    """The QSOs not sent to eQSL yet: those logged since AUTO UPLOAD was switched on (and made within a day before it;
    an older log, or an old log imported later, is not sent), and any QSO with an eQSL received (E, from DOWNLOAD):
    sending it confirms that eQSL."""
    since = int(cfg.get("eqsl_since") or 0)
    c = _db()
    try:
        return [dict(r) for r in c.execute(
            "SELECT * FROM qso WHERE ((added>=? AND ts>=?) OR IFNULL(eqsl_qsl_rcvd,'')='Y') "
            "AND IFNULL(eqsl_qsl_sent,'') NOT IN ('Y','I') ORDER BY ts LIMIT ?",
            (since, since - 86400, limit))]
    finally:
        c.close()


def eqsl_upload_round():
    """Uploads the pending QSOs; marks them eqsl_qsl_sent Y (added or already there) or I (refused, not retried)
    and keeps the result in qsl_up.eqsl. Stops at the first fatal error (the rest stays queued)."""
    cfg = load_cfg()
    if not cfg.get("eqsl_auto"):
        return None
    sync(force=True)                                 # the FT8 QSOs of the own log, even with the tab closed
    last = ((cfg.get("qsl_last") or {}).get("eqsl") or {}).get("at") or 0
    if time.time() - last > INBOX_EVERY_S:           # the new eQSLs received (E): confirmed by the uploads below
        try:
            qsl_download("eqsl")
        except (ValueError, OSError) as e:
            print(f"hamlog: eQSL inbox: {e}", flush=True)
        cfg = load_cfg()
    rows = eqsl_pending(cfg)
    res = dict((cfg.get("qsl_up") or {}).get("eqsl") or {})
    res.pop("error", None)
    for r in rows:
        try:
            out = eqsl_upload_one(cfg, r)
        except (ValueError, OSError) as e:
            res["error"] = str(e)
            break
        flag = "I" if out.startswith("bad") else "Y"
        with _lock:
            c = _db()
            try:
                c.execute("UPDATE qso SET eqsl_qsl_sent=? WHERE id=?", (flag, r["id"]))
                c.commit()
            finally:
                c.close()
        key = "bad" if flag == "I" else out
        res[key] = res.get(key, 0) + 1
        res["last"] = f"{r['call']} {r.get('band', '')} {r.get('mode', '')}" + (f" – {out[5:]}" if flag == "I" else "")
        res["at"] = int(time.time())
        time.sleep(1)                                # one QSO a second: no burst at the service
    res["queued"] = len(eqsl_pending(cfg, 1000))
    with _lock:
        c = load_cfg()
        c.setdefault("qsl_up", {})["eqsl"] = res
        save_cfg(c)
    return res


def _one_process_lock():
    """An open lock file when this process is the only uploader of the station (the launcher and every receiver
    register HAMLOG), else None."""
    f = open(paths.data("hamlog_upload.lock"), "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def _upload_loop():
    lock = None
    try:
        lock = _one_process_lock()
        import hamqso
        while lock and _auto_on():
            for name, send in (("eQSL", eqsl_upload_round), ("HamQSO", hamqso.upload_round)):
                try:
                    send()
                except Exception as e:      # noqa: BLE001 – keep the uploader alive (database busy, bad answer …)
                    print(f"hamlog: {name} upload: {e}", flush=True)
            time.sleep(UPLOAD_EVERY_S)
    finally:
        if lock:
            lock.close()                # closing the file releases the lock
        _uploader["thread"] = None


def _auto_on():
    c = load_cfg()
    return bool(c.get("eqsl_auto") or c.get("hamqso_auto"))


def ensure_uploader():
    """Starts the uploader thread while an AUTO UPLOAD (eQSL, HamQSO) is on (it ends by itself when it is switched off)."""
    with _lock:
        t = _uploader["thread"]
        if _auto_on() and not (t and t.is_alive()):
            _uploader["thread"] = threading.Thread(target=_upload_loop, name="hamlog-upload", daemon=True)
            _uploader["thread"].start()


def qsl_download(which):
    """Downloads the confirmations of one service (only the new ones since the last download) into the log."""
    if which not in QSL_SOURCES:
        raise ValueError("unknown service")
    name, fetch = QSL_SOURCES[which]
    cfg = load_cfg()
    last = cfg.get("qsl_last", {}).get(which) or {}
    started = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    recs = fetch(cfg, last.get("since"))
    res = apply_confirmations(recs, name)
    with _lock:
        c = load_cfg()
        c.setdefault("qsl_last", {})[which] = {"since": started, "at": int(time.time()), **res}
        save_cfg(c)
    return {"service": name, **res}


# ---------- ADIF ----------

_TAG = re.compile(r"<([A-Za-z0-9_]+)(?::(\d+))?(?::[A-Za-z])?>")


def parse_adif(text):
    """ADIF text → list of {field (lower case): value}. Header (up to <EOH>) skipped."""
    m = re.search(r"<eoh>", text, re.I)
    pos = m.end() if m else 0
    out, rec = [], {}
    while True:
        t = _TAG.search(text, pos)
        if not t:
            break
        name = t.group(1).lower()
        if name == "eor":
            if rec:
                out.append(rec)
            rec, pos = {}, t.end()
            continue
        if name == "eoh":
            rec, pos = {}, t.end()
            continue
        n = int(t.group(2) or 0)
        rec[name] = text[t.end():t.end() + n]
        pos = t.end() + n
    return out


def to_adif(rows):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d %H%M%S")
    out = [f"RADIMCOM HAMLOG export {now} UTC\n<adif_ver:5>3.1.4 <programid:8>RADIMCOM <eoh>\n"]
    for r in rows:
        f = {k: r.get(k) for k in COLS if r.get(k) not in (None, "")}
        try:
            f.update({k: v for k, v in json.loads(r.get("extra") or "{}").items() if k not in f})
        except ValueError:
            pass
        mode = f.get("mode", "")
        if mode in ADIF_MODE:
            f["mode"], f["submode"] = ADIF_MODE[mode]
        out.append("".join(f"<{k}:{len(str(v))}>{v} " for k, v in f.items()) + "<eor>\n")
    return "".join(out)


def export(q="", band="", mode="", source="", qsl=""):
    where, args = _where(q, band, mode, source, qsl)
    c = _db()
    try:
        rows = [dict(r) for r in c.execute(f"SELECT * FROM qso{where} ORDER BY ts", args)]
    finally:
        c.close()
    return to_adif(rows), len(rows)


def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8", "cp1250", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def sync(force=False):
    """The new records of the followed ADIF files (own FT8 log always), from where the last read stopped."""
    now = time.monotonic()
    if not force and now - _synced[0] < SYNC_EVERY_S:
        return 0
    _synced[0] = now
    cfg = load_cfg()
    offs = cfg.setdefault("offsets", {})
    files = [(OWN_FT8, "RADIMCOM FT8")] + [(p, os.path.basename(p)) for p in cfg.get("follow", []) if p != OWN_FT8]
    added, changed = 0, False
    for path, src in files:
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        start = offs.get(path, 0)
        if size == start:
            continue
        if size < start:
            start = 0                    # a new / shortened file: read it again (duplicates are skipped)
        with open(path, "rb") as f:
            f.seek(start)
            chunk = f.read()
        cut = chunk.lower().rfind(b"<eor>")
        if cut < 0:
            continue                     # no whole record yet
        body = chunk[:cut + 5].decode("utf-8", "replace")
        if start and "<eoh>" not in body.lower():
            body = "<eoh>" + body
        a, _ = add_many(parse_adif(body), src)
        added += a
        if a and load_cfg().get("qrz_auto", True):
            # the names of the new QSOs from QRZ.com, beside the request (a few HTTPS questions)
            threading.Thread(target=fill_names, args=(src, 20), name="hamlog-names", daemon=True).start()
        offs[path] = start + cut + 5
        changed = True
    if changed:
        with _lock:
            c2 = load_cfg()
            c2["offsets"] = offs
            save_cfg(c2)
    return added


# ---------- logs of other programs on this computer ----------

def _home(*p):
    return os.path.join(os.path.expanduser("~"), *p)


def find_sources():
    """Logs found on this computer: [{id, kind, name, path, n (QSOs, when cheap to count)}]."""
    env = os.environ
    local, roaming = env.get("LOCALAPPDATA", _home("AppData", "Local")), env.get("APPDATA", _home("AppData", "Roaming"))
    out, seen = [], set()

    def add(kind, name, path, n=None):
        p = os.path.normcase(os.path.abspath(path))
        if p in seen or not os.path.isfile(path):
            return
        seen.add(p)
        if n is None and kind == "adif":
            try:
                n = _read_text(path).lower().count("<eor>")
            except OSError:
                n = None
        out.append({"id": path, "kind": kind, "name": name, "path": path, "n": n,
                    "mtime": int(os.path.getmtime(path)), "follow": path in load_cfg().get("follow", []) or path == OWN_FT8})

    add("adif", "RADIMCOM FT8", OWN_FT8)
    for d in glob.glob(os.path.join(local, "WSJT-X*")):
        b = os.path.basename(d)
        add("adif", "WSJT-X" if b == "WSJT-X" else f"WSJT-X ({b[7:] or b})", os.path.join(d, "wsjtx_log.adi"))
    for d in glob.glob(os.path.join(local, "JTDX*")):
        b = os.path.basename(d)
        add("adif", "JTDX" if b == "JTDX" else f"JTDX ({b[5:] or b})", os.path.join(d, "wsjtx_log.adi"))
    add("adif", "JS8Call", os.path.join(local, "JS8Call", "js8call_log.adi"))
    add("adif", "fldigi", _home("fldigi.files", "logs", "logbook.adi"))
    for p in glob.glob(os.path.join("C:\\", "MSHV*", "LOG", "*.adi")) + glob.glob(os.path.join(env.get("ProgramFiles(x86)", ""), "MSHV*", "LOG", "*.adi")):
        add("adif", "MSHV", p)
    for p in glob.glob(os.path.join(roaming, "GridTracker*", "Backup Logs", "*.adi*")):
        add("adif", "GridTracker (backup log)", p)
    for p in glob.glob(os.path.join(roaming, "GridTracker*", "Ginternal", "*.adi*")):
        add("adif", f"GridTracker ({os.path.splitext(os.path.basename(p))[0].upper()} download)", p)
    for p in glob.glob(os.path.join(roaming, "Log4OM2", "**", "*.adi"), recursive=True)[:5]:
        add("adif", "Log4OM (ADIF)", p)
    for p in ["C:\\Swisslog\\DB\\Swlog_v5.mdb", *glob.glob(os.path.join(env.get("ProgramFiles(x86)", ""), "Swisslog*", "DB", "Swlog*.mdb"))]:
        add("swisslog", "Swisslog", p)
    for p in glob.glob(_home("Documents", "N1MM Logger+", "Databases", "*.s3db")):
        b = os.path.basename(p).lower()
        if "admin" in b or "packet" in b:
            continue
        try:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
            n = c.execute("SELECT COUNT(*) FROM DXLOG").fetchone()[0]
            c.close()
        except sqlite3.Error:
            continue
        add("n1mm", f"N1MM Logger+ ({os.path.basename(p)})", p, n)
    imp = load_cfg().get("imported", {})
    for s in out:
        s["imported"] = imp.get(s["path"])
    return out


_SWL_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$cn = New-Object System.Data.OleDb.OleDbConnection("Provider=Microsoft.ACE.OLEDB.12.0;Data Source=$env:SWL_MDB;Mode=Read")
$cn.Open()
$c = $cn.CreateCommand()
$c.CommandText = "SELECT L.*, B.BAND, M.MODE, P.P_QTH, P.P_QTHLOCATOR, P.P_DXCC, P.P_CONTINENT, P.P_WAZ, P.P_ITU, P.P_IOTA, C.C_OP_NAME FROM (((LOGBOOK L LEFT JOIN BANDS B ON L.L_BANDID=B.BANDID) LEFT JOIN MODES M ON L.L_MODEID=M.MODEID) LEFT JOIN PQTH P ON L.L_QTHID=P.P_QTHID) LEFT JOIN CALLBOOK C ON L.L_CALLID=C.C_CALLID"
$da = New-Object System.Data.OleDb.OleDbDataAdapter $c
$dt = New-Object System.Data.DataTable
[void]$da.Fill($dt)
$cn.Close()
$out = foreach ($r in $dt.Rows) {
  $h = @{}
  foreach ($col in $dt.Columns) {
    $v = $r[$col.ColumnName]
    if ($v -is [DBNull] -or "$v" -eq '') { continue }
    if ($v -is [datetime]) { $v = $v.ToString('yyyyMMdd HHmmss') } else { $v = "$v" }
    $h[$col.ColumnName] = $v
  }
  $h
}
ConvertTo-Json -InputObject @($out) -Compress -Depth 2
"""


def _swisslog(path):
    """Swisslog for Windows (.mdb) through the Microsoft Access (ACE) driver, read by PowerShell (no Python module needed)."""
    import base64
    env = dict(os.environ, SWL_MDB=path)
    script = base64.b64encode(_SWL_PS.encode("utf-16-le")).decode()      # -Command - would run it line by line
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", script], capture_output=True,
                       text=True, encoding="utf-8", env=env, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0:
        msg = (p.stderr or p.stdout).strip().splitlines()
        raise RuntimeError("Swisslog: " + (msg[0] if msg else "PowerShell failed")
                           + " (needs the Microsoft Access Database Engine, 64-bit)")
    rows = json.loads(p.stdout or "[]")
    out = []
    for r in rows:
        d, t = (r.get("L_DATE") or " ").split(" ")[0], (r.get("L_TIME") or "  ").split(" ")[-1]
        toff = (r.get("L_DURATION") or "  ").split(" ")[-1]
        khz = r.get("L_QRG")
        f = {"call": r.get("L_CALL"), "qso_date": d, "time_on": t, "time_off": toff if toff.strip() else None,
             "freq": f"{float(khz) / 1000:.6f}" if khz else None, "band": r.get("BAND"), "mode": r.get("MODE"),
             "rst_sent": r.get("L_RSTSSTR") or r.get("L_RSTS"), "rst_rcvd": r.get("L_RSTRSTR") or r.get("L_RSTR"),
             "name": r.get("C_OP_NAME"), "qth": r.get("P_QTH"), "gridsquare": r.get("P_QTHLOCATOR"),
             "cont": r.get("P_CONTINENT"), "cqz": r.get("P_WAZ"), "ituz": r.get("P_ITU"), "iota": r.get("P_IOTA"),
             "distance": r.get("L_DISTANZ"), "comment": r.get("L_NOTE"), "operator": r.get("L_OPERATOR"),
             "sat_name": r.get("L_SAT_NAME"), "qsl_sent": "Y" if r.get("L_QSL_SEND") not in (None, "0") else None,
             "qsl_rcvd": "Y" if r.get("L_QSL_RECEIVED") not in (None, "0") else None,
             "lotw_qsl_sent": "Y" if r.get("L_LOTW_SENT") not in (None, "0") else None,
             "lotw_qsl_rcvd": "Y" if r.get("L_LOTW_RECEIVED") not in (None, "0") else None,
             "eqsl_qsl_sent": "Y" if r.get("L_eQSL_SENT") not in (None, "0") else None,
             "eqsl_qsl_rcvd": "Y" if r.get("L_eQSL_RECEIVED") not in (None, "0") else None}
        try:
            if r.get("L_AZIMUTH"):
                f["ant_az"] = str(round(float(r["L_AZIMUTH"])))
        except ValueError:
            pass
        out.append(f)
    return out


def _n1mm(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM DXLOG")]
    finally:
        c.close()
    out = []
    for r in rows:
        ts = str(r.get("TS") or "")
        fr = r.get("Freq")
        mhz = (float(fr) / 1000 if float(fr) > 1000 else float(fr)) if fr else None
        out.append({"call": r.get("Call"), "qso_date": ts[:10], "time_on": ts[11:19], "freq": f"{mhz:.6f}" if mhz else None,
                    "mode": r.get("Mode"), "rst_sent": r.get("SNT"), "rst_rcvd": r.get("RCV"), "name": r.get("Name"),
                    "qth": r.get("QTH"), "gridsquare": r.get("GridSquare"), "comment": r.get("Comment"),
                    "tx_pwr": r.get("Power"), "operator": r.get("Operator"), "cont": r.get("Continent"),
                    "contest_id": r.get("ContestName") if r.get("ContestName") not in (None, "DXLOG") else None,
                    "srx_string": r.get("Exchange1") or None, "stx_string": r.get("SentNr") or None})
    return out


def import_source(path):
    """Imports one log found by find_sources() (by its path). Returns {added, dup, n}."""
    src = next((s for s in find_sources() if s["path"] == path), None)
    if not src:
        raise ValueError("log not found")
    if src["kind"] == "swisslog":
        recs = _swisslog(path)
    elif src["kind"] == "n1mm":
        recs = _n1mm(path)
    else:
        recs = parse_adif(_read_text(path))
    added, dup = add_many(recs, src["name"])
    with _lock:
        c = load_cfg()
        c.setdefault("imported", {})[path] = {"at": int(time.time()), "added": added, "dup": dup}
        save_cfg(c)
    return {"added": added, "dup": dup, "n": len(recs), "name": src["name"]}


def set_follow(path, on):
    with _lock:
        c = load_cfg()
        f = [p for p in c.get("follow", []) if p != path]
        if on and path != OWN_FT8:
            f.append(path)
        c["follow"] = f
        save_cfg(c)


# ---------- QRZ.com callsign lookup (XML data) ----------
# Without the XML Logbook Data subscription QRZ.com answers only the name, town and country; with it also the grid,
# zones, QSL manager, photo. One HTTPS request per new callsign; the answers are kept in the table "callbook".

_qrz = {"key": "", "sub": "", "error": "", "wait": 0.0}      # wait: no login before this (monotonic), after a refused one
QRZ_FIELDS = ("call", "fname", "name", "nickname", "addr1", "addr2", "state", "zip", "country", "land", "grid", "lat", "lon",
              "cqzone", "ituzone", "iota", "dxcc", "qslmgr", "email", "url", "image", "class", "born", "lotw", "eqsl", "mqsl",
              "aliases", "xref")


def _qrz_get(params):
    import urllib.parse
    import urllib.request
    import xml.etree.ElementTree as ET
    url = QRZ_URL + "?" + ";".join(f"{k}={urllib.parse.quote(str(v), safe='')}" for k, v in params.items())
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": _user_agent()}), timeout=10) as r:
        raw = r.read()
    # QRZ.com declares one encoding and now and then sends another (Günter came as G�nter): decoded here, not by the parser
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
    strip = lambda t: t.split("}")[-1].lower()   # noqa: E731 – drop the XML namespace
    out = {"session": {}, "callsign": {}}
    for part in root:
        name = strip(part.tag)
        if name in out:
            out[name] = {strip(e.tag): (e.text or "").strip() for e in part}
    return out


def _qrz_login(cfg):
    if not cfg.get("qrz_user") or not cfg.get("qrz_password"):
        raise ValueError("enter the QRZ.com login and password (HAMLOG › QRZ)")
    if time.monotonic() < _qrz["wait"]:
        raise ValueError(f"QRZ.com: {_qrz['error']} (not tried again: check the login, then TEST LOGIN, HAMLOG › QRZ)")
    s = _qrz_get({"username": cfg["qrz_user"], "password": cfg["qrz_password"], "agent": "RADIMCOM"})["session"]
    if not s.get("key"):
        _qrz.update(key="", error=s.get("error") or "no session", wait=time.monotonic() + QRZ_REFUSED_S)
        raise ValueError(f"QRZ.com: {_qrz['error']}")
    _qrz.update(key=s["key"], sub=s.get("subexp", ""), error="", wait=0.0)
    return s


def qrz_test():
    _qrz.update(key="", wait=0.0)
    s = _qrz_login(load_cfg())
    return {"ok": True, "sub": s.get("subexp", ""), "count": s.get("count", ""), "message": s.get("message", "")}


def qrz_lookup(call, force=False):
    """{"call", "data": {QRZ fields} or None, "cached": bool, "sub"}; data None = not on QRZ.com."""
    call = (call or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9/]{3,15}", call):
        raise ValueError("not a callsign")
    now = int(time.time())
    c = _db()
    try:
        row = c.execute("SELECT data, t FROM callbook WHERE call=?", (call,)).fetchone()
    finally:
        c.close()
    if row and not force:
        data = json.loads(row["data"]) if row["data"] else None
        if now - row["t"] < (QRZ_KEEP_S if data else QRZ_MISS_S):
            return {"call": call, "data": data, "cached": True, "sub": _qrz["sub"]}
    cfg = load_cfg()
    with _lock:
        if not _qrz["key"]:
            _qrz_login(cfg)
        r = _qrz_get({"s": _qrz["key"], "callsign": call})
        err = r["session"].get("error", "")
        if not r["session"].get("key") or re.search(r"session|invalid key", err, re.I):   # the session ran out
            _qrz_login(cfg)
            r = _qrz_get({"s": _qrz["key"], "callsign": call})
            err = r["session"].get("error", "")
        _qrz["sub"] = r["session"].get("subexp", _qrz["sub"])
    if err and not re.search(r"not found", err, re.I):
        raise ValueError(f"QRZ.com: {err}")
    data = {k: v for k, v in r["callsign"].items() if k in QRZ_FIELDS and v} or None
    c = _db()
    try:
        c.execute("INSERT OR REPLACE INTO callbook (call, data, t) VALUES (?, ?, ?)",
                  (call, json.dumps(data, ensure_ascii=False) if data else None, now))
        c.commit()
    finally:
        c.close()
    return {"call": call, "data": data, "cached": False, "sub": _qrz["sub"]}


def _title(s):
    """QRZ.com capitals → 'John'; SP-YOTA, OM0ABC, II stay."""
    return "".join(w[:1].upper() + w[1:].lower() if re.fullmatch(r"[^\W\d_']{2,}", w) and w not in ("II", "III", "IV") else w
                   for w in re.split(r"(\s+)", s or ""))


def qrz_name_qth(d):
    """(NAME, QTH) for the log from a QRZ.com answer: the first name as hams use it, a club with its whole name."""
    if not d:
        return "", ""
    first = ((d.get("nickname") or d.get("fname") or "").split() or [""])[0]
    club = re.fullmatch(r"(?i)club|klub|radio|radioclub|radioklub|rk|arc|ars", first or "-")
    name = _title(" ".join(x for x in (d.get("fname"), d.get("name")) if x) if club else first)
    return name, qrz_town(d)


def qrz_town(d):
    """The town of a QRZ.com answer without post codes, P.O. boxes and stray commas ('46284 Dorsten' → 'Dorsten')."""
    town = re.sub(r"(?i)\bP\.?\s*O\.?\s*Box\s*\S+", "", (d or {}).get("addr2") or "")
    town = " ".join(w for w in re.split(r"[\s,]+", town) if w and not re.fullmatch(r"(?i)([A-Z]{1,2}-?)?\d[\d-]{2,}", w))
    town = town.strip(" ,.;-")
    return _title(town) if town and town.lower() != ((d or {}).get("country") or "").lower() else ""


def fill_names(source=None, limit=200):
    """QSOs without a name (of one source, or all) get NAME / QTH (and GRID with a subscription) from QRZ.com, only into
    empty fields. Returns {"asked", "filled"}."""
    cfg = load_cfg()
    if not cfg.get("qrz_user") or not cfg.get("qrz_password"):
        return {"asked": 0, "filled": 0}
    c = _db()
    try:
        w = "(name IS NULL OR name='')" + (" AND source=?" if source else "")
        calls = [r[0] for r in c.execute(f"SELECT DISTINCT call FROM qso WHERE {w} LIMIT ?", ([source] if source else []) + [limit])]
    finally:
        c.close()
    filled = 0
    for call in calls:
        try:
            d = qrz_lookup(call)["data"]
        except (ValueError, OSError):
            continue
        name, qth = qrz_name_qth(d)
        grid = (d or {}).get("grid", "")
        if not (name or qth or grid):
            continue
        with _lock:
            c = _db()
            try:
                cur = c.execute("UPDATE qso SET name=COALESCE(NULLIF(name,''), ?), qth=COALESCE(NULLIF(qth,''), ?), "
                                "gridsquare=COALESCE(NULLIF(gridsquare,''), ?) WHERE call=? AND (name IS NULL OR name='')"
                                + (" AND source=?" if source else ""),
                                [name or None, qth or None, grid or None, call] + ([source] if source else []))
                filled += cur.rowcount
                c.commit()
            finally:
                c.close()
    return {"asked": len(calls), "filled": filled}


# ---------- DX cluster spot (telnet) ----------

def _read_until(s, pats, wait):
    """Reads until one of the regexes matches the text so far or wait seconds pass; returns the text."""
    end, buf = time.monotonic() + wait, b""
    while time.monotonic() < end:
        s.settimeout(max(.05, end - time.monotonic()))
        try:
            d = s.recv(4096)
        except socket.timeout:
            break
        if not d:
            break
        buf += d
        txt = buf.decode("latin-1")
        if any(re.search(p, txt, re.I) for p in pats):
            time.sleep(.2)       # the rest of the prompt line
            try:
                s.settimeout(.3)
                buf += s.recv(4096)
            except (socket.timeout, OSError):
                pass
            break
    return buf.decode("latin-1")


def _cluster_profile(login):
    """set/name, set/qth, set/qra for a node that does not know us: the name and town from QRZ.com (when its login is
    set), the locator of the station; plain ASCII (Trenčín → Trencin), empty values left out."""
    import unicodedata
    name = qth = ""
    try:
        name, qth = qrz_name_qth(qrz_lookup(login.split("/")[0])["data"])
    except Exception:       # noqa: BLE001 – no QRZ.com login, or not there: only the locator
        pass
    ascii_ = lambda t: unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().strip()[:30]  # noqa: E731
    loc = _here()[1]
    return [c for c, v in ((f"set/name {ascii_(name)}", ascii_(name)), (f"set/qth {ascii_(qth)}", ascii_(qth)),
                           (f"set/qra {loc}", re.fullmatch(r"[A-R]{2}\d\d([A-X]{2})?", loc))) if v]


def post_spot(khz, call, comment="", test=False):
    """Logs in to the DX cluster node of the settings and sends one spot (test: only logs in and out).
    Returns {"ok", "text"} with the node's answer (the end of the session)."""
    cfg = load_cfg()
    host, port = (cfg.get("cluster_host") or "").strip(), int(cfg.get("cluster_port") or 23)
    login = (cfg.get("cluster_login") or my_call()).strip().upper()
    if not host:
        raise ValueError("enter the DX cluster node (host)")
    if not login:
        raise ValueError("enter the login callsign (or your callsign in SETTINGS › STATION)")
    call = (call or "").strip().upper()
    if not test:
        if not re.fullmatch(r"[A-Z0-9/]{3,15}", call):
            raise ValueError("enter the DX callsign")
        if not 100 <= float(khz) <= 300e6:
            raise ValueError("enter the frequency in kHz")
    comment = re.sub(r"[\r\n]", " ", comment or "")[:30]
    log = []
    with socket.create_connection((host, port), timeout=10) as s:
        log.append(_read_until(s, [r"login\s*:", r"call\s*:", r"callsign", r"enter your"], 10))
        s.sendall((login + "\r\n").encode())
        t = _read_until(s, [r"password\s*:", r">\s*$", r"dxspider", r"de \S+ .*>", r"welcome", r"hello"], 10)
        log.append(t)
        if re.search(r"password\s*:", t, re.I):
            if not cfg.get("cluster_password"):
                raise ValueError("the node asks for a password: enter it in the spot settings")
            s.sendall((cfg["cluster_password"] + "\r\n").encode())
            log.append(_read_until(s, [r">\s*$", r"welcome"], 8))
        log.append(_read_until(s, [r">\s*$"], 3))      # the rest of the welcome text
        if re.search(r"unknown name|enter your name|set/name", "".join(log), re.I):
            # the node does not know us yet: tell it once (it keeps it) the name, QTH and locator
            for cmd in _cluster_profile(login):
                s.sendall((cmd + "\r\n").encode("latin-1"))
                log.append(cmd + "\n" + _read_until(s, [r">\s*$"], 3))
        answer = ""
        if not test:
            cmd = f"DX {float(khz):.1f} {call} {comment}".strip()
            s.sendall((cmd + "\r\n").encode())
            answer = _read_until(s, [rf"DX de {re.escape(login)}\b.*{re.escape(call)}", r"error", r"not allowed", r"invalid", r"sorry"], 8)
            log.append(cmd + "\n" + answer)          # what was sent, so the answer can be read with it
        s.sendall(b"bye\r\n")
        log.append(_read_until(s, [r"73", r"bye"], 2))
    clean = lambda t: re.sub(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t).replace("\r", "")  # noqa: E731
    text = clean("".join(log))
    if test:
        ok = bool(re.search(r">\s*$|welcome|hello|de \S+", text, re.I))
    else:
        # the node echoes the spot back ("DX de OM0ABC: 14025.0 DL1ABC …"); an error word in its answer = refused
        ok = bool(re.search(rf"DX de {re.escape(login)}\b.*{re.escape(call)}", clean(answer), re.I)) \
            and not re.search(r"error|not allowed|invalid|sorry", clean(answer), re.I)
    tail = "\n".join([ln for ln in text.splitlines() if ln.strip()][-12:])
    if not test and not ok and not re.search(r"error|not allowed|invalid|sorry", clean(answer), re.I):
        # only a prompt back: the node dropped it without a word, as nodes do with a dupe (the same DX on the same
        # band from us a short while ago, even on another frequency)
        tail += ("\n\nThe node did not pass the spot on (no echo, no error): most likely a dupe, the same DX on this "
                 "band spotted by you a short while ago. Try again later.")
    return {"ok": ok, "text": tail, "node": f"{host}:{port}", "login": login}


# ---------- HTTP ----------

def register(app):
    from flask import Response, jsonify, request

    def err(e, code=400):
        return jsonify({"error": str(e)}), code

    ensure_uploader()                   # eQSL AUTO UPLOAD left on: its uploader again after a restart

    @app.route("/api/hamlog")
    def api_hamlog():
        a = request.args
        return jsonify(query(a.get("q", ""), a.get("band", ""), a.get("mode", ""), a.get("src", ""),
                             a.get("offset", 0, int), a.get("limit", 200, int), a.get("qsl", "")))

    @app.route("/api/hamlog/stats")
    def api_hamlog_stats():
        return jsonify(stats())

    @app.route("/api/hamlog/call")
    def api_hamlog_call():
        return jsonify(call_info(request.args.get("c", "")))

    @app.route("/api/hamlog/qso", methods=["POST"])
    def api_hamlog_qso():
        b = request.get_json(force=True, silent=True) or {}
        try:
            if b.get("delete"):
                delete_qso(b["id"])
                return jsonify({"ok": True})
            return jsonify({"ok": True, "qso": save_qso(b.get("qso") or {}, b.get("id"))})
        except (ValueError, KeyError) as e:
            return err(e)

    @app.route("/api/hamlog/sources")
    def api_hamlog_sources():
        return jsonify({"sources": find_sources()})

    @app.route("/api/hamlog/import", methods=["POST"])
    def api_hamlog_import():
        b = request.get_json(force=True, silent=True) or {}
        try:
            if b.get("adif"):
                recs = parse_adif(b["adif"])
                added, dup = add_many(recs, (b.get("name") or "ADIF file")[:60])
                return jsonify({"added": added, "dup": dup, "n": len(recs), "name": b.get("name") or "ADIF"})
            if "follow" in b:
                set_follow(b["path"], bool(b["follow"]))
                return jsonify({"ok": True})
            return jsonify(import_source(b.get("path", "")))
        except (ValueError, RuntimeError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as e:
            return err(e)

    @app.route("/api/hamlog/export.adi")
    def api_hamlog_export():
        a = request.args
        text, n = export(a.get("q", ""), a.get("band", ""), a.get("mode", ""), a.get("src", ""), a.get("qsl", ""))
        name = f"hamlog_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M')}.adi"
        return Response(text, mimetype="text/plain", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.route("/api/hamlog/config", methods=["GET", "POST"])
    def api_hamlog_config():
        if request.method == "POST":
            b = request.get_json(force=True, silent=True) or {}
            with _lock:
                c = load_cfg()
                for k in ("cluster_host", "cluster_login", "cluster_password"):
                    if k in b:
                        c[k] = str(b[k]).strip()[:80]
                if "cluster_port" in b:
                    c["cluster_port"] = max(1, min(65535, int(b["cluster_port"] or 23)))
                for k in ("qrz_user", "qrz_password"):
                    if k in b:
                        c[k] = str(b[k]).strip()[:80]
                        _qrz.update(key="", wait=0.0)     # log in again with the new login
                for k in ("lotw_user", "lotw_password", "qrzlog_key", "eqsl_user", "eqsl_password"):
                    if k in b:
                        c[k] = str(b[k]).strip()[:80]
                if "qrz_auto" in b:
                    c["qrz_auto"] = bool(b["qrz_auto"])
                if "hamqso_port" in b:
                    c["hamqso_port"] = re.sub(r"\D", "", str(b["hamqso_port"]))[:5]
                for up in ("eqsl", "hamqso"):
                    if f"{up}_auto" in b:
                        if b[f"{up}_auto"] and not c.get(f"{up}_auto"):
                            c[f"{up}_since"] = int(time.time())     # only the QSOs logged from now on
                        c[f"{up}_auto"] = bool(b[f"{up}_auto"])
                save_cfg(c)
            ensure_uploader()
        c = load_cfg()
        here, grid = _here()
        return jsonify({"cluster_host": c["cluster_host"], "cluster_port": c["cluster_port"],
                        "cluster_login": c["cluster_login"], "has_password": bool(c.get("cluster_password")),
                        "qrz_user": c.get("qrz_user", ""), "has_qrz_password": bool(c.get("qrz_password")),
                        "qrz_auto": c.get("qrz_auto", True), "qrz_sub": _qrz["sub"],
                        "lotw_user": c.get("lotw_user", ""), "eqsl_user": c.get("eqsl_user", ""),
                        "has": {k: bool(c.get(k)) for k in SECRETS}, "qsl_last": c.get("qsl_last", {}),
                        "eqsl_auto": bool(c.get("eqsl_auto")), "hamqso_auto": bool(c.get("hamqso_auto")), "qsl_up": c.get("qsl_up", {}),
                        "my_call": my_call(), "my_grid": grid})

    @app.route("/api/hamlog/worked")
    def api_hamlog_worked():
        return jsonify(worked())

    @app.route("/api/hamlog/grids")
    def api_hamlog_grids():
        a = request.args
        return jsonify(grids(a.get("q", ""), a.get("band", ""), a.get("mode", ""), a.get("src", ""), a.get("qsl", "")))

    @app.route("/api/hamlog/qsl", methods=["POST"])
    def api_hamlog_qsl():
        b = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(qsl_download(b.get("service", "")))
        except (ValueError, OSError) as e:
            return err(e)
        except Exception as e:     # noqa: BLE001 – a bad answer of the service
            return err(f"{b.get('service')}: {e}")

    @app.route("/api/hamlog/lookup")
    def api_hamlog_lookup():
        try:
            if request.args.get("test"):
                return jsonify(qrz_test())
            return jsonify(qrz_lookup(request.args.get("c", ""), bool(request.args.get("force"))))
        except (ValueError, OSError) as e:
            return err(e)
        except Exception as e:     # noqa: BLE001 – a bad answer of QRZ.com (XML)
            return err(f"QRZ.com: {e}")

    @app.route("/api/hamlog/spot", methods=["POST"])
    def api_hamlog_spot():
        b = request.get_json(force=True, silent=True) or {}
        try:
            return jsonify(post_spot(b.get("khz") or 0, b.get("call", ""), b.get("comment", ""), bool(b.get("test"))))
        except (ValueError, OSError) as e:
            return err(e)

    import hamlogstats
    hamlogstats.register(app)           # /api/hamlog/detail: the STATS view of the LOG block
    import hamqso
    hamqso.register(app)                # /api/hamlog/hamqso_test: the TEST key of the QSL page
