"""Microphone processing before the audio goes to the transmitter's data/mic input (SSB, FM), block by block with
the filter state kept between blocks, so it can run on a live microphone stream.

Prepared on the side: nothing in app.py uses this module yet.

Chain: high-pass (low_hz, rumble and hum) -> low-pass (high_hz, the SSB width; splatter) -> noise gate -> compressor
(RMS detector, ratio above a threshold, make-up gain) -> soft limiter (tanh above the knee, peaks never above `ceiling`)
-> the same low-pass again (the limiter's harmonics stay inside the channel).

The gate measures as ssbproc.SsbProc's (MIC TX's DEXP is one threshold for USB / LSB / FM): the peak of each 1 ms,
an envelope with 2 ms attack / 60 ms release, open at once over the threshold, closing with release_ms. Until 1.4beta4
it compared the block's RMS, 3-9 dB under that peak on speech and room noise: FM cut quiet syllables that SSB kept.
process(x, det): the gate may measure another signal than it lowers (FM: the voice before the pre-emphasis).

Cost: ten 2nd-order filter sections and a few vector operations per block: about 2 % of one core at 48 kHz with
10 ms blocks, about 1 % with 20 ms blocks (mostly Python overhead per block; measured 2026-12-03 with
tests/test_txdsp.py), only while transmitting.
"""
import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi


class MicChain:
    LIMIT_SHARE = 0.72      # a fully limited tone is nearly square: its fundamental after the low-pass is 4/pi higher
    GATE_STEP_S = 0.001     # the gate's detector: peak per 1 ms, as ssbproc.STEP_S
    GATE_ATT_MS, GATE_ENV_REL_MS = 2.0, 60.0    # its envelope, as ssbproc.ATT_MS / REL_MS

    def __init__(self, fs=48000, low_hz=300.0, high_hz=2700.0, gate_db=-50.0, threshold_db=-30.0, ratio=4.0,
                 makeup_db=10.0, attack_ms=5.0, release_ms=150.0, ceiling=0.9, gain_db=0.0, gate_floor=0.0):
        self.fs = fs
        self.gain = 10 ** (gain_db / 20)
        self.gate = 10 ** (gate_db / 20)
        self.gate_floor = gate_floor    # the gate's gain in a pause (0 = muted; MIC TX's DEXP depth)
        self.thr = 10 ** (threshold_db / 20)
        self.ratio = ratio
        self.makeup = 10 ** (makeup_db / 20)
        self.ceiling = ceiling
        self.final = None           # what keeps the last peaks under the ceiling (mictx.PeakLimiter); None = a hard clip
        self.att = np.exp(-1.0 / (attack_ms * 1e-3 * fs))
        self.rel = np.exp(-1.0 / (release_ms * 1e-3 * fs))
        self.hp = butter(4, low_hz, "highpass", fs=fs, output="sos")
        self.lp = butter(8, high_hz, "lowpass", fs=fs, output="sos")
        self.zi_hp = sosfilt_zi(self.hp) * 0
        self.zi_lp = sosfilt_zi(self.lp) * 0
        self.zi_lp2 = sosfilt_zi(self.lp) * 0
        self.zi_dhp = sosfilt_zi(self.hp) * 0      # the gate's detector when it measures another signal (det)
        self.zi_dlp = sosfilt_zi(self.lp) * 0
        self.n_step = max(1, int(round(fs * self.GATE_STEP_S)))
        self.d_att = np.exp(-self.GATE_STEP_S * 1000 / self.GATE_ATT_MS)
        self.d_rel = np.exp(-self.GATE_STEP_S * 1000 / self.GATE_ENV_REL_MS)
        self.g_rel = np.exp(-self.GATE_STEP_S * 1000 / release_ms)     # the gate closes with release_ms
        self.d_env = 0.0            # the gate's peak envelope
        self.env = 0.0              # RMS envelope (power)
        self.gate_gain = gate_floor  # 0..1 gate gain (starts closed: the first ms of a voice opens it)
        self.last_gr_db = 0.0       # compressor gain reduction of the last block, for a meter

    def _gate(self, d):
        """The gate's gain per sample from its detector signal d (band-limited, after the gain)."""
        e = np.abs(d)
        edges = list(range(0, len(d), self.n_step)) + [len(d)]
        g = [self.gate_gain]
        for a, b in zip(edges[:-1], edges[1:]):
            p = float(e[a:b].max())
            k = self.d_att if p > self.d_env else self.d_rel
            self.d_env = k * self.d_env + (1 - k) * p
            self.gate_gain = 1.0 if self.d_env > self.gate else max(self.gate_floor, self.gate_gain * self.g_rel)
            g.append(self.gate_gain)
        return np.interp(np.arange(len(d)), edges, g)

    def process(self, x, det=None):
        """One block of mono float audio (any length) -> processed block, same length, float32. det: the signal the
        gate measures (the same length, before this chain's gain and filters; None = x itself)."""
        x = np.asarray(x, np.float64) * self.gain
        x, self.zi_hp = sosfilt(self.hp, x, zi=self.zi_hp)
        x, self.zi_lp = sosfilt(self.lp, x, zi=self.zi_lp)
        if not len(x):
            return x.astype(np.float32)
        if det is None:
            d = x
        else:
            d = np.asarray(det, np.float64) * self.gain
            d, self.zi_dhp = sosfilt(self.hp, d, zi=self.zi_dhp)
            d, self.zi_dlp = sosfilt(self.lp, d, zi=self.zi_dlp)
        gate = self._gate(d)
        # envelope per block: one attack/release step per block on the block's mean power (cheap, blocks of ~10 ms)
        p = float(np.mean(x * x))
        n = len(x)
        a = self.att ** n if p > self.env else self.rel ** n
        self.env = a * self.env + (1 - a) * p
        rms = np.sqrt(self.env)
        # compressor gain for this block, ramped from the previous block's gain to avoid steps
        if rms > self.thr:
            gr = (self.thr / rms) ** (1 - 1 / self.ratio)
        else:
            gr = 1.0
        self.last_gr_db = 20 * np.log10(gr)
        g1 = gr * self.makeup
        g_prev = getattr(self, "_g_prev", g1)
        y = x * np.linspace(g_prev, g1, len(x), endpoint=False) * gate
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
        return (np.clip(y, -self.ceiling, self.ceiling) if self.final is None else self.final(y)).astype(np.float32)
