"""Tests of the DMR system info (dmrsys.py) through dsd.CallTracker, on lines printed by DSD-FME. EXCHANGE is what a real
MOTOTRBO channel sent (frequency, colour code and IDs changed); the other lines are written after the source of DSD-FME.

Run: python -m unittest tests.test_dmrsys   (from the RADIMCOM folder)
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dsd  # noqa: E402

DIAL = 450000000.0
S1 = "12:00:00 Sync: +DMR  [slot1]  slot2  | Color Code=01 | "
S2 = "12:00:00 Sync: +DMR   slot1  [slot2] | Color Code=01 | "
EXCHANGE = [
    (0.00, S2 + "CSBK"),
    (0.00, " Preamble CSBK - Individual Data - Source: 1001 - Target: 2002 "),
    (0.01, " Activity Update TS1: Idle; Hash: 0; TS2: Ind Data; Hash: 23;"),
    (0.25, S2 + "DATA "),
    (0.25, " Slot 2 Data Header - Indiv - Short Data: Defined - Response Requested - Source: 1001 Target: 2002 "),
    (0.25, "  SD:D [DD_HEAD] - SAP 09 [EXTD HDR] - BLOCKS 03 - DD 00 - PADb 8 - FMT 00 [Binary] - Confirmed Data"),
    (0.32, S2 + "DATA "),
    (0.32, " Slot 2 Data Header - Extended - SAP 10 [Short DT] - MFID 10 [Moto]"),
    (0.32, " DMRA PDU ENC Header: MFID: 10; ENC: 1; Key ID: 01; ALG: 01; RC4; MI(32): 00000000"),
    (0.38, S2 + "R34C  (CRC ERR) "),
    (0.44, S2 + "R34C "),
    (0.44, " PDU ALG: 01; Key ID: 01; MI(32): 00000000; RC4;"),
    (0.44, " Slot 2 - Encrypted PDU;"),
    (0.44, " Slot 2 - Multi Block PDU Message CRC32 ERR (CRC ERR) "),
    (0.51, S2 + "TLC  "),
    (0.51, " SLOT 2 Data Terminator (TD_LC) "),
    (0.58, S2 + "DATA "),
    (0.58, " Slot 2 Data Header - Indiv - Response Packet - Source: 2002 Target: 1001 "),
    (0.58, " DATA RESP TGT: 1001; SRC: 2002; NACK - Illegal Format"),
]


class DmrSystemTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.data = [], []
        self.tr = dsd.CallTracker(self.calls.append, self.data.append)
        self.tr.dial = DIAL

    def feed(self, lines, t0=1000.0):
        for dt, line in lines:
            self.tr.feed(line, t0 + dt)

    def test_encrypted_exchange_is_one_row(self):
        self.feed(EXCHANGE)
        self.tr.tick(1001.0)
        self.assertEqual(self.data, [])                       # still open: an answer may come
        self.tr.tick(1003.0)
        self.assertEqual(self.data, [{"time": 1000.0, "proto": "DMR", "slot": 2, "tgt": "2002", "src": "1001", "type": "private",
                                      "alias": "MOTOTRBO short data, RC4 key 1, answer NACK", "enc": True, "freq_hz": DIAL, "duration": 0.6,
                                      "data": "short data"}])
        self.assertEqual(self.calls, [])                      # no voice call from data

    def test_next_exchange_after_the_answer_is_a_new_row(self):
        self.feed(EXCHANGE)
        self.feed(EXCHANGE, 1001.0)
        self.tr.finish()
        self.assertEqual([d["time"] for d in self.data], [1000.0, 1001.0])

    def test_mototrbo_stays_until_a_retune(self):
        self.feed(EXCHANGE)
        self.assertEqual(self.tr.state(1000.6)["dmr"]["vendor"], "MOTOTRBO")
        self.tr.dial = DIAL + 400                             # the AFC: the same channel
        self.feed([(0, S1 + "IDLE ")], 1011.0)
        self.assertEqual(self.tr.state(1011.0)["dmr"]["vendor"], "MOTOTRBO")
        self.tr.dial = DIAL + 12500
        self.feed([(0, S1 + "IDLE ")], 1012.0)
        self.assertEqual(self.tr.state(1012.0)["dmr"]["vendor"], "")

    def test_slot_states(self):
        self.feed([(0, S1 + "IDLE "), (0.03, S2 + "VC1*")])
        self.assertEqual(self.tr.state(1000.1)["dmr"]["slots"], {"1": "idle", "2": "voice"})
        self.feed([(4, S1 + "IDLE ")])
        self.assertEqual(self.tr.state(1004.1)["dmr"]["slots"], {"1": "idle"})
        self.assertIsNone(self.tr.state(1010.0)["dmr"])       # the carrier is gone

    def test_capacity_plus_site_and_rest_channel(self):
        line = " SLCO Capacity Plus Site: 3 - Rest LSN: 5 - RS: 00"
        self.feed([(0, S1 + "CSBK"), (0, line), (0.3, line)])
        d = self.tr.state(1000.4)["dmr"]
        self.assertEqual((d["vendor"], d["system"], d["site"], d["rest"]), ("MOTOTRBO", "Capacity Plus", "3", "5"))

    def test_kinds(self):
        head = " Slot 1 Data Header - Group - Unconfirmed Delivery - Source: 7 Target: 9 "
        to = " DST(24): 00000009; IP: 013.000.000.009; Port: "
        lines = ((to + "4001; LRRP;", "GPS"), (" NMEA / LOCN; Source: 7;", "GPS"), (to + "4005; ARS;", "registration"),
                 (to + "4007;  TMS Len: 12; HDR: A0; ", "text"), (to + "4008; Telemetry;", "telemetry"), (" something new", "data"))
        for i, (line, kind) in enumerate(lines):
            self.feed([(0, S1 + "DATA "), (0, head), (0.1, line)], 2000.0 + 10 * i)
            self.tr.tick(2005.0 + 10 * i)
            self.assertEqual((self.data[-1]["data"], self.data[-1]["type"], self.data[-1]["enc"]), (kind, "group", False))
        self.assertEqual(len(self.data), len(lines))

    def data_with(self, *lines):
        """The row of a data transmission in slot 1 with these lines after its header."""
        self.feed([(0, S1 + "DATA "), (0, " Slot 1 Data Header - Indiv - Unconfirmed Delivery - Source: 7 Target: 9 ")]
                  + [(0.1, x) for x in lines])
        self.tr.finish()
        return self.data[-1]["alias"], self.data[-1]["enc"]

    def test_motorola_header_without_encryption_is_not_enc(self):
        self.assertEqual(self.data_with(" Slot 1 Data Header - Extended - SAP 04 [IP Based] - MFID 10 [Moto]",
                                        " DMRA PDU ENC Header: MFID: 10; ENC: 0; Key ID: 00; ALG: 00; BP;",
                                        " DST(24): 00000009; IP: 013.000.000.009; Port: 4001; LRRP;"), ("MOTOTRBO GPS", False))

    def test_basic_privacy(self):
        self.assertEqual(self.data_with(" Slot 1 Data Header - Extended - SAP 04 [IP Based] - MFID 10 [Moto]",
                                        " DMRA PDU ENC Header: MFID: 10; ENC: 1; Key ID: 00; ALG: 00; BP;",
                                        " PDU ALG: 00; Key ID: 00; Moto BP;", " Slot 1 - Encrypted PDU;"),
                         ("MOTOTRBO data, Basic Privacy", True))

    def test_bursts_with_an_underscore(self):
        self.feed([(0, S1 + "IDLE "), (0.03, S2 + "_UNK "), (0.06, S1 + "R_1U "), (0.09, S2 + "UDTU ")])
        self.assertEqual(self.tr.state(1000.1)["dmr"]["slots"], {"1": "data", "2": "data"})


if __name__ == "__main__":
    unittest.main()
