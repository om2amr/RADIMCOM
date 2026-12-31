"""SETTINGS › DEBUG › CAT: every CAT command sent to the Yaesu FT-897 and its reply, decoded into words.

rig897.Ft897 hands each exchange to CatLog.add (tracer): the 5 bytes sent, the bytes received, the time and how long it
took; PTT lines (RTS / DTR), port open / close and errors come as notes. Only the raw entries are kept (a ring of
MAX_ENTRIES); they are decoded when the page asks (/api/rig/cat?since=N, rigfollow.register), so nothing is decoded
while the page is closed. Cost: one deque append per command (~1 us, ~2 commands a second), at most ~200 kB.

Command table: FT-897 Operating Manual p. 61-62; the undocumented 10, BA-BE from KA7OEI's FT-817 pages
(data\\poznamky_ft897.md §16.5). Seen on this radio: commands without data are acknowledged with one 00 byte, F7 reads
FF in RX and e.g. 22 keyed with split (bit 7 = 0 keyed, bit 5 = 1 split on).
"""
import threading
import time
from collections import deque

import rig897

MAX_ENTRIES = 500

# opcode -> (name, kind of reply): "ack" one acknowledge byte, or the length of the data reply
COMMANDS = {
    0x00: ("LOCK ON", "ack"), 0x80: ("LOCK OFF", "ack"),
    0x01: ("SET FREQUENCY", "ack"),
    0x02: ("SPLIT ON", "ack"), 0x82: ("SPLIT OFF", "ack"),
    0x03: ("READ FREQUENCY + MODE", 5),
    0x05: ("CLARIFIER ON", "ack"), 0x85: ("CLARIFIER OFF", "ack"), 0xF5: ("CLARIFIER FREQUENCY", "ack"),
    0x07: ("SET MODE", "ack"),
    0x08: ("PTT ON", "ack"), 0x88: ("PTT OFF", "ack"),
    0x09: ("REPEATER SHIFT", "ack"), 0xF9: ("REPEATER OFFSET", "ack"),
    0x0A: ("CTCSS / DCS MODE", "ack"), 0x0B: ("CTCSS TONE", "ack"), 0x0C: ("DCS CODE", "ack"),
    0x0F: ("POWER ON", "ack"), 0x8F: ("POWER OFF", "ack"),
    0x81: ("VFO A / B", "ack"),
    0xE7: ("READ RX STATUS", 1), 0xF7: ("READ TX STATUS", 1),
    0x10: ("READ TX KEYED (undocumented)", 1),
    0xBA: ("UNKNOWN STATUS (undocumented)", 1),
    0xBB: ("READ EEPROM (undocumented)", 2), 0xBC: ("WRITE EEPROM (undocumented)", "ack"),
    0xBD: ("READ TX METERS (undocumented)", 2),
    0xBE: ("FACTORY RESET (undocumented)", "ack"),
}
SHIFT = {0x09: "minus (−)", 0x49: "plus (+)", 0x89: "simplex"}
TONE_MODE = {0x0A: "DCS on", 0x0B: "DCS decoder on", 0x0C: "DCS encoder on", 0x2A: "CTCSS on",
             0x3A: "CTCSS decoder on", 0x4A: "CTCSS encoder on", 0x8A: "tone off"}


def mhz(hz):
    """145400000 -> "145.400 000 MHz" (the radio's 10 Hz steps)."""
    s = f"{hz / 1e6:.6f}"
    i, f = s.split(".")
    return f"{i}.{f[:3]} {f[3:]} MHz"


def bcd_number(b):
    """BCD bytes -> int (no check)."""
    n = 0
    for x in b:
        n = n * 100 + (x >> 4) * 10 + (x & 0x0F)
    return n


def s_text(n):
    return f"S{n}" if n <= 9 else f"S9+{(n - 9) * 10} dB"


def args_text(cmd, p):
    """What the 4 parameter bytes say for this command ("" = nothing / not used)."""
    try:
        if cmd == 0x01:
            return mhz(rig897.bcd_to_freq(p))
        if cmd == 0x07:
            return rig897.MODE_NAMES.get(p[0], f"mode 0x{p[0]:02X}")
        if cmd == 0x09:
            return SHIFT.get(p[0], f"0x{p[0]:02X}")
        if cmd == 0xF9:
            return mhz(rig897.bcd_to_freq(p))
        if cmd == 0x0A:
            return TONE_MODE.get(p[0], f"0x{p[0]:02X}")
        if cmd == 0x0B:
            return f"TX {bcd_number(p[:2]) / 10:.1f} Hz, RX {bcd_number(p[2:]) / 10:.1f} Hz"
        if cmd == 0x0C:
            return f"TX {bcd_number(p[:2]):03d}, RX {bcd_number(p[2:]):03d}"
        if cmd == 0xF5:
            return f"{'−' if p[0] else '+'}{bcd_number(p[2:]) * 10} Hz"
        if cmd == 0xBB:
            return f"address 0x{p[0]:02X}{p[1]:02X}"
        if cmd == 0xBC:
            return f"address 0x{p[0]:02X}{p[1]:02X} ← {p[2]:02X} {p[3]:02X}"
    except (ValueError, IndexError):
        return "garbled parameters"
    return ""


