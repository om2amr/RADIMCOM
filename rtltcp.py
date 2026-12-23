"""Remote RTL-SDR dongle over the network (rtl_tcp) with the same interface as RtlSdr in sdr.py.

A VFO gets driver "rtltcp" and, instead of a USB serial, the address of the dongle in "serial":

    "SDR1_060@192.168.1.50"   dongle SDR1_060 on a server with rtltcp-manager (rpi/install_rtltcp.sh): its rtl_tcp
                                 port is looked up in http://192.168.1.50:1233/dongles.json, so it does not matter
                                 which USB port of the server it is plugged into
    "192.168.1.50:1234"       any plain rtl_tcp server (rtl_tcp -a 0.0.0.0 -p 1234)

The samples are the same raw unsigned 8 bit I/Q as from a USB dongle, so DSP, VDL2, DAB and ISM work unchanged.
rtl_tcp protocol: the server sends a 12 byte header ("RTL0", tuner type, number of gains), then I/Q without end;
the client sends commands of 5 bytes (command, 32 bit big endian value).

Settings for the SDR setup page live in vfos.json "rtltcp_servers": ["192.168.1.50", "10.0.0.7:1234"]
(a host alone = rtltcp-manager list, host:port = one plain rtl_tcp).
"""
import json
import socket
import struct
import threading
import time
import urllib.error
import urllib.request

import numpy as np

LIST_PORT = 1233             # rtltcp-manager: http://<host>:1233/dongles.json
CONNECT_TIMEOUT_S = 4.0
READ_TIMEOUT_S = 5.0         # no data this long: the read fails and the receiver reconnects
RCVBUF = 4 << 20
RATE_WINDOW_S = 3.0          # received samples are compared with the sample rate over this window
SLOW_RATIO = 0.97            # less than this share arrives: the network is too slow (the server drops samples)
WATCH_S = 15                 # how often a VFO asks its server for warnings (under-voltage, temperature)

# rtl_tcp commands
SET_FREQ, SET_RATE, SET_GAIN_MODE, SET_GAIN, SET_PPM, SET_IF_GAIN, SET_TEST, SET_AGC = 1, 2, 3, 4, 5, 6, 7, 8
SET_DIRECT, SET_OFFSET, SET_XTAL, SET_TUNER_XTAL, SET_GAIN_IDX, SET_BIAS_TEE = 9, 10, 11, 12, 13, 14

# The header gives only the tuner type and the number of gains; the values are those of librtlsdr (tenths of dB).
TUNERS = {1: "E4000", 2: "FC0012", 3: "FC0013", 4: "FC2580", 5: "R820T", 6: "R828D"}
TUNER_GAINS = {
    1: [-10, 15, 40, 65, 90, 115, 140, 165, 190, 215, 240, 290, 340, 420],
    2: [-99, -40, 71, 179, 192],
    3: [-99, -73, -65, -63, -60, -58, -54, 58, 61, 63, 65, 67, 68, 70, 71, 179, 181, 182, 184, 186, 188, 191, 197],
    4: [0],
    5: [0, 9, 14, 27, 37, 77, 87, 125, 144, 157, 166, 197, 207, 229, 254, 280, 297, 328, 338, 364, 372, 386, 402,
        421, 434, 439, 445, 480, 496],
}
TUNER_GAINS[6] = TUNER_GAINS[5]


NET_DRIVERS = ("rtltcp", "spyserver")    # VFO drivers whose "serial" is a network address


def is_addr(s):
    return "@" in (s or "") or ":" in (s or "")


SPYSERVER = ("sdr://", "spyserver://")


def clean_server(server):
    """Address as typed or pasted -> 'host' or 'host:port': a scheme (rtl_tcp://, tcp://, http://) and a path or a
    trailing slash are dropped. ValueError for a SpyServer address (sdr://, a different protocol than rtl_tcp)."""
    server = (server or "").strip()
    low = server.lower()
    if low.startswith(SPYSERVER):
        raise ValueError("this is a SpyServer address (sdr://, Airspy SpyServer protocol); RADIMCOM connects only to "
                         "rtl_tcp servers (rtl_tcp -a 0.0.0.0 -p 1234) and rtltcp-manager")
    if "://" in server:
        server = server.split("://", 1)[1]
    return server.split("/", 1)[0].strip()


def server_kind(server, timeout=2.0):
    """"spyserver" or "rtltcp" by the address: sdr:// = SpyServer, a host alone = rtltcp-manager; host:port without a
    scheme is asked – an rtl_tcp server sends its "RTL0" header at once, a SpyServer is silent until the client's HELLO
    (any port: SpyServers are not only on 5555)."""
    if (server or "").strip().lower().startswith(SPYSERVER):
        return "spyserver"
    try:
        host, port = split_server(server)
    except ValueError:
        return "rtltcp"
    if port is None or port == LIST_PORT:
        return "rtltcp"
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(1.2)
            hdr = s.recv(4)
    except socket.timeout:
        return "spyserver"           # connected, but nothing comes: waits for the client
    except OSError:
        return "rtltcp"              # not reachable: the error is shown by the rtl_tcp check
    return "rtltcp"                  # "RTL0" header (or closed at once: the rtl_tcp check tells why)


def split_server(server):
    """'host' -> (host, None), 'host:1234' -> (host, 1234); also 'rtl_tcp://host:1234/'."""
    server = clean_server(server)
    if server.count(":") == 1:
        host, port = server.rsplit(":", 1)
        return host.strip(), int(port)
    return server, None


def fetch_list(host, port=LIST_PORT, timeout=2.0):
    """Dongles of an rtltcp-manager server: [{serial, port, product, running, ...}]."""
    with urllib.request.urlopen(f"http://{host}:{port}/dongles.json", timeout=timeout) as r:
        return json.load(r).get("dongles", [])


