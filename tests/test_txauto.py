"""txauto.py: TUNE finds the highest DRIVE with the ALC at 0, on a simulated radio with its own clock.

Run: python -m unittest tests.test_txauto
"""
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import txauto  # noqa: E402
import txdrive  # noqa: E402

BANDS = [(7_000_000, 7_200_000, "40 m")]


class Radio:
    """The ALC moves over `knee` dB; readings every 0.2 s of the level 0.3 s ago; the tuner works until tuned_at."""

    def __init__(self, knee, tuned_at=0.0, mode="DIG"):
        self.knee, self.tuned_at, self.t = knee, tuned_at, 0.0
        self.radio, self.want_alc, self.alc_n, self.tx = {"mode": mode}, False, 0, True
        self.drive, self.log, self.next = None, [], 0.0
        self.gives_alc, self.po, self.hook = True, 8, None

    def transmitting(self):
        return self.tx

    def radio_hz(self):
        return 7_074_000

    def tx_target(self):
        return None

    def get_vfo(self):
        return 7_074_000, "USB", True

    def wait(self, ev, s):
        self.t += s
        self.log.append((self.t, self.drive.db()))
        if self.hook:
            self.hook(self)
        if self.t >= self.next:
            self.next = self.t + 0.2
            db = next((d for t, d in reversed(self.log) if t <= self.t - 0.3), self.log[0][1])
            swr = self.t < self.tuned_at
            alc = max(0, min(15, int((db - self.knee) * 1.2 + 1))) if db > self.knee else 0
            po = self.po and max(1, min(10, int(10 * 10 ** ((db - self.knee) / 20))))
            self.radio.update(po=po, high_swr=swr, alc=alc if self.want_alc and self.gives_alc else None)
            self.alc_n += self.radio["alc"] is not None
        return ev.is_set()


