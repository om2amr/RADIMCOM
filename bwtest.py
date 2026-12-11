"""BW TEST (SETTINGS › FT-897): the FT-897's TX passband for the DATA audio, measured on the air, and what follows from it.

The VFO holding the radio runs the test (BwTest.run, its own thread):
  1. MIC TX is armed through TUNE (mictx.MicTx.tune with a source): the radio goes to DIG; the radio's dial is read.
  2. The receiving VFO (any VFO whose dongle covers the radio's frequency, chosen on the page) keeps its raw IQ in RAM
     (Capture, fed by app.py on_raw); after LISTEN_S the channel (dial + 100..3000 Hz) is checked: a signal more than
     BUSY_DB over the channel's median refuses the test (someone is there).
  3. PTT (rigfollow, with its band check and HIGH SWR guard) for at most TX_MAX_S: LEAD_S of silence, then a linear sweep
     F0 -> F1 Hz in SWEEP_S at the TONE level, sent to the DATA input as it is (USB orientation, also in LSB).
  4. The receiving VFO finds the sweep in its IQ (the strongest bin above the dial, frame by frame), the level per
     STEP_HZ, 0 dB = the best; the passband = the -3 dB edges around 1 kHz.
  5. Saved in data\\bwtest.json and applied: the LSB shift of MIC TX (the voice band low_hz..high_hz centred in the
     radio's passband), the FT8 TX range (the signal inside the -3 dB edges; chosen by itself 100 Hz inside that) and
     MIC TX high_hz (USB sends the voice as it is: not above the upper edge). Every VFO applies the saved result when it
     starts (apply_saved).

Measured with a sweep by hand 2026-12-11 (VFO A, 7176.4 and 7191.8 kHz): flat ±1.5 dB 100-2600 Hz, -3.5 dB at 2700.
Cost: nothing while no test runs (Capture.feed returns at once). A test: ~4 MB/s of raw IQ in RAM for ~6 s (~25 MB at
2 MS/s, freed after), then ~1-2 s of one core for the analysis, once.
"""
import json
import math
import os
import re
import threading
import time
import urllib.request

import numpy as np
from scipy.signal import butter, sosfilt, sosfilt_zi

import ft8tx
import rigfollow

RESULT_FILE = "bwtest.json"
F0, F1 = 100.0, 3300.0
LEAD_S, SWEEP_S, TAIL_S = 0.3, 3.4, 0.4
TX_MAX_S = 4.5          # hard limit of the transmission
LISTEN_S = 1.0          # the channel is listened to this long before keying
BUSY_DB = 12.0          # a bin of the channel's mean spectrum this much over its median: busy (quiet ~6 dB, seen 18-40)
CAPTURE_MAX_S = 9.0     # the capture stops by itself after this (a lost test does not fill the RAM)
STEP_HZ = 50
FS_OUT = 16000.0        # the analysis rate
MIN_SNR_DB = 20.0       # the sweep must stand this far over the floor, else it was not heard
VOICE_DEF = (300, 2700)
CLIP_PPM = 100          # the sweep made the receiver clip this much more than the band did: overloaded, not applied
TONE_LEVEL = 0.8       # = mictx.TONE_PEAK: the peak of TUNE / TONE (full PO at the station's levels)


def sweep_source(fs, level):
    """src(n) for mictx.MicTx.tune: LEAD_S of silence (the radio keys), the sweep F0 -> F1 in SWEEP_S, then silence;
    .done when sent. No steady tone: its narrow spectrum stood ~1.3 dB over the sweep's and set the curve's 0 dB
    (seen 2026-12-11 with a 1 kHz lead)."""
    st = {"k": 0, "phi": 0.0}
    total = int((LEAD_S + SWEEP_S) * fs)

    def src(n):
        k = st["k"] + np.arange(n)
        t = k / fs
        f = F0 + (F1 - F0) * np.clip(t - LEAD_S, 0, SWEEP_S) / SWEEP_S
        ph = st["phi"] + np.cumsum(2 * np.pi * f / fs)
        st["phi"] = float(ph[-1] % (2 * np.pi)) if n else st["phi"]
        st["k"] += n
        y = level * np.sin(ph)
        y[(t < LEAD_S) | (k >= total)] = 0.0
        src.done = st["k"] >= total
        return y
    src.done = False
    return src


