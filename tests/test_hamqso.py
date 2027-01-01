"""hamqso.py: the UDP messages as WSJT-X writes them, only the QSOs logged since AUTO UPLOAD, each once, kept on an error.
The QSOs go to a socket of this computer, never to HamQSO.

Run: python -m unittest tests.test_hamqso
"""
import os
import re
import socket
import struct
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hamlog  # noqa: E402
import hamqso  # noqa: E402


def parse(data):
    """(type, id, ADIF fields or None) of a WSJT-X message, read by the byte."""
    magic, _schema, kind, n = struct.unpack(">IIII", data[:16])
    assert magic == 0xADBCCBDA
    ident, rest = data[16:16 + n].decode(), data[16 + n:]
    if kind != 12:
        return kind, ident, None
    size = struct.unpack(">I", rest[:4])[0]
    text = rest[4:]
    assert len(text) == size
    head, body = text.split(b"<EOH>")
    fields, pos = {}, 0
    for m in iter(lambda: re.compile(rb"\s*<(\w+):(\d+)>").match(body, pos), None):
        pos = m.end() + int(m.group(2))
        fields[m.group(1).decode()] = body[m.end():pos].decode()
    assert body[pos:].strip().lower() == b"<eor>", body[pos:]
    return kind, ident, fields


class HamqsoTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx.bind(("127.0.0.1", 0))
        self.rx.settimeout(2)
        self.addCleanup(self.rx.close)
        no_wait = mock.Mock(wraps=time, sleep=lambda s: None)
        for p in (mock.patch.object(hamlog, "DB_PATH", os.path.join(d, "h.sqlite")),
                  mock.patch.object(hamlog, "CFG_PATH", os.path.join(d, "h.json")),
                  mock.patch.object(hamlog, "OWN_FT8", os.path.join(d, "ft8.adi")),
                  mock.patch.object(hamlog, "_here", lambda: ((48.69, 17.88), "JN88WQ")),
                  mock.patch.object(hamlog, "my_call", lambda: "OM0ABC"),
                  mock.patch.object(hamqso, "HOST", "127.0.0.1"),
                  mock.patch.object(hamqso, "time", no_wait)):
            p.start()
            self.addCleanup(p.stop)

    def cfg(self, **k):
        hamlog.save_cfg({**hamlog.load_cfg(), "hamqso_auto": True, "hamqso_since": int(time.time()),
                         "hamqso_port": str(self.rx.getsockname()[1]), **k})

    def log(self, call, **k):
        now = time.gmtime()
        return hamlog.save_qso({"call": call, "qso_date": time.strftime("%Y%m%d", now),
                                "time_on": time.strftime("%H%M%S", now), "band": "20m", "freq": "14.074", "mode": "FT8", **k})

    def test_messages(self):
        self.cfg()
        hamqso.test()
        self.assertEqual(parse(self.rx.recv(4096)), (0, "RADIMCOM", None))
        kind, _, f = parse(hamqso.logged_adif({"call": "OK1AA", "mode": "FT4", "qth": "Košice", "notes": "private"}))
        self.assertEqual(kind, 12)
        self.assertEqual(f, {"call": "OK1AA", "mode": "MFSK", "submode": "FT4", "qth": "Kosice", "station_callsign": "OM0ABC"})

    def test_round(self):
        self.log("OK1OLD")
        c = hamlog._db()
        c.execute("UPDATE qso SET added=added-100")                  # logged before AUTO UPLOAD: never sent
        c.commit()
        c.close()
        self.cfg()
        row = self.log("OK1AA", rst_sent="-10")
        self.log("OK1BB")
        res = hamqso.upload_round()
        self.assertEqual((res["added"], res["queued"]), (2, 0))
        got = [parse(self.rx.recv(4096))[2] for _ in range(2)]
        self.assertEqual([f["call"] for f in got], ["OK1AA", "OK1BB"])
        self.assertEqual((got[0]["rst_sent"], got[0]["station_callsign"]), ("-10", "OM0ABC"))
        hamlog.save_qso({**row, "comment": "edited"}, row["id"])     # an edit does not send it again
        self.assertEqual(hamqso.upload_round()["added"], 2)

    def test_error_keeps_the_qso(self):
        self.cfg(hamqso_port="")
        self.log("OK1AA")
        res = hamqso.upload_round()
        self.assertIn("port", res["error"])
        self.assertEqual(res["queued"], 1)
        self.cfg(hamqso_since=hamlog.load_cfg()["hamqso_since"])
        res = hamqso.upload_round()
        self.assertEqual((res["added"], res["queued"], "error" in res), (1, 0, False))

    def test_off(self):
        self.cfg(hamqso_auto=False)
        self.log("OK1AA")
        self.assertIsNone(hamqso.upload_round())


if __name__ == "__main__":
    unittest.main()
