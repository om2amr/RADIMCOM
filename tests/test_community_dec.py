"""The decoded data of the other members (community_dec.py): what is taken from a stranger's message, subscribed only while
a page asks, the own messages dropped. The broker is a fake; no network."""
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import community_dec as cd  # noqa: E402

TOP = "radimcom/v1/community/"
NOW = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class Client:
    def __init__(self):
        self.subs = set()

    def subscribe(self, t, qos=0):
        self.subs.add(t)

    def unsubscribe(self, t):
        self.subs.discard(t)


def envelope(kind, data, uid="Dano-1459", **k):
    return json.dumps({"v": 1, "ts": NOW, "uid": uid, "vfo": "Pi.1", "dec": kind, "freq_hz": 868e6, "data": data, **k}).encode()


def topic(kind, uid="Dano-1459"):
    return f"{TOP}{uid}/device/Pi-x/dec/{kind}"


class Dec(unittest.TestCase):
    def setUp(self):
        self.d, self.cl = cd.Decoded(), Client()

    def get(self, kind, since=0):
        return self.d.read(kind, since, self.cl)

    def send(self, kind, data, **k):
        return self.d.message(topic(kind, k.get("uid", "Dano-1459")), envelope(kind, data, **k), "Me-0001", self.cl)

    def test_only_while_asked(self):
        self.assertFalse(self.send("ism", {"model": "X"}))               # nobody asked yet
        self.assertEqual(self.get("ism")["msgs"], [])
        self.assertEqual(self.cl.subs, {TOP + "+/device/+/dec/ism"})
        self.assertTrue(self.send("ism", {"model": "X", "id": 3}))
        r = self.get("ism")
        self.assertEqual((len(r["msgs"]), r["msgs"][0]["data"]), (1, {"model": "X", "id": 3}))
        self.assertEqual(self.get("ism", r["n"])["msgs"], [])
        with mock.patch.object(cd.time, "monotonic", lambda: 1e12):      # nobody asked for long
            self.assertFalse(self.send("ism", {"model": "X"}))
        self.assertEqual(self.cl.subs, set())
        self.get("ism")
        self.assertTrue(self.cl.subs)

    def test_not_listed_member(self):
        self.get("ism")
        m = cd.json.loads(envelope("ism", {"model": "X"}))
        self.assertNotIn("anon", cd.clean_dec(m["uid"], "h", "ism", m))
        self.assertTrue(cd.clean_dec(m["uid"], "h", "ism", dict(m, listed=False))["anon"])

    def test_new_connection(self):
        self.get("sonde")
        other = Client()
        self.d.resubscribe(other)
        self.assertEqual(other.subs, {TOP + "+/device/+/dec/sonde"})

    def test_own_and_foreign(self):
        self.get("ism")
        self.assertFalse(self.send("ism", {"model": "X"}, uid="Me-0001"))
        # a userid in the message that is not the one of the topic
        self.assertFalse(self.d.message(topic("ism"), envelope("ism", {"model": "X"}, uid="Oto-0002"), "Me-0001", self.cl))
        self.assertFalse(self.d.message(topic("ism"), b"not json", "Me-0001", self.cl))
        self.assertFalse(self.d.message(topic("ism"), b"[" * 70000, "Me-0001", self.cl))
        self.assertFalse(self.send("ism", {"model": "X"}, ts="yesterday"))

    def test_clean(self):
        self.get("adsb")
        ac = [{"icao": "4CA2D1", "call": "RYR1\n<b>", "lat": 48.1, "lon": 17.0, "alt_ft": "high", "sq": "9999", "x": 1},
              {"icao": "nothex", "lat": 1, "lon": 1}, {"icao": "4CA2D2", "lat": 200, "lon": 17}]
        self.assertTrue(self.send("adsb", {"ac": ac}))
        got = self.get("adsb")["msgs"][0]["data"]["ac"]
        self.assertEqual(got, [{"icao": "4CA2D1", "lat": 48.1, "lon": 17.0, "call": "RYR1 <b>"}, {"icao": "4CA2D2"}])
        self.assertFalse(self.send("adsb", {"ac": "all"}))
        self.assertEqual(cd.sonde({"serial": "W1", "lat": 48, "lon": 17, "alt": 1e9, "frame": True, "type": "RS41", "evil": {}}),
                         {"serial": "W1", "lat": 48, "lon": 17, "type": "RS41"})
        self.assertIsNone(cd.sonde({"serial": "a b"}))
        self.assertEqual(cd.ism({"model": "M", "t": 1.5, "o": {"a": 1}, "bad key": 1, "n": float("nan")}), {"model": "M", "t": 1.5})
        self.assertIsNone(cd.ism({"id": 1}))

    def test_bounded(self):
        self.get("ism")
        for i in range(cd.KEEP + 20):
            self.send("ism", {"model": "X", "id": i})
        self.assertEqual(len(self.get("ism")["msgs"]), cd.KEEP)


if __name__ == "__main__":
    unittest.main()
