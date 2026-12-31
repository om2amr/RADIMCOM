"""HTTPS beside HTTP: the browser gives the page the microphone (MIC key, FT-897 TX) only on localhost or HTTPS.

Every server of RADIMCOM (the launcher and each VFO receiver) also listens on its port + HTTPS_PORT_OFFSET with TLS
(8434 -> 9434, 8441 -> 9441 ...). From another computer the page is opened as https://<ip of the PC>:9434; the page
then talks to the VFOs on their HTTPS ports too (a https page may not call http addresses).

The certificate is self-signed, made once here in pure Python (RSA 2048, SHA-256; no extra package) and kept in
data\\tls (cert.pem, key.pem). It names localhost, the PC's name and its IPv4 addresses; when the PC gets a new address
it is made again. The browser warns once ("not private"): Advanced › Proceed. Chrome / Edge remember that for the host
(all ports), Firefox per port. Installing data\\tls\\cert.pem as a trusted root on the client removes the warning.

Cost: one thread per server waiting in accept (no CPU); TLS only for pages opened over HTTPS (<1 % of a core).
"""
import base64
import datetime
import hashlib
import json
import math
import os
import secrets
import socket
import ssl
import threading

from paths import data

HTTPS_PORT_OFFSET = 1000
DIR = data("tls")
CERT, KEY, META = os.path.join(DIR, "cert.pem"), os.path.join(DIR, "key.pem"), os.path.join(DIR, "names.json")
servers = []             # the running servers of this process, for close_all()


def https_port(port):
    return int(port) + HTTPS_PORT_OFFSET


# ---------- the names the certificate covers ----------

def local_names():
    """(DNS names, IPv4 addresses) of this PC."""
    host = socket.gethostname()
    ips = {"127.0.0.1"}
    try:
        for ai in socket.getaddrinfo(host, None, socket.AF_INET):
            ips.add(ai[4][0])
    except OSError:
        pass
    try:                                    # the address of the default route (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    dns = sorted({"localhost", host, host.lower(), host.lower() + ".local"})
    return dns, sorted(i for i in ips if not i.startswith("169.254."))


# ---------- RSA ----------

_SMALL = [p for p in range(3, 2000, 2) if all(p % q for q in range(3, int(p ** 0.5) + 1, 2))]


def _is_prime(n, rounds=24):
    for p in _SMALL:
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits, e):
    while True:
        n = secrets.randbits(bits) | (3 << (bits - 2)) | 1
        if _is_prime(n) and math.gcd(e, n - 1) == 1:
            return n


