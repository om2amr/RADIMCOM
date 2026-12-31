"""SpyServer server: a VFO shares the samples of its dongle with SpyServer clients (SDR#, SDR++, SDR Console, another
RADIMCOM) over TCP. SETTINGS › SPYSERVER switches it on per VFO, one TCP port per VFO (the protocol knows one device
per connection, so "all VFOs" = every VFO that owns a dongle on its own port).

What a client gets: the band of the dongle (its centre and sample rate are those of the VFO). Each client picks its own
centre inside that band and its own rate (the dongle rate / 2^n); the server shifts (NCO) and decimates (polyphase FIR)
for it in the client's own thread, so the receiver loop only hands the block over. At the full rate on the centre in
8 bit the RTL-SDR bytes go out as they are (no DSP).

Control: off = the client tunes only inside the band, RADIMCOM keeps the centre and the gain (CanControl 0). On = the
first client may also move the centre (only when its channel leaves the band) and set the gain, as the user of the
VFO would; the others tune inside.
While the VFO is needed by its own station (guard: the FT-897 follows it, a decoder, a satellite, a scan … – app.py) nobody
controls it and it follows no client, whatever the settings say; the clients are told and may tune inside the band.

Community ("community", community_vfo.py): members of the RADIMCOM community may listen too, with a code ("ticket") that the
launcher gives them on their request; it comes in the client name of HELLO ("RADIMCOM <ticket>"). A member controls the dongle
whatever "control" says, before the other clients, and the VFO does not follow it. Without "on" nobody else gets in: no
answer without a ticket, not even to PING, and never a post to the Airspy directory. After "cm_limit" minutes a member makes room
when another one waits or the user tunes this VFO.

FFT stream (the spectrum display of SDR#), as the original: FFT_FPS frames of 8 bit pixels, each client with its own
centre, zoom (0.9 fs / 2^n), width and dB scale. One FFT of the whole dongle band (FFT_SIZE bins, like the original
fft_bin_bits = 15) is computed for all FFT clients together, only while one wants it; each client only cuts and scales.

Max. bandwidth per VFO ("max_bw", like maximum_bandwidth of the original): the device info gives the clients a minimum
decimation, so no client gets a wider I/Q stream than that (the FFT display still shows the whole band).

COMPACT (compact.py): a RADIMCOM that listens as a member of the community asks for the economical I/Q and FFT.

Protocol (little endian) as published by Airspy (spyserver_protocol.h, version 2.0.1700), the same as spyserver.py:
  client -> server  u32 command, u32 body size, body (HELLO, SET_SETTING = u32 setting + u32 value, PING)
  server -> client  u32 protocol id, u32 message type, u32 stream type, u32 sequence, u32 body size, body

Settings in the config of the VFO: "spyshare": {"on", "port", "control", "list", "max_clients", "max_bw", "antenna",
"description", "community", "cm_limit"}. Nothing listens while it is off.

Airspy directory (the SpyServer map / list in SDR#, https://airspy.com/directory/): while the server of a VFO is on and
"list" is ticked, it posts its status every ANNOUNCE_S to http://directory.api.airspy.com:8080/register as the official
SpyServer 2.0 does (Content-Type application/x-sdr-server-status, "Key=value" lines ended by CRLF; the field names
were read from the strings of the spyserver binary). The directory takes the public address from the connection and
marks the server online when it can reach the port, so the port must be forwarded on the router. The owner, e-mail and
antenna location are the same for the whole station (data\\spyshare.json, SETTINGS › SPYSERVER › DIRECTORY); the
location is the station QTH rounded to ~1 km unless typed. The public IP (api.ipify.org) and the state in the
directory (status.json) are asked only while SETTINGS › SPYSERVER is open, by one VFO for all.
"""
import http.client
import ipaddress
import json
import os
import platform
import queue
import re
import secrets
import socket
import struct
import threading
import time
import urllib.request
import zlib

import numpy as np

try:
    import compact
except ImportError:          # a Raspberry Pi with a manager older than 1.5.7 has no compact.py: no COMPACT there
    compact = None
from paths import data

from spyserver import (CMD_HELLO, CMD_PING, CMD_SET_SETTING, FORMAT_FLOAT, FORMAT_INT16, FORMAT_INT24, FORMAT_UINT8,
                       MSG_CLIENT_SYNC, MSG_DEVICE_INFO, MSG_FLOAT_IQ, MSG_INT16_IQ, MSG_INT24_IQ, MSG_PONG,
                       MSG_UINT8_IQ, PROTOCOL_VERSION, SET_GAIN, SET_IQ_DECIMATION, SET_IQ_FORMAT, SET_IQ_FREQUENCY,
                       SET_STREAMING_ENABLED, SET_STREAMING_MODE, STREAM_IQ)

BASE_PORT = 5555             # VFO A 5555, B 5556… (the SpyServer default port first)
STREAM_STATUS = 0
STREAM_FFT = 4
MSG_UINT8_FFT = 301
SET_FFT_FORMAT, SET_FFT_FREQUENCY, SET_FFT_DECIMATION = 200, 201, 202
SET_FFT_DB_OFFSET, SET_FFT_DB_RANGE, SET_FFT_DISPLAY_PIXELS = 203, 204, 205
FFT_FPS = 15                 # as the original (fft_fps = 15)
FFT_BITS = 15                # 2^15 bins over the dongle band, as the original (fft_bin_bits = 15)
FFT_SIZE = 1 << FFT_BITS
FFT_PART = 0.9               # MaximumBandwidth of the device info / its sample rate
FFT_AVG = 2                # FFTs averaged per frame (Welch, 50 % overlap): a calmer noise floor
DEFAULT_PIXELS, MIN_PIXELS, MAX_PIXELS = 2000, 100, 1 << 15
DEFAULT_DB_RANGE, MIN_DB_RANGE, MAX_DB_RANGE, MAX_DB_OFFSET = 127, 10, 150, 100
CLIENT_QUEUE = 16            # items waiting per client (I/Q blocks ~0.1 s each, FFT frames 1/15 s); the oldest is lost
MAX_CLIENTS = 8              # the most a VFO lets in (each one costs ~1–10 % of a core and its upload)
DEFAULT_MAX_CLIENTS = 2      # a public server: the upload of most home lines is the limit (2.4 MS/s 8 bit = 38 Mbit/s)
MAX_CMD_BODY = 1 << 16
CHUNK = 1 << 16              # bytes of samples per message (clients keep small receive buffers)
MIN_OUT_RATE = 8000          # the lowest rate offered (2.4 MS/s / 2^8 = 9.4 kS/s)
TAPS_PER_PHASE = 16          # FIR of the decimator: 16·D + 1 taps, pass band 0.9 of the new Nyquist
SNDBUF = 1 << 20
FMT_MSG = {FORMAT_UINT8: MSG_UINT8_IQ, FORMAT_INT16: MSG_INT16_IQ, FORMAT_INT24: MSG_INT24_IQ, FORMAT_FLOAT: MSG_FLOAT_IQ}
FMT_BYTES = {FORMAT_UINT8: 1, FORMAT_INT16: 2, FORMAT_INT24: 3, FORMAT_FLOAT: 4}
FMT_NAME = {FORMAT_UINT8: "8 bit", FORMAT_INT16: "16 bit", FORMAT_INT24: "24 bit", FORMAT_FLOAT: "float"}
DEV_TYPE = {"rtl": 3, "rtltcp": 3}       # RTL-SDR; the others are announced as Airspy One (the clients need a type)


DIRECTORY_HOST = "directory.api.airspy.com"
DIRECTORY_PORT = 8080        # as the official binary ("Host: directory.api.airspy.com:8080"); port 80 answers 404
DIRECTORY_STATUS = "https://airspy.com/directory/status.json"
PUBLIC_IP_URL = "https://api.ipify.org"
ANNOUNCE_S = 20              # how often the status goes to the directory (the official servers: lastSeen ~0–20 s)
NET_CACHE_S = 60             # public IP and the directory state: asked again after this (only while the page asks)
NET_FAST_S = 15              # ... or after this while a VFO on the page is connecting (on, not online yet)
# The directory checks a server (connects, PING, PONG) only when its entry is new, i.e. after ~60 s without a post.
# A server listed but not "registered" (Unavailable on the map) leaves the list for a while, so that it is checked again.
RELIST_CHECK_S = 300         # how often the announcer reads status.json (shared cache with the page, NET_CACHE_S)
RELIST_PAUSE_S = 90          # no posts for this long: the entry expires (seen after 60–75 s)
RELIST_EVERY_S = 3600        # at most once an hour (a port the directory cannot reach would never register)
STATION_PATH = data("spyshare.json")
STATION_KEYS = ("owner", "email", "location", "router")
HTTP_TIMEOUT_S = 8
GUARD_S = 0.5                # how often the guard is asked while a client is connected (and before each change by a client)
TICKET_S = 600               # a ticket of a member is good so long for connecting (again), and while its connection lasts
HELLO_S = 5                  # community only: who sends no valid HELLO in this time is disconnected
OPEN_HELLO_S = 30            # open to everybody: who says neither HELLO nor PING so long is a port scanner, its place is free again
STALL_S = 30                 # a client that takes no data so long is gone or does not read: disconnected
CMD_RATE, CMD_BURST = 200, 1000   # commands of one client a second (dragging a frequency: ~60); more are read later, none is lost
NOISE_PER_MIN = 60           # log lines a minute about strangers (RAW, REJECTED); a botnet once made 31 000 of them in a day
PENDING = 4                  # connections before HELLO let in besides the clients (a member's lost connection may hold its place)
KICK_S, LIMIT_S = 600, 300   # no new ticket for so long after DISCONNECT by the user / after the time limit
DEFAULT_LIMIT = 60           # minutes of "cm_limit"
TICKET_RE = re.compile(r"(RADIMCOM) ([0-9a-f]{32})")
FOLLOW_EDGE = 0.75         # the dongle moves to the controlling client's channel once it is this x half the band from the centre
                           # (the RTL-SDR passband is flat only to about +-0.4 fs: farther out the signal is damped / mirrored)
