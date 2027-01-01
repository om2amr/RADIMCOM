"""rigfollow.py against the emulated FT-897 of test_rig897: the radio follows the VFO's frequency and mode, USB
becomes DIG (on / auto with a digital decoder / off), out-of-range frequencies are not sent, only the VFO named in
data\\rig.json holds the port, the CAT rate is found when it is 0, errors let the port go and retry, PTT is never keyed.

Run: python -m unittest tests.test_rigfollow
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from flask import Flask  # noqa: E402

import rig897  # noqa: E402
import rigfollow # noqa: E402
from test_rig897 import Clock, FakeRadio, FakeSerial, allowed  # noqa: E402


class Vfo:
    def __init__(self, hz=14_074_000.0, mode="USB", digital=False):
        self.hz, self.mode, self.digital = hz, mode, digital

    def __call__(self):
        return self.hz, self.mode, self.digital


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "rig.json")
        self.radio = FakeRadio(hz=7_000_000, mode=0x00, baud=38400)
        self.ports = []
        self.clock = Clock()
        self.vfo = Vfo()

    def tearDown(self):
        self.dir.cleanup()

    def opener(self, dev, baud):
        self.ports.append(FakeSerial(self.radio, baud))
        return self.ports[-1]

    def follower(self, name="A", **cfg):
        c = dict(rigfollow.DEFAULTS, vfo="A", port="COM5", baud=38400)
        c.update(cfg)
        rigfollow.save(self.path, c)
        self.changes = []
        f = rigfollow.RigFollow(self.path, name, self.vfo, opener=self.opener, clock=self.clock, allowed=allowed,
                                on_change=self.changes.append)
        f.reload(force=True)
        return f

    def run_steps(self, f, n=1, dt=0.1):
        for _ in range(n):
            f.step()
            self.clock.t += dt


class TestFollow(Base):
    def test_follows_frequency_and_mode(self):
        f = self.follower()
        self.run_steps(f)
        self.assertEqual(f.status, "connected")
        self.assertEqual(self.radio.hz, 14_074_000)
        self.assertEqual(self.radio.mode, rig897.MODES["USB"])
        self.vfo.hz, self.vfo.mode = 7_074_123.0, "LSB"
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 7_074_120)          # 10 Hz steps
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])

    def test_radio_changes_mode_itself(self):
        """Band memory: on 144 MHz the radio went to FM by itself; the next read (POLL_S) sends DIG again."""
        self.vfo.hz, self.vfo.mode = 144_290_000.0, "USB"
        f = self.follower(dig="on")
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        self.radio.mode = rig897.MODES["FM"]                  # what the radio did on its own
        self.run_steps(f, 15)                                 # > POLL_S
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        self.radio.mode = 0x88                               # FMN read back for a sent FM: not fought
        self.vfo.mode = "FM"
        self.run_steps(f, 2)
        self.radio.mode = 0x88
        self.run_steps(f, 15)
        self.assertEqual(self.radio.mode, 0x88)

    def test_band_change_sends_mode(self):
        self.vfo.hz = 28_325_000.0
        f = self.follower(dig="on")
        self.run_steps(f)
        n = len([fr for fr in self.radio.frames if fr[4] == rig897.CMD_SET_MODE])
        self.vfo.hz = 144_290_000.0
        self.run_steps(f)
        self.assertEqual(len([fr for fr in self.radio.frames if fr[4] == rig897.CMD_SET_MODE]), n + 1)

    def test_repeater_shift(self):
        """FM on a repeater output: keyed on the input (2 m -600 kHz, 70 cm -7.6 MHz), back on the output after."""
        self.assertEqual(rigfollow.repeater_tx(438_725_000, "FM", rigfollow.DEFAULTS), (431_125_000, "70"))
        self.assertEqual(rigfollow.repeater_tx(145_787_500, "FM", rigfollow.DEFAULTS), (145_187_500, "2m"))
        self.assertIsNone(rigfollow.repeater_tx(439_500_000, "FM", rigfollow.DEFAULTS))
        for out_hz, in_hz in ((145_650_000.0, 145_050_000),):        # (the test's TX bands: 20 m and 2 m)
            self.vfo.hz, self.vfo.mode = out_hz, "FM"
            self.radio.ptt = False
            f = self.follower(ptt="cat")
            self.run_steps(f)
            self.assertEqual(self.radio.hz, int(out_hz))
            f.ptt(True)
            self.assertTrue(self.radio.ptt)
            self.assertEqual(self.radio.hz, in_hz)
            self.assertEqual(f.rpt_tx, in_hz)
            f.ptt(True)                                       # keepalive: not tuned again
            f.ptt(False)
            self.run_steps(f)
            self.assertEqual(self.radio.hz, int(out_hz))
            f.close()

    def test_back_to_output_when_refused(self):
        """Right after PTT OFF the radio refused the retune (F0): the next read finds it on the input, it goes again."""
        self.vfo.hz, self.vfo.mode = 145_650_000.0, "FM"
        f = self.follower(ptt="cat")
        self.run_steps(f)
        f.ptt(True)
        f.ptt(False)
        self.run_steps(f)
        self.radio.hz = 145_050_000                       # what a refused retune leaves
        self.run_steps(f, 6)                              # the read 0.3 s after release, then follow()
        self.assertEqual(self.radio.hz, 145_650_000)
        self.run_steps(f, 12)                             # the next read confirms it
        self.assertIsNone(f.back_hz)
        n = len([fr for fr in self.radio.frames if fr[4] == rig897.CMD_SET_FREQ])
        self.run_steps(f, 30)                             # back on the output: nothing more sent
        self.assertEqual(len([fr for fr in self.radio.frames if fr[4] == rig897.CMD_SET_FREQ]), n)
        f.close()

    def test_satellite_uplink(self):
        """The Doppler correction tracks an FM satellite (downlink 436.795 on VFO A, uplink 145.850 + Doppler): PTT tunes
        the radio to the uplink in FM (another band: the mode goes too), after TX it is back on the downlink."""
        self.vfo.hz, self.vfo.mode = 436_795_000.0, "FM"
        up = [(145_853_210, False)]
        f = self.follower(ptt="cat")
        f.get_uplink = lambda: up[0]
        self.run_steps(f)
        self.assertEqual(f.why_no_tx(), "")                   # 70 cm is not a TX band of the test, the uplink is
        f.ptt(True)
        self.assertTrue(self.radio.ptt)
        self.assertEqual(self.radio.hz, 145_853_210)
        self.assertEqual(self.radio.mode, rig897.MODES["FM"])
        kinds = [fr[4] for fr in self.radio.frames]
        self.assertLess(len(kinds) - 1 - kinds[::-1].index(rig897.CMD_SET_MODE), kinds.index(rig897.CMD_PTT_ON))
        f.ptt(False)
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 436_795_000)
        self.assertEqual(self.radio.mode, rig897.MODES["FM"])
        up[0] = (440_000_000, False)                          # an uplink outside the TX bands: refused, radio untouched
        self.assertIn("satellite uplink", f.why_no_tx())
        with self.assertRaises(ValueError):
            f.ptt(True)
        self.assertEqual(self.radio.hz, 436_795_000)
        f.close()

    def test_inverting_transponder(self):
        """Inverting linear transponder: downlink USB, the uplink goes out in LSB, USB again after TX."""
        self.radio.mode = rig897.MODES["USB"]
        self.vfo.hz, self.vfo.mode = 435_850_000.0, "USB"
        f = self.follower(ptt="cat")
        f.get_uplink = lambda: (145_900_000, True)
        self.run_steps(f)
        f.ptt(True)
        self.assertEqual((self.radio.hz, self.radio.mode), (145_900_000, rig897.MODES["LSB"]))
        f.ptt(False)
        self.run_steps(f)
        self.assertEqual((self.radio.hz, self.radio.mode), (435_850_000, rig897.MODES["USB"]))
        f.close()

    def refuse_tuning(self, times):
        """The radio answers the next `times` SET FREQ with F0 and stays where it is."""
        orig, left = self.radio.handle, [times]

        def handle(fr, baud):
            if fr[4] == rig897.CMD_SET_FREQ and left[0] > 0:
                left[0] -= 1
                self.radio.frames.append(bytes(fr))
                return b"\xF0"
            return orig(fr, baud)
        self.radio.handle = handle

    def test_uplink_refused_by_the_radio(self):
        """The radio does not take the uplink: never keyed on the downlink; when it takes it at the second try, keyed."""
        for hz, mode, up in ((145_650_000.0, "FM", 144_500_000), (435_850_000.0, "USB", 145_900_000)):
            for times, keyed in ((99, False), (1, True)):
                with self.subTest(hz=hz, times=times):
                    self.radio = FakeRadio(hz=7_000_000, mode=0x00, baud=38400)
                    self.vfo.hz, self.vfo.mode = hz, mode
                    f = self.follower(ptt="cat")
                    f.get_uplink = lambda: (up, False)
                    self.run_steps(f)
                    self.refuse_tuning(times)
                    if keyed:
                        f.ptt(True)
                        self.assertEqual(self.radio.hz, up)
                    else:
                        with self.assertRaisesRegex(ValueError, "did not go to"):
                            f.ptt(True)
                        self.assertNotIn(rig897.CMD_PTT_ON, [fr[4] for fr in self.radio.frames])
                    self.assertEqual(self.radio.ptt, keyed)
                    f.ptt(False)
                    del self.radio.handle                     # it takes CAT tuning again
                    self.run_steps(f, 15)
                    self.assertEqual(self.radio.hz, int(hz))
                    f.close()

    def test_satellite_segment(self):
        """On a satellite segment PTT goes only to the uplink of the satellite tracked, never on the VFO's frequency."""
        for hz, refused in ((145_799_000.0, False), (145_825_000.0, True), (435_000_000.0, True), (436_795_000.0, True)):
            self.vfo.hz, self.vfo.mode = hz, "FM"
            f = self.follower(ptt="cat", rpt_2m=False)
            self.run_steps(f)
            self.assertEqual("satellite segment" in f.why_no_tx(), refused, hz)
            if refused:
                with self.assertRaises(ValueError):
                    f.ptt(True)
                self.assertFalse(self.radio.ptt)
                f.get_uplink = lambda: (145_825_000, False)
                f.ptt(True)
                self.assertEqual((self.radio.hz, self.radio.ptt), (145_825_000, True))
                f.ptt(True)                                   # keepalive
                f.ptt(False)
            f.close()

    def test_sat_block(self):
        """The Doppler correction's own reason (no uplink, outside the transponder) refuses PTT; an error of it too."""
        self.vfo.hz, self.vfo.mode = 145_500_000.0, "FM"
        f = self.follower(ptt="cat")
        self.run_steps(f)
        f.sat_block = lambda: "outside the transponder"
        self.assertEqual(f.why_no_tx(), "outside the transponder")
        with self.assertRaises(ValueError):
            f.ptt(True)
        f.sat_block = lambda: 1 / 0
        self.assertIn("not known", f.why_no_tx())
        self.assertFalse(self.radio.ptt)
        f.sat_block = lambda: ""
        f.ptt(True)
        self.assertTrue(self.radio.ptt)
        f.close()

    def test_digital_on_inverting(self):
        """FT8 or CW TX from a VFO in USB: an inverting transponder needs LSB, where the radio ignores the DATA audio:
        refused. CW TX from CW and the voice of MIC TX (turned over by mictx.py) go out in DIG."""
        for mode, digital, cw, voice, inverting, ok in (
                ("USB", True, False, False, True, False), ("USB", True, False, False, False, True),
                ("USB", False, True, False, True, False), ("CW", False, True, False, True, True),
                ("USB", False, False, True, True, True)):
            with self.subTest(mode=mode, digital=digital, cw=cw, voice=voice, inverting=inverting):
                self.vfo.hz, self.vfo.mode, self.vfo.digital = 435_850_000.0, mode, digital
                f = self.follower(ptt="cat")
                f.cw_tx, f.voice = cw, voice
                f.get_uplink = lambda: (145_900_000, inverting)
                self.run_steps(f, 2)
                if ok:
                    f.ptt(True)
                    self.assertEqual((self.radio.ptt, self.radio.mode), (True, rig897.MODES["DIG"]))
                    f.ptt(False)
                else:
                    with self.assertRaisesRegex(ValueError, "inverting"):
                        f.ptt(True)
                    self.assertFalse(self.radio.ptt)
                f.close()

    def test_no_repeater_shift(self):
        for hz, mode, cfg in ((145_500_000.0, "FM", {}), (145_650_000.0, "USB", {}), (145_650_000.0, "FM", {"rpt_2m": False})):
            self.vfo.hz, self.vfo.mode = hz, mode
            f = self.follower(ptt="cat", **cfg)
            self.run_steps(f)
            f.ptt(True)
            self.assertEqual(self.radio.hz, int(hz))
            f.ptt(False)
            f.close()

    def test_ppm_calibration(self):
        """The radio 3.5 ppm low: it is told f / (1 - 3.5e-6), ~100 Hz higher at 28.325 MHz (10 Hz steps)."""
        self.vfo.hz = 28_325_000.0
        f = self.follower(ppm=-3.5)
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 28_325_100)
        with self.assertRaises(ValueError):
            rigfollow.clean({"vfo": "A", "port": "COM5", "ppm": 80}, ["A"])

    def test_sends_only_changes(self):
        f = self.follower()
        self.run_steps(f, 5)
        writes = [fr for fr in self.radio.frames if fr[4] in (rig897.CMD_SET_FREQ, rig897.CMD_SET_MODE)]
        self.assertEqual(len(writes), 2)

    def test_dig(self):
        f = self.follower(dig="on")
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        f = self.follower(dig="auto")
        self.run_steps(f, 2)
        self.assertEqual(self.radio.mode, rig897.MODES["USB"])
        self.vfo.digital = True
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["DIG"])
        self.vfo.mode = "LSB"                                  # DIG only replaces USB
        self.run_steps(f)
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])

    def test_wfm_leaves_mode_and_range(self):
        f = self.follower()
        self.run_steps(f)
        self.vfo.hz, self.vfo.mode = 98_000_000.0, "WFM"
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 98_000_000)
        self.assertEqual(self.radio.mode, rig897.MODES["USB"])
        self.vfo.hz = 1_090_000_000.0
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 98_000_000)
        self.assertIn("outside", f.skipped)

    def test_only_the_named_vfo_holds_the_port(self):
        f = self.follower(name="B")
        self.run_steps(f, 3)
        self.assertEqual(self.ports, [])
        self.assertEqual(f.status, "elsewhere")
        a = self.follower(name="A")
        self.run_steps(a)
        self.assertEqual(len(self.ports), 1)
        rigfollow.save(self.path, dict(rigfollow.DEFAULTS, vfo="B", port="COM5", baud=38400))
        a.reload(force=True)
        self.assertFalse(self.ports[0].is_open)                # A lets the port go when the setting moves to B

    def test_off(self):
        f = self.follower(vfo="")
        self.run_steps(f, 3)
        self.assertEqual(self.ports, [])
        self.assertEqual(f.status, "off")

    def test_finds_the_rate(self):
        f = self.follower(baud=0)
        self.run_steps(f)
        self.assertEqual(f.baud, 38400)
        self.assertEqual(self.radio.hz, 14_074_000)

    def test_error_retries(self):
        self.radio.baud = 9600                                # radio set to another rate: no reply
        f = self.follower()
        self.run_steps(f)
        self.assertEqual(f.status, "error")
        n = len(self.ports)
        self.run_steps(f, 5)                                   # waits RETRY_S before the next try
        self.assertEqual(len(self.ports), n)
        self.radio.baud = 38400
        self.clock.t += rigfollow.RETRY_S
        self.run_steps(f)
        self.assertEqual(f.status, "connected")
        self.assertEqual(self.radio.hz, 14_074_000)

    def test_reads_the_radio_and_never_keys(self):
        f = self.follower()
        self.run_steps(f, 15)
        self.assertEqual(f.radio["s_meter"], 9)
        self.assertTrue(all(not p.rts and not p.dtr for p in self.ports))
        self.assertFalse(any(fr[4] in (rig897.CMD_PTT_ON,) for fr in self.radio.frames))


