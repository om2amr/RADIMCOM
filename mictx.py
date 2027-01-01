"""MIC TX: the operator's voice from the page's microphone, transmitted by the FT-897 through its DATA input.

The radio takes the DATA jack's audio only in DIG and PKT, so while MIC TX is armed (the MIC key, rigfollow.voice) the
radio follows the VFO as rigfollow.VOICE_MAP: USB = DIG (USER-U), LSB = DIG 2.9 kHz lower with the audio's spectrum
turned over (a -> 2900 - a, rigfollow.LSB_SHIFT_HZ, so the signal on the air is LSB at the VFO's frequency), FM = PKT (menu 073 = 1200). The
mode goes to the radio before PTT can key it (the radio ignores CAT while it transmits).

The page (static/mictx.js) captures the microphone at in_rate = the output card's rate / 3 (16 kHz for a 48 kHz card,
the browser resamples), with its echo cancelling, noise suppression and automatic gain off, and while PTT is held posts
it here as 16-bit blocks of ~50 ms (the next block only after the answer, so blocks never overtake each other).

Here, per block: FM only: pre-emphasis (optional, +6 dB/octave 300-3000 Hz, 0 dB at 1 kHz; before the limiter, so the
limiter limits the deviation) -> MicChain (txdsp.py: high-pass low_hz, low-pass high_hz, gate, compressor, soft
limiter, low-pass again); USB / LSB: Treble -> ssbproc.SsbProc (band, gate, compressor, envelope clipper clip_db and
limiter on the analytic signal: the envelope's peak = TONE_PEAK, the most talk power for the PEP; LSB turned over on
the analytic signal) -> PeakLimiter -> x3 to the card's rate -> txaudio.Stream (jitter buffer 120 ms) ->
the radio's DATA input, at the level ssb_db / fm_db (menus 037 DIG GAIN / 071 PKT 1200 set the radio's side).
The answer of each block carries a small spectrum of the processed voice (before the turn-over: as spoken, 0-3.5 kHz),
its peak and the compressor's gain reduction, for the bubble under the passband label while transmitting.

FREEDV: the voice only with the microphone's EQ, NR and Mic gain (FdvVoice) goes to the FreeDV encoder (fdvtx.py), its
signal to the card at its own level fdv_level_db. PTT released: the radio stays keyed until the end of the over is out (finish).

AUTO LEVEL (USB / LSB / FM, on by default): the voice is led to one loudness (fdvlevel.Leveler) before the compressor, so
Comp and Clip work the same whatever Mic, the microphone's level in Windows or the distance is. The gain learnt is kept
(data\\mictx_level.json). Before everything a steep low cut at low_hz (LowCut): a man's fundamental and the hum under the
voice band else drive the compressor and take the envelope's power (measured 2026-12-27 on three recordings: with both
+1.3 to +3.5 dB talk power at about the same distortion, hum under 150 Hz 20 dB lower).

Settings for the whole station in data\\mictx.json; the output card is the one of FT8 TX AUDIO (the same DATA input).
Cost: nothing while not transmitting (armed is only a flag); while transmitting the chain at 16 kHz, the ×3 filter and
a 512-point FFT per block: ~1-2 % of one core, one output stream, < 1 MB. MIC NR (micnr.py, right after the
microphone's EQ) adds ~1.6 % (DNR) / ~2 % (NR4) of one core while on (measured 2026-12-17, tests/test_micnr.py).
"""
import base64
import json
import os
import threading
import time

import numpy as np
from flask import jsonify, request
from scipy.signal import bilinear_zpk, butter, ellip, firwin, freqz_zpk, sosfilt, sosfilt_zi, zpk2sos

import fdvlevel
import miccheck
import micnr
import rigfollow
import ssbproc
import tonesq
import txauto
import txdsp

SETTINGS_FILE = "mictx.json"
# comp_db / treble_db / clip_db: USB / LSB; fm_comp_db / fm_treble_db: FM (its own: no talk power to win there, a
# steady deviation; MIC CHECK sets both sets from one test)
DEFAULTS = {"mic_db": 0.0, "comp_db": 10.0, "ssb_db": -10.0, "fm_db": -10.0, "low_hz": 300, "high_hz": 2700,
            "preemph": False, "treble_db": 10.0, "clip_db": 3.0, "fm_comp_db": 6.0, "fm_treble_db": 0.0, "eq": {},
            "dexp_db": ssbproc.GATE_DB, "dexp_depth_db": -ssbproc.GATE_FLOOR_DB,
            "nr": "", "nr_level": float(micnr.LEVEL_DEFAULT), "fdv_level_db": -25.0, "auto_level": True}
# fdv_level_db: FREEDV, its own level as ssb_db / fm_db; equal to ssb_db its PEP is that of the voice / TONE, but it is
# sent without pauses (as FT8). The default is a safe start: the user raises it until the radio's ALC begins to move (-9
# on the station's FT-897). Until 1.6beta3 it was fdv_db, against ssb_db: load() turns it into the same level
# NR: spectral noise reduction of the microphone (micnr.py): "" off, "dnr", "nr4"; nr_level 1-10 (6-30 dB)
# DEXP (downward expander, USB / LSB / FM): under dexp_db (dBFS after Mic) the voice is a pause and goes down by
# dexp_depth_db (0 = off): the room's noise between the words; MIC CHECK proposes the threshold from the room's noise
LIMITS = {"mic_db": (-20.0, 40.0), "comp_db": (0.0, 20.0), "ssb_db": (-40.0, 0.0), "fm_db": (-40.0, 0.0),
          "low_hz": (100, 500), "high_hz": (2000, 3000), "treble_db": (0.0, 15.0), "clip_db": (0.0, 12.0),
          "fm_comp_db": (0.0, 20.0), "fm_treble_db": (0.0, 15.0), "dexp_db": (-70.0, -20.0),
          "dexp_depth_db": (0.0, 40.0), "nr_level": (micnr.LEVEL_MIN, micnr.LEVEL_MAX),
          "fdv_level_db": (-40.0, 0.0)}
