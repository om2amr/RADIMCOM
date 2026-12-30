"""TETRA: the downlink of a TETRA base station (EN 300 392-2) on the channel of the VFO (DECODERS › UTILITY › TETRA,
experimental): the cell, its neighbours, the four timeslots, calls, short messages, and the voice of clear calls.

  baseband of the VFO --stdin--> lib\\tetra\\tetra_rx.exe (ours, installer/tetra_rx.c: demodulator, channel decoding)
       --lines--> Network (this module: MAC, LLC, MLE, CMCE) --> state, calls, messages
       voice slots of a clear call --stdin--> lib\\tetra\\tetra_voice.exe --> 8 kHz voice instead of the audio of the VFO

tetra_voice.exe contains the speech decoder of ETSI, so it is not in the package: install_tetra.py makes it on the PC of
the user. Without it everything but the voice works.

No decryption. An encrypted call (air interface or end-to-end) is marked ENC and stays muted, and so does a call nothing
is known about yet on a network that uses encryption. Voice and messages stay on this PC: no log, no recording.

Cost (measured): tetra_rx ~0.5 % of one core, 3 MB; tetra_voice ~0.3 %, 3 MB while a clear call is heard; the Python part
~0.1 %. Nothing runs while TETRA is off.
"""
import collections
import json
import os
import queue
import subprocess
import threading
import time

import numpy as np

from dsd import Resampler
from paths import BASE, data

EXE = os.path.join(BASE, "lib", "tetra", "tetra_rx.exe")
VOICE_EXE = os.path.join(BASE, "lib", "tetra", "tetra_voice.exe")
NOT_INSTALLED = "the TETRA decoder is not installed: run the RADIMCOM setup and tick TETRA decoder"
MIN_FS = 25000.0              # tetra_rx needs this sample rate of the VFO channel (the dongle at 1.6 MS/s or more)
QUEUE_BLOCKS = 64
EMIT_S = 1.0
HISTORY = 200                 # calls and messages kept for the page
VOICE_GAP_S = 1.0             # no voice for this long: the transmission is over
AWAY_S = 20.0                 # a call on another carrier: gone when not mentioned for this long
AFC_STEP_HZ = 250.0           # the VFO is retuned when it is this far from the carrier; less does no harm
KEEP_S = 30.0                 # after tuning to another carrier: a call announced within this time is still known
ENC_SEEN_S = 120.0            # an encrypted PDU within this time: an unknown call may be encrypted
SLOT_HOLD_S = 1.5             # SLOT AUTO stays on a slot this long after its last voice
FRAG_S = 1.0                  # a fragmented message must go on within this time
FRAG_MAX = 4096               # bits
VOICE_RATE = 8000
PREBUFFER_S = 0.12            # a slot brings 60 ms of voice every 56.7 ms
VOICE_MAX_S = 1.0
SLOTS = ("auto", "1", "2", "3", "4")
SERVICES = ((5, "voice"), (4, "circuit data"), (2, "packet data"), (1, "air encryption"))
LOADS = (None, "low", "medium", "high")
# (duplex spacing field, frequency band) -> kHz between downlink and uplink; spacing 2 is 0 in every band
DUPLEX_KHZ = {(0, 1): 1600, (0, 2): 10000, (0, 3): 10000, (0, 4): 10000, (0, 5): 10000, (0, 6): 10000,
              (1, 1): 4500, (1, 3): 36000, (1, 4): 7000, (1, 8): 45000, (1, 9): 45000,
              (3, 3): 8000, (3, 4): 8000, (3, 8): 18000, (3, 9): 18000,
              (4, 3): 18000, (4, 4): 5000, (4, 6): 30000, (4, 7): 30000, (4, 9): 39000, (5, 4): 9500}
CODINGS = {1: "latin-1", 2: "iso8859-2", 3: "iso8859-3", 4: "iso8859-4", 5: "iso8859-5", 6: "iso8859-6", 7: "iso8859-7",
           8: "iso8859-8", 9: "iso8859-9", 10: "iso8859-10", 11: "iso8859-13", 12: "iso8859-14", 13: "iso8859-15",
           26: "utf-16-be"}
DIRECTIONS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


class Short(Exception):
    """A PDU ends before its contents."""


class Bits:
    """Reads a string of 0 / 1 from the front."""

    def __init__(self, s):
        self.s, self.i = s, 0

    def left(self):
        return len(self.s) - self.i

    def u(self, n):
        if self.left() < n:
            raise Short
        v = int(self.s[self.i:self.i + n], 2) if n else 0
        self.i += n
        return v

    def opt(self, n):
        """A type 2 element: the P-bit, then n bits; None when it is not there."""
        return self.u(n) if self.u(1) else None

    def rest(self):
        return self.s[self.i:]


def carrier_hz(band, carrier, offset):
    """Downlink frequency of a carrier number (EN 300 392-15)."""
    return band * 100_000_000 + carrier * 25_000 + (0, 6250, -6250, 12500)[offset]


def uplink_hz(hz, band, spacing, reverse):
    """Uplink frequency of a downlink carrier (duplex spacing of TS 100 392-15); None = a reserved value."""
    khz = DUPLEX_KHZ.get((spacing, band)) if spacing != 2 else 0
    return None if khz is None else hz + khz * 1000 * (1 if reverse else -1)


