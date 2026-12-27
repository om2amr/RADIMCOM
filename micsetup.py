"""MIC CHECK's setup of the whole MIC TX chain from its recording (miccheck.py): Comp and Clip for USB / LSB, Comp for
FM, found by running the recorded speech through the real chain (mictx.build / mictx.voice) with each candidate.

Measured per candidate, on the speech frames of the recording (the same split as miccheck.analyse: the 10th percentile
of the frames' RMS is the noise, SPEECH_DB over it is speech, under PAUSE_DB over it a pause):
  talk power  SSB: the mean power of the envelope |z| over the speech against the PEP (its peak), dB (ssbproc.py's
              measure); FM: the mean square of the audio over the speech against the ceiling (a steady deviation);
  distortion  SDR: the output against the same chain without its clipper / limiter (SsbProc driven 40 dB lower, MicChain
              with no ceiling: the same filters, gate and compressor), its level fitted per 10 ms; what is left is what
              the clipper / limiter added;
  noise gap   the speech's mean power over the pauses' after the processing (the compressor lifts the room's noise).
Kept: SDR >= MIN_SDR (SSB 15 dB: clip 3 dB measured 15.5 dB when ssbproc was built, less than MicChain's 14.7; FM
20 dB: a limiter on the waveform is heard sooner), noise gap >= MIN_GAP_DB (absolute: a rule against the room's own
gap rejected everything in a quiet room, 2026-12-11). SSB: of those, the gentlest (the least Comp + Clip) whose talk
power is within TIE_DB of the most (the goal is the radio's power, not a natural sound). FM: the gentlest that brings the
speech to FM_TARGET_DB under the peak deviation.

Treble is not searched: the EQ makes the microphone neutral, Treble then adds the same presence for every microphone
(SSB TREBLE_SSB; FM TREBLE_FM: FM's pre-emphasis is the FM pre-emphasis switch). The band (band()): High = the radio's
upper edge from BW TEST, Low 200 Hz (300 with hum). PLAY (playback()): USB / LSB through the radio's measured passband.
Cost: once per MIC CHECK, 53 runs of EXCERPT_S s of speech: ~7-11 s of one core and < 5 MB, nothing otherwise.
"""
import time

import numpy as np
from scipy.signal import bilinear, freqz, lfilter

TREBLE_SSB = 6.0
TREBLE_FM = 0.0
LOW_HZ, LOW_HUM_HZ = 200, 300           # the voice band's low edge; 300 when the check heard mains hum
HUM_DB = 20.0                           # = miccheck's hum warning
HIGH_DEF_HZ = 2700                      # without a BW TEST
SSB_COMP = (0, 3, 6, 9, 12, 15)
SSB_CLIP = (1.5, 3.0, 4.5, 6.0, 8.0)
FM_COMP = (0, 3, 6, 9, 12, 15, 18, 20)
MIN_SDR = {"USB": 15.0, "FM": 20.0}
MIN_GAP_DB = 20.0                       # after the processing the room's noise stays this far under the speech
TIE_DB = 0.2                            # SSB: the most talk power; within this the gentler one (not visible on an S-meter)
FM_TARGET_DB = -14.0                    # FM: the speech's mean square this far under the ceiling (the peak deviation)
EXCERPT_S = 10.0
FRAME = 512
SPEECH_DB, PAUSE_DB = 15.0, 6.0
SEG = 160                               # samples per level fit of the SDR (10 ms at 16 kHz)
BLOCK_S = 0.05                          # the page's blocks


def frames(x, fs):
    """Speech / pause masks per FRAME of x (as miccheck.analyse)."""
    n = len(x) // FRAME
    rms = np.sqrt(np.mean(x[:n * FRAME].reshape(n, FRAME) ** 2, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-9))
    noise = float(np.percentile(db, 10))
    return db > max(noise + SPEECH_DB, -65.0), db < noise + PAUSE_DB


