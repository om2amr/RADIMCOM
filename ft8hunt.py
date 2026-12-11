"""DECODERS › FT8 › TX › HUNT: call, one after the other, the stations calling CQ that are new for the log on this band
(NEW DXCC, NEW BAND, NEW GRID, NEW CALL, like the HAMLOG call roster), from a clean TX audio frequency.

How it picks: 1 s before the end of every slot (PyFT8 has decoded almost the whole slot by then) the CQs of that slot
are looked at; the best one is answered in the next slot like a double click (ft8qso.Ft8Station.hunt_answer). The
priority is set in SETTINGS › FT-897 › HUNT (hunt_prefs, data\\ft8tx.json): the kinds called and their order (default
NEW DXCC, NEW BAND, NEW GRID, NEW CALL), and within a kind the RARER country first (Rarity: the fewest distinct calls of
it this station decoded in the last RARE_KEEP_S, then the stronger), the STRONGER first or the FARTHER first. Read once
per slot, no cost. A station worked on this band before is
left out, so is one that did not answer us twice or within the last TRY_AGAIN_S, and one the user right clicked ›
STOP CALLING IN HUNT (data\\ft8_hunt_skip.json, the whole station, until CALL IN HUNT AGAIN or CLEAR). While a QSO runs nothing is picked;
when it ends (logged or given up) the next CQ is taken.

CQ DX rule (also for a manual double click, see dx_refusal): a station calling "CQ DX" wants stations of another
continent. We call it only when it is on another continent than ours and at least DX_MIN_KM away (Tunisia from
Slovakia is Africa but only ~1100 km). A directed CQ to a continent ("CQ NA") is called only from that continent;
"CQ POTA / SOTA / WWFF / IOTA / QRP" are fine; other directed CQs (contests "CQ TEST", "CQ WW", a QSY "CQ 290") are
left out by HUNT. A station seen with a "CQ DX" we must not answer is remembered for DX_KEEP_S: its next plain CQ or
its RR73 / 73 at the end of a QSO (tail-ending) is not called either.

Clean TX frequency: the audio waterfall rows of the FT8 decoder (6.25 Hz bins, 2 per second) and every decode mark
where something was transmitted, per slot parity. Before a QSO the TX frequency stays where it is when nothing was
heard there (in our slot parity) for CLEAN_S, else it moves to the place quiet for the longest time (the other
parity counts a little too). The station we call is listened to on its own frequency (RX), we transmit apart (split),
as WSJT-X users are asked to.

Limits: HUNT goes off after 1, 2 or 4 h (SETTINGS › FT-897 › HUNT, default 2 h; press it again to go on), on HALT,
ENABLE TX off, CQ or a band without FT8 TX. It is no unattended operation: the operator stays at the station while it
runs (the HUNT block and the key's tooltip say so).
The country of a call comes from static/callcty.js (the same table as the page).

Cost: one thread waking once per 15 s slot (plus 0.5 s steps while waiting) only while HUNT is on; the frequency
occupancy is 2 x 480 floats updated with each waterfall row (~10 us, 2x/s); the log's calls / grids are read from
data\\hamlog.sqlite when HUNT starts, after each QSO and every 5 min (a few ms for 10 000 QSOs). Rarity: one dict
entry per decode (~7 µs measured, HUNT on or off, so it has learned before HUNT starts) and a merge into data\\ft8_rarity.json
every RARE_SAVE_S.
"""
import json
import os
import re
import sqlite3
import threading
import time

import numpy as np

import ft8tx

