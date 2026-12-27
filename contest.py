"""HAMLOG › CONTEST: a contest log (serial numbers, dupes, multipliers, claimed score, Cabrillo / EDI export).

A contest is a "run" of a template (TEMPLATES below, more in data\\contests.json in the same form): its exchange, how
the serial numbers go (one counter for all bands, or one per band as on VHF), what is a dupe (the same station on the
band, or on the band and mode), how a QSO scores and what multiplies. The runs and their QSOs are two tables of
data\\hamlog.sqlite (contest_run, contest_qso); every valid QSO is also a QSO of HAMLOG (contest_id, stx_string,
srx_string), so the general log has it too. A QSO is never deleted from a contest: × marks it X-QSO (on the air the
serial number was already given, so the numbers are not shifted). It stays in the contest list, goes to Cabrillo as
X-QSO (not scored), leaves HAMLOG, and comes back with the next click.

Countries, continents and CQ / ITU zones come from cty.dat (AD1C, https://www.country-files.com/): data\\cty.dat after
CTY ⟳ downloads it, else a copy another program left on this computer (CTY_FOUND). Without it, a template that needs
continents scores 0 for those QSOs (shown in the page).

Exports: Cabrillo 3.0 (HF, one file for the contest), EDI / REG1TEST (VHF, one file per band, IARU Region 1).

Cost: nothing runs in the background. The score is counted again on each list request (all QSOs of the run, a few ms
for thousands); cty.dat is parsed once on the first lookup (~0.2 s, ~3 MB while the server runs).

    register(app)   adds /api/contest… to a Flask app (next to hamlog.register)
"""
import datetime
import json
import math
import os
import re
import threading
import time
import urllib.request

import hamlog
import paths

CTY_PATH = paths.data("cty.dat")
USER_TPL = paths.data("contests.json")
CFG_PATH = paths.data("contest.json")
CTY_URL = "https://www.country-files.com/cty/cty.dat"
CTY_FOUND = (r"C:\Program Files (x86)\PstRotator\cty.dat", os.path.expandvars(r"%APPDATA%\MixW\cty.dat"),
             os.path.expandvars(r"%USERPROFILE%\Documents\N1MM Logger+\SupportFiles\cty.dat"),
             r"C:\Program Files (x86)\N1MM Logger+\cty.dat")

# sent / rcvd exchange: nr (serial), exch (a text: zone, district), nr_loc (serial + locator, VHF)
# serial: all (one counter) | band (one per band) | None; dupe: band | band_mode
# score: cqww | wpx | iaru | okom | dxcc (1 point, DXCC / WAE per band) | km (VHF: 1 point per km, no multiplier)
TEMPLATES = [
    {"id": "gen-hf", "name": "General HF (RST + serial)", "cabrillo": "DX", "fmt": "cabrillo", "sent": "nr", "rcvd": "nr",
     "serial": "all", "dupe": "band_mode", "score": "dxcc", "modes": ["SSB", "CW"]},
    {"id": "cq-ww-ssb", "name": "CQ WW DX SSB", "cabrillo": "CQ-WW-SSB", "fmt": "cabrillo", "sent": "exch", "rcvd": "exch",
     "exch": "cqz", "exch_label": "CQ ZONE", "serial": None, "dupe": "band", "score": "cqww", "modes": ["SSB"]},
    {"id": "cq-ww-cw", "name": "CQ WW DX CW", "cabrillo": "CQ-WW-CW", "fmt": "cabrillo", "sent": "exch", "rcvd": "exch",
     "exch": "cqz", "exch_label": "CQ ZONE", "serial": None, "dupe": "band", "score": "cqww", "modes": ["CW"]},
    {"id": "cq-wpx-ssb", "name": "CQ WPX SSB", "cabrillo": "CQ-WPX-SSB", "fmt": "cabrillo", "sent": "nr", "rcvd": "nr",
     "serial": "all", "dupe": "band", "score": "wpx", "modes": ["SSB"]},
    {"id": "cq-wpx-cw", "name": "CQ WPX CW", "cabrillo": "CQ-WPX-CW", "fmt": "cabrillo", "sent": "nr", "rcvd": "nr",
     "serial": "all", "dupe": "band", "score": "wpx", "modes": ["CW"]},
    {"id": "iaru-hf", "name": "IARU HF World Championship", "cabrillo": "IARU-HF", "fmt": "cabrillo", "sent": "exch",
     "rcvd": "exch", "exch": "ituz", "exch_label": "ITU ZONE / HQ", "serial": None, "dupe": "band_mode", "score": "iaru",
     "modes": ["SSB", "CW"]},
    {"id": "ok-om-dx-cw", "name": "OK-OM DX CW", "cabrillo": "OK-OM-DX", "fmt": "cabrillo", "sent": "okom", "rcvd": "okom",
     "exch_label": "DISTRICT / NR", "serial": "all", "dupe": "band", "score": "okom", "modes": ["CW"]},
    {"id": "vhf-r1", "name": "VHF / UHF contest (IARU R1, EDI, km)", "cabrillo": "", "fmt": "edi", "sent": "nr_loc",
     "rcvd": "nr_loc", "serial": "band", "dupe": "band", "score": "km", "modes": ["SSB", "CW", "FM"]},
]
CAB_MODE = {"SSB": "PH", "CW": "CW", "FM": "FM", "RTTY": "RY", "AM": "PH"}
EDI_MODE = {"SSB": 1, "CW": 2, "AM": 5, "FM": 6, "RTTY": 7}
# Cabrillo frequency of a VHF+ band; EDI PBand
VHF_BAND = {"6m": ("50", "50 MHz"), "4m": ("70", "70 MHz"), "2m": ("144", "144 MHz"), "1.25m": ("222", "222 MHz"),
            "70cm": ("432", "432 MHz"), "33cm": ("902", "902 MHz"), "23cm": ("1.2G", "1,3 GHz"),
            "13cm": ("2.3G", "2,3 GHz"), "9cm": ("3.4G", "3,4 GHz"), "6cm": ("5.7G", "5,7 GHz"), "3cm": ("10G", "10 GHz")}
