#!/usr/bin/env python3
"""RADIMCOM's own SpyServer (spyshare.py) on the Raspberry Pi: one process per dongle, started by rtltcp-manager.

spyshare.py and spyserver.py are used unchanged (copied next to this file); this program only stands in for the VFO:
it reads the dongle with librtlsdr and offers what spyshare.py asks of a receiver (cfg, tuner range, gains, update()).
The dongle is read only while a client is connected. Its state (the settings and the client table) is written once a
second to a small file in RAM, which the manager puts into status.json.

    spyshare_pi.py <config.json>     {"serial", "lib", "port", "sample_rate", "center_hz", "gain" (dB or "auto"),
                                      "ppm", "status", "spyshare": {...}, "station": {"owner", "email", "location"}}
"""
import ctypes
import json
import os
import signal
import socket
import sys
import threading
import time
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
BLOCK = 1 << 18          # bytes per USB transfer: 64 ms at 2.048 MS/s
BUFFERS = 8
TUNER_MIN, TUNER_MAX = 24e6, 1766e6


def _stubs(cfg):
    """What spyshare.py imports from RADIMCOM: the data folder and the daily log (here: the journal of the service)."""
    paths = types.ModuleType("paths")
    paths.data = lambda *p: os.path.join(os.path.dirname(cfg["status"]), *p)

    class DayLog:
        def __init__(self, name, tag="", *a, **k):
            pass

        def write(self, line, t=None):
            print(line, flush=True)

    daylog = types.ModuleType("daylog")
    daylog.DayLog = DayLog
    station = types.ModuleType("station")
    station.callsign = lambda: (cfg.get("station") or {}).get("owner", "")
    sys.modules.update({"paths": paths, "daylog": daylog, "station": station})


class Dongle:
    """The receiver spyshare.py works with: one RTL-SDR dongle."""

    lo, tuner_min, tuner_max = 0.0, TUNER_MIN, TUNER_MAX

    def __init__(self, cfg):
        self.lib = lib = ctypes.CDLL(os.path.join(cfg["lib"], "librtlsdr.so.0"))
        lib.rtlsdr_get_index_by_serial.argtypes = [ctypes.c_char_p]
        lib.rtlsdr_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32]
        for name, args in (("set_sample_rate", [ctypes.c_uint32]), ("set_center_freq", [ctypes.c_uint32]),
                           ("set_freq_correction", [ctypes.c_int]), ("set_tuner_gain_mode", [ctypes.c_int]),
                           ("set_tuner_gain", [ctypes.c_int]), ("set_agc_mode", [ctypes.c_int]),
                           ("reset_buffer", []), ("cancel_async", []), ("close", [])):
            getattr(lib, "rtlsdr_" + name).argtypes = [ctypes.c_void_p] + args
        index = lib.rtlsdr_get_index_by_serial(cfg["serial"].encode())
        if index < 0:
            raise RuntimeError(f"librtlsdr does not see {cfg['serial']}")
        self.dev = ctypes.c_void_p()
        if lib.rtlsdr_open(ctypes.byref(self.dev), index) != 0:
            raise RuntimeError(f"cannot open {cfg['serial']} (used by another program?)")
        lib.rtlsdr_get_tuner_gains.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        n = lib.rtlsdr_get_tuner_gains(self.dev, None)
        tenths = (ctypes.c_int * max(n, 1))()
        lib.rtlsdr_get_tuner_gains(self.dev, tenths)
        self.gains = [v / 10 for v in tenths[:max(n, 0)]]
        self.cfg = {"vfo": cfg["serial"], "driver": "rtl", "sample_rate": int(cfg["sample_rate"]),
                    "center_hz": float(cfg["center_hz"]), "tune_hz": float(cfg["center_hz"]),
                    "gain": cfg.get("gain", "auto"), "spyshare": dict(cfg["spyshare"], on=True, follow=False)}
        self.update({"center_hz": self.cfg["center_hz"], "gain": self.cfg["gain"]})   # before the rate: it retunes, 0 Hz
        lib.rtlsdr_set_sample_rate(self.dev, self.cfg["sample_rate"])                  # would switch to direct sampling
        if cfg.get("ppm"):               # after the frequency: before it librtlsdr would retune to 0 Hz
            lib.rtlsdr_set_freq_correction(self.dev, int(cfg["ppm"]))

    def update(self, changes):
        """A controlling client moved the centre or set the gain."""
        lib = self.lib
        if "center_hz" in changes:
            hz = min(max(float(changes["center_hz"]), TUNER_MIN), TUNER_MAX)
            lib.rtlsdr_set_center_freq(self.dev, int(hz))
            self.cfg["center_hz"] = hz
        if "gain" in changes:
            g = changes["gain"]
            self.cfg["gain"] = g
            manual = not isinstance(g, str)
            lib.rtlsdr_set_tuner_gain_mode(self.dev, int(manual))
            if manual:
                lib.rtlsdr_set_tuner_gain(self.dev, int(round(float(g) * 10)))

    def _usable(self):
        return self.cfg["sample_rate"]

    def read_loop(self, share, stop):
        """Streams from the dongle while at least one client is connected; nothing runs otherwise."""
        callback_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p)
        self.lib.rtlsdr_read_async.argtypes = [ctypes.c_void_p, callback_type, ctypes.c_void_p,
                                               ctypes.c_uint32, ctypes.c_uint32]

        def on_block(buf, size, _ctx):
            if stop.is_set() or not share.clients:
                self.lib.rtlsdr_cancel_async(self.dev)
                return
            raw = np.frombuffer(ctypes.string_at(buf, size), np.uint8)
            share.publish(raw, float(self.cfg["sample_rate"]), self.cfg["center_hz"])

        cb = callback_type(on_block)
        while not stop.is_set():
            if not share.clients:
                stop.wait(0.2)
                continue
            self.lib.rtlsdr_reset_buffer(self.dev)
            r = self.lib.rtlsdr_read_async(self.dev, cb, None, BUFFERS, BLOCK)
            if r != 0 and share.clients and not stop.is_set():
                raise RuntimeError(f"reading the dongle failed ({r})")        # the manager starts it again