def excerpt(x, fs, speech):
    """The EXCERPT_S s with the most speech (pauses included as they come)."""
    w = int(EXCERPT_S * fs / FRAME)
    if len(speech) <= w:
        return 0, len(x)
    c = np.convolve(speech.astype(float), np.ones(w), "valid")
    a = int(np.argmax(c))
    return a * FRAME, (a + w) * FRAME


FRONT = ("cut", "meq", "nr", "eq")       # mictx.voice's steps before AUTO LEVEL: no Comp / Clip in them


def front(x, fs, cfg, eq, mode):
    """x after those steps, in the page's blocks."""
    import mictx
    s, n = mictx.build(cfg, fs, mode, eq), int(fs * BLOCK_S)
    out = []
    for i in range(0, len(x), n):
        y = x[i:i + n]
        for k in FRONT:
            y = np.asarray(s[k].process(y), np.float64) if s[k] is not None else y
        out.append(y)
    return np.concatenate(out) if out else np.zeros(0)


def render(x, fs, cfg, eq, mode, ref=False, level_db=None, front=None):
    """x through MIC TX's chain for cfg; SSB: the analytic signal (USB), FM: the audio. ref: without the clipper /
    limiter (the reference of the SDR). level_db: AUTO LEVEL's gain when known (the same for every Comp / Clip);
    front: front() of x, when known (the same too)."""
    import mictx
    lev = None
    if cfg.get("auto_level"):
        lev = mictx.voice_level(fs)
        lev.preset(mictx.settle(x, fs, cfg, eq, mode).gain if level_db is None else level_db)
    s = mictx.build(cfg, fs, mode, eq, level=lev)
    if ref and s["ssb"] is not None:
        s["ssb"].drive = 10 ** (-40 / 20)
    if ref and s["ssb"] is None:
        s["chain"].ceiling, s["chain"].final = 1e4, None
    if front is not None:
        x = front
        for k in FRONT:
            s[k] = None
    n = int(fs * BLOCK_S)
    out = []
    for i in range(0, len(x), n):
        y = mictx.voice(s, x[i:i + n])
        out.append(s["z"] if s["ssb"] is not None else y)
    return np.concatenate(out) if out else np.zeros(0)


