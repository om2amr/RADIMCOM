"""freedv.py: the sideband of V1, the list of overs, the audio buffer and the log line (freedv_rx itself is not run here)."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import freedv  # noqa: E402


def state(v=0, eoo=0, call="", snr=5.0, off=0.0):
    return {"v": v, "snr": snr, "off": off, "mis": 0, "ppm": 0.0, "call": call, "eoo": eoo}


class Overs(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.d = freedv.FreedvDecoder(on_event=lambda kind, r: self.events.append((kind, r)))

    def feed(self, *lines):
        for t, st in lines:
            self.d._track(st, 7174000, t)

    def test_v2_over_with_its_callsign(self):
        self.feed((0, state(2, snr=4)), (5, state(2, call="OM2AMR", snr=6, off=-12.4)), (10, state(2, call="OM2AMR", snr=8)),
                  (10.1, state(0, eoo=1, call="OM2AMR")))
        self.assertEqual(len(self.events), 1)
        kind, r = self.events[0]
        self.assertEqual((kind, r["call"], r["v"], r["snr"], r["dur"], r["freq_hz"]), ("freedv", "OM2AMR", 2, 6.0, 10, 7174000))
        self.assertIsNone(self.d.over)

    def test_v1_callsign_comes_with_the_end(self):
        self.feed((0, state(1)), (8, state(1)), (8.1, state(0, eoo=1, call="VK5KVA")))
        self.assertEqual(self.events[0][1]["call"], "VK5KVA")

    def test_a_fade_does_not_split_an_over(self):
        self.feed((0, state(2)), (4, state(2)), (4.5, state(0)), (5.5, state(0)), (6, state(2)), (9, state(2)))
        self.assertEqual(self.events, [])
        self.feed((9.5, state(0)), (11.5, state(0)))
        self.assertEqual(self.events[0][1]["dur"], 9)

    def test_next_station_right_after_the_end_mark(self):
        self.feed((0, state(2, call="OM1AA")), (5, state(2, call="OM1AA")), (5.2, state(2, eoo=1)), (9, state(2, eoo=1, call="OK1BB")),
                  (9.1, state(0, eoo=2, call="OK1BB")))
        self.assertEqual([r["call"] for _k, r in self.events], ["OM1AA", "OK1BB"])

    def test_short_noise_is_not_listed(self):
        self.feed((0, state(1)), (1, state(1)), (4, state(0)))
        self.assertEqual(self.events, [])

    def test_log_line(self):
        self.feed((0, state(2, call="OM2AMR", off=-3)), (12, state(2, call="OM2AMR", off=-3)), (12.1, state(0, eoo=1)))
        self.assertEqual(freedv.log_line(self.events[0][1]), "7.1740 MHz RADE V2 OM2AMR | SNR 5.0 dB | -3 Hz | 12 s")


class Settings(unittest.TestCase):
    def test_sideband_of_v1(self):
        self.assertTrue(freedv.v1_lsb(7174000))
        self.assertFalse(freedv.v1_lsb(14236000))
        self.assertFalse(freedv.v1_lsb(5368500))      # 60 m: USB

    def test_version(self):
        d = freedv.FreedvDecoder(version="nonsense")
        self.assertEqual(d.version, "auto")
        d.set_version("v2")
        self.assertEqual(d.version, "v2")
        self.assertRaises(ValueError, d.set_version, "700D")

    def test_nothing_in_the_status_when_off(self):
        self.assertEqual(freedv.FreedvDecoder().status(), {"freedv": None})


class Audio(unittest.TestCase):
    def test_voice_buffer(self):
        d = freedv.FreedvDecoder()
        d._set_rate(48000)
        d._push_audio((np.ones(1600) * 8000).astype("<i2").tobytes())        # 0.1 s: under the prebuffer
        self.assertFalse(d._pop(4800).any())
        d._push_audio((np.ones(6400) * 8000).astype("<i2").tobytes())
        y = d._pop(4800)
        self.assertEqual((len(y), y.dtype), (4800, np.float32))
        self.assertAlmostEqual(float(y[-1]), 8000 / 32768, places=2)
        while d.playing:
            self.assertEqual(len(d._pop(4800)), 4800)
        self.assertEqual(len(d.out), 0)


if __name__ == "__main__":
    unittest.main()
