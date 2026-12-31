"""METEOR-M (lrpt.py): the channel filter, the carrier search, the picture and the geometry. No dongle, no network."""
import io
import os
import struct
import tempfile
import types
import unittest

import numpy as np

import lrpt

# Meteor-M N2-4, only as an orbit to calculate with
TLE = ["1 59051U 24039A   24180.50000000  .00000100  00000+0  60000-4 0  9990",
       "2 59051  98.7000 140.0000 0007000 100.0000 260.0000 14.22400000 10009"]
T0 = 1719576000.0      # 2024-06-28 12:00 UTC, the epoch


def oqpsk(n, fs, hz, rng, baud=72000):
    """A rectangular OQPSK carrier at hz."""
    t = np.arange(n) / fs
    b = rng.choice([-1.0, 1.0], (2, int(n / fs * baud) + 3))
    i, q = b[0][(t * baud).astype(int)], b[1][(t * baud + 0.5).astype(int)]
    return (i + 1j * q) * np.exp(2j * np.pi * hz * t)


class TestSignal(unittest.TestCase):
    def test_ddc_blocks_and_carrier(self):
        """The channel 400 kHz off the centre in noise: the carrier is found, and any block length gives the same samples."""
        rng = np.random.default_rng(1)
        fs, n = 2048000, 2048000
        z = 0.1 * oqpsk(n, fs, 400e3 + 2500, rng) + 0.1 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        iq = np.stack([z.real, z.imag], 1).astype(np.float32).ravel()
        a, b = lrpt.Ddc(fs, 400e3), lrpt.Ddc(fs, 400e3)
        whole = a.mix(a.process(iq), 0, 0)
        cut = [0, 2 * 1001, 2 * 70000, 2 * 70003, len(iq)]
        parts = np.concatenate([b.mix(b.process(iq[p:q]), 0, 0) for p, q in zip(cut, cut[1:])])
        self.assertEqual(len(whole), len(parts))
        self.assertLess(np.abs(whole - parts).max(), 1e-3)
        db, hz = lrpt.carrier(whole, a.fs_out)
        self.assertGreater(db, lrpt.ACQ_DB)
        self.assertAlmostEqual(hz, 2500, delta=5)

    def test_noise_is_no_signal(self):
        rng = np.random.default_rng(2)
        z = (rng.normal(size=256000) + 1j * rng.normal(size=256000)).astype(np.complex64)
        self.assertLess(lrpt.carrier(z, 256000)[0], lrpt.ACQ_DB)

    def test_notch_takes_the_spurs_out(self):
        """Steady carriers stronger than the LRPT do not hide its line, a clean signal goes through unchanged and whole."""
        rng = np.random.default_rng(3)
        fs, n = 256000, 1024000
        t = np.arange(n) / fs
        z = oqpsk(n, fs, 2500, rng) + 0.7 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        dirty = z + 2.0 * np.exp(2j * np.pi * -6100 * t) + 1.5 * np.exp(2j * np.pi * 21000 * t)
        f = lrpt.Notch(fs)
        y = np.concatenate([f.process(dirty[p:p + 8192].astype(np.complex64)) for p in range(0, n, 8192)])
        db, hz = lrpt.carrier(y[lrpt.NOTCH_N:], fs)
        self.assertGreater(db, lrpt.ACQ_DB)
        self.assertAlmostEqual(hz, 2500, delta=5)
        f = lrpt.Notch(fs)
        w = (rng.normal(size=81920) + 1j * rng.normal(size=81920)).astype(np.complex64)
        y = f.process(w)
        a, b = y[lrpt.NOTCH_N:70000], w[lrpt.NOTCH_N - f.hop:70000 - f.hop]
        self.assertLess(np.abs(a - b).max(), 0.35)

    def test_known_carrier_is_used_again(self):
        """After good frames a fade does not need the line: the receiver starts on the offset of this satellite at once."""
        d = lrpt.Lrpt(vfo="B", partners=["A", "C"])
        d._tick = lambda: None                     # the thread of the switched off decoder would forget the satellite
        d.key, d.up = (2048000, 137.5e6), {"norad": 59051}
        d._doppler = lambda t: 0.0
        d._known[59051] = (137.9e6, -3430.0)
        rng = np.random.default_rng(4)
        started = []
        real, lrpt.subprocess.Popen = lrpt.subprocess.Popen, lambda a, **k: started.append(a) or (_ for _ in ()).throw(RuntimeError("test"))
        real_exe, lrpt.EXE = lrpt.EXE, __file__
        try:
            with self.assertRaises(RuntimeError):
                d._search([(rng.integers(100, 156, 4096000).astype(np.uint8), T0)], 2048000, 137.5e6)
        finally:
            lrpt.subprocess.Popen, lrpt.EXE = real, real_exe
        self.assertEqual((d.hz, d.resid), (137.9e6, -3430.0))
        self.assertEqual(started[0][1:], ["256000.0", "-n", "B", "-t", f"{T0 + 1:.3f}", "-p", "A", "-p", "C"])      # after 1 s searched

    def search(self, d, sig, z_now=None, baud=72000, off=0.0):
        """_search() of 2 s with a signal of the strength sig on 137.1 MHz; the argument lists of the programs started."""
        rng = np.random.default_rng(5)
        fs, n = 1024000, 2048000
        z = sig * oqpsk(n, fs, -400e3 + 800 + off, rng, baud) + 0.1 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        started = []

        def popen(a, **k):
            started.append(a)
            return types.SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(), wait=lambda t: 0, kill=lambda: None)
        real, lrpt.subprocess.Popen, real_exe, lrpt.EXE = lrpt.subprocess.Popen, popen, lrpt.EXE, __file__
        try:
            d.changed = d._search([(z.astype(np.complex64), T0)], fs, 137.5e6, z_now)
        finally:
            lrpt.subprocess.Popen, lrpt.EXE = real, real_exe
        return started

    def on_1379(self):
        """The receiver runs on 137.9 MHz without frames; the samples of that channel are noise."""
        d = lrpt.Lrpt()
        d._tick = lambda: None                     # the thread of the switched off decoder would stop it
        d.key, d.up, d._doppler = (1024000, 137.5e6), {"norad": 59051, "name": "Meteor-M N2-4", "el": 20.0, "az": 90.0}, lambda t: 0.0
        d.hz, d.resid, d._ddc, d.phase = 137.9e6, 0.0, lrpt.Ddc(1024000, 400e3), "receiving"
        d.proc = types.SimpleNamespace(stdin=io.BytesIO(), wait=lambda t: 0, kill=lambda: None)
        rng = np.random.default_rng(6)
        return d, (rng.normal(size=512000) + 1j * rng.normal(size=512000)).astype(np.complex64)

    def test_strong_signal_on_the_other_channel_changes_it_at_once(self):
        d, noise = self.on_1379()
        self.assertEqual(len(self.search(d, 0.1, noise)), 1)
        self.assertTrue(d.changed)
        self.assertEqual((d.hz, d.phase), (137.1e6, "receiving"))
        self.assertAlmostEqual(d.resid, 800, delta=5)

    def test_weak_signal_on_the_other_channel_needs_two_measurements(self):
        d, noise = self.on_1379()
        d._measure = lambda *a: {137.9e6: (1.0, 0.0, False), 137.1e6: (5.0, f, False)}
        for f, n, hz in ((800, 0, 137.9e6), (-3000, 0, 137.9e6), (-2950, 1, 137.1e6)):      # another place: a false one
            self.assertEqual(len(self.search(d, 0, noise)), n)
            self.assertEqual(d.hz, hz)

    def test_nothing_on_the_other_channel_keeps_the_receiver(self):
        d, noise = self.on_1379()
        proc = d.proc
        self.assertEqual(self.search(d, 0.0, noise), [])
        self.assertIs(d.proc, proc)
        self.assertEqual([c["hz"] for c in d.info()["watch"] if c["db"] is not None], [137.9e6, 137.1e6])

    def test_80k_is_reported_and_not_decoded(self):
        d, noise = self.on_1379()
        d._known[59051] = (137.9e6, 0.0)
        self.assertEqual(self.search(d, 0.1, noise, baud=80000), [])
        self.assertEqual((d.phase, d.proc), ("80k", None))
        self.assertEqual([c["fast"] for c in d.info()["watch"]], [False, True])

    def test_status_of_the_receiver(self):
        """The 'S' record of lrpt_rx: the VFOs added up are shown, the offset is kept after good frames."""
        d = lrpt.Lrpt()
        body = struct.pack("<fiifIIi", -12.0, 1, 5, 1.26, 40, 10, 2) + bytes(256)
        d.proc = types.SimpleNamespace(stdout=io.BytesIO(b"LRS\0" + struct.pack("<I", len(body)) + body))
        d.hz, d.resid = 137.9e6, -3430.0
        d._reader(d.proc, {"norad": 59051})
        self.assertEqual({k: d.stat[k] for k in ("hz", "locked", "good", "bad", "snr", "vfos")},
                         {"hz": -12, "locked": True, "good": 40, "bad": 10, "snr": 1.3, "vfos": 2})
        self.assertEqual(len(d.stat["sym"]), 256)
        self.assertEqual(d._known[59051], (137.9e6, -3442.0))

    def test_nothing_runs_without_a_satellite(self):
        d = lrpt.Lrpt()
        d.enabled, d.up = True, None
        d.feed_raw(np.zeros(1000, np.uint8), 2048000, 137.5e6)
        self.assertTrue(d.q.empty())
        d.enabled = False


