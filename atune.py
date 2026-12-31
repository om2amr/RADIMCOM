"""ATUNE (right click on the TUNE key): trains the memories of an automatic antenna tuner over the whole ham band.

Made for the LDG AT-200Pro behind the FT-897. The FT-897 cannot start its tuning cycle over CAT, so the tuner has to be
in its Auto mode: it tunes by itself on a carrier whose SWR is over its threshold and stores L, C and Hi/Lo-Z for that
frequency. For the training the threshold is set low on the tuner (1.1), else the points with an already fair SWR are
never stored; the power 10-25 W.

The VFO holding the radio runs it (Atune, its own thread), point after point of the band the VFO is on (plan()):
  1. The VFO (and the radio with it) is tuned to the point.
  2. It listens LISTEN_S (bwtest.Capture, the raw IQ of this VFO): a signal BUSY_DB over the median of the 3 kHz channel
     = busy, then the point moves by a few kHz (SHIFTS) inside the same capture; nothing free = the point is skipped.
     The FT8 / FT4 / WSPR / JS8 segments, the IBP beacons and the satellite downlink of 10 m are never used (AVOID).
  3. TUNE's carrier (mictx.MicTx.tune: 1 kHz in DIG) until the tuner has settled: no HIGH SWR and a steady PO for
     SETTLE_S, at least TX_MIN_S, at most TX_MAX_S.
At the end the VFO goes back where it was. The radio gives no SWR value, only PO and the HIGH SWR flag: "ok" means the
flag is off, not that the tuner stored the point. The points worth tuning by hand are recommended (manual()).

It ends at once (PTT off) when the page that started it stops asking (ALIVE_S), the VFO or its mode is changed, PTT is
released elsewhere, MIC is switched off, no power goes out, or HIGH SWR stays on MAX_BAD points in a row (the tuner not in
Auto, no antenna; MAX_BAD_LATER once a point was good). Only this thread keys PTT, so nothing can key again after the stop.
Cost: nothing while it does not run. A point: ~4 MB of raw IQ in RAM for 1 s, then 0.2 s of one core
(measured at 2 MS/s; each shifted frequency tried the same again).
"""
import math
import re
import threading
import time

import numpy as np

import bwtest
import mictx
import rigfollow

# band of app.TX_BANDS: the step in kHz (about 1/12 of the SWR 2 width of a dipole on 80 m, finer than needed higher up)
STEPS = {"160 m": 15, "80 m": 15, "60 m": 25, "40 m": 30, "30 m": 20, "20 m": 30, "17 m": 30, "15 m": 30, "12 m": 30,
         "10 m": 60, "6 m": 150}
# kHz where no tuning carrier goes: FT8, FT4, WSPR, JS8 and their neighbours, the IBP beacons, 10 m satellites, beacons
AVOID = ((1836, 1844), (3567, 3582), (5356.9, 5360.3), (7037.5, 7041), (7047, 7052), (7073.5, 7082), (10129.5, 10144),
         (14069.5, 14084), (14095, 14101.5), (18099.5, 18111.5), (21069.5, 21084), (21094, 21097), (21139, 21151.5),
         (24914.5, 24931.5), (28073.5, 28084), (28123, 28127), (28179, 28225.5), (29300, 29510),
         (50000, 50030), (50310, 50330), (50400, 50500))
SHIFTS = (0, 3, -3, 6, -6, 9, -9)     # kHz tried around a point that is busy or in AVOID
GUARD_KHZ = 0.3                       # the carrier this far from an AVOID segment
LISTEN_S = 1.0
BUSY_DB = bwtest.BUSY_DB
DC_HZ = 200.0                         # the dongle's own DC peak in the raw IQ is not a signal
TX_MIN_S, TX_MAX_S = 2.5, 10.0        # a full tuning cycle of the AT-200Pro takes 0.5-6 s
SETTLE_S = 1.2                        # no HIGH SWR and PO within 1 step this long: the tuner is done
NO_PO_S = 3.0                         # no power at all this long after keying: stop
MAX_BAD = 2                           # HIGH SWR on this many points in a row ends the run: no point was good yet
MAX_BAD_LATER = 4                     # ... after a good one (the tuner works, a part of the band may be hard for it)
PO_LOW = 2                            # PO this many steps under the band's best: the radio may hold its power back
ALIVE_S = 4.0                         # the page asks every 0.5 s (a page in the background every 1 s)
READY_S = 4.0                         # the radio must be on the new frequency in DIG within this
POLL_S = 0.1
KEY_S = 0.3                           # the PTT keepalive, as the page's


class Stopped(Exception):
    """The run ends early; the text says why."""


