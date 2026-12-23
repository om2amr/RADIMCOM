"""ADS-B receivers (the local FR24 receiver, any dump1090 / readsb box, the ADS-B decoder of an rtltcp-manager) as a
source of aircraft: their BaseStation (SBS-1) streams on TCP 30003. Several receivers: one connection each, the
aircraft joined by ICAO address into one list (an aircraft keeps the name of the receiver that heard it last, "src").

The Flightradar24 receiver of the station decodes ADS-B on its own antenna; its port 30003 sends one text line per
message ("MSG,3,…,ICAO,…,callsign,altitude,speed,track,lat,lon,vrate,squawk,alert,emergency,spi,ground"). Here the
lines become aircraft (like the ADS-B decoder makes them), with a trail of each one:

    FR24 receiver :30003 --SBS lines--> Fr24Feed (aircraft, trails) --> /api/fr24 (COMPOSITE map, SETTINGS › ADS-B RECEIVERS)
                                                                    +-> on_update(icao, fields) (the ADS-B decoder, FR24 ticked)

The SBS stream has no registration and type: they come from adsb.fi (net, _net_loop) – one area request around the
station every NET_AREA_EVERY_S while an aircraft is still unknown, /hex one by one for those it did not have. Only
the aircraft heard by the receiver get them; nothing from adsb.fi is added as an aircraft.

The settings are one for the station (data\\fr24.json: "receivers": [{id, name, host, port, on, auto, server, radar}];
the single receiver of older versions (host, port, on) becomes the first one, and the first one is also written in the
old keys). Receivers announced by an rtltcp-manager (a dongle running its ADS-B decoder) are added by auto_add(), on;
the user's tick is never changed afterwards. Every VFO server has its own Fr24Feed, but it holds the connections only
while somebody wants the data (a request in the last IDLE_S, or keep() says so), so usually only the server of the
open page is connected.
"""
import collections
import html
import json
import os
import re
import socket
import threading
import time
import urllib.request
import zlib

from flask import jsonify, request

from adsb import bearing, distance_km, net_lookup
from paths import data

CFG_FILE = data("fr24.json")
DEFAULT_PORT = 30003      # BaseStation (SBS-1) output of the ADS-B RECEIVER
IDLE_S = 60               # without a request this long (and without keep()) the connection is closed
RETRY_S = 5               # after a failed connection
STALE_S = 900             # an aircraft not heard for 15 min is dropped
TRAIL = 180               # trail points kept of each aircraft
TRAIL_EVERY_S = 10        # a new trail point at most this often (unless the squawk changes)
MAX_AIRCRAFT = 2000
WEB_EVERY_S = 300         # the status page of the receiver is read this often while connected
WEB_ROWS = (("radar", "FR24 radar code"), ("feeding", "FR24 feeding"), ("status", "Status"), ("uptime", "Uptime"),
            ("temp", "Temperature"), ("gps", "Antenna status"), ("sats", "Satellites used"), ("ac", "1090MHz aicraft"))
EMERG_SQ = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}
# Registration, type and model (the SBS stream has none) from adsb.fi: one area request around the station for all the
# aircraft at once, then one by one (/hex) only those the area answer did not have. Only while connected.
NET_AREA_URL = "https://opendata.adsb.fi/api/v2/lat/{:.4f}/lon/{:.4f}/dist/250"
NET_AREA_EVERY_S = 60     # the area request at most this often (and only while an aircraft is still unknown)
NET_GAP_S = 1.1           # adsb.fi allows 1 request per second
NET_AGAIN_S = 300         # an aircraft adsb.fi did not know (or no internet) is asked again after this time
NET_CACHE = 2000          # icao -> registration / type kept (also of aircraft gone for now), ~1.5 MB


def _num(s, kind=float):
    try:
        return kind(s) if s not in ("", None) else None
    except ValueError:
        return None