LOW_BANDS = ("160m", "80m", "40m")
# Newer names of the bands, wanted by some contest robots (contest setup, EDI BANDS = 145)
EDI_BAND_145 = {"2m": "145 MHz", "70cm": "435 MHz"}
RUN_FIELDS = ("name", "mycall", "myloc", "exch_s", "operator", "cat_operator", "cat_band", "cat_mode", "cat_power",
              "cat_assisted", "cat_station", "cat_transmitter", "power_w", "operators", "name_op", "address", "email",
              "club", "soapbox", "edi_sect", "edi_band", "edi_tx", "edi_rx", "edi_ant", "edi_anth")
FKEYS_DEFAULT = [
    {"label": "CQ", "cw": "CQ TEST {MYCALL} {MYCALL} TEST", "dvk": ""},
    {"label": "EXCH", "cw": "{CALL} 5NN {EXCH}", "dvk": ""},
    {"label": "TU", "cw": "TU {MYCALL}", "dvk": ""},
    {"label": "MY CALL", "cw": "{MYCALL}", "dvk": ""},
    {"label": "HIS CALL", "cw": "{CALL}", "dvk": ""},
    {"label": "REPEAT", "cw": "5NN {EXCH} {EXCH}", "dvk": ""},
    {"label": "AGN?", "cw": "AGN?", "dvk": ""},
    {"label": "?", "cw": "?", "dvk": ""},
]

CTY_CHECK_S = 30            # cty.dat looked at again (a new download) at most this often

_lock = threading.RLock()
_cty = {"map": None, "exact": None, "src": "", "mtime": 0, "calls": {}}
_score = {"ver": 0, "cache": {}}     # score of a run, kept until the next write (ver)


# ---------- cty.dat ----------

def _cty_file():
    if os.path.exists(CTY_PATH):
        return CTY_PATH
    return next((p for p in CTY_FOUND if os.path.exists(p)), "")


def _cty_load():
    """The prefix and exact-call maps of cty.dat: key → (entity, cont, cqz, ituz, dxcc prefix)."""
    now = time.monotonic()
    if _cty["map"] is not None and now - _cty.get("checked", 0) < CTY_CHECK_S:
        return _cty["map"], _cty["exact"]
    _cty["checked"] = now
    path = _cty_file()
    if not path:
        return None, None
    mt = os.path.getmtime(path)
    if _cty["map"] is not None and _cty["src"] == path and _cty["mtime"] == mt:
        return _cty["map"], _cty["exact"]
    _cty["calls"] = {}
    pre, exact = {}, {}
    with open(path, encoding="latin-1") as f:
        text = f.read()
    for m in re.finditer(r"^([^\s:][^:]*):\s*(\d+):\s*(\d+):\s*(\w+):[^:]*:[^:]*:[^:]*:\s*(\S+):\s*\n(.*?);", text, re.M | re.S):
        name, cq, itu, cont, main, body = m.groups()
        ent = (name.strip(), cont, int(cq), int(itu), main.lstrip("*"))
        for a in body.replace("\n", "").split(","):
            a = a.strip()
            if not a:
                continue
            c, i, k = ent[2], ent[3], ent[1]
            mm = re.search(r"\((\d+)\)", a)
            if mm:
                c = int(mm.group(1))
            mm = re.search(r"\[(\d+)\]", a)
            if mm:
                i = int(mm.group(1))
            mm = re.search(r"\{(\w+)\}", a)
            if mm:
                k = mm.group(1)
            key = re.sub(r"[\(\[<\{~].*$", "", a)
            v = (ent[0], k, c, i, ent[4])
            if key.startswith("="):
                exact[key[1:]] = v
            else:
                pre[key] = v
    _cty.update(map=pre, exact=exact, src=path, mtime=mt)
    return pre, exact


SUFFIX = {"P", "M", "QRP", "QRPP", "A", "B", "LH", "J", "R", "T", "X", "LGT", "AE", "AG"}


def cty(call):
    """(entity, continent, CQ zone, ITU zone, DXCC prefix) of a callsign, None when unknown / maritime."""
    pre, exact = _cty_load()
    call = (call or "").upper().strip()
    if not pre or not call:
        return None
    memo = _cty["calls"]
    if call not in memo:
        if len(memo) > 20000:
            memo.clear()
        memo[call] = _cty_find(pre, exact, call)
    return memo[call]


def _cty_find(pre, exact, call):
    if call in exact:
        return exact[call]
    parts = [p for p in call.split("/") if p]
    if any(p in ("MM", "AM") for p in parts[1:]):
        return None
    parts = [p for i, p in enumerate(parts) if i == 0 or p not in SUFFIX]
    base = parts[0] if parts else call
    if len(parts) >= 2:
        a, b = parts[0], parts[1]
        if re.fullmatch(r"\d", b):                    # N8BJQ/7: the call area changed
            base = re.sub(r"\d", b, a, count=1)
        else:
            base = a if len(a) <= len(b) else b       # EA8/OM3ABC, OM3ABC/EA8: the shorter part is the prefix
    if base in exact:
        return exact[base]
    for n in range(len(base), 0, -1):
        if base[:n] in pre:
            return pre[base[:n]]
    return None


