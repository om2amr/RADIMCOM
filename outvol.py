"""Windows volume of the radio's sound card output (SETTINGS › FT-897 › TX LEVEL › Volume).

The audio for the radio's DATA input (FT8 TX, MIC, TUNE) is scaled by the Windows volume of its output after RADIMCOM's
own level, so the TX meter of the VFO window cannot see it. Too low: the radio does not reach full power; too high: its
input is overdriven (ALC, a wide signal) for no more power. The best value is measured once with TONE (the lowest volume
that still gives full PO) and kept per card in data\\outvol.json as "optimal"; the block shows the volume against it.

The volume is read and set through Windows Core Audio (IMMDeviceEnumerator, IAudioEndpointVolume) with ctypes: no
extra package. Cost: one COM call (well under 1 ms) per request; the page asks only while SETTINGS › FT-897 is open.
"""
import ctypes
import json
import os
import sys
from ctypes import POINTER, byref, c_float, c_int, c_uint, c_void_p, c_wchar_p

if sys.platform == "win32":
    from ctypes import HRESULT, WINFUNCTYPE      # not on Linux (WebRC, webrc.py), there is no volume to read there

SETTINGS_FILE = "outvol.json"     # {"optimal": {card name: dB}}
CLSCTX_ALL = 23
E_RENDER, DEVICE_STATE_ACTIVE, STGM_READ = 0, 1, 0
VT_LPWSTR = 31


class GUID(ctypes.Structure):
    _fields_ = [("d1", c_uint), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort), ("d4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        super().__init__()
        ctypes.oledll.ole32.CLSIDFromString(c_wchar_p("{" + s + "}"), byref(self))


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_uint)]


def _guids():
    return {"clsid_enum": GUID("BCDE0395-E52F-467C-8E3D-C4579291692E"),
            "iid_enum": GUID("A95664D2-9614-4F35-A746-DE8DB63617E6"),
            "iid_vol": GUID("5CDF2C82-841E-4546-9722-0CF74078229A")}


def _call(obj, index, *args, argtypes=()):
    """Method `index` of the COM interface pointer obj (an HRESULT failure raises OSError)."""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return WINFUNCTYPE(HRESULT, c_void_p, *argtypes)(vtbl[index])(obj, *args)


def _release(obj):
    if obj:
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        WINFUNCTYPE(c_uint, c_void_p)(vtbl[2])(obj)


def _endpoints():
    """[(friendly name, IAudioEndpointVolume pointer)] of the active outputs; the caller releases the pointers."""
    g = _guids()
    ole = ctypes.oledll.ole32
    en, col = c_void_p(), c_void_p()
    ole.CoCreateInstance(byref(g["clsid_enum"]), None, CLSCTX_ALL, byref(g["iid_enum"]), byref(en))
    out = []
    try:
        _call(en, 3, E_RENDER, DEVICE_STATE_ACTIVE, byref(col), argtypes=(c_int, c_uint, POINTER(c_void_p)))
        n = c_uint()
        _call(col, 3, byref(n), argtypes=(POINTER(c_uint),))
        key = PROPERTYKEY(GUID("a45c254e-df1c-4efd-8020-67d146a850e0"), 14)   # PKEY_Device_FriendlyName
        for i in range(n.value):
            dev, store, vol = c_void_p(), c_void_p(), c_void_p()
            pv = (ctypes.c_ubyte * 24)()                                   # PROPVARIANT: vt at 0, pointer at 8
            try:
                _call(col, 4, i, byref(dev), argtypes=(c_uint, POINTER(c_void_p)))
                _call(dev, 4, STGM_READ, byref(store), argtypes=(c_uint, POINTER(c_void_p)))
                _call(store, 5, byref(key), pv, argtypes=(POINTER(PROPERTYKEY), c_void_p))
                vt = ctypes.c_ushort.from_buffer(pv).value
                name = ctypes.wstring_at(c_void_p.from_buffer(pv, 8).value) if vt == VT_LPWSTR else ""
                ole.PropVariantClear(pv)
                _call(dev, 3, byref(g["iid_vol"]), CLSCTX_ALL, None, byref(vol),
                      argtypes=(POINTER(GUID), c_uint, c_void_p, POINTER(c_void_p)))
                out.append((name, vol))
            finally:
                _release(store)
                _release(dev)
    finally:
        _release(col)
        _release(en)
    return out


