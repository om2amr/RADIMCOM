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
                self.assertLess(self.d.db(), knee + 0.84)                   # the ALC at 1 at most
                self.assertGreaterEqual(self.d.db(), knee + 0.3)            # and no power given away
                self.assertIn("PWR 10 / 15", s["msg"])
                self.assertLess(r.t, 15.0)
                self.assertEqual(self.applied[-1], self.d.db())

    def test_alc_never_moves(self):
        self.assertEqual(self.go(Radio(5.0), -8.0)["state"], "done")
        self.assertEqual(self.d.db(), 0.0)

    def test_waits_for_the_tuner(self):
        r = Radio(-10.0, tuned_at=6.0)
        self.assertEqual(self.go(r, -3.0)["state"], "done")
        self.assertTrue(all(db == -3.0 for t, db in r.log if t < 7.0))      # the level untouched until it has settled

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


if __name__ == "__main__":
    unittest.main()
