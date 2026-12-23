"""Mode S EHS (Comm-B registers of DF20 / DF21), wind and temperature aloft derived from them, TCAS / ACAS resolution
advisories (BDS 3,0 in Comm-B, the MV field of DF16 and the ADS-B RA broadcast, TC 28 subtype 2).

The radars read registers of the transponder (BDS) and the reply carries 56 bits (MB) without saying which register it
is. 2,0 (call sign) and 3,0 (RA) start with their number; 4,0 (selected vertical intention), 5,0 (track and turn), 6,0
(heading and speed) and 4,4 (meteorological report) do not and are recognised by their status bits and the ranges of
their values. 5,0 and 6,0 often both pass those tests, so a candidate is accepted only when it agrees with the speed and
track the aircraft broadcasts in ADS-B (an aircraft without ADS-B velocity gets no 5,0 / 6,0). Field layouts: ICAO
Doc 9871 and Annex 10 Vol IV; the recognition tests follow the method of pyModeS (TU Delft, Junzi Sun).

Wind: true airspeed and true heading (magnetic heading of 6,0 + declination of WMM2025, magdec.py) against ground speed
and track of 5,0 (or ADS-B), only in straight flight (roll and track rate small) and with 5,0 and 6,0 at most 5 s apart.
Temperature: speed of sound = TAS / Mach. A few dozen integer operations per Comm-B reply; nothing runs without ADS-B.
"""
import collections
import math
import time

import magdec

PAIR_S = 5.0              # 5,0 and 6,0 at most this far apart give a wind
REF_S = 30.0              # ADS-B velocity at most this old is the reference for 5,0 / 6,0
MAX_ROLL = 3.0            # degrees: more = turning, heading and track not comparable
MAX_RATE = 0.5            # deg/s track rate
LAYER_FT = 2000           # wind profile: one layer per 2000 ft
PROFILE_S = 1800          # samples older than 30 min leave the profile
LAYER_MAX = 300           # samples kept per layer
RA_SHOW_S = 60            # an RA stays on the aircraft this long

_decl_cache = {}


def _f(mb, start, n):
    """n bits from bit start (1 = first bit of the 56-bit field, as in Doc 9871) of an int."""
    return (mb >> (56 - (start - 1) - n)) & ((1 << n) - 1)


def _bad(mb, status, start, n):
    """Status bit 0 but the value not 0: not this register."""
    return not _f(mb, status, 1) and _f(mb, start, n) != 0


def _signed(v, width, sign):
    return v - (1 << width) if sign else v


def _angdiff(a, b):
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


# ---------------------------------------------------------------- registers

def bds40(mb):
    if (_bad(mb, 1, 2, 12) or _bad(mb, 14, 15, 12) or _bad(mb, 27, 28, 12) or _bad(mb, 48, 49, 3) or _bad(mb, 54, 55, 2)
            or _f(mb, 40, 8) or _f(mb, 52, 2)):
        return None
    r = {}
    if _f(mb, 1, 1):
        r["sel_alt"] = _f(mb, 2, 12) * 16
    if _f(mb, 14, 1):
        r["fms_alt"] = _f(mb, 15, 12) * 16
    if _f(mb, 27, 1):
        r["qnh"] = round(800 + _f(mb, 28, 12) * 0.1, 1)
    if not r:
        return None
    # selected altitudes are set in hundreds of feet: the 16 ft steps land within 16 ft of a round hundred
    for k in ("sel_alt", "fms_alt"):
        if k in r and (r[k] > 50000 or min(r[k] % 100, 100 - r[k] % 100) > 16):
            return None
    if "qnh" in r and not 900 <= r["qnh"] <= 1080:
        return None
    for k in ("sel_alt", "fms_alt"):
        if k in r:
            r[k] = int(round(r[k] / 100.0) * 100)
    return r


