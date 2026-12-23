"""MULTIWATCH: more demodulators inside the band of one VFO.

Ctrl+click in the spectrum or waterfall adds a demodulator on that frequency (Ctrl+click near one removes it), up to
MAX per VFO. They all use the mode and bandwidth of the VFO's own (first) demodulator and follow it when it changes.
Each has its own channel filter, squelch (with the level of the first one) and the whole audio processing of the VFO:
ALC, NTH, NF, DNR, HUM, TNF, APF, SAM, AFI, LPF / HPF. Decoders, recordings for decoders, the scanner, the tone squelch
and BIN stay on the first demodulator only.

NF, DNR, HUM and NTH EXP are costly (up to ~8 % of a core per demodulator with all of them): when MULTIWATCH takes more
than LOAD_MAX of the block time, the demodulators with the highest numbers go without them (_shed).

ATU (with the VFO's ATU key on, in AM, LSB, USB and CW): a demodulator added or dragged listens to its own channel as
the first one does (autotune.py, the same estimators and times) and moves onto the carrier it finds. One short FFT
analysis per added / moved demodulator, nothing while none listens.

Cost: one FFT of the whole dongle block (overlap-save, the same method as the MULTI mode of sonde.py) is shared by all
added demodulators; each of them takes only the bins around its frequency with a small inverse FFT (4096 points at
1.536 MS/s) and runs the usual Channel at fs / DECIM. Nothing runs while MULTIWATCH is off or has no demodulator.

The audio of all demodulators, the first one included, is placed in the stereo field where it is in the spectrum shown
now (the left edge of the section on the left, the right edge on the right, outside it at the edge; a zoom or a pan of
the section moves them, ramped over one block) and mixed into the one stereo stream the VFO sends anyway.

Settings in cfg["mw"]: {"on": bool, "ch": [{"id": int, "hz": float, "mute": bool}], "solo": None | "main" | hz}; the
browser shows id + 1 as the number (the first demodulator is 1), "ch" is in the order of the ids.
"""

import math
import time

import numpy as np
import scipy.fft as sfft

import autotune
import sdr

MAX = 32                     # demodulators added to one VFO (besides the first one)
MODES = ("FM", "AM", "LSB", "USB", "CW")   # narrow modes only: WFM and wide FM are demodulated from the full rate
DELAY = 4096                 # input samples: delay that makes the channel filter causal (a multiple of DECIM)
PAN = 0.9                    # the outermost demodulators sit at ±PAN (1 = fully in one ear)
NEAR_MIN_HZ = 500.0          # a click this close (or within half the bandwidth) hits an existing demodulator
LOAD_MAX = 0.5               # share of the block time MULTIWATCH may take before demodulators lose NF, DNR, HUM, EXP
LOAD_OVER = 1.0              # … once the time over it adds up to this many blocks (a short peak drains away again)
NORM_SMOOTH = 0.3            # how fast the mix level follows the number of open squelches (per block)


def _pan_gains(p):
    """(left, right) for a position p in −1 … +1: 1 / 1 in the middle, 1 / 0 at the edge (no level dip in the middle)."""
    a = (p + 1) * math.pi / 4
    return min(1.0, math.sqrt(2) * math.cos(a)), min(1.0, math.sqrt(2) * math.sin(a))


