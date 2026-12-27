"""Closing of a VFO process step by step: every step runs in its own thread with a time limit and is written to the
server log, so a driver that hangs in one step (a serial port, a dongle) cannot hold the steps after it, and the log names
it. A thread stuck in the kernel still keeps Windows from removing the process (only a reboot does), but what was closed
before it is free for the next start: so the web ports go first and the devices most likely to hang last."""
import threading
import time

TOTAL_S = 9.0            # for all steps together: the launcher ends the process by force after 10 s
MIN_STEP_S = 0.3         # a step gets at least this, also when the time is used up


class Closer:
    """run() does the steps once, also when two threads ask for it; the second one waits for the first."""

    def __init__(self, steps, total_s=TOTAL_S, log=lambda text: print(text, flush=True)):
        self.steps = steps               # [(name, limit in s, function)]
        self.total_s = total_s
        self.log = log
        self.lock = threading.Lock()
        self.done = False

    def run(self):
        with self.lock:
            if self.done:
                return
            self.done = True
            t0 = time.monotonic()
            for name, limit, fn in self.steps:
                self._step(name, limit, fn, t0)
            self.log(f"closing: done, the process ends ({time.monotonic() - t0:.2f} s)")

    def _step(self, name, limit, fn, t0):
        self.log(f"closing: {name} ({time.monotonic() - t0:.2f} s)")

        def go():
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - the other steps must still run
                self.log(f"closing: {name}: {type(e).__name__}: {e}")
        t = threading.Thread(target=go, name=f"close {name}", daemon=True)
        t.start()
        t.join(max(MIN_STEP_S, min(limit, self.total_s - (time.monotonic() - t0))))
        if t.is_alive():
            self.log(f"closing: {name} NOT finished in time, going on ({time.monotonic() - t0:.2f} s)")
