"""CELL SCAN: the basic information that GSM, LTE and NB-IoT cells broadcast to every phone (no calls, no user data),
from the band the VFO receives (DECODERS › CELLS).

  * GSM (cell_gsm.py): ARFCN, BSIC, MCC / MNC, LAC, cell id (System Information 3 / 4 of the BCCH);
  * LTE (cell_lte.py): EARFCN, physical cell id, bandwidth, antenna ports, PHICH (MIB). MCC / MNC / TAC / cell id are
    in SIB1, which needs the whole LTE bandwidth (10-20 MHz): not with an RTL dongle;
  * NB-IoT (cell_nbiot.py): carrier, physical cell id (NPSS / NSSS), networks, TAC and cell id (MIB-NB, SIB1-NB).

The scan does not run on the stream: every SCAN_EVERY_S it takes CAPTURE_S of raw IQ from the VFO (contiguous blocks,
copied in RAM) and works on it in its own thread, then rests. A cell already known in full is decoded again only after
REDECODE_S (its level is updated from the spectrum of each capture). Nothing runs while it is off.

SWEEP steps the VFO over a band, one capture per step, and tunes it back at the end (or when stopped). Tuning by hand
ends it: the VFO then stays where the user put it. Switching CELLS on sweeps every band the VFO can receive once; so does
the start of the server with CELLS left on. A memory that switches CELLS on stays on its frequency.
"""
import threading
import time

import numpy as np

import cell_gsm as G
import cell_lte as L
import cell_nbiot as NB

CAPTURE_S = 1.25          # >= 5 multiframes of 51: SI3 comes in 2 of every 8
CAPTURE_LTE_S = 0.1       # enough where there is no GSM: LTE and NB-IoT use the first 60 ms; a new NB-IoT cell then asks
                          # for one capture of CAPTURE_S (SIB1-NB takes 160 ms and comes every 160-640 ms)
NB_RETRY_S = 60.0         # SIB1-NB of a cell not read: tried again after this
SCAN_EVERY_S = 10.0       # rest between two scans (the processing time not counted)
REDECODE_S = 300.0        # a cell known in full is decoded again after this
STALE_S = 900.0           # not seen for this long: shown dimmed
SETTLE_S = 0.5            # the VFO must stay put this long before a capture, and so must its gain (AGC+ after a retune)
GAIN_WAIT_S = 3.0         # but no longer than this: some AGC+ steps never end
GSM_MIN_DB = 10.0         # a GSM channel this far over the floor of the spectrum is tried
LTE_PSS_MIN = 0.3         # PSS correlation (0..1) of an LTE cell
LTE_PSS_SURE = 0.45       # … and without a decoded MIB it must reach this, with
LTE_SSS_SURE = 0.6        # this SSS correlation
NB_NPSS_MIN = 0.55        # NPSS correlation of an NB-IoT carrier
NB_NSSS_MIN = 0.7         # best NSSS correlation of its cell id
MAX_CELLS = 300

# FDD downlink bands (Europe first): (band, lowest Hz, highest Hz, N_Offs-DL of TS 36.101)
LTE_BANDS = [(20, 791e6, 821e6, 6150), (28, 758e6, 803e6, 9210), (8, 925e6, 960e6, 3450), (3, 1805e6, 1880e6, 1200),
             (1, 2110e6, 2170e6, 0), (7, 2620e6, 2690e6, 2750), (32, 1452e6, 1496e6, 9920)]
LTE_SPANS = [(b, lo, hi) for b, lo, hi, _ in LTE_BANDS]
SWEEPS = [("700", "B28 758-788 MHz", 758e6, 788e6), ("800", "B20 791-821 MHz", 791e6, 821e6),
          ("900", "GSM-R, GSM-900, B8 921-960 MHz", 921e6, 960e6), ("1800", "DCS-1800, B3 1805-1880 MHz", 1805e6, 1880e6),
          ("2100", "B1 2110-2170 MHz", 2110e6, 2170e6)]