def cty_status():
    p = _cty_file()
    if not p:
        return {"ok": False, "src": "", "date": ""}
    return {"ok": True, "src": p, "own": p == CTY_PATH,
            "date": datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d")}


def cty_download():
    req = urllib.request.Request(CTY_URL, headers={"User-Agent": hamlog._user_agent()})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    if b"Slovak" not in data or len(data) < 30000:
        raise ValueError("the downloaded file is not cty.dat")
    tmp = CTY_PATH + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, CTY_PATH)
    _cty["map"] = None
    _changed()
    return cty_status()


def wpx_prefix(call):
    """The WPX prefix: letters and digits up to the last digit of the prefix part (OM0ABC → OM0, OK/OM0ABC → OK0)."""
    call = (call or "").upper()
    parts = [p for p in call.split("/") if p and p not in SUFFIX and p not in ("MM", "AM")]
    if not parts:
        return ""
    base = parts[0]
    if len(parts) >= 2:
        a, b = parts[0], parts[1]
        if re.fullmatch(r"\d", b):
            m = re.match(r"([A-Z0-9]*?[A-Z])\d", a) or re.match(r"(\d[A-Z]+)", a)
            return (m.group(1) if m else a[:2]) + b
        p = a if len(a) <= len(b) else b
        return p if re.search(r"\d$", p) else p + "0"
    m = re.match(r"^([A-Z0-9]*\d)[A-Z]+$", base)
    if m:
        return m.group(1)
    return re.sub(r"[^A-Z]", "", base)[:2] + "0"


# ---------- storage ----------

def _db():
    c = hamlog._db()
    c.execute("CREATE TABLE IF NOT EXISTS contest_run (id INTEGER PRIMARY KEY, tpl TEXT, cfg TEXT, created INTEGER)")
    c.execute("CREATE TABLE IF NOT EXISTS contest_qso (id INTEGER PRIMARY KEY, run INTEGER, ts INTEGER, freq TEXT, band TEXT, "
              "mode TEXT, call TEXT, rst_s TEXT, nr_s INTEGER, exch_s TEXT, rst_r TEXT, nr_r TEXT, exch_r TEXT, loc TEXT, "
              "x INTEGER DEFAULT 0, hl_id INTEGER, added INTEGER)")
    c.execute("CREATE INDEX IF NOT EXISTS contest_qso_run ON contest_qso(run, ts)")
    return c


def templates():
    out = [dict(t) for t in TEMPLATES]
    try:
        with open(USER_TPL, encoding="utf-8") as f:
            for t in json.load(f):
                if isinstance(t, dict) and t.get("id") and t.get("name"):
                    out = [o for o in out if o["id"] != t["id"]] + [dict(TEMPLATES[0], **t)]
    except (OSError, ValueError):
        pass
    return out


def _tpl(tid):
    return next((t for t in templates() if t["id"] == tid), TEMPLATES[0])


def load_cfg():
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    fk = c.get("fkeys") if isinstance(c.get("fkeys"), list) else []
    c["fkeys"] = [dict(FKEYS_DEFAULT[i], **(fk[i] if i < len(fk) and isinstance(fk[i], dict) else {}))
                  for i in range(len(FKEYS_DEFAULT))]
    c.setdefault("active", 0)
    return c


def save_cfg(c):
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CFG_PATH)


def _is_okom(call):
    e = cty(call)
    return bool(e and e[4] in ("OK", "OM"))


def _run_dict(row):
    cfg = json.loads(row["cfg"] or "{}")
    t = _tpl(row["tpl"])
    return dict(cfg, id=row["id"], tpl=row["tpl"], tpl_name=t["name"], created=row["created"], t=t)


def runs():
    c = _db()
    try:
        out = []
        for r in c.execute("SELECT r.*, (SELECT COUNT(*) FROM contest_qso q WHERE q.run=r.id AND q.x=0) n, "
                           "(SELECT MAX(ts) FROM contest_qso q WHERE q.run=r.id) last FROM contest_run r ORDER BY r.id DESC"):
            d = _run_dict(r)
            d.pop("t")
            d.update(n=r["n"], last=r["last"])
            out.append(d)
        return out
    finally:
        c.close()


def get_run(rid):
    c = _db()
    try:
        r = c.execute("SELECT * FROM contest_run WHERE id=?", (int(rid),)).fetchone()
    finally:
        c.close()
    if not r:
        raise ValueError("no such contest")
    return _run_dict(r)


def _default_exch(t, me):
    e = cty(me)
    if t.get("exch") == "cqz" and e:
        return str(e[2])
    if t.get("exch") == "ituz" and e:
        return str(e[3])
    return ""


def _writes(fn):
    """A function that changes the contests: the kept scores go (also when it fails half-way)."""
    def w(*a, **k):
        try:
            return fn(*a, **k)
        finally:
            _changed()
    w.__name__, w.__doc__ = fn.__name__, fn.__doc__
    return w


