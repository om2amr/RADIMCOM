"""QRM – local interference remover (inside and in the API still "NC", the keys nc_*): a wideband noise canceller,
VFO A − w·VFO C, the second antenna (e.g. the V/UHF yagi) as the noise reference.

The way an MFJ-1026 / Flex ESC works, but in software with two independent dongles and over the whole band (all
2.048 MS/s), so that the waterfall, the audio, MULTIWATCH and the decoders of the VFO are all clean.

  * The reference VFO (C) is borrowed (Session): its decoders off, tuned to the centre / sample rate of this VFO, gain
    REF_GAIN; its raw blocks come over its IqServer (iqshare.py) into a ring with a sample counter (RefRing). NC off
    gives it back as it was.
  * The two dongles have independent clocks. The lag between the two sample counters: a guess from the arrival times,
    then GCC-PHAT. The LO offset between the two (~1 Hz) is tracked by a second-order loop on the phase change of the
    cross-spectrum over the adapted bins (common phase + phase slope over frequency). The timing between two RTL
    dongles does not drift smoothly: it jumps by 2 samples about once a second (at ~1 ppm); a step is found in the
    chunk it happens.
  * STFT, NFFT 2048 (1 kHz bins at 2.048 MS/s), √Hann, 50 % overlap. One complex weight per bin, w = S_AC / S_CC
    (Wiener, the spectra averaged over ~0.2 s). Only the reference path is resynthesised: out = a − ISTFT(w·C), so with
    no weight the output is A unchanged.
  * A bin is adapted only when it is a line of the comb: coherent over 0.2 s and over 2 s, a steady power in A, and
    within 1.5 kHz of the grid f0 + n·Δ found over those bins every second (_grid). The ratio of the two antennas does
    not tell the comb from a station: the comb was 0–4 dB stronger on the dipole one day, 16–38 dB the next, a far
    station 17–20 dB. A steady carrier of a station (AM, a beacon, an FT8 tone for 12.6 s) is coherent and steady
    too, but it is off the grid. Weights of the bins not adapted leak slowly to 0.
  * DEEP (0 … 30 dB, 0 = off): what the subtraction leaves of the comb (the lines the reference hears too weakly, the
    humps around them that it does not hear at all) is turned down by that much within ±1 … 15 kHz (default 2) of
    the grid lines, never under the local floor: below it, noise of the floor fills in (_deep). At 30 dB a notch; a
    station in those places goes down with it, less at a smaller depth.
  * Notch only, above 30 MHz (_notch_only): when the reference has the same lines at a clear offset but no phase lock is
    to be had (a cheap dongle on VHF), the grid comes from the lines both hear and DEEP alone turns them down.
  * The output is one block late (64 ms at 2.048 MS/s): the reference block of the same time must have arrived.

Measured on the 47 kHz SMPS comb of the station (dipole + WIMO yagi, two RTL-SDR Blog V4), two recordings a day
apart: the lines the yagi hears −8 to −15 dB (the ceiling of their coherence), stations and carriers off the grid
(FT8, AM at 3855 kHz) 0.0 dB. Cost: 3 FFTs of 2048 per
1024 samples plus vector work per bin; measured in the changelog / docs. Nothing runs while NC is off.
"""
import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from scipy import fft as sfft
from scipy.ndimage import percentile_filter, uniform_filter1d

NFFT = 2048
HOP = NFFT // 2
CHUNK = 16                    # frames per update of the weights and of the loop (8 ms at 2.048 MS/s)
RING = 1 << 20                # reference samples kept (0.5 s at 2.048 MS/s, 8 MB)
ACQ_SEG = 1 << 16             # GCC-PHAT segment (32 ms at 2.048 MS/s: the LO offset of ~1 Hz turns it < 0.3 rad)
ACQ_SEARCH = 1 << 17          # ± lag searched around the guess from the arrival times of the blocks (64 ms: a
                              # keychain dongle behind an upconverter was 33 ms off the guess)
ACQ_MIN_Q = 10.0              # correlation peak over the noise of the correlation (robust sigma)
TAU_S = 0.2                   # cross / auto spectra (weights, short coherence)
TAU_LONG_S = 2.0              # long coherence, steadiness of A
FREQ_ACQ_S = 0.3              # LO offset found from the chunk-to-chunk phase before tracking
FREQ_CONS = 0.7               # a bin votes when its step stayed this consistent (noise: ~0.15 over 37 chunks)
FREQ_N = 1 << 16              # coarse offset: log spectra of 65536 (31 Hz bins), parabolic peak (a few Hz)
FREQ_SEARCH_HZ = 5000.0       # ± searched (a cheap dongle behind an upconverter, 100 MHz LO, ±50 ppm)
FREQ_MIN_Q = 10.0             # the correlation peak over its noise (whitened spectra: 16–54 measured); below it no
                              # offset is taken out
COH_MIN = 0.7                 # γ² of an adapted bin over 0.2 s (below it ≤ 5 dB to win, more to risk)
COH_LONG_MIN = 0.4            # and over 2 s (the delay steps and the loop noise lower it a little)
STAT = 4                      # statistics from every 4th frame
CV2_MAX = 0.25                # (std / mean)² of the 8 ms power of A: a steady bin
W_MAX_DB = 40.0               # |A / C| of an adapted bin, only a guard: the comb was 0–4 dB one day, 16–38 dB the
                              # next, the same as a far station (17–20 dB weaker on the V/UHF yagi): the grid decides
GRID_S = 1.0                  # the comb grid found again this often
GRID_MIN = 5                  # coherent steady lines on the grid, at least
GRID_SCORE = 0.4              # |Σ e^(j2π f/Δ)| / lines of the best spacing, at least
GRID_HZ = (10e3, 250e3)       # spacings searched
GRID_TOL_HZ = 1500.0          # a bin this close to a grid line is adapted
GRID_HOLD_S = 10.0            # a grid not found again is kept this long
DEEP_KHZ = 2.0                # DEEP: the rest of a line is pulled down to the floor this far from it (its hump),
DEEP_KHZ_MAX = 15.0           # settable 1 … 15 kHz (nc_deep_khz)
DEEP_DB = 30.0                # DEEP depth (nc_deep_db), 0 … DEEP_DB_MAX dB; 0 = off. At 30 dB the rest is noise
DEEP_DB_MAX = 30.0            # of the floor (a notch, as the old DEEP switch)
AUTO_EDGE_DB = (2.0, 3.0)     # DEEP AUTO: the width ends where the hump is under this over the floor (going down, up)
AUTO_PCT = 90                 # … the depth brings this many % of the lines down to the floor
AUTO_DB_MIN = 3.0
AUTO_GAP = 0.25               # … and at most this much of the spacing on each side: half of the band is never touched
DEEP_MARGIN = 1.4            # only where the rest stands 1.5 dB over the local floor (noise for noise is harmless)
DEEP_FLOOR_BINS = 95          # local floor: 15th percentile of A over two comb spacings (at ±15 kHz only a
DEEP_FLOOR_PCT = 15           # third of a 47 kHz spacing is outside the humps)
LEAK_TAU_S = 2.0              # weights of the bins not adapted fade out
LOOP_HZ = 1.5                 # natural frequency of the phase / delay loop
STEPS = (-4, -3, -2, -1, 1, 2, 3, 4)   # timing steps (samples) tried in every chunk
STEP_MARGIN = 1.5             # a step is taken when it sums the phasors this much better than none
LOST_S = 4.0                  # no adapted bin this long after lock: acquire again
# Notch only (above VHF_HZ): a cheap dongle wobbles by ±5 Hz several times a second at 143 MHz and nearly pure lines give
# GCC-PHAT nothing to hold, so there is no phase lock. The lines both antennas hear, on a grid, are left to DEEP.
VHF_HZ = 30e6                 # only above it: on HF the stations of an AM raster would make a common grid too
FREQ_SEARCH_PPM = 50.0        # ± searched there, when it is more than FREQ_SEARCH_HZ (35 ppm measured at 143 MHz)
NOTCH_TRIES = 4               # acquisitions failed with a clear offset before notch only
NOTCH_RETRY_S = 10.0          # the phase lock tried again this often, twice as long after each lock lost …
NOTCH_RETRY_MAX_S = 640.0     # … up to this (a false lock costs NOTCH_LOST_S without DEEP)
NOTCH_LOST_S = 1.5            # a lock with no adapted bin this long is given up there (LOST_S on HF)
NOTCH_A = 10.0                # a common line: this much over the local floor in A …
NOTCH_REF = 4.0               # … and in the reference (power)
NOTCH_MIN = 8                 # common lines on the grid, at least, and its score (0.98 / 0.86 measured)
NOTCH_SCORE = 0.6
LOG = 1e-30


