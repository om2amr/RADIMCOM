"""SETTINGS › SDR SOURCES: the SDR setup inside RADIMCOM (the launcher), instead of the separate window (setup_web.py).

The page assigns a source to VFO A–D: a local device (RTL-SDR, LimeSDR, Airspy on USB), a dongle of an rtl_tcp server,
a SpyServer, or the dongle of another VFO (chained). APPLY writes vfos.json and restarts only the VFOs that changed:
a VFO that keeps its source keeps its settings (config_X.json: frequency, AGC, memories of the page…), also when it
moves to another letter; a VFO with a new source starts from the defaults (its old settings go to data/config_backup/).
PPM and the upconverter LO typed here are written into the settings of the VFO (they are read at its start).
They are also kept per source in data/dongle_cal.json, so a dongle put on a VFO again gets them back.

The launcher holds the VFO processes in Procs; the routes are /api/sources/*.
Local dongles opened by a running VFO cannot be listed by USB (they are busy): they are taken from vfos.json.
Writing the EEPROM serial numbers needs the dongles free: STOP USB VFOs first (POST /api/sources/stop_usb).
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from flask import jsonify, request

import community_vfo
import serverlog
import setup_sdr
from paths import BASE, data

LOCAL = ("rtl", "lime", "airspy")            # drivers of devices on this PC's USB
UNPLUG_WAIT_S = 30
BACK_WAIT_S = 20
STOP_WAIT_S = 10

usb_lock = threading.Lock()                  # one USB enumeration / EEPROM access at a time
apply_lock = threading.Lock()


def member_devices(vfos):
    """The VFOs of the members of the community as sources (replaced by community_vfo.register)."""
    return []


def member_init(serial):
    """The settings of a VFO of a member for a new source (replaced by community_vfo.register); RuntimeError = cannot be reached."""
    raise RuntimeError("the community is not available")


class Procs:
    """The VFO receiver processes of the launcher (app.py --vfo X), by VFO name."""

    def __init__(self, labels):
        self.p = {}
        self.labels = labels                 # pid -> VFO name (CPU / MEM indicator, sysload.py)

    def start(self, v):
        p = serverlog.spawn([sys.executable, os.path.join(BASE, "app.py"), "--vfo", v["name"]], v["name"],
                            stdin=subprocess.PIPE, cwd=BASE)
        self.p[v["name"]] = p
        self.labels[p.pid] = v["name"]
        return p

    def start_all(self, vfos):
        # VFOs with their own dongle first, chained VFOs (sharing a dongle, "chain": "A") after them.
        for v in sorted(vfos, key=lambda v: bool(v.get("chain"))):
            self.start(v)
            # Dongles are opened one after another; opening them at the same time through libusb is unreliable.
            time.sleep(0.5 if v.get("chain") else 1.5)

    def alive(self, name):
        p = self.p.get(name)
        return p is not None and p.poll() is None

    def stop(self, names):
        """Ends these VFO processes as at the end of RADIMCOM (their input closes), terminates the stuck ones."""
        ps = [(n, self.p.pop(n)) for n in names if n in self.p]
        for _, p in ps:
            try:
                p.stdin.close()
            except OSError:
                pass
        for n, p in ps:
            try:
                p.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
            self.labels.pop(p.pid, None)
            print(f"SDR SOURCES: VFO {n} stopped")

    def all(self):
        return list(self.p.values())


# ---------- what is assigned now ----------

def ident(v, by_name):
    """What the VFO receives from: ("dev", driver, serial) or ("chain", identity of the owner)."""
    if v.get("chain"):
        o = by_name.get(v["chain"])
        return ("chain",) + (ident(o, by_name) if o else ("?", v["chain"]))
    return ("dev", v.get("driver", "rtl"), str(v.get("serial", "")))


def read_cfg(v):
    try:
        with open(data(v["config"]), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, KeyError):
        return {}


CAL_FILE = "dongle_cal.json"                 # ppm / upconverter LO of each source ("driver|serial"), kept when it leaves a VFO


def load_cal():
    try:
        with open(data(CAL_FILE), encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_cal(vfos):
    """Stores the ppm / LO of every VFO with its own source from its settings -> the whole store."""
    cal = load_cal()
    changed = False
    for v in vfos:
        if v.get("chain") or not v.get("serial"):
            continue
        c = read_cfg(v)
        if "ppm" not in c:
            continue
        lo = c.get("lo_offset_hz") or 0
        e = {"ppm": int(c.get("ppm") or 0),
             "lo_mhz": lo / 1e6 if lo and c.get("upconv", "off") != "off" else None}
        k = f"{v.get('driver', 'rtl')}|{v['serial']}"
        if cal.get(k) != e:
            cal[k] = e
            changed = True
    if changed:
        try:
            tmp = data(CAL_FILE + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cal, f, indent=2, ensure_ascii=False)
            os.replace(tmp, data(CAL_FILE))
        except OSError:
            pass
    return cal


def current(vfos, procs):
    """The VFOs for the page: the vfos.json entry with ppm / LO from its settings and whether it runs; "ret" = what RETURN
    gives back (the VFO listens to a member of the community)."""
    out, ret = [], community_vfo.returns()
    for v in vfos:
        c = read_cfg(v)
        x = {k: v.get(k) for k in ("name", "serial", "driver", "chain", "note", "port")}
        x["driver"] = v.get("driver", "rtl") if not v.get("chain") else None
        lo = c.get("lo_offset_hz", (v.get("init") or {}).get("lo_offset_hz", 0)) or 0
        upc = c.get("upconv", (v.get("init") or {}).get("upconv", "off"))
        x.update(ppm=c.get("ppm", (v.get("init") or {}).get("ppm", 0)), lo_mhz=lo / 1e6 if lo and upc != "off" else None,
                 running=procs.alive(v["name"]))
        if not v.get("chain") and community_vfo.is_member_src(v.get("serial")) and v["name"] in ret:
            e = ret[v["name"]].get("entry")
            x["ret"] = f"the dongle of VFO {e['chain']}" if e and e.get("chain") else str(e["serial"]) if e else "no source"
        out.append(x)
    return out


# ---------- the devices ----------

def _vfo_dev_info(vfos):
    """USB name, index and tuner of the devices open in the running VFOs (their /api/state "dev_info"), by VFO name."""
    from concurrent.futures import ThreadPoolExecutor
    from urllib.request import urlopen

    def one(v):
        try:
            with urlopen(f"http://127.0.0.1:{v['port']}/api/state", timeout=1.5) as r:
                return v["name"], json.loads(r.read().decode()).get("dev_info") or {}
        except Exception:
            return v["name"], {}
    if not vfos:
        return {}
    with ThreadPoolExecutor(len(vfos)) as ex:
        return dict(ex.map(one, vfos))


_check_cache = {}                # target -> (time, result): a server that does not answer is not asked again for 10 s
CHECK_TIMEOUT_S = 1.5
CHECK_KEEP_BAD_S = 10.0


def _target(ser):
    """What to ask for a VFO's network dongle: the rtltcp-manager host ("SDR1@host" -> "host"), or host:port of a plain
    rtl_tcp / SpyServer; None if it is not a network address."""
    if "@" in ser:
        return ser.split("@", 1)[1]
    ser = ser.split("://")[-1]
    return ser if ser.count(":") == 1 else None


def _server_checks(targets):
    """{target: [manager dongles] | "ok" | "error text"}, asked in parallel (CHECK_TIMEOUT_S each)."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    import rtltcp

    def one(t):
        c = _check_cache.get(t)
        if c and isinstance(c[1], str) and c[1] != "ok" and time.time() - c[0] < CHECK_KEEP_BAD_S:
            return t, c[1]
        host, port = rtltcp.split_server(t)
        if port is None or port == rtltcp.LIST_PORT:
            found = rtltcp.list_devices([t], timeout=CHECK_TIMEOUT_S, manager_only=True)
            bad = next((str(d["error"]).replace("<urlopen error ", "").rstrip(">") or "no answer" for d in found if d.get("error")), None)
            res = bad or [{"driver": d.get("driver", "rtltcp"), "serial": d["serial"], "name": d["name"],
                           **{k: d[k] for k in ("manager", "stopped", "profile", "spy_ok") if k in d}} for d in found]
        else:
            res = "ok" if rtltcp._port_open(host, port, CHECK_TIMEOUT_S) else f"no answer on {host}:{port}"
        _check_cache[t] = (time.time(), res)
        return t, res
    if not targets:
        return {}
    with ThreadPoolExecutor(min(8, len(targets))) as ex:
        return dict(ex.map(one, targets))


