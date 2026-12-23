#!/usr/bin/env python3
"""Accounts of the RADIMCOM community broker (Mosquitto Dynamic Security). Run as root on the server:

    community_account.py setup            default access, roles of all accounts; clears old topics (safe to repeat)
    community_account.py add <userid>     new account; prints its password once
    community_account.py delete <userid>  removes the account, disconnects it and clears its retained state
    community_account.py list

With community_server.py running use its admin pages or commands instead: this tool does not know its database.
Standard library only; talks to the broker on 127.0.0.1:1884. The admin login is in /root/.config/mosquitto_rr (mode 600,
lines "-u admin" and "-P password"), so mosquitto_rr works for root too; COMMUNITY_LOGIN names another file.
"""
import json
import os
import re
import secrets
import socket
import sys

# <TOP>/<userid>/device/<host>/ + status | station-state | spot | dec/<decoder> | cmd/<command> | vfo/<vfo>/req|ans/<asker>
# (a member asks for a shared VFO, the answer has the address and a code: only those two see it); <host> = a RADIMCOM
# ("radimcom") or a Raspberry Pi ("Pi-…"). radimcom/v1/local/ belongs to the broker at home and never comes here.
TOP = "radimcom/v1/community"
ANNOUNCE = TOP + "/sys/announce"
CONFIG = TOP + "/sys/config"              # send rates for the stations (rtltcp-manager 1.5.4), written by the server only
SHARED = ("status", "station-state", "spot")        # below a device: every member may read them
# CW, RTTY, POCSAG, SSTV, WEFAX, DAB, DSD and satellites are never shared: they have no topic here
DECODERS = ("ft8", "packet", "acars", "vdl2", "hfdl", "adsb", "ais", "sonde", "ism")
USERID = re.compile(r"[A-Za-z0-9_-]{3,40}")
CONTROL = "$CONTROL/dynamic-security/v1"
LOGIN = os.environ.get("COMMUNITY_LOGIN") or "/root/.config/mosquitto_rr"
RESERVED = ("admin", "community-server", "sys")      # logins and the topic of the server itself, never a user
OLD = ("radimcom/v1/community/+", "radimcom/v1/community/+/status", "radimcom/v1/spot/+", "radimcom/v1/sys/announce")   # until 2026-12
EXISTS = "already exists"


class BrokerError(Exception):
    """The broker refused a command."""


def acl(kind, topic):
    return {"acltype": kind, "topic": topic, "allow": True}


def member_acls(decoders=DECODERS):
    """What every account may read: only the topics named here. Never <TOP>/#, that would show the commands (cmd) of the others."""
    topics = [f"{TOP}/+/device/+/{t}" for t in (*SHARED, *(f"dec/{d}" for d in decoders))] + [ANNOUNCE, CONFIG]
    return [acl(k, t) for t in topics for k in ("subscribePattern", "publishClientReceive")]


def user_acls(uid):
    """What one account may write, and its own commands."""
    dev = f"{TOP}/{uid}/device/+"
    own = [f"{dev}/{t}" for t in (*SHARED, *(f"dec/{d}" for d in DECODERS), "cmd/#")]
    anyone = f"{TOP}/+/device/+/vfo/+"
    own += [f"{anyone}/req/{uid}", f"{dev}/vfo/+/ans/+"]            # asks under its own name only; answers for its own VFOs
    read = [f"{dev}/cmd/#", f"{dev}/vfo/+/req/+", f"{anyone}/ans/{uid}"]
    return ([acl("publishClientSend", t) for t in own]
            + [acl(k, t) for t in read for k in ("subscribePattern", "publishClientReceive")])


def _field(text):
    b = text.encode()
    return len(b).to_bytes(2, "big") + b


def _send(sock, first, body):
    n, head = len(body), bytearray([first])
    while True:
        n, d = divmod(n, 128)
        head.append(d | (128 if n else 0))
        if not n:
            break
    sock.sendall(bytes(head) + body)


def _recv(f):
    """One packet: (first byte, body)."""
    first, n, shift = f.read(1), 0, 0
    if not first:
        raise ConnectionError("connection closed")
    while True:
        d = f.read(1)[0]
        n |= (d & 127) << shift
        shift += 7
        if d < 128:
            return first[0], f.read(n)


def login():
    with open(LOGIN) as f:
        d = dict(line.split(None, 1) for line in f if line.strip())
    return d["-u"].strip(), d["-P"].strip()


def _connect():
    """A small MQTT 3.1.1 client: mosquitto_rr 2.0.11 cannot send a long message without showing it, and the
    passwords in it, on the command line."""
    user, password = login()
    sock = socket.create_connection(("127.0.0.1", 1884), timeout=10)
    f = sock.makefile("rb")
    _send(sock, 0x10, _field("MQTT") + b"\x04\xc2\x00\x3c" + _field("account-" + secrets.token_hex(6))
          + _field(user) + _field(password))
    if _recv(f)[1][1:] != b"\x00":
        raise ConnectionError("login refused")
    return sock, f


def control(*commands):
    """Runs the commands; returns the list of answers."""
    sock, f = _connect()
    with sock, f:
        _send(sock, 0x82, b"\x00\x01" + _field(CONTROL + "/response") + b"\x00")
        while _recv(f)[0] != 0x90:
            pass
        _send(sock, 0x30, _field(CONTROL) + json.dumps({"commands": commands}).encode())
        while True:
            first, body = _recv(f)
            if first >> 4 == 3:
                return json.loads(body[2 + int.from_bytes(body[:2], "big"):])["responses"]


