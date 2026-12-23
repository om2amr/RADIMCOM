"""RADIMCOM community server: configuration, database (SQLite), registration and the life of an account.

No web code here: community_server.py (API, command line) and community_admin.py (admin pages) call the same functions.
An application goes PENDING -> APPROVED (the admin issued a key) -> ACTIVE (the user entered the key; the broker account
exists). An ACTIVE account can be BLOCKED; REJECTED and DELETED userids can be registered again.
"""
import collections
import configparser
import contextlib
import datetime
import hashlib
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import threading
import time
import uuid
from email.message import EmailMessage

from werkzeug.security import check_password_hash, generate_password_hash

import community_account

KEY_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"         # 32 characters, without I, O, 0, 1
KEY_DAYS, KEY_ATTEMPTS = 7, 5
MAX_PENDING = 200
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    userid TEXT PRIMARY KEY COLLATE NOCASE, nick TEXT, grid6 TEXT, email TEXT, install_id TEXT, callsign INTEGER DEFAULT 0,
    note TEXT DEFAULT '', status TEXT NOT NULL, reason TEXT DEFAULT '', admin_note TEXT DEFAULT '', created TEXT,
    approved_at TEXT, approved_by TEXT, api_token_hash TEXT, last_seen TEXT, last_ip TEXT, sw TEXT,
    reset_install_id TEXT, reset_at TEXT, reset_ip TEXT, vip INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS users_token ON users (api_token_hash);
CREATE TABLE IF NOT EXISTS keys (
    userid TEXT PRIMARY KEY COLLATE NOCASE, install_id TEXT, key_hash TEXT, expires TEXT, attempts INTEGER DEFAULT 0, used_at TEXT);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, ts TEXT, who TEXT, action TEXT, userid TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS admins (
    name TEXT PRIMARY KEY COLLATE NOCASE, password_hash TEXT, totp_secret TEXT, totp_step INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT);