def _win():
    n = np.arange(NFFT)
    return np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * n / NFFT)).astype(np.float32)   # √ periodic Hann: OLA at 50 % = 1


def _frames(x):
    """x of k·HOP + HOP samples -> (k, NFFT) frames at 50 % overlap."""
    b = x.reshape(-1, HOP)
    return np.concatenate((b[:-1], b[1:]), axis=1)


class RefRing:
    """Reference samples (complex64) with their sample counter, written by the reference thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buf = np.zeros(RING, np.complex64)
        self.end = 0                            # counter after the newest sample
        self.blocks = 0
        self.gaps = 0
        self.seq = None
        self.t = 0.0                            # monotonic time of the newest block

    def write(self, iq, seq=None):
        iq = iq - iq.mean()                     # the DC peak of the reference dongle
        n = len(iq)
        with self.lock:
            if seq is not None and self.seq is not None and seq != self.seq + 1:
                self.gaps += 1                  # a block lost on the way: the counter no longer matches
            self.seq = seq
            i = self.end % RING
            k = min(n, RING - i)
            self.buf[i:i + k] = iq[:k]
            self.buf[:n - k] = iq[k:]
            self.end += n
            self.blocks += 1
            self.t = time.monotonic()

    def read(self, start, n):
        """Samples [start, start + n) or None when not (yet / any more) in the ring."""
        with self.lock:
            if start < self.end - RING or start + n > self.end:
                return None
            i = start % RING
            k = min(n, RING - i)
            if k == n:
                return self.buf[i:i + n].copy()
            return np.concatenate((self.buf[i:], self.buf[:n - k]))

    def newest(self):
        with self.lock:
            return self.end, self.t


def _phat(x, y):
    """|GCC-PHAT| of x against the longer y: r[l] for x[i] ~ y[i + l], l = 0 … len(y) − len(x)."""
    n = 1 << int(np.ceil(np.log2(len(x) + len(y))))
    g = sfft.fft(y, n) * np.conj(sfft.fft(x, n))
    g /= np.abs(g) + LOG
    return np.abs(sfft.ifft(g, overwrite_x=True))[:len(y) - len(x) + 1]


class Canceller:
    """The DSP of one VFO: process() takes every block of this VFO, returns the block before it with the noise of the
    reference subtracted (one block late). Not thread safe; the reference arrives in RefRing from another thread."""

    def __init__(self, fs, ref, deep_db=0.0, deep_khz=DEEP_KHZ, center_hz=0.0, deep_auto=False):
        self.fs = float(fs)
        self.deep_auto = deep_auto                          # DEEP depth and width found by itself (_auto_deep)
        self.auto_seen = False                              # … once: from then on in small steps
        self.vhf = center_hz > VHF_HZ
        self.search_hz = max(FREQ_SEARCH_HZ, FREQ_SEARCH_PPM * 1e-6 * center_hz) if self.vhf else FREQ_SEARCH_HZ
        self.retry_s = NOTCH_RETRY_S
        self.retry_at = 0.0                                 # A time before which no phase lock is tried
        self.lost_s = NOTCH_LOST_S if self.vhf else LOST_S
        self.ref = ref
        self.deep_db_set = float(deep_db)                   # DEEP: turn down what the subtraction leaves of the comb
        self.deep = self.deep_db_set > 0
        self.deep_hz = float(deep_khz) * 1e3                # … this far from each line
        self.rng = np.random.default_rng()                  # DEEP: the noise put in place of the notched bins
        self._rot_n, self._rot_f, self._rot_v = 0, 0.0, None   # _ref: the phasor of the coarse offset, cached
        self.win = _win()
        kf = np.fft.fftfreq(NFFT).astype(np.float32)
        self.kw = (2 * np.pi * kf).astype(np.float32)       # rad per sample of each bin (delay -> phase)
        self.chunk_s = CHUNK * HOP / self.fs
        self.leak = np.float32(np.exp(-self.chunk_s / LEAK_TAU_S))
        wn = 2 * np.pi * LOOP_HZ * self.chunk_s
        self.g1, self.g2 = 2 * 0.707 * wn, wn * wn
        self.w2_max = 10 ** (W_MAX_DB / 10)
        self.bf = np.fft.fftfreq(NFFT, 1 / self.fs)         # Hz of each bin from the centre
        n = int(np.log(GRID_HZ[1] / GRID_HZ[0]) / 5e-4)
        self.grid_d = np.geomspace(GRID_HZ[0], GRID_HZ[1], n)   # coarse spacings 0.05 % apart (< 20° over 2 MHz)
        self.a_n = 0                                        # A counter after the newest sample
        self.prev = None                                    # the previous block (output next)
        self.tail = np.zeros(HOP, np.complex64)
        self.reset_lock("start")
        self.paused = False                                 # TX: process(adapt=False)
        self.cpu_s = 0.0
        self.late = 0

    # ---- lock ---------------------------------------------------------------------------------------------------
    def reset_lock(self, why):
        if getattr(self, "mode", "") in ("freq", "track") and self.vhf:   # a lock that did not hold: again later
            self.retry_at = self.a_n / self.fs + self.retry_s
            self.retry_s = min(2 * self.retry_s, NOTCH_RETRY_MAX_S)
        self.fails = 0                                      # acquisitions failed with a clear offset
        self.pa = np.zeros(NFFT, np.float32)                # notch only: spectra of A and of the reference (2 s)
        self.pc = np.zeros(NFFT, np.float32)
        self.pvar = np.zeros(NFFT, np.float32)
        self.pn = 0
        self.locked = False
        self.why = why
        self.lag = 0                                        # C counter = A counter + lag (+ delta)
        self.delta = 0.0
        self.drate = 0.0                                    # delay drift, samples per chunk (2nd-order loop)
        self.steps = 0                                     # timing steps taken
        self.phi = 0.0
        self.omega = 0.0                                    # rad per chunk
        self.mode = "acquire"
        self.freq_acc = 0j
        self.freq_n = 0
        self.prev_x = None
        self.sac = np.zeros(NFFT, np.complex64)
        self.saa = np.zeros(NFFT, np.float32)
        self.scc = np.zeros(NFFT, np.float32)
        self.sacl = np.zeros(NFFT, np.complex64)
        self.saal = np.zeros(NFFT, np.float32)
        self.sccl = np.zeros(NFFT, np.float32)
        self.var = np.zeros(NFFT, np.float32)
        self.w = np.zeros(NFFT, np.complex64)
        self.mask = np.zeros(NFFT, bool)
        self.g = np.zeros(NFFT, np.float32)
        self.active = np.zeros(0, np.intp)                  # bins with a weight (resynthesised)
        self.n_blocks = 0
        self.loop_idx = np.zeros(0, np.intp)                # adapted bins: the loop runs on them
        self.last_good = self.a_n / self.fs
        self.peak_bins = 0
        self.cancel_db = 0.0
        self.acq_q = 0.0
        self.acq_t = 0.0
        self.gaps = self.ref.gaps
        self.tail[:] = 0
        self.on_grid = np.zeros(NFFT, bool)
        self.comb_hz = None
        self.grid_t = -1e9                                  # A time of the last grid search
        self.grid_ok = -1e9                                 # and of the last grid found
        self.deep_idx = np.zeros(0, np.intp)                # DEEP: bins within deep_hz of the grid lines
        self.floor = np.zeros(NFFT, np.float32)             # local floor of A per bin
        self.eres = np.zeros(NFFT, np.float32)              # power left after the subtraction (2 s)
        self.deep_n = 0
        self.deep_db = 0.0
        self.f_ref = 0.0                                    # coarse frequency offset of the reference (Hz), taken out
        self.f_acc = None                                   # its spectral correlation summed over the attempts
        self.f_q = 0.0

    def _coarse(self, hist, start):
        """The coarse frequency offset of the reference: the log power spectra of A and of the reference over the
        same time (the lag does not matter here) cross-correlated over ±FREQ_SEARCH_HZ, summed over the attempts.
        A cheap dongle behind an upconverter is easily 100 Hz – kHz off; GCC-PHAT and the LO loop need ≲ 10 Hz."""
        y = self.ref.read(start, len(hist))
        if y is None:
            return
        m = FREQ_N
        win = np.hanning(m).astype(np.float32)
        def lps(x):                                         # the lines over the shape of the band (whitened)
            s = x[:len(x) // m * m].reshape(-1, m) * win
            p = np.log((np.abs(sfft.fft(s, axis=1)) ** 2).mean(axis=0) + LOG)
            q = np.clip(p - uniform_filter1d(p, 65, mode="wrap"), 0, None)
            return q - q.mean()
        r = np.real(sfft.ifft(sfft.fft(lps(y)) * np.conj(sfft.fft(lps(hist)))))
        self.f_acc = r if self.f_acc is None else self.f_acc + r
        r = self.f_acc
        lim = int(self.search_hz / (self.fs / m))
        k = np.r_[0:lim + 1, m - lim:m]
        i = int(k[np.argmax(r[k])])
        med = float(np.median(r[k]))
        self.f_q = float((r[i] - med) / (1.4826 * np.median(np.abs(r[k] - med)) + LOG))
        if self.f_q < FREQ_MIN_Q:
            self.f_ref = 0.0
            return
        y0, y1, y2 = r[(i - 1) % m], r[i], r[(i + 1) % m]
        den = y0 - 2 * y1 + y2
        d = 0.5 * (y0 - y2) / den if den < 0 else 0.0
        sh = (i if i < m // 2 else i - m) + d
        self.f_ref = float(sh * self.fs / m)                # the reference sits this much above A

    def _ref(self, start, n):
        """Reference samples [start, start + n) with the coarse offset taken out (the phase from the sample counter,
        so that every read joins the last), or None."""
        y = self.ref.read(start, n)
        if y is None or not self.f_ref:
            return y
        f = self.f_ref / self.fs
        ph0 = -2 * np.pi * ((f * start) % 1.0)
        if self._rot_n != n or self._rot_f != f:
            self._rot_v = np.exp(-2j * np.pi * f * np.arange(n)).astype(np.complex64)
            self._rot_n, self._rot_f = n, f
        return y * (self._rot_v * np.complex64(np.exp(1j * ph0)))

    def _acquire(self, hist, backlog):
        """The lag between the two sample counters: a guess from the arrival times of the newest blocks, then
        GCC-PHAT of the older A block (2 segments, magnitudes summed: the LO offset turns the phase between them)
        against the reference ± ACQ_SEARCH around the guess. The comb gives side peaks every fs / 47 kHz samples;
        a few samples off is taken up by the weights of the bins."""
        now = self.a_n / self.fs
        if now - self.acq_t < 0.25:
            return
        self.acq_t = now
        c_end, c_t = self.ref.newest()
        if not c_t:
            self.why = "waiting for the reference"
            return
        n = len(hist) // 2
        guess = int(c_end + (time.monotonic() - c_t) * self.fs - (self.a_n + backlog * n))
        x0 = self.a_n - len(hist)
        self._coarse(hist, min(x0 + guess, c_end - len(hist)))   # the time need not match: the newest there is
        if self.mode == "acquire" and now < self.retry_at and self.f_q >= FREQ_MIN_Q:   # the last lock did not hold
            self.mode, self.why = "notch", "looking for common lines"
            return
        segs = range(0, n - ACQ_SEG + 1, ACQ_SEG)
        # the window ends at the newest reference sample at most: shifted back, it searches more of the past
        lo = min(guess - ACQ_SEARCH, c_end - (x0 + segs[-1] + ACQ_SEG + 2 * ACQ_SEARCH))
        r = None
        for s in segs:
            y = self._ref(x0 + s + lo, ACQ_SEG + 2 * ACQ_SEARCH)
            if y is None:
                self.why = "reference late"
                return
            p = _phat(hist[s:s + ACQ_SEG], y)
            r = p if r is None else r + p
        i = int(np.argmax(r))
        med = float(np.median(r))
        self.acq_q = float((r[i] - med) / (1.4826 * np.median(np.abs(r - med)) + LOG))
        if self.acq_q < ACQ_MIN_Q:
            if self.mode == "notch":
                return
            self.why = f"no common signal (q {self.acq_q:.0f}, offset {self.f_ref:+.0f} Hz)"
            self.fails = self.fails + 1 if self.vhf and self.f_q >= FREQ_MIN_Q else 0
            if self.fails >= NOTCH_TRIES:                   # the same lines, but no phase to be had: DEEP alone
                self.mode, self.why = "notch", "looking for common lines"
            return
        if self.mode == "notch":                            # the phase lock after all: DEEP again from its own grid
            self.locked, self.comb_hz, self.deep_idx = False, None, np.zeros(0, np.intp)
            self.on_grid = np.zeros(NFFT, bool)
            self.grid_t = self.grid_ok = -1e9
        self.lag = lo + i                                   # C counter of A sample k = k + lag
        self.mode = "freq"
        self.why = "LO offset"
        self.freq_acc, self.freq_n, self.prev_x = 0j, 0, None
        self.gaps = self.ref.gaps
        self.last_good = now

    # ---- per block ----------------------------------------------------------------------------------------------
    def process(self, iq, adapt=True, backlog=0):
        """iq: this VFO's block (complex64, DC removed); backlog: blocks still queued behind it (lag guess).
        Returns the previous block, cleaned. adapt False (the FT-897 transmits): paused (_pause), the block as is."""
        t0 = time.perf_counter()
        n = len(iq)
        self.a_n += n
        prev, self.prev = self.prev, iq
        if prev is None or len(prev) != n or n % HOP:
            self.tail[:] = 0
            return np.zeros(n, np.complex64) if prev is None or len(prev) != n else prev
        if self.ref.gaps != self.gaps:
            if self.mode == "notch":                        # no time match needed there
                self.gaps = self.ref.gaps
            else:
                self.reset_lock("reference block lost")
        if not adapt:                                       # the FT-897 transmits (its audio is muted anyway)
            self._pause(n)
            return prev
        self.paused = False
        hist = np.concatenate((prev, iq))                   # A samples [a_n − 2n, a_n)
        if self.mode == "acquire":
            self._acquire(hist, backlog)
            if self.mode == "acquire":
                self.tail[:] = 0
                self.cpu_s += time.perf_counter() - t0
                return prev
        if self.mode == "notch":
            if self.a_n / self.fs >= max(self.retry_at, self.acq_t + NOTCH_RETRY_S):
                self.f_acc = None                           # the offset of now, not the mean since the start
                self._acquire(hist, backlog)
            if self.mode == "notch":
                out = self._notch_only(prev, hist, n)
                self.cpu_s += time.perf_counter() - t0
                return out
        o = self.a_n - 2 * n                               # output region [o, o + n), frames to o + n + HOP
        c = self._ref(o + self.lag, n + HOP)
        if c is None:
            self.late += 1
            self.tail[:] = 0
            if time.monotonic() - self.ref.t > 2:
                self.reset_lock("reference stopped")
            self.cpu_s += time.perf_counter() - t0
            return prev
        cf = sfft.fft(_frames(c) * self.win, axis=1, overwrite_x=True)
        nch = len(cf) // CHUNK
        deep = self.deep and self.mode == "track" and len(self.deep_idx) > 0
        af_all = sfft.fft(_frames(hist[:n + HOP]) * self.win, axis=1, overwrite_x=True) if deep else None
        if adapt:
            # statistics from every STAT-th frame (a quarter of the work, still ~50 frames in 0.2 s), summed per
            # chunk for the whole block at once; the rotation of C is applied per chunk afterwards
            af = af_all[::STAT] if deep else \
                sfft.fft(_frames(hist[:n + HOP])[::STAT] * self.win, axis=1, overwrite_x=True)
            cs = cf[::STAT]
            per = CHUNK // STAT
            xr = (af * cs.conj()).reshape(nch, per, NFFT).mean(axis=1)
            pa = (af.real ** 2 + af.imag ** 2).reshape(nch, per, NFFT).mean(axis=1)
            pc = (cs.real ** 2 + cs.imag ** 2).reshape(nch, per, NFFT).mean(axis=1)
        yw = None
        for j in range(nch):
            rot = self._rot()
            if adapt:
                xr[j] *= rot.conj()
                if self.mode == "freq":
                    self._freq(xr[j], pa[j], pc[j])
                else:
                    self._loop(xr[j])
            act = self.active
            if len(act):
                if yw is None:
                    yw = np.zeros_like(cf)
                yw[j * CHUNK:(j + 1) * CHUNK, act] = cf[j * CHUNK:(j + 1) * CHUNK, act] * (self.w[act] * rot[act])
        if adapt and self.mode == "track":
            self._stats(xr.mean(axis=0), pa.mean(axis=0), pc.mean(axis=0), n / self.fs)
        if deep:
            yw = self._deep(af_all, cf if yw is None else yw, yw is None, adapt, n / self.fs)
        out = self._subtract(prev, yw, n)
        m = int(round(self.delta))
        if abs(self.delta) > 4:                             # the delay drifted by whole samples: move the frames
            self.lag += m
            self.delta -= m
        if self.locked and self.a_n / self.fs - self.last_good > self.lost_s:
            self.reset_lock("lock lost")
        elif not self.locked and self.mode == "track" and self.a_n / self.fs - self.last_good > self.lost_s:
            self.reset_lock("no coherent line")
        self.cpu_s += time.perf_counter() - t0
        return out

    def _subtract(self, prev, yw, n):
        """prev minus the resynthesised frames yw (None: nothing to take)."""
        out = prev.copy()
        if yw is None:
            self.tail[:] = 0
            return out
        y = sfft.ifft(yw, axis=1, overwrite_x=True) * self.win
        ola = np.zeros(n + HOP, np.complex64)
        v = ola.reshape(-1, HOP)
        v[:-1] += y[:, :HOP]
        v[1:] += y[:, HOP:]
        ola[:HOP] += self.tail
        self.tail = ola[n:].copy()
        out -= ola[:n]
        return out

    def _notch_only(self, prev, hist, n):
        """No phase lock: the grid of the lines that A and the reference (its offset taken out) both hear, whatever
        their phase and time, and DEEP over it. Nothing is subtracted, a station on a line goes down with it."""
        if time.monotonic() - self.ref.t > 2:
            self.reset_lock("reference stopped")
            return self._subtract(prev, None, n)
        if not self.deep:
            self.locked, self.comb_hz = False, None
            self.why = "no phase lock, DEEP is off"
            return self._subtract(prev, None, n)
        dt, now = n / self.fs, self.a_n / self.fs
        fr = _frames(hist[:n + HOP])
        notch = len(self.deep_idx) > 0
        af = sfft.fft((fr if notch else fr[::STAT]) * self.win, axis=1, overwrite_x=True)
        s = af[::STAT] if notch else af
        pa = (s.real ** 2 + s.imag ** 2).mean(axis=0)
        al = max(1 - np.exp(-dt / TAU_LONG_S), 1.0 / (self.pn + 1))
        self.pa += al * (pa - self.pa)
        self.pvar += al * ((pa - self.pa) ** 2 - self.pvar)
        if self.pn % STAT == 0:                             # the reference only says where its lines are
            c = self._ref(self.ref.newest()[0] - n, n)      # any time will do: the newest there is
            if c is not None:
                r = sfft.fft(c.reshape(-1, NFFT)[::2] * self.win, axis=1, overwrite_x=True)
                pc = (r.real ** 2 + r.imag ** 2).mean(axis=0)
                self.pc += max(1 - np.exp(-STAT * dt / TAU_LONG_S), STAT / (self.pn + STAT)) * (pc - self.pc)
        self.pn += 1
        if self.pn * dt >= 0.5 and now - self.grid_t >= GRID_S:
            self.grid_t = now
            self._notch_grid(now)
        yw = None
        if notch and len(self.deep_idx):
            yw = self._deep(af, np.zeros_like(af), False, True, dt)
        return self._subtract(prev, yw, n)

    def _notch_grid(self, now):
        """The grid through the steady lines over the floor on both antennas; kept GRID_HOLD_S when not found."""
        def over(p):
            return p / (percentile_filter(p, 50, DEEP_FLOOR_BINS // 3, mode="wrap") + LOG)
        ref = over(self.pc)
        ref = np.maximum(ref, np.maximum(np.roll(ref, 1), np.roll(ref, -1)))     # half a bin off is the same line
        cand = (over(self.pa) > NOTCH_A) & (ref > NOTCH_REF) & (self.pvar < CV2_MAX * self.pa ** 2)
        fit = self._fit(self.pa, cand, NOTCH_MIN, NOTCH_SCORE)
        if fit is not None:
            self.comb_hz, self.grid_ok = fit[1], now
            self._auto_deep(fit[0], fit[1], self.pa, self.pa)
            self.deep_idx, self.floor = self._notch_bins(fit[0], self.pa)
            self.locked, self.why = True, "DEEP only (no phase lock)"
        elif now - self.grid_ok > GRID_HOLD_S:
            self.locked, self.comb_hz, self.deep_idx = False, None, np.zeros(0, np.intp)
            self.why = "looking for common lines"

    def _pause(self, n):
        """TX: nothing measured, acquired or learnt from the transmitter; the A-time timers (lock lost, grid,
        acquire) stand still and the loop runs free (LO phase, delay drift), so the lock holds over the over."""
        self.paused = True
        dt = n / self.fs
        self.last_good += dt
        self.grid_t += dt
        self.grid_ok += dt
        self.acq_t += dt
        self.tail[:] = 0
        if self.mode != "track":
            return
        nch = n // HOP // CHUNK
        self.phi = float((self.phi + self.omega * nch) % (2 * np.pi))
        self.delta += self.drate * nch
        m = int(round(self.delta))
        if abs(self.delta) > 4:
            self.lag += m
            self.delta -= m

    def _deep(self, af, yw, empty, adapt, dt):
        """DEEP: what the subtraction leaves of the comb (the line it could not take, its hump that the reference
        does not hear) is turned down by deep_db_set (amplitude a), bin by bin within deep_hz of the grid lines,
        where the rest stands DEEP_MARGIN over the floor; what that takes under the local floor is filled with noise
        of the floor. Only scaling a bin down to the floor would leave a hole: a line fills a few hundred Hz of the
        1 kHz bin, the noise beside it would go 20–30 dB under the floor. At 30 dB a notch: whatever else is in those
        bins is lost with it; less deep, a station under the line stays partly. Costs one more FFT of A per frame."""
        if empty:
            yw = np.zeros_like(yw)
        yw, self.deep_n, self.deep_db = self._notch(af, yw, adapt, dt, self.deep_idx, self.floor, self.eres,
                                                    self.deep_n)
        return yw

    def _notch(self, af, yw, adapt, dt, di, floor, eres, nn):
        """The bins di of A − yw turned down by deep_db_set, never under floor (noise of the floor fills in); eres:
        their power before (updated here). -> (yw, nn, dB taken)."""
        r = af[:, di] - yw[:, di]                           # the output of these bins without the notch
        if adapt:
            nn += 1
            al = max(1 - np.exp(-dt / TAU_LONG_S), 1.0 / nn)
            p = (r.real ** 2 + r.imag ** 2).mean(axis=0)
            eres[di] += al * (p - eres[di])
        e, fl = eres[di], floor[di]
        on = np.flatnonzero(e > DEEP_MARGIN * fl)
        a2 = 10 ** (-self.deep_db_set / 10)                 # power left of the rest
        if len(on):
            s = np.sqrt(np.maximum(fl[on] - a2 * e[on], 0) / 2).astype(np.float32)
            shape = (len(r), len(on))
            nz = (self.rng.standard_normal(shape, np.float32) + 1j * self.rng.standard_normal(shape, np.float32)) * s
            yw[:, di[on]] += np.float32(1 - np.sqrt(a2)) * r[:, on] - nz   # output bin = A − yw = a·rest + noise
        e_out = e.copy()
        e_out[on] = np.maximum(a2 * e[on], fl[on])
        return yw, nn, 10 * np.log10(float(e.sum()) / (float(e_out.sum()) + LOG) + LOG)

    def _rot(self):
        """Rotation of the reference bins for this chunk (LO phase in its middle, the fractional delay), then
        the loop's free run to the next chunk. Within a chunk the LO offset turns < 0.03 rad (−30 dB)."""
        rot = np.exp(1j * (self.phi + self.omega / 2 + self.kw * self.delta)).astype(np.complex64)
        self.phi = float((self.phi + self.omega) % (2 * np.pi))
        return rot

    def _freq(self, x, pa, pc):
        """LO offset before tracking: the phase step of the cross-spectrum from chunk to chunk, summed per bin over
        FREQ_ACQ_S; only the bins whose step stays the same (|Σ| / Σ|.| high) vote, each as a unit phasor weighted
        by that consistency. The coherence of one chunk (4 frames) let ~12 % noise bins in and their strong ones
        pulled the estimate 3–10 Hz off with a cheap reference dongle."""
        if self.prev_x is not None:
            z = x * np.conj(self.prev_x)
            if isinstance(self.freq_acc, complex):
                self.freq_acc = np.zeros(NFFT, np.complex128)
                self.freq_abs = np.zeros(NFFT)
            self.freq_acc += z
            self.freq_abs += np.abs(z)
            self.freq_n += 1
        self.prev_x = x
        if self.freq_n * self.chunk_s >= FREQ_ACQ_S:
            r = np.abs(self.freq_acc) / (self.freq_abs + LOG)
            sel = r > FREQ_CONS
            if not sel.any():
                self.reset_lock("no coherent line")
                return
            u = self.freq_acc[sel] / np.abs(self.freq_acc[sel]) * r[sel]
            # X = A·conj(Y): X turning by +ψ a chunk means Y lags: rotate Y by +ψ a chunk
            self.omega = float(np.angle(u.sum()))
            self.mode = "track"
            self.why = "tracking"
            self.last_good = self.a_n / self.fs

    def _loop(self, x):
        """Per chunk: the phase change of X (this chunk, rotated) against the averaged S_AC over the adapted bins,
        fit a + b·ω_k -> LO phase (2nd order) and delay (2nd order, plus whole-sample steps). Each bin weighted by its
        coherence only, so that no single strong line (maybe another source) pulls the loop."""
        idx = self.loop_idx
        if len(idx):
            z = x[idx] * np.conj(self.sac[idx])
            wt = self.g[idx]
            k = self.kw[idx]
            # the timing between two RTL dongles does not drift, it jumps by whole samples (2 at a time, about
            # once a second at 1 ppm): such a step is found at once over the phasors of the adapted bins
            u = wt * z / (np.abs(z) + LOG)
            s0 = best = abs(u.sum())
            step = 0
            for d in STEPS:
                s = abs((u * np.exp(-1j * k * d)).sum())
                if s > best:
                    best, step = s, d
            if step and best > STEP_MARGIN * s0:
                self.delta += step
                self.steps += 1
                z = z * np.exp(-1j * k * step)
            e = np.angle(z)
            sw = wt.sum() + LOG
            km = (wt * k).sum() / sw
            em = (wt * e).sum() / sw
            kv = (wt * (k - km) ** 2).sum()
            b = float((wt * (k - km) * (e - em)).sum() / kv) if kv > 1e-9 else 0.0
            a = float(em - b * km)
            self.phi += self.g1 * a
            self.omega += self.g2 * a
            # second order: two V4 dongles step by whole samples (rate ~0), a keychain dongle drifts smoothly
            # (0.9 ppm = 1.8 samples/s on 14 MHz); a first-order loop lagged that ramp and the far lines lost their
            # 2 s coherence one after another
            self.delta += self.g1 * b + self.drate
            self.drate += self.g2 * b

    def _stats(self, x, pa, pc, dt):
        """Per block: the averaged spectra over the whole band, the bins to adapt and their weights."""
        self.n_blocks += 1
        k1 = 1.0 / self.n_blocks                           # plain mean while fewer blocks than the time constant
        a1 = max(1 - np.exp(-dt / TAU_S), k1)
        al = max(1 - np.exp(-dt / TAU_LONG_S), k1)
        self.sac += a1 * (x - self.sac)
        self.saa += a1 * (pa - self.saa)
        self.scc += a1 * (pc - self.scc)
        self.sacl += al * (x - self.sacl)
        self.saal += al * (pa - self.saal)
        self.sccl += al * (pc - self.sccl)
        self.var += al * ((pa - self.saal) ** 2 - self.var)
        if self.n_blocks * dt < TAU_S:
            return
        g = self.g = (self.sac.real ** 2 + self.sac.imag ** 2) / (self.saa * self.scc + LOG)
        gl = (self.sacl.real ** 2 + self.sacl.imag ** 2) / (self.saal * self.sccl + LOG)
        cv2 = self.var / (self.saal ** 2 + LOG)
        w2 = (self.sac.real ** 2 + self.sac.imag ** 2) / (self.scc ** 2 + LOG)
        cand = (g > COH_MIN) & (gl > COH_LONG_MIN) & (cv2 < CV2_MAX) & (w2 < self.w2_max)
        now = self.a_n / self.fs
        if now - self.grid_t >= GRID_S:
            self.grid_t = now
            self._grid(cand, now)
        self.mask = cand & self.on_grid
        self.w *= self.leak ** (dt / self.chunk_s)
        self.w[self.mask] = self.sac[self.mask] / (self.scc[self.mask] + LOG)
        self.active = np.flatnonzero(self.mask | (self.w.real ** 2 + self.w.imag ** 2 > 1e-4))
        # the loop needs coherent bins before the grid is known; a far station is as good for it as the comb
        self.loop_idx = np.flatnonzero(self.mask if self.mask.any() else cand)
        if len(self.loop_idx):
            self.last_good = now
        nb = int(self.mask.sum())
        if nb:
            if not self.locked:
                self.locked, self.why = True, "locked"
            p_in = float(self.saa[self.mask].sum())
            p_res = float((self.saa[self.mask] * (1 - g[self.mask])).sum())   # Wiener residual
            self.cancel_db = 10 * np.log10(p_in / (p_res + LOG) + LOG)
        self.peak_bins = nb

    def _fit(self, p, cand, min_lines, min_score):
        """The grid f0 + n·Δ through the peaks of p among cand -> (distance of every bin from its grid line in Hz, Δ)
        or None."""
        i = np.flatnonzero(cand & (p >= np.roll(p, 1)) & (p >= np.roll(p, -1)))   # line peaks
        if len(i) < min_lines:
            return None
        lg = np.log(p + LOG)
        l, c, r = lg[i - 1], lg[i], lg[(i + 1) % NFFT]
        den = l - 2 * c + r
        d = np.clip(np.where(den < 0, 0.5 * (l - r) / np.where(den < 0, den, -1), 0), -0.5, 0.5)
        f = self.bf[i] + d * (self.fs / NFFT)
        s = np.abs(np.exp(2j * np.pi * np.outer(1 / self.grid_d, f)).sum(axis=1)) / len(i)
        best = float(s.max())
        if best < min_score:
            return None
        top = int(np.flatnonzero(s >= 0.85 * best)[-1])
        j = slice(max(top - 20, 0), top + 21)
        dd = float(self.grid_d[j][np.argmax(s[j])])
        f0 = float(np.angle(np.exp(2j * np.pi * f / dd).sum())) / (2 * np.pi) * dd
        # the score is flat over ±0.2 % (the lines span only ~40 spacings): f = f0 + n·Δ fitted over the
        # lines on the grid (least squares, twice) is 10× more exact
        for _ in range(2):
            u = (f - f0) / dd
            n = np.round(u)
            on = np.abs(u - n) * dd <= GRID_TOL_HZ
            if on.sum() < min_lines or np.ptp(n[on]) < 2:
                return None
            dd, f0 = (float(v) for v in np.polyfit(n[on], f[on], 1))
        # a few lines more on Δ / 3 can outscore Δ: the widest multiple that keeps 80 % of the lines
        for m in range(6, 1, -1):
            cnt = np.bincount((n[on] % m).astype(int), minlength=m)
            if cnt.max() >= 0.8 * on.sum():
                f0 += int(np.argmax(cnt)) * dd
                dd *= m
                break
        u = (self.bf - f0) / dd
        return np.abs(u - np.round(u)) * dd, dd

    def _auto_deep(self, dist, dd, p, rest):
        """DEEP AUTO, with every grid found: the lines laid over each other (dist: Hz of each bin from its line, dd the
        spacing), the rest of the comb over the local floor against the distance. The width goes as far as the
        hump of the median line stands over the floor (a station beside one line does not count), the depth just
        brings the lines down to the floor: a station stronger than the line keeps the difference."""
        if not (self.deep and self.deep_auto):
            return
        top = int(min(DEEP_KHZ_MAX, max(1.0, AUTO_GAP * dd / 1e3)))
        self.deep_hz, was = (top + 0.5) * 1e3, self.deep_hz     # the floor from the bins that stay outside
        fl = self._notch_bins(dist, p)[1]
        self.deep_hz = was
        ex = 10 * np.log10((rest + LOG) / (fl + LOG))
        now = was / 1e3
        khz = 1
        for d in range(2, top + 1):
            ring = np.abs(dist - d * 1e3) <= 500
            if not ring.any() or np.median(ex[ring]) < AUTO_EDGE_DB[0 if self.auto_seen and d <= now else 1]:
                break
            khz = d
        db = float(np.clip(np.ceil(np.percentile(ex[dist <= 500], AUTO_PCT)), AUTO_DB_MIN, DEEP_DB_MAX))
        if self.auto_seen:                                  # 1 kHz and 3 dB a second: nothing jumps
            khz = float(np.clip(khz, now - 1, now + 1))
            db = float(np.clip(db, self.deep_db_set - 3, self.deep_db_set + 3))
        self.auto_seen = True
        self.deep_hz, self.deep_db_set = khz * 1e3, db

    def _notch_bins(self, dist, p):
        """DEEP: the bins within deep_hz of the grid lines and the local floor of p (calibrated)."""
        idx = np.flatnonzero(dist <= self.deep_hz)
        fl = percentile_filter(p, DEEP_FLOOR_PCT, DEEP_FLOOR_BINS, mode="wrap")
        out = np.ones(NFFT, bool)
        out[idx] = False
        if out.sum() >= 20:     # a low percentile is under the mean floor: scaled to the plain bins
            fl *= float(np.median(p[out]) / (np.median(fl[out]) + LOG))
        return idx, fl

    def _grid(self, cand, now):
        """The comb: the spacing Δ and offset that put the most coherent steady lines on f0 + n·Δ. Only bins near
        that grid are adapted, so a steady carrier of a far station (AM, a beacon, an FT8 tone for 12.6 s) between
        the lines keeps its weight at 0. A comb with spacing Δ fits Δ / 2, Δ / 3 … as well: the largest spacing
        that scores near the best is taken. Every GRID_S, ~6000 spacings × the lines: < 1 % of a core."""
        dist = self._fit(self.saal, cand, GRID_MIN, GRID_SCORE)
        if dist is not None:
            self.on_grid = dist[0] <= GRID_TOL_HZ
            self.comb_hz, self.grid_ok = dist[1], now
            if self.deep:
                rest = np.where(cand & self.on_grid, self.saal * (1 - self.g), self.saal)   # after the subtraction
                self._auto_deep(dist[0], dist[1], self.saal, rest)
                self.deep_idx, self.floor = self._notch_bins(dist[0], self.saal)
            return
        if now - self.grid_ok > GRID_HOLD_S:
            self.on_grid = np.zeros(NFFT, bool)
            self.comb_hz = None
            self.deep_idx = np.zeros(0, np.intp)

    def state(self):
        notch = self.mode == "notch"                        # DEEP alone: no subtraction, no lag
        return {"state": "paused (TX)" if self.paused else self.why, "locked": self.locked, "bins": self.peak_bins,
                "notch": notch, "db": round(float(self.cancel_db), 1) if self.locked and not notch else None,
                "lag_ms": None if notch else round((self.lag + self.delta) / self.fs * 1e3, 3),
                "lo_hz": round(self.omega / (2 * np.pi * self.chunk_s) - self.f_ref, 2), "q": round(self.acq_q),
                "steps": self.steps, "late": self.late,
                "comb_khz": round(self.comb_hz / 1e3, 2) if self.comb_hz else None,
                "deep_db": round(float(self.deep_db), 1) if self.deep and len(self.deep_idx) else None}


