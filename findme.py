"""FIND_ME (ROTOR CONTROL › FIND_ME): the direction of the tuned signal, found by turning the antenna all the way round.

The VFO that hears the rotor antenna runs it, in its own thread, so it goes on (and puts everything back) when the page is
closed. The rotor is asked over HTTP: its serial port belongs to the first VFO. One run:
  1. AGC+ off, the gain fixed a little under what AGC+ had (GAIN_BACK_DB): a gain that moves would make the levels of two
     directions incomparable. app.py refuses a change of the gain meanwhile (locked()).
  2. Azimuth, once round and back, without stopping, from the end of the round nearer to the antenna. The S-meter
     of every block goes with the position read at that time. The position comes late (K3NG, the median filter, the length
     of a block), so the two passes are shifted against each other until they agree (LAGS); how well they agree also
     tells a steady signal from a keyed or fading one.
  3. With ELEVATION: the antenna to the azimuth found, 0-90 degrees up and down.
  4. The gain and AGC+ back, the result into data/findme.json, the antenna to the maximum found; without one (stopped, an
     error, no direction) back to where it was.
The rotor is driven by its K3NG azimuth (0-450) in steps under 180 degrees: K3NG takes 0-360 and goes to the nearer of the
two places, so a longer step could turn the other way round through the overlap.

Levels are averaged as power, not as dB. Cost: nothing while it does not run; a run is a request to the rotor every 0.15 s and
some hundred numbers.
"""
import json
import math
import os
import threading
import time

import numpy as np

FILE = "findme.json"
KEEP = 30                       # saved results
BIN = 5.0                       # degrees of a bar
EL_TOP = 90.0
OVER = 8.0                      # the round goes this far past 360 degrees: K3NG stops up to 5 degrees short of its target
STEP, NEAR = 90.0, 30.0         # degrees of a waypoint, and how near it the next one is sent (their sum stays under 180)
TOL = 6.0                       # the rotor counts as arrived within this (its dead band is 5 degrees)
POLL_S = 0.15
STILL_S = 0.8                   # standing this long near the target = arrived
STUCK_S = 12.0                  # standing this long elsewhere = it does not move (the rotor itself gives up after 10 s)
MOVE_S = 150.0                  # one pass must not take longer
SETTLE_S = 1.0                  # after the gain was changed
GAIN_BACK_DB = 6.0              # the signal may be much stronger in another direction
GAIN_STEP_DB = 10.0             # overloaded: this much less and once more from the start
TRIES = 3
CLIP, CLIP_BLOCKS = 3e-4, 3     # clipped share of the samples, in this many blocks of a pass = overloaded
LAGS = np.arange(0.0, 1.55, 0.05)
LAG_S = 0.55                    # when the passes do not tell it (measured 2026-12-29 on TETRA carriers)
TUNE_HZ = 2000.0                # a smaller step of the VFO (AFC) does not end the run
FLAT_DB = 3.0                   # less difference between the directions = no direction
DIFFER_DB = 3.0                 # the passes differ by more = a keyed or fading signal
SECOND_DEG, SECOND_DB = 30.0, 3.0   # another maximum at least this far away; within this level = not sure which one it is

RESTORE = {}                    # settings of the VFO before the run, for the saved config: a crash must not leave AGC+ off


def saved_cfg(c):
    return {**c, **RESTORE} if RESTORE else c


class Stopped(Exception):
    """The run ends early; the text says why. back: the antenna is put back."""

    def __init__(self, text, back=True):
        super().__init__(text)
        self.back = back


class Overload(Exception):
    pass


# ---------- the arithmetic ----------
def wrap(d):
    return (d + 180.0) % 360.0 - 180.0


def bins_of(axis):
    return np.arange(0.0, 360.0, BIN) if axis == "az" else np.arange(0.0, EL_TOP + BIN / 2, BIN)