def bds50(mb):
    if _bad(mb, 1, 2, 10) or _bad(mb, 12, 13, 11) or _bad(mb, 24, 25, 10) or _bad(mb, 35, 36, 10) or _bad(mb, 46, 47, 10):
        return None
    r = {}
    if _f(mb, 1, 1):
        r["roll"] = round(_signed(_f(mb, 3, 9), 9, _f(mb, 2, 1)) * 45 / 256, 1)
        if abs(r["roll"]) > 35:
            return None
    if _f(mb, 12, 1):
        r["trk"] = round(_signed(_f(mb, 14, 10), 10, _f(mb, 13, 1)) * 90 / 512 % 360, 1)
    if _f(mb, 24, 1):
        r["gs"] = _f(mb, 25, 10) * 2
    if _f(mb, 35, 1):
        r["trk_rate"] = round(_signed(_f(mb, 37, 9), 9, _f(mb, 36, 1)) * 8 / 256, 2)
    if _f(mb, 46, 1):
        r["tas"] = _f(mb, 47, 10) * 2
    if r.get("gs", 0) > 600 or r.get("tas", 0) > 600 or ("gs" in r and "tas" in r and abs(r["gs"] - r["tas"]) > 200):
        return None
    return r or None


def bds60(mb):
    if _bad(mb, 1, 2, 11) or _bad(mb, 13, 14, 10) or _bad(mb, 24, 25, 10) or _bad(mb, 35, 36, 10) or _bad(mb, 46, 47, 10):
        return None
    r = {}
    if _f(mb, 1, 1):
        r["hdg"] = round(_signed(_f(mb, 3, 10), 10, _f(mb, 2, 1)) * 90 / 512 % 360, 1)
    if _f(mb, 13, 1):
        r["ias"] = _f(mb, 14, 10)
    if _f(mb, 24, 1):
        r["mach"] = round(_f(mb, 25, 10) * 2.048 / 512, 3)
    if _f(mb, 35, 1):
        r["vr_baro"] = _signed(_f(mb, 37, 9), 9, _f(mb, 36, 1)) * 32
    if _f(mb, 46, 1):
        r["vr_ins"] = _signed(_f(mb, 48, 9), 9, _f(mb, 47, 1)) * 32
    if r.get("ias", 0) > 500 or r.get("mach", 0) > 1.0 or abs(r.get("vr_baro", 0)) > 6000 or abs(r.get("vr_ins", 0)) > 6000:
        return None
    return r or None


def bds44(mb):
    """Meteorological routine air report; it shares bit patterns with others, so it is checked against the ISA too."""
    if _f(mb, 1, 4) > 4 or not _f(mb, 5, 1) or _bad(mb, 35, 36, 11) or _bad(mb, 47, 48, 2) or _bad(mb, 50, 51, 6):
        return None
    ws = _f(mb, 6, 9)
    wd = _f(mb, 15, 9) * 180 / 256
    t = _signed(_f(mb, 25, 10), 10, _f(mb, 24, 1)) * 0.25
    if ws > 250 or not -80 <= t <= 60 or (ws == 0 and wd == 0 and t == 0):
        return None
    return {"wind": [round(wd) % 360, ws], "oat": round(t, 1)}


def _tc(v, n):
    """n-bit two's complement."""
    return v - (1 << n) if v >> (n - 1) else v


HAZARD = ["nil", "light", "moderate", "severe"]


def bds45(mb):
    """Meteorological hazard report (layout as in Doc 9871 / the 1090 MHz Riddle): turbulence, wind shear, microburst,
    icing and wake vortex (0 nil … 3 severe), static air temperature, static pressure, radio height. Each field has a
    status bit; bits 52–56 are reserved."""
    if _f(mb, 52, 5) or not mb:
        return None
    for st, n in ((1, 2), (4, 2), (7, 2), (10, 2), (13, 2), (16, 10), (27, 11), (39, 12)):
        if _bad(mb, st, st + 1, n):
            return None
    r = {}
    for name, st in (("turbulence", 1), ("wind_shear", 4), ("microburst", 7), ("icing", 10), ("wake", 13)):
        if _f(mb, st, 1):
            r[name] = _f(mb, st + 1, 2)
    if _f(mb, 16, 1):
        t = _signed(_f(mb, 18, 9), 9, _f(mb, 17, 1)) * 0.25
        if not -80 <= t <= 60:
            return None
        r["sat"] = t
    if _f(mb, 27, 1):
        p = _f(mb, 28, 11)
        if not 100 <= p <= 1100:
            return None
        r["p"] = p
    if _f(mb, 39, 1):
        h = _f(mb, 40, 12) * 16
        if h > 8000:
            return None
        r["rh"] = h
    return r or None


