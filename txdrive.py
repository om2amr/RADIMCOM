"""DRIVE: how much audio the FT-897 needs for full power, one value per band (SETTINGS › FT-897 › TX LEVEL).

The radio's gain from the DATA input to the antenna is not the same on every band (this station, 2026-12-27: FreeDV just
under the ALC at -9 dB on 80 m and at -2.5 dB on 10 m), so one level is too much on one band and too little on another.
DRIVE is added to the level of everything that goes out through DIG: SSB, FREEDV, TUNE / TONE, FT8 and CW TX; their
levels against each other stay. Not to FM (PKT): there the level sets the deviation, not the power.

For the whole station in data\\txdrive.json {"80 m": -6.5}; a band without a value has 0 dB. The band is that of the
frequency on the air (a satellite's uplink, a repeater's input). Cost: a look at the file's time per transmission.
"""
import json
import os

FILE = "txdrive.json"
LIMITS = (-20.0, 0.0)


class Drive:
    """follow: rigfollow.RigFollow of this VFO; bands: [(lo Hz, hi Hz, name)] of app.TX_BANDS."""
    # for TUNE (txauto.AlcTune): alc_ok = so much of the ALC meter (0-15) is allowed, the last 1-2 dB of power are there
    short, limits, alc_ok = "DRV", LIMITS, 2
    name = staticmethod(lambda band: f"DRIVE {band}".rstrip())

    def __init__(self, path, follow, bands):
        self.path, self.follow, self.bands = path, follow, bands
        self._at, self._cfg = None, {}
        self.trial = None               # the level TUNE tries now (txauto.py), in place of the saved one

    def load(self):
        """{band: dB}, read again when another VFO's server has written it."""
        try:
            at = os.stat(self.path).st_mtime_ns
            if at != self._at:
                with open(self.path, encoding="utf-8") as fh:
                    d = json.load(fh)
                names = {b[2] for b in self.bands}
                self._cfg = {k: max(LIMITS[0], min(LIMITS[1], float(v))) for k, v in d.items() if k in names}
                self._at = at
        except FileNotFoundError:
            self._at, self._cfg = None, {}
        except (OSError, ValueError, TypeError, AttributeError):
            pass                            # being written or damaged: the last values stay
        return self._cfg

    def band(self):
        """The band of the frequency on the air, "" outside of them."""
        f = self.follow
        tt = None if f.transmitting() else f.tx_target()
        hz = tt[0] if tt else (f.transmitting() and f.radio_hz()) or f.get_vfo()[0] or 0
        return next((name for lo, hi, name in self.bands if lo <= hz <= hi), "")

    def db(self):
        trial = self.trial
        return self.load().get(self.band(), 0.0) if trial is None else trial

    def set(self, band, db):
        if band not in {b[2] for b in self.bands}:
            raise ValueError(f"no TX band {band!r}")
        db = float(db)
        if not LIMITS[0] <= db <= LIMITS[1]:
            raise ValueError(f"DRIVE is {LIMITS[0]:.0f} to {LIMITS[1]:.0f} dB")
        c = dict(self.load(), **{band: round(db, 1)})
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(c, fh, indent=1)
        os.replace(tmp, self.path)
        self._at = None
        self.trial = None               # set by hand while TUNE searches: this value counts

    def info(self):
        c, band = self.load(), self.band()
        return {"band": band, "db": c.get(band, 0.0), "set": band in c, "bands": dict(c), "limits": LIMITS}


def register(app, drive, same_host):
    """/api/txdrive: GET the band and its DRIVE; POST {band, db}."""
    from flask import jsonify, request

    @app.route("/api/txdrive", methods=["GET", "POST"])
    def api_txdrive():
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
            b = request.get_json(force=True, silent=True) or {}
            try:
                drive.set(str(b.get("band") or ""), b.get("db"))
            except (ValueError, TypeError, OSError) as e:
                return jsonify({"error": str(e)}), 400
        return jsonify(drive.info())