class TestPicture(unittest.TestCase):
    def picture(self, rows=40, skip=()):
        pic = lrpt.Picture(59051, "Meteor-M N2-4", TLE, T0)
        for k in range(rows):
            if k in skip:
                continue
            ms = round((T0 % 86400 + 3 * 3600 + k * lrpt.ROW_S) * 1000) % 86400000      # a satellite clock in Moscow time
            for apid in (64, 65, 66):
                for c in range(14):
                    pic.add(apid, c * 14, ms, np.full((14, 8, 8), 100 + k, np.uint8), T0 + k * lrpt.ROW_S + 2)
        return pic

    def test_rows_times_and_gap(self):
        pic = self.picture(skip=(10, 11, 20, 21, 22, 23, 24))
        self.assertEqual(pic.rows, 40)
        self.assertAlmostEqual(pic.t[39] - T0, 39 * lrpt.ROW_S, delta=0.01)
        g = pic.channel(64, 0, 40)
        self.assertEqual(g.shape, (320, lrpt.WIDTH))
        self.assertTrue(109 <= g[88, 700] <= 112)                    # a short gap is filled …
        self.assertEqual(g[22 * 8, 700], 0)                          # … a long one stays black
        self.assertTrue((g == pic.channel(64, 0, 40)).all())
        self.assertTrue((pic.channel(64, 9, 14) == g[72:112]).all())      # a part is the same as in the whole
        self.assertAlmostEqual(pic.missing(), 7 / 40, places=3)

    def test_block_place(self):
        pic = lrpt.Picture(59051, "Meteor-M N2-4", TLE, T0)
        px = np.zeros((14, 8, 8), np.uint8)
        px[3, 5, 2] = 200                                            # JPEG block 3, line 5, column 2
        pic.add(64, 28, round(T0 % 86400 * 1000), px, T0)
        self.assertEqual(np.argwhere(pic.img[64][0] == 200).tolist(), [[5, (28 + 3) * 8 + 2]])

    def test_two_vfos_save_the_same_pass(self):
        with tempfile.TemporaryDirectory() as d:
            names = [lrpt.save(self.picture(), d, v) for v in ("", "A", "B", "../x y")]
            self.assertEqual([n.partition("N2-4")[2] for n in names], ["", "_A", "_B", "_xy"])
            dec = lrpt.Lrpt(folder=lambda: d, vfo="B")
            self.assertEqual(sorted(dec.saved()), sorted(names))
            self.assertTrue(dec.delete(names[1]))
            self.assertEqual(dec.picture(names[2]).rows, 40)
            self.assertEqual(sorted(dec.saved()), sorted(names[:1] + names[2:]))

    def test_views_save_load_delete(self):
        pic = self.picture()
        self.assertEqual(lrpt.views(pic), ["221", "321", "ch1", "ch2", "ch3"])
        self.assertEqual(lrpt.auto_view(pic), "221")
        with tempfile.TemporaryDirectory() as d:
            name = lrpt.save(pic, d)
            self.assertRegex(name, lrpt.SAVE_RE)
            with open(os.path.join(d, name + ".png"), "rb") as f:
                self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
            dec = lrpt.Lrpt(folder=lambda: d)
            self.assertEqual(dec.saved(), [name])
            p = dec.picture(name)
            self.assertTrue((lrpt.compose(p, "321", True, 0, 40) == lrpt.compose(pic, "321", True, 0, 40)).all())
            self.assertIsNone(dec.picture("../" + name))
            self.assertFalse(dec.delete("..\\x"))
            self.assertTrue(dec.delete(name))
            self.assertEqual(os.listdir(d), [])