def reply_text(cmd, kind, rx):
    """(meaning of the reply, ok: True / False = refused or missing / None = neutral)."""
    if kind == "ack":
        if not rx:
            return "no acknowledge (radio off, wrong rate, no CAT line?)", False
        if rx[0] == 0x00:
            return "OK", True
        if rx[0] == 0xF0:
            return "refused / already so (F0)", False
        return f"acknowledge 0x{rx[0]:02X}", None
    if cmd == 0xBD and rx == b"\xff":
        return "not transmitting (BD is valid only in TX)", None
    if len(rx) < kind:
        return f"only {len(rx)} of {kind} bytes: no reply (timeout)", False
    if cmd == 0x03:
        try:
            hz = rig897.bcd_to_freq(rx[:4])
        except ValueError:
            return "garbled frequency (not BCD)", False
        return f"{mhz(hz)}  {rig897.MODE_NAMES.get(rx[4], f'mode 0x{rx[4]:02X}')}", True
    if cmd == 0xE7:
        s = rig897.parse_rx_status(rx[0])
        return (f"{s_text(s['s_meter'])}, squelch {'OPEN' if s['squelch_open'] else 'closed'}, "
                f"tone {'matched' if s['tone_match'] else 'not matched'}, "
                f"discriminator {'centred' if s['disc_centered'] else 'off centre'}"), True
    if cmd == 0xF7:
        if rx[0] == 0xFF:
            return "not transmitting (F7 is valid only in TX)", None
        s = rig897.parse_tx_status(rx[0])
        return (f"{'TRANSMITTING' if s['ptt'] else 'not keyed'}, PO {s['po']}/15, "
                f"split {'on' if s['split'] else 'off'}, SWR {'HIGH' if s['high_swr'] else 'ok'}"), True
    if cmd == 0x10:
        return ("not keyed" if rx[0] == 0 else f"keyed (0x{rx[0]:02X})"), True
    if cmd == 0xBD:
        # FT-897: PWR and ALC checked against its display (2026-12-28), SWR and MOD deduced.
        # The FT-817 has another order (KA7OEI): PWR, SWR / MOD, ALC
        return (f"PWR {rx[0] >> 4}, ALC {rx[0] & 0x0F}, SWR {rx[1] >> 4}, MOD {rx[1] & 0x0F}"), True
    return " ".join(f"{x:02X}" for x in rx), None


def describe(e):
    """A raw entry -> what the page shows."""
    d = {"seq": e["seq"], "t": e["t"]}
    if "note" in e:
        d.update(kind="note", text=e["note"], ok=e.get("ok"))
        return d
    tx, rx = e["tx"], e["rx"]
    cmd = tx[4] if len(tx) == 5 else None
    name, kind = COMMANDS.get(cmd, (f"UNKNOWN 0x{cmd:02X}" if cmd is not None else "?", e.get("want") or "ack"))
    meaning, ok = reply_text(cmd, kind, rx)
    if e.get("err"):
        meaning, ok = f"{meaning} · {e['err']}", False
    d.update(kind="cmd", tx=" ".join(f"{x:02X}" for x in tx), rx=" ".join(f"{x:02X}" for x in rx) or "—",
             cmd=name, poll=cmd in (0x03, 0xE7, 0xF7, 0xBD), args=args_text(cmd, tx[:4]) if cmd is not None else "",
             reply=meaning, ok=ok, ms=round(e["ms"], 1))
    return d


class CatLog:
    def __init__(self, maxlen=MAX_ENTRIES):
        self.buf = deque(maxlen=maxlen)
        self.seq = 0
        self.lock = threading.Lock()

    def add(self, e):
        """rig897 tracer: {"t", "ms", "tx", "rx", "want"} of a command, or {"t", "note", "ok"}."""
        with self.lock:
            self.seq += 1
            e["seq"] = self.seq
            self.buf.append(e)

    def note(self, text, ok=None):
        self.add({"t": time.time(), "note": text, "ok": ok})

    def since(self, seq):
        """-> (decoded entries after seq, the newest seq)."""
        with self.lock:
            new = [e for e in self.buf if e["seq"] > seq]
            last = self.seq
        return [describe(e) for e in new], last

    def clear(self):
        with self.lock:
            self.buf.clear()