def _vfo_states(vfos):
    """status and error of the running network VFOs (their /api/state), by VFO name; asked in parallel."""
    from concurrent.futures import ThreadPoolExecutor
    from urllib.request import urlopen

    def one(v):
        try:
            with urlopen(f"http://127.0.0.1:{v['port']}/api/state", timeout=1.5) as r:
                s = json.loads(r.read().decode())
            return v["name"], {"status": s.get("status"), "error": s.get("error")}
        except Exception:
            return v["name"], {}
    if not vfos:
        return {}
    with ThreadPoolExecutor(len(vfos)) as ex:
        return dict(ex.map(one, vfos))


def found_servers(setup, servers):
    """rtl_tcp servers found in the LAN (rtltcp-manager broadcast, the last SCAN LAN) that are neither in the server list
    of the page nor used by a VFO: their dongles are offered in the pool, but they are not saved in "rtltcp_servers"."""
    import rtltcp
    rtltcp.listen_start()                              # this (launcher) process hears the broadcasts itself
    hosts = set()
    for s in servers or []:
        s = str(s).strip()
        if s.lower().startswith(rtltcp.SPYSERVER):
            continue
        hosts.add(rtltcp._host_of(s))
    return [f for f in rtltcp.servers_found(setup) if rtltcp._host_of(f) not in hosts and f not in servers]