PICK_AT_S = 14.0        # into a slot: its CQs are judged, the answer goes in the next slot
TRY_AGAIN_S = 600.0     # a station that did not answer is called again at the earliest after this ...
TRIES_MAX = 2           # ... and at most this many times per HUNT
DX_MIN_KM = 1500        # "CQ DX": nearer stations are never DX for it
DX_KEEP_S = 1800.0      # a "CQ DX" station we must not call is remembered this long (its RR73 / CQ later too)
WORKED_EVERY_S = 300.0
RARE_KEEP_S = 7 * 86400.0   # rarity: the calls of a country decoded within this (all bands, every VFO)
RARE_SAVE_S = 600.0         # ... merged into data\ft8_rarity.json this often
RARE_UNKNOWN = 10 ** 6      # a call without a known country counts as common
LISTEN_S = 60.0         # HUNT waits this long after start for the frequency occupancy (2 slots of each parity)
CLEAN_S = 180.0         # TX frequency kept when nothing was heard there for this long
RETRY_OTHER_S = 45.0    # a message sent again without an answer: moved when the other parity was busy there of late
                        # (its last slot or the one before: the other parity's slots start every 30 s)
BIN_HZ = 6.25
NBINS = 480             # 0..3000 Hz, as ft8.Ft8Decoder._wf_row
# a waterfall bin >= 6 dB above the row's floor (0.25 dB steps) ... Measured 2026-12-07 on a full 20 m (15-18 decodes
# a slot): 4 dB marked 70 % of the band busy (noise), 6 dB ~45 %, still 95-99 % of the decoded signals' bins
ROW_THR = 24
RATE_A = 0.2            # how often a place is busy: per slot of its parity, ~5 slots (2.5 min) of memory
ROW_MIN = 3             # ... in at least 3 rows (1.5 s) of a slot: something was sent there
SIG_BINS = 8            # an FT8 signal: 8 tones = 50 Hz
GUARD_BINS = 2          # kept free on both sides of our signal
# a place chosen by itself: inside the radio's TX filter, ft8tx.TX_AUTO_MIN..TX_AUTO_MAX (read at each choice: BW TEST
# may change them)
OK_MODIFIERS = ("POTA", "SOTA", "WWFF", "IOTA", "BOTA", "LOTA", "QRP")
CONTINENTS = ("EU", "AF", "AS", "NA", "SA", "OC", "AN")
NEED_RANK = {"dxcc": 0, "band": 1, "grid": 2, "call": 3}
NEED_TEXT = {"dxcc": "NEW DXCC", "band": "NEW BAND", "grid": "NEW GRID", "call": "NEW CALL"}

# ---------- country and continent of a callsign (static/callcty.js) ----------
CTY_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "callcty.js")
SUFFIX = {"P", "M", "QRP", "QRPP", "A", "B", "R", "T", "LH", "J", "X", "LGT"}
EU_CC = {"al", "ad", "at", "by", "be", "ba", "bg", "hr", "cz", "dk", "ee", "fo", "fi", "ax", "fr", "de", "gi", "gr",
         "hu", "is", "ie", "im", "je", "gg", "it", "xk", "lv", "li", "lt", "lu", "mt", "md", "mc", "me", "nl", "mk", "no",
         "pl", "pt", "ro", "ru", "sm", "rs", "sk", "si", "es", "se", "ch", "ua", "va", "sj", "gb-eng", "gb-sct",
         "gb-wls", "gb-nir"}
NOT_EU = {"Madeira": "AF", "Canary Islands": "AF", "Ceuta and Melilla": "AF", "Greenland": "NA"}
CC_CONT = {"us": "NA", "ca": "NA", "mx": "NA", "jp": "AS", "cn": "AS", "kr": "AS", "in": "AS", "br": "SA", "ar": "SA",
           "cl": "SA", "au": "OC", "nz": "OC", "za": "AF", "kz": "AS", "tr": "AS", "il": "AS", "cy": "AS", "am": "AS",
           "ge": "AS", "az": "AS", "ma": "AF", "dz": "AF", "tn": "AF", "eg": "AF", "ly": "AF"}
_cty = None


