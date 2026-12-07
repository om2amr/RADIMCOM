"""Microphone processing before the audio goes to the transmitter's data/mic input (SSB, FM), block by block with
the filter state kept between blocks, so it can run on a live microphone stream.

Prepared on the side: nothing in app.py uses this module yet.

Chain: high-pass (low_hz, rumble and hum) -> low-pass (high_hz, the SSB width; splatter) -> noise gate -> compressor
(RMS detector, ratio above a threshold, make-up gain) -> soft limiter (tanh above the knee, peaks never above `ceiling`)
-> the same low-pass again (the limiter's harmonics stay inside the channel).

Cost: ten 2nd-order filter sections and a few vector operations per block: about 2 % of one core at 48 kHz with
10 ms blocks, about 1 % with 20 ms blocks (mostly Python overhead per block; measured 2026-12-03 with
tests/test_txdsp.py), only while transmitting.
"""
import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi


class MicChain:
    LIMIT_SHARE = 0.72      # a fully limited tone is nearly square: its fundamental after the low-pass is 4/pi higher

    def __init__(self, fs=48000, low_hz=300.0, high_hz=2700.0, gate_db=-50.0, threshold_db=-30.0, ratio=4.0,
                 makeup_db=10.0, attack_ms=5.0, release_ms=150.0, ceiling=0.9, gain_db=0.0):
        self.fs = fs
        self.gain = 10 ** (gain_db / 20)
        self.gate = 10 ** (gate_db / 20)
        self.thr = 10 ** (threshold_db / 20)
        self.ratio = ratio
        self.makeup = 10 ** (makeup_db / 20)
        self.ceiling = ceiling
        self.att = np.exp(-1.0 / (attack_ms * 1e-3 * fs))
        self.rel = np.exp(-1.0 / (release_ms * 1e-3 * fs))
        self.hp = butter(4, low_hz, "highpass", fs=fs, output="sos")
        self.lp = butter(8, high_hz, "lowpass", fs=fs, output="sos")
        self.zi_hp = sosfilt_zi(self.hp) * 0
        self.zi_lp = sosfilt_zi(self.lp) * 0
        self.zi_lp2 = sosfilt_zi(self.lp) * 0
        self.env = 0.0              # RMS envelope (power)
        self.gate_gain = 0.0        # smoothed 0..1 gate gain
        self.last_gr_db = 0.0       # compressor gain reduction of the last block, for a meter

    def process(self, x):
        """One block of mono float audio (any length) -> processed block, same length, float32."""
        x = np.asarray(x, np.float64) * self.gain
        x, self.zi_hp = sosfilt(self.hp, x, zi=self.zi_hp)
        x, self.zi_lp = sosfilt(self.lp, x, zi=self.zi_lp)
        # envelope per block: one attack/release step per block on the block's mean power (cheap, blocks of ~10 ms)
        p = float(np.mean(x * x)) if len(x) else 0.0
        n = max(len(x), 1)
        a = self.att ** n if p > self.env else self.rel ** n
        self.env = a * self.env + (1 - a) * p
        rms = np.sqrt(self.env)
        # gate: opens fast, closes with the release time
        self.gate_gain = 1.0 if rms > self.gate else self.rel ** n * self.gate_gain
        # compressor gain for this block, ramped from the previous block's gain to avoid steps
        if rms > self.thr:
            gr = (self.thr / rms) ** (1 - 1 / self.ratio)
        else:
            gr = 1.0
        self.last_gr_db = 20 * np.log10(gr)
        g1 = gr * self.makeup * self.gate_gain
        g_prev = getattr(self, "_g_prev", g1)
        y = x * np.linspace(g_prev, g1, len(x), endpoint=False) if len(x) else x
        self._g_prev = g1
        # soft limiter: linear up to the knee, tanh above, towards LIMIT_SHARE of the ceiling: the low-pass after it
        # overshoots on limited peaks, the final clip at the ceiling catches what is left
        top = self.LIMIT_SHARE * self.ceiling
        knee = 0.7 * top
        over = np.abs(y) > knee
        if over.any():
            s = np.sign(y[over])
            y[over] = s * (knee + (top - knee) * np.tanh((np.abs(y[over]) - knee) / (top - knee)))
        y, self.zi_lp2 = sosfilt(self.lp, y, zi=self.zi_lp2)
        return np.clip(y, -self.ceiling, self.ceiling).astype(np.float32)
