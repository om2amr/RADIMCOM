"""FreeDV Reporter (https://qso.freedv.org): the stations on FreeDV now, who hears whom, and our own station (key QRV).

The protocol is docs/reporting-protocol.md of drowe67/freedv-backend (FreeDVReporter.cpp): Socket.IO 4 over one WebSocket.
There is no account; the station is in the list as long as the connection lives.

    QRV off   role "view": only the list is read, nothing about us is sent; connected only while a page shows the tab
    QRV on    role "report": callsign, locator (4 characters), program version, receive only or not; then the frequency
              (after it has rested FREQ_REST_S), transmitting, the message and the callsigns decoded with their SNR

Connected only in the FREEDV mode; leaving it takes the station off the list. An IQ file and a receiver of another station
(COMMUNITY) never report: what they hear is not heard here and now.
"""
import base64
import collections
import datetime
import json
import os
import re
import socket
import ssl
import struct
import threading
import time

HOST = "qso.freedv.org"
PROTOCOL = 2
ASK_S = 15.0              # a page that shows the list asks every 2 s; this long after the last one the list is not read any more
FREQ_REST_S = 1.0         # a frequency goes out when it has not changed for this long (not each step of the dial)
RETRY_S = (5, 10, 20, 40, 60)
MSG_MAX = 100
NO_LOC = "JJ00AA"         # latitude 0, longitude 0: the position in SETTINGS is not filled in
MAX_STATIONS = 2000
HEARD_ME_S = 1800         # "hears you" is marked for this long
QSY_S = 600               # a request to change the frequency is shown for this long
CALL_RE = re.compile(r"(?=[A-Z0-9/]{3,15}$)(?:[A-Z0-9]{1,4}/)?[A-Z0-9]{1,3}[0-9][A-Z0-9]*[A-Z](?:/[A-Z0-9]{1,4})*$")


class WebSocket:
    """A WebSocket client of the standard library only: poll() gives the text messages that have come."""

    def __init__(self, host=HOST, port=443, tls=True, path="/socket.io/?EIO=4&transport=websocket"):
        sock = socket.create_connection((host, port), timeout=15)
        try:
            if tls:
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: RADIMCOM\r\n\r\n").encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                c = sock.recv(4096)
                if not c or len(buf) > 65536:
                    raise OSError("closed during the handshake")
                buf += c
            head, rest = buf.split(b"\r\n\r\n", 1)
            line = head.split(b"\r\n")[0]
            if b" 101 " not in line + b" ":
                raise OSError(line.decode(errors="replace"))
        except BaseException:
            sock.close()
            raise
        self.sock, self.buf, self.msg = sock, bytearray(rest), b""

    def send(self, data, op=1):
        p = data.encode() if isinstance(data, str) else data
        n, m = len(p), os.urandom(4)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n))
        self.sock.settimeout(10)
        self.sock.sendall(head + m + bytes(b ^ m[i % 4] for i, b in enumerate(p)))

    def _frame(self):
        """The next whole frame of the buffer (first byte, payload) or None."""
        b = self.buf
        if len(b) < 2:
            return None
        n, at = b[1] & 127, 2
        if n > 125:
            size = 2 if n == 126 else 8
            if len(b) < 2 + size:
                return None
            n, at = int.from_bytes(b[2:2 + size], "big"), 2 + size
        if n > 8_000_000:
            raise OSError("a frame too long")
        if len(b) < at + n:
            return None
        out = b[0], bytes(b[at:at + n])
        del b[:at + n]
        return out

    def poll(self, wait):
        """The messages of the next `wait` seconds (returns with the first data)."""
        out = []
        self.sock.settimeout(wait)
        try:
            c = self.sock.recv(65536)
            if not c:
                raise OSError("closed by the server")
            self.buf += c
        except (TimeoutError, ssl.SSLWantReadError):
            pass
        while (f := self._frame()) is not None:
            op = f[0] & 15
            if op == 8:
                raise OSError("closed by the server")
            if op == 9:
                self.send(f[1], 10)
            elif op < 3:
                self.msg += f[1]
                if f[0] & 0x80:
                    out.append(self.msg.decode("utf-8", "replace"))
                    self.msg = b""
        return out

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _epoch(s):
    try:
        return round(datetime.datetime.fromisoformat(s).timestamp())
    except (TypeError, ValueError):
        return None


