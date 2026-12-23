"""RADIMCOM community server: the relay for shared VFOs, for owners whose router cannot forward a port (CGNAT).

Both members connect out to https://<server>/relay/v1/<session> (nginx, TLS) with "Upgrade: radimcom-relay" and their own API token;
the relay joins the two connections and passes the bytes of the SpyServer protocol on. It does not read or store them.

    owner      POST /api/v1/me/relay {"vfo": "<host>/<vfo>", "listener": userid} -> {"id"}, then keeps one spare connection open:
               a 0 byte every KEEPALIVE_S, a 1 byte = a listener is there (the stream follows; the owner opens the next spare)
    listener   gets the id from the owner over the broker; its connection is answered (101) when it is joined to the spare

Only a VIP may listen through it (users.vip, switched by the admin); any member may be the owner. A session ends IDLE_S after its last use.
Limits ([relay] of config.ini): the rate of one listener, GB a month of one VIP and of all together (table relay_usage). One asyncio loop in a thread of the community server; nothing runs
for a session but its sockets.
"""
import asyncio
import json
import re
import secrets
import threading
import time

from community_core import Refused, now

IDLE_S = 600                # as long as the code of the owner's VFO (TICKET_S of spyshare.py)
KEEPALIVE_S = 20
SPARE_WAIT_S = 8            # a listener waits so long for the next spare connection of the owner
SILENT_S = 60               # samples always flow: a stream silent for so long is dead
STALL_S = 30                # data that nobody takes for so long: dead
HEAD_S = 10
SWEEP_S = 30
CHUNK = 32768
MAX_SESSIONS, MAX_OF_OWNER = 500, 32
PER_MIN = 20                # connections of one session in a minute, of each side
NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}/[A-Z]")
HEAD_RE = re.compile(r"GET /relay/v1/([0-9a-f]{32}) HTTP/1\.1")
SCHEMA = "CREATE TABLE IF NOT EXISTS relay_usage (month TEXT, userid TEXT COLLATE NOCASE, bytes INTEGER, PRIMARY KEY (month, userid))"
REASON = {400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 429: "Too Many Requests", 503: "Service Unavailable",
          504: "Gateway Timeout"}


class Session:
    def __init__(self, owner, name, listener):
        self.key = owner, name, listener
        self.id, self.owner, self.listener = secrets.token_hex(16), owner, listener
        self.used = time.monotonic()
        self.spare = None               # Spare: the waiting connection of the owner
        self.ready = asyncio.Event()    # there is one
        self.pairs = []                 # the running tasks of the listener's connections
        self.since, self.bytes = None, 0        # the listening now: time.time() of its start, samples sent
        self.marks = [(self.used, 0)] * 2       # (monotonic, bytes) of the last two sweeps: the rate on the admin page


class Spare:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.taken, self.done = asyncio.Event(), asyncio.Event()

    def dead(self):
        return self.r.at_eof() or self.r.exception() is not None or self.w.is_closing()


