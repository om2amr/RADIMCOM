"""MIC CHECK (SETTINGS › FT-897): the microphone of this page measured on ~20 s of speech, and an equaliser that makes
it neutral, kept per microphone (its name in the browser), so different microphones sound the same on the air.

Measured on the raw microphone (mictx.MicTx._test_block feeds Check while MIC CHECK runs; TEST carries the blocks, so
nothing is transmitted): per 512 samples (32 ms at 16 kHz) the mean power per Hz in the one-third octave bands BANDS,
the RMS and the peak. Afterwards: the noise floor = the 10th percentile of the frames' RMS; speech = frames SPEECH_DB
over it; the long-term average spectrum of the speech (LTAS) against the standard speech spectrum of ANSI S3.5-1997
(Table 3, normal vocal effort, spectrum levels; read from the CRAN package SII, data/onethird.rda, 2026-12-11).
The difference over 200-3150 Hz (its mean over 300-3000 Hz taken off: the level is the Mic gain's business) is fitted
by EQ: five RBJ peaking filters (EQ_F, Q EQ_Q, ±EQ_MAX dB, least squares with a small penalty, then refined on the
real response). Also proposed: Mic (the speech's active level to TARGET_DB); warned: clipping in the browser (lower the
microphone in Windows), a noisy room (SNR), mains hum.

The equaliser runs first in the MIC TX chain (before Treble, the HF presence peak), for both SSB and FM.
Cost: MIC CHECK ~0.3 % of one core for 20 s (one 512-point FFT per 32 ms), ~90 kB; the EQ while transmitting five
biquads at 16 kHz (~0.2 % of one core), nothing when all its gains are 0.
"""
import threading
import time

import numpy as np
from scipy.signal import sosfilt, sosfilt_zi

# ANSI S3.5-1997 Table 3: one-third octave centre frequencies and the standard speech spectrum level, normal effort (dB)
ANSI_F = (160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000)
ANSI_NORMAL = (32.41, 34.48, 34.75, 33.98, 34.59, 34.27, 32.06, 28.30, 25.01, 23.00, 20.15, 17.32, 13.18, 11.55, 9.33,
               5.31, 2.59, 1.13)
BANDS = [f for f in ANSI_F if f <= 4000]
REF = dict(zip(ANSI_F, ANSI_NORMAL))
FIT_LO, FIT_HI = 200, 3150          # the bands the EQ is fitted on
NORM_LO, NORM_HI = 300, 3000        # the mean of the difference over these is taken off
EQ_F = (250.0, 500.0, 1000.0, 2000.0, 3150.0)
EQ_Q = 1.0
EQ_MAX = 12.0
CHECK_S = 20.0
FRAME = 512
SPEECH_DB = 15.0                    # a frame this far over the noise floor is speech
MIN_SPEECH_S = 5.0
TARGET_DB = -20.0                   # the active speech level (RMS of the speech frames, dBFS) Mic aims at
CLIP_PPM = 20                       # more clipped samples than this = the microphone clips
AUTO_ROUNDS = 3                     # a clipping microphone on this PC: lowered in Windows and checked again, at most so often
CLIP_LEVEL = 0.999


def peaking(fs, f0, gain_db, q=EQ_Q):
    """RBJ Audio EQ Cookbook peaking filter -> one sos row."""
    a = 10 ** (gain_db / 40)
    w = 2 * np.pi * f0 / fs
    al, c = np.sin(w) / (2 * q), np.cos(w)
    b = np.array([1 + al * a, -2 * c, 1 - al * a])
    d = np.array([1 + al / a, -2 * c, 1 - al / a])
    return np.concatenate((b / d[0], d / d[0]))


def response_db(fs, gains, freqs):
    """The EQ's response in dB at freqs."""
    z = np.exp(1j * 2 * np.pi * np.asarray(freqs, float) / fs)
    h = np.ones(len(z), complex)
    for f0, g in zip(EQ_F, gains):
        if g:
            s = peaking(fs, f0, g)
            h *= (s[0] + s[1] / z + s[2] / z ** 2) / (s[3] + s[4] / z + s[5] / z ** 2)
    return 20 * np.log10(np.abs(h))