def _party(r):
    """Calling party type identifier and address -> SSI or None."""
    t = r.u(2)
    if t == 0:
        return r.u(8)
    if t in (1, 2):
        ssi = r.u(24)
        if t == 2:
            r.u(24)
        return ssi
    return None


def _signed(v, n):
    return v - (1 << n) if v >> (n - 1) else v


def lip_text(r):
    """Location information protocol (TS 100 392-18-1): the short report and the point / circle of a long one."""
    if r.u(2) == 0:
        r.u(2)
        lon, lat = _signed(r.u(25), 25) * 360 / 2 ** 25, _signed(r.u(24), 24) * 180 / 2 ** 24
        r.u(3)
        v, d = r.u(7), r.u(4)
        speed = "" if v == 127 else f", {v if v < 29 else 16 * 1.038 ** (v - 13):.0f} km/h {DIRECTIONS[d]}"
        return {"text": f"position {lat:.5f}, {lon:.5f}{speed}", "lat": round(lat, 5), "lon": round(lon, 5)}
    if r.u(4) != 3:
        return {"text": "location protocol (no position)"}
    r.u((0, 2, 22, 0)[r.u(2)])
    if r.u(4) not in (1, 2, 4, 5, 7, 9):              # shapes that start with a point
        return {"text": "location protocol (no position)"}
    lon, lat = _signed(r.u(25), 25) * 360 / 2 ** 25, _signed(r.u(24), 24) * 180 / 2 ** 24
    return {"text": f"position {lat:.5f}, {lon:.5f}", "lat": round(lat, 5), "lon": round(lon, 5)}


def _octets(bits):
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits) - 7, 8))


def sds_text(payload):
    """User defined data 4 (bits from the protocol identifier on) -> {"kind", "text", ...}; None = only a report."""
    r = Bits(payload)
    proto = r.u(8)
    if proto & 0x80:                                 # SDS-TL
        if r.u(4) != 0:
            return None                              # a delivery report, not a message
        r.u(3)
        stored = r.u(1)
        r.u(8)
        if stored:
            r.u(5)
            a = r.u(3)
            r.u({0: 8, 1: 24, 2: 48}.get(a, 0))
            if a == 3:
                n = r.u(8)
                r.u(4 * (n + n % 2))
    base = proto & 0x7f
    if base in (2, 9):                               # text messaging, immediate text messaging
        stamp, coding = r.u(1), r.u(7)
        if stamp and proto & 0x80:
            r.u(24)
        rest = r.rest()
        if coding == 0:                              # GSM 7 bit, packed from the low bits of the octets
            v = "".join(rest[i:i + 8][::-1] for i in range(0, len(rest) - 7, 8))
            text = "".join(chr(int(v[i:i + 7][::-1], 2)) for i in range(0, len(v) - 6, 7))
        else:
            text = _octets(rest).decode(CODINGS.get(coding, "latin-1"), "replace")
        return {"kind": "TEXT", "text": "".join(c if c.isprintable() else " " for c in text).strip()}
    if base == 10:
        return dict(lip_text(r), kind="LIP")
    data = _octets(r.rest())
    return {"kind": f"PID {proto}", "text": data.hex(" ")}


CELLS_MAX = 500
CELLS_WRITE_S = 60.0         # the time and SNR of a known cell are written this often
CELL_STEADY = 3
CELLS_EMIT_S = 5.0


