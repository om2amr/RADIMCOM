"""DMR systems (MOTOTRBO and others) for the DSD mode: what a DMR carrier does besides voice.

Fed by dsd.CallTracker with the text lines of DSD-FME. It follows
    - the state of the two TDMA slots (idle, voice, data, control): a repeater that is on the air without a call,
    - the system: MOTOTRBO (Motorola data or signalling heard), Capacity Plus / Connect Plus / Capacity Max, Hytera XPT, with
      the network, the site and the rest channel,
    - the data transmissions: who to whom, the kind (short data, text, GPS, registration ...), encrypted or not, the answer.
The content of the data is not kept. No decryption: encrypted data are only marked.
"""
import re

SLOT_HOLD_S = 3.0             # the state of a slot is shown this long after its last burst
DATA_GAP_S = 2.0              # nothing more of a data transmission for this long: it has ended
RETUNE_HZ = 5000.0            # tuned further than this = another channel (the AFC moves at most 3 kHz)

# the lines are those of DSD-FME 20260715 (src/dmr_block.c, dmr_csbk.c, dmr_flco.c, dmr_pdu.c, dmr_dburst.c)
SYNC = re.compile(r"Sync: ?[+-]DMR\b.*\[slot(\d)\].*Color Code=\S+ \| _?([A-Z][A-Z0-9_]*)", re.I)
SLOT = re.compile(r"\bslot (\d)\b", re.I)
PREAMBLE = re.compile(r"Preamble CSBK - (Ind|Group)\w* Data - Source: (\d+) - Target: (\d+)")
HEADER = re.compile(r"Slot (\d) Data Header - (Indiv|Group) - (.*?) - Source: (\d+) Target: (\d+)")
ANSWER = re.compile(r"\b(NACK|ACK|SACK)\b")
# "DMRA PDU ENC Header" comes with every extended Motorola header, also with "ENC: 0;" = not encrypted
ENC = re.compile(r"\bENC: 1;|Vertex Standard PDU ENC Header|\bPDU ALG:|Encrypted PDU")
ALG = re.compile(r"\b(RC4|DES56|DES|AES128|AES256|BP|VTX STD);")
ALG_NAMES = {"BP": "Basic Privacy", "DES56": "DES", "VTX STD": "Vertex"}
# the kind of the data, from the service that DSD-FME names after the UDP port
KINDS = ((re.compile(r"\bLRRP\b|\bLOCN\b|\bNMEA\b"), "GPS"),
         (re.compile(r"\bARS\b"), "registration"),
         (re.compile(r"\bTMS\b|Text Message"), "text"),
         (re.compile(r"\bTelemetry\b|\bSCADA\b"), "telemetry"),
         (re.compile(r"\bOTAP\b"), "programming"),
         (re.compile(r"\bXCMP\b"), "radio control"),
         (re.compile(r"Battery Management"), "battery"),
         (re.compile(r"Job Ticket"), "job ticket"))
SYSTEMS = ((re.compile(r"Capacity Plus|\bCap\+", re.I), "MOTOTRBO", "Capacity Plus"),
           (re.compile(r"Connect Plus|\bCon\+", re.I), "MOTOTRBO", "Connect Plus"),
           (re.compile(r"Capacity Max"), "MOTOTRBO", "Capacity Max"),
           (re.compile(r"\bXPT\b"), "Hytera", "XPT"),
           (re.compile(r"_SYS_PARMS"), "", "Tier III"),
           (re.compile(r"\[Moto\]|\bMotorola\b"), "MOTOTRBO", ""))
KEY = re.compile(r"Key ID: ([0-9A-F]+)")
NET = re.compile(r"Net ID: (\d+)")
SITE = re.compile(r"Site(?: ID)?: (\d+(?:\.\d+)?)")
REST = re.compile(r"Rest LSN: (\d+)")


def slot_state(burst):
    """Type of a DMR burst -> state of its slot; None = it says nothing (terminators)."""
    if burst == "IDLE":
        return "idle"
    if burst[0] == "V" or burst == "PI":            # VC1-VC6, VLC; PI = the header of an encrypted call
        return "voice"
    if burst[0] == "R" or burst in ("DATA", "UDTC", "UDTU"):      # data header, R12x / R34x / R_1x / UDT blocks
        return "data"
    return "control" if burst in ("CSBK", "MBCH", "MBCC") else None