"""


class Refused(Exception):
    """A request that cannot be done: HTTP code and a text for the user."""
    def __init__(self, code, text):
        super().__init__(text)
        self.code, self.text = code, text


def now(days=0):
    t = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def load_config(path):
    c = configparser.ConfigParser(interpolation=None)
    c.read_dict({"server": {"listen": "127.0.0.1:8020", "data": "/var/lib/community-server", "mqtt_host": "", "mqtt_port": "8883",
                            "admin_ips": ""},
                 "relay": {"listen": "", "max_kbps": "3500", "member_gb": "20", "total_gb": "80", "max_listeners": "20"},
                 "mail": {"host": "", "port": "587", "user": "", "password": "", "from": "", "admins": ""}})
    with open(path, encoding="utf-8") as f:
        c.read_file(f)
    return c


class Limits:
    """At most n requests of one address in a time window, in memory."""
    def __init__(self):
        self.lock, self.seen = threading.Lock(), {}

    def take(self, what, ip, n, seconds):
        t = time.monotonic()
        with self.lock:
            if len(self.seen) > 10000:
                self.seen = {k: q for k, q in self.seen.items() if q and t - q[-1] < 3600}
            q = self.seen.setdefault((what, ip), collections.deque())
            while q and t - q[0] >= seconds:
                q.popleft()
            if len(q) >= n:
                raise Refused(429, "too many requests, try again later")
            q.append(t)


def text(d, name, limit, pattern=None, default=None):
    """A checked text field of a request."""
    v = d.get(name, default)
    if not isinstance(v, str):
        raise Refused(400, f"{name}: missing")
    v = "".join(c for c in v if c.isprintable()).strip()
    if len(v) > limit or (pattern and not re.fullmatch(pattern, v)):
        raise Refused(400, f"{name}: not valid")
    return v


EMAIL = r"[^@\s,;<>\"]{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,24}"


def install_id(d):
    try:
        return str(uuid.UUID(d.get("install_id")))
    except (TypeError, ValueError, AttributeError):
        raise Refused(400, "install_id: not valid")


class Core:
    def __init__(self, cfg, broker=community_account):
        self.cfg, self.broker, self.limits = cfg, broker, Limits()
        self.data = cfg["server"]["data"]
        self.path = os.path.join(self.data, "community.db")
        with contextlib.closing(sqlite3.connect(self.path)) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            if "vip" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]:        # a database made before 2026-12-20
                c.execute("ALTER TABLE users ADD COLUMN vip INTEGER DEFAULT 0")

    # ---- database ----
    @contextlib.contextmanager
    def tx(self):
        """One write transaction; an exception takes everything back."""
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    def rows(self, sql, *args):
        with contextlib.closing(sqlite3.connect(self.path, timeout=10)) as c:
            c.row_factory = sqlite3.Row
            return c.execute(sql, args).fetchall()

    def user(self, uid):
        r = self.rows("SELECT * FROM users WHERE userid = ?", uid)
        if not r:
            raise Refused(404, "no such userid")
        return r[0]

    @staticmethod
    def _audit(c, who, action, uid="", detail=""):
        c.execute("INSERT INTO audit (ts, who, action, userid, detail) VALUES (?, ?, ?, ?, ?)", (now(), who, action, uid, detail))

    def audit(self, who, action, uid="", detail=""):
        with self.tx() as c:
            self._audit(c, who, action, uid, detail)

    # ---- e-mail (optional) ----
    @property
    def mail_on(self):
        return bool(self.cfg["mail"]["host"] and self.cfg["mail"]["from"])

    def mail(self, to, subject, body):
        """Sends in a thread; False = e-mail is not set up."""
        if not self.mail_on or not to:
            return False
        threading.Thread(target=self._mail, args=(to, subject, body), daemon=True).start()
        return True

    def _mail(self, to, subject, body):
        m = self.cfg["mail"]
        try:
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = m["from"], to, subject
            msg.set_content(body)
            port = int(m["port"])
            tls = ssl.create_default_context()
            if port == 465:
                s = smtplib.SMTP_SSL(m["host"], port, timeout=30, context=tls)
            else:
                s = smtplib.SMTP(m["host"], port, timeout=30)
            with s:
                if port != 465:
                    s.starttls(context=tls)
                if m["user"]:
                    s.login(m["user"], m["password"])
                s.send_message(msg)
        except Exception as e:
            self.audit("system", "e-mail failed", "", f"{subject}: {type(e).__name__}")

    # ---- registration (called by RADIMCOM) ----
    def register(self, d, ip):
        nick = text(d, "nick", 16, r"[A-Za-z0-9_]{2,16}")
        uid = text(d, "userid", 21, r"[A-Za-z0-9_]{2,16}-[0-9]{4}")
        if uid[:-5] != nick:
            raise Refused(400, "userid: does not belong to the nick")
        grid = text(d, "grid6", 6, r"[A-Ra-r]{2}[0-9]{2}[A-Xa-x]{2}").upper()
        email = text(d, "email", 254, EMAIL)
        note, sw, inst = text(d, "note", 300, default=""), text(d, "sw", 40, default=""), install_id(d)
        if d.get("terms") is not True:
            raise Refused(400, "terms: must be accepted")
        with self.tx() as c:
            old = c.execute("SELECT * FROM users WHERE userid = ?", (uid,)).fetchone()
            if old and old["status"] not in ("REJECTED", "DELETED") and not (
                    old["status"] == "PENDING" and old["install_id"] == inst):
                raise Refused(409, "userid already exists")
            if not old and c.execute("SELECT COUNT(*) FROM users WHERE status = 'PENDING'").fetchone()[0] >= MAX_PENDING:
                raise Refused(503, "too many applications are waiting, try again later")
            c.execute("DELETE FROM users WHERE userid = ?", (uid,))
            c.execute("DELETE FROM keys WHERE userid = ?", (uid,))
            c.execute("INSERT INTO users (userid, nick, grid6, email, install_id, callsign, note, status, created, last_ip, sw) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?)",
                      (uid, nick, grid, email, inst, int(d.get("callsign") is True), note, now(), ip, sw))
            self._audit(c, uid, "registered", uid)
        if not (old and old["status"] == "PENDING"):
            self.mail(self.cfg["mail"]["admins"], f"RADIMCOM community: new application {uid}",
                      f"Userid: {uid}\nLocator: {grid}\nE-mail: {email}\nNote: {note}\n\nApprove or reject it in the admin pages.")
        return {"userid": uid, "status": "PENDING"}

    def status(self, uid, d):
        inst = install_id(d)
        u = self.user(uid)
        key = self.rows("SELECT * FROM keys WHERE userid = ? AND install_id = ? AND used_at IS NULL AND expires > ?", uid, inst, now())
        if inst not in (u["install_id"], u["reset_install_id"]):
            raise Refused(404, "no such userid")             # the same answer as for an unknown one
        r = {"userid": u["userid"], "status": u["status"], "key_issued": bool(key)}
        if u["status"] == "REJECTED":
            r["reason"] = u["reason"]
        if u["status"] == "ACTIVE" and u["reset_install_id"] == inst:
            r["reset"] = "APPROVED" if key else "PENDING"
        return r

    def activate(self, d, ip):
        uid, inst = text(d, "userid", 21), install_id(d)
        given = re.sub(r"[^A-Z0-9]", "", text(d, "key", 20).upper())
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ?", (uid,)).fetchone()
            k = c.execute("SELECT * FROM keys WHERE userid = ? AND install_id = ? AND used_at IS NULL", (uid, inst)).fetchone()
            if not u or not k or u["status"] not in ("APPROVED", "ACTIVE"):
                raise Refused(404, "no key was issued for this installation")
            if k["expires"] <= now():
                raise Refused(410, "the key has expired, ask for a new one")
            if k["attempts"] >= KEY_ATTEMPTS:
                raise Refused(429, "too many attempts, ask for a new key")
            good = check_password_hash(k["key_hash"], given)
            if good:
                uid = u["userid"]
                password, token = self._account(uid), secrets.token_urlsafe(32)
                c.execute("UPDATE keys SET used_at = ? WHERE userid = ?", (now(), uid))
                c.execute("UPDATE users SET status = 'ACTIVE', install_id = ?, api_token_hash = ?, last_ip = ?, "
                          "reset_install_id = NULL, reset_at = NULL, reset_ip = NULL WHERE userid = ?", (inst, sha(token), ip, uid))
                self._audit(c, uid, "activated", uid)
            else:
                c.execute("UPDATE keys SET attempts = attempts + 1 WHERE userid = ?", (uid,))
        if not good:
            raise Refused(403, f"wrong key, {KEY_ATTEMPTS - 1 - k['attempts']} attempts left")
        return {"userid": uid, "status": "ACTIVE", "mqtt": self.mqtt(uid, password), "api_token": token}

    def mqtt(self, uid, password):
        s = self.cfg["server"]
        return {"host": s["mqtt_host"], "port": int(s["mqtt_port"]), "tls": True, "user": uid, "password": password}

    def _account(self, uid):
        """The broker account of the user, new or existing; returns a fresh password."""
        return self.broker.new_password(uid) if uid in self.broker.clients() else self.broker.add(uid)

    def ask_reset(self, d, ip):
        """Lost login or a new installation: the admin decides, the key goes to the registered e-mail. Always the same answer."""
        uid, inst = text(d, "userid", 21), install_id(d)
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status = 'ACTIVE'", (uid,)).fetchone()
            if u:
                c.execute("UPDATE users SET reset_install_id = ?, reset_at = ?, reset_ip = ? WHERE userid = ?", (inst, now(), ip, uid))
                self._audit(c, u["userid"], "asked for a new key", u["userid"], ip)
        if u and not u["reset_at"]:
            self.mail(self.cfg["mail"]["admins"], f"RADIMCOM community: {u['userid']} asks for a new key",
                      "Issue the key in the admin pages (NEW KEY), or ignore this if it is suspicious.")
        return {"status": "PENDING"}

    # ---- the user's own account ----
    def by_token(self, token):
        r = self.rows("SELECT * FROM users WHERE api_token_hash = ?", sha(token)) if token else []
        if not r:
            raise Refused(401, "not authorised")
        if r[0]["status"] != "ACTIVE":
            raise Refused(403, "the account is blocked")
        return r[0]

    def me_password(self, uid):
        password = self.broker.new_password(uid)
        self.audit(uid, "new password", uid)
        return {"mqtt": self.mqtt(uid, password)}

    def me_change(self, uid, d):
        new = {}
        if "email" in d:
            new["email"] = text(d, "email", 254, EMAIL)
        if "note" in d:
            new["note"] = text(d, "note", 300)
        if "callsign" in d:
            new["callsign"] = int(d["callsign"] is True)
        if not new:
            raise Refused(400, "nothing to change (email, note, callsign)")
        with self.tx() as c:
            for k, v in new.items():                          # k is one of the three names above
                c.execute(f"UPDATE users SET {k} = ? WHERE userid = ?", (v, uid))
            self._audit(c, uid, "changed", uid, ", ".join(new))

    # ---- admin ----
    def issue_key(self, uid, who):
        """Approves a PENDING application, or gives a new key to an APPROVED / ACTIVE one. Returns (key, e-mail is being sent)."""
        raw = "".join(secrets.choice(KEY_CHARS) for _ in range(8))
        hashed = generate_password_hash(raw)
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ?", (uid,)).fetchone()
            if not u or u["status"] not in ("PENDING", "APPROVED", "ACTIVE"):
                raise Refused(409, "a key can be issued only to a waiting, approved or active user")
            uid = u["userid"]
            c.execute("REPLACE INTO keys (userid, install_id, key_hash, expires) VALUES (?, ?, ?, ?)",
                      (uid, u["reset_install_id"] or u["install_id"], hashed, now(KEY_DAYS)))
            if u["status"] == "PENDING":
                c.execute("UPDATE users SET status = 'APPROVED', approved_at = ?, approved_by = ? WHERE userid = ?", (now(), who, uid))
            self._audit(c, who, "approved" if u["status"] == "PENDING" else "new key", uid)
        key = raw[:4] + "-" + raw[4:]
        return key, self.mail(u["email"], "RADIMCOM community: your key",
                              f"Userid: {uid}\nKey: {key}\n\nEnter the key in RADIMCOM, SETTINGS > COMMUNITY, and press ACTIVATE.\n"
                              f"It is valid for {KEY_DAYS} days and can be used once.\nIf you did not ask for it, ignore this message.")

    def reject(self, uid, who, reason):
        reason = text({"reason": reason}, "reason", 300)
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status IN ('PENDING', 'APPROVED')", (uid,)).fetchone()
            if not u:
                raise Refused(409, "only a waiting application can be rejected")
            c.execute("UPDATE users SET status = 'REJECTED', reason = ? WHERE userid = ?", (reason, uid))
            c.execute("DELETE FROM keys WHERE userid = ?", (uid,))
            self._audit(c, who, "rejected", u["userid"], reason)
        self.mail(u["email"], "RADIMCOM community: application not accepted", f"Userid: {u['userid']}\nReason: {reason or '-'}")

    def block(self, uid, who, on):
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status = ?", (uid, "ACTIVE" if on else "BLOCKED")).fetchone()
            if not u:
                raise Refused(409, "the user is not active" if on else "the user is not blocked")
            uid = u["userid"]
            c.execute("UPDATE users SET status = ? WHERE userid = ?", ("BLOCKED" if on else "ACTIVE", uid))
            self._audit(c, who, "blocked" if on else "unblocked", uid)
            self.broker.enable(uid, not on)
            if on:
                self.broker.offline(uid)
        if on:
            self.mail(u["email"], "RADIMCOM community: account blocked", f"The account {uid} was blocked by the admin.")

    def vip(self, uid, who, on):
        """A VIP may listen to shared VFOs through the relay (community_relay.py)."""
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status = 'ACTIVE'", (uid,)).fetchone()
            if not u:
                raise Refused(409, "the user is not active")
            c.execute("UPDATE users SET vip = ? WHERE userid = ?", (int(on), uid))
            self._audit(c, who, "VIP on" if on else "VIP off", u["userid"])

    def kick(self, uid, who):
        u = self.user(uid)
        if u["status"] != "ACTIVE":
            raise Refused(409, "the user is not active")
        self.broker.kick(u["userid"])
        self.audit(who, "disconnected", u["userid"])

    def reset_login(self, uid, who):
        """The old password and API token stop working at once; the user activates again with the new key."""
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status = 'ACTIVE'", (uid,)).fetchone()
            if not u:
                raise Refused(409, "the user is not active")
            c.execute("UPDATE users SET api_token_hash = NULL WHERE userid = ?", (uid,))
            self._audit(c, who, "login reset", u["userid"])
            self.broker.new_password(u["userid"])
        return self.issue_key(uid, who)

    def delete(self, uid, who):
        """Removes the broker account, its retained messages and the personal data; the audit stays."""
        with self.tx() as c:
            u = c.execute("SELECT * FROM users WHERE userid = ? AND status != 'DELETED'", (uid,)).fetchone()
            if not u:
                raise Refused(404, "no such userid")
            uid = u["userid"]
            c.execute("DELETE FROM users WHERE userid = ?", (uid,))
            c.execute("DELETE FROM keys WHERE userid = ?", (uid,))
            if c.execute("SELECT 1 FROM sqlite_master WHERE name = 'relay_usage'").fetchone():        # community_relay.py
                c.execute("DELETE FROM relay_usage WHERE userid = ?", (uid,))
            c.execute("INSERT INTO users (userid, status, created) VALUES (?, 'DELETED', ?)", (uid, u["created"]))
            self._audit(c, who, "deleted", uid)
            if uid in self.broker.clients():
                self.broker.delete(uid)

    def admin_note(self, uid, who, note):
        note = text({"note": note}, "note", 500)
        with self.tx() as c:
            c.execute("UPDATE users SET admin_note = ? WHERE userid = ?", (note, uid))
            self._audit(c, who, "note changed", uid)

    def seen(self, uid, ts, sw=None):
        """From community_watch: the last sign of life of a station (never moves back)."""
        with self.tx() as c:
            c.execute("UPDATE users SET last_seen = MAX(COALESCE(last_seen, ''), ?), sw = COALESCE(?, sw) "
                      "WHERE userid = ? AND status IN ('ACTIVE', 'BLOCKED')", (ts, sw, uid))

    # ---- settings ----
    def decoders(self):
        r = self.rows("SELECT value FROM settings WHERE name = 'decoders'")
        on = r[0]["value"].split(",") if r else community_account.DECODERS
        return [d for d in community_account.DECODERS if d in on]

    def set_decoders(self, names, who):
        """Nobody can read a decoder that is off (the broker refuses it). All members reconnect once."""
        on = [d for d in community_account.DECODERS if d in names]
        with self.tx() as c:
            c.execute("REPLACE INTO settings VALUES ('decoders', ?)", (",".join(on),))
            self._audit(c, who, "decoders", "", ", ".join(on) or "none")
            self.broker.setup(on)

    # ---- admins ----
    def add_admin(self, name, who):
        """A new admin, or a new password and TOTP secret of an existing one. Returns (password, secret)."""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", name):
            raise Refused(400, "name: 2-32 letters, digits, _ . or -")
        password, secret = secrets.token_urlsafe(15), new_totp_secret()
        with self.tx() as c:
            c.execute("REPLACE INTO admins (name, password_hash, totp_secret) VALUES (?, ?, ?)",
                      (name, generate_password_hash(password), secret))
            self._audit(c, who, "admin login created", "", name)
        return password, secret

    def delete_admin(self, name, who):
        if name.lower() == who.lower():
            raise Refused(409, "you cannot delete yourself")
        with self.tx() as c:
            c.execute("DELETE FROM admins WHERE name = ?", (name,))
            self._audit(c, who, "admin deleted", "", name)

    def login(self, name, password, code):
        """The admin row, or None. A TOTP code works once."""
        with self.tx() as c:
            a = c.execute("SELECT * FROM admins WHERE name = ?", (name,)).fetchone()
            good = check_password_hash(a["password_hash"] if a else DUMMY, password)        # the same time for an unknown name
            step = totp_check(a["totp_secret"], code, a["totp_step"]) if a and good else None
            if step is None:
                return None
            c.execute("UPDATE admins SET totp_step = ? WHERE name = ?", (step, a["name"]))
            self._audit(c, a["name"], "login")
            return a


DUMMY = generate_password_hash(secrets.token_hex(8))


def sha(token):
    """Of a random 256-bit token: a slow hash is not needed."""
    return hashlib.sha256(token.encode()).hexdigest()


# ---- TOTP (RFC 6238: SHA-1, 6 digits, 30 s) ----
def new_totp_secret():
    import base64
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret, step):
    import base64
    import hmac
    h = hmac.new(base64.b32decode(secret), step.to_bytes(8, "big"), "sha1").digest()
    i = h[-1] & 15
    return f"{(int.from_bytes(h[i:i + 4], 'big') & 0x7FFFFFFF) % 1000000:06d}"


def totp_check(secret, code, last_step):
    """The step of a valid code that was not used yet (30 s tolerance), or None."""
    code = re.sub(r"\s", "", code or "")
    t = int(time.time()) // 30
    for step in (t - 1, t, t + 1):
        if step > last_step and secrets.compare_digest(totp(secret, step).encode(), code.encode()):
            return step
    return None
