"""AGC+ (smart AGC): the tuner gain of the dongle from the A/D samples and the spectrum of the whole band.

The ideas (not the code) follow the auto gain of OnAir (adswill/OnAir, docs/AUTOGAIN.md and docs/auto-gain.md):

* Measurement (FrontMeter): the clipped share and the peak of the A/D, a robust peak (the 99.9 % point of the samples,
  so one spike does not decide), a 2 s peak-hold; from the spectrum of the band the noise floor (the quietest quarter)
  over the A/D's own quantisation noise, the SNR of the channel against its flanks and the strongest signal outside it.
* AUTO (SmartAgc): keeps a headroom (full scale over the robust peak) that depends on the kind of signal and the band,
  instead of driving the gain up to the top of the A/D. An overload cuts at once, by how bad it is, and leaves a soft
  ceiling; the gain then climbs back to where it was. It does not go up when more gain buys nothing (the noise floor
  far over the A/D's own: "gain wasted"), and goes up 3 dB at a time when the floor is too close to the A/D's noise.
  Hysteresis: after a step down, a step up needs a clearly larger room for 8 s.

Not verified against OnAir's own numbers on hardware (OnAir says the same of its thresholds); tuned on the simulation
of tests/test_sagc.py.
"""
import math
import time
from collections import deque

import numpy as np

from imd import CHECK_DB, QUIET_DB, QUIET_S, Linearity

IMD_HOLD_S, IMD_HOLD_MAX_S = 120.0, 900.0   # the ceiling under intermodulation: 2 min, doubled each time, 15 min max

# Settings of AGC+ (SETTINGS › VFO › ADVANCED), name: (default, min, max). Kept in the config as "sagc".
# The defaults = BOLD (SAGC_PRESETS.bold in app.js); from 1.1beta1 the only one (the others set too little gain on HF).
SAGC_PARAMS = {
    "headroom_adj": (-4.0, -30, 10),  # dB added to the headroom target of the signal kind and band
    "window_db": (3.0, 1, 10),        # dead band around the headroom target
    "clip_ppm": (1000, 0, 300000),    # clipped samples per million (mean of 1 s) above which the gain steps back
    "down_db": (2.0, 1, 10),          # the cut on a mild overload (6 / 9 / 14 / 30 dB on heavier ones)
    "up_db": (6.0, 1, 12),            # at most per step up
    "hold_s": (1.5, 0.2, 10),         # at least this between steps up
    "wasted_db": (18.0, 0, 60),       # no step up while the noise floor is this far over the goal ("gain wasted")
    "settle": (2, 0, 20),             # blocks ignored after a gain change (the tuner settles), plus those already queued
}
SAGC_SETTLE = SAGC_PARAMS["settle"][0]
# The presets of 1.0 no longer offered: a config saved with one of them gets the defaults (BOLD)
OLD_PRESETS = (
    {"headroom_adj": 6, "window_db": 3, "clip_ppm": 0, "down_db": 4, "up_db": 3, "hold_s": 4, "wasted_db": 12, "settle": 3},
    {"headroom_adj": 3, "window_db": 3, "clip_ppm": 20, "down_db": 3, "up_db": 4, "hold_s": 3, "wasted_db": 15, "settle": 2},
    {"headroom_adj": 0, "window_db": 3, "clip_ppm": 100, "down_db": 3, "up_db": 6, "hold_s": 2.5, "wasted_db": 15, "settle": 2},
    # BOLD up to 1.1beta2 (clipping limit 0.03 % of every block): from smart clipping 0.1 % of the mean of 1 s
    {"headroom_adj": -4, "window_db": 3, "clip_ppm": 300, "down_db": 2, "up_db": 6, "hold_s": 1.5, "wasted_db": 18, "settle": 2},
)


def sagc_params(cfg):
    """The AGC+ settings of a config, missing ones by default (old keys of before 1.0beta2 are ignored)."""
    own = cfg.get("sagc") or {}
    if any(all(own.get(k) == v for k, v in pre.items()) for pre in OLD_PRESETS):
        own = {}
    return {k: own.get(k, d) for k, (d, _lo, _hi) in SAGC_PARAMS.items()}


# Per kind of signal: (headroom dB, floor over the A/D's noise: goal dB, headroom from the peak-hold)
KINDS = {
    "narrow": (14.0, 10.0, False),     # voice and data in a narrow channel (SSB, CW, NFM, AM, digital voice, ...)
    "fm": (9.0, 5.0, False),           # FM broadcast
    "wide": (7.5, 8.0, False),         # DAB
    "pulsed": (3.0, 12.0, True),       # ADS-B: the pulses may come close to full scale
}
KIND_TEXT = {"narrow": "narrow channel", "fm": "FM broadcast", "wide": "DAB", "pulsed": "ADS-B pulses"}