class MicEq:
    """The microphone's equaliser in the MIC TX chain."""

    def __init__(self, fs, gains):
        self.sos = np.array([peaking(fs, f0, g) for f0, g in zip(EQ_F, gains) if g])
        self.zi = sosfilt_zi(self.sos) * 0

    def process(self, x):
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        return y


def make_eq(fs, gains):
    return MicEq(fs, gains) if gains and any(abs(g) >= 0.1 for g in gains) else None


def fit_eq(fs, freqs, target):
    """Gains of the EQ_F filters whose response follows target (dB at freqs): least squares on the filters' responses
    at 6 dB (scaled; nearly additive in dB), a small penalty against big gains, then three refinements on the real
    response."""
    freqs = np.asarray(freqs, float)
    target = np.asarray(target, float)
    m = np.array([response_db(fs, [6.0 if j == k else 0 for j in range(len(EQ_F))], freqs) / 6.0
                  for k in range(len(EQ_F))]).T
    lam = 0.05
    g = np.linalg.solve(m.T @ m + lam * np.eye(len(EQ_F)), m.T @ target)
    g = np.clip(g, -EQ_MAX, EQ_MAX)
    for _ in range(3):
        err = target - response_db(fs, g, freqs)
        g = np.clip(g + np.linalg.solve(m.T @ m + lam * np.eye(len(EQ_F)), m.T @ err), -EQ_MAX, EQ_MAX)
    return [round(float(v), 1) for v in g]