FOLLOW_STEP = 1000.0       # Hz: a smaller move of the display is not followed
TUNE_LOG_S = 3.0           # a client's frequency goes to the log when it stayed there this long (scrolling is not logged)


def default_port(index):
    return BASE_PORT + int(index)


# ----- the station: owner, e-mail, location for the directory (all VFOs) -----

def station_load():
    try:
        with open(STATION_PATH, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    return {k: str(s.get(k) or "") for k in STATION_KEYS}


def station_save(changes):
    s = station_load()
    for k in STATION_KEYS:
        if k in changes:
            s[k] = str(changes[k] or "").strip()[:80]
    if s["location"]:
        lat_lon = _parse_location(s["location"])
        if lat_lon is None:
            raise ValueError("location: latitude, longitude in degrees (e.g. 48.15, 17.11), or empty for the station QTH")
        s["location"] = f"{lat_lon[0]:.4f}, {lat_lon[1]:.4f}"
    tmp = f"{STATION_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, STATION_PATH)
    return s


def _parse_location(text):
    try:
        lat, lon = (float(x) for x in str(text).replace(";", ",").split(","))
    except ValueError:
        return None
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def station_defaults():
    """What the directory gets when a field is left empty: the callsign of SETTINGS › STATION, the QTH rounded to ~1 km."""
    out = {"owner": "", "location": ""}
    try:
        import station
        out["owner"] = station.callsign()
    except Exception:  # noqa: BLE001
        pass
    try:
        import location
        q = location.load()
        out["location"] = f"{round(q['lat'], 2):.2f}, {round(q['lon'], 2):.2f}"
    except Exception:  # noqa: BLE001
        pass
    return out


# ----- the network: LAN address of this PC, public address, the state in the directory -----

_dir_ip = (0.0, "")


def _directory_ip():
    """Address of directory.api.airspy.com (it connects to the listed servers), looked up again after an hour."""
    global _dir_ip
    if time.monotonic() - _dir_ip[0] > 3600:
        try:
            ip = socket.gethostbyname(DIRECTORY_HOST)
        except OSError:
            ip = _dir_ip[1]
        _dir_ip = (time.monotonic(), ip)
    return _dir_ip[1]


def lan_ip():
    """The address of this PC on the interface towards the internet (a UDP 'connect' sends nothing)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def _port_owner(port):
    """Name and PID of the program listening on a TCP port (Windows netstat + tasklist), or "". Run only once when
    binding the port failed, never in a loop."""
    if os.name != "nt":
        return ""
    import subprocess
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=5,
                             creationflags=flags).stdout
        pid = next((ln.split()[-1] for ln in out.splitlines() if "LISTENING" in ln and len(ln.split()) >= 5
                    and ln.split()[1].rsplit(":", 1)[-1] == str(port)), "")
        if not pid:
            return ""
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True, timeout=5, creationflags=flags).stdout.strip()
        name = out.split('","')[0].strip('"') if out.startswith('"') else ""
        return f"{name} (PID {pid})" if name else f"PID {pid}"
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


_net = {"t": 0.0, "public_ip": "", "ip_error": None, "dir": [], "dir_error": None}
_net_lock = threading.Lock()


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "RADIMCOM"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
        return r.read()


def net_status(max_age=NET_CACHE_S):
    """{public_ip, lan_ip, dir: [entries of the directory at our public address]}, refreshed after max_age s
    (NET_CACHE_S; the page asks for NET_FAST_S while a VFO it shows is connecting)."""
    max_age = min(max(float(max_age), NET_FAST_S), NET_CACHE_S)
    with _net_lock:
        if time.monotonic() - _net["t"] > max_age:
            _net["t"] = time.monotonic()
            try:
                _net["public_ip"], _net["ip_error"] = _get(PUBLIC_IP_URL).decode().strip()[:45], None
            except Exception as e:  # noqa: BLE001
                _net["ip_error"] = f"public IP not found ({e})"
            try:
                servers = json.loads(_get(DIRECTORY_STATUS)).get("servers", [])
                ip = _net["public_ip"]
                _net["dir"] = [{k: s.get(k) for k in ("streamingPort", "online", "registered", "lastSeen", "ownerName", "deviceType",
                                                      "currentClientCount", "maxClients")}
                               for s in servers if ip and s.get("streamingHost") == ip]
                _net["dir_error"] = None
            except Exception as e:  # noqa: BLE001
                _net["dir_error"] = f"directory not readable ({e})"
        return {"public_ip": _net["public_ip"], "ip_error": _net["ip_error"], "lan_ip": lan_ip(),
                "dir": _net["dir"], "dir_error": _net["dir_error"], "age": round(time.monotonic() - _net["t"])}


_ips = (0.0, [])


def _own_ips():
    """IPv4 addresses of this PC (the address a client types), read again after a minute at most."""
    global _ips
    if time.monotonic() - _ips[0] > 60:
        try:
            ips = [a for a in socket.gethostbyname_ex(socket.gethostname())[2] if not a.startswith("127.")]
        except OSError:
            ips = []
        _ips = (time.monotonic(), ips)
    return _ips[1]


def _encode(x, fmt):
    """complex64 (±1) -> bytes of interleaved I/Q in the format the client asked for."""
    f = x.view(np.float32)
    if fmt == FORMAT_FLOAT:
        return f.astype("<f4", copy=False).tobytes()
    if fmt == FORMAT_UINT8:
        return np.clip(np.rint(f * 127.5 + 127.5), 0, 255).astype(np.uint8).tobytes()
    if fmt == FORMAT_INT24:
        v = np.clip(np.rint(f * 8388607.0), -8388607, 8388607).astype("<i4")
        return v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    return np.clip(np.rint(f * 32767.0), -32767, 32767).astype("<i2").tobytes()


class _Client:
    """One SpyServer client: a reader thread (commands) and a sender thread (DSP + network)."""

    def __init__(self, share, conn, addr):
        self.share = share
        self.conn = conn
        self.addr = f"{addr[0]}:{addr[1]}"
        self.name = ""
        self.since = time.time()
        self.q = queue.Queue(maxsize=CLIENT_QUEUE)
        self.wlock = threading.Lock()
        self.alive = True
        self.hello = False
        self.streaming = False
        self.mode = STREAM_IQ
        self.fmt = FORMAT_INT16
        self.decim = 0
        self.member = None           # a member of the community: {"uid", "nick"}; None = somebody else
        self.ticket = ""
        self.max_bw = 0              # a member over the relay of the community server: its I/Q at most so wide (Hz), 0 = no limit
        self.base = 0                # decimation stage the client counts from (its stage 0), set by SpyShare.hello
        self.compact = 0             # COMPACT (compact.py): division of the dongle rate the client asked for, 0 = off
        self._iq_pack = self._fft_pack = None
        self.iq_hz = None            # None = the centre of the dongle
        self.can_control = False
        self.sync_due = False
        self.seq = 0
        self.sent = 0                # bytes sent (all messages)
        self.dropped = 0             # blocks lost because the client is slower than the stream
        self.mbps = 0.0
        self.cpu = 0.0               # % of one core used by this client's sender thread (DSP + sending)
        self._win = (time.monotonic(), 0, time.thread_time())
        self.sending = None          # monotonic time since when a message is on its way, None = nothing is being sent
        self._budget, self._cmd_t = CMD_BURST, time.monotonic()      # commands it may send at once (_pace)
        self._nco_key = None        # (offset, fs, n) the NCO table was made for
        self._ph = np.complex64(1)
        self._fir_key = None         # (decimation, fs) the FIR and its history belong to
        # FFT stream (the spectrum display of SDR#): its own centre and zoom, width in pixels, dB scale
        self.fft_hz = None           # None = the centre of the dongle
        self.fft_decim = 0
        self.fft_pixels = DEFAULT_PIXELS
        self.db_offset = 0           # top of the scale in dBFS (signed)
        self.db_range = DEFAULT_DB_RANGE
        self.fft_frames = 0
        self._tune_seen = None       # (frequency, rate, format) as last set by the client, and since when
        self._tune_t = 0.0
        self._tune_logged = None

    def tune_check(self, fs, center, final=False):
        """Log the frequency the client listens to once it stayed TUNE_LOG_S (or at the end)."""
        if not self.hello or not self.wants(STREAM_IQ):
            return
        key = (round(self.iq_hz if self.iq_hz is not None else center), int(self.rate(fs)), "compact" if self.compact else self.fmt)
        now = time.monotonic()
        if key != self._tune_seen:
            self._tune_seen, self._tune_t = key, now
        if key != self._tune_logged and (final or now - self._tune_t >= TUNE_LOG_S):
            self._tune_logged = key
            self.share.log_line(f"TUNE {self.addr} {key[0] / 1e6:.6f} MHz {key[1] / 1e3:g} kS/s {FMT_NAME.get(key[2], key[2])}"
                                f"{' (controls the dongle)' if self.can_control else ''}")

    def rate(self, fs):
        return fs / (self.compact or 1 << self.decim)

    def wants(self, stream):
        return self.hello and self.streaming and bool(self.mode & stream)

    def start(self):
        """After the client is in the list of the server (its HELLO gives out the control by that list)."""
        threading.Thread(target=self._read, name="spy-read", daemon=True).start()
        threading.Thread(target=self._send_loop, name="spy-send", daemon=True).start()

    # ----- network -----

    def _recv(self, n):
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        while got < n:
            k = self.conn.recv_into(view[got:], n - got)
            if not k:
                raise OSError("closed")
            got += k
        return buf

    def message(self, mtype, stream, body=b""):
        with self.wlock:
            # FFT messages and PONG carry 0 and do not count, as the original (2.0.1922 binary: PONG = fixed header + echo)
            plain = stream != STREAM_FFT and mtype != MSG_PONG
            seq = self.seq & 0xFFFFFFFF if plain else 0
            head = struct.pack("<5I", PROTOCOL_VERSION, mtype, stream, seq, len(body))
            if plain:
                self.seq += 1
            self.sending = time.monotonic()
            self.conn.sendall(head + body if len(body) < 4096 else head)
            if len(body) >= 4096:
                self.conn.sendall(body)
            self.sending = None
            self.sent += 20 + len(body)

    def close(self):
        self.alive = False
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.conn.close()
        except OSError:
            pass
        try:
            self.q.put_nowait(None)          # wakes the sender thread
        except queue.Full:
            pass

    # ----- commands -----

    def _pace(self):
        """A flood of commands would take the CPU of the receiver: over CMD_RATE they are read later."""
        now = time.monotonic()
        self._budget = min(CMD_BURST, self._budget + (now - self._cmd_t) * CMD_RATE) - 1
        self._cmd_t = now
        if self._budget < 0:
            time.sleep(-self._budget / CMD_RATE)

    def _read(self):
        try:
            while self.alive:
                head = self._recv(8)
                self._pace()
                cmd, size = struct.unpack("<II", head)
                if size > MAX_CMD_BODY:
                    self.share.noise(f"RAW {self.addr} {bytes(head).hex()} (body {size} bytes: too big, closed)")
                    break
                body = self._recv(size) if size else b""
                quiet = cmd == CMD_PING and getattr(self, "_pinged", False)      # the directory pings again: once is enough
                if cmd == CMD_PING:
                    self._pinged = True
                if not quiet and cmd != CMD_HELLO and self.share.settings()["on"] and (not self.hello or cmd not in (CMD_SET_SETTING, CMD_PING)):
                    # a peer that speaks before (or instead of) HELLO, or an unknown command: what exactly it sent
                    # (the Airspy directory holds such a connection to every listed server)
                    self.share.noise(f"RAW {self.addr} cmd {cmd} size {size} {bytes(head + body)[:64].hex()}")
                if cmd == CMD_HELLO:
                    if not self.hello and not self.share.admit(self, bytes(body[4:]).decode("utf-8", "replace").strip("\0 ")):
                        break
                    self.hello = True
                    self.conn.settimeout(None)
                    self.share.log_line(f'CONNECT {self.addr} "{self.name or "?"}"{" member " + self.member["uid"] if self.member else ""}')
                    self.share.hello(self)
                elif not self.hello and self.share.stranger(self.addr):
                    break                            # community only: nothing for a stranger
                elif cmd == CMD_SET_SETTING and len(body) >= 8:
                    setting, value = struct.unpack("<II", body[:8])
                    self._setting(setting, value)
                elif cmd == CMD_PING:
                    # the body comes back: the Airspy directory pings with its 8 byte time (µs) and measures the
                    # round trip; an empty PONG leaves it waiting, the server stays "registered": false (Unreachable)
                    self.conn.settimeout(None)       # it keeps the connection and says no HELLO: not a port scanner
                    self.message(MSG_PONG, STREAM_STATUS, bytes(body))
        except (OSError, struct.error):
            pass
        finally:
            self.share.gone(self)

    def _setting(self, setting, value):
        sh = self.share
        if setting == SET_STREAMING_MODE:
            self.mode = value
        elif setting == SET_STREAMING_ENABLED:
            self.streaming = bool(value)
        elif setting == SET_IQ_FORMAT:
            self.fmt = value if value in FMT_MSG else FORMAT_INT16
        elif setting == SET_IQ_DECIMATION:
            # the client sees a device of fs / 2^min_decim (Max kHz of SETTINGS › SPYSERVER): its stage 0 = our min_decim,
            # so it can never ask a wider band (SDR# without "full IQ" did not keep MinimumIQDecimation: wrong frequencies)
            # (a RADIMCOM sees the whole device, its stage 0 = ours; the limit holds for its I/Q all the same)
            self.decim = min(max(self.base + int(value), sh.min_decim(self.max_bw)), sh.decim_stages())
            self.sync_due = True
        elif compact and setting == compact.SET_COMPACT:
            # never wider than the limits allow, as with SET_IQ_DECIMATION
            self.compact = min(max(int(value), 1 << sh.min_decim(self.max_bw)), compact.MAX_DIV) if value else 0
        elif setting == SET_IQ_FREQUENCY:
            self.iq_hz = sh.clamp_hz(value)        # SDR# with control does not keep the device limits itself
            sh.check_hold()
            if self.can_control:
                sh.follow(self)
            self.sync_due = True
            sh.client_tuned(self)
        elif setting == SET_GAIN:
            sh.check_hold()
            if self.can_control:
                sh.set_gain(value)
        elif setting == SET_FFT_FREQUENCY:
            self.fft_hz = sh.clamp_hz(value)
            sh.check_hold()
            if self.can_control:
                sh.follow(self)                    # the dongle follows the display centre of a RADIMCOM
            self.sync_due = True
        elif setting == SET_FFT_DECIMATION:
            self.fft_decim = min(self.base + int(value), sh.decim_stages())     # relative to the device the client sees
        elif setting == SET_FFT_DB_OFFSET:
            v = value - (1 << 32) if value & 0x80000000 else value                  # signed
            self.db_offset = max(-MAX_DB_OFFSET, min(MAX_DB_OFFSET, v))
        elif setting == SET_FFT_DB_RANGE:
            self.db_range = max(MIN_DB_RANGE, min(MAX_DB_RANGE, int(value)))
        elif setting == SET_FFT_DISPLAY_PIXELS:
            self.fft_pixels = max(MIN_PIXELS, min(MAX_PIXELS, int(value)))
        # SET_FFT_FORMAT: only 8 bit (UINT8_FFT) is sent, as the original does

    def sync_body(self, fs, center, gain_idx):
        half = self.half(fs)
        lo, hi = max(0, int(center - half)), int(center + half)
        fmin, fmax = self.share.freq_range()       # the coverage of SETTINGS › SPYSERVER cuts the band
        clo, chi = max(lo, int(fmin)), min(hi, int(fmax)) if fmax else hi
        if clo <= chi:                             # (the VFO itself tuned outside: the band as it is)
            lo, hi = clo, chi
        iq = int(min(max(self.iq_hz if self.iq_hz is not None else center, lo), hi))
        fft = int(min(max(self.fft_hz if self.fft_hz is not None else center, lo), hi))
        return struct.pack("<9I", int(self.can_control), gain_idx, int(center), iq, fft, lo, hi, lo, hi)

    @staticmethod
    def half(fs):
        """How far from the dongle centre the client's centre may go: the whole dongle band, as the SpyServer allows
        (at a high rate far from the centre a part of the client's band is outside, there it gets noise / the mirror)."""
        return fs / 2

    # ----- samples -----

    def offer(self, item):
        try:
            self.q.put_nowait(item)
        except queue.Full:
            t = self.sending
            if t is not None and time.monotonic() - t > STALL_S:
                self.close()                 # the reader thread ends too and frees the place
                return
            self.dropped += 1
            try:
                self.q.get_nowait()
                self.q.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass

    def _send_loop(self):
        try:
            while self.alive:
                item = self.q.get()
                if item is None or not self.alive:
                    break
                kind, data, fs, center, gain_idx = item
                if self.sync_due:
                    self.sync_due = False
                    self.message(MSG_CLIENT_SYNC, STREAM_STATUS, self.sync_body(fs, center, gain_idx))
                if kind == "iq" and self.wants(STREAM_IQ):
                    self._send_iq(data, fs, center)
                elif kind == "fft" and self.wants(STREAM_FFT):
                    self._send_fft(data, fs, center)
                self._measure()
                self.tune_check(fs, center)
        except OSError:
            pass
        finally:
            self.close()

    def _measure(self):
        t, b, c = self._win
        now = time.monotonic()
        if now - t >= 1.0:
            cpu = time.thread_time()
            self.mbps = (self.sent - b) * 8 / (now - t) / 1e6
            self.cpu = (cpu - c) / (now - t) * 100
            self._win = (now, self.sent, cpu)

    def _send_iq(self, raw, fs, center):
        half = self.half(fs)
        off = 0.0 if self.iq_hz is None else min(max(self.iq_hz - center, -half), half)
        div = self.compact
        if not div and self.decim == 0 and abs(off) < 0.5 and raw.dtype == np.uint8 and self.fmt == FORMAT_UINT8:
            payload = memoryview(raw)                       # RTL-SDR bytes as they are: no DSP
        else:
            if raw.dtype == np.uint8:
                x = raw.astype(np.float32).view(np.complex64)
                x -= np.complex64(127.5 + 127.5j)
                x *= np.float32(1 / 127.5)
            else:
                x = raw.astype(np.complex64, copy=True)
            if abs(off) >= 0.5:
                x = self._mix(x, off, fs)
            if div:
                if self._iq_pack is None or self._iq_pack.div != div:
                    self._iq_pack = compact.IqPacker(div)
                for body in self._iq_pack(x, center + off):
                    self.message(compact.MSG_COMPACT_IQ, STREAM_IQ, body)
                return
            if self.decim:
                x = self._decimate(x, fs)
            if not len(x):
                return
            payload = memoryview(_encode(x, self.fmt))
        step = CHUNK - CHUNK % (2 * FMT_BYTES[self.fmt])
        mtype = FMT_MSG[self.fmt]
        for i in range(0, len(payload), step):
            self.message(mtype, STREAM_IQ, payload[i:i + step])

    def _send_fft(self, spec, fs, center):
        """One frame of the shared spectrum (dBFS, FFT_SIZE bins over the dongle band) cut to the client's centre and
        zoom (FFT_PART fs / 2^fft_decim), squeezed to its pixels (the strongest bin of each pixel, so a carrier is not lost)
        and scaled to 8 bit as SDR# does (0 = offset - range, 255 = offset)."""
        n = len(spec)
        span_bins = n * FFT_PART / (1 << self.fft_decim)      # MaximumBandwidth / 2^n, as the original (spyserver.py FFT_PIXELS)
        fc = self.fft_hz if self.fft_hz is not None else center
        start = n / 2 + (fc - center) / fs * n - span_bins / 2          # in bins of spec (may be outside)
        p = self.fft_pixels
        if span_bins >= p:
            edges = np.rint(start + np.arange(p + 1) * (span_bins / p)).astype(np.int64)
            a, b = np.clip(edges[:-1], 0, n), np.clip(edges[1:], 0, n)
            b = np.maximum(b, a + 1)
            ok = (edges[1:] > 0) & (edges[:-1] < n)
            out = np.full(p, -500.0, np.float32)
            idx = np.clip(a, 0, n - 1)
            red = np.maximum.reduceat(spec, idx[ok]) if ok.any() else None
            if red is not None:
                # reduceat gives max from each start to the next start; the last one runs to the end of spec
                last = np.flatnonzero(ok)[-1]
                red[-1] = spec[idx[last]:b[last]].max()
                out[ok] = red
        else:
            pos = start + (np.arange(p) + 0.5) * (span_bins / p) - 0.5
            out = np.interp(pos, np.arange(n), spec, left=-500.0, right=-500.0).astype(np.float32)
        lo = self.db_offset - self.db_range
        line = np.clip((out - lo) * (255.0 / self.db_range), 0, 255).astype(np.uint8)
        if self.compact:
            self._fft_pack = self._fft_pack or compact.FftPacker()
            self.message(compact.MSG_COMPACT_FFT, STREAM_FFT, self._fft_pack(line))
        else:
            self.message(MSG_UINT8_FFT, STREAM_FFT, line.tobytes())
        self.fft_frames += 1

    def _mix(self, x, off, fs):
        """Shift by -off Hz: a table made once per offset, its phase carried from block to block."""
        n = len(x)
        key = (off, fs, n)
        if key != self._nco_key:
            self._nco_key = key
            w = -2 * np.pi * off / fs
            self._table = np.exp(1j * w * np.arange(n)).astype(np.complex64)
            self._step = np.complex64(np.exp(1j * w * n))
        x *= self._table
        x *= self._ph
        self._ph = self._ph * self._step
        self._ph /= abs(self._ph)
        return x

    def _decimate(self, x, fs):
        """By 2^decim with a polyphase FIR (scipy upfirdn): only the kept outputs are computed."""
        from scipy.signal import firwin, upfirdn
        d = 1 << self.decim
        key = (self.decim, fs)
        if key != self._fir_key:
            self._fir_key = key
            self._h = firwin(TAPS_PER_PHASE * d + 1, 0.9 / d).astype(np.float32)
            self._hist = np.zeros(TAPS_PER_PHASE * d, np.complex64)
        span = len(self._h) - 1                              # = TAPS_PER_PHASE · d: whole output steps
        buf = np.concatenate((self._hist, x))
        usable = (len(buf) - span) // d * d
        if usable <= 0:
            self._hist = buf
            return x[:0]
        y = upfirdn(self._h, buf[:span + usable], 1, d)[TAPS_PER_PHASE:TAPS_PER_PHASE + usable // d]
        self._hist = buf[usable:]
        return y.astype(np.complex64, copy=False)

    def info(self, fs):
        rate = self.rate(fs) if fs else 0
        return {"addr": self.addr, "name": self.name or "?", "member": self.member and self.member["uid"], "relay": bool(self.max_bw), "since": round(self.since), "rate": rate,
                "iq_hz": self.iq_hz, "format": "compact" if self.compact else FMT_NAME.get(self.fmt, "?"), "control": self.can_control,
                "streaming": self.streaming, "mbps": round(self.mbps, 2), "cpu": round(self.cpu, 1),
                "dropped": self.dropped, "iq": self.wants(STREAM_IQ), "fft": self.wants(STREAM_FFT),
                "fft_pixels": self.fft_pixels, "fft_span": fs * FFT_PART / (1 << self.fft_decim) if fs else 0}


def from_lan(addr):
    """An address of the local network ("ip" or "ip:port"); loopback is not one: the relay tunnel arrives there."""
    try:
        ip = ipaddress.ip_address(str(addr).rsplit(":", 1)[0] if str(addr).count(":") == 1 else str(addr))
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback and not ip.is_unspecified


class SpyShare:
    """The SpyServer of one VFO. publish() is called by the receiver loop with every raw block of the dongle."""

    def __init__(self, receiver, cfg, default_port, on_change, owner=None, guard=None, foreign=""):
        self.guard = guard           # () -> why the VFO must not be tuned by a client now ("FT-897", "ADS-B" …), "" = it may
        self.held = ""               # its last answer
        self.held_at = 0.0
        self.rx = receiver
        self.cfg = cfg
        self.default_port = default_port
        self.on_change = on_change   # the centre or the gain was changed by a client: save the settings, tell the page
        self.owner = owner           # chained VFO: the name of the VFO whose dongle it uses (nothing to share here)
        self.foreign = foreign       # the VFO listens to a VFO of somebody else ("Dano · VFO A"): not shared any further
        self.lan_first = False       # a shared dongle of a Pi (rpi/spyshare_pi.py): without a ticket only from the LAN, and the
                                     # LAN client (the owner's RADIMCOM) comes before the members
        self.tickets = {}            # ticket -> {"uid", "nick", "max_bw", "exp" (monotonic)}
        self.banned = {}             # userid -> (monotonic time, why) no ticket until then
        self.noise_min, self.noise_n = 0, 0      # log lines about strangers in this minute
        self.lock = threading.Lock()
        self.clients = []
        self.sock = None
        self.error = None
        self.fs = None
        self.last = None             # (centre, gain index) last told to the clients
        self.wake = threading.Event()   # the announcer sends at once (settings changed)
        self.dir_ok = None           # time of the last accepted post to the directory
        self.dir_error = None
        self.unreg_since = None      # monotonic time our entry was first seen listed but not registered
        self.relist_at = -RELIST_EVERY_S   # the last time we left the list to be checked again
        self.relist_until = 0.0      # no posts until then (the entry expires in the directory)
        self.relist_wait = False     # left the list: log the result of the new check
        self.fft_q = queue.Queue(maxsize=2)    # raw blocks for the shared FFT (only while a client wants the FFT)
        self.fft_cpu = 0.0           # % of one core of the shared FFT thread
        from daylog import DayLog
        self.log = DayLog("spyserver", receiver.cfg.get("vfo") or "")   # connections and tuned frequencies, always
        s = self.settings()
        if self.active():
            self._listen(s["port"])
        threading.Thread(target=self._announce_loop, name="spy-dir", daemon=True).start()
        threading.Thread(target=self._fft_loop, name="spy-fft", daemon=True).start()

    # ----- settings -----

    def settings(self):
        s = self.cfg.get("spyshare") or {}
        try:
            mc = max(1, min(MAX_CLIENTS, int(s.get("max_clients") or DEFAULT_MAX_CLIENTS)))
        except (TypeError, ValueError):
            mc = DEFAULT_MAX_CLIENTS
        try:
            bw = max(0, int(s.get("max_bw") or 0))
        except (TypeError, ValueError):
            bw = 0
        try:
            limit = max(0, min(1440, int(s.get("cm_limit", DEFAULT_LIMIT))))
        except (TypeError, ValueError):
            limit = DEFAULT_LIMIT
        try:
            fmin, fmax = max(0.0, float(s.get("fmin_mhz") or 0)), max(0.0, float(s.get("fmax_mhz") or 0))
        except (TypeError, ValueError):
            fmin = fmax = 0.0
        return {"on": bool(s.get("on")), "community": bool(s.get("community")), "cm_limit": limit,   # minutes, 0 = none
                "port": int(s.get("port") or self.default_port), "control": bool(s.get("control")),
                "list": s.get("list", True) is not False, "max_clients": mc, "max_bw": bw,
                "fmin_mhz": fmin, "fmax_mhz": fmax,        # frequency coverage offered (0 = the dongle's limit)
                "follow": s.get("follow", True) is not False,
                "gain": bool(s.get("gain")),          # the controlling client may set the gain (off: AGC+ / the VFO's gain stays)
                "antenna": str(s.get("antenna") or ""), "description": str(s.get("description") or "")}

    def stranger(self, addr):
        """May a client at this address do nothing without a ticket?"""
        return not self.settings()["on"] or (self.lan_first and not from_lan(addr))

    def active(self):
        """Does the port listen (for everybody or only for the members)?"""
        s = self.settings()
        return (s["on"] or s["community"]) and not self.owner and not self.foreign

    def set(self, changes):
        """Changes of {"on", "port", "control", "list", "max_clients", "max_bw", "antenna", "description"}."""
        if self.owner:
            raise ValueError(f"this VFO uses the dongle of VFO {self.owner}: share VFO {self.owner} instead")
        if self.foreign:
            raise ValueError(f"this VFO listens to {self.foreign}: it cannot be shared any further")
        old = self.settings()
        new = dict(old, **{k: v for k, v in changes.items() if k in old})
        new["port"] = int(new["port"])
        if not 1 <= new["port"] <= 65535:
            raise ValueError("port 1–65535")
        new["max_clients"] = int(new["max_clients"])
        if not 1 <= new["max_clients"] <= MAX_CLIENTS:
            raise ValueError(f"clients 1–{MAX_CLIENTS}")
        new["max_bw"] = int(float(new["max_bw"] or 0))
        if new["max_bw"] and not MIN_OUT_RATE <= new["max_bw"] <= 100_000_000:
            raise ValueError(f"max. bandwidth: empty (the whole band) or at least {MIN_OUT_RATE // 1000} kHz")
        new["cm_limit"] = int(float(new["cm_limit"] or 0))
        if not 0 <= new["cm_limit"] <= 1440:
            raise ValueError("time limit 0 (none) to 1440 minutes")
        for k in ("on", "community", "control", "list", "follow", "gain"):
            new[k] = bool(new[k])
        new["fmin_mhz"], new["fmax_mhz"] = (round(max(0.0, float(new[k] or 0)), 6) for k in ("fmin_mhz", "fmax_mhz"))
        dmin, dmax = self.device_range()
        if new["fmax_mhz"] and new["fmax_mhz"] * 1e6 <= max(dmin, new["fmin_mhz"] * 1e6):
            raise ValueError("frequency coverage: the upper limit must be above the lower one")
        if new["fmin_mhz"] and dmax and new["fmin_mhz"] * 1e6 >= dmax:
            raise ValueError(f"frequency coverage: the dongle tunes up to {dmax / 1e6:g} MHz")
        new["antenna"], new["description"] = str(new["antenna"]).strip()[:60], str(new["description"]).strip()[:120]
        self.cfg["spyshare"] = new
        active = new["on"] or new["community"]
        if (old["port"] != new["port"] or not active or old["max_bw"] != new["max_bw"]
                or (old["fmin_mhz"], old["fmax_mhz"]) != (new["fmin_mhz"], new["fmax_mhz"]) or old["gain"] != new["gain"]):
            self._stop()                       # a new bandwidth / coverage = new device info: the clients connect again
        if active and self.sock is None:
            self._listen(new["port"])
        if not new["community"]:
            self.tickets.clear()
        with self.lock:                        # one of the two switched off: those clients go
            gone = [c for c in self.clients if not new["community" if c.member else "on"]]
        for c in gone:
            c.close()
        self._assign_control()
        self.wake.set()

    def device_range(self):
        """(min, max) Hz the dongle tunes (the converter LO taken off); (0, 0) when not known."""
        try:
            lo = float(self.rx.lo)
            return max(0.0, self.rx.tuner_min - lo), max(0.0, self.rx.tuner_max - lo)
        except Exception:  # noqa: BLE001
            return 0.0, 0.0

    def freq_range(self):
        """(min, max) Hz offered to the clients and the directory: the dongle's range cut by fmin_mhz / fmax_mhz."""
        s = self.settings()
        dmin, dmax = self.device_range()
        fmin = max(dmin, s["fmin_mhz"] * 1e6)
        fmax = min(dmax, s["fmax_mhz"] * 1e6) if dmax and s["fmax_mhz"] else (s["fmax_mhz"] * 1e6 or dmax)
        return (fmin, fmax) if fmax > fmin else (dmin, dmax)

    def clamp_hz(self, hz):
        """A frequency a client asked for, kept inside the coverage offered."""
        fmin, fmax = self.freq_range()
        return float(min(max(float(hz), fmin), fmax)) if fmax else float(hz)

    # ----- Airspy directory -----

    def _antenna_name(self):
        try:
            import antennas
            a = antennas.get(self.rx.cfg.get("antenna"))
            return a.get("name", "") if a else ""
        except Exception:  # noqa: BLE001
            return ""

    def directory_fields(self):
        """The status as the official SpyServer sends it (the empty fields filled from the station)."""
        s, st, df = self.settings(), station_load(), station_defaults()
        rx, fs = self.rx, self._fs()
        drv = rx.cfg.get("driver", "rtl")
        fmin, fmax = self.freq_range()
        with self.lock:
            n = sum(1 for c in self.clients if c.hello)
        vfo = rx.cfg.get("vfo") or ""
        return [
            ("ServerVersion", "2.0.1700"),      # the protocol version implemented here
            ("OperatingSystem", f"RADIMCOM on {platform.system()} {platform.release()}"),
            ("MaxClients", s["max_clients"]), ("CurrentClientCount", n), ("CurrentClients", ""),
            ("MaxSessionDuration", 0), ("StreamingPort", s["port"]),
            ("OwnerName", st["owner"] or df["owner"] or "anonymous"), ("OwnerEmail", st["email"]),
            ("AntennaType", s["antenna"] or self._antenna_name()),
            ("AntennaLocation", st["location"] or df["location"]),
            ("GeneralDescription", s["description"] or f"RADIMCOM{' VFO ' + vfo if vfo else ''}"),
            ("DeviceType", "RTL-SDR" if drv in DEV_TYPE else "AirspyOne"),
            ("DeviceSerial", f"{zlib.crc32(str(vfo).encode()) & 0xFFFFFFFF:08X}"),
            ("DeviceResolution", 8 if drv in DEV_TYPE else 12),
            ("FullControlAllowed", "Yes" if s["control"] else "No"),
            ("CurrentCenterFrequency", int(rx.cfg.get("center_hz") or 0)),
            ("MinimumFrequency", int(fmin)), ("MaximumFrequency", int(fmax)),
            ("MaximumDisplayedBandwidth", int(fs / (1 << self.min_decim()))), ("DisplayFPS", FFT_FPS),
            ("MaximumStreamedBandwidth", int(fs / (1 << self.min_decim()))),
            ("MaximumIQSampleRate", int(fs / (1 << self.min_decim()))),
        ]

    # ----- the shared FFT (the spectrum display of the clients) -----

    def _fft_loop(self):
        """FFT_FPS frames a second of the whole dongle band (FFT_SIZE bins, dBFS: a full-scale sine = 0 dB), computed
        once for all clients that want the FFT; each client cuts its own part (_Client._send_fft)."""
        from scipy import fft as sfft
        win = np.hanning(FFT_SIZE).astype(np.float32)
        norm = np.float32(1.0 / float(win.sum()) ** 2)
        need = FFT_SIZE * (FFT_AVG + 1) // 2               # FFT_AVG windows with 50 % overlap
        while True:
            raw, fs, center, gidx = self.fft_q.get()
            t0, c0 = time.monotonic(), time.thread_time()
            u8 = raw.dtype == np.uint8
            n = len(raw) // 2 if u8 else len(raw)
            if n < need:
                continue
            frames = max(1, int(round(n / fs * FFT_FPS)))
            step = n / frames
            for f in range(frames):
                end = max(need, int((f + 1) * step))
                if u8:                                     # only the samples of this frame are converted
                    seg = raw[2 * (end - need):2 * end].astype(np.float32).view(np.complex64)
                    seg -= np.complex64(127.5 + 127.5j)
                    seg *= np.float32(1 / 127.5)
                else:
                    seg = raw[end - need:end]
                segs = np.stack([seg[i * FFT_SIZE // 2:i * FFT_SIZE // 2 + FFT_SIZE] for i in range(FFT_AVG)]) * win
                spec = sfft.fft(segs, axis=1, overwrite_x=True, workers=1)     # complex64
                p = (spec.real ** 2 + spec.imag ** 2).mean(axis=0) * norm
                db = np.fft.fftshift(10 * np.log10(p + np.float32(1e-20))).astype(np.float32)
                item = ("fft", db, float(fs), float(center), gidx)
                with self.lock:
                    cl = [c for c in self.clients if c.wants(STREAM_FFT)]
                for c in cl:
                    c.offer(item)
                # frames of one block spread over its time (a steady display), not sent in a burst
                wait = t0 + (f + 1) * (n / fs) / frames - time.monotonic()
                if wait > 0 and f < frames - 1:
                    time.sleep(wait)
            dt = time.monotonic() - t0
            if dt > 0:
                self.fft_cpu = 0.8 * self.fft_cpu + 0.2 * (time.thread_time() - c0) / max(dt, n / fs) * 100

    def _announce(self):
        body = "".join(f"{k}={str(v).replace(chr(13), ' ').replace(chr(10), ' ')}\r\n"
                       for k, v in self.directory_fields()).encode("utf-8")
        c = http.client.HTTPConnection(DIRECTORY_HOST, DIRECTORY_PORT, timeout=HTTP_TIMEOUT_S)
        try:
            c.request("POST", "/register", body, {"User-Agent": "SpyServer/2.0 (RADIMCOM)",
                                                   "Content-Type": "application/x-sdr-server-status"})
            r = c.getresponse()
            r.read()
            if r.status >= 300:
                raise RuntimeError(f"the directory answered HTTP {r.status} {r.reason}")
        finally:
            c.close()

    def _announce_loop(self):
        """While the server listens and "list" is ticked: the status every ANNOUNCE_S (at once after a change)."""
        next_check = time.monotonic() + RELIST_CHECK_S
        while True:
            s = self.settings()
            now = time.monotonic()
            if self.sock is not None and s["on"] and s["list"] and not self.owner and now >= self.relist_until:
                if self.relist_until:
                    self.relist_until = 0.0
                    self.log_line("DIRECTORY listed again: the directory checks the port now")
                try:
                    self._announce()
                    self.dir_ok, self.dir_error = time.time(), None
                except Exception as e:  # noqa: BLE001 - shown in SETTINGS › SPYSERVER, tried again
                    self.dir_error = str(e) or e.__class__.__name__
                if now >= next_check:
                    next_check = now + RELIST_CHECK_S
                    try:
                        self._check_registered(now, s["port"])
                    except Exception:  # noqa: BLE001 - the directory page is only a hint, tried again later
                        pass
            elif not s["list"] or not s["on"]:
                self.unreg_since, self.relist_until = None, 0.0
            self.wake.wait(max(1.0, min(ANNOUNCE_S, self.relist_until - now)) if self.relist_until else ANNOUNCE_S)
            self.wake.clear()

    def _check_registered(self, now, port):
        """Listed but not registered (Unavailable on the map) for RELIST_CHECK_S: leave the list for RELIST_PAUSE_S,
        the directory checks the port again when the entry is new (once an hour at most)."""
        e = next((d for d in net_status()["dir"] if d.get("streamingPort") == port), None)
        if e is None or not e.get("online"):
            self.unreg_since = None
            return
        if e.get("registered"):
            if self.relist_wait or self.unreg_since is not None:
                self.relist_wait = False
                self.log_line("DIRECTORY registered: Available on the map")
            self.unreg_since = None
            return
        if self.unreg_since is None:
            self.unreg_since = now
        elif now - self.unreg_since >= RELIST_CHECK_S and now - self.relist_at >= RELIST_EVERY_S:
            self.unreg_since, self.relist_at, self.relist_wait = None, now, True
            self.relist_until = now + RELIST_PAUSE_S
            self.log_line(f"DIRECTORY listed but not registered (Unavailable on the map): out of the list for "
                          f"{RELIST_PAUSE_S} s, the directory checks a new entry")
        elif self.relist_wait and now - self.relist_at >= RELIST_PAUSE_S + RELIST_CHECK_S:
            self.relist_wait = False
            self.log_line("DIRECTORY still not registered after listing again: the directory did not reach the port "
                          "or did not accept the answer")

    # ----- server -----

    def _listen(self, port):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if hasattr(socket, "SO_EXCLUSIVEADDRUSE")
                         else socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", port))
            s.listen(4)
        except OSError as e:
            if e.errno in (98, 10048) or getattr(e, "winerror", None) == 10048:      # EADDRINUSE / WSAEADDRINUSE
                who = _port_owner(port)
                self.error = "port in use"
                self.error_tip = (f"TCP port {port} is already used by {who or 'another program'}: close it, or give "
                                  f"this VFO another Port and SAVE" +
                                  (" (the Android emulator takes 5554–5585 for its console / adb: start it with "
                                   "-port 5590 or above)" if who and "qemu" in who.lower() else ""))
            else:
                self.error = f"port {port}: {e.strerror or e}"
                self.error_tip = self.error
            return
        self.error = None
        self.sock = s
        threading.Thread(target=self._accept, args=(s,), name="spy-accept", daemon=True).start()

    def _stop(self):
        s, self.sock = self.sock, None
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
        with self.lock:
            cl, self.clients = self.clients, []
        for c in cl:
            c.close()

    def _accept(self, s):
        while self.sock is s:
            try:
                conn, addr = s.accept()
            except OSError:
                if self.sock is not s:
                    return
                time.sleep(0.1)     # Windows: the peer was gone before accept (a port scanner); the server goes on
                continue
            s_, dirip = self.settings(), _directory_ip()
            with self.lock:     # the connection the Airspy directory holds is not a listener: not counted
                others = [c for c in self.clients if c.addr.split(":")[0] != dirip]
            # with members the place is decided at HELLO (admit); until then only a few connections wait
            full = addr[0] != dirip and (sum(not c.hello for c in others) >= PENDING if s_["community"] else len(others) >= s_["max_clients"])
            if full:
                conn.close()
                self.noise(f"REJECTED {addr[0]}:{addr[1]} (max. {s_['max_clients']} clients)")
                continue
            conn.settimeout(HELLO_S if self.stranger(addr[0]) else OPEN_HELLO_S)
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SNDBUF)
                # a client that vanished (its PC off, its line down) while nothing is sent to it: found in ~2 minutes
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                for name, v in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 15), ("TCP_KEEPCNT", 4)):
                    if hasattr(socket, name):
                        conn.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), v)
            except OSError:
                pass
            c = _Client(self, conn, addr)
            with self.lock:
                self.clients.append(c)
            if addr[0] == _directory_ip():
                self.log_line(f"ACCEPT {c.addr} (the Airspy directory)")
            c.start()

    def gone(self, c):
        c.close()
        with self.lock:
            was = c in self.clients
            if was:
                self.clients.remove(c)
        if not c.hello and not getattr(c, "_bye", False) and c.addr.split(":")[0] == _directory_ip():
            c._bye = True
            self.log_line(f"CLOSED {c.addr} without HELLO after {time.time() - c.since:.0f} s (the Airspy directory)")
        if c.hello and not getattr(c, "_bye", False):
            c._bye = True
            c.tune_check(self._fs(), float(self.rx.cfg.get("center_hz") or 0), final=True)
            mins = (time.time() - c.since) / 60
            self.log_line(f"DISCONNECT {c.addr} after {mins:.1f} min, {c.sent / 1e6:.1f} MB sent"
                          f"{', ' + str(c.dropped) + ' blocks lost (slow link)' if c.dropped else ''}")
        t = self.tickets.get(c.ticket)
        if t is not None:
            t["exp"] = time.monotonic() + TICKET_S      # a lost connection may come back with it
        if c.can_control:
            self._assign_control()
        ld = self.leader()
        if ld is not None and ld is not c:
            self.client_tuned(ld)              # the next client leads: the VFO goes to its frequency

    # ----- the members of the community (the launcher asks for them: community_vfo.py) -----

    def admit(self, c, name):
        """HELLO of a new client: who it is, and whether it may stay."""
        s, m, now = self.settings(), TICKET_RE.fullmatch(name), time.monotonic()
        t = self.tickets.get(m[2]) if m and s["community"] else None
        c.name = m[1] if m else name[:40]
        if t is not None and t["exp"] > now:
            c.member, c.ticket, c.max_bw = {"uid": t["uid"], "nick": t["nick"]}, m[2], t["max_bw"]
            with self.lock:                          # one connection per member: the new one takes the place of the old one
                old = [x for x in self.clients if x is not c and x.member and x.member["uid"] == t["uid"]]
                self.clients = [x for x in self.clients if x not in old]
            for x in old:
                x.close()
        elif self.stranger(c.addr):
            self.noise(f"REJECTED {c.addr} ({'the code is not valid any more' if m else 'no code'}: only members of the community)")
            return False
        if s["community"] and self._count(c) >= s["max_clients"]:
            if self.lan_first and not c.member:                # the owner comes in: the newest member makes room
                with self.lock:
                    last = [x for x in self.clients if x is not c and x.member]
                if last:
                    self.kick(uid=last[-1].member["uid"], seconds=LIMIT_S, why="full")
                    return True
            self.noise(f"REJECTED {c.addr} (max. {s['max_clients']} clients)")
            return False
        return True

    def _count(self, but=None):
        with self.lock:
            return sum(1 for x in self.clients if x.hello and x.alive and x is not but)

    def ticket(self, uid, nick, max_bw=0):
        """A member asks to listen: {"ok": True, "port", "ticket"} or {"ok": False, "why"}; max_bw = over the relay."""
        s, now = self.settings(), time.monotonic()
        if not (s["community"] and self.active() and self.sock is not None):
            return {"ok": False, "why": "off"}
        until, why = self.banned.get(uid, (0, ""))
        if until > now:
            return {"ok": False, "why": why}
        with self.lock:
            here = any(x.member and x.member["uid"] == uid for x in self.clients)
        if not here and self._count() >= s["max_clients"] and not self._over_limit():
            return {"ok": False, "why": "full"}
        mine = [k for k, t in self.tickets.items() if t["uid"] == uid]
        self.tickets = {k: t for k, t in self.tickets.items() if t["exp"] > now and k not in mine[:-2]}
        k = secrets.token_hex(16)
        self.tickets[k] = {"uid": uid, "nick": nick, "max_bw": max_bw, "exp": now + TICKET_S}
        return {"ok": True, "port": s["port"], "ticket": k}

    def _over_limit(self):
        """Somebody waits, or the user tunes: the member connected the longest, over the time limit, makes room."""
        limit = self.settings()["cm_limit"]
        with self.lock:
            old = [x for x in self.clients if x.member and limit and time.time() - x.since > limit * 60]
        if old:
            self.kick(uid=old[0].member["uid"], seconds=LIMIT_S, why="limit")
        return bool(old)

    def owner_tuned(self):
        """The user tuned this VFO (/api/set)."""
        if self.clients:
            self._over_limit()

    def kick(self, uid="", addr="", seconds=KICK_S, why="kicked"):
        """Disconnects a member (by userid) or another client (by its address); a member gets no new ticket for a time."""
        with self.lock:
            gone = [c for c in self.clients if (uid and c.member and c.member["uid"] == uid) or (addr and c.addr == addr)]
        for u in {uid} | {c.member["uid"] for c in gone if c.member} - {""}:
            if u:
                self.banned = {k: v for k, v in self.banned.items() if v[0] > time.monotonic()}
                self.banned[u] = (time.monotonic() + seconds, why)
                self.tickets = {k: t for k, t in self.tickets.items() if t["uid"] != u}
        for c in gone:
            self.log_line(f"CLOSED {c.addr} {'(time limit)' if why == 'limit' else 'by the user'}")
            self.gone(c)
        return len(gone)

    def member_state(self):
        """For the other members (state of the station, community.py): None = not shared with them."""
        s = self.settings()
        if not (s["community"] and self.active() and self.sock is not None):
            return None
        if time.monotonic() - self.held_at > 5:
            self.check_hold()
        with self.lock:
            cl = [c for c in self.clients if c.hello]
        return {"max": s["max_clients"], "n": len(cl), "range_hz": [round(x) for x in self.freq_range()], "port": s["port"],
                "ctl": not self.held and not any(c.member and c.can_control for c in cl)}

    def check_hold(self):
        """Asks the guard; a new answer takes the control from the client or gives it back. Returns why the VFO is held."""
        if self.guard is None:
            return ""
        self.held_at = time.monotonic()
        try:
            why = self.guard() or ""
        except Exception:  # noqa: BLE001 - not known = not allowed: it may be the radio that would be retuned
            why = "not known"
        if why != self.held:
            self.held = why
            if self.clients:
                self.log_line(f"HOLD {why}: the clients tune only inside the band" if why else "HOLD ended")
            self._assign_control()
        return why

    def _assign_control(self):
        """The oldest member, else (when control is allowed) the oldest client that said hello controls the dongle; nobody while
        the VFO is held."""
        control = self.settings()["control"]
        with self.lock:
            cl = [c for c in self.clients if c.hello]
        members, others = [c for c in cl if c.member], [c for c in cl if not c.member]
        if self.lan_first:                                      # the owner over the LAN, else a member
            may = [] if self.held else (others if control else []) or members
        else:
            may = [] if self.held else members or (cl if control else [])
        first = may[0] if may else None
        for c in cl:
            if c.can_control != (c is first):
                c.can_control = c is first
                c.sync_due = True

    # ----- device -----

    def _fs(self):
        return float(self.fs or self.rx.cfg.get("sample_rate") or 2400000)

    def _gains(self):
        """The gain steps offered to the clients: none while "gain" is off (the device then has one fixed step)."""
        return list(getattr(self.rx, "gains", None) or []) if self.settings()["gain"] else []

    def _gain_idx(self):
        g, gains = self.rx.cfg.get("gain", "auto"), self._gains()
        if not gains:
            return 0
        try:
            g = float(g)
        except (TypeError, ValueError):
            return len(gains) // 2
        return int(np.argmin([abs(x - g) for x in gains]))

    def decim_stages(self):
        fs, d = self._fs(), 0
        while fs / (1 << (d + 1)) >= MIN_OUT_RATE:
            d += 1
        return d

    def min_decim(self, limit=0):
        """The least decimation a client may ask: its rate (= bandwidth) not over max_bw of this VFO and the limit of the client
        (0 = the whole band)."""
        bw, fs, d = self.settings()["max_bw"], self._fs(), 0
        bw = min(bw or limit, limit or bw)
        if bw:
            while fs / (1 << d) > bw * 1.001 and d < self.decim_stages():
                d += 1
        return d

    def hello(self, c):
        """Device info and the first sync, then the control is given out."""
        rx, fs = self.rx, self._fs()
        center = float(rx.cfg.get("center_hz") or 0)
        fmin, fmax = self.freq_range()       # the client's tuning limits (SETTINGS › SPYSERVER MHz range)
        fmax = fmax or 4.0e9
        gains = self._gains()                 # none while "gain" is off: SDR#'s gain slider has nothing to set
        drv = rx.cfg.get("driver", "rtl")
        serial = zlib.crc32(str(rx.cfg.get("vfo") or "").encode()) & 0xFFFFFFFF
        # Max kHz: the device the client sees has fs / 2^m and fewer stages. Another RADIMCOM keeps MinimumIQDecimation
        # (spyserver.py), so it gets the whole device with that limit: its waterfall shows the whole band, only its I/Q is
        # narrow. The FFT costs the same 2048 bytes a line at any width.
        m = self.min_decim(c.max_bw)
        c.base = 0 if c.name.startswith("RADIMCOM") else m
        vfs = fs / (1 << c.base)
        info = struct.pack("<12I", DEV_TYPE.get(drv, 1), serial, int(vfs), int(vfs * FFT_PART), self.decim_stages() - c.base,
                           max(1, len(gains)), max(0, len(gains) - 1), int(fmin), int(min(fmax, 0xFFFFFFFF)),
                           8 if drv in DEV_TYPE else 12, m - c.base, 0)
        c.decim = max(c.decim, m)
        c.fft_decim = max(c.fft_decim, c.base)
        c.message(MSG_DEVICE_INFO, STREAM_STATUS, info)
        self.check_hold()
        self._assign_control()
        c.message(MSG_CLIENT_SYNC, STREAM_STATUS, c.sync_body(fs, center, self._gain_idx()))
        c.sync_due = False

    def follow(self, c):
        """The controlling client tuned. A RADIMCOM keeps its display (the FFT centre) inside the band: the dongle goes to the
        centre of its display and the channel is shifted digitally, but never so far that the channel is farther than
        FOLLOW_EDGE of the half band from the centre (then the dongle stays as near the display as that allows). Any other
        client (SDR# ...): the dongle moves when its channel leaves FOLLOW_EDGE of the band."""
        fs = self._fs()
        center = float(self.rx.cfg.get("center_hz") or 0)
        half = c.half(fs)
        disp = c.name.startswith("RADIMCOM") and c.fft_hz is not None
        if disp:
            want = float(c.fft_hz)
            if c.iq_hz is not None:            # as near the display as the channel allows: the channel stays inside the band
                want = min(max(want, c.iq_hz - half * FOLLOW_EDGE), c.iq_hz + half * FOLLOW_EDGE)
            if abs(want - center) <= FOLLOW_STEP:
                return
        elif c.iq_hz is not None and abs(c.iq_hz - center) > half * FOLLOW_EDGE:
            want = float(c.iq_hz)              # the new centre is the channel: distance 0 afterwards (no flipping at the edge)
        else:
            return
        fmin, fmax = self.freq_range()
        if not fmin - 1 <= want <= (fmax or 4.0e9) + 1:
            return                             # outside the coverage offered: the dongle stays
        hz = max(want, fs / 2)
        ch = {"center_hz": hz}
        if abs(float(self.rx.cfg.get("tune_hz") or 0) - hz) > fs / 2:
            ch["tune_hz"] = hz                 # the VFO cannot stay on its frequency, the dongle leaves it
        self.rx.update(ch)
        self.on_change()
        self.log_line(f"CONTROL {c.addr} dongle centre {hz / 1e6:.6f} MHz")

    def set_gain(self, idx):
        gains = self._gains()                  # empty while "gain" is off: the request is ignored
        if gains:
            g = gains[max(0, min(int(idx), len(gains) - 1))]
            self.rx.update({"gain": g})
            self.on_change()
            self.log_line(f"CONTROL gain {g:g} dB")

    # ----- the VFO follows one client (its display shows what the remote listener tunes) -----

    def leader(self):
        """The one client the VFO follows: the controlling one, else the oldest that listens to I/Q."""
        with self.lock:
            cl = [c for c in self.clients if c.hello and c.alive]
        return next((c for c in cl if c.can_control), None) or next((c for c in cl if c.wants(STREAM_IQ)), None) \
            or (cl[0] if cl else None)

    def client_tuned(self, c):
        """The leader tuned: the VFO tunes there too ("follow", on by default). Without control the frequency is kept
        inside the band, so following never moves the dongle (that is the right of the controlling client only)."""
        if c.member or not self.settings()["follow"] or c.iq_hz is None or c is not self.leader() or self.check_hold():
            return
        hz = float(c.iq_hz)
        if not c.can_control:
            fs, center = self._fs(), float(self.rx.cfg.get("center_hz") or 0)
            try:
                use = float(self.rx._usable())
            except Exception:  # noqa: BLE001
                use = fs
            lim = use / 2 * 0.8                      # the receiver moves the dongle only beyond 0.9 of the half band
            hz = min(max(hz, center - lim), center + lim)
        if abs(hz - float(self.rx.cfg.get("tune_hz") or 0)) >= 1:
            self.rx.update({"tune_hz": hz})
            self.on_change()

    def brief(self):
        """For the VFO display (state of the VFO every 0.2 s): None without a client."""
        with self.lock:
            n = sum(1 for c in self.clients if c.hello)
        if not n:
            return None
        ld = self.leader()
        s = self.settings()
        return {"n": n, "max": s["max_clients"], "port": s["port"], "follow": s["follow"] and not (ld and ld.member),
                "lead": (f"{ld.member['nick']} (community)" if ld.member else f"{ld.name or '?'} · {ld.addr}") if ld else "", "hz": ld.iq_hz if ld else None, "held": self.held,
                "ctl": bool(ld and ld.can_control)}

    def log_line(self, text):
        """The SpyServer log of the station (always written): data\\logs\\spyserver\\YYYY\\MM\\DD (UTC)."""
        self.log.write(f":{self.settings()['port']} {text}")

    def noise(self, text):
        """A line about a stranger: at most NOISE_PER_MIN, the others are only counted."""
        m = int(time.monotonic() // 60)
        if m != self.noise_min:
            if self.noise_n > NOISE_PER_MIN:
                self.log_line(f"{self.noise_n - NOISE_PER_MIN} more lines about strangers left out")
            self.noise_min, self.noise_n = m, 0
        self.noise_n += 1
        if self.noise_n <= NOISE_PER_MIN:
            self.log_line(text)

    def publish(self, raw, fs, center):
        """Receiver loop: hands the block to the clients (no copy: every block is a new array)."""
        if not self.clients:
            return
        if self.fs != fs:
            if self.fs is not None:            # another sample rate: the device info the clients have is wrong
                with self.lock:
                    cl, self.clients = self.clients, []
                for c in cl:
                    c.close()
                self.fs = fs
                return
            self.fs = fs
        if time.monotonic() - self.held_at >= GUARD_S:
            self.check_hold()
        now = (float(center), self._gain_idx())
        with self.lock:
            cl = list(self.clients)
        if now != self.last:
            self.last = now
            for c in cl:
                c.sync_due = True
        item = ("iq", raw, float(fs), now[0], now[1])
        fft = False
        for c in cl:
            if c.wants(STREAM_IQ):
                c.offer(item)
            elif c.hello and c.sync_due:
                c.offer(("sync", None, float(fs), now[0], now[1]))    # FFT only: the sync still goes out
            fft = fft or c.wants(STREAM_FFT)
        if fft:
            try:
                self.fft_q.put_nowait((raw, float(fs), now[0], now[1]))
            except queue.Full:
                pass                       # the FFT thread is behind: this block is left out of the display

    def info(self):
        s = self.settings()
        if self.active():
            self.check_hold()                  # the page shows it also without a client
        with self.lock:
            cl = list(self.clients)
        fs = self._fs()
        return dict(s, listening=self.sock is not None, error=self.error, error_tip=getattr(self, "error_tip", None), chained=self.owner, foreign=self.foreign, fs=fs, ips=_own_ips(),
                    center_hz=float(self.rx.cfg.get("center_hz") or 0), stages=self.decim_stages(),
                    min_decim=self.min_decim(), fft_cpu=round(self.fft_cpu, 1) if any(c.wants(STREAM_FFT) for c in cl) else 0,
                    clients=[c.info(fs) for c in cl], antenna_vfo=self._antenna_name(),
                    held=self.held, dir_ok=self.dir_ok, dir_error=self.dir_error, dev_range=self.device_range(),
                    relist=max(0, round(self.relist_until - time.monotonic())) if self.relist_until else 0)


def register(app, share, save):
    from flask import jsonify, request

    @app.route("/api/spyshare", methods=["GET"])
    def api_spyshare():
        """SETTINGS › SPYSERVER: the SpyServer of this VFO, its clients, its posts to the directory."""
        return jsonify(share.info())

    @app.route("/api/spyshare", methods=["POST"])
    def api_spyshare_set():
        """{"on", "port", "control", "list", "max_clients", "max_bw", "antenna", "description"} for this VFO (its config)."""
        j = request.get_json(force=True) or {}
        try:
            share.set(j)
        except (ValueError, TypeError) as e:
            return jsonify(error=str(e)), 400
        save()
        return jsonify(share.info())

    @app.route("/api/spyshare/ticket", methods=["POST"])
    def api_spyshare_ticket():
        """The launcher (community_vfo.py) asks for a member: {"uid", "nick"} -> SpyShare.ticket."""
        if request.remote_addr not in ("127.0.0.1", "::1") or request.headers.get("Origin"):
            return jsonify(error="only from this PC"), 403
        j = request.get_json(force=True) or {}
        return jsonify(share.ticket(str(j["uid"]), str(j["nick"]), max(0, int(j.get("max_bw") or 0))))

    @app.route("/api/spyshare/kick", methods=["POST"])
    def api_spyshare_kick():
        """DISCONNECT: {"addr"} or {"uid"}."""
        j = request.get_json(force=True) or {}
        n = share.kick(uid=str(j.get("uid") or ""), addr=str(j.get("addr") or ""))
        return jsonify(dict(share.info(), kicked=n))

    @app.route("/api/spyshare/net", methods=["GET"])
    def api_spyshare_net():
        """Public and LAN address, the entries of the directory at our public address, the station data.
        The page asks one VFO only (the work is the same for all)."""
        try:
            max_age = float(request.args.get("max_age", NET_CACHE_S))
        except ValueError:
            max_age = NET_CACHE_S
        return jsonify(dict(net_status(max_age), station=station_load(), defaults=station_defaults()))

    @app.route("/api/spyshare/station", methods=["POST"])
    def api_spyshare_station():
        """{"owner", "email", "location", "router"} for the whole station (data\\spyshare.json)."""
        try:
            s = station_save(request.get_json(force=True) or {})
        except (ValueError, TypeError, OSError) as e:
            return jsonify(error=str(e)), 400
        share.wake.set()
        return jsonify(station=s, defaults=station_defaults())