# ---- the session: borrowing the reference VFO ---------------------------------------------------------------------
REF_GAIN = 29.7               # RF gain of the borrowed VFO by default (the yagi clipped at 40 on 80 m); set by hand
                              # per reference VFO (nc_ref_gain), its AGC+ / RTL AGC off while borrowed
RTL_GAINS = [0.0, 0.9, 1.4, 2.7, 3.7, 7.7, 8.7, 12.5, 14.4, 15.7, 16.6, 19.7, 20.7, 22.9, 25.4, 28.0, 29.7, 32.8, 33.8,
             36.4, 37.2, 38.6, 40.2, 42.1, 43.4, 43.9, 44.5, 48.0, 49.6]   # R820T / R828D, until the VFO tells its own
PEAK_S = 1.0                  # ADC peak of the reference: the highest of this long
AUTO_START = 40.2             # REF gain AUTO: the first gain of a reference (then the last one it found)
AUTO_HI_DB = -3.0             # AUTO: a step down when the peak is over this (dBFS) …
AUTO_LO_DB = -10.0            # … a step up when under this; at most one step a PEAK_S
RESTORE_KEYS = ("sample_rate", "center_hz", "tune_hz", "mode", "gain", "smart_agc", "rtl_agc")   # given back on off
HTTP_TIMEOUT_S = 5.0
HELD_WAIT_S = 5.0             # QRM just switched off on another VFO: it gives the reference back within this
SETTLE_S = 3.0                # … at most this long for its dongle to be tuned back
CPU_AVG_S = 5.0


