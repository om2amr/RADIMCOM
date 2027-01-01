"""TUNE finds the level: the most power with the FT-897's ALC at (almost) 0, kept as DRIVE of the band (txdrive.py).

Runs with every TUNE, the key beside MIC and the one of FT8 (not ATUNE, BW TEST and FM). It waits until the antenna tuner is
done (no HIGH SWR, a steady PO), then moves the level and reads PWR and ALC (rigfollow, CAT 0xF7, 0xBD):
  1. ALC over alc_ok (DRIVE: 2 of 15, FREEDV: 0): down by DOWN_DB until it is not. Else up by UP_DB until it is, or 0 dB
     is reached.
  2. The span between the two is halved down to FINE_DB.
     PWR and ALC flicker by a step or two: of READS readings per level the middle one counts, so one peak does not give a
     good level away. FREEDV (ALC 0): the highest of READS_0, there a peak spreads the signal.
  3. The result is the level with the highest PWR of those with the ALC at alc_ok or less, checked again, then saved. The ALC
     flickers by 1 and creeps up while the radio warms: when the check fails, down by FINE_DB until it holds.
Only a finished search is saved: TUNE ended earlier, HIGH SWR, no ALC reading or DRIVE moved by hand leave the old value.
The result is that of the power set on the radio. The tone is as strong as FT8 (mictx matches the TUNE key's tone to it).
With "tune_drive" of rig.json off (SETTINGS > FT-897 > TX LEVEL) TUNE is only a tone at the DRIVE set by hand: no search.
TUNE of the FREEDV tab does the same with the ALC at 0 and saves the FREEDV level (mictx.FdvLevel); DRIVE stays.

Cost: a thread that sleeps, while TUNE runs only; one more CAT read of ~3 ms every 0.2 s.
"""
import threading
import time

SETTLE_S = 1.2          # no HIGH SWR and the PO within 1 step for this long: the tuner is done (as atune.py)
SWR_SETTLE_S = 2.5      # the same after a HIGH SWR: the tuner may still go on to a better match
TX_MIN_S = 2.5          # the tuner has at least this long from keying before the level is moved (as atune.py)
LEVEL_S = 0.5           # from a new level to its meter reading: the audio waiting (0.2 s), the sound card, the radio
READS = 5               # ALC and PWR readings per level, the middle one counts; fewer when most of them agree already
READS_0 = 2             # the same for a level that allows no ALC (FREEDV): the highest one counts
READ_MAX_S = 2.0        # no ALC reading for this long: the radio does not give it
BAD_N, BAD_S = 5, 3.0   # so many garbled CAT replies within this time: RF on the CAT line, PWR / ALC / SWR mean nothing
BAD_FROM_S = 9.0        # not told before: while the tuner works there may be RF everywhere (its cycle takes up to 6 s)
TOTAL_S = 26.0          # the whole search; TUNE itself ends at 30 s
DOWN_DB, UP_DB, FINE_DB = 3.0, 3.0, 0.5
STEP_S = 0.05


BAD_CAT = ("RF from the antenna garbles the CAT replies of the radio (PWR, ALC and SWR cannot be read): less power, ferrites on the "
           "CAT and USB cable, check the SWR on the tuner")


class Quit(Exception):
    """The search ends without a result; the text is shown to the user ("" = nothing to say)."""


class BadCat(Quit):
    """RF garbles the CAT replies."""


class HighSwr(Exception):
    pass


