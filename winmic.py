"""The Windows recording level of a microphone (Core Audio IAudioEndpointVolume), by the name the browser shows.

Pure ctypes, no extra package. Used by MIC CHECK to lower a clipping microphone by itself; only meaningful when the
page runs on this PC (the browser's microphone is then one of this PC's capture devices).
"""
import ctypes
import sys
from ctypes import POINTER, c_float, c_uint, c_ushort, c_void_p, c_wchar_p

E_CAPTURE, DEVICE_STATE_ACTIVE, STGM_READ, CLSCTX_ALL, VT_LPWSTR = 1, 1, 0, 23, 31
CLSID_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
IID_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
IID_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
PKEY_FRIENDLY_NAME = ("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)
# vtable slots (after IUnknown 0-2)
ENUM_ENDPOINTS, COLL_COUNT, COLL_ITEM = 3, 3, 4
DEV_ACTIVATE, DEV_PROPS, PROPS_GET = 3, 4, 5
VOL_SET_DB, VOL_GET_DB, VOL_RANGE = 6, 8, 20


class GUID(ctypes.Structure):
    _fields_ = [("d1", c_uint), ("d2", c_ushort), ("d3", c_ushort), ("d4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        super().__init__()
        ctypes.windll.ole32.CLSIDFromString(c_wchar_p("{" + s + "}"), ctypes.byref(self))


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", c_uint)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                ("ptr", c_void_p), ("pad", c_void_p)]


def _p(x):
    """The address of a ctypes object, as a pointer argument."""
    return c_void_p(ctypes.addressof(x))


def _call(obj, slot, *args):
    """Method `slot` of the COM interface `obj`; args are ctypes values (c_uint, c_float, c_void_p)."""
    fn = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0][slot]
    proto = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *[type(a) for a in args])
    return proto(fn)(obj, *args)


def _release(obj):
    fn = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0][2]
    ctypes.WINFUNCTYPE(c_uint, c_void_p)(fn)(obj)


def _norm(s):
    return " ".join(s.lower().split())


def _with_volume(name, fn):
    """fn(IAudioEndpointVolume, Windows name) for the active capture device whose name the browser's label holds
    (Chrome: "Default - Microphone (Realtek …)" or "Microphone (Realtek …)")."""
    if sys.platform != "win32":
        raise OSError("the Windows microphone level is only on Windows")
    ole = ctypes.windll.ole32
    hr = ole.CoInitializeEx(None, 0)
    objs = []
    try:
        enum = c_void_p()
        ole.CoCreateInstance(ctypes.byref(GUID(CLSID_ENUMERATOR)), None, CLSCTX_ALL,
                             ctypes.byref(GUID(IID_ENUMERATOR)), ctypes.byref(enum))
        if not enum.value:
            raise OSError("Windows audio is not available")
        objs.append(enum)
        coll = c_void_p()
        _call(enum, ENUM_ENDPOINTS, c_uint(E_CAPTURE), c_uint(DEVICE_STATE_ACTIVE), _p(coll))
        objs.append(coll)
        n = c_uint()
        _call(coll, COLL_COUNT, _p(n))
        key = PROPERTYKEY(GUID(PKEY_FRIENDLY_NAME[0]), PKEY_FRIENDLY_NAME[1])
        want, names = _norm(name), []
        for i in range(n.value):
            dev, store, pv = c_void_p(), c_void_p(), PROPVARIANT()
            _call(coll, COLL_ITEM, c_uint(i), _p(dev))
            objs.append(dev)
            _call(dev, DEV_PROPS, c_uint(STGM_READ), _p(store))
            objs.append(store)
            _call(store, PROPS_GET, _p(key), _p(pv))
            label = ctypes.wstring_at(pv.ptr) if pv.vt == VT_LPWSTR and pv.ptr else ""
            ole.PropVariantClear(_p(pv))
            names.append(label)
            if label and want and _norm(label) in want:
                vol = c_void_p()
                iid = GUID(IID_ENDPOINT_VOLUME)
                _call(dev, DEV_ACTIVATE, _p(iid), c_uint(CLSCTX_ALL), c_void_p(None), _p(vol))
                objs.append(vol)
                return fn(vol, label)
        raise OSError(f'no Windows microphone named like "{name}" (there: {", ".join(names) or "none"})')
    finally:
        for o in reversed(objs):
            if o.value:
                _release(o)
        if hr in (0, 1):
            ole.CoUninitialize()


def _get(vol):
    now, lo, hi, step = c_float(), c_float(), c_float(), c_float()
    _call(vol, VOL_GET_DB, _p(now))
    _call(vol, VOL_RANGE, _p(lo), _p(hi), _p(step))
    return now.value, lo.value, hi.value


def level(name):
    """(dB now, min dB, max dB, Windows name) of the microphone the browser calls `name`."""
    return _with_volume(name, lambda vol, label: (*(round(v, 1) for v in _get(vol)), label))


def lower(name, by_db):
    """Lower the microphone's Windows level by by_db, not under its minimum: (old dB, new dB, Windows name)."""
    def run(vol, label):
        now, lo, _ = _get(vol)
        new = max(lo, now - by_db)
        if new > now - 0.5:
            raise OSError(f"{label} is already at its lowest Windows level ({now:.1f} dB)")
        _call(vol, VOL_SET_DB, c_float(new), c_void_p(None))
        return round(now, 1), round(_get(vol)[0], 1), label
    return _with_volume(name, run)
