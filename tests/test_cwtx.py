"""Run: python -m unittest tests.test_cwtx

CW TX (cwtx.py): Morse timing, click-free keying, a whole text through a fake radio, STOP, and our own CW decoder
reading the generated audio back."""
import os
import sys
import tempfile
import unittest
from unittest import mock
import time

import numpy as np
from scipy.signal import hilbert

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cw  # noqa: E402
import cwtx  # noqa: E402
import rigfollow  # noqa: E402
import txaudio  # noqa: E402

RATE = 48000


class FakeRig:
    def __init__(self):
        self.tx_on, self.tx_reason, self.kept = False, "", 0

    def keepalive(self):
        self.kept += 1


class FakeFollow:
    def __init__(self, mode="CW", hz=7_025_000):
        self.rig, self.cw_tx, self.voice = FakeRig(), False, False
        self.mode, self.hz = mode, hz
        self.radio = {"mode": "DIG"}
        self.keys = []

    def get_vfo(self):
        return self.hz, self.mode, False

    def why_no_tx(self):
        return ""

    def allowed(self, hz):
        return "40m" if 7.0e6 <= hz <= 7.2e6 else None

    def transmitting(self):
        return self.rig.tx_on

    def ptt(self, on):
        self.keys.append(on)
        self.rig.tx_on = on


class FakeStream(txaudio.BlockStream):
    """The real play() on a card that only takes the time."""

    def __init__(self, *a):
        self.rate, self.channels, self.gain, self.latency_s = RATE, 1, np.float32(1), 0.0
        self.sent, self.error, self.out, self.stream = 0, "", [], self

    def write(self, b):
        self.out.append(np.frombuffer(b, np.float32))
        time.sleep(len(self.out[-1]) / RATE)

    def close(self):
        pass


def make(tmp_path, mode="CW", busy=""):
    import pathlib
    tmp_path = pathlib.Path(tmp_path)
    f = FakeFollow(mode)
    c = cwtx.CwTx(str(tmp_path / "cwtx.json"), f, lambda: "card", lambda: 0.0, busy_fn=lambda: busy,
                  stream_factory=lambda dev, g: FakeStream())
    return f, c


