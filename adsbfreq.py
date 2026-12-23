"""TX offset of Mode S transponders: the carrier frequency of each decoded message, relative to the tuned 1090 MHz.

A transponder may send anywhere in 1090 ± 1 MHz (old Mode A/C ones ± 3 MHz), so every aircraft has its own steady
offset; the narrow humps beside 1090.000 on the spectrum are these carriers. Only the messages that passed the parity
check are measured, from their own complex samples:

- the DC of the receiver (the samples between the pulses) is taken away,
- the phase step between neighbouring samples where both lie inside a pulse gives the frequency (sum of
  x[n+1]·conj(x[n]), weighted by the signal itself; a transmitter that starts every pulse with a new phase does not matter,
  only one pulse at a time is used),
- the median of the last messages of an aircraft is its offset.

Cost: one short complex slice (~300 samples at 2.4 MS/s) per accepted message, ~15 messages a second: far below 0.1 % of one
core; memory a few kB per aircraft. The offset includes the error of the dongle's oscillator (1 ppm = 1.09 kHz)."""

import math
from collections import deque

import numpy as np

KEEP = 48          # messages of one aircraft in the median
MIN_PAIRS = 6      # sample pairs inside pulses needed for one estimate
MIN_COHERENCE = 0.6


class RawTail:
    """The raw samples of the end of the previous block, so a message that started there can be cut out in one piece.
    Mirrors Demod.tail (the magnitude tail of adsb.py): sample i of the demodulator's buffer = sample i of tail + block."""

    def __init__(self):
        self.prev = None
        self.raw = None

    def push(self, raw):
        """A new block arrives (before Demod.process)."""
        self.raw = raw

    def keep(self, n_tail):
        """After Demod.process: keep the last n_tail samples of tail + block as the tail of the next block."""
        k = 2 if self.raw.dtype == np.uint8 else 1
        n_raw = len(self.raw) // k
        if n_tail <= n_raw:
            self.prev = self.raw[len(self.raw) - n_tail * k:].copy()
        else:
            p = self.prev if self.prev is not None and self.prev.dtype == self.raw.dtype else self.raw[:0]
            need = (n_tail - n_raw) * k
            self.prev = np.concatenate((p[max(0, len(p) - need):], self.raw))

    def cut(self, start, n):
        """n complex samples from sample `start` of tail + block (None when not all are there)."""
        raw = self.raw
        k = 2 if raw.dtype == np.uint8 else 1
        prev = self.prev if self.prev is not None and self.prev.dtype == raw.dtype else raw[:0]
        a, b = start * k, (start + n) * k
        if a < 0 or b > len(prev) + len(raw):
            return None
        if b <= len(prev):
            x = prev[a:b]
        elif a >= len(prev):
            x = raw[a - len(prev):b - len(prev)]
        else:
            x = np.concatenate((prev[a:], raw[:b - len(prev)]))
        if k == 2:
            f = x.astype(np.float32) - 127.5
            return (f[0::2] + 1j * f[1::2]).astype(np.complex64) / np.float32(127.5)
        return x.astype(np.complex64)


def offset_hz(x, level, fs):
    """Carrier offset (Hz) of one message from its complex samples x (from the preamble on) and its pulse level
    (magnitude, as the demodulator measured it); None when the samples do not give a clear answer."""
    m = np.abs(x)
    gap = m < 0.3 * level
    if gap.sum() >= 8:
        x = x - x[gap].mean()                   # the receiver's DC (its spike sits at 1090.000)
        m = np.abs(x)
    on = m > 0.5 * level
    pair = on[:-1] & on[1:]
    if pair.sum() < MIN_PAIRS:
        return None
    z = x[1:][pair] * np.conj(x[:-1][pair])
    s = z.sum()
    if abs(s) < MIN_COHERENCE * float(np.abs(z).sum()):
        return None
    return math.atan2(s.imag, s.real) * fs / (2 * math.pi)


class Track:
    """The offsets of one aircraft: median of the last KEEP messages."""

    __slots__ = ("v",)

    def __init__(self):
        self.v = deque(maxlen=KEEP)

    def add(self, hz):
        self.v.append(hz)
        return float(np.median(self.v))
