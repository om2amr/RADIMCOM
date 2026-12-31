#!/usr/bin/env python3
"""rtltcp-manager: one rtl_tcp (or spyserver) per RTL-SDR dongle, found by its USB serial, on a fixed TCP port.

Runs as the systemd service rtltcp-manager. Every few seconds it looks at the USB bus (sysfs, no libusb),
starts rtl_tcp for each new dongle and restarts one that died. A dongle keeps its port across reboots and
replugs: the serial -> port map is saved in /etc/rtltcp/ports.conf (edit it by hand to choose ports).

    dongle SDR1_060 --> rtl_tcp -d SDR1_060 -p 1234
    dongle SDR2_101 --> rtl_tcp -d SDR2_101 -p 1235

A dongle can be served by Airspy's SPY Server instead (the protocol of SDR#: more clients at once, decimation in
the server). spyserver is free but closed source, so it is not shipped: install_rtltcp.sh downloads it from
airspy.com into /opt/spyserver when asked (SPYSERVER=1). /etc/rtltcp/servers.conf says which dongles use it;
its port is the rtl_tcp port + SPY_PORT_OFFSET (1234 -> 5555, 1235 -> 5556), its config is written to
/etc/rtltcp/spyserver/<serial>.config from /etc/rtltcp/spyserver.template. spyserver opens an RTL dongle only by
its librtlsdr index (device_serial = index, tested with 2.0.1922), so the index of the serial is looked up when
spyserver starts and the spyservers are restarted when dongles are plugged or unplugged (the indexes shift).

A small HTTP server for RADIMCOM (port 1233):
    GET  /dongles.json   the dongles and their rtl_tcp ports
    GET  /status.json    the server: model, CPU, RAM, temperature, power, network link of the caller, clients
    POST /power          {"action": "reboot" | "poweroff"}                   (POWER=1)
    POST /restart        {"serial": "SDR1_060"}: restarts the rtl_tcp of one dongle
    POST /run            {"serial": "SDR1_060", "action": "stop" | "start"}: a stopped dongle stays free (for other
                         programs on the Pi) until started again, also after a reboot (/etc/rtltcp/stopped.conf)
    POST /update         {"code": "<new rtltcp_manager.py>"}: replaces this program and restarts it (UPDATE=1)
    POST /sys/check      {}: apt-get update + a simulated upgrade by the root helper rtltcp-sys, in the background
                         (2.0; SYSUPDATE=1, header X-Rtltcp-Key = /etc/rtltcp/syskey; see enable_sysupdate.sh)
    POST /sys/upgrade    {"stop_dongles": bool}: apt-get upgrade (2.1; same key); stop_dongles: the dongles that run
                         now are stopped for the upgrade and started again afterwards (also when it fails). No reboot.
    POST /sys/recover    {}: dpkg --configure -a + apt-get -f install after an upgrade that was cut off (2.1; same key)
    POST /server         {"serial": "SDR1_060", "server": "rtl_tcp" | "spyserver" | "adsb" | "rtl433" | "sonde" | "ais"}: switches what
                         serves a dongle; "adsb" (2.3) gives it to the ADS-B decoder, "rtl433" (1.4.1) to the ISM decoder
    POST /sys/install-adsb, /sys/remove-adsb  {}: installs / removes the ADS-B decoder with apt (2.3; same key)
    POST /sys/install-rtl433, /sys/remove-rtl433  {}: installs / removes the ISM decoder rtl_433 with apt (1.4.1; same key)
    GET  /decoder/messages?kind=rtl433&serial=SDR1_060&since=N  the messages the ISM decoder of a dongle read (1.4.1)
    GET  /decoder/messages?kind=sonde&serial=SDR1_060&since=N   the radiosonde frames a dongle decoded (1.4.7)
    GET  /decoder/messages?kind=ais&serial=SDR1_060&since=N     the AIS messages a dongle decoded (1.4.9)
    GET/POST /mqtt       (1.4.6) the MQTT broker of this server: {"on", "server", "port", "user", "password", "tls", "prefix"}; see class Mqtt
    GET/POST /community  (1.5.1) OPTIONAL community mode, OFF by default: shares ADS-B / ISM / radiosonde data and the state of this server
                         with the RADIMCOM community MQTT server (TLS, user / password); see community_pi.py (next to this program)
    POST /spyfiles       {"files": {name: content}} (1.4.5): the files of RADIMCOM's own SpyServer (UPDATE=1)
    POST /profile        {"serial": "SDR1_060", "profile": {...} | null}: the profile of a dongle (1.8+), see below
Profile of a dongle (1.8+): what RADIMCOM gives a VFO that gets this dongle as a new source, kept on the Pi in
/etc/rtltcp/profiles.json (serial -> profile, written atomically; UPDATE does not touch it) and listed in
/dongles.json as "profile" of the dongle: {"name" (up to 30 characters, 1.9), "ppm", "upconv": "off" | "auto",
"lo_offset_hz", "bandwidth_hz" (sample rate: 0 = not set, or one of SAMPLE_RATES, 1.9), "note" (up to 120 characters), "antenna": {"name", "type",
"f_min_hz", "f_max_hz", "gain_dbi"} (the fields of RADIMCOM's antennas), "boot": {"server": "" | "rtl_tcp" |
"spyserver", "enabled": null | true | false} (1.9), "start_decoders": [names] (1.9, reserved: none exist yet),
"spy" (1.4.4, SPY Server of this dongle, absent = as before): {"port": 0 = rtl_tcp port + SPY_PORT_OFFSET,
"max_clients": null = SPY_CLIENTS, "max_bw": Hz, 0 = all, "control", "list" (Airspy directory), "fmin_hz", "fmax_hz",
"antenna", "description", "center_hz" (1.4.5), "engine" (1.4.5): "airspy" (default, Airspy's spyserver) or "radimcom"
(RADIMCOM's own SpyServer: spyshare_pi.py + spyshare.py + spyserver.py next to this program, sent by RADIMCOM with
POST /spyfiles; needs python3-scipy and 4 cores; ~115 MB RAM and 40-70 % of a core per client on a Pi 3B+), "gain"
(1.4.5, radimcom only: the controlling client may set the gain)}, applied at the next start of the SPY Server,
"updated" (Unix time)}. A 1.8 profile (no name / boot / start_decoders) loads as it is.
Boot state (1.9): once per boot of the Pi (a new /proc/sys/kernel/random/boot_id, not when only the service restarts
or is updated) the "boot" of every profile is applied: "server" chooses rtl_tcp / spyserver, "enabled" false keeps the
dongle stopped, true serves it ("spyserver" on a Pi without spyserver installed: rtl_tcp, logged). Each dongle in
/dongles.json carries "spyserver_installed" (1.9). "" / null = as the keys left it (servers.conf, stopped.conf), as before 1.9. The keys
START / STOP / switch change the running state at once and are kept until the next boot; the profile wins at boot.
ADS-B decoder (2.3; 2.4: dump1090-mutability, the readsb package of Debian has no RTL-SDR input, only files / network):
a dongle can be given to dump1090-mutability (the Debian / Raspberry Pi OS package, installed by the root helper: POST
/sys/install-adsb; its own service is masked, only this manager runs it; ADSB_BIN may name a readsb built with RTL-SDR
instead). The dongle is then not served by rtl_tcp (a VFO cannot use it): the decoder opens it by its serial at 1090 MHz with the gain of the profile ("adsb": {"gain"})
and its ppm, nice 10, at most ADSB_MEM_MB of memory, and sends the aircraft on the LAN as BaseStation (SBS-1) lines on
TCP 30003 and Beast on 30005 (RADIMCOM: SETTINGS › ADS-B RECEIVERS; one ADS-B dongle per server). No web page, no map:
its aircraft.json / stats.json go to /dev/shm (RAM) and are read here for status.json ("adsb" of the dongle: messages,
rate, aircraft, signal, the last aircraft heard, the log tail; "decoders" of the server). The boot server "adsb" of a
profile starts it after a boot; a decoder that exits is started again after ADSB_RETRY_S.
ISM decoder (1.4.1): a dongle can be given to rtl_433 (the Debian / Raspberry Pi OS package "rtl-433", installed by the
root helper: POST /sys/install-rtl433). Like the ADS-B decoder it takes the whole dongle (no VFO can use it), but it needs no
network port and a Pi can run one on every dongle. It listens at one channel of the profile ("ism": preset 433.92 /
868.3 / 868.95 MHz, sample rate 250 / 1024 kS/s, gain; the ppm of the profile), nice 10, at most ISM_MEM_MB of memory.
Its JSON lines on stdout are read here: the last ISM_RING messages stay in memory, with counters per device
(model + id) and model; status.json has the numbers and the last ISM_RECENT messages ("ism" of the dongle), the
messages after a number come from GET /decoder/messages. The boot server "rtl433" of a profile starts it after a
boot; a decoder that exits is started again after ISM_RETRY_S, then twice as late for every quick exit (at most 4 times).
Radiosonde decoder (1.4.7): a dongle can be given to sonde_pi.py (next to this program, with sonde_ext.py) and the
decoders of rs1729 in /opt/rtltcp-sonde (rpi/build_sonde_pi.sh): it searches 400-406 MHz by itself and decodes RS41,
DFM, M10 / M20, LMS6, iMet-54, MRZ, Meisei, MTS01 and CF-06 / HT03. Needs numpy + scipy and 4 cores. nice 10, at most
SONDE_MEM_MB of memory per process. Profile "sonde": {"gain", "types" [program names, [] = all], "freq_hz" (0 = search),
"max_channels"}. status.json has its state and the last frame of each sonde ("sonde" of the dongle), every frame comes
from GET /decoder/messages; with MQTT they go to <prefix>/sonde/<serial>.
AIS decoder (1.4.9): a dongle can be given to rtl_ais (the Debian / Raspberry Pi OS package "rtl-ais": sudo apt-get
install rtl-ais; AIS_BIN may name another build). It receives 161.975 and 162.025 MHz at once, small enough for a Pi 1
(about half of its core). nice 10, at most AIS_MEM_MB of memory, one AIS dongle per server. The NMEA sentences
(!AIVDM) go to every client of TCP 10110; the manager also decodes them (position, name, course, speed ...) for
status.json ("ais" of the dongle), GET /decoder/messages and MQTT (<prefix>/ais/<serial> numbers,
<prefix>/ais/<serial>/message one JSON each). Profile "ais": {"gain"}; the ppm of the profile.
Every 10 s (1.7+) it announces itself with one UDP broadcast to port 1232 ({"rtltcp_manager": 1, "host", "port",
"version", "dongles"}), so RADIMCOM lists it under SETTINGS › RTL_TCP SERVER without scanning the network.
The POSTs are accepted only as JSON (a web page cannot send that here) and only from private (LAN) addresses.
Like rtl_tcp itself, nothing here has a password: keep the server in your own network.

Serials must be unique. Two dongles with the same serial (often 00000001) cannot be told apart: only the
first one is served, the log says so. Give each one its own serial with: rtl_eeprom -d <index> -s <serial>
A serial made only of digits is read by librtlsdr as an index, so use one with a letter (e.g. SDR1_060).
"""
import collections
import hmac
import ctypes
import ipaddress
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONF_DIR = "/etc/rtltcp"
PORTS_FILE = os.path.join(CONF_DIR, "ports.conf")
SETTINGS_FILE = os.path.join(CONF_DIR, "rtltcp.conf")
SERVERS_FILE = os.path.join(CONF_DIR, "servers.conf")        # serial = rtl_tcp | spyserver
SPY_DIR = os.path.join(CONF_DIR, "spyserver")                # generated spyserver configs, one per dongle
SPY_TEMPLATE = os.path.join(CONF_DIR, "spyserver.template")  # the rest of spyserver.config (gain, fft ...)
OWN_FILES = ("spyshare_pi.py", "spyshare.py", "spyserver.py")  # RADIMCOM's own SpyServer (1.4.5)
OWN_EXTRA = ("community_tunnel.py", "compact.py")   # may come with them: the relay of the community server (1.5.5), COMPACT (1.5.7)
OWN_DIR = os.path.dirname(os.path.abspath(__file__))
OWN_RUN = "/dev/shm/rtltcp-spy"    # its config and state per dongle, in RAM
OWN_FILE_MAX = 256 * 1024
UPDATE_FILES = {"community_pi.py"}     # 1.5.2: files besides rtltcp_manager.py that POST /update may carry
SERVERS = ("rtl_tcp", "spyserver", "adsb", "rtl433", "sonde", "ais")   # ais (1.4.9): the AIS decoder; adsb (2.3): the dongle runs the ADS-B decoder; rtl433 (1.4.1): the ISM decoder; sonde (1.4.7)
SONDE_DIR = "/opt/rtltcp-sonde"     # the decoders of rs1729 (rpi/build_sonde_pi.sh)
SONDE_RUN = "/dev/shm/rtltcp-sonde" # the config of a sonde decoder, in RAM
SONDE_MEM_MB = 1024            # address space limit of each of its processes (Python uses ~100 MB of RAM; threads reserve more)
SONDE_RETRY_S = 20
SONDE_RING = 600               # frames kept in memory per dongle (10 min of one sonde)
SONDE_GAIN_DEFAULT = 49.6
SONDE_PROGRAMS = ("rs41mod", "dfm09mod", "m10m20mod", "lms6Xmod", "imet54mod", "mp3h1mod", "meisei100mod", "mts01mod",
                  "cf06ht03mod")
AIS_TCP_PORT = 10110          # NMEA 0183 (!AIVDM) lines of the AIS decoder, for any number of clients (1.4.9)
AIS_GAIN_DEFAULT = 49.6       # -10 = the tuner's AGC
AIS_MEM_MB = 128              # address space limit of rtl_ais (it uses ~3 MB of RAM)
AIS_RETRY_S = 15
AIS_RING = 500                # messages kept in memory per dongle
AIS_SHIPS = 500               # stations remembered per dongle, the longest silent one goes
ADSB_SBS_PORT = 30003          # BaseStation (SBS-1) lines of the decoder: what RADIMCOM reads (SETTINGS › ADS-B RECEIVERS)
ADSB_BEAST_PORT = 30005        # Beast binary, for other programs
ADSB_DIR = "/dev/shm/rtltcp-adsb"   # aircraft.json / stats.json of the decoder, in RAM (no SD card writes)
ADSB_MEM_MB = 256              # address space limit of the decoder (it uses ~20–40 MB of RAM; threads reserve more)
ADSB_RETRY_S = 15              # a decoder that exited is started again after this
ADSB_GAIN_DEFAULT = 49.6       # the highest gain of an R820T(2) tuner; -10 = the tuner's AGC
ADSB_RECENT = 20               # aircraft listed in status.json (the last heard)
# The ISM decoder follows ism.py of RADIMCOM (the part that makes sense on a Pi: one native 250 kS/s channel, no channelizer)
ISM_PRESETS = {"433.92": (433920000, False), "433.42": (433420000, False), "434.42": (434420000, False),   # OOK: autolevel lost messages
               "868.3": (868300000, True), "868.95": (868950000, True)}        # Hz, rtl_433 -Y autolevel (FSK: it found weaker devices)
ISM_RATES = (250000, 1024000)  # 250 kS/s is a rate of the RTL2832 itself; ism.py of RADIMCOM cuts the same width from 2.048 MS/s
ISM_GAIN_DEFAULT = -10         # dB; -10 = the tuner's AGC (rtl_433 -g 0): sensors a few metres away overload a fixed 40 dB (measured)
ISM_MEM_MB = 192               # address space limit of rtl_433 (it uses ~8 MB of RAM)
ISM_RETRY_S = 15               # a decoder that exited is started again after this (x2 for each quick exit, 4 times)
ISM_RING = 200                 # rows (one per device message, repeats counted in it) kept in memory per dongle
ISM_RECENT = 20                # rows in status.json
ISM_DEVICES = 20               # devices in status.json (the last heard); 300 are kept
ISM_FIELDS = 30                # values of one message kept (the rest is cut), each text at most ISM_VALUE chars
ISM_VALUE = 80
ISM_REPEAT_S = 60.0            # the same message of a device within this time of its last one = one row with a count (ism.py REPEAT_S)
ISM_METER_S = 3600.0           # Wireless M-Bus meters: one row per meter for an hour (METER_MERGE_S)
ISM_SAME_PACKET_S = 0.5        # two decoders of rtl_433 reporting one packet (same level and frequency) = one row "A / B" (SAME_PACKET_S)
ISM_RAW_MIN_PULSES = 20        # RAW (rtl_433 -A): smaller undecoded packages are noise
ISM_RAW_MERGE_S = 10.0         # RAW packages of one kind near one frequency within this time = one row with a count
ISM_RAW_MERGE_HZ = 15000
ISM_RAW_SAME_HZ = 10000        # a RAW package this close to a decoded one at the same time is that one
ISM_RAW_WAIT_S = 1.5           # a RAW package waits this long for a decoded message of the same package
ISM_SNR_STEPS = (0, 6, 9, 12)  # minimum SNR (dB) offered in the profile; 0 = off (rtl_433 reports ~12-14 dB for real sensors nearby)
_ISM_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# fields with their own column, or not worth showing (as in ism.py)
_ISM_COLUMNS = {"time", "model", "id", "channel", "mod", "freq", "freq1", "freq2", "rssi", "snr", "noise", "protocol", "mic"}
_ISM_UNITS = {"temperature_C": " °C", "temperature_F": " °F", "humidity": " %", "moisture": " %", "pressure_hPa": " hPa",
              "pressure_kPa": " kPa", "pressure_PSI": " PSI", "wind_avg_km_h": " km/h", "wind_max_km_h": " km/h",
              "wind_avg_m_s": " m/s", "wind_max_m_s": " m/s", "wind_dir_deg": "°", "rain_mm": " mm", "uv": " UV",
              "rain_rate_mm_h": " mm/h", "light_lux": " lux", "battery_mV": " mV", "power_W": " W", "energy_kWh": " kWh"}
