"""FT8 decoder: USB passband 0–3.1 kHz above the tuned (dial) frequency, decoding with PyFT8.

PyFT8 is built for a sound card and the PC clock (15 s cycles by UTC). We replace the sound card:
the receiver's baseband is filtered, resampled to 12 kHz and fed into its time-frequency
grid in real time. Its own thread then searches for and decodes signals in every cycle.

LQ8 (set_proto): the same signal with another Costas array and other messages (lq8.py), so the same decoder runs with
those two exchanged, one mode at a time.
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
import lq8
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

    def __init__(self, max_freq, proto="FT8"):
        self.costas = COSTAS[proto]
        hop =int(FT8_RATE / (pft8.SYM_RATE * pft8.HPS))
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
        # Audio of the last ~20 s by hop, for the SNR report (snr_2500): hop number n is in audio[n % AUDIO_HOPS],
        # row_hop[r] = the hop number that wrote tfgrid row r (the row pointer jumps when re-synced to the clock).
        self.hop_n = 0
        self.audio = np.zeros((AUDIO_HOPS, hop), np.float32)
        self.row_hop = np.zeros(pft8.HPC, np.int64)
        self.sbase, self.sbase_slot = None, None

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
        self.hop_n += 1
        self.audio[self.hop_n % AUDIO_HOPS] = samples
        self.row_hop[self.tfgrid_ptr] = self.hop_n
        np.multiply(self.audio_buffer[self.samples_per_half_hop:], self.fft_window, out=self.fft_in)
        z = np.fft.rfft(self.fft_in)[:self.nFreqs]
        self.tfgrid[0, self.tfgrid_ptr, :] = 20 * np.log10(np.abs(z) + 1e-6)
        np.multiply(self.audio_buffer[:-self.samples_per_half_hop], self.fft_window, out=self.fft_in)
        z = np.fft.rfft(self.fft_in)[:self.nFreqs]
        self.tfgrid[1, self.tfgrid_ptr, :] = 20 * np.log10(np.abs(z) + 1e-6)


# The 77 message bits of each decode, for the SNR (PyFT8 computes them in crc_unpack91 but returns only the text).
_bits77 = collections.OrderedDict()
PROTOS = ("FT8", "LQ8")
COSTAS = {"FT8": (3, 1, 4, 0, 6, 5, 2), "LQ8": lq8.COSTAS}
_this = threading.local()       # of a decoder thread: .lq8 = it decodes LQ8, .step = "osd" / "raw" inside PyFT8's osd() / decode_raw91()


def _crc14_ok(bits91):
    """The CRC-14 of FT8 (and LQ8): the 77 message bits zero-extended to 82, polynomial 0x2757."""
    crc = 0
    for i in range(96):
        crc = (crc << 1) | ((bits91 >> (90 - i)) & 1 if i < 77 else 0)
        if crc & 0x4000:
            crc ^= 0x6757
    return crc == bits91 & 0x3FFF


def _marked(step, orig):
    def run(*args):
        _this.step = step
        try:
            return orig(*args)
        finally:
            _this.step = ""
    return run


def _crc_unpack91_keep(bits91_int, _orig=getattr(pft8, "crc_unpack91", None)):
    if getattr(_this, "lq8", False):
        bits77 = bits91_int >> 14
        # "raw" (hard decisions, only the CRC checked) lets noise through like the OSD; what it refuses is tried by the LDPC
        step = getattr(_this, "step", "")
        msg = lq8.unpack(bits77, weak=bool(step), keep=step != "osd") if bits77 and _crc14_ok(bits91_int) else None
    else:
        msg, bits77 = _orig(bits91_int)
    if msg:
        _bits77[tuple(msg)] = bits77
        while len(_bits77) > 2000:
            _bits77.popitem(last=False)
    return msg, bits77


if not IMPORT_ERROR:
    pft8.crc_unpack91 = _crc_unpack91_keep
    pft8.osd = _marked("osd", pft8.osd)
    pft8.decode_raw91 = _marked("raw", pft8.decode_raw91)
    from PyFT8 import transmitter as _pft8tx

# SNR report: a port of WSJT-X 2.7.0 (lib/ft8/ft8b.f90 lines 438-460, the default branch, with ft8_decode.f90 xbase,
# get_spectrum_baseline.f90, baseline.f90, pctile.f90, nuttal_window.f90, ft8_downsample.f90, sync8d.f90).
AUDIO_HOPS = 520        # ~21 s of audio by hop (40 ms) kept for snr_2500 (a decode comes up to ~17 s after its slot)
_NSPS = 1920            # samples per FT8 symbol at 12 kHz
_NFFT1 = 2 * _NSPS      # get_spectrum_baseline: 3840-point spectra stepped by 1920 over the 15 s slot
_NF = 92                # of them fit in the slot (j = 1..93, the 93rd exits)
_NFA, _NFB = 200, 3000  # baseline fit band (WSJT-X: the decode band F Low..F High; our audio is cut at 3.1 kHz)
_SYNC_ROWS = np.r_[0:7, 36:43, 72:79]
_n = np.arange(_NSPS)


def _nuttall(n):
    i = np.arange(n)
    w = (0.3635819 - 0.4891775 * np.cos(2 * np.pi * i / n) + 0.1365995 * np.cos(4 * np.pi * i / n)
         - 0.0106411 * np.cos(6 * np.pi * i / n))
    return w / w.sum() * _NSPS * 2 / 300.0


_WIN = _nuttall(_NFFT1)

# the page's waterfall as WSJT-X's (ft8.Ft8Decoder._page_row)
PG_NFFT = 16384                    # symspec.f90 nfft3: 0.732 Hz bins
PG_STEP_HOPS = 2                   # jstep = nsps / 2 = 960 samples = 2 hops of 480
PG_FFT_HOPS = -(-PG_NFFT // 480)   # hops holding the FFT's samples
PG_AVG = 5                         # WaterfallAvg (default 5): a row per 5 half symbols = 0.4 s
PG_BPP = 4                         # BinsPerPixel: 4 x 0.732 = 2.93 Hz a pixel
PG_NBINS = 4096                    # 0..3000 Hz
_PG_WIN = _nuttall(PG_NFFT)


def _flat4(s):
    """WSJT-X flat4.f90 with nflatten 1: power -> dB, minus a 4th-degree polynomial through the points at or below the
    10th percentile (pctile.f90: the nint(n * 0.1)-th smallest) of each of 10 segments (at most 1000 points kept)."""
    s = 10.0 * np.log10(np.maximum(s, 1e-30))
    n = len(s)
    nlen, i0 = n // 10, n // 2
    xs, ys = [], []
    for k in range(1, 11):
        ia, ib = (k - 1) * nlen, (n if k == 10 else k * nlen)
        seg = s[ia:ib]
        j = min(max(int(np.floor(len(seg) * 0.1 + 0.5)), 1), len(seg))
        base = np.sort(seg)[j - 1]
        idx = np.nonzero(seg <= base)[0]
        xs.extend(ia + idx + 1 - i0)                   # Fortran: x = i - i0, i counted from 1, i0 = n / 2
        ys.extend(seg[idx])
    if len(xs) > 1000:                                  # k stops at 1000: the later points overwrite the 1000th
        xs, ys = xs[:999] + xs[-1:], ys[:999] + ys[-1:]
    a = np.polyfit(np.array(xs, float), np.array(ys), 4)
    return s - np.polyval(a, np.arange(1, n + 1) - i0)


def _sbase(dd, frames):
    """WSJT-X sbase (dB, index i = i * 3.125 Hz): average spectrum of the slot (sum of the Nuttall spectra of `frames`
    frames; a part of the slot not received yet is zero, as in WSJT-X's early pass), then baseline(): in each of 10
    segments of nfa..nfb the points at or below the 10th percentile, a 4th-degree polynomial through them, + 0.65 dB."""
    savg = np.zeros(_NFFT1 // 2 + 1)
    for j in range(frames):
        seg = dd[j * _NSPS:j * _NSPS + _NFFT1]
        if seg.any():                                     # an all-zero frame adds nothing
            savg += np.abs(np.fft.rfft(seg * _WIN)) ** 2
    df = FT8_RATE / _NFFT1
    ia, ib = max(1, int(_NFA / df + 0.5)), int(_NFB / df + 0.5)
    s = 10.0 * np.log10(np.maximum(savg, 1e-30))
    nlen, i0 = (ib - ia + 1) // 10, (ib - ia + 1) // 2
    xs, ys = [], []
    for n in range(10):
        ja = ia + n * nlen
        seg = s[ja:ja + nlen]
        base = np.sort(seg)[min(max(int(nlen * 0.1 + 0.5), 1), nlen) - 1]
        k = np.nonzero(seg <= base)[0]
        xs.extend(ja + k - i0)
        ys.extend(seg[k])
    a = np.polyfit(np.array(xs, float), np.array(ys), 4)
    sb = np.full(len(s), np.nan)
    sb[ia:ib + 1] = np.polyval(a, np.arange(ia, ib + 1) - i0) + 0.65
    return sb


_DF = np.arange(-2.5, 2.51, 0.5)                          # sync8d frequency peak-up: +-2.5 Hz in 0.5 Hz steps
_TWEAK = np.exp(-2j * np.pi * _n[:, None] * _DF / FT8_RATE)   # 1920 x 11, multiplied in instead of new cos / sin


def _tones_c(f0_hz):
    """Complex DFT vectors of the 8 tones f0_hz + 6.25 k over one symbol (1920 x 8)."""
    return np.exp(-2j * np.pi * _n[:, None] * (f0_hz + 6.25 * np.arange(8)) / FT8_RATE)


def _tones_t(ec):
    """ec as cos and sin side by side (1920 x 16, float32 like the audio), so the product stays a real matrix one."""
    return np.hstack((ec.real, -ec.imag)).astype(np.float32)


def _s8sq(x, starts, et):
    """WSJT-X s8**2 of the symbols starting at samples `starts` of x for the tones et (_tones_t), each symbol its own
    0.16 s rectangular window. WSJT-X mixes to 200 S/s first (ft8_downsample, scaled 1/sqrt(192000 * 3200)) and takes
    a 32-point FFT: for a band-limited signal that is the 1920-point DFT at 12 kHz / sqrt(60), so s8**2 = |DFT|**2 / 60."""
    y = (x[starts[:, None] + _n] @ et).astype(np.float64)
    return (y[:, :8] ** 2 + y[:, 8:] ** 2) / 60.0


def snr_2500(grid, c):
    """SNR report in dB of decoded candidate c, as WSJT-X computes it: the message re-encoded to its 79 tones,
    start (+-40 ms in 2.5 ms steps) and frequency (+-2.5 Hz in 0.5 Hz) peaked up on the Costas tones (sync8d),
    xsig = sum of s8**2 of the sent tones, xbase = 10**((sbase(f1) - 40) / 10),
    SNR = 10 log10(xsig / xbase / 3e6 - 1) - 27 (-57 when that is <= 0.1), at least -24.
    Cost: one baseline per slot (92 FFTs of 3840), then ~20 small matrix products per decode."""
    bits77 = _bits77.get(tuple(c["decode_result"]))
    if bits77 is None:
        return -24
    tones = np.array(_pft8tx.encode_bits77(bits77))
    costas3 = np.tile(grid.costas, 3)
    tones[_SYNC_ROWS] = costas3
    hop, hps = grid.hop, pft8.HPS
    # The tfgrid[0] cell of row r is the 3840-sample window ending with hop row_hop[r]: its centred symbol is hops -5..-2.
    # Anchor on symbol 0's row: PyFT8 decodes early (from symbol 31 on), when the rows of the last symbols still hold
    # the previous slot.
    sym0 = int(grid.row_hop[int(c["h0_idx"]) % pft8.HPC]) - 5      # hop where symbol 0 begins
    slot0 = sym0 - int(round((float(c["dt"]) + 0.5) * pft8.SYM_RATE * hps))   # hop where the 15 s slot begins
    if slot0 <= grid.hop_n - AUDIO_HOPS:
        return -24
    # No waiting for the rest of the signal (the decode must reach the QSO before our next slot is chosen): as
    # WSJT-X's early pass (ft8_decode.f90, nzhsym 41: dd = iwave, the samples not received yet are zero) the report
    # comes from the audio received so far, the rest of the slot zero, for the baseline and the signal alike.
    full = pft8.HPC + 2
    have = min(grid.hop_n + 1 - slot0, full)
    x = np.zeros(full * hop, np.float32)
    x[:have * hop] = grid.audio[np.arange(slot0, slot0 + have) % AUDIO_HOPS].ravel()
    if grid.sbase_slot != (slot0, have // 25):            # again when 1 s more audio came (WSJT-X: every pass)
        grid.sbase, grid.sbase_slot = _sbase(x, _NF), (slot0, have // 25)
    s0 = (sym0 - slot0) * hop
    rows = np.arange(79)
    f1 = float(c["fHz"])

    def sync(start, et):
        p = _s8sq(x, start + _NSPS * _SYNC_ROWS, et)
        return np.sum(p[np.arange(21), costas3])

    def peak(starts, et):
        ok = [s for s in starts if 0 <= s and s + 79 * _NSPS <= len(x)]
        return max(ok, key=lambda s: sync(s, et)) if ok else None

    ec = _tones_c(f1)
    et = _tones_t(ec)
    start = peak(range(s0 - hop, s0 + hop + 1, 120), et)                  # 10 ms steps, then 2.5 ms
    if start is None:
        return -24
    start = peak(range(start - 90, start + 91, 30), et)
    k = max(range(len(_DF)), key=lambda j: sync(start, _tones_t(ec * _TWEAK[:, j:j + 1])))
    f1 += _DF[k]
    i = int(f1 / 3.125 + 0.5)
    if not 0 <= i < len(grid.sbase) or np.isnan(grid.sbase[i]):
        return -24
    xbase = 10.0 ** (0.1 * (grid.sbase[i] - 40.0))
    xsig = np.sum(_s8sq(x, start + _NSPS * rows, _tones_t(ec * _TWEAK[:, k:k + 1]))[rows, tones])
    arg = xsig / xbase / 3.0e6 - 1.0
    snr = 10.0 * np.log10(arg if arg > 0.1 else 0.001) - 27.0
    return int(round(max(snr, -24.0)))


class _NoUdp:
    def udp_send_dict(self, _msg):
        pass


class _Decoder(pft8.Receiver):
    """PyFT8 Receiver without UDP and sound card; results are sent to on_message."""

    def __init__(self, grid, on_message, proto="FT8"):
        self.lq8 = proto == "LQ8"
        self.costas = COSTAS[proto]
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
        for sym_idx, tone in enumerate(self.costas):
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
        if self.running:                         # switched off / to the other mode in the middle of a slot: nothing more
            self.on_message(msg_dict)

    def search_and_decode(self):
        _this.lq8 = self.lq8
        super().search_and_decode()

    def search(self, t0_cyc, cycle_start_str):
        """The library's search() with the same result, but the sync score of all frequencies and start hops computed at
        once: its Python loop takes 1 s of a fast PC per slot and 7 s on a small server, so no time is left to decode."""
        hps, bpt, n = pft8.HPS, pft8.BPT, 8 * pft8.BPT
        f0 = np.arange(int(100 / 3.125), self.audio_in.nFreqs - n)
        h0 = np.arange(*pft8.H0_RANGE)
        grid = self.audio_in.tfgrid[1].copy()
        win = np.lib.stride_tricks.sliding_window_view(grid, n, axis=1)[:, f0]      # [hop, frequency, the 8 tones]
        box, top = win.sum(axis=2), win.max(axis=2)
        off = 1 / (n - 1)                                # csync of __init__: 1 at the Costas tone, -off elsewhere
        score, peak = np.zeros((len(h0), len(f0)), np.float32), np.full((len(h0), len(f0)), -np.inf, np.float32)
        for hop, tone in zip(self.hop_idxs_Costas + 36 * hps, self.costas):
            rows = h0 + hop
            score += (1 + off) * grid[rows][:, f0 + tone * bpt] - off * box[rows]
            np.maximum(peak, top[rows], out=peak)
        score /= peak
        best = score.argmax(axis=0)
        score = score[best, np.arange(len(f0))]
        keep = np.flatnonzero(score > pft8.MIN_SCORE)
        keep = keep[np.argsort(-score[keep], kind="stable")][:pft8.MAX_CANDS]
        out = []
        for i in keep[np.argsort(best[keep], kind="stable")]:
            f, h = int(f0[i]), int(h0[best[i]])
            tsec = h / (pft8.SYM_RATE * hps)
            out.append({"h0_idx": h, "score": float(score[i]), "f0_idx": f, "cs": cycle_start_str,
                        "p_idx": np.ix_([(h + x) % pft8.HPC for x in self.base_payload_hops], f + self.base_freq_idxs),
                        "fHz": 3.125 * f, "dt": tsec - 0.5, "abs_t0": t0_cyc + tsec,
                        "decode_info": None, "decode_result": None, "saved_llrs": []})
        return out

    def check_and_send(self, c):
        # PyFT8's own: SNR = (max - min dB of the signal's cells) - 58, clipped to +-24: a dynamic range, not an SNR
        # (on the air ~40 % of decodes came out +24). Same as the library, only with snr_2500().
        self.last_attempt_stop = time.time()
        if c["decode_result"] and c["decode_result"] not in self.duplicate_filter:
            c["decode_info"] = f" s={c['score']:5.2f} {c['decode_info']}"
            self.duplicate_filter.append(c["decode_result"])
            self.send_output({"mtype": "decode", "cyclestart_string": c["cs"], "t_decode": time.time(),
                              "fHz": f"{c['fHz']:7.2f}", "dt": f"{c['dt']:+04.2f}", "decode_info": c["decode_info"],
                              "their_snr": f"{snr_2500(self.audio_in, c):+03d}", "msg_tuple": c["decode_result"]})


class Ft8Decoder:
    """Turns decoding on/off and prepares 12 kHz audio from the receiver's baseband."""

    def __init__(self, on_decode, on_cycle=None):
        self.on_decode = on_decode
        self.on_cycle = on_cycle or (lambda info: None)
        self.decodes = collections.deque(maxlen=400)
        self.stations = {}   # call -> newest data of the station heard (for the map), kept 24 h
        self.enabled = False
        self.proto = "FT8"           # or "LQ8" (set_proto)
        self.error = None
        self.dial_hz = 0.0
        self._dec = None
        self._grid = None
        self._fs = None
        self.on_row = None           # on_row(bytes): audio waterfall rows (ft8qso.py sets it), None = not computed
        self._qth, self._qth_at = None, -1e9
        self._wf_at = 0.0
        self._wf_ptr = 0             # tfgrid_ptr at the last waterfall row (a wrap = a new 15 s slot began)
        self.on_page_row = None      # on_page_row(bytes, edge, parity): the page's WSJT-X style rows, None = not computed
        self.page_rows_wanted = None  # () -> bool: computed only while someone takes them (None = always)
        self._pg_hop, self._pg_ptr, self._pg_n, self._pg_sum = 0, 0, 0, None
        self.lock = threading.Lock()

    def set_enabled(self, on):
        if on and IMPORT_ERROR:
            self.error = IMPORT_ERROR
            on = False
        with self.lock:
            if on and not self._dec:
                self._grid = _Grid(MAX_FREQ, self.proto)
                self._dec = _Decoder(self._grid, self._message, self.proto)
            elif not on and self._dec:
                self._dec.running = False
                self._dec = None
                self._grid = None
            self.enabled = bool(on)

    def set_proto(self, proto):
        """"FT8" | "LQ8". True when it changed: the decodes of the other mode are cleared (they cannot be answered)."""
        if proto not in PROTOS:
            raise ValueError(f"mode {' | '.join(PROTOS)}")
        if proto == self.proto:
            return False
        on = self.enabled
        self.set_enabled(False)
        self.proto = proto
        self.decodes.clear()
        self.set_enabled(on)
        return True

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
        if self.on_page_row is not None and (self.page_rows_wanted is None or self.page_rows_wanted()):
            self._page_row(grid)
        else:
            self._pg_hop = grid.hop_n                    # not computed: no catching up when it is wanted again

    def _page_row(self, grid):
        """The page's audio waterfall 0-3 kHz (DECODERS › FT8 › TX and its enlarged bubble) as WSJT-X makes its
        waterfall: symspec.f90 (a 16384-point FFT with a Nuttall window every half symbol, 960 samples), WideGraph::
        dataSink2 (WaterfallAvg 5 of them averaged = one row per 0.4 s, BinsPerPixel bins summed per pixel),
        flat4.f90 (dB, the baseline flattened: a 4th-degree polynomial through the lowest 10 % of 10 segments) and
        One uint8 per pixel of 2.93 Hz (BinsPerPixel 4: 1024 bytes): dB above the baseline + 10 in 0.25 dB steps; the
        page colours it as CPlotter::draw (with its Gain / Zero). ~0.7 % of one core while someone shows it.
        The coarser _wf_row stays for HUNT."""
        if self._pg_hop > grid.hop_n:                    # FT8 was off and on: a new grid, its hops count from 0 again
            self._pg_hop, self._pg_n, self._pg_ptr = grid.hop_n, 0, grid.tfgrid_ptr
        while self._pg_hop + PG_STEP_HOPS <= grid.hop_n:
            self._pg_hop = max(self._pg_hop + PG_STEP_HOPS, grid.hop_n - PG_STEP_HOPS * PG_AVG)   # no catching up
            end = self._pg_hop
            if end < PG_FFT_HOPS:
                continue
            x = grid.audio[np.arange(end - PG_FFT_HOPS + 1, end + 1) % AUDIO_HOPS].ravel()[-PG_NFFT:]
            sx = np.abs(np.fft.rfft(x * _PG_WIN)[1:PG_NBINS + 1]) ** 2
            self._pg_sum = sx if self._pg_n == 0 else self._pg_sum + sx
            self._pg_n += 1
            if self._pg_n < PG_AVG:
                continue
            s = self._pg_sum / self._pg_n
            self._pg_n = 0
            sw = PG_BPP * s.reshape(-1, PG_BPP).sum(axis=1).astype(np.float64)
            y = _flat4(sw)
            # dB above the flattened baseline, -10..+53.75 dB in 0.25 dB steps: the page applies WSJT-X's colour
            # formula with its own Gain / Zero sliders (static/ft8tx.js)
            q = np.clip(np.round((y + 10.0) * 4.0), 0, 255).astype(np.uint8)
            edge = grid.tfgrid_ptr < self._pg_ptr
            self._pg_ptr = grid.tfgrid_ptr
            parity = int(round((time.time() - grid.tfgrid_ptr / (pft8.SYM_RATE * pft8.HPS)) / 15)) % 2
            try:
                self.on_page_row(q.tobytes(), edge, parity)
            except Exception:  # noqa: BLE001  (the page's update must not stop the receiver)
                pass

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

    def clear(self):
        """CLR: the decodes and the stations heard."""
        self.decodes.clear()
        self.clear_stations()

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
            if self.proto == "LQ8":
                d["mode"] = "LQ8"
                if len(m["msg_tuple"]) == 1:
                    d["free"] = True             # free text: callsigns in it are only words
                call, grid = lq8.sender_of(m["msg_tuple"])
            else:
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
