"""RADIMCOM community server: the admin pages (/admin). Plain HTML forms, no JavaScript (the CSP forbids it).

Login with name, password and a TOTP code; the session ends after 30 minutes without a click. Each form carries a token (CSRF).
"""
import functools
import hmac
import json
import secrets
import time

from flask import Blueprint, g, redirect, render_template, request, session, url_for

from community_account import ANNOUNCE, DECODERS, user_acls
from community_core import Refused, now, sha

IDLE_S = 1800
TEXT_MAX = 4000                     # of an older message on the page MQTT; the newest one is shown whole
STATUSES = ("PENDING", "APPROVED", "ACTIVE", "BLOCKED", "REJECTED", "DELETED")


def error_page(e):
    return render_template("error.html", error=e.text)


def register(app, core, watch, debug, relay):
    bp = Blueprint("admin", __name__, url_prefix="/admin")

    def stamp(a):
        """Changes with the login data, so a new password or TOTP secret ends the old sessions."""
        return sha(a["password_hash"] + a["totp_secret"])[:32]

    @bp.before_request
    def guard():
        ips = core.cfg["server"]["admin_ips"].split()
        if ips and request.remote_addr not in ips:
            raise Refused(403, "not allowed from this address")
        g.admin = None
        if session.get("name") and time.time() - session.get("t", 0) < IDLE_S:
            a = core.rows("SELECT * FROM admins WHERE name = ?", session["name"])
            if a and hmac.compare_digest(session.get("stamp", ""), stamp(a[0])):
                g.admin = a[0]["name"]
                if "auto" not in request.args:         # a page that refreshes itself does not keep the session open
                    session["t"] = int(time.time())
        if request.method == "POST" and not hmac.compare_digest(session.get("csrf", "-"), request.form.get("csrf", "")):
            raise Refused(400, "the form is too old, open the page again")
        if not g.admin and request.endpoint != "admin.login":
            return redirect(url_for("admin.login"))

    @app.context_processor
    def common():
        if request.path.startswith("/admin") and "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return {"admin": g.get("admin"), "csrf": session.get("csrf", ""), "online": watch.online,
                "mail_on": core.mail_on, "connected": watch.connected}

    @app.template_filter("when")
    def when(ts):
        return ts[:16].replace("T", " ") if ts else "–"

    @app.template_filter("clock")
    def clock(t):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}"

    def page(rule, template):
        def wrap(f):
            @bp.get(rule, endpoint=f.__name__)
            @functools.wraps(f)
            def view(*a, **k):
                return render_template(template, tab=f.__name__, **f(*a, **k))
            return view
        return wrap

    @bp.route("/login", methods=["GET", "POST"])
    def login():
        error = ""
        if request.method == "POST":
            core.limits.take("login", request.remote_addr, 10, 900)
            f = request.form
            a = core.login(f.get("name", "")[:32], f.get("password", "")[:200], f.get("code", "")[:10])
            if a:
                session.clear()
                session.update(name=a["name"], stamp=stamp(a), t=int(time.time()), csrf=secrets.token_urlsafe(24))
                return redirect(url_for("admin.requests"))
            core.audit("system", "login failed", "", request.remote_addr or "")
            error = "Wrong name, password or code."
        return render_template("login.html", error=error), 403 if error else 200

    @bp.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("admin.login"))

    @page("/", "requests.html")
    def requests():
        return {"pending": core.rows("SELECT * FROM users WHERE status = 'PENDING' ORDER BY created"),
                "resets": core.rows("SELECT * FROM users WHERE status = 'ACTIVE' AND reset_at IS NOT NULL ORDER BY reset_at"),
                "approved": core.rows("SELECT u.*, k.expires, k.attempts FROM users u LEFT JOIN keys k ON k.userid = u.userid "
                                      "WHERE u.status = 'APPROVED' ORDER BY u.approved_at")}

    @page("/users", "users.html")
    def users():
        q, st = request.args.get("q", "").strip()[:60], request.args.get("status", "")
        sql, args = "SELECT * FROM users WHERE instr(lower(userid || ' ' || COALESCE(email, '')), lower(?)) > 0", [q]
        if st in STATUSES:
            sql, args = sql + " AND status = ?", args + [st]
        return {"users": core.rows(sql + " ORDER BY userid LIMIT 500", *args), "q": q, "status": st, "statuses": STATUSES}

    @page("/user/<uid>", "user.html")
    def user(uid):
        u = core.user(uid)
        text, up = "", watch.devices(u["userid"])
        for host, s in sorted(watch.state.get(u["userid"], {}).items()):
            try:
                s = json.dumps(json.loads(s), indent=1, ensure_ascii=False)
            except ValueError:
                pass
            text += f"{host} · {'online' if host in up else 'offline'}\n{s}\n\n"
        return {"u": u, "relay_gb": relay.used(u["userid"]) / 1e9, "relay_max": relay.member_max / 1e9, "state": text[:20000], "topics": [a["topic"] for a in user_acls(u["userid"]) if a["acltype"] == "publishClientSend"],
                "audit": core.rows("SELECT * FROM audit WHERE userid = ? COLLATE NOCASE ORDER BY id DESC LIMIT 30", u["userid"])}

    @bp.post("/user/<uid>/<action>")
    def user_action(uid, action):
        f, who = request.form, g.admin
        if action in ("key", "reset"):
            key, sent = (core.issue_key if action == "key" else core.reset_login)(uid, who)
            return render_template("secret.html", tab="requests", title="KEY FOR " + uid, sent=sent, email=core.user(uid)["email"],
                                   rows=[("KEY", key)], back=url_for("admin.user", uid=uid))
        if action == "reject":
            core.reject(uid, who, f.get("reason", ""))
        elif action in ("block", "unblock"):
            core.block(uid, who, action == "block")
        elif action in ("vip", "unvip"):
            core.vip(uid, who, action == "vip")
        elif action == "kick":
            core.kick(uid, who)
        elif action == "delete":
            core.delete(uid, who)
        elif action == "note":
            core.admin_note(uid, who, f.get("note", ""))
        else:
            raise Refused(404, "Not Found")
        return redirect(url_for("admin.requests") if action == "reject" else url_for("admin.user", uid=uid))

    @page("/broker", "broker.html")
    def broker():
        return {"sys": watch.sys, "all": DECODERS, "on": core.decoders()}

    @bp.post("/broker/decoders")
    def decoders():
        core.set_decoders(request.form.getlist("decoder"), g.admin)
        return redirect(url_for("admin.broker"))

    @page("/relay", "relay.html")
    def relays():
        return {"relay": relay.state()}

    @page("/mqtt", "mqtt.html")
    def mqtt():
        topic, q, live = request.args.get("topic", "").strip()[:300], request.args.get("q", "").strip()[:100], "live" in request.args
        debug.touch()
        d = {"topic": topic, "q": q, "live": live, "reading": debug.connected, "more": debug.more, "text_max": TEXT_MAX}
        if topic:
            parts = topic.split("/")
            return {**d, "messages": debug.messages(topic),
                    "path": [(p, "/".join(parts[:i] + ([] if i == len(parts) else ["#"]))) for i, p in enumerate(parts, 1)]}
        return {**d, "topics": debug.list(q)}

    @page("/announce", "announce.html")
    def announce():
        r = core.rows("SELECT value FROM settings WHERE name = 'announce'")
        return {"text": r[0]["value"] if r else ""}

    @bp.post("/announce")
    def announce_send():
        text = request.form.get("text", "").strip()[:1000]
        with core.tx() as c:
            c.execute("REPLACE INTO settings VALUES ('announce', ?)", (text,))
            core._audit(c, g.admin, "announced" if text else "announcement cleared", "", text[:200])
            core.broker.publish_retained([(ANNOUNCE, json.dumps({"v": 1, "ts": now(), "text": text}, ensure_ascii=False)
                                           if text else "")])
        return redirect(url_for("admin.announce"))

    @page("/audit", "audit.html")
    def audit():
        return {"audit": core.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 300")}

    @page("/admins", "admins.html")
    def admins():
        return {"admins": core.rows("SELECT name FROM admins ORDER BY name")}

    @bp.post("/admins")
    def admins_change():
        name = request.form.get("name", "").strip()
        if request.form.get("action") == "delete":
            core.delete_admin(name, g.admin)
            return redirect(url_for("admin.admins"))
        exists = any(a["name"].lower() == name.lower() for a in core.rows("SELECT name FROM admins"))
        if exists != (request.form.get("action") == "reset"):
            raise Refused(409, "this admin already exists" if exists else "no such admin")
        password, secret = core.add_admin(name, g.admin)
        return render_template("secret.html", tab="admins", title="LOGIN OF " + name, back=url_for("admin.admins"),
                               rows=[("PASSWORD", password), ("TOTP SECRET", secret)])

    app.register_blueprint(bp)