class Target:
    """What AGC+ aims at for this VFO now (signal kind, band and the user's adjustment)."""

    def __init__(self, kind="narrow", freq_hz=145e6, wide_capture=True, adj=0.0):
        head, goal, hold = KINDS[kind]
        band = ""
        if freq_hz < 30e6:
            head, goal, band = head + 3, goal + 2, "HF: the band's noise is far above the radio's, strong stations"
        elif 87.5e6 <= freq_hz <= 108e6 and kind != "fm":
            head, band = head + 3, "FM broadcast band: strong stations"
        elif 30e6 <= freq_hz < 87.5e6 or 108e6 < freq_hz < 174e6:
            head, band = head + 1, "VHF"
        elif freq_hz > 1e9 and kind != "pulsed":
            head, goal, band = head - 2, goal + 2, "above 1 GHz: sensitivity first"
        if wide_capture:
            head += 2                           # the band is much wider than the channel: more strong signals reach the A/D
        self.kind, self.band, self.freq_hz = kind, band, freq_hz
        # HF: while the band's floor is under its goal over the A/D's noise, the sensitivity wins over the headroom
        # target down to this headroom (the SNR SWEEP of 2026-11-17: 31 m AM, AGC+ held 3.7 dB with the floor 3 dB over
        # the A/D's noise, the S/N was 5-10 dB better at 15-20 dB of gain with 7 dB of headroom and no clipping; on 80 m RWM
        # it kept rising up to 11-14 dB of floor and 2.5-4.5 dB of headroom: HF goal 12 dB (was 8), head_min 4 dB (was 6))
        self.head_min = 4.0 if freq_hz < 30e6 and kind == "narrow" else None
        self.head, self.goal, self.use_hold = head + adj, goal, hold

    def as_dict(self):
        return {"kind": self.kind, "kind_text": KIND_TEXT[self.kind], "band": self.band, "target": round(self.head, 1),
                "goal": round(self.goal, 1)}


def kind_for(mode, adsb=False, dab=False):
    return "pulsed" if adsb else "wide" if dab else "fm" if mode == "WFM" else "narrow"


def passband(mode, tune, bw):
    """(lo, hi) Hz of the channel of a mode."""
    bw = max(float(bw or 0), 500.0)
    if mode in ("USB", "FREEDV"):
        return tune + 100, tune + bw
    if mode == "LSB":
        return tune - bw, tune - 100
    return tune - bw / 2, tune + bw / 2


def adc_noise_bin(bits, nfft):
    """The A/D's quantisation noise per bin of a Hann FFT normalised to the window sum (the waterfall units):
    each of I and Q carries LSB²/12 with LSB = 1 / 2^(bits-1) of full scale; Hann: sum(w²)/sum(w)² = 1.5 / N."""
    lsb = 2.0 ** -(bits - 1)
    return 2 * lsb * lsb / 12 * 1.5 / nfft


