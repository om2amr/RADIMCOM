"""spyshare.py + spyserver.py over a real TCP connection on this PC: who controls the dongle, and that a VFO held by its
own station (the FT-897, a decoder …) is never tuned by a client. No dongle: the samples are zeros.

Run: python -m unittest tests.test_spyshare
"""
import os
import socket
import struct
import sys
import threading
import time
import unittest
from unittest import mock

import numpy as np
import scipy.fft  # noqa: F401 - loaded before the threads, as in app.py and rpi/spyshare_pi.py: two threads that import
import scipy.signal  # noqa: F401 - scipy for the first time at once can end in a deadlock of the import locks

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import daylog  # noqa: E402
import spyserver  # noqa: E402
import spyshare  # noqa: E402

FS = 2400000
CENTER = 145000000.0


class FakeRx:
    """The receiver of the sharing VFO: keeps what it was told to change."""
    lo = 0.0
    tuner_min, tuner_max = 24e6, 1766e6
    gains = [0.0, 10.0, 20.0]

    def __init__(self):
        self.cfg = {"vfo": "A", "driver": "rtl", "sample_rate": FS, "center_hz": CENTER, "tune_hz": CENTER, "gain": 10.0}
        self.changes = []

    def update(self, changes):
        self.changes.append(changes)
        self.cfg.update(changes)

    def _usable(self):
        return FS


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait(what, timeout=5.0):
    """True as soon as what() is true."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.01)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(daylog.DayLog, "write", lambda *a, **k: None),
                  mock.patch.object(spyshare, "_directory_ip", lambda: "203.0.113.1"),     # no DNS
                  mock.patch.object(spyshare, "GUARD_S", 0.02)):
            p.start()
            self.addCleanup(p.stop)
        self.why = ""
        self.rx = FakeRx()
        self.cfg = {"spyshare": {"on": True, "port": free_port(), "control": True, "gain": True, "list": False, "max_clients": 3}}
        self.share = spyshare.SpyShare(self.rx, self.cfg, 5555, lambda: None, guard=lambda: self.why)
        self.addCleanup(self.share._stop)
        self.assertIsNotNone(self.share.sock, self.share.error)
        self.stop = threading.Event()
        self.feeder = threading.Thread(target=self.feed, daemon=True)
        self.feeder.start()
        self.addCleanup(self.feeder.join, 2)
        self.addCleanup(self.stop.set)

    def block(self):
        return np.full(2 * 24000, 127, np.uint8)

    def feed(self):
        raw = self.block()
        while not self.stop.wait(0.01):
            self.share.publish(raw, FS, self.rx.cfg["center_hz"])

    def client(self, center=CENTER, ticket=""):
        c = spyserver.SpyServerSdr(16384, f"127.0.0.1:{self.cfg['spyshare']['port']}", ticket=ticket)
        c.error = None
        self.addCleanup(c.close)
        c.set_sample_rate(FS)
        c.set_center_freq(center)

        def read():
            try:
                c.read_async(lambda b: None)
            except (RuntimeError, OSError) as e:          # OSError: the test is over and closed it
                c.error = str(e)
        threading.Thread(target=read, daemon=True).start()
        return c

    def tuned(self):
        return [c for c in self.rx.changes if "center_hz" in c or "tune_hz" in c or "gain" in c]


class OwnerGain(unittest.TestCase):
    def test_no_agcplus_on_the_vfo_of_a_member(self):
        """AGC+ of the listener does not see the A/D of the owner: it would only push the owner's gain up."""
        import sdr
        for owner_gain in (False, True):
            cfg = {"device": 0, "driver": "spyserver", "mode": "AM", "bandwidth": {}, "center_hz": CENTER, "tune_hz": CENTER,
                   "sample_rate": FS, "squelch": {}, "gain": "auto", "smart_agc": False}
            rx = sdr.Receiver(cfg, *[lambda *a: None] * 3)
            rx.gains, rx.owner_gain, dev = [0, 1, 2], owner_gain, mock.MagicMock()
            rx.pending = {"smart_agc": True}
            rx._apply_pending(dev)
            self.assertEqual((cfg["smart_agc"], cfg["gain"]), (False, "auto") if owner_gain else (True, 1))
            self.assertEqual(dev.set_gain.called, not owner_gain)


