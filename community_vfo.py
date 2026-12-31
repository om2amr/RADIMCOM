"""LISTEN: the VFO of another member of the community as the source of a VFO here (static/cmtyvfo.js, SETTINGS › SDR SOURCES).

The samples go directly between the two RADIMCOMs by the SpyServer protocol (spyshare.py of the owner, spyserver.py here). The
broker only introduces them, both messages not retained, read only by the two members (rights: server/community_account.py):

    <owner>/device/<host>/vfo/<vfo>/req/<who asks>    {"v": 1, "ts", "id"}
    <owner>/device/<host>/vfo/<vfo>/ans/<who asks>    {"v": 1, "id", "ok": true, "host", "lan", "port", "ticket"},
                                                      {"v": 1, "id", "ok": true, "relay", "ticket"} or
                                                      {"v": 1, "id", "ok": false, "why": "off" | "blocked" | "full" | …}

The ticket (spyshare.py) lets that member in for a while. The source in vfos.json is "cmty:<userid>/<host>/<vfo>", never the IP
address: before each connection the VFO process asks the launcher (resolve) and the launcher asks the owner.

Owner side: only a VFO with "Community" on in SETTINGS › SPYSERVER, only while the station is shared. Whether the internet reaches
the port is checked by the community server (me/portcheck) every PORTS_S; the members see it ("open"). When it does not, the
samples go over the relay of that server, only to a listener whom the admin of the community made a VIP ("relay", community_tunnel.py): the I/Q at most RELAY_BW wide, the address of the owner stays unknown.

RETURN: what the VFO had before is in data\\vfo_return.json (its entry of vfos.json and its settings).

Cost: nothing while nobody asks; a port check in 30 minutes while a VFO is shared.
"""
import ipaddress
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

import community_tunnel
import community_users as cu
from paths import data

PREFIX = "cmty:"
SRC_RE = re.compile(r"cmty:([A-Za-z0-9_]{2,16}-\d{4})/([A-Za-z0-9_-]{1,64})/([A-Z])")
TICKET_RE = re.compile(r"[0-9a-f]{32}")
RETURN_FILE = data("vfo_return.json")
ASK_S = 10                          # how long the answer of the owner is waited for
KEEP_S, KEEP_BAD_S = 60, 15         # an answer is used again for so long (the VFO tries every 5 s)
PORTS_S, PORTS_BAD_S, PORTS_ASK_S = 1800, 300, 300      # the port check: all right / not reachable / at most so old for an answer
MAX_AGE_S = 300                     # a request older than this (also by a wrong clock) is dropped
RELAY_BW = 160000                   # Hz of I/Q over the relay, over 80 kHz in 8 bits (spyserver.py RELAY_16BIT): at most ~2.7 Mbit/s with the spectrum
PER_MIN, ALL_PER_MIN = 6, 60        # requests answered: of one member, of all
WHY = {"relay": "the relay of the community server does not answer, try later", "quota": "your relay data of this month is used up",
       "vip": "its port is not reachable and the relay of the community server is only for VIP members: ask the admin of the community",
       "off": "the owner does not share this VFO now", "blocked": "the owner does not let you listen", "full": "all places are taken, try later",
       "kicked": "the owner disconnected you, try again in 10 minutes", "limit": "your listening time is over, others wait; try again in 5 minutes"}


def is_member_src(serial):
    return str(serial or "").startswith(PREFIX)


def label(serial):
    """"Dano · VFO A" of a source, "" for any other."""
    m = SRC_RE.fullmatch(str(serial or ""))
    return f"{m[1].rsplit('-', 1)[0]} · VFO {m[3]}" if m else ""


# ---------- the VFO process ----------

