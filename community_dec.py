"""Decoded data of the other members (ADS-B, radiosondes, ISM) for the COMPOSITE DECODER and the COM map (static/cod_cm.js):
radimcom/v1/community/<userid>/device/<host>/dec/<kind> → checked here → GET /api/community/dec?kind=…&since=N.

Only while somebody looks: a request of a page subscribes the kind, HOLD_S without a request and it is unsubscribed. In
memory only. The messages come from strangers: clean_dec() builds a new record from known fields of the right type, length
and range and drops the rest. The own messages (my userid: my RADIMCOM, my Pis) are dropped, they are on the pages already.

Cost: nobody looking = nothing subscribed. Looking = JSON of the messages of all members, at most KEEP messages per kind.
"""
import json
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone

from community_users import HOST_RE, MAX_BYTES, TOP, UID_RE, clean_place, num, obj, text, when

KINDS = ("adsb", "sonde", "ism")
HOLD_S = 60
KEEP = 500                  # messages of one kind
ADSB_S = 60                 # an older ADS-B summary says nothing any more
MAX_AC, MAX_FIELDS = 200, 40
ICAO_RE = re.compile(r"~?[0-9A-Fa-f]{6}")
SERIAL_RE = re.compile(r"[A-Za-z0-9_-]{1,24}")
KEY_RE = re.compile(r"[A-Za-z0-9_]{1,40}")

# field: (lowest, highest) of a number
AC_NUM = {"alt_ft": (-2000, 100000), "gs_kt": (0, 3000), "trk": (0, 360), "lat": (-90, 90), "lon": (-180, 180), "seen_pos": (0, 3600),
          "level": (-200, 20), "n": (0, 1e9)}
SONDE_NUM = {"frame": (0, 1e9), "lat": (-90, 90), "lon": (-180, 180), "alt": (-1000, 60000), "vh": (0, 500), "vv": (-500, 500),
             "dir": (0, 360), "temp": (-150, 100), "rh": (0, 100), "pres": (0, 1200), "sats": (0, 64), "batt": (0, 30),
             "freq_hz": (1, 3e11)}


def dec_topic(kind):
    return f"{TOP}+/device/+/dec/{kind}"


def nums(src, ranges):
    return {k: src[k] for k, (lo, hi) in ranges.items() if num(src.get(k), lo, hi) is not None}


def aircraft(a):
    a = obj(a)
    icao = a.get("icao")
    if not (isinstance(icao, str) and ICAO_RE.fullmatch(icao)):
        return None
    r = {"icao": icao, **nums(a, AC_NUM)}
    if ("lat" in r) != ("lon" in r):
        r.pop("lat", None), r.pop("lon", None)
    if text(a.get("call"), 10):
        r["call"] = text(a.get("call"), 10)
    if isinstance(a.get("sq"), str) and re.fullmatch(r"[0-7]{4}", a["sq"]):
        r["sq"] = a["sq"]
    return r


def sonde(d):
    serial = d.get("serial")
    if not (isinstance(serial, str) and SERIAL_RE.fullmatch(serial)):
        return None
    r = {"serial": serial, **nums(d, SONDE_NUM)}
    if ("lat" in r) != ("lon" in r):
        r.pop("lat", None), r.pop("lon", None)
    for k in ("type", "subtype"):
        if text(d.get(k), 16):
            r[k] = text(d.get(k), 16)
    if isinstance(d.get("burst"), bool):
        r["burst"] = d["burst"]
    return r


def ism(d):
    """A message of rtl_433: any field names, only plain values."""
    r = {}
    for k, v in list(d.items())[:MAX_FIELDS]:
        if not KEY_RE.fullmatch(k):
            continue
        if isinstance(v, str):
            r[k] = text(v, 120)
        elif isinstance(v, bool) or num(v, -1e15, 1e15) is not None:
            r[k] = v
    return r if isinstance(r.get("model"), str) and r["model"] else None


def clean_dec(uid, host, kind, m):
    """The envelope of one message of a member, or None when nothing valid is in it."""
    if not isinstance(m, dict) or m.get("uid") != uid or m.get("dec") != kind or when(m.get("ts")) is None:
        return None
    d = obj(m.get("data"))
    if kind == "adsb":
        ac = d.get("ac")
        ac = [x for x in map(aircraft, ac[:MAX_AC]) if x] if isinstance(ac, list) else []
        data = {"ac": ac} if ac else None
    else:
        data = (sonde if kind == "sonde" else ism)(d)
    if not data:
        return None
    ts = datetime.fromtimestamp(when(m["ts"]), timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    anon = {"anon": True} if m.get("listed") is False else {}
    return {"ts": ts, "uid": uid, "vfo": text(m.get("vfo"), 64) or host, "loc": clean_place(m.get("loc")),
            "freq_hz": num(m.get("freq_hz"), 1, 3e11), "dec": kind, "data": data, **anon}


class Decoded:
    def __init__(self):
        self.lock = threading.Lock()
        self.seq = 0
        self.clear()

    def clear(self):
        """No connection any more: nothing is subscribed, what came is forgotten."""
        with self.lock:
            self.until = {}                                  # kind -> subscribed until (monotonic)
            self.msgs = {k: deque(maxlen=KEEP) for k in KINDS}

    def resubscribe(self, client):
        """A new connection of the same client: the broker forgot the subscriptions."""
        with self.lock:
            kinds = [k for k, t in self.until.items() if t > time.monotonic()]
        for k in kinds:
            client.subscribe(dec_topic(k), 0)

    def read(self, kind, since, client):
        """A page asks: subscribes (or holds) the kind; the messages after since."""
        with self.lock:
            fresh = self.until.get(kind, 0) == 0
            self.until[kind] = time.monotonic() + HOLD_S
        if fresh:
            client.subscribe(dec_topic(kind), 0)
        self.expire(client)
        with self.lock:
            if since > self.seq:                             # RADIMCOM started again
                since = 0
            return {"on": True, "n": self.seq, "msgs": [m for n, _, m in self.msgs[kind] if n > since]}

    def drop(self, kind, client):
        with self.lock:
            had = self.until.pop(kind, 0)
            self.msgs[kind].clear()
        if had and client is not None:
            client.unsubscribe(dec_topic(kind))

    def expire(self, client):
        now = time.monotonic()
        with self.lock:
            old = [k for k, t in self.until.items() if t <= now]
        for k in old:
            self.drop(k, client)

    def message(self, topic_name, payload, own, client):
        """One message of the broker (the thread of paho). Returns False when it is dropped."""
        self.expire(client)                                  # no timer: the next message ends a kind nobody asks for
        parts = topic_name[len(TOP):].split("/") if topic_name.startswith(TOP) else []
        if len(parts) != 5 or parts[1] != "device" or parts[3] != "dec" or len(payload) > MAX_BYTES:
            return False
        uid, _, host, _, kind = parts
        if uid == own or kind not in self.until or not UID_RE.fullmatch(uid) or not HOST_RE.fullmatch(host):
            return False
        try:
            r = clean_dec(uid, host, kind, json.loads(payload))
        except (ValueError, RecursionError, OverflowError, OSError):
            return False
        if not r:
            return False
        now = time.monotonic()
        with self.lock:
            if kind not in self.until:
                return False
            q = self.msgs[kind]
            self.seq += 1
            q.append((self.seq, now, r))
            while kind == "adsb" and q and now - q[0][1] > ADSB_S:
                q.popleft()
        return True