class Control(Base):
    def test_first_client_controls(self):
        c = self.client()
        self.assertTrue(c.can_control)
        c.set_center_freq(435e6)
        self.assertTrue(wait(lambda: self.rx.cfg["center_hz"] == 435e6))

    def test_dongle_follows_the_display_of_a_radimcom(self):
        """The dongle goes to the centre of the client's display; a channel inside the band is only shifted digitally; the
        display dragged away from a channel at the edge leaves the dongle where the channel is still inside the band."""
        c = self.client()
        half = FS / 2
        f = int(CENTER + 0.5 * half)
        c.set_center_freq(f)                                                    # the display moved: the dongle with it
        self.assertTrue(wait(lambda: self.rx.cfg["center_hz"] == f))
        ch = int(f - 0.7 * half)                                                # a channel at 0.7 of the half band: no move
        c.c.setting(spyserver.SET_IQ_FREQUENCY, ch)
        self.assertTrue(wait(lambda: self.share.clients[0].iq_hz == ch))
        self.assertEqual(self.rx.cfg["center_hz"], f)
        far = int(ch + 1.6 * half)                                              # the display dragged far from the channel
        c.c.setting(spyserver.SET_FFT_FREQUENCY, far)
        edge = int(ch + half * spyshare.FOLLOW_EDGE)
        self.assertTrue(wait(lambda: abs(self.rx.cfg["center_hz"] - edge) < 2))  # the channel stays inside the band

    def test_held_vfo_is_not_tuned(self):
        self.why = "FT-897"
        c = self.client()
        self.assertFalse(c.can_control)
        self.assertEqual(c.gains, [])
        # a client that does not respect it (the commands go out past the check of our client)
        c.c.setting(spyserver.SET_IQ_FREQUENCY, 435000000)
        c.c.setting(spyserver.SET_GAIN, 2)
        c.c.setting(spyserver.SET_IQ_FREQUENCY, int(CENTER + 100e3))      # inside the band: the VFO does not follow either
        self.assertTrue(wait(lambda: self.share.clients[0].iq_hz == CENTER + 100e3))
        self.assertEqual(self.tuned(), [])

    def test_hold_begins_between_two_checks(self):
        """The radio begins to follow the VFO and the client tunes at once: the guard is asked before the change."""
        with mock.patch.object(spyshare, "GUARD_S", 3600):
            c = self.client()
            self.assertTrue(wait(lambda: self.share.clients[0].iq_hz == CENTER))
            self.rx.changes.clear()
            self.why = "FT-897"
            c.c.setting(spyserver.SET_IQ_FREQUENCY, 435000000)
            self.assertTrue(wait(lambda: self.share.clients[0].iq_hz == 435e6))
            self.assertTrue(wait(lambda: not c.can_control))
            self.assertEqual(self.tuned(), [])

    def test_control_goes_and_comes_back(self):
        c = self.client()
        self.assertEqual(len(c.gains), 3)
        self.why = "ADS-B"
        self.assertTrue(wait(lambda: not c.can_control))
        self.assertEqual(self.share.info()["held"], "ADS-B")
        self.assertEqual(self.share.brief()["held"], "ADS-B")
        self.assertIsNone(c.error)               # still inside the band: the reception goes on
        self.why = ""
        self.assertTrue(wait(lambda: c.can_control))

    def test_guard_that_fails_holds(self):
        self.share.guard = lambda: 1 / 0
        self.assertFalse(self.client().can_control)

    def test_owner_tunes_away_from_a_client_without_control(self):
        """The samples are of another band then: the client reports it and connects again instead of showing a wrong frequency."""
        self.why = "FT-897"
        c = self.client()
        self.assertTrue(wait(lambda: self.share.clients and self.share.clients[0].streaming))
        self.rx.cfg["center_hz"] = 435e6
        self.assertTrue(wait(lambda: c.error))
        self.assertIn("435.000 MHz", c.error)

    def test_without_a_guard_as_before(self):
        self.share.guard = None                  # the Raspberry Pi (rpi/spyshare_pi.py)
        self.assertTrue(self.client().can_control)