def probe(host, port, timeout=2.0):
    """Header of a plain rtl_tcp server: (tuner type, number of gains). Connecting takes the dongle only briefly."""
    with socket.create_connection((host, port), timeout=timeout) as s:
        hdr = _recv_exact(s, 12)
    if hdr[:4] != b"RTL0":
        raise RuntimeError(f"{host}:{port} is not an rtl_tcp server")
    return struct.unpack(">II", hdr[4:])


def list_devices(servers, timeout=2.0, manager_only=False):
    """Network dongles of the given servers for the SDR setup: [{serial (= address), name, server, error?}].
    manager_only: a host alone is only asked for its rtltcp-manager list (no plain rtl_tcp / SpyServer fallback)."""
    out = []
    for server in servers or []:
        try:
            host, port = split_server(server)
        except ValueError as e:
            msg = str(e) if "SpyServer" in str(e) else "address must be host or host:port"
            out.append({"serial": "", "name": "", "server": server, "error": msg})
            continue
        if port is None or port == LIST_PORT:
            try:
                for d in fetch_list(host, port or LIST_PORT, timeout):
                    if d.get("server") in ("adsb", "rtl433", "sonde", "ais"):   # the dongle runs a decoder of the server: no VFO
                        continue
                    if d.get("port") and d.get("serial"):
                        spy = d.get("server") == "spyserver"       # rtltcp-manager 1.5: per dongle
                        name = f"{d.get('product') or 'RTL-SDR'} · {host}:{d['port']}" + (" · spyserver" if spy else "")
                        out.append({"serial": f"{d['serial']}@{host}", "name": name, "server": server,
                                    "driver": "spyserver" if spy else "rtltcp", "manager": True,
                                    "stopped": bool(d.get("stopped")) or d.get("running") is False,
                                    # 1.9+: False = no spyserver on that server; missing (older) = unknown
                                    **({"spy_ok": bool(d["spyserver_installed"])} if "spyserver_installed" in d else {}),
                                    **({"profile": d["profile"]} if isinstance(d.get("profile"), dict) else {})})
                continue
            except Exception as e:
                if port == LIST_PORT or manager_only:
                    out.append({"serial": "", "name": "", "server": server, "error": str(e)})
                    continue
                port = 1234                  # no rtltcp-manager: a plain rtl_tcp on its default port?
                err = e
        try:
            tuner, _ = probe(host, port, timeout)
            out.append({"serial": f"{host}:{port}", "name": f"rtl_tcp {TUNERS.get(tuner, 'tuner ?')}", "server": server,
                        "driver": "rtltcp"})
        except Exception as e:
            try:                             # not rtl_tcp: a spyserver (it says nothing before the client's hello)?
                import spyserver
                p = spyserver.probe(f"{host}:{port}", timeout)
                info, sync = p["info"], p["sync"]
                dev = p["name"]
                out.append({"serial": f"{host}:{port}", "server": server, "driver": "spyserver",
                            "name": f"spyserver {dev}" + ("" if sync.get("can_control", 1) else " (listen only)")})
                continue
            except Exception:
                pass
            out.append({"serial": "", "name": "", "server": server, "error": str(e) if split_server(server)[1] else
                        f"no rtltcp-manager list ({err}) and no rtl_tcp on port 1234"})
    return out


def _host_of(server):
    try:
        return split_server(server)[0]
    except ValueError:              # a SpyServer address in the saved list: not one of ours
        return server


def servers_in_use(vfos_cfg):
    """rtl_tcp servers of vfos.json: the saved list ("rtltcp_servers") and the hosts of the VFO dongles."""
    out = [str(s).strip() for s in vfos_cfg.get("rtltcp_servers", []) if str(s).strip()
           and not str(s).strip().lower().startswith(SPYSERVER)]      # SpyServers are not rtl_tcp servers
    for v in vfos_cfg.get("vfos", []):
        if v.get("driver") in NET_DRIVERS and "@" in (v.get("serial") or ""):
            host = v["serial"].split("@", 1)[1]
            if host not in out and split_server(host)[0] not in [_host_of(s) for s in out]:
                out.append(host)
    return out


# ---- LAN discovery: the rtl_tcp servers of the local network, shown in SETTINGS > REMOTE DONGLES ----
# rtltcp-manager 1.7+ announces itself every 10 s with one UDP broadcast to port 1232; a listener thread here collects
# them (nothing is sent, the network is not scanned). Servers that do not announce (older managers, plain rtl_tcp) are
# found only by the manual SCAN LAN key (scan_lan), whose result is kept until the next manual scan.
ANNOUNCE_PORT = 1232
ANNOUNCE_TTL_S = 60                                    # a server not heard this long is dropped from the list
_heard = {}                                            # ip -> {last_seen, host, port, version, dongles}
_heard_lock = threading.Lock()
_listen = {"started": False, "error": None}

SCAN_PORTS = [LIST_PORT] + list(range(1234, 1241))     # rtltcp-manager list, then rtl_tcp (default 1234; manager dongles 1235+)
SCAN_TIMEOUT_S = 0.5
SCAN_MAX_HOSTS = 1024
_scan = {"running": False, "at": 0.0, "found": [], "nets": [], "took": 0.0, "error": None}
_scan_lock = threading.Lock()


def _listen_run():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", ANNOUNCE_PORT))
    except OSError as e:
        _listen["error"] = f"cannot listen on UDP {ANNOUNCE_PORT}: {e}"
        return
    while True:
        try:
            data, (ip, _) = s.recvfrom(2048)
            msg = json.loads(data.decode("utf-8", "replace"))
            if not isinstance(msg, dict) or msg.get("rtltcp_manager") != 1:
                continue
            port = int(msg.get("port") or LIST_PORT)
            with _heard_lock:
                _heard[ip] = {"last_seen": time.time(), "host": str(msg.get("host") or "")[:64], "port": port,
                              "version": str(msg.get("version") or "")[:16], "dongles": int(msg.get("dongles") or 0)}
        except (ValueError, TypeError, AttributeError):
            continue                                   # not ours / malformed
        except OSError:
            time.sleep(1)                              # e.g. WSAECONNRESET on Windows: keep listening


