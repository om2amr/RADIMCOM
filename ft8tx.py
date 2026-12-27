"""FT8 transmitting: standard messages -> 79 tones -> GFSK audio at the sound card rate, the 15 s slot timing and a QSO
sequencer like WSJT-X's auto-sequence (Tx1..Tx6), plus an ADIF line for a finished QSO.

Used by ft8qso.py (DECODERS › FT8 › TX). The radio side (PTT, frequency) is rigfollow.py / rig897.py, the sound card
side txaudio.py.

Messages: the 77-bit "standard" type (i3 = 1, /P: i3 = 2) with two standard callsigns or CQ/QRZ/DE, and a grid,
report, R+report, RRR, RR73, 73 or nothing: "CQ OM0ABC JN88", "OK1ABC OM0ABC -12", "OM0ABC OK1ABC R-09",
"OK1ABC OM0ABC RR73", "OK1ABC OM0ABC 73". A nonstandard partner call (EG1SANTA, PC40EUDXF) goes as its 22-bit hash
in the same message type, "<EG1SANTA> OM0ABC JN88" (its station knows its own hash); ours must be standard. A directed CQ "CQ DX OM0ABC JN88" (CQ + 1..4 letters or 3 digits, WSJT-X CQ_aaaa / CQ_nnn)
is sent too. Compound calls (OK/OM0ABC), free text and contest messages are
not supported and are refused. Packing and the LDPC/CRC come from PyFT8 (already used by the FT8 decoder); the
channel symbols are checked against WSJT-X's ft8code in tests/test_ft8tx.py.

Cost: one message = 79 symbols, the waveform (12.64 s) is computed once per message in ~10 ms; nothing runs between
transmissions.
"""
import datetime
import re
import threading
import time

import numpy as np

import ft8  # noqa: F401  (stubs pyaudio before PyFT8 is imported)

try:
    from PyFT8 import transmitter as _pft8
    IMPORT_ERROR = None
except Exception as e:  # noqa: BLE001
    _pft8 = None
    IMPORT_ERROR = f"FT8 encoder not available ({e})"

SYM_S = 0.16            # 6.25 Bd
NSYM = 79
CYCLE_S = 15.0
TX_START_S = 0.5        # WSJT-X starts the transmission 0.5 s into the slot
LATE_S = 2.0            # a later start in the current slot is allowed, the elapsed part is skipped (as WSJT-X does)
TX_S = NSYM * SYM_S     # 12.64 s
BT = 2.0
F_MIN, F_MAX = 200.0, 3000.0   # audio offset of the lowest tone; the whole signal (+50 Hz) stays in the SSB passband
# The FT-897's TX passband for the DATA audio (DIG, measured with a sweep 2026-12-11): flat ±1.5 dB 100-2600 Hz,
# -3.5 dB at 2700, -10 dB at 2800. TX set by hand: the signal (+50 Hz) up to 2700 Hz. Chosen by itself (HUNT, AUTO Hz):
# TX_AUTO_MIN..TX_AUTO_MAX, the signal up to 2600 Hz (within 2 dB of the best)
TX_MIN, TX_MAX = F_MIN, 2650.0
TX_AUTO_MIN, TX_AUTO_MAX = 200.0, 2550.0
SWAP_MAX_BAD = 3        # Sender.swap: at most this many symbols already sent may differ from the new message
COSTAS = [3, 1, 4, 0, 6, 5, 2]

CALL_RE = re.compile(r"^[A-Z0-9]{1,3}[0-9][A-Z]{1,3}(/P|/R)?$")
# a nonstandard call (EG1SANTA, PC40EUDXF, a compound RD9M/3 or OK/DL1ABC): sent as a 22-bit hash <EG1SANTA> in place
# of a standard call; WSJT-X allows A-Z 0-9 / in up to 11 characters
NONSTD_RE = re.compile(r"^(?=.*\d)(?=.*[A-Z])[A-Z0-9][A-Z0-9/]{1,9}[A-Z0-9]$")
NTOKENS = 2063592
GRID_RE = re.compile(r"^[A-R]{2}[0-9]{2}$")
REPORT_RE = re.compile(r"^R?[+-][0-9]{2}$")
SPECIAL = ("CQ", "QRZ", "DE")
CQ_MOD_RE = re.compile(r"^[A-Z]{1,4}$")     # directed CQ: CQ DX, CQ EU, CQ POTA (WSJT-X CQ_aaaa)
CQ_NUM_RE = re.compile(r"^[0-9]{3}$")       # CQ 290 (a QSY frequency, WSJT-X CQ_nnn)
ENDINGS = ("RRR", "RR73", "73")