def tone_khz(hz, mode):
    """Where the carrier of TUNE is on the air for a VFO frequency."""
    return (hz + (mictx.TONE_HZ if mode == "USB" else -mictx.TONE_HZ)) / 1e3


def avoided(hz, mode):
    f = tone_khz(hz, mode)
    return any(lo - GUARD_KHZ < f < hi + GUARD_KHZ for lo, hi in AVOID)


def plan(hz, mode, bands, edge_hz, ppm=0.0):
    """(band name, lowest, highest VFO frequency, [points in Hz]) of the ham band around hz; ValueError when there is none."""
    for lo, hi, name in bands:
        if lo <= hz <= hi and name in STEPS:
            # the radio's own dial has to be inside too: in LSB it stands LSB_SHIFT_HZ lower (rigfollow.VOICE_MAP), and
            # the calibration of the radio moves it (ppm, then its 10 Hz steps); whole 100 Hz, rounded inwards
            edge = edge_hz + abs(ppm) * 1e-6 * hi * 1.001 + 10
            lo = math.ceil((lo + edge + max(0, -rigfollow.VOICE_MAP[mode][1])) / 100) * 100.0
            hi = math.floor((hi - edge) / 100) * 100.0
            n = math.ceil((hi - lo) / (STEPS[name] * 1000.0)) + 1
            return name, lo, hi, [float(round((lo + (hi - lo) * i / (n - 1)) / 100) * 100) for i in range(n)]
    raise ValueError("ATUNE: the VFO must be in a ham band from 160 m to 6 m")


def candidates(point, lo, hi, mode):
    """The frequencies to try for a point, the nearest first: inside the band and out of AVOID."""
    out = []
    for s in SHIFTS:
        hz = min(max(point + s * 1000.0, lo), hi)
        if hz not in out and not avoided(hz, mode):
            out.append(hz)
    return out


def busy_db(blocks, hz, mode):
    """The strongest bin over the median (dB) in the 3 kHz the radio would use; the dongle's DC peak left out."""
    if not blocks:
        raise ValueError("no samples from the receiver")
    center = blocks[-1][3]
    blocks = [b for b in blocks if b[3] == center and b[2] == blocks[-1][2]]    # after the dongle was retuned
    base = hz if mode == "USB" else hz - 3000.0
    bb, fs, _ = bwtest._baseband(blocks, base)
    p, freqs = None, None
    for _, freqs, f in bwtest._frames(bb, fs):
        p = f if p is None else p + f
    if p is None:
        raise ValueError("too few samples to check the channel")
    m = (freqs > 100) & (freqs < 2900) & (np.abs(freqs + base - center) > DC_HZ)
    db = 10 * np.log10(p[m] + 1e-20)
    return round(float(db.max() - np.median(db)), 1)