FDV_BUF_S = 1.5         # FREEDV: the card's buffer may hold this much (a part of the modem's signal must not be dropped)
VOICE_TAIL_MAX_S = 0.4  # USB / LSB / FM: the radio stays keyed at most this long after PTT, until the last word is out
FDV_TAIL_S = 0.1        # FREEDV: PTT after the last sample has left our buffer (the card's own buffer)
LEVEL_FILE = "mictx_level.json"     # AUTO LEVEL: {microphone: Mic + its gain, dB}, so an over after a restart starts right
LEVEL_LUFS = -20.0      # AUTO LEVEL: the voice's loudness before the compressor (speech -20 dBFS, as MIC CHECK's Mic)
LEVEL_LO_DB, LEVEL_HI_DB, LEVEL_PAUSE_LUFS = -20.0, 24.0, -50.0
FM_GATE_DB = 4.0        # DEXP in FM sees the waveform's peaks, in SSB the envelope's, which are this much higher
FM_TRIM_DB = -6.0       # ... and this much lower in FM: its limiter works on the waveform and distorts sooner than SSB's
HEADROOM = 4.0          # the page sends the microphone ×1/HEADROOM (12 dB), so no peak is cut in its 16-bit samples
# Treble: a presence peak (RBJ peaking EQ) at TREBLE_HZ, the consonants that carry the words on HF SSB; the rest of the
# voice stays (+3.5 dB at 1.5 kHz, -2.5 dB at 300-500 Hz against 1 kHz with 10 dB). Q chosen against the target curve
# (data: FT-897 TX passband measured 2026-12-11, flat ±1.5 dB for the DATA audio 100-2750 Hz).
TREBLE_HZ, TREBLE_Q = 2200.0, 0.9
TONE_HZ = 1000.0        # TONE: this steady tone goes out instead of the voice
TONE_PEAK = 0.8         # its peak = the voice's peak after the limiter (~ -2 dBFS)
# 2-TONE: two equal tones (the ARRL test pair) whose envelope peaks at TONE_PEAK, so the PEP is TONE's; the average
# power is half of it. On the air the transmitter's IMD shows as products at f1 - (f2 - f1) and f2 + (f2 - f1)
FT8_PEAK = 0.5          # the peak of the FT8 audio (ft8tx.waveform)
TWO_TONE_HZ = (700.0, 1900.0)
SUB_LEVEL = 0.25        # CTCSS / DCS under the FM voice: ~600 Hz of deviation (0.12 = 291 Hz measured on the air 2026-12-28)
# The sound card + the FT-897's DATA input (PKT) turn the deviation over: a DCS 023N sent as tonesq decodes it came
# back on the air as 023I (IQ of another VFO, phase of the code's harmonics, 2026-12-05). The code goes out inverted.
DCS_TX_INVERT = True
UP = 3                  # the page sends at the card's rate / UP
SPEC_N = 512            # FFT of the meter (31 Hz bins at 16 kHz)
SPEC_TOP_HZ = 3500      # the meter's spectrum goes up to here
STALE_S = 1.0           # a session whose radio does not transmit this long after its start is ended
KEEP_MIN_S = 1.0        # a transmission shorter than this does not replace mictx_last.wav of a longer one


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if "fdv_db" in d and "fdv_level_db" not in d:       # saved until 1.6beta3: against ssb_db
        lo, hi = LIMITS["fdv_level_db"]
        d["fdv_level_db"] = max(lo, min(hi, float(d.get("ssb_db", DEFAULTS["ssb_db"])) + float(d["fdv_db"])))
    return {k: type(v)(d.get(k, v)) for k, v in DEFAULTS.items()}


def clean(body, old):
    c = dict(old)
    for k, (lo, hi) in LIMITS.items():
        if k in body:
            v = float(body[k])
            if not lo <= v <= hi:
                raise ValueError(f"{k} is {lo} to {hi}")
            c[k] = type(DEFAULTS[k])(round(v, 1))
    if "auto_level" in body:
        c["auto_level"] = bool(body["auto_level"])
    if "preemph" in body:
        c["preemph"] = bool(body["preemph"])
    if "nr" in body:
        if body["nr"] not in micnr.ALGOS:
            raise ValueError(f"nr is one of {', '.join(a or 'off' for a in micnr.ALGOS)}")
        c["nr"] = body["nr"]
    if "eq" in body:                    # MIC CHECK: {microphone name: [dB of miccheck.EQ_F]}
        eq = body["eq"] or {}
        if not isinstance(eq, dict) or len(eq) > 20:
            raise ValueError("eq: {microphone: gains}, at most 20 microphones")
        c["eq"] = {str(k)[:120]: [round(max(-miccheck.EQ_MAX, min(miccheck.EQ_MAX, float(g))), 1) for g in v]
                   for k, v in eq.items() if isinstance(v, list) and len(v) == len(miccheck.EQ_F)}
    if c["high_hz"] - c["low_hz"] < 1500:
        raise ValueError("the voice band must be at least 1500 Hz wide")
    return c


class Inverter:
    """Turns the spectrum over: a -> shift - a for audio below shift. x·2cos(2π·shift·t) gives shift - a and shift + a;
    a steep elliptic low-pass (pass edge shift - low_hz, the unwanted sum starts at shift + low_hz) keeps the first."""

    def __init__(self, fs, shift=None, low_hz=300.0):
        shift = rigfollow.LSB_SHIFT_HZ if shift is None else shift      # read now: BW TEST may have changed it
        self.dphi = 2 * np.pi * shift / fs
        self.phi = 0.0
        self.sos = ellip(10, 0.1, 70, shift - low_hz + 20, fs=fs, output="sos")
        self.zi = sosfilt_zi(self.sos) * 0

    def process(self, x):
        ph = self.phi + self.dphi * np.arange(len(x))
        self.phi = float((self.phi + self.dphi * len(x)) % (2 * np.pi))
        y, self.zi = sosfilt(self.sos, 2 * x * np.cos(ph), zi=self.zi)
        return y


class PeakLimiter:
    """The last stage before the card: keeps the peaks under `ceiling` without the hard clip of the card. The LSB
    inverter turns the phases of the voice around and its peaks then rise ~2 dB over the limiter of MicChain (seen
    2026-12-06: +1.8 dB, cut by the card). The block is split into 1 ms pieces; each gets the gain its own and the next
    piece's peak need (a look-ahead of 1 ms), the gain ramps between pieces and comes back with `release_ms`. A signal
    under the ceiling passes untouched. Cost: ~50 small steps per 50 ms block."""
    PIECE_S = 0.001

    def __init__(self, fs, ceiling=0.9, release_ms=50.0):
        self.ceiling = ceiling
        self.n = max(1, int(fs * self.PIECE_S))
        self.rel = 1.0 - np.exp(-self.PIECE_S / (release_ms * 1e-3))   # share of the way back to 1 per piece
        self.g = 1.0

    def process(self, x):
        x = np.asarray(x, np.float64)
        if not len(x):
            return x
        edges = list(range(0, len(x), self.n)) + [len(x)]
        need = np.array([min(1.0, self.ceiling / max(float(np.max(np.abs(x[a:b]))), 1e-12))
                         for a, b in zip(edges[:-1], edges[1:])])
        if self.g >= 1.0 and need.min() >= 1.0:
            return x                    # nothing over the ceiling and no gain to bring back
        ahead = np.minimum(need, np.append(need[1:], need[-1])).tolist()
        g = [self.g]                    # the gain at each piece's start, then at the block's end (plain floats)
        for t in ahead:
            g.append(min(t, g[-1] + (1.0 - g[-1]) * self.rel))
        self.g = g[-1]
        ramp = np.interp(np.arange(len(x)), edges, g)                     # linear between the pieces' starts
        gain = np.minimum(ramp, np.repeat(need, np.diff(edges)))
        return np.clip(x * gain, -self.ceiling, self.ceiling)   # what the look-ahead missed at a block's edge


class FdvVoice:
    """FREEDV: the voice for the FreeDV encoder, only the Mic gain, the automatic level (fdvlevel.py) and a limiter (the
    vocoder wants a natural voice). Used in the place of MicChain."""
    ceiling, last_gr_db = 0.9, 0.0

    def __init__(self, fs, gain_db, level=None):
        self.gain, self.lim = 10 ** (gain_db / 20), PeakLimiter(fs, self.ceiling)
        self.level = level or fdvlevel.Leveler(fs)
        self.level.begin()

    def process(self, x, det=None):
        y = self.lim.process(self.level.process(np.asarray(x) * self.gain))
        self.level.measure(y)
        self.last_gr_db = 20 * np.log10(max(self.lim.g, 1e-3))
        return y


class FdvLevel:
    """The FREEDV level (fdv_level_db) for TUNE of the FREEDV tab: txauto.AlcTune sets it in place of DRIVE, which is added
    to it and stays. The same for every band: DRIVE has their differences. The ALC must stay at 0, as on the air."""
    short, limits, alc_ok = "FDV", LIMITS["fdv_level_db"], txauto.FDV_LIMIT
    name = staticmethod(lambda band: "the FREEDV level")

    def __init__(self, mic):
        self.mic, self.trial = mic, None

    def band(self):
        return self.mic.band_fn()

    def db(self):
        trial = self.trial
        return self.mic.cfg["fdv_level_db"] if trial is None else trial

    def set(self, band, db):
        self.mic.set_settings({"fdv_level_db": db})


