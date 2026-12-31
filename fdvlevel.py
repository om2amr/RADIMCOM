"""The level of the voice for the FreeDV encoder, by itself (used by mictx.FdvVoice).

The leveler of FreeDV 3.0 (AgcStep.cpp of drowe67/freedv-backend, BSD): the loudness of the last 400 ms at the output
(ITU-R BS.1770, as libebur128) is led to -23 LUFS by a slow PI controller, the gain is held in the pauses. The voice is not
compressed: the encoder was trained on natural speech. The Mic gain and EQ stay as they are set for SSB.

Two things differ from the reference, as the microphone comes here with the Mic gain of SSB (often far below 0 dB): the gain
may go up to +18 dB (there +12), and a level is a pause below -46 LUFS (there -36, after its own Mic level).
"""
import collections

import numpy as np
from scipy.signal import sosfilt

TARGET_LUFS = -23.0
GAIN_MIN_DB, GAIN_MAX_DB = -12.0, 18.0
PAUSE_LUFS = -46.0
SMOOTH_S, FAST_SMOOTH_S = 4.0, 1.0
KP, INTEGRAL_S = 0.5, 4.0
FAST_ERROR_DB, FAST_AVERAGE_S, FAST_BOOST = 4.0, 2.0, 4.0
WINDOW_S = 0.4


def k_weighting(fs):
    """BS.1770: the high shelf of the head and the low cut, for any sampling rate (the formulas of libebur128)."""
    k = np.tan(np.pi * 1681.974450955533 / fs)
    q, vh = 0.7071752369554196, 10 ** (3.999843853973347 / 20)
    vb, a0 = vh ** 0.4996667741545416, 1 + k / q + k * k
    shelf = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0,
             1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    k, q = np.tan(np.pi * 38.13547087602444 / fs), 0.5003270373238773
    a0 = 1 + k / q + k * k
    return np.array([shelf, [1, -2, 1, 1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]])


class Leveler:
    """One per microphone, kept from one over to the next: only the first over begins without the right gain."""

    def __init__(self, fs, target=TARGET_LUFS, lo=GAIN_MIN_DB, hi=GAIN_MAX_DB, pause=PAUSE_LUFS):
        self.fs, self.sos = fs, k_weighting(fs)
        self.target, self.lo, self.hi, self.pause = target, lo, hi, pause
        self.gain = self.integral = self.average = 0.0     # dB, dB·s, dB
        self.applied = 0.0
        self.begin()

    def preset(self, gain_db):
        """Starts at this gain (known from before) instead of 0 dB."""
        self.gain = self.applied = float(np.clip(gain_db, self.lo, self.hi))
        self.integral, self.average = self.gain * INTEGRAL_S, 0.0

    def begin(self):
        """A new over: the loudness window is empty again, the gain stays."""
        self.zi, self.blocks, self.applied = np.zeros((2, 2)), collections.deque(), self.gain

    def process(self, x):
        """The gain on a block of the voice (±1), moved smoothly within the block."""
        g = 10 ** (np.linspace(self.applied, self.gain, len(x) + 1)[1:] / 20)
        self.applied = self.gain
        return x * g

    def measure(self, y):
        """The block as it goes to the encoder (after the limiter): the gain for the next one."""
        n = len(y)
        if not n:
            return
        z, self.zi = sosfilt(self.sos, y, zi=self.zi)
        self.blocks.append((n, float(np.dot(z, z))))
        have = sum(b[0] for b in self.blocks)
        while have - self.blocks[0][0] >= WINDOW_S * self.fs:
            have -= self.blocks.popleft()[0]
        if have < WINDOW_S * self.fs:
            return
        lufs = -0.691 + 10 * np.log10(sum(b[1] for b in self.blocks) / have + 1e-12)
        if lufs - self.gain <= self.pause:
            return
        dt, err = n / self.fs, self.target - lufs
        self.average += (err - self.average) * min(1.0, dt / FAST_AVERAGE_S)
        fast = abs(self.average) > FAST_ERROR_DB
        self.integral = float(np.clip(self.integral + err * dt * (FAST_BOOST if fast else 1.0), self.lo * INTEGRAL_S, self.hi * INTEGRAL_S))
        want = float(np.clip(KP * err + self.integral / INTEGRAL_S, self.lo, self.hi))
        self.gain += (want - self.gain) * min(1.0, dt / (FAST_SMOOTH_S if fast else SMOOTH_S))