@_writes
def save_run(body):
    """New (no id) or edited contest run."""
    rid = body.get("id")
    cfg = {k: str(body[k]).strip()[:200] for k in RUN_FIELDS if body.get(k) is not None}
    with _lock:
        c = _db()
        try:
            if rid:
                old = c.execute("SELECT * FROM contest_run WHERE id=?", (int(rid),)).fetchone()
                if not old:
                    raise ValueError("no such contest")
                cur = json.loads(old["cfg"] or "{}")
                cur.update(cfg)
                c.execute("UPDATE contest_run SET cfg=? WHERE id=?", (json.dumps(cur, ensure_ascii=False), int(rid)))
            else:
                t = _tpl(body.get("tpl", ""))
                here, grid = hamlog._here()
                me = cfg.get("mycall") or hamlog.my_call()
                cfg.setdefault("mycall", me)
                cfg.setdefault("myloc", grid or "")
                cfg.setdefault("name", f"{t['name']} {datetime.datetime.utcnow():%Y}")
                cfg.setdefault("exch_s", _default_exch(t, me))
                cfg.setdefault("cat_operator", "SINGLE-OP")
                cfg.setdefault("cat_band", "ALL")
                cfg.setdefault("cat_mode", "MIXED" if len(t.get("modes", [])) > 1 else CAB_MODE.get(t["modes"][0], "SSB")
                               .replace("PH", "SSB"))
                cfg.setdefault("cat_power", "LOW")
                cfg.setdefault("cat_assisted", "NON-ASSISTED")
                cfg.setdefault("cat_station", "FIXED")
                cfg.setdefault("cat_transmitter", "ONE")
                cfg.setdefault("edi_sect", "SINGLE")
                cur = c.execute("INSERT INTO contest_run (tpl, cfg, created) VALUES (?, ?, ?)",
                                (t["id"], json.dumps(cfg, ensure_ascii=False), int(time.time())))
                rid = cur.lastrowid
            c.commit()
        finally:
            c.close()
    k = load_cfg()
    k["active"] = int(rid)
    save_cfg(k)
    return get_run(rid)


@_writes
def delete_run(rid):
    """The contest and its list; its QSOs stay in HAMLOG (they were made)."""
    with _lock:
        c = _db()
        try:
            c.execute("DELETE FROM contest_qso WHERE run=?", (int(rid),))
            c.execute("DELETE FROM contest_run WHERE id=?", (int(rid),))
            c.commit()
        finally:
            c.close()


# ---------- QSOs ----------

def _band_of(freq_khz):
    try:
        return hamlog.band_of(float(freq_khz) / 1000)
    except (TypeError, ValueError):
        return ""


def next_nr(c, run, band):
    t = run["t"]
    if not t.get("serial"):
        return None
    if t["serial"] == "band":
        r = c.execute("SELECT MAX(nr_s) FROM contest_qso WHERE run=? AND band=?", (run["id"], band)).fetchone()
    else:
        r = c.execute("SELECT MAX(nr_s) FROM contest_qso WHERE run=?", (run["id"],)).fetchone()
    return (r[0] or 0) + 1


def _sent_exch(run, nr):
    """What we send after the RST: the serial, the fixed exchange, or both."""
    t = run["t"]
    s = t.get("sent")
    if s == "okom":
        s = "exch" if _is_okom(run.get("mycall")) else "nr"
    if s == "exch":
        return run.get("exch_s", "")
    if s == "nr_loc":
        return f"{nr or 0:03d} {run.get('myloc', '')}".strip()
    return f"{nr or 0:03d}"


def _hl_fields(run, q):
    d = datetime.datetime.fromtimestamp(q["ts"], datetime.timezone.utc)
    f = {"call": q["call"], "qso_date": d.strftime("%Y%m%d"), "time_on": d.strftime("%H%M%S"),
         "freq": f"{float(q['freq']) / 1000:.5f}" if q.get("freq") else "", "band": q["band"], "mode": q["mode"],
         "rst_sent": q["rst_s"], "rst_rcvd": q["rst_r"], "gridsquare": q.get("loc") or "",
         "contest_id": run["t"].get("cabrillo") or run.get("name", ""), "stx_string": q["exch_s"],
         "srx_string": " ".join(x for x in (q.get("nr_r"), q.get("exch_r")) if x),
         "station_callsign": run.get("mycall") or "", "my_gridsquare": run.get("myloc") or ""}
    return f


def _clean_qso(b):
    q = {}
    q["call"] = str(b.get("call", "")).strip().upper()
    if not re.fullmatch(r"[A-Z0-9/]{3,15}", q["call"]):
        raise ValueError("enter a valid callsign")
    q["freq"] = str(b.get("freq", "")).strip()
    q["band"] = str(b.get("band", "")).strip().lower() or _band_of(q["freq"])
    if not q["band"]:
        raise ValueError("no band: enter the frequency (kHz) or the band")
    q["mode"] = str(b.get("mode", "SSB")).strip().upper()[:8]
    for k in ("rst_s", "rst_r", "nr_r", "exch_r", "loc"):
        q[k] = str(b.get(k, "") or "").strip().upper()[:20]
    if q["loc"] and not re.fullmatch(r"[A-R]{2}\d{2}([A-X]{2})?", q["loc"]):
        raise ValueError("the locator is not valid (JN88WQ)")
    return q


