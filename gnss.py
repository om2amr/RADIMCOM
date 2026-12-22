"""GNSS: a GPS L1 C/A receiver on the IQ of a VFO (DECODERS › UTILITY › GPS): the satellites in view with their C/N0,
Doppler and elevation / azimuth, the position fix, GPS time against the clock of this PC and the clock error of the
dongle in ppm.

The receiver is pocket_trk.exe of PocketSDR by T. Takasu (BSD 2-clause, lib\\gnss, built by installer/build_gnss.sh):
acquisition, tracking, navigation data and PVT. This module only feeds it and reads what it says:
  * the raw IQ of the dongle goes to it over a local TCP port (127.0.0.1, it connects as a client), RTL bytes as
    signed 8 bit (CS8: the unsigned bytes with the top bit flipped), other dongles scaled to it;
  * its log ($POS, $SAT, $CH, $LOG lines) comes back over a second local TCP port and is parsed here.
A new centre or sample rate restarts it (the tracking starts again). Switching GPS on tunes the VFO to L1 when it is
not there (the centre CENTER_OFF_HZ above L1, so the DC of the dongle stays off the signal).

Needs an active GPS antenna (bias tee on the dongle) under the open sky; a dongle with a TCXO (RTL-SDR Blog V3 / V4)
keeps the Doppler search short. The first fix needs the ephemeris of 4 satellites: 1-3 minutes after the start.

Cost (measured 2026-12-22, i7-10700K, RTL-SDR Blog V4 at 2.048 MS/s, PRN 1-32, 6 satellites tracked live):
pocket_trk ~32 % of one core and ~35 MB; this module (byte flip + socket + log) 0.6 % of one core. Nothing runs while
GPS is off. First fix live after ~155 s (45 s from a recording: the ephemeris of 4 satellites needs full frames).
"""
import bisect
import collections
import os
import queue
import socket
import subprocess
import threading
import time

import numpy as np

from location import latlon_to_locator
from paths import BASE

EXE = os.path.join(BASE, "lib", "gnss", "pocket_trk.exe")
L1_HZ = 1575.42e6
CENTER_OFF_HZ = 300e3        # VFO centre when GPS tunes it: L1 300 kHz below (off the DC of the dongle)
MAX_OFF_HZ = 500e3           # L1 at most this far from the centre (the C/A main lobe is ±1.023 MHz)
QUEUE_BLOCKS = 96            # ~5 s of RTL blocks: a dropped block breaks the sample count of the tracking
CONNECT_S = 15.0             # pocket_trk has this long to connect to the IQ and the log port
CH_STALE_S = 5.0             # a channel without a $CH line for this long is dropped from the list
FIX_STALE_S = 10.0           # no $POS for this long: the fix is shown as old
DRIFT_SPAN_S = 60.0          # the clock drift (ppm) is the slope of the receiver clock bias over this span
EMIT_S = 1.0                 # the state goes to the browsers at most this often
GPS_UTC_S = 18               # GPS time - UTC (leap seconds, since 2017)
PRNS = "1-32"
MARKS = 4000                 # arrival times of the last blocks (~3.5 min of RTL blocks): the PC time of a sample
SYNC_MAX_AGE_S = 3.0         # SYNC PC takes a fix at most this old
SYNC_QUIET_S = 8.0           # after a SYNC the PC offset is not shown for this long (blocks stamped by the old clock)