def _http(port, path, body=None):
    url = f"http://127.0.0.1:{port}{path}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
        return json.loads(r.read() or b"{}")


class Session:
    """NC of this VFO (receiver): borrows the reference VFO, reads its blocks, runs the Canceller in the receive loop
    of this VFO (sdr.py calls process for every block). Off: nothing runs, process returns the block as it is."""

    def __init__(self, receiver, me, vfos, cfg, save, decoders):
        self.rx = receiver
        self.me = me or {}
        self.vfos = [v for v in vfos if me and v["name"] != me["name"] and not v.get("chain")]   # own dongle only
        self.others = [v for v in vfos if me and v["name"] != me["name"]]   # may have borrowed the same reference
        self.cfg = cfg
        self.save = save
        self.decoders = decoders                            # boolean keys of /api/set that may retune a VFO
        self.lock = threading.Lock()
        self.on = False
        self.error = ""
        self.ref = None                                     # the borrowed VFO (vfos.json entry)
        self.ring = None
        self.can = None
        self.client = None
        self.band = None                                    # (centre, rate) the reference must be on
        self.gen = 0                                        # each start / stop / retune; old threads give up
        self.gains = {}                                     # gain steps of each reference VFO (from its state)
        self.peak = 0.0                                     # ADC peak of the reference (0 … 1 of full scale), PEAK_S
        self.tx = False                                     # this VFO's FT-897 transmits (process adapt False)
        self._peak_run, self._peak_t = 0.0, 0.0
        self.cpu = 0.0
        self._cpu_t = time.monotonic()
        self._cpu_s = 0.0
        if self.cfg.get("nc_restore"):                      # this VFO ended while it held the reference: give it back
            threading.Thread(target=self._give_back, args=(dict(self.cfg["nc_restore"]),), name="nc-restore",
                             daemon=True).start()

    def refs(self):
        return [v["name"] for v in self.vfos]

    def ref_name(self):
        names = self.refs()
        name = self.cfg.get("nc_ref")
        return name if name in names else ("C" if "C" in names else names[0] if names else "")

    def held_by(self, ref):
        """(name, is its QRM on) of another VFO that holds the reference now, None when it is free. One reference serves one
        VFO: it is tuned to its band, and what it is given back to was noted by the VFO that took it first."""
        def ask(v):
            try:
                st = _http(int(v["port"]), "/api/state")
            except (OSError, ValueError):
                return None                                 # not running: it holds nothing
            return (v["name"], st.get("nc") is True) if st.get("nc_holds") == ref else None

        if not self.others:
            return None
        with ThreadPoolExecutor(len(self.others)) as ex:
            return next((h for h in ex.map(ask, self.others) if h), None)

    def _refused(self, ref):
        """Why the reference cannot be taken now, None = it can. Waits when it is just being given back."""
        end = time.monotonic() + HELD_WAIT_S
        while True:
            h = self.held_by(ref)
            if h is None:
                return None
            if h[1]:
                return f"VFO {ref} is the QRM reference of VFO {h[0]}: switch QRM off there first"
            if time.monotonic() > end:
                return f"VFO {ref} is still being given back by VFO {h[0]}: try again"
            time.sleep(0.3)

    # ---- control (HTTP thread) ------------------------------------------------------------------------------------
    def deep_khz(self):
        try:
            return min(DEEP_KHZ_MAX, max(1.0, float(self.cfg.get("nc_deep_khz", DEEP_KHZ))))
        except (TypeError, ValueError):
            return DEEP_KHZ

    def deep_db(self):
        """DEEP depth in dB (0 = off). An older config has only the switch nc_deep: on = the full depth."""
        v = self.cfg.get("nc_deep_db")
        if v is None:
            return DEEP_DB if self.cfg.get("nc_deep", True) else 0.0
        try:
            return min(DEEP_DB_MAX, max(0.0, float(v)))
        except (TypeError, ValueError):
            return DEEP_DB

    def gain_auto(self, name=None):
        """REF gain AUTO (default): QRM sets the gain of the reference from its A/D peak."""
        return (self.cfg.get("nc_ref_gain") or {}).get(name or self.ref_name(), "auto") == "auto"

    def ref_gain(self, name=None):
        """RF gain the reference VFO gets while borrowed: AUTO's last one, or by hand (kept per VFO)."""
        name = name or self.ref_name()
        if self.gain_auto(name):
            v = (self.cfg.get("nc_ref_gain_auto") or {}).get(name, AUTO_START)
        else:
            v = self.cfg["nc_ref_gain"][name]
        try:
            return float(v)
        except (TypeError, ValueError):
            return AUTO_START

    def _auto_gain(self, gen):
        """Reference thread, every PEAK_S: one gain step towards an A/D peak of AUTO_LO_DB … AUTO_HI_DB (as much
        gain as the reference takes without clipping: the interference well over its own noise)."""
        r = self.ref
        if r is None or gen != self.gen or not self.gain_auto(r["name"]) or self.peak <= 0:
            return
        p = 20 * np.log10(self.peak)
        steps = self.gains.get(r["name"], RTL_GAINS)
        g = self.ref_gain(r["name"])
        k = min(range(len(steps)), key=lambda i: abs(steps[i] - g))
        if p > AUTO_HI_DB and k > 0:
            k -= 1
        elif p < AUTO_LO_DB and k < len(steps) - 1:
            k += 1
        else:
            return
        self.cfg["nc_ref_gain_auto"] = {**(self.cfg.get("nc_ref_gain_auto") or {}), r["name"]: steps[k]}
        self._peak_t = time.monotonic()                     # the next peak from the new gain only
        self._peak_run = 0.0
        threading.Thread(target=self._set_gain, args=(int(r["port"]), steps[k]), name="nc-gain", daemon=True).start()

    def deep_auto(self):
        """DEEP AUTO (default, unless DEEP was turned off by hand): depth and width found by the canceller."""
        return self.cfg.get("nc_deep_auto", self.deep_db() > 0) is True

    def deep_now(self):
        """(depth dB, width kHz) in use: what AUTO found, or the settings."""
        can = self.can
        if can is not None and can.deep_auto and can.auto_seen:
            return round(can.deep_db_set, 1), round(can.deep_hz / 1e3, 1)
        return self.deep_db(), self.deep_khz()

    def _set_deep_auto(self, on):
        """Off keeps the depth and width AUTO has now."""
        db, khz = self.deep_now()
        self.cfg["nc_deep_db"], self.cfg["nc_deep_khz"] = (db or DEEP_DB) if on else db, khz
        self.cfg["nc_deep_auto"] = on
        self.cfg.pop("nc_deep", None)
        self.save()
        can = self.can
        if can is not None:
            if on and not can.deep:
                can.deep_db_set, can.deep, can.deep_n = self.cfg["nc_deep_db"], True, 0
            can.deep_auto, can.auto_seen, can.grid_t = on, False, -1e9

    def set(self, on=None, ref=None, deep=None, deep_khz=None, deep_db=None, ref_gain=None, deep_auto=None):
        """-> error text or None. deep: the old switch (True = full depth, False = 0 dB). A depth or width set by
        hand turns DEEP AUTO off."""
        if deep is not None and deep_db is None:
            deep_db = DEEP_DB if deep else 0.0
        if deep_auto is None and self.deep_auto() and (deep_db is not None or deep_khz is not None):
            deep_auto = False
        if deep_auto is not None and bool(deep_auto) != self.deep_auto():
            self._set_deep_auto(bool(deep_auto))
        if ref_gain is not None:
            if ref_gain != "auto":
                try:
                    ref_gain = float(ref_gain)
                    if not 0 <= ref_gain <= 60:
                        raise ValueError
                except (TypeError, ValueError):
                    return "nc_ref_gain must be \"auto\" or a number (dB)"
            name = ref if ref is not None else self.ref_name()
            self.cfg["nc_ref_gain"] = {**(self.cfg.get("nc_ref_gain") or {}), name: ref_gain}
            self.save()
            r = self.ref
            if self.on and r is not None and r["name"] == name and ref_gain != "auto":
                threading.Thread(target=self._set_gain, args=(int(r["port"]), ref_gain), name="nc-gain",
                                 daemon=True).start()
        if deep_khz is not None:
            try:
                khz = round(min(DEEP_KHZ_MAX, max(1.0, float(deep_khz))), 1)
            except (TypeError, ValueError):
                return "nc_deep_khz must be a number (1 … 15)"
            self.cfg["nc_deep_khz"] = khz
            self.save()
            can = self.can
            if can is not None:
                can.deep_hz, can.grid_t = khz * 1e3, -1e9   # the bins with the next grid search (next block)
        if deep_db is not None:
            try:
                db = round(min(DEEP_DB_MAX, max(0.0, float(deep_db))), 1)
            except (TypeError, ValueError):
                return f"nc_deep_db must be a number (0 … {DEEP_DB_MAX:.0f})"
            self.cfg["nc_deep_db"] = db
            self.cfg.pop("nc_deep", None)
            self.save()
            can = self.can
            if can is not None:
                can.deep_db_set = db
                if can.deep != (db > 0):
                    can.deep, can.deep_n = db > 0, 0        # the bins / floor come with the next grid search
                    can.deep_idx = np.zeros(0, np.intp)
                    can.grid_t = -1e9
        if ref is not None:
            if ref not in self.refs():
                return f"VFO {ref} cannot be the QRM reference"
            if ref != self.ref_name() and self.on and on is not False:
                why = self._refused(ref)
                if why:
                    return why                              # QRM goes on with the old reference
            if ref != self.ref_name() and self.on:
                self.set(False)                             # the old reference given back …
                if on is None:
                    on = True                               # … and the new one borrowed: QRM stays on
            self.cfg["nc_ref"] = ref
            self.save()
        if on is None or bool(on) == self.on:
            return None
        if on:
            name = self.ref_name()
            if not name:
                return "QRM needs a second VFO with its own dongle (vfos.json)"
            why = self._refused(name)
            if why:
                return why
            end = time.monotonic() + HELD_WAIT_S            # our own old reference first: nc_restore keeps one VFO
            while (old := (self.cfg.get("nc_restore") or {}).get("vfo")) not in (None, name):
                if time.monotonic() > end:
                    return f"VFO {old} is still being given back: try again"
                time.sleep(0.05)
            with self.lock:
                self.on, self.error, self.gen = True, "", self.gen + 1
                self.ref = next(v for v in self.vfos if v["name"] == name)
                gen = self.gen
            threading.Thread(target=self._start, args=(gen,), name="nc-start", daemon=True).start()
        else:
            with self.lock:
                self.on, self.gen = False, self.gen + 1
                client, self.client, self.can, self.ring = self.client, None, None, None
            if client is not None:
                client.cancel_async()
            restore = self.cfg.get("nc_restore")
            if restore:
                threading.Thread(target=self._give_back, args=(dict(restore),), name="nc-stop", daemon=True).start()
        return None

    def _band(self):
        return float(self.rx.cfg["center_hz"]), int(self.rx.cfg["sample_rate"])

    def _start(self, gen):
        ref = self.ref
        port = int(ref["port"])
        try:
            if not self.cfg.get("nc_restore"):
                st = _http(port, "/api/state")
                keep = {k: st[k] for k in RESTORE_KEYS if k in st}
                if st.get("gains"):
                    self.gains[ref["name"]] = [float(g) for g in st["gains"]]
                keep["decoders"] = [k for k in self.decoders if st.get(k) is True]
                keep["vfo"] = ref["name"]
                self.cfg["nc_restore"] = keep
                self.save()
                if keep["decoders"]:
                    _http(port, "/api/set", {k: False for k in keep["decoders"]})
            self._retune(gen)
        except (OSError, ValueError) as e:
            self._fail(gen, f"VFO {ref['name']} does not answer ({e.__class__.__name__})")
            return
        import iqshare
        for _ in range(20):                                 # its IqServer may take a moment
            if gen != self.gen:
                return
            try:
                client = iqshare.ChainedSdr(iqshare.iq_port(ref), ref["name"])
                break
            except RuntimeError:
                time.sleep(0.5)
        else:
            self._fail(gen, f"no samples from VFO {ref['name']}")
            return
        with self.lock:
            if gen != self.gen:
                client.close()
                return
            self.client = client
        try:
            client.read_async(lambda blk: self._ref_block(gen, blk))
        except (RuntimeError, OSError, ValueError) as e:
            self._fail(gen, str(e))
        finally:
            client.close()

    def _retune(self, gen):
        """The reference onto the band of this VFO."""
        center, rate = self._band()
        self.band = (center, rate)
        port = int(self.ref["port"])
        if self.ref["name"] not in self.gains:
            try:
                g = _http(port, "/api/state").get("gains")
                if g:
                    self.gains[self.ref["name"]] = [float(x) for x in g]
            except (OSError, ValueError):
                pass
        # the gain by hand: AGC+ / the RTL AGC of the reference would move it under the weights
        _http(port, "/api/set", {"iq_share": True, "sample_rate": rate, "center_hz": center, "tune_hz": center,
                                 "smart_agc": False, "rtl_agc": False, "gain": self.ref_gain(self.ref["name"])})

    def _set_gain(self, port, g):
        try:
            _http(port, "/api/set", {"smart_agc": False, "rtl_agc": False, "gain": g})
        except (OSError, ValueError):
            pass
        can = self.can
        if can is not None:
            can.grid_t = -1e9                               # the weights follow by themselves (0.2 s); the grid at once

    def _fail(self, gen, why):
        with self.lock:
            if gen == self.gen:
                self.error = why

    def _settled(self, port, want):
        """Waits until the VFO really is as set: /api/set answers before the dongle is tuned and its gain set (0.1 – 0.3 s),
        and a VFO that borrows it in between would note a half-restored state as the one to give back."""
        want = {k: v for k, v in want.items() if k != "gain" or not want.get("smart_agc")}   # AGC+ moves the gain
        end = time.monotonic() + SETTLE_S
        while time.monotonic() < end and not self.on:
            st = _http(port, "/api/state")
            if all(abs(st.get(k, 0) - v) < 1e-3 if type(v) in (int, float) and type(st.get(k)) in (int, float)
                   else st.get(k) == v for k, v in want.items()):
                return
            time.sleep(0.05)

    def _give_back(self, keep):
        vfo = next((v for v in self.vfos if v["name"] == keep.get("vfo")), None)
        if vfo is None:
            self.cfg.pop("nc_restore", None)
            return
        port = int(vfo["port"])
        body = {k: keep[k] for k in RESTORE_KEYS if k in keep}
        for _ in range(150):                                # it may be starting too (opening its dongle): 5 min
            if self.on and self.ref and self.ref["name"] == vfo["name"]:
                return                                      # taken again meanwhile
            try:
                _http(port, "/api/set", body)
                self._settled(port, body)
                if keep.get("decoders"):
                    on = {k: True for k in keep["decoders"]}
                    _http(port, "/api/set", on)
                    self._settled(port, on)
                break
            except (OSError, ValueError):
                time.sleep(2)
        else:
            print(f"QRM (NC): VFO {vfo['name']} not given back (no answer); tried again at the next start")
            return                                          # nc_restore kept
        with self.lock:
            if self.on and self.ref and self.ref["name"] == vfo["name"]:
                return      # QRM on again meanwhile: borrowed again, its state as it was must stay for the next off
            self.cfg.pop("nc_restore", None)
        self.save()

    def _ref_block(self, gen, blk):
        """Reference thread: one block of the borrowed VFO."""
        if gen != self.gen:
            raise RuntimeError("NC off")
        meta, raw = blk
        ring = self.ring
        if (float(meta.get("center_hz", 0)), int(meta.get("fs", 0))) != self.band or ring is None:
            if ring is not None:
                ring.seq = None                             # not on our band (yet): a gap for the counter
                ring.gaps += 1
            return
        if raw.dtype == np.uint8:
            pk = max(int(raw.max()) - 127.5, 127.5 - int(raw.min())) / 127.5   # ADC peak, for setting the gain
            iq = raw.astype(np.float32).view(np.complex64)
            iq -= np.complex64(127.5 + 127.5j)
            iq *= np.float32(1 / 127.5)
        else:
            iq = raw
            pk = float(np.max(np.abs(iq.view(np.float32)))) if len(iq) else 0.0
        now = time.monotonic()
        if self.tx:                                         # TX: the transmitter's peak sets no gain
            self._peak_run, self._peak_t = 0.0, now
        else:
            self._peak_run = max(self._peak_run, pk)
        if now - self._peak_t >= PEAK_S:
            self.peak, self._peak_run, self._peak_t = self._peak_run, 0.0, now
            self._auto_gain(gen)
        ring.write(iq, meta.get("seq"))

    # ---- receive loop of this VFO -----------------------------------------------------------------------------------
    def process(self, iq, adapt, backlog):
        if not self.on:
            if self.can is not None:
                self.can = None
            return iq
        band = self._band()
        if band != self.band and self.ref is not None and self.band is not None:
            # this VFO moved its dongle: the reference follows, everything is learnt again
            with self.lock:
                self.gen += 1
                gen = self.gen
                client, self.client, self.can, self.ring = self.client, None, None, None
            self.band = band
            if client is not None:
                client.cancel_async()
            threading.Thread(target=self._start, args=(gen,), name="nc-retune", daemon=True).start()
            return iq
        if self.ring is None and self.band is not None:
            self.ring = RefRing()
        if self.can is None or self.can.fs != band[1]:
            if self.ring is None:
                return iq
            self.can = Canceller(band[1], self.ring, self.deep_db(), self.deep_khz(), band[0],
                                 self.deep_auto())
        self.tx = not adapt                                 # TX: the reference's AUTO gain holds too
        t0 = time.perf_counter()
        out = self.can.process(iq, adapt, backlog)
        self._cpu_s += time.perf_counter() - t0
        now = time.monotonic()
        if now - self._cpu_t >= CPU_AVG_S:
            self.cpu = 100 * self._cpu_s / (now - self._cpu_t)
            self._cpu_t, self._cpu_s = now, 0.0
        return out

    def state(self):
        db, khz = self.deep_now()
        d = {"nc": self.on, "nc_ref": self.ref_name(), "nc_refs": self.refs(), "nc_deep": db > 0,
             "nc_deep_db": db, "nc_deep_khz": khz, "nc_deep_auto": self.deep_auto(), "nc_ref_gain": self.ref_gain(),
             "nc_ref_gain_auto": self.gain_auto(),
             "nc_ref_gains": self.gains.get(self.ref_name(), RTL_GAINS),
             "nc_holds": self.ref["name"] if self.on and self.ref else (self.cfg.get("nc_restore") or {}).get("vfo")}
        if self.on:
            can = self.can
            info = can.state() if can is not None else {"state": "starting"}
            if self.error:
                info["state"] = self.error
            info["cpu"] = round(self.cpu, 1)
            info["ref_peak_db"] = round(20 * np.log10(self.peak), 1) if self.peak > 0 else None
            d["nc_info"] = info
        return d