def listen_start():
    """Starts the announcement listener once (on the first use of REMOTE DONGLES); a daemon thread, almost no CPU."""
    with _heard_lock:
        if _listen["started"]:
            return
        _listen["started"] = True
    threading.Thread(target=_listen_run, daemon=True, name="rtltcp-announce").start()


def _mqtt_heard(now):
    """The servers the launcher knows from MQTT (data\\rtltcp_mqtt.json, written by pi_mqtt.py)."""
    from paths import data
    try:
        with open(data("rtltcp_mqtt.json"), encoding="utf-8") as fh:
            return {ip: h for ip, h in json.load(fh).items() if now - h["last_seen"] <= ANNOUNCE_TTL_S}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def heard():
    """Servers heard in the last ANNOUNCE_TTL_S, through MQTT (pi_mqtt.py) or by broadcast:
    [{server, host, kind, ip, version, dongles, last_seen}]."""
    now = time.time()
    with _heard_lock:
        for ip in [ip for ip, h in _heard.items() if now - h["last_seen"] > ANNOUNCE_TTL_S]:
            del _heard[ip]
        both = dict(_heard)
    both.update(_mqtt_heard(now))
    items = sorted(both.items())
    return [{"server": ip if h["port"] == LIST_PORT else f"{ip}:{h['port']}", "host": ip, "kind": "manager",
             "name": h["host"], "version": h["version"], "dongles": h["dongles"], "last_seen": h["last_seen"]}
            for ip, h in items]


def listen_state():
    return {"listening": _listen["started"] and not _listen["error"], "error": _listen["error"],
            "port": ANNOUNCE_PORT, "count": len(heard())}


def local_networks(extra=None):
    """IPv4 networks of this PC to scan: /24 around each own address (the netmask is not known without extra
    packages), or the networks given in vfos.json "rtltcp_scan" (["192.168.100.0/24"])."""
    import ipaddress
    nets = []
    for n in extra or []:
        try:
            nets.append(ipaddress.ip_network(str(n).strip(), strict=False))
        except ValueError:
            pass
    if not nets:
        addrs = set()
        try:
            addrs.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
        except OSError:
            pass
        try:                                           # the address of the default route
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.connect(("10.255.255.255", 9))
                addrs.add(u.getsockname()[0])
        except OSError:
            pass
        for a in addrs:
            ip = ipaddress.ip_address(a)
            if ip.is_loopback or ip.is_link_local or not ip.is_private:
                continue
            net = ipaddress.ip_network(f"{a}/24", strict=False)
            if net not in nets:
                nets.append(net)
    return nets


SCAN_SEL_FILE = "rtltcp_scan.json"                    # data\: the networks unticked in the SCAN LAN dialog
SCAN_FOUND_FILE = "rtltcp_found.json"                 # data\: the result of the last manual scan (shared by the
                                                       # launcher's SDR SOURCES and the VFO processes, kept after restart)
VIRTUAL_HINTS = ("vmware", "virtualbox", "hyper-v", "vethernet", "wsl", "docker", "vpn", "tap", "tun", "loopback", "zerotier",
                 "tailscale", "hamachi")


def _sel_path():
    from paths import data
    return data(SCAN_SEL_FILE)


def _found_path():
    from paths import data
    return data(SCAN_FOUND_FILE)


def _scan_sync():
    """Takes the last manual scan from the file when another process (or an earlier run) made a newer one: one stat."""
    import os
    if _scan["running"]:
        return
    try:
        if os.path.getmtime(_found_path()) <= _scan["at"]:
            return
        with open(_found_path(), encoding="utf-8") as f:
            d = json.load(f)
        _scan.update({k: d[k] for k in ("at", "found", "nets", "took", "error") if k in d})
    except (OSError, ValueError, TypeError):
        pass


def _scan_save():
    import os
    try:
        tmp = _found_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: _scan[k] for k in ("at", "found", "nets", "took", "error")}, f)
        os.replace(tmp, _found_path())
    except OSError:
        pass


