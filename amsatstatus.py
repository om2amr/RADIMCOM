"""AMSAT satellite status (https://status.amsat.org): what operators heard from the satellites in the last 72 hours, and
our own report. Shown in SATELLITES › PASSES, TRACK and SETUP (static/amsatstat.js).

The public API v1: all reports of the window are downloaded together (never one request per satellite) and kept in
data/amsat_status.json, shared by all VFOs; again after REFRESH_S, and only while a page asks for them. The reports are
licensed CC BY 4.0: the page names AMSAT as the source.

Our report (POST) goes out only when the operator presses HEARD or NOT HEARD: with the callsign and the locator of SETTINGS › STATION
and the time of the observation. AMSAT keeps every report for good, so nothing here sends one by itself.

Cost: nothing runs while no page asks; a refresh is 2–3 requests and a few ms of parsing, memory below 1 MB.
"""
import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import moon
import sattrack
import station
from paths import data

API = "https://status.amsat.org/api/v1"
CONTACT = "+https://github.com/om2amr/RADIMCOM"     # AMSAT asks for the program, its version and a contact
PATH = data("amsat_status.json")
HOURS = 72
REFRESH_S = 30 * 60            # AMSAT asks for 5 minutes at least
RETRY_S = 10 * 60              # after a failed download
CATALOG_MAX_AGE_S = 24 * 3600
TIMEOUT_S = 20
MAX_BYTES = 8_000_000
PAGES_MAX = 8                  # of 500 reports
REPORT_MAX_AGE_S = 2 * 3600    # our report: how long ago the satellite was heard at most
LIST_MAX = 30                  # reports of one satellite for the page

# report -> counter of the satellite: heard, telemetry only, not heard
KIND = {"Heard": "h", "Crew Active": "h", "Telemetry Only": "t", "Not Heard": "n"}

_lock = threading.Lock()
_state = {"mtime": None, "d": None, "last_try": 0.0, "error": "", "view": None, "view_key": None}


def _request(path, body=None):
    import hamlog
    headers = {"User-Agent": f"{hamlog._user_agent()} ({CONTACT})", "Accept-Encoding": "gzip"}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{API}/{path}", data=payload, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        raw = r.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("answer too long")
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    d = json.loads(raw.decode("utf-8"))
    if not isinstance(d, dict) or "data" not in d:
        raise ValueError("unexpected answer")
    return d


def _time(text):
    """Unix time of an ISO 8601 time of the API."""
    return int(datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp())


def _row(r):
    """A report as kept in the file: [name, time, report, callsign, grid]."""
    return [str(r["name"]), _time(r["observation_time"]), str(r["report"]), str(r.get("callsign") or "")[:14],
            str(r.get("grid_square") or "")[:8]]


def _download(old, now):
    d = {"fetched": now, "cat_fetched": old.get("cat_fetched", 0), "cat": old.get("cat") or []}
    if not d["cat"] or now - d["cat_fetched"] > CATALOG_MAX_AGE_S:
        d["cat"] = [[str(s["name"]), str(s.get("display_name") or s["name"]), s.get("norad_cat_id")]
                    for s in _request("catalog.php")["data"]]
        d["cat_fetched"] = now
    rows, query = [], {"hours": HOURS, "limit": 500}
    for _ in range(PAGES_MAX):
        a = _request("reports.php?" + urllib.parse.urlencode(query))
        rows += [_row(r) for r in a["data"]]
        meta = a.get("meta") or {}
        if not meta.get("next_cursor"):
            break
        query = {"since": meta["since"], "limit": 500, "cursor": meta["next_cursor"]}
    d["reports"] = sorted(rows, key=lambda r: -r[1])
    return d


def _read():
    """The file into _state when another VFO (or we) wrote it; call with _lock held."""
    try:
        mtime = os.stat(PATH).st_mtime_ns
    except OSError:
        _state.update(mtime=None, d=None)
        return
    if _state["mtime"] != mtime:
        try:
            with open(PATH, encoding="utf-8") as f:
                d = json.load(f)
            if not all(k in d for k in ("fetched", "cat", "reports")):
                d = None
        except (OSError, ValueError, TypeError):
            d = None
        _state.update(mtime=mtime, d=d)


