"""Community server (server/): registration with a key, the user's own account, rights on the broker, admin login (TOTP, CSRF).
The broker is a fake; no network."""
import os
import re
import sys
import tempfile
import time
import unittest
import uuid
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
import community_account as account  # noqa: E402
import community_core as core_mod  # noqa: E402
import community_server  # noqa: E402
import community_debug  # noqa: E402
from community_watch import Watch  # noqa: E402


class FakeBroker:
    def __init__(self):
        self.users, self.retained, self.n, self.decoders, self.fail = {}, [], 0, None, False

    def clients(self):
        if self.fail:
            raise ConnectionError("down")
        return ["admin", *self.users]

    def add(self, uid):
        self.users[uid] = True
        return self.new_password(uid)

    def new_password(self, uid):
        self.n += 1
        return f"pw{self.n}"

    def enable(self, uid, on):
        self.users[uid] = on

    def kick(self, uid):
        pass

    def offline(self, uid):
        pass

    def delete(self, uid):
        del self.users[uid]

    def publish_retained(self, messages):
        self.retained += messages

    def setup(self, decoders):
        self.decoders = decoders


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "config.ini")
        with open(path, "w") as f:
            f.write(f"[server]\ndata = {tmp.name}\nmqtt_host = broker.example\n")
        self.broker = FakeBroker()
        self.core = core_mod.Core(core_mod.load_config(path), self.broker)
        self.watch = Watch(self.core)
        self.debug = community_debug.Debug()
        self.debug._start = lambda: None                                     # no broker
        self.debug.ready.set()
        self.app = community_server.create_app(self.core, self.watch, self.debug)
        self.web = self.app.test_client()
        self.inst = str(uuid.uuid4())

    def form(self, **k):
        return {"userid": "Dano-1459", "nick": "Dano", "grid6": "JN88WQ", "install_id": self.inst, "email": "dano@example.org",
                "sw": "1.5", "terms": True, **k}

    def api(self, method, path, body=None, token=None, code=200):
        r = self.web.open("/api/v1/" + path, method=method, json=body, headers={"Authorization": f"Bearer {token}"} if token else {})
        self.assertEqual(r.status_code, code, r.get_data(as_text=True))
        return r.get_json()

    def member(self):
        self.api("POST", "register", self.form(), code=202)
        key, _ = self.core.issue_key("Dano-1459", "boss")
        return self.api("POST", "activate", {"userid": "Dano-1459", "install_id": self.inst, "key": key})


