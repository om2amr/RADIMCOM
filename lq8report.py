"""LQ8 activity to the live map of lq8.org (https://lq8.org/live/), as qFT8's "Announce LQ8 activity to the qFT8 service".

Not a report of what we hear (as PSK Reporter): the map shows the stations that TRANSMIT in LQ8, each announces itself.
After an LQ8 transmission that really went out, a small JSON goes to data.qft8.com (reports.qft8.com when that one does
not answer): callsign, 4-character grid, band, dial and audio frequency, time and slot, the program and a random number
that tells two radios of one callsign apart (new after an hour without an announcement). It is public on the map for
10 minutes, the server keeps only the newest one (https://qft8.com/privacy).

The interface is not documented; the fields and the pace are those of qFT8 3.52 (2026-12-27). RADIMCOM says its own
name in "app" and User-Agent, so the server may refuse it: then the refusal is shown and nothing more is tried until
the next announcement is due.

Pace: at once on another band, after at least 2 min on another frequency, else every 5 min (or as the server asks,
"next_s"). Nothing runs in between: one short thread per announcement.
"""
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

URLS = ("https://data.qft8.com/v1/lq8cq", "https://reports.qft8.com/v1/lq8cq")
EVERY_S, MOVED_S, INST_S, TIMEOUT_S = 300, 120, 3600, 8


def message(call, grid, band, dial_hz, offset_hz, start, app, inst, prev_band=None):
    """The announcement of one transmission that began at `start` (Unix time)."""
    d = {"v": 1, "call": call.upper(), "grid": grid[:4].upper(), "band": band, "dial_hz": int(round(dial_hz)),
         "offset_hz": int(round(offset_hz)), "mode": "LQ8", "tx_ms": int(start * 1000),
         "app": re.sub(r"[^0-9A-Za-z._+-]", "", app.replace(" ", "-"))[:32] or "0", "inst": inst,
         "seq": int((start + 1) // 15) % 2}
    if prev_band and prev_band != band:
        d["prev_band"] = prev_band
    return d


def _post(url, body, app):
    """(HTTP status, answer text); raises OSError without a connection."""
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": app})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, r.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(4096).decode("utf-8", "replace")


class Announcer:
    def __init__(self, app, log=lambda line: None, clock=time.time):
        self.app, self.log, self.clock = app, log, clock
        self.lock = threading.Lock()
        self.busy = False
        self.last = None                         # (band, dial, offset) of the last announcement
        self.tried, self.every = 0.0, EVERY_S
        self.inst = ""
        self.sent = self.failed = 0
        self.last_sent, self.error = 0.0, ""

    def due(self, band, dial_hz, offset_hz):
        if self.last is None or self.last[0] != band:
            return True
        wait = min(MOVED_S, self.every) if self.last[1:] != (dial_hz, offset_hz) else self.every
        return self.clock() - self.tried >= wait

    def transmitted(self, call, grid, band, dial_hz, offset_hz, start):
        """An LQ8 transmission went out; returns the thread when it is announced now."""
        with self.lock:
            if self.busy or not (call and grid and band) or not self.due(band, dial_hz, offset_hz):
                return None
            now = self.clock()
            if not self.inst or now - self.tried > INST_S:
                self.inst = secrets.token_hex(8)
            d = message(call, grid, band, dial_hz, offset_hz, start, self.app, self.inst, self.last and self.last[0])
            self.last, self.tried, self.busy = (band, dial_hz, offset_hz), now, True
        t = threading.Thread(target=self._send, args=(d,), name="lq8report", daemon=True)
        t.start()
        return t

    def _send(self, d):
        body, err, every = json.dumps(d).encode(), "", EVERY_S
        try:
            for url in URLS:
                try:
                    code, text = _post(url, body, d["app"].replace("-", "/", 1))
                except OSError as e:             # no connection: the other address
                    err = f"no connection ({getattr(e, 'reason', None) or type(e).__name__})"
                    continue
                try:
                    a = json.loads(text)
                except ValueError:
                    a = None
                a = a if isinstance(a, dict) else {}
                if code == 200 and a.get("ok") is True:
                    err = ""
                    n = a.get("next_s")
                    if isinstance(n, (int, float)) and 1 <= n <= 86400:
                        every = n
                    break
                err = f"refused, HTTP {code}" + (f": {str(a.get('error') or a.get('reason'))[:80]}" if a.get("error") or a.get("reason") else "")
                if code < 500:                   # the service answered no: the other address would say the same
                    break
        except Exception as e:  # noqa: BLE001 - shown to the user, never breaks the QSO
            err = f"{type(e).__name__}: {e}"[:120]
        with self.lock:
            self.busy, self.every, self.error = False, every, err
            if err:
                self.failed += 1
            else:
                self.sent += 1
                self.last_sent = time.time()
        if err:
            self.log(f"lq8.org: {d['call']} {d['band']} {d['dial_hz'] / 1e6:.3f} MHz not announced ({err})")

    def status(self):
        with self.lock:
            return {"queued": int(self.busy), "sent": self.sent, "failed": self.failed, "last_sent": self.last_sent,
                    "error": self.error}