class TestPtt(Base):
    """PTT of the page (/api/tx -> RigFollow.ptt): off by default, only in the TX bands, only on the holder VFO,
    split off before keying, keepalive, no re-keying after the watchdog, no CAT tuning while transmitting."""

    def keyed(self, **cfg):
        f = self.follower(ptt="cat", **cfg)
        self.run_steps(f)
        return f

    def test_off_by_default(self):
        f = self.follower()
        self.run_steps(f)
        with self.assertRaisesRegex(ValueError, "OFF"):
            f.ptt(True)
        self.assertFalse(self.radio.ptt)
        self.assertFalse(any(fr[4] == rig897.CMD_PTT_ON for fr in self.radio.frames))

    def test_key_and_release(self):
        f = self.keyed()
        self.assertEqual(f.why_no_tx(), "")
        self.assertEqual(f.ptt(True), "20 m")
        self.assertTrue(self.radio.ptt)
        self.assertTrue(f.transmitting())
        kinds = [fr[4] for fr in self.radio.frames]
        self.assertLess(kinds.index(rig897.CMD_SPLIT_OFF), kinds.index(rig897.CMD_PTT_ON))   # split off first
        self.assertEqual(self.changes[-1], True)
        f.ptt(True)                                            # keepalive: no second PTT command
        self.assertEqual([fr[4] for fr in self.radio.frames].count(rig897.CMD_PTT_ON), 1)
        f.ptt(False)
        self.assertFalse(self.radio.ptt)
        self.assertFalse(f.transmitting())
        self.assertEqual(self.changes[-1], False)

    def test_radio_refuses_the_mode(self):
        """FT-897 on 80 m, 2027-01-01: it stays in FM whatever is sent. No PTT until DIG is read back."""
        plain, self.radio.mode = self.radio.handle, rig897.MODES["FM"]
        stuck = [True]
        self.radio.handle = lambda f, baud: (b"\xf0" if stuck[0] and f[4] == rig897.CMD_SET_MODE else plain(f, baud))
        self.vfo.digital = True
        f = self.keyed()
        self.assertIn("being switched to DIG", f.why_no_tx())
        self.run_steps(f, 30)
        self.assertIn("is in FM, not DIG", f.why_no_tx())
        with self.assertRaisesRegex(ValueError, "is in FM, not DIG"):
            f.ptt(True)
        self.assertFalse(self.radio.ptt)
        stuck[0] = False                                       # it takes the mode again
        self.run_steps(f, 15)
        self.assertEqual(f.ptt(True), "20 m")

    def test_mode_change_is_read_back_soon(self):
        f = self.keyed()
        self.run_steps(f, 12)
        self.vfo.mode = "LSB"
        self.run_steps(f, 1)
        self.assertIn("being switched to LSB", f.why_no_tx())
        self.run_steps(f, 3)                                   # 0.3 s, not the whole second of POLL_S
        self.assertEqual(f.why_no_tx(), "")

    def test_outside_the_bands(self):
        self.vfo.hz = 10_120_000.0
        f = self.keyed()
        self.assertIn("outside", f.why_no_tx())
        with self.assertRaises(ValueError):
            f.ptt(True)
        self.assertFalse(self.radio.ptt)

    def test_only_the_holder(self):
        f = self.follower(name="B", ptt="cat")
        self.run_steps(f)
        self.assertFalse(f.ptt_here())
        with self.assertRaisesRegex(ValueError, "VFO A"):
            f.ptt(True)

    def test_not_again_after_the_watchdog(self):
        f = self.keyed()
        f.ptt(True)
        self.clock.t += rig897.HOLD_S + 0.1                    # the page stopped sending
        f.rig.check()
        self.assertFalse(self.radio.ptt)
        self.run_steps(f)
        self.assertEqual(self.changes[-1], False)              # the page learns it
        with self.assertRaisesRegex(ValueError, "release PTT"):
            f.ptt(True)
        self.assertFalse(self.radio.ptt)
        f.ptt(False)
        f.ptt(True)                                            # a new press works again
        self.assertTrue(self.radio.ptt)

    def test_no_tuning_while_transmitting(self):
        f = self.keyed()
        f.ptt(True)
        self.vfo.hz, self.vfo.mode = 14_080_000.0, "LSB"
        self.run_steps(f, 11)                                  # past POLL_S, still within HOLD_S of the keepalive
        self.assertEqual(self.radio.hz, 14_074_000)
        self.assertEqual(self.radio.mode, rig897.MODES["USB"])
        self.assertEqual(f.radio["po"], 0x0A)                  # F7 read instead of the S-meter while keyed
        f.ptt(False)
        self.run_steps(f)
        self.assertEqual(self.radio.hz, 14_080_000)            # sent after TX
        self.assertEqual(self.radio.mode, rig897.MODES["LSB"])

    def test_rts(self):
        f = self.follower(ptt="rts")
        self.run_steps(f)
        f.ptt(True)
        self.assertTrue(self.ports[-1].rts)
        self.assertFalse(any(fr[4] == rig897.CMD_PTT_ON for fr in self.radio.frames))
        f.ptt(False)
        self.assertFalse(self.ports[-1].rts)

    def test_cat_log(self):
        f = self.keyed()
        f.ptt(True)
        f.ptt(False)
        entries, _ = f.cat.since(0)
        cmds = [e["cmd"] for e in entries if e["kind"] == "cmd"]
        notes = [e["text"] for e in entries if e["kind"] == "note"]
        self.assertIn("SET FREQUENCY", cmds)
        self.assertIn("PTT ON", cmds)
        self.assertIn("PTT OFF", cmds)
        self.assertTrue(any("opened at 38400" in n for n in notes))
        self.assertTrue(any(n.startswith("TRANSMITTING") for n in notes))
        self.assertTrue(any(n.startswith("TX OFF") for n in notes))

    def test_settings_change_releases(self):
        f = self.keyed()
        f.ptt(True)
        rigfollow.save(self.path, dict(rigfollow.DEFAULTS, vfo="A", port="COM5", baud=38400, ptt="off"))
        f.reload(force=True)
        self.assertFalse(self.radio.ptt)


