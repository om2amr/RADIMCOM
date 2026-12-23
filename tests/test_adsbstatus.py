"""ADS-B status fields (adsbstatus.py): Target state (TC29), Operational status (TC31), NIC / NACp / NACv."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import adsb  # noqa: E402
import adsbstatus as s  # noqa: E402


def me_bits(fields):
    """56-bit ME from {first bit (1-based): (width, value)}."""
    me = 0
    for k, (n, v) in fields.items():
        me |= v << (57 - k - n)
    return me


def df17(icao, me):
    data = bytes([0x8D]) + bytes.fromhex(icao) + me.to_bytes(7, "big")
    return data + adsb._crc_bytes(data).to_bytes(3, "big")


class Status(unittest.TestCase):
    def test_target_state_book(self):
        """"The 1090 MHz Riddle" example: MCP 16992 ft, 1012.8 hPa, hdg 66.8°, AP VNAV LNAV, TCAS on."""
        r = adsb.decode(bytes.fromhex("8DA05629EA21485CBF3F8CADAEEB"))
        st = r["st"]
        self.assertEqual((r["sel_alt"], r["qnh"]), (16992, 1012.8))
        self.assertEqual(st["sel_src"], "MCP/FCU")
        self.assertAlmostEqual(st["sel_hdg"], 66.8, places=1)
        self.assertEqual((st["ap"], st["vnav"], st["alt_hold"], st["app"], st["lnav"], st["tcas"]), (1, 1, 0, 0, 1, 1))
        self.assertEqual((st["nacp"], st["nic_baro"], st["sil"]), (9, 1, 3))
        self.assertEqual(s.text(st), "AP VNAV LNAV · sel hdg 67° · NACp 9 · SIL 3")

    def test_op_status_v2_airborne(self):
        me = me_bits({1: (5, 31), 6: (3, 0), 11: (1, 1), 12: (1, 1), 19: (1, 0), 27: (1, 0), 28: (1, 1), 30: (1, 0),
                      31: (2, 2), 41: (3, 2), 44: (1, 1), 45: (4, 10), 49: (2, 2), 51: (2, 3), 53: (1, 1), 54: (1, 0),
                      55: (1, 0)})
        st = s.op_status(me)
        self.assertEqual(st["version"], 2)
        self.assertEqual((st["tcas_op"], st["es_in"], st["uat_in"], st["ident"], st["single_ant"], st["sda"]), (1, 1, 0, 1, 0, 2))
        self.assertEqual((st["nic_a"], st["nacp"], st["gva"], st["sil"], st["nic_baro"], st["hrd"]), (1, 10, 2, 3, 1, 0))

    def test_op_status_v1_not_tcas(self):
        st = s.op_status(me_bits({1: (5, 31), 11: (1, 1), 41: (3, 1), 45: (4, 8)}))
        self.assertEqual((st["version"], st["tcas_op"], st["nacp"]), (1, 0, 8))
        self.assertNotIn("gva", st)

    def test_op_status_v0(self):
        self.assertEqual(s.op_status(me_bits({1: (5, 31), 41: (3, 0)})), {"version": 0})

    def test_surface_lw(self):
        st = s.op_status(me_bits({1: (5, 31), 6: (3, 1), 21: (4, 11), 41: (3, 2)}))
        self.assertTrue(st["surface"])
        self.assertEqual(st["lw"], 11)
        self.assertNotIn("tcas_op", st)

    def test_nic(self):
        self.assertEqual(s.nic({"_ptc": 11, "nic_a": 1, "_nic_b": 1}), (9, 75))
        self.assertEqual(s.nic({"_ptc": 11, "nic_a": 0}), (8, 0.1 * 1852))
        self.assertEqual(s.nic({"_ptc": 18}), (0, None))
        self.assertEqual(s.nic({"_ptc": 13, "_nic_b": 1}), (6, 0.3 * 1852))
        self.assertEqual(s.nic({}), None)

    def test_aircraft_merge(self):
        """TC31 (NIC supplement A) then a TC11 position: the aircraft gets NIC 9 / 75 m, NACp and the version."""
        d = adsb.AdsbDecoder(lambda k, v: None, lambda i: None)
        icao = "4840D6"
        op = me_bits({1: (5, 31), 11: (1, 1), 41: (3, 2), 44: (1, 1), 45: (4, 9), 51: (2, 3)})
        pos = me_bits({1: (5, 11), 8: (1, 1), 9: (12, 0xC38), 22: (1, 0), 23: (17, 93000), 40: (17, 51372)})
        vel = me_bits({1: (5, 19), 6: (3, 1), 11: (3, 2), 14: (1, 0), 15: (10, 10), 25: (1, 0), 26: (10, 300), 49: (1, 0),
                       50: (7, 5)})
        for me in (op, pos, vel):
            d._accept(df17(icao, me), icao, False, -20, 0)
        st = d.aircraft[icao]["st"]
        self.assertEqual((st["version"], st["nacp"], st["nic"], st["rc"], st["nacv"], st["geo_diff"]), (2, 9, 9, 75, 2, 100))
        msgs = [m["text"] for m in d.messages()]
        self.assertTrue(any("version 2 · TCAS" in t for t in msgs), msgs)


if __name__ == "__main__":
    unittest.main()