def list_devices(vfos, procs, servers, found=()):
    """Local devices (USB) + the busy ones of running VFOs + the network ones (found: servers found in the LAN, their
    dongles marked "found", their errors not shown). -> (devices, server errors, no_serials)"""
    busy = [v for v in vfos if not v.get("chain") and v.get("driver", "rtl") in LOCAL and procs.alive(v["name"])]
    with usb_lock:
        # a LimeSDR open in a running VFO is not searched for (it would stay busy); it is listed from vfos.json below
        local = setup_sdr.devices([], lime=not any(v.get("driver") == "lime" for v in busy))
    keys = {(d["driver"], d["serial"]) for d in local}
    info = _vfo_dev_info(busy)
    # a dongle open in a running VFO is listed without a serial number (or not at all): it comes from vfos.json,
    # its USB name, index and tuner from the VFO itself
    for v in busy:
        k = (v.get("driver", "rtl"), str(v.get("serial", "")))
        if k in keys:
            continue
        i = info.get(v["name"]) or {}
        blank = next((d for d in local if d["driver"] == k[0] and not d["serial"]
                      and (i.get("index") is None or d.get("index") == i.get("index"))), None)
        if blank:
            local.remove(blank)
        name = i.get("usb") or (blank or {}).get("name") or setup_sdr.DEVICE_NAMES.get(k[0], k[0])
        local.append({"driver": k[0], "serial": k[1], "name": name, "busy": v["name"], "tuner": i.get("tuner"),
                      "index": i.get("index", (blank or {}).get("index"))})
    net, errors = setup_sdr.net_devices(servers) if servers else ([], [])
    if found:
        have = {(d["driver"], d["serial"]) for d in net}
        # each one by itself and at the same time: switched-off Pis of the last SCAN LAN must not add up
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(min(16, len(found))) as ex:
            seen = ex.map(lambda f: setup_sdr.net_devices([f], manager_only=True)[0], found)
            net += [dict(d, found=True) for devs in seen for d in devs if (d["driver"], d["serial"]) not in have]
    nkeys = {(d["driver"], d["serial"]): d for d in net}
    # the servers of the VFOs' network dongles that were not asked above (found in the LAN, or used by a VFO without
    # being in the list): asked too, in parallel with short timeouts (a negative answer is kept a few seconds), so a
    # switched-off server shows OFFLINE and a stopped dongle STOPPED also while a VFO "uses" it
    netv = [v for v in vfos if not v.get("chain") and v.get("driver") in ("spyserver", "rtltcp")
            and not community_vfo.is_member_src(v.get("serial"))]
    targets = sorted({_target(str(v.get("serial", ""))) for v in netv
                      if (v.get("driver"), str(v.get("serial", ""))) not in nkeys} - {None})
    checks = _server_checks(targets)
    for t, res in checks.items():
        if isinstance(res, list):                    # an rtltcp-manager that answered: its dongles, as when asked
            for d in res:
                if (d["driver"], d["serial"]) not in nkeys:
                    d = dict(d, found=True)
                    net.append(d)
                    nkeys[(d["driver"], d["serial"])] = d
    states = _vfo_states([v for v in netv if procs.alive(v["name"])])

    def server_error(ser):
        t = _target(ser)
        if isinstance(checks.get(t), str):
            return checks[t]
        host = ser.split("@")[-1].split("://")[-1]
        e = next((e for e in errors if host and host in e.split(": ")[0]), None)
        return e.split(": ", 1)[-1] if e else None

    for v in netv:
        drv, ser, alive = v.get("driver"), str(v.get("serial", "")), procs.alive(v["name"])
        k = (drv, ser)
        if k in nkeys:
            if alive:
                nkeys[k]["busy"] = v["name"]
            continue
        err = server_error(ser)
        if not alive and not err:
            continue                                 # not found on a server that answers: "not found" on its VFO
        st = states.get(v["name"]) or {}
        vst = f"VFO {v['name']}: " + (st.get("error") or st.get("status") or "no answer") if alive else ""
        host = ser.split("@")[-1].split("://")[-1]
        if err:
            d = {"driver": drv, "serial": ser, "offline": True, "error": err,
                 "name": vst or f"server {host} does not answer"}
        else:                                        # its server answers, the probe of the dongle itself is refused
            d = {"driver": drv, "serial": ser, "name": f"{setup_sdr.DEVICE_NAMES[drv]} · " + (vst or "connected")}
        if alive:
            d["busy"] = v["name"]
        net.append(d)
        nkeys[k] = d
        errors = [e for e in errors if not e.split(": ")[0].endswith(host)]   # shown on the block, not twice
    for d in net:
        if d["driver"] == "spyserver":
            d.update(spy_info(d["serial"]))
    devs = local + net + member_devices(vfos)
    rtl = [d for d in devs if d["driver"] == "rtl" and not d.get("busy")]
    bad = {d["index"] for d in setup_sdr.to_rewrite(rtl)}
    taken = {d["serial"] for d in devs if d["driver"] == "rtl"}
    out = []
    for d in devs:
        x = {"driver": d["driver"], "serial": d["serial"], "name": d.get("name", ""), "index": d.get("index"),
             "busy": d.get("busy"), "tuner": d.get("tuner")}
        for k in ("owner", "country", "cc", "antenna", "found", "manager", "stopped", "offline", "error", "profile", "member", "init"):
            if d.get(k):
                x[k] = d[k]
        if "spy_ok" in d:                   # False counts: no spyserver on that server (manager 1.9+)
            x["spy_ok"] = d["spy_ok"]
        if d["driver"] == "rtl" and d.get("index") in bad and not d.get("busy"):
            x["rewrite"] = True
            new = setup_sdr.unique_serial(d["serial"] or "00000000", taken)
            if new:
                taken.add(new)
            x["suggest"] = new or ""
        out.append(x)
    no_serials = bool(local) and not any(d["serial"] for d in local)
    return out, errors, no_serials


def start_stopped(new, devs, wait_s=10.0):
    """APPLY: a VFO given a dongle that is stopped on its rtltcp-manager -> START it there and wait (max wait_s) until
    the manager reports it running. -> None, or the error text (then nothing is applied)."""
    import time
    import rtltcp
    by_key = {(d["driver"], d["serial"]): d for d in devs}
    for v in new:
        d = by_key.get((v.get("driver"), str(v.get("serial", ""))))
        if not d or not d.get("stopped") or not d.get("manager") or "@" not in d["serial"]:
            continue
        ser, host = d["serial"].split("@", 1)
        res = rtltcp.server_run(host, ser, "start")
        if not res.get("ok"):
            return f"VFO {v['name']}: the dongle {d['serial']} is stopped and could not be started ({res.get('error', '?')})"
        t_end = time.time() + wait_s
        while time.time() < t_end:
            try:
                if any(x.get("serial") == ser and x.get("running") for x in rtltcp.fetch_list(host)):
                    break
            except Exception:
                pass
            time.sleep(0.5)
        else:
            return f"VFO {v['name']}: the dongle {d['serial']} was started, but its server is not running after {wait_s:g} s"
    return None


