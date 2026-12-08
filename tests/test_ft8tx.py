"""ft8tx.py: channel symbols against WSJT-X 2.7 ft8code, message checks, the GFSK waveform (length, tones, ramps,
sample rates), slot timing, the QSO auto-sequence and the ADIF line. With WSJT-X installed, generated audio in noise is
also decoded by its jt9.exe.

Run: python -m unittest tests.test_ft8tx
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ft8tx  # noqa: E402

# ft8code.exe "<message>" of WSJT-X 2.7.0, last line
REF = {
    "CQ OM2AMR JN88": "3140652000000001121532630510566036763140652735344674637730624444164615103140652",
    "OK1ABC OM2AMR -12": "3140652656373634621532630517461433323140652014724251443663040502672001473140652",
    "OM2AMR OK1ABC R+05": "3140652654114603121364636627464032543140652647350665032754113415717776623140652",
    "OK1ABC OM2AMR RR73": "3140652656373634621532630517426334763140652651010661142632775060261430333140652",
    "OK1ABC OM2AMR 73": "3140652656373634621532630517456027603140652556347613423245360177770632143140652",
    "QRZ OK1ABC": "3140652000000000621364636617455335673140652530016201611154625035723127333140652",
    "CQ OM2AMR/P JN88": "3140652000000001121532630560566066363140652462171400052331130445500217753140652",
    "CQ DX OM2AMR JN88": "3140652000001047621532630510566021063140652373776566256773303023015233673140652",
    "CQ EU OM2AMR JN88": "3140652000001102621532630510566030353140652154053607554127625576117630713140652",
}

JT9 = shutil.which("jt9") or next((p for p in (r"C:\WSJT\wsjtx\bin\jt9.exe",) if os.path.exists(p)), None)


@unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
class TestSymbols(unittest.TestCase):
    def test_against_wsjtx(self):
        for msg, ref in REF.items():
            with self.subTest(msg=msg):
                self.assertEqual("".join(map(str, ft8tx.symbols(msg))), ref)

    def test_normalize(self):
        self.assertEqual(ft8tx.symbols("  cq   om2amr jn88 "), ft8tx.symbols("CQ OM2AMR JN88"))

    def test_refused(self):
        for bad in ("CQ DXCCX OM2AMR JN88", "CQ DX OM2AMR -10", "HELLO WORLD", "/OM2AMR OK1ABC -10", "OK1ABC OM2AMR -31",
                    "OK1ABC OM2AMR +45", "CQ OM2AMR -10", "OM2AMR", "OK1ABC OM2AMR JN8", "TNX FOR QSO 73 GL"):
            with self.subTest(msg=bad), self.assertRaises(ft8tx.MessageError):
                ft8tx.symbols(bad)

    def test_compound_call(self):
        """A compound call (RD9M/3, OK/DL1ABC) is nonstandard: answered as its hash."""
        self.assertEqual(ft8tx.parse("CQ RD9M/3"), {"to": "CQ", "from": "RD9M/3", "x": ""})
        self.assertEqual(ft8tx.check_message("RD9M/3 OM2AMR JN88"), "<RD9M/3> OM2AMR JN88")
        self.assertEqual(ft8tx.check_message("OK/DL1ABC OM2AMR -10"), "<OK/DL1ABC> OM2AMR -10")
        self.assertEqual(len(ft8tx.symbols("<RD9M/3> OM2AMR JN88")), 79)

    def test_rr73_is_not_a_grid(self):
        self.assertFalse(ft8tx.is_grid("RR73"))
        self.assertTrue(ft8tx.is_grid("JN88"))


@unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
class TestWaveform(unittest.TestCase):
    def test_length_and_level(self):
        for fs in (12000, 44100, 48000):
            w = ft8tx.waveform(ft8tx.symbols("CQ OM2AMR JN88"), 1000.0, fs=fs, amplitude=0.5)
            self.assertEqual(len(w), int(round(79 * 0.16 * fs)))
            self.assertLessEqual(np.max(np.abs(w)), 0.5 + 1e-6)
            self.assertGreater(np.max(np.abs(w)), 0.49)
            self.assertLess(abs(w[0]), 1e-3)      # ramp up
            self.assertLess(abs(w[-1]), 0.05)     # ramp down

    def test_tones(self):
        """The middle of each symbol is at f0 + 6.25 * tone (measured by the phase slope)."""
        fs, f0 = 12000, 1500.0
        syms = ft8tx.symbols("OK1ABC OM2AMR -12")
        w = ft8tx.waveform(syms, f0, fs=fs).astype(np.float64)
        from scipy.signal import hilbert
        ph = np.unwrap(np.angle(hilbert(w)))
        nsps = int(0.16 * fs)
        for i, s in enumerate(syms[1:-1], start=1):
            a, b = i * nsps + nsps // 2 - 200, i * nsps + nsps // 2 + 200
            f = (ph[b] - ph[a]) / (b - a) * fs / (2 * np.pi)
            self.assertAlmostEqual(f, f0 + 6.25 * s, delta=0.6, msg=f"symbol {i}")

    def test_bad_rate_and_frequency(self):
        s = ft8tx.symbols("CQ OM2AMR JN88")
        with self.assertRaises(ValueError):
            ft8tx.waveform(s, 1000.0, fs=22050 + 1)
        with self.assertRaises(ValueError):
            ft8tx.waveform(s, 3500.0)

    @unittest.skipUnless(JT9, "WSJT-X jt9.exe not found")
    def test_jt9_decodes_in_noise(self):
        """Three signals at -18 dB SNR (2500 Hz), synthesized at 48 kHz and brought down to 12 kHz."""
        from scipy.signal import resample_poly
        rng = np.random.default_rng(3)
        n = 15 * 12000
        x = np.zeros(n)
        msgs = {800.0: "CQ OM2AMR JN88", 1600.0: "OK1ABC OM2AMR R-09", 2300.0: "OK1ABC OM2AMR RR73",
                1200.0: "<...> OM2AMR JN88"}     # "<EG1SANTA> OM2AMR JN88": jt9 has not heard EG1SANTA yet
        tx = {f: ("<EG1SANTA> OM2AMR JN88" if m.startswith("<") else m) for f, m in msgs.items()}
        for f0, m in tx.items():
            w = resample_poly(ft8tx.waveform(ft8tx.symbols(m), f0, fs=48000, amplitude=1).astype(float), 1, 4)
            x[6000:6000 + len(w)] += w / np.sqrt(np.mean(w ** 2))
        x += rng.normal(0, np.sqrt(6000 / 2500 * 10 ** 1.8), n)
        x = x / np.max(np.abs(x)) * 0.5
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "261203_120000.wav")
            with wave.open(path, "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(12000)
                f.writeframes((x * 32767).astype("<i2").tobytes())
            out = subprocess.run([JT9, "-8", "-d", "3", path], cwd=d, capture_output=True, text=True,
                                 timeout=120).stdout
        for m in msgs.values():
            self.assertIn(m, out)


class SwapPlayer:
    rate = 12000

    def __init__(self, pos):
        self.pos, self.audio = pos, None

    def replace(self, audio):
        self.audio = audio


@unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
class TestSwap(unittest.TestCase):
    """Sender.swap: a late decode changes the message going out (PTT stays, WSJT-X m_restart)."""

    def swapped(self, old, new, pos_s, skip_n=0, f0=1500.0):
        p = SwapPlayer(int(pos_s * 12000))
        s = ft8tx.Sender(None, p, audio_hz=f0)
        s._syms, s._skip_n, s.message = ft8tx.symbols(old), skip_n, old
        with mock.patch.object(ft8tx.Sender, "busy", property(lambda self: True)):
            ok = s.swap(new)
        return ok, p, s

    def test_seamless_and_new_after(self):
        old, new = "F1POK OM2AMR -10", "F1POK OM2AMR RR73"
        ok, p, s = self.swapped(old, new, 1.5)
        self.assertTrue(ok)
        a = ft8tx.waveform(ft8tx.symbols(old), 1500.0, fs=12000)
        b = ft8tx.waveform(ft8tx.symbols(new), 1500.0, fs=12000)
        self.assertEqual(len(p.audio), len(a))
        n = p.pos + 1920                                       # what the card has + one symbol: exactly the old audio
        np.testing.assert_array_equal(p.audio[:n], a[:n])
        np.testing.assert_allclose(p.audio[-5 * 1920:], b[-5 * 1920:], atol=1e-6)   # the end: the new message
        self.assertEqual(s.message, new)

    def test_refused_when_too_much_differs(self):
        ok, p, _ = self.swapped("F1POK OM2AMR -10", "F1POK OM2AMR RR73", 8.0)
        self.assertFalse(ok)
        self.assertIsNone(p.audio)
        ok, _, _ = self.swapped("CQ OM2AMR JN88", "F1POK OM2AMR -10", 3.0)   # other calls: differ early
        self.assertFalse(ok)

    def test_late_start_cut_kept(self):
        ok, p, _ = self.swapped("F1POK OM2AMR -10", "F1POK OM2AMR RR73", 0.5, skip_n=12000)
        self.assertTrue(ok)
        self.assertEqual(len(p.audio), int(79 * 0.16 * 12000) - 12000)

    @unittest.skipUnless(JT9, "WSJT-X jt9.exe not found")
    def test_jt9_decodes_the_switched_message(self):
        """Switched 1.5 s, 3.5 s and 4.5 s (2 wrong symbols sent already) into the message: WSJT-X decodes the new
        message, not the old one, at -15 dB (other calls each: jt9 drops a repeated text)."""
        rng = np.random.default_rng(5)
        n = 15 * 12000
        x = np.zeros(n)
        cases = ((700.0, 1.5, "F1POK"), (1400.0, 3.5, "DL1ABC"), (2100.0, 4.5, "SP9XYZ"))
        for f0, pos, dx in cases:
            ok, p, _ = self.swapped(f"{dx} OM2AMR -10", f"{dx} OM2AMR RR73", pos, f0=f0)
            self.assertTrue(ok, pos)
            w = np.asarray(p.audio, float)
            x[6000:6000 + len(w)] += w / np.sqrt(np.mean(w ** 2))
        x += rng.normal(0, np.sqrt(6000 / 2500 * 10 ** 1.5), n)
        x = x / np.max(np.abs(x)) * 0.5
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "261208_063730.wav")
            with wave.open(path, "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(12000)
                f.writeframes((x * 32767).astype("<i2").tobytes())
            out = subprocess.run([JT9, "-8", "-d", "3", path], cwd=d, capture_output=True, text=True,
                                 timeout=120).stdout
        for _, _, dx in cases:
            self.assertIn(f"{dx} OM2AMR RR73", out)
            self.assertNotIn(f"{dx} OM2AMR -10", out)


class TestTiming(unittest.TestCase):
    def test_parity(self):
        self.assertEqual(ft8tx.slot_parity(30.0), 0)
        self.assertEqual(ft8tx.slot_parity(46.0), 1)

    def test_next_start(self):
        # 12:00:03 (even slot running, 2.5 s after its start): too late for even -> next even 12:00:30.5
        base = 1_800_000_000.0 - (1_800_000_000.0 % 60)       # a whole minute
        self.assertEqual(ft8tx.next_start(base + 3.0, 0), (base + 30.5, 0.0))
        self.assertEqual(ft8tx.next_start(base + 3.0, 1), (base + 15.5, 0.0))
        start, skip = ft8tx.next_start(base + 1.5, 0)         # 1 s late: goes now, 1 s of audio skipped
        self.assertEqual(start, base + 1.5)
        self.assertAlmostEqual(skip, 1.0)
        self.assertEqual(ft8tx.next_start(base + 0.2, 0), (base + 0.5, 0.0))
        self.assertEqual(ft8tx.next_start(base + 14.9, 1), (base + 15.5, 0.0))
        # a fresh action: up to 4.5 s late still now, the first 1.1 s of lateness sent whole (DT), the rest skipped
        self.assertEqual(ft8tx.next_start(base + 1.0, 0, 4.5, 1.1), (base + 1.0, 0.0))
        start, skip = ft8tx.next_start(base + 4.0, 0, 4.5, 1.1)
        self.assertEqual(start, base + 4.0)
        self.assertAlmostEqual(skip, 2.4)
        self.assertEqual(ft8tx.next_start(base + 5.5, 0, 4.5, 1.1), (base + 30.5, 0.0))


class TestQso(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ft8tx.parse("CQ OK1ABC JO70"), {"to": "CQ", "from": "OK1ABC", "x": "JO70"})
        self.assertEqual(ft8tx.parse("CQ DX OK1ABC JO70"), {"to": "CQ", "from": "OK1ABC", "x": "JO70"})
        self.assertEqual(ft8tx.parse("CQ EU OK1ABC"), {"to": "CQ", "from": "OK1ABC", "x": ""})
        self.assertIsNone(ft8tx.parse("TNX 73 GL"))

    @unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
    def test_answer_a_cq(self):
        q = ft8tx.Qso("OM2AMR", "JN88wq")
        q.answer("CQ OK1ABC JO70", -7, decode_parity=0)
        self.assertEqual(q.parity, 1)
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR JN88")
        self.assertTrue(q.on_decode("OM2AMR OK1ABC -15", -9))
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR R-07")        # our report stays the one of the CQ (WSJT-X)
        self.assertFalse(q.on_decode("OM2AMR DL9XX -01", -3))           # someone else
        self.assertTrue(q.on_decode("OM2AMR OK1ABC RR73", -8))
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR 73")
        self.assertIsNone(q.next_message())
        self.assertEqual(q.state, "done")
        self.assertEqual((q.log["call"], q.log["rst_sent"], q.log["rst_rcvd"], q.log["gridsquare"]),
                         ("OK1ABC", "-07", "-15", "JO70"))
        for m in ("OK1ABC OM2AMR JN88", "OK1ABC OM2AMR R-07", "OK1ABC OM2AMR 73"):
            ft8tx.symbols(m)                                            # every message is sendable

    def test_parse_nonstandard(self):
        self.assertEqual(ft8tx.parse("CQ EG1SANTA"), {"to": "CQ", "from": "EG1SANTA", "x": ""})
        self.assertEqual(ft8tx.parse("<OM2AMR> EG1SANTA RR73"), {"to": "OM2AMR", "from": "EG1SANTA", "x": "RR73"})
        self.assertEqual(ft8tx.parse("OM2AMR <EG1SANTA> -10"), {"to": "OM2AMR", "from": "EG1SANTA", "x": "-10"})
        self.assertIsNone(ft8tx.parse("OM2AMR <...> -10"))

    def test_hash22(self):
        # the same hash as the decoder's table (PyFT8 receiver, which resolves real WSJT-X hashed calls)
        if not ft8tx.IMPORT_ERROR:
            ft8tx.ft8.pft8.add_call_hash("EG1SANTA")
            self.assertEqual(ft8tx.ft8.pft8.call_hashes[(ft8tx.hash22("EG1SANTA"), 22)], "EG1SANTA")

    @unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
    def test_answer_nonstandard_cq(self):
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.answer("CQ EG1SANTA", -5, decode_parity=0)
        self.assertEqual(q.next_message(), "<EG1SANTA> OM2AMR JN88")
        self.assertTrue(q.on_decode("OM2AMR <EG1SANTA> -12", -6))
        self.assertEqual(q.next_message(), "<EG1SANTA> OM2AMR R-05")
        self.assertTrue(q.on_decode("<OM2AMR> EG1SANTA RR73", -6))
        self.assertEqual(q.next_message(), "<EG1SANTA> OM2AMR 73")
        self.assertEqual(q.log["call"], "EG1SANTA")
        rx = ft8tx.ft8.pft8
        rx.add_call_hash("EG1SANTA")
        for m in ("<EG1SANTA> OM2AMR JN88", "<EG1SANTA> OM2AMR R-05", "<EG1SANTA> OM2AMR 73"):
            self.assertEqual(" ".join(rx.unpack(ft8tx.pack77(m))), m)     # decodes back to the same text
        self.assertEqual(ft8tx.check_message("eg1santa om2amr 73"), "<EG1SANTA> OM2AMR 73")
        for bad in ("CQ EG1SANTA", "<EG1SANTA> <PC40EUDXF> 73"):
            with self.subTest(msg=bad), self.assertRaises(ft8tx.MessageError):
                ft8tx.check_message(bad)

    def test_call_cq(self):
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.call_cq(parity=0)
        self.assertEqual(q.next_message(), "CQ OM2AMR JN88")
        self.assertEqual(q.next_message(), "CQ OM2AMR JN88")            # CQ repeats without limit
        self.assertTrue(q.on_decode("OM2AMR OK1ABC JO70", -12, decode_parity=1))
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR -12")
        self.assertTrue(q.on_decode("OM2AMR OK1ABC R-05", -11))
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR RR73")
        self.assertTrue(q.on_decode("OM2AMR OK1ABC 73", -11))
        self.assertEqual(q.state, "done")
        self.assertEqual(q.log["rst_rcvd"], "-05")

    def test_call_cq_dx(self):
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.call_cq(parity=0, mod="DX")
        self.assertEqual(q.next_message(), "CQ DX OM2AMR JN88")
        self.assertTrue(q.on_decode("OM2AMR W1ABC FN42", -15, decode_parity=1))
        self.assertEqual(q.next_message(), "W1ABC OM2AMR -15")

    def test_no_answer_gives_up(self):
        q = ft8tx.Qso("OM2AMR", "JN88", retries=3)
        q.answer("CQ OK1ABC JO70", -7, decode_parity=0)
        self.assertEqual([q.next_message() for _ in range(4)], ["OK1ABC OM2AMR JN88"] * 3 + [None])
        self.assertEqual(q.state, "idle")

    def test_double_click_r_report_after_giving_up(self):
        """F5OYA/P 2026-12-07: we gave up sending our report, its R-10 came later; a double click on it sends RR73
        with the report we sent (was: "nothing to answer in that message")."""
        old = ft8tx.Qso("OM2AMR", "JN88", retries=3)
        old.answer("OM2AMR F5OYA/P JN13", -18, decode_parity=1)
        self.assertEqual([old.next_message() for _ in range(4)], ["F5OYA/P OM2AMR -18"] * 3 + [None])
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.answer("OM2AMR F5OYA/P R-10", -8, decode_parity=1, prev=old)
        self.assertEqual(q.next_message(), "F5OYA/P OM2AMR RR73")
        self.assertEqual((q.log["rst_sent"], q.log["rst_rcvd"], q.log["gridsquare"]), ("-18", "-10", "JN13"))
        self.assertEqual(q.parity, 0)

    def test_double_click_r_report_fresh(self):
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.answer("OM2AMR OK1ABC R-10", -4, decode_parity=1)
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR RR73")
        self.assertEqual((q.log["rst_sent"], q.log["rst_rcvd"]), ("-04", "-10"))

    def test_double_click_rr73_keeps_the_log(self):
        old = ft8tx.Qso("OM2AMR", "JN88")
        old.answer("OM2AMR OK1ABC -10", -4, decode_parity=1)
        old.next_message()
        self.assertTrue(old.on_decode("OM2AMR OK1ABC RR73", -4))
        logged = old.log
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.answer("OM2AMR OK1ABC RR73", -4, decode_parity=1, prev=old)
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR 73")
        self.assertIs(q.log, logged)                                     # the same record: not logged twice

    def test_they_called_us_with_report(self):
        q = ft8tx.Qso("OM2AMR", "JN88")
        q.answer("OM2AMR OK1ABC -10", -4, decode_parity=1)
        self.assertEqual(q.parity, 0)
        self.assertEqual(q.next_message(), "OK1ABC OM2AMR R-04")

    def test_adif(self):
        line = ft8tx.adif_record({"call": "OK1ABC", "mode": "FT8", "rst_sent": "-09"}, freq_hz=14_074_000)
        self.assertIn("<call:6>OK1ABC ", line)
        self.assertIn("<band:3>20m ", line)
        self.assertIn("<freq:9>14.074000 ", line)
        self.assertTrue(line.endswith("<eor>"))


class FakeRig:
    def __init__(self, refuse=False, drop=False):
        self.refuse, self.drop, self.events, self.keepalives = refuse, drop, [], 0

    def ptt(self, on, tx_hz=None):
        if on and self.refuse:
            raise ValueError("outside the TX bands")
        self.events.append(("ptt", on, time.time()))

    def keepalive(self):
        self.keepalives += 1
        if self.drop:
            raise RuntimeError("the radio is not transmitting")


class FakePlayer:
    rate = 12000

    def __init__(self, fail=False):
        self.fail, self.played, self.last_end, self.length = fail, None, "", 0.6
        self._stop = threading.Event()
        self._t = None

    @property
    def playing(self):
        return self._t is not None and self._t.is_alive()

    def play(self, audio, start_at=None, on_done=None):
        if self.playing:
            raise RuntimeError("already playing")
        self.played = (len(audio), start_at)
        self._stop.clear()

        def run():
            while start_at and time.time() < start_at:
                time.sleep(0.01)
            end = "error: device gone" if self.fail else ("stopped" if self._stop.wait(self.length) else "done")
            self.last_end = end
            on_done(end)
        self._t = threading.Thread(target=run, daemon=True)
        self._t.start()

    def stop(self, wait=True):
        self._stop.set()
        if wait and self._t is not None:
            self._t.join(2.0)


@unittest.skipIf(ft8tx.IMPORT_ERROR, ft8tx.IMPORT_ERROR or "")
class TestSender(unittest.TestCase):
    def setUp(self):
        self.now = lambda: time.time()
        p = mock.patch.object(ft8tx, "next_start", lambda now, parity, *a: (now + 0.3, 0.0))
        p.start()
        self.addCleanup(p.stop)

    def run_send(self, rig, player, stop_after=None):
        s = ft8tx.Sender(rig, player, audio_hz=1000.0)
        s.TAIL_S = 0.0
        done = threading.Event()
        s.send("CQ OM2AMR JN88", 0, on_done=lambda r: done.set())
        if stop_after:
            time.sleep(stop_after)
            s.stop()
        self.assertTrue(done.wait(30))
        return s

    def test_sent(self):
        rig, player = FakeRig(), FakePlayer()
        s = self.run_send(rig, player)
        self.assertEqual(s.result, "sent")
        self.assertEqual([e[1] for e in rig.events], [True, False])
        self.assertEqual(player.played[0], int(79 * 0.16 * 12000))
        self.assertGreaterEqual(player.played[1] - rig.events[0][2], 0.19)   # TX delay before the audio
        self.assertGreater(rig.keepalives, 0)

    def test_refused_band_plays_nothing(self):
        rig, player = FakeRig(refuse=True), FakePlayer()
        s = self.run_send(rig, player)
        self.assertTrue(s.result.startswith("error: outside"))
        self.assertIsNone(player.played)
        self.assertEqual(rig.events, [])

    def test_audio_error_releases_ptt(self):
        rig = FakeRig()
        s = self.run_send(rig, FakePlayer(fail=True))
        self.assertEqual(s.result, "error: device gone")
        self.assertEqual([e[1] for e in rig.events], [True, False])

    def test_stop_while_sending(self):
        rig = FakeRig()
        s = self.run_send(rig, FakePlayer(), stop_after=0.5)
        self.assertEqual(s.result, "stopped")
        self.assertEqual([e[1] for e in rig.events], [True, False])

    def test_ptt_lost_stops_the_audio(self):
        """The radio drops TX (e.g. retuned): PTT released, the audio stopped, and the next TX can start at once."""
        rig, player = FakeRig(drop=True), FakePlayer()
        player.length = 20.0
        s = self.run_send(rig, player)
        self.assertTrue(s.result.startswith("error: the radio is not"))
        self.assertFalse(player.playing)
        rig.drop = False
        player.length = 0.6
        self.assertEqual(self.run_send(rig, player).result, "sent")

    def test_bad_message_fails_at_once(self):
        with self.assertRaises(ft8tx.MessageError):
            ft8tx.Sender(FakeRig(), FakePlayer()).send("TNX FOR QSO 73 GL", 0)


if __name__ == "__main__":
    unittest.main()