class PreEmphasis:
    """+6 dB/octave between f1 and f2 (first order), 0 dB at norm_hz. FM pre-emphasis: 300-3000 Hz, 0 dB at 1 kHz."""

    def __init__(self, fs, f1=300.0, f2=3000.0, norm_hz=1000.0):
        z, p, k = bilinear_zpk([-2 * np.pi * f1], [-2 * np.pi * f2], 1.0, fs)
        k /= abs(freqz_zpk(z, p, k, worN=[norm_hz], fs=fs)[1][0])
        self.sos = zpk2sos(z, p, k)
        self.zi = sosfilt_zi(self.sos) * 0

    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return y


class LowCut:
    """The low edge of the voice band before everything else: 8th order, 100 Hz is 48 dB down at Low 200 Hz (the band
    filter of ssbproc.py takes only ~6 dB there)."""

    def __init__(self, fs, low_hz):
        self.sos = butter(8, low_hz, "highpass", fs=fs, output="sos")
        self.zi = sosfilt_zi(self.sos) * 0

    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return y


class Presence:
    """Treble: peaking EQ (RBJ Audio EQ Cookbook) of gain_db at f0 with Q; 0 dB far from f0."""

    def __init__(self, fs, gain_db, f0=TREBLE_HZ, q=TREBLE_Q):
        a = 10 ** (gain_db / 40)
        w = 2 * np.pi * f0 / fs
        al, c = np.sin(w) / (2 * q), np.cos(w)
        b = np.array([1 + al * a, -2 * c, 1 - al * a])
        d = np.array([1 + al / a, -2 * c, 1 - al / a])
        self.sos = np.concatenate((b / d[0], d / d[0]))[None, :]
        self.zi = sosfilt_zi(self.sos) * 0

    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return y


class Up:
    """×UP to the card's rate: zeros between the samples, then a low-pass above the voice removes the images. Linear
    phase (a delay of 0.9 ms): the limited envelope keeps its shape, so its peaks do not grow (a Butterworth added
    0.3 dB to SSB and 0.5 dB to FM)."""
    TAPS = 85

    def __init__(self, fs_out, top_hz):
        self.h = firwin(self.TAPS, min(top_hz + 1700.0, 0.45 * fs_out / UP), window=("kaiser", 8.0), fs=fs_out) * UP
        self.old = np.zeros(self.TAPS - 1)

    def process(self, x):
        y = np.zeros(len(x) * UP)
        y[::UP] = x
        y = np.concatenate((self.old, y))
        self.old = y[-(self.TAPS - 1):]
        return np.convolve(y, self.h, "valid").astype(np.float32)


class SubTone:
    """The VFO's CTCSS tone (TSQ-C) or DCS code (TSQ-D) under the voice while transmitting FM, as a radio sends its
    tone squelch. CTCSS: a sine at SUB_LEVEL (~0.6 kHz of deviation; wide FM repeaters expect 0.5-0.75 kHz). DCS: the
    23-bit word of tonesq.dcs_word at 134.4 bit/s, bit 0 first, N = bit 1 up (as tonesq decodes it), NRZ through a
    300 Hz low-pass. The voice's own high-pass (low_hz) keeps the sub-audio band free for it."""

    def __init__(self, fs, ctcss_hz=None, dcs_code=None, level=None, invert=DCS_TX_INVERT):
        self.fs, self.n = fs, 0
        self.level = SUB_LEVEL if level is None else level
        self.hz, self.bits = ctcss_hz, None
        if dcs_code:
            w = tonesq.dcs_word(dcs_code[:3])
            b = np.array([1.0 if w >> i & 1 else -1.0 for i in range(tonesq.DCS_BITS)])
            self.bits = (b if dcs_code[3:] != "I" else -b) * (-1.0 if invert else 1.0)
            self.sos = butter(2, 300.0, fs=fs, output="sos")
            self.zi = sosfilt_zi(self.sos) * 0
        self.label = f"DCS {dcs_code}" if dcs_code else f"CTCSS {ctcss_hz:.1f}"

    def make(self, n):
        t = self.n + np.arange(n)
        self.n += n
        if self.bits is None:
            return self.level * np.sin(2 * np.pi * self.hz / self.fs * t)
        x = self.level * self.bits[(t * tonesq.DCS_RATE / self.fs).astype(np.int64) % tonesq.DCS_BITS]
        x, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return x


def sub_tone(fs, vcfg):
    """SubTone from the VFO's settings (TSQ-C / TSQ-D keys), or None when neither is on."""
    if not vcfg:
        return None
    if vcfg.get("ctcss"):
        return SubTone(fs, ctcss_hz=float(vcfg.get("ctcss_hz", tonesq.CTCSS_DEFAULT_HZ)))
    if vcfg.get("dcs"):
        return SubTone(fs, dcs_code=str(vcfg.get("dcs_code", tonesq.DCS_DEFAULT)))
    return None


def _stream(device, gain_db):
    import txaudio
    return txaudio.Stream(device, gain_db=gain_db).start()


def _card_rate(device):
    import txaudio
    return txaudio.find(device, "output")["rate"]


def build(c, fs, mode, eq_gains=None, t0=0.0, nr=None, level=None):
    """The processing of one transmission (or of TEST, or of MIC CHECK's offline runs of its recording): settings c,
    the mode (USB / LSB / FM), the microphone's EQ gains (MIC CHECK); nr: MIC NR's reducer kept between
    transmissions (micnr.Keeper), None = a new one when NR is on. level: FREEDV's leveler, else AUTO LEVEL's."""
    if nr is None:
        nr = micnr.make(c.get("nr", ""), fs, c.get("nr_level", micnr.LEVEL_DEFAULT))
    fm, fdv = mode == "FM", mode == "FREEDV"
    comp = c["fm_comp_db"] if fm else c["comp_db"]
    treble = 0.0 if fdv else c["fm_treble_db"] if fm else c["treble_db"]
    dexp_db, depth = c.get("dexp_db", DEFAULTS["dexp_db"]), c.get("dexp_depth_db", DEFAULTS["dexp_depth_db"])
    if fm:
        dexp_db -= FM_GATE_DB
    chain = txdsp.MicChain(fs=fs, low_hz=c["low_hz"], high_hz=c["high_hz"], threshold_db=-6.0 - comp, ratio=4.0,
                           makeup_db=0.75 * comp, gain_db=c["mic_db"], gate_db=dexp_db,
                           gate_floor=10 ** (-depth / 20)) if not fdv else FdvVoice(fs, c["mic_db"], level)
    # USB / LSB: the envelope processor (ssbproc.py: most talk power for the PEP, envelope = TONE's); FM: MicChain
    # Clip 0 = the plain MicChain (+ Inverter in LSB), as before ssbproc
    if fm:
        chain.final = PeakLimiter(fs, ceiling=chain.ceiling).process      # a hard clip here would splatter
    ssb = None if fm or fdv or c["clip_db"] <= 0 else ssbproc.SsbProc(fs, c["low_hz"], c["high_hz"], mic_db=c["mic_db"],
                                                               comp_db=comp, clip_db=c["clip_db"], ceiling=TONE_PEAK,
                                                               lsb_shift_hz=rigfollow.LSB_SHIFT_HZ if mode == "LSB" else None,
                                                               gate_db=dexp_db, gate_floor_db=depth)
    auto = not fdv and c.get("auto_level")
    if auto:
        level = level or voice_level(fs)
        level.begin()
    return {"lev": level if auto else None, "trim": 10 ** (FM_TRIM_DB / 20) if fm else 1.0, "mic": 10 ** (c["mic_db"] / 20), "gate": 10 ** (dexp_db / 20),
            "cut": None if fdv else LowCut(fs, c["low_hz"]),
            "mode": mode, "t0": t0, "chain": chain, "stream": None, "ssb": ssb, "z": None,
            "pre": PreEmphasis(fs) if fm and c["preemph"] else None,
            "eq": Presence(fs, treble) if treble > 0 else None,
            "meq": miccheck.make_eq(fs, eq_gains),          # this microphone's EQ (MIC CHECK)
            "nr": nr,                                       # MIC NR, right after it
            # LSB: turned over by SsbProc.out (on the analytic signal), with Clip 0 by the Inverter
            "inv": Inverter(fs, low_hz=c["low_hz"]) if mode == "LSB" and ssb is None else None,
            "up": Up(fs * UP, max(c["high_hz"], 3000.0)), "hist": np.zeros(SPEC_N),
            "lim": PeakLimiter(fs, ceiling=chain.ceiling)}