@_writes
def save_qso(rid, b, qid=None):
    run = get_run(rid)
    q = _clean_qso(b)
    ts = b.get("ts")
    q["ts"] = int(ts) if ts else int(time.time())
    with _lock:
        c = _db()
        try:
            if qid:
                old = c.execute("SELECT * FROM contest_qso WHERE id=? AND run=?", (int(qid), run["id"])).fetchone()
                if not old:
                    raise ValueError("no such QSO")
                q["nr_s"] = int(b["nr_s"]) if str(b.get("nr_s", "")).isdigit() else old["nr_s"]
                q["exch_s"] = _sent_exch(run, q["nr_s"]) if q["nr_s"] != old["nr_s"] else old["exch_s"]
                keys = ["ts", "freq", "band", "mode", "call", "rst_s", "nr_s", "exch_s", "rst_r", "nr_r", "exch_r", "loc"]
                c.execute(f"UPDATE contest_qso SET {', '.join(k + '=?' for k in keys)} WHERE id=?",
                          [q[k] for k in keys] + [int(qid)])
                c.commit()
                if not old["x"]:
                    hl = hamlog.save_qso(_hl_fields(run, q), old["hl_id"] if old["hl_id"] else None)
                    c.execute("UPDATE contest_qso SET hl_id=? WHERE id=?", (hl["id"], int(qid)))
            else:
                q["nr_s"] = next_nr(c, run, q["band"])
                q["exch_s"] = _sent_exch(run, q["nr_s"])
                keys = ["run", "ts", "freq", "band", "mode", "call", "rst_s", "nr_s", "exch_s", "rst_r", "nr_r", "exch_r",
                        "loc", "added"]
                q.update(run=run["id"], added=int(time.time()))
                cur = c.execute(f"INSERT INTO contest_qso ({', '.join(keys)}) VALUES ({', '.join('?' * len(keys))})",
                                [q[k] for k in keys])
                qid = cur.lastrowid
                c.commit()
                hl = hamlog.save_qso(_hl_fields(run, q))
                c.execute("UPDATE contest_qso SET hl_id=? WHERE id=?", (hl["id"], qid))
            c.commit()
            return dict(c.execute("SELECT * FROM contest_qso WHERE id=?", (int(qid),)).fetchone())
        finally:
            c.close()


@_writes
def set_x(rid, qid, x):
    """X-QSO on / off: off the score and out of HAMLOG, or back."""
    run = get_run(rid)
    with _lock:
        c = _db()
        try:
            q = c.execute("SELECT * FROM contest_qso WHERE id=? AND run=?", (int(qid), run["id"])).fetchone()
            if not q:
                raise ValueError("no such QSO")
            q = dict(q)
            hl_id = q["hl_id"]
            if x and hl_id:
                hamlog.delete_qso(hl_id)
                hl_id = None
            elif not x and not hl_id:
                hl_id = hamlog.save_qso(_hl_fields(run, q))["id"]
            c.execute("UPDATE contest_qso SET x=?, hl_id=? WHERE id=?", (1 if x else 0, hl_id, int(qid)))
            c.commit()
        finally:
            c.close()


# ---------- score ----------

