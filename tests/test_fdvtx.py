"""fdvtx.py + mictx.py + rigfollow.py: a FREEDV over with a fake radio, a fake card and a fake encoder program: the voice to
the encoder, its signal to the card, PTT held until the end of the over is out (and never longer than the limit). One
test runs the real freedv_rx.exe when it is installed: our signal received back with the callsign.

Run: python -m unittest tests.test_fdvtx
"""
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fdvtx  # noqa: E402
import freedv  # noqa: E402
import mictx  # noqa: E402
import rig897  # noqa: E402
from test_rigfollow import Base  # noqa: E402

EXE = os.environ.get("FREEDV_EXE", freedv.EXE)


def has_tx(exe):
    """freedv_rx.exe with the transmitter (an older build answers --tx with its usage)."""
    try:
        return subprocess.run([exe, "--tx", "2", "--call", "TEST"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Card:
    """The card's stream: plays in real time what it gets."""

    def __init__(self, device, gain_db):
        self.gain, self.underruns, self.max, self.closed = 1.0, 0, 24000, False
        self.x, self.end = [], 0.0

    def write(self, x):
        self.x.append(np.asarray(x))
        self.end = max(self.end, time.monotonic()) + len(x) / 48000

    def buffered_s(self):
        return max(0.0, self.end - time.monotonic())

    def splice(self):
        pass

    def close(self):
        self.closed = True


class FakeEncoder:
    """Gives the voice back at once; the end mark (0.2 s) after finish(), unless it hangs."""
    hang = False

    def __init__(self, ver, lsb, call, rate, write):
        self.ver, self.lsb, self.call, self.rate, self.write = ver, lsb, call, rate, write
        self.fed_s = self.out_s = 0.0
        self.error, self.done, self.aborted, self.finished = "", threading.Event(), False, False

    def feed(self, y):
        self.fed_s += len(y) / self.rate
        self.write(y)
        self.out_s = self.fed_s

    def finish(self):
        self.finished = True
        if not self.hang:
            self.write(np.full(self.rate // 5, 0.5))
            self.done.set()

    def abort(self):
        self.aborted = True


class Flow(Base):
    def make(self, mode="FREEDV", hz=7_174_000.0, call="OM2AMR", encoder=FakeEncoder):
        self.vfo.hz, self.vfo.mode = hz, mode
        f = self.follower(ptt="cat")
        f.band_of = lambda hz: "ham"
        self.cards, self.encs = [], []

        def card(dev, gain):
            self.cards.append(Card(dev, gain))
            return self.cards[-1]

        def enc(*a):
            self.encs.append(encoder(*a))
            return self.encs[-1]
        mic = mictx.MicTx(os.path.join(self.dir.name, "mictx.json"), f, lambda: "Realtek", stream_factory=card,
                          card_rate=lambda d: 48000, clock=self.clock)
        self.dec = freedv.FreedvDecoder()
        mic.fdv = fdvtx.FdvTx(self.dec, lambda: call, encoder=enc)
        mic.fdv.why = lambda: "" if call else "no callsign"
        f.why_no_freedv = mic.fdv.why
        return f, mic

    def keyed(self, **kw):
        f, mic = self.make(**kw)
        mic.arm(True)
        self.run_steps(f)
        f.ptt(True)
        return f, mic

    pcm = (0.1 * np.sin(np.arange(800) / 3) * 32767).astype("<i2").tobytes()

    def wait_off(self, f, limit=4.0):
        t0 = time.monotonic()
        while f.transmitting() and time.monotonic() - t0 < limit:
            time.sleep(0.01)
        took = time.monotonic() - t0
        for t in threading.enumerate():         # it still writes mictx_last.wav
            if t.name == "mictx-tail":
                t.join(3)
        return took

    def test_tune_finds_the_freedv_level(self):
        """TUNE of the FREEDV tab on the real clock: the FREEDV level with the ALC at 0 is saved, DRIVE stays."""
        import txauto
        import txdrive
        f, mic = self.make()
        f.clock = time.monotonic
        drive = txdrive.Drive(os.path.join(self.dir.name, "d.json"), f, [(7_000_000, 7_200_000, "40 m")])
        drive.set("40 m", -4.0)
        mic.drive_fn, mic.band_fn = drive.db, drive.band
        mic.auto = txauto.AlcTune(f, drive)
        mic.set_settings({"fdv_level_db": -3.0})
        gain = lambda: 20 * np.log10(float(self.cards[0].gain))  # noqa: E731
        knee = -12.5                                            # dB on the card where the ALC begins
        mic.tune(True, fdv=True)
        with self.assertRaisesRegex(ValueError, "already"):
            mic.tune(True, fdv=True)
        end, keyed = time.monotonic() + 20, False
        while time.monotonic() < end and mic.auto.state["state"] not in ("done", "fail"):
            self.radio.alc = max(0, int(gain() - knee) + 1) if gain() > knee else 0
            f.step()
            if not keyed and self.radio.mode == rig897.MODES["DIG"] and not f.why_no_tx():
                keyed = True
            if keyed:
                f.ptt(True)
            time.sleep(0.02)
        self.assertEqual(mic.auto.state["state"], "done", mic.auto.state)
        self.assertEqual(self.encs, [])                         # a tone, no encoder
        self.assertAlmostEqual(np.abs(np.concatenate(self.cards[0].x)).max(), mictx.TONE_PEAK, delta=0.02)
        got = mic.cfg["fdv_level_db"]
        self.assertTrue(knee - 0.6 <= got - 4.0 <= knee, got)
        self.assertEqual(mictx.load(mic.path)["fdv_level_db"], got)
        self.assertEqual(drive.db(), -4.0)
        time.sleep(0.1)
        self.assertAlmostEqual(gain(), got - 4.0, places=3)     # the tone goes on at the level found
        f.ptt(False, now=True)
        mic.tune(False)
        self.assertFalse(mic.armed)
        self.vfo.mode = "USB"
        with self.assertRaisesRegex(ValueError, "FREEDV"):
            mic.tune(True, fdv=True)
        self.assertFalse(mic.tuning)

    def test_alc_lowers_the_level(self):
        f, mic = self.keyed()
        mic.guard.clock = self.clock
        mic.band_fn = lambda: "40 m"
        self.radio.alc = 2
        mic.audio(self.pcm, 16000)
        base = mic.cfg["fdv_level_db"]
        gain = lambda: 20 * np.log10(float(self.cards[0].gain))  # noqa: E731
        self.assertAlmostEqual(gain(), base, 3)
        for _ in range(5):
            f.ptt(True)
            self.run_steps(f, 5, dt=0.1)
        self.assertLess(gain(), base - 0.9)                 # without TX meter = ALC
        self.assertEqual(mic.status()["alc_cut"], mic.guard.cut())
        self.assertEqual(mic.cfg["fdv_level_db"], base)     # the setting stays
        self.radio.alc = 0
        now = gain()
        for _ in range(3):
            f.ptt(True)
            self.run_steps(f, 5, dt=0.1)
        self.assertEqual(gain(), now)
        f.ptt(False, now=True)

    def test_alc_limit_in_ssb(self):
        for alc, less in ((3, False), (5, True)):
            f, mic = self.keyed(mode="USB")
            mic.guard.clock = self.clock
            self.radio.alc = alc
            mic.audio(self.pcm, 16000)
            for _ in range(4):
                f.ptt(True)
                self.run_steps(f, 5, dt=0.1)
            self.assertEqual(mic.guard.cut() > 0, less)
            self.assertAlmostEqual(20 * np.log10(float(self.cards[0].gain)), mic.cfg["ssb_db"] - mic.guard.cut(), 3)
            f.ptt(False, now=True)
            mic.arm(False)
            f.close()

    def test_radio_in_dig_on_the_same_frequency(self):
        f, mic = self.make()
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["USB"])
        self.assertIn("MIC", f.why_no_tx())                 # not the radio's own microphone as SSB
        mic.arm(True)
        self.run_steps(f, 4)      # PTT only after the radio is read back in the mode
        self.assertEqual((self.radio.mode, self.radio.hz), (rig897.MODES["DIG"], 7_174_000))
        self.assertEqual(f.why_no_tx(), "")

    def test_no_callsign_no_tx(self):
        f, mic = self.make(call="")
        mic.arm(True)
        self.run_steps(f)
        with self.assertRaisesRegex(ValueError, "callsign"):
            f.ptt(True)

    def test_ptt_held_until_the_end_mark_is_out(self):
        f, mic = self.keyed()
        mic.cfg.update(ssb_db=-4.0, fdv_level_db=-9.0)
        for _ in range(10):
            m = mic.audio(self.pcm, 16000)
            self.assertTrue(m["on_air"])
        self.assertEqual(self.dec.info()["tx"]["call"], "OM2AMR")
        self.assertAlmostEqual(20 * np.log10(self.cards[0].gain), -9.0, places=3)     # its own level, not SSB's
        f.ptt(False)
        self.assertTrue(f.transmitting())                    # released by the page, the end still goes out
        self.assertTrue(self.encs[0].finished)
        self.assertFalse(mic.audio(self.pcm, 16000)["on_air"])
        mic.release()                                        # the page's second request changes nothing
        self.assertTrue(f.transmitting())
        t = self.wait_off(f)
        self.assertGreater(t, 0.5)                           # 0.5 s of voice + 0.2 s of the mark were buffered
        self.assertLess(t, 1.2)
        time.sleep(0.05)
        self.assertFalse(f.tx_req)
        self.assertIsNone(self.dec.info()["tx"])
        self.assertEqual(self.cards[0].max, 24000)
        self.assertEqual(self.radio.tx if hasattr(self.radio, "tx") else False, False)

    def test_release_first_by_the_mic_request(self):
        f, mic = self.keyed()
        mic.audio(self.pcm, 16000)
        mic.release()
        self.assertTrue(f.transmitting())
        f.ptt(False)
        self.assertTrue(f.transmitting())
        self.assertLess(self.wait_off(f), 1.0)

    def test_hanging_encoder_does_not_hold_ptt(self):
        class Hang(FakeEncoder):
            hang = True
        f, mic = self.keyed(encoder=Hang)
        mic.audio(self.pcm, 16000)
        f.ptt(False)
        self.assertLess(self.wait_off(f), fdvtx.TAIL_MAX_S + 0.5)
        self.assertFalse(f.transmitting())
        time.sleep(0.05)
        self.assertTrue(self.encs[0].aborted)

    def test_busy_lock_does_not_hold_ptt(self):
        f, mic = self.keyed()
        mic.audio(self.pcm, 16000)
        free = threading.Event()

        def hold():
            with mic.lock:
                free.wait(3)
        t = threading.Thread(target=hold)
        t.start()
        time.sleep(0.05)
        try:
            f.ptt(False)
            self.assertFalse(f.transmitting())
        finally:
            free.set()
            t.join()

    def test_high_swr_cuts_at_once_and_ptt_again_starts_a_new_over(self):
        f, mic = self.keyed()
        mic.audio(self.pcm, 16000)
        f.rig.stop_tx("HIGH SWR")
        f.ptt(False)
        self.assertFalse(f.transmitting())
        mic.stop()
        self.assertTrue(self.encs[0].aborted)
        f.ptt(True)
        self.assertTrue(mic.audio(self.pcm, 16000)["on_air"])
        self.assertEqual(len(self.encs), 2)

    def test_mic_off_during_an_over(self):
        f, mic = self.keyed()
        mic.audio(self.pcm, 16000)
        mic.arm(False)
        self.assertFalse(f.transmitting())
        self.assertTrue(self.cards[0].closed)

    def test_encoder_that_ended(self):
        f, mic = self.keyed()
        mic.audio(self.pcm, 16000)
        self.encs[0].error = "ended (code 1)"
        with self.assertRaisesRegex(ValueError, "FREEDV"):
            mic.audio(self.pcm, 16000)
        self.assertFalse(mic.audio(self.pcm, 16000)["on_air"])
        f.ptt(False)
        self.assertFalse(f.transmitting())

    def test_tone_goes_out_without_the_encoder(self):
        f, mic = self.keyed()
        mic.tone = True
        mic.audio(self.pcm, 16000)
        self.assertEqual(self.encs, [])
        f.ptt(False)
        self.wait_off(f, 1.0)

    def test_ssb_last_word_goes_out(self):
        """PTT released: the radio stays keyed until the voice already given to the card is out, never long."""
        f, mic = self.keyed(mode="USB", hz=14_200_000.0)
        for _ in range(3):
            mic.audio(self.pcm, 16000)
        t0 = time.monotonic()
        f.ptt(False)
        self.assertTrue(f.transmitting())
        self.assertFalse(mic.audio(self.pcm, 16000)["on_air"])     # a late block of the page starts nothing new
        self.assertIsNone(mic.session)
        self.wait_off(f, 1.0)
        self.assertLess(time.monotonic() - t0, mictx.VOICE_TAIL_MAX_S + 0.3)
        self.assertGreater(time.monotonic() - t0, 0.1)
        self.assertFalse(mic.tail)
        f.ptt(False)
        self.assertFalse(f.transmitting())

    def test_ssb_hung_card_does_not_hold_the_radio(self):
        f, mic = self.keyed(mode="USB", hz=14_200_000.0)
        mic.audio(self.pcm, 16000)
        mic.stream.buffered_s = lambda: 9.0
        f.ptt(False)
        self.wait_off(f, mictx.VOICE_TAIL_MAX_S + 0.5)

    def test_inverting_transponder_refused(self):
        f, mic = self.make(hz=145_900_000.0)
        mic.arm(True)
        self.run_steps(f)
        f.get_uplink = lambda: (435_100_000, True)
        self.assertIn("inverting", f.why_no_tx())
        f.get_uplink = lambda: (435_100_000, False)
        self.assertEqual(f.why_no_tx(), "")


class Version(unittest.TestCase):
    def test_auto_answers_as_heard(self):
        d = freedv.FreedvDecoder()
        t = fdvtx.FdvTx(d, lambda: "OM2AMR")
        self.assertEqual(t.version(7174000), 2)
        rec = {"t": time.time() - 60, "dur": 30, "freq_hz": 7174000, "v": 1}
        d.history.append(rec)
        self.assertEqual(t.version(7174300), 1)
        self.assertEqual(t.version(14236000), 2)
        d.history[-1] = dict(rec, t=time.time() - 3000)
        self.assertEqual(t.version(7174000), 2)
        d.set_version("v1")
        self.assertEqual(t.version(14236000), 1)

    def test_v1_callsign_length(self):
        got = []
        t = fdvtx.FdvTx(freedv.FreedvDecoder(version="v1"), lambda: "EA8/OM2AMR/P", encoder=lambda *a: got.append(a))
        t.why = lambda: ""
        t.begin(7174000, 16000, None)
        self.assertEqual(got[0][:3], (1, True, "OM2AMR"))


@unittest.skipUnless(has_tx(EXE), "freedv_rx.exe with the transmitter is not installed")
class RealProgram(unittest.TestCase):
    def test_sent_and_received(self):
        """A quiet room through Encoder (at 14.7 kHz, a 44.1 kHz card) and back through the receiver."""
        from scipy.signal import hilbert, resample_poly
        rate, exe = 14700, freedv.EXE
        voice = 0.002 * np.random.default_rng(2).normal(size=rate * 12)    # (a synthetic buzz confuses the end detector of V2)
        for ver, hz in ((2, 7174000), (1, 7174000), (1, 14236000)):
            with self.subTest(ver=ver, hz=hz):
                out = []
                freedv.EXE = EXE
                try:
                    e = fdvtx.Encoder(ver, freedv.v1_lsb(hz), "OM2AMR", rate, out.append)
                finally:
                    freedv.EXE = exe
                for i in range(0, len(voice), 735):
                    e.feed(voice[i:i + 735])
                    time.sleep(0.001)
                e.finish()
                self.assertTrue(e.done.wait(15))
                self.assertEqual(e.error, "")
                x = np.clip(np.concatenate(out), -mictx.TONE_PEAK, mictx.TONE_PEAK)
                self.assertAlmostEqual(len(x) / rate, 12.4, delta=0.3)
                p = np.abs(np.fft.rfft(x)) ** 2          # narrow: V1 needs the filter of freedv_rx.cpp (7 % without it)
                f = np.fft.rfftfreq(len(x), 1 / rate)
                self.assertLess(p[(f < 600) | (f > 2400)].sum() / p.sum(), 0.02)
                z = hilbert(resample_poly(x, 80, 147))
                iq = np.concatenate((z * np.exp(-2j * np.pi * 1500 * np.arange(len(z)) / 8000), np.zeros(16000)))
                iq = iq + 0.003 * (np.random.default_rng(1).normal(size=(2, len(iq))).T @ np.array([1, 1j]))
                r = subprocess.run([EXE] + (["--v1-lsb"] if freedv.v1_lsb(hz) else []), input=iq.astype(np.complex64).tobytes(),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
                st = [json.loads(ln) for ln in io.StringIO(r.stderr.decode()) if ln.startswith("{")]
                self.assertEqual(max(s["v"] for s in st), ver)
                self.assertEqual({s["call"] for s in st if s["call"]}, {"OM2AMR"})
                self.assertEqual(st[-1]["eoo"], 1)
                self.assertGreater(len(r.stdout) / 32000, 10)


if __name__ == "__main__":
    unittest.main()