class MessageError(ValueError):
    pass


def is_grid(x):
    """A 4-character locator; RR73 has the same shape but is the end of a QSO (grid RR73 is not used)."""
    return bool(x) and x != "RR73" and GRID_RE.match(x) is not None


def normalize(text):
    return " ".join(text.upper().split())


def bare(call):
    """A callsign without the <> of a hashed one."""
    return call[1:-1] if call.startswith("<") and call.endswith(">") else call


def is_call(call):
    """A standard or a nonstandard callsign (bare, or <hashed>; the unresolved <...> is not one)."""
    c = bare(call)
    return bool(CALL_RE.match(c) or NONSTD_RE.match(c))


def call_token(call):
    """How a callsign goes in a message: a standard one as it is, a nonstandard one as its hash <EG1SANTA>."""
    c = bare(call)
    return c if CALL_RE.match(c) else f"<{c}>"


def hash22(call):
    """WSJT-X ihashcall(call, 22): the 22-bit hash of a callsign (11 characters, space padded)."""
    chars = " 0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ/"
    n = 0
    for ch in (call + " " * 11)[:11]:
        n = 38 * n + chars.index(ch)
    return ((47055833459 * n) & ((1 << 64) - 1)) >> (64 - 22)


def _learn_hash(call):
    """The decoder's hash table gets a call, so a message with it hashed (<OM0ABC> EG1SANTA RR73) is shown in full."""
    try:
        ft8.pft8.add_call_hash(call)
    except Exception:  # noqa: BLE001  (no PyFT8: nothing to teach)
        pass


def cq_token(mod):
    """WSJT-X pack28 of a directed CQ "CQ_<mod>": 3 digits (CQ 290) -> 3 + nnn, 1..4 letters (CQ DX, CQ EU) -> 1003 +
    the letters in base 27 (space 0, A..Z 1..26, right adjusted). None when mod is neither."""
    if CQ_NUM_RE.match(mod):
        return 3 + int(mod)
    if CQ_MOD_RE.match(mod):
        m = 0
        for ch in mod.rjust(4):
            m = 27 * m + (0 if ch == " " else ord(ch) - ord("A") + 1)
        return 3 + 1000 + m
    return None


def check_message(text):
    """Normalized message, or MessageError saying why it cannot be sent. A nonstandard callsign is put in as its hash
    (<EG1SANTA>): "EG1SANTA OM0ABC 73" -> "<EG1SANTA> OM0ABC 73". A directed CQ "CQ DX OM0ABC JN88" is allowed."""
    msg = normalize(text)
    t = msg.split(" ")
    if len(t) in (3, 4) and t[0] == "CQ" and cq_token(t[1]) is not None and not is_call(t[1]):
        rest = check_message(" ".join(["CQ"] + t[2:]))       # the call and grid checked as in a plain CQ
        return f"CQ {t[1]} {rest[3:]}"
    if len(t) not in (2, 3):
        raise MessageError("two callsigns (or CQ/QRZ/DE + callsign) and a grid, report, RRR, RR73 or 73")
    for i in (0, 1):
        if t[i] not in SPECIAL and NONSTD_RE.match(bare(t[i])) and not CALL_RE.match(bare(t[i])):
            t[i] = f"<{bare(t[i])}>"
    msg = " ".join(t)
    c1, c2 = t[0], t[1]
    if c1 not in SPECIAL and not CALL_RE.match(c1) and not c1.startswith("<"):
        raise MessageError(f"'{c1}' is not a callsign")
    if not CALL_RE.match(c2) and not c2.startswith("<"):
        raise MessageError(f"'{c2}' is not a callsign")
    if c1.startswith("<") and c2.startswith("<"):
        raise MessageError("only one of the two callsigns can be nonstandard")
    if c1 in SPECIAL and c2.startswith("<"):
        raise MessageError(f"{c1} with a nonstandard callsign is not supported")
    if len(t) == 3:
        x = t[2]
        if not (is_grid(x) or REPORT_RE.match(x) or x in ENDINGS):
            raise MessageError(f"'{x}' is not a grid, report (-30..+30), RRR, RR73 or 73")
        if REPORT_RE.match(x) and not -30 <= int(x.lstrip("R")) <= 30:
            raise MessageError("report -30..+30 dB")
        if c1 in SPECIAL and not is_grid(x):
            raise MessageError(f"{c1} goes with a grid or nothing")
    return msg