class TestHighSwr(Base):
    """HIGH SWR while keyed: PTT off within one SWR_POLL_S, TX blocked until swr_ok(); not during TUNE."""

    def keyed(self):
        f = self.follower(ptt="cat")
        self.run_steps(f)
        f.ptt(True)
        self.assertTrue(self.radio.ptt)
        return f

    def held(self, f, s):
        """The page holds PTT for s seconds (keepalive every 0.3 s, as the page)."""
        for _ in range(int(round(s / 0.3))):
            if f.transmitting():
                f.ptt(True)
            self.run_steps(f, 3, dt=0.1)

    def test_ptt_off_and_blocked(self):
        f = self.keyed()
        self.run_steps(f, 3)
        self.assertTrue(self.radio.ptt)                      # SWR fine: stays keyed
        f.ptt(True)
        self.radio.meter = 0x40 | 0x05                       # HIGH SWR flag
        self.held(f, rigfollow.SWR_GRACE_S - 0.6)
        self.assertTrue(self.radio.ptt)                      # the tuner's time: still keyed
        self.held(f, 0.9)
        self.assertFalse(self.radio.ptt)
        self.assertFalse(f.transmitting())
        self.assertEqual(f.rig.tx_reason, "HIGH SWR")
        self.assertIn("HIGH SWR", f.swr_fault["msg"])
        self.assertIn("HIGH SWR", f.why_no_tx())
        self.assertEqual(f.info()["swr_fault"], f.swr_fault)
        f.ptt(False)
        with self.assertRaisesRegex(ValueError, "HIGH SWR"):
            f.ptt(True)                                      # blocked, not keyed again
        self.assertFalse(self.radio.ptt)
        f.swr_ok()
        self.assertEqual(f.why_no_tx(), "")
        self.radio.meter = 0x05
        f.ptt(True)
        self.assertTrue(self.radio.ptt)

    def test_tuner_tunes_within_grace(self):
        """An automatic tuner tunes on the high SWR: the flag gone within SWR_GRACE_S = TX goes on; a new high SWR has
        its own SWR_GRACE_S again, and so has the next transmission."""
        f = self.keyed()
        self.radio.meter = 0x40 | 0x05
        self.held(f, 2.1)
        self.radio.meter = 0x05                              # tuned
        self.held(f, 0.9)
        self.assertTrue(self.radio.ptt)
        self.assertIsNone(f.swr_fault)
        self.radio.meter = 0x40 | 0x05                       # high again: the full SWR_GRACE_S from now
        self.held(f, 2.1)
        self.assertTrue(self.radio.ptt)
        f.ptt(False)
        self.run_steps(f, 2)
        f.ptt(True)                                          # a new transmission, still high
        self.held(f, 2.1)
        self.assertTrue(self.radio.ptt)
        self.held(f, 1.5)
        self.assertFalse(self.radio.ptt)
        self.assertIn("HIGH SWR", f.swr_fault["msg"])

    def bd_count(self):
        return sum(fr[4] == rig897.CMD_READ_METERS for fr in self.radio.frames)

    def set_meter(self, f, m):
        rigfollow.save(self.path, dict(f.cfg, meter=m))
        f.reload(force=True)

    def test_alc(self):
        f = self.keyed()
        self.held(f, 1.5)
        self.assertEqual(self.bd_count(), 0)                 # TX meter = PWR: the ALC is not asked for
        f.ptt(False)
        self.set_meter(f, "alc")
        f.ptt(True)
        self.run_steps(f, 5, dt=0.1)
        self.assertEqual(self.bd_count(), 0)                 # not in the first ALC_FROM_S
        self.held(f, 1.5)
        self.assertEqual(f.radio["alc"], 6)                  # also after the once a second read of everything
        self.set_meter(f, "pwr")
        self.assertTrue(self.radio.ptt)                      # changing the meter does not end the transmission
        self.set_meter(f, "alc")
        f.ptt(False)
        self.run_steps(f, 2, dt=0.1)
        self.assertNotIn("alc", f.radio)
        n = self.bd_count()
        self.run_steps(f, 20, dt=0.1)
        self.assertEqual(self.bd_count(), n)                 # never in receive

    def test_no_alc_in_fm(self):
        f = self.keyed()
        self.set_meter(f, "alc")
        for mode, shown in (("DIG", True), ("FM", False), ("FMN", False), ("PKT", False), ("PKTN", False), ("USB", True)):
            f.radio["mode"] = mode
            self.assertEqual(f.shows_alc(), shown, mode)
        code = self.radio.mode
        self.radio.mode = rig897.MODES["PKT"]
        self.held(f, 1.5)
        n = self.bd_count()
        self.held(f, 1.5)
        self.assertTrue(self.radio.ptt)
        self.assertEqual(self.bd_count(), n)                 # not even asked for
        self.assertIsNone(f.radio["alc"])
        self.radio.mode = code
        self.held(f, 3)
        self.assertEqual(f.radio["alc"], 6)

    def test_radio_without_alc(self):
        self.radio.alc = None
        f = self.keyed()
        self.set_meter(f, "alc")
        self.held(f, 3)
        self.assertTrue(self.radio.ptt)                      # no reply does not end the transmission
        self.assertIsNone(f.radio["alc"])
        self.assertEqual(self.bd_count(), rig897.ALC_TRIES)

    def test_single_garbled_flag_ignored(self):
        """Keyed CW: HIGH SWR in one read only, or in a byte with split on / not keyed (seen 2026-12-11) is no fault."""
        f = self.keyed()
        reads = iter([0x40 | 0x0A, 0x0A, 0x0A])               # the flag once, then gone
        orig = f.rig.tx_status
        f.rig.tx_status = lambda: rig897.parse_tx_status(next(reads, 0x0A))
        f._swr_check()
        self.assertTrue(self.radio.ptt)
        self.assertIsNone(f.swr_fault)
        f.rig.tx_status = lambda: rig897.parse_tx_status(0x40 | 0x20 | 0x0A)   # with "split on": garbled
        f._swr_check()
        self.assertTrue(self.radio.ptt)
        self.assertIsNone(f.swr_fault)
        f.rig.tx_status = orig

    def test_not_during_tune(self):
        f = self.keyed()
        f.tune_hold = True
        self.radio.meter = 0x40 | 0x05
        self.run_steps(f, 3)
        self.assertTrue(self.radio.ptt)
        self.assertIsNone(f.swr_fault)