def publish_retained(messages):
    """[(topic, text)], QoS 1; an empty text clears the topic."""
    sock, f = _connect()
    with sock, f:
        for i, (t, text) in enumerate(messages, 1):
            _send(sock, 0x33, _field(t) + i.to_bytes(2, "big") + text.encode())
            while _recv(f)[0] != 0x40:
                pass


def retained(*filters, quiet_s=1.0):
    """{topic: payload} of the retained messages. The broker sends them right after the subscription: a quiet second ends it."""
    out = {}
    sock, f = _connect()
    with sock, f:
        _send(sock, 0x82, b"\x00\x01" + b"".join(_field(t) + b"\x00" for t in filters))
        sock.settimeout(quiet_s)
        try:
            while True:
                first, body = _recv(f)
                if first >> 4 == 3 and first & 1:
                    n = 2 + int.from_bytes(body[:2], "big")
                    out[body[2:n].decode("utf-8", "replace")] = body[n:]
        except TimeoutError:
            pass
    return out


def check(answers, ignore=None):
    for a in answers:
        if a.get("error") and not (ignore and ignore in a["error"].lower()):
            raise BrokerError(f"{a['command']}: {a['error']}")


def clients():
    a = control({"command": "listClients"})
    check(a)
    return a[0]["data"]["clients"]


def admin_roles():
    a = control({"command": "getClient", "username": "admin"})
    check(a)
    return [r["rolename"] for r in a[0]["data"]["client"]["roles"]]


def setup(decoders=DECODERS):
    """The broker disconnects everybody whose role changes: the members reconnect by themselves."""
    check(control({"command": "setDefaultACLAccess", "acls": [
        {"acltype": "publishClientSend", "allow": False}, {"acltype": "publishClientReceive", "allow": False},
        {"acltype": "subscribe", "allow": False}, {"acltype": "unsubscribe", "allow": True}]}))
    check(control({"command": "createRole", "rolename": "member"}), EXISTS)
    check(control({"command": "modifyRole", "rolename": "member", "acls": member_acls(decoders)}))
    if "community-admin" not in admin_roles():
        check(control({"command": "createRole", "rolename": "community-admin",
                       "acls": [acl("publishClientSend", "radimcom/v1/#")]}), EXISTS)
        try:
            control({"command": "addClientRole", "username": "admin", "rolename": "community-admin"})
        except ConnectionError:
            pass                                                               # disconnects this login too
        if "community-admin" not in admin_roles():
            raise BrokerError("the role community-admin was not added")


def update_accounts():
    """After a change of the topics: the rights of the accounts that exist, and the retained messages of the old topics away."""
    for uid in clients():
        if uid.lower() not in RESERVED:
            check(control({"command": "modifyRole", "rolename": "u-" + uid, "acls": user_acls(uid)}), "not found")
    publish_retained([(t, "") for t in retained(*OLD)])


def add(uid):
    """A new account; returns its password."""
    if not USERID.fullmatch(uid) or uid.lower() in RESERVED:
        raise BrokerError("bad userid: 3-40 letters, digits, _ or -")
    if uid.lower() in (c.lower() for c in clients()):
        raise BrokerError("userid already exists")
    password = secrets.token_urlsafe(24)
    role = "u-" + uid
    check(control({"command": "deleteRole", "rolename": role}), "not found")      # a rest of an unfinished add
    check(control({"command": "createRole", "rolename": role, "acls": user_acls(uid)}))
    check(control({"command": "createClient", "username": uid, "password": password,
                   "roles": [{"rolename": "member"}, {"rolename": role}]}))
    return password


def new_password(uid):
    """A new password of an account; whoever is connected with the old one is disconnected."""
    if uid in RESERVED:
        raise BrokerError("no such account")
    password = secrets.token_urlsafe(24)
    check(control({"command": "setClientPassword", "username": uid, "password": password}))
    kick(uid)
    return password


def enable(uid, on):
    """False disconnects the account and keeps it out."""
    if uid in RESERVED:
        raise BrokerError("no such account")
    check(control({"command": "enableClient" if on else "disableClient", "username": uid}))


def kick(uid):
    enable(uid, False)
    enable(uid, True)


def offline(uid):
    """Shows every device of the account as offline (a blocked account cannot do it itself)."""
    publish_retained([(t, "offline") for t in retained(f"{TOP}/{uid}/device/+/status")])


def delete(uid):
    if uid in RESERVED or uid not in clients():
        raise BrokerError("no such account")
    check(control({"command": "deleteClient", "username": uid}, {"command": "deleteRole", "rolename": "u-" + uid}))
    publish_retained([(t, "") for t in retained(f"{TOP}/{uid}/#")])


def main(argv):
    if argv == ["setup"]:
        setup()
        update_accounts()
    elif argv == ["list"]:
        print("\n".join(clients()))
    elif len(argv) == 2 and argv[0] == "add":
        print(add(argv[1]))
    elif len(argv) == 2 and argv[0] == "delete":
        delete(argv[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, BrokerError) as e:
        sys.exit(f"broker: {e}")