class Network:
    """What the blocks of tetra_rx say. line() takes its text lines; on_call / on_sds get finished calls and messages,
    on_voice(tn, flag, soft bits) the voice slots that may be heard."""

    def __init__(self, on_call=None, on_sds=None, on_voice=None):
        self.on_call = on_call or (lambda c: None)
        self.on_sds = on_sds or (lambda m: None)
        self.on_voice = on_voice or (lambda tn, flag, soft: None)
        self.dial = 0.0
        self.kept = []               # calls announced before the VFO was tuned to another carrier (keep())
        self.reset()

    def reset(self):
        self.cell = {}               # mcc, mnc, cc, load, la, hz, ul_hz, band, offset, services, ms_dbm, min_dbm, auth, sec_class
        self.neighbours = {}         # carrier Hz -> {hz, la, mcc, mnc, load, t, n = broadcasts}
        self.carriers = {}           # carrier Hz of this cell -> how many channel allocations named it
        self.calls = {}              # call identifier, or ("um", marker) while only its voice is known -> call
        self.slots = {tn: {"um": 0, "t": 0.0, "enc": None, "call": None} for tn in range(1, 5)}
        self.um_enc = {}             # usage marker -> (encrypted, time)
        self.frag = {}               # tn -> {bits, ctx, t}
        self.enc_t = 0.0             # the last encrypted PDU
        self.clear_n = self.enc_n = 0
        self.locked, self.off_hz, self.snr, self.good, self.bad = False, None, None, 0, 0
        self.last_sds = None

    def rx_hz(self):
        return round((self.dial + (self.off_hz or 0.0)) / 6250) * 6250      # the carriers lie on this raster

    # ---------- lines ----------

    def line(self, s, t):
        f = s.split()
        try:
            if f[0] == "Q":
                self.locked = f[1] == "1"
                if self.locked:
                    self.off_hz, self.snr = float(f[2]), float(f[3])
                self.good, self.bad = int(f[4]), int(f[5])
                return
            fn, tn, um = int(f[2]), int(f[3]), int(f[4])
            if f[0] in "Vv":
                self._voice(tn, um, f[0] == "v", bytes.fromhex(f[5]), t)
                return
            bits = format(int(f[5], 16), f"0{len(f[5]) * 4}b")
            if fn != 18:
                self.slots[tn].update(um=um, t=t)
            if f[0] == "S":
                self._sync(Bits(bits[:60]))
            else:
                self._mac(bits[:268 if f[0] == "F" else 124], tn, um if um > 3 else 0, t)
        except (Short, ValueError, IndexError, KeyError):
            pass                                     # one broken block must not stop the decoder

    def _sync(self, r):
        r.u(4)
        cc = r.u(6)
        r.u(13 + 2 + 3 + 3)
        mcc, mnc = r.u(10), r.u(14)
        if (mcc, mnc, cc) != (self.cell.get("mcc"), self.cell.get("mnc"), self.cell.get("cc")):
            self.cell = {"mcc": mcc, "mnc": mnc, "cc": cc}
            self.neighbours, self.carriers = {}, {}
        r.u(2)
        self.cell["load"] = LOADS[r.u(2)]

    # ---------- MAC (clause 21.4) ----------

    def _mac(self, block, tn, um, t):
        while len(block) >= 16:
            kind = block[:2]
            if kind == "10":
                if block[2:4] == "00":
                    self._sysinfo(Bits(block[4:]))
                return
            if kind == "11":
                return
            n = self._resource(block, tn, um, t) if kind == "00" else self._fragment(block, tn, t)
            if not n:
                return
            block = block[n:]

    @staticmethod
    def _unfill(s, fill):
        return s[:s.rfind("1")] if fill and "1" in s else s

    def _sysinfo(self, r):
        carrier, band, offset, spacing, reverse = r.u(12), r.u(4), r.u(2), r.u(3), r.u(1)
        r.u(2)
        power, level = r.u(3), r.u(4)
        r.u(4 + 4 + 1 + 16)
        option, auth, class1, class3 = r.u(2), r.u(1), r.u(1), r.u(1)
        r.i = 124 - 4 - 42
        la = r.u(14)
        r.u(16)
        services = r.u(12)
        if not services or not self.cell:
            return
        hz = carrier_hz(band, carrier, offset)
        if (la, hz) != (self.cell.get("la"), self.cell.get("hz")):
            self.carriers = {}
        self.cell.update(hz=hz, band=band, offset=offset, la=la, services=services, ul_hz=uplink_hz(hz, band, spacing, reverse),
                         ms_dbm=10 + 5 * power if power else None, min_dbm=5 * level - 125)
        if option == 3:                              # extended services broadcast: not in every SYSINFO, so it is kept
            self.cell.update(auth=bool(auth), sec_class=("1+" if class1 else "") + ("3" if class3 else "2") if services & 2 else "1")

    def _alloc(self, r):
        """Channel allocation -> {slots, hz}."""
        r.u(2)
        slots, ul_dl = r.u(4), r.u(2)
        r.u(1)
        other_cell, carrier = r.u(1), r.u(12)
        band, offset = self.cell.get("band"), self.cell.get("offset")
        if r.u(1):
            band, offset = r.u(4), r.u(2)
            r.u(4)
        if r.u(2) == 0:
            r.u(2)
        if ul_dl == 0:                               # augmented allocation
            r.u(2 + 3 + 3 + 3 + 3 + 3 + 4 + 5)
            if r.u(2) == 1:
                r.u(11)
            r.u(4)
            r.opt(16), r.opt(16)
            r.u(1)
        hz = None if band is None else carrier_hz(band, carrier, offset)
        if hz and not other_cell and self.cell.get("hz"):
            self.carriers[hz] = self.carriers.get(hz, 0) + 1
        return {"slots": [i + 1 for i in range(4) if slots >> (3 - i) & 1], "hz": hz}

    def cell_carriers(self):
        """The carriers of this cell besides the main one: named twice (once may be a damaged block)."""
        return sorted(hz for hz, n in self.carriers.items() if n > 1 and hz != self.cell.get("hz"))

    def _resource(self, block, tn, slot_um, t):
        """MAC-RESOURCE; its length in bits, 0 = the rest of the block belongs to it."""
        r = Bits(block)
        r.u(2)
        fill, _, enc, _, length, addr = r.u(1), r.u(1), r.u(2), r.u(1), r.u(6), r.u(3)
        if addr == 0:
            return 0
        ctx = {"ssi": None, "um": slot_um, "enc": enc > 0, "alloc": None, "tn": tn}
        if addr == 2:
            r.u(10)
        else:
            ctx["ssi"] = r.u(24)
            if addr in (5, 7):
                r.u(10)
            elif addr == 6:
                ctx["um"] = r.u(6)
        r.opt(4)
        r.opt(8)
        if ctx["um"] > 3:
            self.um_enc[ctx["um"]] = (ctx["enc"], t)
        if slot_um:
            self.slots[tn]["enc"] = ctx["enc"]
        size = length * 8 if 0 < length < 0x3b else 0
        if ctx["enc"]:                               # everything after the header is encrypted
            self.enc_t = t
            self.enc_n += 1
            return size
        self.clear_n += 1
        if r.u(1):
            ctx["alloc"] = self._alloc(r)
        pdu = self._unfill(block[:size] if size else block, fill)
        sdu = pdu[r.i:]
        if length == 0x3f:
            self.frag[tn] = {"bits": sdu, "ctx": ctx, "t": t}
        else:
            self._llc(sdu, ctx, t)
        return size

    def _fragment(self, block, tn, t):
        """MAC-FRAG (0) and MAC-END (1)."""
        r = Bits(block)
        r.u(2)
        end, fill = r.u(1), r.u(1)
        part = self.frag.get(tn)
        if part and t - part["t"] > FRAG_S:
            part = self.frag.pop(tn) and None
        if not end:
            if part and len(part["bits"]) < FRAG_MAX:
                part["bits"] += self._unfill(block, fill)[r.i:]
                part["t"] = t
            return 0
        r.u(1)
        size = r.u(6) * 8
        r.opt(8)
        if part:
            if r.u(1):
                part["ctx"]["alloc"] = self._alloc(r)
            part["bits"] += self._unfill(block[:size], fill)[r.i:]
            del self.frag[tn]
            self._llc(part["bits"], part["ctx"], t)
        return size

    # ---------- LLC basic link, MLE, CMCE ----------

    def _llc(self, sdu, ctx, t):
        r = Bits(sdu)
        kind = r.u(4)
        if kind > 7:                                 # advanced link: packet data
            return
        r.u((2, 1, 0, 1)[kind & 3])
        body = r.rest()
        if kind & 4:
            body = body[:-32]
        r = Bits(body)
        if r.left() < 8:
            return
        proto = r.u(3)
        if proto == 5 and r.u(3) == 2:
            self._broadcast(r, t)
        elif proto == 2:
            self._cmce(r, ctx, t)

    def _broadcast(self, r, t):
        """D-NWRK-BROADCAST: the neighbour cells."""
        r.u(16 + 2)
        if not r.u(1):
            return
        r.opt(48)
        for _ in range(r.opt(3) or 0):
            r.u(5 + 2 + 1)
            load, carrier = r.u(2), r.u(12)
            band, offset, la, mcc, mnc = self.cell.get("band"), self.cell.get("offset"), None, None, None
            if r.u(1):
                if r.u(1):
                    band, offset = r.u(4), r.u(2)
                    r.u(4)
                mcc, mnc, la = r.opt(10), r.opt(14), r.opt(14)
                for n in (3, 4, 16, 12, 5, 6):
                    r.opt(n)
            if band is not None:
                hz = carrier_hz(band, carrier, offset)
                old = self.neighbours.get(hz)
                n = old["n"] + 1 if old and (old["la"], old["mcc"], old["mnc"]) == (la, mcc, mnc) else 1
                self.neighbours[hz] = {"hz": hz, "la": la, "mcc": mcc, "mnc": mnc, "load": load, "t": t, "n": n}

    def _cmce(self, r, ctx, t):
        kind = r.u(5)
        if kind == 15:
            self._sds(r, ctx, t)
        elif kind == 8:
            src = _party(r)
            self._message(ctx, src, {"kind": "STATUS", "text": f"status {r.u(16)}"}, t)
        elif kind == 9:                              # D-TX CEASED: the speaker has finished, the call may go on
            self._ceased(r.u(14), ctx, t)
        elif kind in (2, 7, 11, 13):
            cid = r.u(14)
            info = {}
            if kind == 7:                            # D-SETUP
                r.u(4 + 1 + 1)
                info["data"] = r.u(3) != 0           # circuit mode: 0 = speech
                info["e2e"] = bool(r.u(1))
                info["group"] = r.u(2) != 0
                r.u(2 + 2 + 1 + 4)
                if r.u(1):
                    r.opt(6), r.opt(24)
                    if r.u(1):
                        info["src"] = _party(r)
            elif kind in (11, 13):                   # D-TX GRANTED, D-TX INTERRUPT
                r.u(2 + 1)
                info["e2e"] = bool(r.u(1))
                r.u(1)
                if r.u(1):
                    r.opt(6)
                    if r.u(1):
                        info["src"] = _party(r)
            self._call(cid, ctx, info, t)
        elif kind == 6:                              # D-RELEASE
            cid = r.u(14)
            if cid in self.calls:
                self._end(cid)

    def _sds(self, r, ctx, t):
        src = _party(r)
        kind = r.u(2)
        if kind < 3:
            m = {"kind": "DATA", "text": f"{r.u((16, 32, 64)[kind]):0{(4, 8, 16)[kind]}x}"}
        else:
            n = r.u(11)
            m = sds_text(r.rest()[:n])
        if m:
            self._message(ctx, src, m, t)

    def _message(self, ctx, src, m, t):
        m = dict(m, t=t, src=src, tgt=ctx["ssi"], hz=round(self.rx_hz()), net=self._net())
        key = (m["src"], m["tgt"], m["text"])
        if self.last_sds and self.last_sds[0] == key and t - self.last_sds[1] < 10:
            return                                   # the base station repeats a message that was not acknowledged
        self.last_sds = (key, t)
        self.on_sds(m)

    # ---------- calls ----------

    @staticmethod
    def _new(t):
        return {"start": t, "last": t, "over": None, "tgt": None, "src": None, "group": True, "e2e": False, "enc": None,
                "data": False, "um": 0, "slots": [], "hz": None, "voice_t": None}

    def _call(self, cid, ctx, info, t):
        c = self.calls.get(cid)
        if c is None:
            c = self.calls.pop(("um", ctx["um"]), None) or self._new(t)     # its voice was here before its name
            self.calls[cid] = c
        src = info.get("src")
        if src and c["src"] and src != c["src"]:
            self._over(c)                            # another speaker: a new line of the list
        if c["over"]:
            c.update(start=t, over=None, src=None)
        c["last"] = t
        c["enc"] = ctx["enc"]
        c["tgt"] = ctx["ssi"] or c["tgt"]
        c["um"] = ctx["um"] or c["um"]
        c.update({k: v for k, v in info.items() if v is not None})
        if ctx["alloc"]:
            c.update(slots=ctx["alloc"]["slots"], hz=ctx["alloc"]["hz"])
        elif ctx["um"] and self.slots[ctx["tn"]]["um"] == ctx["um"]:
            c.update(slots=[ctx["tn"]], hz=None)     # said in its own traffic slot: it is here

    def keep(self, t):
        """Before tuning away: a call is set up on the main carrier, but its voice may be on another carrier of the cell."""
        self.kept = [k for k in self.kept if t - k["last"] < KEEP_S]
        for cid, c in self.calls.items():
            if not isinstance(cid, tuple) and c["slots"] and c["enc"] is not None and t - c["last"] < KEEP_S:
                self.kept.append(dict(c, cid=cid, hz=c["hz"] or self.rx_hz(), cell=self._cell_id()))

    def _net(self):
        return f"{self.cell['mcc']}-{self.cell['mnc']}" if self.cell.get("mcc") is not None else ""

    def _cell_id(self):
        return tuple(self.cell.get(k) for k in ("mcc", "mnc", "cc"))

    def _recall(self, tn, um, t):
        """The kept call this voice belongs to: the same cell, carrier, timeslot and usage marker. Without all of them the
        call stays unknown, and so muted on a network that encrypts."""
        for k in self.kept:
            if k["um"] == um and tn in k["slots"] and abs(k["hz"] - self.rx_hz()) < 8000 and t - k["last"] < KEEP_S \
                    and k["cell"] == self._cell_id():
                self.kept.remove(k)
                c = dict(k, start=t, last=t, over=None, voice_t=None, slots=[tn], hz=None)
                c["enc"] = self.um_enc.get(um, (c["enc"],))[0]       # what was heard here since then counts more
                cid = c.pop("cid")
                c.pop("cell")
                self.calls[cid] = c
                return cid
        return None

    def _ceased(self, cid, ctx, t):
        """Said several times: it never opens a call, but it names a call of this slot known only by its voice."""
        c = self.calls.get(cid)
        if c is None:
            key = next((k for k, x in self.calls.items() if isinstance(k, tuple) and x["slots"] == [ctx["tn"]]), None)
            if key is None:
                return
            c = self.calls[cid] = self.calls.pop(key)
            if not c["over"]:
                c.update(tgt=ctx["ssi"], enc=ctx["enc"])
        c["last"] = t
        self._over(c)

    def here(self, c):
        return c["hz"] is None or abs(c["hz"] - self.rx_hz()) < 8000

    def _public(self, c, t=None):
        end = t or c["voice_t"] or c["last"]
        return {"t": c["start"], "dur": round(max(0.0, end - c["start"]), 1), "tgt": c["tgt"], "src": c["src"],
                "group": c["group"], "tn": c["slots"][0] if c["slots"] else None, "enc": self.muted(c), "data": c["data"],
                "hz": round(c["hz"] or self.rx_hz()), "here": self.here(c), "voice": c["voice_t"] is not None, "net": self._net()}

    def muted(self, c):
        """"" = clear, "ENC" air interface encryption, "E2E" end-to-end, "ENC?" = not known on a network that encrypts."""
        if c["e2e"]:
            return "E2E"
        enc = c["enc"]
        if enc is None and c["um"] in self.um_enc:
            enc = self.um_enc[c["um"]][0]
        if enc is None:
            aie = self.cell.get("services", 0) >> 1 & 1
            return "ENC?" if aie or c["last"] - self.enc_t < ENC_SEEN_S else ""
        return "ENC" if enc else ""

    def _over(self, c):
        """The transmission is over: a line of the list."""
        if not c["over"]:
            c["over"] = True
            self.on_call(self._public(c))
            c["voice_t"] = None

    def _end(self, cid):
        c = self.calls.pop(cid)
        self._over(c)
        self.um_enc.pop(c["um"], None)

    def _voice(self, tn, um, stolen, soft, t):
        s = self.slots[tn]
        s.update(um=um, t=t)
        cid = next((k for k, c in self.calls.items() if c["um"] == um and self.here(c)), None)
        if cid is None:                              # announced without a marker, but for this slot
            cid = next((k for k, c in self.calls.items() if not c["um"] and tn in c["slots"] and self.here(c)), None)
        if cid is None:
            cid = self._recall(tn, um, t)
        if cid is None:
            cid = ("um", um)
            self.calls[cid] = dict(self._new(t), slots=[tn])
        c = self.calls[cid]
        if c["over"]:
            c.update(start=t, over=None)
        c.update(um=um, last=t, voice_t=t)
        s["call"], s["enc"] = cid, self.muted(c)
        if not s["enc"] and not c["data"]:
            self.on_voice(tn, 1 if stolen else 0, soft)

    def tick(self, t):
        for cid, c in list(self.calls.items()):
            if c["voice_t"] and t - c["voice_t"] > VOICE_GAP_S:
                self._over(c)
            if t - c["last"] > AWAY_S:
                self._end(cid)

    def info(self, t):
        cell = dict(self.cell)
        if "services" in cell:
            sv = cell.pop("services")
            cell["services"] = [name for bit, name in SERVICES if sv >> bit & 1]
        slots = []
        for tn, s in self.slots.items():
            c = self.calls.get(s["call"])
            fresh = self.locked and t - s["t"] < 2.5
            talk = bool(fresh and s["um"] > 3 and c and c["voice_t"] and not c["over"])
            slots.append({"tn": tn, "use": None if not fresh else "traffic" if s["um"] > 3 else "control" if s["um"] else "idle",
                          "call": self._public(c, t) if talk else None})
        return {"locked": self.locked, "off_hz": self.off_hz if self.locked else None, "snr": self.snr if self.locked else None,
                "good": self.good, "bad": self.bad, "cell": cell, "slots": slots, "clear_n": self.clear_n, "enc_n": self.enc_n,
                "active": [self._public(c, t) for c in list(self.calls.values()) if not c["over"] and not self.here(c)],
                "carriers": self.cell_carriers(), "neighbours": sorted(self.neighbours.values(), key=lambda n: n["hz"])}


