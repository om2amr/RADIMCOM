"""FT8 decoder: USB passband 0–3.1 kHz above the tuned (dial) frequency, decoding with PyFT8.

PyFT8 is built for a sound card and the PC clock (15 s cycles by UTC). We replace the sound card:
the receiver's baseband is filtered, resampled to 12 kHz and fed into its time-frequency
grid in real time. Its own thread then searches for and decodes signals in every cycle.
"""
import collections
import sys
import threading
import time
import types
import warnings

import numpy as np

try:
    import pyaudio  # noqa: F401
except ImportError:
    # PyFT8 imports pyaudio, but we do not use a sound card (we supply the samples ourselves). For new
    # Python versions a ready-made PyAudio may not exist, so an empty module is enough.
    sys.modules["pyaudio"] = types.ModuleType("pyaudio")

try:
    with warnings.catch_warnings():
        # On import PyFT8 turns all warnings into exceptions for the whole process; catch_warnings undoes that.
        from PyFT8 import receiver as pft8
    IMPORT_ERROR = None
except Exception as e:  # without PyFT8 the receiver keeps running, only the FT8 decoder is unavailable
    IMPORT_ERROR = f"FT8 decoder not available ({e})"
    pft8 = types.SimpleNamespace(AudioIn=object, Receiver=object, SAMP_RATE=12000)

import re

import location
from location import locator_to_latlon


def km_between(a, b):
    """Great circle distance in km between (lat, lon) a and b."""
    import math
    f1, f2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    c = math.sin(f1) * math.sin(f2) + math.cos(f1) * math.cos(f2) * math.cos(dl)
    return round(math.acos(max(-1.0, min(1.0, c))) * 6371.0)
from sdr import lowpass

FT8_RATE = pft8.SAMP_RATE  # 12 000 Hz
MAX_FREQ = 3100.0
STATION_KEEP_S = 24 * 3600   # the station map shows up to the last 24 h
STATION_MAX = 5000
WF_ROW_S = 0.5               # audio waterfall of DECODERS › FT8 › TX: one row per 0.5 s
WF_MAX_HZ = 3000.0

_CALL = re.compile(r"^(?=.*\d)(?=.*[A-Z])[A-Z0-9/]{3,11}$")
_GRID = re.compile(r"^[A-R]{2}\d{2}$")


def sender_of(msg):
    """(callsign of the transmitting station, its 4-character locator or None) from an FT8 message, or (None, None).
    "CQ [DX|POTA|290] CALL GRID" -> CALL; "TO FROM GRID|report|73" -> FROM; hashed calls <...> have no call."""
    w = msg.split()
    if not w:
        return None, None
    if w[0] == "CQ":
        rest = w[1:]
        if len(rest) >= 2 and not _CALL.match(rest[0].strip("<>")):   # CQ modifier (DX, POTA, EU…)
            rest = rest[1:]
        call = rest[0] if rest else None
    else:
        call = w[1] if len(w) >= 2 else None
    call = (call or "").strip("<>")   # a resolved hashed call <PC40EUDXF> counts, <...> does not
    if not _CALL.match(call):
        return None, None
    grid = w[-1] if len(w) >= 3 and _GRID.match(w[-1]) and w[-1] != "RR73" else None
    return call, grid
FT8_FREQS = (1840000, 3573000, 5357000, 7074000, 10136000, 14074000, 18100000, 21074000, 24915000, 28074000)


