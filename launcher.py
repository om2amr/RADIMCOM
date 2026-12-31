"""VFO A–D launcher: for every VFO in vfos.json it starts a separate receiver process (app.py --vfo X)
with its own dongle (by serial number), port and settings, and itself serves the page and the VFO list
on the main port. The page then talks to the receivers directly through their ports.
A chained VFO ("chain": "A") has no dongle of its own: it gets the samples of VFO A (iqshare.py).

VFO settings (config_X.json) are created at the first start from config.json and the "init" entry in vfos.json.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from flask import Flask, jsonify, request, send_from_directory

import backup
import dxcluster
import rotor
import serverlog
import sources
import sysload
import update_check
import webguard
from paths import BASE, data

VFOS_PATH = data("vfos.json")


def _valid_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            json.load(f)
        return True
    except (OSError, ValueError):
        return False


def ensure_configs(vfos):
    with open(data("config.json"), encoding="utf-8") as f:
        template = json.load(f)
    for k in ("dongles", "device", "vfo", "serial"):
        template.pop(k, None)
    for v in vfos:
        path = data(v["config"])
        if os.path.exists(path):
            if _valid_json(path):
                continue
            # damaged (e.g. zero bytes after a power cut): keep it as .broken, restore .bak or create a new one
            os.replace(path, path + ".broken")
            if _valid_json(path + ".bak"):
                shutil.copyfile(path + ".bak", path)
                print(f"VFO {v['name']}: {v['config']} was damaged, restored from {v['config']}.bak")
                continue
            print(f"VFO {v['name']}: {v['config']} was damaged (kept as .broken), creating a new one")
        c = copy.deepcopy(template)
        c.update(v.get("init", {}))
        c["device"] = 0
        with open(path, "w", encoding="utf-8") as f:
            json.dump(c, f, indent=2, ensure_ascii=False)
        print(f"VFO {v['name']}: created {v['config']}")


def main():
    if os.path.exists(VFOS_PATH):
        with open(VFOS_PATH, encoding="utf-8") as f:
            setup = json.load(f)
    else:
        from paths import no_source_setup
        setup = no_source_setup()           # no dongles assigned yet: VFO A without a source, nothing written
        print("No vfos.json: VFO A without a source (assign the dongles in SETTINGS › SDR SOURCES)")
    vfos = setup["vfos"]
    ensure_configs(vfos)
    # one rotor for the station: its settings move from the VFO configs (up to 0.114beta1) to rotor.json
    src = rotor.migrate(data("rotor.json"), [data(v["config"]) for v in vfos])
    if src:
        print(f"Rotor: settings moved from {src} to rotor.json (the rotor is now run by VFO {vfos[0]['name']})")

    labels = {}                 # pid of a VFO server → its name (the CPU / MEM indicator shows each VFO)
    # the VFO processes (sources.py): SETTINGS › SDR SOURCES restarts single VFOs
    procs = sources.Procs(labels)
    import tlsserve
    tlsserve.ensure_cert()                  # HTTPS (the microphone from other PCs): the VFOs only load it
    procs.start_all(vfos)

    app = Flask(__name__, static_folder="static")
    webguard.register(app)                  # only our own pages may use the API
    src_state = {"setup": setup, "vfos": vfos, "path": VFOS_PATH}   # shared by SDR SOURCES and BACKUP
    sources.register(app, procs, src_state, ensure_configs)
    dxcluster.register(app)                 # /api/dxcluster: DX cluster spots for the DX tab
    import hamlog
    hamlog.register(app)                    # /api/hamlog: the HAMLOG tab (LOG key), one log for the station
    import contest
    contest.register(app)                   # /api/contest: HAMLOG › CONTEST, contest log (Cabrillo / EDI)
    import hamcal
    hamcal.register(app)                    # /api/hamcal: SETTINGS › CALENDAR (meteor showers, contests)
    import pskheard
    pskheard.register(app)                  # /api/pskheard: who heard our signal (PSK Reporter), FT8 TX › HEARD
    import mqtt
    mqtt.register(app)                      # /api/mqtt: one MQTT connection for the station (SETTINGS › NETWORK › MQTT)
    import mqttsetup
    mqttsetup.register(app)                 # /api/mqtt/setup: a remote MQTT broker or the built-in one (optional part)
    import pi_mqtt
    pi_mqtt.register(app)                   # the Pis and their decoders found through MQTT (broadcast = fallback)
    import pi_msgs
    pi_msgs.register(app)                   # /api/pimsgs: the single messages of the Pi decoders (COMPOSITE DECODER)
    import mqttwx
    wx = mqttwx.register(app)               # /api/mqtt/weather: MQTT WEATHER (your weather station)
    import community
    community.register(app, lambda: src_state["vfos"])   # /api/community: RADIMCOM community (SETTINGS › NETWORK › COMMUNITY)
    import wxsource
    wxsource.register(app, wx)              # /api/weather: the weather in the AD (SETTINGS › WEATHER: MQTT / Open-Meteo)
    import mobile
    mobile.register_launcher(app, lambda: src_state["vfos"])   # /m: the light page (phone), one port for all VFOs

    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/api/sysload")
    def api_sysload():
        """CPU and memory of RADIMCOM (server by VFO, the window) and of the whole PC (indicator under the S-meter)."""
        return jsonify(sysload.load(labels))

    @app.route("/api/spacewx")
    def api_spacewx():
        """Space weather and the HF bands at the station for the PROP tab and the chip under the S-meter (spacewx.py);
        here once for the whole station, the page asks the launcher like /api/sysload."""
        import location
        import spacewx
        q = location.load()
        return jsonify(spacewx.summary(q.get("lat"), q.get("lon")))

    @app.route("/api/spacewx/aurora.jpg")
    def api_spacewx_aurora():
        """The NOAA aurora map of the northern hemisphere for PROP › AURORA (spacewx.py, cached in data/spacewx)."""
        import spacewx
        b = spacewx.aurora_image()
        return (b, 200, {"Content-Type": "image/jpeg", "Cache-Control": "no-cache"}) if b else ("not available", 503)

    @app.route("/api/spacewx/sun.gif")
    def api_spacewx_sun():
        """The Sun of the day (spaceweather.com, SDO HMI) beside the aurora map on PROP (spacewx.py, data/spacewx)."""
        import spacewx
        b = spacewx.sun_image()
        return (b, 200, {"Content-Type": "image/gif", "Cache-Control": "no-cache"}) if b else ("not available", 503)

    @app.route("/api/clock", methods=["GET", "POST"])
    def api_clock():
        """PC clock against NTP for FT8 / WSPR (clocksync.py): GET = the offset (cached 10 min, ?force=1 measures now),
        POST = sync the clock by it (an administrator consent of Windows when not elevated)."""
        import clocksync
        from flask import request as rq
        if rq.method == "POST":
            return jsonify(clocksync.sync())
        return jsonify(clocksync.offset(force=rq.args.get("force") == "1"))

    @app.route("/api/vfos")
    def api_vfos():
        # "rotor": the VFO whose process holds the rotor (the first one, as in app.py ROTOR_HERE)
        return jsonify([dict({k: v.get(k) for k in ("name", "port", "serial", "note", "chain")}, rotor=i == 0,
                             https_port=tlsserve.https_port(v["port"]))
                        for i, v in enumerate(vfos)])

    def shutdown(code=0):
        """The VFO receivers end as with the launcher closed (their input closes), then the launcher
        (when RADIMCOM.exe closes our input)."""
        for p in procs.all():
            try:
                p.stdin.close()
            except OSError:
                pass
        for p in procs.all():
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.terminate()
        serverlog.close()
        os._exit(code)

    # SETTINGS › GENERAL › BACKUP: export / restore of the settings, factory reset (backup.py)
    backup.register(app, procs, src_state, ensure_configs, shutdown)

    if os.environ.get("RADIMCOM_SHELL"):
        # started by RADIMCOM.exe: it stops the server by closing our input (Exit in its tray menu)
        def exit_with_shell():
            sys.stdin.read()
            print("RADIMCOM.exe closed: stopping the receivers")
            shutdown(0)
        threading.Thread(target=exit_with_shell, name="exit_with_shell", daemon=True).start()

    @app.route("/api/update")
    def api_update():
        """Newer version on GitHub (update_check.py): the page shows it with the link to its setup."""
        return jsonify(update_check.info())

    @app.route("/api/whatsnew", methods=["GET", "POST"])
    def api_whatsnew():
        """What's new in this version (INSTALL.txt); POST = the window was closed (data\\whatsnew.json)."""
        return jsonify(update_check.whats_new_seen() if request.method == "POST" else update_check.whats_new())

    update_check.start(setup.get("update_check", True))

    port = int(setup.get("port", 8434))
    print(f"RADIMCOM (VFO {', '.join(v['name'] for v in vfos)}): http://localhost:{port}")
    hp = tlsserve.start(app, port, setup.get("host", "0.0.0.0"), make=False)
    if hp:
        print(f"RADIMCOM over HTTPS (the MIC key from another PC): https://<this PC>:{hp}")
    try:
        app.run(host=setup.get("host", "0.0.0.0"), port=port, threaded=True, use_reloader=False)
    finally:
        for p in procs.all():
            p.terminate()