def curve(p, axis, lag):
    """One pass {"met": [(t, dB)], "rot": [(t, degrees)]} -> mean power of each bar (nan = not measured)."""
    n = len(bins_of(axis))
    if len(p["met"]) < 2 or len(p["rot"]) < 2:
        return np.full(n, np.nan)
    (t, db), (rt, pos) = np.array(p["met"], float).T, np.array(p["rot"], float).T
    ok = (t + lag >= rt[0]) & (t + lag <= rt[-1])
    k = np.round(np.interp(t[ok] + lag, rt, pos) / BIN).astype(int)
    k = k % n if axis == "az" else np.clip(k, 0, n - 1)
    cnt = np.bincount(k, minlength=n)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.bincount(k, 10 ** (db[ok] / 10), n) / cnt


def _db(x):
    with np.errstate(invalid="ignore", divide="ignore"):
        return 10 * np.log10(x)


def find_lag(passes, axis):
    """(seconds the position comes late, how the passes agree: correlation, rms difference in dB). None, None = one pass."""
    if len(passes) < 2:
        return LAG_S, None, None

    def agree(lag):
        a, b = (_db(curve(p, axis, lag)) for p in passes[:2])
        ok = np.isfinite(a) & np.isfinite(b)
        if ok.sum() < 6 or a[ok].std() < 1e-6 or b[ok].std() < 1e-6:
            return 0.0, None
        return float(np.corrcoef(a[ok], b[ok])[0, 1]), float(np.sqrt(np.mean((a[ok] - b[ok]) ** 2)))

    lag = float(max(LAGS, key=lambda v: agree(v)[0]))
    # a wide or a weak lobe fits at any shift, and at the ends of the range the shift is not one
    if agree(lag)[0] < 0.6 or not LAGS[0] < lag < LAGS[-1]:
        lag = LAG_S
    return (lag,) + agree(lag)


def work_out(passes, axis):
    """The passes of one axis -> the bars (dB under the maximum), the maximum, its width, the second direction, the doubts."""
    lag, corr, rms = find_lag(passes, axis)
    c = np.array([curve(p, axis, lag) for p in passes])
    seen = np.isfinite(c)
    with np.errstate(invalid="ignore", divide="ignore"):
        db = _db(np.where(seen, c, 0.0).sum(axis=0) / seen.sum(axis=0))
    x, n, ok = bins_of(axis), len(db), np.isfinite(db)
    out = {"axis": axis, "bin": BIN, "lag": round(lag, 2), "rms": None if rms is None else round(rms, 1), "bars": [None] * n,
           "peak": None, "level": None, "width": None, "second": None, "flat": True, "why": ""}
    if ok.sum() < n * 0.6:
        out["why"] = "too few readings"
        return out
    ring = axis == "az"
    full = np.interp(x, x[ok], db[ok], period=360.0) if ring else np.interp(x, x[ok], db[ok])
    i, top = int(np.argmax(full)), float(full.max())
    out["bars"] = [round(float(v) - top, 1) if k else None for v, k in zip(db, ok)]
    out["level"] = round(top, 1)
    at = (lambda k: full[k % n]) if ring else (lambda k: full[k] if 0 <= k < n else -np.inf)
    # the maximum between the bars: a parabola through the three highest
    l, r = at(i - 1), at(i + 1)
    bend = l - 2 * top + r
    frac = 0.5 * (l - r) / bend if np.isfinite(bend) and bend < 0 else 0.0
    peak = x[i] + BIN * float(np.clip(frac, -0.5, 0.5))
    out["peak"] = round(peak % 360.0 if ring else peak, 1)

    def edge(step):
        """Bars from the maximum to where the level falls 3 dB; None = never."""
        for k in range(1, n if ring else n + 1):
            v = at(i + step * k)
            if not np.isfinite(v):
                return None
            if v < top - 3.0:
                before = at(i + step * (k - 1))
                return k - 1 + (before - (top - 3.0)) / (before - v)
        return None

    lo, hi = edge(-1), edge(1)
    if lo is not None and hi is not None and (lo + hi) * BIN < 360:
        out["width"] = round((lo + hi) * BIN)
    out["flat"] = bool(top - np.percentile(full, 10) < FLAT_DB)
    if out["flat"]:
        out["why"] = "the level is nearly the same in all directions"
    far = [k for k in range(n) if at(k) >= at(k - 1) and at(k) >= at(k + 1)
           and abs(wrap(x[k] - x[i]) if ring else x[k] - x[i]) >= SECOND_DEG
           and (lo is None or hi is None or not -lo <= (wrap(x[k] - x[i]) if ring else x[k] - x[i]) / BIN <= hi)]
    if far and not out["flat"]:
        k = max(far, key=at)
        out["second"] = {"at": float(x[k]), "db": round(float(at(k)) - top, 1)}
    return out