class TestTxWide(Base):
    def test_off_by_default(self):
        f = self.follower(ptt="cat")
        self.assertEqual(f.allowed(14_074_000), "20 m")
        for hz in (27_700_000, 150_000_000, 460_000_000):
            self.assertIsNone(f.allowed(hz))
        self.vfo.hz = 27_700_000.0
        self.run_steps(f)
        with self.assertRaises(ValueError):
            f.ptt(True)
        self.assertFalse(self.radio.ptt)

    def test_ranges_and_edges(self):
        f = self.follower(ptt="cat", tx_wide=True)
        self.assertEqual(f.allowed(14_074_000), "20 m")
        for hz in (1_805_000, 55_995_000, 137_005_000, 163_995_000, 420_005_000, 469_995_000):
            self.assertEqual(f.allowed(hz), "wide TX")
        for hz in (1_800_000, 56_000_000, 100_000_000, 121_500_000, 137_000_000, 164_000_000, 419_000_000, 470_000_000):
            self.assertIsNone(f.allowed(hz))

    def test_keys_the_radio(self):
        self.vfo.hz = 27_700_000.0
        f = self.follower(ptt="cat", tx_wide=True)
        self.run_steps(f)
        f.ptt(True)
        self.assertTrue(self.radio.ptt)
        f.ptt(False)
        self.assertFalse(self.radio.ptt)

    def test_page_neither_sets_nor_drops_it(self):
        for before in (False, True):
            f = self.follower(tx_wide=before)
            app = Flask(__name__)
            rigfollow.register(app, f, [], lambda r: True)
            r = app.test_client().post("/api/rig", json={"vfo": "A", "port": "COM5", "baud": 38400, "tx_wide": not before})
            self.assertEqual(r.status_code, 200)
            self.assertIs(rigfollow.load(self.path)["tx_wide"], before)
            self.assertIs(f.cfg["tx_wide"], before)


