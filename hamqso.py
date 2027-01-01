"""HAMQSO: every new QSO of HAMLOG to the HamQSO log (https://hamqso.app), which sends its eQSL (in the app or by e-mail).

HamQSO takes QSOs over UDP at udp.hamqso.app, on a personal port (HamQSO: Profile > Receive from other programs;
https://hamqso.app/manual/receive-qsos-from-programs). They go out as the "Logged ADIF" message of WSJT-X
(Network/NetworkMessage.hpp), TEST as its "Heartbeat". HamQSO never answers, so "sent" here is not "saved" there: its
Status card shows what arrived. It takes at most 30 QSOs a minute and drops a QSO that arrives twice.

The uploader thread of hamlog.py calls upload_round() once a minute while AUTO UPLOAD is on; nothing runs while it is off.
"""
import socket
import struct
import time
import unicodedata

import hamlog

HOST = "udp.hamqso.app"
MAX_ROUND = 20                # QSOs per round (one a second, a round a minute): under the 30 a minute of HamQSO
MAGIC, SCHEMA, HEARTBEAT, LOGGED_ADIF = 0xADBCCBDA, 2, 0, 12
APP_ID = "RADIMCOM"
FIELDS = ("call", "qso_date", "time_on", "time_off", "freq", "band", "freq_rx", "band_rx", "mode", "submode", "rst_sent",
          "rst_rcvd", "gridsquare", "name", "qth", "comment", "tx_pwr", "prop_mode", "sat_name", "sat_mode",
          "station_callsign", "operator", "my_gridsquare")


def _utf8(s):
    b = s.encode("utf-8")
    return struct.pack(">I", len(b)) + b


def _message(kind, body):
    return struct.pack(">III", MAGIC, SCHEMA, kind) + _utf8(APP_ID) + body


def heartbeat():
    return _message(HEARTBEAT, struct.pack(">I", 3) + _utf8("") + _utf8(""))


def _ascii(v):
    """ADIF is ASCII and gives the length of each value: 'Košice' → 'Kosice', characters without a plain form left out."""
    return unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode()


def logged_adif(row):
    r = {k: _ascii(row[k]) for k in FIELDS if row.get(k) not in (None, "")}
    if not r.get("station_callsign"):               # HamQSO saves only the QSOs of its user's callsign
        r["station_callsign"] = hamlog.my_call()
    text = f"\n<adif_ver:5>3.1.0\n<programid:{len(APP_ID)}>{APP_ID}\n<EOH>\n{hamlog._adif_record(r, FIELDS)}"
    return _message(LOGGED_ADIF, _utf8(text))


def _address(cfg):
    port = str(cfg.get("hamqso_port") or "")
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("enter your personal port of HamQSO")
    try:
        return socket.getaddrinfo(HOST, int(port), socket.AF_INET, socket.SOCK_DGRAM)[0][4]
    except OSError:
        raise ValueError(f"{HOST} not found, no internet?") from None


def test():
    """Sends a heartbeat: the Status card of HamQSO then shows the program as connected. No QSO is sent."""
    addr = _address(hamlog.load_cfg())
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(heartbeat(), addr)


def pending(cfg, limit):
    """The QSOs logged since AUTO UPLOAD was switched on (made within a day before it at most) and not sent yet."""
    since = int(cfg.get("hamqso_since") or 0)
    c = hamlog._db()
    try:
        return [dict(r) for r in c.execute("SELECT * FROM qso WHERE added>=? AND ts>=? AND hamqso_sent IS NULL "
                                           "ORDER BY ts LIMIT ?", (since, since - 86400, limit))]
    finally:
        c.close()


def upload_round():
    """Sends the pending QSOs and keeps the result in qsl_up.hamqso. An error leaves the rest queued."""
    cfg = hamlog.load_cfg()
    if not cfg.get("hamqso_auto"):
        return None
    hamlog.sync(force=True)                          # the FT8 QSOs of the own log, even with the tab closed
    res = dict((cfg.get("qsl_up") or {}).get("hamqso") or {})
    before = dict(res)
    res.pop("error", None)
    try:
        addr = _address(cfg)
        rows = pending(cfg, MAX_ROUND)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for r in rows:
                s.sendto(logged_adif(r), addr)
                now = int(time.time())
                with hamlog._lock:
                    c = hamlog._db()
                    try:
                        c.execute("UPDATE qso SET hamqso_sent=? WHERE id=?", (now, r["id"]))
                        c.commit()
                    finally:
                        c.close()
                res.update(added=res.get("added", 0) + 1, at=now,
                           last=f"{r['call']} {r.get('band') or ''} {r.get('mode') or ''}")
                time.sleep(1)
    except (ValueError, OSError) as e:
        res["error"] = str(e)
    res["queued"] = len(pending(cfg, 1000))
    if res != before:
        with hamlog._lock:
            c = hamlog.load_cfg()
            c.setdefault("qsl_up", {})["hamqso"] = res
            hamlog.save_cfg(c)
    return res


def register(app):
    from flask import jsonify

    @app.route("/api/hamlog/hamqso_test", methods=["POST"])
    def api_hamqso_test():
        try:
            test()
            return jsonify({"ok": True})
        except (ValueError, OSError) as e:
            return jsonify({"error": str(e)}), 400
