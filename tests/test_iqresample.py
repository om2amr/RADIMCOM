"""DAB and VDL2 on a SpyServer: the rate a VFO runs at, the streaming resampler (iqresample.py) to 2.048 MS/s (dab.py)
and to a multiple of 105 kS/s (vdl2.py), the u8 level of DAB."""
import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import dab         # noqa: E402
import iqresample  # noqa: E402
import vdl2        # noqa: E402


def tone(f, fs, n):
    return np.exp(2j * np.pi * f / fs * np.arange(n)).astype(np.complex64)


def run(rs, x, rng):
    """x through the resampler in blocks of random size (as the network brings them)."""
    out, pos = [], 0
    while pos < len(x):
        n = int(rng.integers(1000, 70000))
        out.append(rs.process(x[pos:pos + n]))
        pos += n
    return np.concatenate(out)


class PickRate(unittest.TestCase):
    def test_dab(self):
        self.assertEqual(dab.pick_rate([2400000, 1200000, 600000]), 2400000)     # RTL-SDR SpyServer
        self.assertEqual(dab.pick_rate([2500000, 1250000, 625000]), 2500000)     # Airspy R2 (10 MS/s / 4)
        self.assertEqual(dab.pick_rate([2048000, 1024000]), 2048000)             # no resampling
        self.assertIsNone(dab.pick_rate([1500000, 750000]))                      # Airspy Mini: 3 MS/s is not offered
        self.assertIsNone(dab.pick_rate([912000]))                               # HF+ / a narrow public server
        self.assertIsNone(dab.pick_rate([]))

    def test_vdl2(self):
        self.assertEqual(vdl2.pick_rate([2400000, 1200000, 600000]), 1200000)    # -> 1.155 MS/s, half the network
        self.assertEqual(vdl2.pick_rate([2500000, 1250000, 625000]), 1250000)
        self.assertEqual(vdl2.pick_rate([1500000, 750000]), 1500000)             # Airspy Mini
        self.assertEqual(vdl2.pick_rate([2100000]), 2100000)                     # no resampling
        self.assertIsNone(vdl2.pick_rate([912000, 456000]))
        self.assertEqual(vdl2.out_rate(1200000), 1155000)


class Resample(unittest.TestCase):
    def through(self, fs_in, fs_out, pass_hz, freqs, make=None):
        rng = np.random.default_rng(1)
        n = int(fs_in * 0.5)
        for f in freqs:
            rs = make() if make else iqresample.Resampler(fs_in, fs_out, pass_hz)
            y = run(rs, tone(f, fs_in, n), rng)
            self.assertAlmostEqual(len(y) / n, fs_out / fs_in, delta=0.01)
            y = y[2000:-2000]
            ref = tone(f, fs_out, len(y))
            a = np.vdot(ref, y) / len(y)                         # complex gain against the ideal tone
            err = y - a * ref
            snr = 10 * np.log10(np.mean(np.abs(a * ref) ** 2) / np.mean(np.abs(err) ** 2))
            self.assertGreater(snr, 40, f"{fs_in} {f}: SNR {snr:.1f} dB")   # phase continuous across blocks
            self.assertAlmostEqual(abs(a), 1.0, delta=0.05)     # flat over the band

    def test_dab(self):
        for fs in (2400000, 2500000):
            self.through(fs, dab.DAB_RATE, None, (0.0, 300e3, -700e3, 760e3), make=lambda fs=fs: dab.Resampler(fs))

    def test_vdl2(self):
        """The outer channels of both regions around 136.500 MHz: 136.100 (-400 kHz) and 136.975 (+475 kHz)."""
        for fs in (1200000, 1250000, 1500000, 2400000):
            self.through(fs, vdl2.out_rate(fs), vdl2.RS_PASS_HZ, (-400e3, 0.0, 200e3, 475e3))

    def test_alias_stopped(self):
        """2.4 -> 1.05 MS/s: 600 kHz would fold onto -450 kHz, inside the band; it must be stopped."""
        rs = iqresample.Resampler(2400000, 1050000, vdl2.RS_PASS_HZ)
        y = run(rs, tone(600e3, 2400000, 1200000), np.random.default_rng(3))[2000:-2000]
        self.assertLess(10 * np.log10(np.mean(np.abs(y) ** 2)), -40)

    def test_too_narrow(self):
        with self.assertRaises(ValueError):
            iqresample.Resampler(912000, 840000, vdl2.RS_PASS_HZ)


class Level(unittest.TestCase):
    def test_dab_u8(self):
        """A weak float stream (an Airspy at -40 dBFS) gets its RMS to ~32 counts of the u8 welle-cli reads."""
        d = dab.DabDecoder(on_tune=lambda hz: None, on_state=lambda i: None)
        sent = []
        d.conn, d.enabled = object(), True
        d.q.put_nowait = sent.append
        d.in_rate, d.want_hz = 2400000, 227360000
        rng = np.random.default_rng(2)
        for _ in range(40):
            x = ((rng.standard_normal(262144) + 1j * rng.standard_normal(262144)) * 0.007).astype(np.complex64)
            d.feed_raw(x, 2400000, 227360000)
        u = np.frombuffer(b"".join(sent[-5:]), np.uint8).astype(float) - 127.5
        self.assertAlmostEqual(np.sqrt(np.mean(u ** 2)) * np.sqrt(2), 127.5 * dab.LEVEL_RMS, delta=4)
        self.assertTrue(d.on_channel)


class Cost(unittest.TestCase):
    def test_cpu(self):
        """Prints the CPU (% of one core) of the resampling, for the change log."""
        x = (np.random.default_rng(4).standard_normal(524288) * 0.1).astype(np.float32).view(np.complex64)
        for name, fs, rs in (("DAB 2.4", 2400000, dab.Resampler(2400000)), ("DAB 2.5", 2500000, dab.Resampler(2500000)),
                             ("VDL2 1.2", 1200000, iqresample.Resampler(1200000, 1155000, vdl2.RS_PASS_HZ)),
                             ("VDL2 2.4", 2400000, iqresample.Resampler(2400000, 2100000, vdl2.RS_PASS_HZ))):
            rs.process(x)
            t, n = time.perf_counter(), 0
            while n < fs * 2:
                rs.process(x)
                n += len(x)
            print(f"\n{name} MS/s: {len(rs.h)} taps, CPU {(time.perf_counter() - t) / (n / fs) * 100:.1f} % of one core", end="")


if __name__ == "__main__":
    unittest.main()