def analyse(power, fs, center, tune, mode, bw, bits):
    """Noise floor, its margin over the A/D's noise, the channel SNR and the strongest signal outside the channel,
    from one spectrum of the whole band (power per bin, fftshifted, sine-normalised as the waterfall)."""
    n = len(power)
    bin_hz = fs / n
    lo_edge = center - fs / 2
    a, b = n // 10, n - n // 10                 # the edges: the anti-alias filter of the dongle
    mid = n // 2
    use = np.concatenate((power[a:mid - 4], power[mid + 5:b]))
    q = len(use) // 4
    floor = float(np.partition(use, q)[q])     # the median of the quietest half
    adc = adc_noise_bin(bits, n)
    out = {"floor_db": 10 * math.log10(floor + 1e-30), "margin": 10 * math.log10((floor + 1e-30) / adc)}
    plo, phi = passband(mode, tune, bw)
    i0 = int(max(0, min(n - 1, (plo - lo_edge) / bin_hz)))
    i1 = int(max(i0 + 1, min(n, math.ceil((phi - lo_edge) / bin_hz))))
    ch = power[i0:i1]
    wid = max(i1 - i0, 4)
    gap = max(1, wid // 4)
    fl = np.concatenate((power[max(a, i0 - gap - wid):max(a, i0 - gap)], power[min(b, i1 + gap):min(b, i1 + gap + wid)]))
    if len(ch) and len(fl):
        out["snr"] = 10 * math.log10(float(np.mean(ch)) / (float(np.median(fl)) + 1e-30) + 1e-30)
    # the strongest line outside the channel (± one channel width more)
    mask = np.ones(n, bool)
    mask[:a] = mask[b:] = False
    mask[mid - 4:mid + 5] = False
    mask[max(0, i0 - wid):min(n, i1 + wid)] = False
    if mask.any():
        idx = int(np.flatnonzero(mask)[np.argmax(power[mask])])
        out["nb_db"] = 10 * math.log10(float(power[idx]) + 1e-30)
        out["nb_hz"] = lo_edge + (idx + 0.5) * bin_hz
    if len(ch):
        out["ch_db"] = 10 * math.log10(float(np.max(ch)) + 1e-30)
    return out


class FrontMeter:
    """The A/D and the band, measured on every block."""

    HOLD_S = 2.0

    def __init__(self):
        self.clip, self.peak, self.robust = 0.0, 0.0, 0.0
        self.hold = deque()                     # (time, peak) over HOLD_S
        self.spec = {}                          # the last analyse()
        self.clip_t = -1e9                      # last block with clipping (the lamp holds 2 s)
        self.clip_hold = deque()                # (time, clipped share) of the blocks that clipped, over HOLD_S

    def block(self, raw, t):
        """(clipped share, peak 0..1) of a block of A/D samples: uint8 (RTL) or complex64 ±1 (Airspy, Lime);
        also the robust peak (the 99.9 % point of |I|, |Q|) and the peak-hold."""
        if raw.dtype == np.uint8:
            lo, hi = int(raw.min()), int(raw.max())
            peak = max(hi - 127.5, 127.5 - lo) / 127.5
            n = (np.count_nonzero(raw == 0) if lo == 0 else 0) + (np.count_nonzero(raw == 255) if hi == 255 else 0)
            a = np.abs(raw[::8].astype(np.float32) - 127.5) * np.float32(1 / 127.5)
        else:
            v = raw.view(np.float32)
            a = np.abs(v[::8])
            peak = float(np.abs(v).max()) if len(v) else 0.0
            n = np.count_nonzero(np.abs(v) >= 0.99) if peak >= 0.99 else 0
        k = int(0.999 * (len(a) - 1)) if len(a) else 0
        self.robust = float(np.partition(a, k)[k]) if len(a) else 0.0
        self.clip, self.peak = float(n) / max(raw.size, 1), float(peak)
        if self.clip > 0:
            self.clip_t = t
            self.clip_hold.append((t, self.clip))
        while self.clip_hold and self.clip_hold[0][0] < t - self.HOLD_S:
            self.clip_hold.popleft()
        self.hold.append((t, self.peak))
        while self.hold and self.hold[0][0] < t - self.HOLD_S:
            self.hold.popleft()
        return self.clip, self.peak

    def clip_max(self):
        """The worst clipped share of a block over the last HOLD_S (0 = none)."""
        return max((c for _t, c in self.clip_hold), default=0.0)

    @staticmethod
    def head_of(x):
        return -20 * math.log10(max(x, 1e-4))

    def headroom(self, use_hold=False):
        """Full scale over the robust peak (or over the 2 s peak-hold), dB."""
        if use_hold and self.hold:
            return self.head_of(max(p for _t, p in self.hold))
        return self.head_of(self.robust)


def _down(gains, gain, db, dpu):
    target = gain - db / dpu
    lower = [g for g in gains if g <= target + 1e-9]
    return lower[-1] if lower else gains[0]


def _up(gains, gain, db, dpu, ceil=None):
    """The highest gain at most db over gain (or the next step when it is at most 1 dB more), under the ceiling."""
    target = gain + db / dpu
    ok = [g for g in gains if gain < g <= target + 1e-9 and (ceil is None or g <= ceil + 1e-9)]
    if ok:
        return ok[-1]
    nxt = [g for g in gains if g > gain]
    if nxt and (nxt[0] - gain) * dpu <= db + 1.0 and (ceil is None or nxt[0] <= ceil + 1e-9):
        return nxt[0]
    return None


def _cut_db(ppm, mild):
    """How far an overload cuts: by how many samples clipped."""
    return max(mild, 0.0) if ppm < 1000 else max(mild, 6.0) if ppm < 1e4 else 9.0 if ppm < 5e4 else 14.0 if ppm < 2e5 else 30.0


class SmartAgc:
    """AUTO: decides a new tuner gain from each block (None = keep it), see the module docstring."""

    ACQ_S = 8.0                                 # after a start or a retune: faster steps up
    HYST_S = 8.0

    def __init__(self):
        self.meter = FrontMeter()
        self.clip, self.peak = 0.0, 0.0         # last block, for the state on the web page
        self.t = 0.0
        self.ceil, self.ceil_until = None, 0.0  # soft ceiling after an overload
        self.episodes = deque()                 # times of the overload episodes (3 in 60 s: a longer ceiling)
        self.last_clip_t = -1e9
        self.before = None                      # the gain before an overload: it climbs back to it
        self.last_up = self.last_down = -1e9
        self.acq_until = 0.0
        self.limit, self.last, self.last_t = "", "", None
        self.step_db = {}                       # (band, low gain, high gain): the headroom it really moved, measured
        self.pend = None                        # the last change (old gain, new gain, headroom before), to measure it
        self.fails = {}                         # SMART CLIPPING: gain -> how many probes of it clipped (longer waits)
        self.up_from = None                     # SMART CLIPPING: the gain before the last step up
        self.up_ref = (0.0, 0.0)                # and its clipping (ppm, worst block of 2 s) and headroom (dB) then
        self.ceil_ref = None                    # the same under the ceiling when the probe failed
        self.calm_since = 0.0                   # since when the band is quieter than at ceil_ref
        self.cwin, self.cwin_gain = deque(), None   # (time, clipped ppm) of the blocks at this gain, 2 s
        self.lin = Linearity()                  # LINEARITY (imd.py): mean spectra per gain, fed by the receiver
        self.lin_probe = None                   # ("up" | "down", gain before, gain after, time): a step being checked
        self.lin_next, self.lin_wait = 0.0, 30.0   # the next check one step down, and the wait after a linear one
        self.lin_last = None                    # the last result (for the page)
        self.lin_back = None                    # a probe up came out as intermodulation: (gain below, gain above, time back,
                                                # the ceiling before), looked at once more below (_linearity)
        self.center = None                      # centre of the band (Hz) the ceiling belongs to
        self.reset()

    def band(self, center_hz, fs):
        """The centre of the dongle, on every block: a ceiling belongs to the stations of its band, so once the dongle
        is tuned further than the width of the band it goes (else 80 m would hold the gain down on VHF, up to 15 min)."""
        if self.center is None or self.ceil is None or self.t >= self.ceil_until:
            self.center = center_hz
        elif abs(center_hz - self.center) > fs:
            self.center = center_hz
            self.ceil, self.ceil_until, self.ceil_ref = None, 0.0, None
            self.up_from = None
            self.cwin.clear()
            self.limit = ""

    def reset(self, settle=0, acquire=True):
        self.skip = settle
        self.win_head = None                    # the worst headroom since the last step up
        if acquire:
            self.acq_until = self.t + self.ACQ_S
            self.before = None
            self.fails = {}                     # another band or a start: the probes start again
            self.lin_probe = self.lin_back = None
            self.lin_next, self.lin_wait = self.t + 20.0, 30.0
            self.imd_n = 0                      # intermodulation found on this band (each one holds longer)
            self.imd_ref = None                 # the level of the strongest lines then (dB at the antenna, gain out)
            self.imd_calm = 0.0                 # since when they are not QUIET_DB under it

    def _note(self, text):
        self.last, self.last_t = text, time.time()

    @staticmethod
    def _band(tgt):
        f = getattr(tgt, "freq_hz", 145e6)
        return "hf" if f < 30e6 else int(math.log2(f / 30e6))

    def _est(self, tgt, gain, up, dpu):
        """How much a step from gain to up takes off the headroom: measured if it was made before, else by the table.
        The low steps of an R820T are not what the table says (on HF 0 -> 3.7 dB moved the A/D by ~15 dB)."""
        band = self._band(tgt)
        # a chain of measured steps from gain to up (0 -> 2.7 and 0 -> 3.7 measured give 2.7 -> 3.7)
        seen, todo = {gain: 0.0}, [gain]
        while todo:
            a = todo.pop()
            for (b, lo, hi), d in self.step_db.items():
                if b != band or a not in (lo, hi):
                    continue
                n, v = (hi, seen[a] + d) if a == lo else (lo, seen[a] - d)
                if n not in seen:
                    seen[n] = v
                    todo.append(n)
        return seen[up] if up in seen else (up - gain) * dpu

    def _fit(self, gains, gain, up, tgt, dpu, head, floor, mcap=None):
        """The highest gain from gain to up (exclusive / inclusive) whose predicted headroom stays at or over floor;
        mcap = (margin, cap): and the floor over the A/D's noise not over cap (it rises at most as much as the signals)."""
        if up is None:
            return None
        for g in reversed([g for g in gains if gain < g <= up + 1e-9]):
            est = self._est(tgt, gain, g, dpu)
            if head - est >= floor and (mcap is None or mcap[0] + est <= mcap[1] - 0.5):
                return g
        return None

    def measure(self, raw, block_s):
        self.t += block_s
        self.clip, self.peak = self.meter.block(raw, self.t)

    def step(self, raw, gains, gain, block_s, backlog, p, db_per_unit=1.0, tgt=None, measured=False):
        """p = sagc_params(): the settings from SETTINGS; tgt = Target (by the VFO's mode and band).
        measured: measure() already ran for this block."""
        if not measured:
            self.measure(raw, block_s)
        tgt = tgt or Target(adj=p.get("headroom_adj", 0.0))
        dpu = db_per_unit
        if self.skip > 0:
            self.skip -= 1
            return None
        t = self.t
        new, ppm, win = None, self.clip * 1e6, p["window_db"]
        head = self.meter.headroom(tgt.use_hold)
        margin = self.meter.spec.get("margin")
        if self.pend:
            # the first look after a change: how far it really moved the headroom (the table may lie)
            g0, g1, h0 = self.pend
            self.pend = None
            if g1 == gain and ppm <= p["clip_ppm"]:
                k = (self._band(tgt), min(g0, g1), max(g0, g1))
                d = max(abs(h0 - head), 0.3)
                self.step_db[k] = d if k not in self.step_db else 0.5 * self.step_db[k] + 0.5 * d
        hunt = t - self.last_up < 10.0         # a step down this soon after a step up: the step up was too big
        # HF with the floor under its goal (+ the dead band as hysteresis): the headroom may go down to head_min
        sens = tgt.head_min is not None and margin is not None and margin < tgt.goal + win
        low = min(tgt.head - win, tgt.head_min) if sens else tgt.head - win
        if tgt.kind != "pulsed":
            new = self._smart(gains, gain, p, dpu, tgt, ppm, margin, t)
        elif ppm > p["clip_ppm"]:
            # overload: cut at once by how bad it is; a soft ceiling 3 dB under this gain, longer when it repeats
            cut = _cut_db(ppm, p["down_db"])
            if t - self.last_clip_t > 3.0:
                self.episodes.append(t)
            self.last_clip_t = t
            while self.episodes and self.episodes[0] < t - 60:
                self.episodes.popleft()
            self.ceil = gain - 3.0 / dpu
            self.ceil_until = t + (90.0 if len(self.episodes) >= 3 else 20.0)
            if self.before is None:
                self.before = gain
            new = _down(gains, gain, cut, dpu)
            if new != gain:
                self._note(f"down {(gain - new) * dpu:.1f} dB: the A/D clipped {ppm / 1e4:.3f} % of the samples")
                self.last_down = t
            self.limit = "overload"
        elif head < low:
            # too hot (no clipping yet): down by the error, at most every 0.8 s
            self.limit = "headroom"
            if t - self.last_down >= 0.8:
                aim = tgt.head_min + win if sens else tgt.head
                db = aim - head
                if tgt.head_min is not None and not sens and margin is not None:
                    db = min(db, margin - tgt.goal)     # HF: not deeper than the floor's goal (else it hunts across it)
                new = _down(gains, gain, max(db, 1.0), dpu)
                if new != gain:
                    self._note(f"down {(gain - new) * dpu:.1f} dB: headroom {head:.1f} dB under the "
                               + (f"minimum {tgt.head_min:.0f} dB" if sens else f"target {tgt.head:.0f} dB")
                               + self._hunting(hunt, new, t))
                    self.last_down = t
                    self.before = None
        else:
            self.win_head = head if self.win_head is None else min(self.win_head, head)
            room = self.win_head - tgt.head
            wasted = margin is not None and margin > tgt.goal + p["wasted_db"]
            ceil = self.ceil if t < self.ceil_until else None
            recovering = self.before is not None and gain < self.before
            acq = t < self.acq_until
            hold = 0.5 if acq else 1.2 if recovering else p["hold_s"]
            need = 1.5 * win if t - self.last_down < self.HYST_S and not recovering else win
            if wasted and margin > tgt.goal + p["wasted_db"] + 3:
                # far too much gain for the antenna's noise: one step down, only if it stays over the "wasted" line
                below = [g for g in gains if g < gain]
                if below and margin - (gain - below[-1]) * dpu > tgt.goal + p["wasted_db"] and t - self.last_down >= 2.5:
                    new = below[-1]
                    self._note(f"down {(gain - new) * dpu:.1f} dB: the noise floor is {margin:.0f} dB over the A/D's (gain wasted)"
                               + self._hunting(hunt, new, t))
                    self.last_down = t
                self.limit = "wasted"
            elif wasted:
                self.limit = "wasted"
            elif t - self.last_up >= hold and room > need:
                db = min(12.0 if acq else 4.0 if recovering else p["up_db"], room)
                if margin is not None:
                    db = min(db, tgt.goal + p["wasted_db"] - margin + 1.0)
                up = _up(gains, gain, db, dpu, ceil)
                if recovering and up is not None and up > self.before:
                    cap = [g for g in gains if gain < g <= self.before]
                    up = cap[-1] if cap else None
                up = self._fit(gains, gain, up, tgt, dpu, self.win_head, tgt.head - win + 1.0)
                if up is not None and up != gain:
                    new = up
                    why = "back toward the gain before the overload" if recovering else f"headroom {head:.1f} dB, target {tgt.head:.0f} dB"
                    self._note(f"up {(new - gain) * dpu:.1f} dB: {why}")
                    self.last_up = t
                    self.limit = ""
                elif ceil is not None and [g for g in gains if g > gain]:
                    self.limit = "ceiling"
                elif not [g for g in gains if g > gain]:
                    self.limit = "top"
                else:
                    self.limit = "headroom"
            elif (margin is not None and margin < tgt.goal and t - self.last_up >= hold
                  and (sens or (abs(room) <= win and head - 3 >= tgt.head - win))):
                # the floor too close to the A/D's noise: 3 dB up (HF: as long as the headroom stays over head_min)
                up = self._fit(gains, gain, _up(gains, gain, 3.0, dpu, ceil), tgt, dpu, self.win_head if sens else head,
                               tgt.head_min + 1.0 if sens else tgt.head - win,
                               (margin, tgt.goal + win) if sens else None)
                if up is not None:
                    new = up
                    self._note(f"up {(new - gain) * dpu:.1f} dB: the noise floor only {margin:.1f} dB over the A/D's (goal {tgt.goal:.0f} dB)")
                    self.last_up = t
                self.limit = "sensitivity"
            else:
                self.limit = "top" if not [g for g in gains if g > gain] else "headroom" if room <= need else ""
        if self.before is not None and gain >= self.before:
            self.before = None
        if new is None or new == gain:
            return None
        self.reset(backlog + int(p["settle"]) + 1, acquire=False)
        self.pend = (gain, new, head)
        return new

    def _smart(self, gains, gain, p, dpu, tgt, ppm, margin, t):
        """SMART CLIPPING (the AGC+ way except for ADS-B): the A/D used to its top. No headroom target: the gain
        climbs until samples hit full scale now and then, and it is judged by the MEAN clipping of the last second
        at this gain, not by single blocks: on HF a block now and then clips 0.5 % while the mean stays at 0.04 %
        and the reception is best there (2026-11-21, VFO A, 7 MHz LSB: one tuner step higher than when every block
        over the limit cut it). Down: the mean over the limit, or one block over 10x the limit (at least 1 %).
        With the mean under the limit it probes the next step of the tuner (whatever its size: R828D has 2.6-4 dB
        steps); a probe that went over the limit goes back where it was and leaves a ceiling under it for 20 s,
        doubled each time the same gain fails again (up to 5 min), so on a steady band it settles and probes rarely.
        The band may change fast: when for 10 s the headroom stays 3 dB over and the clipping 4x under what they
        were when the probe failed, the ceiling and its count go at once and it probes again.
        The "gain wasted" rule still stops the climb (more gain under the antenna's noise buys nothing)."""
        lim = p["clip_ppm"]
        if self.cwin_gain != gain:
            self.cwin.clear()                       # the clipping of another gain does not count
            self.cwin_gain = gain
        self.cwin.append((t, ppm))
        while self.cwin and self.cwin[0][0] < t - 2.0:
            self.cwin.popleft()
        span = t - self.cwin[0][0]
        last1 = [c for tt, c in self.cwin if tt >= t - 1.0]
        mean1 = sum(last1) / len(last1)             # the mean clipping of the last second at this gain
        mean2 = sum(c for _t, c in self.cwin) / len(self.cwin)
        head = self.meter.headroom(False)
        if self.ceil is not None and t < self.ceil_until:
            ref_ppm, ref_head = self.ceil_ref or (0.0, 99.0)
            if mean1 > ref_ppm / 4 or head < ref_head + 3.0:
                self.calm_since = t
            elif t - self.calm_since >= 10.0:
                # the band got quieter: the ceiling of the old conditions goes
                self.fails.pop(next((g for g in self.fails if g > self.ceil), None), None)
                self.ceil, self.ceil_until = None, 0.0
                self._note("the clipping dropped (the band got quieter): probing again")
        heavy = ppm > max(10 * lim, 1e4)
        if heavy or (span >= 0.5 and mean1 > lim):
            if t - self.last_clip_t > 3.0:
                self.episodes.append(t)
            self.last_clip_t = t
            while self.episodes and self.episodes[0] < t - 60:
                self.episodes.popleft()
            self.limit = "overload"
            # a probe that went over (even heavily): back to the gain before it, which was fine a moment ago
            probe = t - self.last_up < 5.0 and self.up_from is not None and self.up_from < gain
            cut = _cut_db(ppm, p["down_db"]) if heavy else p["down_db"]
            new = self.up_from if probe else _down(gains, gain, cut, dpu)
            if new == gain:
                return None
            n = self.fails[gain] = self.fails.get(gain, 0) + 1
            below = [g for g in gains if g < gain]
            self.ceil = below[-1] if below else new   # held under the gain that clipped (climbs back up to it)
            self.ceil_until = t + min(20.0 * 2 ** (n - 1), 300.0)
            self.ceil_ref, self.calm_since = (self.up_ref if probe else (mean2, head)), t
            what = f"one block {ppm / 1e4:.3f} %" if heavy else f"{mean1 / 1e4:.3f} % in the mean of 1 s"
            self._note(f"down {(gain - new) * dpu:.1f} dB: the A/D clipped {what} (limit {lim / 1e4:.3f} %)")
            self.last_down = t
            self.lin_probe = None
            return new
        lin = self._linearity(gains, gain, dpu, tgt, margin, t)
        if lin is not False:
            return lin
        wasted = margin is not None and margin > tgt.goal + p["wasted_db"]
        if wasted:
            self.limit = "wasted"
            return None
        ceil = self.ceil if t < self.ceil_until else None
        if t - self.last_up < p["hold_s"] or t - self.last_clip_t < p["hold_s"] or span < 1.0:
            self.limit = "smart"
            return None
        if mean2 > lim:
            self.limit = "smart"                   # at the limit: stays (clipping under it is the aim)
            return None
        # no clipping: up by up_db; some already: the next step of the tuner only (a probe)
        clean = max(c for _t, c in self.cwin) == 0
        if clean:
            db = p["up_db"]
            if margin is not None:
                db = min(db, max(tgt.goal + p["wasted_db"] - margin + 1.0, 1.0))
            up = _up(gains, gain, db, dpu, ceil)
        else:
            nxt = [g for g in gains if g > gain and (ceil is None or g <= ceil + 1e-9)]
            up = nxt[0] if nxt else None
        if up is None or up == gain:
            self.limit = "top" if not [g for g in gains if g > gain] else "ceiling" if ceil is not None else "smart"
            return None
        self._note(f"up {(up - gain) * dpu:.1f} dB: " + ("no clipping" if clean else
                                                        f"clipping {mean2 / 1e4:.4f} % (mean) under the limit, probing"))
        self.last_up, self.up_from, self.up_ref = t, gain, (mean2, head)
        if (up - gain) * dpu >= CHECK_DB - 0.5:    # and is it still linear up there (_linearity; a 1 dB step tells nothing)
            self.lin_probe = ("up", gain, up, t)
        self.limit = ""
        return up

    def _linearity(self, gains, gain, dpu, tgt, margin, t):
        """LINEARITY (imd.py): intermodulation of the tuner, which does not clip the A/D. -> a new gain, None (hold
        this one) or False (nothing to do here, the smart clipping decides).
        * A step up (a probe) is checked when both gains have a mean spectrum: intermodulation = a failed probe, back
          down, a ceiling under that gain (IMD_HOLD_S, doubled with each one found on the band up to IMD_HOLD_MAX_S;
          a probe up that stays linear halves the next one). Back down the two gains are compared once more: when the
          lines are still there, a signal had only come on during the probe, and the ceiling goes. When the strongest stations fall QUIET_DB under their level
          then for QUIET_S (gain out), the ceiling goes at once and it climbs again.
        * At the top (held by the clipping, a ceiling or the end of the range) a step of at least CHECK_DB down (one or
          more tuner steps) is tried now and then:
          when the phantoms fall with it far more than the real signals, it stays down (a ceiling over it) and tries
          the next step soon, down to the floor goal; when it was linear it goes back up and waits longer (30 s,
          doubled to 5 min)."""
        if self.imd_ref is not None and self.ceil is not None and t < self.ceil_until:
            # the stations that drive it went (or faded): the ceiling under the intermodulation goes at once
            s = self.lin.strong(gain)
            if s is None or self.imd_ref - (s - gain * dpu) < QUIET_DB:
                self.imd_calm = t
            elif t - self.imd_calm >= QUIET_S:
                self._note(f"the strongest stations fell {self.imd_ref - (s - gain * dpu):.0f} dB: "
                           "the intermodulation ceiling goes, probing again")
                self.ceil, self.ceil_until, self.imd_ref = None, 0.0, None
                self.imd_n = max(0, self.imd_n - 1)
                if self.limit == "imd":
                    self.limit = ""
        if self.lin_back is not None:
            # back under the gain with "intermodulation": lines that stayed are no products of the gain but signals that came
            # on during the probe (2026-12-29, VFO C: a 100 kHz comb of a local source held it 16 dB too low for 2 min)
            lo, hi, t0, before = self.lin_back
            if gain != lo or t - t0 > 6.0:
                self.lin_back = None
            elif not self.lin.ready(lo, t0):
                return None
            else:
                self.lin_back = None
                res = self.lin.compare(hi, lo, (hi - lo) * dpu)
                if not res["imd"]:
                    self.lin_last = res
                    self.ceil, self.ceil_until, self.ceil_ref, self.imd_ref, self.imd_n, self.lin_next, n = before
                    if n:
                        self.fails[hi] = n
                    else:
                        self.fails.pop(hi, None)
                    self.limit = ""
                    self._note("no intermodulation: the lines stayed at the lower gain (a signal came on), climbing again")
        lp = self.lin_probe
        if lp is not None:
            kind, g_from, g_to, t0 = lp
            if gain != g_to:
                self.lin_probe = None
                return False
            if not (self.lin.ready(g_to, t0) and self.lin.ready(g_from, t0 - 5.0)):
                if t - t0 > 6.0:                    # no spectrum came: give up (a check down goes back up)
                    self.lin_probe = None
                    if kind == "down":
                        self.lin_next = t + self.lin_wait
                        return g_from
                    return False
                return None                         # wait for the mean spectrum of this gain
            self.lin_probe = None
            hi, lo = (g_to, g_from) if kind == "up" else (g_from, g_to)
            res = self.lin.compare(hi, lo, (hi - lo) * dpu)
            self.lin_last = res
            if res["imd"]:
                before = (self.ceil, self.ceil_until, self.ceil_ref, self.imd_ref, self.imd_n, self.lin_next, self.fails.get(hi, 0))
                self.fails[hi] = self.fails.get(hi, 0) + 1
                # one count for the band, not per gain: the products are heard, so they come back only rarely
                # (2026-11-22, VFO A: 20 s ceilings let it climb back into the phantom AM station every half minute)
                self.imd_n += 1
                self.ceil = lo if self.ceil is None or t >= self.ceil_until else min(self.ceil, lo)
                self.ceil_until = max(self.ceil_until, t + min(IMD_HOLD_S * 2 ** (self.imd_n - 1), IMD_HOLD_MAX_S))
                s = self.lin.strong(lo)
                if s is not None:
                    self.imd_ref, self.imd_calm = s - lo * dpu, t
                self.ceil_ref, self.calm_since = (0.0, 99.0), t   # not lifted by a quieter clipping: only by time
                self.limit = "imd"
                self.lin_wait = 30.0
                self.lin_next = t + 3.0             # one step further down soon, if it is still there
                if kind == "up":
                    self._note(f"down {(hi - lo) * dpu:.1f} dB: {self.lin.describe(res)}")
                    self.last_down = t
                    self.lin_back = (lo, hi, t, before)
                    return lo
                self._note(f"stays {(hi - lo) * dpu:.1f} dB lower: {self.lin.describe(res)}")
                return None
            if kind == "down":
                self.lin_wait = min(self.lin_wait * 2, 300.0)
                self.lin_next = t + self.lin_wait
                self._note(f"up {(g_from - g_to) * dpu:.1f} dB: linear one step down "
                           f"({res['lines']} lines moved {res['step_db']:.1f} dB), next check in {self.lin_wait:.0f} s")
                self.last_up, self.up_from = t, None
                return g_from
            self.imd_n = max(0, self.imd_n - 1)     # a probe up that stayed linear: the next hold is shorter
            return False
        # at the top: now and then one step down, to see whether phantoms fall faster than the signals
        settled = t - self.last_up >= 5.0 and t - self.last_down >= 5.0 and t - self.last_clip_t >= 3.0
        top = self.limit in ("smart", "ceiling", "top", "imd")
        # the step down: at least CHECK_DB (a 1 dB step of the tuner tells nothing), more tuner steps if needed
        below = [g for g in gains if (gain - g) * dpu >= CHECK_DB - 1e-9]
        if not (settled and top and below and t >= self.lin_next and self.lin.ready(gain, t - 3.0)):
            return False                            # (no fresh spectrum of this gain: the receiver does not feed it)
        step = (gain - below[-1]) * dpu
        if margin is not None and margin - step < tgt.goal - 4.0:
            self.lin_next = t + self.lin_wait       # no lower: the floor would sink under the antenna's noise
            return False
        self.lin_probe = ("down", gain, below[-1], t)
        self._note(f"down {step:.1f} dB for a moment: linearity check")
        self.last_down = t
        return below[-1]

    def _hunting(self, hunt, new, t):
        """A step down right after a step up: hold the gain under the one that was too hot for 30 s."""
        if not hunt:
            return ""
        self.ceil = new if self.ceil is None or t >= self.ceil_until else min(self.ceil, new)
        self.ceil_until = max(self.ceil_until, t + 30.0)
        return " (right after a step up: held here 30 s)"

    def why(self, tgt, gain_text, p):
        """The line "why this gain" for the page."""
        m, s = self.meter, self.meter.spec
        head = m.headroom(tgt.use_hold)
        parts = [f"{gain_text}: headroom {head:.1f} dB " + ("(smart clipping)" if tgt.kind != "pulsed" else f"(target {tgt.head:.0f})")]
        if "margin" in s:
            parts.append(f"floor {s['margin']:.0f} dB over the A/D's noise (goal {tgt.goal:.0f})")
        lim = {"overload": "limited by an overload",
               "ceiling": f"held under the gain that clipped ({max(0, self.ceil_until - self.t):.0f} s)",
               "imd": f"held under the gain with intermodulation ({max(0, self.ceil_until - self.t):.0f} s)",
               "wasted": "more gain buys nothing (the antenna's noise is far over the A/D's)",
               "top": "top of the gain range", "sensitivity": "raising the sensitivity",
               "smart": f"smart clipping: the A/D at its top, spikes under {p['clip_ppm'] / 1e4:.3g} %"}.get(self.limit)
        if self.limit == "headroom":
            nb = s.get("nb_db")
            lim = "limited by the headroom" + (f" – strong signal at {s['nb_hz'] / 1e6:.3f} MHz ({nb:.0f} dBFS)"
                                               if nb is not None and nb > -40 and nb > s.get("ch_db", -999) else "")
        if lim:
            parts.append(lim)
        return ", ".join(parts)


def warning(meter, tgt, wasted_db, clip_ok_ppm=0.0):
    """The first warning of the meter strip as (level, short line, whole text), or ("", "", ""): level "warn" (amber,
    act on it) or "info" (muted, only good to know). The short line fits the card, the whole text is its tooltip.
    clip_ok_ppm: clipping of a block up to this is no warning (smart clipping aims at some clipping)."""
    s = meter.spec
    if meter.clip * 1e6 > clip_ok_ppm:
        return ("warn", "A/D overloaded by a strong signal",
                "The A/D clips: a strong signal overloads the dongle – lower the gain or add a filter")
    nb = s.get("nb_db")
    if nb is not None and nb > -12:
        f = s["nb_hz"] / 1e6
        return ("warn", f"Strong signal at {f:.3f} MHz ({nb:.0f} dBFS)",
                f"Strong signal nearby ({f:.3f} MHz, {nb:.0f} dBFS): reduce the gain or add a filter "
                "(band-pass, or an FM / GSM notch)")
    mg = s.get("margin")
    if mg is not None and mg < 3:
        return ("warn", "Gain too low for the A/D",
                "Gain too low: the A/D's own noise limits the sensitivity")
    if mg is not None and mg > tgt.goal + wasted_db:
        return ("info", "More gain buys nothing here",
                "The antenna's noise is far over the A/D's: more gain buys nothing, less gives more room for strong signals")
    return ("", "", "")