@mock.patch.object(cwtx, "TX_DELAY_S", 0.0)
@mock.patch.object(cwtx, "TAIL_S", 0.0)
class CwTxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_parse_prosigns_and_spaces(self):
        toks, bad = cwtx.parse("  cq  de om0abc <ar> k~ ")
        assert "".join(t for t, _ in toks) == "CQ DE OM0ABC <AR> K"
        assert dict(toks)["<AR>"] == ".-.-."
        assert bad == "~"


    def test_ready_texts(self):
        f, c = make(self.tmp)
        assert c.status()["texts"] == cwtx.TEXTS
        c.set_settings({"texts": [["cq", " cq de  {MYCALL} k "], ["gone", ""], ["", "tu {CALL}"]]})
        want = [["CQ", "CQ DE {MYCALL} K"], ["TU {CALL}", "TU {CALL}"]]
        assert c.status()["texts"] == want
        assert cwtx.load(c.path)["texts"] == want                 # kept for the next start
        with self.assertRaises(ValueError):
            c.set_settings({"texts": [["X", "{CAL} K"]]})         # a mistyped name would go out as letters
        assert c.cfg["texts"] == want
        c.set_settings({"texts": []})
        assert c.cfg["texts"] == cwtx.TEXTS
        with open(c.path, "w") as fh:
            fh.write('{"wpm": 15, "texts": [1]}')
        assert cwtx.load(c.path)["texts"] == cwtx.TEXTS


    def test_paris_is_50_dots(self):
        toks, _ = cwtx.parse("PARIS PARIS")
        marks, starts, total = cwtx.timeline(toks, 20, RATE)
        u = 1.2 / 20 * RATE                      # 60 ms
        assert starts[toks.index(("P", ".--.")) + 6] == round(50 * u)   # the 2nd PARIS begins 50 dots later
        assert marks[0] == (0, round(u))


    def test_envelope_has_no_clicks(self):
        toks, _ = cwtx.parse("TEST")
        marks, _s, total = cwtx.timeline(toks, 30, RATE)
        tone = 1400.0
        whole = cwtx.render(marks, 0, total, tone, RATE)
        # rendered in odd pieces = the same samples (the stream gets blocks of any size)
        parts, a = [], 0
        for n in (37, 480, 1, 999, 5000, 333):
            while a < total:
                b = min(total, a + n)
                parts.append(cwtx.render(marks, a, b, tone, RATE))
                a = b
                break
        parts.append(cwtx.render(marks, a, total, tone, RATE))
        assert np.allclose(np.concatenate(parts), whole, atol=1e-6)
        env = np.abs(hilbert(whole))
        assert env.max() < cwtx.PEAK * 1.02
        # the spectrum 300 Hz away from the tone is far below it (hard keying: only ~ -30 dB)
        spec = np.abs(np.fft.rfft(whole * np.hanning(len(whole))))
        f = np.fft.rfftfreq(len(whole), 1 / RATE)
        peak = spec[np.abs(f - tone) < 20].max()
        side = spec[np.abs(np.abs(f - tone) - 300) < 50].max()
        assert 20 * np.log10(side / peak) < -50


    def test_own_decoder_reads_it(self):
        text = "CQ CQ DE OM0ABC OM0ABC K"
        toks, _ = cwtx.parse(text)
        marks, _s, total = cwtx.timeline(toks, 22, RATE)
        tone = 1000.0
        y = cwtx.render(marks, 0, total + RATE, tone, RATE)
        y = np.concatenate((np.zeros(RATE // 2, np.float32), y))
        z = hilbert(y) * np.exp(-2j * np.pi * tone / RATE * np.arange(len(y)))   # the carrier to 0 Hz
        x = z[::3]                                   # 16 kHz complex baseband (only the signal near 0 Hz)
        fs = RATE / 3
        rng = np.random.default_rng(1)
        x = (x + 0.01 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)
        d = cw.CwDecoder(lambda k, v: None)
        d.set_enabled(True)
        for i in range(0, len(x), 2048):
            d.feed(x[i:i + 2048], fs, 7_030_000.0, (-250.0, 250.0))
        got = " ".join("".join(d.text).split())
        assert "OM0ABC" in got and "CQ" in got, got


    def test_send_keys_and_releases(self):
        f, c = make(self.tmp)
        c.arm(True)
        assert f.cw_tx
        assert c.resolve() == (7_025_000.0, rigfollow.CW_TX_DIAL_HZ)   # TX at the VFO: the tone 1400 Hz over the dial
        c.send("E E", wpm=45)
        c.thread.join(5)
        assert f.keys == [True, False] and c.result == "sent"
        audio = np.concatenate(c.stream.out)
        assert len(audio) == c.job["total"]
        assert cwtx.load(os.path.join(self.tmp, "cwtx.json"))["wpm"] == 45
        c.arm(False)
        assert not f.cw_tx and c.stream is None


    def test_station_out_of_reach_and_busy(self):
        f, c = make(self.tmp)
        c.arm(True)
        try:
            c.send("TEST", tx_hz=7_028_000)                  # 3 kHz above: outside the tone range
            raise AssertionError("not refused")
        except ValueError as e:
            assert "outside the radio's TX passband" in str(e)
        f2, c2 = make(self.tmp, busy="FT8 TX is on")
        try:
            c2.arm(True)
            raise AssertionError("not refused")
        except ValueError as e:
            assert "FT8" in str(e)
        assert not f2.cw_tx


    def test_usb_vfo_carrier_at_pitch(self):
        f, c = make(self.tmp, mode="USB")
        c.arm(True)
        assert c.resolve() == (7_025_700.0, 700.0)


    def test_stop_ends_the_mark_softly(self):
        f, c = make(self.tmp)
        c.arm(True)
        c.send("TTTTTTTTTTTTTTTTTTTT", wpm=5)                # dashes 0.72 s long
        time.sleep(0.5)
        c.stop()
        assert c.result == "stopped" and f.keys == [True, False]
        audio = np.concatenate(c.stream.out)
        assert len(audio) < c.job["total"]
        assert abs(audio[-1]) < 1e-3                        # the fall ended in silence
        assert np.max(np.abs(np.diff(audio))) < 2 * np.pi * 1400 / RATE * cwtx.PEAK * 1.1   # no jump: no click


    def test_rigfollow_maps_cw_to_dig_while_armed(self):
        f = rigfollow.RigFollow("nofile.json", "A", lambda: (7_025_000, "CW", False))
        assert f.radio_target(7_025_000, "CW", False) == (7_025_000, "CW")
        f.cw_tx = True
        assert f.radio_target(7_025_000, "CW", False) == (7_025_000 - rigfollow.CW_TX_DIAL_HZ, "DIG")
        assert f.radio_target(7_025_000, "USB", False) == (7_025_000, "DIG")


if __name__ == "__main__":
    unittest.main()