def resolve(serial):
    """"cmty:…" -> (host:port or relay:<session>, ticket) of now, from the launcher of this PC; RuntimeError with the reason."""
    from paths import no_source_setup
    port = no_source_setup()["port"]
    try:
        with open(data("vfos.json"), encoding="utf-8") as f:
            port = int(json.load(f).get("port") or port)
    except (OSError, ValueError):
        pass
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/community/vfo/ticket", data=json.dumps({"src": serial}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=ASK_S + 20) as r:
            d = json.load(r)
            return d["addr"], d["ticket"]
    except urllib.error.HTTPError as e:
        try:
            text = json.loads(e.read(2000))["error"]
        except (ValueError, KeyError, TypeError):
            text = f"HTTP {e.code}"
    except (OSError, ValueError, KeyError) as e:
        text = f"RADIMCOM does not answer ({e})"
    raise RuntimeError(f"{label(serial) or 'community VFO'}: {text}")


# ---------- RETURN ----------

def returns():
    """{letter: {"entry": of vfos.json or None, "cfg": settings}}: what the VFOs that listen to a member had before."""
    try:
        with open(RETURN_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_returns(d):
    tmp = RETURN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, ensure_ascii=False)
    os.replace(tmp, RETURN_FILE)


def remember(new, old_by, read_cfg):
    """SDR SOURCES, after the VFOs stopped and before their settings are removed: a VFO that gets a community source keeps what it
    had; from one community VFO to another the first one stays; any other source = nothing to return to."""
    old, out = returns(), {}
    for v in new:
        n = v["name"]
        if v.get("chain") or not is_member_src(v.get("serial")):
            continue
        was = old_by.get(n)
        if was is not None and not was.get("chain") and is_member_src(was.get("serial")):
            if n in old:
                out[n] = old[n]
        else:
            out[n] = {"entry": was, "cfg": read_cfg(was) if was else {}}
    if out != old:
        save_returns(out)


def rig_vfo():
    """The VFO the FT-897 follows ("" = none): it must not listen to a receiver elsewhere."""
    try:
        with open(data("rig.json"), encoding="utf-8") as f:
            c = json.load(f)
        return str(c.get("vfo") or "") if c.get("port") else ""
    except (OSError, ValueError, AttributeError):
        return ""


# ---------- the launcher ----------

def _public(host):
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return False


def clean_answer(m):
    """The answer of an owner (a stranger): {"ok": True, host, lan, port, ticket}, {"ok": True, relay, ticket}
    or {"ok": False, "why"}; None = not valid."""
    if not isinstance(m, dict):
        return None
    if m.get("ok") is not True:
        return {"ok": False, "why": m.get("why") if m.get("why") in WHY else "off"}
    host, port, ticket, lan = m.get("host"), m.get("port"), m.get("ticket"), m.get("lan")
    if not (isinstance(ticket, str) and TICKET_RE.fullmatch(ticket)):
        return None
    if "relay" in m:
        ok = isinstance(m["relay"], str) and TICKET_RE.fullmatch(m["relay"])
        return {"ok": True, "relay": m["relay"], "ticket": ticket} if ok else None
    if not (isinstance(host, str) and _public(host) and type(port) is int and 0 < port < 65536):
        return None
    try:
        a = ipaddress.ip_address(lan)
        lan = str(a) if a.version == 4 and a.is_private and not a.is_loopback and not a.is_link_local else ""
    except ValueError:
        lan = ""
    return {"ok": True, "host": host, "lan": lan, "port": port, "ticket": ticket}