def servers_arg(raw):
    """Network servers from the page ("192.168.1.50, sdr://host:5555"), or None = the saved ones."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.replace(";", ",").replace(" ", ",").split(",")
    return [str(s).strip() for s in raw if str(s).strip()]


# ---------- the public SpyServer directory (https://airspy.com/directory/) ----------

_countries = None


def country_of(lat, lon):
    """(ISO code, name) of the country at lat / lon from countries.json (Natural Earth 1:50m, simplified); a point just
    off the simplified coast takes the nearest country within ~0.7°; ("", "") when none."""
    global _countries
    if _countries is None:
        try:
            with open(os.path.join(BASE, "countries.json"), encoding="utf-8") as f:
                d = json.load(f)
            q = d["q"]
            _countries = []
            for iso, name, rings in d["countries"]:
                for r in rings:
                    xs, ys = r[0::2], r[1::2]
                    pts = [(x / q, y / q) for x, y in zip(xs, ys)]
                    _countries.append((iso, name, min(xs) / q, max(xs) / q, min(ys) / q, max(ys) / q, pts))
        except (OSError, ValueError, KeyError):
            _countries = []
    best = None
    for iso, name, x0, x1, y0, y1, pts in _countries:
        if not (x0 <= lon <= x1 and y0 <= lat <= y1):
            continue
        inside, j = False, len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        if inside:
            area = (x1 - x0) * (y1 - y0)       # an enclave (Lesotho, San Marino …) wins over the country around it
            if best is None or area < best[0]:
                best = (area, iso, name)
    if best:
        return best[1], best[2]
    near = None
    for iso, name, x0, x1, y0, y1, pts in _countries:
        if not (x0 - .7 <= lon <= x1 + .7 and y0 - .7 <= lat <= y1 + .7):
            continue
        for x, y in pts:
            d = (x - lon) ** 2 + (y - lat) ** 2
            if d < .5 and (near is None or d < near[0]):
                near = (d, iso, name)
    return (near[1], near[2]) if near else ("", "")


DIRECTORY_URL = "https://airspy.com/directory/status.json"
DIRECTORY_KEEP_S = 300
_directory = {"t": 0.0, "servers": None, "error": None}


def directory():
    """The SpyServers of the Airspy directory for the DIRECTORY list: host, port, device, owner (call), antenna,
    location with the distance and bearing from the QTH, frequency range, IQ rate, clients, control. Owner e-mails are
    left out. Fetched at most every 5 minutes."""
    import math
    from urllib.request import Request, urlopen
    now = time.time()
    if _directory["servers"] is None or now - _directory["t"] > DIRECTORY_KEEP_S:
        try:
            req = Request(f"{DIRECTORY_URL}?t={int(now)}", headers={"User-Agent": "RADIMCOM"})
            with urlopen(req, timeout=12) as r:
                raw = json.loads(r.read().decode("utf-8", "replace")).get("servers", [])
            _directory.update(t=now, servers=raw, error=None)
        except Exception as e:  # noqa: BLE001 - shown on the page, the last list stays
            _directory.update(t=now, error=str(e))
    raw = _directory["servers"] or []
    try:
        import location
        q = location.load()
        qlat, qlon = math.radians(float(q["lat"])), math.radians(float(q["lon"]))
    except Exception:  # noqa: BLE001
        qlat = qlon = None
    out = []
    for s in raw:
        host, port = str(s.get("streamingHost") or "").strip(), s.get("streamingPort")
        if not host or not port:
            continue
        loc = s.get("antennaLocation") or {}
        km = az = None
        cc = cname = ""
        try:
            lat, lon = float(loc["lat"]), float(loc["long"])
            cc, cname = country_of(lat, lon)
            if qlat is not None:
                p2, l2 = math.radians(lat), math.radians(lon)
                d = 2 * math.asin(math.sqrt(math.sin((p2 - qlat) / 2) ** 2
                                            + math.cos(qlat) * math.cos(p2) * math.sin((l2 - qlon) / 2) ** 2))
                km = round(d * 6371.0)
                y = math.sin(l2 - qlon) * math.cos(p2)
                x = math.cos(qlat) * math.sin(p2) - math.sin(qlat) * math.cos(p2) * math.cos(l2 - qlon)
                az = round((math.degrees(math.atan2(y, x)) + 360) % 360)
        except (KeyError, TypeError, ValueError):
            lat = lon = None
        out.append({"addr": f"sdr://{host}:{port}", "owner": str(s.get("ownerName") or "")[:40],
                    "device": s.get("deviceType") or "", "antenna": str(s.get("antennaType") or "")[:40],
                    "desc": "" if s.get("generalDescription") in (None, "no description") else str(s["generalDescription"])[:120],
                    "lat": lat, "lon": lon, "km": km, "az": az, "cc": cc, "country": cname,
                    "min_hz": s.get("minimumFrequency"), "max_hz": s.get("maximumFrequency"),
                    "center_hz": s.get("currentCenterFrequency"), "iq_rate": s.get("maximumIQSampleRate"),
                    "clients": s.get("currentClientCount", 0), "max_clients": s.get("maxClients", 0),
                    "control": bool(s.get("fullControlAllowed")), "online": bool(s.get("online"))})
    return {"servers": out, "error": _directory["error"], "age_s": round(now - _directory["t"]) if _directory["t"] else None,
            "source": "https://airspy.com/directory/"}


_resolved = {}          # host name of the directory -> its IP (a VFO knows its SpyServer by the address it connected to)
_dir_fetching = [False]


def spy_info(addr):
    """Owner, country and antenna of a SpyServer ("host:port" or "sdr://host:port") from the Airspy directory, {} when it
    is not listed. Uses the directory already read; the first call reads it in the background (the next one has it)."""
    import socket
    raw = _directory["servers"]
    if raw is None:
        if not _dir_fetching[0]:
            _dir_fetching[0] = True

            def fetch():
                try:
                    directory()
                finally:
                    _dir_fetching[0] = False
            threading.Thread(target=fetch, name="spy_directory", daemon=True).start()
        return {}
    want = str(addr or "").split("://")[-1].strip().lower()
    host, _, port = want.rpartition(":")

    def hit(s):
        loc = s.get("antennaLocation") or {}
        cc, cname = ("", "")
        try:
            cc, cname = country_of(float(loc["lat"]), float(loc["long"]))
        except (KeyError, TypeError, ValueError):
            pass
        return {k: v for k, v in (("owner", str(s.get("ownerName") or "")[:40]), ("country", cname), ("cc", cc),
                                  ("antenna", str(s.get("antennaType") or "")[:40])) if v}
    same_port = [s for s in raw if str(s.get("streamingPort")) == port]
    for s in same_port:
        if str(s.get("streamingHost") or "").strip().lower() == host:
            return hit(s)
    for s in same_port:                  # the VFO may know it by the IP of a host name of the directory
        h = str(s.get("streamingHost") or "").strip().lower()
        if h not in _resolved:
            try:
                _resolved[h] = socket.gethostbyname(h)
            except OSError:
                _resolved[h] = ""
        if _resolved[h] == host:
            return hit(s)
    return {}


PING_KEEP_S = 300
_pings = {}                                  # "sdr://host:port" -> (time, ms or None)


def ping(addrs, timeout=2.0):
    """Latency of opening a TCP connection to each SpyServer (ms, None = no answer); the connection is closed at once,
    no SpyServer HELLO. Kept 5 minutes; up to 32 at the same time."""
    import socket
    from concurrent.futures import ThreadPoolExecutor
    now = time.time()

    def one(a):
        hit = _pings.get(a)
        if hit and now - hit[0] < PING_KEEP_S:
            return a, hit[1]
        host, _, port = a.split("://", 1)[-1].rpartition(":")
        ms = None
        try:
            t0 = time.perf_counter()
            with socket.create_connection((host, int(port)), timeout=timeout):
                ms = round((time.perf_counter() - t0) * 1000)
        except (OSError, ValueError):
            pass
        _pings[a] = (time.time(), ms)
        return a, ms
    addrs = [str(a) for a in addrs[:120] if "://" in str(a)]
    if not addrs:
        return {}
    with ThreadPoolExecutor(min(32, len(addrs))) as ex:
        return dict(ex.map(one, addrs))


# ---------- APPLY ----------

def build(rows, devs):
    """The page's rows -> (new vfos.json entries, errors), as setup_web.api_save (empty rows skipped, letters close up)."""
    vfos, errors = [], []
    for i, r in enumerate(rows[:setup_sdr.MAX_VFOS]):
        name = setup_sdr.NAMES[i]
        port = setup_sdr.FIRST_PORT + i
        note = r.get("note")
        if r.get("chain"):
            owner = next((v for v in vfos if v["name"] == r["chain"] and "chain" not in v), None)
            if owner is None:
                errors.append(f"VFO {name}: VFO {r['chain']} has no source of its own")
                continue
            vfos.append(setup_sdr.make_chained(owner, name, port, note))
            continue
        dev = next((d for d in devs if [d["driver"], d["serial"]] == list(r.get("device") or [])), None)
        if dev is None:
            errors.append(f"VFO {name}: the source is not connected")
            continue
        lo = None
        if r.get("lo") not in (None, ""):
            try:
                lo = setup_sdr.lo_mhz(r["lo"])
            except ValueError as e:
                errors.append(f"VFO {name}: {e}")
                continue
        try:
            ppm = int(float(str(r.get("ppm") or 0).replace(",", ".")))
        except ValueError:
            errors.append(f"VFO {name}: ppm must be a whole number")
            continue
        if dev.get("member") and not dev.get("init"):       # offered in the list only: the owner is asked now
            try:
                dev = dict(dev, init=member_init(dev["serial"]))
            except RuntimeError as e:
                errors.append(f"VFO {name}: {e}")
                continue
        if dev.get("member") and community_vfo.rig_vfo() == name:
            errors.append(f"VFO {name}: the FT-897 follows it, it cannot listen to a receiver elsewhere (SETTINGS › TRANSCEIVER)")
            continue
        e = setup_sdr.make_entry(dev, name, port, ppm, lo, note)
        e["init"].update(dev.get("init") or {})
        profile_init(e["init"], dev.get("profile"))
        vfos.append(e)
    return vfos, errors


