"""Tests of closedown.py: a step that hangs or fails does not hold the others, the steps run once."""
import threading
import time
import unittest

import closedown


class CloserTest(unittest.TestCase):
    def setUp(self):
        self.ran, self.lines = [], []
        self.never = threading.Event()
        self.addCleanup(self.never.set)

    def closer(self, steps, **kw):
        return closedown.Closer(steps, log=self.lines.append, **kw)

    def step(self, name, limit=1.0):
        return name, limit, lambda: self.ran.append(name)

    def test_order_and_log(self):
        self.closer([self.step("web ports"), self.step("dongle"), self.step("rotor port")]).run()
        self.assertEqual(self.ran, ["web ports", "dongle", "rotor port"])
        self.assertEqual(len(self.lines), 4)

    def test_hung_step_is_named_and_passed(self):
        t0 = time.monotonic()
        self.closer([("rotor port", 0.3, self.never.wait), self.step("next")]).run()
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertEqual(self.ran, ["next"])
        self.assertTrue(any("rotor port NOT finished" in x for x in self.lines))

    def test_failed_step_is_logged_and_passed(self):
        def fail():
            raise OSError("gone")
        self.closer([("dongle", 1.0, fail), self.step("next")]).run()
        self.assertEqual(self.ran, ["next"])
        self.assertTrue(any("OSError: gone" in x for x in self.lines))

    def test_total_limit(self):
        t0 = time.monotonic()
        self.closer([(str(i), 5.0, self.never.wait) for i in range(3)], total_s=0.4).run()
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_runs_once_and_the_second_caller_waits(self):
        started = threading.Event()

        def slow():
            started.set()
            time.sleep(0.3)
            self.ran.append("slow")
        c = self.closer([("slow", 2.0, slow)])
        t = threading.Thread(target=c.run)
        t.start()
        started.wait(2)
        c.run()
        self.assertEqual(self.ran, ["slow"])
        t.join()


if __name__ == "__main__":
    unittest.main()