def bds51(mb):
    """Position report coarse (Eurocontrol "Mode S Specific Services", BDS 5,1): status, latitude and longitude as 20-bit
    two's complement of 360/2^20 °, pressure altitude as 15-bit two's complement of 8 ft."""
    if not _f(mb, 1, 1):
        return None
    lat = _tc(_f(mb, 2, 20), 20) * 360 / 1048576
    lon = _tc(_f(mb, 22, 20), 20) * 360 / 1048576
    alt = _tc(_f(mb, 42, 15), 15) * 8
    if abs(lat) > 90 or not -1500 <= alt <= 60000:
        return None
    return {"lat": round(lat, 5), "lon": round(lon, 5), "alt": alt}


FOM = {0: "no navigation", 1: "RNP 20 (INS)", 2: "RNP 5 (VOR/DME)", 3: "RNP 1 (DME/DME, GNSS)", 4: "DGNSS 10 m",
       5: "DGNSS 2.5 m", 11: "RNP 1 GNSS height", 12: "DGNSS 10 m height", 13: "DGNSS 2.5 m height"}


def bds52(mb):
    """Position report fine (BDS 5,2): status, FOM / source (bits 2–5), fine latitude and longitude (18-bit two's
    complement of 90/2^24 °, to be added to the coarse ones of 5,1), altitude (pressure, or GNSS height for FOM ≥ 11)."""
    if not _f(mb, 1, 1):
        return None
    fom = _f(mb, 2, 4)
    alt = _tc(_f(mb, 42, 15), 15) * 8
    if fom not in FOM or not -1500 <= alt <= 60000:
        return None
    return {"fom": fom, "dlat": _tc(_f(mb, 6, 18), 18) * 90 / 16777216, "dlon": _tc(_f(mb, 24, 18), 18) * 90 / 16777216,
            "alt": alt, "gnss": fom >= 11}


def _isa_p(alt_ft):
    """ISA static pressure (hPa) at a pressure altitude."""
    if alt_ft <= 36089:
        return 1013.25 * (1 - 6.87559e-6 * alt_ft) ** 5.25588
    return 226.32 * math.exp(-4.80634e-5 * (alt_ft - 36089))


def _ok45(x, a):
    """A 4,5 only when its temperature (and pressure, when sent) fit the altitude of the aircraft."""
    if a.get("alt") is None or "sat" not in x or abs(x["sat"] - isa_temp(a["alt"])) > 25:
        return False
    return "p" not in x or abs(x["p"] - _isa_p(a["alt"])) <= 30


def _ok51(x, a, now):
    if a.get("lat") is None or now - (a.get("pos_time") or 0) > 60 or a.get("alt") is None:
        return False
    d = math.hypot(x["lat"] - a["lat"], (x["lon"] - a["lon"]) * math.cos(math.radians(a["lat"])))
    return d < 0.1 and abs(x["alt"] - a["alt"]) <= 300


def _ok52(x, a):
    ref = a.get("alt_geo") if x["gnss"] else a.get("alt")
    return ref is not None and abs(x["alt"] - ref) <= (500 if x["gnss"] else 300)


