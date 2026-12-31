"""QRM (noisecancel.py) without a phase lock: the lines both dongles hear on VHF are left to DEEP."""
import unittest
from unittest import mock

import numpy as np

import noisecancel as nc

FS = 2048000
B = 131072
SPACING = 30532.8
OFFSET = 5066.0               # the reference sits this much above A
STATION = 100e3               # between two lines


def run(center, common=True, deep=22.0, blocks=80):
    """-> (canceller, spectrum of A, spectrum of the output) over the last third."""
    rng = np.random.default_rng(1)
    n = B * blocks
    lines = 5000 + np.arange(-30, 30) * SPACING
    k = np.arange(len(lines))

    def tones(f, phase, amp):
        """The sum of the tones f: a phasor every 2048 samples times the 2048 samples after it (a matrix product)."""
        f = np.asarray(f, float)
        coarse = np.exp(2j * np.pi * np.outer(np.arange(n // 2048), f * 2048 / FS) + 1j * np.asarray(phase))
        fine = np.exp(2j * np.pi * np.outer(f / FS, np.arange(2048)))
        return (amp * (coarse.astype(np.complex64) @ fine.astype(np.complex64))).ravel().astype(np.complex64)

    def noise():
        return (0.01 * (rng.standard_normal(n, np.float32) + 1j * rng.standard_normal(n, np.float32))).astype(np.complex64)

    wobble = 1.5 * np.sin(2 * np.pi * 6 * np.arange(n) / FS)    # the LO of the cheap dongle: ±9 Hz at 6 Hz
    heard = lines if common else lines * 0.77 + 3000 * np.sin(k * k)    # not common: other lines, off any grid
    a = noise() + tones(lines, k * k, 0.01) + tones([STATION], [0], 0.01)
    c = noise() + tones(heard + OFFSET, 3 * k * k, 0.008) * np.exp(1j * wobble).astype(np.complex64)
    ring = nc.RefRing()
    can = nc.Canceller(FS, ring, deep, 2.0, center)
    out = []
    for i in range(blocks):
        ring.write(c[i * B:(i + 1) * B], i)
        out.append(can.process(a[i * B:(i + 1) * B]))
    k = blocks * 2 // 3

    def psd(x):
        w = np.hanning(2048)
        return (np.abs(np.fft.fft(x[:len(x) // 2048 * 2048].reshape(-1, 2048) * w, axis=1)) ** 2).mean(axis=0)

    pa, po = psd(a[(k - 1) * B:(blocks - 1) * B]), psd(np.concatenate(out[k:]))
    bins = np.round(lines / 1000).astype(int) % 2048
    return can, 10 * np.log10(po / pa), bins


class NotchOnly(unittest.TestCase):
    def test_vhf_common_lines(self):
        can, db, bins = run(143.4586e6)
        s = can.state()
        self.assertTrue(s["notch"] and s["locked"], s)
        self.assertAlmostEqual(can.comb_hz, SPACING, delta=30)
        self.assertAlmostEqual(can.f_ref, OFFSET, delta=20)
        self.assertLess(np.median(db[bins]), -10)
        self.assertLess(abs(db[100]), 0.5)                  # the station between the lines stays

    def test_vhf_no_common_lines(self):
        can, db, bins = run(143.4586e6, common=False)
        self.assertFalse(can.state()["locked"])
        self.assertLess(np.abs(db).max(), 0.1)

    def test_hf_never_notch_only(self):
        can, db, _ = run(7.1e6)
        self.assertFalse(can.state()["notch"])

    def auto(self, hump_khz, station_db=None, line_db=20.0, dd=SPACING):
        """_auto_deep on a made spectrum: floor 1, lines line_db over it, humps 10 dB over it ± hump_khz."""
        can = nc.Canceller(FS, nc.RefRing(), 30.0, 2.0, 143e6, True)
        u = (can.bf - 5000) / dd
        dist = np.abs(u - np.round(u)) * dd
        p = np.ones(nc.NFFT, np.float32)
        p[dist <= hump_khz * 1e3 + 500] = 10.0
        p[dist <= 500] = 10 ** (line_db / 10)
        if station_db:                                      # a wide station over one line and its neighbourhood
            p[np.abs(can.bf - 5000 - 3 * dd) < 12e3] = 10 ** (station_db / 10)
        can._auto_deep(dist, dd, p, p)
        return can, dist, p, dd

    def test_auto_follows_hump_and_line(self):
        for hump, line in ((1, 12.0), (3, 20.0), (6, 28.0)):
            can = self.auto(hump, line_db=line)[0]
            self.assertAlmostEqual(can.deep_hz / 1e3, hump, delta=1)
            self.assertAlmostEqual(can.deep_db_set, line, delta=2)

    def test_auto_limits(self):
        can = self.auto(14, line_db=50.0)[0]                # never over a quarter of the spacing, nor 30 dB
        self.assertLessEqual(can.deep_hz, SPACING / 4)
        self.assertEqual(can.deep_db_set, nc.DEEP_DB_MAX)

    def test_auto_ignores_one_station(self):
        can = self.auto(2, station_db=40.0)[0]
        self.assertAlmostEqual(can.deep_hz / 1e3, 2, delta=1)
        self.assertAlmostEqual(can.deep_db_set, 20, delta=2)

    def test_auto_moves_in_small_steps(self):
        can, dist, p, dd = self.auto(1, line_db=12.0)
        khz, db = can.deep_hz / 1e3, can.deep_db_set
        q = np.where(dist <= 6500, 1000.0, 1.0)
        can._auto_deep(dist, dd, q, q)
        self.assertLessEqual(can.deep_hz / 1e3, khz + 1)
        self.assertLessEqual(can.deep_db_set, db + 3)

    def test_session_by_hand_turns_auto_off(self):
        cfg = {"center_hz": 143e6, "sample_rate": FS}
        rx = type("Rx", (), {"cfg": cfg})()
        vfos = [{"name": "A", "port": 1}, {"name": "E", "port": 2}]
        s = nc.Session(rx, vfos[0], vfos, cfg, lambda: None, ())
        self.assertTrue(s.state()["nc_deep_auto"])
        s.can = nc.Canceller(FS, nc.RefRing(), 30.0, 2.0, 143e6, True)
        s.can.auto_seen, s.can.deep_hz, s.can.deep_db_set = True, 4000.0, 18.0
        self.assertEqual((s.state()["nc_deep_db"], s.state()["nc_deep_khz"]), (18.0, 4.0))
        self.assertIsNone(s.set(deep_khz=6))                # the depth stays where AUTO had it
        d = s.state()
        self.assertEqual((d["nc_deep_auto"], d["nc_deep_db"], d["nc_deep_khz"]), (False, 18.0, 6.0))
        self.assertIsNone(s.set(deep_db=0))
        self.assertIsNone(s.set(deep_auto=True))
        self.assertTrue(s.can.deep and s.can.deep_auto and s.state()["nc_deep_auto"])

    def test_auto_respects_deep_off_of_an_old_config(self):
        cfg = {"nc_deep_db": 0.0}
        s = nc.Session(type("Rx", (), {"cfg": cfg})(), None, [], cfg, lambda: None, ())
        self.assertFalse(s.deep_auto())

    def test_reference_of_another_vfo_is_refused(self):
        import http.server
        import json
        import threading
        other = {"nc": True, "nc_holds": "E"}

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(other).encode())

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cfg = {"center_hz": 137.5e6, "sample_rate": 2400000, "nc_ref": "E"}
        vfos = [{"name": "A", "port": srv.server_port}, {"name": "C", "port": 1}, {"name": "E", "port": srv.server_port}]
        s = nc.Session(type("Rx", (), {"cfg": cfg})(), vfos[1], vfos, cfg, lambda: None, ())
        started = []
        s._start = started.append
        s.others = s.others[:1]
        self.assertIn("reference of VFO A", s.set(on=True))
        self.assertFalse(s.on)
        self.assertEqual((started, s.state()["nc_holds"]), ([], None))
        # QRM off on A, E on its way back: waits for it, then takes it
        other["nc"] = False
        threading.Timer(0.5, lambda: other.update(nc_holds=None)).start()
        self.assertIsNone(s.set(on=True))
        self.assertTrue(s.on)
        self.assertEqual(s.state()["nc_holds"], "E")

    def test_reference_is_held_until_it_is_really_back(self):
        cfg = {"center_hz": 137.5e6, "sample_rate": 2400000}
        cfg["nc_restore"] = keep = {"vfo": "E", "tune_hz": 3708500.0, "gain": 42.1, "smart_agc": False, "decoders": []}
        vfos = [{"name": "A", "port": 1}, {"name": "E", "port": 2}]
        steps = [{"tune_hz": 137.5e6, "gain": 43.4, "smart_agc": False}, {"tune_hz": 3708500.0, "gain": 43.4, "smart_agc": False},
                 {"tune_hz": 3708500.0, "gain": 42.1, "smart_agc": False}]
        held = []

        def http(port, path, body=None):                    # the dongle follows /api/set step by step
            if path == "/api/set":
                return {}
            held.append(s.state()["nc_holds"])
            return steps[min(len(held), len(steps)) - 1]

        with mock.patch.object(nc, "_http", http), mock.patch.object(nc.Session, "_give_back"):
            s = nc.Session(type("Rx", (), {"cfg": cfg})(), vfos[0], vfos, cfg, lambda: None, ())
        with mock.patch.object(nc, "_http", http):
            s._give_back(dict(keep))
        self.assertEqual(held, ["E"] * 3)
        self.assertIsNone(s.state()["nc_holds"])

    def test_deep_off(self):
        can, db, _ = run(143.4586e6, deep=0.0)
        self.assertFalse(can.state()["locked"])
        self.assertLess(np.abs(db).max(), 0.1)


if __name__ == "__main__":
    unittest.main()
