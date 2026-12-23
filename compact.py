"""COMPACT: the economical I/Q and spectrum between two RADIMCOMs, for a VFO shared with a member of the community
(spyshare.py sends, spyserver.py receives). An extension of the SpyServer protocol of the same connection.

The listener (it has the ticket of a member, so the other side is a RADIMCOM) sends the setting SET_COMPACT = the division of the
dongle rate it wants, 0 = off. A server that does not know the setting ignores it and goes on as before; a server that knows it
sends MSG_COMPACT_IQ and MSG_COMPACT_FFT instead of the usual I/Q and FFT messages. Nothing else changes (control, tickets, relay).

I/Q: the band is cut to what the channel needs, rate = dongle rate / any whole number (the SpyServer only halves), and follows
every tuning step: each message carries its own centre, so the listener shifts each block right, whatever is on the way. The
samples are rounded to a step well under the noise (STEP_NOISE: +0.04 dB of noise) and never coarser than -31 dB of the
signal in the band (STEP_RMS), then Huffman coded: noise takes ~5 bits, a strong signal as many as it needs.
The FFT lines: differences of neighbouring points, Huffman coded as one stream of the connection; nothing is lost.
"""
import struct
import zlib

import numpy as np

SET_COMPACT = 900
MSG_COMPACT_IQ, MSG_COMPACT_FFT = 150, 350
STEP_NOISE = 0.35            # step / rms of the noise (of I or Q)
STEP_RMS = 0.1               # step / rms of everything in the band: holds where a signal fills it and no noise is seen
MIN_USABLE = 6400            # Hz: USB and LSB of 3.2 kHz (FT8 and the other sound decoders), also for a narrow CW filter
USABLE = 0.8                 # part of the rate that is flat
MAX_DIV = 1 << 12
MAX_POINTS = 1 << 22         # bytes one message may unpack to
_HEAD = struct.Struct("<BxHIfd")     # byte planes, 0, division of the dongle rate, step, centre Hz
_NFFT = 256
MIN_SAMPLES = 512            # a message waits for so many (64 ms at 8 kS/s): shorter ones are mostly headers


