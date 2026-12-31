"""rig897.py against an emulated FT-897 on a fake serial port: BCD frequencies, the CAT frames, RTS/DTR kept low
while the port opens, PTT refused outside the bands, the keepalive and time-limit watchdog, PTT dropped on close and
when the Doppler retunes out of a band, and the read-only CAT probe.

Run: python -m unittest tests.test_rig897
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rig897  # noqa: E402


class FakeRadio:
    """Answers like an FT-897: read freq/mode, set freq/mode, PTT by CAT, RX/TX status."""

    def __init__(self, hz=14_074_000, mode=0x01, baud=4800):
        self.hz, self.mode, self.baud = hz, mode, baud
        self.ptt = False
        self.meter = 0x0A                 # the F7 reply while keyed: PO 10
        self.alc = 6                      # the BD reply while keyed; None = a radio without BD
        self.frames = []

    def handle(self, f, baud):
        self.frames.append(bytes(f))
        if baud != self.baud:
            return b""                       # wrong rate: garbage in, no answer
        cmd = f[4]
        if cmd == rig897.CMD_READ_FREQ_MODE:
            return rig897.freq_to_bcd(self.hz) + bytes([self.mode])
        if cmd == rig897.CMD_SET_FREQ:
            self.hz = rig897.bcd_to_freq(f[:4])
        elif cmd == rig897.CMD_SET_MODE:
            self.mode = f[0]
        elif cmd == rig897.CMD_PTT_ON:
            self.ptt = True
        elif cmd == rig897.CMD_PTT_OFF:
            self.ptt = False
        elif cmd == rig897.CMD_READ_RX:
            return bytes([0x09])             # squelch open, S9
        elif cmd == rig897.CMD_READ_TX:
            return bytes([self.meter if self.ptt else 0x80])
        elif cmd == rig897.CMD_READ_METERS:
            if self.alc is None:
                return b""
            return bytes([(self.meter & 0x0F) << 4 | self.alc, 0x07]) if self.ptt else b"\xff"
        return b"\x00"                       # the radio acknowledges a command without data with one byte


class FakeSerial:
    def __init__(self, radio, baud):
        self.radio, self.baudrate = radio, baud
        self._rts = self._dtr = False
        self.rts_log = []
        self.is_open = True
        self.rx = b""

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, v):
        self._rts = v
        self.rts_log.append(v)

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, v):
        self._dtr = v

    def reset_input_buffer(self):
        self.rx = b""

    def write(self, data):
        self.rx += self.radio.handle(data, self.baudrate)

    def read(self, n):
        out, self.rx = self.rx[:n], self.rx[n:]
        return out

    def close(self):
        self.is_open = False


def allowed(hz):
    return "20 m" if 14_000_000 + 5000 <= hz <= 14_350_000 - 5000 else ("2 m" if 144e6 <= hz <= 146e6 else None)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(radio=None, **kw):
    radio = radio or FakeRadio()
    ports = []

    def opener(dev, baud):
        ports.append(FakeSerial(radio, baud))
        return ports[-1]

    clock = Clock()
    rig = rig897.Ft897("COM5", opener=opener, clock=clock, allowed=allowed, **kw)
    return rig, radio, ports, clock


class TestBcd(unittest.TestCase):
    def test_round_trip(self):
        self.assertEqual(rig897.freq_to_bcd(14_074_000), bytes([0x01, 0x40, 0x74, 0x00]))
        self.assertEqual(rig897.freq_to_bcd(145_800_000), bytes([0x14, 0x58, 0x00, 0x00]))
        self.assertEqual(rig897.freq_to_bcd(435_123_456), bytes([0x43, 0x51, 0x23, 0x46]))  # rounded to 10 Hz
        for hz in (1_840_000, 7_074_000, 28_074_000, 50_313_000, 144_174_000, 432_065_000):
            self.assertEqual(rig897.bcd_to_freq(rig897.freq_to_bcd(hz)), hz)

    def test_refused(self):
        with self.assertRaises(ValueError):
            rig897.freq_to_bcd(500_000_000)
        with self.assertRaises(ValueError):
            rig897.bcd_to_freq(bytes([0x1A, 0, 0, 0]))


class TestStatusBits(unittest.TestCase):
    def test_rx(self):
        """FT-897 Operating Manual p. 62, Note 3."""
        self.assertEqual(rig897.parse_rx_status(0x80 | 0x40 | 0x20 | 0x10 | 0x03),
                         {"s_meter": 3, "squelch_open": False, "tone_match": False, "disc_centered": False})
        self.assertEqual(rig897.parse_rx_status(0x10 | 0x0F),
                         {"s_meter": 15, "squelch_open": True, "tone_match": True, "disc_centered": True})

    def test_tx(self):
        self.assertEqual(rig897.parse_tx_status(0x40 | 0x07),
                         {"ptt": True, "po": 7, "high_swr": True, "split": False})
        self.assertEqual(rig897.parse_tx_status(0x80 | 0x20),
                         {"ptt": False, "po": 0, "high_swr": False, "split": True})
        self.assertEqual(rig897.parse_tx_status(0x22),        # the real radio keyed, split on, LOW power
                         {"ptt": True, "po": 2, "high_swr": False, "split": True})


class TestOpenSerial(unittest.TestCase):
    def test_rts_dtr_low_before_open(self):
        """pyserial keys the radio if RTS is high at open(): the real open_serial sets both low first."""
        seen = {}

        class Port:
            def __init__(self):
                self.rts = self.dtr = True          # pyserial's own default
                self.timeout = None

            def open(self):
                seen["rts"], seen["dtr"] = self.rts, self.dtr

        fake_serial = mock.MagicMock()
        fake_serial.Serial = Port
        with mock.patch.dict(sys.modules, {"serial": fake_serial}):
            port = rig897.open_serial("COM5", 4800)
        self.assertEqual(seen, {"rts": False, "dtr": False})
        self.assertFalse(port.rts)


class TestCat(unittest.TestCase):
    def test_read_set(self):
        rig, radio, ports, _ = make()
        with rig:
            self.assertEqual(rig.read_freq_mode(), (14_074_000, "USB"))
            rig.set_freq(14_075_500)
            self.assertEqual(radio.hz, 14_075_500)
            rig.set_mode("fm")
            self.assertEqual(radio.mode, 0x08)
            self.assertEqual(rig.rx_status()["s_meter"], 9)
            self.assertTrue(rig.rx_status()["squelch_open"])
        self.assertEqual(radio.frames[1], bytes([0x01, 0x40, 0x75, 0x50, 0x01]))
        self.assertFalse(any(ports[0].rts_log))      # CAT alone never touched RTS

    def test_packet_mode_fc(self):
        """2026-12-18: the radio read 43 72 09 88 FC on every connection; taken as garbled, CAT never connected."""
        rig, *_ = make(FakeRadio(hz=437_209_880, mode=0xFC))
        with rig:
            self.assertEqual(rig.read_freq_mode(), (437_209_880, "PKT"))

    def test_no_reply(self):
        rig, *_ = make(FakeRadio(baud=9600))
        with rig, self.assertRaises(TimeoutError):
            rig.read_freq_mode()

    def test_probe_finds_rate_without_keying(self):
        radio = FakeRadio(hz=145_800_000, mode=0x08, baud=38400)
        ports = []

        def opener(dev, baud):
            ports.append(FakeSerial(radio, baud))
            return ports[-1]

        self.assertEqual(rig897.probe("COM5", opener=opener), (38400, 145_800_000, "FM"))
        self.assertEqual([p.baudrate for p in ports], [4800, 9600, 38400])
        self.assertFalse(any(any(p.rts_log) for p in ports))
        self.assertFalse(any(p.is_open for p in ports))


class TestPtt(unittest.TestCase):
    def test_rts_ptt_and_release(self):
        rig, radio, ports, _ = make()
        with rig:
            self.assertEqual(rig.ptt(True), "20 m")
            self.assertTrue(ports[0].rts)
            self.assertTrue(rig.tx_on)
            rig.ptt(False)
            self.assertFalse(ports[0].rts)
            self.assertEqual(rig.tx_reason, "released")

    def test_refused_outside_bands(self):
        rig, radio, ports, _ = make(FakeRadio(hz=15_000_000))
        with rig:
            with self.assertRaises(ValueError):
                rig.ptt(True)
            self.assertFalse(ports[0].rts)

    def test_refused_without_allowed(self):
        rig, radio, ports, _ = make()
        rig.allowed = None
        with rig, self.assertRaises(ValueError):
            rig.ptt(True)
        self.assertFalse(any(ports[0].rts_log))

    def test_cat_ptt(self):
        rig, radio, ports, _ = make(ptt="cat")
        with rig:
            rig.ptt(True)
            self.assertTrue(radio.ptt)
            self.assertTrue(rig.tx_status()["ptt"])
        self.assertFalse(radio.ptt)                   # close() released it
        self.assertFalse(any(ports[0].rts_log))

    def test_no_cat_needs_frequency(self):
        rig, radio, ports, _ = make(cat=False)
        with rig:
            with self.assertRaises(ValueError):
                rig.ptt(True)                         # frequency unknown
            self.assertEqual(rig.ptt(True, tx_hz=14_074_000), "20 m")
            self.assertTrue(ports[0].rts)
            with self.assertRaises(RuntimeError):
                rig.read_freq_mode()
        self.assertEqual(radio.frames, [])            # not a single CAT byte

    def test_watchdog_keepalive_and_limit(self):
        rig, radio, ports, clock = make(hold_s=1.5, max_s=20.0)
        with rig:
            rig.ptt(True)
            clock.t += 1.0
            rig.check()
            self.assertTrue(rig.tx_on)
            clock.t += 1.0
            rig.check()                               # 2 s without keepalive
            self.assertFalse(rig.tx_on)
            self.assertFalse(ports[0].rts)
            self.assertEqual(rig.tx_reason, "no PTT keepalive")
            rig.ptt(True)
            for _ in range(25):                       # keepalives, but over the 20 s limit
                clock.t += 1.0
                rig.keepalive()
                rig.check()
            self.assertFalse(rig.tx_on)
            self.assertEqual(rig.tx_reason, "time limit")

    def test_doppler_retune_out_of_band_drops_ptt(self):
        rig, radio, ports, _ = make(FakeRadio(hz=145_990_000, mode=0x08))
        with rig:
            rig.ptt(True)
            rig.set_freq(145_995_000)                 # still inside
            self.assertTrue(rig.tx_on)
            with self.assertRaises(ValueError):
                rig.set_freq(146_005_000)
            self.assertFalse(rig.tx_on)
            self.assertFalse(ports[0].rts)
            self.assertEqual(radio.hz, 145_995_000)   # the out-of-band frequency was never sent

    def test_garbled_frequency_keeps_tx(self):
        """2026-12-07 on 30 m: a READ FREQUENCY while keyed gave 25 11 37 54 2E (251.1375 MHz, mode 0x2E): asked again,
        or the last good frequency kept; TX is not ended by it. A real move out of the band still ends it."""
        radio = FakeRadio()
        garbage = [b"\x25\x11\x37\x54\x2E"]
        handle = radio.handle
        radio.handle = lambda f, b: garbage.pop() if f[4] == rig897.CMD_READ_FREQ_MODE and garbage else handle(f, b)
        rig, radio, ports, _ = make(radio)
        with rig:
            rig.ptt(True)
            garbage.append(b"\x25\x11\x37\x54\x2E")             # once: read again
            self.assertEqual(rig.ptt(True), "20 m")
            garbage.extend([b"\x25\x11\x37\x54\x2E", b"\xFF\xFF\xFF\xFF\xFF", b"\x01\x01\x36\x00\x2E"])  # 3x: kept
            self.assertEqual(rig.ptt(True), "20 m")
            self.assertEqual(rig.freq_hz, 14_074_000)
            self.assertTrue(rig.tx_on)
            garbage.extend([b"\xC0\x06\xEE", b"\xC0\xF8\x06\xA6"])  # bytes lost while keyed: asked again
            self.assertEqual(rig.ptt(True), "20 m")
            radio.hz = 15_000_000                                # really out of the band
            with self.assertRaises(ValueError):
                rig.ptt(True)
            self.assertFalse(rig.tx_on)

    def test_close_drops_ptt(self):
        rig, radio, ports, _ = make()
        rig.open()
        rig.ptt(True)
        rig.close()
        self.assertFalse(ports[0].rts)
        self.assertFalse(ports[0].is_open)
        self.assertFalse(rig.tx_on)


if __name__ == "__main__":
    unittest.main()