class Check:
    """One MIC CHECK: fed with the raw microphone while it runs, then analysed."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state, self.msg, self.mic, self.result = "idle", "", "", None
        self.fs = 0.0
        self._reset()

    def _reset(self):
        self.buf = np.zeros(0)
        self.rows, self.rms, self.peak = [], [], 0.0
        self.n = self.clipped = 0
        self.hum = []
        self.t0 = 0.0
        self.rec = []                   # the raw microphone, for micsetup (its offline runs) and PLAY
        self.audio = None

    def start(self, mic, local=False):
        """local: the page runs on this PC, so a clipping microphone can be lowered in Windows by the check."""
        with self.lock:
            self._reset()
            self.mic = mic or ""
            self.local, self.rounds, self.lowered = local, 0, []
            self.state, self.msg, self.result = "run", "speak normally, as on the air", None
            self.t0 = time.time()

    def stop(self):
        with self.lock:
            if self.state == "run":
                self.state, self.msg = "idle", "stopped"

    def seconds(self):
        return self.n / self.fs if self.fs else 0.0

    def feed(self, x, fs):
        """A block of the raw microphone (±1 = the browser's full scale)."""
        if self.state != "run":
            return
        with self.lock:
            if self.fs != fs:
                self.fs = float(fs)
                f = np.fft.rfftfreq(FRAME, 1 / self.fs)
                self.band_bins = [np.nonzero((f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6)))[0] for c in BANDS]
                self.hum_bins = [int(round(h / (self.fs / FRAME))) for h in (50, 100, 150)]
                self.win = np.hanning(FRAME)
                self.wnorm = (self.win ** 2).sum() * self.fs
            x = np.asarray(x, float)
            self.rec.append(x.astype(np.float32))
            self.n += len(x)
            self.peak = max(self.peak, float(np.max(np.abs(x))) if len(x) else 0.0)
            self.clipped += int(np.count_nonzero(np.abs(x) >= CLIP_LEVEL))
            self.buf = np.concatenate((self.buf, x))
            while len(self.buf) >= FRAME:
                fr, self.buf = self.buf[:FRAME], self.buf[FRAME:]
                p = np.abs(np.fft.rfft(fr * self.win)) ** 2 / self.wnorm       # power per Hz (one-sided ×2 below)
                self.rows.append([2 * float(p[b].mean()) if len(b) else 1e-20 for b in self.band_bins])
                self.rms.append(float(np.sqrt(np.mean(fr * fr))))
                self.hum.append([float(p[k]) for k in self.hum_bins] + [float(np.median(p[7:33]))])
            if self.seconds() >= CHECK_S:
                self.state, self.msg = "analyse", "analysing"
        if self.state == "analyse":
            threading.Thread(target=self._finish, name="miccheck", daemon=True).start()

    def _finish(self):
        try:
            res = analyse(self)
            if res["clip_ppm"] > CLIP_PPM and getattr(self, "local", False) and self.rounds < AUTO_ROUNDS:
                by = float(np.clip(res["active_db"] - TARGET_DB, 3, 20)) if res["active_db"] > TARGET_DB else 6.0
                try:
                    import winmic
                    old, new, name = winmic.lower(self.mic, by)
                    with self.lock:
                        self.rounds += 1
                        self.lowered.append(f"{old:+.0f} → {new:+.0f} dB")
                        self._reset()
                        self.state, self.t0 = "run", time.time()
                        self.msg = (f"clipped ({res['clip_ppm']} ppm): {name} lowered in Windows {old:+.0f} → "
                                    f"{new:+.0f} dB, speak again")
                    return
                except OSError as e:
                    res["warn"][0] += f" (could not lower it: {e})"
            lowered = getattr(self, "lowered", None)
            self.audio = np.concatenate(self.rec) if self.rec else np.zeros(0, np.float32)
            self.rec = []
            cfg_fn = getattr(self, "cfg_fn", None)
            if cfg_fn is not None:          # the whole chain: Comp / Clip for SSB, Comp for FM, Treble (micsetup.py)
                import micsetup

                def progress(i, n):
                    self.msg = f"finding Comp / Clip: {i} / {n}"
                bw = None
                try:
                    import bwtest
                    bw = ((bwtest.saved() or {}).get("derived") or {}).get("mic_high")
                except Exception:  # noqa: BLE001  no BW TEST here: the default band
                    pass
                res["setup"] = micsetup.setup(self.audio, self.fs, cfg_fn(), res["eq"], res["mic_db"], progress,
                                              micsetup.band(res["hum_db"], bw))
            with self.lock:
                self.result, self.state = res, "done"
                self.msg = "done: APPLY sets this microphone's EQ, Mic and Comp / Clip / Treble"
                if lowered:
                    self.msg += " (Windows level lowered " + ", ".join(lowered) + ")"
        except ValueError as e:
            with self.lock:
                self.state, self.msg = "error", str(e)

    def status(self):
        return {"state": self.state, "msg": self.msg, "mic": self.mic, "seconds": round(self.seconds(), 1),
                "of": CHECK_S, "result": self.result}


