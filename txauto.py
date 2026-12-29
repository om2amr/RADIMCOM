"""TUNE finds the level: the most power with the FT-897's ALC at (almost) 0, kept as DRIVE of the band (txdrive.py).

Runs with every TUNE, the key beside MIC and the one of FT8 (not ATUNE, BW TEST and FM). It waits until the antenna tuner is
done (no HIGH SWR, a steady PO), then moves the level and reads PWR and ALC (rigfollow, CAT 0xF7, 0xBD):
  1. ALC over alc_ok (DRIVE: 2 of 15, FREEDV: 0): down by DOWN_DB until it is not. Else up by UP_DB until it is, or 0 dB
     is reached.
  2. The span between the two is halved down to FINE_DB.
  3. The result is the level with the highest PWR of those with the ALC at alc_ok or less, checked again, then saved.
Only a finished search is saved: TUNE ended earlier, HIGH SWR, no ALC reading or DRIVE moved by hand leave the old value.
The result is that of the power set on the radio. The tone is as strong as FT8 (mictx matches the TUNE key's tone to it).
TUNE of the FREEDV tab does the same with the ALC at 0 and saves the FREEDV level (mictx.FdvLevel); DRIVE stays.

Cost: a thread that sleeps, while TUNE runs only; one more CAT read of ~3 ms every 0.2 s.
"""
import threading
import time

SETTLE_S = 1.2          # no HIGH SWR and the PO within 1 step for this long: the tuner is done (as atune.py)
LEVEL_S = 0.5           # from a new level to its meter reading: the audio waiting (0.2 s), the sound card, the radio
READS = 2               # ALC readings per level, the higher one counts
READ_MAX_S = 2.0        # no ALC reading for this long: the radio does not give it
TOTAL_S = 26.0          # the whole search; TUNE itself ends at 30 s
DOWN_DB, UP_DB, FINE_DB = 3.0, 3.0, 0.5
STEP_S = 0.05


class Quit(Exception):
    """The search ends without a result; the text is shown to the user ("" = nothing to say)."""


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
        self.state = {"state": "", "db": None, "msg": "", "t": 0.0, "what": "", "max": 0}

    def busy(self):
        return self.ev is not None

    def start(self, apply=None, level=None):
        """apply(dB): sets the level of a sound already made (FT8); None: the sender asks Drive.db() itself.
        level: what is set and saved in place of DRIVE (mictx.FdvLevel)."""
        self.stop()
        with self.lock:
            self.level = level or self.drive
            ev = self.ev = threading.Event()
        self._say("wait")
        th = threading.Thread(target=self.run, args=(ev, apply), name="txauto", daemon=True)
        th.start()
        return th

    def stop(self):
        with self.lock:
            ev, self.ev = self.ev, None
            if ev is not None:
                ev.set()
                self.level.trial = None
                self.follow.want_alc = False
                self.state = dict(self.state, state="", msg="")

    def _say(self, state, db=None, msg=""):
        self.state = {"state": state, "db": db, "msg": msg, "t": time.time(), "what": self.level.short, "max": self.level.alc_ok}
        if self.on_change:
            self.on_change()

    # ---------- the search ----------
    def run(self, ev, apply=None):
        band, best, po, alc, msg, level = "", None, 0, 0, "", self.level
        self.follow.want_alc = True
        self.at = None
        try:
            while not self.follow.transmitting():
                self._pause(ev, tx=False)
            self.t0 = self.clock()
            for _ in range(3):
                self._settle(ev)
                band = self.drive.band()
                if not band or not str(self.follow.radio.get("mode") or "").startswith("DIG"):
                    raise Quit("")              # the level is not for this mode / frequency
                try:
                    best, po, alc = self._search(ev, apply)
                    break
                except HighSwr:
                    continue
            else:
                raise Quit("HIGH SWR came back while the level was set")
        except Quit as e:
            msg = str(e)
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
            self._say("fail", None, f"TUNE: {name} left as it was. {msg}")
        else:
            self._say("")
        if best is None and apply:
            apply(level.db())

    def _pause(self, ev, tx=True):
        if self.wait(ev, STEP_S) or ev.is_set():
            raise Quit("")
        if not tx:
            return
        if not self.follow.transmitting():
            raise Quit("")
        if self.at is not None and self.level.trial != self.at:
            raise Quit("")                      # the level was moved by hand: that value counts
        if self.clock() - self.t0 > TOTAL_S:
            raise Quit("not finished in time (the tuner, HIGH SWR?)")

    def _settle(self, ev):
        since = po0 = None
        while True:
            r = dict(self.follow.radio)
            po, now = r.get("po"), self.clock()
            if po is None or r.get("high_swr"):
                since = None
            elif since is None or abs(po - po0) > 1:
                since, po0 = now, po
            elif now - since >= SETTLE_S:
                return
            self._pause(ev)

    def _alc(self, ev, apply, db):
        """(ALC, PWR 0-15) with the level at db, the highest of READS readings."""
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
        n, top, power, got, t = self.follow.alc_n, 0, 0, 0, self.clock()
        while got < READS:
            self._pause(ev)
            r = self.follow.radio
            if r.get("high_swr"):
                raise HighSwr
            if self.follow.alc_n != n and r.get("alc") is not None:
                n, top, got = self.follow.alc_n, max(top, r["alc"]), got + 1
                power = max(power, r.get("po") or 0)
            elif self.clock() - t > READ_MAX_S:
                raise Quit("the radio gives no ALC reading")
        return top, power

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
        while good:
            best = max(good, key=lambda db: (good[db][0], db))     # equal on the coarse PWR meter: the higher level
            if not good[best][0]:
                raise Quit("No power: does the sound get to the radio?")
            if best == self.at or ok(best):     # the last level tried, or gone back to and still fine
                return best, *good[best]
        raise Quit("The ALC does not stay low")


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