def summary(bds, f):
    """Short text of a decoded register (the aircraft's register table and the MESSAGES)."""
    if bds == "4,0":
        return " · ".join(x for x in (f"MCP {f['sel_alt']} ft" if "sel_alt" in f else "", f"FMS {f['fms_alt']} ft" if "fms_alt" in f else "",
                                      f"QNH {f['qnh']} hPa" if "qnh" in f else "") if x)
    if bds == "4,4":
        return f"wind {f['wind'][0]:03d}°/{f['wind'][1]} kt · OAT {f['oat']:+.0f} °C"
    if bds == "4,5":
        hz = [f"{k.replace('_', ' ')} {HAZARD[f[k]]}" for k in ("turbulence", "wind_shear", "microburst", "icing", "wake") if f.get(k)]
        rest = [f"SAT {f['sat']:+.0f} °C" if "sat" in f else "", f"{f['p']} hPa" if "p" in f else "",
                f"radio height {f['rh']} ft" if "rh" in f else ""]
        return " · ".join(x for x in (hz or ["no hazards"]) + rest if x)
    if bds == "5,0":
        return " · ".join(x for x in (f"roll {f['roll']:+.1f}°" if "roll" in f else "", f"trk {f['trk']:.0f}°" if "trk" in f else "",
                                      f"GS {f['gs']} kt" if "gs" in f else "", f"TAS {f['tas']} kt" if "tas" in f else "") if x)
    if bds == "5,1":
        return f"{f['lat']:.4f}, {f['lon']:.4f} · {f['alt']} ft"
    if bds == "5,2":
        return f"{FOM[f['fom']]} · {'GNSS height' if f['gnss'] else 'pressure alt'} {f['alt']} ft"
    if bds == "6,0":
        return " · ".join(x for x in (f"hdg {f['hdg']:.0f}° mag" if "hdg" in f else "", f"IAS {f['ias']} kt" if "ias" in f else "",
                                      f"M {f['mach']:.3f}" if "mach" in f else "",
                                      f"{f['vr_baro']:+d} ft/min" if "vr_baro" in f else "") if x)
    return ""


# ---------------------------------------------------------------- TCAS / ACAS resolution advisory

def ra(field):
    """RA of a 56-bit BDS 3,0 / MV field (or the ME of TC 28/2: bits 9-56 are the same). None when no RA is in it.
    Returns {"text", "threat", "ended"}."""
    ara1 = _f(field, 9, 1)
    ara = [_f(field, 9 + i, 1) for i in range(7)]          # bits 41-47 of the ARA
    rac = _f(field, 23, 4)
    rat = _f(field, 27, 1)
    mte = _f(field, 28, 1)
    tti = _f(field, 29, 2)
    if _f(field, 16, 7) >= 48 or tti == 3:
        return None
    if not ara1 and not (mte and any(ara[1:])) and not rat:
        return None
    if ara1:
        sense = "DESCEND" if ara[2] else "CLIMB"
        if ara[6]:
            words = [sense]
            if ara[3]:
                words.append("increase")
            if ara[4]:
                words.append("reversal")
            if ara[5]:
                words.append("crossing")
        elif ara[1]:                                       # corrective vertical speed limit
            words = ["LEVEL OFF", f"(no {'climb' if ara[2] else 'descent'})"]
        else:
            words = ["MONITOR VERTICAL SPEED", f"(no {'climb' if ara[2] else 'descent'})"]
        text = " ".join(words)
    elif mte and any(ara[1:]):
        parts = [n for b, n in zip(ara[1:], ("correct up", "climb", "correct down", "descend", "crossing", "reversal")) if b]
        text = "MULTIPLE THREATS: " + ", ".join(parts)
    else:
        text = "CLEAR OF CONFLICT"
    if mte and ara1:
        text += " · multiple threats"
    lims = [n for i, n in enumerate(("not below", "not above", "not left", "not right")) if rac >> (3 - i) & 1]
    if lims:
        text += " · " + ", ".join(lims)
    threat = None
    if tti == 1:
        threat = f"{_f(field, 31, 24):06X}"
    elif tti == 2:
        rng = _f(field, 44, 7)
        brg = _f(field, 51, 6)
        threat = " ".join(x for x in (f"{(rng - 1) / 10:.1f} NM" if rng else "", f"{6 * (brg - 1) + 3}°" if brg else "") if x) or None
    return {"text": text, "threat": threat, "ended": bool(rat)}


# ---------------------------------------------------------------- Comm-B of one aircraft

def _score50(c, a):
    s, n = 0.0, 0
    if c.get("gs") is not None and a.get("gs") is not None:
        s += abs(c["gs"] - a["gs"]) / 50
        n += 1
    if c.get("trk") is not None and a.get("track") is not None:
        s += _angdiff(c["trk"], a["track"]) / 30
        n += 1
    return s / n if n else None