def analyse(c):
    db = lambda v: 10 * np.log10(np.maximum(v, 1e-20))  # noqa: E731
    rms_db = 20 * np.log10(np.maximum(np.array(c.rms), 1e-9))
    if len(rms_db) < 10:
        raise ValueError("too few samples")
    noise = float(np.percentile(rms_db, 10))
    speech = rms_db > max(noise + SPEECH_DB, -65.0)
    speech_s = float(speech.sum() * FRAME / c.fs)
    if speech_s < MIN_SPEECH_S:
        raise ValueError(f"too little speech ({speech_s:.0f} s of {MIN_SPEECH_S:.0f}): speak all the time, closer")
    rows = np.array(c.rows)
    ltas = db(rows[speech].mean(axis=0))
    active = float(10 * np.log10(np.mean(np.array(c.rms)[speech] ** 2)))
    i1k = BANDS.index(1000)
    meas = ltas - ltas[i1k]
    ref = np.array([REF[f] for f in BANDS])
    ref = ref - ref[i1k]
    diff = ref - meas
    fit = [i for i, f in enumerate(BANDS) if FIT_LO <= f <= FIT_HI]
    norm = [i for i, f in enumerate(BANDS) if NORM_LO <= f <= NORM_HI]
    diff = diff - diff[norm].mean()
    gains = fit_eq(c.fs, [BANDS[i] for i in fit], diff[fit])
    eqr = response_db(c.fs, gains, BANDS)
    after = meas + eqr
    after = after - after[i1k]
    hum = np.array(c.hum)[~speech] if (~speech).sum() >= 5 else np.array(c.hum)
    hum_db = float(db(hum[:, :3].mean(axis=0)).max() - db(hum[:, 3].mean()))
    clip_ppm = round(c.clipped / max(c.n, 1) * 1e6)
    warn = []
    if clip_ppm > CLIP_PPM:
        by = max(3, round(active - TARGET_DB)) if active > TARGET_DB else 6
        warn.append(f"clips ({clip_ppm} ppm): lower it in Windows by ~{by} dB")
    if active - noise < 25:
        warn.append(f"noisy: the speech only {active - noise:.0f} dB over the room's noise")
    if hum_db > 20:
        warn.append(f"mains hum {hum_db:.0f} dB over the background (cut by Low, but check the cable / ground)")
    return {"time": time.strftime("%Y-%m-%d %H:%M", time.localtime()), "mic": c.mic, "bands": BANDS,
            "meas": [round(float(v), 1) for v in meas], "ref": [round(float(v), 1) for v in ref],
            "after": [round(float(v), 1) for v in after], "eq": gains, "eq_f": list(EQ_F),
            "mic_db": float(np.clip(round(TARGET_DB - active), -20, 40)), "active_db": round(active, 1),
            "noise_db": round(noise, 1), "peak_db": round(20 * np.log10(max(c.peak, 1e-9)), 1), "clip_ppm": clip_ppm,
            "speech_s": round(speech_s, 1), "hum_db": round(hum_db, 1), "warn": warn}


def proposal(cfg, r, eq=None):
    """The MIC TX settings with a check's result r in them (EQ of its microphone, Mic, and from micsetup Comp / Clip /
    Treble for SSB and Comp / Treble for FM)."""
    if eq is None:
        eq = dict(cfg.get("eq") or {})
        eq[r["mic"]] = r["eq"]
    c = dict(cfg, eq=eq, mic_db=r["mic_db"])
    st = r.get("setup")
    if st:
        c.update(comp_db=float(st["ssb"]["comp_db"]), clip_db=float(st["ssb"]["clip_db"]),
                 treble_db=float(st["ssb"]["treble_db"]), fm_comp_db=float(st["fm"]["comp_db"]),
                 fm_treble_db=float(st["fm"]["treble_db"]))
        if st.get("band"):
            c.update(low_hz=int(st["band"][0]), high_hz=int(st["band"][1]))
    return c


def wav16(x, fs):
    import io
    from scipy.io import wavfile
    b = io.BytesIO()
    wavfile.write(b, int(fs), (np.clip(x, -1, 1) * 32767).astype("<i2"))
    return b.getvalue()