class _Channelizer:
    """One FFT of the previous + the current block (2·S samples, overlap-save); a channel takes the bins of
    ±rate/2 around it (rate = fs / DECIM), flat up to `pass_hz`, tapered to rate/2, delayed by a linear phase so the
    filter is causal, and an inverse FFT of 2·S / DECIM points gives its S / DECIM samples of the current block.
    Channel centres are on even bins, so the frames join without a phase step."""

    def __init__(self, fs, block, pass_hz):
        self.key = (fs, block, pass_hz)
        self.fs, self.S = fs, block
        self.N = 2 * block
        self.M = self.N // sdr.DECIM
        rate = fs / sdr.DECIM
        f = (np.arange(self.M) - self.M // 2) * fs / self.N
        a = np.clip((np.abs(f) - pass_hz) / max(rate / 2 - pass_hz, 1.0), 0, 1)
        self.h = (0.5 * (1 + np.cos(np.pi * a)) * np.exp(-2j * np.pi * (np.arange(self.M) - self.M // 2) * DELAY / self.N)
                  * (self.M / self.N)).astype(np.complex64)
        self.prev = np.zeros(block, np.complex64)
        self.X = None

    def frame(self, cur):
        self.X = sfft.fft(np.concatenate((self.prev, cur)))
        self.prev = cur

    def bin_of(self, offset_hz):
        return 2 * int(round(offset_hz / self.fs * self.N / 2))

    def channel(self, k):
        idx = (k + np.arange(-(self.M // 2), self.M - self.M // 2)) % self.N
        y = sfft.ifft(sfft.ifftshift(self.X[idx] * self.h))
        return y[self.M // 2:].astype(np.complex64)


class _Demod:
    """One added demodulator: its frequency, Channel, squelch state and the fine shift from its even bin."""

    def __init__(self, ident, hz, fs):
        self.id = ident
        self.hz = float(hz)
        self.chan = sdr.Channel(fs / sdr.DECIM)
        self.open, self.hang, self.gain = False, 0, 0.0
        self.db = -150.0
        self.inband = False
        self.phase = 0.0
        self.rot = None              # (step, rotation over one block) of the fine shift
        self.afi, self.lpf, self.hpf = sdr.FreqInverter(), sdr.SharpLowpass(), sdr.PassFilter("highpass")
        self.atu = None              # autotune.AutoTune of this demodulator (made at its first ATU job)


class MultiWatch:
    def __init__(self, rx):
        self.rx = rx
        self.atu_want = {}           # id -> the Hz a drag started from (None for a click): an ATU job to start
        self.atu_done = []           # (id, old Hz, new Hz) from the ATU threads, applied in the receiver thread
        self.chz = None
        self.demods = []
        self.fs = None
        self.norm = 1.0
        self.ms = 0.0                # measured time per block (EMA), ms
        self.blk_ms = 0.0
        self.running = False
        self.pans = {}
        self.gains = {}              # "main" / id -> (left, right) of the last block: a pan change is ramped, no click
        self.last = None
        self.full, self.full_key, self.over = MAX, None, 0.0   # so many demodulators get NF, DNR, HUM and EXP (_shed)
        ch = self.cfg()["ch"]
        ch.sort(key=lambda d: d["id"])
        for i, d in enumerate(ch, 1):            # the gaps left by removed ones are closed at the start only
            d["id"] = i

    # --- settings (applied in the receiver thread, from Receiver._apply_pending) ---

    def cfg(self):
        m = self.rx.cfg.setdefault("mw", {})
        m.setdefault("on", False)
        m.setdefault("ch", [])
        m.setdefault("solo", None)
        for d in m["ch"]:
            if "id" not in d:                # a stable id: a drag (mw_move) finds its demodulator while the Hz change
                d["id"] = self._next_id(m)
        return m

    @staticmethod
    def _next_id(m):
        """The lowest free id: the others keep their number, a new one fills the gap of a removed one."""
        used = {d.get("id") for d in m["ch"]}
        return next(i for i in range(1, len(used) + 2) if i not in used)

    def _near(self, hz):
        c = self.rx.cfg
        tol = max(float(c.get("bandwidth", {}).get(c["mode"], 3000)) / 2, NEAR_MIN_HZ)
        best = None
        for d in self.cfg()["ch"]:
            dist = abs(d["hz"] - hz)
            if dist <= tol and (best is None or dist < abs(best["hz"] - hz)):
                best = d
        return best, tol

    def apply(self, changes):
        if not any(k.startswith("mw_") for k in changes):
            return
        m = self.cfg()
        if "mw_on" in changes:
            m["on"] = bool(changes["mw_on"])
        if "mw_click" in changes:
            hz = float(changes["mw_click"])
            near, tol = self._near(hz)
            if near is not None:
                m["ch"].remove(near)
                if m["solo"] == near["hz"]:
                    m["solo"] = None
            elif len(m["ch"]) < MAX and abs(hz - self.rx.cfg["tune_hz"]) > tol:
                i = self._next_id(m)
                m["ch"].append({"hz": hz, "mute": False, "id": i})
                m["ch"].sort(key=lambda d: d["id"])
                m["on"] = True
                self.atu_want[i] = None
        if "mw_add" in changes:                      # Ctrl+MW key: the memories shown in the spectrum, added only
            for hz in changes["mw_add"]:
                near, tol = self._near(hz)
                if near is not None or abs(hz - self.rx.cfg["tune_hz"]) <= tol:
                    continue
                if len(m["ch"]) >= MAX:
                    break
                i = self._next_id(m)
                m["ch"].append({"hz": hz, "mute": False, "id": i})
                self.atu_want[i] = None
            m["ch"].sort(key=lambda d: d["id"])
            m["on"] = True
        if "mw_move" in changes:                    # dragged in the spectrum: the same demodulator, another frequency
            mv = changes["mw_move"]
            d = next((x for x in m["ch"] if x["id"] == mv["id"]), None)
            if d is not None:
                self._move(m, d, mv["hz"])
                self.atu_want[d["id"]] = mv.get("from")
        if changes.get("mw_atu"):                    # ATU results (from its threads, through Receiver.update)
            while self.atu_done:
                i, old, new = self.atu_done.pop(0)
                d = next((x for x in m["ch"] if x["id"] == i and x["hz"] == old), None)
                if d is None:                        # removed or moved meanwhile: the result is old
                    continue
                near, _ = self._near(new)
                if abs(new - self.rx.cfg["tune_hz"]) < autotune.LEFT_HZ or (near is not None and near is not d
                                                                           and abs(near["hz"] - new) < autotune.LEFT_HZ):
                    continue                         # the carrier of the first or another demodulator: stay
                self._move(m, d, float(new))
        if "mw_mute" in changes:
            near, _ = self._near(float(changes["mw_mute"]))
            if near is not None:
                near["mute"] = not near["mute"]
        if "mw_solo" in changes:
            v = changes["mw_solo"]
            if v is None or v == "main":
                m["solo"] = v
            else:
                near, _ = self._near(float(v))
                m["solo"] = near["hz"] if near is not None else None
        if changes.get("mw_clear"):
            m["ch"], m["solo"] = [], None

    @staticmethod
    def _move(m, d, hz):
        if m["solo"] == d["hz"]:
            m["solo"] = hz
        d["hz"] = hz

    def _atu_result(self, ident, old, new):
        """AutoTune.done of a demodulator (its analysis thread): handed to the receiver thread."""
        self.atu_done.append((ident, old, new))
        self.rx.update({"mw_atu": True})

    def _atu_jobs(self, mode, center):
        """Starts the wanted ATU jobs (ATU key on, a mode it knows), cancels the running ones when ATU is off."""
        on = bool(self.rx.cfg.get("autotune")) and mode in autotune.MODES
        want, self.atu_want = self.atu_want, {}
        for d in self.demods:
            if not on:
                if d.atu is not None and d.atu.active:
                    d.atu.cancel()
                continue
            if d.id in want:
                if d.atu is None:
                    d.atu = autotune.AutoTune(lambda old, new, i=d.id: self._atu_result(i, old, new))
                d.atu.start(mode, d.hz, center, want[d.id])

    def _sync(self, fs):
        """The demodulators to the list in the settings (kept where the frequency stays, new ones created)."""
        want = [(d["id"], d["hz"]) for d in self.cfg()["ch"]]
        if fs != self.fs:
            self.fs, self.demods = fs, []
        if [(d.id, d.hz) for d in self.demods] != want:
            old = {d.id: d for d in self.demods}     # a moved one keeps its Channel (AGC, squelch): no gap while dragging
            self.demods = []
            for i, hz in want:
                d = old.get(i) or _Demod(i, hz, fs)
                d.hz = float(hz)
                self.demods.append(d)

    # --- the audio path (Receiver._loop, once a block) ---

    def active(self, mode, bw):
        m = self.cfg()
        return bool(m["on"] and m["ch"]) and mode in MODES and not (mode == "FM" and bw > sdr.FM_NARROW_MAX)

    def holds(self):
        """Demodulators are set, so the dongle must stay where it is (the MW key alone, without one, holds nothing)."""
        m = self.cfg()
        return bool(m["on"] and m["ch"])

    def _idle(self):
        if self.running or self.chz is not None:
            self.running, self.chz, self.demods, self.fs = False, None, [], None
            self.ms, self.norm = 0.0, 1.0
        self.atu_want = {}

    def _shed(self, key, load):
        """Overload guard: load = the share of the block time the last block took. Over LOAD_MAX, fewer demodulators
        get the costly processing; all get it again after a change of the keys, the mode or the list (key)."""
        if key != self.full_key:
            self.full, self.full_key, self.over = MAX, key, 0.0
            return                                   # the first block with a change also sets the filters up
        self.over = max(0.0, self.over + load - LOAD_MAX)
        if self.over > LOAD_OVER and self.full and any(key[0]):
            now = min(self.full, len(self.demods))
            self.full, self.over = min(now - 1, int(now * LOAD_MAX / max(load, LOAD_MAX))), 0.0

    def _gate(self, d, sub_db, level, n):
        """The squelch of an added demodulator: as the first one's (per part of a block, 2 dB hysteresis, hang),
        returns the smooth gain envelope over the block."""
        parts = len(sub_db)
        g = np.ones(parts, np.float32)
        if level <= sdr.SQUELCH_OFF:
            d.open, d.hang = True, 0
        else:
            part_s = n / parts / (self.fs / sdr.DECIM)
            hang = max(1, int(round(sdr.SQUELCH_HANG_S / part_s)))
            for i, p in enumerate(sub_db):
                if p > level + (-2 if d.open else 2):
                    d.open, d.hang = True, hang
                elif d.hang > 0:
                    d.hang -= 1
                else:
                    d.open = False
                g[i] = 1.0 if d.open else 0.0
        start = np.concatenate(([d.gain], g[:-1])).astype(np.float32)
        d.gain = float(g[-1])
        if start.min() == 1.0 and g.min() == 1.0:
            return None
        t = np.arange(n // parts, dtype=np.float32) / (n // parts)
        return (start[:, None] + (g - start)[:, None] * t).ravel()

    def _view(self, fs, c):
        """(low edge Hz, span Hz) of the spectrum / waterfall section shown now (Receiver's view, set while it makes
        the waterfall row); before the first row, the section around the tuned frequency."""
        rx = self.rx
        zoom = sdr.zoom_of(c)
        span = fs / zoom
        start, key = getattr(rx, "view_start", None), getattr(rx, "view_key", None)
        if start is not None and key == (zoom, c["center_hz"]):
            return c["center_hz"] - fs / 2 + start * fs / sdr.WF_FFT, span
        lo = c["center_hz"] - fs / 2
        return min(max(c["tune_hz"] - span / 2, lo), lo + fs - span), span

    def _mix(self, out, a, key, gains, pan):
        """Adds mono `a` into the stereo `out` at `pan`; a change from the last block is ramped over the block."""
        gl, gr = _pan_gains(pan)
        gains[key] = (gl, gr)
        pl, pr = self.gains.get(key, (gl, gr))
        if abs(pl - gl) < 1e-3 and abs(pr - gr) < 1e-3:
            out[:, 0] += a * gl
            out[:, 1] += a * gr
            return
        t = np.linspace(0, 1, len(a), endpoint=False, dtype=np.float32)
        out[:, 0] += a * (pl + (gl - pl) * t)
        out[:, 1] += a * (pr + (gr - pr) * t)

    def process(self, iq, audio, mode, bw, cal, main_open):
        """iq: the dongle block (after NB); audio: the first demodulator's final audio (mono or stereo).
        Returns the audio to send: unchanged while MULTIWATCH is off, else the stereo mix of all demodulators."""
        rx = self.rx
        self.last = None                         # (first audio, [(id, Hz, audio)]) of this block for REC SQ (rec_parts)
        if not self.active(mode, bw) or rx.scan.on or rx.out_of_band:
            self._idle()
            return audio
        t0 = time.perf_counter()
        fs, S = rx.fs, len(iq)
        self.running = True
        self._sync(fs)
        if S % sdr.DECIM:
            return audio
        key = (fs, S, rx.dec_cutoff)
        if self.chz is None or self.chz.key != key:
            self.chz = _Channelizer(fs, S, rx.dec_cutoff)
        self.chz.frame(iq)
        c, m = rx.cfg, self.cfg()
        center = c["center_hz"]
        self._atu_jobs(mode, center)
        n = len(audio)
        main = audio if audio.ndim == 1 else audio.mean(axis=1)
        level = rx.squelch_level(mode)
        solo = m["solo"]
        mutes = {d["hz"]: d["mute"] for d in m["ch"]}
        # stereo positions by where each one is in the spectrum shown now: the left edge left, the right edge right
        v0, span = self._view(fs, c)
        pos = lambda hz: PAN * min(1.0, max(-1.0, 2 * (hz - v0) / span - 1))
        self.pans = {"main": pos(c["tune_hz"])}
        self.pans.update((d.hz, pos(d.hz)) for d in self.demods)
        gains = {}
        out = np.zeros((n, 2), np.float32)
        opened = 0
        if solo in (None, "main"):
            self._mix(out, main, "main", gains, self.pans["main"])
            opened += 1 if main_open else 0
        half = fs / 2 * sdr.BAND_EDGE
        rate = fs / sdr.DECIM
        parts = []
        costly = ()
        for i, d in enumerate(self.demods):
            off = d.hz - center
            d.inband = abs(off) <= half
            if not d.inband:
                d.db, d.open, d.gain = -150.0, False, 0.0
                continue
            kb = self.chz.bin_of(off)
            y = self.chz.channel(kb)
            if len(y) != n:
                continue
            err = off - kb * fs / self.chz.N         # the rest after the even bin (≤ ~6 Hz at 1.536 MS/s)
            if abs(err) > 0.01:
                step = -2 * np.pi * err / rate
                if d.rot is None or d.rot[0] != step or len(d.rot[1]) != n:
                    d.rot = (step, np.exp(1j * step * np.arange(n)).astype(np.complex64))
                y = y * d.rot[1] * np.complex64(np.exp(1j * d.phase))
                d.phase = (d.phase + step * n) % (2 * np.pi)
            if d.atu is not None and d.atu.active:
                d.atu.feed(y, rate, d.hz, mode)      # ATU: its channel, as the first one's baseband
            ch = d.chan
            sdr.channel_setup(ch, c, mode, bw)
            costly = (ch.nr_on, ch.notch_on, ch.hum_on, ch.exp_on)
            if i >= self.full:                       # overload (_shed)
                ch.nr_on = ch.notch_on = ch.hum_on = ch.exp_on = False
            ch.tnf_offsets = [f - d.hz for f in c.get("tnf_hz", [])] if c.get("tnf") else []
            a, db = ch.process(y)
            d.db = db + cal
            if c.get("afi"):
                a = d.afi.process(a, rate, float(c.get("afi_hz", sdr.AFI_DEFAULT_HZ)))
            a = sdr.audio_pass(c, d.lpf, d.hpf, a, rate)
            env = self._gate(d, ch.sub_db + cal, level, n)
            if env is not None:
                a = a * env
            parts.append((d.id, d.hz, a))            # REC SQ records it also when muted (mute is for listening)
            if mutes.get(d.hz) or (solo is not None and solo != d.hz):
                continue
            if d.open:
                opened += 1
            self._mix(out, a, d.id, gains, self.pans[d.hz])
        self.gains = gains
        target = 1.0 / math.sqrt(max(1, opened))
        self.norm += NORM_SMOOTH * (target - self.norm)
        out *= np.float32(self.norm)
        np.clip(out, -1, 1, out=out)
        self.last = (audio, parts)
        dt = (time.perf_counter() - t0) * 1000
        self.ms = dt if self.ms == 0 else self.ms + 0.1 * (dt - self.ms)
        self.blk_ms = S / fs * 1000
        self._shed((costly, mode, bw, len(self.demods)), dt / self.blk_ms)
        return out

    def rec_parts(self, want=True):
        """REC SQ while MULTIWATCH runs (app.py, right after the block's audio, in the receiver thread): the first
        demodulator's own audio and each added one's, as 16-bit stereo blocks; None while it does not run.
        Taken once: a block sent without process() (out of band) never gets the parts of an older one."""
        last, self.last = self.last, None
        if not last or not want:
            return None

        def pcm(a):
            a = np.clip(a, -1, 1)
            if a.ndim == 1:
                a = np.repeat(a[:, None], 2, axis=1)
            return (a * 32767).astype("<i2").tobytes()

        main, parts = last
        return pcm(main), [(i, hz, pcm(a)) for i, hz, a in parts]

    # --- the state for the browser ---

    @staticmethod
    def _atu_info(d):
        """The last ATU job of a demodulator: {"state": listen / done / none / left, "shift_hz", "how"}, or None."""
        if d is None or d.atu is None:
            return None
        r = d.atu.info()
        return {"state": r.get("state") or "", "shift_hz": r.get("shift_hz"), "how": r.get("how")} if r.get("state") else None

    def info(self):
        c = self.rx.cfg
        m = self.cfg()
        mode = c["mode"]
        bw = float(c.get("bandwidth", {}).get(mode, 3000))
        live = {d.hz: d for d in list(self.demods)} if self.running else {}
        pans = dict(self.pans) if self.running else {}
        ch = []
        for x in m["ch"]:
            d = live.get(x["hz"])
            ch.append({"id": x["id"], "hz": x["hz"], "mute": bool(x["mute"]), "open": bool(d and d.open and d.inband),
                       "db": round(d.db, 1) if d else None, "in": bool(d.inband) if d else None,
                       "pan": round(pans.get(x["hz"], 0.0), 2), "atu": self._atu_info(d)})
        return {"on": bool(m["on"]), "max": MAX, "ch": ch, "solo": m["solo"],
                "ok": mode in MODES and not (mode == "FM" and bw > sdr.FM_NARROW_MAX),
                "running": self.running, "full": min(self.full, len(ch)), "main_pan": round(pans.get("main", 0.0), 2),
                "ms": round(self.ms, 2), "cpu": round(self.ms / self.blk_ms * 100, 1) if self.blk_ms else 0.0}


def parse(body):
    """The MULTIWATCH keys of an /api/set request, checked (ValueError on a bad value)."""
    ch = {}
    for k in ("mw_on", "mw_clear"):
        if k in body:
            ch[k] = bool(body[k])
    for k in ("mw_click", "mw_mute"):
        if k in body:
            ch[k] = float(body[k])
    if "mw_add" in body:                             # [Hz, …]: several demodulators at once (Ctrl+MW key)
        v = body["mw_add"]
        if not isinstance(v, list):
            raise ValueError("mw_add must be a list of Hz")
        ch["mw_add"] = [float(x) for x in v[:MAX]]
    if "mw_solo" in body:
        v = body["mw_solo"]
        ch["mw_solo"] = v if v in (None, "main") else float(v)
    if "mw_move" in body:                            # {"id": demodulator id, "hz": new frequency, "from": drag start Hz}
        v = body["mw_move"]
        if not isinstance(v, dict):
            raise ValueError("mw_move must be {id, hz}")
        ch["mw_move"] = {"id": int(v.get("id")), "hz": float(v.get("hz")),
                         "from": float(v["from"]) if v.get("from") is not None else None}
    return ch
