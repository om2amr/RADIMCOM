"""sysload.py: the processes of the RADIMCOM window told apart (GPU process, page …) with their CPU time so far."""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sysload  # noqa: E402

WV = "msedgewebview2.exe"
KINDS = {3: "window", 4: "GPU process", 5: "page", 6: "page", 7: "audio"}


def snap(gpu, page):
    """The tree RADIMCOM.exe -> WebView2 and the server; gpu / page = their CPU time in 100 ns."""
    return {1: ("explorer.exe", 0, 1, 0), 2: ("RADIMCOM.exe", 1, 10, 0), 3: (WV, 2, 20, 0), 4: (WV, 3, 30, gpu),
            5: (WV, 3, 40, page), 6: (WV, 3, 5, 0), 7: (WV, 3, 6, 0), 8: ("python.exe", 2, 50, 0),
            9: (WV, 1, 99, 10 ** 9)}                     # 9: the WebView2 of another program


class WindowParts(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(sysload, "_pprev", {}), mock.patch.object(sysload, "_pprev_at", 0.0),
                  mock.patch.object(sysload, "_pplast", None), mock.patch.object(sysload.os, "getpid", lambda: 8),
                  mock.patch.object(sysload.os, "cpu_count", lambda: 10),
                  mock.patch.object(sysload, "_webview_kind", KINDS.get)):
            p.start()
            self.addCleanup(p.stop)

    def measure(self, at, gpu, page):
        with mock.patch.object(sysload, "_snapshot", lambda: snap(gpu, page)), \
                mock.patch.object(sysload.time, "monotonic", lambda: at), mock.patch.object(sysload.time, "sleep"):
            return sysload.processes()

    def test_parts(self):
        sysload._pprev, sysload._pprev_at = {4: 0, 5: 0}, 100.0
        out = self.measure(102.0, 2 * 10 ** 7, 10 ** 7)      # 2 s and 1 s of CPU in 2 s, 10 cores
        parts = {x["name"]: x for x in out["client"]["parts"]}
        self.assertEqual(out["t"], 102.0)
        self.assertEqual(out["client"]["parts"][0]["name"], "GPU process")     # the busiest first
        self.assertEqual((parts["GPU process"]["cpu"], parts["GPU process"]["cpu_s"]), (10.0, 2.0))
        self.assertEqual((parts["page"]["cpu"], parts["page"]["cpu_s"], parts["page"]["n"]), (5.0, 1.0, 2))
        self.assertEqual(parts["window"]["procs"], ["RADIMCOM.exe", WV])
        self.assertEqual(sum(x["n"] for x in parts.values()), out["client"]["n"])   # none twice, none of another program
        self.assertEqual(sum(x["mem"] for x in parts.values()), out["client"]["mem"])

    def test_kind_of_command_line(self):
        kind = sysload._kind_of
        self.assertEqual(kind('"C:\\x\\msedgewebview2.exe" --type=gpu-process --a=b'), "GPU process")
        self.assertEqual(kind("x --type=renderer --lang=en"), "page")
        self.assertEqual(kind("x --type=utility --utility-sub-type=audio.mojom.AudioService --a"), "audio")
        self.assertEqual(kind("x --type=utility --utility-sub-type=network.mojom.NetworkService"), "network")
        self.assertEqual(kind("x --embedded-browser-webview=1"), "window")
        self.assertEqual(kind(""), "window")


if __name__ == "__main__":
    unittest.main()