def profile_init(init, prof):
    """The rest of a dongle profile (rtltcp-manager 1.8+) for a VFO that gets the dongle as a new source: its bandwidth
    (sample rate), its upconverter and its antenna; ppm comes from the page (it fills it from the profile). The
    upconverter and the antenna go to "init" only in apply(), and only for a new source (the page keeps the upconverter
    of a network source off, and a VFO that keeps its source keeps its own settings)."""
    if not isinstance(prof, dict):
        return
    try:
        bw = int(prof.get("bandwidth_hz") or 0)
    except (TypeError, ValueError):
        bw = 0
    if bw in (1024000, 1536000, 2048000, 2100000, 2400000):     # = app.py SAMPLE_RATES (an odd old value: VFO default)
        init["sample_rate"] = bw
    try:
        lo = float(prof.get("lo_offset_hz") or 0)
    except (TypeError, ValueError):
        lo = 0.0
    if prof.get("upconv", "off") != "off" and 0 < lo <= 1e9:
        init["upconv_profile"] = lo
    a = prof.get("antenna")
    if isinstance(a, dict) and (a.get("name") or a.get("type")):
        init["antenna_profile"] = {k: a.get(k) for k in ("name", "type", "f_min_hz", "f_max_hz", "gain_dbi")}


def profile_antenna(a):
    """The station antenna (SETTINGS › GENERAL › ANTENNAS) of a dongle profile's antenna: the one with the same name,
    else it is added there. -> its id, or "" when it cannot be added."""
    import antennas
    name = str(a.get("name") or "").strip() or f"{str(a.get('type') or 'antenna').replace('_', ' ')} (dongle profile)"
    items = antennas.load()
    old = next((x for x in items if str(x.get("name", "")).strip().lower() == name.lower()), None)
    if old:
        return old.get("id", "")
    new = {"name": name, "type": a.get("type") or "other", "gain_dbi": a.get("gain_dbi"),
           "note": "from the profile of a remote dongle"}
    if a.get("f_min_hz") is not None or a.get("f_max_hz") is not None:
        new["ranges"] = [[a.get("f_min_hz") or 0, a.get("f_max_hz") or antennas.F_MAX_HZ]]
    try:
        items = antennas.save(items + [new])
    except (ValueError, OSError) as e:
        print(f"dongle profile: antenna {name} not added ({e})")
        return ""
    return next((x.get("id", "") for x in items if x.get("name") == name), "")


