"""TETRA BAND SCAN: which carriers of 390-400 and 420-430 MHz belong to which cell. The carriers are found in the spectrum the
receiver makes anyway (blocks about 20 kHz wide with steep edges); the VFO is tuned to one after the other until tetra.py
has read its cell, which puts it into the table of cells (data\\tetra_cells.json), and then back. The page draws them in
the spectrum (static/tetra.js). The dongle goes over the bands in steps of what it sees at once; one that cannot be moved
(shared, an IQ file) scans only what it sees. Tuning by hand, STOP or switching TETRA off ends it. Costs nothing while it
does not run."""
import threading
import time

import numpy as np

AVG_S = 2.0                  # the spectrum is averaged this long
MIN_DB = 6.0                 # a carrier is this much over the noise floor
RASTER_HZ = 6250.0
APART_HZ = 20000.0           # two carriers are at least this far apart
CARRIERS_MAX = 60
TUNE_WAIT_S = 2.0
LOCK_S = 4.0                 # no TETRA carrier within this time: the next one
CELL_S = 10.0                # a carrier whose cell is not read within this time
STEP_S = 0.2
SETTLE_S = 0.7               # after the band was moved: old samples and the gain
FIXED = "the band of this VFO cannot be moved"
BANDS = (390e6, 400e6), (420e6, 430e6)       # the downlinks of TETRA in Europe


def find_carriers(power, lo_hz, bin_hz, f0, f1):
    """Frequencies (Hz, on the 6.25 kHz raster) of what looks like a TETRA carrier between f0 and f1 in a linear power
    spectrum whose first point is lo_hz."""
    cs = np.concatenate(([0.0], np.cumsum(power, dtype=np.float64)))

    def mean(a, b):
        i = np.clip(np.round((a - lo_hz) / bin_hz).astype(int), 0, len(power) - 1)
        j = np.clip(np.round((b - lo_hz) / bin_hz).astype(int), 1, len(power))
        j = np.maximum(j, i + 1)
        return (cs[j] - cs[i]) / (j - i)

    f = np.arange(np.ceil(f0 / RASTER_HZ), np.floor(f1 / RASTER_HZ) + 1) * RASTER_HZ
    if not len(f):
        return []
    floor = np.percentile(mean(f - RASTER_HZ / 2, f + RASTER_HZ / 2), 20)
    level = mean(f - 9000, f + 9000)
    parts = np.stack([mean(f + a, f + a + 2000) for a in range(-8000, 8000, 2000)])
    # Over the noise at both edges and nearly everywhere between them: reflections cut a notch 15 dB deep and a few kHz wide
    # into it (seen on the air), so its top is not flat. A strong narrower signal (TETRAPOL, 8 kHz) reaches as wide only with
    # its skirts, far under its level. Beside it a gap, else it is a part of something wider.
    over = parts > np.maximum(2 * floor, level / 50)
    gap = np.maximum(mean(f - 13500, f - 12000), mean(f + 12000, f + 13500))
    ok = (level > floor * 10 ** (MIN_DB / 10)) & over[0] & over[-1] & (over.sum(axis=0) >= 6) \
        & (parts.max(axis=0) < 4.5 * level) & (gap < 0.5 * level)
    out = []
    for i in np.argsort(-level):
        if ok[i] and all(abs(f[i] - x) >= APART_HZ for x in out):
            out.append(float(f[i]))
    return sorted(out[:CARRIERS_MAX])