class Cells:
    """The cells heard or announced by their neighbours, in data\\tetra_cells.json (cells only: no calls, no messages).
    All VFO processes share the file: a write reads it again and changes only the own cells in it."""

    def __init__(self, path=None):
        self.path = path or data("tetra_cells.json")
        self.lock = threading.Lock()
        self.new = {}                # key -> what this VFO has heard since the last write
        self.last, self.steady = None, 0
        self.t_write = 0.0

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _merge(old, new):
        out = dict({"note": "", "nb": [], "carriers": []}, **old)
        out.update({k: v for k, v in new.items() if k not in ("nb", "carriers")})
        for k in ("nb", "carriers"):
            out[k] = sorted(set(out[k]) | set(new.get(k, ())))
        return out

    def _all(self):
        d = self._read()
        for k, c in self.new.items():
            d[k] = self._merge(d.get(k, {}), c)
        return d

    def _write(self, d):
        if len(d) > CELLS_MAX:       # the longest unheard ones without a note go
            for k in sorted((k for k in d if not d[k].get("note")), key=lambda k: d[k].get("seen", 0))[:len(d) - CELLS_MAX]:
                del d[k]
        tmp = f"{self.path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            for k in range(5):
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:          # another VFO reads it just now
                    if k == 4:
                        raise
                    time.sleep(0.02)
        except OSError as e:         # the next write takes it
            print(f"TETRA: cells not saved: {e}", flush=True)
            return False
        self.new.clear()
        self.t_write = time.monotonic()
        return True

    def list(self):
        with self.lock:
            d = self._all()
        return sorted((dict(c, key=k) for k, c in d.items()), key=lambda c: (c["mcc"], c["mnc"], c["la"], c["hz"]))

    def observe(self, net, t):
        """Once a second; True when a cell, a carrier or a neighbour is new. A damaged block passes its 16-bit CRC now and
        then, so a cell counts after CELL_STEADY same looks and a neighbour after two broadcasts."""
        c = net.cell
        if not net.locked or not net.good or any(c.get(k) is None for k in ("mcc", "mnc", "la", "hz")):
            self.last = None
            return False
        key = f"{c['mcc']}-{c['mnc']}-{c['la']}-{c['hz']}"
        self.steady = self.steady + 1 if key == self.last else 1
        self.last = key
        if self.steady < CELL_STEADY:
            return False
        hz, nb = net.rx_hz(), []
        found = {}
        for n in net.neighbours.values():
            if n["la"] is None or n["n"] < 2:
                continue
            mcc, mnc = n["mcc"] or c["mcc"], n["mnc"] or c["mnc"]
            k = f"{mcc}-{mnc}-{n['la']}-{n['hz']}"
            if k != key:
                nb.append(k)
                found[k] = {"mcc": mcc, "mnc": mnc, "la": n["la"], "hz": n["hz"], "seen": t}
        found[key] = {"mcc": c["mcc"], "mnc": c["mnc"], "la": c["la"], "hz": c["hz"], "cc": c.get("cc"), "seen": t, "t": t,
                      "snr": round(net.snr, 1), "nb": nb, "carriers": sorted({*net.cell_carriers(), hz} - {c["hz"]})}
        with self.lock:
            fresh = False
            if any(k not in self.new or set(f.get("nb", ())) - set(self.new[k].get("nb", ()))
                   or set(f.get("carriers", ())) - set(self.new[k].get("carriers", ())) for k, f in found.items()):
                old = self._all()
                fresh = any(k not in old or set(f.get("nb", ())) - set(old[k].get("nb", ()))
                            or set(f.get("carriers", ())) - set(old[k].get("carriers", ())) for k, f in found.items())
            for k, f in found.items():
                self.new[k] = self._merge(self.new.get(k, {}), f)
                self.new[k].pop("note")
            if fresh or time.monotonic() - self.t_write > CELLS_WRITE_S:
                self._write(self._all())
        return fresh

    def flush(self):
        with self.lock:
            if self.new:
                self._write(self._all())

    def edit(self, key, note=None, delete=False):
        """The note of a cell, or the cell away; False = no such cell."""
        with self.lock:
            d = self._all()
            if key not in d:
                return False
            if delete:
                del d[key]
                for c in d.values():
                    c["nb"] = [k for k in c.get("nb", ()) if k != key]
            else:
                d[key]["note"] = " ".join(str(note or "").split())[:80]
            return self._write(d)