def pack77(text):
    """Normalized message -> 77-bit integer (i3 = 1 or 2, standard message)."""
    if IMPORT_ERROR:
        raise MessageError(IMPORT_ERROR)
    msg = check_message(text)
    t = msg.split(" ")
    mod = t.pop(1) if t[0] == "CQ" and len(t) >= 3 and not is_call(t[1]) else None   # "CQ DX OM0ABC JN88"
    c1, c2 = t[0], t[1]
    third = t[2] if len(t) == 3 else ""
    c29 = lambda c: (NTOKENS + hash22(bare(c)), 0) if c.startswith("<") else _pft8.pack_ft8_c29(c)  # noqa: E731
    a, b = (cq_token(mod), 0) if mod else c29(c1), c29(c2)
    if a is None or b is None:
        raise MessageError("callsign cannot be packed")
    if third == "":
        g15, ir = 32401, 0                    # nothing (MAXGRID4 + 1), as WSJT-X
    elif third == "RR73":
        g15, ir = 32373, 0                    # WSJT-X sends RR73 as the grid square RR73 (PyFT8 uses 32403)
    else:
        g15, ir = _pft8.pack_ft8_g15(third)
    (c28a, p1a), (c28b, p1b) = a, b
    i3 = 2 if c1.endswith("/P") or c2.endswith("/P") else 1
    return (c28a << 49) | (p1a << 48) | (c28b << 20) | (p1b << 19) | (ir << 18) | (g15 << 3) | i3


def symbols(text):
    """79 channel symbols 0..7 (Costas + LDPC(174,91) + Gray)."""
    s = list(_pft8.encode_bits77(pack77(text)))
    if len(s) != NSYM:
        raise MessageError("encoder returned a wrong symbol count")
    return s


_pulse_cache = {}


def _pulse(nsps):
    """Gaussian frequency pulse, 3 symbols long, BT = 2 (WSJT-X gfsk_pulse)."""
    p = _pulse_cache.get(nsps)
    if p is None:
        from scipy.special import erf
        c = np.pi * np.sqrt(2.0 / np.log(2.0))
        tt = (np.arange(3 * nsps) - 1.5 * nsps) / nsps
        p = 0.5 * (erf(c * BT * (tt + 0.5)) - erf(c * BT * (tt - 0.5)))
        _pulse_cache[nsps] = p
    return p


def waveform(syms, f0, fs=48000, amplitude=0.5):
    """GFSK audio (float32, peak = amplitude) of the 79 tones, lowest tone at f0 Hz, 6.25 Hz spacing, at sample rate
    fs (fs * 0.16 must be a whole number: 12000, 44100, 48000, 96000 are)."""
    if not TX_MIN <= f0 <= TX_MAX:
        raise ValueError(f"TX audio frequency {TX_MIN:.0f}-{TX_MAX:.0f} Hz")
    nsps = fs * SYM_S
    if abs(nsps - round(nsps)) > 1e-9:
        raise ValueError("fs * 0.16 s must be a whole number of samples")
    nsps = int(round(nsps))
    syms = np.asarray(syms, np.float64)
    dphi_peak = 2 * np.pi / nsps                  # one tone step (6.25 Hz) per sample, in radians
    pulse = _pulse(nsps)
    n = nsps * (len(syms) + 2)
    dphi = np.zeros(n)
    for i, s in enumerate(syms):                  # 79 vectorized adds
        if s:
            dphi[i * nsps:i * nsps + 3 * nsps] += dphi_peak * pulse * s
    # the first and last symbols are extended by half a pulse (WSJT-X gen_ft8wave)
    dphi[:2 * nsps] += dphi_peak * syms[0] * pulse[nsps:]
    dphi[-2 * nsps:] += dphi_peak * syms[-1] * pulse[:2 * nsps]
    dphi += 2 * np.pi * f0 / fs
    phi = np.cumsum(dphi[nsps:nsps + len(syms) * nsps])
    w = np.sin(phi)
    nramp = int(round(nsps / 8.0))                # raised-cosine ramps against key clicks
    ramp = (1 - np.cos(np.linspace(0, np.pi, nramp))) / 2
    w[:nramp] *= ramp
    w[-nramp:] *= ramp[::-1]
    return (amplitude * w).astype(np.float32)


