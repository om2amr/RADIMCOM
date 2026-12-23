"""POWER of a Pi (pi_mqtt.py): the socket is never cut on a guess, SWITCH ON cancels a shutdown, foreign pages are refused."""
import os
import sys
import unittest
from unittest import mock

from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pi_mqtt  # noqa: E402
import rtltcp  # noqa: E402


class PowerTest(unittest.TestCase):
    CFG = {"topic": "t/set", "on": "ON", "off": "OFF", "delay_s": 0}

    def setUp(self):
        app = Flask(__name__)
        pi_mqtt._power_api(app)
        self.web = app.test_client()
        self.sent, self.threads = [], []
        for p in (mock.patch.object(pi_mqtt, "_power_cfg", lambda h: self.CFG),
                  mock.patch.object(pi_mqtt, "command", lambda h, c: None),
                  mock.patch.object(pi_mqtt, "_ping", lambda h: False),
                  mock.patch.object(rtltcp, "tcp_ping", lambda *a, **k: None),
                  mock.patch.object(rtltcp, "server_power", lambda s, a: {"error": "timed out"}),
                  mock.patch.object(pi_mqtt.mqtt, "state", lambda: {"status": "connected"}),
                  mock.patch.object(pi_mqtt.mqtt, "publish", lambda t, v: self.sent.append(v) or True),
                  mock.patch.object(pi_mqtt.threading, "Thread", lambda **k: self.threads.append(k) or mock.Mock()),
                  mock.patch.dict(pi_mqtt._jobs, clear=True), mock.patch.dict(pi_mqtt._gen, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def press(self, **body):
        return self.web.post("/api/pimqtt/power", json=dict(server="10.0.0.5", **body))

    def test_silent_pi_is_cut_only_when_confirmed(self):
        r = self.press(action="off")
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.get_json()["unreachable"])
        self.assertEqual((self.sent, self.threads), ([], []))
        self.assertEqual(self.press(action="off", force=True).status_code, 200)
        self.assertEqual(self.threads[0]["target"], pi_mqtt._off_job)

    def test_switch_on_cancels_the_shutdown(self):
        gen = pi_mqtt._new_run("10.0.0.5")
        pi_mqtt._job("10.0.0.5", state="delay")
        self.press(action="on")
        self.assertEqual(self.threads[0]["target"], pi_mqtt._restart_job)
        pi_mqtt._off_job("10.0.0.5", self.CFG, False, gen)        # the old shutdown: no OFF any more
        self.assertEqual(self.sent, ["ON"])

    def test_restart_without_mqtt_ends_in_an_error(self):
        """A lost MQTT connection must not leave the dialog at "restarting"; a newer key press keeps its own state."""
        for fail_at, text in ((0, "halted"), (1, "socket is OFF")):
            sent = []
            with mock.patch.object(pi_mqtt, "_wait_down", lambda h, g: True), \
                    mock.patch.object(pi_mqtt.time, "sleep", lambda s: None), \
                    mock.patch.object(pi_mqtt.mqtt, "publish", lambda t, v: sent.append(v) or len(sent) <= fail_at):
                pi_mqtt._restart_job("10.0.0.5", self.CFG, pi_mqtt._new_run("10.0.0.5"))
            self.assertEqual(pi_mqtt._jobs["10.0.0.5"]["state"], "error")
            self.assertIn(text, pi_mqtt._jobs["10.0.0.5"]["msg"])

    def test_foreign_page_is_refused(self):
        r = self.web.post("/api/pimqtt/power", json={"server": "10.0.0.5", "action": "off", "force": True},
                          headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
