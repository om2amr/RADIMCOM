"""ADS-B status fields (DO-260A / DO-260B): what the autopilot does (Target state, TC29), what the aircraft can do and how
good its position is (Operational status, TC31; NIC from the type code of the position; NACv of the velocity).

All of it are bits of messages adsb.py decodes anyway: no samples, no extra work beyond a few shifts per message.
The fields of an aircraft are kept in its "st" dict (raw numbers); the page turns them into text (static/adsbehs.js).

Version 0 transponders (DO-260) send none of these fields in the same places: only their version is taken from TC31."""


def _b(me, k, n=1):
    """n bits of the 56-bit ME field from bit k on (1-based, as in DO-260B)."""
    return (me >> (57 - k - n)) & ((1 << n) - 1)


def target_state(me):
    """TC29 subtype 1 (version 2): autopilot modes, selected heading, accuracy. None for the version 1 layout."""
    if _b(me, 6, 2) != 1:
        return None
    st = {"sel_src": "FMS" if _b(me, 9) else "MCP/FCU", "nacp": _b(me, 40, 4), "nic_baro": _b(me, 44), "sil": _b(me, 45, 2)}
    if _b(me, 30):
        st["sel_hdg"] = round(_b(me, 31, 9) * 180 / 256, 1)
    if _b(me, 47):                         # the mode bits are valid
        st.update(ap=_b(me, 48), vnav=_b(me, 49), alt_hold=_b(me, 50), app=_b(me, 52), tcas=_b(me, 53), lnav=_b(me, 54))
    return st


def op_status(me):
    """TC31: version, capabilities, operational modes, accuracy; {"version": v} only for version 0."""
    v = _b(me, 41, 3)
    st = {"version": v}
    if v not in (1, 2):
        return st
    surface = _b(me, 6, 3) == 1
    st.update(surface=surface, nic_a=_b(me, 44), nacp=_b(me, 45, 4), sil=_b(me, 51, 2), hrd=_b(me, 54),
              ra_active=_b(me, 27), ident=_b(me, 28))
    if v == 2:
        st.update(sil_supp=_b(me, 55), single_ant=_b(me, 30), sda=_b(me, 31, 2), es_in=_b(me, 12))
    if surface:
        st["lw"] = _b(me, 21, 4)
        if v == 2:
            st["uat_in"] = _b(me, 16)
    else:
        st["tcas_op"] = _b(me, 11) if v == 2 else 1 - _b(me, 11)   # version 1: the bit says NOT-TCAS
        st["nic_baro"] = _b(me, 53)
        if v == 2:
            st["gva"] = _b(me, 49, 2)
            st["uat_in"] = _b(me, 19)
    return st


def position(me, tc):
    """The bits of a position message the NIC needs: the type code and NIC supplement B (airborne)."""
    return {"_ptc": tc, "_nic_b": _b(me, 8) if tc >= 9 else 0}


def velocity(me):
    """TC19: NACv (bits 11–13)."""
    return {"nacv": _b(me, 11, 3)}


# containment radius Rc (m) of the type code of a position: (NIC, Rc) or a function of (NIC supplement A, B)
NM = 1852
_RC = {9: (11, 7.5), 10: (10, 25), 12: (7, 0.2 * NM), 14: (5, 1 * NM), 15: (4, 2 * NM), 17: (1, 20 * NM), 18: (0, None),
       20: (11, 7.5), 21: (10, 25), 22: (0, None), 5: (11, 7.5), 6: (10, 25)}


def nic(st):
    """(NIC, Rc metres) of the last position, with the supplements when known (DO-260B table 2-14); None without one."""
    tc = st.get("_ptc")
    if tc is None:
        return None
    a, b = st.get("nic_a", 0), st.get("_nic_b", 0)
    if tc in _RC:
        return _RC[tc]
    if tc in (11, 7):
        return (9, 75) if a else (8, 0.1 * NM)
    if tc == 13:
        return (6, 0.6 * NM if a and b else 0.3 * NM if b else 0.5 * NM)
    if tc == 16:
        return (3, 4 * NM) if a and b else (2, 8 * NM)
    return None                                  # TC8: surface, Rc ≥ 0.2 NM, not split further


def merge(a_st, new):
    """A new st of the aircraft with the new fields and NIC / Rc worked out again (a new dict: the old one may be on its
    way to the page in another thread)."""
    st = {**a_st, **new}
    n = nic(st)
    if n:
        st["nic"], st["rc"] = n[0], (round(n[1], 1) if n[1] is not None else None)
    return st


def text(st):
    """Short text of a TC29 / TC31 message for MESSAGES."""
    p = []
    if "ap" in st:
        modes = [name for k, name in (("ap", "AP"), ("alt_hold", "ALT"), ("vnav", "VNAV"), ("lnav", "LNAV"), ("app", "APP")) if st[k]]
        p.append(" ".join(modes) or "AP off")
    if st.get("sel_hdg") is not None:
        p.append(f"sel hdg {st['sel_hdg']:.0f}°")
    if "version" in st:
        p.append(f"version {st['version']}")
    if "tcas_op" in st:
        p.append("TCAS" if st["tcas_op"] else "no TCAS")
    if "tcas" in st and not st["tcas"]:
        p.append("TCAS off")
    if st.get("ra_active"):
        p.append("RA active")
    if st.get("ident"):
        p.append("IDENT")
    if "nacp" in st:
        p.append(f"NACp {st['nacp']}")
    if "sil" in st:
        p.append(f"SIL {st['sil']}")
    return " · ".join(p)