def register(app, mic, same_host):
    """/api/miccheck: GET the state; POST {cmd: start, mic} / {cmd: stop} / {cmd: apply} / {cmd: reset, mic}."""
    from flask import jsonify, request

    @app.route("/api/miccheck", methods=["GET", "POST"])
    def api_miccheck():
        c = mic.check
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            cmd = body.get("cmd")
            try:
                if cmd == "start":
                    from urllib.parse import urlsplit
                    here = request.remote_addr in ("127.0.0.1", "::1", urlsplit(request.host_url).hostname)
                    c.start(str(body.get("mic") or mic.mic_name), local=here)
                elif cmd == "stop":
                    c.stop()
                elif cmd == "apply":
                    r = c.result
                    if not r:
                        raise ValueError("no result to apply")
                    eq = dict(mic.cfg.get("eq") or {})
                    eq[r["mic"]] = r["eq"]
                    mic.set_settings(proposal(mic.cfg, r, eq))
                    r["applied"] = True
                    try:                # the new voice band: the LSB shift centres it in the radio's passband again
                        import bwtest
                        r["lsb_shift"] = bwtest.voice_band(mic.cfg["low_hz"], mic.cfg["high_hz"])
                    except Exception as e:  # noqa: BLE001
                        r["lsb_shift_error"] = str(e)
                    c.msg = (f"applied: EQ for {r['mic'] or 'this microphone'}, Mic {r['mic_db']:+.0f} dB, band "
                             f"{mic.cfg['low_hz']}–{mic.cfg['high_hz']} Hz"
                             + (f", LSB shift {r['lsb_shift']} Hz" if r.get("lsb_shift") else ""))
                elif cmd == "set":
                    name = str(body.get("mic") or mic.mic_name)
                    if not name:
                        raise ValueError("open the microphone first (MIC or TEST)")
                    g = [float(v) for v in body.get("eq") or []]
                    if len(g) != len(EQ_F):
                        raise ValueError(f"eq: {len(EQ_F)} gains")
                    g = [round(float(np.clip(v, -EQ_MAX, EQ_MAX)), 1) for v in g]
                    eq = dict(mic.cfg.get("eq") or {})
                    eq[name] = g
                    mic.set_settings(dict(mic.cfg, eq=eq))
                    r = c.result
                    if r and r["mic"] == name:
                        r["eq"], r["applied"] = g, True
                    c.msg = f"EQ for {name} saved"
                elif cmd == "reset":
                    eq = dict(mic.cfg.get("eq") or {})
                    name = str(body.get("mic") or mic.mic_name)
                    eq.pop(name, None)
                    mic.set_settings(dict(mic.cfg, eq=eq))
                    if c.result and c.result["mic"] == name:
                        c.result["applied"] = True
                    c.msg = "EQ of this microphone off"
                else:
                    raise ValueError(f"unknown command {cmd}")
            except (ValueError, TypeError, OSError) as e:
                return jsonify({"error": str(e)}), 400
        d = c.status()
        d["eq_now"] = (mic.cfg.get("eq") or {}).get(mic.mic_name)
        d["mic_now"] = mic.mic_name
        d["treble_now"] = mic.cfg.get("treble_db", 0.0)
        if d["result"]:                 # every candidate's measures stay here (tests, debugging), not in each poll
            d["result"] = {k: v for k, v in d["result"].items() if k != "setup"}
            st = c.result.get("setup")
            if st:
                d["result"]["setup"] = {k: st.get(k) for k in ("ssb", "fm", "band", "plain_talk_db", "gap_in_db",
                                                               "cpu_s")}
        return jsonify(d)

    @app.route("/api/miccheck/play")
    def api_miccheck_play():
        """The check's recording as WAV: what=mic (as it came, at the processed voice's peak), ssb (a USB receiver
        hears it), fm (an FM receiver); with the proposal until APPLY, after it with the settings in use."""
        from flask import Response
        import micsetup
        c = mic.check
        r, x = c.result, getattr(c, "audio", None)
        if not r or x is None or not len(x):
            return jsonify({"error": "no recording: CHECK first"}), 404
        what = request.args.get("what", "usb")
        if what not in ("mic", "usb", "lsb", "ssb", "fm"):
            return jsonify({"error": "what = mic, usb, lsb or fm"}), 400
        cfg = mic.cfg if r.get("applied") else proposal(mic.cfg, r)
        curve = shift = None
        try:                            # the radio's measured passband (BW TEST), the LSB shift for this voice band
            import bwtest
            bw = bwtest.saved()
            if bw and bw.get("curve"):
                curve = bw["curve"]
                shift = bwtest.derive(bw["lo"], bw["hi"], (cfg["low_hz"], cfg["high_hz"]))["lsb_shift"]
        except Exception:  # noqa: BLE001  without BW TEST: the processor alone
            pass
        y = micsetup.playback(x, c.fs, cfg, (cfg.get("eq") or {}).get(r["mic"]), what, curve, shift)
        return Response(wav16(y, c.fs), mimetype="audio/wav", headers={"Cache-Control": "no-store"})