_ISM_MBUS_KEEP = ("mode", "M", "type_string", "type", "version")     # Wireless M-Bus meters are mostly encrypted
# pulse analyzer (rtl_433 -A): one block of lines per package
_AN_START = re.compile(r"^Detected (OOK|FSK) package")
_AN_COUNT = re.compile(r"^Total count:\s*(\d+),\s*width:\s*([\d.]+) ms")
_AN_LEVEL = re.compile(r"^RSSI:\s*(-?[\d.]+) dB SNR:\s*(-?[\d.]+) dB")
_AN_FREQ = re.compile(r"^Frequency offsets.*\(([+-][\d.]+) kHz")
_AN_GUESS = re.compile(r"^Guessing modulation:\s*(.*)")
_AN_VIEW = re.compile(r"^view at (https://triq\.org/\S+)")
_AN_FLEX = re.compile(r"^Use a flex decoder with (.*)")


def ism_clean(value):
    """Text from a radio message: control characters could break a line of a log."""
    return _ISM_CONTROL.sub(" ", str(value))


def ism_field(name, value):
    if name == "battery_ok":
        return "Batt " + ("OK" if value else "LOW")
    unit = _ISM_UNITS.get(name)
    return ism_clean(value) + unit if unit else ism_clean(name) + "=" + ism_clean(value)


def ism_text(j):
    """All fields of a device message that have no column of their own, readable (ism.py message_text)."""
    if str(j.get("model", "")).startswith("Wireless-MBus"):
        parts = [ism_field(k, j[k]) if k != "type_string" else ism_clean(j[k]) for k in _ISM_MBUS_KEEP if j.get(k) not in (None, "")]
        if j.get("payload_encrypted"):
            parts.append("encrypted")
        return " · ".join(parts)
    return " · ".join(ism_field(k, v) for k, v in j.items() if k not in _ISM_COLUMNS)


def ism_fields(j):
    """The same fields as ism_text as values (numbers stay numbers), at most ISM_FIELDS of them (ism.py message_fields)."""
    meter = str(j.get("model", "")).startswith("Wireless-MBus")
    keys = _ISM_MBUS_KEEP if meter else [k for k in j if k not in _ISM_COLUMNS]
    out = {}
    for k in keys:
        v = j.get(k)
        if v is None or v == "" or len(out) >= ISM_FIELDS:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            v = v if isinstance(v, bool) else ism_clean(v)[:ISM_VALUE]
        out[ism_clean(k)[:40]] = v
    if meter and j.get("payload_encrypted"):
        out["encrypted"] = True
    return out
STOPPED_FILE = os.path.join(CONF_DIR, "stopped.conf")        # serial = stopped (not served until started)
SYSKEY_FILE = os.path.join(CONF_DIR, "syskey")              # the key of POST /sys/... (2.0, enable_sysupdate.sh)
SYS_RESULT = "/var/lib/rtltcp-sys/check.json"               # written by the root helper rtltcp-sys
REBOOT_FLAG = "/var/run/reboot-required"
SYS_TIMEOUT_S = {"check": 2400, "upgrade": 9 * 3600, "recover": 3 * 3600, "install-adsb": 3600, "remove-adsb": 1800,
                "install-rtl433": 3600, "remove-rtl433": 1800}   # a job that hangs is killed after this
SYS_JOB_FILE = os.path.join(CONF_DIR, "sysjob.json")       # the running job (2.1): found at start = it was cut off
PROFILES_FILE = os.path.join(CONF_DIR, "profiles.json")      # serial -> profile of the dongle (1.8+)
BOOT_ID = "/proc/sys/kernel/random/boot_id"                  # a new one at every boot of the Pi
BOOT_FILE = os.path.join(CONF_DIR, "boot_id")                # the boot whose profile boot state was applied (1.9)
# antenna types as RADIMCOM's antennas.py (SETTINGS › GENERAL › ANTENNAS)
ANT_TYPES = ("", "discone", "vertical", "ground_plane", "dipole", "yagi", "log_periodic", "longwire", "random_wire",
             "loop", "mag_loop", "qfh", "turnstile", "patch", "helix", "active_whip", "collinear", "indoor", "other")
NOTE_MAX = 120
NAME_MAX = 30
SAMPLE_RATES = (1024000, 1536000, 2048000, 2100000, 2400000)    # = RADIMCOM's SAMPLE_RATES of an RTL dongle (app.py)
DECODERS_MAX = 16
SYSFS_USB = "/sys/bus/usb/devices"
# RTL2832U based dongles (librtlsdr's known list, the common ones)
RTL_IDS = {("0bda", "2832"), ("0bda", "2838"), ("0ccd", "00a9"), ("0ccd", "00b3"), ("0ccd", "00d3"),
           ("0ccd", "00e0"), ("185b", "0620"), ("185b", "0650"), ("1f4d", "b803"), ("1f4d", "c803"),
           ("1b80", "d3a4"), ("1d19", "1101"), ("1d19", "1102"), ("1d19", "1103"), ("0458", "707f"),
           ("1b80", "d393"), ("1b80", "d394"), ("1b80", "d395"), ("1b80", "d39d")}

DEFAULTS = {"BIND": "0.0.0.0", "FIRST_PORT": "1234", "HTTP_PORT": "1233", "BUFFERS": "500",
            "SCAN_S": "3", "STALL_S": "10", "RTL_TCP": "/opt/rtlsdr-blog/bin/rtl_tcp", "EXTRA_ARGS": "", "IGNORE": "", "POWER": "1", "UPDATE": "1",
            "SPYSERVER": "/opt/spyserver/spyserver", "SPY_PORT_OFFSET": "4321", "SPY_RATE": "2048000",
            "SPY_CLIENTS": "4", "SYSUPDATE": "0", "SYS_HELPER": "/usr/local/sbin/rtltcp-sys",
            "ADSB_BIN": "/usr/bin/dump1090-mutability", "RTL433": "/usr/bin/rtl_433",
            "AIS_BIN": "/usr/bin/rtl_ais"}
VERSION = "1.5.7"        # numbering: the branch of RADIMCOM + a patch counter (1.4.N); the older 1.x / 2.x managers count as older
ANNOUNCE_PORT = 1232         # UDP: RADIMCOM listens here for the announcements of the servers in the LAN
ANNOUNCE_S = 10              # one small broadcast datagram this often (no reply is expected)
HISTORY = 200                # samples of data rate and WiFi signal (every SCAN_S, 3 s -> 10 min)


def log(msg):
    print(msg, flush=True)       # journald adds the time


