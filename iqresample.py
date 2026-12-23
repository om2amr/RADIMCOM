"""Streaming rational resampler of complex I/Q, for decoders whose external program needs a fixed sample rate that a
SpyServer VFO does not have (it offers only device rate / 2^n): DAB (welle-cli, 2.048 MS/s, dab.py) and VDL2
(dumpvdl2, a multiple of 105 kS/s, vdl2.py).

A polyphase FIR (scipy upfirdn) over pieces of M input samples; the history before each piece keeps the phase and the
filter state continuous across blocks of any size. The filter is flat up to pass_hz (the band the decoder needs) and
stops where something would alias into that band: min(fs_in, fs_out) - pass_hz. The wider that gap, the fewer taps.
"""
import fractions

import numpy as np


class Resampler:
    def __init__(self, fs_in, fs_out, pass_hz):
        from scipy.signal import firwin
        f = fractions.Fraction(int(fs_out), int(fs_in)).limit_denominator(1000)
        self.L, self.M = f.numerator, f.denominator
        self.stop_hz = min(fs_in, fs_out) - pass_hz
        if self.stop_hz <= pass_hz:
            raise ValueError(f"{fs_in / 1e6:g} -> {fs_out / 1e6:g} MS/s cannot hold ±{pass_hz / 1e3:g} kHz")
        up_fs = self.L * fs_in
        n = int(3.3 * up_fs / (self.stop_hz - pass_hz)) | 1      # Hamming window: transition ~3.3 / N
        self.h = (firwin(n, (pass_hz + self.stop_hz) / 2, fs=up_fs) * self.L).astype(np.float32)
        self.H = -(-(-(-n // self.L)) // self.M) * self.M          # history: >= taps / L input samples, a multiple of M
        self.buf = np.zeros(self.H, np.complex64)

    def process(self, x):
        """complex64 in, complex64 out (fs_out / fs_in as many, the rest of a piece waits for the next block)."""
        from scipy.signal import upfirdn
        buf = np.concatenate((self.buf, x))
        n = (len(buf) - self.H) // self.M * self.M
        if n <= 0:
            self.buf = buf
            return np.zeros(0, np.complex64)
        y = upfirdn(self.h, buf[: self.H + n], self.L, self.M)
        k0 = self.H * self.L // self.M
        out = y[k0: k0 + n * self.L // self.M].astype(np.complex64)
        self.buf = buf[n:]                                          # the last H samples used + the rest
        return out
