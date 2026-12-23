"""/api/sondepi: the radiosonde decoders of rtltcp-manager 1.4.7+ servers (a dongle given to their "sonde" decoder,
rpi/sonde_pi.py) - sondes heard, start / stop and settings. Shown in the COMPOSITE DECODER (COD) pages.

Nothing runs by itself: the servers are asked only when an open COD page asks."""
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from flask import jsonify, request


def _get(url):
    with urllib.request.urlopen(url, timeout=3) as r:
        return json.load(r)


def _server(server, since):
    """One rtltcp-manager: its decoder dongles with the frames after `since`, and the dongles that could be one."""
    import rtltcp
    try:
        host, port = rtltcp.split_server(server)
        base = f"http://{host}:{port or rtltcp.LIST_PORT}"
        st = _get(base + "/status.json")
        if not st.get("sonde_installed"):
            return None                              # an older manager or no decoder there: nothing to show
        out = {"server": server, "host": st.get("host") or host, "addr": host, "cpu_pct": st.get("cpu_pct"),
               "temp_c": st.get("temp_c"), "dongles": []}
        for d in st.get("dongles", []):
            serial = d.get("serial")
            if not serial:
                continue
            x = {"serial": serial, "mode": d.get("server"), "running": bool(d.get("running")),
                 "stopped": bool(d.get("stopped")), "sonde": d.get("sonde"),
                 "settings": (d.get("profile") or {}).get("sonde") or {}}
            if d.get("server") == "sonde":
                n = int(since.get(f"{host}|{serial}", 0))
                r = _get(f"{base}/decoder/messages?kind=sonde&serial={urllib.parse.quote(serial)}&since={n}")
                x["seq"], x["frames"] = r.get("seq", 0), r.get("frames") or []
            out["dongles"].append(x)
        return out
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def register(app, servers, station, same_host):
    """servers() -> ["host" or "host:port"], station() -> (lat, lon) or None, same_host(request) -> bool."""

    @app.route("/api/sondepi")
    def sondepi_data():
        try:
            since = dict(json.loads(request.args.get("since") or "{}"))
        except (ValueError, TypeError):
            since = {}
        lst = servers()
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(lst)))) as ex:
            out = [x for x in ex.map(lambda s: _server(s, since), lst) if x]
        return jsonify({"servers": out, "station": station()})

    @app.route("/api/sondepi", methods=["POST"])
    def sondepi_command():
        """{"server", "serial", "action": "start" | "stop" | "settings", "settings": {gain, freq_hz, max_channels, types}}"""
        import rtltcp
        if not same_host(request):
            return jsonify({"error": "not allowed"}), 403
        body = request.get_json(force=True, silent=True) or {}
        server, serial, action = str(body.get("server", "")), str(body.get("serial", "")), body.get("action")
        if server not in servers():
            return jsonify({"error": "unknown server"}), 400
        if action == "start":
            res = rtltcp.server_switch(server, serial, "sonde")
            if not res.get("error"):
                rtltcp.server_run(server, serial, "start")
        elif action == "stop":
            res = rtltcp.server_switch(server, serial, "rtl_tcp")
        elif action == "settings":
            me = _server(server, {}) or {"dongles": []}
            d = next((d for d in me["dongles"] if d["serial"] == serial), None)
            try:                                 # the whole stored profile goes back, only "sonde" is changed
                host, port = rtltcp.split_server(server)
                st = _get(f"http://{host}:{port or rtltcp.LIST_PORT}/dongles.json")
                prof = next((q.get("profile") for q in st.get("dongles", []) if q.get("serial") == serial), None) or {}
            except (OSError, ValueError):
                return jsonify({"error": "server not reachable"}), 502
            res = rtltcp.server_profile(server, serial, dict(prof, sonde=body.get("settings") or {}))
            if not res.get("error") and d and d["mode"] == "sonde":
                rtltcp.server_restart_dongle(server, serial)     # the decoder reads its settings when it starts
        else:
            return jsonify({"error": "unknown action"}), 400
        return jsonify(res), (502 if res.get("error") else 200)