def division(rate, d0, need, least=1):
    """The division of rate for need usable Hz: the largest m·2^k (m 8-15, so it splits into two cheap stages) that still
    holds it, a multiple of 2^d0 (the rate of the VFO of the listener) and at least `least`."""
    most = rate * USABLE / max(need, MIN_USABLE)
    unit = 1 << d0
    best = max(unit, int(most) // unit * unit) if most < 16 else unit
    k = 0
    while 8 << k <= min(most, MAX_DIV):
        best = max([best] + [m << k for m in range(8, 16) if m << k <= most and (m << k) % unit == 0])
        k += 1
    return max(best, -(-least // unit) * unit)


# ---------- I/Q ----------
class _Fir:
    """Low-pass and every d-th sample of a stream; taps per output step, the history kept from block to block."""

    def __init__(self, d, taps, cutoff, beta):
        from scipy.signal import firwin
        self.d, self.t = d, taps
        self.h = firwin(taps * d + 1, cutoff / d, window=("kaiser", beta)).astype(np.float32)
        self.hist = np.zeros(taps * d, np.complex64)

    def __call__(self, x):
        from scipy.signal import upfirdn
        buf = np.concatenate((self.hist, x))
        n = (len(buf) - self.t * self.d) // self.d
        if n <= 0:
            self.hist = buf
            return x[:0]
        self.hist = buf[n * self.d:]
        return upfirdn(self.h, buf[:(self.t + n) * self.d], 1, self.d)[self.t:self.t + n].astype(np.complex64, copy=False)


class Divider:
    """The samples of the dongle, already shifted, divided by div. The first stage may be coarse: what it lets through beside the
    channel the second one takes away at the low rate (half the work of one FIR)."""

    def __init__(self, div):
        self.div = div
        last = next((m for m in range(8, 16) if div % m == 0), div)
        self.stages = [_Fir(div // last, 8, 1.0, 9.0)] if div > last else []
        if last > 1:
            self.stages.append(_Fir(last, 20, 1.0, 6.2))      # from 0.4 to 0.6 of the rate: what folds stays outside USABLE

    def __call__(self, x):
        for f in self.stages:
            x = f(x)
        return x


def _noise(x):
    """Rms of the noise in I (= in Q), from the quiet parts of the spectrum of the block (a low guess only costs bits)."""
    n = len(x) // _NFFT * _NFFT
    if not n:
        return None
    w = np.hanning(_NFFT).astype(np.float32)
    p = (np.abs(np.fft.fft(x[:n].reshape(-1, _NFFT) * w, axis=1)) ** 2).mean(axis=0) / np.sum(w ** 2)
    edge = int(_NFFT * USABLE / 2) - 8
    return float(np.sqrt(np.percentile(np.concatenate((p[:edge], p[-edge:])), 20) / 2))


def pack_iq(x, hz, div):
    """complex64 samples (±1) around hz -> the body of MSG_COMPACT_IQ."""
    v = x.view(np.float32)
    rms, peak = float(np.sqrt(np.mean(v ** 2))), float(np.abs(v).max())
    noise = _noise(x)
    step = min(STEP_RMS * rms, STEP_NOISE * noise if noise is not None else rms)
    step = max(step, peak / 32000, 1e-9)
    q = np.rint(v * np.float32(1 / step)).astype(np.int32) + 128
    planes = 1 if q.min() >= 0 and q.max() <= 255 else 2
    raw = q.astype(np.uint8).tobytes() + ((q >> 8).astype(np.int8).tobytes() if planes == 2 else b"")
    z = zlib.compressobj(6, zlib.DEFLATED, -15, 9, zlib.Z_RLE)
    return _HEAD.pack(planes, 0, div, step, hz) + z.compress(raw) + z.flush()


class IqPacker:
    """Divides and packs the shifted samples of one listener; -> the bodies ready to go (none while it collects)."""

    def __init__(self, div):
        self.div = div
        self.divide = Divider(div)
        self.hz, self.parts = None, []

    def __call__(self, x, hz):
        out = []
        if hz != self.hz:                    # tuned: what was collected still belongs to the old centre
            out += self._flush()
            self.hz = hz
        self.parts.append(self.divide(x))
        if sum(map(len, self.parts)) >= MIN_SAMPLES:
            out += self._flush()
        return out

    def _flush(self):
        x = np.concatenate(self.parts) if self.parts else ()
        self.parts = []
        return [pack_iq(x, self.hz, self.div)] if len(x) else []


def unpack_iq(body):
    """-> (complex64 samples, centre Hz, division)."""
    planes, _, div, step, hz = _HEAD.unpack_from(body)
    raw = np.frombuffer(zlib.decompressobj(-15).decompress(bytes(body[_HEAD.size:]), MAX_POINTS), np.uint8)
    if planes not in (1, 2) or not 1 <= div <= MAX_DIV or len(raw) % (2 * planes) or not np.isfinite((step, hz)).all():
        raise RuntimeError("a broken block of I/Q")
    n = len(raw) // planes
    v = raw[:n].astype(np.float32) - 128
    if planes == 2:
        v += raw[n:].view(np.int8).astype(np.float32) * 256
    return (v * np.float32(step)).view(np.complex64), hz, div


# ---------- FFT lines ----------
class FftPacker:
    def __init__(self):
        self.z = zlib.compressobj(6, zlib.DEFLATED, -15, 8, zlib.Z_HUFFMAN_ONLY)

    def __call__(self, line):
        return self.z.compress(np.diff(line, prepend=np.uint8(0)).tobytes()) + self.z.flush(zlib.Z_SYNC_FLUSH)


class FftUnpacker:
    def __init__(self):
        self.z = zlib.decompressobj(-15)

    def __call__(self, body):
        return np.cumsum(np.frombuffer(self.z.decompress(bytes(body), MAX_POINTS), np.uint8), dtype=np.uint8)