class CommunityVfo:
    """Both sides in the launcher; com = community.Community (its settings, connection, API and VFOs)."""

    def __init__(self, com):
        self.com = com
        self.pool = ThreadPoolExecutor(4, "cmty-vfo")     # (its threads start with the first job)
        self.lock = threading.Lock()
        self.waiting = {}               # id -> [source, Event, answer]: our requests
        self.kept = {}                  # source -> (monotonic, (addr, ticket) or the error text)
        self.asking = {}                # source -> Lock: one request at a time
        self.seen = []                  # (monotonic, userid) of the requests of the last minute
        self.offers = {}                # source -> the device for SDR SOURCES (LISTEN)
        self.ip = ""
        self.ports = {}                 # port -> reachable from the internet
        self.ports_at, self.ports_err, self.checking = None, "", False
        self.relay = False              # the server has a relay
        self.tunnels = community_tunnel.Owner()

    # ----- the broker -----

    def topics(self, uid, device, share, receive):
        return ([f"{cu.topic_of(uid, device, 'vfo')}/+/req/+"] if share else []) + ([f"{cu.TOP}+/device/+/vfo/+/ans/{uid}"] if receive else [])

    def message(self, cl, topic, payload, retained):
        """The thread of paho: nothing that waits."""
        p = topic[len(cu.TOP):].split("/")
        if retained or len(payload) > 2000 or len(p) != 7 or p[1] != "device" or p[3] != "vfo":
            return
        owner, host, vfo, kind, who = p[0], p[2], p[4], p[5], p[6]
        try:
            m = json.loads(payload)
        except (ValueError, RecursionError):
            return
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or len(m["id"]) > 40:
            return
        uid, device = self.com.cfg["userid"], self.com.cfg["device"]
        if kind == "ans" and who == uid:
            with self.lock:
                w = self.waiting.get(m["id"])
            if w and w[0] == f"{PREFIX}{owner}/{host}/{vfo}":
                w[2] = clean_answer(m)
                w[1].set()
        elif kind == "req" and owner == uid and host == device and cu.UID_RE.fullmatch(who) and self._take(who, m):    # who == uid: another device of mine
            self.pool.submit(self._answer, cl, topic.rsplit("/req/", 1)[0], vfo, who, m["id"])

    def _take(self, who, m):
        ts, now = cu.when(m.get("ts")), time.monotonic()
        if ts is None or time.time() - ts > MAX_AGE_S:
            return False
        self.seen = [x for x in self.seen if now - x[0] < 60]
        if len(self.seen) >= ALL_PER_MIN or sum(x[1] == who for x in self.seen) >= PER_MIN:
            return False
        self.seen.append((now, who))
        return True

    # ----- the owner -----

    def shares(self):
        c = self.com.cfg
        return bool(c["share"] and c["listed"] and c["share_vfo"])

    def _vfo(self, name, path, body):
        port = next((v["port"] for v in self.com.vfos_fn() if v["name"] == name), None)
        if port is None:
            return None
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/spyshare/{path}", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=4) as r:
                return json.load(r)
        except (OSError, ValueError):
            return None

    def _answer(self, cl, topic, vfo, who, rid):
        try:
            if who in self.com.cfg["blocked"]:
                d = {"ok": False, "why": "blocked"}
            elif not self.shares():
                d = {"ok": False, "why": "off"}
            else:
                d = self._vfo(vfo, "ticket", {"uid": who, "nick": who.rsplit("-", 1)[0]}) or {"ok": False, "why": "off"}
            if d.get("ok"):
                if self.ports_at is None or d["port"] not in self.ports or time.monotonic() - self.ports_at > PORTS_ASK_S:
                    self._check([d["port"]])            # the public address may have changed
                if self.relay and self.ports.get(d["port"]) is not True and who != self.com.cfg["userid"]:
                    d = self._relayed(vfo, who)         # (the relay refuses the owner himself: another device of mine gets the direct answer)
                elif self.ip:
                    import spyshare
                    d = {"ok": True, "host": self.ip, "lan": spyshare.lan_ip(), "port": d["port"], "ticket": d["ticket"]}
                else:
                    d = {"ok": False, "why": "off"}
            if cl is self.com.client:
                cl.publish(f"{topic}/ans/{who}", json.dumps({"v": 1, "id": rid, **d}), qos=1)
        except Exception as e:  # noqa: BLE001 - one bad request must not be silent, nor end anything
            print(f"community VFO: the request of {who} failed ({type(e).__name__}: {e})")

    def _relayed(self, vfo, who):
        """The answer for a port that the internet does not reach: a session of the relay, and our connection to it."""
        from community import ApiError
        try:
            sid = str(self.com.api("POST", "me/relay", {"vfo": f"{self.com.cfg['device']}/{vfo}", "listener": who}, token=True)["id"])
        except (ApiError, KeyError) as e:
            print(f"community VFO: no relay for {who} ({e})")
            return {"ok": False, "why": {403: "vip", 429: "quota"}.get(getattr(e, "code", 0), "relay")}
        d = self._vfo(vfo, "ticket", {"uid": who, "nick": who.rsplit("-", 1)[0], "max_bw": RELAY_BW}) or {"ok": False, "why": "off"}
        if not d.get("ok"):
            return d
        self.tunnels.serve(sid, d["port"])
        return {"ok": True, "relay": sid, "ticket": d["ticket"]}

    def _check(self, ports):
        """Asks the community server which ports the internet reaches, and our public address."""
        try:
            d = self.com.api("POST", "me/portcheck", {"ports": sorted(set(ports))[:8]}, token=True)
            self.relay = d.get("relay") is True
            self.ip = str(d["ip"]) if _public(str(d["ip"])) else ""
            self.ports = {**self.ports, **{int(k): v is True for k, v in d["ports"].items()}}
            self.ports_err = ""
        except Exception as e:  # noqa: BLE001 - shown on the page, tried again
            self.ports_err = str(e)
        self.ports_at = time.monotonic()

    def rows(self, rows, states):
        """What the members see of a shared VFO ("spy"); starts the port check when it is due."""
        ports = []
        for r, s in zip(rows, states):
            m = (s or {}).get("spy_cm")
            if not m or not r["on"] or r.get("via"):
                continue
            ports.append(m["port"])
            r["spy"] = {"max": m["max"], "n": m["n"], "range_hz": m["range_hz"], "ctl": m["ctl"], "open": self.ports.get(m["port"]) is True}
            r["spy"]["relay"] = self.relay and not r["spy"]["open"]
        bad = self.ports_err or not all(self.ports.get(p) for p in ports)
        due = self.ports_at is None or any(p not in self.ports for p in ports) and not self.ports_err \
            or time.monotonic() - self.ports_at > (PORTS_BAD_S if bad else PORTS_S)
        if ports and due and not self.checking:
            self.checking = True

            def run():
                try:
                    self._check(ports)
                finally:
                    self.checking = False
                    self.com.wake.set()
            self.pool.submit(run)
        return rows

    def block(self, uid, on):
        if not cu.UID_RE.fullmatch(uid):
            raise ValueError("not a userid")
        l = [x for x in self.com.cfg["blocked"] if x != uid]
        self.com._save(blocked=(l + [uid])[-500:] if on else l)
        if on:
            for v in self.com.vfos_fn():
                self._vfo(v["name"], "kick", {"uid": uid})

    def state(self):
        """SETTINGS › SPYSERVER: can a VFO be shared with the members, and which ports are reachable."""
        c = self.com.cfg
        why = ("register in SETTINGS › COMMUNITY" if c["status"] != "ACTIVE" else "tick Share, Show me in the list and Share my VFOs in SETTINGS › COMMUNITY"
               if not self.shares() else "" if self.com.conn["status"] == "connected" else "not connected to the community server")
        return {"why": why, "ip": self.ip, "ports": self.ports, "relay": self.relay, "error": self.ports_err, "blocked": c["blocked"]}

    # ----- the listener -----

    def ask(self, src):
        """The answer of the owner (clean_answer); RuntimeError with the reason."""
        m, com = SRC_RE.fullmatch(src), self.com
        cl = com.client
        if not m:
            raise RuntimeError("not a VFO of a member")
        if cl is None or com.conn["status"] != "connected" or not com.cfg["receive"]:
            raise RuntimeError("not connected to the community server")
        rid, w = uuid.uuid4().hex, [src, threading.Event(), None]
        with self.lock:
            self.waiting[rid] = w
        try:
            cl.publish(f"{cu.topic_of(m[1], m[2], 'vfo')}/{m[3]}/req/{com.cfg['userid']}",
                       json.dumps({"v": 1, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "id": rid}), qos=1)
            if not w[1].wait(ASK_S):
                raise RuntimeError("the owner does not answer")
        finally:
            with self.lock:
                self.waiting.pop(rid, None)
        if w[2] is None:
            raise RuntimeError("the answer of the owner is not valid")
        if not w[2]["ok"]:
            raise RuntimeError(WHY[w[2]["why"]])
        return w[2]

    def ticket(self, src):
        """(host:port or relay:<session>, ticket) for a connection now; the last answer is used again for a while."""
        with self.lock:
            lock = self.asking.setdefault(src, threading.Lock())
        with lock:
            t, res = self.kept.get(src, (0, None))
            if res is None or time.monotonic() - t > (KEEP_BAD_S if isinstance(res, str) else KEEP_S):
                try:
                    a = self.ask(src)
                    if "relay" in a:
                        addr = community_tunnel.PREFIX + a["relay"]
                    else:                                         # both behind the same router: its LAN address
                        addr = f"{a['lan'] if a['lan'] and a['host'] == self._own_ip() else a['host']}:{a['port']}"
                    res = (addr, a["ticket"])
                except RuntimeError as e:
                    res = str(e)
                self.kept[src] = (time.monotonic(), res)
        if isinstance(res, str):
            raise RuntimeError(res)
        return res

    def _own_ip(self):
        if not self.ip or self.ports_at is None or time.monotonic() - self.ports_at > PORTS_S:
            self._check([])
        return self.ip

    def is_this_device(self, uid, host):
        """The VFO of this very computer (same member and same device name): it never listens to itself. Another device of the same
        member (a Pi, a notebook with its own name) is a source like any other."""
        return uid == self.com.cfg["userid"] and host == self.com.cfg["device"]

    def owner(self, serial):
        """"Dano · VFO A" of a source; "MY DEVICE · Pi-SDRPI3 A" for a device of the same member."""
        m = SRC_RE.fullmatch(str(serial or ""))
        if m and m[1] == self.com.cfg["userid"]:
            return f"MY DEVICE · {m[2]} {m[3]}"
        return label(serial)

    def listen(self, uid, host, vfo):
        """LISTEN of the COMMUNITY tab: asks the owner, tries the connection and offers the VFO in SDR SOURCES -> its device."""
        import spyserver
        src = f"{PREFIX}{uid}/{host}/{vfo}"
        if not SRC_RE.fullmatch(src):
            raise RuntimeError("not a VFO of a member")
        if self.is_this_device(uid, host):
            raise RuntimeError("this is a VFO of this computer, not another device")
        mine = next((x["name"] for x in self.com.vfos_fn() if x.get("serial") == src), None)
        if mine:                                # one connection per member: a try would end the running one
            raise RuntimeError(f"your VFO {mine} listens to it already")
        u = self.com.users.one(uid)
        v = next((x for d in (u or {}).get("devs", []) if d["host"] == host for x in d["vfos"] or [] if x["vfo"] == vfo), None)
        if v is None:
            raise RuntimeError("this VFO is not in the list any more")
        addr, ticket = self.ticket(src)
        try:
            p = spyserver.probe(addr, ticket=ticket)
        except RuntimeError as e:
            self.kept.pop(src, None)
            mine = " (a device of yours is reached on the same network, or when its port is open from the internet)" if uid == self.com.cfg["userid"] else ""
            raise RuntimeError(f"the VFO is shared, but its computer cannot be reached ({e}){mine}") from None
        if not p["rates"]:
            raise RuntimeError("the band it offers is too narrow")
        s = p["sync"]
        lo, hi, dev = s["iq_min_hz"], s["iq_max_hz"], s["device_hz"]
        tune = v["freq_hz"] if v["freq_hz"] and lo <= v["freq_hz"] <= hi else dev
        init = {"sample_rate": p["rates"][0], "center_hz": float(dev), "tune_hz": float(tune), "spy_full_iq": False, "antenna": ""}
        if v["mode"]:
            init["mode"] = v["mode"]
        dev = f"{host} {vfo}" if host.startswith("Pi-") else v["dev"]["model"] or p["name"]       # a dongle of a Pi: "Pi-SDRPI3 A"
        name = " · ".join(x for x in (dev, (v["ant"] or {}).get("name")) if x)
        self.offers[src] = {"driver": "spyserver", "serial": src, "name": name, "owner": self.owner(src), "member": True, "init": init}
        return dict(self.offers[src], relay=addr.startswith(community_tunnel.PREFIX))

    def devices(self, vfos):
        """SDR SOURCES: the VFOs offered by LISTEN, and those a VFO uses (after a restart of RADIMCOM too)."""
        out = {k: dict(d) for k, d in self.offers.items()}
        for v in vfos:
            if not v.get("chain") and is_member_src(v.get("serial")):
                d = out.setdefault(v["serial"], {"driver": "spyserver", "serial": v["serial"], "name": "VFO of a member of the community",
                                                 "owner": self.owner(v["serial"]), "member": True, "init": v.get("init") or {}})
                d["busy"] = v["name"]
        for d in self._listed():
            out.setdefault(d["serial"], d)
        return list(out.values())

    def _listed(self):
        """Every VFO of another member that lets the members listen (open port or relay) and runs now: a source without its settings
        (init); the owner is asked when a VFO gets it (member_init)."""
        com, res = self.com, []
        if com.client is None or com.conn["status"] != "connected" or not com.cfg["receive"]:
            return res
        for row in com.users.list((0, 0))[0]:
            u = com.users.one(row["uid"]) or {}
            for dv in u.get("devs", []):
                if not dv["up"] or self.is_this_device(row["uid"], dv["host"]):         # another device of mine is a source, this one is not
                    continue
                for v in dv["vfos"] or []:
                    spy = v.get("spy")
                    if not (spy and (spy.get("open") or spy.get("relay") and row["uid"] != com.cfg["userid"]) and v.get("on")):
                        continue                    # the relay never serves my own devices: only an open port is a sure source of mine
                    src = f"{PREFIX}{row['uid']}/{dv['host']}/{v['vfo']}"
                    dev = f"{dv['host']} {v['vfo']}" if dv["pi"] else v["dev"]["model"]      # a Pi has dongles: "Pi-SDRPI3 A"
                    name = " · ".join(x for x in (dev, (v.get("ant") or {}).get("name")) if x) or "VFO of a member of the community"
                    res.append({"driver": "spyserver", "serial": src, "name": name, "owner": self.owner(src), "member": True})
        return res

    def member_init(self, serial):
        m = SRC_RE.fullmatch(str(serial))
        if not m:
            raise RuntimeError("not a VFO of a member")
        return self.listen(m[1], m[2], m[3])["init"]