class Wide(Base):
    """Max kHz on the server: another RADIMCOM shows the whole band (the FFT), its I/Q stays within the limit."""
    CARRIER = 600e3

    def setUp(self):
        super().setUp()
        self.cfg["spyshare"]["max_bw"] = 300000              # 2.4 MS/s / 2^3

    def block(self):
        n = 72000                                            # 600 kHz fits a whole number of times: no jump between the blocks
        x = 100 * np.exp(2j * np.pi * self.CARRIER / FS * np.arange(n))
        return np.rint(x.astype(np.complex64).view(np.float32) + 127.5).astype(np.uint8)

    def test_radimcom_gets_the_whole_band_as_fft(self):
        c = self.client()
        self.assertEqual([r for r, _, _ in c.rates], [2400000, 1200000, 600000])
        self.assertEqual(spyserver.iq_rates(c.c.info), [])   # nothing that wide comes as I/Q
        self.assertLessEqual(c.net_rate, 300000)
        self.assertTrue(wait(lambda: c.fft_last is not None))
        _new, line, span, fc = c.take_fft()
        self.assertEqual(span, 0.9 * FS)
        hz = fc + ((int(np.argmax(line)) + 0.5) / len(line) - 0.5) * span
        self.assertAlmostEqual(hz, CENTER + self.CARRIER, delta=2 * span / len(line))

    def test_full_iq_stays_within_the_limit(self):
        c = self.client()
        c.set_full_iq(True)
        self.assertEqual(c.net_rate, 300000)
        c.c.setting(spyserver.SET_IQ_DECIMATION, 0)          # a client that does not respect it
        self.assertTrue(wait(lambda: self.share.clients[0].decim == 3))
        time.sleep(0.1)
        self.assertEqual(self.share.clients[0].decim, 3)

    def test_other_program_sees_a_small_device(self):
        with mock.patch.object(spyserver, "CLIENT_NAME", b"SDR#"):
            i = spyserver.probe(f"127.0.0.1:{self.cfg['spyshare']['port']}")["info"]
        self.assertEqual((i["max_rate"], i["max_bw"], i["min_decim"]), (300000, 270000, 0))


class Rates(unittest.TestCase):
    def test_airspy_hf(self):
        """912 kS/s, I/Q from decimation 2 (228 kS/s): the display is 912 kHz wide, no rate comes whole as I/Q."""
        i = {"max_rate": 912000, "decim_stages": 8, "min_decim": 2}
        self.assertEqual(spyserver.rates(i), [(912000, 0, 1)])
        self.assertEqual(spyserver.iq_rates(i), [])
        self.assertEqual(spyserver.net_bands(i, 0)[0], (228000, 2))

    def test_no_limit(self):
        i = {"max_rate": 2400000, "decim_stages": 8, "min_decim": 0}
        self.assertEqual(spyserver.iq_rates(i), [2400000, 1200000, 600000])
        self.assertEqual(spyserver.net_bands(i, 1)[0], (1200000, 1))