def voice_level(fs):
    """AUTO LEVEL of USB / LSB / FM."""
    return fdvlevel.Leveler(fs, LEVEL_LUFS, LEVEL_LO_DB, LEVEL_HI_DB, LEVEL_PAUSE_LUFS)


def settle(x, fs, c, eq_gains, mode="USB"):
    """AUTO LEVEL for a recording known in advance (DVK, MIC CHECK): the leveler at the gain it comes to in x. Cost: a
    few ms per 10 s (the filters over the whole of it, without NR)."""
    s = build(dict(c, nr="", auto_level=False), fs, mode, eq_gains)
    y = np.asarray(x, np.float64)
    for f in (s["cut"], s["meq"], s["eq"]):
        y = f.process(y) if f is not None else y
    y, lev, n = y * s["mic"], voice_level(fs), int(fs * 0.05)
    for _ in range(2 if len(y) > 10 * fs else 4):
        lev.begin()
        for i in range(0, len(y), n):
            lev.measure(lev.process(y[i:i + n]))
    return lev


def voice(s, x_in):
    """The microphone (±1 = the browser's full scale) through the chain s of build(): the processed voice (SSB: its
    real part; the analytic signal stays in s["z"])."""
    x = x_in
    if s.get("cut") is not None:        # the hum and the voice's fundamental under the band
        x = s["cut"].process(x)
    if s.get("meq") is not None:        # the microphone made neutral first (MIC CHECK), then the HF presence
        x = s["meq"].process(x)
    if s.get("nr") is not None:         # MIC NR: the room's noise out before anything lifts it
        x = np.asarray(s["nr"].process(x), np.float64)
    if s["eq"] is not None:
        x = s["eq"].process(x)
    lev = s.get("lev")
    if lev is not None and len(x):      # AUTO LEVEL; DEXP's threshold moves with it (it stays "dBFS after Mic")
        x = lev.process(x)
        lev.measure(x * s["mic"])
        x = x * s["trim"]
        gate = s["gate"] * 10 ** (lev.applied / 20) * s["trim"]
        s["chain"].gate = gate
        if s.get("ssb") is not None:
            s["ssb"].gate_lin = gate
    det = None
    if s["pre"] is not None:            # FM: DEXP measures the voice before the pre-emphasis, as SSB's does
        det = x
        x = s["pre"].process(x)
    if s.get("ssb") is not None:        # SSB: the analytic signal is kept for the output (s["z"]), its real part metered
        s["z"] = s["ssb"].analytic(x)
        return np.real(s["z"])
    return s["chain"].process(x, det).astype(np.float64)