class Tetra:
    def __init__(self, on_event=None, cells=None):
        self.on_event = on_event or (lambda kind, data: None)
        self.enabled = False
        self.error = None
        self.slot = "auto"
        self.afc = True
        self.on_retune = None                    # (old Hz, new Hz): the AFC moves the VFO (app.py)
        self._afc_hz = None                      # the carrier of the last look
        self.scan = None                         # SCAN (tetrascan.py): {on, i, n, hz, tetra, cells, error}
        self.placed = None                       # (dial, key of its cell) once the cell is sure
        self.calls = collections.deque(maxlen=HISTORY)
        self.sds = collections.deque(maxlen=HISTORY)
        self.net = Network(self._call_done, self._sds_done, self._voice_slot)
        self.cells = cells or Cells()
        self._cells_t = 0.0
        self.lock = threading.RLock()            # the network state: the reader, the worker and the web requests
        self.q = queue.Queue(QUEUE_BLOCKS)
        self.dropped = 0
        self.want = self.key = None              # (sample rate, dial)
        self.proc = None
        self.voice_proc = None
        self.playing = None                      # (timeslot, time) being heard
        self.out_lock = threading.Lock()
        self.out = np.zeros(0, np.float32)
        self.out_fs, self.resample, self.run = 0.0, None, False
        self._last_emit = 0.0
        self._ev = threading.Event()
        threading.Thread(target=self._worker, name="tetra", daemon=True).start()

    # ---------- control ----------

    def configure(self, cfg):
        if cfg.get("tetra_slot") in SLOTS:
            self.slot = cfg["tetra_slot"]
        self.afc = bool(cfg.get("tetra_afc", True))
        self.set_enabled(cfg.get("tetra", False))

    def apply(self, body, cfg):
        """The keys "tetra", "tetra_slot" and "tetra_afc" of POST /api/set; True when something changed."""
        if not {"tetra", "tetra_slot", "tetra_afc"} & set(body):
            return False
        if body.get("tetra_slot") in SLOTS:
            self.slot = cfg["tetra_slot"] = body["tetra_slot"]
        if "tetra_afc" in body:
            self.afc = cfg["tetra_afc"] = bool(body["tetra_afc"])
        if "tetra" in body:
            self.set_enabled(body["tetra"])
            cfg["tetra"] = self.enabled
        return True

    def set_enabled(self, on):
        self.enabled = bool(on)
        self.error = None
        self.want = None
        self._ev.set()

    def status(self):
        return {"tetra": self.enabled, "tetra_slot": self.slot, "tetra_afc": self.afc}

    def shutdown(self):
        """The server stops: the programs go too (the config keeps TETRA on)."""
        self.enabled = False
        self._stop()

    def clear(self):
        self.calls.clear()
        self.sds.clear()

    # ---------- the receiver thread ----------

    def feed(self, base, fs, dial_hz):
        """Baseband of the VFO (complex64, 0 Hz = the tuned frequency); never blocks the receiver."""
        if not self.enabled:
            return
        key = (float(fs), float(dial_hz))
        if key != self.want:
            self.want = key
            self._ev.set()
        if key != self.key or self.proc is None:
            return
        try:
            self.q.put_nowait(base)
        except queue.Full:
            self.dropped += 1

    def audio(self, audio, fs):
        """The audio of the VFO: while TETRA is on it is the voice of a clear call, or silence."""
        if not self.enabled:
            return audio
        n = len(audio)
        with self.out_lock:
            if fs != self.out_fs:
                self.out_fs, self.resample, self.out, self.run = fs, Resampler(VOICE_RATE, fs), self.out[:0], False
            if not self.run and len(self.out) < n + PREBUFFER_S * fs:
                return np.zeros(n, np.float32)
            y, self.out = self.out[:n], self.out[n:]
            self.run = len(y) == n
        return y if len(y) == n else np.concatenate((y, np.zeros(n - len(y), np.float32)))

    # ---------- the worker ----------

    def _worker(self):
        while True:
            self._ev.wait(0.5)
            self._ev.clear()
            want = self.want if self.enabled else None
            p = self.proc
            if p is not None and p.poll() is not None and want == self.key:
                self.error = f"tetra_rx ended (code {p.returncode})"
                self._stop()
                time.sleep(2)
            if want != self.key:
                self._stop()
                if want:
                    self._start(*want)
                self._emit(force=True)
            elif self.enabled:
                with self.lock:
                    self.net.tick(time.time())
                if self._emit():
                    self._look()

    def _start(self, fs, dial):
        self.key = (fs, dial)
        if fs < MIN_FS:
            self.error = f"the sample rate is too low: 1.6 MS/s or more (the channel has {fs / 1000:.0f} kHz, TETRA needs 25)"
            return
        if not os.path.isfile(EXE):
            self.error = NOT_INSTALLED
            return
        self.net.dial = dial
        while not self.q.empty():
            self.q.get_nowait()
        try:
            p = self._popen([EXE, f"{fs:.3f}"])
            v = self._popen([VOICE_EXE]) if os.path.isfile(VOICE_EXE) else None
        except OSError as e:
            self.error = f"cannot start the TETRA decoder: {e}"
            return
        self.error = None
        self.proc, self.voice_proc = p, v
        threading.Thread(target=self._sender, args=(p,), name="tetra-iq", daemon=True).start()
        threading.Thread(target=self._reader, args=(p,), name="tetra-text", daemon=True).start()
        if v:
            threading.Thread(target=self._voice_reader, args=(v,), name="tetra-voice", daemon=True).start()

    @staticmethod
    def _popen(cmd):
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd=os.path.dirname(EXE), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _stop(self):
        p, v = self.proc, self.voice_proc
        self.proc = self.voice_proc = self.key = None
        for x in (p, v):
            if x is not None:
                try:
                    x.kill()
                    x.wait(1)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        self.cells.flush()
        with self.lock:
            self.net.keep(time.time())
            for cid in list(self.net.calls):
                self.net._end(cid)
            self.net.reset()
        with self.out_lock:
            self.out, self.run = self.out[:0], False
        self.playing = None

    def _sender(self, p):
        while self.proc is p:
            try:
                p.stdin.write(self.q.get(timeout=0.5).astype(np.complex64).tobytes())
                p.stdin.flush()
            except queue.Empty:
                continue
            except (OSError, ValueError):
                return

    def _reader(self, p):
        for raw in p.stdout:
            with self.lock:
                if self.proc is not p:
                    return
                self.net.line(raw.decode("ascii", "replace"), time.time())

    # ---------- voice ----------

    def _voice_slot(self, tn, flag, soft):
        """A voice slot of a clear call (the reader thread): to the speech decoder when it is the one to be heard."""
        v, now = self.voice_proc, time.monotonic()
        if v is None or self.scanning():
            return
        if self.slot != "auto":
            if str(tn) != self.slot:
                return
        elif self.playing and self.playing[0] != tn and now - self.playing[1] < SLOT_HOLD_S:
            return
        if not self.playing or self.playing[0] != tn or now - self.playing[1] > SLOT_HOLD_S:
            flag = flag or 2                         # another call: the decoder starts new
        self.playing = (tn, now)
        try:
            v.stdin.write(bytes([flag]) + soft)
            v.stdin.flush()
        except (OSError, ValueError):
            pass

    def _voice_reader(self, v):
        while True:
            data = v.stdout.read(960)
            if len(data) < 960 or self.voice_proc is not v:
                return
            pcm = np.frombuffer(data, "<i2").astype(np.float64) / 32768
            with self.out_lock:
                if self.resample is None:
                    continue
                self.out = np.concatenate((self.out, self.resample.run(pcm).astype(np.float32)))
                if len(self.out) > VOICE_MAX_S * self.out_fs:
                    self.out = self.out[-int(PREBUFFER_S * self.out_fs):]

    # ---------- the state ----------

    def _call_done(self, c):
        self.calls.appendleft(c)
        self.on_event("tetracall", c)

    def _sds_done(self, m):
        self.sds.appendleft(m)
        self.on_event("tetrasds", m)

    def info(self):
        with self.lock:
            i = self.net.info(time.time())
        return dict(i, enabled=self.enabled, error=self.error, running=self.proc is not None, dropped=self.dropped,
                    dial=self.net.dial, slot=self.slot, scan=self.scan, voice=os.path.isfile(VOICE_EXE), installed=os.path.isfile(EXE),
                    playing=self.playing[0] if self.playing and time.monotonic() - self.playing[1] < 1 else None)

    def _emit(self, force=False):
        now = time.monotonic()
        if force or now - self._last_emit >= EMIT_S:
            self._last_emit = now
            self.on_event("tetra", self.info())
            return True
        return False

    def scanning(self):
        return bool(self.scan and self.scan["on"])

    def _afc(self):
        """The carrier to tune the VFO to, or None. Its frequency is known exactly (the raster), so one step is enough and
        nothing is left to hunt; it has to be the same in two looks with good blocks."""
        n = self.net
        hz = n.rx_hz() if self.afc and n.locked and n.good and not self.scanning() else None
        same, self._afc_hz = hz is not None and hz == self._afc_hz, hz
        if not same or abs(hz - n.dial) < AFC_STEP_HZ:
            return None
        self._afc_hz = None
        return float(hz)

    def _look(self):
        """Once a second. The table of cells: at once when something is new, else its times and SNR every CELLS_EMIT_S."""
        with self.lock:
            fresh = self.cells.observe(self.net, time.time())
            if self.cells.last and self.cells.steady >= CELL_STEADY:
                self.placed = (self.net.dial, self.cells.last)
            old, new = self.net.dial, self._afc()
        if new and self.on_retune:
            self.on_retune(old, new)
        now = time.monotonic()
        if fresh or self.cells.new and now - self._cells_t > CELLS_EMIT_S:
            self._cells_t = now
            self.on_event("tetracells", self.cells.list())


def register(app, dec):
    """GET /api/tetra: state, calls, messages, cells; POST {"clear": true}, {"cell": key, "note": text} or
    {"cell": key, "delete": true}."""
    from flask import jsonify, request

    @app.route("/api/tetra", methods=["GET", "POST"])
    def api_tetra():
        if request.method == "POST":
            b = request.get_json(force=True) or {}
            if b.get("clear"):
                dec.clear()
            if "cell" in b:
                if not dec.cells.edit(str(b["cell"]), b.get("note"), b.get("delete") is True):
                    return jsonify({"error": "the cell was not found or not saved"}), 400
                dec.on_event("tetracells", dec.cells.list())
            return jsonify({"ok": True})
        return jsonify(dict(dec.info(), calls=list(dec.calls), sds=list(dec.sds), cells=dec.cells.list()))