def register(app, com, same_host):
    from flask import jsonify, request

    import sources
    sources.member_devices = com.vfo.devices
    sources.member_init = com.vfo.member_init

    def post(path, fn):
        def view():
            if not same_host():
                return jsonify(error="only from this RADIMCOM page"), 403
            try:
                return jsonify(fn(request.get_json(force=True, silent=True) or {}))
            except (RuntimeError, ValueError, KeyError, TypeError, OSError) as e:
                return jsonify(error=str(e)), 502 if isinstance(e, RuntimeError) else 400
        app.add_url_rule(f"/api/community/vfo/{path}", f"api_community_vfo_{path}", view, methods=["POST"])

    @app.route("/api/community/vfo")
    def api_community_vfo():
        """SETTINGS › SPYSERVER: the state of the sharing with the members."""
        return jsonify(com.vfo.state())

    @app.route("/api/community/vfo/ticket", methods=["POST"])
    def api_community_vfo_ticket():
        """A VFO process of this PC: {"src": "cmty:…"} -> {"addr", "ticket"}."""
        if request.remote_addr not in ("127.0.0.1", "::1") or request.headers.get("Origin"):
            return jsonify(error="only from this PC"), 403
        try:
            addr, ticket = com.vfo.ticket(str((request.get_json(force=True) or {}).get("src")))
        except RuntimeError as e:
            return jsonify(error=str(e)), 502
        return jsonify(addr=addr, ticket=ticket)

    post("listen", lambda j: com.vfo.listen(str(j.get("uid")), str(j.get("host")), str(j.get("vfo"))))
    post("block", lambda j: (com.vfo.block(str(j.get("uid")), j.get("on") is not False), com.vfo.state())[1])