def parse_sbs(line):
    """One SBS line -> (icao, {fields}) or None. Only the fields the message carries are in the dict."""
    p = line.strip().split(",")
    if len(p) < 11 or p[0] != "MSG":
        return None
    icao = p[4].strip().upper()
    if len(icao) != 6 or icao.startswith("~"):
        return None
    try:
        int(icao, 16)
    except ValueError:
        return None
    p += [""] * (22 - len(p))
    f = {}
    if p[10].strip():
        f["flight"] = p[10].strip()
    alt = _num(p[11], lambda x: int(float(x)))
    if alt is not None:
        f["alt"] = alt
    gs = _num(p[12])
    if gs is not None:
        f["gs"] = gs
    trk = _num(p[13])
    if trk is not None:
        f["track"] = trk
    lat, lon = _num(p[14]), _num(p[15])
    if lat is not None and lon is not None and (lat or lon) and abs(lat) <= 90 and abs(lon) <= 180:
        f["lat"], f["lon"] = round(lat, 5), round(lon, 5)
    vr = _num(p[16], lambda x: int(float(x)))
    if vr is not None:
        f["vrate"] = vr
    sq = p[17].strip()
    if sq.isdigit() and len(sq) <= 4:
        f["squawk"] = sq.zfill(4)
    if p[18].strip() in ("-1", "1"):
        f["alert"] = True             # the squawk was changed (Mode S flight status "alert")
    if p[19].strip() in ("-1", "1"):
        f["emergency"] = "emergency"
    if p[20].strip() in ("-1", "1"):
        f["spi"] = True               # the pilot pressed IDENT
    if p[21].strip() in ("-1", "1", "0"):
        f["ground"] = p[21].strip() != "0"
    return icao, f


MAX_RECEIVERS = 16
NAME_MAX = 30


def parse_addr(host, port=None):
    """The address as typed or copied from the browser: "http://192.168.1.10/" or "192.168.1.10:30003" will do."""
    host = re.sub(r"^\w+://", "", str(host or "").strip()).split("/")[0]
    if re.fullmatch(r"[^:]+:\d+", host):
        host, port = host.split(":")
    port = int(port or DEFAULT_PORT)
    if not 0 < port < 65536:
        raise ValueError("the port must be 1–65535")
    if host and not re.fullmatch(r"[A-Za-z0-9_.\-\[\]:]{1,253}", host):
        raise ValueError(f"bad address: {host}")
    return host, port


def _clean_rx(r, i):
    host, port = parse_addr(r.get("host"), r.get("port"))
    name = re.sub(r"\s+", " ", str(r.get("name") or "")).strip()[:NAME_MAX]
    return {"id": re.sub(r"[^A-Za-z0-9_-]", "", str(r.get("id") or ""))[:24] or f"r{i + 1}",
            "name": name or ("FR24" if i == 0 and not r.get("auto") else host or f"Receiver {i + 1}"),
            "host": host, "port": port, "on": bool(r.get("on", True)), "auto": bool(r.get("auto")),
            "server": str(r.get("server") or "")[:64], "radar": str(r.get("radar") or "")[:16]}


def load_cfg():
    """-> [receiver, …]. Older versions kept one receiver as {host, port, on, radar}: it becomes the first."""
    try:
        with open(CFG_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    rx = d.get("receivers")
    if not isinstance(rx, list):
        rx = [{"id": "r1", "name": "FR24", "host": d.get("host"), "port": d.get("port"), "on": d.get("on", True),
               "radar": d.get("radar")}] if str(d.get("host") or "").strip() else []
    out, ids = [], set()
    for i, r in enumerate(rx[:MAX_RECEIVERS]):
        if not isinstance(r, dict):
            continue
        try:
            c = _clean_rx(r, i)
        except (ValueError, TypeError):
            continue
        while c["id"] in ids:
            c["id"] += "x"
        ids.add(c["id"])
        out.append(c)
    return out


def _conn(c):
    """What the connection depends on (a new radar code or name alone does not reconnect)."""
    return c["host"], c["port"], c["on"]


def save_cfg(rx):
    first = rx[0] if rx else {}
    d = {"receivers": rx,
         # the first receiver also in the keys of older versions (a downgrade keeps it)
         "host": first.get("host", ""), "port": first.get("port", DEFAULT_PORT), "on": first.get("on", False),
         "radar": first.get("radar", "")}
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=2)
    os.replace(tmp, CFG_FILE)


