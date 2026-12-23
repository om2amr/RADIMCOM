"""EHS registers, wind aloft and TCAS RA (ehs.py, magdec.py) and their path through the ADS-B decoder (adsb.py)."""
import math
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import adsb   # noqa: E402
import ehs    # noqa: E402
import magdec  # noqa: E402


def mb_of(hexmsg):
    return int(hexmsg[8:22], 16)


def put(fields):
    """56-bit MB from {start_bit (1-based): (nbits, value)}."""
    v = 0
    for start, (n, x) in fields.items():
        v |= (x & ((1 << n) - 1)) << (56 - (start - 1) - n)
    return v


def df20(icao, mb, alt13=0):
    """A DF20 reply with the right parity (address XOR CRC)."""
    head = (20 << 3) << 24 | alt13
    body = head.to_bytes(4, "big") + mb.to_bytes(7, "big")
    ap = adsb._crc_bytes(body) ^ int(icao, 16)
    return body + ap.to_bytes(3, "big")


class Registers(unittest.TestCase):
    # examples of "The 1090 MHz Riddle" (Junzi Sun), also the pyModeS tests
    def test_bds40(self):
        r = ehs.bds40(mb_of("A000029C85E42F313000007047D3"))
        self.assertEqual(r["sel_alt"], 3000)
        self.assertEqual(r["fms_alt"], 3000)
        self.assertAlmostEqual(r["qnh"], 1020.0, 1)

    def test_bds50(self):
        r = ehs.bds50(mb_of("A000139381951536E024D4CCF6B5"))
        self.assertAlmostEqual(r["roll"], 2.1, 1)
        self.assertAlmostEqual(r["trk"], 114.3, 1)
        self.assertEqual(r["gs"], 438)
        self.assertAlmostEqual(r["trk_rate"], 0.12, 2)
        self.assertEqual(r["tas"], 424)

    def test_bds60(self):
        r = ehs.bds60(mb_of("A00004128F39F91A7E27C46ADC21"))
        self.assertAlmostEqual(r["hdg"], 42.7, 1)
        self.assertEqual(r["ias"], 252)
        self.assertAlmostEqual(r["mach"], 0.42, 2)
        self.assertEqual(r["vr_baro"], -1920)
        self.assertEqual(r["vr_ins"], -1920)

    def test_ambiguous_needs_reference(self):
        a = {"gs": 440, "track": 115.0, "vrate": 0, "_vel_t": time.time()}
        self.assertEqual(ehs.commb(mb_of("A000139381951536E024D4CCF6B5"), a, time.time())[0], "5,0")
        a = {"gs": 260, "track": 45.0, "vrate": -1900, "_vel_t": time.time()}
        self.assertEqual(ehs.commb(mb_of("A00004128F39F91A7E27C46ADC21"), a, time.time())[0], "6,0")
        # no ADS-B velocity: 5,0 / 6,0 are not guessed
        self.assertEqual(ehs.commb(mb_of("A00004128F39F91A7E27C46ADC21"), {}, time.time())[0], None)

    def test_bds17(self):
        """GICB capability report of "The 1090 MHz Riddle" (also a pyModeS test)."""
        caps = ["0,5", "0,6", "0,7", "0,8", "0,9", "2,0", "4,0", "5,0", "5,1", "5,2", "6,0"]
        self.assertEqual(ehs.bds17(mb_of("A0000638FA81C10000000081A92F")), caps)
        self.assertEqual(ehs.commb(mb_of("A0000638FA81C10000000081A92F"), {}, time.time()), ("1,7", {"gicb": caps}))
        self.assertIsNone(ehs.bds17(mb_of("A000139381951536E024D4CCF6B5")))     # a 5,0: low bits in use
        self.assertIsNone(ehs.bds17(put({9: (1, 1)})))                            # no 2,0: not a capability report

    def test_bds45_51_52(self):
        now = time.time()
        # 4,5: light turbulence, moderate icing, SAT −45.5 °C, 250 hPa (≈ FL340), radio height none
        mb45 = put({1: (1, 1), 2: (2, 1), 10: (1, 1), 11: (2, 2), 16: (1, 1), 17: (10, -182 & 0x3FF), 27: (1, 1), 28: (11, 250)})
        x = ehs.bds45(mb45)
        self.assertEqual(x, {"turbulence": 1, "icing": 2, "sat": -45.5, "p": 250})
        self.assertEqual(ehs.summary("4,5", x), "turbulence light · icing moderate · SAT -46 °C · 250 hPa")
        # 5,1: 48.5°, 18.25°, 34000 ft
        mb51 = put({1: (1, 1), 2: (20, round(48.5 * 1048576 / 360)), 22: (20, round(18.25 * 1048576 / 360)), 42: (15, 34000 // 8)})
        y = ehs.bds51(mb51)
        self.assertAlmostEqual(y["lat"], 48.5, 3)
        self.assertAlmostEqual(y["lon"], 18.25, 3)
        self.assertEqual(y["alt"], 34000)
        # 5,2: GNSS (FOM 3), pressure altitude 34000 ft
        z = ehs.bds52(put({1: (1, 1), 2: (4, 3), 6: (18, -5 & 0x3FFFF), 24: (18, 7), 42: (15, 34000 // 8)}))
        self.assertEqual((z["fom"], z["alt"], z["gnss"]), (3, 34000, False))
        self.assertLess(z["dlat"], 0)
        a = {"alt": 34000, "lat": 48.5, "lon": 18.25, "pos_time": now, "alt_geo": 34500}
        # only from an aircraft whose 1,7 lists the register, and only when it fits its ADS-B
        self.assertEqual(ehs.commb(mb51, a, now)[0], None)
        self.assertEqual(ehs.commb(mb51, dict(a, gicb=["2,0", "5,1"]), now)[0], "5,1")
        self.assertEqual(ehs.commb(mb51, dict(a, gicb=["2,0", "5,1"], lat=47.0), now)[0], None)   # 160 km away
        self.assertEqual(ehs.commb(mb45, dict(a, gicb=["2,0", "4,5"]), now)[0], "4,5")
        self.assertEqual(ehs.commb(mb45, dict(a, gicb=["2,0", "4,5"], alt=5000), now)[0], None)    # −45 °C at 5000 ft

    def test_capabilities_limit_the_choice(self):
        """An aircraft that does not support 5,0 gets no 5,0, even when the reply would fit its ADS-B velocity."""
        a = {"gs": 440, "track": 115.0, "vrate": 0, "_vel_t": time.time()}
        mb = mb_of("A000139381951536E024D4CCF6B5")
        self.assertEqual(ehs.commb(mb, dict(a, gicb=["2,0", "5,0", "6,0"]), time.time())[0], "5,0")
        self.assertEqual(ehs.commb(mb, dict(a, gicb=["2,0", "4,0", "6,0"]), time.time())[0], None)


class Tcas(unittest.TestCase):
    def test_climb_with_threat(self):
        # ARA41 = 1 (RA), 42 corrective, 43 = 0 (upward), 47 positive; TTI 1 with threat address
        mb = put({1: (8, 0x30), 9: (1, 1), 10: (1, 1), 15: (1, 1), 29: (2, 1), 31: (24, 0x4CA123)})
        x = ehs.ra(mb)
        self.assertEqual(x["text"], "CLIMB")
        self.assertEqual(x["threat"], "4CA123")
        self.assertFalse(x["ended"])

    def test_descend_not_above_and_ended(self):
        mb = put({1: (8, 0x30), 9: (1, 1), 10: (1, 1), 11: (1, 1), 12: (1, 1), 15: (1, 1), 24: (1, 1)})
        self.assertEqual(ehs.ra(mb)["text"], "DESCEND increase · not above")
        self.assertEqual(ehs.ra(put({1: (8, 0x30), 27: (1, 1)}))["text"], "CLEAR OF CONFLICT")
        self.assertIsNone(ehs.ra(put({1: (8, 0x30)})))


class Wind(unittest.TestCase):
    def test_declination(self):
        # WMM2025 at the station, also checked against an independent numerical gradient of the potential
        d = magdec.declination(48.7, 18.1, 0, time.mktime((2026, 12, 17, 0, 0, 0, 0, 0, 0)))
        self.assertAlmostEqual(d, 5.80, 1)

    def test_wind_from_registers(self):
        now = time.time()
        lat, lon = 48.7, 18.1
        dec = ehs.declination(lat, lon)
        # true heading 90, TAS 450; wind from 270 at 100 kt -> GS 550 on track 90
        hdg_mag = 90 - dec
        a = {"alt": 36000, "ground": False, "lat": lat, "lon": lon, "pos_time": now,
             "_b50": {"t": now, "gs": 550, "trk": 90.0, "tas": 450, "roll": 0.5, "trk_rate": 0.0},
             "_b60": {"t": now - 1, "hdg": hdg_mag, "ias": 260, "mach": 0.78}}
        w = ehs.wind(a, now)
        self.assertAlmostEqual(w["kt"], 100, 0)
        self.assertAlmostEqual(w["dir"], 270, 0)
        # M 0.78 at TAS 450 kt: speed of sound 296.8 m/s -> -54 °C (ISA at FL360 -56.5)
        self.assertAlmostEqual(w["oat"], -53.9, 0)
        a["_b50"]["roll"] = 10                       # turning: no wind
        self.assertIsNone(ehs.wind(a, now))


class Decoder(unittest.TestCase):
    def test_through_adsb(self):
        dec = adsb.AdsbDecoder(lambda *a: None, lambda *a: None, station=lambda: (48.7, 18.1))
        now = time.time()
        icao = "4CA123"
        with dec.lock:
            a = dec._aircraft(icao, now)
            a.update(alt=36000, gs=550, track=90.0, vrate=0, lat=48.7, lon=18.1, pos_time=now, _vel_t=now)
        dec50 = put({12: (1, 1), 14: (10, round(90 * 512 / 90)), 24: (1, 1), 25: (10, 275), 1: (1, 1),
                     46: (1, 1), 47: (10, 225), 35: (1, 1)})
        hdg = (90 - ehs.declination(48.7, 18.1)) * 512 / 90
        dec60 = put({1: (1, 1), 3: (10, round(hdg)), 13: (1, 1), 14: (10, 260), 24: (1, 1), 25: (10, round(0.78 * 512 / 2.048))})
        dec._accept(df20(icao, dec50), icao, False, -20, now)
        dec._accept(df20(icao, dec60), icao, False, -20, now)
        kinds = [m["kind"] for m in dec.messages()]
        self.assertEqual(kinds, ["Comm-B 5,0 track and turn", "Comm-B 6,0 heading and speed"])
        a = dec.aircraft[icao]
        self.assertEqual(a["wind"][1], 100)
        self.assertTrue(abs(a["wind"][0] - 270) <= 1)
        self.assertEqual(a["mach"], 0.78)
        prof = dec.winds()
        self.assertEqual(prof[0]["lo"], 36000)
        self.assertIn("wind 270°/100 kt", dec.messages()[-1]["text"])
        # an RA in a DF16 / Comm-B 3,0
        dec._accept(df20(icao, put({1: (8, 0x30), 9: (1, 1), 10: (1, 1), 15: (1, 1)})), icao, False, -20, now)
        self.assertEqual(dec.aircraft[icao]["ra"]["text"], "CLIMB")
        self.assertEqual(dec.messages()[-1]["kind"], "Comm-B 3,0 TCAS RA")


if __name__ == "__main__":
    unittest.main()