# ---------- the receiving side (every VFO) ----------
class Capture:
    def __init__(self):
        self.lock = threading.Lock()
        self.on = False
        self.blocks = []        # (arrival time, data, fs, centre Hz)
        self.t0 = 0.0

    def start(self):
        with self.lock:
            self.blocks = []
            self.t0 = time.time()
            self.on = True

    def stop(self):
        with self.lock:
            self.on = False
            b, self.blocks = self.blocks, []
        return b

    def feed(self, raw, fs, center_hz):
        if not self.on:
            return
        if time.time() - self.t0 > CAPTURE_MAX_S:
            self.on = False
            return
        data = np.array(raw, copy=True)
        with self.lock:
            if self.on:
                self.blocks.append((time.time(), data, float(fs), float(center_hz)))

    def snapshot(self):
        with self.lock:
            return list(self.blocks)


def _baseband(blocks, dial_hz):
    """Raw blocks -> (complex baseband at ~FS_OUT with the dial at 0 Hz, its rate, the time of its first sample)."""
    if not blocks:
        raise ValueError("no samples from the receiver")
    fs, center = blocks[0][2], blocks[0][3]
    if any(b[2] != fs or b[3] != center for b in blocks):
        raise ValueError("the receiver was retuned during the test")
    off = dial_hz - center
    if abs(off) > fs / 2 - 8000:
        raise ValueError(f"the receiver ({center / 1e6:.3f} MHz ±{fs / 2e6:.2f}) does not cover {dial_hz / 1e6:.4f} MHz")
    d1 = max(1, int(fs // 128000))                  # first stage to ~128-256 kHz, block by block
    sos1 = butter(6, 8000, fs=fs, output="sos")
    zi = sosfilt_zi(sos1).astype(complex) * 0
    k, out = 0, []
    n0 = len(blocks[0][1]) // 2 if blocks[0][1].dtype == np.uint8 else len(blocks[0][1])
    t_first = blocks[0][0] - n0 / fs
    for _, data, _, _ in blocks:
        if data.dtype == np.uint8:
            x = (data[0::2].astype(np.float32) - 127.5) + 1j * (data[1::2].astype(np.float32) - 127.5)
            x /= 127.5
        else:
            x = data.astype(np.complex64)
        x = x * np.exp(-2j * np.pi * off / fs * (k + np.arange(len(x))))
        y, zi = sosfilt(sos1, x, zi=zi)
        out.append(y[(-k) % d1::d1].astype(np.complex64))     # every d1-th sample of the whole stream
        k += len(x)
    bb = np.concatenate(out)
    fs1 = fs / d1
    d2 = max(1, int(round(fs1 / FS_OUT)))
    bb = sosfilt(butter(8, 6000, fs=fs1, output="sos"), bb)[::d2]
    return bb, fs1 / d2, t_first


def clip_ppm(blocks, t_from=None, t_to=None):
    """Clipped samples of the dongle (RTL: bytes 0 / 255; else |x| >= 0.999) in blocks that arrived between t_from and
    t_to: ppm of the samples. An overloaded receiver flattens the curve (its strong parts compressed)."""
    n = bad = 0
    for t, data, _, _ in blocks:
        if (t_from is not None and t < t_from) or (t_to is not None and t > t_to):
            continue
        if data.dtype == np.uint8:
            bad += int(np.count_nonzero((data == 0) | (data == 255)))
            n += len(data)
        else:
            bad += int(np.count_nonzero(np.abs(data) >= 0.999))
            n += len(data)
    return round(bad / n * 1e6) if n else 0


def _frames(bb, fs, n=1024):
    win = np.hanning(n)
    hop = n // 4
    freqs = np.fft.fftfreq(n, 1 / fs)
    for i in range(0, len(bb) - n, hop):
        yield i / fs, freqs, np.abs(np.fft.fft(bb[i:i + n] * win)) ** 2


def busy_db(blocks, dial_hz):
    """How far the strongest bin of the channel dial + 100..3000 Hz (mean spectrum) stands over the channel's median."""
    bb, fs, _ = _baseband(blocks, dial_hz)
    p, freqs = None, None
    for _, freqs, f in _frames(bb, fs):
        p = f if p is None else p + f
    if p is None:
        raise ValueError("too few samples to check the channel")
    m = (freqs > 100) & (freqs < 3000)
    db = 10 * np.log10(p[m] + 1e-20)
    return round(float(db.max() - np.median(db)), 1)


def analyse(blocks, dial_hz, t_key):
    """The sweep heard after t_key -> {"curve": [[Hz, dB]...], "lo": Hz, "hi": Hz, "snr_db"}; dB 0 = the best."""
    bb, fs, t_first = _baseband(blocks, dial_hz)
    rows = []
    for t, freqs, p in _frames(bb, fs):
        if t_first + t < t_key - 0.2:
            continue
        m = (freqs > 50) & (freqs < F1 + 200)
        k = int(np.argmax(np.where(m, p, 0)))
        rows.append((freqs[k], 10 * np.log10(p[k] + 1e-20), 10 * np.log10(np.median(p[m]) + 1e-20)))
    if not rows:
        raise ValueError("nothing received after the key")
    r = np.array(rows)
    best = r[:, 1].max()
    snr = float(best - np.median(r[:, 2]))
    if snr < MIN_SNR_DB:
        raise ValueError(f"the sweep was not heard ({snr:.0f} dB over the floor): another receiver or antenna?")
    curve = []
    for f in np.arange(F0, F1 + 1, STEP_HZ):
        sel = np.abs(r[:, 0] - f) <= STEP_HZ / 2
        if sel.any():
            curve.append([int(f), round(float(r[sel, 1].max() - best), 1)])
    lo, hi = edges(curve)
    return {"curve": curve, "lo": lo, "hi": hi, "snr_db": round(snr, 1),
            "clip_before": clip_ppm(blocks, t_to=t_key), "clip_tx": clip_ppm(blocks, t_from=t_key + LEAD_S)}


def overloaded(r):
    """The receiver was overloaded by the sweep: it clipped clearly more while the radio sent than before."""
    return r["clip_tx"] > max(CLIP_PPM, 2 * r["clip_before"] + CLIP_PPM)


def edges(curve, db=-3.0):
    """The -3 dB edges of the passband around 1 kHz (the first step that falls under db, out from 1 kHz)."""
    pts = {f: v for f, v in curve}
    fs = sorted(pts)
    if not fs:
        raise ValueError("no curve")
    c = min(fs, key=lambda f: abs(f - 1000))
    lo = hi = c
    while True:
        nxt = [f for f in fs if f < lo]
        if not nxt or pts[nxt[-1]] < db:
            break
        lo = nxt[-1]
    while True:
        nxt = [f for f in fs if f > hi]
        if not nxt or pts[nxt[0]] < db:
            break
        hi = nxt[0]
    return lo, hi


def derive(lo, hi, voice=VOICE_DEF):
    """What follows from the radio's passband lo..hi (Hz of the DATA audio)."""
    vlo, vhi = voice
    shift = int(((lo + hi) / 2 + (vlo + vhi) / 2) // 50 * 50)      # the voice band centred in the radio's passband
    tx_lo = int(max(ft8tx.F_MIN, math.ceil(lo / 10) * 10))
    tx_hi = int(max(tx_lo + 500, hi // 10 * 10 - 50))                # the 50 Hz signal ends at the upper edge
    return {"lsb_shift": shift, "ft8_tx": [tx_lo, tx_hi], "ft8_auto": [tx_lo, max(tx_lo + 400, tx_hi - 100)],
            "mic_high": int(hi // 50 * 50)}


def apply(res):
    """The result into the running modules (this VFO's process)."""
    d = res.get("derived") or {}
    if d.get("lsb_shift"):
        rigfollow.LSB_SHIFT_HZ = int(d["lsb_shift"])
        rigfollow.VOICE_MAP["LSB"] = ("DIG", -rigfollow.LSB_SHIFT_HZ)
    if d.get("ft8_tx"):
        ft8tx.TX_MIN, ft8tx.TX_MAX = (float(v) for v in d["ft8_tx"])
    if d.get("ft8_auto"):
        ft8tx.TX_AUTO_MIN, ft8tx.TX_AUTO_MAX = (float(v) for v in d["ft8_auto"])


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


PATH = None             # data\bwtest.json of this process (set by apply_saved at the start)


def saved():
    """The saved result, or None."""
    return load(PATH) if PATH else None


def voice_band(low, high):
    """MIC TX's voice band changed (MIC CHECK): the LSB shift centres it in the measured passband again, saved and
    applied. Returns the new shift, None without a measurement."""
    res = saved()
    if not res or not res.get("lo") or not res.get("hi"):
        return None
    res["derived"] = derive(res["lo"], res["hi"], (low, high))
    with open(PATH + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    os.replace(PATH + ".tmp", PATH)
    apply(res)
    return res["derived"]["lsb_shift"]


def apply_saved(path):
    global PATH
    PATH = path
    res = load(path)
    if res:
        try:
            apply(res)
        except (TypeError, ValueError) as e:
            print(f"BW TEST: {path} not applied: {e}", flush=True)


# ---------- the transmitting side (the VFO holding the radio) ----------
class BwTest:
    def __init__(self, path, follow, mic, capture, vfo_name, ports):
        self.path, self.follow, self.mic, self.capture = path, follow, mic, capture
        self.vfo_name, self.ports = vfo_name, ports         # ports: {VFO name: HTTP port} of the station
        self.state, self.msg = "idle", ""
        self.abort = threading.Event()
        self.thread = None

    def status(self):
        return {"state": self.state, "msg": self.msg, "result": load(self.path), "vfo": self.vfo_name,
                "vfos": sorted(self.ports) or [self.vfo_name], "here": self.follow.holds(),
                "lsb_shift": rigfollow.LSB_SHIFT_HZ, "ft8_tx": [ft8tx.TX_MIN, ft8tx.TX_MAX],
                "ft8_auto": [ft8tx.TX_AUTO_MIN, ft8tx.TX_AUTO_MAX]}

    def start(self, rx):
        if self.thread is not None and self.thread.is_alive():
            raise ValueError("a test is running")
        if not self.follow.holds():
            raise ValueError("this VFO does not hold the FT-897")
        if self.follow.cfg.get("ptt", "off") == "off":
            raise ValueError("PTT is OFF (SETTINGS › FT-897)")
        mode = self.follow.get_vfo()[1]
        if mode not in ("USB", "LSB"):
            raise ValueError(f"the VFO must be in USB or LSB (it is {mode})")
        if self.follow.transmitting() or self.mic.tuning or self.mic.session is not None:
            raise ValueError("the radio is transmitting")
        if rx not in (self.ports or {self.vfo_name: None}):
            raise ValueError(f"no VFO {rx}")
        self.abort.clear()
        self.state, self.msg = "start", "arming MIC TX"
        self.thread = threading.Thread(target=self._run, args=(rx,), name="bwtest", daemon=True)
        self.thread.start()

    def stop(self):
        self.abort.set()
        try:
            self.follow.ptt(False)
        except (ValueError, RuntimeError, OSError):
            pass

    # the receiving VFO: this process, or another one over HTTP
    def _rx(self, rx, body):
        if rx == self.vfo_name or not self.ports.get(rx):
            return rx_command(self.capture, body)
        req = urllib.request.Request(f"http://127.0.0.1:{self.ports[rx]}/api/bwtest/rx", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            d = json.loads(e.read().decode() or "{}")
        except OSError as e:
            raise ValueError(f"VFO {rx} does not answer: {e}") from e
        if d.get("error"):
            raise ValueError(f"VFO {rx}: {d['error']}")
        return d

    def _run(self, rx):
        f = self.follow
        keyed = False
        try:
            self.mic.tune(True, src=lambda n: np.zeros(n))    # arms MIC TX (the radio to DIG); silent until keyed
            if not self.mic.rate_in:
                raise ValueError("MIC TX could not be armed (sound card)")
            src = sweep_source(self.mic.rate_in, TONE_LEVEL)    # at the card's real rate
            self.mic._tune_src = src
            end = time.time() + 4.0
            while f.sent[1] != "DIG" and time.time() < end and not self.abort.is_set():
                time.sleep(0.1)
            if f.sent[1] != "DIG":
                raise ValueError("the radio did not go to DIG")
            dial = float(f.sent[0])
            self.state, self.msg = "listen", f"listening on {dial / 1e6:.4f} MHz (DIG)"
            self._rx(rx, {"cmd": "start", "hz": dial})
            time.sleep(LISTEN_S)
            b = self._rx(rx, {"cmd": "busy", "hz": dial})["busy_db"]
            if b > BUSY_DB:
                raise ValueError(f"the channel is busy (a signal {b:.0f} dB over its floor): choose a free frequency")
            if self.abort.is_set():
                raise ValueError("stopped")
            self.state, self.msg = "tx", "transmitting the sweep"
            t_key = time.time()
            while time.time() - t_key < TX_MAX_S and not self.abort.is_set():
                try:
                    f.ptt(True)
                    keyed = True
                except ValueError as e:
                    if keyed or time.time() - t_key > 3.0 or not re.search(r"being switched|not known", str(e)):
                        raise
                if keyed and src.done:
                    if not hasattr(src, "t_done"):
                        src.t_done = time.time()
                    if time.time() - src.t_done > TAIL_S:
                        break
                time.sleep(0.25)
            f.ptt(False)
            secs = time.time() - t_key
            if self.abort.is_set():
                raise ValueError("stopped")
            if not src.done:
                raise ValueError("the sweep did not go out whole (the radio did not transmit?)")
            self.state, self.msg = "analyse", f"transmitted {secs:.1f} s, analysing"
            time.sleep(0.3)
            r = self._rx(rx, {"cmd": "result", "hz": dial, "t_key": t_key})
            if overloaded(r):
                raise ValueError(f"VFO {rx} was overloaded by the sweep (clipped {r['clip_tx']} ppm, before "
                                 f"{r['clip_before']} ppm): a dummy load, less power or less gain of that VFO; "
                                 f"not applied")
            voice = (self.mic.cfg.get("low_hz", VOICE_DEF[0]), self.mic.cfg.get("high_hz", VOICE_DEF[1]))
            res = {"time": time.strftime("%Y-%m-%d %H:%M", time.localtime()), "rx": rx, "hz": dial,
                   "vfo_mode": f.get_vfo()[1], "tx_s": round(secs, 2), "curve": r["curve"], "lo": r["lo"],
                   "hi": r["hi"], "snr_db": r["snr_db"], "clip_before": r["clip_before"], "clip_tx": r["clip_tx"],
                   "derived": derive(r["lo"], r["hi"], voice)}
            self._save(res)
            apply(res)
            hi = res["derived"]["mic_high"]
            if self.mic.cfg.get("high_hz", 0) > hi:
                self.mic.set_settings(dict(self.mic.cfg, high_hz=hi))
            d = res["derived"]
            self.state, self.msg = "done", (f"passband {r['lo']}–{r['hi']} Hz; LSB shift {d['lsb_shift']} Hz, "
                                            f"FT8 TX {d['ft8_tx'][0]}–{d['ft8_tx'][1]} Hz")
        except Exception as e:  # noqa: BLE001
            self.state, self.msg = "error", str(e)
        finally:
            try:
                f.ptt(False)
            except Exception:  # noqa: BLE001
                pass
            self.mic.tune(False)
            self.mic._tune_src = None
            try:
                self._rx(rx, {"cmd": "stop"})
            except Exception:  # noqa: BLE001
                pass

    def _save(self, res):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
        os.replace(tmp, self.path)


def rx_command(capture, body):
    cmd = body.get("cmd")
    if cmd == "start":
        capture.start()
        return {"ok": True}
    if cmd == "stop":
        capture.stop()
        return {"ok": True}
    hz = float(body.get("hz") or 0)
    if cmd == "busy":
        return {"busy_db": busy_db(capture.snapshot(), hz)}
    if cmd == "result":
        return analyse(capture.stop(), hz, float(body.get("t_key") or 0))
    raise ValueError(f"unknown command {cmd}")


def register(app, test, capture, same_host):
    """/api/bwtest: GET the state and the saved result; POST {cmd: run, rx} / {cmd: stop}.
    /api/bwtest/rx: POST the receiving side's commands (start, busy, result, stop), from this station only."""
    from flask import jsonify, request

    @app.route("/api/bwtest", methods=["GET", "POST"])
    def api_bwtest():
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            try:
                if body.get("cmd") == "stop":
                    test.stop()
                else:
                    test.start(str(body.get("rx") or test.vfo_name))
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
        return jsonify(test.status())

    @app.route("/api/bwtest/rx", methods=["POST"])
    def api_bwtest_rx():
        if not same_host(request):
            return jsonify({"error": "accepted only from this station"}), 403
        try:
            return jsonify(rx_command(capture, request.get_json(force=True, silent=True) or {}))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
