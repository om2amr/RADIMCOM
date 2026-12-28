"""RADIMCOM community, SETTINGS › NETWORK › COMMUNITY: the account (registration with a key that the admin of the server
approves), the state of the station shared with the other members, and the members for the COMMUNITY tab
(community_users.py). Run by the launcher; nothing is connected without an active account.

    register → the admin approves → the user enters the key → activate → "share" on → MQTT over TLS:
      radimcom/v1/community/<userid>/device/<device>/ + station-state   who, where, what the VFOs do (retained): at the start,
                                                                        at a change, every 5 min
                                                        status          online / offline (retained, last will)
      <device> = "radimcom" unless the user chose another name (two PCs with one account); a Raspberry Pi is "Pi-…"
    "connect" off (DISCONNECT in the settings) → no connection, also after a restart; the other choices stay
    "receive" on (by itself after the activation) → the same two topics of all the members, and the announcement of the admin;
      "recv" (kinds) → their decoded data for COD and the COM map, only while a page asks (community_dec.py)

Nothing is ever done because of a message. Never sent: the e-mail, names of VFOs, serial numbers and
addresses of the sources, notes of the antennas, the decoders of a VFO that follows a satellite (only the satellite, the mode and
the frequency without Doppler). Only the decoders of DECODERS are named; CW, RTTY, POCSAG, SSTV, WEFAX, DAB and DSD never are.

The server side is in server/ (API: server/README.md). Settings, password and token: data\\community.json; the page never
gets the password or the token.

Cost: off = no thread, no connection. On = one network thread of paho that waits on the socket; with "share" one more thread
that reads /api/state of each VFO every POLL_S (a few ms).
"""
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import antennas
import community_dec
import community_out
import community_users
import community_vfo
import location
import mqtt
import station
from paths import data

CFG_FILE = data("community.json")
SERVER = "https://radimcom.iotsensor.link"
topic_of = community_users.topic_of
DECODERS = community_users.DECODERS
PRECISIONS = ("grid6", "grid4", "exact", "hidden")
POLL_S = 15                 # how often the VFOs are read; so also the shortest time between two messages
HEARTBEAT_S = 300
CHECK_S = 60                # how often an open page asks the server about a waiting application
NICK_RE = re.compile(r"[A-Za-z0-9_]{2,16}")
DEVICE_RE = re.compile(r"(?!pi-)[a-z0-9_-]{1,20}", re.I)

DEFAULTS = {"server": SERVER, "connect": True, "share": False, "receive": True, "recv": [], "send": [], "ism_cats": ["weather"], "prec": "grid6", "qth": "", "msg": "", "listed": True, "share_vfo": True, "blocked": [],
            "device": "radimcom", "install_id": "", "userid": "", "nick": "", "email": "", "note": "", "status": "", "reason": "", "reset": "",
            "key_issued": False, "mqtt": None, "api_token": ""}
ACCOUNT = ("userid", "nick", "email", "note", "status", "reason", "reset", "key_issued", "mqtt", "api_token")   # what FORGET clears


class ApiError(Exception):
    """The server refused (code = HTTP), or it does not answer (code = 0)."""
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def userid(nick, grid6):
    """<nick>-<4 digits>: the same nick at the same locator gives the same id (reinstalled PC), see poznamky_community 2.1."""
    h = hashlib.sha256(f"radimcom-uid-v1|{nick.lower()}|{grid6.upper()}".encode()).hexdigest()
    return f"{nick}-{int(h[:8], 16) % 10000:04d}"


def nick_from_call(call):
    """The callsign as a nick: without / and at most 16 characters."""
    return re.sub(r"[^A-Za-z0-9_]", "", call or "")[:16]


