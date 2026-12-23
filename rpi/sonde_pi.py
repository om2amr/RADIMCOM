#!/usr/bin/env python3
"""Radiosonde decoder of one dongle on the Pi (rtltcp-manager 1.4.7+, server "sonde"): finds the sondes in 400-406 MHz
by itself (or listens on one fixed frequency) and decodes them with the programs of rs1729 (/opt/rtltcp-sonde, rpi/build_sonde_pi.sh).

Run by the manager as  sonde_pi.py <config.json>: it starts its own rtl_tcp on 127.0.0.1 (retuning needs no restart),
and writes JSON lines to stdout: {"frame": {...}} for every decoded frame, {"state": {...}} every STATE_S.

The band is wider than the dongle hears at once, so it is searched in windows (CENTERS), DWELL_S each. A window is
kept while it has a channel. A signal that is at least WIDE_ON_DB above the noise and WIDE_WIDTH_HZ wide gets a channel
(at most max_channels, one unknown at a time): the decoders of all chosen types listen on it until one decodes a frame (sonde_ext.ExtChannel).
A channel without a frame for TRY_S is dropped and its frequency left alone for MUTE_S (a spur must not hold the search).
Without channels only a 2048 bin spectrum is computed (cheap); the channelizer FFT runs only while a channel exists.

With "freq_hz" set there is no search: one channel stays on exactly that frequency all the time, so a sonde too weak to
be found in the spectrum is still given to the decoders (cost: the decoders of the chosen types run all the time until
one of them decodes; choose the type when it is known).

For tests: {"file": <uint8 I/Q>, "file_center_hz": …} reads a recording instead of the dongle.

config: {"serial", "rtl_tcp", "gain" (dB, -10 = AGC), "ppm", "types" [program names] | null, "freq_hz" (0 = search),
         "max_channels", "lib", "station_modules" (folder of sonde_ext.py)}
"""
import collections
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path += [HERE, os.path.dirname(HERE)]       # sonde_ext.py: next to this file on the Pi, one folder up in RADIMCOM
import sonde_ext                                 # noqa: E402

try:
    from scipy.fft import fft, ifft              # keeps complex64: about twice as fast as numpy on a Pi
except ImportError:
    from numpy.fft import fft, ifft

FS = 2048000
BLOCK = 65536                   # samples of one step (32 ms)
NFFT = 4096                     # FFT of the channelizer (hop NFFT / 2)
SEG = 2048                      # bins of the detection spectrum (1 kHz)
CENTERS = (400980000, 402940000, 404900000)     # windows of ±0.48 FS: 400.0 - 405.88 MHz
BAND = (400.0e6, 406.0e6)
WIDE_RATE = 44100.0             # channel rate at least: FS / 32 = 64 kS/s (the decoders take it as it is, no upsampling)
WIDE_PASS_HZ = 12000.0
WIDE_DELAY = 1024
ON_DB, WIDTH_HZ, GAP_HZ = 8.0, 4000.0, 10000.0  # as sonde.py MULTI
MATCH_HZ = 8000.0
EVAL_S = 1.0
DWELL_S = 10.0                  # a window without a channel
TRY_S = 20.0                    # a channel that never decoded a frame
KEEP_S = 90.0                   # a channel that decoded, silent and without a signal
MUTE_S = 600.0                  # a frequency where nothing was decoded
QUEUE = 40                      # blocks waiting (1.3 s); more: dropped (the Pi is too slow)
STATE_S = 2.0