def _patch(c, init):
    """PPM and the upconverter of the page into kept settings; -> True when something changed."""
    want = {"ppm": init.get("ppm", 0), "upconv": init.get("upconv", "off"), "lo_offset_hz": init.get("lo_offset_hz", 0)}
    old_up = c.get("upconv", "off") != "off" and bool(c.get("lo_offset_hz"))
    new_up = want["upconv"] != "off" and bool(want["lo_offset_hz"])
    changed = False
    if int(c.get("ppm", 0) or 0) != int(want["ppm"]):
        c["ppm"] = want["ppm"]
        changed = True
    if old_up != new_up or (new_up and abs(float(c.get("lo_offset_hz", 0)) - want["lo_offset_hz"]) > 0.5):
        # the upconverter switched on / off or another LO: "auto" keeps the choice of the page when it was on already
        c["lo_offset_hz"] = want["lo_offset_hz"]
        if not new_up:
            c["upconv"] = "off"
        elif not old_up:
            c["upconv"] = "auto"
        changed = True
    prof = (c.get("dongles") or {}).get(str(c.get("device", 0)))
    if isinstance(prof, dict):                 # the dongle profile of sdr.py is read when the device switches
        prof.update({k: c[k] for k in ("ppm", "upconv", "lo_offset_hz") if k in c})
    return changed


def apply(new, old, procs, servers, setup_path, setup):
    """Writes vfos.json and restarts what changed. -> {"restart": [...], "kept": [...], "stopped": [...], "backup"}
    A new VFO takes the settings of the old VFO with the same source (the same letter first)."""
    old_by = {v["name"]: v for v in old}
    new_by = {v["name"]: v for v in new}
    src = {}                                   # new name -> old entry with the same source, or None
    used = set()
    for same_name in (True, False):
        for v in new:
            if v["name"] in src:
                continue
            k = ident(v, new_by)
            o = next((o for o in old if o["name"] not in used and ident(o, old_by) == k
                      and (o["name"] == v["name"]) == same_name), None)
            if o is not None:
                src[v["name"]] = o
                used.add(o["name"])
    # a chained VFO whose owner got another dongle keeps its settings when it is chained under the same letter again
    for v in new:
        if v["name"] not in src and v.get("chain"):
            o = old_by.get(v["name"])
            if o is not None and o.get("chain") and o["name"] not in used:
                src[v["name"]] = o
                used.add(o["name"])
    for v in new:
        src.setdefault(v["name"], None)
    # a dongle profile's antenna: only a new source takes it over (a VFO that keeps its source keeps its own settings)
    for v in new:
        ap = (v.get("init") or {}).pop("antenna_profile", None)
        up = (v.get("init") or {}).pop("upconv_profile", None)
        if src[v["name"]] is not None:
            continue
        if ap:
            aid = profile_antenna(ap)
            if aid:
                v["init"]["antenna"] = aid
        if up:                                 # an upconverter in front of the dongle: start on HF, as make_entry does
            v["init"].update(upconv="auto", lo_offset_hz=up, tune_hz=7074000, mode="USB", center_hz=7074000 + 409600)
    # what restarts: a new source, settings from another letter, other ppm / LO, a stopped VFO, the chain of a restarted one
    restart = set()
    for v in new:
        o = src[v["name"]]
        if o is None or o["name"] != v["name"] or not procs.alive(v["name"]):
            restart.add(v["name"])
        elif not v.get("chain") and _patch(read_cfg(o), v["init"]):
            restart.add(v["name"])
    # an owner that shares its dongle for the first time: it starts its IQ server (iqshare.py) only when it starts
    for v in new:
        n = v["name"]
        if not v.get("chain") and any(x.get("chain") == n for x in new) and not any(o.get("chain") == n for o in old):
            restart.add(n)
    for v in new:
        if v.get("chain") and v["chain"] in restart:
            restart.add(v["name"])
    # stop: the restarted ones, the removed ones and those whose settings go to another letter
    stop = [v["name"] for v in old if v["name"] not in new_by or v["name"] in restart
            or any(o is not None and o["name"] == v["name"] and n != v["name"] for n, o in src.items())]
    procs.stop(stop)

    # the settings are read only now: a VFO saves its last frequency etc. when it ends
    community_vfo.remember(new, old_by, read_cfg)        # for RETURN
    remember_cal([v for v in old if not community_vfo.is_member_src(v.get("serial"))])      # a source taken off keeps its ppm / LO for the next time
    cfg = {}
    for n in restart:
        o = src[n]
        if o is not None:
            c = read_cfg(o)
            if not new_by[n].get("chain"):
                _patch(c, new_by[n]["init"])
            cfg[n] = c
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bdir = data("config_backup", stamp)
    backed = []

    def backup(fname):
        p = data(fname)
        if os.path.exists(p):
            os.makedirs(bdir, exist_ok=True)
            shutil.copy2(p, os.path.join(bdir, fname))
            backed.append(fname)

    backup(os.path.basename(setup_path))
    touched = set(stop) | restart
    for n in touched:
        backup(f"config_{n}.json")
    for n in touched:
        for f in (f"config_{n}.json", f"config_{n}.json.bak"):
            try:
                os.remove(data(f))
            except OSError:
                pass
    for n, c in cfg.items():                   # a new source (no entry here) starts from "init" (ensure_configs)
        with open(data(f"config_{n}.json"), "w", encoding="utf-8") as f:
            json.dump(c, f, indent=2, ensure_ascii=False)

    out = dict(setup)                          # keeps "port", "host", "update_check" … of vfos.json
    out["vfos"] = new
    if servers:
        out["rtltcp_servers"] = list(servers)
    else:
        out.pop("rtltcp_servers", None)
    tmp = setup_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    os.replace(tmp, setup_path)
    order = [v["name"] for v in new]
    return {"restart": [n for n in order if n in restart], "stopped": [n for n in stop if n not in new_by],
            "kept": [n for n in order if n not in restart],
            "fresh": [n for n in order if src[n] is None],
            "backup": bdir if backed else None, "setup": out}


def returned(vfos, n):
    """RETURN: the list with what VFO n had before it listened to a member -> (list, its settings); ValueError = not now."""
    now, rec = next((v for v in vfos if v["name"] == n), None), community_vfo.returns().get(n)
    if not now or now.get("chain") or not community_vfo.is_member_src(now.get("serial")) or not rec:
        raise ValueError(f"VFO {n} has nothing to return to")
    e = rec.get("entry")
    if not e:                                  # the VFO was made for listening: it goes away, the letters have no gap
        if len(vfos) < 2 or vfos[-1] is not now or any(v.get("chain") == n for v in vfos):
            raise ValueError(f"VFO {n} had no source before: give it another one, or take it off here")
        return vfos[:-1], {}
    others = [v for v in vfos if v is not now]
    if e.get("chain"):
        if not any(v["name"] == e["chain"] and not v.get("chain") for v in others) or any(v.get("chain") == n for v in others):
            raise ValueError(f"VFO {n} shared the dongle of VFO {e['chain']}: that is not possible now")
    else:
        u = next((v["name"] for v in others if not v.get("chain") and ident(v, {}) == ident(e, {})), None)
        if u:
            raise ValueError(f"the former source of VFO {n} ({e['serial']}) is used by VFO {u} now")
    return [e if v is now else v for v in vfos], rec.get("cfg") or {}