def _cty_load():
    global _cty
    m = {}
    try:
        with open(CTY_JS, encoding="utf-8") as f:
            text = f.read()
        body = text[text.index("CALLCTY_TABLE"):text.index("];")]
    except (OSError, ValueError):
        _cty = m
        return
    for row in re.findall(r'"([^"]+)"', body):
        parts = row.split(" ", 2)
        if len(parts) < 3:
            continue
        v = (parts[1], parts[2])
        for spec in parts[0].split(","):
            r = spec.split("-")
            if len(r) == 1:
                m[spec] = v
                continue
            head = r[0][:-1]
            for c in range(ord(r[0][-1]), ord(r[1][-1]) + 1):
                m[head + chr(c)] = v
    _cty = m


def country(call):
    """(flag code, name) of a callsign's country ("OM3ABC", "EA8/OM3ABC", "<OM3ABC>", "OM3ABC/P"), or None; the
    longest prefix (up to 4 characters) wins, as callCountry() of the page."""
    if not call:
        return None
    c = str(call).upper().replace("<", "").replace(">", "")
    if not c or "..." in c:
        return None
    parts = [p for p in c.split("/") if p]
    if any(p in ("MM", "AM") for p in parts):
        return None
    parts = [p for p in parts if p not in SUFFIX and not re.fullmatch(r"\d", p)]
    if not parts:
        return None
    p = min(parts, key=len) if len(parts) > 1 else parts[0]
    if not re.fullmatch(r"[A-Z0-9]+", p) or (len(parts) == 1 and not (re.search(r"\d", p) and re.search(r"[A-Z]", p))):
        return None
    if _cty is None:
        _cty_load()
    for n in range(min(4, len(p)), 0, -1):
        v = _cty.get(p[:n])
        if v:
            return v
    return None


def dxcc_key(call):
    """The country as the HAMLOG roster counts it (hlCtyKey): its name, "" for the mixed "United Kingdom" row."""
    v = country(call)
    return v[1] if v and v[1] != "United Kingdom" else ""


# ---------- rarity: how rarely this station hears a country ----------
class Rarity:
    """The distinct calls of each country this station decoded in FT8 within RARE_KEEP_S: fewer = rarer here (its own
    reception, nothing from the internet). {country: {call: last time}} in `path` (None: memory only). Every VFO process
    decoding FT8 learns and merges into the file every RARE_SAVE_S (per call the newest time wins), so the processes do
    not overwrite each other."""

    def __init__(self, path=None, clock=time.time):
        self.path, self.clock = path, clock
        self.lock = threading.Lock()
        self.dirty = False
        self.saved = clock()
        self.seen = self._read()
        self._prune()

    def _read(self):
        if not self.path:
            return {}
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return {}
        return {k: {c: float(t) for c, t in v.items()} for k, v in d.items() if isinstance(v, dict)} \
            if isinstance(d, dict) else {}

    def _prune(self):
        old = self.clock() - RARE_KEEP_S
        for k in list(self.seen):
            v = {c: t for c, t in self.seen[k].items() if t >= old}
            if v:
                self.seen[k] = v
            else:
                del self.seen[k]

    def feed(self, msg):
        """A decode: its sender counts for its country."""
        m = ft8tx.parse(msg)
        k = m and dxcc_key(m["from"])
        if not k:
            return
        now = self.clock()
        with self.lock:
            self.seen.setdefault(k, {})[m["from"]] = now
            self.dirty = True
        if now - self.saved >= RARE_SAVE_S:
            self.save()

    def count(self, call):
        """Distinct calls of the country of `call` heard (RARE_UNKNOWN without a country)."""
        k = dxcc_key(call)
        return len(self.seen.get(k, ())) if k else RARE_UNKNOWN

    def save(self):
        with self.lock:
            self.saved = self.clock()
            if not self.dirty or not self.path:
                return
            for k, v in self._read().items():         # the other processes' calls
                mine = self.seen.setdefault(k, {})
                for c, t in v.items():
                    if t > mine.get(c, 0):
                        mine[c] = t
            self._prune()
            self.dirty = False
            tmp = f"{self.path}.{os.getpid()}.tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({k: {c: round(t) for c, t in v.items()} for k, v in self.seen.items()}, f,
                              separators=(",", ":"))
                os.replace(tmp, self.path)
            except OSError:
                pass                                    # the next save tries again