class _Com:
    """COM for one call on this thread (Flask serves each request on its own thread)."""

    def __enter__(self):
        r = ctypes.windll.ole32.CoInitializeEx(None, 0)    # S_OK / S_FALSE: ours to undo; RPC_E_CHANGED_MODE: not
        self.undo = r in (0, 1)
        return self

    def __exit__(self, *exc):
        if self.undo:
            ctypes.windll.ole32.CoUninitialize()


def _matches(endpoint, name):
    """The card chosen by (part of) its name, as txaudio.find (MME cuts names to 31 characters)."""
    e, n = endpoint.lower(), name.lower()
    return e == n or n in e or (len(n) >= 31 and e.startswith(n))


def _with_volume(name, fn):
    if sys.platform != "win32":
        raise OSError("the Windows volume is only on Windows")
    if not name:
        raise LookupError("no output chosen")
    with _Com():
        eps = _endpoints()
        try:
            hit = [v for n, v in eps if _matches(n, name)]
            if not hit:
                raise LookupError(f"'{name}' is not an active Windows output")
            return fn(hit[0])
        finally:
            for _, v in eps:
                _release(v)


def _read(vol):
    db, lo, hi, step, mute = c_float(), c_float(), c_float(), c_float(), c_int()
    _call(vol, 8, byref(db), argtypes=(POINTER(c_float),))
    _call(vol, 20, byref(lo), byref(hi), byref(step), argtypes=(POINTER(c_float),) * 3)
    _call(vol, 15, byref(mute), argtypes=(POINTER(c_int),))
    return {"db": round(db.value, 1), "min_db": round(lo.value, 1), "max_db": round(hi.value, 1), "mute": bool(mute.value)}


def get(name):
    """{db, min_db, max_db, mute} of the output named like `name`."""
    return _with_volume(name, _read)


def set_db(name, db):
    """Sets the output's volume to db (clipped to its range); returns get()."""
    def fn(vol):
        r = _read(vol)
        v = max(r["min_db"], min(r["max_db"], float(db)))
        _call(vol, 6, c_float(v), None, argtypes=(c_float, c_void_p))
        return _read(vol)
    return _with_volume(name, fn)


CACHE_S = 2.0                     # cached(): the volume is read again at most this often
_cache = {"name": None, "at": -1e9, "v": None}


def cached(name):
    """{db, mute} of the output named like `name`, read at most every CACHE_S (the TX MOD tooltip asks with every
    status while transmitting); None when it cannot be read. One COM call (~7 ms) per CACHE_S, only while asked."""
    import time
    c, now = _cache, time.monotonic()
    if c["name"] != name or now - c["at"] > CACHE_S:
        try:
            r = get(name)
            c["v"] = {"db": r["db"], "mute": r["mute"]}
        except (LookupError, OSError, ValueError):
            c["v"] = None
        c["name"], c["at"] = name, now
    return c["v"]


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    part = lambda k: d.get(k) if isinstance(d, dict) and isinstance(d.get(k), dict) else {}  # noqa: E731
    out = {"optimal": {str(k): float(v) for k, v in part("optimal").items()}}
    if part("restore"):
        out["restore"] = {str(k): float(v) for k, v in part("restore").items()}
    return out


def save(path, cfg):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    os.replace(tmp, path)