class AlcTune:
    """follow: rigfollow.RigFollow; drive: txdrive.Drive. start() with TUNE, stop() when it ends."""

    def __init__(self, follow, drive, on_change=None, clock=time.monotonic, wait=None):
        self.follow, self.drive, self.on_change, self.clock = follow, drive, on_change, clock
        self.level = drive              # what this search sets: Drive or mictx.FdvLevel
        self.wait = wait or (lambda ev, s: ev.wait(s))
        self.lock = threading.Lock()
        self.ev = None                  # the stop event of the running search
        self.guards = []                # AlcGuard of the senders: their cuts end with a level found
        self.at = None                  # the level tried now
        self.state = {"state": "", "db": None, "msg": "", "t": 0.0, "what": "", "max": 0, "bad_cat": False}
        self.bad, self.bad_n = [], 0    # when garbled CAT replies came; the radio's counter of them

    def busy(self):
        return self.ev is not None

    def start(self, apply=None, level=None, over=None):
        """apply(dB): sets the level of a sound already made (FT8); None: the sender asks Drive.db() itself.
        level: what is set and saved in place of DRIVE (mictx.FdvLevel).
        over(): called from the thread of the search when it has ended, level found or not (FT8 ends its TUNE)."""
        self.stop()
        with self.lock:
            self.level = level or self.drive
            ev = self.ev = threading.Event()
        self._say("wait")
        th = threading.Thread(target=self.run, args=(ev, apply, over), name="txauto", daemon=True)
        th.start()
        return th

    def stop(self):
        with self.lock:
            ev, self.ev = self.ev, None
            if ev is not None:
                ev.set()
                self.level.trial = None
                self.follow.want_alc = False
            self.state = dict(self.state, state="", msg="")     # a finished search too: the next TX may be without one

    def _say(self, state, db=None, msg="", bad_cat=False):
        self.state = {"state": state, "db": db, "msg": msg, "t": time.time(), "what": self.level.short, "max": self.level.alc_ok, "bad_cat": bad_cat}
        if self.on_change:
            self.on_change()

    # ---------- the search ----------
    def run(self, ev, apply=None, over=None):
        band, best, po, alc, msg, level, bad_cat = "", None, 0, 0, "", self.level, False
        self.follow.want_alc = True
        self.at = None
        try:
            while not self.follow.transmitting():
                self._pause(ev, tx=False)
            self.t0 = self.clock()
            self.bad, self.bad_n = [], self._garbled()
            swr = False
            for _ in range(3):
                self._settle(ev, swr)
                band = self.drive.band()
                mode = str(self.follow.radio.get("mode") or "")
                if not band or mode.startswith("PKT"):
                    raise Quit("")              # the level is not for this frequency / for FM
                if not mode.startswith("DIG"):
                    raise Quit(f"The radio is in {mode or 'an unknown mode'}, not DIG: is a menu open on the radio? Close it")
                try:
                    found = self._search(ev, apply)
                    if self._cat_bad():
                        raise BadCat(BAD_CAT)
                    best, po, alc = found
                    break
                except HighSwr:
                    self._say("wait")           # the tuner works again
                    swr = True
            else:
                raise Quit("HIGH SWR came back while the level was set")
        except Quit as e:
            msg, bad_cat = str(e), isinstance(e, BadCat)
        except Exception as e:                  # never leaves TUNE with a trial level
            msg = f"{type(e).__name__}: {e}"
        with self.lock:
            if self.ev is not ev:               # stopped: TUNE has ended
                return
            self.ev = None
            self.follow.want_alc = False
        if best is not None:
            try:                                # not under the lock: FdvLevel takes that of MicTx, whose tune() calls stop()
                level.set(band, best)
            except (OSError, ValueError) as e:
                best, msg = None, f"not saved: {e}"
        level.trial = None
        name = level.name(band)
        if best is not None:
            for g in self.guards:
                g.cuts.clear()
            self._say("done", best, f"{name} {best:g} dB (PWR {po} / 15, ALC {alc})")
        elif msg:
            self._say("fail", None, f"TUNE: {name} left as it was. {msg}", bad_cat)
        else:
            self._say("")
        if best is None and apply:
            apply(level.db())
        if over and self.state["state"] in ("done", "fail"):        # not when the level was moved by hand
            over()

    def _garbled(self):
        return getattr(getattr(self.follow, "rig", None), "garbled", 0)

    def _cat_bad(self):
        """RF on the CAT line now: BAD_N garbled replies in the last BAD_S."""
        n, now = self._garbled(), self.clock()
        self.bad = [t for t in self.bad if now - t < BAD_S] + [now] * max(0, n - self.bad_n)
        self.bad_n = n
        return len(self.bad) >= BAD_N

    def _pause(self, ev, tx=True):
        if self.wait(ev, STEP_S) or ev.is_set():
            raise Quit("")
        if not tx:
            return
        if not self.follow.transmitting():
            raise Quit("")
        if self.at is not None and self.level.trial != self.at:
            raise Quit("")                      # the level was moved by hand: that value counts
        if self._cat_bad() and self.clock() - self.t0 > BAD_FROM_S:
            raise BadCat(BAD_CAT)
        if self.clock() - self.t0 > TOTAL_S:
            raise Quit("not finished in time (the tuner, HIGH SWR?)")

    def _settle(self, ev, swr=False):
        """Until the tuner is done; swr: there was a HIGH SWR already."""
        since = po0 = None
        while True:
            r = dict(self.follow.radio)
            po, now = r.get("po"), self.clock()
            swr = swr or bool(r.get("high_swr"))
            if po is None or r.get("high_swr"):
                since = None
            elif since is None or abs(po - po0) > 1:
                since, po0 = now, po
            elif now - since >= (SWR_SETTLE_S if swr else SETTLE_S) and now - self.t0 >= TX_MIN_S:
                return
            self._pause(ev)

    def _alc(self, ev, apply, db):
        """(ALC, PWR 0-15) with the level at db: the middle one of READS readings, at ALC 0 the highest of READS_0."""
        self.at = self.level.trial = db
        if ev.is_set():                         # stop() came in between: it must not leave a trial level behind
            self.level.trial = None
            raise Quit("")
        if apply:
            apply(db)
        self._say("search", db)
        t = self.clock()
        while self.clock() - t < LEVEL_S:
            self._pause(ev)
        ok = self.level.alc_ok
        most = READS // 2 + 1
        n, alc, po, t = self.follow.alc_n, [], [], self.clock()
        while len(alc) < READS_0 if not ok else max(sum(a <= ok for a in alc), sum(a > ok for a in alc)) < most:
            self._pause(ev)
            r = self.follow.radio
            if r.get("high_swr"):
                raise HighSwr
            if self.follow.alc_n != n and r.get("alc") is not None:
                n, t = self.follow.alc_n, self.clock()
                alc.append(r["alc"])
                po.append(r.get("po") or 0)
            elif self.clock() - t > READ_MAX_S:
                raise Quit("the radio gives no ALC reading")
        i = (len(alc) - 1) // 2 if ok else -1
        return sorted(alc)[i], sorted(po)[i]

    def _search(self, ev, apply):
        """-> (level, PWR, ALC): the most power among the levels tried with the ALC at alc_ok of the level or less."""
        (bottom, full), alc_ok = self.level.limits, self.level.alc_ok
        good = {}                               # level: (PWR, ALC), the last reading of it

        def ok(db):
            alc, po = self._alc(ev, apply, db)
            good.pop(db, None)
            if alc <= alc_ok:
                good[db] = (po, alc)
            return alc <= alc_ok

        x = min(full, max(bottom, self.level.db()))
        hi = lo = None                          # too much ALC at hi, fine at lo
        while hi is None or lo is None:
            if ok(x):
                lo = x
                if x >= full:
                    break
                x = min(full, x + UP_DB)
            else:
                if x <= bottom:
                    raise Quit(f"The ALC moves even at {bottom:g} dB: lower the Windows volume or menu 037 DIG GAIN")
                hi, x = x, max(bottom, x - DOWN_DB)
        while hi is not None and hi - lo > FINE_DB:
            x = round((hi + lo) / 2, 1)
            if ok(x):
                lo = x
            else:
                hi = x
        best = max(good, key=lambda db: (good[db][0], db))         # equal on the coarse PWR meter: the higher level
        if not good[best][0]:
            raise Quit("No power: does the sound get to the radio?")
        while best != self.at and not ok(best):     # not the last level tried: gone back to, is it still fine?
            if best <= bottom:
                raise Quit("The ALC does not stay low")
            best = max(bottom, round(best - FINE_DB, 1))
        return best, *good[best]