def continent(call):
    """EU / AF / AS / NA / SA / OC of a callsign, None when not known. Russia: 8, 9, 0 in the call = Asia; Türkiye:
    TA1 = Europe."""
    v = country(call)
    if not v:
        c = str(call or "").upper()
        return "EU" if c.startswith("GB") else None
    cc, name = v
    c = str(call).upper().replace("<", "").replace(">", "")
    if name in NOT_EU:
        return NOT_EU[name]
    if cc == "ru":
        m = re.match(r"^[A-Z]{1,2}(\d)", c)
        return "AS" if m and m.group(1) in "890" else "EU"
    if cc == "tr":
        return "EU" if c.startswith("TA1") else "AS"
    if cc in EU_CC:
        return "EU"
    return CC_CONT.get(cc)


def cq_parts(msg):
    """("CQ" modifier or "", from-call, grid or "") of a CQ message, None when it is not a CQ."""
    t = ft8tx.normalize(msg).split(" ")
    if not t or t[0] != "CQ" or len(t) < 2:
        return None
    mod = ""
    if len(t) >= 3 and not ft8tx.is_call(t[1]) and ft8tx.is_call(t[2]):
        mod, t = t[1], ["CQ"] + t[2:]
    call = ft8tx.bare(t[1])
    grid = t[2] if len(t) > 2 and ft8tx.is_grid(t[2]) else ""
    return mod, call, grid


def cq_refusal(mod, call, km, my_call, strict=False):
    """Why we must not answer a directed CQ ("" = we may). strict (HUNT): contest / QSY / unknown modifiers too."""
    if not mod or mod in OK_MODIFIERS:
        return ""
    mine = continent(my_call)
    if mod == "DX":
        theirs = continent(call)
        if mine and theirs and mine == theirs:
            return f"{call} calls CQ DX and is in {theirs} like us"
        if km is not None and km < DX_MIN_KM:
            return f"{call} calls CQ DX and is only {km} km away"
        if (not mine or not theirs) and km is None:
            return f"{call} calls CQ DX, its continent and distance are not known"
        return ""
    if mod in CONTINENTS:
        return "" if mine == mod else f"{call} calls CQ {mod} only"
    return f"{call} calls CQ {mod}" if strict else ""


