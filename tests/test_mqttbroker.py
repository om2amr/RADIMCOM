"""The built-in MQTT broker (mqttbroker.py): retained messages, a client that does not read, foreign web pages."""
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mqttbroker as mb  # noqa: E402
import mqttsetup  # noqa: E402


def connect(port, cid):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(mb._packet(0x10, mb._str("MQTT") + bytes([4, 2, 0, 0]) + mb._str(cid)))
    assert s.recv(4) == bytes([0x20, 2, 0, 0])
    return s


def subscribe(s, flt):
    s.sendall(mb._packet(0x82, bytes([0, 1]) + mb._str(flt) + bytes([0])))


class BrokerTest(unittest.TestCase):
    def setUp(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        c = {"on": True, "port": self.port, "user": "", "password": "", "lan": False}
        p = mock.patch.object(mb, "_run_cfg", c)
        p.start()
        self.addCleanup(p.stop)
        ready = threading.Event()
        t = threading.Thread(target=mb._run, args=(c, ready), daemon=True)
        t.start()
        ready.wait(5)
        self.addCleanup(lambda: (mb._loop.call_soon_threadsafe(mb._loop.stop), t.join(5), mb._retained.clear()))

    def test_many_retained_reach_a_reading_client(self):
        pub = connect(self.port, "pub")
        for i in range(24):                                     # 12 MiB, more than MAX_BACKLOG
            pub.sendall(mb._pub_packet(f"r/{i}", bytes(512 * 1024), 0, True))
        sub = connect(self.port, "sub")
        time.sleep(0.5)
        subscribe(sub, "r/#")
        got = 0
        while got < 24 * 512 * 1024:
            b = sub.recv(1 << 16)
            self.assertTrue(b, "the broker closed a client that reads")
            got += len(b)
        sub.close()
        pub.close()

    def test_client_that_does_not_read_is_dropped(self):
        sub = connect(self.port, "sleeper")
        subscribe(sub, "x/#")
        pub = connect(self.port, "pub")
        time.sleep(0.2)
        for i in range(60):
            pub.sendall(mb._pub_packet("x/1", bytes(512 * 1024), 0, False))
        for _ in range(100):
            if not any(c.id == "sleeper" for c in list(mb._clients.values())):
                break
            time.sleep(0.1)
        self.assertEqual([c.id for c in list(mb._clients.values())], ["pub"])
        sub.close()
        pub.close()


class SetupTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        with mock.patch.object(mqttsetup, "apply"):
            mqttsetup.register(app)
        self.web = app.test_client()

    def test_local_broker_needs_a_password(self):
        with mock.patch.object(mqttsetup.stn, "load_cfg", lambda: {}), mock.patch.object(mqttsetup.stn, "save_part") as save:
            for body in ({"mode": "local"}, {"mode": "local", "user": "u"}, {"mode": "local", "password": "p"}):
                r = self.web.post("/api/mqtt/setup", json=body)
                self.assertEqual(r.status_code, 400)
                self.assertIn("password", r.get_json()["error"])
        save.assert_not_called()

    def test_open_broker_does_not_start(self):
        c = {"on": True, "port": 1, "user": "", "password": "", "lan": True}
        with mock.patch.object(mb, "cfg", lambda: c), mock.patch.object(mb.threading, "Thread") as thread:
            mb.apply()
        thread.assert_not_called()
        self.assertEqual(mb._state["status"], "error")
        mb._state.update(status="off", error="")

    def test_foreign_page_is_refused(self):
        with mock.patch.object(mqttsetup, "set_setup") as setup:
            r = self.web.post("/api/mqtt/setup", json={"mode": "local"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        setup.assert_not_called()

    def test_installed_without_the_broker(self):
        on = {"broker": {"on": True}}
        with mock.patch.object(mqttsetup, "_broker", lambda: None), mock.patch.object(mqttsetup.stn, "load_cfg", lambda: on):
            self.assertFalse(mqttsetup.state()["installed"])
            self.assertEqual(mqttsetup.setup_state()["mode"], "remote")
            r = self.web.post("/api/mqtt/setup", json={"mode": "local"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("not installed", r.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