FDV_LIMIT = 0               # the ALC allowed on the air in FREEDV (it spreads this signal); SSB, FT8 / LQ8: rig.json "alc_max"


class AlcGuard:
    """On the air with the ALC over the limit of the mode: the level goes down by itself until it is not.

    The cut is kept per mode and band until RADIMCOM ends, so the next over starts right; the saved settings are not
    touched. A moved level or DRIVE, and every finished TUNE, start again without a cut. It never raises the level. No
    thread and no lock: reading() comes from the CAT loop (rigfollow.step), the rest from the sender."""
    MAX_DB = 10.0               # it takes away at most this much
    CONFIRM = 2                 # so many readings over the limit in a row: one alone may be garbled

    def __init__(self, clock=time.monotonic):
        self.clock, self.key, self.limit, self.cuts = clock, None, 0, {}    # key: (level it belongs to, cut dB)
        self.seen, self.quiet_to = 0, 0.0

    def begin(self, key, limit):
        """An over starts: key = (mode, band ...). A changed limit starts without a cut."""
        self.key, self.limit, self.seen, self.quiet_to = (key, limit), limit, 0, 0.0

    def cut(self):
        return self.cuts.get(self.key, (None, 0.0))[1]

    def level(self, base):
        """The level to send for the set one."""
        if self.cuts.get(self.key, (None, 0.0))[0] != base:
            self.cuts[self.key] = (base, 0.0)
        return base - self.cut()

    def reading(self, alc):
        """An ALC reading of the over; True = the level goes down."""
        now = self.clock()
        if alc is None or now < self.quiet_to:                  # the last cut is not on the meter yet
            return False
        over = alc - self.limit
        self.seen = self.seen + 1 if over > 0 else 0
        base, cut = self.cuts.get(self.key, (None, 0.0))
        if self.seen < self.CONFIRM or base is None or cut >= self.MAX_DB:
            return False
        self.cuts[self.key] = (base, min(self.MAX_DB, cut + (2.0 if over >= 4 else 1.0 if over >= 2 else 0.5)))
        self.seen, self.quiet_to = 0, now + LEVEL_S
        return True
