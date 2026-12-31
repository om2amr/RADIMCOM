"""FREEDV mode: FreeDV digital voice of radio amateurs, RADE V2 (FreeDV 3.0) and RADE V1 (FreeDV 2.x) (the transmitting side: fdvtx.py).

lib\\freedv\\freedv_rx.exe (installer\\freedv_rx.cpp, built by installer\\build_freedv.sh) has the modem and the vocoder of
the FreeDV team (librade, BSD). It runs as a separate process, one per VFO, only in the FREEDV mode:

    channel baseband (fs / DECIM, the USB dial frequency at 0 Hz) --moved 1500 Hz down, resampler--> 8 kHz I/Q, float32
        --> stdin
    stdout --16 kHz S16 mono, only while a signal is received--> resampler --> VFO audio (in place of the demodulator)
    stderr --JSON lines--> state (version, SNR, offset, callsign), overs heard

The VFO shows the dial frequency in USB as FreeDV 3.0 does. V1 is sent in LSB below 10 MHz (except 60 m) with the dial 3 kHz
higher, which gives the same place on the band, so both versions are heard on one tuning. Without a signal: silence.
"""
import collections
import json
import os
import queue
import subprocess
import threading
import time

import numpy as np

from drm import PolyResampler
from paths import BASE

EXE = os.path.join(BASE, "lib", "freedv", "freedv_rx.exe")
NOT_INSTALLED = "FreeDV decoder is not installed: lib\\freedv\\freedv_rx.exe is missing (installer\\build_freedv.sh builds it)"
MODEM_RATE = 8000
VOICE_RATE = 16000
MID_HZ = 1500.0           # the middle of the signal above the USB dial frequency
VERSIONS = ("auto", "v2", "v1")
PREBUFFER_S = 0.25        # voice collected before playing (it comes in frames of 40 ms, V1 120 ms, in blocks of the VFO)
OUTPUT_MAX_S = 1.5        # more than this in the buffer: drop to PREBUFFER_S
RESTART_S = 5.0           # the program ended by itself: the next start not sooner
RETUNE_HZ = 300           # a retune by more than this starts it again (another station: no old sound, AFC from zero)
STATE_STALE_S = 3.0
OVER_GAP_S = 2.0          # the signal lost for less than this (a fade): still the same over
OVER_MIN_S = 2.0          # a shorter one without a callsign is not listed
MAX_HISTORY = 300
# FreeDV calling frequencies (USB dial) of FreeDV 3.0.0, ReportingConfiguration.cpp, and 3711 kHz, where
# the stations of Europe meet on 80 m (FreeDV Reporter, 2026-12-26)
FREQS = (1867000, 3622000, 3640000, 3690000, 3694000, 3711000, 3800000, 5368500, 5403500, 7174000, 7194000, 14236000, 14240000,
         18118000, 21313000, 24933000, 28330000, 28720000)


def v1_lsb(hz):
    """RADE V1 goes with the custom of voice: LSB below 10 MHz, but USB on 60 m."""
    return hz < 10e6 and not 5.2e6 < hz < 5.5e6


class _Session:
    """One running freedv_rx.exe."""

    def __init__(self, proc, key, tune_hz):
        self.proc = proc
        self.key = key                       # (version, V1 in LSB)
        self.tune_hz = tune_hz
        self.q = queue.Queue(maxsize=30)     # ~3 s of input blocks
        self.stop = False