class Relay:
    def __init__(self, core):
        c = core.cfg["relay"]
        self.core, self.listen = core, c["listen"].strip()
        self.rate = float(c["max_kbps"]) * 125                      # bytes a second
        self.member_max, self.total_max = float(c["member_gb"]) * 1e9, float(c["total_gb"]) * 1e9
        self.max_listeners = int(c["max_listeners"])
        self.lock = threading.Lock()
        self.sessions, self.by_key = {}, {}
        self.fresh = {}                 # userid -> bytes not yet in the database
        self.loop = self.task = self.thread = None
        with core.tx() as db:
            db.execute(SCHEMA)

    @property
    def on(self):
        return self.loop is not None

    def allowed(self, u):
        """May this member (a row of users) listen through the relay?"""
        return self.on and u["status"] == "ACTIVE" and bool(u["vip"])

    # ----- the API (threads of the web server) -----

    def session(self, owner, name, listener):
        """The id of the session of this listener on this VFO, a new one when there is none."""
        if not self.on:
            raise Refused(503, "the relay is switched off")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise Refused(400, "vfo: not valid")
        if not isinstance(listener, str):
            raise Refused(400, "listener: not valid")
        u = self.core.user(listener)
        if u["status"] != "ACTIVE" or u["userid"] == owner:
            raise Refused(404, "no such userid")
        if not self.allowed(u):
            raise Refused(403, "the relay is only for members approved by the admin (VIP)")
        self.check_quota(u["userid"])
        key = owner, name, u["userid"]
        with self.lock:
            s = self.by_key.get(key)
            if s is None:
                if len(self.sessions) >= MAX_SESSIONS or sum(k[0] == owner for k in self.by_key) >= MAX_OF_OWNER:
                    raise Refused(503, "the relay is full, try again later")
                s = Session(*key)
                self.by_key[key] = self.sessions[s.id] = s
            s.used = time.monotonic()
        return s.id

    def used(self, uid=None):
        """Bytes of this month: of one VIP, or of all."""
        sql, args = "SELECT COALESCE(SUM(bytes), 0) FROM relay_usage WHERE month = ?", [now()[:7]]
        if uid:
            sql, args = sql + " AND userid = ?", args + [uid]
        with self.lock:
            fresh = self.fresh.get(uid, 0) if uid else sum(self.fresh.values())
        return self.core.rows(sql, *args)[0][0] + fresh

    def check_quota(self, uid):
        if self.used() >= self.total_max:
            raise Refused(429, "the relay has used its data of this month")
        if self.used(uid) >= self.member_max:
            raise Refused(429, "the relay data of the listener for this month is used up")

    def state(self):
        """For the admin page."""
        with self.lock:
            live = list(self.sessions.values())
        t, rows = time.monotonic(), []
        for s in live:
            on, (t0, n0) = bool(s.pairs), s.marks[0]
            rows.append({"owner": s.owner, "vfo": s.key[1], "listener": s.listener, "on": on, "ready": s.spare is not None,
                         "min": int((time.time() - s.since) / 60) if on and s.since else 0, "mb": s.bytes / 1e6 if on else 0,
                         "mbps": max(0, s.bytes - n0) * 8e-6 / max(t - t0, 1) if on else 0})
        rows.sort(key=lambda r: (not r["on"], r["listener"].lower(), r["owner"].lower(), r["vfo"]))
        return {"on": self.on, "listeners": sum(len(s.pairs) for s in live), "max": self.max_listeners, "gb": self.used() / 1e9,
                "max_gb": self.total_max / 1e9, "rows": rows}

    # ----- the loop -----

    def start(self):
        if not self.listen:
            return
        up = threading.Event()

        def run():
            try:
                asyncio.run(self._run(up))
            except asyncio.CancelledError:
                pass
            finally:
                self.loop = None
        self.thread = threading.Thread(target=run, name="relay", daemon=True)
        self.thread.start()
        up.wait(5)

    def stop(self):
        if self.loop:
            self.loop.call_soon_threadsafe(self.task.cancel)
            self.thread.join(10)

    async def _run(self, up):
        host, _, port = self.listen.rpartition(":")
        server = await asyncio.start_server(self._client, host, int(port), limit=CHUNK)
        self.port = server.sockets[0].getsockname()[1]
        self.loop, self.task = asyncio.get_running_loop(), asyncio.current_task()
        up.set()
        while True:
            await asyncio.sleep(SWEEP_S)
            try:
                await self._sweep()
            except Exception as e:  # noqa: BLE001 - e.g. the database is locked: tried again
                print(f"relay: {type(e).__name__}: {e}", flush=True)

    async def _sweep(self):
        """Saves the counted bytes; ends old sessions and those of a blocked member, of a listener who is no VIP any more or over the quota."""
        with self.lock:
            fresh, self.fresh = self.fresh, {}
            live = [s for s in self.sessions.values()]

        def work():
            if fresh:
                try:
                    with self.core.tx() as db:
                        for uid, n in fresh.items():
                            db.execute("INSERT INTO relay_usage VALUES (?, ?, ?) ON CONFLICT (month, userid) DO UPDATE SET bytes = bytes + excluded.bytes",
                                       (now()[:7], uid, n))
                except BaseException:
                    for uid, n in fresh.items():
                        self._count(uid, n)
                    raise
            bad = set()
            for s in live:
                try:
                    if not self.allowed(self.core.user(s.listener)) or self.core.user(s.owner)["status"] != "ACTIVE":
                        raise Refused(403, "not allowed")
                    if s.pairs:
                        self.check_quota(s.listener)
                except Refused:
                    bad.add(s.id)
            return bad
        bad = await asyncio.to_thread(work)
        t = time.monotonic()
        for s in live:
            s.marks = [s.marks[1], (t, s.bytes)]
            if s.id in bad or not s.pairs and t - s.used > IDLE_S:
                self._end(s)

    def _end(self, s):
        with self.lock:
            self.sessions.pop(s.id, None)
            self.by_key.pop(s.key, None)
        for t in list(s.pairs):
            t.cancel()
        if s.spare:
            s.spare.w.close()

    def _count(self, uid, n):
        with self.lock:
            self.fresh[uid] = self.fresh.get(uid, 0) + n

    # ----- a connection -----

    async def _client(self, r, w):
        try:
            try:
                s, owner = await self._enter(r)
                await (self._owner if owner else self._listener)(s, r, w)
            except Refused as e:
                body = json.dumps({"error": e.text}).encode()
                w.write(f"HTTP/1.1 {e.code} {REASON.get(e.code, 'Error')}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n"
                        "Connection: close\r\n\r\n".encode() + body)
                await asyncio.wait_for(w.drain(), HEAD_S)
        except (OSError, EOFError, asyncio.TimeoutError, asyncio.LimitOverrunError):
            pass
        finally:
            w.close()

    async def _enter(self, r):
        """The request: (session, is it the owner)."""
        head = (await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), HEAD_S)).decode("latin-1").split("\r\n")
        m = HEAD_RE.fullmatch(head[0])
        h = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in head[1:])}
        if not m or h.get("upgrade", "").lower() != "radimcom-relay":
            raise Refused(400, "not a request for the relay")
        kind, _, token = h.get("authorization", "").partition(" ")
        uid = (await asyncio.to_thread(self.core.by_token, token.strip() if kind == "Bearer" else ""))["userid"]
        s = self.sessions.get(m[1])
        if s is None or uid not in (s.owner, s.listener):
            raise Refused(404, "no such session")
        self.core.limits.take("relay", (s.id, uid), PER_MIN, 60)
        return s, uid == s.owner

    @staticmethod
    def _accept(w):
        w.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: radimcom-relay\r\nConnection: Upgrade\r\n\r\n")

    async def _owner(self, s, r, w):
        if s.spare:                                         # after a lost connection: the new one counts
            s.spare.w.close()
        me = s.spare = Spare(r, w)
        self._accept(w)
        s.ready.set()
        try:
            while not me.taken.is_set():
                try:
                    await asyncio.wait_for(me.taken.wait(), KEEPALIVE_S)
                except asyncio.TimeoutError:
                    if me.taken.is_set():                   # in the same moment
                        break
                    if me.dead() or s.spare is not me:
                        return
                    w.write(b"\0")
                    await asyncio.wait_for(w.drain(), STALL_S)
            await me.done.wait()                            # _listener uses the connection now
        finally:
            if s.spare is me:
                s.spare = None
                s.ready.clear()

    async def _take(self, s):
        """The spare connection of the owner; waits for it a while."""
        while True:
            await s.ready.wait()
            me, s.spare = s.spare, None
            s.ready.clear()
            me.taken.set()
            if not me.dead():
                return me
            me.done.set()

    async def _listener(self, s, r, w):
        await asyncio.to_thread(self.check_quota, s.listener)
        with self.lock:
            n = sum(len(x.pairs) for x in self.sessions.values())
        if n >= self.max_listeners:
            raise Refused(503, "the relay is full, try again later")
        task = asyncio.current_task()
        for t in s.pairs[:-1]:                              # a lost connection may still be here; never more than two
            t.cancel()
        if not s.pairs:
            s.since, s.bytes, s.marks = time.time(), 0, [(time.monotonic(), 0)] * 2
        s.pairs.append(task)
        own = None
        try:
            try:
                own = await asyncio.wait_for(self._take(s), SPARE_WAIT_S)
            except asyncio.TimeoutError:
                raise Refused(504, "the owner is not connected to the relay") from None
            own.w.write(b"\1")
            self._accept(w)
            ways = [asyncio.create_task(self._copy(own.r, w, s)), asyncio.create_task(self._copy(r, own.w))]
            try:
                await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in ways:
                    t.cancel()
                await asyncio.gather(*ways, return_exceptions=True)
        except asyncio.CancelledError:                      # ended by _end or by a newer connection
            pass
        finally:
            if own:
                own.w.close()
                own.done.set()
            s.pairs.remove(task)
            s.used = time.monotonic()

    async def _copy(self, r, w, s=None):
        """One way; s = the samples to the listener of this session: counted, not faster than the rate, never silent."""
        t = time.monotonic()
        while True:
            data = await asyncio.wait_for(r.read(CHUNK), SILENT_S if s else None)
            if not data:
                return
            w.write(data)
            await asyncio.wait_for(w.drain(), STALL_S)
            if s:
                s.bytes += len(data)
                self._count(s.listener, len(data))
                t = max(t, time.monotonic() - 1) + len(data) / self.rate        # a burst of one second
                if t > time.monotonic():
                    await asyncio.sleep(t - time.monotonic())
