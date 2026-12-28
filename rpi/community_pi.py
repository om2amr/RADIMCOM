#!/usr/bin/env python3
"""RADIMCOM community mode of the rtltcp manager (1.5.1): OPTIONAL, OFF by default.

Shares decoded data of this server (ADS-B, ISM, radiosondes) and its state with the community MQTT server of RADIMCOM
(protocol v1, see poznamky_community.md), and (only when "ctl_enabled" is set) accepts a short list of commands from it.
Next to rtltcp_manager.py; the manager works without this file. Standard library only (MQTT 3.1.1 written here, ssl
from the standard library for TLS: no package on a Pi 1).

It is independent of the LAN MQTT of the manager (class Mqtt: radimcom/v1/local/rtltcp/<host>/... (never sent here), commands, Home Assistant, the
local broker): the LOCAL BRANCH IS NEVER SENT TO THE COMMUNITY. Nothing runs while "on" is false: no thread works, no
socket is open, the hooks of the manager return at once.

Settings /etc/rtltcp/community.json (mode 600): {"on": false, "server", "port" (8883 with TLS), "tls", "tls_verify",
"user", "password", "userid", "grid6" | "loc": {"lat", "lon"}, "prec": exact|grid6|grid4|hidden (default grid6),
"decoders": [] (adsb | ism | sonde; default none), "ctl_enabled": false}. GET /community shows them without the password,
POST /community changes them.

Topics (QoS 0 data, QoS 1 state), all below this device, <D> = radimcom/v1/community/<u>/device/Pi-<h>
(<u> = userid, <h> = host name of this server: letters, digits, _ -):
    <D>/dec/adsb              every 10 s: the aircraft that changed, in one message {"ac": [...]}, one message per dongle
    <D>/dec/ism               one message of rtl_433 each (the same one is not sent twice within a minute)
    <D>/dec/sonde             one frame per sonde and 5 s
        envelope: {v, id (UUID), ts (ISO UTC), uid, sw, loc (by "prec"), vfo "<h>.<dongle>", dev "rtl_tcp", freq_hz, dec, data}
    <D>/station-state         state (retained, QoS 1): who, where, vfos[]; at start, at a change, every 5 min
    <D>/status                online / offline (retained, QoS 1, last will)
    <D>/cmd/<verb>            (only with ctl_enabled) commands, JSON; answer: <D>/cmd/ack
        start | stop   {"serial", "target": "server" (default: the dongle is served or not) | "decoder", "decoder": adsb|ism|sonde}
        set            {"serial", "gain" (-10..50, -10 = AGC), "preset" (ISM) | "freq_hz" (sonde 400..406.5 MHz, 0 = search; ISM: a preset)}
        status         the state is published again
    Nothing else is run: no reboot, no power off, no update, no shell. Retained commands are ignored; at most 6 a 10 s.
CW, RTTY, POCSAG, SSTV, WEFAX, DAB, DSD and satellites are never sent (this server has no such decoder and none can be
enabled here).

1.5.5 LISTEN (as community_vfo.py of RADIMCOM): a dongle served by RADIMCOM's own SpyServer with "community" ticked may be
listened to by members. Its station-state row is named by a letter (A, B …: a member asks for <D>/vfo/<letter>/req/<who>, the
answer goes to .../ans/<who>); the ticket comes from spyshare_pi.py. It needs "api_server" and "api_token" of the account
(sent by RADIMCOM, ALLOW LISTEN): the community server checks the port and, for a VIP member, joins both over its relay.
Nothing of this runs without a token and a shared dongle."""

import calendar
import collections
import copy
import json
import os
import re
import socket
import threading
import time
import urllib.request
import uuid

COMMUNITY_FILE = "/etc/rtltcp/community.json"
ADSB_DIR = "/dev/shm/rtltcp-adsb"
DECODERS = ("adsb", "ism", "sonde")                  # the only ones that can be switched on
KIND = {"adsb": "adsb", "ism": "rtl433", "sonde": "sonde"}      # decoder -> the server kind of a dongle
PRECS = ("exact", "grid6", "grid4", "hidden")
QUEUE_MAX = 1000
# 1.5.4: how often data is sent, in seconds: (default, lowest, highest). The community server may change them with a retained
# message {"v": 1, "rates": {...}} on <TOP>/sys/config; a value outside the limits is moved to the nearest one
RATES = {"adsb_s": (10, 5, 300),         # the changed aircraft
         "sonde_s": (5, 2, 300),         # one frame of a sonde
         "ism_repeat_s": (60, 10, 3600), # the same ISM packet again
         "state_s": (300, 60, 300)}      # station-state; a station silent for 10 min counts as offline
ISM_VARIABLE = ("time", "rssi", "snr", "noise", "freq", "freq1", "freq2", "mic", "mod", "protocol", "raw")   # differ between two receptions of one packet
TOP = "radimcom/v1/community"
# What was sent once is not sent again (all decoders, the future ones too: add a row here and pass the data through fresh()).
# decoder: (fields that name the object, always in the message; fields that go along but are no news by themselves)
FIELDS = {"adsb": (("icao",), ("n", "level")),
          "sonde": (("serial", "type", "freq_hz"), ()),
          "ism": (("model", "id", "channel"), ISM_VARIABLE)}