class TestAlcTune(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def go(self, r, start=None):
        self.d = r.drive = txdrive.Drive(os.path.join(self.dir.name, "d.json"), r, BANDS)
        if start is not None:
            self.d.set("40 m", start)
        self.a = txauto.AlcTune(r, self.d, clock=lambda: r.t, wait=r.wait)
        self.applied = []
        ev = self.a.ev = threading.Event()
        self.a.run(ev, self.applied.append)
        self.assertIsNone(self.d.trial)
        self.assertFalse(r.want_alc)
        return self.a.state

    def test_finds_the_knee(self):
        for knee in (-17.3, -11.2, -6.0, -1.0):
            for start in (-20.0, -11.0, -3.0, 0.0):
                r = Radio(knee)
                s = self.go(r, start)
                self.assertEqual(s["state"], "done", (knee, start, s))
                self.assertLess(self.d.db(), knee + 1.67)                   # the ALC at 2 at most
                self.assertGreaterEqual(self.d.db(), min(0.0, knee + 1.1))            # and no power given away
                self.assertIn("PWR 10 / 15", s["msg"])
                self.assertLess(r.t, 15.0)
                self.assertEqual(self.applied[-1], self.d.db())

    def test_other_level_with_the_alc_at_0(self):
        """TUNE of the FREEDV tab: its own level is set, at ALC 0; DRIVE stays."""
        class Level(txdrive.Drive):
            limits, alc_ok, short = (-40.0, 0.0), 0, "FDV"
        for knee in (-31.3, -12.2, -4.0):
            r = Radio(knee)
            d = txdrive.Drive(os.path.join(self.dir.name, "d.json"), r, BANDS)
            d.set("40 m", -6.0)
            lev = r.drive = Level(os.path.join(self.dir.name, "f.json"), r, BANDS)
            with open(lev.path, "w", encoding="utf-8") as fh:
                fh.write('{"40 m": -9.0}')
            a = txauto.AlcTune(r, d, clock=lambda: r.t, wait=r.wait)
            a.level, ev = lev, threading.Event()
            lev.set = lambda band, db: setattr(self, "got", db)
            a.ev = ev
            a.run(ev)
            self.assertEqual((a.state["state"], a.state["what"], a.state["max"]), ("done", "FDV", 0), a.state)
            self.assertIn("ALC 0", a.state["msg"])
            self.assertTrue(knee - 0.6 <= self.got <= knee + 0.01, (knee, self.got))
            self.assertEqual((d.db(), lev.trial), (-6.0, None))

    def test_alc_never_moves(self):
        self.assertEqual(self.go(Radio(5.0), -8.0)["state"], "done")
        self.assertEqual(self.d.db(), 0.0)

    def test_waits_for_the_tuner(self):
        r = Radio(-10.0, tuned_at=6.0)
        self.assertEqual(self.go(r, -3.0)["state"], "done")
        self.assertTrue(all(db == -3.0 for t, db in r.log if t < 7.0))      # the level untouched until it has settled

    def test_alc_creeps_up(self):
        """FT-897 on 14 MHz, 2026-12-30: PWR 10 all the time, the ALC of a level flickers 2 / 3 and goes up with the time."""
        for rate in (0.05, 0.1, 0.2, 0.3):
            for start in (-12.0, -4.8, 0.0):
                r = Radio(-6.0)
                r.hook = lambda r: setattr(r, "knee", -6.0 - rate * r.t)
                self.assertEqual(self.go(r, start)["state"], "done", (rate, start, self.a.state))
                self.assertLess(r.t, 20.0)

    def test_one_peak_does_not_count(self):
        """FT-897 on 21 MHz, 2027-01-01: single ALC peaks over the steady value; the level found is that without them."""
        for start in (-12.0, -4.0, 0.0):
            self.go(Radio(-6.0), start)
            clean = self.d.db()
            r = Radio(-6.0)

            def wait(ev, s, r=r, plain=r.wait):
                n, stop = r.alc_n, plain(ev, s)
                if r.alc_n != n and r.alc_n % 4 == 0:
                    r.radio["alc"] += 3
                return stop
            r.wait = wait
            self.assertEqual(self.go(r, start)["state"], "done")
            self.assertEqual(self.d.db(), clean, start)
            self.assertLess(r.t, 20.0)

    def test_garbled_cat(self):
        """2026-12-30 on 30 m: RF on the CAT line, three bad replies in every poll, PO and HIGH SWR jump."""
        def radio(until):
            r = Radio(-10.0)
            r.rig = type("Rig", (), {"garbled": 0})()

            def hook(r):
                if r.t < until:
                    r.rig.garbled = 3 * int(r.t)
                    r.tuned_at = r.t + 0.5
            r.hook = hook
            return r
        r = radio(99.0)
        self.kept(r, "garbles the CAT")
        self.assertTrue(self.a.state["bad_cat"])
        self.assertTrue(txauto.BAD_FROM_S < r.t < txauto.BAD_FROM_S + 1, r.t)
        self.assertEqual(self.go(radio(6.0), -3.0)["state"], "done")        # only while the tuner worked

    def test_over_is_told(self):
        for knee, state in ((-10.0, "done"), (-25.0, "fail")):
            r, over = Radio(knee), []
            d = r.drive = txdrive.Drive(os.path.join(self.dir.name, "o.json"), r, BANDS)
            a = txauto.AlcTune(r, d, clock=lambda: r.t, wait=r.wait)
            ev = a.ev = threading.Event()
            a.run(ev, None, lambda: over.append(a.state["state"]))
            self.assertEqual(over, [state])

    def test_time_for_the_tuner(self):
        r = Radio(-10.0)
        self.go(r, -3.0)
        self.assertTrue(all(db == -3.0 for t, db in r.log if t < txauto.TX_MIN_S))
        r = Radio(-10.0, tuned_at=4.0)                                      # HIGH SWR: longer after it is gone
        self.assertEqual(self.go(r, -3.0)["state"], "done")
        self.assertTrue(all(db == -3.0 for t, db in r.log if t < 4.0 + txauto.SWR_SETTLE_S))

    def test_high_swr_in_the_search(self):
        r, seen = Radio(-10.0), []

        def hook(r):
            if 4.0 < r.t < 6.0:
                r.tuned_at = 6.0
            seen.append((r.t, self.a.state["state"]))
        r.hook = hook
        self.assertEqual(self.go(r, -3.0)["state"], "done")
        self.assertIn("search", [s for t, s in seen if t < 4.0])
        self.assertEqual({s for t, s in seen if 4.8 < t < 6.0 + txauto.SWR_SETTLE_S}, {"wait"})
        self.assertLess(self.d.db(), -10.0 + 1.67)

    def kept(self, r, text):
        s = self.go(r, -5.0)
        self.assertEqual(self.d.db(), -5.0)
        self.assertIn(text, s["msg"])
        self.assertEqual(s["state"], "fail" if text else "")

    def test_old_value_kept(self):
        self.kept(Radio(-10.0, tuned_at=99.0), "not finished in time")
        self.kept(Radio(-25.0), "even at -20 dB")
        r = Radio(-10.0)
        r.gives_alc = False
        self.kept(r, "no ALC reading")
        r = Radio(5.0)
        r.po = 0
        self.kept(r, "No power")
        self.kept(Radio(-10.0, mode="PKT"), "")
        self.kept(Radio(-10.0, mode="FM"), "is in FM, not DIG")             # the radio did not take DIG (2027-01-01)
        r = Radio(-10.0)
        r.hook = lambda r: setattr(r, "tx", r.t < 4.0)                      # TUNE ended in the middle
        self.kept(r, "")

    def test_moved_by_hand(self):
        r = Radio(-10.0)
        r.hook = lambda r: r.t > 4.0 and r.drive.trial is not None and r.drive.set("40 m", -7.5)
        self.go(r, -5.0)
        self.assertEqual(self.d.db(), -7.5)

    def test_stop(self):
        r = Radio(-10.0)
        r.hook = lambda r: r.t > 4.0 and self.a.stop()
        self.go(r, -5.0)
        self.assertEqual((self.d.db(), self.a.busy(), self.a.state["state"]), (-5.0, False, ""))


class TestAlcGuard(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.a = txauto.AlcGuard(clock=lambda: self.t)
        self.a.begin((2, "40 m"), txauto.FDV_LIMIT)
        self.assertEqual(self.a.level(-9.0), -9.0)

    def over(self, knee, s=10.0):
        """s seconds on the air: the ALC moves over knee dB."""
        for _ in range(int(s / 0.2)):
            self.t += 0.2
            db = self.a.level(-9.0)
            self.a.reading(int(db - knee) + 1 if db > knee else 0)

    def test_down_to_zero_and_kept(self):
        self.over(-13.2)
        got = self.a.level(-9.0)
        self.assertTrue(-15.2 <= got <= -13.2, got)
        self.a.begin((2, "80 m"), txauto.FDV_LIMIT)
        self.assertEqual(self.a.level(-9.0), -9.0)          # another band: its own
        self.a.begin((2, "40 m"), txauto.FDV_LIMIT)
        self.assertEqual(self.a.level(-9.0), got)           # the next over starts right
        self.assertEqual(self.a.level(-8.0), -8.0)          # the slider moved: as set

    def test_ssb_and_ft8_from_4(self):
        self.a.begin(("SSB", "40 m"), 3)
        self.a.level(-9.0)
        for alc in (3, 3, 3, 3):
            self.t += 0.6
            self.assertFalse(self.a.reading(alc))
        self.assertFalse(self.a.reading(4))
        self.t += 0.2
        self.assertTrue(self.a.reading(4))
        self.assertEqual(self.a.level(-9.0), -9.5)
        self.a.begin(("SSB", "40 m"), 6)                    # Max ALC changed: no cut
        self.assertEqual(self.a.level(-9.0), -9.0)

    def test_single_reading_and_limit(self):
        for alc in (0, 9, 0, None, 9, 0):
            self.t += 0.2
            self.assertFalse(self.a.reading(alc))
        self.over(-60.0, 30.0)
        self.assertEqual(self.a.cut(), 10.0)


if __name__ == "__main__":
    unittest.main()