class Channelizer:
    """Narrow channels cut from the dongle samples by overlap-save with many short FFTs (NFFT, hop half of it): the
    FFTs are shared by all channels (one 131072 point FFT a block, as sonde.py MULTI on a PC, takes longer on a Pi 3B+
    than the block lasts). A channel takes the bins around its frequency, tapered from WIDE_PASS_HZ, and a short
    inverse FFT gives its samples at fs / D; centres are on even bins, so the frames join without a phase step."""

    def __init__(self, fs=FS):
        self.fs, self.N = fs, NFFT
        d = 1
        while fs / (d * 2) >= WIDE_RATE:
            d *= 2
        self.M = NFFT // d
        self.rate = fs / d
        f = (np.arange(self.M) - self.M // 2) * fs / NFFT
        a = np.clip((np.abs(f) - WIDE_PASS_HZ) / (self.rate / 2 - WIDE_PASS_HZ), 0, 1)
        h = 0.5 * (1 + np.cos(np.pi * a)) * np.exp(-2j * np.pi * (np.arange(self.M) - self.M // 2) * WIDE_DELAY / NFFT)
        self.h = np.fft.ifftshift(h).astype(np.complex64)
        self.prev = np.zeros(NFFT // 2, np.complex64)
        self.X = None

    def frame(self, cur, wanted):
        """A block (a multiple of NFFT / 2 samples); the FFTs only when a channel wants them."""
        hop = NFFT // 2
        if wanted:
            x = np.concatenate((self.prev, cur))
            rows = np.lib.stride_tricks.as_strided(x, (len(cur) // hop, NFFT), (hop * x.itemsize, x.itemsize))
            self.X = fft(rows, axis=1)
        self.prev = cur[-hop:].copy()

    def bin_of(self, offset_hz):
        return 2 * int(round(offset_hz / self.fs * self.N / 2))

    def channel(self, k):
        idx = (k + np.fft.ifftshift(np.arange(-(self.M // 2), self.M - self.M // 2))) % self.N
        y = ifft(self.X[:, idx] * self.h, axis=1) * (self.M / self.N)
        return y[:, self.M // 2:].ravel().astype(np.complex64)


def spectrum(x):
    """Mean power of the block in SEG bins, DC in the middle (every fourth segment: enough for detection)."""
    seg = x[:len(x) // SEG * SEG].reshape(-1, SEG)[::4]
    p = fft(seg, axis=1)
    return np.fft.fftshift(np.mean(p.real ** 2 + p.imag ** 2, axis=0))


def find_signals(db, freqs):
    """[(centre Hz, dB above the noise)] of the sonde-like signals of a max-hold spectrum (as sonde.find_signals)."""
    bin_hz = freqs[1] - freqs[0]
    sm = np.convolve(db, np.ones(3) / 3, "same")
    sel = (np.abs(np.arange(len(db)) - len(db) // 2) < 0.48 * len(db)) & (freqs >= BAND[0]) & (freqs <= BAND[1])
    if sel.sum() < 8:
        return []
    noise = float(np.median(sm[sel]))
    above = sel & (sm > noise + 5.0)
    runs, i, n = [], 0, len(sm)
    while i < n:
        if not above[i]:
            i += 1
            continue
        j = i
        while j < n and above[j]:
            j += 1
        if runs and (i - runs[-1][1]) * bin_hz <= GAP_HZ:
            runs[-1][1] = j
        else:
            runs.append([i, j])
        i = j
    out = []
    for i, j in runs:
        m = above[i:j]
        peak = float(sm[i:j].max())
        if m.sum() * bin_hz >= WIDTH_HZ and peak >= noise + ON_DB:
            w = np.where(m, 10 ** ((sm[i:j] - noise) / 10) - 1, 0.0)
            out.append((float((freqs[i:j] * w).sum() / w.sum()), round(peak - noise, 1)))
    return out


class Channel:
    def __init__(self, hz, level, chz, center, now):
        self.k = chz.bin_of(hz - center)
        self.hz = center + self.k * chz.fs / chz.N
        self.ext = sonde_ext.ExtChannel(chz.rate)
        self.born = self.seen = now
        self.frame_t = None
        self.level = level
        self.type = self.serial = None
        self.frames = 0


class Scanner:
    def __init__(self, cfg, tune, out):
        self.cfg, self.tune, self.out = cfg, tune, out
        self.fixed = int(cfg.get("freq_hz") or 0)
        # a fixed frequency: the window sits 200 kHz below it, away from the DC spike of the dongle
        self.centers = (self.fixed - 200000,) if self.fixed else CENTERS
        self.max_ch = max(1, min(6, int(cfg.get("max_channels") or 2)))
        self.chz = Channelizer()
        self.chans = []
        self.muted = {}                 # kHz -> until
        self.win = 0
        self.center = None
        self.acc = None
        self.t = 0.0                    # seconds of samples since the last detection
        self.clock = 0.0                # seconds of samples in all (the times here: also right for a file)
        self.since = 0.0                # when this window was tuned
        self.frames = 0
        self.found = []
        self.retune(0)

    def retune(self, win):
        self.win = win % len(self.centers)
        center = self.centers[self.win]
        self.since = self.clock
        self.acc, self.t = None, 0.0
        if center != self.center:
            self.center = center
            self.chz.prev = np.zeros(NFFT // 2, np.complex64)
            self.tune(center)
        if self.fixed and not self.chans:
            self.chans.append(Channel(self.fixed, 0.0, self.chz, center, self.clock))

    def block(self, iq):
        now = self.clock = self.clock + len(iq) / FS
        chz = self.chz
        chz.frame(iq, bool(self.chans))
        db = 10 * np.log10(spectrum(iq) + 1e-20)
        self.acc = db if self.acc is None else np.maximum(self.acc, db)
        self.t += len(iq) / FS
        if self.chans and chz.X is not None:
            for c in self.chans:
                self.decode(c, chz.channel(c.k), now)
        if not self.chans:
            chz.X = None
        if self.t >= EVAL_S:
            self.detect(now)

    def decode(self, c, base, now):
        for _name, j in c.ext.process(base):
            d = sonde_ext.to_frame(j)
            if d is None:
                continue
            if d["type"] == "DFM" and not d.get("serial"):
                d["serial"] = f"DFM-{c.hz / 1e6:.3f}"
            d["freq_hz"] = round(c.hz)
            d["level_db"] = c.level
            c.frame_t, c.type, c.serial = now, d["type"], d.get("serial")
            c.frames += 1
            self.frames += 1
            self.out({"frame": d})

    def detect(self, now):
        freqs = self.center + (np.arange(SEG) - SEG / 2 + 0.5) * FS / SEG
        self.found = find_signals(self.acc, freqs)
        self.acc, self.t = None, 0.0
        if self.fixed:                                  # the channel stays; only its level is read off the spectrum
            for c in self.chans:
                c.level = max((l for hz, l in self.found if abs(hz - c.hz) <= MATCH_HZ), default=0.0)
            return
        self.muted = {k: t for k, t in self.muted.items() if t > now}
        for hz, lvl in sorted(self.found, key=lambda x: -x[1]):
            if abs(hz - self.center) < 5000 or any(abs(hz / 1000 - k) < MATCH_HZ / 1000 for k in self.muted):
                continue
            c = min(self.chans, key=lambda c: abs(c.hz - hz), default=None)
            if c is not None and abs(c.hz - hz) <= MATCH_HZ:
                c.seen, c.level = now, lvl
            elif len(self.chans) < self.max_ch and all(c.frame_t is not None for c in self.chans):
                # one unknown signal at a time: all its decoders together take ~2.5 cores of a Pi 3B+
                self.chans.append(Channel(hz, lvl, self.chz, self.center, now))
        for c in list(self.chans):
            never = c.frame_t is None and (now - c.born > TRY_S or now - c.seen > 10.0)
            lost = c.frame_t is not None and now - c.frame_t > KEEP_S and now - c.seen > KEEP_S
            stale = c.frame_t is not None and now - c.frame_t > 5 * KEEP_S     # a carrier left on the frequency
            if never or lost or stale:
                if now - c.born > TRY_S - 1:
                    self.muted[round(c.hz / 1000)] = now + MUTE_S
                c.ext.close()
                self.chans.remove(c)
        waiting = any(abs(hz - self.center) >= 5000 and not any(abs(hz / 1000 - k) < MATCH_HZ / 1000 for k in self.muted)
                      for hz, _ in self.found)       # a signal of this window still to be tried
        if not self.chans and not waiting and len(self.centers) > 1 and now - self.since >= DWELL_S:
            self.retune(self.win + 1)

    def state(self):
        now = self.clock
        return {"center_hz": self.center, "windows": len(self.centers), "frames": self.frames,
                "types": sonde_ext.enabled(), "max_channels": self.max_ch,
                "signals": [[round(h), l] for h, l in self.found[:8]],
                "channels": [{"hz": round(c.hz), "level_db": c.level, "type": c.type, "serial": c.serial, "frames": c.frames,
                              "age_s": None if c.frame_t is None else round(now - c.frame_t, 1),
                              "decoders": len(c.ext.procs), "dropped": c.ext.dropped} for c in self.chans],
                "muted": sorted(self.muted)}


def to_iq(raw):
    x = np.frombuffer(raw, np.uint8).astype(np.float32).view(np.complex64).copy()
    x -= np.complex64(127.4 + 127.4j)
    x *= np.float32(1 / 127.5)
    return x


class Tcp:
    """Its own rtl_tcp on 127.0.0.1 and the connection to it: samples in a queue, commands for retuning."""

    def __init__(self, cfg):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.p = subprocess.Popen([cfg.get("rtl_tcp") or "rtl_tcp", "-a", "127.0.0.1", "-p", str(port),
                                   "-d", cfg["serial"], "-n", "64"], stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            if self.p.poll() is not None:
                raise OSError(f"rtl_tcp exited with {self.p.returncode} (dongle busy or gone)")
            try:
                self.s = socket.create_connection(("127.0.0.1", port), timeout=2)
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise OSError("rtl_tcp does not answer")
        self.s.settimeout(15)
        self.read(12)                              # the header "RTL0…"
        self.q = collections.deque()
        self.ev = threading.Event()
        self.lost = 0
        self.skip = 0
        self.error = None
        self.cmd(2, FS)
        self.cmd(5, int(cfg.get("ppm") or 0))
        gain = float(cfg.get("gain", 49.6))
        if gain > -10:
            self.cmd(3, 1)
            self.cmd(4, int(round(gain * 10)))
        else:
            self.cmd(3, 0)
        threading.Thread(target=self.reader, daemon=True).start()

    def cmd(self, c, v):
        self.s.sendall(struct.pack(">BI", c, v & 0xFFFFFFFF))

    def tune(self, hz):
        self.cmd(1, int(hz))
        self.skip = 4                              # blocks still of the old frequency
        if hasattr(self, "q"):
            self.q.clear()

    def read(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.s.recv(n - len(buf))
            if not chunk:
                raise OSError("rtl_tcp closed the connection")
            buf += chunk
        return bytes(buf)

    def reader(self):
        try:
            while True:
                b = self.read(2 * BLOCK)
                if self.skip > 0:
                    self.skip -= 1
                    continue
                if len(self.q) >= QUEUE:
                    self.q.popleft()
                    self.lost += 1
                self.q.append(b)
                self.ev.set()
        except OSError as e:
            self.error = str(e)
            self.ev.set()

    def next(self):
        while True:
            try:
                return self.q.popleft()
            except IndexError:
                if self.error:
                    raise OSError(self.error)
                self.ev.wait(1)
                self.ev.clear()

    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(3)
            except subprocess.TimeoutExpired:
                self.p.kill()


def main():
    threading.stack_size(1 << 20)                  # two threads a decoder: 8 MB each would only reserve address space
    with open(sys.argv[1], encoding="utf-8") as f:
        cfg = json.load(f)
    sonde_ext.LIB = cfg.get("lib") or "/opt/rtltcp-sonde"
    sonde_ext.set_enabled(cfg.get("types"))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    lock = threading.Lock()

    def out(obj):
        with lock:
            sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    if not sonde_ext.available():
        print(f"no decoder in {sonde_ext.LIB}", flush=True)
        return 1
    if cfg.get("file"):                             # tests: a recording, as fast as the decoders take it
        sonde_ext.WAIT = True
        sc = Scanner(cfg, lambda hz: None, out)
        sc.centers, sc.center = (cfg["file_center_hz"],), cfg["file_center_hz"]
        with open(cfg["file"], "rb") as f:
            while True:
                raw = f.read(2 * BLOCK)
                if len(raw) < 2 * BLOCK:
                    break
                sc.block(to_iq(raw))
        time.sleep(3)
        for c in sc.chans:
            sc.decode(c, np.zeros(2048, np.complex64), sc.clock)
        out({"state": sc.state()})
        return 0
    tcp = Tcp(cfg)
    try:
        sc = Scanner(cfg, tcp.tune, out)
        last = time.monotonic()
        while True:
            sc.block(to_iq(tcp.next()))
            now = time.monotonic()
            if now - last >= STATE_S:
                last = now
                out({"state": dict(sc.state(), lost_blocks=tcp.lost)})
    except OSError as e:
        print(f"sonde: {e}", flush=True)
        return 1
    finally:
        tcp.close()


if __name__ == "__main__":
    sys.exit(main())