def read_kv(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip('"')
    except FileNotFoundError:
        pass
    return out


def sysfs(dev, name):
    try:
        with open(os.path.join(SYSFS_USB, dev, name)) as f:
            return f.read().strip()
    except OSError:
        return ""


def _num(v, lo, hi, what, integer=False):
    """A number of a profile, clamped to lo..hi; "" / None -> None. ValueError when it is not a number."""
    if v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be a number") from None
    if x != x:
        raise ValueError(f"{what} must be a number")
    x = min(hi, max(lo, x))
    return int(round(x)) if integer else x


def _text(v, n):
    """Plain text of a profile: no control characters, at most n characters."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v if v is not None else "")).strip()[:n]


def clean_profile(p, old=None):
    """The profile of a dongle as sent by RADIMCOM -> the stored form (values clamped). ValueError when it is not usable."""
    if not isinstance(p, dict):
        raise ValueError("profile must be an object")
    ppm = _num(p.get("ppm"), -1000, 1000, "ppm", True) or 0
    up = p.get("upconv", "off")
    up = "auto" if up is True or str(up).lower() in ("auto", "on", "1", "true") else "off"
    lo = _num(p.get("lo_offset_hz"), 0, 1e9, "upconverter LO") or 0.0
    if up == "off":
        lo = 0.0
    bw = _num(p.get("bandwidth_hz"), 0, 3.2e6, "sample rate", True) or 0
    if bw and bw not in SAMPLE_RATES:
        raise ValueError("sample rate must be one of " + ", ".join(f"{r / 1e6:g}" for r in SAMPLE_RATES) + " MS/s")
    a = p.get("antenna") or {}
    if not isinstance(a, dict):
        raise ValueError("antenna must be an object")
    typ = _text(a.get("type"), 20)
    if typ not in ANT_TYPES:
        raise ValueError("unknown antenna type")
    fmin, fmax = _num(a.get("f_min_hz"), 0, 100e9, "antenna f min"), _num(a.get("f_max_hz"), 0, 100e9, "antenna f max")
    if fmin is not None and fmax is not None and fmin > fmax:
        fmin, fmax = fmax, fmin
    ant = {"name": _text(a.get("name"), 40), "type": typ, "f_min_hz": fmin, "f_max_hz": fmax,
           "gain_dbi": _num(a.get("gain_dbi"), -30, 60, "antenna gain")}
    b = p.get("boot") or {}
    if not isinstance(b, dict):
        raise ValueError("boot must be an object")
    server = str(b.get("server") or "")
    if server not in ("",) + SERVERS:
        raise ValueError("boot server must be rtl_tcp, spyserver, adsb, rtl433, sonde or ais")
    en = b.get("enabled")
    if en not in (None, True, False):
        raise ValueError("boot enabled must be true, false or null")
    dec = p.get("start_decoders") or []
    if not isinstance(dec, list) or len(dec) > DECODERS_MAX \
            or not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", x) for x in dec):
        raise ValueError(f"start_decoders: up to {DECODERS_MAX} short names (letters, digits, _ . -)")
    ad = p.get("adsb") or {}
    if not isinstance(ad, dict):
        raise ValueError("adsb must be an object")
    gain = _num(ad.get("gain"), -10, 50, "ADS-B gain")
    if gain is not None and gain < 0:
        gain = -10.0                                     # the tuner's AGC
    im = p.get("ism") or {}
    if not isinstance(im, dict):
        raise ValueError("ism must be an object")
    preset = str(im.get("preset") or "433.92")
    if preset not in ISM_PRESETS:
        raise ValueError("ism preset must be " + ", ".join(ISM_PRESETS))
    rate = im.get("rate")
    rate = 250000 if rate in (None, "") else rate
    if isinstance(rate, bool) or rate not in ISM_RATES:
        raise ValueError("ism rate must be " + " or ".join(str(r) for r in ISM_RATES))
    min_snr = _num(im.get("min_snr"), 0, 40, "ISM minimum SNR")
    raw = im.get("raw")
    if raw not in (None, True, False):
        raise ValueError("ism raw must be true or false")
    igain = _num(im.get("gain"), -10, 50, "ISM gain")
    if igain is not None and igain < 0:
        igain = -10.0
    ai = p.get("ais", (old or {}).get("ais"))
    so = p.get("sonde", (old or {}).get("sonde"))    # absent (an older RADIMCOM): kept as saved
    spy = p.get("spy", (old or {}).get("spy"))       # absent (an older RADIMCOM): kept as saved
    return {**({"spy": clean_spy(spy)} if spy is not None else {}),
            **({"sonde": clean_sonde(so)} if so is not None else {}),
            **({"ais": clean_ais(ai)} if ai is not None else {}),
            "name": _text(p.get("name"), NAME_MAX), "ppm": ppm, "upconv": up, "lo_offset_hz": lo, "bandwidth_hz": bw,
            "note": _text(p.get("note"), NOTE_MAX), "antenna": ant, "boot": {"server": server, "enabled": en},
            "start_decoders": list(dict.fromkeys(dec)),     # reserved (the ADS-B decoder starts by boot server "adsb")
            "adsb": {"gain": ADSB_GAIN_DEFAULT if gain is None else gain},
            "ism": {"preset": preset, "rate": int(rate), "gain": ISM_GAIN_DEFAULT if igain is None else igain,
                    "min_snr": min_snr or 0, "raw": bool(raw)},
            "updated": round(time.time())}


def clean_sonde(s):
    """The radiosonde decoder settings of a profile (1.4.7)."""
    if not isinstance(s, dict):
        raise ValueError("sonde must be an object")
    gain = _num(s.get("gain"), -10, 50, "sonde gain")
    types = s.get("types") or []
    if not isinstance(types, list) or not all(t in SONDE_PROGRAMS for t in types):
        raise ValueError("sonde types must be of " + ", ".join(SONDE_PROGRAMS))
    hz = _num(s.get("freq_hz"), 0, 406.5e6, "sonde frequency", True) or 0
    if hz and hz < 399.5e6:
        raise ValueError("sonde frequency must be 400..406 MHz, or 0 to search")
    n = _num(s.get("max_channels"), 1, 6, "sonde channels", True)
    return {"gain": SONDE_GAIN_DEFAULT if gain is None else (-10.0 if gain < 0 else gain), "types": list(dict.fromkeys(types)),
            "freq_hz": hz, "max_channels": n or 2}


def clean_ais(a):
    """The AIS decoder settings of a profile (1.4.9)."""
    if not isinstance(a, dict):
        raise ValueError("ais must be an object")
    gain = _num(a.get("gain"), -10, 50, "ais gain")
    return {"gain": AIS_GAIN_DEFAULT if gain is None else (-10.0 if gain < 0 else gain)}


def clean_spy(s):
    """The SPY Server settings of a profile (1.4.4): only values that may go into spyserver.config."""
    if not isinstance(s, dict):
        raise ValueError("spy must be an object")
    for k in ("control", "list"):
        if s.get(k) not in (None, True, False):
            raise ValueError(f"spy {k} must be true or false")
    port = _num(s.get("port"), 0, 65535, "SPY Server port", True) or 0
    if port and port < 1024:
        raise ValueError("SPY Server port must be 1024..65535")
    n = _num(s.get("max_clients"), 0, 64, "SPY Server clients", True)
    fmin, fmax = _num(s.get("fmin_hz"), 0, 6e9, "SPY Server f min"), _num(s.get("fmax_hz"), 0, 6e9, "SPY Server f max")
    if fmin is not None and fmax is not None and fmin > fmax:
        fmin, fmax = fmax, fmin
    engine = str(s.get("engine") or "airspy")
    if engine not in ("airspy", "radimcom"):
        raise ValueError("SPY Server must be airspy or radimcom")
    if s.get("gain") not in (None, True, False):
        raise ValueError("spy gain must be true or false")
    center = _num(s.get("center_hz"), 0, 6e9, "SPY Server centre")
    return {"engine": engine, "gain": bool(s.get("gain")), "center_hz": center or None,
            "community": engine == "radimcom" and bool(s.get("community")),     # 1.5.5: members of the community may listen
            "port": int(port), "max_clients": int(n) if n else None,
            "max_bw": int(_num(s.get("max_bw"), 0, 3.2e6, "SPY Server bandwidth", True) or 0),
            "control": s.get("control") is not False, "list": bool(s.get("list")), "fmin_hz": fmin, "fmax_hz": fmax,
            "antenna": _text(s.get("antenna"), 60), "description": _text(s.get("description"), 120)}


def load_profiles():
    try:
        with open(PROFILES_FILE) as f:
            d = json.load(f)
        return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def scan():
    """Connected RTL dongles: list of dicts (serial, usb path, names), in bus order."""
    found = []
    for dev in sorted(os.listdir(SYSFS_USB)):
        if ":" in dev:                              # interfaces, not devices
            continue
        if (sysfs(dev, "idVendor"), sysfs(dev, "idProduct")) in RTL_IDS:
            found.append({"serial": sysfs(dev, "serial"), "usb": dev,
                          "vendor": sysfs(dev, "manufacturer"), "product": sysfs(dev, "product")})
    return found


_rtllib = None


def rtl_index(serial, lib_dir):
    """librtlsdr index of a dongle (the order spyserver sees), None if not found. Busy dongles count too."""
    global _rtllib
    if _rtllib is None:
        _rtllib = ctypes.CDLL(os.path.join(lib_dir, "librtlsdr.so"))
        _rtllib.rtlsdr_get_index_by_serial.argtypes = [ctypes.c_char_p]
    i = _rtllib.rtlsdr_get_index_by_serial(serial.encode())
    return i if i >= 0 else None


def read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def host_name():
    """Name shown in RADIMCOM: the pretty hostname (may contain _ , e.g. rtl_tcp_1; hostnamectl --pretty),
    otherwise the hostname."""
    for line in read("/etc/machine-info").splitlines():
        if line.startswith("PRETTY_HOSTNAME="):
            name = line.split("=", 1)[1].strip().strip('"')
            if name:
                return name
    return os.uname().nodename


def run(cmd, timeout=3):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


class CpuLoad:
    """CPU load in % from /proc/stat, sampled in the background (a request must not wait for it)."""

    def __init__(self):
        self.pct = None
        threading.Thread(target=self._run, name="cpu", daemon=True).start()

    @staticmethod
    def _sample():
        v = [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:]]
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        return sum(v), idle

    def _run(self):
        last = self._sample()
        while True:
            time.sleep(2)
            now = self._sample()
            dt, di = now[0] - last[0], now[1] - last[1]
            if dt > 0:
                self.pct = round(100 * (dt - di) / dt, 1)
            last = now


def wifi_info(dev):
    """Frequency (MHz), bit rate (Mb/s), signal (dBm) and SSID of a WiFi interface (iwconfig, wireless-tools)."""
    txt = run(["/sbin/iwconfig", dev])
    out = {}
    m = re.search(r'ESSID:"([^"]*)"', txt)
    if m:
        out["ssid"] = m.group(1)
    m = re.search(r"Frequency[:=]([\d.]+) GHz", txt)
    if m:
        out["freq_mhz"] = round(float(m.group(1)) * 1000)
    m = re.search(r"Bit Rate[:=]([\d.]+) Mb/s", txt)
    if m:
        out["bitrate_mbps"] = float(m.group(1))
    m = re.search(r"Signal level[:=](-?\d+) dBm", txt)
    if m:
        out["signal_dbm"] = int(m.group(1))
    return out


def link_kind(dev, wifi):
    if dev.startswith("wl"):
        f = wifi.get("freq_mhz") or 0
        return "WIFI 5G" if f >= 4900 else "WIFI 2G" if f else "WIFI"
    if dev.startswith(("eth", "en")):
        return "LAN"
    return dev


def interfaces():
    """Network interfaces with an IPv4 address (no docker / loopback)."""
    out = []
    for line in run(["ip", "-4", "-o", "addr", "show"]).splitlines():
        p = line.split()
        if len(p) < 4 or p[1] == "lo" or p[1].startswith(("docker", "br-", "veth")):
            continue
        dev, addr = p[1], p[3].split("/")[0]
        wifi = wifi_info(dev) if dev.startswith("wl") else {}
        speed = read(f"/sys/class/net/{dev}/speed") if not dev.startswith("wl") else ""
        it = {"dev": dev, "addr": addr, "kind": link_kind(dev, wifi), **wifi}
        if speed.lstrip("-").isdigit() and int(speed) > 0:
            it["bitrate_mbps"] = int(speed)
        out.append(it)
    return out


def route_dev(ip):
    """Interface the traffic to this address leaves through."""
    m = re.search(r"\bdev (\S+)", run(["ip", "route", "get", ip]))
    return m.group(1) if m else ""


def clients():
    """Established connections: {local port: [(peer ip, bytes acknowledged), ...]}."""
    out, cur = {}, None
    for line in run(["ss", "-tinH", "state", "established"]).splitlines():
        if not line[:1].isspace():
            p = line.split()
            cur = None
            if len(p) >= 4 and ":" in p[2]:
                cur = [p[3].rsplit(":", 1)[0].strip("[]").replace("::ffff:", ""), 0]
                out.setdefault(int(p[2].rsplit(":", 1)[1]), []).append(cur)
        elif cur is not None:
            m = re.search(r"bytes_acked:(\d+)", line)
            if m:
                cur[1] = int(m.group(1))
    return out


def cpu_mhz():
    txt = run(["vcgencmd", "measure_clock", "arm"])
    if "=" in txt:
        return round(int(txt.split("=")[1]) / 1e6)
    khz = read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    return round(int(khz) / 1000) if khz.isdigit() else None


def disk():
    st = os.statvfs("/")
    return st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize


def meminfo():
    m = {}
    for line in read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        m[k] = int(v.split()[0]) * 1024 if v.split() else 0
    total = m.get("MemTotal", 0)
    return total, total - m.get("MemAvailable", 0)


THROTTLE_BITS = {0: "under-voltage", 1: "ARM frequency capped", 2: "throttled", 3: "soft temperature limit",
                 16: "under-voltage since boot", 17: "frequency capped since boot", 18: "throttled since boot",
                 19: "soft temperature limit since boot"}


def throttled():
    txt = run(["vcgencmd", "get_throttled"])
    if "=" not in txt:
        return None
    v = int(txt.split("=")[1], 16)
    return {"raw": hex(v), "flags": [t for b, t in THROTTLE_BITS.items() if v & (1 << b)]}


def stalled_ports(stall_ms):
    """Local ports whose client stopped acknowledging data (WiFi switched, PC asleep, cable pulled).
    rtl_tcp serves one client at a time and would wait for TCP to give up (up to ~15 min) before it accepts
    the client's reconnect, so such an rtl_tcp is restarted."""
    try:
        out = subprocess.run(["ss", "-tinH", "state", "established"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return set()
    ports, port = set(), None
    for line in out.splitlines():
        if not line[:1].isspace():                      # socket line: Recv-Q Send-Q local peer
            parts = line.split()
            port = int(parts[2].rsplit(":", 1)[1]) if len(parts) >= 4 and ":" in parts[2] else None
            continue
        if port is None or "unacked:" not in line:
            continue
        last = next((int(t.split(":")[1]) for t in line.split() if t.startswith("lastack:")), 0)
        if last > stall_ms:
            ports.add(port)
    return ports


# ---------- AIS (1.4.9): the sentences of rtl_ais -> records, and the NMEA port ----------
AIS_SIXBIT = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_ !\"#$%&'()*+,-./0123456789:;<=>?"


def ais_record(payload, fill):
    """The 6-bit ASCII payload of !AIVDM -> {type, mmsi, and what the type carries} (ITU-R M.1371), None when too short."""
    vals = []
    for c in payload:
        v = ord(c) - 48
        v = v - 8 if v > 40 else v
        if not 0 <= v <= 63:
            return None
        vals.append(format(v, "06b"))
    bits = "".join(vals)
    bits = bits[:len(bits) - fill] if 0 < fill < 6 else bits
    if len(bits) < 38:
        return None

    def u(a, n):
        s = bits[a:a + n]
        return int(s, 2) if len(s) == n else None

    def num(a, n, na, div=1.0):
        v = u(a, n)
        return None if v is None or v == na else (v / div if div != 1.0 else v)

    def text(a, n):
        chars = [AIS_SIXBIT[int(bits[k:k + 6], 2)] for k in range(a, min(a + n, len(bits) - 5), 6)]
        return "".join(chars).split("@")[0].strip()

    r = {"type": u(0, 6), "mmsi": u(8, 30)}

    def pos(a, lon_n=28, lat_n=27, scale=600000.0):
        lon, lat = u(a, lon_n), u(a + lon_n, lat_n)
        if lon is None or lat is None:
            return
        lon = (lon - (1 << lon_n) if lon >> (lon_n - 1) else lon) / scale
        lat = (lat - (1 << lat_n) if lat >> (lat_n - 1) else lat) / scale
        if abs(lon) <= 180 and abs(lat) <= 90 and (lat or lon):       # 181 / 91 = not available
            r["lat"], r["lon"] = round(lat, 5), round(lon, 5)

    def motion(sog, cog, hdg=None):
        r["sog"], r["cog"] = num(sog, 10, 1023, 10.0), num(cog, 12, 3600, 10.0)
        if hdg is not None:
            r["hdg"] = num(hdg, 9, 511)

    t = r["type"]
    if t in (1, 2, 3):
        r["status"] = u(38, 4)
        pos(61)
        motion(50, 116, 128)
    elif t in (4, 11):
        pos(79)
    elif t == 5:
        r.update(callsign=text(70, 42), name=text(112, 120), shiptype=u(232, 8), dest=text(302, 120))
        draught = u(294, 8)
        r["draught"] = draught / 10 if draught else None
    elif t == 9:
        r["alt"] = num(38, 12, 4095)
        r["sog"], r["cog"] = num(50, 10, 1023), num(116, 12, 3600, 10.0)
        pos(61)
    elif t == 18:
        pos(57)
        motion(46, 112, 124)
    elif t == 19:
        pos(57)
        motion(46, 112, 124)
        r.update(name=text(143, 120), shiptype=u(263, 8))
    elif t == 21:
        r["name"] = text(43, 120)
        pos(164)
    elif t == 24:
        if u(38, 2) == 0:
            r["name"] = text(40, 120)
        else:
            r.update(shiptype=u(40, 8), callsign=text(90, 42))
    elif t == 27:
        r["status"] = u(40, 4)
        pos(44, 18, 17, 600.0)
        r["sog"], r["cog"] = num(79, 6, 63), num(85, 9, 511)
    return {k: v for k, v in r.items() if v not in (None, "")}


class NmeaServer:
    """TCP server of the NMEA sentences: every client gets every line. A client that does not keep up is dropped, the
    decoder is never held up by one."""

    def __init__(self, port, bind):
        self.clients = []
        self.lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((bind, port))
        self.sock.listen(8)
        threading.Thread(target=self._accept, name="nmea", daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return                      # closed
            c.setblocking(False)
            with self.lock:
                if len(self.clients) >= 16:
                    c.close()
                else:
                    self.clients.append(c)

    def send(self, line):
        data = (line + "\r\n").encode("ascii", "replace")
        with self.lock:
            for c in list(self.clients):
                try:
                    if c.send(data) != len(data):
                        raise OSError("slow client")
                except OSError:
                    self.clients.remove(c)
                    c.close()

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)      # wakes accept()
        except OSError:
            pass
        self.sock.close()
        with self.lock:
            for c in self.clients:
                c.close()
            self.clients = []


MQTT_FILE = os.path.join(CONF_DIR, "mqtt.json")      # 1.4.6: broker of this server (password inside: file mode 600)
MQTT_STATUS_S = 30           # status of the server and of every dongle, retained
MQTT_DECODERS = (("adsb", "adsb_available", 30003), ("rtl433", "ism_available", None),
                 ("sonde", "sonde_available", None), ("ais", "ais_available", AIS_TCP_PORT))     # kind (= server of a dongle), "installed?" of the manager, TCP port
MQTT_PREFIX = "radimcom/v1/local/rtltcp"   # 1.5.3: default topic prefix of the local branch
MQTT_OLD_PREFIXES = ("radimcom/v1/lan/rtltcp", "radimcom/rtltcp")     # the defaults of 1.5.2 and before: moved and cleared
MQTT_QUEUE = 300             # ISM messages waiting for the broker; older ones are dropped when it is slow or away


def mqtt_len(n):
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def mqtt_str(s):
    b = s.encode("utf-8")
    return len(b).to_bytes(2, "big") + b


class Mqtt:
    """1.4.6: publishes this server to an MQTT broker (the one of RADIMCOM's SETTINGS > MQTT, or any other). Publish only,
    QoS 0, MQTT 3.1.1 written here with the standard library (no package to install on a Pi 1). Topics under
    <prefix> (default radimcom/v1/local/rtltcp/<host>; 1.5.2: radimcom/v1/lan/rtltcp/<host>; before radimcom/rtltcp/<host>. With
    the default prefix the retained messages under the old ones are cleared):
        <prefix>/online          1 / 0 (retained; 0 is the last will when the server or its network goes away)
        <prefix>/status          JSON of the server every MQTT_STATUS_S s (retained): version, uptime, cpu, temp, memory ...
                                 1.4.8: also ip, port, dongles - RADIMCOM finds the server with it (default prefix only) -
                                 and decoders [{kind, state: running|starting|stopped|error|off, serial, port}]
        <prefix>/dongle/<serial> JSON of one dongle every MQTT_STATUS_S s (retained): server, port, running, clients, ppm ...
        <prefix>/adsb/<serial>   ADS-B decoder numbers every MQTT_STATUS_S s (retained)
        <prefix>/ism/<serial>    one JSON message of rtl_433 each (not retained; repeats within a minute are not sent twice)
        <prefix>/sonde/<serial>  one JSON radiosonde frame each (1.4.7, not retained)
        <prefix>/ais/<serial>    AIS decoder numbers every MQTT_STATUS_S s (1.4.9, retained)
        <prefix>/ais/<serial>/message   one JSON AIS message each, with its NMEA sentence (1.4.9, not retained)
    1.4.10: this server also LISTENS (subscribes <prefix>/cmd/#), so RADIMCOM or Home Assistant can control it:
        <prefix>/cmd                     JSON {"action": "start" | "stop" | "restart" | "server" | "reboot" | "poweroff",
                                         "serial": "...", "server": "rtl_tcp|spyserver|adsb|rtl433|sonde|ais"} (same as POST /run, /restart, /server, /power)
        <prefix>/cmd/dongle/<serial>     ON / OFF (start / stop serving), RESTART
        <prefix>/cmd/power               reboot | poweroff (needs POWER=1)
    The answer of each command is <prefix>/cmd/result (JSON, not retained). With "ha" on (off by default) Home Assistant MQTT
    discovery is published (homeassistant/switch/... one switch per dongle, buttons restart / reboot / power off).
    Settings in /etc/rtltcp/mqtt.json {"on", "server", "port", "user", "password", "tls", "prefix"}; POST /mqtt changes
    them, GET /mqtt (and "mqtt" in status.json) shows them without the password. Nothing runs while no server is set."""

    def __init__(self, mgr):
        self.mgr = mgr
        self.cfg = self.load()
        self.q = collections.deque(maxlen=MQTT_QUEUE)
        self.state = {"status": "off", "error": "", "since": None, "tx": 0}
        self.gen = 0                    # changes with the settings: the running connection ends and starts again
        self.wake = threading.Event()
        self.snap_at = []                       # monotonic times of extra status messages after a command (the HA switch follows)
        self.ip = ""                    # own address in "status": RADIMCOM finds this server with it (1.4.8)

    @staticmethod
    def new_prefix(p):
        """A saved prefix of an old default (radimcom/rtltcp/<host>, radimcom/v1/lan/rtltcp/<host>) becomes the (new) default,
        no double topics."""
        return "" if p.startswith(tuple(o + "/" for o in MQTT_OLD_PREFIXES)) else p

    @staticmethod
    def load():
        try:
            with open(MQTT_FILE) as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        tls = bool(d.get("tls"))
        try:
            port = int(d.get("port") or (8883 if tls else 1883))
        except (TypeError, ValueError):
            port = 8883 if tls else 1883
        return {"on": bool(d.get("on", True)), "ha": bool(d.get("ha", False)), "server": str(d.get("server") or "").strip()[:200], "port": port,
                "user": str(d.get("user") or "")[:100], "password": str(d.get("password") or "")[:200], "tls": tls,
                "prefix": Mqtt.new_prefix(str(d.get("prefix") or "").strip().strip("/")[:100])}

    def prefix(self):
        return self.cfg["prefix"] or f"{MQTT_PREFIX}/{re.sub(r'[^A-Za-z0-9_.-]', '_', host_name())}"

    def public(self):
        c = dict(self.cfg, password="", has_password=bool(self.cfg["password"]), prefix_used=self.prefix())
        return dict(c, **{"state": dict(self.state)})

    def set(self, j):
        """POST /mqtt: the settings. An empty password keeps the stored one."""
        if not isinstance(j, dict):
            return 400, {"error": "settings expected"}
        new = dict(self.cfg)
        for k in ("on", "tls", "ha"):
            if k in j:
                new[k] = bool(j[k])
        for k, n in (("server", 200), ("user", 100), ("prefix", 100)):
            if k in j:
                new[k] = str(j[k] or "").strip()[:n]
        if j.get("password"):
            new["password"] = str(j["password"])[:200]
        if j.get("clear_password"):
            new["password"] = ""
        if "port" in j:
            try:
                new["port"] = int(j["port"] or (8883 if new["tls"] else 1883))
            except (TypeError, ValueError):
                return 400, {"error": "bad port"}
            if not 1 <= new["port"] <= 65535:
                return 400, {"error": "bad port"}
        new["prefix"] = new["prefix"].strip("/")
        if re.search(r"[#+\x00]", new["prefix"]):
            return 400, {"error": "the prefix must not contain # or +"}
        try:
            tmp = MQTT_FILE + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(new, f, indent=1)
            os.replace(tmp, MQTT_FILE)
        except OSError as e:
            return 500, {"error": f"cannot save {MQTT_FILE}: {e}"}
        self.cfg = self.load()
        self.gen += 1
        self.wake.set()
        log("MQTT settings changed" + (f": {self.cfg['server']}:{self.cfg['port']}" if self.cfg["server"] else " (no server)"))
        return 200, {"ok": True, "mqtt": self.public()}

    def ism(self, serial, j):
        """One message of rtl_433 (called by the reader of the decoder, must not wait)."""
        if self.state["status"] != "connected" or not isinstance(j, dict):
            return
        try:
            self.q.append((f"ism/{serial}", json.dumps(j, separators=(",", ":"), default=str), False))
        except (TypeError, ValueError):
            pass

    def sonde(self, serial, frame):
        """One radiosonde frame (1.4.7, called by the reader of the decoder, must not wait)."""
        if self.state["status"] == "connected":
            self.q.append((f"sonde/{serial}", json.dumps(frame, separators=(",", ":")), False))

    def ais(self, serial, rec):
        """One AIS message (1.4.9, called by the reader of the decoder, must not wait)."""
        if self.state["status"] == "connected":
            self.q.append((f"ais/{serial}/message", json.dumps(rec, separators=(",", ":")), False))

    # ---- commands (1.4.10) ----
    def command(self, sub, payload):
        """One message of <prefix>/cmd/...: runs the same code as the HTTP POSTs and answers on <prefix>/cmd/result."""
        txt = payload.decode("utf-8", "replace").strip()
        act, serial, server = "", "", ""
        try:
            if sub == "cmd":
                j = json.loads(txt or "{}")
                act, serial, server = str(j.get("action", "")), str(j.get("serial", "")), str(j.get("server", ""))
            elif sub.startswith("cmd/dongle/"):
                serial = sub[len("cmd/dongle/"):]
                act = {"on": "start", "off": "stop", "start": "start", "stop": "stop", "restart": "restart"}.get(txt.lower(), "")
            elif sub == "cmd/power":
                act = txt.lower()
            else:
                return
        except (ValueError, AttributeError):
            return
        mgr = self.mgr
        if act in ("start", "stop"):
            res = mgr.run_dongle(serial, act)
        elif act == "restart":
            res = mgr.restart_dongle(serial)
        elif act == "server":
            res = mgr.set_server(serial, server)
        elif act in ("reboot", "poweroff"):
            res = mgr.power(act, "127.0.0.1")
        else:
            res = (400, {"error": "unknown command"})
        log(f"MQTT command {act} {serial or ''} -> {res[0]}")
        self.q.append(("cmd/result", json.dumps({"action": act, "serial": serial, "status": res[0], **res[1]},
                                                 separators=(",", ":"), default=str), False))
        if act in ("start", "stop", "restart", "server"):
            t = time.monotonic()
            self.snap_at = [t + 1.5, t + 6]     # the state of the dongle changes a moment later; do not wait for the 30 s tick

    def discovery(self):
        """Home Assistant MQTT discovery (retained): (topic, payload) list; payload "" removes an entity."""
        pre, host = self.prefix(), re.sub(r"[^A-Za-z0-9_]", "_", host_name())
        dev = {"identifiers": [f"rtltcp_{host}"], "name": host_name(), "manufacturer": "RADIMCOM", "model": "rtltcp manager"}
        avail = {"availability_topic": pre + "/online", "payload_available": "1", "payload_not_available": "0"}
        out = []
        with self.mgr.lock:
            serials = [d["serial"] for d in self.mgr.state if d.get("serial")]
        for s_ in serials:
            sid = re.sub(r"[^A-Za-z0-9_]", "_", s_)
            out.append((f"homeassistant/switch/rtltcp_{host}_{sid}/config", dict(
                avail, name=f"Dongle {s_}", unique_id=f"rtltcp_{host}_{sid}", device=dev,
                command_topic=f"{pre}/cmd/dongle/{s_}", state_topic=f"{pre}/dongle/{s_}",
                value_template="{{ 'ON' if value_json.running else 'OFF' }}", payload_on="ON", payload_off="OFF")))
            out.append((f"homeassistant/button/rtltcp_{host}_{sid}_restart/config", dict(
                avail, name=f"Dongle {s_} restart", unique_id=f"rtltcp_{host}_{sid}_restart", device=dev,
                command_topic=f"{pre}/cmd/dongle/{s_}", payload_press="RESTART")))
        for act, name in (("reboot", "Reboot"), ("poweroff", "Shut down")):
            out.append((f"homeassistant/button/rtltcp_{host}_{act}/config", dict(
                avail, name=name, unique_id=f"rtltcp_{host}_{act}", device=dev,
                command_topic=pre + "/cmd/power", payload_press=act)))
        out.append((f"homeassistant/sensor/rtltcp_{host}_temp/config", dict(
            avail, name="CPU temperature", unique_id=f"rtltcp_{host}_temp", device=dev, state_topic=pre + "/status",
            value_template="{{ value_json.temp_c }}", unit_of_measurement="°C", device_class="temperature")))
        return [(t, json.dumps(p, separators=(",", ":"))) for t, p in out]

    def old_prefixes(self):
        """The default prefixes of older versions for this host: only with the default prefix (an own prefix is left alone)."""
        if self.cfg["prefix"]:
            return []
        h = re.sub(r"[^A-Za-z0-9_.-]", "_", host_name())
        return [f"{o}/{h}" for o in MQTT_OLD_PREFIXES]

    def _clear_old(self, sock, topic):
        """An empty retained message removes the retained one of an old topic (Home Assistant would show old data)."""
        body = mqtt_str(topic)
        sock.sendall(b"\x31" + mqtt_len(len(body)) + body)
        self.state["tx"] += 1

    def _handle(self, sock, buf):
        """Incoming packets of the broker (buf = bytes read so far): PUBLISH to <prefix>/cmd/... is a command, the rest is ignored.
        Returns the bytes that are left (an incomplete packet)."""
        pre = self.prefix() + "/"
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
                if first & 1 and len(body) > pos and topic.startswith(tuple(p + "/" for p in self.old_prefixes())):
                    self._clear_old(sock, topic)
                elif topic.startswith(pre) and not first & 1:      # retained messages are never commands
                    try:
                        self.command(topic[len(pre):], body[pos:])
                    except Exception as e:
                        log(f"MQTT command: {e}")
        return buf

    # ---- the connection ----
    def _connect(self):
        c = self.cfg
        sock = socket.create_connection((c["server"], c["port"]), timeout=10)
        if c["tls"]:
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=c["server"])
        flags = 0x02 | 0x04 | 0x20             # clean session, will, will retain
        pay = mqtt_str(f"rtltcp-{re.sub(r'[^A-Za-z0-9]', '', host_name())[:20]}") + mqtt_str(self.prefix() + "/online") + mqtt_str("0")
        if c["user"]:
            flags |= 0x80
            pay += mqtt_str(c["user"])
            if c["password"]:
                flags |= 0x40
                pay += mqtt_str(c["password"])
        vh = mqtt_str("MQTT") + bytes([4, flags]) + (60).to_bytes(2, "big")
        body = vh + pay
        sock.sendall(b"\x10" + mqtt_len(len(body)) + body)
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

    def _publish(self, sock, sub, payload, retain):
        topic = (self.prefix() + "/" + sub) if sub else self.prefix()
        body = mqtt_str(topic) + payload.encode("utf-8")
        sock.sendall(bytes([0x30 | (1 if retain else 0)]) + mqtt_len(len(body)) + body)
        self.state["tx"] += 1

    def decoder_list(self, state):
        """"decoders" of "status": every decoder installed here (MQTT_DECODERS) with its state and dongle. A new
        decoder of this manager is one more line there."""
        out = []
        for kind, available, port in MQTT_DECODERS:
            if not getattr(self.mgr, available)():
                continue
            use = [d for d in state if d.get("server") == kind and d.get("serial")]
            for d in use or [None]:
                row = {"kind": kind, "state": "off" if d is None else "running" if d.get("running")
                       else "stopped" if d.get("stopped") else "starting"}
                if d is not None:
                    row["serial"] = d["serial"]
                    if d.get("error"):
                        row.update(state="error", error=d["error"])
                if port:
                    row["port"] = port
                out.append(row)
        return out

    def snapshot(self):
        """(sub topic, payload) of the status of the server and of each dongle: small, not the whole status.json."""
        total, used = meminfo()
        temp = read("/sys/class/thermal/thermal_zone0/temp")
        with self.mgr.lock:
            state = [dict(d) for d in self.mgr.state]
        out = [("status", json.dumps({
            "host": host_name(), "version": VERSION, "ip": self.ip, "port": int(self.mgr.cfg["HTTP_PORT"]),
            "dongles": len(state), "decoders": self.decoder_list(state), "uptime_s": int(float(read("/proc/uptime", "0").split()[0])),
            "cpu_pct": self.mgr.cpu.pct, "load": [round(x, 2) for x in os.getloadavg()],
            "temp_c": round(int(temp) / 1000, 1) if temp.isdigit() else None,
            "mem_total": total, "mem_used": used, "throttled": throttled(), "time": round(time.time(), 1)}, separators=(",", ":")))]
        for d in state:
            s = d.get("serial")
            if not s:
                continue
            conns = getattr(self.mgr, "conns", {}).get(d.get("port"), [])
            row = {"serial": s, "server": d.get("server"), "port": d.get("port"), "running": bool(d.get("running")),
                   "stopped": bool(d.get("stopped")), "clients": [c[0] for c in conns],
                   "tx_mbps": round(self.mgr.rates.get(d.get("port"), 0), 1) if d.get("running") else None,
                   "error": d.get("error") or None, "ppm": (self.mgr.profiles.get(s) or {}).get("ppm")}
            out.append((f"dongle/{s}", json.dumps(row, separators=(",", ":"))))
            if d.get("server") == "ais":
                row = self.mgr.ais_stats(s, d.get("running"))
                row.pop("ships", None)
                out.append((f"ais/{s}", json.dumps(row, separators=(",", ":"))))
            if d.get("server") == "adsb":
                try:
                    out.append((f"adsb/{s}", json.dumps(self.mgr.adsb_stats(s, d.get("running")), separators=(",", ":"), default=str)))
                except Exception:
                    pass
        return out

    def run(self):
        while True:
            c, gen = self.cfg, self.gen
            if not c["on"] or not c["server"]:
                self.state.update(status="off", error="", since=None)
                self.wake.wait(5)
                self.wake.clear()
                continue
            self.state.update(status="connecting", error="")
            sock = None
            try:
                sock = self._connect()
                sock.settimeout(1.0)
                self.ip = sock.getsockname()[0]
                if self.ip.startswith("127."):          # the broker runs on this Pi: the address of the default route
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                        u.connect(("10.255.255.255", 9))
                        self.ip = u.getsockname()[0]
                self.state.update(status="connected", error="", since=time.time())
                log(f"MQTT connected to {c['server']}:{c['port']}")
                self._publish(sock, "online", "1", True)
                sub = b"".join(mqtt_str(t) + b"\x00" for t in [self.prefix() + "/cmd/#"] + [p + "/#" for p in self.old_prefixes()])
                sock.sendall(b"\x82" + mqtt_len(2 + len(sub)) + b"\x00\x01" + sub)
                rxbuf, ha_done, last_ha = b"", None, 0.0
                last_status, last_ping = 0.0, time.monotonic()
                decoders = set()                        # adsb/ and ais/<serial> topics retained on the broker
                while gen == self.gen:
                    now = time.monotonic()
                    due = [t for t in self.snap_at if now >= t]
                    if due:
                        self.snap_at = [t for t in self.snap_at if t > now]
                    if now - last_status >= MQTT_STATUS_S or due:
                        now_on = set()
                        for sub, pay in self.snapshot():
                            self._publish(sock, sub, pay, True)
                            if sub.startswith(("adsb/", "ais/")):
                                now_on.add(sub)
                        for sub in decoders - now_on:   # no longer a decoder dongle: the retained message goes (1.4.8)
                            self._publish(sock, sub, "", True)
                        decoders = now_on
                        last_status = now
                    ha_now = ha_done if now - last_ha < 10 else (sorted(self.discovery()) if c.get("ha") else [])
                    if ha_now != ha_done:                   # discovery: again when a dongle appears
                        for t, pay in (ha_now or []):
                            sock.sendall(bytes([0x31]) + mqtt_len(len(mqtt_str(t)) + len(pay.encode())) + mqtt_str(t) + pay.encode())
                        if not c.get("ha"):
                            for t, _ in (ha_done or []):
                                sock.sendall(bytes([0x31]) + mqtt_len(len(mqtt_str(t))) + mqtt_str(t))   # empty retained = removed
                        ha_done = ha_now
                    if now - last_ha >= 10:
                        last_ha = now
                    while self.q:
                        sub, pay, ret = self.q.popleft()
                        self._publish(sock, sub, pay, ret)
                    if now - last_ping >= 30:
                        sock.sendall(b"\xc0\x00")
                        last_ping = now
                    try:                                # PINGRESP and the like: read and ignore; a closed socket ends it
                        data = sock.recv(4096)
                        if not data:
                            raise OSError("connection closed by the broker")
                        rxbuf = self._handle(sock, rxbuf + data)
                    except socket.timeout:
                        pass
                    except OSError as e:
                        if "timed out" not in str(e):
                            raise
                if sock:
                    try:
                        self._publish(sock, "online", "0", True)
                        sock.sendall(b"\xe0\x00")
                    except OSError:
                        pass
                continue
            except Exception as e:
                self.state.update(status="error", error=str(e)[:200], since=None)
                if gen == self.gen:
                    log(f"MQTT: {e}")
            finally:
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
                self.q.clear()
            if gen == self.gen:
                self.wake.wait(10)
                self.wake.clear()


class NoCommunity:
    """1.5.1: stands in when community_pi.py is not next to this program (the community mode is optional)."""
    active = False
    gen = 0

    def public(self):
        return {"available": False, "on": False}

    def set(self, j):
        return 409, {"error": "community_pi.py is not installed next to rtltcp_manager.py"}

    def ism(self, serial, j):
        pass

    def sonde(self, serial, frame):
        pass

    def run(self):
        pass


def load_community(mgr):
    try:
        from community_pi import Community
        c = Community(mgr, VERSION, host_name, {"ISM_PRESETS": ISM_PRESETS})
        c.mgr_log = log
        return c
    except Exception as e:
        log(f"community mode not available: {e}")
        return NoCommunity()


class Manager:
    def __init__(self):
        self.mqtt = Mqtt(self)               # 1.4.6
        self.community = NoCommunity()       # 1.5.1: the real one is loaded in run()
        self.cfg = dict(DEFAULTS, **read_kv(SETTINGS_FILE))
        self.ports = {k: int(v) for k, v in read_kv(PORTS_FILE).items() if v.isdigit()}
        self.servers = {k: v for k, v in read_kv(SERVERS_FILE).items() if v in SERVERS}
        self.usb_set = None         # the plugged dongles last time: a change shifts the librtlsdr indexes
        self.stopped = {k for k, v in read_kv(STOPPED_FILE).items() if v == "stopped"}
        self.profiles = load_profiles()     # serial -> profile (1.8+)
        self.spy_ports = {}                 # serial -> port its running spyserver listens on
        self.own_keys = {}                  # serial -> the key of its running own SpyServer (community, 1.5.5)
        self.sys_job = {"state": "idle", "kind": None, "log": collections.deque(maxlen=5), "started": None, "ended": None,
                        "unpacked": 0, "setup": 0, "total": None}
        self.paused = set()                 # dongles stopped for an upgrade (2.1): in memory only, a restart serves them
        self.sys_resume()
        self.apply_boot()
        self.procs = {}         # serial -> Popen
        self.dec_log = {}       # serial -> deque of the last lines of its decoder (2.3)
        self.dec_cache = {}     # serial -> (monotonic time, stats of its decoder)
        self.dec_rate = {}      # serial -> (monotonic time, messages, rate) for the message rate
        self.ism = {}           # serial -> state of its ISM decoder (1.4.1): ring of messages, counters
        self.ism_lock = threading.Lock()
        self.ism_fail = {}      # serial -> quick exits of its ISM decoder in a row
        self.cpu_prev = {}      # pid -> (monotonic time, clock ticks) for the CPU of a decoder
        self.sonde = {}         # serial -> state of its radiosonde decoder (1.4.7)
        self.ais = {}           # serial -> state of its AIS decoder (1.4.9)
        self.nmea = None        # NmeaServer while a dongle runs the AIS decoder
        self.sonde_cpu = {}     # serial -> (monotonic time, clock ticks of its process group, % of one core)
        self.started = {}       # serial -> time of the last start
        self.state = []         # for the HTTP list
        self.warned = set()
        self.lock = threading.Lock()
        self.cpu = CpuLoad()
        self.acked = {}             # (port, peer) -> (time, bytes acknowledged), for the data rate
        self.rates = {}             # port -> Mb/s sent, from the last two scans
        self.history = collections.deque(maxlen=HISTORY)

    def sample(self):
        """Data rate of every client (bytes acknowledged between two scans) and the WiFi signal, into the history."""
        conns, now, rates, seen = clients(), time.monotonic(), {}, set()
        for port, lst in conns.items():
            for peer, acked in lst:
                key = (port, peer)
                seen.add(key)
                last = self.acked.get(key)
                if last and now - last[0] > 0.5 and acked >= last[1]:
                    rates[port] = rates.get(port, 0) + (acked - last[1]) * 8 / (now - last[0]) / 1e6
                self.acked[key] = (now, acked)
        for key in list(self.acked):
            if key not in seen:
                del self.acked[key]
        self.rates, self.conns = rates, conns
        wl = next((l.split(":")[0].strip() for l in read("/proc/net/wireless").splitlines()[2:]), "")
        sig = wifi_info(wl).get("signal_dbm") if wl else None
        with self.lock:
            by_serial = {d["serial"]: round(rates.get(d.get("port"), 0), 1) for d in self.state if d.get("port")}
        self.history.append({"t": round(time.time(), 1), "mbps": by_serial, "signal": sig})

    def status(self, caller):
        """GET /status.json: what the SETTINGS › RTL_TCP SERVER page of RADIMCOM shows about this server."""
        total, used = meminfo()
        ifs = interfaces()
        dev = route_dev(caller) if caller else ""
        link = next((i for i in ifs if i["dev"] == dev), {"dev": dev, "kind": dev or "?"})
        conns, rates = getattr(self, "conns", {}), self.rates
        with self.lock:
            dongles = [dict(d, clients=[c[0] for c in conns.get(d.get("port"), [])],
                            tx_mbps=round(rates.get(d.get("port"), 0), 1) if d.get("running") else None,
                            **({"profile": self.profiles[d["serial"]]} if d.get("serial") in self.profiles else {}))
                       for d in self.state]
        decs = []
        for d in dongles:
            if d.get("server") == "adsb":
                d["adsb"] = self.adsb_stats(d["serial"], d.get("running"))
                decs.append({"kind": "adsb", "serial": d["serial"], "port": ADSB_SBS_PORT, "beast": ADSB_BEAST_PORT,
                             "running": bool(d.get("running"))})
            elif d.get("server") == "spyserver" and self.spy_engine(d.get("serial")) == "radimcom":
                d["spy"] = self.own_stats(d["serial"], d.get("running"))     # its clients (1.4.5)
            elif d.get("server") == "rtl433":
                d["ism"] = self.ism_stats(d["serial"], d.get("running"))
                decs.append({"kind": "rtl433", "serial": d["serial"], "running": bool(d.get("running"))})
            elif d.get("server") == "sonde":
                d["sonde"] = self.sonde_stats(d["serial"], d.get("running"))
                decs.append({"kind": "sonde", "serial": d["serial"], "running": bool(d.get("running"))})
            elif d.get("server") == "ais":
                d["ais"] = self.ais_stats(d["serial"], d.get("running"))
                decs.append({"kind": "ais", "serial": d["serial"], "port": AIS_TCP_PORT, "running": bool(d.get("running"))})
        temp = read("/sys/class/thermal/thermal_zone0/temp")
        disk_total, disk_free = disk()
        return {
            "host": host_name(), "hostname": os.uname().nodename, "model": read("/proc/device-tree/model").rstrip("\x00") or os.uname().machine,
            "os": next((l.split("=", 1)[1].strip('"') for l in read("/etc/os-release").splitlines()
                        if l.startswith("PRETTY_NAME=")), ""),
            "version": VERSION, "uptime_s": int(float(read("/proc/uptime", "0").split()[0])),
            "cpu_pct": self.cpu.pct, "cpus": os.cpu_count(), "load": [round(x, 2) for x in os.getloadavg()],
            "temp_c": round(int(temp) / 1000, 1) if temp.isdigit() else None,
            "mem_total": total, "mem_used": used, "throttled": throttled(), "cpu_mhz": cpu_mhz(),
            "disk_total": disk_total, "disk_free": disk_free,
            "interfaces": ifs, "link": link, "caller": caller, "dongles": dongles,
            "power": self.cfg["POWER"] == "1", "update": self.cfg["UPDATE"] == "1", "sys": self.sys_status(),
            "spyserver": self.spy_available(),
            "adsb_installed": self.adsb_available(), "decoders": decs,      # 2.3
            "rtl433_installed": self.ism_available(),                       # 1.4.1
            "sonde_installed": self.sonde_available(),                      # 1.4.7
            "ais_installed": self.ais_available(),                          # 1.4.9
            "profiles": True,                       # POST /profile and "profile" in /dongles.json (1.8+)
            "spy_own": self.own_possible(),         # RADIMCOM's own SpyServer can run here (1.4.5)
            "time": round(time.time(), 3),
            "mqtt": self.mqtt.public(),             # 1.4.6
            "community": self.community.public(),   # 1.5.1
            "ntp": run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]) == "yes",
            "history": list(self.history),
        }

    def run_dongle(self, serial, action):
        """POST /run: stop serving a dongle (it stays stopped, also after a reboot) or start it again."""
        if action not in ("start", "stop"):
            return 400, {"error": "action must be start or stop"}
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", serial):
            return 400, {"error": "bad serial"}
        if action == "stop":
            self.stopped.add(serial)
            self.stop(serial, "stopped by request")
        else:
            self.stopped.discard(serial)
            self.started.pop(serial, None)      # start at the next scan, without the 5 s pause
        try:
            with open(STOPPED_FILE, "w") as f:
                f.write("# serial = stopped (not served until started from RADIMCOM or removed here)\n")
                for s_ in sorted(self.stopped):
                    f.write(f"{s_} = stopped\n")
        except OSError as e:
            return 500, {"error": f"cannot save {STOPPED_FILE}: {e}"}
        log(f"{serial}: {action} requested")
        return 200, {"ok": True, "action": action}

    def restart_dongle(self, serial):
        """POST /restart: the rtl_tcp of one dongle (its client reconnects)."""
        if serial not in self.procs:
            return 404, {"error": f"no {self.server_of(serial)} running for {serial}"}
        self.stop(serial, "restart requested")
        self.started.pop(serial, None)          # start again at the next scan, without the 5 s pause
        return 200, {"ok": True}

    def update(self, code, files=None):
        """POST /update: replaces this program with a newer version and restarts (systemd starts it again). 1.5.2: "files" may
        carry community_pi.py (the optional community mode, next to this program), stored before the restart."""
        if self.cfg["UPDATE"] != "1":
            return 403, {"error": "updates are off (UPDATE=0 in /etc/rtltcp/rtltcp.conf)"}
        if self.sys_busy():                 # a restart would cut off apt / dpkg
            return 409, {"error": f"a system {self.sys_job['kind']} is running: wait until it ends"}
        m = re.search(r'^VERSION = "([^"]+)"', code, re.M)
        if not m or "class Manager" not in code:
            return 400, {"error": "this is not rtltcp_manager.py"}
        try:
            compile(code, "rtltcp_manager.py", "exec")
        except SyntaxError as e:
            return 400, {"error": f"syntax error: {e}"}
        path = os.path.realpath(__file__)
        if not os.access(path, os.W_OK) or not os.access(os.path.dirname(path), os.W_OK):
            return 500, {"error": f"{path} is not writable by the service: run install_rtltcp.sh again once"}
        extra = {}
        if files is not None:
            if not isinstance(files, dict) or not set(files) <= UPDATE_FILES \
                    or not all(isinstance(c, str) and len(c) <= OWN_FILE_MAX for c in files.values()):
                return 400, {"error": "files may only be " + ", ".join(sorted(UPDATE_FILES))}
            for name, text in files.items():
                try:
                    compile(text, name, "exec")
                except SyntaxError as e:
                    return 400, {"error": f"syntax error in {name}: {e}"}
                extra[name] = text
        for name, text in extra.items():
            fp = os.path.join(os.path.dirname(path), name)
            with open(fp + ".new", "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(fp + ".new", fp)
        tmp = path + ".new"
        with open(tmp, "w") as f:
            f.write(code)
        os.chmod(tmp, 0o755)
        try:
            os.replace(path, path + ".prev")    # the previous version stays next to it
        except OSError:
            pass
        os.replace(tmp, path)
        log(f"updated {VERSION} -> {m.group(1)}, restarting")
        threading.Timer(1.0, lambda: os._exit(0)).start()      # Restart=always in the service
        return 200, {"ok": True, "version": m.group(1)}

    def power(self, action, caller):
        """POST /power: reboot / poweroff of the server (sudoers rule from install_rtltcp.sh)."""
        if self.cfg["POWER"] != "1":
            return 403, {"error": "power control is off (POWER=0 in /etc/rtltcp/rtltcp.conf)"}
        if self.sys_busy():
            return 409, {"error": f"a system {self.sys_job['kind']} is running: wait until it ends"}
        try:
            private = ipaddress.ip_address(caller).is_private
        except ValueError:
            private = False
        if not private:
            return 403, {"error": "only from the local network"}
        if action not in ("reboot", "poweroff"):
            return 400, {"error": "action must be reboot or poweroff"}
        log(f"{action} requested by {caller}")
        threading.Timer(1.0, lambda: subprocess.run(["sudo", "-n", "/usr/bin/systemctl", action])).start()
        return 200, {"ok": True, "action": action}

    def sys_status(self):
        """status.json "sys" (2.0+): system updates of this computer. Reads two small files, runs nothing."""
        res = {}
        try:
            with open(SYS_RESULT) as f:
                res = json.load(f)
        except (OSError, ValueError):
            pass
        j = self.sys_job
        return {"enabled": self.cfg["SYSUPDATE"] == "1", "helper": os.access(self.cfg["SYS_HELPER"], os.X_OK),
                "key": bool(read(SYSKEY_FILE)), "state": j["state"], "kind": j["kind"], "log": list(j["log"]),
                "started": j["started"], "ended": j["ended"], "unpacked": j["unpacked"], "setup": j["setup"],
                "total": j["total"], "paused": sorted(self.paused), "last_check": res.get("time"), "ok": res.get("ok"),
                "action": res.get("action"), "upgradable": res.get("upgradable"),
                "packages": (res.get("packages") or [])[:50], "download_mb": res.get("download_mb"),
                "update_s": res.get("update_s"), "took_s": res.get("took_s"), "last_upgrade": res.get("last_upgrade"),
                "dpkg_broken": bool(res.get("dpkg_broken")), "reboot_required": os.path.exists(REBOOT_FLAG)}

    def sys_resume(self):
        """At start (2.1): a job file left by a manager that stopped during a job: that job was cut off (its
        dongles are served again anyway: the pause is in memory only). The state says so; RECOVER may be needed."""
        try:
            with open(SYS_JOB_FILE) as f:
                job = json.load(f)
        except (OSError, ValueError):
            return
        self.sys_job.update(state="failed", kind=job.get("kind"), started=job.get("started"), ended=round(time.time()))
        self.sys_job["log"].append("cut off: rtltcp-manager restarted during the job (RECOVER if dpkg was interrupted)")
        log(f"sys {job.get('kind')}: cut off by a restart of the manager")
        try:
            os.remove(SYS_JOB_FILE)
        except OSError:
            pass

    def sys_busy(self):
        return self.sys_job["state"] == "running"

    def sys_action(self, action, key, stop_dongles=False):
        """POST /sys/<action> (2.0+): check, upgrade, recover; the root helper runs in its own process."""
        if action not in SYS_TIMEOUT_S:
            return 404, {"error": "unknown action"}
        if self.cfg["SYSUPDATE"] != "1":
            return 403, {"error": "system updates are off (SYSUPDATE=0): sudo bash enable_sysupdate.sh on"}
        want = read(SYSKEY_FILE)
        if not want or not hmac.compare_digest(want.encode(), (key or "").encode()):
            return 403, {"error": "wrong or missing key (KEY in RADIMCOM, /etc/rtltcp/syskey on the server)"}
        if not os.access(self.cfg["SYS_HELPER"], os.X_OK):
            return 501, {"error": "the helper rtltcp-sys is not installed: sudo bash enable_sysupdate.sh on"}
        with self.lock:
            if self.sys_busy():
                return 409, {"error": f"a system {self.sys_job['kind']} is already running"}
            total = None
            if action == "upgrade":
                try:
                    with open(SYS_RESULT) as f:
                        total = json.load(f).get("upgradable")
                except (OSError, ValueError):
                    pass
            self.sys_job.update(state="running", kind=action, started=round(time.time()), ended=None,
                                unpacked=0, setup=0, total=total)
            self.sys_job["log"].clear()
            if action == "upgrade" and stop_dongles:
                self.paused = {s_ for s_, p in self.procs.items() if p.poll() is None and s_ not in self.stopped}
        try:
            with open(SYS_JOB_FILE, "w") as f:
                json.dump({"kind": action, "started": self.sys_job["started"]}, f)
        except OSError:
            pass
        for s_ in sorted(self.paused):
            self.stop(s_, f"paused for the {action}")
        threading.Thread(target=self._sys_run, args=(action,), name="sys", daemon=True).start()
        return 200, {"ok": True, "state": "running", "paused": sorted(self.paused)}

    def _sys_run(self, action):
        j, state = self.sys_job, "failed"
        try:
            p = subprocess.Popen(["sudo", "-n", self.cfg["SYS_HELPER"], action], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, universal_newlines=True)
            killer = threading.Timer(SYS_TIMEOUT_S[action], p.kill)
            killer.start()
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("Unpacking "):
                    j["unpacked"] += 1
                elif line.startswith("Setting up "):
                    j["setup"] += 1
                j["log"].append(line[:200])
            p.wait()
            killer.cancel()
            state = "ok" if p.returncode == 0 else "failed"
            log(f"sys {action}: {state} ({p.returncode})")
        except OSError as e:
            j["log"].append(str(e))
            log(f"sys {action}: {e}")
        with self.lock:
            back, self.paused = self.paused, set()
            for s_ in back:
                self.started.pop(s_, None)          # served again at the next scan, only those that ran before
            j.update(state=state, ended=round(time.time()))
        try:
            os.remove(SYS_JOB_FILE)
        except OSError:
            pass
        if back:
            log(f"sys {action}: dongles served again: {', '.join(sorted(back))}")

    def apply_boot(self):
        """Once per boot of the Pi (1.9): the "boot" of the profiles -> servers.conf / stopped.conf. A restart or an
        UPDATE of the service in the same boot changes nothing (the keys' state stays). -> the serials changed."""
        boot = read(BOOT_ID).strip()
        if not boot or read(BOOT_FILE).strip() == boot:
            return []
        changed = []
        for serial, p in self.profiles.items():
            b = p.get("boot") if isinstance(p.get("boot"), dict) else {}
            want = b.get("server")
            if want == "spyserver" and not self.spy_available(serial):
                log(f"{serial}: boot server spyserver, but spyserver is not installed: rtl_tcp")
                want = "rtl_tcp"
            if want == "adsb" and not self.adsb_available():
                log(f"{serial}: boot server adsb, but the ADS-B decoder is not installed: rtl_tcp")
                want = "rtl_tcp"
            if want == "adsb" and any(v == "adsb" and k != serial for k, v in self.servers.items()):
                log(f"{serial}: boot server adsb, but another dongle runs the ADS-B decoder: rtl_tcp")
                want = "rtl_tcp"
            if want == "rtl433" and not self.ism_available():
                log(f"{serial}: boot server rtl433, but the ISM decoder is not installed: rtl_tcp")
                want = "rtl_tcp"
            if want == "sonde" and not self.sonde_available():
                log(f"{serial}: boot server sonde, but the radiosonde decoder is not installed: rtl_tcp")
                want = "rtl_tcp"
            if want == "ais" and not self.ais_available():
                log(f"{serial}: boot server ais, but rtl_ais is not installed: rtl_tcp")
                want = "rtl_tcp"
            if want == "ais" and any(v == "ais" and k != serial for k, v in self.servers.items()):
                log(f"{serial}: boot server ais, but another dongle runs the AIS decoder: rtl_tcp")
                want = "rtl_tcp"
            if want in SERVERS and self.server_of(serial) != want:
                self.servers[serial] = want
                changed.append(serial)
            if b.get("enabled") is False and serial not in self.stopped:
                self.stopped.add(serial)
                changed.append(serial)
            elif b.get("enabled") is True and serial in self.stopped:
                self.stopped.discard(serial)
                changed.append(serial)
        try:
            if changed:
                with open(SERVERS_FILE, "w") as f:
                    f.write("# serial = rtl_tcp | spyserver | adsb | rtl433 | sonde | ais (what serves the dongle; the default is rtl_tcp)\n")
                    for s_, v in sorted(self.servers.items()):
                        f.write(f"{s_} = {v}\n")
                with open(STOPPED_FILE, "w") as f:
                    f.write("# serial = stopped (not served until started from RADIMCOM or removed here)\n")
                    for s_ in sorted(self.stopped):
                        f.write(f"{s_} = stopped\n")
                log(f"boot state of the profiles applied: {', '.join(sorted(set(changed)))}")
            with open(BOOT_FILE, "w") as f:
                f.write(boot + "\n")
        except OSError as e:
            log(f"cannot save the boot state: {e}")
        return sorted(set(changed))

    def check_spy_port(self, serial, profiles):
        """ValueError when the SPY Server port chosen for a dongle is taken by something else of this server."""
        port = (profiles[serial].get("spy") or {}).get("port")
        if not port:
            return
        off = int(self.cfg["SPY_PORT_OFFSET"])
        used = {int(self.cfg["HTTP_PORT"]), ADSB_SBS_PORT, 30005, AIS_TCP_PORT} | set(self.ports.values())
        used |= {(profiles.get(s) or {}).get("spy", {}).get("port") or p + off for s, p in self.ports.items() if s != serial}
        if port in used:
            raise ValueError(f"port {port} is already used on this server")

    def spy_port(self, serial, port):
        """Port of the SPY Server of a dongle: the one it runs on, else the profile's, else rtl_tcp port + offset."""
        if serial in self.procs and serial in self.spy_ports:
            return self.spy_ports[serial]
        own = ((self.profiles.get(serial) or {}).get("spy") or {}).get("port")
        return own or port + int(self.cfg["SPY_PORT_OFFSET"])

    def set_profile(self, serial, profile):
        """POST /profile: the profile of one dongle (null = remove it); saved atomically in profiles.json."""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", serial):
            return 400, {"error": "bad serial"}
        with self.lock:
            profiles = dict(self.profiles)
            if profile is None:
                profiles.pop(serial, None)
            else:
                try:
                    profiles[serial] = clean_profile(profile, profiles.get(serial))
                    self.check_spy_port(serial, profiles)
                except ValueError as e:
                    return 400, {"error": str(e)}
            try:
                os.makedirs(CONF_DIR, exist_ok=True)
                tmp = PROFILES_FILE + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(profiles, f, indent=1, sort_keys=True)
                os.replace(tmp, PROFILES_FILE)
            except OSError as e:
                return 500, {"error": f"cannot save {PROFILES_FILE}: {e}"}
            self.profiles = profiles
        log(f"{serial}: profile {'removed' if profile is None else 'saved'}")
        return 200, {"ok": True, "profile": profiles.get(serial)}

    def dongle_list(self):
        """GET /dongles.json: the scanned dongles, each with its profile (1.8+) when it has one and
        "spyserver_installed" (1.9: whether this server can serve it by SPY Server)."""
        spy = self.spy_available()
        with self.lock:
            return [dict(d, spyserver_installed=spy, adsb_installed=self.adsb_available(), rtl433_installed=self.ism_available(),
                         sonde_installed=self.sonde_available(), ais_installed=self.ais_available(),
                         **({"profile": self.profiles[d["serial"]]}
                                                       if d.get("serial") in self.profiles else {}))
                    for d in self.state]

    def server_of(self, serial):
        return self.servers.get(serial, "rtl_tcp")

    def spy_engine(self, serial):
        return ((self.profiles.get(serial) or {}).get("spy") or {}).get("engine") or "airspy"

    @staticmethod
    def own_possible():
        """RADIMCOM's own SpyServer can run here: 4 cores (a Pi 1 is far too slow) and python3-scipy."""
        if not hasattr(Manager, "_own_possible"):
            Manager._own_possible = (os.cpu_count() or 1) >= 4 and importlib.util.find_spec("scipy") is not None
        return Manager._own_possible

    def own_ready(self):
        return self.own_possible() and all(os.path.isfile(os.path.join(OWN_DIR, n)) for n in OWN_FILES)

    def spy_available(self, serial=None):
        """Whether the SPY Server chosen for a dongle can run (no serial: any of the two)."""
        airspy = os.access(self.cfg["SPYSERVER"], os.X_OK)
        if serial is None:
            return airspy or self.own_ready()
        return self.own_ready() if self.spy_engine(serial) == "radimcom" else airspy

    def spy_files(self, files):
        """POST /spyfiles: stores the files of RADIMCOM's own SpyServer next to this program."""
        if self.cfg["UPDATE"] != "1":
            return 403, {"error": "updates are off (UPDATE=0 in /etc/rtltcp/rtltcp.conf)"}
        if not isinstance(files, dict) or not set(OWN_FILES) <= set(files) <= set(OWN_FILES + OWN_EXTRA) \
                or not all(isinstance(c, str) and len(c) <= OWN_FILE_MAX for c in files.values()):
            return 400, {"error": "files must be " + ", ".join(OWN_FILES)}
        changed = []
        try:
            # compact.py and community_tunnel.py first, so that nothing that starts meanwhile imports a half-updated set
            for name in sorted(files, key=lambda n: n not in OWN_EXTRA):
                compile(files[name], name, "exec")
                path = os.path.join(OWN_DIR, name)
                old = None
                if os.path.isfile(path):
                    with open(path, encoding="utf-8") as f:
                        old = f.read()
                if old != files[name].replace("\r\n", "\n"):
                    with open(path + ".new", "w", encoding="utf-8", newline="\n") as f:
                        f.write(files[name])
                    os.replace(path + ".new", path)
                    changed.append(name)
        except SyntaxError as e:
            return 400, {"error": f"syntax error: {e}"}
        except OSError as e:
            return 500, {"error": f"cannot save the SpyServer files: {e}"}
        if changed:
            log("SpyServer files updated: " + ", ".join(changed))
            self.spy_reload()
        return 200, {"ok": True, "changed": changed, "own": self.own_ready()}

    def spy_reload(self):
        """After ALL files are stored: the running own SpyServers hold the old modules (e.g. no COMPACT), restart them;
        tick() starts them again at once with the new files."""
        for s in list(self.procs):
            if self.server_of(s) == "spyserver" and self.spy_engine(s) == "radimcom":
                self.stop(s, "SpyServer files updated")
                self.started.pop(s, None)

    def own_config(self, serial, port):
        """The config file of spyshare_pi.py for one dongle (only checked values of the profile)."""
        prof = self.profiles.get(serial) or {}
        spy, ant = prof.get("spy") or {}, prof.get("antenna") or {}
        fmin, fmax = spy.get("fmin_hz") or 0, spy.get("fmax_hz") or 0
        center = spy.get("center_hz") or 100e6
        center = min(max(center, fmin), fmax or center)
        cfg = {"serial": serial, "lib": self.rtl_lib_dir(), "port": port,
               "sample_rate": prof.get("bandwidth_hz") or int(self.cfg["SPY_RATE"]), "center_hz": center, "gain": "auto",
               "ppm": prof.get("ppm") or 0, "status": os.path.join(OWN_RUN, f"{serial}.status.json"),
               "spyshare": {"port": port, "control": bool(spy.get("control", True)), "gain": bool(spy.get("gain")),
                            "list": bool(spy.get("list")),
                            "max_clients": spy.get("max_clients") or int(self.cfg["SPY_CLIENTS"]),
                            "max_bw": spy.get("max_bw") or 0, "fmin_mhz": fmin / 1e6, "fmax_mhz": fmax / 1e6,
                            "antenna": spy.get("antenna") or ant.get("name") or str(ant.get("type") or "").replace("_", " "),
                            "description": spy.get("description") or ""},
               "station": {}}
        if spy.get("community"):                        # 1.5.5: never in the public directory, strangers are turned away
            cfg["spyshare"].update(community=True, list=False)
            cfg["key"] = self.own_keys[serial] = os.urandom(16).hex()
        os.makedirs(OWN_RUN, exist_ok=True)
        path = os.path.join(OWN_RUN, f"{serial}.json")
        with open(path, "w") as f:
            json.dump(cfg, f)
        return path

    def community_dongles(self):
        """1.5.5: the dongles the members may listen to: [(serial, port, running, state of its SpyServer, key)]."""
        with self.lock:
            state = [dict(d) for d in self.state]
        out = []
        for d in state:
            s = d.get("serial")
            spy = (self.profiles.get(s) or {}).get("spy") or {}
            if not s or d.get("server") != "spyserver" or not spy.get("community") or self.spy_engine(s) != "radimcom":
                continue
            try:
                with open(os.path.join(OWN_RUN, f"{s}.status.json")) as f:
                    st = json.load(f)
            except (OSError, ValueError):
                st = {}
            out.append((s, d.get("port"), bool(d.get("running")), st, self.own_keys.get(s, "")))
        return out

    def own_stats(self, serial, running):
        """State and client table of the own SpyServer of a dongle for status.json."""
        if not running:
            return None
        try:
            with open(os.path.join(OWN_RUN, f"{serial}.status.json")) as f:
                s = json.load(f)
        except (OSError, ValueError):
            return None
        return {k: s.get(k) for k in ("listening", "clients", "center_hz", "fs", "max_clients", "fft_cpu", "error")}

    def adsb_available(self):
        return os.access(self.cfg["ADSB_BIN"], os.X_OK)

    def adsb_stats(self, serial, running):
        """The state of the ADS-B decoder of a dongle from its aircraft.json / stats.json (in RAM, written every 2 s by
        readsb), at most once per 2 s (status.json may be asked by several pages)."""
        now = time.monotonic()
        c = self.dec_cache.get(serial)
        if c and now - c[0] < 2:
            return c[1]
        d = os.path.join(ADSB_DIR, serial)
        out = {"state": "running" if running else "starting" if serial in self.procs else "stopped",
               "since": self.started.get(serial), "sbs_port": ADSB_SBS_PORT, "beast_port": ADSB_BEAST_PORT,
               "gain": (self.profiles.get(serial, {}).get("adsb") or {}).get("gain", ADSB_GAIN_DEFAULT),
               "log": list(self.dec_log.get(serial, []))}
        try:
            with open(os.path.join(d, "aircraft.json")) as f:
                ac = json.load(f)
            lst = [a for a in ac.get("aircraft") or [] if isinstance(a, dict)]
            out["messages"] = ac.get("messages")
            out["aircraft"] = sum(1 for a in lst if (a.get("seen") or 0) < 60)
            out["with_pos"] = sum(1 for a in lst if a.get("seen_pos") is not None and a["seen_pos"] < 60)
            lst.sort(key=lambda a: a.get("seen") or 0)
            out["recent"] = [[str(a.get("hex") or "").upper()[:7], str(a.get("flight") or "").strip()[:8],
                              a.get("alt_baro", a.get("altitude")), a.get("gs", a.get("speed")), a.get("lat"),
                              a.get("lon"), a.get("rssi"),
                              round(a.get("seen") or 0)] for a in lst[:ADSB_RECENT]]
        except (OSError, ValueError, TypeError):
            pass
        msgs = out.get("messages")
        prev = self.dec_rate.get(serial)
        if isinstance(msgs, (int, float)):
            # messages per second from the total of aircraft.json between two reads (the same for every decoder)
            if prev and now - prev[0] >= 1.5 and msgs >= prev[1]:
                r = (msgs - prev[1]) / (now - prev[0])
                out["rate"] = round(r if prev[2] is None else 0.5 * prev[2] + 0.5 * r, 1)
                self.dec_rate[serial] = (now, msgs, out["rate"])
            elif prev:
                out["rate"] = prev[2]
            else:
                self.dec_rate[serial] = (now, msgs, None)
        try:
            with open(os.path.join(d, "stats.json")) as f:
                st = json.load(f)
            # the first period with messages: last1min is often still empty (dump1090-mutability fills it per minute)
            blocks = [st.get(k) for k in ("last1min", "last5min", "last15min", "total") if isinstance(st.get(k), dict)]
            def accepted(b):
                acc = (b.get("local") or {}).get("accepted")
                return sum(x for x in acc if isinstance(x, int)) if isinstance(acc, list) else 0
            m1 = next((b for b in blocks if accepted(b)), blocks[0] if blocks else {})
            loc = m1.get("local") or {}
            span = max(1.0, (m1.get("end") or 0) - (m1.get("start") or 0)) if m1.get("end") else 60.0
            for k in ("signal", "noise", "peak_signal"):
                if isinstance(loc.get(k), (int, float)):
                    out[k] = round(loc[k], 1)
            if isinstance(loc.get("strong_signals"), int):
                out["strong"] = loc["strong_signals"]
            if isinstance(loc.get("samples_dropped"), int):
                out["dropped"] = loc["samples_dropped"]           # the decoder did not keep up (CPU, USB)
            out["accepted"] = accepted(m1)
            cpu = m1.get("cpu") or {}
            ms = sum(v for v in cpu.values() if isinstance(v, (int, float)))
            if ms:
                out["cpu_pct"] = round(ms / span / 10, 1)        # ms of CPU per s of time -> % of one core
        except (OSError, ValueError, TypeError):
            pass
        self.dec_cache[serial] = (now, out)
        return out

    # ---------- ISM decoder (rtl_433), 1.4.1; 1.4.3: merging and filters of ism.py ----------
    def ism_available(self):
        return os.access(self.cfg["RTL433"], os.X_OK)

    def ism_cmd(self, serial):
        """The command line of rtl_433 for a dongle: only values checked by clean_profile go into it (no free arguments).
        The options are those of ism.py of RADIMCOM: -C si (SI units), -M level / protocol, -Y autolevel at 868 MHz."""
        prof = self.profiles.get(serial, {})
        im = prof.get("ism") or {}
        freq, autolevel = ISM_PRESETS.get(str(im.get("preset") or "433.92"), ISM_PRESETS["433.92"])
        rate = im.get("rate") if im.get("rate") in ISM_RATES else 250000
        gain = im.get("gain", ISM_GAIN_DEFAULT)
        cmd = ["nice", "-n", "10", self.cfg["RTL433"], "-c", "0", "-d", ":" + serial, "-f", str(freq), "-s", str(rate),
               "-g", "0" if gain is None or gain < 0 else "%g" % gain, "-p", str(int(prof.get("ppm") or 0)),
               "-F", "json", "-M", "time:off", "-M", "level", "-M", "protocol", "-C", "si"]
        if autolevel:                                  # FSK devices at 868 MHz: ism.py found more of them this way
            cmd += ["-Y", "autolevel"]
        if im.get("raw"):                              # the pulse analyzer: packages no decoder read (RAW rows)
            cmd += ["-A"]
        return cmd

    def _ism_reader(self, serial, p):
        """Reads the lines of one rtl_433: a JSON line is a message, an analyzer block is a RAW package, the rest is log."""
        q = self.dec_log.setdefault(serial, collections.deque(maxlen=5))
        block = None
        try:
            for line in p.stdout:
                line = line.strip()
                if not line:
                    continue
                if line.startswith("{"):
                    try:
                        self.ism_add(serial, json.loads(line))
                        continue
                    except ValueError:
                        pass
                if _AN_START.match(line):
                    self.ism_raw_block(serial, block)
                    block = {"mod": line.split()[1]}
                    continue
                if block is not None:
                    for key, rx in (("count", _AN_COUNT), ("level", _AN_LEVEL), ("foff", _AN_FREQ), ("guess", _AN_GUESS),
                                    ("view", _AN_VIEW), ("flex", _AN_FLEX)):
                        m = rx.match(line)
                        if m and key not in block:
                            block[key] = m.groups()
                            break
                    else:
                        continue                         # another line of the analyzer: not for the log
                    if "flex" in block:                  # the last line of a block
                        self.ism_raw_block(serial, block)
                        block = None
                    continue
                q.append(line[:200])
        except (OSError, ValueError):
            pass

    def ism_add(self, serial, j):
        """One message of rtl_433 into the rows of its dongle: the merging of ism.py _handle (the same packet read by two
        decoders = one row "A / B"; the same message of a device again = one row with a count; a meter = one row an hour)."""
        if not isinstance(j, dict) or not j.get("model"):
            return
        self.mqtt.ism(serial, j)
        if self.community.active:
            self.community.ism(serial, j)
        now = time.time()
        with self.ism_lock:
            st = self.ism.get(serial)
            if st is None:
                return
            mhz = j.get("freq") if j.get("freq") is not None else j.get("freq1")
            rssi, snr = j.get("rssi"), j.get("snr")
            st["decoded"].append((now, rssi, snr, mhz))                   # for the RAW rows: this package was read
            if st["min_snr"] and isinstance(snr, (int, float)) and snr < st["min_snr"]:
                st["filtered"] += 1                                       # most likely noise read as a device
                return
            freq_hz = int(round(float(mhz) * 1e6)) if isinstance(mhz, (int, float)) else st["start_hz"]
            model = ism_clean(j["model"])[:48]
            dev_id = "" if j.get("id") is None else ism_clean(j["id"])[:24]
            channel = "" if j.get("channel") is None else ism_clean(j["channel"])[:12]
            text = ism_text(j)
            fields = ism_fields(j)
            pkt = [mhz, rssi, snr]                                        # equal for every decoder that read the same packet
            meter = model.startswith("Wireless-MBus")
            window = ISM_METER_S if meter else ISM_REPEAT_S
            names = st["aliases"].get(model, set([model]))
            row = None
            again = False
            for r in reversed(st["ring"]):                                # the latest activity last
                if now - r["last"] > max(window, ISM_SAME_PACKET_S):
                    continue
                if now - r["last"] < ISM_SAME_PACKET_S and pkt == r.get("pkt") and None not in pkt and not meter \
                        and r["dev_id"] == dev_id and not any(x.startswith("Wireless-MBus") for x in r["models"]):
                    if model not in r["models"]:
                        r["models"].append(model)                         # another decoder of rtl_433 read the same packet
                        r["model"] = " / ".join(r["models"])
                        group = set(r["models"])
                        for x in r["models"]:
                            group |= st["aliases"].get(x, set())
                        for x in group:
                            st["aliases"][x] = group                      # later packets of either name join the same row
                        st["seq"] += 1
                        r["u"] = st["seq"]
                    row, again = r, True
                    st["dups"] += 1
                    break
                if names.intersection(r["models"]) and (r["dev_id"], r["channel"]) == (dev_id, channel) \
                        and (meter or r["text"] == text):
                    r["n"] += 1                                           # the device repeats its message
                    r["last"] = now
                    r["pkt"] = pkt
                    r["rssi"], r["snr"] = rssi, snr
                    if meter:                                             # a meter: one row per meter, its latest message
                        r["text"], r["freq_hz"], r["fields"] = text, freq_hz, fields
                    st["seq"] += 1
                    r["u"] = st["seq"]
                    st["ring"].remove(r)                                  # the newest activity last
                    st["ring"].append(r)
                    row = r
                    break
            if row is None:
                st["seq"] += 1
                st["rid"] += 1
                row = {"id": st["rid"], "u": st["seq"], "time": round(now, 1), "last": now, "n": 1, "freq_hz": freq_hz,
                       "model": model, "models": [model], "pkt": pkt, "dev_id": dev_id, "channel": channel, "text": text,
                       "fields": fields, "mod": ism_clean(j.get("mod", ""))[:8], "rssi": rssi, "snr": snr,
                       "protocol": j.get("protocol"), "mic": ism_clean(j.get("mic", ""))[:8]}
                st["ring"].append(row)
            if again:
                return
            st["total"] += 1
            st["stamps"].append(now)
            st["models"][model] = st["models"].get(model, 0) + 1
            key = model + "|" + dev_id + "|" + channel
            dv = st["devs"].get(key)
            if dv is None:
                if len(st["devs"]) >= 300:                                # the one not heard for the longest time goes
                    del st["devs"][min(st["devs"], key=lambda k: st["devs"][k]["t"])]
                dv = st["devs"][key] = {"m": model, "id": dev_id, "ch": channel, "c": 0, "t": now, "first": round(now, 1)}
            dv["c"] += 1
            dv["t"] = now
            dv["f"] = fields
            dv["rssi"], dv["snr"] = rssi, snr
            for k in ("rssi", "snr", "noise"):
                if isinstance(j.get(k), (int, float)) and not isinstance(j.get(k), bool):
                    st["level"][k] = (st["level"].get(k) or [])[-19:] + [float(j[k])]

    def ism_raw_block(self, serial, b):
        """An analyzer block (-A): kept ISM_RAW_WAIT_S for a decoded message of the same package, then a RAW row."""
        if not b or "count" not in b or int(b["count"][0]) < ISM_RAW_MIN_PULSES:
            return
        with self.ism_lock:
            st = self.ism.get(serial)
            if st is not None:
                st["pending"].append((time.time(), b))
        self.ism_raw_flush(serial)

    def ism_raw_flush(self, serial):
        now = time.time()
        with self.ism_lock:
            st = self.ism.get(serial)
            if not st or not st["pending"]:
                return
            while st["pending"] and now - st["pending"][0][0] >= ISM_RAW_WAIT_S:
                t, b = st["pending"].pop(0)
                if not self._ism_decoded(st, t, b):
                    self._ism_raw_row(st, b, now)

    @staticmethod
    def _ism_decoded(st, t, b):
        """Same level (OOK), or the same frequency at the same time (FSK: the analyzer measures the level otherwise)."""
        rssi, snr = (float(b["level"][0]), float(b["level"][1])) if "level" in b else (None, None)
        hz = st["start_hz"] + float(b["foff"][0]) * 1e3 if "foff" in b else None
        for td, r, s2, mhz in list(st["decoded"]):
            if abs(td - t) >= ISM_RAW_WAIT_S + 1:
                continue
            if rssi is not None and isinstance(r, (int, float)) and isinstance(s2, (int, float)) \
                    and abs(float(r) - rssi) < 0.06 and abs(float(s2) - snr) < 0.06:
                return True
            if hz is not None and isinstance(mhz, (int, float)) and abs(mhz * 1e6 - hz) <= ISM_RAW_SAME_HZ:
                return True
        return False

    @staticmethod
    def _ism_raw_row(st, b, now):
        """A package of pulses no decoder read (ism.py _handle_raw; a signal marked with a name is a PC feature)."""
        pulses, width = int(b["count"][0]), float(b["count"][1])
        rssi, snr = (float(b["level"][0]), float(b["level"][1])) if "level" in b else (None, None)
        foff = float(b["foff"][0]) * 1e3 if "foff" in b else 0.0
        guess = ism_clean(b["guess"][0])[:40] if "guess" in b else "?"
        text = " · ".join([guess, "%d pulses" % pulses, "%g ms" % width])
        freq_hz = int(round(st["start_hz"] + foff))
        view = b["view"][0] if "view" in b else ""
        flex = ism_clean(b["flex"][0])[:200] if "flex" in b else ""
        st["raw_n"] += 1
        for r in reversed(st["ring"]):
            if r.get("raw") and now - r["last"] < ISM_RAW_MERGE_S and r["guess"] == guess \
                    and abs(r["freq_hz"] - freq_hz) <= ISM_RAW_MERGE_HZ:
                r["n"] += 1                                    # an unknown transmitter (or interference) that keeps sending
                r["last"] = now
                r.update(text=text, rssi=rssi, snr=snr, pulses=pulses, view=view or r["view"], flex=flex or r["flex"])
                st["seq"] += 1
                r["u"] = st["seq"]
                st["ring"].remove(r)
                st["ring"].append(r)
                return
        st["seq"] += 1
        st["rid"] += 1
        st["ring"].append({"id": st["rid"], "u": st["seq"], "time": round(now, 1), "last": now, "n": 1, "freq_hz": freq_hz,
                           "model": "RAW", "models": ["RAW"], "guess": guess, "pkt": None, "dev_id": "", "channel": "",
                           "text": text, "fields": {}, "mod": b.get("mod", ""), "rssi": rssi, "snr": snr, "protocol": None,
                           "mic": "", "raw": True, "view": view, "flex": flex, "pulses": pulses})

    def ism_begin(self, serial):
        im = (self.profiles.get(serial, {}).get("ism") or {})
        with self.ism_lock:
            self.ism[serial] = {"seq": 0, "rid": 0, "total": 0, "dups": 0, "filtered": 0, "raw_n": 0,
                                "ring": collections.deque(maxlen=ISM_RING), "stamps": collections.deque(maxlen=3000),
                                "models": {}, "devs": {}, "level": {}, "aliases": {}, "pending": [],
                                "decoded": collections.deque(maxlen=60), "t0": time.time(),
                                "start_hz": ISM_PRESETS.get(str(im.get("preset") or "433.92"), ISM_PRESETS["433.92"])[0],
                                "min_snr": float(im.get("min_snr") or 0), "raw": bool(im.get("raw"))}

    def proc_cpu(self, p):
        """CPU of a process in % of one core since the last call (from /proc/<pid>/stat), None when not known."""
        try:
            f = read(f"/proc/{p.pid}/stat").rsplit(")", 1)[1].split()
            ticks = int(f[11]) + int(f[12])                       # utime + stime
        except (IndexError, ValueError, AttributeError):
            return None
        now = time.monotonic()
        prev = self.cpu_prev.get(p.pid)
        if len(self.cpu_prev) > 40:
            self.cpu_prev.clear()
        self.cpu_prev[p.pid] = (now, ticks)
        if not prev or now - prev[0] < 0.5:
            return None
        hz = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        return round(100.0 * (ticks - prev[1]) / hz / (now - prev[0]), 1)

    @staticmethod
    def _ism_public(row):
        """A row for status.json / GET /decoder/messages (the pair of the last packet is internal)."""
        return {k: v for k, v in row.items() if k != "pkt"}

    def ism_stats(self, serial, running):
        """The state of the ISM decoder of a dongle for status.json: counters, level, the last rows and devices."""
        im = (self.profiles.get(serial, {}).get("ism") or {})
        out = {"state": "running" if running else "starting" if serial in self.procs else "stopped",
               "since": self.started.get(serial), "preset": im.get("preset", "433.92"), "rate": im.get("rate", 250000),
               "gain": im.get("gain", ISM_GAIN_DEFAULT), "min_snr": im.get("min_snr", 0), "raw": bool(im.get("raw")),
               "log": list(self.dec_log.get(serial, []))}
        p = self.procs.get(serial)
        if p is not None and p.poll() is None:
            c = self.proc_cpu(p)
            if c is not None:
                out["cpu_pct"] = c
        self.ism_raw_flush(serial)
        now = time.time()
        with self.ism_lock:
            st = self.ism.get(serial)
            if st:
                out["messages"] = st["total"]
                out["repeats"] = sum(r["n"] - 1 for r in st["ring"])
                out["duplicates"] = st["dups"]
                out["filtered"] = st["filtered"]
                out["raw_packages"] = st["raw_n"]
                out["per_min"] = sum(1 for t in st["stamps"] if now - t <= 60)
                out["devices"] = len(st["devs"])
                out["models"] = len(st["models"])
                out["top_models"] = sorted(st["models"].items(), key=lambda x: -x[1])[:5]
                for k in ("rssi", "snr", "noise"):
                    v = st["level"].get(k)
                    if v:
                        out[k] = round(sum(v) / len(v), 1)
                out["recent"] = [self._ism_public(r) for r in list(st["ring"])[-ISM_RECENT:][::-1]]
                out["devs"] = [dict(v, t=round(v["t"], 1)) for v in sorted(st["devs"].values(), key=lambda x: -x["t"])[:ISM_DEVICES]]
        return out

    def ism_messages(self, serial, since):
        """GET /decoder/messages: the rows new or changed after number "since" (at most ISM_RING), oldest first."""
        self.ism_raw_flush(serial)
        with self.ism_lock:
            st = self.ism.get(serial)
            if not st:
                return 404, {"error": "no ISM decoder state for this dongle"}
            return 200, {"serial": serial, "seq": st["seq"],
                         "messages": sorted((self._ism_public(r) for r in st["ring"] if r["u"] > since), key=lambda r: r["u"])}

    def adsb_cmd(self, serial):
        prof = self.profiles.get(serial, {})
        gain = (prof.get("adsb") or {}).get("gain", ADSB_GAIN_DEFAULT)
        d = os.path.join(ADSB_DIR, serial)
        os.makedirs(d, exist_ok=True)
        exe = self.cfg["ADSB_BIN"]
        dev = (["--device-type", "rtlsdr", "--device", serial] if "readsb" in os.path.basename(exe)
               else ["--device-index", serial, "--net-http-port", "0"])   # dump1090-mutability: serial; no web page
        return ["nice", "-n", "10", exe] + dev + [
                "--gain", f"{gain:g}", "--ppm", str(int(prof.get("ppm") or 0)), "--quiet",
                "--net", "--net-ri-port", "0", "--net-ro-port", "0", "--net-bi-port", "0",
                "--net-sbs-port", str(ADSB_SBS_PORT), "--net-bo-port", str(ADSB_BEAST_PORT),
                "--write-json", d, "--write-json-every", "2"]

    def _dec_reader(self, serial, p):
        q = self.dec_log.setdefault(serial, collections.deque(maxlen=5))
        try:
            for line in p.stdout:
                line = line.strip()
                if line:
                    q.append(line[:200])
        except (OSError, ValueError):
            pass

    def set_server(self, serial, server):
        """POST /server: rtl_tcp, spyserver or adsb (2.3) for one dongle; saved in servers.conf, applied at once."""
        if server not in SERVERS:
            return 400, {"error": "server must be rtl_tcp, spyserver, adsb, rtl433, sonde or ais"}
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", serial):
            return 400, {"error": "bad serial"}
        if server == "spyserver" and not self.spy_available(serial):
            return 409, {"error": f"spyserver is not installed ({self.cfg['SPYSERVER']}): "
                                  "run SPYSERVER=1 sudo -E bash install_rtltcp.sh"}
        if server == "adsb" and not self.adsb_available():
            return 409, {"error": "the ADS-B decoder is not installed: INSTALL ADS-B in RADIMCOM"}
        if server == "rtl433" and not self.ism_available():
            return 409, {"error": "the ISM decoder (rtl_433) is not installed: INSTALL ISM in RADIMCOM"}
        if server == "sonde" and not self.sonde_available():
            return 409, {"error": "the radiosonde decoder is not installed: run rpi/build_sonde_pi.sh on the server"}
        if server == "ais":
            if not self.ais_available():
                return 409, {"error": "the AIS decoder is not installed: sudo apt-get install rtl-ais on the server"}
            other = [k for k, v in self.servers.items() if v == "ais" and k != serial]
            if other:
                return 409, {"error": f"{other[0]} runs the AIS decoder already (one per server: port {AIS_TCP_PORT})"}
        if server == "adsb":
            other = [k for k, v in self.servers.items() if v == "adsb" and k != serial]
            if other:
                return 409, {"error": f"{other[0]} runs the ADS-B decoder already (one per server: ports 30003 / 30005)"}
        if self.server_of(serial) == server:
            return 200, {"ok": True, "server": server}
        self.servers[serial] = server
        try:
            with open(SERVERS_FILE, "w") as f:
                f.write("# serial = rtl_tcp | spyserver | adsb | rtl433 | sonde | ais (what serves the dongle; the default is rtl_tcp)\n")
                for s_, v in sorted(self.servers.items()):
                    f.write(f"{s_} = {v}\n")
        except OSError as e:
            return 500, {"error": f"cannot save {SERVERS_FILE}: {e}"}
        log(f"{serial}: served by {server} from now on")
        self.stop(serial, f"switching to {server}")
        self.started.pop(serial, None)
        return 200, {"ok": True, "server": server}

    def rtl_lib_dir(self):
        return os.path.join(os.path.dirname(os.path.dirname(self.cfg["RTL_TCP"])), "lib")

    def spy_config(self, serial, port):
        """spyserver config of one dongle: the template with our device, port and rate lines."""
        index = rtl_index(serial, self.rtl_lib_dir())
        if index is None:
            raise RuntimeError(f"librtlsdr does not see {serial}")
        own = {"bind_host": self.cfg["BIND"], "bind_port": str(port), "device_type": "RTL-SDR",
               "device_serial": str(index), "device_sample_rate": self.cfg["SPY_RATE"],
               "maximum_clients": self.cfg["SPY_CLIENTS"], "list_in_directory": "0", "allow_control": "1"}
        prof = self.profiles.get(serial) or {}
        spy = prof.get("spy")
        if spy:                             # SPY Server settings of the profile (1.4.4); empty = the template's
            ant = prof.get("antenna") or {}
            own.update({"allow_control": "1" if spy.get("control") else "0",
                        "list_in_directory": "1" if spy.get("list") else "0"})
            extra = {"maximum_clients": spy.get("max_clients"), "maximum_bandwidth": spy.get("max_bw"),
                     "minimum_frequency": spy.get("fmin_hz"), "maximum_frequency": spy.get("fmax_hz"),
                     "antenna_type": spy.get("antenna") or ant.get("name") or str(ant.get("type") or "").replace("_", " "),
                     "general_description": spy.get("description")}
            own.update({k: str(int(v)) if isinstance(v, (int, float)) else v
                        for k, v in extra.items() if v not in (None, "") and (v or k.endswith("frequency"))})
        lines = []
        try:
            with open(SPY_TEMPLATE) as f:
                for line in f:
                    key = line.split("=", 1)[0].strip()
                    if not line.lstrip().startswith("#") and key in own:
                        continue
                    lines.append(line.rstrip("\n"))
        except OSError:
            pass
        lines += [f"{k} = {v}" for k, v in own.items()]
        os.makedirs(SPY_DIR, exist_ok=True)
        path = os.path.join(SPY_DIR, f"{serial}.config")
        with open(path, "w") as f:
            f.write("# written by rtltcp-manager, edit /etc/rtltcp/spyserver.template instead\n"
                    + "\n".join(lines) + "\n")
        return path

    def port_for(self, serial):
        if serial not in self.ports:
            used = set(self.ports.values()) | {int(self.cfg["HTTP_PORT"])}
            p = int(self.cfg["FIRST_PORT"])
            while p in used:
                p += 1
            self.ports[serial] = p
            os.makedirs(CONF_DIR, exist_ok=True)
            with open(PORTS_FILE, "w") as f:
                f.write("# serial = TCP port of its rtl_tcp (edit and restart rtltcp-manager to change)\n")
                for s, pp in sorted(self.ports.items(), key=lambda x: x[1]):
                    f.write(f"{s} = {pp}\n")
            log(f"new dongle {serial}: port {p}")
        return self.ports[serial]

    # ---------- AIS decoder (1.4.9) ----------
    def ais_available(self):
        return os.access(self.cfg["AIS_BIN"], os.X_OK)

    def ais_start(self, serial):
        prof = self.profiles.get(serial) or {}
        gain = (prof.get("ais") or {}).get("gain", AIS_GAIN_DEFAULT)
        # -n: the sentences on stderr (read here); its own UDP output goes to the discard port of this Pi
        cmd = ["nice", "-n", "10", self.cfg["AIS_BIN"], "-d", serial, "-p", str(int(prof.get("ppm") or 0)), "-n",
               "-h", "127.0.0.1", "-P", "9"] + (["-g", f"{gain:g}"] if gain >= 0 else [])

        def limit():
            try:
                import resource
                resource.setrlimit(resource.RLIMIT_AS, (AIS_MEM_MB << 20, AIS_MEM_MB << 20))
            except (ImportError, ValueError, OSError):
                pass
        if self.nmea is None:
            try:
                self.nmea = NmeaServer(AIS_TCP_PORT, self.cfg["BIND"])
            except OSError as e:
                log(f"ais: cannot listen on port {AIS_TCP_PORT}: {e}")
        st = self.ais.setdefault(serial, {"seq": 0, "bad": 0, "ring": collections.deque(maxlen=AIS_RING), "ships": {},
                                          "types": collections.Counter(), "channels": collections.Counter(), "parts": {}})
        self.dec_log.get(serial, collections.deque()).clear()
        log("start: " + " ".join(cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                             universal_newlines=True, errors="replace", preexec_fn=limit)
        self.procs[serial] = p
        threading.Thread(target=self._ais_reader, args=(serial, p, st), name=f"ais-{serial}", daemon=True).start()

    def _ais_reader(self, serial, p, st):
        q = self.dec_log.setdefault(serial, collections.deque(maxlen=5))
        try:
            for line in p.stderr:
                line = line.strip()
                if line.startswith("!AIVD"):
                    try:
                        self.ais_sentence(serial, st, line)
                    except (ValueError, IndexError):
                        st["bad"] += 1
                elif line and not line.startswith("Level on"):
                    q.append(line[:200])
        except (OSError, ValueError):
            pass

    def ais_sentence(self, serial, st, line):
        """One !AIVDM sentence: to the TCP clients as it is; a whole message (of 1 or more sentences) -> record."""
        body, _, check = line[1:].partition("*")
        cs = 0
        for c in body:
            cs ^= ord(c)
        if int(check[:2], 16) != cs:
            raise ValueError("checksum")
        if self.nmea is not None:
            self.nmea.send(line)
        _, total, num, seq, channel, payload, fill = body.split(",")
        nmea = [line]
        if int(total) > 1:
            key = (seq, channel)
            if int(num) == 1:
                st["parts"][key] = ([payload], [line])
                return
            have = st["parts"].get(key)
            if not have or len(have[0]) != int(num) - 1:
                return                                  # a part is missing
            have[0].append(payload)
            have[1].append(line)
            if int(num) < int(total):
                return
            del st["parts"][key]
            payload, nmea = "".join(have[0]), have[1]
        rec = ais_record(payload, int(fill))
        if rec is None:
            return
        now = round(time.time(), 1)
        rec.update(time=now, channel=channel, nmea=nmea)
        with self.ism_lock:
            st["seq"] += 1
            rec["seq"] = st["seq"]
            st["ring"].append(rec)
            st["types"][str(rec["type"])] += 1
            st["channels"][channel] += 1
            ships = st["ships"]
            ship = ships.get(rec["mmsi"])
            if ship is None:
                if len(ships) >= AIS_SHIPS:
                    del ships[min(ships, key=lambda k: ships[k]["time"])]
                ship = ships[rec["mmsi"]] = {"mmsi": rec["mmsi"], "n": 0}
            ship.update({k: v for k, v in rec.items() if k not in ("nmea", "seq", "channel")})
            ship["n"] += 1
            out = dict(rec)
            if ship.get("name"):
                out["name"] = ship["name"]                # known from an earlier static message
        self.mqtt.ais(serial, out)

    def ais_stats(self, serial, running):
        st = self.ais.get(serial) or {}
        out = {"state": "running" if running else "starting" if serial in self.procs else "stopped",
               "since": self.started.get(serial), "port": AIS_TCP_PORT,
               "gain": ((self.profiles.get(serial) or {}).get("ais") or {}).get("gain", AIS_GAIN_DEFAULT),
               "clients": len(self.nmea.clients) if self.nmea is not None else 0,
               "log": list(self.dec_log.get(serial, []))}
        p = self.procs.get(serial)
        if p is not None and p.poll() is None:
            out["cpu_pct"] = self.proc_cpu(p.pid)
        with self.ism_lock:
            ships = st.get("ships", {})
            out.update(messages=st.get("seq", 0), bad=st.get("bad", 0), stations=len(ships),
                       channels=dict(st.get("channels", {})), types=dict(st.get("types", {})),
                       last=st["ring"][-1]["time"] if st.get("ring") else None,
                       ships=[dict(s) for s in sorted(ships.values(), key=lambda s: -s["time"])[:20]])
        return out

    def proc_cpu(self, pid):
        """CPU of one process (all its threads) in % of one core, from two reads of /proc at least 3 s apart."""
        now = time.monotonic()
        prev = self.cpu_prev.get(("ais", pid))
        if prev and now - prev[0] < 3:
            return prev[2]
        try:
            f = read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()
            ticks = int(f[11]) + int(f[12])
        except (IndexError, ValueError):
            return None
        pct = round(100.0 * (ticks - prev[1]) / os.sysconf("SC_CLK_TCK") / (now - prev[0]), 1) if prev else None
        self.cpu_prev[("ais", pid)] = (now, ticks, pct)
        return pct

    def ais_messages(self, serial, since):
        if self.server_of(serial) != "ais":
            return 404, {"error": f"no AIS decoder on {serial}"}
        st = self.ais.get(serial) or {}
        with self.ism_lock:
            seq = st.get("seq", 0)
            if since > seq:
                since = 0                       # the manager was restarted: all again
            messages = [m for m in st.get("ring", ()) if m["seq"] > since]
        return 200, {"ok": True, "seq": seq, "messages": messages}

    # ---------- radiosonde decoder (1.4.7) ----------
    def sonde_available(self):
        if not hasattr(Manager, "_sonde_ok"):
            Manager._sonde_ok = (os.cpu_count() or 1) >= 4 and all(importlib.util.find_spec(m) for m in ("numpy", "scipy"))
        return bool(Manager._sonde_ok and os.path.isfile(os.path.join(OWN_DIR, "sonde_pi.py"))
                    and os.path.isfile(os.path.join(OWN_DIR, "sonde_ext.py")) and os.access(os.path.join(SONDE_DIR, "rs41mod"), os.X_OK))

    def sonde_start(self, serial):
        prof = self.profiles.get(serial) or {}
        so = prof.get("sonde") or {}
        cfg = {"serial": serial, "rtl_tcp": self.cfg["RTL_TCP"], "ppm": int(prof.get("ppm") or 0), "lib": SONDE_DIR,
               "gain": so.get("gain", SONDE_GAIN_DEFAULT), "types": so.get("types") or None,
               "freq_hz": so.get("freq_hz", 0), "max_channels": so.get("max_channels", 2)}
        os.makedirs(SONDE_RUN, exist_ok=True)
        path = os.path.join(SONDE_RUN, f"{serial}.json")
        with open(path, "w") as f:
            json.dump(cfg, f)

        def limit():
            try:
                import resource
                resource.setrlimit(resource.RLIMIT_AS, (SONDE_MEM_MB << 20, SONDE_MEM_MB << 20))
            except (ImportError, ValueError, OSError):
                pass
        cmd = ["nice", "-n", "10", sys.executable, os.path.join(OWN_DIR, "sonde_pi.py"), path]
        log("start: " + " ".join(cmd))
        st = self.sonde.setdefault(serial, {"seq": 0, "ring": collections.deque(maxlen=SONDE_RING), "sondes": {}})
        st["state"] = {}
        self.dec_log.get(serial, collections.deque()).clear()     # no error of an earlier start on the pages
        # its own process group: rtl_tcp and the decoder programs are its children, they end and are measured with it
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             universal_newlines=True, preexec_fn=limit, start_new_session=True,
                             env=dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MALLOC_ARENA_MAX="2"))
        self.procs[serial] = p
        threading.Thread(target=self._sonde_reader, args=(serial, p), name=f"sonde-{serial}", daemon=True).start()

    def _sonde_reader(self, serial, p):
        q = self.dec_log.setdefault(serial, collections.deque(maxlen=5))
        st = self.sonde[serial]
        try:
            for line in p.stdout:
                try:
                    j = json.loads(line) if line.startswith("{") else None
                except ValueError:
                    j = None
                if j is None:
                    if line.strip():
                        q.append(line.strip()[:200])
                    continue
                if isinstance(j.get("state"), dict):
                    st["state"] = j["state"]
                frame = j.get("frame")
                if isinstance(frame, dict):
                    frame["time"] = round(time.time(), 2)
                    with self.ism_lock:
                        st["seq"] += 1
                        frame["seq"] = st["seq"]
                        st["ring"].append(frame)
                        sondes = st["sondes"]
                        key = str(frame.get("serial") or f"{frame.get('type')}-{frame.get('freq_hz')}")
                        sondes[key] = frame
                        while len(sondes) > 20:
                            sondes.pop(min(sondes, key=lambda k: sondes[k]["time"]))
                    self.mqtt.sonde(serial, frame)
                    if self.community.active:
                        self.community.sonde(serial, frame)
        except (OSError, ValueError):
            pass

    def group_cpu(self, serial, p):
        """CPU of a decoder with its children (process group p.pid) in % of one core, from two reads of /proc."""
        now, ticks = time.monotonic(), 0
        prev = self.sonde_cpu.get(serial)
        if prev and now - prev[0] < 3:
            return prev[2]
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                f = read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()
                if int(f[2]) == p.pid:
                    ticks += sum(int(x) for x in f[11:15])   # with the decoders that ended
            except (IndexError, ValueError):
                pass
        pct = None
        if prev and prev[3] == p.pid:
            pct = max(0.0, round(100.0 * (ticks - prev[1]) / os.sysconf("SC_CLK_TCK") / (now - prev[0]), 1))
        self.sonde_cpu[serial] = (now, ticks, pct, p.pid)
        return pct

    def sonde_stats(self, serial, running):
        so = (self.profiles.get(serial) or {}).get("sonde") or {}
        st = self.sonde.get(serial) or {}
        out = {"state": "running" if running else "starting" if serial in self.procs else "stopped",
               "since": self.started.get(serial), "gain": so.get("gain", SONDE_GAIN_DEFAULT),
               "freq_hz": so.get("freq_hz", 0), "log": list(self.dec_log.get(serial, []))}
        out.update(st.get("state") or {})
        p = self.procs.get(serial)
        if p is not None and p.poll() is None:
            out["cpu_pct"] = self.group_cpu(serial, p)
        with self.ism_lock:
            out["messages"] = st.get("seq", 0)
            out["sondes"] = sorted(st.get("sondes", {}).values(), key=lambda f: -f["time"])[:8]
        return out

    def sonde_messages(self, serial, since):
        if self.server_of(serial) != "sonde":
            return 404, {"error": f"no radiosonde decoder on {serial}"}
        st = self.sonde.get(serial) or {}
        with self.ism_lock:
            seq = st.get("seq", 0)
            if since > seq:
                since = 0                       # the manager was restarted: all again
            frames = [f for f in st.get("ring", ()) if f["seq"] > since]
        return 200, {"ok": True, "seq": seq, "frames": frames}

    def start(self, serial, port):
        if self.server_of(serial) == "ais":
            self.started[serial] = time.time()
            try:
                self.ais_start(serial)
            except OSError as e:
                log(f"ais {serial}: {e}")
            return
        if self.server_of(serial) == "sonde":
            self.started[serial] = time.time()
            try:
                self.sonde_start(serial)
            except OSError as e:
                log(f"sonde {serial}: {e}")
            return
        if self.server_of(serial) == "adsb":
            self.started[serial] = time.time()
            try:
                cmd = self.adsb_cmd(serial)
            except OSError as e:
                log(f"adsb {serial}: {e}")
                return

            def limit():                        # in the child: at most ADSB_MEM_MB of address space
                try:
                    import resource
                    resource.setrlimit(resource.RLIMIT_AS, (ADSB_MEM_MB << 20, ADSB_MEM_MB << 20))
                except (ImportError, ValueError, OSError):
                    pass
            log("start: " + " ".join(cmd))
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 universal_newlines=True, preexec_fn=limit)
            self.procs[serial] = p
            self.dec_cache.pop(serial, None)
            threading.Thread(target=self._dec_reader, args=(serial, p), name=f"adsb-{serial}", daemon=True).start()
            return
        if self.server_of(serial) == "rtl433":
            self.started[serial] = time.time()
            try:
                cmd = self.ism_cmd(serial)
            except OSError as e:
                log(f"rtl433 {serial}: {e}")
                return

            def limit():                        # in the child: at most ISM_MEM_MB of address space
                try:
                    import resource
                    resource.setrlimit(resource.RLIMIT_AS, (ISM_MEM_MB << 20, ISM_MEM_MB << 20))
                except (ImportError, ValueError, OSError):
                    pass
            log("start: " + " ".join(cmd))
            self.ism_begin(serial)
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 universal_newlines=True, preexec_fn=limit)
            self.procs[serial] = p
            threading.Thread(target=self._ism_reader, args=(serial, p), name=f"ism-{serial}", daemon=True).start()
            return
        if self.server_of(serial) == "spyserver":
            self.started[serial] = time.time()
            self.spy_ports[serial] = port
            if self.spy_engine(serial) == "radimcom":
                try:
                    cmd = [sys.executable, os.path.join(OWN_DIR, "spyshare_pi.py"), self.own_config(serial, port)]
                    log("start: " + " ".join(cmd))
                    self.procs[serial] = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,     # its log: the journal
                                                          env=dict(os.environ, OMP_NUM_THREADS="1"))
                except OSError as e:
                    log(f"spyserver {serial}: {e}")
                return
            try:
                cmd = [self.cfg["SPYSERVER"], self.spy_config(serial, port)]
            except Exception as e:
                log(f"spyserver {serial}: {e}")
                return
            log("start: " + " ".join(cmd) + f" (librtlsdr index {rtl_index(serial, self.rtl_lib_dir())})")
            # spyserver dlopens "librtlsdr.so": ours, next to our rtl_tcp (/opt/rtlsdr-blog/lib)
            env = dict(os.environ, LD_LIBRARY_PATH=self.rtl_lib_dir())
            self.procs[serial] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                  cwd=os.path.dirname(self.cfg["SPYSERVER"]), env=env)
            self.started[serial] = time.time()
            return
        cmd = [self.cfg["RTL_TCP"], "-a", self.cfg["BIND"], "-p", str(port), "-d", serial,
               "-n", self.cfg["BUFFERS"]] + self.cfg["EXTRA_ARGS"].split()
        log("start: " + " ".join(cmd))
        # rtl_tcp prints a lot (every client, every command): keep only errors in the journal
        self.procs[serial] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.started[serial] = time.time()

    def stop(self, serial, why):
        p = self.procs.pop(serial, None)
        if p and p.poll() is None:
            log(f"stop {serial}: {why}")
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        if p and serial in self.sonde:          # its rtl_tcp and decoders (1.4.7), also when it died by itself
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (OSError, AttributeError):
                pass

    def tick(self):
        dongles = scan()
        seen = {}
        for d in dongles:
            s = d["serial"]
            if not s:
                d["error"] = "no serial"
                continue
            if s in self.cfg["IGNORE"].split():
                d["error"] = "ignored (IGNORE in rtltcp.conf)"
                continue
            if s in seen:
                d["error"] = "duplicate serial, not served"
                if s not in self.warned:
                    log(f"two dongles with serial {s}: only the first is served, set unique serials with rtl_eeprom")
                    self.warned.add(s)
                continue
            if s.isdigit() and s not in self.warned:
                log(f"serial {s} is only digits: librtlsdr may read it as an index, better rename it (rtl_eeprom -s)")
                self.warned.add(s)
            seen[s] = d
        for s in list(self.procs):
            if s not in seen:
                self.stop(s, "unplugged")
        usb_set = sorted((d["usb"], d["serial"]) for d in dongles)
        if self.usb_set is not None and usb_set != self.usb_set:
            for s in list(self.procs):          # spyserver holds a librtlsdr index, which may have shifted
                if self.server_of(s) == "spyserver":
                    self.stop(s, "dongles plugged / unplugged, the librtlsdr index may have changed")
                    self.started.pop(s, None)
        self.usb_set = usb_set
        stall_s = float(self.cfg["STALL_S"] or 0)
        stalled = stalled_ports(stall_s * 1000) if stall_s > 0 and self.procs else set()
        for s, d in seen.items():
            port = self.port_for(s)
            d["server"] = self.server_of(s)
            if d["server"] == "spyserver":
                if not self.spy_available(s):
                    self.stop(s, "spyserver not installed")
                    d["error"] = "spyserver not installed"
                    d["running"] = False
                    continue
                port = self.spy_port(s, port)                # spyserver serves many clients: no stall restart
            elif d["server"] == "adsb":
                if not self.adsb_available():
                    self.stop(s, "ADS-B decoder not installed")
                    d["error"] = "ADS-B decoder not installed"
                    d["running"] = False
                    continue
                port = ADSB_SBS_PORT                         # many clients, no stall restart
            elif d["server"] == "rtl433":
                if not self.ism_available():
                    self.stop(s, "ISM decoder not installed")
                    d["error"] = "ISM decoder not installed"
                    d["running"] = False
                    continue
                port = 0                                     # no network port: the messages are read here
            elif d["server"] == "ais":
                if not self.ais_available():
                    self.stop(s, "AIS decoder not installed")
                    d["error"] = "AIS decoder not installed"
                    d["running"] = False
                    continue
                port = AIS_TCP_PORT                          # many clients, no stall restart
            elif d["server"] == "sonde":
                if not self.sonde_available():
                    self.stop(s, "radiosonde decoder not installed")
                    d["error"] = "radiosonde decoder not installed"
                    d["running"] = False
                    continue
                port = 0                                     # no network port: the frames are read here
            elif port in stalled and s in self.procs:
                self.stop(s, f"client stopped answering for over {stall_s:g} s, restart so it can reconnect")
                self.started.pop(s, None)
            d["port"] = port
            if s in self.stopped or s in self.paused:
                if s in self.procs:
                    self.stop(s, "stopped by request" if s in self.stopped else "paused for the upgrade")
                d["stopped"], d["running"] = True, False
                d["paused"] = s in self.paused
                continue
            p = self.procs.get(s)
            if p is not None and p.poll() is not None:
                log(f"{d['server']} {s} exited with {p.returncode}")
                self.procs.pop(s)
                if d["server"] == "sonde":
                    try:
                        os.killpg(p.pid, signal.SIGKILL)     # a decoder that died leaves no rtl_tcp holding the dongle
                    except (OSError, AttributeError):
                        pass
                if d["server"] == "rtl433":
                    quick = time.time() - self.started.get(s, 0) < 60
                    self.ism_fail[s] = min(self.ism_fail.get(s, 0) + 1, 4) if quick else 0
                p = None
            wait = AIS_RETRY_S if d["server"] == "ais" else ADSB_RETRY_S if d["server"] == "adsb" else SONDE_RETRY_S if d["server"] == "sonde" else 5
            if d["server"] == "rtl433":
                wait = ISM_RETRY_S * (2 ** self.ism_fail.get(s, 0))
            if p is None and time.time() - self.started.get(s, 0) > wait:    # no restart storm
                self.start(s, port)
            d["running"] = s in self.procs and self.procs[s].poll() is None
        if self.nmea is not None and not any(d.get("server") == "ais" and not d.get("stopped") for d in seen.values()):
            self.nmea.close()                   # no AIS dongle any more: nothing keeps listening
            self.nmea = None
        with self.lock:
            self.state = dongles

    def run(self):
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit))
        threading.Thread(target=self.http, daemon=True).start()
        threading.Thread(target=self.announce, name="announce", daemon=True).start()
        threading.Thread(target=self.mqtt.run, name="mqtt", daemon=True).start()
        self.community = load_community(self)                           # 1.5.1: a thread that sleeps while it is off
        threading.Thread(target=self.community.run, name="community", daemon=True).start()
        try:
            while True:
                try:
                    self.tick()
                    self.sample()
                except Exception as e:      # never die on one bad scan
                    log(f"scan error: {e}")
                time.sleep(float(self.cfg["SCAN_S"]))
        finally:
            for s in list(self.procs):
                self.stop(s, "service stop")

    def announce(self):
        """Every ANNOUNCE_S one UDP broadcast datagram to port ANNOUNCE_PORT, so RADIMCOM finds this server without
        scanning the network. Sent to 255.255.255.255 and to the directed broadcast of each interface (some routers /
        WiFi bridges pass only one of them). Any error (no network yet, interface down) is ignored."""
        while True:
            try:
                with self.lock:
                    n = len(self.state or [])
                msg = json.dumps({"rtltcp_manager": 1, "host": host_name(), "port": int(self.cfg["HTTP_PORT"]),
                                  "version": VERSION, "dongles": n}).encode()
                targets = {"255.255.255.255"}
                for line in run(["ip", "-4", "-o", "addr", "show"]).splitlines():
                    m = re.search(r"\bbrd (\d+\.\d+\.\d+\.\d+)", line)
                    if m and " lo " not in line:
                        targets.add(m.group(1))
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    for t in targets:
                        try:
                            s.sendto(msg, (t, ANNOUNCE_PORT))
                        except OSError:
                            pass
            except Exception:
                pass
            time.sleep(ANNOUNCE_S)

    def http(self):
        mgr = self

        class H(BaseHTTPRequestHandler):
            def reply(self, code, obj):
                body = json.dumps(obj, indent=1).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/", "/dongles.json"):
                    self.reply(200, {"host": host_name(), "dongles": mgr.dongle_list(), "version": VERSION})
                elif path == "/status.json":
                    self.reply(200, mgr.status(self.client_address[0]))
                elif path == "/mqtt":
                    self.reply(200, mgr.mqtt.public())
                elif path == "/community":
                    self.reply(200, mgr.community.public())
                elif path == "/decoder/messages":
                    q = urllib.parse.parse_qs(self.path.partition("?")[2])
                    one = lambda k: (q.get(k) or [""])[0]
                    serial = one("serial")
                    if one("kind") not in ("rtl433", "sonde", "ais") or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", serial):
                        self.reply(400, {"error": "kind=rtl433|sonde|ais&serial=<serial>[&since=<n>]"})
                    else:
                        try:
                            since = int(one("since") or 0)
                        except ValueError:
                            since = 0
                        fn = {"sonde": mgr.sonde_messages, "ais": mgr.ais_messages}.get(one("kind"), mgr.ism_messages)
                        self.reply(*fn(serial, since))
                else:
                    self.send_error(404)

            def do_POST(self):
                path = self.path.split("?")[0]
                if path not in ("/power", "/restart", "/update", "/server", "/run", "/profile", "/mqtt", "/community", "/spyfiles", "/sys/check", "/sys/upgrade",
                                "/sys/recover", "/sys/install-adsb", "/sys/remove-adsb",
                                "/sys/install-rtl433", "/sys/remove-rtl433"):
                    self.send_error(404)
                    return
                # a web page cannot send JSON here without CORS (which this server does not allow), only a program
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    self.reply(400, {"error": "Content-Type must be application/json"})
                    return
                # nor through a name of its own that points at this Pi (DNS rebinding): a browser always sends Origin with a POST
                if self.headers.get("Origin") is not None:
                    self.reply(403, {"error": "not for web pages"})
                    return
                caller = self.client_address[0]
                try:
                    private = ipaddress.ip_address(caller).is_private
                except ValueError:
                    private = False
                if not private:
                    self.reply(403, {"error": "only from the local network"})
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(min(n, 1 << 20)) or b"{}")
                except ValueError:
                    body = {}
                if path == "/power":
                    self.reply(*mgr.power(str(body.get("action", "")), caller))
                elif path == "/restart":
                    self.reply(*mgr.restart_dongle(str(body.get("serial", ""))))
                elif path == "/run":
                    self.reply(*mgr.run_dongle(str(body.get("serial", "")), str(body.get("action", ""))))
                elif path.startswith("/sys/"):
                    log(f"system {path[5:]} requested by {caller}")
                    self.reply(*mgr.sys_action(path[5:], self.headers.get("X-Rtltcp-Key", ""),
                                               body.get("stop_dongles") is True))
                elif path == "/mqtt":
                    log(f"MQTT settings sent by {caller}")
                    self.reply(*mgr.mqtt.set(body))
                elif path == "/community":
                    log(f"community settings sent by {caller}")
                    self.reply(*mgr.community.set(body))
                elif path == "/spyfiles":
                    log(f"SpyServer files sent by {caller}")
                    self.reply(*mgr.spy_files(body.get("files")))
                elif path == "/profile":
                    log(f"profile requested by {caller}")
                    self.reply(*mgr.set_profile(str(body.get("serial", "")), body.get("profile")))
                elif path == "/server":
                    log(f"server switch requested by {caller}")
                    self.reply(*mgr.set_server(str(body.get("serial", "")), str(body.get("server", ""))))
                else:
                    log(f"update requested by {caller}")
                    self.reply(*mgr.update(str(body.get("code", "")), body.get("files")))

            def log_message(self, *a):
                pass

        ThreadingHTTPServer((self.cfg["BIND"], int(self.cfg["HTTP_PORT"])), H).serve_forever()


if __name__ == "__main__":
    Manager().run()
