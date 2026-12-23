"""Sending of the own decodes (community_out.py): only what the VFO heard itself, only when asked, only what is new."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import adsb  # noqa: E402
import community_dec as cd  # noqa: E402
import community_out as co  # noqa: E402
import test_adsb as frames  # noqa: E402


class Adsb:
    own = None


class Buffer(unittest.TestCase):
    def setUp(self):
        self.a = Adsb()
        self.b = co.Buffer(self.a)

    def test_off(self):
        self.b.event("sonde", {"serial": "W1"})
        self.b.event("ism", {"model": "X"})
        self.assertIsNone(self.a.own)
        got = self.b.take(["sonde", "ism"])
        self.assertEqual(got, {"sonde": [], "ism": []})

    def test_taken_once(self):
        self.b.take(["adsb", "sonde", "ism"])
        now = co.time.time()
        self.a.own("4CA2D1", {"flight": "RYR1", "alt": 100}, {"lat": 48.0, "lon": 17.0}, -20.04, now)
        self.a.own("4CA2D1", {"gs": 400}, None, -21, now)
        self.b.event("sonde", {"serial": "W1", "type": "RS41", "frame": 1, "dist": 5, "freq_hz": 403e6})
        self.b.event("sonde", {"serial": "W2", "from_log": "x"})
        self.b.event("ism", {"model": "X", "dev_id": 3, "freq_hz": 868300000, "fields": {"temperature_C": 5}})
        self.b.event("ism", {"model": "X", "again": True})
        self.b.event("ism", {"model": "X", "raw": True})
        got = self.b.take(["adsb", "sonde", "ism"])
        a = got["adsb"][0]
        self.assertEqual((a["call"], a["alt_ft"], a["gs_kt"], a["n"], a["lat"], a["level"]), ("RYR1", 100, 400, 2, 48.0, -21))
        self.assertIn("seen_pos", a)
        self.assertEqual(got["sonde"][0][2], {"serial": "W1", "type": "RS41", "frame": 1, "freq_hz": 403e6})
        self.assertEqual(got["ism"][0][2], {"model": "X", "id": 3, "freq": 868.3, "temperature_C": 5})
        self.assertEqual(self.b.take(["adsb", "sonde", "ism"]), {"adsb": [], "sonde": [], "ism": []})

    def test_satellite(self):
        self.b.take(["ism"])
        self.b.event("ism", {"model": "X"})
        self.assertEqual(self.b.take(["ism"], sat=True), {"ism": []})


class Sender(unittest.TestCase):
    def setUp(self):
        self.s = co.Sender(lambda: [{"name": "A", "port": 1}], lambda: {"grid": "JN88WQ"}, lambda: "1.5")

    def test_only_new_and_form(self):
        sonde = {"serial": "W1", "type": "RS41", "freq_hz": 403e6, "alt": 100, "frame": 1}
        answers = [{"dev": "rtl", "sonde": [[1e9, 403e6, sonde]]}, {"dev": "rtl", "sonde": [[1e9 + 9, 403e6, dict(sonde, frame=2)]]},
                   {"dev": "rtl", "sonde": [[1e9 + 9, 403e6, dict(sonde, frame=2)]]}]
        out = []
        self.s.ask = lambda port, kinds: answers.pop(0)
        for _ in range(3):
            self.s.due["sonde"] = 0
            self.s.poll("Me-0001", "radimcom", ["sonde"], lambda t, p: out.append((t, co.json.loads(p))))
        self.assertEqual(out[0][0], "radimcom/v1/community/Me-0001/device/radimcom/dec/sonde")
        self.assertEqual((out[0][1]["vfo"], out[0][1]["dev"], out[0][1]["dec"]), ("A", "rtl", "sonde"))
        self.s.count(1500)
        self.assertEqual(self.s.hour(), (1, 1.5))
        self.assertEqual([m["data"] for _, m in out], [sonde, {"serial": "W1", "type": "RS41", "freq_hz": 403e6, "frame": 2}])

    def test_whole_again_from_time_to_time(self):
        """Who starts listening later must get the values that do not change."""
        d, now = {"model": "X", "id": 1, "temperature_C": 3}, [1000.0]
        with mock.patch.object(co.time, "monotonic", lambda: now[0]):
            sent = []
            for _ in range(145):                      # heard every 50 s for 2 hours, never changes
                sent += self.s.pick("ism", [[1e9, 433e6, d]])
                now[0] += 50
        self.assertEqual((len(sent), sent[-1][2]), (13, d))
        a = {"icao": "AA", "call": "RYR1", "sq": "1000", "n": 1}
        with mock.patch.object(co.time, "monotonic", lambda: now[0]):
            got = []
            for _ in range(13):                       # an aircraft every 10 s for two minutes
                got.append(self.s.aircraft(a))
                now[0] += 10
        self.assertEqual([i for i, x in enumerate(got) if x and x.get("call") == "RYR1"], [0, 5, 10])

    def test_not_listed_gives_no_position(self):
        out = []
        self.s.ask = lambda port, kinds: {"dev": "rtl", "sonde": [[1e9, 403e6, {"serial": "W1", "alt": 100}]]}
        self.s.poll("Me-0001", "radimcom", ["sonde"], lambda t, p: out.append(co.json.loads(p)), listed=False)
        self.assertEqual((out[0]["loc"], out[0]["listed"]), ({"prec": "hidden"}, False))

    def test_long_interval(self):
        """With 120 s between two messages nothing collected may be thrown away."""
        self.s.server_config(b'{"rates": {"adsb_s": 9999, "sonde_s": 9999}}')
        self.assertGreater(co.HOLD_S, max(self.s.rates["adsb_s"], self.s.rates["sonde_s"]) + 5)
        b, now = co.Buffer(Adsb()), [1000.0]
        with mock.patch.object(co.time, "monotonic", lambda: now[0]):
            b.take(["sonde"])
            b.event("sonde", {"serial": "W1", "alt": 100})
            now[0] += 300
            self.assertEqual(len(b.take(["sonde"])["sonde"]), 1)

    def test_server_rates(self):
        self.s.server_config(b'{"rates": {"adsb_s": 1, "ism_repeat_s": 120}}')
        self.assertEqual((self.s.rates["adsb_s"], self.s.rates["ism_repeat_s"], self.s.rates["sonde_s"]), (5, 120, 5))
        self.s.server_config(b"junk")
        self.assertEqual(self.s.rates["adsb_s"], 10)


class Choice(unittest.TestCase):
    def test_receiver_not_from_a_pi(self):
        a, f = Adsb(), Adsb()
        b = co.Buffer(a, f, lambda: {"192.168.1.9"})
        b.take(["fr24"])
        now = co.time.time()
        msg = {"flight": "RYR1", "alt": 100, "lat": 48.0, "lon": 17.0}
        f.own({"auto": True, "host": "192.168.1.5"}, "AAAAAA", msg, now)
        f.own({"auto": False, "host": "192.168.1.9"}, "BBBBBB", msg, now)
        f.own({"auto": False, "host": "192.168.1.7"}, "CCCCCC", msg, now)
        got = b.take(["fr24"])["fr24"]
        self.assertEqual([(x["icao"], x["call"], x["lat"]) for x in got], [("CCCCCC", "RYR1", 48.0)])

    def test_one_aircraft_from_two_sources(self):
        s = co.Sender(lambda: [{"name": "A", "port": 1}, {"name": "B", "port": 2}], lambda: {}, lambda: "1")
        ac = {"icao": "AAAAAA", "n": 1, "alt_ft": 100, "lat": 48.0, "lon": 17.0, "seen_pos": 1.0}
        asked, out = [], []
        s.ask = lambda port, kinds: asked.append((port, kinds)) or {k: [dict(ac, seen_pos=port)] for k in kinds}
        s.poll("Me-0001", "radimcom", ["adsb", "fr24"], lambda t, p: out.append(co.json.loads(p)))
        self.assertEqual(asked, [(1, ["adsb", "fr24"]), (2, ["adsb"])])
        self.assertEqual(len(out), 1)
        s.due["adsb"] = 0
        s.ask = lambda port, kinds: {"adsb": [dict(ac, lat=48.1)]}
        s.poll("Me-0001", "radimcom", ["adsb"], lambda t, p: out.append(co.json.loads(p)))
        self.assertEqual(out[1]["data"]["ac"][0], {"icao": "AAAAAA", "n": 1, "lat": 48.1, "lon": 17.0, "seen_pos": 1.0})

    def test_ism_kinds(self):
        s = co.Sender(lambda: [], lambda: {}, lambda: "1")
        s.rules()
        rows = [[1, 1, {"model": "Nexus-TH", "id": 1, "temperature_C": 5}], [1, 1, {"model": "Generic-Remote", "id": 2}]]
        self.assertEqual([d["id"] for _, _, d in s.pick("ism", rows)], [1])
        s.cats = {"remote"}
        self.assertEqual([d["id"] for _, _, d in s.pick("ism", rows)], [2])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_kinds_as_on_the_page(self):
        with open(os.path.join(ROOT, "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        code = js[js.index("const ISM_WEATHER_KEYS"):js.index("const ismName = ")]
        cases = [["Nexus-TH", {"temperature_C": 1}], ["Toyota", {"type": "TPMS"}], ["X", {"pressure_kPa": 1}], ["Wireless-MBus", {}],
                 ["Smoke-GS558", {}], ["Heat-meter", {}], ["Door-sensor", {}], ["Nexa", {}], ["X", {"button": 1}], ["Foo", {}],
                 ["LaCrosse", {"humidity": 5}], ["Car-remote", {}]]
        r = subprocess.run(["node", "-e", code + f"console.log(JSON.stringify({co.json.dumps(cases)}.map(c => ismCat(c[0], c[1]))))"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(co.json.loads(r.stdout), [co.ism_cat(*c) for c in cases], r.stderr)


class Routes(unittest.TestCase):
    def test_launcher_and_vfo_register(self):
        """The routes of the launcher and of a VFO go into a real Flask app (a double name stops RADIMCOM at start)."""
        import flask
        import community
        app = flask.Flask("t")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(community, "CFG_FILE", os.path.join(tmp, "c.json")):
            community.register(app, lambda: [])
        co.register(app, Adsb(), lambda: "rtl", lambda: False)
        rules = {r.rule for r in app.url_map.iter_rules()}
        self.assertTrue({"/api/community/dec", "/api/community/users", "/api/community_out"} <= rules)


class Chain(unittest.TestCase):
    def test_radio_to_receiver(self):
        """Frames through the ADS-B decoder, sent, and accepted by another member's receiving side."""
        d = adsb.AdsbDecoder(lambda k, v: None, lambda i: None, station=lambda: (52.0, 4.4))
        buf = co.Buffer(d)
        buf.take(["adsb"])
        raw = frames.synth([frames.IDENT, frames.POS_EVEN, frames.POS_ODD, frames.VEL_GS] * 10, 2.4e6)
        dm = adsb.Demod(2.4e6)
        for i in range(0, len(raw), 2 * 65536):
            d._block(dm, adsb.MAG_LUT[raw[i:i + 2 * 65536].view(np.uint16)], co.time.time())
        s = co.Sender(lambda: [{"name": "A", "port": 1}], lambda: {"grid": "JN88WQ", "prec": "grid6"}, lambda: "1.5")
        s.ask = lambda port, kinds: co.json.loads(co.json.dumps(dict(dev="rtl", **buf.take(kinds))))
        out = []
        s.poll("Dano-1459", "radimcom", ["adsb"], lambda t, p: out.append((t, p)))
        other, got = cd.Decoded(), []

        class Client:
            def subscribe(self, *a):
                pass
        other.read("adsb", 0, Client())
        self.assertTrue(other.message(out[0][0], out[0][1].encode(), "Other-0001", Client()))
        ac = {a["icao"]: a for a in other.read("adsb", 0, Client())["msgs"][0]["data"]["ac"]}
        self.assertEqual((ac["4840D6"]["call"], ac["40621D"]["alt_ft"]), ("KLM1023", 38000))
        self.assertIn("lat", ac["40621D"])


if __name__ == "__main__":
    unittest.main()