def _adapter_names():
    """{IPv4 address: adapter name} from ipconfig (Windows only; run only when the SCAN LAN dialog opens)."""
    import os
    import subprocess
    if os.name != "nt":
        return {}
    try:
        out = subprocess.run(["ipconfig"], capture_output=True, encoding="oem", errors="replace", timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return {}
    names, cur = {}, ""
    for line in out.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            cur = line.rstrip()[:-1].split(" adapter ", 1)[-1].strip()
        elif "IPv4" in line and ":" in line:
            addr = line.rsplit(":", 1)[1].strip().split("(")[0].strip()
            names[addr] = cur
    return names


def networks(extra=None):
    """All networks the SCAN LAN dialog offers: a /24 around each private IPv4 address of this PC (virtual adapters
    too), then the networks of vfos.json "rtltcp_scan". [{net, addr, name, kind: lan | virtual | other | configured,
    checked}]; checked = not unticked last time (a new network is ticked)."""
    import ipaddress
    addrs, default = set(), None
    try:
        addrs.update(a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("10.255.255.255", 9))
            default = u.getsockname()[0]
            addrs.add(default)
    except OSError:
        pass
    names = _adapter_names()
    addrs.update(a for a in names if a.count(".") == 3)
    out, seen = [], set()
    for a in sorted(addrs, key=lambda x: (x != default, x)):
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.version != 4 or ip.is_loopback or ip.is_link_local or not ip.is_private:
            continue
        net = str(ipaddress.ip_network(f"{a}/24", strict=False))
        if net in seen:
            continue
        seen.add(net)
        name = names.get(a, "")
        kind = "lan" if a == default else "virtual" if any(h in name.lower() for h in VIRTUAL_HINTS) else "other"
        out.append({"net": net, "addr": a, "name": name, "kind": kind})
    for n in extra or []:
        try:
            net = str(ipaddress.ip_network(str(n).strip(), strict=False))
        except ValueError:
            continue
        if net not in seen and ipaddress.ip_network(net).version == 4:
            seen.add(net)
            out.append({"net": net, "addr": "", "name": "vfos.json rtltcp_scan", "kind": "configured"})
    off = set(scan_selection_off())
    for n in out:
        n["checked"] = n["net"] not in off
    return out


def _sel_load():
    try:
        with open(_sel_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _sel_save(**changes):
    """data\rtltcp_scan.json: {"off": unticked networks, "servers_off": saved servers not asked}, written atomically."""
    import os
    d = _sel_load()
    d.update(changes)
    path = _sel_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, path)


def scan_selection_off():
    return [str(x) for x in _sel_load().get("off", [])]


def save_scan_selection(offered, ticked):
    """Remembers the unticked networks (so a network seen for the first time is ticked)."""
    _sel_save(off=[n for n in offered if n not in ticked])


def servers_off():
    """Saved servers unticked in the ⟳ dialog of SDR SOURCES: not asked for their dongles (a new one is asked)."""
    return [str(x) for x in _sel_load().get("servers_off", [])]


def save_servers_off(off):
    _sel_save(servers_off=[str(x) for x in off])


def _port_open(host, port, timeout):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan_lan(nets=None, timeout=SCAN_TIMEOUT_S, exclude=()):
    """Looks for rtl_tcp servers: every host of the networks is asked on the ports of SCAN_PORTS. A host with an open
    rtltcp-manager port (1233, confirmed by its dongles.json) is a manager server (listed as the host alone); another host
    with a port that sends the "RTL0" header is a plain rtl_tcp server (host:port). A SpyServer stays silent until the
    client speaks, so it is not found here. Returns [{server, host, kind, dongles | port + tuner}]."""
    from concurrent.futures import ThreadPoolExecutor
    nets = nets if nets is not None else local_networks()
    hosts = []
    for net in nets:
        hosts.extend(str(h) for h in net.hosts())
    hosts = [h for h in hosts if h not in exclude][:SCAN_MAX_HOSTS]
    tasks = [(h, p) for h in hosts for p in SCAN_PORTS]
    with ThreadPoolExecutor(max_workers=200) as ex:
        res = list(ex.map(lambda t: _port_open(t[0], t[1], timeout), tasks))
    openp = {}
    for (h, p), ok in zip(tasks, res):
        if ok:
            openp.setdefault(h, []).append(p)
    found = []
    for h, ports in sorted(openp.items(), key=lambda kv: tuple(int(x) for x in kv[0].split("."))):
        if LIST_PORT in ports:
            try:
                dongles = fetch_list(h, timeout=2.0)
                found.append({"server": h, "host": h, "kind": "manager",
                              "dongles": [{"serial": d.get("serial"), "port": d.get("port")} for d in dongles]})
                continue
            except Exception:
                pass                                   # port 1233 is something else: look at the others
        for p in ports:
            if p == LIST_PORT:
                continue
            try:
                tuner, _ = probe(h, p, timeout=1.2)
            except Exception:
                continue                               # busy (another client), SpyServer or not rtl_tcp
            found.append({"server": f"{h}:{p}", "host": h, "kind": "plain", "port": p, "tuner": TUNERS.get(tuner, "?")})
    return found


def scan_state():
    _scan_sync()
    return {k: _scan[k] for k in ("running", "at", "nets", "took", "error")} | {"count": len(_scan["found"])}


def scan_found():
    _scan_sync()
    return list(_scan["found"])


def scan_start(extra_nets=None, exclude=(), nets=None):
    """SCAN LAN key: starts one manual scan in the background (one at a time). Never started by itself.
    nets: the networks ticked in the dialog (strings); None = local_networks(extra_nets)."""
    with _scan_lock:
        if _scan["running"]:
            return False
        _scan["running"] = True

    def run():
        t0 = time.time()
        try:
            import ipaddress
            use = [ipaddress.ip_network(n) for n in nets] if nets is not None else local_networks(extra_nets)
            _scan["nets"] = [str(n) for n in use]
            _scan["found"] = scan_lan(use, exclude=exclude)
            _scan["error"] = None if use else "no network ticked" if nets is not None else "no private IPv4 network found on this PC"
        except Exception as e:
            _scan["error"] = str(e)
        _scan["took"] = round(time.time() - t0, 1)
        _scan["at"] = time.time()
        _scan_save()
        _scan["running"] = False
    threading.Thread(target=run, daemon=True, name="rtltcp-scan").start()
    return True


_ips = {}               # host name -> (ip or "", time.monotonic() it was asked)
IP_AGAIN_S, IP_FAIL_AGAIN_S = 300, 60


def ip_of(host):
    """The IPv4 address of a host name (the answer is kept 5 min, "not found" 1 min); an address, or a name nobody knows,
    comes back as it is. So a server saved by its name is the same one as that heard by its address."""
    host = str(host or "").strip()
    try:
        socket.inet_aton(host)
        return host
    except OSError:
        pass
    if not host:
        return host
    ip, at = _ips.get(host, ("", None))
    if at is None or time.monotonic() - at > (IP_AGAIN_S if ip else IP_FAIL_AGAIN_S):
        try:
            ip = socket.gethostbyname(host)
        except (OSError, UnicodeError):
            ip = ""
        _ips[host] = (ip, time.monotonic())
    return ip or host


def remote_source(driver, addr):
    """The host of a source received somewhere else than at this station: an rtl_tcp server or a SpyServer with a public
    address, "" for a local device and for servers at home (LAN, VPN such as Tailscale). What such a VFO hears was heard
    at another place, so it must not be reported with our position (spotting.py, community_out.py, amsatstatus.py).
    A host name that cannot be found counts as remote."""
    import ipaddress
    if driver not in NET_DRIVERS:
        return ""
    if str(addr or "").startswith("cmty:"):              # the VFO of a member of the community (community_vfo.py)
        return str(addr)[5:].split("-", 1)[0]
    a = str(addr or "").split("@")[-1].strip()
    a = a.split("://", 1)[-1].split("/", 1)[0]
    host = a.rsplit(":", 1)[0] if a.count(":") == 1 else a
    if not host:
        return ""
    try:
        return host if ipaddress.ip_address(ip_of(host).strip("[]")).is_global else ""
    except ValueError:
        return host


def servers_found(vfos_cfg):
    """Servers heard by MQTT or broadcast, or found by the last manual scan, that are not in vfos.json / used by a VFO yet
    (same host, also when one is saved by its name, or the same host:port)."""
    around = heard() + scan_found()                    # MQTT / broadcast first, then the last manual scan (SCAN LAN)
    if not around:
        return []
    known = servers_in_use(vfos_cfg)
    hosts = {_host_of(s) for s in known}
    hosts |= {ip_of(h) for h in hosts}
    out = []
    for f in around:
        mgr = f.get("kind", "manager") == "manager"
        if f["server"] in known or f["server"] in out or (mgr and f["host"] in hosts) \
                or (mgr and f["host"] in [_host_of(x) for x in out]):
            continue
        out.append(f["server"])
    return out


def tcp_ping(host, port, count=3, timeout=1.5):
    """Round trip of a TCP connect in ms (the best of a few; no ICMP needed), None if it does not answer."""
    import time
    best = None
    for _ in range(count):
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                ms = (time.perf_counter() - t0) * 1000
        except OSError:
            continue
        best = ms if best is None else min(best, ms)
    return None if best is None else round(best, 1)


def server_status(server, vfos_cfg=None):
    """SETTINGS > REMOTE DONGLES: the state of one server (rtltcp-manager /status.json) with the ping from here."""
    try:
        host, port = split_server(server)
    except ValueError as e:
        return {"server": server, "host": server, "ping_ms": None, "error": str(e)}
    lport = port or LIST_PORT
    out = {"server": server, "host": host, "ping_ms": tcp_ping(host, lport)}
    try:
        t0 = time.time()
        with urllib.request.urlopen(f"http://{host}:{lport}/status.json", timeout=3) as r:
            out["status"] = json.load(r)
        t1 = time.time()
        if out["status"].get("time"):          # server clock minus PC clock, at the middle of the request
            out["clock_offset_s"] = round(out["status"]["time"] - (t0 + t1) / 2, 3)
            out["clock_error_s"] = round((t1 - t0) / 2, 3)
    except Exception as e:
        out["error"] = f"no rtltcp-manager status ({getattr(e, 'reason', e)})"
        if port and port != LIST_PORT:          # a plain rtl_tcp: only whether it answers
            try:
                tuner, _ = probe(host, port)
                out["plain"] = {"port": port, "tuner": TUNERS.get(tuner, "?")}
                out.pop("error")
            except Exception as e2:
                out["error"] = str(e2)
    if vfos_cfg:                                # which VFO uses which dongle of this server
        use = {}
        for v in vfos_cfg.get("vfos", []):
            s = v.get("serial") or ""
            if v.get("driver") in NET_DRIVERS and _host_of(s.split("@", 1)[-1]) == host:
                use.setdefault(s.split("@", 1)[0] if "@" in s else s, []).append(v["name"])
        for v in vfos_cfg.get("vfos", []):      # chained VFOs follow their owner
            if v.get("chain"):
                for k, names in use.items():
                    if v["chain"] in names:
                        names.append(v["name"])
        out["vfos"] = use
        out["vfo_state"] = _vfo_states(vfos_cfg, [n for names in use.values() for n in names])
    return out


def _vfo_states(vfos_cfg, names):
    """Frequency, sample rate and share of arriving samples of the VFOs on this server (their /api/state)."""
    out = {}
    for v in vfos_cfg.get("vfos", []):
        if v["name"] not in names or not v.get("port"):
            continue
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{v['port']}/api/state", timeout=1.5) as r:
                s = json.load(r)
            out[v["name"]] = {k: s.get(k) for k in ("tune_hz", "center_hz", "sample_rate", "net_ratio", "status", "mode")}
        except Exception:
            out[v["name"]] = {"status": "unreachable"}
    return out


def latest_manager():
    """Version of rpi/rtltcp_manager.py shipped with this RADIMCOM (for the UPDATE key)."""
    import os
    import re
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpi", "rtltcp_manager.py")
    try:
        with open(path, encoding="utf-8") as f:
            code = f.read()
    except OSError:
        return None, None
    m = re.search(r'^VERSION = "([^"]+)"', code, re.M)
    return (m.group(1) if m else None), code


def version_tuple(v):
    """Manager version for comparing: the old scheme has two parts (1.9, 2.5), since the branch 1.4beta4 the number is the
    RADIMCOM branch + a patch counter (1.4.1, 1.4.2 ...). A two-part version is padded in front (2.5 -> (0, 2, 5)), so every
    1.4.N is newer than any old one, and 1.4.10 is newer than 1.4.9. Same rule as rtlVer() in static/app.js."""
    p = []
    for x in str(v or "").split("."):
        try:
            p.append(int(x))
        except ValueError:
            p.append(0)
    while len(p) < 3:
        p.insert(0, 0)
    return tuple(p[-3:])


def _post(server, path, obj, timeout=6, headers=None):
    host, port = split_server(server)
    req = urllib.request.Request(f"http://{host}:{port or LIST_PORT}{path}", data=json.dumps(obj).encode(),
                                 headers=dict({"Content-Type": "application/json"}, **(headers or {})), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return {"error": json.load(e).get("error", str(e))}
        except ValueError:
            return {"error": str(e)}
    except Exception as e:
        return {"error": str(getattr(e, "reason", e))}


SPY_OWN_FILES = ("spyshare_pi.py", "spyshare.py", "spyserver.py")
SPY_EXTRA_FILES = ("community_tunnel.py", "compact.py")   # optional on the Pi, oldest first


def server_spy_files(server):
    """Sends RADIMCOM's own SpyServer to an rtltcp-manager 1.4.5+ (it writes only the files that changed)."""
    import os
    base = os.path.dirname(os.path.abspath(__file__))
    files = {}
    try:
        # community_tunnel.py: the relay of the community server (manager 1.5.5); compact.py: COMPACT (manager 1.5.7)
        for name in SPY_OWN_FILES + SPY_EXTRA_FILES:
            with open(os.path.join(base, "rpi" if name == "spyshare_pi.py" else "", name), encoding="utf-8") as f:
                files[name] = f.read()
    except OSError as e:
        return {"error": f"SpyServer files of RADIMCOM not found ({e})"}
    res = _post(server, "/spyfiles", {"files": files}, timeout=15)
    for name in reversed(SPY_EXTRA_FILES):                  # an older manager takes fewer: drop the newest extra and retry
        if not str(res.get("error", "")).startswith("files must be"):
            break
        del files[name]
        res = _post(server, "/spyfiles", {"files": files}, timeout=15)
    return res


def server_profile(server, serial, profile):
    """The profile of one dongle of an rtltcp-manager (1.8+): ppm, upconverter, bandwidth, note, antenna; None removes it.
    The manager checks and clamps the values and keeps them in /etc/rtltcp/profiles.json."""
    if profile is not None and not isinstance(profile, dict):
        return {"error": "profile must be an object"}
    return _post(server, "/profile", {"serial": serial, "profile": profile})


KEYS_FILE = "rtltcp_keys.json"          # data\: host -> the key of its rtltcp-manager's system actions (2.0+)


def _keys():
    from paths import data
    try:
        with open(data(KEYS_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def sys_key(server):
    """The saved key of a server (never sent to the page), None when there is none."""
    try:
        return _keys().get(split_server(server)[0]) or None
    except ValueError:
        return None


def save_sys_key(server, key):
    """Saves (or with "" removes) the key of a server in data\rtltcp_keys.json, atomically."""
    import os
    from paths import data
    import re
    key = str(key or "").strip()
    if key and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
        return {"error": "the key has 8-64 letters, digits, _ or -"}
    d = _keys()
    host = split_server(server)[0]
    if key:
        d[host] = key
    else:
        d.pop(host, None)
    path = data(KEYS_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(path + ".tmp", path)
    return {"ok": True}


SYS_ACTIONS = ("check", "upgrade", "recover", "install-adsb", "remove-adsb", "install-rtl433", "remove-rtl433")


def server_sys(server, action, stop_dongles=False):
    """POST /sys/<action> of an rtltcp-manager with the saved key: check (2.0+), upgrade, recover (2.1+), install-adsb,
    remove-adsb (2.3: the ADS-B decoder), install-rtl433, remove-rtl433 (2.6: the ISM decoder rtl_433)."""
    if action not in SYS_ACTIONS:
        return {"error": "unknown action"}
    key = sys_key(server)
    if not key:
        return {"error": "no key saved for this server: KEY"}
    return _post(server, "/sys/" + action, {"stop_dongles": bool(stop_dongles)} if action == "upgrade" else {},
                 headers={"X-Rtltcp-Key": key})


UI_FILE = "rtltcp_ui.json"             # data\: {"stop_dongles": {host: bool}}: the last choice of the UPGRADE dialog


def ui_prefs():
    from paths import data
    try:
        with open(data(UI_FILE), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_stop_pref(server, on):
    import os
    from paths import data
    d = ui_prefs()
    d.setdefault("stop_dongles", {})[split_server(server)[0]] = bool(on)
    path = data(UI_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(path + ".tmp", path)


def stop_pref(server):
    """The remembered "stop the dongles during the upgrade" of a server, None when never chosen."""
    try:
        return (ui_prefs().get("stop_dongles") or {}).get(split_server(server)[0])
    except ValueError:
        return None


def _via_mqtt(server, cmd):
    """1.4.10+: the command goes to the manager through MQTT (the launcher holds the connection) and its answer comes back the
    same way. None = not possible (no broker, the Pi is not known through MQTT, an older manager): the caller uses HTTP."""
    try:
        from paths import data
        host, _ = split_server(server)
        port = 8434
        try:
            with open(data("config.json"), encoding="utf-8") as fh:
                port = int(json.load(fh).get("port") or 8434)
        except (OSError, ValueError):
            pass
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/pimqtt/cmd", data=json.dumps({"server": host, "cmd": cmd}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            j = json.load(r)
    except Exception:
        return None
    res = j.get("result") if j.get("handled") else None
    if not isinstance(res, dict):
        return None
    if res.get("status") == 200 and not res.get("error"):
        return {"ok": True, "via": "mqtt", "action": res.get("action")}
    return {"error": res.get("error") or f"refused ({res.get('status')})", "via": "mqtt"}


def server_restart_dongle(server, serial):
    return _via_mqtt(server, {"action": "restart", "serial": serial}) or _post(server, "/restart", {"serial": serial})


def server_update(server):
    """Sends the rtltcp_manager.py of this RADIMCOM to the server, which replaces itself and restarts."""
    version, code = latest_manager()
    if not code:
        return {"error": "the Raspberry Pi files are not installed (rpi folder): run the RADIMCOM setup again and tick them"}
    body = {"code": code}
    try:                                       # 1.5.2: the optional community mode travels with the manager
        import os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rpi", "community_pi.py"), encoding="utf-8") as f:
            body["files"] = {"community_pi.py": f.read()}
    except OSError:
        pass
    return _post(server, "/update", body, timeout=15)


def server_power(server, action):
    """Reboot / poweroff of a server through its rtltcp-manager."""
    if action in ("reboot", "poweroff"):
        r = _via_mqtt(server, {"action": action})
        if r is not None:
            return r
    return _post(server, "/power", {"action": action})


def served_by(addr):
    """'serial@host': "rtl_tcp" or "spyserver" as its rtltcp-manager serves the dongle now; None otherwise."""
    if "@" not in (addr or ""):
        return None
    serial, server = addr.split("@", 1)
    host, lport = split_server(server)
    try:
        for d in fetch_list(host, lport or LIST_PORT, timeout=CONNECT_TIMEOUT_S):
            if d.get("serial") == serial:
                return d.get("server", "rtl_tcp")
    except Exception:
        pass
    return None


def server_run(server, serial, action):
    """Start / stop serving one dongle of an rtltcp-manager (1.6+)."""
    if action in ("start", "stop"):
        r = _via_mqtt(server, {"action": action, "serial": serial})
        if r is not None:
            return r
    return _post(server, "/run", {"serial": serial, "action": action})


def server_mqtt(server, action, prefix=""):
    """MQTT of an rtltcp-manager (1.4.6+): "station" gives it the broker of SETTINGS > MQTT of this RADIMCOM (server, port,
    user, password, TLS; the password goes to the Pi in the clear over the LAN, like the rest of this protocol), "off" stops it."""
    if action == "off":
        return _post(server, "/mqtt", {"on": False})
    if action != "station":
        return {"error": "unknown action"}
    import mqtt
    c = mqtt.conn_cfg()
    if not c["server"]:
        return {"error": "no broker set in SETTINGS > MQTT"}
    if c["server"] in ("localhost", "127.0.0.1", "::1"):
        import socket
        try:                                   # the Pi cannot reach "localhost" of this PC: use this PC's LAN address
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((split_server(server)[0], 9))
                c["server"] = s.getsockname()[0]
        except OSError:
            return {"error": "the broker is on this PC (localhost): set its LAN address in SETTINGS > MQTT"}
        b = mqtt.load_cfg().get("broker")      # the built-in broker (mqttbroker.py) closed to the LAN: the Pi cannot connect
        if isinstance(b, dict) and b.get("on") and not b.get("lan", True):
            return {"error": "the local broker does not allow the LAN (SETTINGS > MQTT)"}
    res = _post(server, "/mqtt", {"on": True, "server": c["server"], "port": c["port"], "user": c["user"],
                                  "password": c["password"], "tls": c["tls"], "prefix": prefix, "clear_password": not c["password"]})
    if res.get("ok"):
        res["broker"] = f"{c['server']}:{c['port']}"
    return res


def server_switch(server, serial, to):
    """rtl_tcp <-> spyserver for one dongle of an rtltcp-manager (1.5+)."""
    r = _via_mqtt(server, {"action": "server", "serial": serial, "server": to})
    return r if r is not None else _post(server, "/server", {"serial": serial, "server": to})

def spyserver_addr(addr):
    """VFO address for spyserver.py: 'serial@host' -> 'host:port' of the dongle's spyserver (rtltcp-manager 1.5+ list);
    any other address ('host:port', 'sdr://host:port') as it is."""
    if "@" not in (addr or ""):
        return addr
    serial, server = addr.split("@", 1)
    host, lport = split_server(server)
    try:
        dongles = fetch_list(host, lport or LIST_PORT, timeout=CONNECT_TIMEOUT_S)
    except Exception as e:
        raise RuntimeError(f"server {host} not reachable ({getattr(e, 'reason', e)})")
    for d in dongles:
        if d.get("serial") == serial:
            if d.get("stopped"):
                raise RuntimeError(f"dongle {serial} on {host} is stopped (START in SETTINGS › REMOTE DONGLES)")
            if d.get("server", "rtl_tcp") != "spyserver":
                raise RuntimeError(f"dongle {serial} on {host} is served by {d.get('server', 'rtl_tcp')}, not spyserver")
            if not d.get("port") or d.get("running") is False:
                raise RuntimeError(f"dongle {serial} on {host}: spyserver is not running")
            return f"{host}:{int(d['port'])}"
    raise RuntimeError(f"dongle {serial} is not connected to {host}")


def resolve(addr):
    """Address of a VFO -> (host, rtl_tcp port, product or "")."""
    if "@" in addr:
        serial, server = addr.split("@", 1)
        host, lport = split_server(server)
        try:
            dongles = fetch_list(host, lport or LIST_PORT, timeout=CONNECT_TIMEOUT_S)
        except Exception as e:
            why = getattr(e, "reason", e)
            raise RuntimeError(f"rtl_tcp server {host} not reachable ({why})")
        for d in dongles:
            if d.get("serial") == serial:
                if d.get("stopped"):
                    raise RuntimeError(f"dongle {serial} on {host} is stopped (START in SETTINGS › REMOTE DONGLES)")
                if d.get("server", "rtl_tcp") != "rtl_tcp":
                    raise RuntimeError(f"dongle {serial} on {host} is served by {d['server']}, not rtl_tcp")
                if not d.get("port"):
                    raise RuntimeError(f"dongle {serial} on {host}: {d.get('error', 'not served')}")
                if d.get("running") is False:
                    raise RuntimeError(f"dongle {serial} on {host}: rtl_tcp is not running (see journalctl -u rtltcp-manager)")
                return host, int(d["port"]), d.get("product", "")
        raise RuntimeError(f"dongle {serial} is not connected to {host}")
    host, port = split_server(addr)
    if port is None:
        raise RuntimeError(f"rtl_tcp address '{addr}' needs a port (host:port) or a serial (serial@host)")
    return host, port, ""


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        d = sock.recv(n - len(buf))
        if not d:
            raise RuntimeError("rtl_tcp server closed the connection")
        buf += d
    return bytes(buf)


class RtlTcpSdr:
    """rtl_tcp client; the methods match RtlSdr (sdr.py)."""

    has_bias_tee = True
    has_rtl_agc = True
    driver = "rtltcp"
    _manual_gain = False        # the tuner is in the manual gain mode (set_gain)

    def __init__(self, read_samples, addr):
        from sdr import TUNER_MIN_HZ, V4_MIN_HZ
        self.addr = addr
        self.block = read_samples * 2
        host, port, product = resolve(addr)
        self.where = f"{host}:{port}"
        try:
            self.sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT_S)
        except OSError as e:
            raise RuntimeError(f"cannot connect to rtl_tcp {self.where} ({e})")
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
        except OSError:
            pass
        self.sock.settimeout(READ_TIMEOUT_S)
        hdr = _recv_exact(self.sock, 12)
        if hdr[:4] != b"RTL0":
            self.sock.close()
            raise RuntimeError(f"{self.where} is not an rtl_tcp server")
        self.tuner, ngains = struct.unpack(">II", hdr[4:])
        if self.tuner == 0:
            self.sock.close()
            raise RuntimeError(f"rtl_tcp {self.where}: the server has no dongle (tuner unknown)")
        table = TUNER_GAINS.get(self.tuner) or []
        self.gains = [g / 10 for g in (table if len(table) == ngains or not ngains else table[:ngains])]
        self.tuner_min_hz = V4_MIN_HZ if "Blog V4" in product else TUNER_MIN_HZ
        self.tuner_name = TUNERS.get(self.tuner, "?")
        self.lock = threading.Lock()
        self._stop = False
        self.lost = 0
        self.rate = 0
        self.net_ratio = None        # share of the samples that arrive (None = not measured yet)
        self._win_t, self._win_bytes = None, 0
        self.server_warn = []        # warnings of the server (under-voltage, hot), for the VFO header
        if "@" in addr:              # an rtltcp-manager: its state is checked now and then
            threading.Thread(target=self._watch_server, args=(addr.split("@", 1)[1],), name="rtltcp-watch",
                             daemon=True).start()

    def _watch_server(self, server):
        host, port = split_server(server)
        while self.sock is not None and not self._stop:
            warn = []
            try:
                with urllib.request.urlopen(f"http://{host}:{port or LIST_PORT}/status.json", timeout=3) as r:
                    st = json.load(r)
                flags = (st.get("throttled") or {}).get("flags", [])
                if "under-voltage" in flags:
                    warn.append("under-voltage")
                if (st.get("temp_c") or 0) >= 80:
                    warn.append(f"hot {st['temp_c']:.0f} °C")
            except Exception:
                pass
            self.server_warn = warn
            for _ in range(WATCH_S):
                if self.sock is None or self._stop:
                    return
                time.sleep(1)

    def _cmd(self, cmd, value):
        with self.lock:
            try:
                self.sock.sendall(struct.pack(">BI", cmd, int(value) & 0xFFFFFFFF))
            except OSError as e:
                raise RuntimeError(f"rtl_tcp {self.where}: {e}")

    def set_sample_rate(self, rate):
        self._cmd(SET_RATE, rate)
        self.rate = int(rate)
        self._win_t, self.net_ratio = None, None      # measure again at the new rate

    def _measure(self, n):
        """Share of the expected bytes that arrived in the last window. rtl_tcp drops what the network cannot
        carry, so a slow link is seen only here (the stream itself has no gaps or counters)."""
        now = time.monotonic()
        if self._win_t is None:
            self._win_t, self._win_bytes = now + 1.0, -1     # skip the first second (buffers filling)
            return
        if now < self._win_t:
            return
        if self._win_bytes < 0:
            self._win_t, self._win_bytes = now, 0
            return
        self._win_bytes += n
        dt = now - self._win_t
        if dt >= RATE_WINDOW_S and self.rate:
            self.net_ratio = round(min(self._win_bytes / (2 * self.rate * dt), 1.0), 3)
            self._win_t, self._win_bytes = now, 0

    def set_center_freq(self, hz):
        self._cmd(SET_FREQ, hz)

    def set_gain(self, gain):
        if gain in ("auto", "", None):
            self._cmd(SET_GAIN_MODE, 0)
            self._manual_gain = False
        else:
            if not self._manual_gain:                # only once, else a hole in the sound at every step (sdr.RtlSdr.set_gain)
                self._cmd(SET_GAIN_MODE, 1)
                self._manual_gain = True
            self._cmd(SET_GAIN, int(round(float(gain) * 10)))

    def set_rtl_agc(self, on):
        self._cmd(SET_AGC, 1 if on else 0)

    def set_bias_tee(self, on):
        self._cmd(SET_BIAS_TEE, 1 if on else 0)

    def set_ppm(self, ppm):
        self._cmd(SET_PPM, int(ppm))

    def reset_buffer(self):
        pass                     # rtl_tcp resets the buffer itself when a client connects

    def read_async(self, on_block):
        """Blocks until cancel_async (or a network error): blocks of read_samples like the USB dongle."""
        buf = bytearray(self.block)
        view = memoryview(buf)
        while not self._stop:
            got = 0
            while got < self.block:
                try:
                    n = self.sock.recv_into(view[got:], self.block - got)
                except socket.timeout:
                    if self._stop:
                        return
                    raise RuntimeError(f"rtl_tcp {self.where}: no data for {READ_TIMEOUT_S:g} s")
                except OSError as e:
                    if self._stop:
                        return
                    raise RuntimeError(f"rtl_tcp {self.where}: {e}")
                if n == 0:
                    if self._stop:
                        return
                    raise RuntimeError(f"rtl_tcp {self.where} closed the connection")
                got += n
                self._measure(n)
            on_block(np.frombuffer(bytes(buf), np.uint8))

    def cancel_async(self):
        self._stop = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        if self.sock:
            self._stop = True
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
