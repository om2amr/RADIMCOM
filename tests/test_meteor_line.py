"""GRAVES: a satellite only partly seen by the detector is not a meteor (meteor_line.py, meteor._line_check)."""
import os
import sys
import tempfile
import threading
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import meteor  # noqa: E402
import meteor_fine  # noqa: E402
import meteor_line as ml  # noqa: E402
from tests.test_meteor import FS, T0, baseband, run  # noqa: E402


def sat(t_mid, f_mid, rate, pieces, amp, strong):
    """Weak pieces (from, to: seconds from t_mid) of a line through (t_mid, f_mid), and a strong one of 0.4 s in it."""
    out = [(t_mid + a, t_mid + b, f_mid + rate * a, amp, rate) for a, b in pieces]
    return out + [(t_mid - 0.2, t_mid + 0.2, f_mid - rate * 0.2, strong, rate)]


def live(x):
    """The echoes left in the list, and the kinds in the order they were reported."""
    with tempfile.TemporaryDirectory() as d:
        c = meteor.MeteorCounter(path=os.path.join(d, "m.json"))
        c.set_afc(False)
        told, c = run(x, c)
        for th in threading.enumerate():
            if th.name == "meteor-sat":
                th.join(10)
        return list(c.events), told, c


class LineTest(unittest.TestCase):
    def test_line_seen_before_the_echo(self):
        """The weak part before it is enough: never reported as a meteor."""
        ev, told, c = live(baseband(24, sat(14.0, -50.0, -44.0, [(-4.0, -0.3)], 0.05, 0.25)))
        self.assertEqual([e["kind"] for e in ev], ["sat"], ev)
        self.assertEqual([e["kind"] for e in told], ["sat"], told)
        self.assertAlmostEqual(ev[0]["drift"], -44, delta=6)
        self.assertEqual(ev[0]["how"], "line")
        self.assertEqual(c.summary(T0 + 24)["this_hour"], 0)

    def test_line_seen_after_the_echo(self):
        """The rest fades in seconds later: a meteor at first, then taken back (list, counts, learnt Doppler)."""
        ev, told, c = live(baseband(28, sat(12.0, 60.0, -44.0, [(2.5, 7.5)], 0.05, 0.25)))
        self.assertEqual([e["kind"] for e in told], ["under", "sat"], told)
        self.assertEqual([e["kind"] for e in ev], ["sat"], ev)
        self.assertEqual(c.summary(T0 + 28)["this_hour"], 0)
        self.assertEqual(len(c._prior.pts), 0)
        self.assertNotIn(told[0]["ts"], c.details)

    def test_line_drawn_over_the_whole_track(self):
        """It fades for 6 s and comes back: the line of the echo goes on to its end."""
        ev, _, _ = live(baseband(40, sat(12.0, 300.0, -50.0, [(-3.0, -0.3), (6.5, 8.5)], 0.05, 0.25)))
        self.assertEqual(ev[0]["kind"], "sat", ev)
        end = ev[0]["line"][-1]
        self.assertAlmostEqual(end[0] - T0, 20.5, delta=0.8)
        self.assertAlmostEqual(end[1], 300 - 50 * (end[0] - T0 - 12), delta=12)

    def test_line_goes_on_to_the_third_piece(self):
        """The third piece is over EXT_S after the track: found from the end of the second one."""
        ev, _, _ = live(baseband(52, sat(12.0, 400.0, -40.0, [(-3.0, -0.3), (7.5, 9.5), (17.5, 19.5)], 0.05, 0.25)))
        end = ev[0]["line"][-1]
        self.assertAlmostEqual(end[0] - T0, 31.5, delta=0.8)
        self.assertAlmostEqual(end[1], 400 - 40 * (end[0] - T0 - 12), delta=12)

    def test_meteors_stay(self):
        """A ping, a trail in the wind, a few meteors within seconds of each other."""
        ev, _, c = live(baseband(34, [(11.0, 11.3, 20.0, 0.3, 0.0), (13.0, 14.5, -20.0, 0.25, -8.0), (16.0, 16.2, -60.0, 0.3, 0.0),
                                      (18.0, 18.2, -90.0, 0.4, 0.0)]))
        self.assertEqual(len(ev), 4, ev)
        self.assertFalse([e for e in ev if e["kind"] == "sat"], ev)
        self.assertEqual(c.summary(T0 + 34)["this_hour"], 4)

    def test_noise_and_own_drift(self):
        """Noise alone stays under the limit; a trail measured standing still is not on a falling line."""
        x = baseband(60, seed=7)
        fine, t, rows = meteor_fine.Fine(FS, 1000.0, 500.0, 30.0), [], []
        for i in range(0, len(x), 8192):
            for a, b in fine.feed(x[i:i + 8192], (i + 8192) / FS):
                t.append(a)
                rows.append(np.frombuffer(b, np.uint8))
        t, rows, hz = np.array(t), np.stack(rows), np.array(fine.hz)
        rng = np.random.default_rng(3)
        hits = sum(ml.is_line(ml.find(t, rows, hz, a, a + 0.2, f)) for a, f in zip(rng.uniform(14, 50, 40), rng.normal(0, 60, 40)))
        self.assertEqual(hits, 0)
        r = {"z": 12.0, "slope": -44.0, "lit": 8, "blocks": 8}
        self.assertTrue(ml.is_line(r))
        self.assertTrue(ml.is_line(dict(r, z=8.0), (-44.0, 5.0)))
        self.assertFalse(ml.is_line(dict(r, z=8.0)))
        self.assertFalse(ml.is_line(r, (0.0, 3.0)))


