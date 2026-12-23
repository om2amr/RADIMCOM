"""RADIMCOM community server: one connection to the broker that follows which devices of the members are online, when a member was
last seen and the numbers of the broker ($SYS). Keeps the last state message of each device in memory only; decoded data is never
read."""
import json
import re
import time

import community_account
from community_core import now

TOP = community_account.TOP + "/"
ONLINE_S = 600                      # a station sends its state every 5 min
MAX_DEVICES = 16                    # of one account
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")


class Watch:
    def __init__(self, core):
        self.core, self.client, self.sys = core, None, {}
        self.state, self.status, self.alive = {}, {}, {}        # {userid: {host: …}}

    def start(self):
        import paho.mqtt.client as mqtt
        user, password = community_account.login()
        self.client = c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="community-server-watch")
        c.username_pw_set(user, password)
        c.on_connect = lambda c, u, f, rc, p: c.subscribe([(TOP + "+/device/+/station-state", 1), (TOP + "+/device/+/status", 1), ("$SYS/broker/#", 0)])
        c.on_message = self._message
        c.connect_async("127.0.0.1", 1884, 60)
        c.loop_start()

    def _message(self, client, userdata, m):
        try:
            self.message(m.topic, m.payload.decode("utf-8", "replace"), m.retain)
        except Exception as e:                      # one bad message must not stop the thread
            print(f"watch: {m.topic}: {type(e).__name__}: {e}", flush=True)

    @property
    def connected(self):
        return bool(self.client and self.client.is_connected())

    def message(self, topic, payload, retained):
        if topic.startswith("$SYS/broker/"):
            self.sys[topic[12:]] = payload[:100]
            return
        uid, _, host, sub = topic[len(TOP):].split("/")
        kept = self.status if sub == "status" else self.state
        if not payload:                             # cleared: the account was deleted or the device has a new name
            kept.get(uid, {}).pop(host, None)
            return
        mine = kept.setdefault(uid, {})
        if host not in mine and len(mine) >= MAX_DEVICES:
            return
        alive = self.alive.setdefault(uid, {})
        if sub == "status":
            mine[host] = payload[:20]
            if not retained:
                if payload == "online":
                    alive[host] = time.monotonic()
                self.core.seen(uid, now())
            return
        mine[host] = payload
        try:
            d = json.loads(payload)
        except ValueError:
            d = None
        d = d if isinstance(d, dict) else {}
        sw = d.get("sw")[:40] if isinstance(d.get("sw"), str) else None
        if not retained:
            alive[host] = time.monotonic()
            self.core.seen(uid, now(), sw)
        elif isinstance(d.get("ts"), str) and TS.match(d["ts"]):
            ts = d["ts"][:19] + "Z"                 # an old message after a restart: its own time, never the future
            if ts <= now():
                self.core.seen(uid, ts, sw)
                if self.status.get(uid, {}).get(host, "online") == "online":
                    alive.setdefault(host, time.monotonic())

    def devices(self, uid):
        """The devices connected now."""
        alive, t = self.alive.get(uid, {}), time.monotonic()
        return sorted(h for h, s in self.status.get(uid, {}).items() if s == "online" and t - alive.get(h, -1e9) < ONLINE_S)

    def online(self, uid):
        """"online" = a RADIMCOM is connected, "only Pi" = only a Raspberry Pi, "" = nothing."""
        up = self.devices(uid)
        return "online" if any(not h.lower().startswith("pi-") for h in up) else "only Pi" if up else ""