class Registration(Base):
    def test_whole_way(self):
        self.assertEqual(self.api("POST", "register", self.form(), code=202)["status"], "PENDING")
        self.assertEqual(self.broker.users, {})
        key, sent = self.core.issue_key("dano-1459", "boss")
        self.assertRegex(key, r"^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
        self.assertFalse(sent)
        st = self.api("GET", f"register/Dano-1459?install_id={self.inst}")
        self.assertEqual((st["status"], st["key_issued"]), ("APPROVED", True))
        a = self.api("POST", "activate", {"userid": "Dano-1459", "install_id": self.inst, "key": key.lower().replace("-", " ")})
        self.assertEqual(a["mqtt"], {"host": "broker.example", "port": 8883, "tls": True, "user": "Dano-1459", "password": "pw1"})
        self.assertEqual(self.api("GET", "me", token=a["api_token"])["status"], "ACTIVE")
        self.api("POST", "activate", {"userid": "Dano-1459", "install_id": self.inst, "key": key}, code=404)      # one use

    def test_secrets_are_not_stored(self):
        a = self.member()
        with open(self.core.path, "rb") as f:
            raw = f.read()
        for wal in (self.core.path + "-wal",):
            if os.path.exists(wal):
                with open(wal, "rb") as f:
                    raw += f.read()
        self.assertNotIn(a["api_token"].encode(), raw)
        self.assertNotIn(a["mqtt"]["password"].encode(), raw)

    def test_bad_fields(self):
        for k, v in (("nick", "a"), ("userid", "Jozo-1459"), ("userid", "Dano-14"), ("userid", "Dano/#-1459"), ("grid6", "ZZ99ZZ"),
                     ("email", "x"), ("email", "a@b.cz\nBcc: c@d.cz x"), ("install_id", "1"), ("terms", "yes"), ("note", "x" * 301), ("nick", 5)):
            with self.subTest(k=k, v=v):
                with self.assertRaises(core_mod.Refused) as e:
                    self.core.register(self.form(**{k: v}), "1.1.1.1")
                self.assertEqual(e.exception.code, 400)

    def test_taken_userid(self):
        self.api("POST", "register", self.form(), code=202)
        self.api("POST", "register", self.form(note="again"), code=202)                          # the same installation may repeat it
        other = self.form(install_id=str(uuid.uuid4()))
        self.api("POST", "register", other, code=409)
        self.api("POST", "register", {**other, "userid": "dano-1459", "nick": "dano"}, code=409)
        self.core.reject("Dano-1459", "boss", "no")
        self.assertEqual(self.api("GET", f"register/Dano-1459?install_id={self.inst}")["reason"], "no")
        self.assertEqual(self.core.register(other, "2.2.2.2")["status"], "PENDING")

    def test_limit_is_per_address_of_the_user(self):
        for n in range(7):
            r = self.web.post("/api/v1/register", json=self.form(), headers={"X-Forwarded-For": f"192.0.2.{n}"})
            self.assertEqual(r.status_code, 202)
        self.assertEqual(self.core.user("Dano-1459")["last_ip"], "192.0.2.6")

    def test_rate_limit(self):
        for _ in range(5):
            self.api("POST", "register", self.form(), code=202)
        self.api("POST", "register", self.form(), code=429)

    def test_key_attempts_and_expiry(self):
        self.api("POST", "register", self.form(), code=202)
        key, _ = self.core.issue_key("Dano-1459", "boss")
        good = {"userid": "Dano-1459", "install_id": self.inst, "key": key}
        self.api("POST", "activate", {**good, "install_id": str(uuid.uuid4())}, code=404)          # does not use up an attempt
        for left in (4, 3, 2, 1, 0):
            self.assertIn(f"{left} attempts", self.api("POST", "activate", {**good, "key": "AAAA-AAAA"}, code=403)["error"])
        self.api("POST", "activate", good, code=429)
        good["key"], _ = self.core.issue_key("Dano-1459", "boss")
        with self.core.tx() as c:
            c.execute("UPDATE keys SET expires = '2020-01-01T00:00:00Z'")
        self.api("POST", "activate", good, code=410)

    def test_broker_down_keeps_the_key(self):
        self.api("POST", "register", self.form(), code=202)
        key, _ = self.core.issue_key("Dano-1459", "boss")
        self.broker.fail = True
        self.api("POST", "activate", {"userid": "Dano-1459", "install_id": self.inst, "key": key}, code=503)
        self.broker.fail = False
        self.api("POST", "activate", {"userid": "Dano-1459", "install_id": self.inst, "key": key})

    def test_status_only_for_the_applicant(self):
        self.api("POST", "register", self.form(), code=202)
        self.api("GET", f"register/Dano-1459?install_id={uuid.uuid4()}", code=404)
        self.api("GET", "register/Dano-1459", code=400)


class OwnAccount(Base):
    def test_change_password_delete(self):
        a = self.member()
        t = a["api_token"]
        self.api("GET", "me", code=401)
        self.api("GET", "me", token="x", code=401)
        self.assertEqual(self.api("PATCH", "me", {"note": "hi", "status": "X"}, t)["note"], "hi")
        self.api("PATCH", "me", {"userid": "X-0000"}, t, code=400)
        self.assertNotEqual(self.api("POST", "me/password", token=t)["mqtt"]["password"], a["mqtt"]["password"])
        self.api("DELETE", "me", token=t)
        self.api("GET", "me", token=t, code=401)
        self.assertEqual(self.broker.users, {})
        u = self.core.user("Dano-1459")
        self.assertEqual((u["status"], u["email"], u["last_ip"], u["install_id"]), ("DELETED", None, None, None))

    def test_new_installation(self):
        old, new = self.member(), str(uuid.uuid4())
        self.api("POST", "me/reset", {"userid": "Nobody-0000", "install_id": new}, code=202)         # the same answer
        self.api("POST", "me/reset", {"userid": "Dano-1459", "install_id": new}, code=202)
        self.assertEqual(self.api("GET", f"register/Dano-1459?install_id={new}")["reset"], "PENDING")
        key, _ = self.core.issue_key("Dano-1459", "boss")
        self.api("GET", "me", token=old["api_token"])                                                # works until the activation
        a = self.api("POST", "activate", {"userid": "Dano-1459", "install_id": new, "key": key})
        self.api("GET", "me", token=old["api_token"], code=401)
        self.api("GET", "me", token=a["api_token"])

    def test_block_and_reset(self):
        t = self.member()["api_token"]
        self.core.block("Dano-1459", "boss", True)
        self.assertFalse(self.broker.users["Dano-1459"])
        self.api("GET", "me", token=t, code=403)
        with self.assertRaises(core_mod.Refused):
            self.core.issue_key("Dano-1459", "boss")                                                 # a key must not unblock
        self.core.block("Dano-1459", "boss", False)
        self.api("GET", "me", token=t)
        self.core.reset_login("Dano-1459", "boss")
        self.api("GET", "me", token=t, code=401)


class PortCheck(Base):
    def ask(self, ports, code=200):
        return self.api("POST", "me/portcheck", {"ports": ports}, token=self.token, code=code)

    def test_portcheck(self):
        import community_server
        self.token = self.member()["api_token"]
        asked = []
        self.ask([5555], code=400)                                 # a private address is never connected to
        self.web.environ_base["REMOTE_ADDR"] = "62.65.54.1"
        with mock.patch.object(community_server, "port_open", lambda ip, p: asked.append((ip, p)) or p == 5555):
            d = self.ask([5555, 5556])
            self.assertEqual(d["ip"], "62.65.54.1")
            self.assertEqual(d["ports"], {"5555": True, "5556": False})
            self.assertEqual(self.ask([]), {"ip": d["ip"], "ports": {}, "relay": False})
            self.assertEqual({a[0] for a in asked}, {d["ip"]})
            for bad in (None, "5555", [0], [70000], [True], ["5555"], list(range(1, 10))):
                self.ask(bad, code=400)
            for _ in range(58):
                self.ask([])
            self.ask([], code=429)
        self.api("POST", "me/portcheck", {"ports": []}, token="x" * 20, code=401)


class Rights(unittest.TestCase):
    @staticmethod
    def covers(rule, topic):
        """Does the rule allow the topic or the whole of the subscription? (as mosquitto_sub_matches_acl)"""
        r, t = rule.split("/"), topic.split("/")
        for i, x in enumerate(r):
            if x == "#":
                return True
            if i >= len(t) or t[i] == "#" or (x != "+" and x != t[i]):
                return False
        return len(r) == len(t)

    def test_acls(self):
        self.assertFalse([a for a in account.member_acls() if a["acltype"] == "publishClientSend" or "#" in a["topic"]])
        dano, eva = (account.member_acls() + account.user_acls(u) for u in ("Dano-1459", "Eva-0001"))

        def may(acls, kind, topic):
            return any(a["acltype"] == kind and self.covers(a["topic"], topic) for a in acls)
        pi = "radimcom/v1/community/Dano-1459/device/Pi-shack/"
        for sub in ("status", "station-state", "spot", "dec/ft8"):
            self.assertTrue(may(dano, "publishClientSend", pi + sub))
            self.assertTrue(may(eva, "publishClientReceive", pi + sub))
            self.assertTrue(may(eva, "subscribePattern", "radimcom/v1/community/+/device/+/" + sub))
            self.assertFalse(may(eva, "publishClientSend", pi + sub))
        self.assertTrue(may(dano, "publishClientSend", pi + "cmd/start"))
        self.assertTrue(may(dano, "publishClientReceive", pi + "cmd/start"))
        for sub in ("cmd/start", "cmd/ack", "dec/cw", "vfo/A/req/Ivo-0002", "vfo/A/ans/Ivo-0002"):
            for kind in ("publishClientSend", "publishClientReceive"):
                self.assertFalse(may(eva, kind, pi + sub), sub)
        for wide in ("#", "radimcom/#", "radimcom/v1/community/#", "radimcom/v1/community/Dano-1459/#", "radimcom/v1/community/+/device/+/+",
                     "radimcom/v1/community/+/device/+/cmd/#"):
            self.assertFalse(may(eva, "subscribePattern", wide), wide)
        self.assertTrue(may(eva, "publishClientReceive", account.ANNOUNCE))
        self.assertFalse(may(eva, "publishClientSend", account.ANNOUNCE))
        self.assertTrue(may(eva, "publishClientReceive", account.CONFIG))
        self.assertFalse(may(eva, "publishClientSend", account.CONFIG))
        for d in ("cw", "rtty", "pocsag", "sstv", "wefax", "dab", "dsd", "sat"):
            self.assertNotIn(d, account.DECODERS)

    def test_shared_vfo(self):
        """LISTEN: only the two see the request and the answer (community_vfo.py of RADIMCOM)."""
        dano, eva, ivo = (account.member_acls() + account.user_acls(u) for u in ("Dano-1459", "Eva-0001", "Ivo-0002"))

        def may(acls, kind, topic):
            return any(a["acltype"] == kind and self.covers(a["topic"], topic) for a in acls)
        vfo = "radimcom/v1/community/Dano-1459/device/shack/vfo/A/"
        self.assertTrue(may(eva, "publishClientSend", vfo + "req/Eva-0001"))
        self.assertTrue(may(dano, "publishClientReceive", vfo + "req/Eva-0001"))
        self.assertTrue(may(dano, "publishClientSend", vfo + "ans/Eva-0001"))
        self.assertTrue(may(eva, "publishClientReceive", vfo + "ans/Eva-0001"))
        self.assertTrue(may(dano, "subscribePattern", vfo.replace("/A/", "/+/") + "req/+"))
        self.assertTrue(may(eva, "subscribePattern", "radimcom/v1/community/+/device/+/vfo/+/ans/Eva-0001"))
        self.assertFalse(may(ivo, "publishClientSend", vfo + "req/Eva-0001"))         # not under the name of another one
        self.assertFalse(may(ivo, "publishClientSend", vfo + "ans/Eva-0001"))
        self.assertFalse(may(eva, "publishClientSend", vfo + "ans/Eva-0001"))
        for t in ("req/Eva-0001", "ans/Eva-0001"):
            self.assertFalse(may(ivo, "publishClientReceive", vfo + t))
            self.assertFalse(may(ivo, "subscribePattern", vfo + t))
        self.assertFalse(may(ivo, "subscribePattern", "radimcom/v1/community/+/device/+/vfo/+/ans/+"))

    def test_reserved(self):
        for uid in ("admin", "community-server", "sys", "a/#", "+"):
            with self.assertRaises(account.BrokerError):
                account.add(uid)


class Watching(Base):
    def test_last_seen(self):
        self.member()
        top = "radimcom/v1/community/Dano-1459/device/"
        self.watch.message(top + "radimcom/station-state", '{"ts": "2026-01-02T03:04:05.1Z", "sw": "1.5beta1"}', True)
        self.assertEqual(self.core.user("Dano-1459")["last_seen"], "2026-01-02T03:04:05Z")
        self.watch.message(top + "radimcom/station-state", '{"ts": "2999-01-02T03:04:05Z"}', True)
        self.assertEqual(self.core.user("Dano-1459")["last_seen"], "2026-01-02T03:04:05Z")
        self.assertFalse(self.watch.online("Dano-1459"))
        self.watch.message(top + "radimcom/status", "online", False)
        self.assertTrue(self.watch.online("Dano-1459"))
        self.assertGreater(self.core.user("Dano-1459")["last_seen"], "2026-01-03")
        for bad in ("[]", "{", '{"ts": 5, "sw": {}}', "5"):
            self.watch.message(top + "radimcom/station-state", bad, False)
        self.assertEqual(self.watch.online("Dano-1459"), "online")
        self.watch.message(top + "Pi-x/station-state", '{"ts": "2026-01-02T03:04:05Z"}', False)
        self.watch.message(top + "Pi-x/status", "online", False)
        self.watch.message(top + "radimcom/status", "offline", False)
        self.assertEqual(self.watch.online("Dano-1459"), "only Pi")
        self.watch.message(top + "Pi-x/status", "offline", False)
        self.assertFalse(self.watch.online("Dano-1459"))


class Admin(Base):
    def setUp(self):
        super().setUp()
        self.password, self.secret = self.core.add_admin("boss", "test")
        self.b = {"base_url": "https://localhost"}

    def csrf(self, path="/admin/login"):
        return re.search(r'name="csrf" value="([^"]+)"', self.web.get(path, **self.b).get_data(as_text=True)).group(1)

    def login(self, step=0, **k):
        code = core_mod.totp(self.secret, int(time.time()) // 30 + step)
        return self.web.post("/admin/login", data={"csrf": self.csrf(), "name": "boss", "password": self.password, "code": code, **k}, **self.b)

    def test_totp_rfc6238(self):
        self.assertEqual(core_mod.totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30), "287082")

    def test_login(self):
        self.assertEqual(self.web.get("/admin/users", **self.b).status_code, 302)
        self.assertEqual(self.login(password="x").status_code, 403)
        self.assertEqual(self.login(code="000000x").status_code, 403)
        r = self.login()
        self.assertEqual(r.status_code, 302)
        cookie = r.headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/admin"):
            self.assertIn(flag, cookie)
        self.assertEqual(self.web.get("/admin/users", **self.b).status_code, 200)
        self.web.post("/admin/logout", data={"csrf": self.csrf("/admin/")}, **self.b)
        self.assertEqual(self.login().status_code, 403)                      # the same code again

    def test_idle_and_changed_login(self):
        self.login()
        with self.web.session_transaction("/admin/", **self.b) as s:
            s["t"] -= 1801
        self.assertEqual(self.web.get("/admin/users", **self.b).status_code, 302)
        self.login(step=1)
        self.assertEqual(self.web.get("/admin/users", **self.b).status_code, 200)
        self.core.add_admin("boss", "test")
        self.assertEqual(self.web.get("/admin/users", **self.b).status_code, 302)

    def test_pages_escape_and_actions_need_csrf(self):
        self.api("POST", "register", self.form(note="<script>alert(1)</script>"), code=202)
        self.login()
        page = self.web.get("/admin/", **self.b).get_data(as_text=True)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertEqual(self.web.post("/admin/user/Dano-1459/key", **self.b).status_code, 400)
        self.assertEqual(self.core.user("Dano-1459")["status"], "PENDING")
        r = self.web.post("/admin/user/Dano-1459/key", data={"csrf": self.csrf("/admin/")}, **self.b)
        self.assertRegex(r.get_data(as_text=True), r"[A-Z2-9]{4}-[A-Z2-9]{4}")
        self.watch.message("radimcom/v1/community/Dano-1459/device/radimcom/station-state", '{"msg": "<img src=x>"}', False)
        self.assertNotIn("<img", self.web.get("/admin/user/Dano-1459", **self.b).get_data(as_text=True))
        for p in ("users?q=dano&status=APPROVED", "broker", "relay", "announce", "audit", "admins"):
            self.assertEqual(self.web.get("/admin/" + p, **self.b).status_code, 200, p)
        self.assertEqual(self.web.get("/admin/user/Nobody", **self.b).status_code, 404)

    def test_vip(self):
        """The button of the admin gives a member the relay, and takes it away."""
        self.member()
        self.login()
        for on, key, other in (1, "VIP OFF<", "VIP ON<"), (0, "VIP ON<", "VIP OFF<"):   # the key shows the state
            page = self.web.get("/admin/user/Dano-1459", **self.b).get_data(as_text=True)
            self.assertIn(key, page)
            self.assertNotIn(other, page)
            self.assertEqual('class="go" title="Is a VIP' in page, not on)   # lit while the member is a VIP
            self.web.post(f"/admin/user/Dano-1459/{'vip' if on else 'unvip'}", data={"csrf": self.csrf("/admin/user/Dano-1459")}, **self.b)
            self.assertEqual(self.core.user("Dano-1459")["vip"], on)
            self.assertEqual("VIP</b>" in self.web.get("/admin/users", **self.b).get_data(as_text=True), bool(on))

    def test_database_from_before_the_vip(self):
        self.member()
        with self.core.tx() as c:
            c.execute("ALTER TABLE users DROP COLUMN vip")
        core = core_mod.Core(self.core.cfg, self.broker)
        self.assertEqual((core.user("Dano-1459")["vip"], core.user("Dano-1459")["status"]), (0, "ACTIVE"))

    def test_decoders_and_announce(self):
        self.login()
        t = self.csrf("/admin/broker")
        self.web.post("/admin/broker/decoders", data={"csrf": t, "decoder": ["ft8", "cw"]}, **self.b)
        self.assertEqual(self.broker.decoders, ["ft8"])
        self.assertEqual(self.api("GET", "info")["decoders"], ["ft8"])
        self.web.post("/admin/announce", data={"csrf": t, "text": "Údržba"}, **self.b)
        self.assertIn("Údržba", self.broker.retained[-1][1])
        self.web.post("/admin/announce", data={"csrf": t, "text": ""}, **self.b)
        self.assertEqual(self.broker.retained[-1], ("radimcom/v1/community/sys/announce", ""))

    def test_mqtt_page(self):
        self.assertEqual(self.web.get("/admin/mqtt", **self.b).status_code, 302)
        self.login()
        top = "radimcom/v1/community/Dano-1459/device/radimcom/"
        self.debug.message(top + "status", b"online", True)
        self.debug.message(top + "dec/ft8", b'{"text": "<script>", "half": "\\ud800"}', False)

        def get(**q):
            r = self.web.get("/admin/mqtt", query_string=q, **self.b)
            self.assertEqual(r.status_code, 200)
            return r.get_data(as_text=True)
        page = get()
        self.assertIn(top + "status", page)
        self.assertIn(top + "dec/ft8", page)
        self.assertNotIn("http-equiv", page)
        self.assertNotIn("dec/ft8</a>", get(q="STATUS"))
        page = get(topic=top + "dec/ft8", live=1)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertIn('http-equiv="refresh"', page)
        self.assertIn("online", get(topic="radimcom/v1/community/+/device/+/status"))
        self.assertIn("No message yet", get(topic="a/#/b"))

    def test_mqtt_refresh_does_not_keep_the_session(self):
        self.login()
        for auto, same in (("&auto=1", True), ("", False)):
            with self.web.session_transaction("/admin/", **self.b) as s:
                s["t"] -= 600
                t = s["t"]
            self.assertEqual(self.web.get("/admin/mqtt?live=1" + auto, **self.b).status_code, 200)
            with self.web.session_transaction("/admin/", **self.b) as s:
                self.assertEqual(s["t"] == t, same)


class Debugging(unittest.TestCase):
    def test_messages(self):
        d = community_debug.Debug()
        for i in range(60):
            d.message("a/b", b"%d" % i, False)
        d.message("a/c", b"\xff\x00", True)
        d.message("a/c", b"\xff\x00", True)                       # once more after a reconnect
        d.message("a/d", b"", False)
        self.assertEqual([(t["topic"], t["n"], t["size"]) for t in d.list()], [("a/b", 60, 2), ("a/c", 1, 2), ("a/d", 1, 0)])
        m = d.messages("a/b")
        self.assertEqual((len(m), m[0]["text"], m[-1]["text"]), (50, "59", "10"))
        self.assertEqual([(x["kind"], x["text"]) for x in d.messages("a/c")], [("BINARY", "ff 00")])
        self.assertEqual(d.messages("a/#")[0]["kind"], "EMPTY")

    def test_memory_is_limited(self):
        d = community_debug.Debug()
        with mock.patch.object(community_debug, "MAX_BYTES", 10000), mock.patch.object(community_debug, "MAX_TOPICS", 5):
            d.message("quiet", b"x", False)
            for i in range(200):
                d.message(f"busy/{i % 6}", bytes(700), False)
                self.assertLessEqual(d.bytes, 10000)
            self.assertEqual(d.bytes, sum(len(m[2]) for t in d.topics.values() for m in t["kept"]))
            d.message("busy/0", bytes(20000), False)
            self.assertLessEqual(d.bytes, 10000)
            self.assertEqual((len(d.messages("quiet")), d.more), (1, True))


if __name__ == "__main__":
    unittest.main()
