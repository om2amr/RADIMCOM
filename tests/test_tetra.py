"""TETRA (tetra.py): the protocol on built PDUs, and the whole chain tetra_rx -> Network on a synthetic signal (only when
lib\\tetra\\tetra_rx.exe is there)."""
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tetra  # noqa: E402
import tetra_signal as T  # noqa: E402

VOICE = "01" * 216


def hexa(bits):
    bits += "0" * (-len(bits) % 4)
    return f"{int(bits, 2):0{len(bits) // 4}x}"


class NetworkTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.sds, self.voice = [], [], []
        self.net = tetra.Network(self.calls.append, self.sds.append, lambda tn, flag, soft: self.voice.append((tn, flag)))
        self.net.dial = 425_000_000.0
        self.t = 1000.0
        self.net.line("Q 1 0 20 45 0", self.t)
        self.net.line("S 1 1 1 0 " + hexa(T.sync_pdu(231, 99, 5, 1, 1, 1)), self.t)
        self.sysinfo()

    def sysinfo(self, services=0b010001100000):
        self.net.line("2 1 1 1 0 " + hexa(T.sysinfo_pdu(1000, 4, 0, 1234, services)), self.t)

    def full(self, pdu, tn=1, um=2):
        self.net.line(f"F 1 1 {tn} {um} " + hexa(pdu), self.t)

    def speak(self, tn=2, um=10, n=5):
        for _ in range(n):
            self.t += 0.0567
            self.net.line(f"V 1 1 {tn} {um} " + "7f81" * 216, self.t)

    def test_cell(self):
        c = self.net.info(self.t)["cell"]
        self.assertEqual((c["mcc"], c["mnc"], c["cc"], c["la"], c["hz"]), (231, 99, 5, 1234, 425_000_000))
        self.assertIn("voice", c["services"])
        self.assertNotIn("air encryption", c["services"])

    def test_cell_details(self):
        c = self.net.info(self.t)["cell"]
        self.assertEqual((c["ul_hz"], c["ms_dbm"], c["min_dbm"], c["load"]), (415_000_000, 20, -110, None))
        self.assertNotIn("sec_class", c)
        self.net.line("S 1 1 1 0 " + hexa(T.sync_pdu(231, 99, 5, 1, 1, 1, load=3)), self.t)
        for ext, services, want in (("101", 0b100010, (True, "3")), ("010", 0b100010, (False, "1+2")), ("000", 0b100000, (False, "1"))):
            self.net.line("2 1 1 1 0 " + hexa(T.sysinfo_pdu(1000, 4, 0, 1234, services, ext=ext + "0" * 17)), self.t)
            self.sysinfo(services)                   # one without the extended services: the class stays
            c = self.net.info(self.t)["cell"]
            self.assertEqual((c["auth"], c["sec_class"], c["load"]), (*want, "high"))

    def test_uplink(self):
        self.assertEqual(tetra.uplink_hz(425_000_000, 4, 0, 1), 435_000_000)
        self.assertEqual(tetra.uplink_hz(425_000_000, 4, 2, 0), 425_000_000)
        self.assertIsNone(tetra.uplink_hz(425_000_000, 4, 7, 0))

    def test_carrier(self):
        self.assertEqual(tetra.carrier_hz(3, 3601, 1), 390_031_250)
        self.assertEqual(tetra.carrier_hz(3, 3601, 2), 390_018_750)

    def test_clear_call(self):
        self.full(T.resource(T.d_setup(5, 1111), 900, usage=10, alloc=(0b0100, 1000)))
        self.speak()
        self.assertEqual(len(self.voice), 5)
        slot = self.net.info(self.t)["slots"][1]
        self.assertEqual((slot["use"], slot["call"]["tgt"], slot["call"]["src"], slot["call"]["enc"]), ("traffic", 900, 1111, ""))
        self.full(T.resource(T.d_tx_granted(5, 2222), 900, usage=10))       # another speaker: a new line
        self.assertEqual([(c["src"], c["tgt"]) for c in self.calls], [(1111, 900)])
        self.speak()
        self.full(T.resource(T.d_release(5), 900))
        self.assertEqual([(c["src"], c["tgt"]) for c in self.calls], [(1111, 900), (2222, 900)])
        self.assertEqual({c["net"] for c in self.calls}, {"231-99"})
        self.assertFalse(self.net.calls)

    def test_encrypted_call_is_muted(self):
        self.full(T.resource("1" * 60, 900, usage=10, enc=2))
        self.speak()
        self.assertEqual(self.voice, [])
        self.assertEqual(self.net.info(self.t)["slots"][1]["call"]["enc"], "ENC")

    def test_end_to_end_is_muted(self):
        self.full(T.resource(T.d_setup(5, 1111, e2e=1), 900, usage=10, alloc=(0b0100, 1000)))
        self.speak()
        self.assertEqual(self.voice, [])
        self.full(T.resource(T.d_tx_granted(5, 1111, e2e=0), 900, usage=10))
        self.speak()
        self.assertEqual(len(self.voice), 5)

    def test_unknown_call_on_an_encrypted_network_is_muted(self):
        self.speak()
        self.assertEqual(len(self.voice), 5)                                 # an open network: heard
        self.voice.clear()
        self.sysinfo(0b010001100010)                                         # air interface encryption in the services
        self.speak(tn=3, um=11)
        self.assertEqual(self.voice, [])
        self.assertEqual(self.net.info(self.t)["slots"][2]["call"]["enc"], "ENC?")

    def test_call_on_another_carrier(self):
        self.full(T.resource(T.d_setup(5, 1111), 900, usage=10, alloc=(0b0100, 1004)))
        a = self.net.info(self.t)["active"]
        self.assertEqual([(c["hz"], c["here"], c["tn"]) for c in a], [(425_100_000, False, 2)])
        self.speak()                                                         # the same marker here is another call
        self.assertIsNone(self.net.info(self.t)["slots"][1]["call"]["tgt"])

    def test_carriers_of_the_cell(self):
        def setup(carrier, enc=0):
            self.full(T.resource(T.d_setup(5, 1111), 900, usage=10, enc=enc, alloc=(0b0100, carrier)))
        setup(1004)
        self.assertEqual(self.net.info(self.t)["carriers"], [])              # once: may be a damaged block
        for carrier, enc in ((1004, 0), (1000, 0), (1000, 0), (1008, 1), (1008, 1)):
            setup(carrier, enc)
        self.assertEqual(self.net.info(self.t)["carriers"], [425_100_000])   # not the main one, nothing from an encrypted PDU
        pdu = T.resource(T.d_setup(5, 1111), 900, usage=10, alloc=(0b0100, 1012))
        i = pdu.index("00" + "0100" + "11" + "00" + T.b(1012, 12)) + 9
        for _ in range(2):
            self.full(pdu[:i] + "1" + pdu[i + 1:])                           # cell change: a carrier of another cell
        self.assertEqual(self.net.info(self.t)["carriers"], [425_100_000])
        self.net.line("2 1 1 1 0 " + hexa(T.sysinfo_pdu(1040, 4, 0, 1235)), self.t)
        self.assertEqual(self.net.info(self.t)["carriers"], [])              # another cell

    def test_voice_gap_ends_the_line(self):
        self.speak()
        self.net.tick(self.t + 0.5)
        self.assertEqual(self.calls, [])
        self.net.tick(self.t + 2)
        self.assertEqual(len(self.calls), 1)

    def test_messages(self):
        self.full(T.resource(T.d_sds(1111, T.text_sds("Ahoj svet")), 2222))
        self.full(T.resource(T.d_sds(1111, T.text_sds("Ahoj svet")), 2222))  # repeated by the base station
        self.full(T.resource(T.d_status(1111, 32768), 2222))
        self.assertEqual([(m["kind"], m["src"], m["tgt"], m["text"]) for m in self.sds],
                         [("TEXT", 1111, 2222, "Ahoj svet"), ("STATUS", 1111, 2222, "status 32768")])

    def test_position(self):
        lon, lat = round(17.1 * 2 ** 25 / 360), round(48.1 * 2 ** 24 / 180)
        self.full(T.resource(T.d_sds(1, T.b(10, 8) + "00" + "00" + T.b(lon, 25) + T.b(lat, 24) + "000" + T.b(20, 7) + T.b(4, 4) + "00"), 2))
        self.assertEqual((self.sds[0]["kind"], round(self.sds[0]["lat"], 3), round(self.sds[0]["lon"], 3)), ("LIP", 48.1, 17.1))

    def test_fragments(self):
        whole = T.d_sds(1111, T.text_sds("A message that is longer than one block of the control channel, really"))
        head = "00" + "0" + "0" + "00" + "0" + T.b(0x3f, 6) + "001" + T.b(2222, 24) + "000"
        n = 268 - len(head)
        self.full(head + whole[:n])
        rest, mid = whole[n:], "01" + "0" + "0"
        self.full(mid + rest[:264])
        rest = rest[264:]
        end = 2 + 1 + 1 + 1 + 6 + 2 + len(rest)
        fill = -end % 8
        self.full(("01" + "1" + ("1" if fill else "0") + "0" + T.b((end + fill) // 8, 6) + "00" + rest
                   + ("1" + "0" * (fill - 1) if fill else "")).ljust(268, "0"))
        self.assertEqual(self.sds[0]["text"], "A message that is longer than one block of the control channel, really")

    def test_neighbours(self):
        self.full(T.resource(T.d_nwrk_broadcast([(1, 1010, 77), (2, 1020, 78)]), 0xffffff))
        self.assertEqual([(n["hz"], n["la"]) for n in self.net.info(self.t)["neighbours"]], [(425_250_000, 77), (425_500_000, 78)])

    def test_garbage(self):
        rnd = random.Random(1)
        for _ in range(3000):
            kind, n = rnd.choice((("F", 67), ("1", 31), ("2", 31), ("S", 15)))
            self.net.line(f"{kind} 1 {rnd.randint(1, 18)} {rnd.randint(1, 4)} {rnd.randint(0, 63)} "
                          + "".join(rnd.choice("0123456789abcdef") for _ in range(n)), self.t)
            self.t += 0.014
        self.net.line("", self.t)
        self.net.tick(self.t + 60)
        self.net.info(self.t)


class SdsTest(unittest.TestCase):
    def test_codings(self):
        self.assertEqual(tetra.sds_text(T.b(2, 8) + "0" + T.b(26, 7) + "".join(T.b(c, 8) for c in "Žena".encode("utf-16-be")))["text"], "Žena")
        packed = bytes.fromhex("c8329bfd06")                                 # "Hello" in GSM 7 bit
        self.assertEqual(tetra.sds_text(T.b(2, 8) + "0" * 8 + "".join(T.b(c, 8) for c in packed))["text"], "Hello")

    def test_report_is_no_message(self):
        self.assertIsNone(tetra.sds_text(T.b(0x82, 8) + "0001" + "0" * 20))


@unittest.skipUnless(os.path.isfile(tetra.EXE), "lib\\tetra\\tetra_rx.exe is not built")
class KeepTest(unittest.TestCase):
    """A call set up on the main carrier, then the VFO is tuned to the carrier of its voice (as Tetra._stop does it)."""

    def setUp(self):
        self.voice, self.t = [], 1000.0
        self.net = tetra.Network(on_voice=lambda tn, flag, soft: self.voice.append(tn))
        self.cell = {"mcc": 231, "mnc": 99, "cc": 5, "band": 4, "offset": 0, "hz": 425_000_000, "services": 0b10}
        self.net.dial, self.net.cell = 425e6, dict(self.cell)

    def announce(self, enc=0, um=10, e2e=0):
        self.net._mac(T.resource(T.d_setup(5, 1111, e2e=e2e), 900, usage=um, enc=enc, alloc=(0b0100, 1004)), 1, 0, self.t)

    def tune(self, hz=425_100_000, wait=3.0, **cell):
        self.net.keep(self.t)
        for cid in list(self.net.calls):
            self.net._end(cid)
        self.net.reset()
        self.net.dial, self.net.cell = float(hz), dict(self.cell, **cell)
        self.t += wait

    def speak(self, tn=2, um=10):
        for _ in range(5):
            self.t += 0.0567
            self.net._voice(tn, um, False, b"", self.t)
        return next(iter(self.net.calls.values()))

    def test_clear_call_is_heard(self):
        self.announce()
        self.tune()
        c = self.speak()
        self.assertEqual((c["tgt"], c["src"], self.net.muted(c), len(self.voice)), (900, 1111, "", 5))

    def test_any_difference_stays_muted(self):
        for tune, speak in (({}, {"um": 11}), ({}, {"tn": 3}), ({"hz": 425_200_000}, {}), ({"cc": 6}, {}),
                            ({"wait": tetra.KEEP_S + 1}, {})):
            with self.subTest(tune=tune, speak=speak):
                self.setUp()
                self.announce()
                self.tune(**tune)
                c = self.speak(**speak)
                self.assertEqual((self.net.muted(c), self.voice), ("ENC?", []))

    def test_encrypted_stays_muted(self):
        self.announce(e2e=1)
        self.tune()
        self.assertEqual((self.net.muted(self.speak()), self.voice), ("E2E", []))
        self.setUp()
        self.announce()
        self.tune()
        self.net.um_enc[10] = (True, self.t)                     # an encrypted PDU of this call was heard here
        self.assertEqual((self.net.muted(self.speak()), self.voice), ("ENC", []))

    def test_released_call_is_forgotten(self):
        self.announce()
        self.net._mac(T.resource(T.d_release(5), 900), 1, 0, self.t)
        self.tune()
        self.assertEqual((self.net.muted(self.speak()), self.voice), ("ENC?", []))

    def test_through_a_third_carrier(self):
        self.announce()
        self.tune(hz=425_200_000)
        self.tune()
        self.speak()
        self.assertEqual(len(self.voice), 5)


class AfcTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dec = tetra.Tetra(cells=tetra.Cells(os.path.join(folder.name, "c.json")))
        self.got = []
        self.dec.on_retune = lambda old, new: self.got.append((old, new))
        n = self.dec.net
        n.dial, n.locked, n.good, n.snr, n.off_hz = 424_329_100.0, True, 20, 10.0, -4180.0

    def look(self, n=1):
        for _ in range(n):
            self.dec._look()
        return self.got

    def test_onto_the_carrier_once_confirmed(self):
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(), [(424_329_100.0, 424_325_000.0)])
        self.dec.net.dial, self.dec.net.off_hz = 424_325_000.0, -80.0
        self.assertEqual(len(self.look(5)), 1)                   # there: nothing more

    def test_a_wrong_clock_is_not_hunted(self):
        self.dec.net.dial, self.dec.net.off_hz = 424_325_000.0, 2600.0       # 6 ppm
        self.assertEqual(self.look(5), [])

    def test_not_without_signal_or_when_off(self):
        self.dec.net.good = 0
        self.assertEqual(self.look(3), [])
        self.dec.net.good, self.dec.net.locked = 20, False
        self.assertEqual(self.look(3), [])
        self.dec.net.locked = True
        cfg = {}
        self.assertTrue(self.dec.apply({"tetra_afc": False}, cfg))
        self.assertEqual((self.look(3), cfg), ([], {"tetra_afc": False}))