class DmrSystem:
    def __init__(self, on_data):
        self.on_data = on_data
        self.dial = None
        self.reset()

    def reset(self):
        self.slot = 1                 # slot of the last burst: most lines after it do not repeat it
        self.slots = {}               # slot -> (state, time)
        self.data = {}                # slot -> running data transmission
        self._forget()

    def _forget(self):
        self.vendor = self.system = ""
        self.net = self.site = self.rest = None

    def feed(self, line, t, dial):
        if self.dial is None or abs(dial - self.dial) > RETUNE_HZ:
            self.finish()
            self._forget()
            self.slots = {}
            self.dial = dial
        m = SYNC.search(line)
        if m:
            self.slot = int(m[1])
            state = slot_state(m[2].upper())
            if state:
                self.slots[self.slot] = (state, t)
            return
        if "ERR" not in line:
            self._system(line)
        self._data(line, t)

    # ---------- the system ----------

    def _system(self, line):
        for pattern, vendor, system in SYSTEMS:
            if pattern.search(line):
                break
        else:
            return
        self.vendor = vendor or self.vendor
        if system and not (system == "Tier III" and self.system):      # Capacity Max sends the Tier III lines as well
            self.system = system
        if system:
            for name, pattern in (("net", NET), ("site", SITE), ("rest", REST)):
                m = pattern.search(line)
                if m:
                    setattr(self, name, m[1])

    # ---------- data transmissions ----------

    def _data(self, line, t):
        m = PREAMBLE.search(line)
        if m:
            self._open(self.slot, "group" if m[1] == "Group" else "private", m[2], m[3], t)
            return
        m = HEADER.search(line)
        if m:
            slot, kind = int(m[1]), m[3]
            if kind.startswith("Response"):
                d = self.data.get(slot)
                if d and (d["src"], d["tgt"]) == (m[5], m[4]):       # the answer goes the other way
                    d["last"], d["answered"] = t, True
                return                                               # an answer to something not heard: left out
            d = self._open(slot, "group" if m[2] == "Group" else "private", m[4], m[5], t)
            if kind.startswith("Short Data"):
                d["kind"] = d["kind"] or "short data"
            return
        s = SLOT.search(line)
        d = self.data.get(int(s[1]) if s else self.slot)
        if not d or t - d["last"] > DATA_GAP_S:
            return
        if d["answered"]:
            m = ANSWER.search(line)
            if m and "DATA RESP" in line:
                d["answer"] = m[1]
            return
        if ENC.search(line):
            d["enc"], d["last"] = True, t
            m = ALG.search(line)
            if m:
                d["alg"] = ALG_NAMES.get(m[1], m[1])
            m = KEY.search(line)
            if m and int(m[1], 16):
                d["key"] = f"key {int(m[1], 16)}"
        if "[Moto]" in line:
            d["vendor"] = "MOTOTRBO"
        for pattern, kind in KINDS:
            if pattern.search(line):
                d["kind"], d["last"] = kind, t
                break

    def _open(self, slot, type_, src, tgt, t):
        d = self.data.get(slot)
        if d and (d["answered"] or t - d["last"] > DATA_GAP_S or (d["src"], d["tgt"]) != (src, tgt)):
            self._end(slot)
            d = None
        if not d:
            d = self.data[slot] = {"time": t, "src": src, "tgt": tgt, "type": type_, "kind": "", "enc": False, "alg": "", "key": "", "vendor": "",
                                   "answered": False, "answer": "", "dial": self.dial}
        d["last"] = t
        return d

    def _end(self, slot):
        d = self.data.pop(slot, None)
        if not d:
            return
        kind = d["kind"] or "data"
        text = ", ".join(x for x in (f"{d['vendor']} {kind}".strip(), f"{d['alg']} {d['key']}".strip(), f"answer {d['answer']}" if d["answer"] else "answered" if d["answered"] else "") if x)
        self.on_data({"time": round(d["time"], 1), "proto": "DMR", "slot": slot, "tgt": d["tgt"], "src": d["src"], "type": d["type"],
                      "alias": text, "enc": d["enc"], "freq_hz": d["dial"], "duration": round(d["last"] - d["time"], 1), "data": kind})

    def tick(self, t):
        for slot in [s for s, d in self.data.items() if t - d["last"] > DATA_GAP_S]:
            self._end(slot)

    def finish(self):
        for slot in list(self.data):
            self._end(slot)

    def state(self, t):
        return {"vendor": self.vendor, "system": self.system, "net": self.net, "site": self.site, "rest": self.rest,
                "slots": {str(s): state for s, (state, at) in sorted(self.slots.items()) if t - at <= SLOT_HOLD_S}}