def _km(a, b):
    """Exact distance (km, not rounded) between the middles of two locators (EDI: R = 6371.291 km), or None."""
    p, q = hamlog._latlon(a or ""), hamlog._latlon(b or "")
    if not p or not q:
        return None
    la1, lo1, la2, lo2 = map(math.radians, (p[0], p[1], q[0], q[1]))
    c = math.sin(la1) * math.sin(la2) + math.cos(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return 6371.291 * math.acos(max(-1.0, min(1.0, c)))


def _mlabel(m):
    """A multiplier as the list shows it: ZONE 15, PFX OM2, DIST BAA, HQ OKRC; a country by its name."""
    return m[2] if m[0] == "CTY" else f"{m[0]} {m[2]}"


def _zone(s):
    m = re.fullmatch(r"0*(\d{1,2})", (s or "").strip())
    return int(m.group(1)) if m else None


def _qso_points(t, run, me, q, e):
    """(points, [multiplier keys]) of a valid, non-dupe QSO. e = cty of the call, me = cty of our call."""
    sc, band = t.get("score"), q["band"]
    if sc == "km":
        km = _km(run.get("myloc"), q.get("loc"))
        return (max(1, int(math.ceil(km))) if km is not None else 0), []
    if not e or not me:
        return 0, []
    same_cty, same_cont = e[4] == me[4], e[1] == me[1]
    if sc == "cqww":
        pts = 0 if same_cty else (2 if same_cont and me[1] == "NA" else 1) if same_cont else 3
        z = _zone(q.get("exch_r")) or e[2]
        return pts, [("ZONE", band, str(z)), ("CTY", band, e[0])]
    if sc == "wpx":
        low = band in LOW_BANDS
        if same_cty:
            pts = 1
        elif same_cont:
            pts = (2 if me[1] == "NA" else 1) * (2 if low else 1)
        else:
            pts = 3 * (2 if low else 1)
        return pts, [("PFX", "", wpx_prefix(q["call"]))]
    if sc == "iaru":
        ex = (q.get("exch_r") or "").strip()
        z = _zone(ex)
        if z is None and ex:                              # an HQ station or an IARU official
            return 1, [("HQ", band, ex)]
        z = z or e[3]
        pts = 1 if z == me[3] else 3 if same_cont else 5
        return pts, [("ZONE", band, str(z))]
    if sc == "okom":
        maritime = "/MM" in q["call"]
        if _is_okom(run.get("mycall")):
            pts = 2 if same_cty else 3 if same_cont else 5
        else:
            pts = 10 if e[4] in ("OK", "OM") else 1 if same_cty else 3 if same_cont else 5
        if maritime:
            return 5, []
        m = [("CTY", band, e[0])]
        if e[4] in ("OK", "OM") and re.fullmatch(r"[A-Z]{3}", (q.get("exch_r") or "").strip()):
            m.append(("DIST", band, q["exch_r"].strip()))
        return pts, m
    return 1, [("CTY", band, e[0])]                       # dxcc


def _changed():
    """A write: the kept scores are counted again on the next request."""
    _score["cache"].clear()


def score(rid):
    """The QSOs of a run with their points, dupe / new multiplier flags, and the totals (kept until the next write;
    the rates are counted on each call)."""
    key = int(rid)
    s = _score["cache"].get(key)
    if s is None:
        s = _score["cache"][key] = _score_run(key)
    tot, now = s["total"], int(time.time())
    ok = [q for q in s["rows"] if not q["x"] and not q["dupe"]]
    tot["rate10"] = sum(1 for q in ok if q["ts"] > now - 600) * 6
    tot["rate60"] = sum(1 for q in ok if q["ts"] > now - 3600)
    return s


def _score_run(rid):
    run = get_run(rid)
    t = run["t"]
    c = _db()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM contest_qso WHERE run=? ORDER BY ts, id", (run["id"],))]
    finally:
        c.close()
    me = cty(run.get("mycall"))
    seen, mults = set(), set()
    bands = {}
    tot = {"qsos": 0, "dupes": 0, "x": 0, "points": 0, "nocty": 0}
    odx = None
    for q in rows:
        e = cty(q["call"])
        q["cty"] = e[0] if e else ""
        q["cont"] = e[1] if e else ""
        q["pts"], q["dupe"], q["mult"] = 0, False, []
        if q["loc"] and run.get("myloc"):
            q["km"] = _km(run["myloc"], q["loc"])
            q["az"] = hamlog.km_az(q["loc"], hamlog._latlon(run["myloc"]))[1]
        if q["x"]:
            tot["x"] += 1
            continue
        key = (q["call"], q["band"], q["mode"] if t.get("dupe") == "band_mode" else "")
        if key in seen:
            q["dupe"] = True
            tot["dupes"] += 1
            continue
        seen.add(key)
        pts, mk = _qso_points(t, run, me, q, e)
        if not e and t.get("score") != "km":
            tot["nocty"] += 1
        q["pts"] = pts
        b = bands.setdefault(q["band"], {"qsos": 0, "points": 0, "mults": 0})
        for m in mk:
            if m not in mults:
                mults.add(m)
                q["mult"].append(_mlabel(m))
                b["mults"] += 1
        b["qsos"] += 1
        b["points"] += pts
        tot["qsos"] += 1
        tot["points"] += pts
        if q.get("km") is not None and (odx is None or q["km"] > odx["km"]):
            odx = {"call": q["call"], "loc": q["loc"], "km": q["km"]}
    kinds = {}
    for m in mults:
        kinds[m[0]] = kinds.get(m[0], 0) + 1
    nm = len(mults)
    tot["mults"] = nm
    tot["mult_kinds"] = kinds
    tot["score"] = tot["points"] * nm if nm else tot["points"]
    tot["wwl"] = len({q["loc"][:4] for q in rows if q["loc"] and not q["x"] and not q["dupe"]})
    tot["odx"] = odx
    ok = [q for q in rows if not q["x"] and not q["dupe"]]
    tot["first"] = ok[0]["ts"] if ok else None
    tot["last"] = ok[-1]["ts"] if ok else None
    run.pop("t")
    sent = t.get("sent")
    run["sent_kind"] = ("exch" if _is_okom(run.get("mycall")) else "nr") if sent == "okom" else sent
    return {"run": run, "tpl": t, "rows": rows, "total": tot, "bands": bands, "me": list(me) if me else None,
            "cty": cty_status()}


def check(rid, call, band, mode):
    """As the call is typed: dupe?, country, the exchange it gave before, what would be new."""
    run = get_run(rid)
    t = run["t"]
    call = (call or "").strip().upper()
    out = {"call": call, "dupe": False, "prev": [], "exch": "", "loc": "", "cty": None, "new": []}
    c = _db()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM contest_qso WHERE run=? AND call=? AND x=0 ORDER BY ts",
                                           (run["id"], call))]
        out["next_nr"] = next_nr(c, run, band) if band else None
        if not call:
            return out
        for r in rows:
            out["prev"].append({"band": r["band"], "mode": r["mode"], "ts": r["ts"], "exch": r["exch_r"], "nr": r["nr_r"]})
            if r["band"] == band and (t.get("dupe") != "band_mode" or r["mode"] == mode):
                out["dupe"] = True
            if r["exch_r"] and not r["nr_r"]:
                out["exch"] = r["exch_r"]
            if r["loc"]:
                out["loc"] = r["loc"]
        if not out["loc"] and t.get("score") == "km":
            g = c.execute("SELECT gridsquare FROM qso WHERE call=? AND LENGTH(IFNULL(gridsquare,''))>=6 ORDER BY ts DESC LIMIT 1",
                          (call,)).fetchone()
            out["loc"] = g[0] if g else ""
    finally:
        c.close()
    e = cty(call)
    me = cty(run.get("mycall"))
    if e:
        out["cty"] = {"name": e[0], "cont": e[1], "cqz": e[2], "ituz": e[3], "pfx": e[4]}
        if not out["exch"] and t.get("exch") == "cqz":
            out["exch"] = str(e[2])
        if not out["exch"] and t.get("exch") == "ituz":
            out["exch"] = str(e[3])
    rcvd = t.get("rcvd")
    out["rcvd"] = ("exch" if e and e[4] in ("OK", "OM") else "nr") if rcvd == "okom" else rcvd
    out["wpx"] = wpx_prefix(call)
    if not out["dupe"] and band:
        # what this QSO would add: the multipliers not yet in the score
        have = score(rid)["rows"]
        known = set()
        for r in have:
            for m in r["mult"]:
                known.add((r["band"], m))
        q = {"call": call, "band": band, "mode": mode, "exch_r": out["exch"], "loc": out["loc"]}
        _, mk = _qso_points(t, run, me, q, e)
        for m in mk:
            lab = _mlabel(m)
            if m[0] == "PFX":
                if not any(lab in r["mult"] for r in have):
                    out["new"].append(lab)
            elif (m[1], lab) not in known:
                out["new"].append(lab if m[0] != "CTY" else "NEW COUNTRY")
    return out