class Members(Base):
    """Members of the community (community_vfo.py): the code in HELLO, the control, the limits."""

    def member(self, uid="Dano-1459"):
        t = self.share.ticket(uid, uid.split("-")[0])
        self.assertTrue(t["ok"], t)
        return self.client(ticket=t["ticket"])

    def uids(self):
        return [c["member"] for c in self.share.info()["clients"]]

    def only_members(self, **k):
        self.cfg["spyshare"].update(on=False, community=True, control=False, **k)

    def test_only_members(self):
        self.only_members()
        with self.assertRaises(RuntimeError):
            spyserver.SpyServerSdr(16384, f"127.0.0.1:{self.cfg['spyshare']['port']}")
        with self.assertRaises(RuntimeError):
            spyserver.SpyServerSdr(16384, f"127.0.0.1:{self.cfg['spyshare']['port']}", ticket="0" * 32)
        c = self.member()
        self.assertTrue(wait(lambda: c.can_control))             # whatever "control" says
        self.assertEqual(self.uids(), ["Dano-1459"])
        m = self.share.member_state()
        self.assertEqual((m["n"], m["max"], m["ctl"]), (1, 3, False))

    def test_a_stranger_gets_no_byte(self):
        self.only_members()
        with socket.create_connection(("127.0.0.1", self.cfg["spyshare"]["port"]), timeout=3) as s:
            s.sendall(b"\x03\x00\x00\x00\x08\x00\x00\x00" + b"\0" * 8)          # PING before HELLO
            self.assertEqual(s.recv(100), b"")

    def test_off(self):
        self.assertEqual(self.share.ticket("Dano-1459", "Dano"), {"ok": False, "why": "off"})
        self.assertIsNone(self.share.member_state())
        self.only_members()
        self.why = "FT-897"
        self.share.held_at = 0
        self.assertFalse(self.share.member_state()["ctl"])

    def test_never_in_the_directory(self):
        posts = []
        self.share._announce = lambda: posts.append(1)
        with mock.patch.object(spyshare, "net_status", lambda *a: {"dir": []}):
            self.only_members(list=True)
            self.share.wake.set()
            self.assertTrue(wait(lambda: not self.share.wake.is_set()))
            self.assertFalse(wait(lambda: posts, 0.2))
            self.cfg["spyshare"]["on"] = True                      # the check itself works: for everybody it is announced
            self.share.wake.set()
            self.assertTrue(wait(lambda: posts))

    def test_member_before_the_others(self):
        self.cfg["spyshare"]["community"] = True
        other = self.client()
        self.assertTrue(wait(lambda: other.can_control))
        c = self.member()
        self.assertTrue(wait(lambda: c.can_control and not other.can_control))

    def test_full_and_the_time_limit(self):
        self.only_members(max_clients=1)
        self.member()
        self.assertEqual(self.share.ticket("Eva-0001", "Eva")["why"], "full")
        self.share.clients[0].since -= 61 * 60                     # over the limit: makes room when somebody waits
        self.member("Eva-0001")
        self.assertTrue(wait(lambda: self.uids() == ["Eva-0001"]))
        self.assertEqual(self.share.ticket("Dano-1459", "Dano")["why"], "limit")

    def test_kick(self):
        self.only_members()
        self.member()
        self.assertEqual(self.share.kick(uid="Dano-1459"), 1)
        self.assertEqual(self.uids(), [])
        self.assertEqual(self.share.ticket("Dano-1459", "Dano")["why"], "kicked")

    def test_reconnect_takes_its_own_place(self):
        self.only_members(max_clients=1)
        self.member()
        self.member()
        self.assertTrue(wait(lambda: self.uids() == ["Dano-1459"]))

    def test_owner_tunes_away(self):
        self.only_members()
        c = self.member()
        self.assertTrue(wait(lambda: c.can_control))
        c._asked -= spyserver.MOVED_S + 1
        self.rx.cfg["center_hz"] = CENTER + 5e6
        self.assertTrue(wait(lambda: c.moved == CENTER + 5e6), c.moved)

    def test_foreign_is_not_shared(self):
        s = spyshare.SpyShare(self.rx, {"spyshare": {"on": True, "community": True, "port": free_port()}}, 5555, lambda: None, foreign="Eva · VFO A")
        self.addCleanup(s._stop)
        self.assertIsNone(s.sock)
        self.assertIsNone(s.member_state())
        with self.assertRaises(ValueError):
            s.set({"on": True})