class FreedvDecoder:
    def __init__(self, on_event=None, version="auto"):
        self.on_event = on_event      # on_event("freedv", record): an over ended, for the list and the log
        self.version = version if version in VERSIONS else "auto"
        self.enabled = False
        self.error = None
        self.lock = threading.Lock()
        self.session = None
        self.starting = False
        self.next_start = 0.0
        self.dropped = 0
        self.state, self.state_t = {}, 0.0
        self.tune_hz = 0
        self.out_lock = threading.Lock()
        self.fs = 0.0
        self.to_input = self.to_output = None
        self.phase = 0.0
        self.out = np.zeros(0, np.float32)
        self.playing = False
        self.tx = None                # {"v", "call", "t"}: our over goes out now (fdvtx.py)
        self.over = None              # the over being received
        self.on_enabled = self.on_heard = None      # freedvrep.py: the mode switched; (callsign, version, SNR) heard
        self.history = collections.deque(maxlen=MAX_HISTORY)   # overs, newest last

    # ---------- control ----------

    def set_enabled(self, on):
        on = bool(on)
        with self.lock:
            if on == self.enabled:
                return
            self.enabled = on
            self.error = None
            self.next_start = 0.0
            self._stop()
        if self.on_enabled:
            self.on_enabled()

    def set_version(self, ver):
        if ver not in VERSIONS:
            raise ValueError("version must be auto, v2 or v1")
        with self.lock:
            if ver != self.version:
                self.version = ver
                self.next_start = 0.0
                self._stop()

    def set_tx(self, tx):
        """Our own over begins / ends (None): meanwhile nothing received is listed (it would be our own signal)."""
        with self.lock:
            self.tx = tx
            if tx:
                self._end_over()
            self.state, self.state_t = {}, 0.0

    def info(self):
        st = dict(self.state) if time.time() - self.state_t < STATE_STALE_S else {}
        o, tx = self.over, self.tx
        return dict(st, tx=dict(tx, s=round(time.time() - tx["t"])) if tx else None, enabled=self.enabled, installed=os.path.exists(EXE), error=self.error, version=self.version,
                    running=self.session is not None, dropped=self.dropped, lsb=v1_lsb(self.tune_hz),
                    over_s=round(o["last"] - o["t"]) if o else None)

    def status(self):
        """For app.state(): only while the mode is on (the status goes out 5x a second)."""
        return {"freedv": self.info() if self.enabled else None}

    def clear(self):
        self.history.clear()

    # ---------- samples from the receiver thread ----------

    def process(self, base, n, fs, tune_hz):
        """base: channel baseband (complex, rate fs, the tuned frequency at 0 Hz). Returns n samples of the decoded voice
        (float32 mono), or silence."""
        if not self.enabled:
            return np.zeros(n, np.float32)
        if fs != self.fs:
            self._set_rate(fs)
        self.tune_hz = tune_hz
        s = self.session
        if s is not None and (abs(tune_hz - s.tune_hz) > RETUNE_HZ or s.key[1] != v1_lsb(tune_hz)):
            with self.lock:
                if self.session is s:
                    self.next_start = 0.0
                    self._stop()
            s = None
        if s is None:
            self._start_later()
        else:
            step = -2 * np.pi * MID_HZ / fs
            x = base * np.exp(1j * (self.phase + step * np.arange(len(base)))).astype(np.complex64)
            self.phase = (self.phase + step * len(base)) % (2 * np.pi)
            try:
                s.q.put_nowait(self.to_input.run(x).astype(np.complex64).tobytes())
            except queue.Full:
                self.dropped += 1
        return self._pop(n)

    def _set_rate(self, fs):
        with self.out_lock:
            self.fs = fs
            self.to_input = PolyResampler(fs, MODEM_RATE, taps_per_phase=max(24, int(np.ceil(24 * fs / MODEM_RATE))))
            self.to_output = PolyResampler(VOICE_RATE, fs)
            self.out = self.out[:0]
            self.playing = False

    def _pop(self, n):
        with self.out_lock:
            have = len(self.out)
            if not self.playing:
                if have < n + PREBUFFER_S * self.fs:
                    return np.zeros(n, np.float32)
                self.playing = True
            if have >= n:
                y, self.out = self.out[:n], self.out[n:]
                return y
            y = np.concatenate((self.out, np.zeros(n - have, np.float32)))      # the end of the over
            self.out = self.out[:0]
            self.playing = False
            return y

    def _push_audio(self, data):
        x = np.frombuffer(data, "<i2").astype(np.float32) / 32768
        with self.out_lock:
            if self.to_output is None or not len(x):
                return
            self.out = np.concatenate((self.out, self.to_output.run(x).real.astype(np.float32)))
            if len(self.out) > OUTPUT_MAX_S * self.fs:
                self.out = self.out[-int(PREBUFFER_S * self.fs):]

    # ---------- process ----------

    def _start_later(self):
        now = time.time()
        with self.lock:
            if self.starting or not self.enabled or now < self.next_start or self.session:
                return
            self.starting = True
            self.next_start = now + RESTART_S
        threading.Thread(target=self._start, name="freedv-start", daemon=True).start()   # not in the receiver thread

    def _start(self):
        try:
            if not os.path.exists(EXE):
                self.error = NOT_INSTALLED
                return
            tune, ver = self.tune_hz, self.version
            key = (ver, v1_lsb(tune))
            cmd = [EXE] + ([] if ver == "auto" else ["--" + ver]) + (["--v1-lsb"] if key[1] else [])
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            s = _Session(proc, key, tune)
            with self.lock:
                self.session = s
                self.error = None
                if not self.enabled or self.version != ver:           # switched in the meantime
                    self.next_start = 0.0
                    self._stop()
                    return
            for target, name in ((self._writer, "in"), (self._audio, "audio"), (self._reader, "state")):
                threading.Thread(target=target, args=(s,), name=f"freedv-{name}", daemon=True).start()
        except OSError as e:
            self.error = f"cannot start freedv_rx: {e}"
        finally:
            self.starting = False

    def _stop(self):
        """Called with self.lock held."""
        s, self.session = self.session, None
        if s:
            s.stop = True
            try:
                s.proc.kill()
            except OSError:
                pass
        self._end_over()
        self.state, self.state_t = {}, 0.0
        with self.out_lock:
            self.out = self.out[:0]
            self.playing = False

    def _writer(self, s):
        while not s.stop:
            try:
                block = s.q.get(timeout=1)
            except queue.Empty:
                continue
            try:
                s.proc.stdin.write(block)
                s.proc.stdin.flush()
            except (OSError, ValueError):
                return

    def _audio(self, s):
        rest = b""
        while not s.stop:
            try:
                chunk = s.proc.stdout.read1(19200)
            except (OSError, ValueError):
                return
            if not chunk or s.stop:
                return
            rest += chunk
            n = len(rest) & ~1
            self._push_audio(rest[:n])
            rest = rest[n:]

    def _reader(self, s):
        for raw in s.proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("{"):
                continue                  # messages of librade
            try:
                st = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                if s.stop:
                    break
                if self.tx:
                    continue
                self.state, self.state_t = st, time.time()
                self._track(st, s.tune_hz, self.state_t)
        with self.lock:
            if self.session is s and self.enabled:
                self.error = f"freedv_rx ended (code {s.proc.poll()})"
                self._stop()

    # ---------- overs ----------

    def _track(self, st, tune_hz, t):
        """The overs from the state lines: one begins with the signal and ends with the "end of over" mark, or when the
        signal is gone for OVER_GAP_S."""
        o = self.over
        if st["v"]:
            if o and (st["v"] != o["v"] or st["eoo"] != o["eoo"]):
                self._end_over()
                o = None
            if o is None:
                o = self.over = {"t": t, "freq_hz": tune_hz, "v": st["v"], "eoo": st["eoo"], "snrs": [], "call": "", "off": 0.0}
            o["last"], o["off"] = t, st["off"]
            o["snrs"].append(st["snr"])
            if st["call"] and not o["call"] and self.on_heard:
                self.on_heard(st["call"], o["v"], st["snr"])
            o["call"] = st["call"] or o["call"]
        elif o:
            if st["eoo"] != o["eoo"]:
                o["call"] = st["call"] or o["call"]      # V1 sends it in the end mark
                self._end_over()
            elif t - o["last"] > OVER_GAP_S:
                self._end_over()

    def _end_over(self):
        o, self.over = self.over, None
        if not o or (o["last"] - o["t"] < OVER_MIN_S and not o["call"]):
            return
        rec = {"t": round(o["t"], 1), "freq_hz": o["freq_hz"], "call": o["call"], "v": o["v"],
               "snr": round(float(np.median(o["snrs"])), 1), "off": round(o["off"]), "dur": round(o["last"] - o["t"], 1)}
        self.history.append(rec)
        if self.on_heard and rec["call"]:
            self.on_heard(rec["call"], rec["v"], rec["snr"])
        if self.on_event:
            try:
                self.on_event("freedv", rec)
            except Exception:
                pass                      # the log must never stop the decoder


def register(app, dec, cfg, save):
    """/api/freedv: GET = the state, the overs heard, the calling frequencies; POST {version} or {clear: true}."""
    from flask import jsonify, request

    def answer():
        return jsonify(dict(dec.info(), history=list(dec.history), freqs=FREQS))

    @app.route("/api/freedv", methods=["GET"])
    def api_freedv():
        return answer()

    @app.route("/api/freedv", methods=["POST"])
    def api_freedv_cmd():
        body = request.get_json(force=True, silent=True) or {}
        if "version" in body:
            try:
                dec.set_version(body["version"])
            except ValueError as e:
                return jsonify(error=str(e)), 400
            cfg["freedv_version"] = dec.version
            save()
        if body.get("clear"):
            dec.clear()
        return answer()


def log_line(rec):
    """A line of the daily FreeDV log: one over."""
    return (f"{rec['freq_hz'] / 1e6:.4f} MHz RADE V{rec['v']} {rec['call'] or '?'} | SNR {rec['snr']:.1f} dB | "
            f"{rec['off']:+d} Hz | {rec['dur']:.0f} s")