class _Grid(pft8.AudioIn):
    """PyFT8 AudioIn without a sound card: samples (12 kHz) are supplied through feed()."""

    def __init__(self, max_freq):
        hop = int(FT8_RATE / (pft8.SYM_RATE * pft8.HPS))
        self.hop = hop
        self.samples_per_half_hop = hop // 2
        fft_len = int(pft8.BPT * FT8_RATE // pft8.SYM_RATE)
        self.nFreqs = int((fft_len // 2 + 1) * 2 * max_freq / FT8_RATE)
        self.audio_buffer = np.zeros(fft_len + self.samples_per_half_hop, dtype=np.float32)
        self.fft_in = np.zeros(fft_len, dtype=np.float32)
        self.fft_window = np.hanning(fft_len).astype(np.float32)
        self.tfgrid = np.ones((2, pft8.HPC, self.nFreqs), dtype=np.float32)
        self.indev = True
        self.tfgrid_ptr = 0
        self.check_pointer()
        self.pending = np.zeros(0, np.float32)

    def feed(self, x):
        self.pending = np.concatenate((self.pending, x))
        while len(self.pending) >= self.hop:
            self._hop(self.pending[:self.hop])
            self.pending = self.pending[self.hop:]

    def _hop(self, samples):
        # Same as AudioIn._callback, only with float input and without log(0).
        ns = len(samples)
        self.audio_buffer[:-ns] = self.audio_buffer[ns:]
        self.audio_buffer[-ns:] = samples
        self.tfgrid_ptr = (self.tfgrid_ptr + 1) % pft8.HPC
        np.multiply(self.audio_buffer[self.samples_per_half_hop:], self.fft_window, out=self.fft_in)
        z = np.fft.rfft(self.fft_in)[:self.nFreqs]
        self.tfgrid[0, self.tfgrid_ptr, :] = 20 * np.log10(np.abs(z) + 1e-6)
        np.multiply(self.audio_buffer[:-self.samples_per_half_hop], self.fft_window, out=self.fft_in)
        z = np.fft.rfft(self.fft_in)[:self.nFreqs]
        self.tfgrid[1, self.tfgrid_ptr, :] = 20 * np.log10(np.abs(z) + 1e-6)


class _NoUdp:
    def udp_send_dict(self, _msg):
        pass


class _Decoder(pft8.Receiver):
    """PyFT8 Receiver without UDP and sound card; results are sent to on_message."""

    def __init__(self, grid, on_message):
        self.latest_decode = 2
        self.max_freq = MAX_FREQ
        self.output_type = "callback"
        self.on_message = on_message
        self.candidates = []
        self.duplicate_filter = []
        payload_symb_idxs = list(range(7, 36)) + list(range(43, 72))
        self.base_payload_hops = np.array([pft8.HPS * s for s in payload_symb_idxs])
        self.hop_idxs_Costas = np.arange(7) * pft8.HPS
        self.base_freq_idxs = np.array([pft8.BPT * t for t in range(8)])
        csync = np.full((7, 8 * pft8.BPT), -1 / (8 * pft8.BPT - 1), np.float32)
        for sym_idx, tone in enumerate([3, 1, 4, 0, 6, 5, 2]):
            csync[sym_idx, tone * pft8.BPT] = 1
        self.csync_flat = csync.ravel()
        self.waterfall_max = 0
        self.udp_comms = _NoUdp()
        self.audio_in = grid
        self.running = True
        threading.Thread(target=self._cycle, name="ft8", daemon=True).start()

    def _cycle(self):
        try:
            self.manage_cycle()
        except Exception as e:  # an error in the library must not crash the application
            self.on_message({"mtype": "error", "info": str(e)})

    def send_output(self, msg_dict, noprint=False):
        self.on_message(msg_dict)


class Ft8Decoder:
    """Turns decoding on/off and prepares 12 kHz audio from the receiver's baseband."""

    def __init__(self, on_decode, on_cycle=None):
        self.on_decode = on_decode
        self.on_cycle = on_cycle or (lambda info: None)
        self.decodes = collections.deque(maxlen=400)
        self.stations = {}   # call -> newest data of the station heard (for the map), kept 24 h
        self.enabled = False
        self.error = None
        self.dial_hz = 0.0
        self._dec = None
        self._grid = None
        self._fs = None
        self.on_row = None           # on_row(bytes): audio waterfall rows (ft8qso.py sets it), None = not computed
        self._qth, self._qth_at = None, -1e9
        self._wf_at = 0.0
        self._wf_ptr = 0             # tfgrid_ptr at the last waterfall row (a wrap = a new 15 s slot began)
        self.lock = threading.Lock()

    def set_enabled(self, on):
        if on and IMPORT_ERROR:
            self.error = IMPORT_ERROR
            on = False
        with self.lock:
            if on and not self._dec:
                self._grid = _Grid(MAX_FREQ)
                self._dec = _Decoder(self._grid, self._message)
            elif not on and self._dec:
                self._dec.running = False
                self._dec = None
                self._grid = None
            self.enabled = bool(on)

    def _setup(self, fs):
        """Complex band-pass 0..3.2 kHz (USB) and resampling state."""
        self._fs = fs
        taps = 255
        n = np.arange(taps) - (taps - 1) / 2
        mid = MAX_FREQ / 2 + 50
        self._h = (lowpass(mid, fs, taps) * np.exp(2j * np.pi * mid / fs * n)).astype(np.complex64)
        self._hist = np.zeros(taps - 1, np.complex64)
        self._t = 0.0
        self._last = 0.0

    def feed(self, base, fs, dial_hz):
        """base: complex baseband (tuned frequency = 0 Hz) at sample rate fs."""
        grid = self._grid
        if grid is None:
            return
        if fs != self._fs:
            self._setup(fs)
        self.dial_hz = dial_hz
        buf = np.concatenate((self._hist, base))
        self._hist = buf[-(len(self._h) - 1):]
        usb = np.convolve(buf, self._h, mode="valid").real
        # Linear interpolation to 12 kHz; the signal is already limited to 3.2 kHz.
        y = np.concatenate(([self._last], usb))
        step = fs / FT8_RATE
        pos = np.arange(self._t, len(y) - 1, step)
        self._last = y[-1]
        if pos.size:
            self._t = pos[-1] + step - (len(y) - 1)
            grid.feed((np.interp(pos, np.arange(len(y)), y) * 3000).astype(np.float32))
        else:
            self._t -= len(y) - 1
        if self.on_row is not None:
            self._wf_row(grid)

    def _wf_row(self, grid):
        """Every WF_ROW_S one row of the audio waterfall 0-3 kHz for on_row (FT8 TX: the TX / RX frequency is picked
        in it): the mean of the PyFT8 spectra (3.125 Hz bins, 25 per second) since the last row, 6.25 Hz bins, dB
        above the row's noise floor in 0.25 dB steps (uint8). ~0.1 ms per row."""
        now = time.monotonic()
        if now - self._wf_at < WF_ROW_S:
            return
        n = min(int((now - self._wf_at) * pft8.SYM_RATE * pft8.HPS) or 1, pft8.HPC)
        self._wf_at = now
        idx = (grid.tfgrid_ptr - np.arange(n)) % pft8.HPC
        db = grid.tfgrid[0, idx, :].mean(axis=0)
        nb = int(WF_MAX_HZ / 6.25)
        db = db[:2 * nb].reshape(nb, 2).max(axis=1)
        q = np.clip((db - np.percentile(db, 30)) * 4, 0, 255).astype(np.uint8)
        # the grid's pointer is aligned to the clock (0 = slot start): wrapped since the last row = a slot edge in it
        edge = grid.tfgrid_ptr < self._wf_ptr
        self._wf_ptr = grid.tfgrid_ptr
        # the slot of this row: its start = now - the pointer's place in the cycle; 0 = even (:00 / :30), 1 = odd
        parity = int(round((time.time() - grid.tfgrid_ptr / (pft8.SYM_RATE * pft8.HPS)) / 15)) % 2
        try:
            self.on_row(q.tobytes(), edge, parity)
        except Exception:  # noqa: BLE001  (the page's update must not stop the receiver)
            pass

    def _station(self, d):
        """Station heard in decode d (with "call"): its newest message, SNR, frequency; the locator stays
        from an earlier message when this one has none."""
        with self.lock:
            s = self.stations.get(d["call"])
            if s is None:
                s = self.stations[d["call"]] = {"call": d["call"], "first": d["ts"], "n": 0}
            s.update(ts=d["ts"], snr=d["snr"], freq_hz=d["freq_hz"], msg=d["msg"], n=s["n"] + 1,
                     cq=d["msg"].startswith("CQ "))
            if "grid" in d:
                s.update(grid=d["grid"], lat=d["lat"], lon=d["lon"])
            if len(self.stations) > STATION_MAX:
                self._prune(time.time())

    def _prune(self, now):
        old = [k for k, s in self.stations.items() if now - s["ts"] > STATION_KEEP_S]
        for k in old:
            del self.stations[k]
        while len(self.stations) > STATION_MAX:   # still too many: the oldest go
            del self.stations[min(self.stations, key=lambda k: self.stations[k]["ts"])]

    def _km(self, call):
        """Distance (km, great circle) from the station locator to the centre of the call's locator, from this message
        or one heard before (the station list); None while it is not known."""
        s = self.stations.get(call)
        if not s or s.get("lat") is None:
            return None
        now = time.monotonic()
        if now - self._qth_at > 60:                 # the station location, read again at most once a minute
            self._qth_at = now
            try:
                q = location.load()
                self._qth = (q["lat"], q["lon"])
            except (OSError, KeyError, ValueError):
                self._qth = None
        return km_between(self._qth, (s["lat"], s["lon"])) if self._qth else None

    def station_list(self):
        with self.lock:
            self._prune(time.time())
            return [dict(s) for s in self.stations.values()]   # copies: the decoder thread updates them

    def clear_stations(self):
        with self.lock:
            self.stations.clear()

    def _message(self, m):
        kind = m.get("mtype")
        if kind == "decode":
            cs = m["cyclestart_string"]  # "yymmdd_HHMMSS" (UTC)
            f = float(m["fHz"])
            d = {
                "time": f"{cs[7:9]}:{cs[9:11]}:{cs[11:13]}",
                "snr": int(m["their_snr"]),
                "dt": float(m["dt"]),
                "df": round(f),
                "freq_hz": round(self.dial_hz + f),
                "msg": " ".join(x for x in m["msg_tuple"] if x),
                "ts": time.time(),
            }
            call, grid = sender_of(d["msg"])
            if call:
                d["call"] = call
                if grid:
                    d["grid"] = grid
                    d["lat"], d["lon"] = locator_to_latlon(grid)
                self._station(d)
                km = self._km(call)
                if km is not None:
                    d["km"] = km
            self.decodes.append(d)
            self.on_decode(d)
        elif kind == "rollover":
            self.on_cycle(time.strftime("%H:%M:%S", time.gmtime(15 * int(time.time() / 15))))
        elif kind == "error":
            self.error = m["info"]