def doubts(r):
    """What makes the result of an axis unsure, for the page."""
    if r["why"]:
        return [r["why"]]
    out = []
    if r["rms"] is not None and r["rms"] > DIFFER_DB:
        out.append(f"the two passes differ by {r['rms']:.1f} dB: a keyed or fading signal")
    if r["second"] and r["second"]["db"] >= -SECOND_DB:
        out.append(f"nearly as strong at {r['second']['at']:.0f}°: a reflection, another TX?")
    return out


# ---------- the run ----------
class FindMe:
    def __init__(self, vfo, rotor, path, name="", clock=time.monotonic, sleep=time.sleep):
        """vfo.get() -> {"hz", "mode", "gain", "gains", "smart_agc", "why": reason it cannot run or ""},
        vfo.update({"gain" / "smart_agc"}); rotor(body or None) -> the state of /api/rotor (OSError, ValueError)."""
        self.vfo, self.rotor, self.path, self.name = vfo, rotor, path, name
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.thread = None
        self.abort = threading.Event()
        self.state, self.msg, self.error = "idle", "", ""       # state: idle / run / back
        self.axis, self.passes, self.cur, self.result = "az", [], None, None
        self.with_el, self.done = False, 0.0
        self.t0 = 0.0
        self.pos, self.level, self.clips = None, None, 0
        self.hz, self.mode = None, ""

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def locked(self):
        """The gain must not be changed now."""
        return self.state == "run"

    def feed(self, db, clip):
        """The S-meter (dB) and the clipped share of every block, from the receiver."""
        if self.state != "run":
            return
        self.level = db
        if clip > CLIP:
            self.clips += 1
        cur = self.cur
        if cur is not None and math.isfinite(db):
            cur["met"].append((self.clock(), db))

    def start(self, el=False, at_el=0.0):
        with self.lock:
            if self.running():
                raise ValueError("FIND_ME is running")
            v = self.vfo.get()
            if v["why"]:
                raise ValueError(v["why"])
            i = self.rotor(None)
            why = (i.get("fault") or i.get("error") or ("" if i.get("connected") else "the rotor is not connected (SETTINGS)")
                   or ("satellite tracking moves the rotor: switch TRACK off first" if i.get("tracker") else "")
                   or ("" if i.get("az") is not None and i.get("k3ng_az") is not None else "the rotor gives no position"))
            if not why and el and i.get("el") is None:
                why = "the rotor gives no elevation"
            if why:
                raise ValueError(why)
            self.abort.clear()
            self.hz, self.mode = v["hz"], v["mode"]
            self.with_el, self.axis, self.passes, self.cur, self.result = bool(el), "az", [], None, None
            self.state, self.msg, self.error, self.done, self.t0 = "run", "starting", "", 0.0, time.time()
            self.thread = threading.Thread(target=self._run, args=(v, i, at_el), name="findme", daemon=True)
            self.thread.start()

    def stop(self):
        self.abort.set()

    def status(self):
        out = {"state": self.state, "msg": self.msg, "error": self.error, "vfo": self.name, "with_el": self.with_el,
               "done": round(self.done, 3), "axis": self.axis, "pos": self.pos, "level": self.level, "result": self.result,
               "hz": self.hz, "mode": self.mode}
        if self.state == "run":            # the bars so far
            passes = [{"met": list(p["met"]), "rot": list(p["rot"])} for p in self.passes + ([self.cur] if self.cur else [])]
            c = np.array([curve(p, self.axis, LAG_S) for p in passes]) if passes else None
            if c is not None and np.isfinite(c).any():
                db = _db(np.nanmax(np.where(np.isfinite(c), c, 0.0), axis=0))
                top = db[np.isfinite(db)].max()
                out["live"] = [round(float(v - top), 1) if np.isfinite(v) else None for v in db]
        return out

    # ---------- inside the thread ----------
    def _poll(self, i=None):
        """The state of the rotor; ends the run when something came between."""
        i = self.rotor(None) if i is None else i
        if i.get("fault") or i.get("error"):
            raise Stopped(f"rotor: {i.get('fault') or i['error']}", back=False)
        if i.get("az") is None or i.get("k3ng_az") is None:
            raise Stopped("the rotor gives no position", back=False)
        self.raw = i["k3ng_az"]
        self.pos = [round(i["az"], 1), None if i.get("el") is None else round(i["el"], 1)]
        if self.state == "run":
            if self.abort.is_set():
                raise Stopped("stopped")
            v = self.vfo.get()
            if abs(v["hz"] - self.hz) > TUNE_HZ or v["mode"] != self.mode:
                raise Stopped("the VFO was tuned elsewhere")
            if v["gain"] != self.gain or v["smart_agc"]:
                raise Stopped("the gain was changed")
            if self.clips >= CLIP_BLOCKS:
                raise Overload
        return i

    def _goto(self, az, el):
        self.sent = (round(az % 360.0, 1) % 360.0, round(min(max(el, 0.0), 180.0), 1))
        i = self.rotor({"goto": list(self.sent)})
        if "az" not in i:
            raise Stopped(f"rotor: {i.get('error') or 'refused'}", back=False)

    def _move(self, raw, el, part=0.0):
        """To the K3NG azimuth and the true elevation, recording into self.cur; part: its share of the progress."""
        cal = self.cal
        scale = (cal[1] - cal[0]) / 450.0
        i = self._poll()
        start, el0 = i["k3ng_az"], i.get("el") or 0.0
        way, up = start, raw >= start
        done0, t0 = self.done, self.clock()
        still, last = t0, None
        while True:
            if way != raw and (abs(i["k3ng_az"] - way) <= NEAR):
                way = raw if abs(raw - way) <= STEP else way + (STEP if up else -STEP)
                self._goto(cal[0] + way * scale, el)
                self.sleep(POLL_S)
                i = self._poll()
            elif last is None:
                self._goto(cal[0] + raw * scale, el)       # only the elevation, or already near
                self.sleep(POLL_S)
                i = self._poll()
            now = self.clock()
            t = i.get("target")
            if t is None:
                raise Stopped("the rotor was stopped", back=False)
            if abs(wrap(t[0] - self.sent[0])) > 1 or abs(t[1] - self.sent[1]) > 1:
                raise Stopped("something else turned the rotor", back=False)
            here = (i["k3ng_az"], i.get("el") or 0.0)
            if self.cur is not None:
                self.cur["rot"].append((now, cal[0] + here[0] * scale if self.axis == "az" else here[1]))
            if last is None or abs(here[0] - last[0]) > 0.4 or abs(here[1] - last[1]) > 0.4:
                still, last = now, here
            off = max(abs(here[0] - raw) * scale, abs(here[1] - el) if i.get("el") is not None else 0.0)
            whole = max(abs(raw - start) * scale, abs(el - el0), 1.0)
            self.done = done0 + part * min(max(1 - off / whole, 0.0), 1.0)
            if way == raw and off <= TOL and now - still >= STILL_S:
                break
            if now - still > STUCK_S:
                raise Stopped("the rotor does not move")
            if now - t0 > MOVE_S:
                raise Stopped("the rotor takes too long")
            self.sleep(POLL_S)
            i = self._poll()
        self.done = done0 + part

    def _pass(self, raw, el, part):
        self.cur = {"met": [], "rot": []}
        self._move(raw, el, part)
        cur, self.cur = self.cur, None
        if len(cur["met"]) < 10:
            raise Stopped("no level from the receiver: is this VFO running?")
        self.passes.append(cur)

    def _set_gain(self, g):
        self.gain = g
        self.vfo.update({"gain": g})
        end = self.clock() + 5.0
        while self.vfo.get()["gain"] != g or self.vfo.get()["smart_agc"]:     # taken over with the next block
            if self.clock() > end:
                raise Stopped("the receiver does not take the gain")
            self.sleep(0.05)
        self.sleep(SETTLE_S)
        self.clips = 0

    def _raw(self, az):
        """The K3NG azimuth of a true one: of two (the overlap) the one nearer to the antenna."""
        scale = (self.cal[1] - self.cal[0]) / 450.0
        raw, turn = (az - self.cal[0]) / scale, 360.0 / scale
        if raw < 0:
            raw += turn
        return raw + turn if raw + turn < 450.0 and abs(raw + turn - self.raw) < abs(raw - self.raw) else raw

    def _measure(self, at_el):
        cal, share = self.cal, 0.5 if self.with_el else 1.0
        scale = (cal[1] - cal[0]) / 450.0
        lo = max(0.0, -cal[0] / scale)                      # K3NG azimuth of north, or its stop when north is under it
        hi = min(450.0, lo + (360.0 + OVER) / scale)
        self.axis, self.passes, self.cur, self.done = "az", [], None, 0.0
        now = self._poll()["k3ng_az"]
        near, far = (hi, lo) if abs(now - hi) < abs(now - lo) else (lo, hi)
        self.msg = "azimuth: to the start"
        self._move(near, at_el, 0.1 * share)
        self.msg = "azimuth: round"
        self._pass(far, at_el, 0.45 * share)
        self.msg = "azimuth: back"
        self._pass(near, at_el, 0.45 * share)
        az = work_out(self.passes, "az")
        res = {"az": az, "el": None, "at_el": at_el}
        self.result = self._result(res)
        if not self.with_el or az["why"]:
            return res
        raw = self._raw(az["peak"])
        self.msg = "elevation: to the maximum"
        self._move(raw, 0.0, 0.1 * share)
        self.axis, self.passes = "el", []
        self.msg = "elevation: up"
        self._pass(raw, EL_TOP, 0.45 * share)
        self.msg = "elevation: down"
        self._pass(raw, 0.0, 0.45 * share)
        res["el"] = work_out(self.passes, "el")
        return res

    def _result(self, res):
        return {**res, "id": int(self.t0 * 1000), "t": self.t0, "hz": self.hz, "mode": self.mode, "gain": self.gain, "vfo": self.name,
                "antenna": self.antenna, "doubts": {k: doubts(res[k]) for k in ("az", "el") if res.get(k)}}

    def _run(self, v, i, at_el):
        self.antenna = v.get("antenna", "")
        self.cal = i["az_cal"]
        gain0, smart = v["gain"], v["smart_agc"]
        t = i.get("target") if i.get("on_target") else None
        home_raw, home_az, home_el = i["k3ng_az"], (t or [i["az"]])[0], t[1] if t else max(i.get("el") or 0.0, 0.0)
        back, where = True, "back where it was"
        try:
            if smart:
                RESTORE["smart_agc"] = True
                self._set_gain(max([g for g in v["gains"] if g <= gain0 - GAIN_BACK_DB] or [min(v["gains"])]))
            else:
                self.gain, self.clips = gain0, 0
            for k in range(TRIES):
                try:
                    res = self._measure(at_el)
                    break
                except Overload:
                    lower = [g for g in v["gains"] if g <= self.gain - GAIN_STEP_DB]
                    if not smart or not lower or k == TRIES - 1:
                        raise Stopped("the receiver is overloaded in some direction: lower the gain")
                    self.cur = None
                    self._set_gain(max(lower))
            self.result = self._result(res)
            az, up = res["az"], res["el"]
            if not az["why"]:                       # the antenna stays on the strongest signal
                where = "at the maximum"
                home_az, home_el = az["peak"] % 360, up["peak"] if up and not up["why"] else at_el
                home_raw = self._raw(home_az)
            self._save(self.result)
        except Stopped as e:
            self.error, back = str(e), e.back
        except (OSError, ValueError) as e:
            self.error = f"rotor: {e}"
        except Exception as e:                      # the gain and the antenna go back whatever happens
            self.error = f"{type(e).__name__}: {e}"
            raise
        finally:
            self.cur = None
            self.state = "back"
            if smart:
                self.vfo.update({"smart_agc": True})
                RESTORE.clear()
            try:
                if back:
                    self.msg = "the antenna goes to the maximum" if where == "at the maximum" else "the antenna goes back"
                    self._move(home_raw, home_el)
                    self._goto(home_az, home_el)
            except (Stopped, OSError, ValueError) as e:
                self.error = self.error or f"the antenna is not {where}: {e}"
            self.state, self.msg = "idle", ""

    # ---------- the saved results ----------
    def saved(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return [r for r in json.load(f)["runs"] if isinstance(r, dict) and "id" in r]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _write(self, runs):
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"runs": runs}, f)
        os.replace(tmp, self.path)

    def _save(self, r):
        self._write([r] + self.saved()[:KEEP - 1])

    def delete(self, rid):
        self._write([r for r in self.saved() if r["id"] != rid])