# ---------- export ----------

def _cab_freq(q):
    if q["band"] in VHF_BAND:
        return VHF_BAND[q["band"]][0]
    try:
        return str(int(round(float(q["freq"]))))
    except (TypeError, ValueError):
        b = next((b for b in hamlog.BANDS if b[0] == q["band"]), None)
        return str(int(b[1] * 1000)) if b else "0"


def cabrillo(rid):
    s = score(rid)
    run, t = s["run"], s["tpl"]
    me = run.get("mycall", "")
    h = ["START-OF-LOG: 3.0", "CREATED-BY: RADIMCOM HAMLOG", f"CONTEST: {t.get('cabrillo') or 'DX'}", f"CALLSIGN: {me}"]
    for k, lab in (("cat_operator", "CATEGORY-OPERATOR"), ("cat_band", "CATEGORY-BAND"), ("cat_mode", "CATEGORY-MODE"),
                   ("cat_power", "CATEGORY-POWER"), ("cat_assisted", "CATEGORY-ASSISTED"),
                   ("cat_station", "CATEGORY-STATION"), ("cat_transmitter", "CATEGORY-TRANSMITTER")):
        if run.get(k):
            h.append(f"{lab}: {run[k]}")
    h.append(f"CLAIMED-SCORE: {s['total']['score']}")
    if run.get("myloc"):
        h.append(f"GRID-LOCATOR: {run['myloc'][:6]}")
    for k, lab in (("club", "CLUB"), ("operators", "OPERATORS"), ("name_op", "NAME"), ("email", "EMAIL")):
        if run.get(k):
            h.append(f"{lab}: {run[k]}")
    for line in (run.get("address") or "").split(",")[:4]:
        if line.strip():
            h.append(f"ADDRESS: {line.strip()}")
    for line in re.findall(r".{1,70}(?:\s|$)", run.get("soapbox") or ""):
        h.append(f"SOAPBOX: {line.strip()}")
    for q in s["rows"]:
        d = datetime.datetime.fromtimestamp(q["ts"], datetime.timezone.utc)
        rcvd = " ".join(x for x in (q["nr_r"], q["exch_r"]) if x) or "-"
        line = (f"{'X-QSO' if q['x'] else 'QSO'}: {_cab_freq(q):>5} {CAB_MODE.get(q['mode'], 'PH')} {d:%Y-%m-%d %H%M} "
                f"{me:<13} {q['rst_s'] or '-':>3} {q['exch_s'] or '-':<6} {q['call']:<13} {q['rst_r'] or '-':>3} {rcvd:<6}")
        if t.get("sent") == "nr_loc" or t.get("score") == "km":
            line += f" {q['loc'] or ''}"
        h.append(line.rstrip())
    h.append("END-OF-LOG:")
    return "\r\n".join(h) + "\r\n"


def _edi_band(run, band):
    """EDI PBand: 144 / 432 MHz (REG1TEST), or 145 / 435 MHz when the contest is set so."""
    if str(run.get("edi_band") or "").strip().startswith(("145", "435")) and band in EDI_BAND_145:
        return EDI_BAND_145[band]
    return VHF_BAND.get(band, (band, band))[1]