LTE_EDGE_HZ = 560e3       # the 6 central RBs and the filter slope: an LTE carrier centre must be this far inside
SWEEP_WAIT_S = 20.0       # longest wait for the capture + decoding of one step
TUNE_WAIT_S = 3.0         # the receiver takes a new frequency a moment after it was asked for
AUTO_SWEEP_S = 1.0        # ON (and samples coming) -> the sweep: a decoder switched off by it first gives back its rate and centre
GSM_BANDS = [("GSM-900", 921e6, 960e6), ("DCS-1800", 1805e6, 1880e6)]

# operators of Slovakia and its neighbours (MCC-MNC); others show as the number only
OPERATORS = {"231-01": "Orange SK", "231-02": "Telekom SK", "231-03": "4ka", "231-06": "O2 SK", "231-99": "ŽSR GSM-R",
             "230-01": "T-Mobile CZ", "230-02": "O2 CZ", "230-03": "Vodafone CZ",
             "232-01": "A1 AT", "232-03": "Magenta AT", "232-05": "Drei AT", "232-10": "Drei AT",
             "216-01": "Yettel HU", "216-30": "Telekom HU", "216-70": "One HU",
             "260-01": "Plus PL", "260-02": "T-Mobile PL", "260-03": "Orange PL", "260-06": "Play PL"}


def lte_band(f):
    for b, lo, hi, noff in LTE_BANDS:
        if lo <= f <= hi:
            return b, int(round(noff + (f - lo) / 1e5))
    return None, None


def gsm_band(f):
    return next((n for n, lo, hi in GSM_BANDS if lo <= f <= hi), None)


def in_band(bands, lo, hi):
    """True when lo..hi Hz overlaps one of the bands (name, from, to, ...)."""
    return any(b[1] < hi and b[2] > lo for b in bands)


def to_complex(raw):
    if raw.dtype == np.uint8:
        x = (raw.astype(np.float32) - 127.5) * (1 / 127.5)
        return (x[0::2] + 1j * x[1::2]).astype(np.complex64)
    return np.asarray(raw, np.complex64)