def auto_list(cfg, server, host, port, name):
    """A receiver announced by an rtltcp-manager (its ADS-B decoder runs): added once, on. Its tick is the user's
    from then on; the address follows the server. The new list, None when nothing changes. The same receiver is also one
    known by its name ("raspberrypi.local") when the address comes now, and the other way round."""
    from rtltcp import ip_of
    for r in cfg:
        if r.get("auto") and r.get("server") == server:
            if (r["host"], r["port"]) == (host, port):
                return None
            return [dict(x, host=host, port=port) if x is r else dict(x) for x in cfg]
        if r["port"] == port and ip_of(r["host"]) == ip_of(host):
            return None                            # the user has it already
    if len(cfg) >= MAX_RECEIVERS:
        return None
    return [dict(x) for x in cfg] + [_clean_rx({"id": f"a{zlib.crc32(server.encode()) % 10 ** 6}", "name": name,
                                                "host": host, "port": port, "on": True, "auto": True,
                                                "server": server}, len(cfg))]


MSG_KEEP = 300          # newest single messages kept per receiver (MESSAGES of the COMPOSITE DECODER)
SBS_KINDS = {"1": "Identification", "2": "Surface position", "3": "Airborne position", "4": "Velocity",
             "5": "Altitude", "6": "Squawk", "7": "Air-to-air", "8": "All-call"}


def sbs_text(f):
    """The fields of one SBS message as one short line."""
    out = []
    for k, fmt in (("flight", "{}"), ("alt", "{} ft"), ("gs", "{:.0f} kt"), ("track", "{:.0f}\u00b0"),
                   ("vrate", "{:+d} ft/min"), ("squawk", "squawk {}")):
        if k in f:
            out.append(fmt.format(f[k]))
    if "lat" in f:
        out.append(f"{f['lat']:.4f}, {f['lon']:.4f}")
    if f.get("ground"):
        out.append("on ground")
    return " \u00b7 ".join(out)