class TestGeometry(unittest.TestCase):
    def setUp(self):
        self.t = [T0 + k * lrpt.ROW_S for k in range(400)]
        self.sat = lrpt._sat(TLE)

    def test_nadir_and_sides(self):
        """The point under the satellite is in the middle of its row; left of the flight is the right half of the line."""
        r, down, along, left = lrpt.frame(self.sat, np.array([self.t[200]]))
        u = r[0] / np.linalg.norm(r[0])
        self.assertAlmostEqual(float(down[0] @ u), -1, delta=1e-9)            # the camera looks to the centre of the Earth
        lat, lon = np.degrees(np.arctan(np.tan(np.arcsin(u[2])) / (1 - lrpt._E2))), np.degrees(np.arctan2(u[1], u[0]))
        nadir = lrpt.ecef(np.array([lat]), np.array([lon]))
        row, x, seen = lrpt.project(self.sat, self.t, np.concatenate([nadir, nadir + 500 * left, nadir - 500 * left]))
        self.assertTrue(seen.all())
        self.assertAlmostEqual(row[0], 200, delta=0.6)
        roll = lrpt.CAMERA[59051][0] / lrpt.SCAN_DEG * lrpt.WIDTH
        self.assertAlmostEqual(x[0], lrpt.WIDTH / 2 + roll, delta=3)
        self.assertGreater(x[1], x[0] + 300)
        self.assertLess(x[2], x[0] - 300)

    def test_other_side_of_the_earth(self):
        r = lrpt.frame(self.sat, np.array([self.t[200]]))[0]
        self.assertFalse(lrpt.project(self.sat, self.t, -r * 6371 / np.linalg.norm(r))[2].any())

    def test_mesh_is_the_inverse_of_project(self):
        """The points of the globe mesh fall back on their row and pixel; between them the net is true within a pixel."""
        t = [T0 + k * lrpt.ROW_S for k in range(43)]
        sat = lrpt._sat(TLE)
        m = lrpt.mesh(TLE, t, 8, 43)
        self.assertEqual(m.shape, (10, 113, 3))
        lat = lambda n: np.degrees(np.arcsin(n[..., 2]))
        lon = lambda n: np.degrees(np.arctan2(n[..., 1], n[..., 0]))
        row, x, seen = lrpt.project(sat, t, lrpt.ecef(lat(m).ravel(), lon(m).ravel()))
        self.assertTrue(seen.all())
        k, p = np.meshgrid([8, 12, 16, 20, 24, 28, 32, 36, 40, 43], np.arange(0, 1569, 14), indexing="ij")
        self.assertLess(np.abs(row - k.ravel()).max(), 0.02)
        self.assertLess(np.abs(x - p.ravel()).max(), 0.1)
        c = (m[:-2, :-1] + m[1:-1, :-1] + m[:-2, 1:] + m[1:-1, 1:]) / 4      # the middle of each cell
        c /= np.linalg.norm(c, axis=-1, keepdims=True)
        row, x, _ = lrpt.project(sat, t, lrpt.ecef(lat(c).ravel(), lon(c).ravel()))
        self.assertLess(np.abs(row * 8 - (k[:-2, :-1].ravel() * 8 + 16)).max(), 1)
        self.assertLess(np.abs(x - (p[:-2, :-1].ravel() + 7)).max(), 1)

    def test_channels_are_moved_onto_channel_2(self):
        """A point that channel 4 has 2 pixels right and a line earlier than channel 2 falls on it, also asked in parts."""
        dx, dy = lrpt.SHIFT[59051][67]
        pic = lrpt.Picture(59051, "x", TLE, T0)
        for apid, x, y in ((65, 115, 19), (67, 115 + dx, 19 + dy)):         # block 1, row 2, line 3
            for k in range(4):
                img = np.full((8, 112), 50, np.uint8)
                if k == y // 8:
                    img[y % 8, x - 112] = 200
                pic.add(apid, 14, 43200e3 + k * lrpt.ROW_S * 1000, img.reshape(8, 14, 8).transpose(1, 0, 2), T0)
        for apid in (65, 67):
            whole = pic.channel(apid, 0, 4)
            self.assertEqual(np.unravel_index(whole.argmax(), whole.shape), (19, 115))
            self.assertTrue((np.concatenate([pic.channel(apid, 0, 2), pic.channel(apid, 2, 4)]) == whole).all())

    def test_cover_follows_the_blocks_and_the_filled_gaps(self):
        pic = lrpt.Picture(59051, "x", TLE, T0)
        px = np.full((14, 8, 8), 100, np.uint8)
        for k in (0, 1, 4, 12):                                              # 2 rows lost, then 7
            pic.add(64, 28, 43200e3 + k * lrpt.ROW_S * 1000, px, T0)
        h = lrpt.cover(pic, "ch1", 0, pic.rows)
        self.assertEqual(np.flatnonzero(h[:, 2]).tolist(), [0, 1, 2, 3, 4, 12])
        self.assertEqual(int(h.sum()), 6)
        self.assertTrue((lrpt.cover(pic, "ch1", 3, 10) == h[3:10]).all())

    def test_borders_in_parts(self):
        """Lines asked for in two parts cover the same rows as asked for at once."""
        whole = lrpt.borders(TLE, self.t)
        for part, (a, b) in ((lrpt.borders(TLE, self.t, a, b), (a, b)) for a, b in ((0, 200), (200, 400))):
            ys = [y for p in part for y in p[2::2]]
            self.assertTrue(all(a * 8 - 50 <= y <= b * 8 + 50 for y in ys))
            self.assertEqual(bool(ys), any(a * 8 <= y < b * 8 for p in whole for y in p[2::2]))


if __name__ == "__main__":
    unittest.main()