def _write(d):
    tmp = f"{PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, PATH)
    _state.update(mtime=os.stat(PATH).st_mtime_ns, d=d)


def _load():
    """The data, downloaded when old; call with _lock held. -> dict of _download() or None"""
    _read()
    now = time.time()
    d = _state["d"]
    if (d is None or now - d["fetched"] > REFRESH_S) and now - _state["last_try"] > RETRY_S:
        _state["last_try"] = now
        try:
            _write(_download(d or {}, now))
            _state.update(error="", last_try=0.0)
        except (OSError, ValueError, KeyError, TypeError) as e:
            _state["error"] = str(getattr(e, "reason", e))
    return _state["d"]


def name_keys(text):
    """Keys of a satellite name: "OSCAR 7 (AO-7)" -> {"OSCAR7", "AO7"}; leading zeros go (AO-07 = AO-7)."""
    keys = set()
    for part in re.split(r"[()/,&]", text.upper()):
        k = re.sub(r"[^A-Z0-9]+", "", re.sub(r"([A-Z])-?0+(\d)", r"\1\2", part))
        if len(k) >= 3:
            keys.add(k)
    return keys


def match(cat, sats):
    """{API name: NORAD number in our orbital elements}. Half of the AMSAT catalog has no number: those go by the name
    without its mode ("GRBBeta_[UHF_Digi]" -> GRBBeta), and only when exactly one satellite has it."""
    by_key = {}
    for norad, s in sats.items():
        for k in name_keys(s["name"]):
            by_key.setdefault(k, set()).add(norad)
    out = {}
    for name, _display, norad in cat:
        if norad in sats:
            out[name] = norad
        elif not norad:
            hits = set().union(*(by_key.get(k, set()) for k in name_keys(name.split("_[")[0])))
            hits.discard(moon.MOON_ID)
            if len(hits) == 1:
                out[name] = hits.pop()
    return out


def status(h, t, n):
    """One word for the counts: "heard", "tlm" (telemetry only), "not", "mixed" (at least as many did not hear it)."""
    if not h + t:
        return "not" if n else ""
    if n >= h + t:
        return "mixed"
    return "heard" if h else "tlm"


def _view(d):
    """{"sats": {norad: {...}}, "norad": {name: norad}} of the data, made again only when they or the elements change."""
    sats = sattrack.satellites()
    key = (_state["mtime"], id(sats), len(sats))
    if _state["view_key"] != key:
        norad_of = match(d["cat"], sats)
        out = {}
        for name, display, _n in d["cat"]:
            if name in norad_of:
                s = out.setdefault(norad_of[name], {"h": 0, "t": 0, "n": 0, "last": None, "names": []})
                s["names"].append([name, display])
        for name, t, report, _call, _grid in d["reports"]:
            s, kind = out.get(norad_of.get(name)), KIND.get(report)
            if s and kind:
                s[kind] += 1
                if kind != "n":
                    s["last"] = max(s["last"] or 0, t)
        for s in out.values():
            s["st"] = status(s["h"], s["t"], s["n"])
        _state.update(view={"sats": out, "norad": norad_of}, view_key=key)
    return _state["view"]


def load():
    """For the page: the status of each satellite of the AMSAT catalog that is in our orbital elements.
    {"sats": {norad: {"st", "h", "t", "n": counts, "last": time last heard, "names": [[API name, shown name]]}},
     "fetched", "error", "hours", "callsign": of our reports,
     "not_heard": this server can send NOT HEARD (one from before that key sent everything as Heard)}"""
    with _lock:
        d = _load()
        return {"sats": _view(d)["sats"] if d else {}, "fetched": d["fetched"] if d else None, "error": _state["error"],
                "hours": HOURS, "callsign": station.callsign(), "not_heard": True}