class CellScanner:
    """Cells go to on_event("cellscan", cell), the state to on_event("cellscanstate", info)."""

    def __init__(self, on_event):
        self.on_event = on_event
        self.enabled = False
        self.lock = threading.RLock()
        self.cells = {}               # key -> cell
        self.no_bcch = {}             # ARFCN -> time it was found without FCCH / SCH (traffic carriers)
        self.nb_retry = {}            # NB-IoT cell key -> time its SIB1-NB may be tried again
        self.longer = False           # the next capture is a long one, only for the SIB1-NB found in the last one
        self.nb_again = 0             # long captures that gave no SIB1-NB in a row: one more is taken at once
        self.key = None              # (fs, centre) the capture is taken at
        self.pending = None           # (key, since)
        self.blocks = []
        self.need = 0                 # samples still to collect; 0 = not capturing
        self.next_at = 0.0
        self.busy = False
        self.phase = "off"            # off / waiting / idle (no mobile band) / capture / gsm / lte / nbiot / rest
        self.scans = 0
        self.last_scan = None         # {"time", "secs", "center_hz", "fs"}
        self.error = None
        self.cpu_s = 0.0              # processing time of the last scan
        self.sweep = None             # {"band", "step", "steps"} while a band is swept
        self._sweep_stop = threading.Event()
        self._sweep_thread = None
        self._want = None             # the sweep to start AUTO_SWEEP_S after ON, once samples come (not while paused)
        self._want_at = None          # when, counted from the first samples
        self.gain = lambda: None      # the RF gain now (register)
        self._gain = None             # … when the settling or the capture began
        self._moved_at = 0.0          # when the VFO came to this frequency
        self.sweeper = None           # (band or "all") -> None or the error: starts a sweep of this VFO (register)
        self._done = threading.Event()         # a scan has finished
        self._ev = threading.Event()
        self._work = None
        threading.Thread(target=self._worker, name="cellscan", daemon=True).start()

    # ---------- control ----------

    def configure(self, cfg):
        self.set_enabled(cfg.get("cellscan", False))
        if self.enabled:
            self._want, self._want_at = "all", None

    def apply(self, body, cfg):
        """The keys of POST /api/set ("cellscan"; with "cellscan_sweep": false ON does not sweep); True when something changed (the caller saves config)."""
        if "cellscan" not in body:
            return False
        was = self.enabled
        self.set_enabled(bool(body["cellscan"]))
        cfg["cellscan"] = self.enabled
        if self.enabled and not was and self.sweeper and body.get("cellscan_sweep", True):
            self._want, self._want_at = "all", None
        return True

    def set_enabled(self, on):
        with self.lock:
            self.enabled = bool(on)
            self.need, self.blocks, self.pending, self.key = 0, [], None, None
            self.next_at = 0.0
            self.phase = "waiting" if self.enabled else "off"
            self.error = None
        if not on:
            self.stop_sweep()
        self._emit_state()

    def status(self):
        """The fields of this decoder in the VFO state."""
        return {"cellscan": self.enabled}

    def info(self):
        return {"enabled": self.enabled, "phase": self.phase, "scans": self.scans, "last_scan": self.last_scan,
                "error": self.error, "cpu_s": round(self.cpu_s, 2), "cells": len(self.cells), "sweep": self.sweep,
                "next_in": max(0, round(self.next_at - time.monotonic())) if self.enabled and not self.busy else None}

    def cell_list(self):
        with self.lock:
            return sorted((dict(c) for c in self.cells.values()), key=lambda c: (c["tech"], c["freq_hz"]))

    def clear(self):
        with self.lock:
            self.cells = {}
            self.no_bcch = {}
            self.nb_retry = {}
        self._emit_state()

    # ---------- SWEEP ----------

    def request_sweep(self, band):
        """A sweep asked for by the user; just after ON it takes the place of the automatic one."""
        if self._want:
            self._want = band
            return None
        return self.sweeper(band)

    def _auto_sweep(self):
        want, self._want = self._want, None
        if not want or not self.enabled:
            return
        err = self.sweeper(want)
        if err:
            self.error = f"SWEEP: {err}"
            self._emit_state()

    def start_sweep(self, bands, fs, tuned, tune):
        """Sweeps bands (ids of SWEEPS) in its own thread; a sweep that runs is ended first. fs: the sample rate now;
        tuned() -> (tune Hz, centre Hz) now; tune(tune_hz, center_hz) -> None or the error, taken by the receiver a
        moment later. Returns None or why it cannot start."""
        todo = [x for x in SWEEPS if x[0] in bands]
        if not todo:
            return "this VFO cannot receive that band"
        step = min(1.2e6, 2 * (fs / 2 - LTE_EDGE_HZ))            # so that each LTE carrier centre falls in one step
        if step < 200e3:
            return "the sample rate is too low: set 2.048 MS/s or more"
        old = self._sweep_thread
        if old and old.is_alive():
            self.stop_sweep()
            old.join(2 * TUNE_WAIT_S)
        plan = []
        for band, _, lo, hi in todo:
            n = int(np.ceil((hi - lo) / step))
            plan += [(band, float(round((lo + (i + 0.5) * (hi - lo) / n) / 1e5) * 1e5)) for i in range(n)]
        with self.lock:
            if self.sweep:
                return "a sweep is running"
            if not self.enabled:
                return "CELLS is off"
            self.sweep = {"band": plan[0][0], "step": 0, "steps": len(plan), "all": len(todo) > 1}
            self.no_bcch, self.nb_retry = {}, {}                 # every channel gets its chance in a sweep
            self._sweep_stop.clear()
        self._sweep_thread = threading.Thread(target=self._sweep, args=(plan, tuned, tune), name="cellsweep", daemon=True)
        self._sweep_thread.start()
        return None

    def stop_sweep(self):
        self._want = None
        self._sweep_stop.set()
        self._done.set()

    def _sweep(self, plan, tuned, tune):
        home = tuned()
        last = home[0]
        err = None

        def go(f, c):
            """Tunes and waits until the receiver has it. None = there, else the error."""
            e = tune(f, c)
            end = time.monotonic() + TUNE_WAIT_S
            while not e and abs(tuned()[0] - f) > 1:
                if time.monotonic() > end:
                    return "the VFO did not take the frequency"
                time.sleep(0.02)
            return e

        try:
            for i, (band, f) in enumerate(plan):
                if self._sweep_stop.is_set() or abs(tuned()[0] - last) > 1:      # stopped, or tuned by hand
                    break
                self.sweep = dict(self.sweep, band=band, step=i + 1)
                self._emit_state()
                before = self.scans
                err = go(f, f)
                if err:
                    break
                last = f
                end = time.monotonic() + SWEEP_WAIT_S
                while time.monotonic() < end and not self._sweep_stop.is_set() and abs(tuned()[0] - last) <= 1:
                    self._done.wait(0.5)
                    self._done.clear()
                    if self.scans != before and not self.longer and abs(self.last_scan["center_hz"] - f) < 5e3:
                        break
        finally:
            if abs(tuned()[0] - last) <= 1:
                err = go(*home) or err
            self.sweep = None
            if err:
                self.error = f"SWEEP: {err}"
            self._emit_state()

    # ---------- samples from the receiver thread ----------

    def feed_raw(self, raw, fs, center_hz):
        if not self.enabled:
            return
        if self._want and self.sweeper:
            now = time.monotonic()
            if self._want_at is None:
                self._want_at = now + AUTO_SWEEP_S
            elif now >= self._want_at:
                self._want_at = float("inf")           # once
                threading.Thread(target=self._auto_sweep, name="cellauto", daemon=True).start()
            return                                     # the scan of the sweep comes first
        if self.busy:
            return
        key = (int(fs), int(round(center_hz)))
        now = time.monotonic()
        if key != self.key:
            if not self.pending or self.pending[0] != key:
                self.pending = (key, now)          # the VFO moved: wait until it stays put
                self.need, self.blocks = 0, []
                self._gain, self._moved_at = self.gain(), now
                return
            if self._gain_changed(now):
                self.pending = (key, now)
                return
            if now - self.pending[1] < SETTLE_S:
                return
            self.key, self.pending = key, None
            self.longer, self.nb_again = False, 0
            self.next_at = 0.0                     # a new band: scan at once
        if self.need == 0:
            if now < self.next_at:
                return
            lo, hi = center_hz - fs / 2, center_hz + fs / 2
            gsm = in_band(GSM_BANDS, lo, hi)
            if not gsm and not in_band(LTE_SPANS, lo, hi):
                if self.phase != "idle":               # no mobile band here: nothing is copied
                    self.phase = "idle"
                    self._emit_state()
                return
            self.need = int(fs * (CAPTURE_S if gsm or self.longer else CAPTURE_LTE_S))
            self.blocks = []
            self._gain = self.gain()
            self.phase = "capture"
            self._emit_state()
        elif self._gain_changed(now):                  # a step in the middle of the capture: taken again
            self.need, self.blocks = 0, []
            return
        self.blocks.append(raw.copy())
        n = len(raw) // 2 if raw.dtype == np.uint8 else len(raw)
        self.need -= n
        if self.need <= 0:
            self.need = 0
            self.busy = True
            self._work = (self.blocks, fs, center_hz)
            self.blocks = []
            self._ev.set()

    def _gain_changed(self, now):
        """True when the gain is another one than at the last look, for the first GAIN_WAIT_S on a frequency."""
        g, old = self.gain(), self._gain
        self._gain = g
        return g != old and now - self._moved_at < GAIN_WAIT_S

    # ---------- the scan ----------

    def _worker(self):
        while True:
            self._ev.wait()
            self._ev.clear()
            work, self._work = self._work, None
            if work is None:
                continue
            t0 = time.monotonic()
            try:
                blocks, fs, center = work
                x = to_complex(np.concatenate(blocks))
                del blocks
                nb_only = self.longer                  # cleared only when done: the sweep waits for it
                self._scan(x, float(fs), float(center), nb_only)
                if nb_only:
                    self.longer = self.nb_again == 1       # e.g. AGC+ was still changing the gain after the retune
                self.error = None
            except Exception as e:                 # one odd capture must not stop the scanner
                self.longer = False
                self.error = f"CELL SCAN: {e}"
            self.cpu_s = time.monotonic() - t0
            self.scans += 1
            self.last_scan = {"time": round(time.time(), 1), "secs": round(self.cpu_s, 2), "center_hz": center,
                              "fs": fs}
            self.next_at = time.monotonic() + (0 if self.longer else SCAN_EVERY_S)
            self.phase = "rest" if self.enabled else "off"
            self.busy = False
            self._done.set()
            self._emit_state()

    def _spectrum(self, x, fs, center):
        """From an averaged spectrum of the first 0.2 s: level(f, half_bw) = dB of the band over the noise (the 10th
        percentile of the spectrum: the noise between the carriers or at the edges of the dongle filter), and the
        median of the spectrum over that noise (the GSM carriers must stand out of it)."""
        n = 4096
        m = min(len(x) // n, max(1, int(0.2 * fs / n)))
        seg = x[:m * n].reshape(m, n) * np.hanning(n).astype(np.float32)
        p = np.mean(np.abs(np.fft.fftshift(np.fft.fft(seg, axis=1), axes=1)) ** 2, axis=0)
        db = 10 * np.log10(p + 1e-12)
        freqs = center + (np.arange(n) - n / 2) * fs / n
        noise = float(np.percentile(db, 10))

        def level(f, half_bw):
            sel = np.abs(freqs - f) <= half_bw
            return float(10 * np.log10(np.mean(p[sel]) + 1e-12)) - noise if sel.any() else 0.0

        return level, float(np.median(db)) - noise

    def _scan(self, x, fs, center, nb_only=False):
        level, floor = self._spectrum(x, fs, center)
        lo, hi = center - fs / 2, center + fs / 2
        lte_spans = []
        if nb_only:
            self.phase = "nbiot"
            self._emit_state()
            self._scan_nbiot(x, fs, center, level)
            return
        if in_band(LTE_SPANS, lo, hi):
            self.phase = "lte"
            self._emit_state()
            lte_spans = self._scan_lte(x, fs, center, level)
            if self.enabled:
                self.phase = "nbiot"
                self._emit_state()
                self._scan_nbiot(x, fs, center, level)
        if in_band(GSM_BANDS, lo, hi) and self.enabled:
            self.phase = "gsm"
            self._emit_state()
            self._scan_gsm(x, fs, center, level, floor, lte_spans)

    # ---------- GSM ----------

    def _scan_gsm(self, x, fs, center, level, floor, lte_spans):
        edge = fs / 2 - 150e3
        f = float(np.ceil((center - edge) / 2e5) * 2e5)
        now = time.time()
        quick = int(0.3 * fs)
        while f <= center + edge and self.enabled:
            arfcn = G.hz_arfcn(f)
            lvl = level(f, 90e3)
            inside_lte = any(a <= f <= b for a, b in lte_spans)
            if arfcn is not None and gsm_band(f) and lvl > floor + GSM_MIN_DB and not inside_lte \
                    and now - self.no_bcch.get(arfcn, 0) > REDECODE_S:
                known = self._known("GSM", f, 1e3)
                if known and known.get("ci") is not None and now - known.get("decoded", 0) < REDECODE_S:
                    self._seen(known["key"], lvl)
                elif G.find_fcch(G.to_gsm(x[:quick], fs, f - center)):     # a BCCH carrier: worth the full work
                    r = G.scan_channel(G.to_gsm(x, fs, f - center))
                    if r["sch"]:
                        self._gsm_cell(arfcn, f, r, lvl)
                    elif not known:
                        self.no_bcch[arfcn] = now
                elif not known:
                    self.no_bcch[arfcn] = now          # a traffic carrier: not tried again for REDECODE_S
            f += 2e5

    def _gsm_cell(self, arfcn, f, r, lvl):
        sch = r["sch"]
        si3 = next((s for s in r["si"] if s["si"] == 3), None)
        si4 = next((s for s in r["si"] if s["si"] == 4), None)
        lai = si3 or si4
        c = {"key": f"GSM:{arfcn}:{sch['bsic']}", "tech": "GSM", "freq_hz": f, "chan": f"ARFCN {arfcn}", "band": gsm_band(f),
             "pci": sch["bsic"], "id_name": "BSIC", "ncc": sch["ncc"], "bcc": sch["bcc"], "level_db": round(lvl, 1),
             "snr_db": r["snr"], "freq_off_hz": r["freq_off"]}
        if lai:
            c.update(mcc=lai["mcc"], mnc=lai["mnc"], lac=lai["lac"])
        if si3:
            c["ci"] = si3["ci"]
        for s in r["si"]:                                    # the rest of what the messages say (G.parse_si)
            c.update({k: s[k] for k in G.SI_DETAILS if k in s})
            for k in ("arfcns", "neigh"):
                if s.get(k):
                    c[k] = sorted(set(c.get(k, [])) | set(s[k]))
        c["si"] = sorted({str(s["si"]) for s in r["si"]})
        self._update(c, full=si3 is not None)

    # ---------- LTE ----------

    def _scan_lte(self, x, fs, center, level):
        """PSS on the 100 kHz raster, then SSS + MIB on each cell found; returns the spans of the LTE carriers."""
        edge = fs / 2 - LTE_EDGE_HZ
        if edge <= 0:
            return []
        part = x[:int(0.06 * fs)]                              # 60 ms: PSS in the first 12, then MIB frames
        found = []
        f = float(np.ceil((center - edge) / 1e5) * 1e5)
        while f <= center + edge and self.enabled:
            band, earfcn = lte_band(f)
            if band:
                y = L.to_lte(part[:int(0.013 * fs)], fs, f - center)
                k, pos, m, _ = L.pss_search(y)
                if m >= LTE_PSS_MIN:
                    found.append((m, f, band, earfcn))
            f += 1e5
        # keep the local maxima (the PSS is also seen +-100..200 kHz off the carrier, weaker)
        found.sort(reverse=True)
        cells, spans = [], []
        for m, f, band, earfcn in found:
            if any(abs(f - g) < 350e3 for _, g, _, _ in cells):
                continue
            cells.append((m, f, band, earfcn))
        now = time.time()
        for m, f, band, earfcn in cells:
            known = self._known("LTE", f, 1e3)
            lvl = level(f, 540e3)                                 # the 6 central RBs
            if known and known.get("bw_mhz") and now - known.get("decoded", 0) < REDECODE_S:
                self._seen(known["key"], lvl)
                spans.append((f - known["bw_mhz"] * 0.45e6, f + known["bw_mhz"] * 0.45e6))
                continue
            r = self._lte_cell(part, fs, f - center)
            if r is None or (not r["mib_ok"] and (m < LTE_PSS_SURE or r["sss_q"] < LTE_SSS_SURE)):
                continue                                          # without a MIB only a clear PSS + SSS is a cell
            c = {"key": f"LTE:{earfcn}:{r['pci']}", "tech": "LTE", "freq_hz": f, "chan": f"EARFCN {earfcn}", "band": f"B{band}",
                 "id_name": "PCI", "pss": round(m, 2), "level_db": round(lvl, 1), **r}
            self._update(c, full=r.get("bw_mhz") is not None)
            if r.get("bw_mhz"):
                spans.append((f - r["bw_mhz"] * 0.45e6, f + r["bw_mhz"] * 0.45e6))
        return spans

    def _lte_cell(self, part, fs, offset):
        y = L.to_lte(part, fs, offset)
        k, pos, m, _ = L.pss_search(y[:L.FRAME])
        s = L.sss_detect(y, pos + L.FRAME if pos < L.N + L.CP else pos, k, 0.0)
        if s is None:
            return None
        n1, sf5, q = s
        pci = 3 * n1 + k
        start = pos - 832 - (L.FRAME // 2 if sf5 else 0)
        while start < 0:
            start += L.FRAME
        cfo = L.cp_cfo(y, start)
        out = {"pci": pci, "sss_q": round(q, 2), "freq_off_hz": round(cfo)}
        got = []                                              # (frame, MIB): two must agree, with the SFN counting on
        for f in range(4):
            mib = L.decode_mib(y, start + f * L.FRAME, pci, cfo)
            if mib and mib["bw_mhz"]:
                got.append((f, dict(mib, sfn=(mib["sfn"] - f) % 1024)))
        good = [mib for _, mib in got if sum(m2 == mib for _, m2 in got) >= 2]
        out["mib_ok"] = len(good)
        if good:
            mib = good[0]
            out.update(bw_mhz=mib["bw_mhz"], ports=mib["ports"], phich=mib["phich_ng"], phich_ext=mib["phich_ext"])
        return out

    # ---------- NB-IoT ----------

    def _scan_nbiot(self, x, fs, center, level):
        """NPSS on the 100 kHz raster +-2.5 / 7.5 kHz (in-band and guard-band anchors) within +-0.9 MHz."""
        part = x[:int(0.05 * fs)]
        ref = round(center / 1e5) * 1e5                       # y0 centred on the raster: every shift is whole bins
        y0 = L.to_lte(part, fs, ref - center)
        n = np.arange(len(y0))
        span = min(fs / 2, L.FS / 2) - 100e3
        now = time.time()
        cands = []
        f = float(np.ceil((center - span) / 1e5) * 1e5)
        while f <= center + span:
            if lte_band(f)[0]:
                cands += [f + d for d in (-5e3, 0.0, 5e3)]      # anchors sit at +-2.5 / 7.5 kHz, standalone at 0
            f += 1e5
        res = NB.npss_scan(y0[:2 * L.FRAME + L.FRAME // 2], [fc - ref + NB.HALF_SC for fc in cands])
        hits = sorted(((r[1], fc, r[0], r[2]) for fc, r in zip(cands, res) if r and r[1] >= NB_NPSS_MIN),
                      key=lambda h: -h[0])
        done = []
        for q, fc, t, cfo in hits:
            y = y0 * np.exp(-2j * np.pi * (fc - ref + NB.HALF_SC) / L.FS * n).astype(np.complex64)
            if any(abs(fc - g) < 150e3 for g in done):
                continue
            done.append(fc)
            fr = fc + cfo                                         # the carrier where the NPSS says it is
            band, earfcn = lte_band(fc)
            known = self._known("NB-IoT", fr, 5e3)
            if known and now - known.get("decoded", 0) < REDECODE_S:
                self._seen(known["key"], level(fr, 90e3))
                continue
            best = None
            for k in range(min(4, (len(y) - t) // L.FRAME)):
                r = NB.nsss_detect(y, t + k * L.FRAME, cfo)
                if r and (best is None or r[2] > best[2]):
                    best = r
            if not best or best[2] < NB_NSSS_MIN:
                continue
            same = known and known["pci"] == best[0]
            c = {"key": known["key"] if same else f"NB:{round(fr / 1e3)}:{best[0]}", "tech": "NB-IoT", "freq_hz": round(fr), "band": f"B{band}",
                 "chan": f"EARFCN {earfcn}", "id_name": "PCI", "pci": best[0], "npss": round(q, 2),
                 "nsss_q": round(best[2], 2), "level_db": round(level(fr, 90e3), 1),
                 "freq_off_hz": round(min((fr - round(fr / 1e5) * 1e5 - d for d in (-7.5e3, -2.5e3, 0, 2.5e3, 7.5e3)),
                                          key=abs))}                   # from the nearest place an anchor can have
            net = self._nb_network(x, fs, fc - center, t, cfo, c)
            self._update(dict(c, **net), full="tac" in net)

    def _nb_network(self, x, fs, offset, t, cfo, c):
        """What MIB-NB and SIB1-NB say about the cell c (its NPSS at sample t of the 1.92 MS/s signal); {} when they
        are not read. A short capture only asks for a longer one."""
        now = time.time()
        if now < self.nb_retry.get(c["key"], 0):
            return {}
        if len(x) < 0.95 * CAPTURE_S * fs:
            self.longer = True
            return {}
        self.nb_retry[c["key"]] = now + NB_RETRY_S
        r = NB.read_cell(NB.to_nb(x, fs, offset), t, cfo, c["pci"], c["freq_off_hz"] / c["freq_hz"] * 1e6)
        if r.get("sib1"):
            self.nb_again = 0
        else:
            self.nb_again += 1
            if self.nb_again == 1:
                del self.nb_retry[c["key"]]
        if not r:
            return {}
        out = {"mode": NB.MODES[r["mib"]["mode"]], "ports": r["mib"]["ports"]}
        s = r["sib1"]
        if s:
            nets = [dict(id=f"{p['mcc']}-{p['mnc']}", reserved=p["reserved"]) for p in s["plmns"]]
            for n in nets:
                n["op"] = OPERATORS.get(n["id"], n["id"])
            main = next((p for p in s["plmns"] if not p["reserved"]), s["plmns"][0])    # the one that serves its phones
            out.update(mcc=main["mcc"], mnc=main["mnc"], tac=s["tac"], ci=s["ci"], plmns=nets, barred=s["barred"],
                       rxlev_min=s["rxlev_min"], qual_min=s["qual_min"], p_max=s.get("p_max"), fbi=s["fbi"],
                       si_tag=r["mib"]["tag"])
        return out

    # ---------- the cell list ----------

    def _known(self, tech, f, tol):
        """The cell of the list on this carrier, the newest one (None = a new carrier)."""
        with self.lock:
            return max((c for c in self.cells.values() if c["tech"] == tech and abs(c["freq_hz"] - f) < tol),
                       key=lambda c: c["last"], default=None)

    def _seen(self, key, lvl):
        with self.lock:
            c = self.cells.get(key)
            if not c:
                return
            c["last"] = round(time.time(), 1)
            c["seen"] = c.get("seen", 0) + 1
            if lvl is not None:
                c["level_db"] = round(lvl, 1)
            out = dict(c)
        self.on_event("cellscan", out)

    def _update(self, c, full):
        now = round(time.time(), 1)
        with self.lock:
            old = self.cells.get(c["key"])
            if old is None and len(self.cells) >= MAX_CELLS:
                oldest = min(self.cells, key=lambda k: self.cells[k]["last"])
                del self.cells[oldest]
            merged = dict(old or {"first": now, "seen": 0})
            for k, v in c.items():
                if k in ("si", "neigh", "arfcns"):          # sent in parts: a capture has only some of them
                    merged[k] = sorted(set(merged.get(k, [])) | set(v))
                elif v is not None or k not in merged:
                    merged[k] = v
            merged["last"] = now
            merged["seen"] = merged.get("seen", 0) + 1
            if full:
                merged["decoded"] = now
            mm = f"{merged.get('mcc')}-{merged.get('mnc')}" if merged.get("mcc") else None
            merged["op"] = OPERATORS.get(mm, mm) if mm else None
            self.cells[c["key"]] = merged
            out = dict(merged)
        self.on_event("cellscan", out)

    def _emit_state(self):
        self.on_event("cellscanstate", self.info())


def register(app, scanner, receiver):
    """GET /api/cellscan: the state and the cells; POST {"sweep": "800" / "all" / null = stop}; DELETE clears the list."""
    from flask import jsonify, request

    def tune(hz, center):
        """The same way as tuning on the page. None = OK, else the error."""
        with app.test_client() as c:
            res = c.post("/api/set", json={"tune_hz": hz, "center_hz": center})
        return None if res.status_code == 200 else (res.get_json() or {}).get("error", "refused")

    def bands():
        lo, hi = receiver.tune_range()
        return [{"id": b, "label": lb} for b, lb, a, z in SWEEPS if lo <= a and z <= hi]

    def sweep(band):
        ids = [b["id"] for b in bands()]
        return scanner.start_sweep(ids if band == "all" else [b for b in ids if b == band], receiver.fs,
                                   lambda: (receiver.cfg["tune_hz"], receiver.cfg["center_hz"]), tune)

    scanner.sweeper = sweep
    scanner.gain = lambda: receiver.cfg.get("gain")

    @app.route("/api/cellscan", methods=["GET", "POST", "DELETE"])
    def api_cellscan():
        if request.method == "DELETE":
            scanner.clear()
            return jsonify(ok=True)
        if request.method == "POST":
            band = (request.get_json(force=True) or {}).get("sweep")
            if not band:
                scanner.stop_sweep()
                return jsonify(ok=True)
            err = scanner.request_sweep(band)
            return (jsonify(error=err), 409) if err else jsonify(ok=True)
        return jsonify(dict(scanner.info(), list=scanner.cell_list(), stale_s=STALE_S, bands=bands()))