class CeasedTest(unittest.TestCase):
    def test_repeated_end_is_one_call(self):
        calls = []
        net = tetra.Network(calls.append)
        net.cell = {"services": 0b10}
        ctx = {"ssi": 70105, "um": 0, "enc": False, "alloc": None, "tn": 2}
        net._ceased(77, ctx, 1.0)                                # nothing known: no line
        self.assertEqual(calls, [])
        for i in range(20):
            net._voice(2, 9, False, b"", 10 + i * 0.06)          # tuned in the middle of a call: only its voice
        for i in range(4):
            net._ceased(77, ctx, 11.2 + i * 0.05)
        self.assertEqual([(c["tgt"], c["tn"], c["voice"]) for c in calls], [(70105, 2, True)])


class CellsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "cells.json")
        self.net = tetra.Network()
        self.net.dial = 423_900_000.0
        self.net.locked, self.net.off_hz, self.net.snr, self.net.good = True, -60.0, 14.2, 40
        self.net.cell = {"mcc": 231, "mnc": 99, "cc": 15, "la": 15, "hz": 423_900_000}

    def neighbour(self, hz, la, n=2):
        self.net.neighbours[hz] = {"hz": hz, "la": la, "mcc": None, "mnc": None, "load": 0, "t": 0, "n": n}

    def look(self, cells, times=3, t=100.0):
        return [cells.observe(self.net, t + i) for i in range(times)]

    def test_only_confirmed(self):
        c = tetra.Cells(self.path)
        self.neighbour(423_350_000, 31)
        self.neighbour(423_950_000, 777, n=1)                    # one broadcast: may be a damaged block
        self.assertEqual(self.look(c, 2), [False, False])
        self.assertEqual(c.list(), [])
        self.assertEqual(self.look(c, 2), [True, False])
        self.assertEqual([(x["la"], x["hz"], x.get("snr")) for x in c.list()], [(15, 423_900_000, 14.2), (31, 423_350_000, None)])
        self.net.cell["la"] = 9                                  # a wrong value for a second
        self.look(c, 1)
        self.assertEqual(len(c.list()), 2)

    def test_two_vfos_share_the_file(self):
        a, b = tetra.Cells(self.path), tetra.Cells(self.path)
        self.look(a)
        key = a.list()[0]["key"]
        self.assertTrue(b.edit(key, "  hill   north "))
        self.net.dial = 424_325_000.0                            # another carrier of the same cell
        self.assertIn(True, self.look(a, t=200.0))
        self.net.cell = dict(self.net.cell, la=16, hz=424_175_000)
        self.look(b, t=300.0)
        x, y = tetra.Cells(self.path).list()
        self.assertEqual((x["note"], x["carriers"], y["la"]), ("hill north", [424_325_000], 16))
        self.assertGreaterEqual(x["t"], 200.0)

    def test_carrier_named_by_the_control_channel(self):
        c = tetra.Cells(self.path)
        self.look(c)
        self.net.carriers = {424_325_000: 1, 423_900_000: 5}
        self.assertEqual(self.look(c), [False] * 3)
        self.net.carriers[424_325_000] = 2
        self.assertEqual(self.look(c), [True, False, False])
        self.assertEqual(tetra.Cells(self.path).list()[0]["carriers"], [424_325_000])

    def test_delete_and_unknown(self):
        c = tetra.Cells(self.path)
        self.neighbour(423_350_000, 31)
        self.look(c)
        self.assertFalse(c.edit("nothing", "x"))
        self.assertTrue(c.edit(c.list()[1]["key"], delete=True))
        self.assertEqual([(x["la"], x["nb"]) for x in tetra.Cells(self.path).list()], [(15, [])])

    def test_limit_keeps_notes(self):
        c = tetra.Cells(self.path)
        c._write({f"k{i}": {"mcc": 1, "mnc": 1, "la": i, "hz": 1, "seen": i, "note": "keep" if i == 0 else ""}
                  for i in range(tetra.CELLS_MAX + 5)})
        las = [x["la"] for x in c.list()]
        self.assertEqual((len(las), las[0], las[1]), (tetra.CELLS_MAX, 0, 6))