RELAY_BW = 160000               # as community_vfo.RELAY_BW: the I/Q over the relay of the community server at most so wide


def community(share, port, key):
    """A dongle the members may listen to: the manager (community_pi.py) asks here for their tickets, on the loopback, with the
    key of this start. -> the port it listens on. A thread that sleeps until somebody asks."""
    share.lan_first = True
    account = {}
    tunnels = []                # community_tunnel.Owner, made at the first session of the relay

    def answer(j):
        if j.get("key") != key:
            return {"ok": False, "why": "off"}
        if j.get("op") == "kick":
            share.kick(uid=str(j.get("uid") or ""))
            return {"ok": True}
        relay = j.get("relay")
        d = share.ticket(str(j["uid"]), str(j["nick"]), RELAY_BW if relay else 0)
        if d.get("ok") and relay:
            import community_tunnel
            account.update(server=str(relay["server"]), token=str(relay["token"]))
            community_tunnel._account = lambda: (account["server"], account["token"])    # not data\\community.json here
            if not tunnels:
                tunnels.append(community_tunnel.Owner())
            tunnels[0].serve(str(relay["sid"]), port)
        return d

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def run():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            try:
                c.settimeout(3)
                with c, c.makefile("rwb") as f:
                    out = answer(json.loads(f.readline(4096)))
                    f.write(json.dumps(out).encode() + b"\n")
            except Exception as e:  # noqa: BLE001 - one bad request ends nothing
                print(f"community: {type(e).__name__}: {e}", flush=True)

    threading.Thread(target=run, name="community", daemon=True).start()
    return srv.getsockname()[1]


def main(path):
    with open(path) as f:
        cfg = json.load(f)
    _stubs(cfg)
    sys.path.insert(0, HERE)
    import scipy.signal  # noqa: F401 - loaded now: on the first client it took seconds and its first blocks were lost
    import spyshare

    # cheaper DSP than on a PC (a Pi 3B+, one SDR# client with the spectrum: ~70 % of a core instead of ~107 %): a shorter
    # decimation filter (a little aliasing at the edges of a narrowed channel) and one FFT per spectrum frame
    spyshare.TAPS_PER_PHASE, spyshare.FFT_AVG = 8, 1
    spyshare.STATION_PATH = os.path.join(os.path.dirname(cfg["status"]), cfg["serial"] + ".station.json")
    with open(spyshare.STATION_PATH, "w") as f:
        json.dump(cfg.get("station") or {}, f)
    dongle = Dongle(cfg)
    share = spyshare.SpyShare(dongle, dongle.cfg, int(cfg["port"]), lambda: None)
    if share.sock is None:
        sys.exit(share.error_tip or share.error or "cannot listen")
    share.log_line(f"RADIMCOM SpyServer of {cfg['serial']} on port {cfg['port']}")
    ctl = community(share, int(cfg["port"]), cfg["key"]) if cfg["spyshare"].get("community") else 0
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *a: (stop.set(), dongle.lib.rtlsdr_cancel_async(dongle.dev)))

    def status():
        while not stop.is_set():
            try:
                with open(cfg["status"] + ".tmp", "w") as f:
                    json.dump(dict(share.info(), ctl_port=ctl, member=share.member_state()) if ctl else share.info(), f)
                os.replace(cfg["status"] + ".tmp", cfg["status"])
            except Exception as e:  # noqa: BLE001 - only the page misses it
                print(f"status: {e}", flush=True)
            stop.wait(1.0)

    threading.Thread(target=status, name="status", daemon=True).start()
    worker = threading.Thread(target=dongle.read_loop, args=(share, stop), name="usb", daemon=True)
    worker.start()
    while worker.is_alive() and not stop.is_set():
        time.sleep(0.5)
    failed = not stop.is_set()
    stop.set()
    share._stop()
    worker.join(2)
    if not worker.is_alive():
        dongle.lib.rtlsdr_close(dongle.dev)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1])
