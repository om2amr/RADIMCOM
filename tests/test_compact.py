"""COMPACT (compact.py): the economical I/Q and FFT of a shared VFO. The codec alone, then spyshare.py + spyserver.py over a
real TCP connection on this PC, also with a side that does not know it. No dongle: computed samples.

Run: python -m unittest tests.test_compact
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import compact  # noqa: E402
import rtltcp  # noqa: E402
import spyshare  # noqa: E402
from tests import test_spyshare as ts  # noqa: E402

FS, CENTER = ts.FS, ts.CENTER


def noise(n, rms, seed=1):
    r = np.random.default_rng(seed)
    return ((r.normal(size=n) + 1j * r.normal(size=n)) * rms).astype(np.complex64)


class Codec(unittest.TestCase):
    def error_db(self, x, ref):
        """Rounding error over the power of ref."""
        y, hz, div = compact.unpack_iq(compact.pack_iq(x, 145e6 + 0.5, 300))
        self.assertEqual((hz, div, len(y)), (145e6 + 0.5, 300, len(x)))
        return 10 * np.log10(np.mean(np.abs(y - x) ** 2) / np.mean(np.abs(ref) ** 2))

    def test_weak_noise(self):
        x = noise(4096, 1e-6)
        self.assertLess(self.error_db(x, x), -28)
        self.assertLess(len(compact.pack_iq(x, 0.0, 1)), 4096 * 2 * 6.2 / 8)       # 16 bits before

    def test_weak_noise_beside_a_strong_carrier(self):
        n = noise(4096, 3e-5)
        x = (n + 0.3 * np.exp(2j * np.pi * 0.11 * np.arange(4096))).astype(np.complex64)   # 77 dB stronger
        self.assertLess(self.error_db(x, n), -15)

    def test_edges(self):
        for x in (np.zeros(600, np.complex64), np.ones(3, np.complex64), np.full(600, 1 + 1j, np.complex64)):
            y = compact.unpack_iq(compact.pack_iq(x, 0.0, 1))[0]
            self.assertLess(np.abs(y - x).max(), 0.06)

    def test_broken_block(self):
        b = compact.pack_iq(noise(600, 0.1), 0.0, 8)
        for bad in (b[:10], b[:18] + b"\xff" * 30, b"\x07" + b[1:]):
            with self.assertRaises(Exception):
                compact.unpack_iq(bad)

    def test_fft_lines(self):
        p, u, r = compact.FftPacker(), compact.FftUnpacker(), np.random.default_rng(2)
        n = 0
        for _ in range(30):
            line = np.clip(r.normal(80, 8, 2048), 0, 255).astype(np.uint8)
            b = p(line)
            n += len(b)
            np.testing.assert_array_equal(u(b), line)
        self.assertLess(n, 30 * 2048 * 0.85)

    def test_division(self):
        for rate in (2400000, 2048000, 912000, 10000000):
            for d0 in (0, 1, 2):
                for need in (1000, 6400, 15000, 24000, 250000):
                    d = compact.division(rate, d0, need)
                    self.assertEqual(d % (1 << d0), 0)
                    if rate / (1 << d0) * 0.8 >= need:
                        self.assertGreaterEqual(rate / d * compact.USABLE, max(need, compact.MIN_USABLE))
                        if d >= 16 << d0:
                            self.assertLess(rate / d * compact.USABLE, max(need, compact.MIN_USABLE) * 1.15)
        self.assertEqual(compact.division(2400000, 0, 250000, least=16), 16)        # the limit of the other side

    def test_divider(self):
        """Flat inside 0.8 of the new rate, the rest of the band does not fold into it; the same in blocks of any length."""
        for div in (5, 12, 160, 288):
            out, t = FS / div, np.arange(div * 700)
            for f, inside in ((0.39 * out, True), (-0.3 * out, True), (0.62 * out, False), (3.3 * out, False), (-7.95 * out, False)):
                if abs(f) > FS / 2:
                    continue
                x = np.exp(2j * np.pi * f / FS * t).astype(np.complex64)
                d = compact.Divider(div)
                y = np.concatenate([d(p) for p in np.split(x, sorted((777, 9 * div + 1, 300 * div + 5)))])[100:]
                self.assertGreater(len(y), 500)
                db = 20 * np.log10(np.sqrt(np.mean(np.abs(y) ** 2)) + 1e-12)
                (self.assertAlmostEqual(db, 0, delta=0.3, msg=f"{div} {f}") if inside else self.assertLess(db, -55, f"{div} {f}"))


class Shared(ts.Base):
    """A member listens: carriers 600 kHz above the centre and 1 kHz beside it."""
    CARRIER = 600e3

    def block(self):
        n = 72000                                            # the FFT needs 2^15 in one block
        t = np.arange(n)
        x = 60 * np.exp(2j * np.pi * self.CARRIER / FS * t) + noise(n, 4)
        return np.clip(np.rint(x.astype(np.complex64).view(np.float32) + 127.5), 0, 255).astype(np.uint8)

    def member(self, **k):
        self.cfg["spyshare"]["community"] = True
        t = self.share.ticket("Dano-1459", "Dano", **k)
        self.assertTrue(t["ok"], t)
        self.got = []
        with mock.patch.object(ts.spyserver.SpyServerSdr, "read_async", autospec=True,
                               side_effect=lambda s, _cb, f=ts.spyserver.SpyServerSdr.read_async: f(s, self.got.append)):
            c = self.client(ticket=t["ticket"])
            self.assertTrue(ts.wait(lambda: self.got), c.error)
        return c

    def line(self, c, tuned):
        """(frequency, level dB) of the strongest line in what the VFO gets once it is tuned."""
        self.assertTrue(ts.wait(lambda: abs(c.shift - (tuned - CENTER)) < 2), c.error)
        self.got.clear()
        self.assertTrue(ts.wait(lambda: len(self.got) >= 24), c.error)
        x = np.concatenate(self.got[8:24])
        s = np.abs(np.fft.fft(x * np.hanning(len(x)))) / (len(x) / 2)
        i = int(np.argmax(s))
        return np.fft.fftfreq(len(x), 1 / FS)[i], 20 * np.log10(s[i])

    def test_carrier_at_its_place_and_level(self):
        c = self.member()
        c.set_iq_bw(24000, 6000)
        c.set_channel(CENTER + self.CARRIER - 1000)
        f, db = self.line(c, CENTER + self.CARRIER - 1000)
        self.assertTrue(c.compact)
        self.assertAlmostEqual(c.net_rate, 8333, delta=1)
        self.assertAlmostEqual(f, self.CARRIER, delta=15)
        self.assertAlmostEqual(db, 20 * np.log10(60 / 127.5), delta=1)
        self.assertEqual(self.share.info()["clients"][0]["format"], "compact")
        c.set_channel(CENTER + self.CARRIER + 700)               # every step is followed, the carrier stays where it is
        self.assertAlmostEqual(self.line(c, CENTER + self.CARRIER + 700)[0], self.CARRIER, delta=15)
        c.set_iq_bw(24000)                                       # a decoder that needs more
        self.assertTrue(ts.wait(lambda: c.net_rate >= 30000), c.error)
        self.assertAlmostEqual(self.line(c, CENTER + self.CARRIER + 700)[0], self.CARRIER, delta=15)

    def test_the_lines_of_the_fft(self):
        c = self.member()
        self.assertTrue(ts.wait(lambda: c.fft_last is not None and c.fft_fps), c.error)
        _new, line, span, fc = c.take_fft()
        self.assertEqual(len(line), 2048)
        self.assertAlmostEqual(fc + ((int(np.argmax(line)) + 0.5) / 2048 - 0.5) * span, CENTER + self.CARRIER, delta=2 * span / 2048)

    def test_full_iq_and_back(self):
        c = self.member()
        self.assertTrue(ts.wait(lambda: c.compact), c.error)
        c.set_full_iq(True)
        self.assertTrue(ts.wait(lambda: c.up == 1 and not c.compact), c.error)
        self.assertAlmostEqual(self.line(c, CENTER)[0], self.CARRIER, delta=15)
        c.set_full_iq(False)
        self.assertTrue(ts.wait(lambda: c.compact and c.up > 1), c.error)

    def test_not_wider_than_the_limit(self):
        c = self.member(max_bw=160000)
        c.set_iq_bw(400000, 250000)
        self.assertTrue(ts.wait(lambda: c.compact and c.net_rate == 150000), c.error)
        c.c.setting(compact.SET_COMPACT, 2)                      # one that does not respect it
        self.assertTrue(ts.wait(lambda: self.share.clients[0].compact == 16))
        time.sleep(0.05)
        self.assertEqual(self.share.clients[0].compact, 16)

    def check_plain(self, c):
        c.set_channel(CENTER + self.CARRIER)
        self.assertAlmostEqual(self.line(c, CENTER + self.CARRIER)[0], self.CARRIER, delta=15)
        self.assertFalse(c.compact)
        self.assertEqual(c.net_rate, 18750)
        self.assertEqual(self.share.clients[0].compact, 0)

    def test_older_server(self):
        old = spyshare._Client._setting
        with mock.patch.object(spyshare._Client, "_setting", lambda s, k, v: None if k == compact.SET_COMPACT else old(s, k, v)):
            self.check_plain(self.member())

    def test_older_listener(self):
        with mock.patch.object(ts.spyserver.SpyServerSdr, "_apply_compact", lambda s: None), \
             mock.patch.object(ts.spyserver.SpyServerSdr, "_division", lambda s: 0):
            self.check_plain(self.member())

    def test_not_asked_from_a_stranger(self):
        c = self.client()
        self.assertFalse(c.ask_compact)                          # any SpyServer of the world: only the published protocol


class RaspberryPi(unittest.TestCase):
    def test_server_without_compact(self):
        """A Raspberry Pi with a manager older than 1.5.7 has only these three files (rtltcp.SPY_OWN_FILES); COMPACT asked there is ignored."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import sys, types, spyshare_pi; spyshare_pi._stubs({'status': 'x.json'}); import spyshare, spyserver; "
                "assert spyshare.compact is None and spyserver.compact is None")
        with tempfile.TemporaryDirectory() as tmp:
            for name in rtltcp.SPY_OWN_FILES:
                shutil.copy(os.path.join(root, "rpi" if name == "spyshare_pi.py" else "", name), tmp)
            r = subprocess.run([sys.executable, "-c", code], cwd=tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_server_with_compact(self):
        """Manager 1.5.7: compact.py comes next to the three files and COMPACT is on (numpy is all it needs)."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import sys, types, spyshare_pi; spyshare_pi._stubs({'status': 'x.json'}); import spyshare, spyserver; "
                "assert spyshare.compact is not None and spyserver.compact is not None")
        with tempfile.TemporaryDirectory() as tmp:
            for name in rtltcp.SPY_OWN_FILES + ("compact.py",):
                shutil.copy(os.path.join(root, "rpi" if name == "spyshare_pi.py" else "", name), tmp)
            r = subprocess.run([sys.executable, "-c", code], cwd=tmp, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_files_sent_to_older_managers(self):
        """An older manager refuses unknown extra files: the newest one is dropped until it takes them."""
        sent = []

        def post(server, path, body, timeout=0):
            sent.append(sorted(body["files"]))
            return {"error": "files must be x"} if "compact.py" in body["files"] else {"ok": True}
        with mock.patch.object(rtltcp, "_post", post):
            self.assertEqual(rtltcp.server_spy_files("s"), {"ok": True})
        self.assertIn("compact.py", sent[0])
        self.assertIn("community_tunnel.py", sent[1])
        self.assertNotIn("compact.py", sent[1])

    def test_compact_request_is_ignored(self):
        with mock.patch.object(spyshare, "compact", None):
            c = spyshare._Client.__new__(spyshare._Client)
            c.compact, c.share = 0, None
            c._setting(900, 8)
            self.assertEqual(c.compact, 0)


if __name__ == "__main__":
    unittest.main()