class DxList:
    """Stations seen calling CQ DX (or another directed CQ) that we must not call, for DX_KEEP_S. Fed with every
    decode (one dict lookup per decode, a parse only for directed CQs)."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.calls = {}             # call -> (time, reason)

    def feed(self, msg, km, my_call):
        if not msg.startswith("CQ "):
            return
        p = cq_parts(msg)
        if not p or not p[0]:
            return
        why = cq_refusal(p[0], p[1], km, my_call)
        if why:
            self.calls[p[1]] = (self.clock(), why)

    def why(self, call):
        e = self.calls.get(call)
        if not e:
            return ""
        if self.clock() - e[0] > DX_KEEP_S:
            del self.calls[call]
            return ""
        return f"{e[1]} ({(self.clock() - e[0]) / 60:.0f} min ago)"


def dx_refusal(msg, km, my_call, dxlist):
    """Why a decode must not be answered (manual double click and HUNT): a CQ DX / directed CQ not for us, or a station
    remembered from such a CQ (its RR73 / 73 / plain CQ now). "" = it may be answered."""
    m = ft8tx.parse(msg)
    if not m:
        return ""
    if m["to"] == my_call:          # it calls us: always fine
        return ""
    p = cq_parts(msg)
    if p and p[0]:
        why = cq_refusal(p[0], p[1], km, my_call)
        if why:
            return why
    return dxlist.why(m["from"]) if dxlist is not None else ""


# ---------- the log: what is new on a band ----------
class Worked:
    """The calls, countries and grids of the log per band: HAMLOG (data\\hamlog.sqlite, read only) + RADIMCOM's own
    FT8 ADIF (QSOs not yet in HAMLOG) + the QSOs of this HUNT."""

    def __init__(self, db_path, adif_path):
        self.db_path, self.adif_path = db_path, adif_path
        self.calls, self.cty, self.grids = {}, {}, {}
        self.at = -1e9

    def _add(self, call, band, grid):
        call, band = (call or "").upper(), (band or "").lower()
        if not call or not band:
            return
        self.calls.setdefault(call, set()).add(band)
        k = dxcc_key(call)
        if k:
            self.cty.setdefault(k, set()).add(band)
        g = (grid or "")[:4].upper()
        if ft8tx.is_grid(g):
            self.grids.setdefault(g, set()).add(band)

    def load(self):
        import ft8qso
        self.calls, self.cty, self.grids = {}, {}, {}
        self.at = time.monotonic()
        try:
            c = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=5)
            try:
                for call, band, grid in c.execute("SELECT call, band, SUBSTR(IFNULL(gridsquare,''),1,4) FROM qso "
                                                  "GROUP BY 1, 2, 3"):
                    self._add(call, band, grid)
            finally:
                c.close()
        except sqlite3.Error:
            pass                    # no HAMLOG yet: only the FT8 ADIF
        for f in ft8qso.adif_records(self.adif_path):
            band = f.get("band") or (ft8tx.band_of(float(f["freq"]) * 1e6) if f.get("freq") else "")
            self._add(f.get("call"), band, f.get("gridsquare"))

    def need(self, call, grid, band):
        """"dxcc" | "band" | "grid" | "call" (new for the log on this band), "b4" (worked on this band) or "" (worked
        on another band, nothing new)."""
        if time.monotonic() - self.at > WORKED_EVERY_S:
            self.load()
        k = dxcc_key(call)
        if k and k not in self.cty:
            return "dxcc"
        if k and band not in self.cty[k]:
            return "band"
        bands = self.calls.get(call.upper())
        if bands and band in bands:
            return "b4"
        if grid and band not in self.grids.get(grid, ()):
            return "grid"
        return "call" if not bands else ""


# ---------- clean TX frequency ----------
class Occupancy:
    """Per slot parity and 6.25 Hz bin: when something was last sent there (waterfall rows + decodes)."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.last = np.full((2, NBINS), -1e12)
        self.rate = np.zeros((2, NBINS))       # how often busy: per slot rate * (1 - RATE_A) + busy * RATE_A
        self.dec = np.zeros((2, NBINS), bool)  # decoded there since that parity's last slot edge
        self.cnt = np.zeros(NBINS, np.int16)
        self.cnt_parity = None
        self.since = None           # first row seen

    def on_row(self, row, edge, parity):
        q = np.frombuffer(row, np.uint8)
        if q.size != NBINS:
            return
        now = self.clock()
        if self.since is None:
            self.since = now
        if (edge or parity != self.cnt_parity) and self.cnt_parity is not None:
            p = self.cnt_parity
            busy = (self.cnt >= ROW_MIN) | self.dec[p]
            self.last[p][busy] = now
            self.rate[p] = self.rate[p] * (1 - RATE_A) + busy * RATE_A
            self.dec[p][:] = False
            self.cnt[:] = 0
        self.cnt_parity = parity
        self.cnt += q >= ROW_THR

    def on_decode(self, df, parity):
        if df is None or parity not in (0, 1):
            return
        lo = max(0, int(df / BIN_HZ))
        self.last[parity][lo:lo + SIG_BINS] = self.clock()
        self.dec[parity][lo:lo + SIG_BINS] = True

    def heard_s(self):
        return 0.0 if self.since is None else self.clock() - self.since

    @staticmethod
    def _win(a, how):
        """Over our window starting at each bin (signal + guards): max or mean of a; outside the band: the worst."""
        w = SIG_BINS + 2 * GUARD_BINS
        v = np.lib.stride_tricks.sliding_window_view(a, w)
        v = v.max(axis=1) if how == "max" else v.mean(axis=1)
        out = np.full(NBINS, np.inf)
        out[GUARD_BINS:GUARD_BINS + v.size] = v
        return out

    def quiet(self, parity):
        """Seconds since something was sent in our window starting at each bin (signal + guards), for one parity."""
        return self.clock() - self._win(self.last[parity], "max")

    def choose(self, parity, cur_hz, retry=False, auto=True):
        """(TX audio Hz, quiet seconds there): the current one when it is quiet for CLEAN_S, else the quietest. On a
        full band (nothing quiet for long) the place used least often of late wins. retry: our message goes again without
        an answer; our own slots were not heard while we sent, so the current place is kept only when the other parity
        was quiet there for RETRY_OTHER_S too (a station sending there is answered in our parity, often on its own
        frequency: over us). auto False (AUTO Hz key off): always the current one."""
        mine, other = self.quiet(parity), self.quiet(1 - parity)
        lo, hi = int(ft8tx.TX_AUTO_MIN / BIN_HZ), int(ft8tx.TX_AUTO_MAX / BIN_HZ)
        cur = int(round(cur_hz / BIN_HZ))
        if not auto:
            return int(cur_hz), float(mine[min(max(cur, 0), NBINS - 1)])
        if lo <= cur <= hi and mine[cur] >= CLEAN_S and (not retry or other[cur] >= RETRY_OTHER_S):
            return int(cur_hz), float(mine[cur])
        cap = 900.0
        score = (np.minimum(mine, cap) + 0.25 * np.minimum(other, cap)
                 - 600 * self._win(self.rate[parity], "mean") - 150 * self._win(self.rate[1 - parity], "mean"))
        idx = np.arange(NBINS)
        score = score - np.abs(idx - cur) * 1e-3          # a tie: nearest to where we are
        score[:lo], score[hi + 1:] = -1e9, -1e9
        best = int(np.argmax(score))
        return int(round(best * BIN_HZ)), float(mine[best])