class TestClean(unittest.TestCase):
    def test_clean(self):
        c = rigfollow.clean({"vfo": "A", "port": "COM5", "baud": 38400, "dig": "on"}, ["A", "B"])
        self.assertEqual(c, {"vfo": "A", "port": "COM5", "baud": 38400, "dig": "on", "ptt": "off", "ppm": 0.0,
                             "rpt_2m": True, "rpt_2m_khz": -600, "rpt_70": True, "rpt_70_khz": -7600, "tx_wide": False,
                             "meter": "pwr", "alc_max": 3, "tune_drive": True})
        self.assertIs(rigfollow.clean({"tune_drive": False}, ["A"])["tune_drive"], False)
        self.assertEqual(rigfollow.clean({"vfo": "A", "port": "COM5", "meter": "alc"}, ["A"])["meter"], "alc")
        with self.assertRaises(ValueError):
            rigfollow.clean({"meter": "swr"}, ["A"])
        self.assertEqual(rigfollow.clean({"alc_max": 0}, ["A"])["alc_max"], 0)
        for bad in (-1, 16):
            with self.assertRaises(ValueError):
                rigfollow.clean({"alc_max": bad}, ["A"])
        self.assertEqual(rigfollow.clean({"vfo": "A", "port": "COM5", "ptt": "cat"}, ["A"])["ptt"], "cat")
        for bad in ({"vfo": "C", "port": "COM5"}, {"vfo": "A"}, {"vfo": "A", "port": "COM5", "baud": 1200},
                    {"vfo": "A", "port": "COM5", "dig": "x"}, {"vfo": "A", "port": "COM5", "ptt": "vox"}):
            with self.assertRaises(ValueError):
                rigfollow.clean(bad, ["A", "B"])
        self.assertEqual(rigfollow.clean({}, ["A"])["vfo"], "")


if __name__ == "__main__":
    unittest.main()