class MicTx:
    """follow: rigfollow.RigFollow of this VFO; device_fn() -> the output card's name; on_change() after arming."""

    def __init__(self, path, follow, device_fn, on_change=None, stream_factory=_stream, card_rate=_card_rate,
                 clock=time.monotonic, vfo_cfg=None):
        self.path, self.follow, self.device_fn, self.on_change = path, follow, device_fn, on_change
        self.vfo_cfg = vfo_cfg or (lambda: {})   # the VFO's settings: TSQ-C / TSQ-D are sent in FM (SubTone)
        self.stream_factory, self.card_rate, self.clock = stream_factory, card_rate, clock
        self.cfg = load(path)
        self.lock = threading.RLock()
        self.session = None             # {mode, t0, chain, stream, up, hist, ...} while the voice goes out
        self.test = None                # the same without the card: TEST in SETTINGS (setting the level without TX)
        self.stream = None              # the card's stream, open while armed
        self.ended = False              # the radio stopped transmitting while PTT is held: no new session until released
        self.rate_in = None             # the page's capture rate (set when armed)
        self.error = ""
        self.last = {}                  # summary of the last transmission (_keep_last)
        self.levels = {}                # FREEDV: microphone -> fdvlevel.Leveler, kept from one over to the next
        self.tone = False               # TONE: a steady TONE_HZ instead of the voice, for setting the levels
        self._tone_phi = 0.0
        self.two_tone = False           # 2-TONE (with tone): TWO_TONE_HZ instead of TONE_HZ, the same PEP
        self._two_phi = [0.0, 0.0]
        self.tuning = False             # TUNE: keyed by the page without the microphone (USB / LSB a tone, FM a carrier)
        self._tune_armed = False        # TUNE armed MIC itself: disarmed again when TUNE ends
        self._tune_thread = None
        self._tune_fdv = False          # TUNE of the FREEDV tab: finds the FREEDV level, not DRIVE
        self.fdv_lev = FdvLevel(self)
        self._tune_steady = False
        self._tune_src = None           # BW TEST (bwtest.py): src(n) -> n samples sent in place of TUNE's tone
        self.mic_name = ""              # the page's microphone (its name in the browser): picks its EQ (MIC CHECK)
        self.dvk_mic_db = None          # DVK sending: the gain of its recording in place of Mic (dvk.py)
        self.dvk_level = None           # ... and AUTO LEVEL of that recording
        self.dvk_nr = micnr.Keeper()    # ... and its own noise estimate: the room of the recording, not this one
        self.drive_fn = lambda: 0.0     # DRIVE of the band (txdrive.py, set by app.py)
        self.auto = None                # txauto.AlcTune: TUNE finds DRIVE of the band (set by app.py)
        self.guard = txauto.AlcGuard()  # less level while the radio's ALC is over the limit of the mode
        self.band_fn = lambda: ""       # the band on the air (txdrive.py, set by app.py)
        self.fm_volume = None           # outvol.FmVolume (set by app.py): the card's Windows volume for FM
        self._vol_thread = None         # ... follows the mode while MIC is armed (_vol_watch)
        if hasattr(follow, "alc_users"):
            follow.alc_users.append(self.alc_reading)
        self.ft8_db = lambda: 0.0       # the level of FT8 without DRIVE (set by app.py): TUNE sends the same peak
        self.vlevels = {}               # AUTO LEVEL per microphone name, for SSB and FM
        self.level_path = os.path.join(os.path.dirname(path), LEVEL_FILE)
        self.level_saved = self._level_load()
        self.check = miccheck.Check()   # MIC CHECK: fed with the raw microphone of TEST while it runs
        self.check.cfg_fn = lambda: self.cfg   # its offline runs start from these settings
        self.nr_keep = micnr.Keeper()   # MIC NR: its noise estimate kept from one transmission to the next
        self.fdv = None                 # FREEDV: fdvtx.FdvTx (set by app.py)
        self.tail = False               # FREEDV: PTT released, the end of the over still goes out (finish)
        follow.on_release = self.finish

    @property
    def armed(self):
        return self.follow.voice

    # ---------- arming (the MIC key) ----------
    def capture_rate(self):
        """The page's capture rate: the output card's rate / UP (asked again only when the card changes)."""
        dev = self.device_fn()
        if not dev:
            raise ValueError("no sound card for the DATA input (SETTINGS › FT-897 › TX LEVEL › Output)")
        if getattr(self, "_rate_dev", None) != dev:
            rate = self.card_rate(dev)
            if rate % UP:
                raise ValueError(f"the card's rate {rate} Hz cannot be divided by {UP}")
            self._rate_dev, self.rate_in = dev, rate // UP
        return self.rate_in

    def set_mic(self, name):
        """The page's microphone (its name in the browser): the next transmission / TEST uses its EQ."""
        with self.lock:
            name = str(name or "")[:120]
            if name != self.mic_name:
                self.mic_name = name
                self.stop()
                self.test = None

    def set_test(self, on):
        """TEST: the microphone is processed and measured, nothing goes to the card (no TX)."""
        with self.lock:
            self.test = None
            if on:
                self.capture_rate()

    def arm(self, on):
        """MIC on: the card's stream opens now and plays silence between transmissions (opening it at the moment of
        PTT gave a burst of noise on the air); MIC off: it is closed."""
        with self.lock:
            self.error = ""
            if on and getattr(self.follow, "cw_tx", False):
                raise ValueError("CW TX is on (DECODERS › CW)")
            if on:
                self.capture_rate()
                try:
                    self._open_stream()
                except Exception as e:  # noqa: BLE001  the card is missing or busy
                    raise ValueError(f"sound card: {e}") from e
            else:
                self.finish()               # FREEDV on the air: the end of the over first
                t0 = time.monotonic()
                while self.tail and self.follow.transmitting() and time.monotonic() - t0 < 3.0:
                    time.sleep(0.02)
                self.stop()
                self.tone = False
                self.tuning = self._tune_armed = False     # MIC off ends TUNE too
                self._close_stream()
            self.follow.voice = bool(on)
            self._fm_volume(self._fm_ready())
            if on and self.fm_volume is not None and (self._vol_thread is None or not self._vol_thread.is_alive()):
                self._vol_thread = threading.Thread(target=self._vol_watch, name="mictx-volume", daemon=True)
                self._vol_thread.start()
        if self.on_change:
            self.on_change()

    # ---------- the voice ----------
    def _build(self, mode):
        """The processing of one transmission (or of TEST) for the VFO's mode."""
        dvk = self.dvk_mic_db is not None or self.dvk_level is not None
        nr = (self.dvk_nr if dvk else self.nr_keep).get(self.cfg["nr"], self.rate_in, self.cfg["nr_level"])
        cfg = self.cfg
        if self.dvk_mic_db is not None and mode != "FREEDV":     # FREEDV levels the voice itself
            cfg = dict(cfg, mic_db=self.dvk_mic_db)
        return build(cfg, self.rate_in, mode, (self.cfg.get("eq") or {}).get(self.mic_name), self.clock(), nr,
                     self._level() if mode == "FREEDV" else self.dvk_level or self._voice_level())

    def _level_load(self):
        try:
            with open(self.level_path, encoding="utf-8") as fh:
                return {str(k): float(v) for k, v in json.load(fh).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _voice_level(self):
        """AUTO LEVEL of this microphone, kept between the overs: Mic + its gain is what was learnt, so a change of Mic
        changes nothing in the loudness."""
        if not self.cfg.get("auto_level"):
            return None
        v, mic_db = self.vlevels.get(self.mic_name), self.cfg["mic_db"]
        if v is None or v.fs != self.rate_in:
            v = self.vlevels[self.mic_name] = voice_level(self.rate_in)
            v.mic_db = mic_db
            if self.mic_name in self.level_saved:
                v.preset(self.level_saved[self.mic_name] - mic_db)
        elif v.mic_db != mic_db:
            v.preset(v.gain + v.mic_db - mic_db)
            v.mic_db = mic_db
        return v

    def _level_save(self, s):
        """After an over of the live microphone: what AUTO LEVEL learnt, when it moved."""
        v = s.get("lev")
        if v is None or v is not self.vlevels.get(self.mic_name) or not self.mic_name:
            return
        total = round(v.gain + v.mic_db, 1)
        if abs(total - self.level_saved.get(self.mic_name, 99.0)) < 0.5:
            return
        self.level_saved[self.mic_name] = total
        try:
            tmp = self.level_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.level_saved, fh, indent=1)
            os.replace(tmp, self.level_path)
        except OSError as e:
            print(f"MIC TX: {LEVEL_FILE} not saved: {e}")

    def _level(self):
        v = self.levels.get(self.mic_name)
        if v is None or v.fs != self.rate_in:
            v = self.levels[self.mic_name] = fdvlevel.Leveler(self.rate_in)
        return v

    def _level_db(self, mode):
        """The level of an over in this mode to the card, with the DRIVE of the band (not FM: the deviation)."""
        db = self.cfg[{"FM": "fm_db", "FREEDV": "fdv_level_db"}.get(mode, "ssb_db")]
        return db if mode == "FM" else db + self.drive_fn()

    def _over_db(self, s):
        """The level of the over s, less the cut because of the ALC. FM: 0, its level is only the voice's (audio()):
        the CTCSS / DCS tone keeps its deviation whatever the FM slider is."""
        if s["mode"] == "FM":
            return 0.0
        db = self._level_db(s["mode"])
        return self.guard.level(db) if s.get("guard") else db

    def alc_reading(self, alc):
        """From the CAT loop (rigfollow.step), without the lock here: it holds the radio's. None: is an over on the air
        that watches the ALC? Else its ALC: over the limit the level goes down (txauto.AlcGuard)."""
        s = self.session
        if s is None or not s.get("guard"):
            return False
        if alc is not None and self.guard.reading(alc):
            s["stream"].gain = np.float32(10 ** (self._over_db(s) / 20))
            self.follow.cat.note(f"{s['mode']}: ALC {alc}, the level goes down, {self.guard.cut():g} dB under the set one")
        return True

    def _start(self, mode):
        s = self._build(mode)
        s["guard"] = mode != "FM" and not self.tone      # FM: the level is the deviation; TONE: set by hand with it
        if s["guard"]:
            fdv = mode == "FREEDV" and self.fdv is not None
            self.guard.begin((self.fdv.version(self.follow.get_vfo()[0]) if fdv else "SSB", self.band_fn()),
                             txauto.FDV_LIMIT if fdv else self.follow.cfg["alc_max"])
        self._open_stream()             # armed before a restart of the card (e.g. closed after an error) or a new card
        self._fm_volume(mode == "FM")
        self.stream.gain = np.float32(10 ** (self._over_db(s) / 20))
        self.stream.splice()            # new settings while the voice goes out: its filters start again
        s["stream"], s["u0"] = self.stream, getattr(self.stream, "underruns", 0)
        s["sub"] = sub_tone(self.rate_in, self.vfo_cfg()) if mode == "FM" else None
        if mode == "FREEDV" and not self.tone:
            if self.fdv is None:
                raise ValueError("no FreeDV encoder")
            stream, up = self.stream, Up(self.rate_in * UP, 3000.0)
            s["max0"], stream.max = getattr(stream, "max", None), int(FDV_BUF_S * self.rate_in * UP)
            # V1 has short peaks 4 dB over its level: cut at the peak of TONE (as the transmitter's own limit)
            s["enc"] = self.fdv.begin(self.follow.get_vfo()[0], self.rate_in,
                                      lambda y: stream.write(up.process(np.clip(y, -TONE_PEAK, TONE_PEAK))))
        self.session = s

    def _fm_volume(self, up):
        """The card's volume up for FM / back to where it was. Not possible: the over goes out as it is."""
        if self.fm_volume is None:
            return
        try:
            if up:
                self.fm_volume.up(self._stream_dev)
            else:
                self.fm_volume.back()
        except (LookupError, OSError, ValueError) as e:
            self.follow.cat.note(f"FM: the volume of the sound card was not {'raised' if up else 'returned'}: {e}", False)

    def _fm_ready(self):
        """MIC is armed and the VFO is in FM: the volume is up already before PTT. Raised only with the first block of
        an over, a repeater with CTCSS did not open (2026-12-28: 0 of 2; up before PTT: 8 of 8)."""
        try:
            return bool(self.armed and self.follow.get_vfo()[1] == "FM")
        except Exception:  # noqa: BLE001  the mode is not known: the volume of the other modes
            return False

    def _vol_watch(self):
        """While MIC is armed: the volume follows the mode of the VFO (a look every 0.3 s, nothing while MIC is off)."""
        while self.armed:
            time.sleep(0.3)
            with self.lock:
                if self.session is None and not self.tail and not self.follow.transmitting():
                    self._fm_volume(self._fm_ready())

    def _drop_encoder(self, s):
        """The FreeDV encoder of a session ended (at the end of the over, or without it when TX was cut)."""
        if s.get("enc") is not None:
            s["enc"].abort()
            s["enc"] = None
            if s.get("max0"):
                s["stream"].max = s["max0"]
            self.fdv.end()

    def finish(self):
        """PTT was released. USB / LSB / FM: the last 0.1-0.2 s of the voice still wait for the card, they go out first.
        FREEDV: the encoder sends its rest and the "end of over" mark. Only then the radio is unkeyed (_tail). True = that is going on: PTT must not be switched off now. Called without any lock
        of the radio; when the lock here is not free soon, PTT goes off at once."""
        if self.tail:
            return True
        if not self.lock.acquire(timeout=0.5):
            return False
        try:
            s = self.session
            if s is None or not self.follow.transmitting():
                return False
            if s.get("enc") is None:
                if self.dvk_mic_db is not None or self.dvk_level is not None or s["stream"].buffered_s() <= 0.01:
                    return False        # DVK stopped by hand ends at once
            else:
                s["enc"].finish()
            self.session = None
            self.tail = True
            threading.Thread(target=self._tail, args=(s,), name="mictx-tail", daemon=True).start()
            return True
        finally:
            self.lock.release()

    def _tail(self, s):
        """Keeps the radio keyed until the end of the over has left the card, at most fdvtx.TAIL_MAX_S (FREEDV) /
        VOICE_TAIL_MAX_S."""
        import fdvtx
        f, enc, t0, keep = self.follow, s.get("enc"), time.monotonic(), 0.0
        longest = VOICE_TAIL_MAX_S if enc is None else fdvtx.TAIL_MAX_S
        try:
            while f.transmitting() and time.monotonic() - t0 < longest:
                if (enc is None or enc.done.is_set()) and s["stream"].buffered_s() <= 0.01:
                    time.sleep(FDV_TAIL_S)
                    break
                if enc is not None and time.monotonic() - keep > 0.3:       # the page has let go: the keepalive of the radio's watchdog
                    keep = time.monotonic()
                    f.ptt(True)
                time.sleep(0.02)
        except Exception as e:  # noqa: BLE001  refused / a serial error: PTT off below
            self.error = f"end of over: {e}"
        finally:
            try:
                f.ptt(False, now=True)
            finally:
                self._fm_volume(self._fm_ready())
                self.tail = False
                self._drop_encoder(s)
                self._keep_last(s)

    def queued_s(self):
        """Seconds of voice given to audio() and not played yet (DVK feeds by it)."""
        s, st = self.session, self.stream
        q = st.buffered_s() if st is not None else 0.0
        enc = s.get("enc") if s else None
        return q + (max(0.0, enc.fed_s - enc.out_s) if enc is not None else 0.0)

    def _open_stream(self):
        """The card's stream on the chosen card: opened when there is none, opened again when the card changed (the
        output chosen in SETTINGS › FT-897 while MIC is armed: the old card would get the voice)."""
        dev = self.device_fn()
        if self.stream is not None and getattr(self, "_stream_dev", dev) != dev:
            self._close_stream()
        if self.stream is None:
            self.stream = self.stream_factory(dev, self.cfg["ssb_db"])
            self._stream_dev = dev

    def _close_stream(self):
        st, self.stream = self.stream, None
        if st is not None:
            try:
                st.close()
            except Exception as e:  # noqa: BLE001
                self.error = f"closing the sound card: {e}"

    @staticmethod
    def _process(s, pcm):
        """16-bit block -> (the microphone as it came, ±1 = the browser's full scale; the processed voice)."""
        x_in = np.frombuffer(pcm, "<i2").astype(np.float64) * (HEADROOM / 32768.0)
        return x_in, voice(s, x_in)

    def _test_block(self, pcm, rate, mode=None, listen=False):
        """TEST: mode = USB / LSB / FM to try (default the VFO's); listen: the answer carries "mon", the voice as a
        receiver in that mode demodulates it (LSB: turned over for the card and back, as on the air), 16-bit
        little-endian at the capture rate, base64."""
        if not self.rate_in or rate != self.rate_in:
            raise ValueError(f"the microphone must be sent at {self.rate_in} Hz, not {rate}")
        if mode not in rigfollow.VOICE_MAP:
            mode = self.follow.get_vfo()[1]
            mode = mode if mode in rigfollow.VOICE_MAP else "USB"
        if self.test is None or self.test["mode"] != mode:
            self.test = self._build(mode)
        s = self.test
        x_in, y = self._process(s, pcm)
        self.check.feed(x_in, rate)     # MIC CHECK: only while it runs
        d = dict(self._meter(s, y, x_in), on_air=False, test=True)
        if listen:
            mon = y                     # LSB is turned over on the analytic signal and back by the receiver: as spoken
            d["mon"] = base64.b64encode((np.clip(mon, -1, 1) * 32767).astype("<i2").tobytes()).decode()
        return d

    def stop(self):
        with self.lock:
            s, self.session = self.session, None
            if s is not None:             # the card's stream stays open (silence) while MIC is armed
                self._fm_volume(self._fm_ready())
                self._drop_encoder(s)
                self._keep_last(s)

    def release(self):
        """The page released PTT (/api/mictx/stop): the transmission ends and the next press may start a new one. The
        page sends no block while PTT is up, so `ended` (set when the radio stopped while PTT was held: HIGH SWR,
        watchdog) is cleared here, else every later press stayed WAIT (seen 2026-12-17 after a HIGH SWR on 80 m)."""
        with self.lock:
            self.ended = False
        if not self.finish():
            self.stop()

    def _keep_last(self, s):
        """The last transmission for checking it: data\\mictx_last.wav (left = the microphone as it came, right = what
        went to the card before the level and the ×3) and self.last (blocks, gaps, underruns, levels)."""
        rec_in, rec_out = s.get("rec_in"), s.get("rec_out")
        if not rec_in:
            return
        if sum(len(b) for b in rec_in) < self.rate_in * KEEP_MIN_S and self.last.get("seconds", 0) >= KEEP_MIN_S:
            return                      # a short tap of PTT does not replace the last real transmission
        self._level_save(s)
        a, b = np.concatenate(rec_in), np.concatenate(rec_out)
        arr = s.get("arrivals") or [0.0]
        gaps = np.diff(arr) * 1000 if len(arr) > 1 else np.zeros(1)
        db = lambda v: round(20 * np.log10(v + 1e-9), 1)  # noqa: E731
        self.last = {"mode": s["mode"], "seconds": round(len(a) / self.rate_in, 2), "blocks": len(rec_in),
                     "gap_ms_max": round(float(gaps.max()), 1), "gap_ms_median": round(float(np.median(gaps)), 1),
                     "underruns": getattr(s["stream"], "underruns", 0) - s.get("u0", 0),
                     "in_peak_db": db(np.max(np.abs(a))), "in_rms_db": db(np.sqrt(np.mean(a * a))),
                     "out_peak_db": db(np.max(np.abs(b))), "out_rms_db": db(np.sqrt(np.mean(b * b))),
                     "auto_db": round(s["chain"].level.gain, 1) if s["mode"] == "FREEDV" else
                     round(s["lev"].gain, 1) if s.get("lev") is not None else None,
                     "level_db": self._level_db(s["mode"])}
        try:
            from scipy.io import wavfile
            st = np.stack((a, b), axis=1)
            wavfile.write(os.path.join(os.path.dirname(self.path), "mictx_last.wav"), self.rate_in,
                          (np.clip(st, -1, 1) * 32767).astype(np.int16))
        except Exception as e:  # noqa: BLE001
            self.last["wav_error"] = str(e)

    def audio(self, pcm, rate, test=False, mode=None, listen=False):
        """One block from the page (16-bit little-endian mono at `rate`) -> the meter for the bubble.
        test: processed and measured only (TEST in SETTINGS), nothing goes to the card; mode / listen: _test_block."""
        with self.lock:
            if test:
                return self._test_block(pcm, rate, mode, listen)
            if not self.armed:
                raise ValueError("MIC TX is not armed")
            if self.tuning:             # TUNE owns the card: the microphone goes nowhere
                return {"on_air": False}
            self.capture_rate()         # the card may have changed while armed: the page then reopens at the new rate
            if rate != self.rate_in:
                raise ValueError(f"the microphone must be sent at {self.rate_in} Hz, not {rate}")
            if self.tail:               # the end of the last FREEDV over: a new one after it
                return {"on_air": False}
            f = self.follow
            mode = f.air_mode()         # not the VFO's: an inverting transponder swaps USB / LSB
            if not f.tx_req:            # PTT not held (not yet keyed, released or refused): the voice goes nowhere
                self.ended = False
                self.stop()
                return {"on_air": False}
            if self.session is not None and getattr(self, "_stream_dev", None) != self.device_fn():
                self.stop()             # a new card during the transmission: _start opens it
            s = self.session
            if s is not None and not f.transmitting() and self.clock() - s["t0"] > STALE_S:
                self.ended = True       # the radio stopped (watchdog, time limit, out of the band)
                self.stop()
            if self.ended:
                return {"on_air": False}
            if mode not in rigfollow.VOICE_MAP:
                raise ValueError(f"MIC TX: USB, LSB or FM only (the VFO is {mode})")
            if s is not None and mode == "FREEDV" and (s.get("enc") is None) != self.tone:
                self.stop()             # TONE switched on / off during a FREEDV over
                s = None
            if s is None or s["mode"] != mode:
                self.stop()
                try:
                    self._start(mode)
                except Exception as e:  # noqa: BLE001  the card is missing or busy
                    self.error = f"sound card: {e}"
                    raise ValueError(self.error) from e
                s = self.session
            x_in, y = self._process(s, pcm)
            if self.tone and self.two_tone:     # 2-TONE: two tones of TONE_PEAK / 2, the envelope's peak TONE_PEAK
                z = np.zeros(len(y), complex)
                for i, hz in enumerate(TWO_TONE_HZ):     # (not `f`: that is the radio's follower here)
                    w = 2 * np.pi * hz / self.rate_in
                    ph = self._two_phi[i] + w * np.arange(len(y))
                    self._two_phi[i] = float((self._two_phi[i] + w * len(y)) % (2 * np.pi))
                    z += TONE_PEAK / 2 * np.exp(1j * (ph - np.pi / 2))
                y = np.real(z)
                if s.get("ssb") is not None:
                    s["z"] = z
            elif self.tone:             # TONE: the same peak as the processed voice, steady (PO, ALC, deviation)
                ph = self._tone_phi + 2 * np.pi * TONE_HZ / self.rate_in * np.arange(len(y))
                self._tone_phi = float((ph[-1] + 2 * np.pi * TONE_HZ / self.rate_in) % (2 * np.pi)) if len(y) else 0.0
                y = TONE_PEAK * np.sin(ph)
                if s.get("ssb") is not None:
                    s["z"] = TONE_PEAK * np.exp(1j * (ph - np.pi / 2))   # real part = the sine; envelope TONE_PEAK
            tone = s["sub"].make(len(y)) if s.get("sub") is not None else 0.0
            m = self._meter(s, y + tone, x_in)
            if mode == "FM":            # the voice at the FM level; the volume is up for the tone only, not for it
                y = y * 10 ** ((self.cfg["fm_db"] - (self.fm_volume.raised if self.fm_volume is not None else 0.0)) / 20)
            y = y + tone
            if s.get("sub") is not None:
                m["sub"] = s["sub"].label
            if s.get("ssb") is not None:
                y = s["ssb"].out(s["z"])                # USB as it is, LSB turned over with the same envelope
            elif s["inv"] is not None:
                y = s["inv"].process(y)
            if s.get("enc") is None:
                y = s["lim"].process(y)     # the peaks of the FM sub-tone under the ceiling (SSB: already under it)
            if len(s.setdefault("rec_in", [])) < 120 * 20:        # up to ~2 minutes for mictx_last.wav
                s["rec_in"].append(x_in)
                s.setdefault("rec_out", []).append(y)
                s.setdefault("arrivals", []).append(self.clock())
            if s.get("enc") is not None:
                s["enc"].feed(y)        # the encoder's thread writes its signal to the card
                if s["enc"].error or s["enc"].done.is_set():
                    err = s["enc"].error or "the FreeDV encoder ended"
                    self.ended = True   # no more until PTT is released
                    self.stop()
                    raise ValueError(f"FREEDV: {err}")
            else:
                s["stream"].write(s["up"].process(y))
            return dict(m, on_air=f.transmitting(), buf_ms=round(s["stream"].buffered_s() * 1000))

    def _meter(self, s, y, x_in):
        """Spectrum of the processed voice; PK its peak, IN the microphone's own peak (0 dB = the page clips: lower
        the microphone in Windows), GR the compressor's gain reduction."""
        h = np.concatenate((s["hist"], y))[-SPEC_N:]
        s["hist"] = h
        win = np.hanning(SPEC_N)
        mag = np.abs(np.fft.rfft(h * win)) * (2.0 / win.sum())      # a full-scale sine = 0 dB
        bin_hz = self.rate_in / SPEC_N
        n = int(SPEC_TOP_HZ / bin_hz) + 1
        db = 20 * np.log10(mag[:n] + 1e-7)
        pk = float(np.max(np.abs(y))) if len(y) else 0.0
        pin = float(np.max(np.abs(x_in))) if len(x_in) else 0.0
        return {"spec": np.round(db).astype(int).tolist(), "bin_hz": bin_hz, "mode": s["mode"],
                "peak_db": round(20 * np.log10(pk + 1e-7), 1), "in_db": round(20 * np.log10(pin + 1e-7), 1), "gr_db": round(float((s.get("ssb") or s["chain"]).last_gr_db), 1),
                # FREEDV: the whole voice goes to the encoder, no voice band
                "low_hz": 0 if s["mode"] == "FREEDV" else self.cfg["low_hz"], "high_hz": 0 if s["mode"] == "FREEDV" else self.cfg["high_hz"]}

    # ---------- TUNE (an antenna tuner, PO / SWR): keyed by the page like PTT, the audio made here ----------
    def tune(self, on, src=None, steady=False, fdv=False):
        """TUNE on: arms MIC if it is not (the radio goes to DIG / PKT; CAT PTT in its own modes would send the
        MIC jack's noise) and feeds the card while the page keys PTT: USB / LSB a steady TONE_HZ at the TONE level,
        FM nothing (the bare carrier, no CTCSS / DCS); with the 2-TONE key lit the two tones, unless steady (ATUNE: a
        tuner needs a carrier). A change of the level or DRIVE is heard at once. TUNE off: disarms what it armed.
        src (BW TEST, bwtest.py): src(n) gives the samples instead of the tone, sent as they are (not turned over in
        LSB: the radio's own DATA passband is measured) and the HIGH SWR guard stays on.
        fdv (TUNE of the FREEDV tab): the tone has the level and the peak of FREEDV and that level is looked for."""
        with self.lock:
            if on and fdv:
                if self.follow.get_vfo()[1] != "FREEDV":
                    raise ValueError("the VFO is not in FREEDV")
                if self.tuning:
                    raise ValueError("TUNE runs already")
            if on and not self.tuning:
                self._tune_src, self._tune_steady, self._tune_fdv = src, steady, fdv
                if not self.armed:
                    self.arm(True)
                    self._tune_armed = True
                self.capture_rate()     # a card changed while armed: TUNE plays on the new one
                self._open_stream()
                self.stop()
                self._fm_volume(self._fm_ready())
                self.tuning = True
                self.follow.tune_hold = src is None   # HIGH SWR does not end a TUNE (rigfollow: the tuner needs it)
                self._tune_thread = threading.Thread(target=self._tune_run, name="mictx-tune", daemon=True)
                self._tune_thread.start()
                if self._tune_auto() and (fdv or self.follow.cfg["tune_drive"]):    # off: the tone at the DRIVE set by hand
                    self.auto.start(level=self.fdv_lev if fdv else None)
            elif not on and self.tuning:
                self.tuning = False
                if self._tune_auto():
                    self.auto.stop()
                self.follow.tune_hold = False
                if self._tune_armed:
                    self._tune_armed = False
                    self.arm(False)
        if self.on_change:
            self.on_change()

    def _tune_auto(self):
        """TUNE for the user: with the search of the level (not ATUNE, BW TEST)."""
        return self.auto is not None and self._tune_src is None and not self._tune_steady

    def _tune_db(self, mode):
        """The level of TUNE. With the search the tone has the peak of FT8, for which DRIVE is found."""
        if mode == "FM" or not self._tune_auto():
            return self._level_db("FM" if mode == "FM" else "USB")
        if self._tune_fdv:              # TONE_PEAK is the PEP of FREEDV too (V2: fdvtx.SCALE, V1: cut there)
            return self.fdv_lev.db() + self.drive_fn()
        return self.ft8_db() + 20 * np.log10(FT8_PEAK / TONE_PEAK) + self.drive_fn()

    def _tune_block(self, t, n):
        """n samples of TUNE for the state t (at the capture rate, before the ×UP); None in FM (the carrier only)."""
        if self._tune_src is not None:
            return self._tune_src(n)
        if t["mode"] == "FM":
            return None
        two = self.tone and self.two_tone and not self._tune_steady and not (self.auto and self.auto.busy())
        k = 2 * np.pi / self.rate_in * np.arange(t["n"], t["n"] + n)      # whole Hz: the phase repeats every second
        t["n"] = (t["n"] + n) % self.rate_in
        y = sum(TONE_PEAK / 2 * np.sin(hz * k) for hz in TWO_TONE_HZ) if two else TONE_PEAK * np.sin(TONE_HZ * k)
        return t["inv"].process(y) if t["inv"] is not None else y

    def _tune_run(self, period=0.04, ahead_s=0.2):
        t = None
        while self.tuning:
            with self.lock:
                f = self.follow
                if f.tx_req and f.transmitting() and self.stream is not None:
                    mode = f.air_mode()
                    if t is None or t["mode"] != mode:
                        t = {"mode": mode, "n": 0, "up": Up(self.rate_in * UP, 3000.0),
                             "inv": Inverter(self.rate_in, low_hz=self.cfg["low_hz"])
                             if mode == "LSB" and self._tune_src is None else None}
                    self.stream.gain = np.float32(10 ** (self._tune_db(mode) / 20))
                    n = int((ahead_s - self.stream.buffered_s()) * self.rate_in)
                    if n > 0:
                        y = self._tune_block(t, n)
                        if y is not None:
                            self.stream.write(t["up"].process(y))
                else:
                    t = None
            time.sleep(period)

    # ---------- settings, state ----------
    def set_settings(self, body):
        with self.lock:
            c = clean(body, self.cfg)
            if "fdv_level_db" in body:
                self.fdv_lev.trial = None       # moved by hand while TUNE looks for it: this value counts
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(c, fh, indent=1)
            os.replace(tmp, self.path)
            changed, self.cfg = {k for k in c if c[k] != self.cfg.get(k)}, c
            if self.session is not None and changed <= {"ssb_db", "fm_db", "fdv_level_db"}:
                self.stream.gain = np.float32(10 ** (self._over_db(self.session) / 20))
                return                  # a level alone, while the voice goes out: no new chain, no gap
            self.stop()                 # the next block builds the chain with the new settings
            self.test = None

    def status(self):
        sub = sub_tone(1000, self.vfo_cfg()) if self.follow.get_vfo()[1] == "FM" else None
        return {"armed": self.armed, "in_rate": self.rate_in, "on_air": self.session is not None, "error": self.error,
                "tone": self.tone, "two": self.tone and self.two_tone, "sub": sub.label if sub else "",
                "tune": self.tuning, "alc_cut": self.guard.cut() if self.alc_reading(None) else 0,
                "tune_armed": self._tune_armed or getattr(self, "dvk_armed", False)}   # armed by TUNE / DVK: no microphone


