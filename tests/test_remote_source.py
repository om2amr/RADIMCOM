"""A VFO on a receiver at another place reports nothing as ours: rtltcp.remote_source and its users (PSK Reporter, WSPRnet,
AMSAT, the community data). Nothing is sent.

Run: python -m unittest tests.test_remote_source
"""
import os
import sys
import unittest
from unittest import mock

from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import amsatstatus  # noqa: E402
import rtltcp  # noqa: E402
import spotting  # noqa: E402


class RemoteSource(unittest.TestCase):
    def test_at_home(self):
        for driver, addr in (("rtl", "SDR00001"), ("airspy", ""), ("lime", "1D4"), (None, None),
                             ("rtltcp", "SDR1_060@192.168.1.50"), ("rtltcp", "10.0.0.7:1234"), ("spyserver", "127.0.0.1:5555"),
                             ("spyserver", "sdr://192.168.1.20:5555"), ("spyserver", "SDR1@192.168.1.50:8480"),
                             ("spyserver", "100.101.102.103:5555")):      # Tailscale: our own receiver elsewhere on the VPN
            self.assertEqual(rtltcp.remote_source(driver, addr), "", addr)

    def test_elsewhere(self):
        for driver, addr in (("spyserver", "8.8.8.8:5555"), ("spyserver", "sdr://8.8.8.8:5555/"), ("rtltcp", "8.8.8.8:1234"),
                             ("rtltcp", "SDR1@8.8.8.8")):
            self.assertEqual(rtltcp.remote_source(driver, addr), "8.8.8.8", addr)

    def test_names(self):
        with mock.patch.object(rtltcp, "ip_of", lambda h: {"pi.lan": "192.168.1.5", "sdr.example.org": "8.8.8.8"}.get(h, h)):
            self.assertEqual(rtltcp.remote_source("spyserver", "pi.lan:5555"), "")
            self.assertEqual(rtltcp.remote_source("spyserver", "sdr.example.org:5555"), "sdr.example.org")
            self.assertEqual(rtltcp.remote_source("spyserver", "unknown.example.org:5555"), "unknown.example.org")


class Reports(unittest.TestCase):
    def spots(self, host):
        """The decoders that got to the networks."""
        sent = []
        cfg = {"callsign": "OM0ABC", "antenna": "", "pskreporter": True, "wsprnet": True}
        net = lambda name: mock.Mock(add=lambda d: sent.append(name))  # noqa: E731
        with mock.patch.object(spotting, "_cfg", lambda: cfg), mock.patch.object(spotting, "_psk", net("psk")), \
                mock.patch.object(spotting, "_wspr", net("wspr")), mock.patch.object(spotting, "_remote", [lambda: host]):
            for kind in ("ft8", "wspr"):
                spotting.decode(kind, {"call": "DL1ABC", "freq_hz": 14075123, "snr": -12})
        return sent

    def test_spots(self):
        self.assertEqual(self.spots(""), ["psk", "wspr"])
        self.assertEqual(self.spots("8.8.8.8"), [])

    def test_amsat(self):
        for host, code in (("8.8.8.8", 400), ("", 200)):
            app = Flask(__name__)
            amsatstatus.register(app, lambda r: True, lambda host=host: host)
            with mock.patch.object(amsatstatus, "submit", return_value={"name": "X"}) as submit:
                r = app.test_client().post("/api/sat/amsat/reports", json={"name": "X", "t": 1, "heard": True})
            self.assertEqual((r.status_code, submit.called), (code, code == 200))


if __name__ == "__main__":
    unittest.main()