# ---------- HUNT ----------
class Hunter:
    def __init__(self, station, db_path, clock=time.time, rarity_path=None, skip_path=None):
        self.station, self.clock = station, clock
        self.skip_path, self.skip, self._skip_mt = skip_path, set(), None   # calls not to call (data\ft8_hunt_skip.json)
        self._skip_read()
        self.worked = Worked(db_path, station.adif_path)
        self.rarity = Rarity(rarity_path, clock)
        self.occ = Occupancy(clock)
        self.dx = DxList(clock)
        self.on = False
        self.until = 0.0
        self.hours = 2
        self.pool = []              # this slot's CQs: decode dicts + "slot"
        self.tried = {}             # call -> [times called, last time]
        self.calling = None         # the call answered last (to count a failure when the QSO gives up)
        self.n_qso = 0
        self.note = ""              # what HUNT does / why it waits (shown in the bar)
        self.lock = threading.Lock()
        self._thread = None
        self._wake = threading.Event()
        self._logged = None

    # --- fed by the station's VFO process ---
    def on_decode(self, d, my_call):
        msg = d.get("msg") or ""
        p = ft8tx_slot_parity(d.get("time"))
        self.occ.on_decode(d.get("df"), p)
        self.dx.feed(msg, d.get("km"), my_call)
        self.rarity.feed(msg)
        if self.on and msg.startswith("CQ "):
            slot = _slot_of(d.get("time"), self.clock())
            if slot is not None:
                with self.lock:
                    self.pool.append(dict(d, slot=slot))

    def on_row(self, row, edge, parity):
        self.occ.on_row(row, edge, parity)

    # --- the calls HUNT leaves out (right click on a station › STOP CALLING IN HUNT), one file for the station ---
    def _skip_read(self):
        """The list again when the file changed (another VFO process may have saved it): one stat per call."""
        if not self.skip_path:
            return
        try:
            mt = os.path.getmtime(self.skip_path)
        except OSError:
            return
        if mt == self._skip_mt:
            return
        self._skip_mt = mt
        try:
            with open(self.skip_path, encoding="utf-8") as f:
                d = json.load(f)
            self.skip = {str(c).upper() for c in d if c} if isinstance(d, list) else set()
        except (OSError, ValueError):
            pass

    def set_skip(self, call, on):
        """on: HUNT never calls `call`; off: it may again. call "*" with on=False empties the list."""
        self._skip_read()
        call = ft8tx.bare(str(call or "").strip().upper())
        if call == "*" and not on:
            self.skip = set()
        elif re.fullmatch(r"[A-Z0-9/]{3,13}", call) and re.search(r"\d", call):
            (self.skip.add if on else self.skip.discard)(call)
        else:
            raise ValueError(f"'{call}' is not a callsign")
        if self.skip_path:
            tmp = self.skip_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(sorted(self.skip), f, indent=0)
            os.replace(tmp, self.skip_path)
            self._skip_mt = os.path.getmtime(self.skip_path)

    def retry_hz(self, parity, cur_hz):
        """Our message goes again without an answer (ft8qso, a QSO step or CQ repeated): the TX audio Hz for it, moved
        when the place looks busy now (Occupancy.choose retry), else cur_hz. Nothing known yet: cur_hz."""
        if self.occ.heard_s() < LISTEN_S:
            return int(cur_hz)
        return self.occ.choose(parity, cur_hz, retry=True)[0]

    # --- on / off ---
    def start(self):
        self.worked.load()
        self.on = True
        self.hours = self.station.cfg.get("hunt_h") or 2   # SETTINGS › FT-897 › HUNT: 1 | 2 | 4 h
        self.until = self.clock() + 3600.0 * self.hours
        self.tried, self.calling, self.n_qso = {}, None, 0
        self._logged = self.station.n_logged
        self.note = "listening"
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="ft8-hunt", daemon=True)
            self._thread.start()
        self._wake.set()

    def stop(self, why=""):
        if self.on:
            self.on = False
            self.note = why
            self._wake.set()

    def status(self):
        self._skip_read()
        return {"on": self.on, "note": self.note, "n": self.n_qso, "skip": sorted(self.skip),
                "left": max(0, round(self.until - self.clock())) if self.on else None}

    # --- the loop ---
    def _run(self):
        while self.on:
            now = self.clock()
            if now > self.until:
                self.stop(f"HUNT off after {self.hours} h")
                self.station.changed()
                break
            t = now % ft8tx.CYCLE_S
            if t < PICK_AT_S:
                self._wake.wait(min(0.5, PICK_AT_S - t))
                self._wake.clear()
                continue
            try:
                self.tick(int(now // ft8tx.CYCLE_S))
            except Exception as e:  # noqa: BLE001  (HUNT must not stop the station)
                self.stop(f"HUNT error: {e}")
            self.station.changed()
            self._wake.wait(max(0.1, ft8tx.CYCLE_S - (self.clock() % ft8tx.CYCLE_S)))   # past this slot's pick
            self._wake.clear()

    def tick(self, slot):
        """Judge the CQs of slot `slot` (now ending) and answer the best one in the next slot."""
        with self.lock:
            pool, self.pool = [d for d in self.pool if d["slot"] == slot], [d for d in self.pool if d["slot"] > slot]
        st = self.station
        if st.n_logged != self._logged:                   # a QSO was logged: it is in the log now
            self.n_qso += st.n_logged - self._logged
            self._logged = st.n_logged
            self.worked.load()
            self.calling = None
        if not st.hunt_free():
            self.note = f"QSO with {st.qso.dx}" if st.qso is not None and st.qso.dx else "busy"
            return
        if self.calling:                                   # the last call ended without a QSO
            self.calling = None
        why = st.why_no_tx()
        if why:
            self.stop(f"HUNT off: {why}")
            return
        hz = st.follow.radio_hz()
        band = ft8tx.band_of(hz) if hz else None
        if not band:
            self.stop("HUNT off: the radio is not on an amateur band")
            return
        if self.occ.heard_s() < LISTEN_S:
            self.note = f"listening for a clean TX frequency ({LISTEN_S - self.occ.heard_s():.0f} s)"
            return
        # the answer goes in slot+1; the slot of that parity before it (slot-1) must have been heard, not sent in: the
        # TX frequency is then chosen on a fresh look at our slots (after a QSO in that parity one slot is left out)
        last = getattr(st, "last_tx_slot", None)
        if last is not None and last >= slot - 1:
            self.note = "listening to our slot for a clean TX frequency"
            return
        my_call = st.my_call()
        order, by = hunt_prefs(st.cfg)
        self._skip_read()
        best = None
        for d in pool:
            p = cq_parts(d.get("msg") or "")
            if not p or p[1] == my_call:
                continue
            mod, call, grid = p
            if ft8tx.bare(call).upper() in self.skip:          # right click › STOP CALLING IN HUNT
                continue
            if cq_refusal(mod, call, d.get("km"), my_call, strict=True) or self.dx.why(call):
                continue
            n, last = self.tried.get(call, (0, -1e12))
            if n >= TRIES_MAX or self.clock() - last < TRY_AGAIN_S:
                continue
            need = self.worked.need(call, grid or (d.get("grid") or ""), band)
            if need not in order:
                continue
            rare = self.rarity.count(call)
            snr = d.get("snr") if d.get("snr") is not None else -99
            km = d.get("km") or 0
            tie = (rare, -snr) if by == "rare" else (-snr, rare) if by == "snr" else (-km, -snr)
            key = (order[need],) + tie
            if best is None or key < best[0]:
                best = (key, d, call, need, rare)
        if best is None:
            self.note = f"no new station on {band} in the last slot" if pool else f"no CQ on {band} in the last slot"
            return
        _, d, call, need, rare = best
        parity = 1 - (ft8tx_slot_parity(d.get("time")) or 0)
        tx_hz, quiet = self.occ.choose(parity, st.cfg["audio_hz"], auto=st.cfg.get("auto_hz", True))
        quiet = min(quiet, self.occ.heard_s())            # never busy: quiet as long as we listen
        st.hunt_answer(d, tx_hz)
        e = self.tried.setdefault(call, [0, 0.0])
        e[0] += 1
        e[1] = self.clock()
        self.calling = call
        heard = f", {rare} heard / 7 d" if rare < RARE_UNKNOWN else ""
        self.note = f"{NEED_TEXT[need]} {call}{heard}, TX {tx_hz} Hz (quiet {min(quiet, 999):.0f} s)"


def hunt_prefs(cfg):
    """SETTINGS › FT-897 › HUNT (data\\ft8tx.json): ({kind: rank} of the kinds to call, in the order set; "rare" | "snr" |
    "km": what comes first within a kind). Nothing valid set: every kind, the rarer first."""
    kinds = [k for k in str(cfg.get("hunt_order") or "").split(",") if k in NEED_RANK]
    order = {k: i for i, k in enumerate(dict.fromkeys(kinds))} or dict(NEED_RANK)
    by = cfg.get("hunt_by")
    return order, by if by in ("rare", "snr", "km") else "rare"


def ft8tx_slot_parity(time_text):
    """"12:34:45" -> 1 (odd), 0 (even), None."""
    try:
        return (int(str(time_text)[-2:]) // 15) % 2
    except ValueError:
        return None


def _slot_of(time_text, now):
    """A decode's "HH:MM:SS" slot start -> the slot number (unix time // 15), None when it is not a time."""
    try:
        h, m, s = (int(x) for x in str(time_text).split(":"))
    except ValueError:
        return None
    ts = now - now % 86400 + h * 3600 + m * 60 + s
    if ts > now + 60:
        ts -= 86400
    return int(ts // ft8tx.CYCLE_S)