class Smooth(unittest.TestCase):
    def test_curve_ignores_a_crossed_meteor(self):
        t = np.arange(0, 10, 0.1)
        f = 200 - 45 * t + 0.6 * t * t
        g = f + np.random.default_rng(1).normal(0, 2, len(t))
        g[40:55] = 0.0                  # the tracker sat on a meteor for 1.5 s
        c = ml.smooth([(100 + a, b, 12.0) for a, b in zip(t, g)])
        self.assertEqual((c[0][0], c[-1][0]), (100.0, 109.9))
        self.assertLess(max(abs(b - (200 - 45 * (a - 100) + 0.6 * (a - 100) ** 2)) for a, b in c), 4.0)

    def test_curve_does_not_bend_to_a_meteor_at_its_end(self):
        t = np.arange(0, 2.5, 0.05)
        pts = [(a, 270 - 70 * a, 12.0) for a in t] + [(3.0 + 0.05 * i, -30.0, 15.0) for i in range(11)]
        c = ml.smooth(pts)
        self.assertLess(c[-1][0], 2.6)
        self.assertLess(max(abs(b - (270 - 70 * a)) for a, b in c), 3.0)

    def test_short_or_empty(self):
        self.assertEqual(ml.smooth([]), [])
        self.assertEqual(ml.smooth([(1.0, 5.0)]), [])
        self.assertEqual(ml.smooth([(1.0, 5.0), (2.0, -40.0)]), [[1.0, 5.0], [2.0, -40.0]])

    def test_extend_to_the_piece_after_a_gap(self):
        rng = np.random.default_rng(3)
        hz, t = np.arange(-500.0, 501.0), 100 + np.arange(0, 32, 0.016)
        noise = rng.exponential(1.0, (len(t), len(hz)))
        f = lambda x: 400 - 66 * x + 0.4 * x * x       # x: seconds from the start of the track
        seen, more = noise.copy(), noise.copy()
        for i, x in enumerate(t - 112):
            if 9 <= x < 11:                             # it comes back after 6.4 s
                k = int(round(f(x) + 500))
                more[i, k - 1:k + 2] += 6
        db = lambda p: np.clip(10 * np.log10(p + 1e-3) * 255 / 30, 0, 255).astype(np.uint8)
        line = [[112.0, f(0)], [114.6, f(2.6)]]
        self.assertEqual(ml.extend(t, db(seen), hz, line), line)
        c = ml.extend(t, db(more), hz, line)
        self.assertEqual(c[0], line[0])
        self.assertAlmostEqual(c[-1][0], 123.0, delta=0.7)
        self.assertAlmostEqual(float(np.interp(122.0, *zip(*c))), f(10), delta=10)


if __name__ == "__main__":
    unittest.main()
