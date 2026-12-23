"""Sends what the VFOs of this RADIMCOM decode (ADS-B, radiosondes, ISM) and what its own ADS-B receiver (FR24, fr24.py)
hears to the community, in the form of the Raspberry Pis (rpi/community_pi.py), so a receiver needs one code. Never sent:
anything from a Pi (it sends for itself) or from the internet, and nothing of a VFO that follows a satellite. Of ISM only
the chosen kinds of devices go out (weather stations unless the user ticks more).

VFO (app.py): Buffer keeps what the own decoders heard until the launcher takes it, GET /api/community_out?kinds=…; nothing
is collected when nobody has asked for HOLD_S.
Launcher (community.py): Sender asks the VFOs every few seconds, sends only what was not sent before and publishes it on
radimcom/v1/community/<userid>/device/<device>/dec/<kind>. The intervals are those of the Pis, the server may change them.

Cost: off = one "is anybody asking" test per decoded message. On = a few dict operations per message and one local request
per VFO every 5 s.
"""
import importlib.util
import json
import os
import re
import threading
import time
import urllib.request
import uuid
from collections import deque
from datetime import datetime, timezone

KINDS = ("adsb", "sonde", "ism")
SEND = KINDS + ("fr24",)           # what can be ticked: the VFO decoders and the own ADS-B receiver
ISM_CATS = ("weather", "tpms", "remote", "security", "alarm", "meter", "other")
HOLD_S = 330                        # longer than the longest interval of sys/config (300 s) and a round of the launcher
ISM_KEEP = 200
ADSB_POS_S = 60                     # an older position is not sent
AC_FIELDS = {"flight": "call", "alt": "alt_ft", "gs": "gs_kt", "track": "trk", "squawk": "sq"}