class Scan:
    def __init__(self, dec, receiver, tune, busy=lambda: None):
        """tune(tune_hz, center_hz) -> None or the error; busy() -> who needs the VFO to stay where it is, or None."""
        self.dec, self.receiver, self.tune, self.busy = dec, receiver, tune, busy
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def start(self):
        """None, or why it cannot start."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return "SCAN is running"
            if not self.dec.enabled:
                return "switch TETRA on first"
            if self.receiver.scan.on:
                return "the SCAN of the VFO is running"
            who = self.busy()
            if who:
                return f"{who} is running"
            bands = () if self.receiver.follows else BANDS
            if bands:
                lo, hi = self.receiver.tune_range()
                if bands[0][0] < lo or bands[-1][1] > hi:
                    return "this VFO cannot receive 390 to 430 MHz"
            self._stop.clear()
            self._say(on=True, i=0, n=0, hz=None, tetra=0, cells=0, step=1, steps=1, error=None)
            self._thread = threading.Thread(target=self._run, args=(bands,), name="tetra-scan", daemon=True)
            self._thread.start()
        return None

    def stop(self):
        self._stop.set()

    def _say(self, **kw):
        self.dec.scan = dict(self.dec.scan or {}, **kw)
        self.dec.on_event("tetra", self.dec.info())

    def _tuned(self):
        return self.receiver.cfg["tune_hz"], self.receiver.cfg["center_hz"]

    def _ours(self, hz, center):
        """Still ours: not stopped, TETRA on, nobody tuned elsewhere."""
        t, c = self._tuned()
        return not self._stop.is_set() and self.dec.enabled and not self.receiver.scan.on and abs(t - hz) <= 1 and abs(c - center) <= 1

    def _spectrum(self, home):
        """The average spectrum of the band; None = ended meanwhile, or there is none."""
        total, n, last, end = None, 0, self.receiver.wf_power, time.monotonic() + AVG_S
        while time.monotonic() < end:
            if not self._ours(*home):
                return None
            p = self.receiver.wf_power
            if p is not None and p is not last:
                total, n, last = (p.astype(np.float64) if total is None or len(total) != len(p) else total + p), n + 1, p
            time.sleep(0.02)
        return total

    def _go(self, hz, center):
        """Tunes and waits until the receiver has it. None = there, else the error."""
        err = self.tune(hz, center)
        end = time.monotonic() + TUNE_WAIT_S
        while not err and abs(self._tuned()[0] - hz) > 1:
            if time.monotonic() > end:
                return "the VFO did not take the frequency"
            time.sleep(0.02)
        return err

    def _cell(self, hz, center):
        """(is it TETRA, key of its cell or None) of the carrier the VFO is on now."""
        t0, lock = time.monotonic(), False
        while self._ours(hz, center):
            lock = lock or (abs(self.dec.net.dial - hz) <= 1 and self.dec.net.locked)
            placed = self.dec.placed
            if placed and abs(placed[0] - hz) <= 1:
                return True, placed[1]
            if time.monotonic() - t0 > (CELL_S if lock else LOCK_S):
                break
            time.sleep(STEP_S)
        return lock, None

    def _run(self, bands):
        """bands: (from, to) Hz each; none = only what the dongle sees now."""
        home, err = self._tuned(), None
        here, cells, tetra, done = home, set(), 0, []
        fs = self.receiver.fs
        half = min(fs, self.receiver._usable()) / 2 * 0.95
        plan = [] if bands else [(home[1], home[1] - half, home[1] + half)]        # (centre, from, to)
        for lo, hi in bands:
            n = int(np.ceil((hi - lo) / (2 * half)))
            plan += [(float(round(lo + (i + 0.5) * (hi - lo) / n)), lo, hi) for i in range(n)]
        try:
            for step, (center, lo, hi) in enumerate(plan):
                if not self._ours(*here):
                    break
                self._say(step=step + 1, steps=len(plan), hz=None)
                if bands:
                    err = self._go(center, center)
                    if err:
                        break
                    here = center, self._tuned()[1]
                    if abs(here[1] - center) > 1:
                        err = FIXED
                        break
                    self._stop.wait(SETTLE_S)
                power = self._spectrum(here)
                if power is None:
                    err = "no spectrum from the receiver" if self._ours(*here) else None
                    break
                found = find_carriers(power, center - fs / 2, fs / len(power), max(lo, center - half), min(hi, center + half))
                todo = [hz for hz in found if all(abs(hz - x) >= APART_HZ / 2 for x in done)]      # not again at the seam of two steps
                before = len(done)
                for i, hz in enumerate(todo):
                    if not self._ours(*here):
                        break
                    self.dec.placed = None
                    self._say(i=before + i + 1, n=before + len(todo), hz=hz)
                    err = self._go(hz, center)
                    if err:
                        break
                    here = hz, center
                    done.append(hz)
                    is_tetra, key = self._cell(hz, center)
                    tetra += is_tetra
                    if key:
                        cells.add(key)
                    self._say(tetra=tetra, cells=len(cells))
                if err:
                    break
        except Exception as e:                       # the VFO must come back and the page must not show SCAN for ever
            err = f"{type(e).__name__}: {e}"
        finally:
            t, c = self._tuned()
            if abs(t - here[0]) <= 1 and here != home:                    # not when somebody tuned elsewhere
                err = self._go(*home) or err
            self._say(on=False, error=err)
            self.dec.on_event("tetracells", self.dec.cells.list())


def register(app, dec, receiver, busy):
    """POST /api/tetra/scan {"on": true / false}."""
    from flask import jsonify, request

    def tune(hz, center):
        """The same way as tuning on the page. None = OK, else the error."""
        with app.test_client() as c:
            res = c.post("/api/set", json={"tune_hz": hz, "center_hz": center})
        return None if res.status_code == 200 else (res.get_json(silent=True) or {}).get("error", "refused")

    scan = Scan(dec, receiver, tune, busy)

    @app.route("/api/tetra/scan", methods=["POST"])
    def api_tetra_scan():
        if not (request.get_json(force=True, silent=True) or {}).get("on"):
            scan.stop()
            return jsonify(ok=True)
        err = scan.start()
        return jsonify(ok=not err, error=err)