def place(lat, lon, alt_m, prec):
    """The position as exact as the user allows (the same form as rpi/community_pi.py)."""
    if prec == "hidden":
        return {"prec": "hidden"}
    g6 = location.latlon_to_locator(lat, lon)
    if prec == "exact":
        return {"lat": round(lat, 4), "lon": round(lon, 4), "alt": round(alt_m), "grid": g6, "prec": "exact"}
    grid = g6[:4] if prec == "grid4" else g6
    clat, clon = location.locator_to_latlon(grid)
    n = 2 if prec == "grid4" else 3
    return {"lat": round(clat, n), "lon": round(clon, n), "grid": grid, "prec": prec}


def antenna(aid):
    a = antennas.get(aid)
    return a and {k: a[k] for k in ("name", "type", "ranges", "pol", "gain_dbi", "height_m", "outdoor", "rotor")}


def vfo_row(name, s):
    """One VFO for the message from its /api/state (None = it does not answer)."""
    s = s or {}
    row = {"vfo": name, "on": s.get("status") == "running"}
    if not row["on"]:
        return row
    info = s.get("dev_info") or {}
    rng = s.get("range")
    if s.get("cmty_src"):                   # listens to a VFO of another member (community_vfo.py): nothing here is ours
        row["via"] = str(s["cmty_src"])[:40]
        return row
    row["dev"] = {"type": s.get("driver"), "model": info.get("usb") or info.get("tuner"),
                  "range_hz": [round(x) for x in rng] if rng else None}
    row["ant"] = antenna(s.get("antenna"))
    mode = None if s.get("dab") or s.get("mode") == "DSD" else s.get("mode")     # DAB and DSD are not named
    if s.get("trsp_sat"):                   # follows a satellite: its name, the mode and the frequency without Doppler (a steady
        row.update(sat=str(s["trsp_sat"])[:60], freq_hz=s.get("trsp_hz"), mode=mode)      # one: no message at every retune)
        return row
    gain = s.get("gain")
    auto = gain == "auto" or bool(s.get("smart_agc"))
    row.update(freq_hz=round(s.get("tune_hz") or 0), mode=mode, bw_hz=round((s.get("bandwidth") or {}).get(mode) or 0) or None,
               squelch_db=s["squelch"] if (s.get("squelch") or -120) > -120 else None,
               gain={"mode": "auto" if auto else "manual", "db": None if gain == "auto" else gain},
               sample_rate=s.get("sample_rate"), decoders=[d for d in DECODERS if s.get(d) is True],
               s_dbfs=s.get("smeter"))
    return row


def signature(vfos):
    """What counts as a change of the VFOs: not the S-meter, nor a gain that RADIMCOM sets by itself."""
    out = []
    for r in vfos:
        r = {k: v for k, v in r.items() if k != "s_dbfs"}
        if (r.get("gain") or {}).get("mode") == "auto":
            r["gain"] = "auto"
        out.append(r)
    return json.dumps(out, sort_keys=True)