def register(app, mic, same_host):
    """/api/mictx: POST {arm: bool}; /api/mictx/audio?rate=N: POST the raw 16-bit block; /api/mictx/stop: POST;
    /api/mictx/settings: GET / POST."""

    def local():
        return same_host(request)

    @app.route("/api/mictx", methods=["GET", "POST"])
    def api_mictx():
        if request.method == "POST":
            if not local():
                return jsonify({"error": "transmitting is accepted only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            try:
                if "tune" in body:
                    mic.tune(bool(body["tune"]), fdv=bool(body.get("fdv")))     # fdv: TUNE of the FREEDV tab
                elif "tone" in body:    # {tone: true} TONE, {tone: true, two: true} 2-TONE, {tone: false} off
                    mic.tone = bool(body["tone"])
                    mic.two_tone = mic.tone and bool(body.get("two"))
                elif "test" in body:
                    mic.set_test(bool(body["test"]))
                elif "mic" in body:
                    mic.set_mic(body["mic"])
                else:
                    mic.arm(bool(body.get("arm")))
            except (ValueError, LookupError, OSError, RuntimeError) as e:
                print(f"MIC TX: {body} from {request.remote_addr} refused: {e}")   # the log: why a page could not arm
                return jsonify({"error": str(e)}), 400
        return jsonify(mic.status())

    @app.route("/api/mictx/audio", methods=["POST"])
    def api_mictx_audio():
        if not local():
            return jsonify({"error": "transmitting is accepted only from this RADIMCOM page"}), 403
        try:
            a = request.args
            return jsonify(mic.audio(request.get_data(), int(a.get("rate", 0)), bool(a.get("test")),
                                     a.get("mode") or None, bool(a.get("listen"))))
        except (ValueError, TypeError) as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/mictx/stop", methods=["POST"])
    def api_mictx_stop():
        mic.release()
        return jsonify(mic.status())

    @app.route("/api/mictx/settings", methods=["GET", "POST"])
    def api_mictx_settings():
        if request.method == "POST":
            if not local():
                return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
            try:
                mic.set_settings(request.get_json(force=True) or {})
            except (ValueError, TypeError, OSError) as e:
                return jsonify({"error": str(e)}), 400
        return jsonify({"cfg": dict(mic.cfg), "limits": LIMITS, "last": mic.last})
