"""Which web pages may use the API of RADIMCOM: only its own ones.

The API has no login (a trusted network, SECURITY.md). A browser in that network also opens pages of strangers, and before
1.6 any of them could read the logs, delete files or tune the VFOs through it. Every server of RADIMCOM (the launcher
and each VFO) therefore refuses

  - a request of a page from another host: its Origin, or Sec-Fetch-Site "cross-site" where the browser sends no Origin
    (a picture, a link). The pages of RADIMCOM itself come from the same host, only from another port.
  - a request for a foreign host name: "DNS rebinding", a stranger's name that suddenly points at this PC, makes his page
    look like one of ours. An IP address, a name without a dot and the names of home networks (LOCAL) cannot be used so.

Programs (curl, Python, Home Assistant …) send none of these headers and are not limited. A name of your own (a reverse
proxy, a domain at home) goes into data\\vfos.json: "allowed_hosts": ["radio.example.org"]; pages of that host may use the
API too. The file is read only when a request would be refused, so a change works at once.

Cost: a few µs per request.
"""
import ipaddress
import json
import socket
from urllib.parse import urlsplit

from flask import jsonify, request

from paths import data

LOCAL = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localdomain", ".localhost", ".fritz.box", ".ts.net")
LOOPBACK = ("localhost", "127.0.0.1", "::1")
OUR_SITES = ("same-origin", "same-site")
EXPOSE = "X-Sample-Rate, X-Channels, X-Rate, X-Seq, X-Rows, X-Key"      # X-Rate / X-Seq: /api/txmon, X-Rows / X-Key: /api/lrpt


def host_of(netloc):
    """"192.168.1.5:8434" -> "192.168.1.5"; "" = not a host."""
    try:
        return (urlsplit("//" + netloc).hostname or "").rstrip(".")
    except ValueError:
        return ""


def origin_host(origin):
    """The host of an Origin / Referer header; "" for "null" (a file, a sandboxed frame)."""
    try:
        return (urlsplit(origin).hostname or "").rstrip(".")
    except ValueError:
        return ""


def allowed_hosts():
    try:
        with open(data("vfos.json"), encoding="utf-8") as f:
            names = json.load(f).get("allowed_hosts")
        return {n.strip().lower() for n in names if isinstance(n, str)} if isinstance(names, list) else set()
    except (OSError, ValueError, AttributeError):
        return set()


def local_name(host):
    """A name that a stranger cannot point at this PC."""
    if not host:
        return False
    try:
        ipaddress.ip_address(host.partition("%")[0])
        return True
    except ValueError:
        return "." not in host or host.endswith(LOCAL) or host == socket.gethostname().lower()


def same_site(page, host):
    return page == host or (page in LOOPBACK and host in LOOPBACK)


def refuse_reason(req):
    """"" = the request may pass, else the text of the refusal."""
    host, origin = host_of(req.host), req.headers.get("Origin")
    if not local_name(host) and host not in allowed_hosts():
        return f'the name {host[:80]} is not known here: add it to "allowed_hosts" in data\\vfos.json, or use the IP address'
    if origin is not None:
        page = origin_host(origin)
        return "" if same_site(page, host) or (page and page in allowed_hosts()) else "only pages of this RADIMCOM may use its API"
    if req.headers.get("Sec-Fetch-Site") == "cross-site":
        # a link to the page itself is fine, a link or a picture that calls the API is not
        if req.path.startswith("/api/") or req.headers.get("Sec-Fetch-Mode") != "navigate" or req.headers.get("Sec-Fetch-Dest") != "document":
            return "only pages of this RADIMCOM may use its API"
    return ""


def own_page(req):
    """True when the request surely comes from a page of this RADIMCOM (it passed the guard and says where it comes from).
    A picture on a foreign page over plain http says nothing, like a program: not enough to open a network share."""
    return bool(req.headers.get("Origin")) or req.headers.get("Sec-Fetch-Site") in OUR_SITES \
        or same_site(origin_host(req.headers.get("Referer", "")), host_of(req.host))


def register(app, cors=False):
    """cors: a VFO, the page comes from the port of the launcher and reads the answers of this one."""

    @app.before_request
    def web_guard():
        why = refuse_reason(request)
        return (jsonify(error=why), 403) if why else None

    if cors:
        @app.after_request
        def cors_headers(resp):
            origin = request.headers.get("Origin")
            if origin and not refuse_reason(request):
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
                resp.headers["Access-Control-Expose-Headers"] = EXPOSE
            resp.vary.add("Origin")
            return resp