class _Rx:
    """The connection state of one receiver."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.status, self.error, self.connected_since = "off", "", None
        self.count, self.rate = 0, 0.0
        self._rate_n, self._rate_t = 0, time.monotonic()
        self.web, self._web_t = {}, -1e9
        self._sock = None
        self._reset = False
        self.gone = False
        self.msgs = collections.deque(maxlen=MSG_KEEP)   # (running number, time, icao, SBS type, fields)

    def close(self):
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass


class Fr24Feed:
    own = None                     # community_out.py: told each line of each receiver

    def __init__(self, station=None, keep=None):
        self.station = station or (lambda: None)   # () -> (lat, lon) of the station or None
        self.keep = keep or (lambda: False)        # () -> True while a user of the data needs the connection without asking
        self.on_update = None                      # on_update(icao, fields, now) for each message (the ADS-B decoder)
        self.lock = threading.Lock()
        self.aircraft = {}
        self.msg_run, self._msg_n = int(time.time() * 1000), 0   # a new run = the numbers start again
        self.rx = {}                               # id -> _Rx (one connection thread each)
        self.cfg = []
        self._wanted = 0.0
        self._net = {}                             # icao -> {"reg", "type", "desc", "src"} from adsb.fi (NET_CACHE)
        self._net_ask = {}                         # icao -> time.time() of the last /hex request that found nothing
        self._area_t = 0.0                         # time.time() of the last area answer
        self._cfg_mtime = self._mtime()
        self._apply(load_cfg())
        threading.Thread(target=self._watch, name="fr24-cfg", daemon=True).start()
        threading.Thread(target=self._net_loop, name="fr24-net", daemon=True).start()

    # ---------- settings and users ----------

    @staticmethod
    def _mtime():
        try:
            return os.path.getmtime(CFG_FILE)
        except OSError:
            return 0.0

    def set_cfg(self, host, port, on):
        """The single receiver of older versions (POST /api/fr24 {host, port, on}): the first of the list."""
        host, port = parse_addr(host, port)
        rx = [dict(r) for r in self.cfg]
        if rx:
            rx[0].update(host=host, port=port, on=bool(on), radar=rx[0]["radar"] if host == rx[0]["host"] else "")
        elif host:
            rx = [{"id": "r1", "name": "FR24", "host": host, "port": port, "on": bool(on)}]
        self.set_receivers(rx)

    def set_receivers(self, lst):
        """POST /api/fr24/receivers: the whole list [{id?, name, host (or host:port), port?, on}, …]."""
        if not isinstance(lst, list) or len(lst) > MAX_RECEIVERS:
            raise ValueError(f"at most {MAX_RECEIVERS} receivers")
        old = {r["id"]: r for r in self.cfg}
        out, ids = [], set()
        for i, r in enumerate(lst):
            if not isinstance(r, dict):
                raise ValueError("bad receiver")
            prev = old.get(str(r.get("id") or ""), {})
            c = _clean_rx(dict(prev, **r), i)
            if not c["host"]:
                raise ValueError(f"receiver {c['name']}: no address")
            if prev and prev.get("host") == c["host"]:
                c["radar"] = prev.get("radar", "")
            while c["id"] in ids or (not r.get("id") and c["id"] in old):
                c["id"] = f"r{int(time.time() * 1000) % 10 ** 9}{len(ids)}"
            ids.add(c["id"])
            out.append(c)
        self._save(out)

    def auto_add(self, server, host, port, name):
        """A receiver announced by an rtltcp-manager (auto_list). True when the list changed."""
        rx = auto_list(self.cfg, server, host, port, name)
        if rx is None:
            return False
        self._save(rx)
        return True

    def _save(self, rx):
        rx = [_clean_rx(r, i) for i, r in enumerate(rx)]
        save_cfg(rx)
        self._cfg_mtime = self._mtime()
        self._apply(rx)

    def _apply(self, rx):
        """New settings: a thread for each new receiver, the changed ones reconnect, the removed ones stop."""
        self.cfg = rx
        new = {r["id"]: r for r in rx}
        for rid, x in list(self.rx.items()):
            c = new.get(rid)
            if c is None:
                x.gone = True
                x.close()
                del self.rx[rid]
                self._forget(rid)
            elif _conn(c) != _conn(x.cfg):
                x.cfg = c
                x.web, x._web_t = {}, -1e9
                x._reset = True
                x.close()
                self._forget(rid)
            else:
                x.cfg = c
        for rid, c in new.items():
            if rid not in self.rx:
                x = self.rx[rid] = _Rx(c)
                threading.Thread(target=self._loop, args=(x,), name=f"fr24-sbs-{rid}", daemon=True).start()

    def _forget(self, rid):
        """The aircraft only this receiver had."""
        with self.lock:
            for k in [k for k, a in self.aircraft.items() if a.get("_rx") == rid]:
                del self.aircraft[k]

    def want(self):
        self._wanted = time.monotonic()

    def _needed(self, x):
        if x.gone or not x.cfg["on"] or not x.cfg["host"]:
            return False
        if time.monotonic() - self._wanted < IDLE_S:
            return True
        try:
            return bool(self.keep())
        except Exception:
            return False

    # ---------- the connection ----------

    def _watch(self):
        while True:
            time.sleep(1)
            m = self._mtime()
            if m != self._cfg_mtime:              # changed by the server of another VFO
                self._cfg_mtime = m
                self._apply(load_cfg())
            self._drop_stale()

    def _loop(self, x):
        while not x.gone:
            if not self._needed(x):
                x.status = "off" if not (x.cfg["on"] and x.cfg["host"]) else "idle"
                x.connected_since = None
                time.sleep(1)
                continue
            x._reset = False
            self._run(x, x.cfg["host"], x.cfg["port"])
            if not x._reset:
                time.sleep(RETRY_S)

    def _run(self, x, host, port):
        x.status = "connecting"
        try:
            s = socket.create_connection((host, port), timeout=5)
        except OSError as e:
            x.status, x.error = "error", f"{host}:{port}: {e}"
            return
        s.settimeout(30)
        x._sock = s
        x.status, x.error, x.connected_since = "connected", "", time.time()
        buf = b""
        last_check = time.monotonic()
        try:
            while x._sock is s:
                chunk = s.recv(65536)
                if not chunk:
                    raise OSError("the receiver closed the connection")
                buf += chunk
                *lines, buf = buf.split(b"\n")
                now = time.time()
                for ln in lines:
                    line = ln.decode("ascii", "replace")
                    r = parse_sbs(line)
                    if r:
                        self._take(x, r[0], r[1], now)
                        with self.lock:
                            self._msg_n += 1
                            x.msgs.append((self._msg_n, now, r[0], line.split(",", 2)[1], r[1]))
                mono = time.monotonic()
                if mono - x._rate_t >= 5:
                    x.rate = x._rate_n / (mono - x._rate_t)
                    x._rate_n, x._rate_t = 0, mono
                if mono - last_check >= 1:
                    last_check = mono
                    if not self._needed(x):
                        break
                    if mono - x._web_t >= WEB_EVERY_S and not x.cfg.get("auto"):   # a Pi decoder has no page
                        x._web_t = mono
                        threading.Thread(target=self._read_web, args=(x, host), name="fr24-web", daemon=True).start()
        except OSError as e:
            if x._sock is s:
                x.status, x.error = "error", f"{host}:{port}: {e}"
        finally:
            if x._sock is s:
                x.close()
            x.connected_since = None
            if x.status == "connected":
                x.status = "idle"

    def _read_web(self, x, host):
        """The status page of the FR24 receiver (http://host/): its table "<tr><th>name</th><td>value</td></tr>" gives
        the radar code of the station (F-xxxx / T-xxxx) and a few lines of its state. Not the IPs and the MAC."""
        try:
            req = urllib.request.Request(f"http://{host}/", headers={"User-Agent": "RADIMCOM"})
            with urllib.request.urlopen(req, timeout=5) as r:
                page = r.read(200000).decode("utf-8", "replace")
        except Exception:
            return                        # a box without the page (plain dump1090): only the SBS stream
        rows = {html.unescape(k).strip(): html.unescape(re.sub(r"<[^>]*>", "", v)).strip()
                for k, v in re.findall(r"<th>(.*?)</th>\s*<td>(.*?)</td>", page, re.S)}
        if host == x.cfg["host"] and not x.gone:
            x.web = {k: rows[n] for k, n in WEB_ROWS if rows.get(n)}
            if x.web.get("radar") and x.web["radar"] != x.cfg.get("radar"):
                # kept in data\fr24.json: the name of the source is known also before the first connection
                rx = [dict(r, radar=x.web["radar"]) if r["id"] == x.cfg["id"] else dict(r) for r in self.cfg]
                try:
                    self._save(rx)
                except OSError:
                    pass

    # ---------- aircraft ----------

    def _take(self, x, icao, f, now):
        if self.own is not None:
            self.own(x.cfg, icao, f, now)
        x.count += 1
        x._rate_n += 1
        with self.lock:
            a = self.aircraft.get(icao)
            if a is None:
                if len(self.aircraft) >= MAX_AIRCRAFT:
                    del self.aircraft[min(self.aircraft, key=lambda k: self.aircraft[k]["last"])]
                a = {"icao": icao, "flight": "", "alt": None, "gs": None, "track": None, "vrate": None, "squawk": "",
                     "emergency": "", "ground": False, "lat": None, "lon": None, "pos_time": None, "dist_km": None, "az": None,
                     "first": now, "last": now, "n": 0, "net": self._net.get(icao), "_trail": collections.deque(maxlen=TRAIL)}
                self.aircraft[icao] = a
            a["n"] += 1
            a["last"] = now
            a["_rx"], a["src"] = x.cfg["id"], x.cfg["name"]
            for k in ("flight", "alt", "gs", "track", "vrate", "ground"):
                if k in f:
                    a[k] = f[k]
            if "squawk" in f:
                a["squawk"] = f["squawk"]
                a["emergency"] = EMERG_SQ.get(f["squawk"], "")
            if f.get("emergency") and not a["emergency"]:
                a["emergency"] = f["emergency"]
            if "lat" in f:
                a["lat"], a["lon"], a["pos_time"] = f["lat"], f["lon"], now
                qth = self.station()
                if qth:
                    a["dist_km"] = round(distance_km(qth[0], qth[1], f["lat"], f["lon"]), 1)
                    a["az"] = round(bearing(qth[0], qth[1], f["lat"], f["lon"]))
                tr = a["_trail"]
                sq = a["squawk"] if a["squawk"] in EMERG_SQ else ""
                if not tr or now - tr[-1][2] >= TRAIL_EVERY_S or (len(tr[-1]) > 3) != bool(sq):
                    tr.append([f["lat"], f["lon"], round(now, 1)] + ([sq] if sq else []))
            net = a["net"]
        cb = self.on_update
        if cb:
            try:
                cb(icao, dict(f, net=net) if net else dict(f), now)
            except Exception:
                pass

    def _drop_stale(self):
        now = time.time()
        with self.lock:
            for k in [k for k, a in self.aircraft.items() if now - a["last"] > STALE_S]:
                del self.aircraft[k]

    # ---------- registration, type and model from adsb.fi ----------

    def _net_put(self, icao, info):
        """Under the lock: the info into the cache and into the aircraft."""
        self._net.pop(icao, None)
        self._net[icao] = info
        while len(self._net) > NET_CACHE:
            del self._net[next(iter(self._net))]
        a = self.aircraft.get(icao)
        if a is not None:
            a["net"] = info

    def _net_area(self, qth):
        """One request for all the aircraft adsb.fi sees within 250 NM of the station. True when it answered."""
        try:
            req = urllib.request.Request(NET_AREA_URL.format(qth[0], qth[1]), headers={"User-Agent": "RADIMCOM"})
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.load(r)
        except Exception:
            return False                  # no internet, adsb.fi down or rate limited: tried again later
        ac = d.get("ac") or d.get("aircraft") or []
        with self.lock:
            for x in ac:
                icao = str(x.get("hex") or "").upper()
                if len(icao) != 6 or icao.startswith("~"):
                    continue
                # also an empty one (adsb.fi has no type for it): not asked again
                self._net_put(icao, {"reg": x.get("r", ""), "type": x.get("t", ""), "desc": x.get("desc", ""), "src": "adsb.fi"})
            self._area_t = time.time()
        return True

    def _net_loop(self):
        area_mono = -1e9
        while True:
            time.sleep(NET_GAP_S)
            if not any(x.status == "connected" for x in list(self.rx.values())):
                continue
            now = time.time()
            with self.lock:
                todo = [(k, a["first"]) for k, a in self.aircraft.items() if a["net"] is None]
            if not todo:
                continue
            qth = self.station()
            if qth and time.monotonic() - area_mono >= NET_AREA_EVERY_S:
                area_mono = time.monotonic()
                if self._net_area(qth):
                    continue
            # one by one: only those already there at the last area answer (a new one waits for the next area request)
            todo = [k for k, first in todo if (first < self._area_t or not qth) and now - self._net_ask.get(k, 0) >= NET_AGAIN_S]
            if not todo:
                continue
            icao = min(todo, key=lambda k: self._net_ask.get(k, 0))
            self._net_ask[icao] = now
            info = net_lookup(icao)
            if info and info.get("found"):
                with self.lock:
                    self._net_put(icao, {"reg": info.get("reg", ""), "type": info.get("type", ""), "desc": info.get("desc", ""),
                                         "src": info.get("src", "adsb.fi")})
                self._net_ask.pop(icao, None)
            if len(self._net_ask) > NET_CACHE:
                self._net_ask = {k: t for k, t in self._net_ask.items() if now - t < NET_AGAIN_S}

    def info(self):
        """The receivers, and in the keys of older versions the whole: the first receiver in use (host, port, radar,
        web), on = any in use, status = connected when any is, count / rate / aircraft of all together."""
        with self.lock:
            n = len(self.aircraft)
            npos = sum(1 for a in self.aircraft.values() if a["lat"] is not None)
            per = {}
            for a in self.aircraft.values():
                k = a.get("_rx")
                p = per.setdefault(k, [0, 0])
                p[0] += 1
                p[1] += a["lat"] is not None
        rxs = []
        for c in self.cfg:
            x = self.rx.get(c["id"])
            st = x.status if x else "off"
            rxs.append({"id": c["id"], "name": c["name"], "host": c["host"], "port": c["port"], "on": c["on"],
                        "auto": c["auto"], "server": c["server"], "status": st, "error": x.error if x else "",
                        "since": x.connected_since if x else None, "count": x.count if x else 0,
                        "rate": round(x.rate, 1) if x else 0.0, "aircraft": per.get(c["id"], [0, 0])[0],
                        "with_pos": per.get(c["id"], [0, 0])[1],
                        "radar": (x.web.get("radar") if x else "") or c.get("radar", ""), "web": dict(x.web) if x else {}})
        used = [r for r in rxs if r["on"] and r["host"]]
        first = used[0] if used else (rxs[0] if rxs else {"host": "", "port": DEFAULT_PORT, "radar": "", "web": {}})
        sts = [r["status"] for r in used]
        status = "connected" if "connected" in sts else "error" if sts and all(s == "error" for s in sts) else \
            "connecting" if "connecting" in sts else "idle" if used else "off"
        return {"host": first["host"] if used else "", "port": first["port"], "on": bool(used), "status": status,
                "error": "; ".join(f"{r['name']}: {r['error']}" for r in used if r["error"]),
                "since": min([r["since"] for r in used if r["since"]] or [None]) if used else None,
                "count": sum(r["count"] for r in rxs), "rate": round(sum(r["rate"] for r in rxs), 1),
                "aircraft": n, "with_pos": npos, "radar": first.get("radar", ""), "web": first.get("web", {}),
                "receivers": rxs}

    def messages(self, after=0):
        """(number of the newest message, the kept messages numbered above after)."""
        with self.lock:
            out = [{"n": n, "time": round(t, 2), "icao": icao, "df": "", "level": None, "hex": "",
                    "kind": SBS_KINDS.get(kind, "Message"), "text": sbs_text(f), "src": x.cfg["name"]}
                   for x in list(self.rx.values()) for n, t, icao, kind, f in x.msgs if n > after]
            last = self._msg_n
        out.sort(key=lambda m: m["n"])
        return last, out

    def aircraft_list(self, since=0.0):
        """The aircraft with their trail points newer than since (all of them for 0): a page asking every few seconds
        gets only the new points and joins them itself."""
        with self.lock:
            out = []
            for a in sorted(self.aircraft.values(), key=lambda x: -x["last"]):
                d = {k: v for k, v in a.items() if not k.startswith("_")}   # "src": the receiver that heard it last
                d["trail"] = [p for p in a["_trail"] if p[2] > since]
                out.append(d)
            return out


def register(app, feed):
    @app.route("/api/fr24", methods=["GET"])
    def api_fr24():
        """State of the ADS-B RECEIVER; with ?ac=1 also its aircraft (trail points newer than ?since=). Every request
        keeps the connection up for IDLE_S, except ?peek=1 (the page asks only for the radar code)."""
        if not request.args.get("peek"):
            feed.want()
        d = feed.info()
        d["t"] = round(time.time(), 1)
        if request.args.get("ac"):
            try:
                since = float(request.args.get("since") or 0)
            except ValueError:
                since = 0.0
            d["aircraft"] = feed.aircraft_list(since)
        if request.args.get("msgs") is not None:
            try:
                after = int(request.args.get("msgs") or 0)
            except ValueError:
                after = 0
            d["msg_n"], d["messages"] = feed.messages(after)
            d["msg_run"] = feed.msg_run
        return jsonify(d)

    @app.route("/api/fr24/receivers", methods=["POST"])
    def api_fr24_receivers():
        """SETTINGS › ADS-B RECEIVERS: {"receivers": [{id?, name, host, port?, on}, …]} for the whole station."""
        j = request.get_json(force=True) or {}
        try:
            feed.set_receivers(j.get("receivers"))
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        feed.want()
        return jsonify(feed.info())

    @app.route("/api/fr24", methods=["POST"])
    def api_fr24_set():
        """Older API: {"host", "port", "on"} of the first receiver (data\\fr24.json)."""
        j = request.get_json(force=True) or {}
        try:
            feed.set_cfg(j.get("host", ""), j.get("port") or DEFAULT_PORT, j.get("on", True))
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        feed.want()
        return jsonify(feed.info())
