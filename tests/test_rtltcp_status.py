"""REMOTE DONGLES: the state of a server while a VFO uses a source that is not a host:port (a shared VFO of a member)."""
import io
import unittest
from unittest import mock

import rtltcp


class ServerStatusSharedVfoTest(unittest.TestCase):
    def test_community_source_is_skipped(self):
        vfos = {"vfos": [{"name": "A", "driver": "rtltcp", "serial": "SDR1@192.0.2.1"},
                         {"name": "D", "driver": "spyserver", "serial": "cmty:AB1CD-1234/radimcom/C"}]}
        with mock.patch.object(rtltcp, "tcp_ping", return_value=1.0), \
                mock.patch.object(rtltcp.urllib.request, "urlopen", return_value=io.BytesIO(b'{"dongles": []}')), \
                mock.patch.object(rtltcp, "_vfo_states", return_value={}):
            out = rtltcp.server_status("192.0.2.1", vfos)
        self.assertEqual(out["vfos"], {"SDR1": ["A"]})


if __name__ == "__main__":
    unittest.main()