class SignalTest(unittest.TestCase):
    def receive(self, bits, **kw):
        x = T.modulate(bits, 32000, **kw)
        return subprocess.run([tetra.EXE, "32000"], input=x.tobytes(), capture_output=True, timeout=30).stdout.decode().splitlines()

    def test_chain(self):
        def content(i, tn, fn):
            if fn == 18:
                return None
            if tn == 1:
                return "F", T.resource(T.d_setup(5, 1111), 900, usage=10, alloc=(0b0100, 1000)) if i < 30 else \
                    T.resource(T.d_sds(7, T.text_sds("test")), 8)
            if tn == 2 and i >= 25:
                return ("HV", 10, T.resource(T.d_tx_granted(5, 1111), 900, size=124), VOICE[:216]) if i == 40 else ("V", 10, VOICE)
        calls, sds, voice = [], [], []
        net = tetra.Network(calls.append, sds.append, lambda tn, flag, soft: voice.append((tn, flag, soft)))
        net.dial = 425_002_000.0
        for line in self.receive(T.Cell().bursts(60, content), offset_hz=-2000, snr_db=14, ppm=20):
            net.line(line, 0.0)
        self.assertTrue(net.locked)
        self.assertAlmostEqual(net.off_hz, -2000, delta=60)
        self.assertAlmostEqual(net.snr, 14, delta=1)
        self.assertEqual(net.cell["hz"], 425_000_000)
        self.assertEqual({m["hz"] for m in sds}, {425_000_000})                 # not the measured 424 999 9xx
        self.assertEqual([m["text"] for m in sds], ["test"])
        self.assertGreaterEqual(len(voice), 28)
        self.assertEqual({v[0] for v in voice}, {2})
        self.assertEqual(sum(v[1] for v in voice), 1)                        # the slot with the stolen half
        soft = np.frombuffer(next(v[2] for v in voice if not v[1]), np.int8)
        self.assertLess(np.mean((soft < 0) != np.array([c == "1" for c in VOICE])), 0.01)

    def test_noise_does_not_lock(self):
        rng = np.random.default_rng(5)
        x = (rng.standard_normal(320000) + 1j * rng.standard_normal(320000)).astype(np.complex64)
        out = subprocess.run([tetra.EXE, "32000"], input=x.tobytes(), capture_output=True, timeout=30).stdout.decode().splitlines()
        self.assertTrue(out)
        self.assertEqual({s.split()[1] for s in out if s[0] == "Q"}, {"0"})
        self.assertEqual([s for s in out if s[0] != "Q"], [])

    def test_module_runs_it(self):
        events = []
        folder = tempfile.TemporaryDirectory()                                # not the table of this PC
        self.addCleanup(folder.cleanup)
        dec = tetra.Tetra(lambda kind, data: events.append((kind, data)), tetra.Cells(os.path.join(folder.name, "c.json")))
        x = T.modulate(T.Cell().bursts(40, lambda i, tn, fn: None), 32000, snr_db=20)
        dec.set_enabled(True)
        try:
            dec.feed(x[:640], 32000, 425e6)
            end = time.monotonic() + 10
            while dec.proc is None and time.monotonic() < end:
                time.sleep(0.02)
            for i in range(0, len(x), 3200):
                dec.feed(x[i:i + 3200], 32000, 425e6)
                time.sleep(0.005)
            while not dec.info()["cell"].get("la") and time.monotonic() < end:
                time.sleep(0.05)
            self.assertEqual(dec.info()["cell"]["la"], 1234)
            self.assertEqual(len(dec.audio(np.ones(500, np.float32), 32000)), 500)
            self.assertFalse(dec.audio(np.ones(500, np.float32), 32000).any())
        finally:
            dec.shutdown()
        self.assertTrue(dec.audio(np.ones(5, np.float32), 32000).all())     # off: the audio of the VFO is not touched
        self.assertIn("tetra", [k for k, _ in events])


if __name__ == "__main__":
    unittest.main()
