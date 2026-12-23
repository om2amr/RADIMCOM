"""The relay of the community server for a shared VFO (community_vfo.py) whose port the internet does not reach: the owner and the
listener both connect out to https://<server>/relay/v1/<session> (TLS, port 443), the server joins them (server/community_relay.py).

    listener   connect(session) -> a plain socket for spyserver.py; its other end goes through the tunnel
    owner      Owner.serve(session, port): keeps one spare connection open while the session lives; a listener on it = a connection to
               the SpyServer of the VFO on this PC, and the next spare

Each tunnel is one thread (pump) that moves the bytes both ways: TLS is used by this thread only. Cost: nothing without a session;
a thread that sleeps for a waiting one.
"""
import json
import select
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from paths import data

PREFIX = "relay:"
CONNECT_S = 15              # the relay waits 8 s for the owner
QUIET_S = 60                # a spare connection: the relay sends a byte every 20 s
STALL_S = 30                # bytes that the other end does not take
BUF, CHUNK = 65536, 16384   # waiting bytes of one way; at once (a TLS record)
RETRY_S, TRIES = 5, 12      # the owner's spare connection, when the server does not answer


class TunnelError(RuntimeError):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def _account():
    with open(data("community.json"), encoding="utf-8") as f:
        c = json.load(f)
    return c["server"], c["api_token"]


def _open(sid):
    """The tunnel as a socket (TLS); TunnelError with the HTTP code, 0 = no connection."""
    try:
        server, token = _account()
        u = urlsplit(server)
        local = u.hostname in ("127.0.0.1", "localhost")
        if u.scheme != "https" and not local:
            raise ValueError("the address of the server must start with https://")
        s = socket.create_connection((u.hostname, u.port or (443 if u.scheme == "https" else 80)), timeout=CONNECT_S)
    except (OSError, ValueError, KeyError) as e:
        raise TunnelError(0, f"no connection to the relay ({e})") from None
    try:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if u.scheme == "https":
            s = ssl.create_default_context().wrap_socket(s, server_hostname=u.hostname)
        s.sendall(f"GET /relay/v1/{sid} HTTP/1.1\r\nHost: {u.hostname}\r\nUpgrade: radimcom-relay\r\nConnection: Upgrade\r\n"
                  f"Authorization: Bearer {token}\r\nUser-Agent: RADIMCOM\r\n\r\n".encode())
        head = b""
        while not head.endswith(b"\r\n\r\n"):           # byte by byte: what follows belongs to the stream
            b = s.recv(1)
            if not b or len(head) > 8000:
                raise OSError("no answer")
            head += b
        code = int(head.split(None, 2)[1])
        if code != 101:
            try:
                text = json.loads(s.recv(2000))["error"]
            except (OSError, ValueError, KeyError, TypeError):
                text = f"HTTP {code}"
            raise TunnelError(code, f"relay: {str(text)[:200]}")
        return s
    except TunnelError:
        s.close()
        raise
    except (OSError, ValueError, IndexError) as e:
        s.close()
        raise TunnelError(0, f"the relay does not answer ({e})") from None


def pump(a, b):
    """Moves the bytes between two sockets (one may be TLS) until one of them ends, then closes both."""
    out = {a: bytearray(), b: bytearray()}              # what waits for this socket
    other, moved = {a: b, b: a}, time.monotonic()
    try:
        a.setblocking(False)
        b.setblocking(False)
        while True:
            rd = [s for s in (a, b) if len(out[other[s]]) < BUF]
            wr = [s for s in (a, b) if out[s]]
            held = [s for s in rd if isinstance(s, ssl.SSLSocket) and s.pending()]         # already read from the network
            r, w, _ = select.select(rd, wr, [], 0 if held else STALL_S)
            if not wr:
                moved = time.monotonic()
            for s in set(r) | set(held):
                try:
                    d = s.recv(CHUNK)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    continue
                if not d:
                    return
                out[other[s]] += d
            for s in w:
                try:
                    n = s.send(out[s][:CHUNK])
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                    continue
                del out[s][:n]
                moved = time.monotonic()
            if time.monotonic() - moved > STALL_S:
                return
    except (OSError, ValueError):
        pass
    finally:
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass


def connect(sid):
    """The listener: a socket that speaks with the VFO of the owner."""
    tls = _open(sid)
    here, there = socket.socketpair()
    threading.Thread(target=pump, args=(tls, there), name="cmty-tunnel", daemon=True).start()
    return here


class Owner:
    """The launcher of the owner: the sessions served now."""

    def __init__(self):
        self.lock = threading.Lock()
        self.ports = {}                                 # session -> TCP port of the VFO

    def serve(self, sid, port):
        with self.lock:
            new = sid not in self.ports
            self.ports[sid] = port
        if new:
            threading.Thread(target=self._run, args=(sid,), name="cmty-relay", daemon=True).start()

    def _run(self, sid):
        bad = 0
        try:
            while bad < TRIES:
                s = None
                try:
                    s = _open(sid)
                    bad = 0
                    s.settimeout(QUIET_S)
                    b = b"\0"
                    while b == b"\0":
                        b = s.recv(1)
                    if b == b"\1":
                        threading.Thread(target=self._join, args=(s, self.ports[sid]), name="cmty-tunnel", daemon=True).start()
                        s = None
                        continue                        # the next spare at once
                except TunnelError as e:
                    if e.code in (401, 403, 404):       # the session is over
                        return
                    bad += 1
                except OSError:
                    pass
                finally:
                    if s is not None:
                        s.close()
                time.sleep(RETRY_S if bad else 1)
        finally:
            with self.lock:
                self.ports.pop(sid, None)

    @staticmethod
    def _join(s, port):
        try:
            vfo = socket.create_connection(("127.0.0.1", port), timeout=4)
            vfo.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:                                 # the sharing was switched off
            s.close()
            return
        pump(s, vfo)