def http_rotor(port):
    """The rotor through the web server of the VFO that holds it."""
    import urllib.error
    import urllib.request
    url = f"http://127.0.0.1:{port}/api/rotor"

    def ask(body=None):
        req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            return {"error": json.loads(e.read()).get("error") or str(e)}
    return ask


class Vfo:
    """The receiver as FindMe needs it."""

    def __init__(self, receiver, cfg, owner=""):
        self._receiver, self.cfg, self.owner = receiver, cfg, owner      # receiver(): made after FindMe

    def update(self, changes):
        self._receiver().update(changes)

    def get(self):
        import antennas
        c, r = self.cfg, self._receiver()
        ant = antennas.get(c.get("antenna"))
        gain = c.get("gain", "auto")
        why = ""
        if ant and not ant.get("rotor"):
            why = f"the antenna of this VFO ({ant['name']}) is not on the rotor: choose the VFO with the rotor antenna"
        elif self.owner:
            why = f"the gain of this dongle belongs to VFO {self.owner}: run FIND_ME there"
        elif r.owner_gain or r.player is not None:
            why = "FIND_ME needs a receiver of this station"
        elif gain == "auto" or c.get("rtl_agc"):
            why = "a gain that moves by itself would spoil the levels: switch AGC+ on (FIND_ME holds it) or set the gain by hand"
        elif r.scan.on:
            why = "SCAN is running"
        return {"hz": float(c["tune_hz"]), "mode": c["mode"], "gain": gain, "gains": list(r.gains or []),
                "smart_agc": bool(c.get("smart_agc")), "antenna": ant["name"] if ant else "", "why": why}


def register(app, fm, same_host):
    from flask import jsonify, request

    @app.route("/api/findme", methods=["GET", "POST"])
    def api_findme():
        """FIND_ME: GET the state, the bars so far and the saved results; POST {"start": true, "el": with elevation,
        "at_el": elevation of the round} / {"stop": true} / {"delete": id}."""
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "rotor commands are accepted only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            try:
                if body.get("start"):
                    at_el = float(body.get("at_el") or 0)
                    if not 0 <= at_el <= EL_TOP:
                        raise ValueError("the elevation of the round must be 0 to 90 degrees")
                    fm.start(bool(body.get("el")), at_el)
                elif body.get("stop"):
                    fm.stop()
                elif body.get("delete"):
                    fm.delete(int(body["delete"]))
            except (ValueError, TypeError) as e:
                return jsonify({"error": str(e)}), 409
            except OSError as e:
                return jsonify({"error": f"the rotor does not answer: {e}"}), 409
        return jsonify({**fm.status(), "saved": fm.saved() if request.args.get("saved") or request.method == "POST" else None})