def slot_parity(t):
    """0 = even slot (starts at :00 / :30), 1 = odd (:15 / :45), for a UNIX time t."""
    return int(t // CYCLE_S) % 2


def next_start(now, parity, late_s=LATE_S, dt_max=0.0):
    """(start time, seconds of audio to skip) of the next transmission in slots of this parity. A start up to late_s
    after the nominal start of the current slot still goes now: the first dt_max seconds of lateness are sent whole (the
    signal arrives with DT up to +dt_max, which every decoder searches), only the rest of the elapsed audio is skipped."""
    k = int(now // CYCLE_S)
    t0 = k * CYCLE_S + TX_START_S
    if k % 2 == parity and t0 <= now <= t0 + late_s:
        return now, max(0.0, now - t0 - dt_max)
    if k % 2 == parity and now < t0:
        return t0, 0.0
    k += 1
    if k % 2 != parity:
        k += 1
    return k * CYCLE_S + TX_START_S, 0.0


def parse(text):
    """A decoded message -> {"to", "from", "x"} (x = grid, report, R+report, RRR, RR73, 73 or ""), or None. Calls come
    bare: "<OM0ABC> EG1SANTA RR73" -> to OM0ABC, from EG1SANTA; an unresolved hash <...> is no call. LQ8's call with
    grid and report "OM0ABC OK1ABC JN79 -05": x = the report, and "grid"."""
    t = normalize(text).split(" ")
    if t[0] == "CQ" and (len(t) == 4 or len(t) == 3 and not is_call(t[1])) and is_call(t[2]):
        t = ["CQ"] + t[2:]                    # "CQ DX OK1ABC JN79", "CQ EU OK1ABC": directed CQ
    if len(t) == 4 and is_grid(t[2]) and REPORT_RE.match(t[3]) and is_call(t[0]) and is_call(t[1]):
        return {"to": bare(t[0]), "from": bare(t[1]), "x": t[3], "grid": t[2]}
    if len(t) not in (2, 3) or not is_call(t[1]) or not (t[0] in SPECIAL or is_call(t[0])):
        return None
    return {"to": bare(t[0]), "from": bare(t[1]), "x": t[2] if len(t) == 3 else ""}


def report_text(db):
    db = max(-30, min(30, int(round(db))))
    return f"{db:+03d}"


class Qso:
    """WSJT-X style auto-sequence for one contact. Feed every decode of a slot with on_decode(), ask next_message()
    before each of our slots.

    States: "cq" (calling CQ), "call" (Tx1, answering a CQ), "report" (Tx2, sent the report), "rreport" (Tx3),
    "rr73" (Tx4), "73" (Tx5), "done". retries: how many times one message is sent without an answer before giving up.
    LQ8's sequence is a subclass (lq8qso.Qso)."""

    MODE = {"mode": "FT8"}                      # ADIF
    check = staticmethod(check_message)
    report = staticmethod(report_text)

    def __init__(self, my_call, my_grid, retries=3):
        self.my = normalize(my_call)
        self.grid = normalize(my_grid)[:4]
        self.check(f"CQ {self.my} {self.grid}")
        _learn_hash(self.my)
        self.retries = retries
        self.state = "idle"
        self.dx = None
        self.dx_grid = ""
        self.rst_sent = self.rst_rcvd = None
        self.sent = 0               # times the current message went out
        self.parity = None          # our slot parity
        self.started = None         # UTC datetime of the first exchange
        self.log = None             # ADIF fields when the QSO is complete
        self.gave_up_in = None      # the state we gave up in (no answer after `retries` sends)
        self.cq_mod = ""            # directed CQ: "DX" -> "CQ DX OM0ABC JN88"

    # --- starting ---
    def call_cq(self, parity, mod=""):
        """mod: a directed CQ ("DX" -> "CQ DX OM0ABC JN88"), "" a plain one."""
        mod = normalize(mod or "")
        if mod:
            self.check(f"CQ {mod} {self.my} {self.grid}")
        self.cq_mod = mod
        self._go("cq", parity)

    def answer(self, decode_text, snr_db, decode_parity, skip_grid=False, prev=None):
        """Answer a decoded CQ (or a station calling us): we transmit in the other slot parity. skip_grid: the first
        message is the report "DX MYCALL -07" instead of the grid (WSJT-X "Skip Tx1"). prev: the QSO before this one;
        with the same station (we gave up, it answered later) its reports, grid, start and log are kept, so the QSO goes
        on where it stopped (R-10 -> RR73 with the report we sent) and is not logged twice."""
        m = parse(decode_text)
        if not m:
            raise MessageError("not a message to answer")
        self.dx = m["from"]
        self.dx_grid = m["x"] if is_grid(m["x"]) else ""
        self.rst_sent = self.report(snr_db)
        self.started = datetime.datetime.now(datetime.timezone.utc)
        if m["to"] == self.my and prev is not None and prev.dx == self.dx and prev.rst_sent:
            self.rst_sent, self.rst_rcvd = prev.rst_sent, prev.rst_rcvd
            self.dx_grid = self.dx_grid or prev.dx_grid
            self.started = prev.started or self.started
            self.log = prev.log
            if prev.log is not None:
                self._written = getattr(prev, "_written", False)
        if m["to"] == self.my:                     # they already called us
            self._advance(m, snr_db)
            self.parity = 1 - decode_parity
        else:
            self._go("report" if skip_grid else "call", 1 - decode_parity)

    def stop(self):
        self.state = "idle"

    def call_again(self):
        """After giving up (no answer after `retries` sends): the message we gave up on goes again, `retries` more
        times. False when there is nothing to go on with."""
        st = getattr(self, "gave_up_in", None)
        if self.state != "idle" or not self.dx or st is None:
            return False
        self.gave_up_in = None
        self._go(st)
        return True

    def _go(self, state, parity=None):
        self.state = state
        self.sent = 0
        if parity is not None:
            self.parity = parity

    # --- receiving ---
    def on_decode(self, text, snr_db, decode_parity=None):
        """One decoded message from the other slot. Returns True when it moved the sequence on."""
        m = parse(text)
        if not m or m["to"] != self.my:
            return False
        if self.state == "cq" and self.dx is None:
            # several stations answer our CQ: the first one decoded in the slot is taken, the rest are ignored;
            # a message that cannot start a QSO (e.g. a bare 73) does not take the place
            self.dx = m["from"]
            if not self._advance(m, snr_db):
                self.dx = None
                return False
            self.started = datetime.datetime.now(datetime.timezone.utc)
            if decode_parity is not None:
                self.parity = 1 - decode_parity
            return True
        if m["from"] != self.dx:
            return False
        if decode_parity is not None:
            self.parity = 1 - decode_parity
        return self._advance(m, snr_db)

    def _advance(self, m, snr_db):
        x = m["x"]
        if is_grid(x) and self.state in ("cq", "call", "idle"):
            self.dx_grid = x
            self.rst_sent = report_text(snr_db)
            self._go("report")
        elif REPORT_RE.match(x) and not x.startswith("R") and self.state in ("call", "report", "cq", "idle"):
            self.rst_rcvd = x
            if self.rst_sent is None:
                self.rst_sent = report_text(snr_db)
            self._go("rreport")
        # "idle": answer() on a message in the middle of a QSO (a double click on the station's R+report / RR73 after we
        # gave up, or a station that comes straight with it), as WSJT-X: R+report -> RR73, RRR / RR73 -> 73
        elif REPORT_RE.match(x) and x.startswith("R") and self.state in ("report", "rreport", "call", "cq", "idle"):
            self.rst_rcvd = x[1:]
            if self.rst_sent is None:
                self.rst_sent = report_text(snr_db)
            self._go("rr73")
        elif x in ("RRR", "RR73") and self.state in ("rreport", "rr73", "idle"):
            self._finish()
            self._go("73")
        elif x == "73" and self.state in ("rr73", "73"):
            self._finish()
            self._go("done")
        else:
            return False
        return True

    def late_end(self, text):
        """The partner's RRR / RR73 / 73 after we gave up (idle) with both reports known: it did get our R+report,
        only a cycle late (busy with another station). The QSO is complete: logged, nothing more is sent."""
        m = parse(text)
        if (self.state != "idle" or self.log is not None or not m or m["to"] != self.my or m["from"] != self.dx
                or m["x"] not in ENDINGS or self.rst_sent is None or self.rst_rcvd is None):
            return False
        self._finish()
        self._go("done")
        return True

    # --- transmitting ---
    def message(self):
        """The message for the current state (without counting it)."""
        dx, my = call_token(self.dx) if self.dx else self.dx, self.my
        cq = f"CQ {self.cq_mod} " if self.cq_mod else "CQ "
        return {"cq": f"{cq}{my} {self.grid}", "call": f"{dx} {my} {self.grid}",
                "report": f"{dx} {my} {self.rst_sent}", "rreport": f"{dx} {my} R{self.rst_sent}",
                "rr73": f"{dx} {my} RR73", "73": f"{dx} {my} 73"}.get(self.state)

    def next_message(self):
        """The message to send in our next slot, or None (done, idle or no answer after `retries` sends)."""
        msg = self.message()
        if msg is None:
            return None
        if self.state == "73" and self.sent >= 1:   # 73 goes once
            self._go("done")
            return None
        if self.state == "rr73" and self.sent >= 2 and self.log:
            self._go("done")
            return None
        if self.state == "rr73" and self.sent == 0:
            self._finish()                          # both reports known: logged when RR73 goes out (WSJT-X)
        if self.state != "cq" and self.sent >= self.retries:
            self.gave_up_in = self.state            # call_again() goes on from here
            self.state = "idle"
            return None
        self.sent += 1
        return msg

    def _finish(self):
        if self.log is None:
            self.log = {"call": self.dx, "gridsquare": self.dx_grid, **self.MODE, "rst_sent": self.rst_sent,
                        "rst_rcvd": self.rst_rcvd or "", "station_callsign": self.my, "my_gridsquare": self.grid,
                        "qso_date": (self.started or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%d"),
                        "time_on": (self.started or datetime.datetime.now(datetime.timezone.utc)).strftime("%H%M%S")}


def adif_record(fields, freq_hz=None):
    """One ADIF record line from Qso.log (freq in MHz and band added when freq_hz is given)."""
    f = dict(fields)
    if freq_hz:
        f["freq"] = f"{freq_hz / 1e6:.6f}"
        f["band"] = band_of(freq_hz) or ""
    now = datetime.datetime.now(datetime.timezone.utc)
    f.setdefault("qso_date_off", now.strftime("%Y%m%d"))
    f.setdefault("time_off", now.strftime("%H%M%S"))
    return "".join(f"<{k}:{len(str(v))}>{v} " for k, v in f.items() if v not in (None, "")) + "<eor>"


class Sender:
    """One FT8 transmission at a time: waits for the slot, keys the radio TX_DELAY_S before the audio (relays settle,
    as WSJT-X's "Tx delay" 0.2 s), plays the tones with PTT keepalives, releases PTT at the end, on stop() and on any
    error. rig: rig897.Ft897 (ptt(on), keepalive()); player: txaudio.Player (rate, play(), stop(), playing)."""

    TX_DELAY_S = 0.2
    TAIL_S = 0.15

    def __init__(self, rig, player, audio_hz=1500.0, clock=time.time):
        self.rig, self.player, self.audio_hz, self.clock = rig, player, audio_hz, clock
        self._thread = None
        self._stop = threading.Event()
        self.result = ""                  # "sent", "stopped", "error: ..."
        self.message = None
        self.start_at = None
        self.symbols = symbols            # message -> 79 tones (LQ8: lq8qso.symbols, set by ft8qso)
        self._syms, self._skip_n = None, 0     # the symbols going out, samples cut from the start (late start)

    @property
    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def send(self, message, parity, on_done=None, tx_hz=None, late_s=LATE_S, dt_max=0.0):
        """Schedules `message` in the next slot of `parity`. Returns (start time, seconds skipped). The audio is
        built here, so a message that cannot be sent fails at once."""
        if self.busy:
            raise RuntimeError("a transmission is running")
        syms = self.symbols(message)
        audio = waveform(syms, self.audio_hz, fs=self.player.rate)
        start, skip = next_start(self.clock(), parity, late_s, dt_max)
        self._skip_n = int(skip * self.player.rate) if skip else 0
        audio = audio[self._skip_n:]
        self.message = normalize(message)
        self._syms = syms
        self.play(audio, start, on_done, tx_hz)
        return start, skip

    def swap(self, message, max_bad=None):
        """A late decode changed the message while this one goes out: as WSJT-X (m_restart, PTT stays), the symbols
        not sent yet become those of `message`. The audio is the GFSK of old symbols up to a point a little ahead of
        what the card has got (so the switch is seamless, the phase continuous) and the new ones from there. Refused
        (False, the old message plays on) when more than max_bad of the symbols already sent differ from the new
        message: then it would not decode. A step of a QSO with the same station differs only after ~4 s (the two
        calls come first)."""
        player, syms = self.player, getattr(self, "_syms", None)
        if not self.busy or syms is None or not hasattr(player, "replace") or self._stop.is_set():
            return False
        new = self.symbols(message)
        nsps = int(round(player.rate * SYM_S))
        sent = self._skip_n + int(getattr(player, "pos", 0))   # samples of the whole message handed to the card
        # the first new symbol: its pulse (3 symbols) starts 1 symbol before it, still 2 symbols past what the card has
        # (the player may write a block or two of 2048 samples while this is computed)
        k = -(-(sent + 2 * nsps) // nsps) + 1
        if k >= NSYM:
            return False
        if sum(a != b for a, b in zip(syms[:k], new[:k])) > (SWAP_MAX_BAD if max_bad is None else max_bad):
            return False
        mixed = list(syms[:k]) + list(new[k:])
        player.replace(waveform(mixed, self.audio_hz, fs=player.rate)[self._skip_n:])
        self._syms, self.message = mixed, normalize(message)
        return True

    def play(self, audio, start, on_done=None, tx_hz=None):
        """Any audio (e.g. the TUNE tone) at UNIX time start, with the same PTT handling as a message."""
        if self.busy:
            raise RuntimeError("a transmission is running")
        self.start_at, self.result = start, ""
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(audio, start, on_done, tx_hz), name="ft8-send",
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.player.stop(wait=False)
        if self._thread is not None:
            self._thread.join(2.0)

    def _run(self, audio, start, on_done, tx_hz):
        keyed = False
        try:
            while not self._stop.is_set() and self.clock() < start - self.TX_DELAY_S:
                self._stop.wait(min(0.05, start - self.TX_DELAY_S - self.clock()))
            if self._stop.is_set():
                self.result = "stopped"
                return
            self.rig.ptt(True, tx_hz=tx_hz)       # raises outside the bands: no audio then
            keyed = True
            ended = threading.Event()
            t_audio = max(start, self.clock() + self.TX_DELAY_S)
            self.player.play(audio, start_at=t_audio, on_done=lambda reason: ended.set())
            while not ended.wait(0.4):
                if self._stop.is_set():
                    self.player.stop(wait=False)
                self.rig.keepalive()
            end = getattr(self.player, "last_end", "done")
            # WASAPI returns from stop_stream() before its buffer has played out: PTT stays on until the computed
            # end of the audio plus TAIL_S, so the last symbol is not cut.
            t_end = t_audio + len(audio) / self.player.rate + self.TAIL_S
            while end == "done" and not self._stop.is_set() and self.clock() < t_end:
                self._stop.wait(min(0.05, t_end - self.clock()))
                self.rig.keepalive()
            self.result = "sent" if end == "done" else ("stopped" if end == "stopped" else end)
        except Exception as e:  # noqa: BLE001
            self.result = f"error: {e}"
        finally:
            # an error (e.g. PTT keepalive after a retune) must not leave the audio playing on: the next send / TUNE
            # would find the player busy ("already playing")
            if getattr(self.player, "playing", False):
                self.player.stop()
            if keyed:
                try:
                    self.rig.ptt(False)
                except Exception as e:  # noqa: BLE001
                    self.result = f"error: PTT release failed: {e}"
            if on_done:
                on_done(self.result)


BANDS = [(1.8e6, 2.0e6, "160m"), (3.5e6, 4.0e6, "80m"), (5.3e6, 5.4e6, "60m"), (7.0e6, 7.3e6, "40m"),
         (10.1e6, 10.15e6, "30m"), (14.0e6, 14.35e6, "20m"), (18.068e6, 18.168e6, "17m"), (21.0e6, 21.45e6, "15m"),
         (24.89e6, 24.99e6, "12m"), (28.0e6, 29.7e6, "10m"), (50e6, 54e6, "6m"), (70e6, 71e6, "4m"),
         (144e6, 148e6, "2m"), (420e6, 450e6, "70cm")]


def band_of(hz):
    return next((n for lo, hi, n in BANDS if lo <= hz <= hi), None)
