"""SSB speech processor of MIC TX (mictx.py): the most talk power for the radio's PEP without audible distortion.

On SSB the radio transmits the ENVELOPE of the audio's analytic signal: its peak is the PEP, its mean square the
average power. A limiter or clipper on the audio waveform (MicChain, the FM path) does not hold the envelope (its peaks
rise ~1-2 dB over the waveform's) and the radio's ALC then has to do the rest. This works on the analytic signal itself
(controlled-envelope SSB, CESSB):

  band: the real voice -> complex filter keeping only the positive voice band low..high = the analytic signal z
  gate: pauses (the envelope under GATE_DB) go down by GATE_FLOOR_DB, opens at once, closes with GATE_REL_MS
  compressor on |z|: threshold -14 - comp dB, ratio RATIO, attack ATT_MS, release REL_MS (1 ms steps); the gain puts
      speech at the reference level REF_DB of the microphone (after Mic) at the clipper's input
  envelope clipper: drive clip_db into |z| <= 1, back into the band (complex filter, removes the products outside the
      band), PASSES times; the clipped envelope adds average power, the filter keeps the spectrum clean
  envelope limiter: a gain with 2 ms look-ahead holding |z| <= 1 (what the filters raised again), no new products
  out: z × ceiling; USB as real(z), LSB turned over exactly on the analytic signal (conj(z) shifted by the radio's
      offset): the envelope is the same, unlike a turn-over of the real audio (Inverter).

Measured on a recorded voice (2026-12-06, mic -4 dB, comp 10, treble 15): talk power (average / PEP over the speech)
-9.3 dB with MicChain + PeakLimiter; here clip 3 dB -6.7 dB (+2.6 dB) at less waveform distortion (SDR 15.5 dB against
14.7), clip 5 dB -5.8 dB (SDR 12.5), clip 8 dB -5.0 dB (SDR 9.9); splatter over 3.1 kHz -52 dBc -> -76 dBc.
Cost: 4 complex 8th-order filters and ~50 small steps per 50 ms block at 16 kHz: ~2 % of one core, only while transmitting.
"""
import numpy as np
from scipy.signal import butter, sosfilt

THR_BASE_DB = -14.0     # compressor threshold at Comp 0 (Comp n: -14 - n dB)
RATIO = 6.0
ATT_MS, REL_MS = 2.0, 60.0
REF_DB = -6.0           # speech at this envelope (after Mic) reaches the clipper at 0 dB, before the drive
GATE_DB = -50.0         # under this the envelope is a pause
GATE_FLOOR_DB = -20.0   # pauses go down this much
GATE_REL_MS = 150.0
PASSES = 3
STEP_S = 0.001          # envelope detector and gain step
AHEAD_S = 0.002         # look-ahead of the envelope limiter


class BandC:
    """Complex filter keeping only the positive band low..high: shift down by its centre, low-pass, shift back.
    A real input comes out as half its analytic signal."""

    def __init__(self, fs, low, high, order=8):
        self.w = 2 * np.pi * (low + high) / 2 / fs
        self.lp = butter(order, (high - low) / 2, "lowpass", fs=fs, output="sos")
        self.zi = np.zeros((self.lp.shape[0], 2), complex)
        self.k = 0

    def process(self, z):
        rot = np.exp(-1j * self.w * np.arange(self.k, self.k + len(z)))
        self.k += len(z)
        y, self.zi = sosfilt(self.lp, z * rot, zi=self.zi)
        return y / rot