def _utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Community:
    def __init__(self, vfos_fn, version_fn):
        self.vfos_fn, self.version_fn = vfos_fn, version_fn
        self.lock = threading.RLock()       # settings
        self.api_lock = threading.Lock()    # one request to the server at a time
        self.cfg = self._load()
        self.t0 = time.monotonic()
        self.client = self.thread = None
        self.wake = threading.Event()
        self.conn = {"status": "off", "error": "", "since": None, "tx": 0, "last": None}
        self.users, self.txn = community_users.Users(), community_users.Rate()
        self.dec = community_dec.Decoded()
        self.out = community_out.Sender(vfos_fn, self._place, version_fn)
        self.vfo = community_vfo.CommunityVfo(self)
        self.sent = None                    # the last message, shown on the page
        self.checked = 0.0
        self.pool = None

    # ---------- settings ----------

    def _load(self):
        try:
            with open(CFG_FILE, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        return {**DEFAULTS, **{k: v for k, v in (d if isinstance(d, dict) else {}).items() if k in DEFAULTS}}

    def _save(self, **changes):
        with self.lock:
            self.cfg = {**self.cfg, **changes}
            tmp = CFG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, indent=2, ensure_ascii=False)
            os.replace(tmp, CFG_FILE)

    def public(self):
        """For the page: no password, no token."""
        c, st = self.cfg, station.load()
        d = {k: c[k] for k in DEFAULTS if k not in ("mqtt", "api_token", "install_id")}
        d.update(conn=dict(self.conn), sent=self.sent, has_token=bool(c["api_token"]), dec_out=self.out.hour(),
                 broker=f"{c['mqtt']['host']}:{c['mqtt']['port']}" if c["mqtt"] else "",
                 station={"locator": self.grid6(st), "callsign": st["callsign"], "nick": nick_from_call(st["callsign"]),
                          "set": self.has_place()})
        return d

    @staticmethod
    def grid6(st):
        return location.latlon_to_locator(st["lat"], st["lon"])

    @staticmethod
    def has_place():
        """False while the station still has the default position (it would register somebody elsewhere)."""
        st = station.load()
        return (st["lat"], st["lon"]) != (location.DEFAULT_LAT, location.DEFAULT_LON)

    def set(self, j):
        """SAVE: what is shared."""
        new = {}
        for k in ("connect", "share", "receive", "listed", "share_vfo"):
            if k in j:
                new[k] = bool(j[k])
        if "recv" in j:                  # the decoded data of the others shown in COD and on the COM map
            new["recv"] = [k for k in community_dec.KINDS if k in (j["recv"] or [])]
        if "send" in j:                  # the decoded data of the own VFOs sent to the others (only with share)
            new["send"] = [k for k in community_out.SEND if k in (j["send"] or [])]
        if "ism_cats" in j:
            new["ism_cats"] = [k for k in community_out.ISM_CATS if k in (j["ism_cats"] or [])]
        for k, n in (("qth", 60), ("msg", 140)):
            if k in j:
                new[k] = " ".join(str(j[k] or "").split())[:n]
        if "prec" in j:
            if j["prec"] not in PRECISIONS:
                raise ValueError("unknown precision of the position")
            new["prec"] = j["prec"]
        if "device" in j:
            new["device"] = str(j["device"] or "").strip() or DEFAULTS["device"]
            if not DEVICE_RE.fullmatch(new["device"]):
                raise ValueError("the name of this PC: 1 to 20 letters, digits, _ or -, not beginning with Pi-")
        if new.get("share") and self.cfg["status"] != "ACTIVE":
            raise ValueError("register and activate the account first")
        self._save(**new)
        self.apply()
        self.wake.set()

    # ---------- the API of the server ----------

    def api(self, method, path, body=None, token=False, server=None):
        base = (server or self.cfg["server"]).rstrip("/")
        u = urlsplit(base)
        if u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost"):
            raise ApiError(0, "the address of the server must start with https://")
        h = {"Content-Type": "application/json", "User-Agent": "RADIMCOM"}
        if token:
            h["Authorization"] = "Bearer " + self.cfg["api_token"]
        req = urllib.request.Request(f"{base}/api/v1/{path}", method=method, headers=h,
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read(200000))
        except urllib.error.HTTPError as e:
            try:
                text = json.loads(e.read(2000))["error"]
            except (ValueError, KeyError, TypeError):
                text = f"HTTP {e.code}"
            raise ApiError(e.code, str(text)[:300]) from None
        except (OSError, ValueError) as e:
            raise ApiError(0, f"the server does not answer ({getattr(e, 'reason', e)})") from None
        if not isinstance(d, dict):
            raise ApiError(0, "unexpected answer of the server")
        return d

    def register(self, j):
        c, st = self.cfg, station.load()
        if c["status"] not in ("", "PENDING", "REJECTED"):
            raise ValueError("there is an account already")
        if not self.has_place():
            raise ValueError("set your position in SETTINGS › STATION first")
        nick, email = str(j.get("nick") or "").strip(), str(j.get("email") or "").strip()
        if not NICK_RE.fullmatch(nick):
            raise ValueError("the nick has 2 to 16 letters without accents, digits or _")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("enter your e-mail (only the admin sees it)")
        if j.get("terms") is not True:
            raise ValueError("accept the terms first")
        grid, inst = self.grid6(st), c["install_id"] or str(uuid.uuid4())
        self._save(install_id=inst)             # kept also when the answer is lost: the server knows us by it
        uid, note = userid(nick, grid), str(j.get("note") or "").strip()[:300]
        server = str(j.get("server") or c["server"]).strip().rstrip("/")
        d = self.api("POST", "register", {"userid": uid, "nick": nick, "grid6": grid, "install_id": inst, "email": email,
                                          "callsign": bool(station.CALL_RE.match(nick.upper())), "note": note,
                                          "sw": self.version_fn(), "terms": True}, server=server)
        self._save(server=server, userid=uid, nick=nick, email=email, note=note, status=d.get("status") or "PENDING", reason="",
                   reset="", key_issued=False)

    def activate(self, j):
        if not self.cfg["userid"]:
            raise ValueError("register first")
        d = self.api("POST", "activate", {"userid": self.cfg["userid"], "install_id": self.cfg["install_id"],
                                          "key": str(j.get("key") or "")[:20]})
        self._save(status="ACTIVE", connect=True, mqtt=self._login(d), api_token=d["api_token"], reset="", key_issued=False)
        self.apply()

    @staticmethod
    def _login(d):
        m = d["mqtt"]
        return {"host": str(m["host"]), "port": int(m["port"]), "tls": True, "user": str(m["user"]), "password": str(m["password"])}

    def password(self, _j):
        self._save(mqtt=self._login(self.api("POST", "me/password", {}, token=True)))
        self.apply()

    def ask_key(self, _j):
        """A lost login: the admin issues a new key, the old login works until it is entered."""
        self.api("POST", "me/reset", {"userid": self.cfg["userid"], "install_id": self.cfg["install_id"]})
        self._save(reset="PENDING", key_issued=False)

    def delete(self, _j):
        """Deletes the account on the server (an account that is gone there already is only forgotten here)."""
        self.stop()
        try:
            self.api("DELETE", "me", token=True)
        except ApiError as e:
            if e.code != 401:
                self.apply()
                raise
        self.forget({})

    def forget(self, _j):
        """Forgets the account in this RADIMCOM only (the settings of sharing stay)."""
        self._save(share=False, **{k: DEFAULTS[k] for k in ACCOUNT})
        self.apply()

    def check(self):
        """The page is open and something waits for the admin: ask the server, at most once in CHECK_S."""
        c = self.cfg
        if not (c["userid"] and (c["status"] in ("PENDING", "APPROVED") or c["reset"])) or time.monotonic() - self.checked < CHECK_S:
            return
        self.checked = time.monotonic()
        threading.Thread(target=self._check, name="community-check", daemon=True).start()

    def _check(self):
        with self.api_lock:
            c = self.cfg
            try:
                d = self.api("GET", f"register/{quote(c['userid'])}?install_id={c['install_id']}")
            except ApiError as e:
                if e.code == 404 and c["status"] != "ACTIVE":
                    self._save(status="REJECTED", reason="the server no longer knows this application")
                return
            if self.cfg["userid"] != c["userid"]:
                return
            if c["status"] == "ACTIVE":         # waits for a new key
                self._save(reset=d.get("reset") or "", key_issued=bool(d.get("key_issued")))
            elif d.get("status") in ("PENDING", "APPROVED", "REJECTED"):
                self._save(status=d["status"], key_issued=bool(d.get("key_issued")), reason=str(d.get("reason") or "")[:300])

    # ---------- the connection ----------

    def wanted(self):
        c = self.cfg
        return bool(c["connect"] and (c["share"] or c["receive"]) and c["status"] == "ACTIVE" and c["mqtt"])

    def apply(self):
        """Starts, restarts or stops the connection by the settings."""
        with self.lock:
            m = self.cfg["mqtt"] if self.wanted() else None
            want = (m, self.cfg["share"], self.cfg["receive"], self.cfg["device"])     # a change = a new connection: the last will, the topics
            share = want[1]
            if self.client is not None and want == self.client.community_want:
                return
            self.stop()
            if not m:
                return
            uid = self.cfg["userid"]
            self.conn.update(status="connecting", error="", since=None)
            try:
                # paho with MQTT 3.1.1: with 5 a refused message ends its thread (server/README.md)
                cl = mqtt.make_client({"user": m["user"], "password": m["password"], "tls": m["tls"]},
                                      f"{uid}-{self.cfg['install_id'][:6]}")
                cl.community_want = want
                if share:
                    cl.will_set(topic_of(uid, want[3], "status"), "offline", qos=1, retain=True)
                cl.on_connect, cl.on_disconnect, cl.on_message = self._on_connect, self._on_disconnect, self._on_message
                self.client = cl
                cl.connect_async(m["host"], m["port"], 60)
                cl.loop_start()
            except Exception as e:              # paho missing, no CA certificates …
                self.client = None
                self.conn.update(status="error", error=str(e))
                return
            if share:
                self.thread = threading.Thread(target=self._run, args=(cl,), name="community", daemon=True)
                self.thread.start()
                threading.Thread(target=self._send, args=(cl,), name="community-send", daemon=True).start()

    def stop(self):
        with self.lock:
            cl, self.client = self.client, None
            self.conn.update(status="off", error="", since=None)
        self.wake.set()
        self.users.clear()
        self.dec.clear()
        if cl is None:
            return
        login, share, _, device = cl.community_want
        renamed = device != self.cfg["device"]

        def bye():
            try:
                if share and cl.is_connected():
                    if renamed:                 # the old name goes away from the list of the others
                        cl.publish(topic_of(login["user"], device, "station-state"), "", qos=1, retain=True)
                    cl.publish(topic_of(login["user"], device, "status"), "" if renamed else "offline", qos=1, retain=True).wait_for_publish(3)
                cl.disconnect()
                cl.loop_stop()
            except Exception:
                pass
        t = threading.Thread(target=bye, name="community-stop", daemon=True)
        t.start()
        t.join(4)                               # "offline" must not come after the "online" of the next connection

    def _on_connect(self, cl, _u, _flags, rc, _props):
        if cl is not self.client:
            return
        if rc.is_failure:
            self.conn.update(status="error", error=f"refused: {rc} (blocked, deleted or a newer login)", since=None)
            return
        self.conn.update(status="connected", error="", since=time.time())
        login, share, receive, device = cl.community_want
        if share:
            cl.publish(topic_of(login["user"], device, "status"), "online", qos=1, retain=True)
            self.out.reset()
            cl.subscribe(community_users.TOP + "sys/config", 0)     # the intervals of the sent data
        for t in self.vfo.topics(login["user"], device, share, receive):
            cl.subscribe(t, 1)
        if receive:
            self.users.clear()                  # the broker sends the last state of all again; a deleted member is not among them
            cl.subscribe([(t, 0) for t in community_users.TOPICS])
            self.dec.resubscribe(cl)       # what a page was looking at
        self.wake.set()

    def _on_message(self, cl, _u, msg):
        if cl is not self.client:
            return
        if msg.topic == community_users.TOP + "sys/config":
            self.out.server_config(msg.payload)
        elif "/vfo/" in msg.topic:
            self.vfo.message(cl, msg.topic, msg.payload, bool(msg.retain))
        elif "/dec/" in msg.topic:
            self.users.rx.add()
            self.dec.message(msg.topic, msg.payload, self.cfg["userid"], cl)
        else:
            self.users.message(msg.topic, msg.payload, bool(msg.retain))

    def _on_disconnect(self, cl, _u, _flags, rc, _props):
        if cl is self.client and self.conn["status"] == "connected":
            self.conn.update(status="connecting", since=None, error=f"disconnected: {rc}" if rc.is_failure else "")

    # ---------- the decoded data of the own VFOs (community_out.py) ----------

    def _place(self):
        st = station.load()
        return place(st["lat"], st["lon"], st["alt_m"], self.cfg["prec"])

    def _send(self, cl):
        def publish(topic, payload):
            if cl is self.client:
                cl.publish(topic, payload, qos=0)
                self.txn.add()
                self.out.count(len(payload))
        while cl is self.client:
            try:
                if self.cfg["send"] and cl.is_connected():
                    self.out.poll(self.cfg["userid"], cl.community_want[3], self.cfg["send"], publish, self.cfg["ism_cats"], self.cfg["listed"])
            except Exception as e:              # a bad answer of a VFO must not end the sending
                self.conn["error"] = f"{type(e).__name__}: {e}"
            time.sleep(5)

    # ---------- the decoded data of the others (COD, COM map) ----------

    def decoded(self, kind, since):
        c, cl = self.cfg, self.client
        if kind not in c["recv"] or not c["receive"] or cl is None or self.conn["status"] != "connected":
            if kind in community_dec.KINDS and kind not in c["recv"]:
                self.dec.drop(kind, cl)
            return {"on": False, "n": 0, "msgs": []}
        d = self.dec.read(kind, since, cl)
        hidden = self.users.unlisted()          # their Pis send too and do not know the choice
        if hidden:
            d["msgs"] = [dict(m, anon=True, loc={"prec": "hidden"}) if m["uid"] in hidden else m for m in d["msgs"]]
        return d

    # ---------- the COMMUNITY tab ----------

    def tab(self, rev=None):
        """The key (rev None: only the connection and the announcement) or the table; the same rev = nothing new."""
        c, u = self.cfg, self.users
        d = {"active": c["status"] == "ACTIVE", "connect": c["connect"], "share": c["share"], "receive": c["receive"], "status": self.conn["status"],
             "error": self.conn["error"], "ann": u.ann}
        if rev is None:
            return d
        d.update(rev=u.rev, uid=c["userid"], device=c["device"], tx_h=self.txn.hour(), rx_h=u.rx.hour())
        if rev != u.rev:
            st = station.load()
            here = (st["lat"], st["lon"]) if self.has_place() else None
            d["here"] = here
            d["users"], d["hidden"] = u.list(here)
        return d

    # ---------- the state of the station ----------

    @staticmethod
    def _vfo_state(port):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=3) as r:
                return json.load(r)
        except (OSError, ValueError):
            return None

    def read_vfos(self):
        vfos = [(v["name"], v["port"]) for v in self.vfos_fn()]
        if self.pool is None:
            self.pool = ThreadPoolExecutor(4, "community-vfo")
        states = list(self.pool.map(self._vfo_state, [p for _, p in vfos]))
        return self.vfo.rows([vfo_row(n, s) for (n, _), s in zip(vfos, states)], states)

    def message(self, vfos):
        c, st = self.cfg, station.load()
        m = {"v": 1, "ts": _utc(), "uid": c["userid"], "sw": self.version_fn(), "listed": c["listed"]}
        if not c["listed"]:                     # online for the server, nothing about the person or the station
            return m
        m.update(nick=c["nick"], callsign=bool(station.CALL_RE.match(c["nick"].upper())),
                 loc=place(st["lat"], st["lon"], st["alt_m"], c["prec"]), qth=c["qth"], msg=c["msg"],
                 uptime_s=round(time.monotonic() - self.t0), share={"decoders": [k for k in community_out.KINDS if k in c["send"] or (k == "adsb" and "fr24" in c["send"])], "vfo_settings": c["share_vfo"]})
        if c["share_vfo"]:
            m["vfos"] = vfos
        return m

    def _run(self, cl):
        """While this client is the wanted one: reads the VFOs, sends a change at once and the state every HEARTBEAT_S."""
        sig, last, since = None, 0.0, None
        while cl is self.client:
            self.wake.clear()
            try:
                if self.conn["status"] == "connected":
                    c = self.cfg
                    vfos = self.read_vfos() if c["listed"] and c["share_vfo"] else []
                    st = station.load()
                    new = signature(vfos) + json.dumps([c[k] for k in ("listed", "share_vfo", "prec", "qth", "msg")]
                                                       + [st["lat"], st["lon"]])
                    now = time.monotonic()
                    if new != sig or now - last >= HEARTBEAT_S or since != self.conn["since"]:
                        m = self.message(vfos)
                        if cl is not self.client:
                            break
                        cl.publish(topic_of(c["userid"], cl.community_want[3], "station-state"), json.dumps(m, separators=(",", ":"), ensure_ascii=False), qos=1, retain=True)
                        sig, last, since = new, now, self.conn["since"]
                        self.sent = m
                        self.txn.add()
                        self.conn.update(tx=self.conn["tx"] + 1, last=time.time())
            except Exception as e:              # a VFO with an unexpected state must not end the sharing
                self.conn["error"] = f"{type(e).__name__}: {e}"
            self.wake.wait(POLL_S)