def _rsa_key(bits=2048, e=65537):
    while True:
        p, q = _prime(bits // 2, e), _prime(bits // 2, e)
        if p != q and (p * q).bit_length() == bits:
            break
    d = pow(e, -1, (p - 1) * (q - 1))
    return {"n": p * q, "e": e, "d": d, "p": p, "q": q, "dp": d % (p - 1), "dq": d % (q - 1), "qi": pow(q, -1, p)}


# ---------- DER ----------

def _tlv(tag, body):
    n = len(body)
    if n < 0x80:
        ln = bytes([n])
    else:
        b = n.to_bytes((n.bit_length() + 7) // 8, "big")
        ln = bytes([0x80 | len(b)]) + b
    return bytes([tag]) + ln + body


def _int(v):
    return _tlv(0x02, v.to_bytes(v.bit_length() // 8 + 1, "big"))      # +1 byte: stays positive


def _seq(*items):
    return _tlv(0x30, b"".join(items))


def _oid(dotted):
    a = [int(x) for x in dotted.split(".")]
    out = bytes([40 * a[0] + a[1]])
    for v in a[2:]:
        b = [v & 0x7F]
        v >>= 7
        while v:
            b.append(0x80 | (v & 0x7F))
            v >>= 7
        out += bytes(reversed(b))
    return _tlv(0x06, out)


def _time(t):
    return _tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())             # UTCTime (years < 2050)


def _ext(oid, value, critical=False):
    return _seq(_oid(oid), *([_tlv(0x01, b"\xff")] if critical else []), _tlv(0x04, value))


def _pem(kind, der):
    b = base64.encodebytes(der).decode().replace("\n", "")
    return f"-----BEGIN {kind}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {kind}-----\n"


def make_cert(dns, ips):
    k = _rsa_key()
    sha256_rsa = _seq(_oid("1.2.840.113549.1.1.11"), _tlv(0x05, b""))
    name = _seq(_tlv(0x31, _seq(_oid("2.5.4.3"), _tlv(0x0C, f"RADIMCOM {dns[1] if len(dns) > 1 else ''}".strip().encode()))))
    pub = _seq(_int(k["n"]), _int(k["e"]))
    spki = _seq(_seq(_oid("1.2.840.113549.1.1.1"), _tlv(0x05, b"")), _tlv(0x03, b"\x00" + pub))
    san = _seq(*[_tlv(0x82, d.encode()) for d in dns], *[_tlv(0x87, socket.inet_aton(i)) for i in ips])
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    tbs = _seq(
        _tlv(0xA0, _int(2)),                                             # v3
        _int(secrets.randbits(120) | 1 << 120),
        sha256_rsa, name,
        _seq(_time(now - datetime.timedelta(days=1)), _time(now + datetime.timedelta(days=3650))),
        name, spki,
        _tlv(0xA3, _seq(
            _ext("2.5.29.17", san),                                      # subjectAltName
            _ext("2.5.29.19", _seq(), critical=True),                    # basicConstraints: not a CA
            _ext("2.5.29.15", _tlv(0x03, b"\x05\xa0"), critical=True),   # keyUsage: digitalSignature, keyEncipherment
            _ext("2.5.29.37", _seq(_oid("1.3.6.1.5.5.7.3.1"))),          # extKeyUsage: serverAuth
            _ext("2.5.29.14", _tlv(0x04, hashlib.sha1(pub).digest())),   # subjectKeyIdentifier
        )))
    # PKCS#1 v1.5 signature of SHA-256(tbs)
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(tbs).digest()
    size = (k["n"].bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (size - len(digest_info) - 3) + b"\x00" + digest_info
    sig = pow(int.from_bytes(em, "big"), k["d"], k["n"]).to_bytes(size, "big")
    cert = _seq(tbs, sha256_rsa, _tlv(0x03, b"\x00" + sig))
    key = _seq(*[_int(v) for v in (0, k["n"], k["e"], k["d"], k["p"], k["q"], k["dp"], k["dq"], k["qi"])])
    return _pem("CERTIFICATE", cert), _pem("RSA PRIVATE KEY", key)


def ensure_cert():
    """data\\tls\\cert.pem + key.pem, made (again) when missing or when the PC has a name / address they do not cover."""
    dns, ips = local_names()
    try:
        with open(META, encoding="utf-8") as f:
            meta = json.load(f)
        if os.path.exists(CERT) and os.path.exists(KEY) and set(dns) <= set(meta["dns"]) and set(ips) <= set(meta["ips"]):
            return True
        dns, ips = sorted(set(dns) | set(meta["dns"])), sorted(set(ips) | set(meta["ips"]))   # keep the old ones
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        os.makedirs(DIR, exist_ok=True)
        cert, key = make_cert(dns, ips)
        for path, text in ((KEY, key), (CERT, cert)):
            with open(path, "w", encoding="ascii", newline="\n") as f:
                f.write(text)
        with open(META, "w", encoding="utf-8") as f:
            json.dump({"dns": dns, "ips": ips}, f, indent=1)
        print(f"HTTPS: new certificate for {', '.join(ips)} (data\\tls\\cert.pem)")
        return True
    except OSError as e:
        print(f"HTTPS: certificate not made: {e}")
        return False


def start(app, port, host="0.0.0.0", make=True):
    """Serves app also on https_port(port) in a background thread. make=False (a VFO under the launcher): only uses
    the certificate the launcher made. Returns the HTTPS port, or None when it cannot run."""
    if make:
        ensure_cert()
    if not (os.path.exists(CERT) and os.path.exists(KEY)):
        return None
    from werkzeug.serving import make_server
    hp = https_port(port)
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(CERT, KEY)
        srv = make_server(host, hp, app, threaded=True)
        # the TLS handshake in the request's own thread (on its first read), not in the accept loop, so a slow or
        # plain-HTTP client does not hold up the others
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        srv.ssl_context = ctx                       # werkzeug: wsgi.url_scheme "https"
    except (OSError, ssl.SSLError) as e:
        print(f"HTTPS: port {hp} not started: {e}")
        return None
    servers.append(srv)
    threading.Thread(target=_run, args=(srv,), name=f"https_{hp}", daemon=True).start()
    return hp


def _run(srv):
    try:
        srv.serve_forever()
    except OSError:
        if srv.socket.fileno() != -1:       # -1: closed by close_all(), the normal end
            raise


def serve(app, port, host="0.0.0.0"):
    """Serves app over HTTP until close_all(), like app.run(), which does not give out its server."""
    from werkzeug.serving import make_server
    srv = make_server(host, int(port), app, threaded=True)
    servers.append(srv)
    srv.log_startup()
    _run(srv)


def close_all():
    """Frees the ports: no new connections, the requests that run are left alone."""
    for srv in servers:
        srv.socket.close()