def register(app, procs, state, ensure_configs):
    """Routes of SETTINGS › SDR SOURCES on the launcher. state = {"setup": vfos.json, "vfos": its list (shared with
    /api/vfos, changed in place), "path": vfos.json path}."""

    def same_origin():
        """Only pages of this server may change anything (no other web site through the browser)."""
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            return jsonify({"error": "not allowed"}), 403
        return None

    def saved_servers():
        return [s for s in state["setup"].get("rtltcp_servers", []) if str(s).strip()]

    @app.route("/api/sources")
    def api_sources():
        servers = servers_arg(request.args.get("servers"))
        if servers is None:
            servers = saved_servers()
        servers = setup_sdr.normalize_servers(servers)     # SpyServers typed as host:port get sdr://
        import rtltcp
        off = set(rtltcp.servers_off())                    # unticked in the ⟳ dialog: not asked (still in the list)
        ask = [s for s in servers if s not in off]
        devs, errors, no_serials = list_devices(state["vfos"], procs, ask, found_servers(state["setup"], servers))
        return jsonify({"devices": devs, "servers": servers, "saved_servers": saved_servers(), "server_errors": errors,
                        "servers_off": [s for s in servers if s in off],
                        "no_serials": no_serials, "current": current(state["vfos"], procs),
                        "cal": remember_cal(state["vfos"]), "max_vfos": setup_sdr.MAX_VFOS})

    def known_host(host):
        """A server of the saved list, used by a VFO or found in the LAN: only those get START / STOP / switch."""
        import rtltcp
        hosts = {rtltcp._host_of(s) for s in saved_servers() + rtltcp.servers_in_use(state["setup"])
                 + rtltcp.servers_found(state["setup"]) if not str(s).lower().startswith(rtltcp.SPYSERVER)}
        return host in hosts

    @app.route("/api/sources/dongle", methods=["GET"])
    def api_sources_dongle_state():
        """?serial=SDR1_060@192.168.1.50 -> {running, stopped, server} as its rtltcp-manager reports it now (one request;
        the page waits with it after START / STOP / switch)."""
        import rtltcp
        addr = request.args.get("serial", "")
        if "@" not in addr:
            return jsonify({"error": "not a dongle of an rtltcp-manager"}), 400
        ser, host = addr.split("@", 1)
        if not known_host(rtltcp._host_of(host)):
            return jsonify({"error": "unknown server"}), 400
        try:
            h, port = rtltcp.split_server(host)
            d = next((x for x in rtltcp.fetch_list(h, port or rtltcp.LIST_PORT) if x.get("serial") == ser), None)
        except Exception as e:
            return jsonify({"error": str(getattr(e, "reason", e))}), 502
        if not d:
            return jsonify({"error": "dongle not on the server"}), 404
        return jsonify({"running": bool(d.get("running")), "stopped": bool(d.get("stopped")) or d.get("running") is False,
                        "server": d.get("server", "rtl_tcp")})

    @app.route("/api/sources/dongle", methods=["POST"])
    def api_sources_dongle():
        """{"serial": "SDR1_060@192.168.1.50", "action": "start" | "stop" | "switch", "to": "rtl_tcp" | "spyserver"}:
        the icons of a network source block, sent to its rtltcp-manager (as START / STOP / → SPYSERVER of REMOTE DONGLES)."""
        import rtltcp
        bad = same_origin()
        if bad:
            return bad
        body = request.get_json(force=True, silent=True) or {}
        addr = str(body.get("serial", ""))
        if "@" not in addr:
            return jsonify({"error": "not a dongle of an rtltcp-manager"}), 400
        ser, host = addr.split("@", 1)
        if not known_host(rtltcp._host_of(host)):
            return jsonify({"error": "unknown server"}), 400
        action = str(body.get("action", ""))
        if action in ("start", "stop"):
            res = rtltcp.server_run(host, ser, action)
        elif action == "switch":
            res = rtltcp.server_switch(host, ser, str(body.get("to", "")))
        else:
            return jsonify({"error": "action must be start, stop or switch"}), 400
        return jsonify(res), (200 if res.get("ok") else 502)

    @app.route("/api/sources/networks")
    def api_sources_networks():
        """The ⟳ dialog: the networks of this PC with the remembered ticks (as SCAN LAN of REMOTE DONGLES) and the
        saved servers that are not asked."""
        import rtltcp
        return jsonify({"networks": rtltcp.networks(state["setup"].get("rtltcp_scan")), "servers_off": rtltcp.servers_off()})

    @app.route("/api/sources/scan", methods=["GET", "POST"])
    def api_sources_scan():
        """GET: the state of the manual LAN scan. POST {"nets": [...], "servers_off": [...]}: remembers the ticks and
        scans the ticked networks (only those of the list) in the background; the page then reads /api/sources again."""
        import rtltcp
        if request.method == "GET":
            return jsonify({"scan": rtltcp.scan_state()})
        bad = same_origin()
        if bad:
            return bad
        body = request.get_json(force=True, silent=True) or {}
        if isinstance(body.get("servers_off"), list):
            rtltcp.save_servers_off(body["servers_off"])
        started = False
        if isinstance(body.get("nets"), list):
            offered = [n["net"] for n in rtltcp.networks(state["setup"].get("rtltcp_scan"))]
            ticked = [n for n in offered if n in {str(x) for x in body["nets"]}]
            rtltcp.save_scan_selection(offered, ticked)
            if ticked:
                started = rtltcp.scan_start(nets=ticked)
        return jsonify({"scan": rtltcp.scan_state(), "started": started})

    @app.route("/api/sources/directory")
    def api_sources_directory():
        """The public SpyServers (Airspy directory) to pick from."""
        return jsonify(directory())

    @app.route("/api/sources/spyinfo", methods=["GET"])
    def api_sources_spyinfo():
        """?addr=host:port -> {owner, country, cc, antenna} of a SpyServer from the Airspy directory ({} if not listed)."""
        return jsonify(spy_info(request.args.get("addr", "")))

    @app.route("/api/sources/ping", methods=["POST"])
    def api_sources_ping():
        """{"addrs": ["sdr://host:port", …]} -> {addr: ms or null}: TCP connect latency for the DIRECTORY list."""
        return jsonify(ping((request.get_json(force=True, silent=True) or {}).get("addrs", [])))

    @app.route("/api/sources/apply", methods=["POST"])
    def api_sources_apply():
        bad = same_origin()
        if bad:
            return bad
        body = request.get_json(force=True, silent=True) or {}
        servers = servers_arg(body.get("servers"))
        if servers is None:
            servers = saved_servers()
        servers = setup_sdr.normalize_servers(servers)
        with apply_lock:
            devs, _, _ = list_devices(state["vfos"], procs, servers, found_servers(state["setup"], servers))
            new, errors = build(body.get("vfos", []), devs)
            if errors:
                return jsonify({"error": "; ".join(errors)}), 400
            if not new:
                return jsonify({"error": "no VFO has a source"}), 400
            bad = start_stopped(new, devs)          # a dongle stopped on its rtltcp-manager is started first
            if bad:
                return jsonify({"error": bad}), 409
            res = apply(new, state["vfos"], procs, servers, state["path"], state["setup"])
            state["setup"] = res.pop("setup")
            state["vfos"][:] = new
            ensure_configs(new)
            starting = [v for v in new if v["name"] in res["restart"]]
            print("SDR SOURCES applied: " + ", ".join(f"VFO {v['name']} = {v.get('chain') or v['serial']}" for v in new)
                  + f"; restarting {', '.join(res['restart']) or 'none'}")
            threading.Thread(target=procs.start_all, args=(starting,), name="sources_start", daemon=True).start()
        return jsonify(res)

    @app.route("/api/sources/return", methods=["POST"])
    def api_sources_return():
        """{"vfo": "B"}: RETURN, the VFO that listens to a member of the community gets back what it had before."""
        bad = same_origin()
        if bad:
            return bad
        n = str((request.get_json(force=True, silent=True) or {}).get("vfo", ""))
        with apply_lock:
            try:
                new, cfg = returned(state["vfos"], n)
            except ValueError as e:
                return jsonify({"error": str(e)}), 409
            res = apply(new, state["vfos"], procs, saved_servers(), state["path"], state["setup"])
            state["setup"] = res.pop("setup")
            state["vfos"][:] = new
            if cfg:
                with open(data(f"config_{n}.json"), "w", encoding="utf-8") as f:
                    json.dump(cfg, f, indent=2, ensure_ascii=False)
            ensure_configs(new)
            print(f"VFO {n} returned to its own source; restarting {', '.join(res['restart']) or 'none'}")
            threading.Thread(target=procs.start_all, args=([v for v in new if v["name"] in res["restart"]],), name="sources_start", daemon=True).start()
        return jsonify(res)

    @app.route("/api/sources/stop_usb", methods=["POST"])
    def api_sources_stop_usb():
        """Frees the local dongles for the EEPROM: stops the VFOs with a USB device (and the ones chained to them);
        APPLY starts them again."""
        bad = same_origin()
        if bad:
            return bad
        vfos = state["vfos"]
        usb = {v["name"] for v in vfos if not v.get("chain") and v.get("driver", "rtl") in LOCAL}
        names = [v["name"] for v in vfos if v["name"] in usb or v.get("chain") in usb]
        procs.stop(names)
        return jsonify({"stopped": names})

    @app.route("/api/sources/serials", methods=["POST"])
    def api_sources_serials():
        """{"items": [{"index": 1, "serial": "SDR00002"}]}: new serial numbers into the EEPROM (backed up first)."""
        bad = same_origin()
        if bad:
            return bad
        res = []
        with usb_lock:
            for it in (request.get_json(force=True, silent=True) or {}).get("items", []):
                try:
                    backup = setup_sdr.write_serial(int(it["index"]), str(it["serial"]))
                    res.append({"index": it["index"], "ok": True, "backup": backup})
                except Exception as e:
                    res.append({"index": it["index"], "ok": False, "error": str(e)})
        return jsonify({"results": res})

    @app.route("/api/sources/unplug", methods=["POST"])
    def api_sources_unplug():
        """{"devices": [[driver, serial], …]} (free ones): waits until one of them is unplugged (IDENTIFY)."""
        bad = same_origin()
        if bad:
            return bad
        want = [tuple(k) for k in (request.get_json(force=True, silent=True) or {}).get("devices", [])]
        before = {k: want.count(k) for k in want}
        until = time.time() + UNPLUG_WAIT_S
        while time.time() < until:
            with usb_lock:
                now = setup_sdr.present()
            gone = {k for k in before if now.get(k, 0) < before[k]}
            if len(gone) == 1:
                return jsonify({"gone": list(gone.pop())})
            if len(gone) > 1:
                return jsonify({"gone": None, "error": "more than one device is missing: unplug only one"})
            time.sleep(0.7)
        return jsonify({"gone": None, "error": "nothing was unplugged"})

    @app.route("/api/sources/back", methods=["POST"])
    def api_sources_back():
        """{"device": [driver, serial]}: waits until it is connected again."""
        bad = same_origin()
        if bad:
            return bad
        k = tuple((request.get_json(force=True, silent=True) or {}).get("device", []))
        until = time.time() + BACK_WAIT_S
        while time.time() < until:
            with usb_lock:
                if k in setup_sdr.present():
                    return jsonify({"back": True})
            time.sleep(0.7)
        return jsonify({"back": False})