def register(app, vfos_fn):
    from flask import jsonify, request

    import update_check
    com = Community(vfos_fn, lambda: update_check.own_version() or "")

    def same_host():
        origin = request.headers.get("Origin")
        return not origin or urlsplit(origin).hostname == urlsplit(request.host_url).hostname

    @app.route("/api/community", methods=["GET", "POST"])
    def api_community():
        """SETTINGS › COMMUNITY: the account, what is shared, the connection. POST: what is shared."""
        if request.method == "POST":
            return act(com.set)
        com.check()
        return jsonify(com.public())

    @app.route("/api/community/info")
    def api_community_info():
        """The terms of the server (before the registration)."""
        try:
            d = com.api("GET", "info", server=request.args.get("server") or None)
            return jsonify(terms=str(d.get("terms") or "")[:20000], version=d.get("version"))
        except ApiError as e:
            return jsonify(error=str(e)), 502

    @app.route("/api/community/dec")
    def api_community_dec():
        """COD and the COM map: ?kind=adsb|sonde|ism&since=N, the decoded data of the other members."""
        return jsonify(com.decoded(request.args.get("kind", ""), request.args.get("since", 0, type=int)))

    @app.route("/api/community/users")
    def api_community_users():
        """The COMMUNITY tab: the members (?rev=N of the last answer; without it only the state for the key)."""
        return jsonify(com.tab(request.args.get("rev", type=int)))

    @app.route("/api/community/user/<uid>")
    def api_community_user(uid):
        u = com.users.one(uid)
        return jsonify(u) if u else (jsonify(error="this member is not in the list any more"), 404)

    def act(fn):
        if not same_host():
            return jsonify(error="only from this RADIMCOM page"), 403
        try:
            with com.api_lock:
                fn(request.get_json(force=True, silent=True) or {})
        except ApiError as e:
            return jsonify(error=str(e)), 502
        except (ValueError, TypeError, KeyError, OSError) as e:
            return jsonify(error=str(e)), 400
        return jsonify(com.public())

    for name, fn in (("register", com.register), ("activate", com.activate), ("password", com.password),
                     ("ask_key", com.ask_key), ("delete", com.delete), ("forget", com.forget)):
        app.add_url_rule(f"/api/community/{name}", f"api_community_{name}", (lambda fn: lambda: act(fn))(fn), methods=["POST"])

    community_vfo.register(app, com, same_host)     # LISTEN: the VFO of a member as a source here
    com.apply()
    return com