class SsbProc:
    def __init__(self, fs, low_hz=300.0, high_hz=2700.0, mic_db=0.0, comp_db=10.0, clip_db=5.0, ceiling=0.8,
                 lsb_shift_hz=None):
        self.fs, self.ceiling = fs, ceiling
        self.gain = 10 ** (mic_db / 20)
        self.thr = THR_BASE_DB - comp_db
        self.makeup = -(self.thr + (REF_DB - self.thr) / RATIO)          # REF_DB speech -> 0 dB at the clipper
        self.drive = 10 ** (clip_db / 20)
        self.n = max(1, int(fs * STEP_S))
        self.att = np.exp(-STEP_S * 1000 / ATT_MS)
        self.rel = np.exp(-STEP_S * 1000 / REL_MS)
        self.gate_rel = np.exp(-STEP_S * 1000 / GATE_REL_MS)
        self.gate_lin, self.floor = 10 ** (GATE_DB / 20), 10 ** (GATE_FLOOR_DB / 20)
        self.band = BandC(fs, low_hz, high_hz)
        self.clip_band = [BandC(fs, low_hz, high_hz) for _ in range(PASSES)]
        self.env = 0.0
        self.gate = 1.0
        self.g_prev = None
        self.lim_g = 1.0
        self.lim_rel = 1 - np.exp(-STEP_S * 1000 / 30.0)
        self.last_gr_db = 0.0
        self.lsb_w = None if lsb_shift_hz is None else 2 * np.pi * lsb_shift_hz / fs
        self.k = 0

    def _gains(self, e):
        """Per-step gain of the gate and the compressor from the envelope e (peak per step)."""
        out = []
        for p in e:
            self.env = self.att * self.env + (1 - self.att) * p if p > self.env else self.rel * self.env + (1 - self.rel) * p
            self.gate = 1.0 if self.env > self.gate_lin else max(self.floor, self.gate * self.gate_rel)
            lv = 20 * np.log10(max(self.env, 1e-9))
            gr = (self.thr - lv) * (1 - 1 / RATIO) if lv > self.thr else 0.0
            out.append(10 ** ((gr + self.makeup) / 20) * self.gate)
            self.last_gr_db = gr
        return out

    def _ramp(self, gains, length):
        """Step gains -> a per-sample gain, linear from step to step (no steps in the audio)."""
        g0 = gains[0] if self.g_prev is None else self.g_prev
        pts = [g0] + gains
        self.g_prev = gains[-1]
        edges = list(range(0, length, self.n)) + [length]
        return np.interp(np.arange(length), edges, pts[:len(edges)])

    def _limit(self, z):
        e = np.abs(z)
        edges = list(range(0, len(z), self.n)) + [len(z)]
        need = np.array([min(1.0, 1.0 / max(float(e[a:b].max()), 1e-12)) for a, b in zip(edges[:-1], edges[1:])])
        if self.lim_g >= 1.0 and need.min() >= 1.0:
            return z
        k = max(1, int(round(AHEAD_S / STEP_S)))
        ahead = [float(need[i:i + k + 1].min()) for i in range(len(need))]
        g = [self.lim_g]
        for t in ahead:
            g.append(min(t, g[-1] + (1.0 - g[-1]) * self.lim_rel))
        self.lim_g = g[-1]
        gain = np.minimum(np.interp(np.arange(len(z)), edges, g), np.repeat(need, np.diff(edges)))
        z = z * gain
        m = np.abs(z)
        return np.where(m > 1.0, z / np.maximum(m, 1e-12), z)      # what the look-ahead missed at a block's edge

    def analytic(self, x):
        """One block of the real voice (after Treble) -> the processed analytic signal, |z| <= ceiling."""
        x = np.asarray(x, np.float64) * self.gain
        if not len(x):
            return np.zeros(0, complex)
        z = 2 * self.band.process(x.astype(complex))
        e = np.abs(z)
        peaks = [float(e[i:i + self.n].max()) for i in range(0, len(e), self.n)]
        z = z * self._ramp(self._gains(peaks), len(z)) * self.drive
        for bc in self.clip_band:
            m = np.abs(z)
            z = bc.process(np.where(m > 1.0, z / np.maximum(m, 1e-12), z))
        return self._limit(z) * self.ceiling

    def out(self, z):
        """The analytic signal -> the real audio for the radio: USB as it is, LSB turned over (a -> shift - a)."""
        if self.lsb_w is None:
            return np.real(z)
        rot = np.exp(1j * self.lsb_w * np.arange(self.k, self.k + len(z)))
        self.k += len(z)
        return np.real(np.conj(z) * rot)