class Gnss:
    def __init__(self, on_event=None):
        self.on_event = on_event or (lambda kind, data: None)
        self.enabled = False
        self.lock = threading.Lock()
        self.q = queue.Queue(QUEUE_BLOCKS)
        self.key = None              # (fs, centre) pocket_trk runs with
        self.want = None             # (fs, centre) it should run with (set by feed_raw, done by the worker)
        self.proc = None
        self.iq_sock = None
        self.gen = 0                 # bumps on every restart: old threads see it and end
        self.phase = "off"           # off / not on L1 / starting / searching / tracking / fix / error
        self.error = None
        self.dropped = 0
        self.tuner = None            # (L1 centre, tune) callable set by register()
        self._reset_data()
        self._last_emit = 0.0
        self._ev = threading.Event()
        threading.Thread(target=self._worker, name="gnss", daemon=True).start()

    def _reset_data(self):
        self.chans = {}              # prn -> {cn0, fd, lock, fsync, tow, t}
        self.sats = {}               # prn -> {az, el, used, cn0, t}
        self.fix = None              # {lat, lon, h, ns, sd_e, sd_n, sd_u, gpst, t}
        self.bias = []               # [(receiver time s, clock bias s)] for the drift
        self.pc_off = None           # PC clock - GPS (s): the PC time a sample arrived minus its GPS time
        self.started = None
        self.first_fix_s = None
        self.sent = 0                # samples sent to pocket_trk (its receiver time = this / fs)
        self.marks = collections.deque(maxlen=MARKS)   # (samples sent after a block, PC time the block arrived)
        self.quiet_until = 0.0
        self.last_sync = None        # {"t", "off", "how"} or {"t", "error"}

    # ---------- control ----------

    def configure(self, cfg):
        self.set_enabled(cfg.get("gnss", False))

    def apply(self, body, cfg):
        """The key "gnss" of POST /api/set; True when something changed (the caller saves the config)."""
        if "gnss" not in body:
            return False
        was = self.enabled
        self.set_enabled(bool(body["gnss"]))
        cfg["gnss"] = self.enabled
        if self.enabled and not was and self.tuner:
            self.tuner()
        return True

    def set_enabled(self, on):
        with self.lock:
            self.enabled = bool(on)
            self.want = None
            self.phase = "waiting" if self.enabled else "off"
            self.error = None
        self._ev.set()
        self._emit(force=True)

    def status(self):
        """The fields of this decoder in the VFO state."""
        return {"gnss": self.enabled}

    def shutdown(self):
        """The server stops: pocket_trk goes too (the config keeps GPS on)."""
        self.enabled = False
        self._stop()

    # ---------- the receiver thread ----------

    def feed_raw(self, raw, fs, center_hz):
        """A raw block of the dongle (uint8 interleaved I/Q of RTL, or complex64); never blocks the receiver."""
        if not self.enabled:
            return
        key = (float(fs), float(center_hz))
        if key != self.want:
            self.want = key
            self._ev.set()
        if self.key != key or self.iq_sock is None:
            return
        try:
            self.q.put_nowait((raw, time.time()))      # the PC time it came: the GPS time against the PC clock
        except queue.Full:
            self.dropped += 1

    # ---------- the worker: starts / stops pocket_trk, sends the IQ ----------

    def _worker(self):
        while True:
            self._ev.wait(0.5)
            self._ev.clear()
            want = self.want if self.enabled else None
            if want != self.key or (want and self.proc is not None and self.proc.poll() is not None):
                self._stop()
                if want:
                    fs, center = want
                    if abs(L1_HZ - center) > min(MAX_OFF_HZ, fs / 2 - 0.3e6):
                        self.phase = "not on L1"
                        self.key = want
                        self._emit(force=True)
                        continue
                    self._start(fs, center)
            if self.phase in ("searching", "tracking", "fix"):
                self._emit()

    def _start(self, fs, center):
        if not os.path.isfile(EXE):
            self.phase, self.error = "error", "lib\\gnss\\pocket_trk.exe is missing (installer/build_gnss.sh)"
            self.key = (fs, center)
            self._emit(force=True)
            return
        self.gen += 1
        gen = self.gen
        self._reset_data()
        self.dropped = 0
        iq_srv = socket.create_server(("127.0.0.1", 0))
        log_srv = socket.create_server(("127.0.0.1", 0))
        args = [EXE, "-sig", "L1CA", "-prn", PRNS, "-fmt", "CS8", "-f", f"{fs / 1e6:.6f}", "-fo", f"{center / 1e6:.6f}",
                "-ti", "0", "-log", f"127.0.0.1:{log_srv.getsockname()[1]}", f"127.0.0.1:{iq_srv.getsockname()[1]}"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        try:
            self.proc = subprocess.Popen(args, cwd=os.path.dirname(EXE), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        except OSError as e:
            iq_srv.close(), log_srv.close()
            self.phase, self.error, self.key = "error", f"pocket_trk: {e}", (fs, center)
            self._emit(force=True)
            return
        self.key, self.phase, self.started = (fs, center), "starting", time.monotonic()
        self._emit(force=True)
        try:
            iq_srv.settimeout(CONNECT_S)
            log_srv.settimeout(CONNECT_S)
            log_conn, _ = log_srv.accept()
            iq_conn, _ = iq_srv.accept()
        except OSError:
            iq_srv.close(), log_srv.close()
            self._stop()
            self.phase, self.error = "error", "pocket_trk did not connect"
            self._emit(force=True)
            return
        iq_srv.close(), log_srv.close()
        log_conn.settimeout(None)
        iq_conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        while not self.q.empty():                     # blocks from before the start: not continuous
            self.q.get_nowait()
        self.iq_sock = iq_conn
        self.phase = "searching"
        threading.Thread(target=self._reader, args=(log_conn, gen), name="gnss-log", daemon=True).start()
        threading.Thread(target=self._sender, args=(iq_conn, gen), name="gnss-iq", daemon=True).start()

    def _stop(self):
        self.gen += 1
        sock, self.iq_sock = self.iq_sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                pass
        self.key = None
        if self.enabled and self.phase not in ("error",):
            self.phase = "waiting"

    def _sender(self, sock, gen):
        while gen == self.gen:
            try:
                raw, came = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            if raw.dtype == np.uint8:
                data = np.bitwise_xor(raw, 0x80).tobytes()             # unsigned -> signed 8 bit
            else:
                x = np.asarray(raw, np.complex64).view(np.float32)
                data = np.clip(np.rint(x * 127.0), -127, 127).astype(np.int8).tobytes()
            try:
                sock.sendall(data)
            except OSError:
                break
            self.sent += len(data) // 2
            self.marks.append((self.sent, came))

    def _pc_time(self, t):
        """The PC time the sample at receiver time t (s since the start of pocket_trk) came; None if too old."""
        if not self.key or not self.marks:
            return None
        k = t * self.key[0]
        marks = list(self.marks)
        i = bisect.bisect_left(marks, (k, 0.0))
        if i == 0 or i >= len(marks):                 # older than the marks kept (its block start unknown), or not sent
            return None
        end, came = marks[i]
        return came - (end - k) / self.key[0]        # the block came when its last sample was in

    # ---------- the log of pocket_trk ----------

    def _reader(self, conn, gen):
        buf = b""
        with conn:
            while gen == self.gen:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    self.parse(line.decode("ascii", "replace").strip())
        if gen == self.gen and self.enabled:
            self.error = "pocket_trk stopped"
            self._ev.set()

    def parse(self, s):
        """One line of the log; a broken one is left out."""
        try:
            self._line(s)
        except (ValueError, IndexError):
            pass

    def _line(self, s):
        now = time.monotonic()
        f = s.split(",")
        tag = f[0]
        if tag == "$CH":
            if f[5] != "L1CA":
                return
            prn = int(f[6])
            self.chans[prn] = {"cn0": float(f[8]), "fd": round(float(f[10])), "lock": round(float(f[7])),
                               "fsync": f[14] == "1", "tow": int(f[19]) > 0, "t": now}
        elif tag == "$SAT":
            if not f[8].startswith("G"):
                return
            prn = int(f[8][1:])
            self.sats[prn] = {"used": f[9] == "1", "cn0": float(f[11]), "az": round(float(f[12]), 1),
                              "el": round(float(f[13]), 1), "t": now}
        elif tag == "$POS":
            t = float(f[1])
            y, mo, d, h, mi = (int(float(v)) for v in f[2:7])
            sec = float(f[7])
            gpst = _epoch_s(y, mo, d, h, mi, sec)
            self.fix = {"lat": float(f[8]), "lon": float(f[9]), "h": round(float(f[10]), 1), "ns": int(f[12]),
                        "sd_e": round(float(f[13]), 1), "sd_n": round(float(f[14]), 1), "sd_u": round(float(f[15]), 1),
                        "gpst": gpst, "t": now}
            # the epoch is tagged in the receiver's own time: its GPS time is the tag minus the receiver clock bias
            pc = self._pc_time(t)
            if pc is not None and time.monotonic() >= self.quiet_until:
                self.pc_off = pc - (gpst - float(f[16]) - GPS_UTC_S)
            self.bias.append((t, float(f[16])))
            while self.bias and t - self.bias[0][0] > DRIFT_SPAN_S:
                self.bias.pop(0)
            if self.first_fix_s is None and self.started:
                self.first_fix_s = round(now - self.started)
        elif tag == "$LOG" and "SIGNAL LOST" in s:
            try:
                self.chans.pop(int(f[3]), None)
            except ValueError:
                pass

    # ---------- the state ----------

    def sync_pc(self):
        """SYNC PC: moves the PC clock to GPS time by the measured offset (clocksync.adjust: directly as administrator,
        otherwise an elevated PowerShell after the UAC consent). {"ok", "off", "how"} or {"ok": False, "error"}."""
        import clocksync
        fx, off = self.fix, self.pc_off
        if not fx or off is None or time.monotonic() - fx["t"] > SYNC_MAX_AGE_S:
            return {"ok": False, "error": "no fresh GPS fix: wait for FIX"}
        if abs(off) < 0.02:
            return {"ok": True, "off": round(off, 3), "how": "the clock was already right (within 20 ms)"}
        how, err = clocksync.adjust(-off)
        self.quiet_until = time.monotonic() + SYNC_QUIET_S
        self.pc_off = None
        self.last_sync = {"t": time.time(), "off": round(off, 3), "how": how, "error": err}
        self._emit(force=True)
        return {"ok": not err, "off": round(off, 3), "how": how, "error": err}

    def drift_ppm(self):
        """The clock error of the dongle (ppm, + = fast): the slope of the receiver clock bias."""
        b = self.bias
        if len(b) < 10 or b[-1][0] - b[0][0] < 9:
            return None
        t = np.array([p[0] for p in b])
        v = np.array([p[1] for p in b])
        return round(float(np.polyfit(t - t[0], v, 1)[0]) * 1e6, 3)

    def info(self):
        now = time.monotonic()
        chans = {p: c for p, c in list(self.chans.items()) if now - c["t"] < CH_STALE_S}
        rows = []
        for prn in sorted(set(chans) | {p for p, s in self.sats.items() if now - s["t"] < CH_STALE_S}):
            c, s = chans.get(prn) or {}, self.sats.get(prn) or {}
            rows.append({"prn": prn, "cn0": c.get("cn0", s.get("cn0")), "fd": c.get("fd"), "lock": c.get("lock"),
                         "nav": bool(c.get("tow")), "el": s.get("el"), "az": s.get("az"), "used": bool(s.get("used"))})
        fix = None
        if self.fix:
            fx = self.fix
            fix = {k: fx[k] for k in ("h", "ns", "sd_e", "sd_n", "sd_u")}
            fix.update(lat=round(fx["lat"], 6), lon=round(fx["lon"], 6), loc=latlon_to_locator(fx["lat"], fx["lon"]),
                       age=round(now - fx["t"]), utc=fx["gpst"] - GPS_UTC_S)
        phase = self.phase
        if phase in ("searching", "tracking", "fix"):
            phase = "fix" if fix and fix["age"] < FIX_STALE_S else "tracking" if chans else "searching"
            self.phase = phase
        return {"enabled": self.enabled, "phase": phase, "error": self.error, "sats": rows, "fix": fix,
                "pc_off": None if self.pc_off is None else round(self.pc_off, 2), "ppm": self.drift_ppm(),
                "first_fix_s": self.first_fix_s, "dropped": self.dropped, "last_sync": self.last_sync,
                "center": self.key[1] if self.key else None,
                "run_s": round(now - self.started) if self.started and self.proc else None}

    def _emit(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_emit < EMIT_S:
            return
        self._last_emit = now
        self.on_event("gnss", self.info())


def _epoch_s(y, mo, d, h, mi, sec):
    """Seconds since 1970 of a calendar time (no time zone)."""
    import calendar
    return calendar.timegm((y, mo, d, h, mi, 0, 0, 0, 0)) + sec


def register(app, gnss, receiver):
    """GET /api/gnss: the state. Switching GPS on tunes the VFO to L1 when it is not there."""
    from flask import jsonify, request

    def tune():
        cfg = receiver.cfg
        fs = receiver.fs or 2.048e6
        if abs(L1_HZ - cfg.get("center_hz", 0)) <= min(MAX_OFF_HZ, fs / 2 - 0.3e6):
            return
        def go():
            with app.test_client() as c:
                c.post("/api/set", json={"center_hz": L1_HZ + CENTER_OFF_HZ, "tune_hz": L1_HZ})
        threading.Thread(target=go, daemon=True).start()     # not inside the request that switched GPS on

    gnss.tuner = tune

    @app.route("/api/gnss", methods=["GET", "POST"])
    def api_gnss():
        if request.method == "POST":
            if (request.get_json(force=True) or {}).get("sync"):
                return jsonify(gnss.sync_pc())
            return jsonify(error="unknown request"), 400
        return jsonify(gnss.info())