def edi(rid, band):
    """REG1TEST of one band (IARU R1 VHF / UHF)."""
    s = score(rid)
    run = s["run"]
    rows = [q for q in s["rows"] if q["band"] == band and not q["x"]]
    if not rows:
        raise ValueError(f"no QSOs on {band}")
    d0 = datetime.datetime.fromtimestamp(rows[0]["ts"], datetime.timezone.utc)
    d1 = datetime.datetime.fromtimestamp(rows[-1]["ts"], datetime.timezone.utc)
    valid = [q for q in rows if not q["dupe"]]
    pts = sum(q["pts"] for q in valid)
    wwl = sorted({q["loc"][:4] for q in valid if q["loc"]})
    dx = sorted({q["cty"] for q in valid if q["cty"]})
    odx = max((q for q in valid if q.get("km") is not None), key=lambda q: q["km"], default=None)
    me = run.get("mycall", "")
    h = ["[REG1TEST;1]", f"TName={run.get('name', '')}", f"TDate={d0:%Y%m%d};{d1:%Y%m%d}", f"PCall={me}",
         f"PWWLo={run.get('myloc', '')[:6]}", "PExch=", f"PAdr1={run.get('address', '')[:60]}", "PAdr2=",
         f"PSect={run.get('edi_sect', 'SINGLE')}", f"PBand={_edi_band(run, band)}",
         f"PClub={run.get('club', '')}", f"RName={run.get('name_op', '')}", f"RCall={run.get('operator') or me}",
         "RAdr1=", "RAdr2=", "RPoCo=", "RCity=", "RCoun=", "RPhon=", f"RHBBS={run.get('email', '')}",
         f"MOpe1={run.get('operators', '')}", "MOpe2=", f"STXEq={run.get('edi_tx', '')}", f"SPowe={run.get('power_w', '')}",
         f"SRXEq={run.get('edi_rx', '')}", f"SAnte={run.get('edi_ant', '')}", f"SAntH={run.get('edi_anth', '')}",
         f"CQSOs={len(valid)};1", f"CQSOP={pts}", f"CWWLs={len(wwl)};0;1", "CWWLB=0", "CExcs=0;0;1", "CExcB=0",
         f"CDXCs={len(dx)};0;1", "CDXCB=0", f"CToSc={pts}",
         f"CODXC={odx['call']};{odx['loc']};{int(math.ceil(odx['km']))}" if odx else "CODXC=",
         "[Remarks]"] + [x for x in re.findall(r".{1,70}(?:\s|$)", run.get("soapbox") or "")] + [f"[QSORecords;{len(rows)}]"]
    seen_w, seen_d = set(), set()
    for q in rows:
        d = datetime.datetime.fromtimestamp(q["ts"], datetime.timezone.utc)
        nw = nd = ""
        if not q["dupe"]:
            if q["loc"] and q["loc"][:4] not in seen_w:
                seen_w.add(q["loc"][:4])
                nw = "N"
            if q["cty"] and q["cty"] not in seen_d:
                seen_d.add(q["cty"])
                nd = "N"
        nr_s = f"{q['nr_s']:03d}" if q["nr_s"] else ""
        nr_r = (q["nr_r"] or "").zfill(3) if (q["nr_r"] or "").isdigit() else (q["nr_r"] or "")
        h.append(f"{d:%y%m%d};{d:%H%M};{q['call']};{EDI_MODE.get(q['mode'], 0)};{q['rst_s']};{nr_s};{q['rst_r']};{nr_r};"
                 f"{q['exch_r'] or ''};{q['loc'] or ''};{0 if q['dupe'] else q['pts']};;{nw};{nd};{'D' if q['dupe'] else ''}")
    return "\r\n".join(h) + "\r\n"


# ---------- Flask ----------

def register(app):
    from flask import Response, jsonify, request

    def err(e, code=400):
        return jsonify({"error": str(e)}), code

    @app.route("/api/contest", methods=["GET", "POST"])
    def api_contest():
        if request.method == "POST":
            b = request.get_json(force=True, silent=True) or {}
            try:
                cmd = b.get("cmd")
                if cmd == "run":
                    return jsonify({"ok": True, "run": {k: v for k, v in save_run(b).items() if k != "t"}})
                if cmd == "delete_run":
                    delete_run(b["id"])
                elif cmd == "active":
                    c = load_cfg()
                    c["active"] = int(b.get("id") or 0)
                    save_cfg(c)
                elif cmd == "fkeys":
                    c = load_cfg()
                    c["fkeys"] = [{"label": str(f.get("label", ""))[:12], "cw": str(f.get("cw", ""))[:120],
                                   "dvk": str(f.get("dvk", ""))[:40]} for f in (b.get("fkeys") or [])[:len(FKEYS_DEFAULT)]]
                    save_cfg(c)
                elif cmd == "cty":
                    return jsonify({"ok": True, "cty": cty_download()})
                else:
                    raise ValueError(f"unknown cmd {cmd!r}")
            except (ValueError, KeyError, OSError) as e:
                return err(e)
        c = load_cfg()
        return jsonify({"templates": templates(), "runs": runs(), "active": c["active"], "fkeys": c["fkeys"],
                        "cty": cty_status(), "my_call": hamlog.my_call(), "my_grid": hamlog._here()[1]})

    @app.route("/api/contest/log")
    def api_contest_log():
        try:
            return jsonify(score(request.args.get("run", 0)))
        except (ValueError, TypeError) as e:
            return err(e)

    @app.route("/api/contest/check")
    def api_contest_check():
        a = request.args
        try:
            return jsonify(check(a.get("run", 0), a.get("call", ""), a.get("band", ""), a.get("mode", "")))
        except (ValueError, TypeError) as e:
            return err(e)

    @app.route("/api/contest/qso", methods=["POST"])
    def api_contest_qso():
        b = request.get_json(force=True, silent=True) or {}
        try:
            if "x" in b:
                set_x(b["run"], b["id"], bool(b["x"]))
                return jsonify({"ok": True})
            return jsonify({"ok": True, "qso": save_qso(b["run"], b.get("qso") or {}, b.get("id"))})
        except (ValueError, KeyError, TypeError) as e:
            return err(e)

    @app.route("/api/contest/export")
    def api_contest_export():
        a = request.args
        try:
            run = get_run(a.get("run", 0))
            safe = re.sub(r"[^A-Za-z0-9_-]+", "_", run.get("name", "contest")).strip("_") or "contest"
            if a.get("band"):
                text, name = edi(run["id"], a["band"]), f"{safe}_{a['band']}.edi"
            else:
                text, name = cabrillo(run["id"]), f"{safe}.log"
        except (ValueError, TypeError) as e:
            return err(e)
        return Response(text, mimetype="text/plain", headers={"Content-Disposition": f'attachment; filename="{name}"'})