def _score60(c, a):
    s, n = 0.0, 0
    if c.get("hdg") is not None and a.get("track") is not None:
        s += _angdiff(c["hdg"], a["track"]) / 40         # heading = track ± drift ± declination
        n += 1
    if c.get("vr_baro") is not None and a.get("vrate") is not None:
        s += abs(c["vr_baro"] - a["vrate"]) / 1500
        n += 1
    if c.get("ias") is not None and a.get("gs") is not None and c["ias"] > a["gs"] + 100:
        s += 2                                            # IAS is never much above GS at altitude (only in headwind low)
    return s / n if n else None


# BDS 1,7 (common usage GICB capability report): bit k (1-based) of the MB says register GICB[k - 1] is supported
GICB = ["0,5", "0,6", "0,7", "0,8", "0,9", "0,A", "2,0", "2,1", "4,0", "4,1", "4,2", "4,3", "4,4", "4,5", "4,8", "5,0",
        "5,1", "5,2", "5,3", "5,4", "5,5", "5,6", "5,F", "6,0"]


def bds17(mb):
    """GICB capability report: the list of registers, or None. Bits 25–56 are reserved (zero), and an aircraft that answers
    Comm-B supports 2,0 (identification), so that bit must be set."""
    if mb & 0xFFFFFFFF:
        return None
    caps = [GICB[i] for i in range(24) if (mb >> (55 - i)) & 1]
    return caps if "2,0" in caps and len(caps) >= 2 else None


def commb(mb, a, now):
    """The register of a Comm-B reply of aircraft a (dict of adsb.py). Returns (bds, fields) or (None, None).
    When the aircraft sent its capability report (1,7, a["gicb"]), registers it does not support are not considered."""
    ref = now - a.get("_vel_t", 0) <= REF_S
    if mb >> 48 == 0x30:
        x = ra(mb)
        return ("3,0", {"ra": x}) if x else (None, None)
    caps = a.get("gicb")
    has = (lambda b: b in caps) if caps else (lambda b: True)
    c17 = bds17(mb)
    c40 = bds40(mb) if has("4,0") else None
    if c17:
        return ("1,7", {"gicb": c17}) if not c40 else (None, None)
    c44 = bds44(mb) if has("4,4") else None
    c50 = bds50(mb) if ref and has("5,0") else None
    c60 = bds60(mb) if ref and has("6,0") else None
    s50 = _score50(c50, a) if c50 else None
    s60 = _score60(c60, a) if c60 else None
    good = [(s, b, c) for s, b, c in ((s50, "5,0", c50), (s60, "6,0", c60)) if s is not None and s <= 1.0]
    good.sort(key=lambda x: x[0])
    # 4,5 / 5,1 / 5,2 do not say what they are either: only from an aircraft whose 1,7 lists them, and only when they fit
    # its own ADS-B (temperature and pressure to its altitude, position and altitude); with any other fit: ambiguous
    strict = []
    if caps:
        for b, dec, ok in (("4,5", bds45, lambda x: _ok45(x, a)), ("5,1", bds51, lambda x: _ok51(x, a, now)),
                           ("5,2", bds52, lambda x: _ok52(x, a))):
            if b in caps:
                x = dec(mb)
                if x and ok(x):
                    strict.append((b, x))
    if strict:
        return strict[0] if len(strict) == 1 and not good and not c40 and not c44 else (None, None)
    if good and (len(good) == 1 or good[0][0] < 0.5 * good[1][0]):
        if c40 and good[0][0] > 0.3:
            return None, None                            # 4,0 and a loose 5,0 / 6,0: cannot tell
        return good[0][1], good[0][2]
    if good:
        return None, None
    if c40 and c50 is None and c60 is None:
        return "4,0", c40
    if c44 and not c40 and c50 is None and c60 is None and a.get("alt") is not None:
        isa = isa_temp(a["alt"])
        if abs(c44["oat"] - isa) <= 25:
            return "4,4", c44
    return None, None


# ---------------------------------------------------------------- wind and temperature