def measure(y, r, speech, pause, ceiling, ssb):
    """talk power, SDR and noise gap (dB) of y (r: its reference), on the masks per FRAME. The gap: the speech over the
    10th percentile of y's own frames, as the room's noise is found in the recording. Until 1.6beta4 it was taken at the
    recording's pause frames: with NR's delay and DEXP closing in 150 ms the tails of the words lay there, a quiet room
    looked noisy (19 dB instead of 40) and the check chose Comp 0."""
    n = min(len(y), len(r), len(speech) * FRAME)
    y, r = y[:n], r[:n]
    sp = np.repeat(speech, FRAME)[:n]
    p = np.abs(y) ** 2
    ps = float(p[sp].mean())
    top = float(np.abs(y).max()) if ssb else ceiling
    talk = 10 * np.log10(ps / max(top ** 2, 1e-20))
    fr = p[:n // FRAME * FRAME].reshape(-1, FRAME).mean(axis=1)
    gap = 10 * np.log10(ps / max(float(np.percentile(fr, 10)), 1e-20)) if pause.any() else 99.0
    m = n // SEG * SEG
    ys, rs, ss = y[:m].reshape(-1, SEG), r[:m].reshape(-1, SEG), sp[:m].reshape(-1, SEG).all(axis=1)
    ys, rs = ys[ss], rs[ss]
    g = np.sum(np.conj(rs) * ys, axis=1) / np.maximum(np.sum(np.abs(rs) ** 2, axis=1), 1e-30)
    fit = rs * g[:, None]
    sdr = 10 * np.log10(np.sum(np.abs(fit) ** 2) / max(float(np.sum(np.abs(ys - fit) ** 2)), 1e-30))
    return round(float(talk), 2), round(float(sdr), 1), round(float(gap), 1)


def choose(rows, mode):
    """SSB: the gentlest candidate within TIE_DB of the best talk power among those that pass (SDR >= MIN_SDR, the
    noise MIN_GAP_DB under the speech); FM: the gentlest that reaches FM_TARGET_DB (else the loudest that passes).
    Nothing passes (a noisy room): the quietest of those clean enough, else the gentlest."""
    soft = lambda r: r["comp_db"] + r.get("clip_db", 0)      # noqa: E731
    ok = [r for r in rows if r["sdr_db"] >= MIN_SDR[mode] and r["gap_db"] >= MIN_GAP_DB]
    if not ok:
        clean = [r for r in rows if r["sdr_db"] >= MIN_SDR[mode]]
        return max(clean, key=lambda r: (r["gap_db"], -soft(r))) if clean else min(rows, key=soft)
    if mode == "FM":
        hit = [r for r in ok if r["talk_db"] >= FM_TARGET_DB]
        return min(hit, key=soft) if hit else max(ok, key=lambda r: r["talk_db"])
    best = max(r["talk_db"] for r in ok)
    return min((r for r in ok if r["talk_db"] >= best - TIE_DB), key=soft)


def band(hum_db, bw_high=None):
    """The voice band (Low, High): High = the radio's upper edge measured by BW TEST (its mic_high, under 50 Hz), Low
    200 Hz (the voice's lowest useful third-octave), 300 Hz when there is mains hum."""
    high = int(min(3000, max(2000, bw_high or HIGH_DEF_HZ)))
    return (LOW_HUM_HZ if hum_db > HUM_DB else LOW_HZ), high


def setup(x, fs, cfg, eq, mic_db, progress=None, voice=None):
    """The chain's settings for the recording x (±1, rate fs), the microphone's EQ gains eq, Mic mic_db and the voice
    band voice = (Low, High): {"ssb": {...}, "fm": {...}, "band", "cpu_s"} with the chosen values, their measures and
    every candidate's."""
    t0 = time.process_time()
    if voice:
        cfg = dict(cfg, low_hz=voice[0], high_hz=voice[1])
    x = np.asarray(x, np.float64)
    speech, pause = frames(x, fs)
    a, b = excerpt(x, fs, speech)
    x, speech, pause = x[a:b], speech[a // FRAME:b // FRAME], pause[a // FRAME:b // FRAME]
    gap_in = measure(x, x, speech, pause, 1.0, False)[2]       # the room's own: speech over the pauses
    base = dict(cfg, mic_db=mic_db, treble_db=TREBLE_SSB, fm_treble_db=TREBLE_FM)
    total = len(SSB_COMP) * (len(SSB_CLIP) + 1) + len(FM_COMP) * 2 + 1
    done = [0]

    if cfg.get("nr"):                       # NR's delay is one FRAME
        speech, pause = np.append(False, speech[:-1]), np.append(False, pause[:-1])

    import mictx
    levels = {m: mictx.settle(x, fs, base, eq, m).gain for m in ("USB", "FM")} if cfg.get("auto_level") else {}

    fronts = {m: front(x, fs, base, eq, m) for m in ("USB", "FM")}

    def run(c, mode, ref=False, whole=False):
        y = render(x, fs, c, eq, mode, ref, levels.get(mode), None if whole else fronts[mode])
        done[0] += 1
        if progress:
            progress(done[0], total)
        return y

    ssb_rows, fm_rows = [], []
    for comp in SSB_COMP:
        r = run(dict(base, comp_db=comp, clip_db=SSB_CLIP[0]), "USB", ref=True)
        for clip in SSB_CLIP:
            z = run(dict(base, comp_db=comp, clip_db=clip), "USB")
            talk, sdr, gap = measure(z, r, speech, pause, mictx.TONE_PEAK, True)
            ssb_rows.append({"comp_db": comp, "clip_db": clip, "talk_db": talk, "sdr_db": sdr, "gap_db": gap})
    # no processing at all (Comp 0, Clip 0: MicChain + the limiter) for the gain shown
    from scipy.signal import hilbert
    plain = run(dict(base, comp_db=0, clip_db=0, treble_db=0), "USB", whole=True)
    plain_talk = measure(hilbert(plain), hilbert(plain), speech, pause, 1.0, True)[0]
    ceiling = None
    for comp in FM_COMP:
        c = dict(base, fm_comp_db=comp)
        r = run(c, "FM", ref=True)
        y = run(c, "FM")
        ceiling = ceiling or mictx.build(c, fs, "FM")["chain"].ceiling
        talk, sdr, gap = measure(y, r, speech, pause, ceiling, False)
        fm_rows.append({"comp_db": comp, "talk_db": talk, "sdr_db": sdr, "gap_db": gap})
    ssb, fm = choose(ssb_rows, "USB"), choose(fm_rows, "FM")
    return {"ssb": dict(ssb, treble_db=TREBLE_SSB, gain_db=round(ssb["talk_db"] - plain_talk, 1)),
            "fm": dict(fm, treble_db=TREBLE_FM), "ssb_rows": ssb_rows, "fm_rows": fm_rows,
            "plain_talk_db": plain_talk, "gap_in_db": gap_in, "excerpt_s": round((b - a) / fs, 1),
            "band": [int(cfg["low_hz"]), int(cfg["high_hz"])],
            "cpu_s": round(time.process_time() - t0, 1)}


def deemphasis(fs):
    """The receiver's FM de-emphasis against mictx.PreEmphasis (-6 dB/octave 300-3000 Hz, 0 dB at 1 kHz)."""
    w1, w2 = 2 * np.pi * 300.0, 2 * np.pi * 3000.0
    b, a = bilinear([1 / w2, 1], [1 / w1, 1], fs)
    g = abs(freqz(b, a, [1000.0], fs=fs)[1][0])
    return b / g, a


def radio_filter(fs, curve, shift=None, taps=255):
    """An FIR with the radio's TX passband measured by BW TEST (curve: [[Hz, dB], ...] of the DATA audio): for USB the
    voice at a goes through the radio at a; for LSB (shift = rigfollow.LSB_SHIFT_HZ) at shift - a, so the voice band's
    place in the passband is heard. Outside the measured range -40 dB."""
    from scipy.signal import firwin2
    f_m = np.array([p[0] for p in curve], float)
    g_m = np.array([p[1] for p in curve], float)
    f = np.linspace(0, fs / 2, 129)
    at = f if shift is None else shift - f
    db = np.where((at >= f_m[0]) & (at <= f_m[-1]), np.interp(at, f_m, g_m), -40.0)
    return firwin2(taps, f / (fs / 2), 10 ** (db / 20))


def playback(x, fs, cfg, eq, what, curve=None, lsb_shift=None):
    """What PLAY plays (±1 floats at fs): "mic" the recording itself at the processed voice's peak, "usb" / "lsb" the
    voice as a receiver in that mode hears it (through the radio's passband from BW TEST when curve is given: LSB at
    lsb_shift - a), "fm" as an FM receiver (de-emphasised when the FM pre-emphasis is on)."""
    import mictx
    x = np.asarray(x, np.float64)
    if what == "mic":
        return x * (mictx.TONE_PEAK / max(float(np.abs(x).max()), 1e-9))
    if what in ("ssb", "usb", "lsb"):
        y = np.real(render(x, fs, cfg, eq, "USB"))       # the processor is the same; the radio makes the difference
        if curve:
            h = radio_filter(fs, curve, lsb_shift if what == "lsb" else None)
            y = np.convolve(y, h)[len(h) // 2:len(h) // 2 + len(y)]
        return y
    y = render(x, fs, cfg, eq, "FM")
    if cfg.get("preemph"):
        b, a = deemphasis(fs)
        y = lfilter(b, a, y)            # +10 dB at 300 Hz: back under the peak (a receiver's volume is its own)
        y = y * min(1.0, mictx.TONE_PEAK / max(float(np.abs(y).max()), 1e-9))
    return y