class Strangers(Base):
    """What comes from the internet to an open port: port scanners, floods, clients that do not read."""

    def raw(self, data=b""):
        c = socket.create_connection(("127.0.0.1", self.cfg["spyshare"]["port"]), timeout=3)
        self.addCleanup(c.close)
        c.sendall(data)
        return c

    @staticmethod
    def hello(*settings):
        return (struct.pack("<III", spyserver.CMD_HELLO, 8, spyserver.PROTOCOL_VERSION) + b"SDR#"
                + b"".join(struct.pack("<4I", spyserver.CMD_SET_SETTING, 8, k, v) for k, v in settings))

    def test_silent_connection_gives_its_place_back(self):
        with mock.patch.object(spyshare, "OPEN_HELLO_S", 0.3):
            quiet = [self.raw() for _ in range(3)]                      # every place
            self.assertTrue(wait(lambda: len(self.share.clients) == 3))
            self.assertTrue(wait(lambda: not self.share.clients))
            self.assertEqual(quiet[0].recv(1), b"")
            c = self.client()                                          # a listener gets in and stays
            self.assertTrue(wait(lambda: self.share.clients and self.share.clients[0].hello))
            time.sleep(0.6)
            self.assertEqual(len(self.share.clients), 1, c.error)

    def test_the_directory_says_no_hello(self):
        with mock.patch.object(spyshare, "OPEN_HELLO_S", 0.3):
            c = self.raw(struct.pack("<II", spyserver.CMD_PING, 8) + b"12345678")
            self.assertEqual(c.recv(100)[20:], b"12345678")
            time.sleep(0.6)
            self.assertEqual(len(self.share.clients), 1)

    def test_client_that_does_not_read(self):
        with mock.patch.object(spyshare, "STALL_S", 0.5), mock.patch.object(spyshare, "SNDBUF", 8192):
            self.raw(self.hello((spyserver.SET_STREAMING_MODE, spyserver.STREAM_IQ), (spyserver.SET_STREAMING_ENABLED, 1)))
            self.assertTrue(wait(lambda: self.share.clients and self.share.clients[0].wants(spyserver.STREAM_IQ)))
            self.assertTrue(wait(lambda: not self.share.clients, 10))

    def test_flood_of_commands_is_read_slowly(self):
        with mock.patch.object(spyshare, "CMD_BURST", 50), mock.patch.object(self.share, "log_line") as log:
            c = self.raw(struct.pack("<II", 99, 0) * 5000)             # unknown commands without HELLO: each one was a log line
            time.sleep(0.5)
            self.assertLessEqual(log.call_count, spyshare.NOISE_PER_MIN)
            self.assertLess(self.share.noise_n, 50 + 1.5 * spyshare.CMD_RATE)
            c.close()

    def test_left_out_lines_are_counted(self):
        with mock.patch.object(self.share, "log_line") as log, mock.patch.object(spyshare.time, "monotonic", lambda: 6000.0):
            for _ in range(spyshare.NOISE_PER_MIN + 7):
                self.share.noise("x")
        with mock.patch.object(self.share, "log_line", log), mock.patch.object(spyshare.time, "monotonic", lambda: 6061.0):
            self.share.noise("next minute")
        self.assertEqual([a.args[0] for a in log.call_args_list[-2:]], ["7 more lines about strangers left out", "next minute"])

    def test_accept_goes_on_after_an_error(self):
        sock = self.share.sock
        real, bad = sock.accept, [ConnectionResetError(10054, "reset before accept")]
        fake = mock.Mock(wraps=sock)
        fake.accept = lambda: (_ for _ in ()).throw(bad.pop()) if bad else real()
        self.share.sock = fake
        threading.Thread(target=self.share._accept, args=(fake,), daemon=True).start()
        self.raw().close()                                             # wakes the first accept thread, it ends (another socket)
        time.sleep(0.3)
        self.raw(self.hello())
        self.assertTrue(wait(lambda: any(c.hello for c in self.share.clients)))


if __name__ == "__main__":
    unittest.main()