def isa_temp(alt_ft):
    return 15.0 - 1.98 * min(alt_ft, 36089) / 1000.0


def declination(lat, lon):
    k = (round(lat * 2) / 2, round(lon * 2) / 2)
    d = _decl_cache.get(k)
    if d is None:
        if len(_decl_cache) > 2000:
            _decl_cache.clear()
        d = _decl_cache[k] = magdec.declination(k[0], k[1], 10.0)
    return d


def wind(a, now, qth=None):
    """Wind (from direction, kt) and outside air temperature (°C) of an aircraft from its newest 5,0 and 6,0, or None."""
    b50, b60 = a.get("_b50"), a.get("_b60")
    if not b50 or not b60 or abs(b50["t"] - b60["t"]) > PAIR_S or now - min(b50["t"], b60["t"]) > PAIR_S + 1:
        return None
    if a.get("ground") or a.get("alt") is None or a["alt"] < 1000:
        return None
    if abs(b50.get("roll") or 0) > MAX_ROLL or abs(b50.get("trk_rate") or 0) > MAX_RATE:
        return None
    tas, hdg = b50.get("tas"), b60.get("hdg")
    gs, trk = b50.get("gs"), b50.get("trk")
    if (gs is None or trk is None) and now - a.get("_vel_t", 0) <= PAIR_S:
        gs, trk = a.get("gs"), a.get("track")
    if tas is None or hdg is None or gs is None or trk is None or tas < 100:
        return None
    if a.get("lat") is not None and now - (a.get("pos_time") or 0) < 120:
        dec = declination(a["lat"], a["lon"])
    elif qth:
        dec = declination(qth[0], qth[1])
    else:
        return None
    th, tr = math.radians(hdg + dec), math.radians(trk)
    wx = gs * math.sin(tr) - tas * math.sin(th)
    wy = gs * math.cos(tr) - tas * math.cos(th)
    ws = math.hypot(wx, wy)
    if ws > 250:
        return None
    out = {"u": wx, "v": wy, "kt": ws, "dir": math.degrees(math.atan2(-wx, -wy)) % 360, "oat": None}
    mach = b60.get("mach")
    if mach and mach >= 0.3:
        c = tas * 0.514444 / mach                       # speed of sound, m/s
        t = c * c / (1.4 * 287.05) - 273.15
        if -80 <= t <= 50 and abs(t - isa_temp(a["alt"])) <= 30:
            out["oat"] = t
    return out


class WindAloft:
    """Wind and temperature profile over the station from all aircraft: one layer per 2000 ft, the last 30 min."""

    def __init__(self):
        self.layers = collections.defaultdict(lambda: collections.deque(maxlen=LAYER_MAX))
        self.changed = False

    def add(self, alt_ft, u, v, oat, now):
        self.layers[int(alt_ft // LAYER_FT)].append((now, u, v, oat))
        self.changed = True

    def clear(self):
        self.layers.clear()
        self.changed = True

    def profile(self, now=None):
        now = now or time.time()
        out = []
        for k in sorted(self.layers, reverse=True):
            q = self.layers[k]
            while q and now - q[0][0] > PROFILE_S:
                q.popleft()
            if not q:
                continue
            u = sum(x[1] for x in q) / len(q)
            v = sum(x[2] for x in q) / len(q)
            temps = [x[3] for x in q if x[3] is not None]
            oat = sum(temps) / len(temps) if temps else None
            mid = k * LAYER_FT + LAYER_FT / 2
            # steadiness: length of the mean vector / mean length (1 = all samples the same direction)
            mlen = sum(math.hypot(x[1], x[2]) for x in q) / len(q)
            out.append({"lo": k * LAYER_FT, "hi": (k + 1) * LAYER_FT, "dir": round(math.degrees(math.atan2(-u, -v)) % 360),
                        "kt": round(math.hypot(u, v)), "steady": round(math.hypot(u, v) / mlen, 2) if mlen else None,
                        "oat": round(oat, 1) if oat is not None else None,
                        "isa": round(oat - isa_temp(mid), 1) if oat is not None else None,
                        "n": len(q), "nt": len(temps), "age": round(now - q[-1][0])})
        return out