def _s(v, n=40):
    return v[:n] if isinstance(v, str) else ""


class Reporter:
    """dec: freedv.FreedvDecoder; cfg: the VFO's settings (freedv_qrv, freedv_msg); ident() -> (callsign, locator);
    dial() -> Hz (USB dial); version(hz) -> 1 / 2 we would send; rx_only() -> no transmitter; foreign() -> why this VFO
    must not report ("" = it may); km(lat / lon of a locator) is done with location + adsb."""

    def __init__(self, dec, cfg, save, ident, dial, version, rx_only, foreign, software, connect=WebSocket, clock=time.monotonic):
        self.dec, self.cfg, self.save = dec, cfg, save
        self.ident, self.dial, self.version, self.rx_only, self.foreign = ident, dial, version, rx_only, foreign
        self.software, self.connect, self.clock = software, connect, clock
        self.lock = threading.Lock()
        self.thread = None
        self.asked = -1e9
        self.stations = {}               # sid -> row
        self.rev = 0
        self.state, self.error = "off", ""
        self.refused, self.refused_why = None, ""      # the identity the server did not accept
        self.my_sid = ""
        self.heard = collections.deque(maxlen=20)      # rx_report to send
        self.qsy = None
        self.km = {}

    # ---------- what is wanted ----------
    @property
    def qrv(self):
        return bool(self.cfg.get("freedv_qrv"))

    def why(self):
        """Why QRV cannot report ("" = it can)."""
        call, loc = self.ident()
        if not CALL_RE.match(call.upper()):
            return "fill your callsign in SETTINGS › STATION"
        if len(loc) < 4 or loc.upper() == NO_LOC:
            return "fill your locator in SETTINGS › STATION"
        return self.foreign()

    def target(self):
        """The connection wanted now: None, ("view",) or ("report", callsign, locator, receive only)."""
        if not self.dec.enabled:
            return None
        if self.qrv and not self.why():
            call, loc = self.ident()
            t = ("report", call.upper(), loc[:4].upper(), bool(self.rx_only()))
            if t != self.refused:
                return t
        return ("view",) if self.clock() - self.asked < ASK_S else None

    def _alive(self):
        return self.dec.enabled and (self.qrv or self.clock() - self.asked < ASK_S)

    def wake(self):
        """Starts the thread when there is something to do; it ends by itself."""
        with self.lock:
            if self._alive() and self.thread is None:
                self.thread = threading.Thread(target=self._run, name="freedv-reporter", daemon=True)
                self.thread.start()

    def set(self, body):
        if "qrv" in body:
            on = bool(body["qrv"])
            if on and self.why():
                raise ValueError("QRV: " + self.why())
            self.cfg["freedv_qrv"] = on
            self.refused, self.refused_why = None, ""
        if "message" in body:
            self.cfg["freedv_msg"] = " ".join(str(body["message"]).split())[:MSG_MAX]
        self.save()
        self.wake()

    def on_heard(self, call, v, snr):
        """From the decoder: a callsign was received (at once in V2, and with the middle SNR at the end of the over)."""
        if self.qrv and CALL_RE.match(call.upper()):
            self.heard.append((self.clock(), call.upper(), v, round(snr)))

    # ---------- the connection ----------
    def _run(self):
        fails = 0
        while True:
            with self.lock:
                if not self._alive():
                    self.thread = None
                    self._off()
                    return
            t = self.target()
            if t is None:
                self._off()
                time.sleep(0.5)
                continue
            try:
                self.state = "connecting"
                self._session(t)
                fails = 0
            except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
                if self.state == "connected":
                    fails = 0
                self.error, self.state = str(e) or type(e).__name__, "retry"
                until = self.clock() + RETRY_S[min(fails, len(RETRY_S) - 1)]
                fails += 1
                while self.clock() < until and self.target() == t:
                    time.sleep(0.2)
            self._drop()

    def _off(self):
        self.state, self.error = "off", ""

    def _drop(self):
        self.stations.clear()
        self.my_sid = ""
        self.rev += 1

    def _session(self, t):
        ws = self.connect()
        try:
            limit, last = 30.0, self.clock()
            sent, rest = {}, [None, 0.0]
            while self.target() == t:
                for p in ws.poll(0.25):
                    last = self.clock()
                    if p[:1] == "0":
                        d = json.loads(p[1:])
                        limit = (d.get("pingInterval", 25000) + d.get("pingTimeout", 20000)) / 1000 + 5
                        ws.send("40" + json.dumps(self._auth(t)))
                    elif p[:1] == "2":
                        ws.send("3")
                    elif p[:2] == "40":
                        self.my_sid = str(json.loads(p[2:] or "{}").get("sid", ""))
                    elif p[:2] == "44":
                        why = json.loads(p[2:] or "{}")
                        why = why.get("message") if isinstance(why, dict) else why
                        if t[0] == "report":       # as the reference: only the list from now on, until QRV is pressed again
                            self.refused = t
                        why = f"the server refused {t[1] if len(t) > 1 else 'the connection'}: {_s(why, 100) or 'no reason given'}"
                        self.refused_why = why if self.refused else ""
                        raise OSError(why)
                    elif p[:2] == "42":
                        e = json.loads(p[2:])
                        for x in (e[1] if e[0] == "bulk_update" else [e]):
                            self._event(x[0], x[1] if len(x) > 1 else None)
                if self.clock() - last > limit:
                    raise OSError("no answer from the server")
                if t[0] == "report" and self.state == "connected":
                    self._push(ws, sent, rest)
        finally:
            ws.close()

    def _auth(self, t):
        d = {"role": t[0], "protocol_version": PROTOCOL}
        if t[0] == "report":
            d.update(callsign=t[1], grid_square=t[2], version=self.software, rx_only=t[3], os="Windows")
        return d

    def _now(self):
        """(dial Hz, sideband), (mode, transmitting): as the station's radio shows it (V1 in LSB: 3 kHz higher)."""
        import freedv
        hz, tx = round(self.dial()), self.dec.tx
        v = tx["v"] if tx else self.version(hz)
        lsb = v == 1 and freedv.v1_lsb(hz)
        return (hz + 2 * int(freedv.MID_HZ) if lsb else hz, "LSB" if lsb else "USB"), (f"RADEV{v}", bool(tx))

    def _push(self, ws, sent, rest):
        """Sends what has changed since the last time."""
        def emit(name, **d):
            ws.send("42" + json.dumps([name, d], ensure_ascii=False))
        freq, mode = self._now()
        now = self.clock()
        if rest[0] != freq:
            rest[:] = [freq, now]
        if sent.get("freq") != freq and (mode[1] or "freq" not in sent or now - rest[1] >= FREQ_REST_S):
            sent["freq"] = freq
            emit("freq_change", freq=freq[0], sideband=freq[1])
        if sent.get("mode") != mode:
            sent["mode"] = mode
            emit("tx_report", mode=mode[0], transmitting=mode[1])
        msg = self.cfg.get("freedv_msg") or ""
        if sent.get("msg", "") != msg:
            sent["msg"] = msg
            emit("message_update", message=msg)
        while self.heard:
            t, call, v, snr = self.heard.popleft()
            if now - t < 60:             # an old one (no connection meanwhile) would be false now
                emit("rx_report", callsign=call, mode=f"RADEV{v}", snr=snr)

    # ---------- the list ----------
    def _event(self, name, d):
        if name == "connection_successful":
            self.state, self.error = "connected", ""
            self.rev += 1
            return
        if not isinstance(d, dict):
            return
        if name == "qsy_request":
            if isinstance(d.get("frequency"), int):
                self.qsy = {"call": _s(d.get("callsign"), 15), "freq": d["frequency"], "sb": _s(d.get("sideband"), 3),
                            "msg": _s(d.get("message"), 100), "t": round(time.time())}
            return
        sid = d.get("sid")
        if not isinstance(sid, str) or name not in ("new_connection", "remove_connection", "freq_change", "tx_report",
                                                     "rx_report", "message_update"):
            return
        if name == "remove_connection":
            if self.stations.pop(sid, None):
                self.rev += 1
            return
        r = self.stations.get(sid)
        if name == "new_connection":
            if not d.get("callsign") or len(self.stations) >= MAX_STATIONS:
                return                   # one that only looks
            loc = _s(d.get("grid_square"), 8)
            r = self.stations[sid] = {"id": sid, "call": _s(d["callsign"], 15).upper(), "loc": loc, "km": self._km(loc),
                                      "ver": _s(d.get("version")), "rx_only": bool(d.get("rx_only")), "freq": 0, "sb": "", "mode": "",
                                      "tx": False, "last_tx": None, "msg": "", "h": "", "h_v": "", "h_snr": None, "h_t": None}
        if r is None:
            return
        r["t"] = _epoch(d.get("last_update")) or round(time.time())
        if name == "freq_change":
            r["freq"], r["sb"] = d["freq"] if isinstance(d.get("freq"), int) else 0, _s(d.get("sideband"), 3)
        elif name == "tx_report":
            r["mode"], r["tx"], r["last_tx"] = _s(d.get("mode"), 12), d.get("transmitting") is True, _epoch(d.get("last_tx"))
        elif name == "message_update":
            r["msg"] = _s(d.get("message"), 200)
        elif name == "rx_report":
            snr = d.get("snr")
            r["h"], r["h_v"], r["h_t"] = _s(d.get("callsign"), 15).upper(), _s(d.get("mode"), 12), r["t"]
            r["h_snr"] = snr if isinstance(snr, (int, float)) and r["h_v"] else None
        self.rev += 1

    def _km(self, loc):
        """Distance of a locator from the station, None when one of them is not known."""
        import location
        from adsb import distance_km
        key = (loc, self.ident()[1])
        if key not in self.km:
            try:
                if key[1].upper() == NO_LOC:
                    raise ValueError
                self.km[key] = round(distance_km(*location.locator_to_latlon(key[1]), *location.locator_to_latlon(loc)))
            except ValueError:
                self.km[key] = None
        return self.km[key]

    def info(self, rev=-1):
        """For the page: the list only when it is not the one the page has (rev)."""
        why, now, my = self.why(), time.time(), self.ident()[0].upper()
        q = self.qsy if self.qsy and now - self.qsy["t"] < QSY_S else None
        out = {"rev": self.rev, "qrv": self.qrv, "msg": self.cfg.get("freedv_msg") or "", "why": why, "error": self.refused_why or self.error,
               "state": self.state, "reporting": self.state == "connected" and self.qrv and not why and self.target() is not None
               and self.target()[0] == "report", "qsy": q}
        if rev != self.rev:
            rows = []
            for r in list(self.stations.values()):
                me = bool(my) and r["h"] == my and now - (r["h_t"] or 0) < HEARD_ME_S
                rows.append(dict(r, own=r["id"] == self.my_sid, me=me))
            out["stations"] = rows
        return out


def register(app, rep, same_host):
    """/api/freedv/reporter: GET ?rev=N = the state and the stations; POST {qrv} / {message}."""
    from flask import jsonify, request

    @app.route("/api/freedv/reporter", methods=["GET", "POST"])
    def api_freedv_reporter():
        if request.method == "POST":
            if not same_host(request):
                return jsonify(error="refused: another page"), 403
            try:
                rep.set(request.get_json(force=True, silent=True) or {})
            except ValueError as e:
                return jsonify(error=str(e)), 400
        rep.asked = rep.clock()
        rep.wake()
        return jsonify(rep.info(request.args.get("rev", -1, type=int)))
