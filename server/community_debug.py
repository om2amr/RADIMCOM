"""RADIMCOM community server: the messages of the broker for the admin page MQTT.

Reads every topic of the broker, but only while somebody looks at the page: the connection starts with the first view and ends
IDLE_S after the last one. The messages are kept in memory only and are gone with the connection.
"""
import json
import threading
import time
from collections import deque

import community_account

IDLE_S = 300
MAX_TOPICS = 3000
MAX_MESSAGES = 50                   # of one topic
MAX_BYTES = 16 * 1024 * 1024        # of all kept messages together


class Debug:
    def __init__(self, port=1884):
        self.port, self.client, self.lock = port, None, threading.Lock()
        self.clear()

    def clear(self):
        self.topics, self.bytes, self.more, self.used = {}, 0, False, time.monotonic()
        self.ready = threading.Event()

    def touch(self):
        """A page is being looked at. The first view waits a moment for the stored messages, so that the list is not empty."""
        with self.lock:
            self.used = time.monotonic()
            first = self.client is None
            if first:
                self._start()
            ready = self.ready
        if first and ready.wait(2):
            time.sleep(0.3)

    def _start(self):
        import paho.mqtt.client as mqtt
        user, password = community_account.login()
        self.clear()
        self.client = c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="community-server-debug")
        c.username_pw_set(user, password)
        c.on_connect = lambda c, u, f, rc, p: c.subscribe("#")          # without the topics of the broker itself ($SYS, $CONTROL)
        c.on_subscribe = lambda *a: self.ready.set()
        c.on_message = lambda c, u, m: self.message(m.topic, m.payload, m.retain)
        c.connect_async("127.0.0.1", self.port, 60)
        c.loop_start()
        self._later(IDLE_S)

    def _later(self, seconds):
        t = threading.Timer(seconds, self._idle)
        t.daemon = True
        t.start()

    def _idle(self):
        left = self.used + IDLE_S - time.monotonic()
        if left > 0:
            self._later(left + 1)
        else:
            self.stop()

    def stop(self):
        with self.lock:
            c, self.client = self.client, None
            self.clear()
        if c:                                       # outside the lock: the network thread may be waiting for it
            c.on_message = None
            c.disconnect()
            c.loop_stop()

    @property
    def connected(self):
        c = self.client
        return bool(c and c.is_connected())

    def message(self, topic, payload, stored):
        with self.lock:
            t = self.topics.get(topic)
            if t is None:
                if len(self.topics) >= MAX_TOPICS:
                    self.more = True
                    return
                t = self.topics[topic] = {"n": 0, "bytes": 0, "kept": deque()}
            kept = t["kept"]
            if stored and kept and kept[-1][2] == payload:
                return                              # the same stored message again after a reconnect
            t["n"] += 1
            kept.append((time.time(), stored, payload))
            self._size(t, len(payload))
            if len(kept) > MAX_MESSAGES:
                self._size(t, -len(kept.popleft()[2]))
            while self.bytes > MAX_BYTES:           # the topic that needs most memory loses the older half of its messages
                name, big = max(self.topics.items(), key=lambda x: x[1]["bytes"])
                for _ in range((len(big["kept"]) + 1) // 2):
                    self._size(big, -len(big["kept"].popleft()[2]))
                if not big["kept"]:
                    del self.topics[name]

    def _size(self, t, n):
        t["bytes"] += n
        self.bytes += n

    def list(self, q=""):
        """The topics with q in the name: [{topic, n, ts, stored, size}]; ts, stored and size are of the last message."""
        q = q.lower()
        with self.lock:
            rows = [(name, t["n"], t["kept"][-1]) for name, t in self.topics.items() if q in name.lower()]
        return [{"topic": name, "n": n, "ts": m[0], "stored": m[1], "size": len(m[2])} for name, n, m in sorted(rows)]

    def messages(self, flt):
        """The last messages of a topic or of a filter with + and #, newest first: [{topic, ts, stored, size, kind, text}]."""
        from paho.mqtt.client import topic_matches_sub
        with self.lock:
            if flt in self.topics:
                found = [(m, flt) for m in self.topics[flt]["kept"]]
            else:
                found = [(m, name) for name, t in self.topics.items() if topic_matches_sub(flt, name) for m in t["kept"]]
        found.sort(key=lambda x: x[0][0], reverse=True)
        return [{"topic": name, "ts": ts, "stored": stored, "size": len(p), **dict(zip(("kind", "text"), readable(p)))}
                for (ts, stored, p), name in found[:MAX_MESSAGES]]


def readable(payload):
    """(kind, text) of a message: JSON is indented, bytes that are not UTF-8 are shown in hex."""
    if not payload:
        return "EMPTY", ""
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return "BINARY", payload[:2000].hex(" ")
    try:
        d = json.loads(text)
    except (ValueError, RecursionError):
        return "TEXT", text
    if not isinstance(d, (dict, list)):
        return "TEXT", text
    # half of a surrogate pair (\ud800) is valid in JSON, but not in a web page
    return "JSON", json.dumps(d, indent=1, ensure_ascii=False).encode("utf-8", "replace").decode()