def reports(norad):
    """The last reports of one satellite, newest first."""
    with _lock:
        d = _load()
        if not d:
            return []
        norad_of = _view(d)["norad"]
        shown = {name: display for name, display, _n in d["cat"]}
        rows = [r for r in d["reports"] if norad_of.get(r[0]) == norad][:LIST_MAX]
    return [{"name": shown.get(n, n), "t": t, "report": rep, "call": call, "grid": grid} for n, t, rep, call, grid in rows]


def report_value(name, heard=True):
    """The crew of the ISS has a report value of its own."""
    return "Not Heard" if not heard else "Crew Active" if name.endswith("_[Crew]") else "Heard"


def submit(name, t, heard=True):
    """Sends our report of the satellite / mode `name` (API name), heard or not, at the unix time t. Returns the report sent;
    ValueError with the reason when it is refused, OSError when AMSAT cannot be reached."""
    me = station.load()
    if not me["callsign"]:
        raise ValueError("set your callsign in SETTINGS › STATION first")
    now = time.time()
    if not now - REPORT_MAX_AGE_S <= t <= now + 5:
        raise ValueError("the time of the report must be within the last 2 hours")
    with _lock:
        _read()
        if not _state["d"] or name not in {c[0] for c in _state["d"]["cat"]}:
            raise ValueError("this satellite is not in the AMSAT status list")
    t = int(min(t, now - 1))          # never in the future for the server
    body = {"name": name, "report": report_value(name, heard), "callsign": me["callsign"], "grid_square": me["locator"][:6],
            "observation_time": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        sent = _row(_request("reports.php", body)["data"])
    except urllib.error.HTTPError as e:
        try:
            reason = json.loads(e.read(10000).decode("utf-8"))["error"]["message"]
        except (OSError, ValueError, KeyError, TypeError):
            reason = f"HTTP {e.code}"
        raise ValueError(f"AMSAT refused the report: {reason}") from None
    with _lock:                       # into our copy at once; the same callsign in the same 15 minutes is a correction
        _read()
        d = _state["d"]
        if d:
            rest = [r for r in d["reports"] if not (r[0] == sent[0] and r[3] == sent[3] and r[1] // 900 == sent[1] // 900)]
            try:
                _write(dict(d, reports=sorted(rest + [sent], key=lambda r: -r[1])))
            except OSError:
                pass                  # it is sent; the next download brings it
    return {"name": sent[0], "t": sent[1], "report": sent[2], "call": sent[3], "grid": sent[4]}


def register(app, same_host, remote=lambda: ""):
    """remote() -> the host of a receiver at another place ("" = ours): no reports from such a VFO."""
    from flask import jsonify, request

    @app.route("/api/sat/amsat")
    def api_sat_amsat():
        """Status of the satellites from the AMSAT reports of the last 72 hours."""
        return jsonify(load())

    @app.route("/api/sat/amsat/reports", methods=["GET", "POST"])
    def api_sat_amsat_reports():
        """GET ?norad=: the last reports of a satellite. POST {"name", "t", "heard": bool}: sends our report
        (the HEARD and NOT HEARD keys)."""
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "a report can be sent only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            try:
                if not isinstance(body.get("heard"), bool):
                    raise ValueError("heard must be true or false")
                if remote():
                    raise ValueError(f"this VFO receives from {remote()}, not at your station: the report would carry your locator")
                return jsonify(submit(str(body["name"]), float(body["t"]), body["heard"]))
            except (KeyError, TypeError, ValueError) as e:
                return jsonify({"error": str(e)}), 400
            except OSError as e:
                return jsonify({"error": f"AMSAT did not answer: {getattr(e, 'reason', e)}"}), 502
        try:
            norad = int(request.args["norad"])
        except (KeyError, ValueError):
            return jsonify({"error": "norad must be a number"}), 400
        return jsonify({"reports": reports(norad)})