def _pi():
    """The rules of the Pi (what is new, the intervals): one place for both."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpi", "community_pi.py")
    spec = importlib.util.spec_from_file_location("community_pi_rules", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


WEATHER_KEYS = ("temperature_C", "humidity", "wind_avg_km_h", "wind_avg_m_s", "wind_max_km_h", "rain_mm", "pressure_hPa",
                "light_lux", "uv", "moisture")


def ism_cat(model, fields):
    """The kind of an ISM device: the same rules as ismCat() of static/app.js (a test compares them)."""
    def has(*keys):
        return any(k in fields for k in keys)

    def name(rx):
        return re.search(rx, model, re.I)
    if name("TPMS|tyre|tire") or fields.get("type") == "TPMS" or has("pressure_kPa", "pressure_PSI"):
        return "tpms"
    if name("MBus|Meter|Energy|Power|Gas|Kamstrup|Itron|Efergy|CurrentCost|OWL|Elster") or has(
            "power_W", "energy_kWh", "current_A", "volume_m3", "total_m3", "consumption"):
        return "meter"
    if name("Smoke|Fire|Alarm|Heat|Leak|Flood"):
        return "alarm"
    if has(*WEATHER_KEYS):
        return "weather"
    if name("Door|Window|Contact|Motion|PIR|Secur|Magnet|Vibration"):
        return "security"
    if name("Remote|Button|Switch|Key|Fob|Bell|Somfy|Nexa|Proove|Intertechno|Garage|Gate|Princeton|EV1527|Chuango|Smartwares|"
            "HT680|Opener|Silvercrest|Brennenstuhl|Elro|Car") or has("button", "cmd", "command", "state", "code", "event"):
        return "remote"
    return "other"


# ---------- in a VFO ----------

class Air:
    """The aircraft of one source (the VFO decoder or the ADS-B receiver) since collecting started."""

    def __init__(self):
        self.ac, self.changed = {}, set()

    def add(self, icao, r, pos, level, now):
        a = self.ac.get(icao)
        if a is None:
            a = self.ac[icao] = {"icao": icao, "n": 0, "pos": None}
        a["n"] += 1
        a["last"] = now
        if level is not None:
            a["level"] = round(level, 1)
        for k, name in AC_FIELDS.items():
            if r.get(k) is not None and r.get(k) != "":
                a[name] = r[k]
        if pos is not None:
            a["pos"] = (pos["lat"], pos["lon"], now)
        self.changed.add(icao)

    def take(self, now):
        out = []
        for icao in self.changed:
            a = self.ac[icao]
            d = {k: v for k, v in a.items() if k not in ("pos", "last")}
            if a["pos"] and now - a["pos"][2] <= ADSB_POS_S:
                d.update(lat=a["pos"][0], lon=a["pos"][1], seen_pos=round(now - a["pos"][2], 1))
            a["pos"] = None                  # a position goes out once
            out.append(d)
        self.changed = set()
        self.ac = {i: a for i, a in self.ac.items() if now - a["last"] < 300}
        return out


class Buffer:
    def __init__(self, adsb=None, fr24=None, pi_ips=lambda: ()):
        self.adsb_dec, self.fr24, self.pi_ips = adsb, fr24, pi_ips    # their .own hook is set while they are asked for
        self.skip = set()                           # addresses of the Raspberry Pis
        self.lock = threading.Lock()
        self.until = dict.fromkeys(SEND, 0.0)
        self.air = {"adsb": Air(), "fr24": Air()}
        self.sondes, self.ism = {}, deque(maxlen=ISM_KEEP)

    def wanted(self, kind):
        return time.monotonic() < self.until[kind]

    def event(self, kind, m):
        """decoder_event of app.py (radiosonde frames, ISM rows)."""
        if kind not in ("sonde", "ism") or not self.wanted(kind):
            return
        with self.lock:
            if kind == "sonde":
                if m.get("serial") and not m.get("from_log"):
                    d = {k: v for k, v in m.items() if k not in ("time", "seq", "pos_bad", "dist", "az", "el") and v is not None}
                    self.sondes[m["serial"]] = (time.time(), d)
            elif not m.get("again") and not m.get("raw") and m.get("model"):
                hz = m.get("freq_hz")
                d = {"model": m["model"], "id": m.get("dev_id"), "channel": m.get("channel"), "rssi": m.get("rssi"), "snr": m.get("snr"),
                     "freq": round(hz / 1e6, 4) if hz else None, "mod": m.get("mod"), "protocol": m.get("protocol"), "mic": m.get("mic")}
                d.update(m.get("fields") or {})
                self.ism.append((time.time(), hz, {k: v for k, v in d.items() if v is not None and v != ""}))

    def aircraft(self, icao, r, pos, level, now):
        """One Mode S message decoded here (AdsbDecoder.own): r its fields, pos the aircraft when it brought a position."""
        if not self.wanted("adsb"):
            self.adsb_dec.own = None
            return
        with self.lock:
            self.air["adsb"].add(icao, r, pos, level, now)

    def received(self, rx, icao, f, now):
        """One line of an ADS-B receiver (Fr24Feed.own); rx its settings. A receiver on a Pi is left out."""
        if not self.wanted("fr24"):
            self.fr24.own = None
            return
        if rx.get("auto") or rx.get("host") in self.skip:
            return
        with self.lock:
            self.air["fr24"].add(icao, f, f if "lat" in f else None, None, now)

    def take(self, kinds, sat=False):
        """What came since the last time (and holds the collecting of these kinds)."""
        now, mono = time.time(), time.monotonic()
        out = {}
        if "fr24" in kinds and self.fr24 is not None:
            self.skip = set(self.pi_ips())
        with self.lock:
            for k in kinds:
                if k not in SEND:
                    continue
                if mono >= self.until[k]:            # collecting starts now: nothing old
                    if k in self.air:
                        self.air[k] = Air()
                    elif k == "sonde":
                        self.sondes = {}
                    else:
                        self.ism.clear()
                self.until[k] = mono + HOLD_S
            if "adsb" in kinds and self.adsb_dec is not None:
                self.adsb_dec.own = self.aircraft
                out["adsb"] = self.air["adsb"].take(now)
            if "fr24" in kinds and self.fr24 is not None:
                self.fr24.own = self.received
                out["fr24"] = self.air["fr24"].take(now)
            if "sonde" in kinds:
                out["sonde"], self.sondes = [[t, d.get("freq_hz"), d] for t, d in self.sondes.values()], {}
            if "ism" in kinds:
                out["ism"] = [list(x) for x in self.ism]
                self.ism.clear()
        if sat:                                      # follows a satellite: what the VFO decoded is thrown away
            return {k: v if k == "fr24" else [] for k, v in out.items()}
        return out


def register(app, adsb, driver, sat, fr24=None, pi_ips=lambda: ()):
    """In a VFO: GET /api/community_out?kinds=adsb,sonde,ism,fr24 (only from this computer)."""
    from flask import jsonify, request
    buf = Buffer(adsb, fr24, pi_ips)

    @app.route("/api/community_out")
    def api_community_out():
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify(error="only for this RADIMCOM"), 403
        return jsonify(dev=driver(), **buf.take(request.args.get("kinds", "").split(","), sat()))
    return buf


# ---------- in the launcher ----------

def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Sender:
    def __init__(self, vfos_fn, place_fn, version_fn):
        self.vfos_fn, self.place_fn, self.version_fn = vfos_fn, place_fn, version_fn
        self.pi = None                              # rpi/community_pi.py, loaded when something is sent
        self.rates = None
        self.log = deque()                          # [minute, messages, bytes] of the last hour
        self.reset()

    def count(self, size):
        m = int(time.monotonic() // 60)
        if not self.log or self.log[-1][0] != m:
            self.log.append([m, 0, 0])
        self.log[-1][1] += 1
        self.log[-1][2] += size
        while self.log[0][0] <= m - 60:
            self.log.popleft()

    def hour(self):
        """(messages, kB) of decoded data sent in the last hour."""
        m = int(time.monotonic() // 60)
        rows = [x for x in list(self.log) if x[0] > m - 60]
        return sum(x[1] for x in rows), round(sum(x[2] for x in rows) / 1000, 1)

    def reset(self):
        """A new connection: everything is new for the others again."""
        self.sent, self.ism_at, self.due = {}, {}, dict.fromkeys(SEND, 0.0)
        self.pos, self.cats = {}, {"weather"}

    def rules(self):
        if self.pi is None:
            self.pi = _pi()
            self.rates = self.rates or {k: v[0] for k, v in self.pi.RATES.items()}
        return self.pi

    def server_config(self, payload):
        """radimcom/v1/community/sys/config: the intervals, kept within the limits of the Pi."""
        pi = self.rules()
        try:
            r = json.loads(payload[:2048].decode("utf-8", "replace")).get("rates")
        except (ValueError, AttributeError):
            r = None
        r = r if isinstance(r, dict) else {}
        self.rates = {k: min(hi, max(lo, int(r[k]))) if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool)
                      and abs(r[k]) < 1e9 else dflt for k, (dflt, lo, hi) in pi.RATES.items()}

    def fresh(self, key, data):
        """data without the values already sent of this object, or None (the rule of rpi/community_pi.py)."""
        pi = self.rules()
        ident, quiet = pi.FIELDS[key[0]]
        now = time.monotonic()
        if len(self.sent) > 2000:
            self.sent = {k: v for k, v in self.sent.items() if now - v[1] < pi.FORGET_S}
        e = self.sent.get(key)
        first = e is None or now - e[1] > pi.FORGET_S or now - e[2] >= pi.REFRESH_S[key[0]]
        if first:
            e = self.sent[key] = [{}, now, now]      # values sent, last heard, last whole message
        e[1] = now
        new = {k: v for k, v in data.items() if k not in ident and k not in quiet and (k not in e[0] or e[0][k] != v)}
        if not new and not first:
            return None
        e[0].update(new)
        return {k: v for k, v in data.items() if k in ident or k in quiet or k in new}

    def aircraft(self, a):
        """What is new of one aircraft, or None; heard by the VFO or by the receiver, it is one aircraft."""
        a = dict(a)
        icao, level, n = a.get("icao"), a.get("level"), a.get("n")
        lat, lon, age = a.pop("lat", None), a.pop("lon", None), a.pop("seen_pos", None)
        out = self.fresh(("adsb", icao), a)
        now = time.monotonic()
        old = self.pos.get(icao)
        if lat is not None and (old is None or old[:2] != (lat, lon) or now - old[2] > 30):   # a position goes whole
            if len(self.pos) > 2000:
                self.pos = {k: v for k, v in self.pos.items() if now - v[2] < 30}
            self.pos[icao] = (lat, lon, now)
            out = out or {k: v for k, v in (("icao", icao), ("n", n), ("level", level)) if v is not None}
            out.update(lat=lat, lon=lon, seen_pos=age)
        return out

    def pick(self, kind, items):
        """[(time, freq_hz, data)] to send from what one VFO gave; what another VFO already sent is not new."""
        if kind in ("adsb", "fr24"):
            ac = [x for x in map(self.aircraft, items) if x]
            return [(time.time(), 1090000000, {"ac": ac[:200]})] if ac else []
        out, mono = [], time.monotonic()
        ident = self.rules().FIELDS[kind][0]
        for t, hz, d in items:
            key = (kind,) + tuple(str(d.get(k)) for k in ident if k != "freq_hz")
            if kind == "ism":
                if ism_cat(str(d.get("model", "")), d) not in self.cats:
                    continue                        # this kind of device is not ticked
                # the same sensor at most this often
                if mono - self.ism_at.get(key, -1e9) < self.rates["ism_repeat_s"]:
                    continue
            data = self.fresh(key, d)
            if data is None:
                continue
            if kind == "ism":
                self.ism_at[key] = mono
                if len(self.ism_at) > 500:
                    self.ism_at = {k: x for k, x in self.ism_at.items() if mono - x < self.rates["ism_repeat_s"]}
            out.append((t, hz, data))
        return out

    def kinds_due(self, kinds):
        self.rules()
        every = {"adsb": self.rates["adsb_s"], "fr24": self.rates["adsb_s"], "sonde": self.rates["sonde_s"], "ism": 5}
        mono = time.monotonic()
        due = [k for k in kinds if mono >= self.due[k]]
        for k in due:
            self.due[k] = mono + every[k] - 0.5
        return due

    @staticmethod
    def ask(port, kinds):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/community_out?kinds={','.join(kinds)}", timeout=3) as r:
                return json.load(r)
        except (OSError, ValueError):
            return None

    def poll(self, uid, device, kinds, publish, cats=("weather",), listed=True):
        """One round: publish(topic, payload) for what is new. The receiver is one for all VFOs: only one of them is asked."""
        self.cats = set(cats)
        due = self.kinds_due(kinds)
        if not due:
            return
        loc = None
        for v in self.vfos_fn():
            if not due:
                return
            got = self.ask(v["port"], due)
            if not got:
                continue
            asked = due
            due = [k for k in due if k != "fr24"]
            for kind in asked:
                dec = "adsb" if kind == "fr24" else kind
                for t, hz, data in self.pick(kind, got.get(kind) or []):
                    loc = loc or self.place_fn()
                    m = {"v": 1, "id": str(uuid.uuid4()), "ts": _iso(t), "uid": uid, "sw": self.version_fn(), "loc": loc,
                         "vfo": "FR24" if kind == "fr24" else v["name"], "dev": "fr24" if kind == "fr24" else got.get("dev"),
                         "freq_hz": hz, "dec": dec, "data": data}
                    if not listed:                  # not in the list of members: no position, shown as anonym
                        m.update(loc={"prec": "hidden"}, listed=False)
                    payload = json.dumps(m, separators=(",", ":"), default=str)
                    publish(f"radimcom/v1/community/{uid}/device/{device}/dec/{dec}", payload)