class FmVolume:
    """The volume of the radio's output while MIC is armed in FM, for the CTCSS / DCS tone. The radio's PKT input adds a
    pre-emphasis of 6 dB/octave: at the volume that suits the voice (-20 dB here) an 88.5 Hz tone is lost (28 Hz of
    deviation, measured 2026-12-28) and cannot be made louder in the samples. So up() sets FM_DB, `raised` says by how
    much, mictx.py turns the voice down by just that (its deviation stays), and back() returns the volume that was there. It is kept in the settings file meanwhile: after a crash recover() returns it.
    Cost: a few COM calls (~7 ms each) when FM with MIC begins and ends."""

    FM_DB = 0.0

    def __init__(self, path, get_fn=get, set_fn=set_db):
        self.path, self.get, self.set = path, get_fn, set_fn
        self.name = None                # the output whose volume is up now
        self.raised = 0.0               # ... by how many dB

    def _keep(self, name, db):
        cfg = load(self.path)
        kept = cfg.pop("restore", {})
        kept.pop(name, None)
        if db is not None:
            kept[name] = db
        if kept:
            cfg["restore"] = kept
        save(self.path, cfg)

    def up(self, name):
        if self.name is not None:
            if self.name == name:
                return
            self.back()
        db = self.get(name)["db"]
        if abs(db - self.FM_DB) < 0.5:
            return
        self._keep(name, db)            # on the disk before the volume moves
        self.name = name
        self.set(name, self.FM_DB)
        self.raised = self.FM_DB - db
        _cache["at"] = -1e9

    def back(self):
        if self.name is not None:
            self._back(self.name)
            self.name, self.raised = None, 0.0
            _cache["at"] = -1e9

    def _back(self, name):
        db = load(self.path).get("restore", {}).get(name)
        if db is not None and abs(self.get(name)["db"] - self.FM_DB) < 0.5:   # else it was moved by hand meanwhile: stays
            self.set(name, db)
        self._keep(name, None)

    def recover(self):
        """At the start of the server: a volume left up by a crash."""
        for name in load(self.path).get("restore", {}):
            try:
                self._back(name)
            except (LookupError, OSError, ValueError) as e:
                print(f"volume of {name} not returned: {e}")


def register(app, path, device_fn, same_host, fm_up=lambda: False):
    """/api/outvol: GET {device, db, min_db, max_db, mute, optimal_db}; POST {db} sets the volume, {optimal_db}
    (a number, or null to forget it) keeps the optimum of the card, {apply_optimal: true} sets the volume to it.
    fm_up(): FmVolume holds the volume up now; a POST that moves it is refused then (it would be left where it is)."""
    from flask import jsonify, request

    @app.route("/api/outvol", methods=["GET", "POST"])
    def api_outvol():
        dev = device_fn()
        cfg = load(path)
        try:
            if request.method == "POST":
                if not same_host(request):
                    return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
                body = request.get_json(force=True, silent=True) or {}
                if "optimal_db" in body:
                    if not dev:
                        raise LookupError("no output chosen")
                    o = body["optimal_db"]
                    if o is None or o == "":
                        cfg["optimal"].pop(dev, None)
                    else:
                        o = float(o)
                        if not -96.0 <= o <= 0.0:
                            raise ValueError("optimal -96..0 dB")
                        cfg["optimal"][dev] = round(o, 1)
                    save(path, cfg)
                if fm_up() and (body.get("apply_optimal") or "db" in body):
                    raise ValueError("MIC is armed in FM: the volume is set by itself")
                if body.get("apply_optimal"):
                    if dev not in cfg["optimal"]:
                        raise LookupError("no optimal volume measured for this output")
                    d = set_db(dev, cfg["optimal"][dev])
                elif "db" in body:
                    d = set_db(dev, float(body["db"]))
                else:
                    d = get(dev)
            else:
                d = get(dev)
        except (LookupError, ValueError, TypeError, OSError) as e:
            return jsonify({"device": dev, "optimal_db": cfg["optimal"].get(dev), "fm_up": bool(fm_up()), "error": str(e)}), \
                400 if request.method == "POST" else 200
        return jsonify(dict(d, device=dev, optimal_db=cfg["optimal"].get(dev), fm_up=bool(fm_up())))