FORGET_S = 600                          # an object not heard this long is new again: it is sent whole
# the whole object again this often also when nothing changed: a receiver that started listening later needs it
# (an aircraft below the 60 s a receiver keeps a silent one)
REFRESH_S = {"adsb": 50, "sonde": 60, "ism": 600}
STATION_FIELDS = ("dist_km", "dist", "az", "el", "bearing", "distance", "azimuth", "elevation")   # tell the place of the station


UID_RE = re.compile(r"[A-Za-z0-9_]{2,16}-\d{4}")
PORTS_S, PORTS_BAD_S = 1800, 300        # the port check of the community server: all right / not reachable
MAX_AGE_S, PER_MIN, ALL_PER_MIN = 300, 6, 60     # LISTEN requests, as community_vfo.py


def lan_ip():
    """The address of this Pi on its own network ("" = none); nothing is sent."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return ""


def _len(n):
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _str(s):
    b = s.encode("utf-8")
    return len(b).to_bytes(2, "big") + b


def _iso(t=None):
    t = time.time() if t is None else t
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int((t % 1) * 1000)


def grid_center(g):
    """Maidenhead locator of 4 or 6 characters -> (lat, lon) of its centre, or None."""
    g = (g or "").strip().upper()
    if not re.fullmatch(r"[A-R]{2}[0-9]{2}([A-X]{2})?", g):
        return None
    lon = (ord(g[0]) - 65) * 20 + int(g[2]) * 2 - 180
    lat = (ord(g[1]) - 65) * 10 + int(g[3]) - 90
    if len(g) == 6:
        return (lat + (ord(g[5]) - 65) / 24 + 1 / 48, lon + (ord(g[4]) - 65) / 12 + 1 / 24)
    return (lat + 0.5, lon + 1.0)


def grid_of(lat, lon, n=6):
    lon, lat = lon + 180, lat + 90
    g = chr(65 + int(lon // 20)) + chr(65 + int(lat // 10)) + str(int(lon % 20 // 2)) + str(int(lat % 10))
    if n == 6:
        g += chr(65 + int(lon % 2 * 12)) + chr(65 + int(lat % 1 * 24))
    return g


def clean_userid(v):
    v = str(v or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", v):
        raise ValueError("userid: 3-40 letters, digits, _ or - (like Dano-1459)")
    return v


class Community:
    def __init__(self, mgr, version, host_fn, consts=None):
        self.mgr, self.version, self.host_fn = mgr, version, host_fn
        self.ism_presets = (consts or {}).get("ISM_PRESETS", {})
        self.cfg = self.load()
        self.active = False                     # connected and something to send: the hooks of the manager look only at this
        self.q = collections.deque(maxlen=QUEUE_MAX)     # the oldest message goes when the server is slow: a decoder never waits
        self.state = {"status": "off", "error": "", "since": None, "tx": 0, "dropped": 0, "commands": 0}
        self.gen = 0
        self.wake = threading.Event()
        self.dirty = True                       # the state is published again
        self.sonde_at, self.ism_at = {}, {}
        self.sent = {}                          # (decoder, dongle, object) -> [values already sent, last heard]
        self.rates = {k: v[0] for k, v in RATES.items()}
        self.adsb_at = {}                       # when each ADS-B dongle was last summed up
        self.cmd_times = collections.deque(maxlen=6)
        self.pid = 0
        self.ports, self.ports_at, self.ip, self.relay, self.ports_err = {}, None, "", False, ""      # LISTEN: the port check
        self.checking, self.seen, self.listen_sig = False, [], ""

    # ---- settings ----
    @staticmethod
    def load():
        try:
            with open(COMMUNITY_FILE) as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        tls = bool(d.get("tls"))
        try:
            port = int(d.get("port") or (8883 if tls else 1883))
        except (TypeError, ValueError):
            port = 8883 if tls else 1883
        loc = d.get("loc") if isinstance(d.get("loc"), dict) else {}
        try:
            loc = {"lat": round(float(loc["lat"]), 5), "lon": round(float(loc["lon"]), 5)} \
                if -90 <= float(loc.get("lat")) <= 90 and -180 <= float(loc.get("lon")) <= 180 else {}
        except (TypeError, ValueError, KeyError):
            loc = {}
        return {"on": bool(d.get("on", False)), "server": str(d.get("server") or "").strip()[:200], "port": port, "tls": tls,
                "tls_verify": bool(d.get("tls_verify", True)), "ca": str(d.get("ca") or "")[:300],
                "user": str(d.get("user") or "")[:100], "password": str(d.get("password") or "")[:200],
                "userid": str(d.get("userid") or "")[:40], "grid6": str(d.get("grid6") or "").upper()[:6], "loc": loc,
                "prec": d.get("prec") if d.get("prec") in PRECS else "grid6",
                "decoders": [x for x in (d.get("decoders") or []) if x in DECODERS] if isinstance(d.get("decoders"), list) else [],
                "ctl_enabled": bool(d.get("ctl_enabled", False)),
                "api_server": str(d.get("api_server") or "").strip().rstrip("/")[:200], "api_token": str(d.get("api_token") or "")[:200],
                "blocked": [x for x in (d.get("blocked") or [])[-500:] if isinstance(x, str) and UID_RE.fullmatch(x)]
                if isinstance(d.get("blocked"), list) else [],
                "letters": {str(k)[:64]: v for k, v in d["letters"].items() if isinstance(v, str) and re.fullmatch("[A-Z]", v)}
                if isinstance(d.get("letters"), dict) else {}}

    def public(self):
        c = dict(self.cfg, password="", has_password=bool(self.cfg["password"]), api_token="",
                 has_token=bool(self.cfg["api_token"]), listen_error=self.ports_err, host=self.host(), available=True,
                 loc_sent=self.loc(), topics=self.topics(), rates=dict(self.rates))
        return dict(c, **{"state": dict(self.state, queued=len(self.q))})

    def topics(self):
        dev = self.device()
        return {"data": [f"{dev}/dec/{d}" for d in self.cfg["decoders"]], "state": f"{dev}/station-state",
                "status": f"{dev}/status", "ctl": f"{dev}/cmd/#" if self.cfg["ctl_enabled"] else ""}

    def set(self, j):
        """POST /community. An empty password keeps the stored one."""
        if not isinstance(j, dict):
            return 400, {"error": "settings expected"}
        new = dict(self.cfg)
        try:
            for k in ("on", "tls", "tls_verify", "ctl_enabled"):
                if k in j:
                    new[k] = bool(j[k])
            for k, n in (("server", 200), ("user", 100), ("ca", 300)):
                if k in j:
                    new[k] = str(j[k] or "").strip()[:n]
            if j.get("password"):
                new["password"] = str(j["password"])[:200]
            if j.get("clear_password"):
                new["password"] = ""
            if "userid" in j:
                new["userid"] = clean_userid(j["userid"]) if j["userid"] else ""
            if "port" in j:
                new["port"] = int(j["port"] or (8883 if new["tls"] else 1883))
                if not 1 <= new["port"] <= 65535:
                    raise ValueError("bad port")
            if "grid6" in j:
                g = str(j["grid6"] or "").strip().upper()
                if g and not grid_center(g):
                    raise ValueError("grid6: a Maidenhead locator like JN88WQ")
                new["grid6"] = g
            if "loc" in j:
                if j["loc"]:
                    lat, lon = float(j["loc"]["lat"]), float(j["loc"]["lon"])
                    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        raise ValueError("loc out of range")
                    new["loc"] = {"lat": round(lat, 5), "lon": round(lon, 5)}
                else:
                    new["loc"] = {}
            if "prec" in j:
                if j["prec"] not in PRECS:
                    raise ValueError("prec must be " + ", ".join(PRECS))
                new["prec"] = j["prec"]
            if "decoders" in j:
                dec = j["decoders"]
                if not isinstance(dec, list) or not all(x in DECODERS for x in dec):
                    raise ValueError("decoders: only " + ", ".join(DECODERS) + " can be shared")
                new["decoders"] = list(dict.fromkeys(dec))
            # LISTEN: the token goes only where it was sent for: another server or account drops it
            if any(new[k] != self.cfg[k] for k in ("server", "userid")):
                new["api_token"] = ""
            if "api_server" in j:
                a = str(j["api_server"] or "").strip().rstrip("/")[:200]
                if a and not re.match(r"https://|http://(127\.0\.0\.1|localhost)[:/]", a + "/"):
                    raise ValueError("the address of the community server must start with https://")
                if a != new["api_server"]:
                    new["api_token"] = ""
                new["api_server"] = a
            if j.get("api_token"):
                new["api_token"] = str(j["api_token"])[:200]
            if j.get("clear_api_token"):
                new["api_token"] = ""
            if "blocked" in j:
                if not isinstance(j["blocked"], list):
                    raise ValueError("blocked must be a list")
                new["blocked"] = [x for x in j["blocked"][-500:] if isinstance(x, str) and UID_RE.fullmatch(x)]
        except (ValueError, TypeError, KeyError) as e:
            return 400, {"error": str(e) or "bad settings"}
        if re.search(r"[#+\x00/]", new["userid"]):
            return 400, {"error": "bad userid"}
        if new["on"] and not (new["server"] and new["userid"]):
            return 400, {"error": "a server and a userid are needed to switch the community on"}
        if new["on"] and new["prec"] != "hidden" and not (new["grid6"] or new["loc"]):
            return 400, {"error": "a locator (grid6) or lat / lon is needed, or the precision hidden"}
        try:
            self._save(new)
        except OSError as e:
            return 500, {"error": f"cannot save {COMMUNITY_FILE}: {e}"}
        self.cfg = self.load()
        self.ports, self.ports_at, self.ports_err, self.relay = {}, None, "", False
        self.sent.clear()                       # other settings can mean another server: send whole again
        self.gen += 1
        self.dirty = True
        self.wake.set()
        self.log("community settings changed: " + ("on" if self.cfg["on"] else "off"))
        return 200, {"ok": True, "community": self.public()}

    @staticmethod
    def _save(cfg):
        tmp = COMMUNITY_FILE + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=1)
        os.replace(tmp, COMMUNITY_FILE)

    def log(self, msg):
        try:
            self.mgr_log(msg)
        except Exception:
            pass

    mgr_log = staticmethod(lambda m: None)

    # ---- identity ----
    def host(self):
        return re.sub(r"[^A-Za-z0-9_-]", "_", self.host_fn())

    def device(self):
        """The branch of this Pi in the community: nothing outside it is ever sent."""
        return f"{TOP}/{self.cfg['userid'] or '<userid>'}/device/Pi-{self.host()[:61]}"

    def loc(self):
        """The place of the station as far as the settings let it be shown."""
        c = self.cfg
        prec = c["prec"]
        if prec == "hidden":
            return {"prec": "hidden"}
        ll = (c["loc"]["lat"], c["loc"]["lon"]) if c["loc"] else grid_center(c["grid6"])
        if not ll:
            return {"prec": "hidden"}
        g6 = c["grid6"] if grid_center(c["grid6"]) else grid_of(ll[0], ll[1], 6)
        if prec == "exact":
            return {"lat": round(ll[0], 4), "lon": round(ll[1], 4), "grid": g6, "prec": "exact"}
        if prec == "grid4":
            g4 = g6[:4]
            c4 = grid_center(g4)
            return {"lat": round(c4[0], 2), "lon": round(c4[1], 2), "grid": g4, "prec": "grid4"}
        c6 = grid_center(g6)
        return {"lat": round(c6[0], 3), "lon": round(c6[1], 3), "grid": g6, "prec": "grid6"}

    def envelope(self, dec, serial, freq_hz, data, t=None):
        if self.cfg["prec"] != "exact" and isinstance(data, dict):
            data = {k: v for k, v in data.items() if k not in STATION_FIELDS}
        return {"v": 1, "id": str(uuid.uuid4()), "ts": _iso(t), "uid": self.cfg["userid"], "sw": "rtltcp " + self.version,
                "loc": self.loc(), "vfo": f"{self.host()}.{serial}", "dev": "rtl_tcp", "freq_hz": freq_hz, "dec": dec, "data": data}

    def put(self, topic, obj, qos=0, retain=False):
        """Into the queue: never waits (the oldest message goes when it is full)."""
        if len(self.q) >= QUEUE_MAX:
            self.state["dropped"] += 1
        self.q.append((topic, json.dumps(obj, separators=(",", ":"), default=str), qos, retain))

    def out(self, dec, serial, freq_hz, data):
        if self.cfg["userid"] and dec in self.cfg["decoders"]:
            self.put(f"{self.device()}/dec/{dec}", self.envelope(dec, serial, freq_hz, data))

    # ---- only what is new ----
    def fresh(self, dec, key, data):
        """data without the values already sent of this object, or None when it holds nothing new."""
        ident, quiet = FIELDS[dec]
        now = time.monotonic()
        if len(self.sent) > 2000:
            self.sent = {k: v for k, v in self.sent.items() if now - v[1] < FORGET_S}
        e = self.sent.get((dec,) + key)
        first = e is None or now - e[1] > FORGET_S or now - e[2] >= REFRESH_S[dec]
        if first:
            e = self.sent[(dec,) + key] = [{}, now, now]     # values sent, last heard, last whole message
        e[1] = now
        new = {k: v for k, v in data.items() if k not in ident and k not in quiet and (k not in e[0] or e[0][k] != v)}
        if not new and not first:
            return None
        e[0].update(new)
        return {k: v for k, v in data.items() if k in ident or k in quiet or k in new}

    # ---- hooks of the manager (called by the readers of the decoders: must not wait) ----
    def ism(self, serial, j):
        if not self.active or "ism" not in self.cfg["decoders"] or not isinstance(j, dict):
            return
        try:
            key = tuple(str(j.get(k)) for k in FIELDS["ism"][0])
            now = time.monotonic()
            if now - self.ism_at.get(key, -1e9) < self.rates["ism_repeat_s"]:      # at most this often per sensor
                return
            data = self.fresh("ism", key, j)
            if data is None:
                return
            self.ism_at[key] = now
            if len(self.ism_at) > 500:
                self.ism_at = {k: t for k, t in self.ism_at.items() if now - t < self.rates["ism_repeat_s"]}
            try:
                hz = round(float(j.get("freq", j.get("freq1"))) * 1e6)
            except (TypeError, ValueError):
                hz = None
            self.out("ism", serial, hz, data)
        except Exception:
            pass

    def sonde(self, serial, frame):
        if not self.active or "sonde" not in self.cfg["decoders"] or not isinstance(frame, dict):
            return
        key = (serial, str(frame.get("serial") or frame.get("freq_hz")))
        now = time.monotonic()
        if now - self.sonde_at.get(key, -1e9) < self.rates["sonde_s"]:
            return
        data = self.fresh("sonde", key, {k: v for k, v in frame.items() if k not in ("time", "seq")})
        if data is None:
            return
        self.sonde_at[key] = now
        if len(self.sonde_at) > 100:
            self.sonde_at = {k: t for k, t in self.sonde_at.items() if now - t < max(60, self.rates["sonde_s"])}
        self.out("sonde", serial, frame.get("freq_hz"), data)

    def adsb_poll(self):
        """Every rates["adsb_s"]: the aircraft of each running ADS-B dongle that changed since the last time, in one message."""
        if "adsb" not in self.cfg["decoders"]:
            return
        with self.mgr.lock:
            dongles = [d["serial"] for d in self.mgr.state if d.get("server") == "adsb" and d.get("running") and d.get("serial")]
        for s in dongles:
            try:
                with open(os.path.join(ADSB_DIR, s, "aircraft.json")) as f:
                    j = json.load(f)
                lst = [a for a in j.get("aircraft") or [] if isinstance(a, dict)]
                # the ages in the file count from its "now"; the message goes out right after it is built
                late = max(0.0, time.time() - j["now"]) if isinstance(j.get("now"), (int, float)) else 0.0
            except (OSError, ValueError, TypeError):
                continue
            now = time.monotonic()
            since = now - self.adsb_at.get(s, now - self.rates["adsb_s"])
            self.adsb_at[s] = now
            ac, alive = [], set()
            for a in lst:
                hx = str(a.get("hex") or "").upper()
                if not hx or (a.get("seen") or 0) > 30:
                    continue
                alive.add(hx)
                alt = a.get("alt_baro", a.get("altitude"))
                row = {"icao": hx, "call": str(a.get("flight") or "").strip()[:8] or None,
                       "alt_ft": alt if isinstance(alt, (int, float)) else None, "gs_kt": a.get("gs", a.get("speed")),
                       "trk": a.get("track"), "sq": a.get("squawk"), "n": a.get("messages"), "level": a.get("rssi")}
                row = self.fresh("adsb", (s, hx), {k: v for k, v in row.items() if v is not None})
                age = a.get("seen_pos")
                age = age + late if isinstance(age, (int, float)) else None
                if a.get("lat") is not None and (age is None or age <= min(60, since + 1)):   # only a position that is new
                    row = row or {"icao": hx, "n": a.get("messages"), "level": a.get("rssi")}
                    row["lat"], row["lon"] = a["lat"], a.get("lon")      # a new position goes whole, also when unchanged
                    if age is not None:
                        row["seen_pos"] = round(age, 1)   # 1.5.4: seconds from the last position to the sending of this message
                if row:
                    ac.append({k: v for k, v in row.items() if v is not None})
            for k in [k for k in self.sent if k[:2] == ("adsb", s) and k[2] not in alive]:
                del self.sent[k]
            if ac:
                self.out("adsb", s, 1090000000, {"ac": ac[:200]})

    # ---- state ----
    def vfos(self):
        out, host = [], self.host()
        with self.mgr.lock:
            state = [dict(d) for d in self.mgr.state]
        for d in state:
            s = d.get("serial")
            if not s:
                continue
            p = self.mgr.profiles.get(s) or {}
            kind = d.get("server") or "rtl_tcp"
            dec = [x for x in self.cfg["decoders"] if KIND[x] == kind and d.get("running")]
            gain = (p.get({"adsb": "adsb", "rtl433": "ism", "sonde": "sonde"}.get(kind, ""), {}) or {}).get("gain")
            row = {"vfo": f"{host}.{s}", "name": (p.get("name") or s)[:30], "on": bool(d.get("running")), "dev": {"type": "rtl_tcp"},
                   "server": kind, "decoders": dec, "ppm": p.get("ppm")}
            if gain is not None:
                row["gain"] = {"db": gain}
            ant = p.get("antenna") or {}
            if ant.get("type"):
                row["ant"] = {"type": ant["type"]}
            out.append({k: v for k, v in row.items() if v is not None})
        shared = self.shared()
        for row in out:
            d = shared.get(row["vfo"][len(host) + 1:])
            if d:
                row.update(d)
        return out

    # ---- LISTEN (1.5.5) ----
    def _dongles(self):
        """[(serial, port, running, state of the SpyServer, key)] of the dongles the members may listen to."""
        f = getattr(self.mgr, "community_dongles", None)
        return f() if f and self.cfg["api_token"] and self.cfg["api_server"] else []

    def letter(self, serial):
        """The name of a shared dongle for the members: a letter it keeps (kept in the settings)."""
        have = self.cfg["letters"]
        if serial not in have:
            free = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in have.values()]
            have[serial] = free[0] if free else "Z"
            try:
                self._save(self.cfg)
            except OSError as e:
                self.log(f"community: cannot save {COMMUNITY_FILE}: {e}")
        return have[serial]

    def shared(self):
        """serial -> what its row gets while the members may listen to it (the "spy" of community_users.clean_vfo)."""
        out, ports = {}, []
        for serial, port, running, st, _key in self._dongles():
            m = st.get("member")
            if not running or not m or not port:
                continue
            ports.append(m["port"])
            reach = self.ports.get(m["port"]) is True
            out[serial] = {"name": self.letter(serial), "freq_hz": round(st.get("center_hz") or 0),
                           "spy": {"max": m["max"], "n": m["n"], "range_hz": m["range_hz"], "ctl": m["ctl"], "open": reach,
                                   "relay": self.relay and not reach}}
        if ports:
            self._check_due(ports)
        return out

    def _check_due(self, ports):
        bad = self.ports_err or not all(self.ports.get(p) for p in ports)
        due = self.ports_at is None or (any(p not in self.ports for p in ports) and not self.ports_err) \
            or time.monotonic() - self.ports_at > (PORTS_BAD_S if bad else PORTS_S)
        if due and not self.checking:
            self.checking = True

            def run():
                try:
                    self._check(ports)
                finally:
                    self.checking = False
                    self.dirty = True
            threading.Thread(target=run, name="community-ports", daemon=True).start()

    def api(self, path, body):
        """POST <api_server>/api/v1/<path> with the token of the account."""
        c = self.cfg
        req = urllib.request.Request(f"{c['api_server']}/api/v1/{path}", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "RADIMCOM",
                                              "Authorization": "Bearer " + c["api_token"]})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read(200000))

    def _check(self, ports):
        """Which of the ports the internet reaches, our public address, whether the server has a relay."""
        try:
            d = self.api("me/portcheck", {"ports": sorted(set(ports))[:8]})
            self.relay = d.get("relay") is True
            self.ip = str(d["ip"])
            self.ports = {**self.ports, **{int(k): v is True for k, v in d["ports"].items()}}
            self.ports_err = ""
        except Exception as e:  # noqa: BLE001 - shown on the page, tried again
            self.ports_err = str(e)[:200]
            self.log(f"community: port check: {self.ports_err}")
        self.ports_at = time.monotonic()

    def _take(self, who, m):
        try:
            ts = calendar.timegm(time.strptime(str(m.get("ts"))[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            return False
        now = time.monotonic()
        if time.time() - ts > MAX_AGE_S:
            return False
        self.seen = [x for x in self.seen if now - x[0] < 60]
        if len(self.seen) >= ALL_PER_MIN or sum(x[1] == who for x in self.seen) >= PER_MIN:
            return False
        self.seen.append((now, who))
        return True

    def request(self, topic, payload):
        """<D>/vfo/<letter>/req/<who>: answered in a thread of its own (it asks the community server)."""
        p = topic[len(self.device()) + 1:].split("/")
        if len(payload) > 2000 or len(p) != 4 or p[0] != "vfo" or p[2] != "req":
            return None
        letter, who = p[1], p[3]
        try:
            m = json.loads(payload.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            return None
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or len(m["id"]) > 40 \
                or not UID_RE.fullmatch(who) or not self._take(who, m):     # who == my own uid: another device of mine (a Pi never asks itself)
            return None
        t = threading.Thread(target=self.answer, args=(letter, who, m["id"]), name="community-listen", daemon=True)
        t.start()
        return t

    def _ctl(self, st, key, msg):
        with socket.create_connection(("127.0.0.1", st["ctl_port"]), timeout=4) as s, s.makefile("rwb") as f:
            f.write(json.dumps(dict(msg, key=key)).encode() + b"\n")
            f.flush()
            return json.loads(f.readline(4096))

    def answer(self, letter, who, rid):
        try:
            d = self._answer(letter, who)
        except Exception as e:  # noqa: BLE001 - one bad request must not be silent, nor end anything
            self.log(f"community: the request of {who} failed ({type(e).__name__}: {e})")
            d = {"ok": False, "why": "off"}
        self.put(f"{self.device()}/vfo/{letter}/ans/{who}", {"v": 1, "id": rid, **d}, qos=1)
        self.log(f"community: {who} asks to listen to {letter}: " + ("yes" if d["ok"] else d["why"]))

    def _answer(self, letter, who):
        if who in self.cfg["blocked"]:
            return {"ok": False, "why": "blocked"}
        x = next((x for x in self._dongles() if self.letter(x[0]) == letter and x[2] and x[3].get("member")), None)
        if x is None:
            return {"ok": False, "why": "off"}
        _serial, _port, _running, st, key = x
        port = st["member"]["port"]
        if self.ports_at is None or port not in self.ports or time.monotonic() - self.ports_at > PORTS_BAD_S:
            self._check([port])                             # the public address may have changed
        msg = {"op": "ticket", "uid": who, "nick": who.rsplit("-", 1)[0]}
        sid = ""
        if self.relay and self.ports.get(port) is not True and who != self.cfg["userid"]:      # the relay refuses the owner himself
            try:
                sid = str(self.api("me/relay", {"vfo": f"Pi-{self.host()[:61]}/{letter}", "listener": who})["id"])
            except (OSError, ValueError, KeyError) as e:
                self.log(f"community: no relay for {who} ({e})")
                return {"ok": False, "why": {403: "vip", 429: "quota"}.get(getattr(e, "code", 0), "relay")}
            msg["relay"] = {"sid": sid, "server": self.cfg["api_server"], "token": self.cfg["api_token"]}
        elif not self.ip:
            return {"ok": False, "why": "off"}
        d = self._ctl(st, key, msg)
        if not d.get("ok"):
            return {"ok": False, "why": d.get("why") or "off"}
        if sid:
            return {"ok": True, "relay": sid, "ticket": d["ticket"]}
        return {"ok": True, "host": self.ip, "lan": lan_ip(), "port": d["port"], "ticket": d["ticket"]}

    def snapshot(self):
        c = self.cfg
        return {"v": 1, "ts": _iso(), "uid": c["userid"], "sw": "rtltcp " + self.version, "loc": self.loc(), "host": self.host(),
                "uptime_s": int(float(self._read("/proc/uptime", "0").split()[0])),
                "share": {"decoders": c["decoders"], "ctl": c["ctl_enabled"]}, "vfos": self.vfos()}

    @staticmethod
    def _read(p, d=""):
        try:
            with open(p) as f:
                return f.read().strip()
        except OSError:
            return d

    # ---- what the server sets ----
    def server_config(self, payload):
        """<TOP>/sys/config: only the numbers named in RATES are read; an empty or bad message gives the defaults back."""
        try:
            r = json.loads(payload[:2048].decode("utf-8", "replace")).get("rates")
        except (ValueError, AttributeError):
            r = None
        r = r if isinstance(r, dict) else {}
        new = {}
        for k, (dflt, lo, hi) in RATES.items():
            v = r.get(k)
            new[k] = min(hi, max(lo, int(v))) if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e9 else dflt
        if new != self.rates:
            self.rates = new
            self.log("community rates: " + ", ".join(f"{k} {v}" for k, v in new.items()))

    # ---- commands (only with ctl_enabled) ----
    def command(self, verb, payload):
        """One message of <device>/cmd/<verb>. Only the whitelist below is run; the answer goes to .../ack."""
        j = {}
        try:
            if payload.strip():
                j = json.loads(payload[:2048].decode("utf-8", "replace"))
        except ValueError:
            j = None
        res = (400, {"error": "bad JSON"})
        serial = ""
        if isinstance(j, dict):
            serial = str(j.get("serial", ""))[:64]
            now = time.monotonic()
            if len(self.cmd_times) == self.cmd_times.maxlen and now - self.cmd_times[0] < 10:
                res = (429, {"error": "too many commands"})
            else:
                self.cmd_times.append(now)
                try:
                    res = self._run(verb, serial, j)
                except Exception as e:
                    res = (500, {"error": str(e)[:100]})
        self.state["commands"] += 1
        self.log(f"community command {verb} {serial} -> {res[0]}")
        ack = {"id": str(j.get("id", ""))[:64] if isinstance(j, dict) else "", "verb": verb[:20], "serial": serial,
               "ok": res[0] == 200, "status": res[0], "ts": _iso()}
        if res[0] != 200:
            ack["error"] = str(res[1].get("error", ""))[:120]
        self.put(f"{self.device()}/cmd/ack", ack)

    def _run(self, verb, serial, j):
        mgr = self.mgr
        if verb == "status":
            self.dirty = True
            return 200, {}
        if verb not in ("start", "stop", "set"):
            return 400, {"error": "unknown command"}
        with mgr.lock:
            known = {d.get("serial"): d.get("server") or "rtl_tcp" for d in mgr.state}
        if serial not in known:
            return 404, {"error": "unknown dongle"}
        if verb in ("start", "stop"):
            target = str(j.get("target", "server"))
            if target == "server":
                return mgr.run_dongle(serial, verb)
            dec = str(j.get("decoder", ""))
            if target != "decoder" or dec not in self.cfg["decoders"]:
                return 403, {"error": "decoder not allowed"}
            if verb == "start":
                return mgr.set_server(serial, KIND[dec])
            if known[serial] != KIND[dec]:
                return 409, {"error": "this decoder does not run there"}
            return mgr.set_server(serial, "rtl_tcp")
        # set
        kind = known[serial]
        key = {"adsb": "adsb", "rtl433": "ism", "sonde": "sonde"}.get(kind)
        dec = {v: k for k, v in KIND.items()}.get(kind)
        if not key or dec not in self.cfg["decoders"]:
            return 403, {"error": "nothing to set here (rtl_tcp is set by its client)"}
        prof = copy.deepcopy(mgr.profiles.get(serial) or {"antenna": {"type": ""}})
        sec = dict(prof.get(key) or {})
        if "gain" in j:
            g = j["gain"]
            if isinstance(g, bool) or not isinstance(g, (int, float)) or not -10 <= g <= 50:
                return 400, {"error": "gain must be -10 (AGC) .. 50 dB"}
            sec["gain"] = float(g)
        if "preset" in j or "freq_hz" in j:
            if kind == "rtl433":
                p = str(j.get("preset") or "")
                if "freq_hz" in j and not p:
                    p = next((n for n, v in self.ism_presets.items() if v[0] == j["freq_hz"]), "")
                if p not in self.ism_presets:
                    return 400, {"error": "ISM preset must be " + ", ".join(self.ism_presets)}
                sec["preset"] = p
            elif kind == "sonde" and "freq_hz" in j:
                hz = j["freq_hz"]
                if isinstance(hz, bool) or not isinstance(hz, (int, float)) or not (hz == 0 or 399.5e6 <= hz <= 406.5e6):
                    return 400, {"error": "sonde frequency 400..406 MHz or 0"}
                sec["freq_hz"] = int(hz)
            else:
                return 400, {"error": "no frequency to set here"}
        if sec == (prof.get(key) or {}):
            return 400, {"error": "nothing to set"}
        prof[key] = sec
        res = mgr.set_profile(serial, prof)
        if res[0] == 200:
            mgr.restart_dongle(serial)          # the decoder starts again with the new setting (404 when it is not running)
            self.dirty = True
        return res

    # ---- MQTT ----
    def _connect(self):
        import ssl
        c = self.cfg
        sock = socket.create_connection((c["server"], c["port"]), timeout=10)
        if c["tls"]:
            ctx = ssl.create_default_context(cafile=c["ca"] or None)
            if not c["tls_verify"]:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(sock, server_hostname=c["server"])
        flags = 0x02 | 0x04 | 0x08 | 0x20              # clean session, will, will QoS 1, will retain
        will = f"{self.device()}/status"
        cid = "rtltcp-" + re.sub(r"[^A-Za-z0-9]", "", c["userid"])[:20] + "-" + self.host()[:20]
        pay = _str(cid) + _str(will) + _str("offline")
        if c["user"]:
            flags |= 0x80
            pay += _str(c["user"])
            if c["password"]:
                flags |= 0x40
                pay += _str(c["password"])
        body = _str("MQTT") + bytes([4, flags]) + (60).to_bytes(2, "big") + pay
        sock.sendall(b"\x10" + _len(len(body)) + body)
        ack = self._recv(sock, 4)
        if ack[0] != 0x20 or ack[3] != 0:
            codes = {1: "bad protocol", 2: "client id refused", 3: "server unavailable", 4: "bad user or password", 5: "not authorised"}
            raise OSError(codes.get(ack[3], f"refused ({ack[3]})"))
        return sock

    @staticmethod
    def _recv(sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise OSError("connection closed")
            buf += chunk
        return buf

    def _publish(self, sock, topic, payload, qos, retain):
        if not topic.startswith(self.device() + "/"):     # a guard: only the branch of this device, never the local one
            raise ValueError("only the topics of this device are sent to the community")
        body = _str(topic)
        if qos:
            self.pid = self.pid % 65535 + 1
            body += self.pid.to_bytes(2, "big")
        body += payload.encode("utf-8")
        sock.sendall(bytes([0x30 | (qos << 1) | (1 if retain else 0)]) + _len(len(body)) + body)
        self.state["tx"] += 1

    def _handle(self, buf):
        pre = f"{self.device()}/cmd/"
        while len(buf) >= 2:
            mult, n, i = 1, 0, 1
            while True:
                if i >= len(buf):
                    return buf
                b = buf[i]
                n += (b & 0x7F) * mult
                i += 1
                if not b & 0x80:
                    break
                mult *= 128
                if mult > 128 ** 3:
                    raise OSError("bad packet length")
            if len(buf) < i + n:
                return buf
            first, body, buf = buf[0], buf[i:i + n], buf[i + n:]
            if first >> 4 == 3 and len(body) >= 2:
                tl = int.from_bytes(body[:2], "big")
                topic = body[2:2 + tl].decode("utf-8", "replace")
                pos = 2 + tl + (2 if (first >> 1) & 3 else 0)
                verb = topic[len(pre):]
                if topic == f"{TOP}/sys/config":
                    self.server_config(body[pos:])
                elif topic.startswith(f"{self.device()}/vfo/") and not first & 1:
                    self.request(topic, body[pos:])
                elif self.cfg["ctl_enabled"] and topic.startswith(pre) and not first & 1 and re.fullmatch(r"[a-z]{1,10}", verb) and verb != "ack":
                    try:
                        self.command(verb, body[pos:])       # retained messages (first & 1) are never commands
                    except Exception as e:
                        self.log(f"community command: {e}")
        return buf

    def run(self):
        """The thread: sleeps while the community is off."""
        while True:
            c, gen = self.cfg, self.gen
            if not c["on"] or not c["server"] or not c["userid"]:
                self.active = False
                self.state.update(status="off", error="", since=None)
                self.wake.wait(3600)
                self.wake.clear()
                continue
            self.state.update(status="connecting", error="")
            sock = None
            try:
                sock = self._connect()
                sock.settimeout(1.0)
                u = c["userid"]
                self.q.clear()
                dev = self.device()
                self._publish(sock, f"{dev}/status", "online", 1, True)
                self.rates = {k: v[0] for k, v in RATES.items()}     # the retained message of the server comes again
                wanted = [f"{TOP}/sys/config"] + ([f"{dev}/cmd/#"] if c["ctl_enabled"] else []) \
                    + ([f"{dev}/vfo/+/req/+"] if c["api_token"] and c["api_server"] else [])
                sub = b"".join(_str(t) + b"\x00" for t in wanted)
                sock.sendall(b"\x82" + _len(2 + len(sub)) + b"\x00\x01" + sub)
                self.state.update(status="connected", error="", since=time.time())
                self.active = bool(c["decoders"])
                self.log(f"community connected to {c['server']}:{c['port']} as {u}")
                self.dirty = True
                rx, last_ping, last_hb, last_adsb, last_listen = b"", time.monotonic(), 0.0, 0.0, 0.0
                while gen == self.gen:
                    now = time.monotonic()
                    if c["api_token"] and now - last_listen >= 5:      # a listener came or went, the port check ended
                        last_listen = now
                        sig = json.dumps(self.shared(), sort_keys=True)
                        if sig != self.listen_sig:
                            self.listen_sig, self.dirty = sig, True
                    if self.dirty or now - last_hb >= self.rates["state_s"]:
                        self.dirty = False
                        last_hb = now
                        self._publish(sock, f"{dev}/station-state", json.dumps(self.snapshot(), separators=(",", ":")), 1, True)
                    if now - last_adsb >= self.rates["adsb_s"]:
                        last_adsb = now
                        self.adsb_poll()
                    for _ in range(300):
                        if not self.q:
                            break
                        t, pay, qos, ret = self.q.popleft()
                        self._publish(sock, t, pay, qos, ret)
                    if now - last_ping >= 30:
                        sock.sendall(b"\xc0\x00")
                        last_ping = now
                    try:
                        data = sock.recv(4096)
                        if not data:
                            raise OSError("connection closed by the server")
                        rx = self._handle(rx + data)
                    except socket.timeout:
                        pass
                    except OSError as e:
                        if "timed out" not in str(e):
                            raise
                try:
                    self._publish(sock, f"{dev}/status", "offline", 1, True)
                    sock.sendall(b"\xe0\x00")
                except OSError:
                    pass
                continue
            except Exception as e:
                self.state.update(status="error", error=str(e)[:200], since=None)
                if gen == self.gen:
                    self.log(f"community: {e}")
            finally:
                self.active = False
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
                if self.q:                   # not delivered: send everything again after the reconnect
                    self.sent.clear()
                self.q.clear()
            if gen == self.gen:
                self.wake.wait(30)
                self.wake.clear()