class Atune:
    def __init__(self, follow, mic, capture, set_freq, bands, edge_hz, busy_fn=lambda: "", on_change=None):
        """set_freq(hz): tunes the VFO as the page does (None = OK, else the error); busy_fn: why not now ("" = free)."""
        self.follow, self.mic, self.capture, self.set_freq = follow, mic, capture, set_freq
        self.bands, self.edge_hz, self.busy_fn = bands, edge_hz, busy_fn
        self.state, self.msg, self.band = "idle", "", ""
        self.n, self.i, self.points = 0, 0, []
        self.abort = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.seen = 0.0
        self.at = self.prev = 0.0   # where the run tuned the VFO last and before that

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def status(self):
        return {"state": self.state, "running": self.running(), "msg": self.msg, "band": self.band, "n": self.n,
                "i": self.i, "points": list(self.points), "manual": self.manual()}

    def manual(self):
        """The points to tune by hand on the tuner, with the reason (no SWR value is known, only its signs)."""
        pts = list(self.points)
        best = max((p.get("po", 0) for p in pts if p["res"] == "ok"), default=0)
        why = {"swr": "HIGH SWR", "unsteady": "not settled", "skipped": "skipped"}
        out = []
        for p in pts:
            w = why.get(p["res"]) or ("low power" if p["po"] <= best - PO_LOW else "")
            if w:
                out.append({"hz": p["hz"], "why": w})
        return out

    def preview(self):
        """What a start would do now, for the question of the page."""
        hz, mode, _dig = self.follow.get_vfo()
        self._mode_ok(mode)
        name, _lo, _hi, pts = plan(hz, mode, self.bands, self.edge_hz, self._ppm())
        return {"band": name, "n": len(pts), "step_khz": STEPS[name], "lo": pts[0], "hi": pts[-1]}

    def _ppm(self):
        return float(self.follow.cfg.get("ppm") or 0)

    @staticmethod
    def _mode_ok(mode):
        if mode not in ("USB", "LSB"):
            raise ValueError(f"ATUNE: the VFO must be in USB or LSB (it is {mode})")

    def alive(self):
        self.seen = time.monotonic()

    def start(self):
        with self.lock:
            f = self.follow
            if self.running():
                raise ValueError("ATUNE is running")
            if not f.holds():
                raise ValueError("this VFO does not hold the FT-897")
            hz, mode, _dig = f.get_vfo()
            self._mode_ok(mode)
            if f.transmitting() or self.mic.tuning or self.mic.session is not None:
                raise ValueError("the radio is transmitting")
            if f.tx_target():
                raise ValueError("ATUNE: the radio transmits on another frequency (satellite uplink): switch it off")
            why = f.why_no_tx() or self.busy_fn()
            if why:
                raise ValueError(why)
            self.band, lo, hi, pts = plan(hz, mode, self.bands, self.edge_hz, self._ppm())
            self.n, self.i, self.points = len(pts), 0, []
            self.abort.clear()
            self.alive()
            self.state, self.msg = "run", "starting"
            self.thread = threading.Thread(target=self._run, args=(hz, mode, lo, hi, pts), name="atune", daemon=True)
            self.thread.start()

    def stop(self):
        self.abort.set()            # the thread releases PTT within POLL_S; keying only there = it cannot key again

    # ---------- the run ----------
    def _check(self, hz, mode):
        if self.abort.is_set():
            raise Stopped("stopped")
        if time.monotonic() - self.seen > ALIVE_S:
            raise Stopped("the page that started it is gone")
        if not self.mic.tuning:
            raise Stopped("MIC / TUNE was switched off")
        now = self.follow.get_vfo()
        if abs(now[0] - hz) > 1 or now[1] != mode:
            raise Stopped("the VFO was changed")

    def _wait(self, s, hz, mode):
        end = time.monotonic() + s
        while time.monotonic() < end:
            self._check(hz, mode)
            time.sleep(min(POLL_S, max(0.0, end - time.monotonic())))

    def _tune(self, hz):
        """The VFO to hz. The receiver takes a new frequency with its next block of samples, not at once: waits for it."""
        old = self.follow.get_vfo()[0]
        err = self.set_freq(hz)
        if err:
            raise Stopped(f"the VFO did not tune: {err}")
        self.at, self.prev = hz, old
        end = time.monotonic() + READY_S
        while abs(self.follow.get_vfo()[0] - hz) > 1:
            if self.abort.is_set():
                raise Stopped("stopped")
            if abs(self.follow.get_vfo()[0] - old) > 1:
                raise Stopped("the VFO was changed")
            if time.monotonic() > end:
                raise Stopped("the VFO did not tune (no samples from its receiver?)")
            time.sleep(min(POLL_S, 0.02))

    def _radio_ready(self, hz, mode):
        """Waits until the radio reads back on hz (the next keying transmits where the VFO is)."""
        f = self.follow
        want = f.radio_target(hz, mode, False)
        end = time.monotonic() + READY_S
        while time.monotonic() < end:
            self._check(hz, mode)
            if tuple(f.sent) == want and abs((f.radio.get("hz") or 0) - want[0]) <= 10 and not f.why_no_tx():
                return
            time.sleep(POLL_S)
        raise Stopped(f.why_no_tx() or "the radio did not go to the new frequency")

    def _free(self, point, lo, hi, mode):
        """The free frequency for a point (the VFO is tuned there), None = all busy."""
        cands = candidates(point, lo, hi, mode)
        if not cands:
            return None
        self._tune(cands[0])
        self._radio_ready(cands[0], mode)
        self.capture.start()
        try:
            self._wait(LISTEN_S, cands[0], mode)
        finally:
            blocks = self.capture.stop()
        for hz in cands:
            self._check(cands[0], mode)
            try:
                free = busy_db(blocks, hz, mode) <= BUSY_DB
            except ValueError as e:
                if hz == cands[0]:
                    raise Stopped(f"cannot listen before keying: {e}") from e
                continue                    # a shifted one outside the dongle's window
            if free:
                if hz != cands[0]:
                    self._tune(hz)
                    self._radio_ready(hz, mode)
                return hz
        return None

    def _carrier(self, hz, mode):
        """Keys TUNE's carrier until the tuner has settled -> ("ok" / "swr" / "unsteady", PO, seconds)."""
        f, keyed, t0 = self.follow, False, time.monotonic()
        po_seen, steady, po0, po, next_key = False, None, None, 0, 0.0
        try:
            while True:
                self._check(hz, mode)
                if keyed and not f.tx_req:
                    raise Stopped("PTT was released")
                try:
                    if time.monotonic() >= next_key:
                        f.ptt(True)
                        next_key = time.monotonic() + KEY_S
                except ValueError as e:
                    if keyed or time.monotonic() - t0 > 3.0 or not re.search(r"being switched|not known", str(e)):
                        raise Stopped(str(e)) from e
                    time.sleep(POLL_S)
                    continue
                now = time.monotonic()
                if not keyed:
                    keyed, t0 = True, now
                    f.radio.pop("po", None)     # only readings of this transmission count
                    f.radio.pop("high_swr", None)
                r = dict(f.radio)
                if r.get("po") is not None:
                    po = r["po"]
                    po_seen = po_seen or po > 0
                    if r.get("high_swr") or po == 0:
                        steady = None
                    elif steady is None or abs(po - po0) > 1:
                        steady, po0 = now, po
                t = now - t0
                if t > NO_PO_S and not po_seen and not r.get("high_swr"):
                    raise Stopped("no power from the radio (the TONE level, the power setting?)")
                if steady is not None and t >= TX_MIN_S and now - steady >= SETTLE_S:
                    return "ok", po, round(t, 1)
                if t >= TX_MAX_S:
                    return "swr" if r.get("high_swr") else "unsteady", po, round(t, 1)
                time.sleep(POLL_S)
        finally:
            f.ptt(False)

    def _run(self, home, mode, lo, hi, pts):
        f, bad = self.follow, 0
        self.at = self.prev = home
        try:
            self.mic.tune(True, steady=True)             # arms MIC TX (the radio to DIG); the tone only while PTT is keyed
            for k, point in enumerate(pts):
                self.i = k + 1
                self.msg = f"{point / 1e6:.3f} MHz: listening"
                hz = self._free(point, lo, hi, mode)
                if hz is None:
                    self.points.append({"hz": point, "res": "skipped"})
                    continue
                self.msg = f"{hz / 1e6:.3f} MHz: carrier"
                res, po, s = self._carrier(hz, mode)
                self.points.append({"hz": hz, "res": res, "po": po, "s": s})
                bad = bad + 1 if res == "swr" else 0
                if bad >= (MAX_BAD_LATER if any(p["res"] == "ok" for p in self.points) else MAX_BAD):
                    raise Stopped(f"HIGH SWR stays on {bad} points in a row: is the tuner in Auto, the antenna connected?")
            self.state, self.msg = "done", self._summary()
        except Stopped as e:
            user = str(e) == "stopped"
            self.state, self.msg = ("stopped" if user else "error"), f"{e} · {self._summary()}"
        except Exception as e:  # noqa: BLE001  a serial or sound card error: PTT off below, the page shows it
            self.state, self.msg = "error", str(e) or type(e).__name__
        finally:
            for undo in (lambda: f.ptt(False), lambda: self.mic.tune(False), lambda: self._home(home)):
                try:
                    undo()
                except Exception as e:  # noqa: BLE001
                    print(f"ATUNE: {type(e).__name__}: {e}", flush=True)

    def _home(self, home):
        """Back to the frequency before the run, unless the user tuned the VFO elsewhere meanwhile."""
        now = self.follow.get_vfo()[0]
        if min(abs(now - self.at), abs(now - self.prev)) <= 1:     # prev: the last tuning is still on its way
            self.set_freq(home)

    def _summary(self):
        s = f"{self.band}: {sum(p['res'] == 'ok' for p in self.points)} of {self.n} points OK"
        by = {}
        for p in self.manual():
            by.setdefault(p["why"], []).append(f"{p['hz'] / 1e6:.3f}")
        if by:
            s += " · tune by hand: " + "; ".join(f"{', '.join(f)} ({w})" for w, f in by.items())
        return s


def register(app, at, same_host):
    """/api/atune: GET the state (?plan=1: what a start would do); POST {cmd: start / stop / alive}."""
    from flask import jsonify, request

    @app.route("/api/atune", methods=["GET", "POST"])
    def api_atune():
        try:
            if request.method == "POST":
                if not same_host(request):
                    return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
                cmd = (request.get_json(force=True, silent=True) or {}).get("cmd")
                if cmd == "start":
                    at.start()
                elif cmd == "stop":
                    at.stop()
                elif cmd == "alive":
                    at.alive()
                else:
                    raise ValueError(f"unknown command {cmd}")
            d = at.status()
            if request.args.get("plan"):
                d["plan"] = at.preview()
            return jsonify(d)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
