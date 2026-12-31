"""Yaesu FT-897 / FT-897D CAT control and PTT through a digital-mode interface (also fits the FT-857 and FT-817).

Prepared on the side: nothing in app.py uses this module yet.

CAT: 5-byte commands [P1 P2 P3 P4 CMD] at 4800 / 9600 / 38400 Bd, 8 data bits, 2 stop bits, no handshake (menu "CAT
RATE" on the radio). Frequencies are 8 BCD digits in 10 Hz steps: 14.074 MHz = 01 40 74 00.

PTT: by the RTS or DTR line of the interface (this station: CP2102 on COM5, RTS, as WSJT-X uses it) or by the CAT
command 08 / 88. pyserial raises RTS and DTR on open() on Windows, which would key the radio, so both are set low
before the port is opened.

Safety: PTT is refused outside the bands an `allowed(hz)` function accepts (app.tx_band once wired in), turned off when
no keepalive came for `hold_s`, after `max_s` of one transmission, on close() and at interpreter exit.
"""
import atexit
import threading
import time

BAUDS = (4800, 9600, 38400)
READ_TIMEOUT_S = 0.3
HOLD_S = 1.5        # no keepalive for this long: PTT off (like the LimeSDR TX in app.py)
MAX_S = 120.0       # one transmission at most this long
FREQ_MIN_HZ = 100_000
FREQ_MAX_HZ = 470_000_000
# what the FT-897 can receive (Operating Manual specs): a read outside it is a garbled reply, not a frequency
COVERAGE_HZ = ((100_000, 56_000_000), (76_000_000, 108_000_000), (118_000_000, 164_000_000),
               (420_000_000, 470_000_000))
READ_TRIES = 3        # a garbled READ FREQUENCY (RF on the CAT line while transmitting) is asked again this often

# Set-mode codes (CMD 07) and the mode byte of the read command (CMD 03).
MODES = {"LSB": 0x00, "USB": 0x01, "CW": 0x02, "CWR": 0x03, "AM": 0x04, "WFM": 0x06, "FM": 0x08, "DIG": 0x0A,
         "PKT": 0x0C, "FMN": 0x88}
MODE_NAMES = {v: k for k, v in MODES.items()}
MODE_NAMES.update({0x82: "CWN", 0x83: "CWRN", 0x8A: "DIGN", 0x8C: "PKTN"})   # narrow filter variants in the read byte
MODE_NAMES[0xFC] = "PKT"   # read steadily from the real radio on 70 cm (2026-12-18: 43 72 09 88 FC), low nibble = PKT

CMD_LOCK_ON, CMD_LOCK_OFF = 0x00, 0x80
CMD_SET_FREQ = 0x01
CMD_SPLIT_ON, CMD_SPLIT_OFF = 0x02, 0x82
CMD_READ_FREQ_MODE = 0x03
CMD_SET_MODE = 0x07
CMD_PTT_ON, CMD_PTT_OFF = 0x08, 0x88
CMD_VFO_TOGGLE = 0x81
CMD_READ_RX = 0xE7
CMD_READ_TX = 0xF7
CMD_READ_METERS = 0xBD    # undocumented; the FT-817 has it with another order of the meters; read only (0xBC writes the EEPROM, 0xBE resets the radio)
ALC_FROM_S = 0.8          # the first BD reply after PTT ON is one byte (seen 2026-12-28): not asked before this
ALC_TRIES = 3             # so many BD without a full reply in a row: not asked again in this transmission


def freq_to_bcd(hz):
    """Hz -> 4 BCD bytes in 10 Hz steps (rounded)."""
    hz = int(round(hz / 10.0)) * 10
    if not FREQ_MIN_HZ <= hz <= FREQ_MAX_HZ:
        raise ValueError(f"{hz} Hz is outside {FREQ_MIN_HZ}-{FREQ_MAX_HZ} Hz")
    digits = f"{hz // 10:08d}"
    return bytes(int(digits[i]) << 4 | int(digits[i + 1]) for i in range(0, 8, 2))


def bcd_to_freq(b):
    """4 BCD bytes (10 Hz steps) -> Hz; ValueError on a non-BCD nibble (a garbled reply)."""
    n = 0
    for byte in b[:4]:
        hi, lo = byte >> 4, byte & 0x0F
        if hi > 9 or lo > 9:
            raise ValueError(f"not BCD: {bytes(b[:4]).hex()}")
        n = n * 100 + hi * 10 + lo
    return n * 10


def frame(cmd, p=b"\x00\x00\x00\x00"):
    p = bytes(p)
    if len(p) != 4:
        raise ValueError("4 parameter bytes")
    return p + bytes([cmd])


def parse_rx_status(byte):
    """CMD E7 reply (FT-897 Operating Manual p. 62, Note 3): bits 0-3 S-meter (S0..S9 = 0..9, then +10..+60 dB),
    bit 4 dummy, bit 5 discriminator off-centre, bit 6 CTCSS/DCS un-matched, bit 7 squelch closed (no signal)."""
    return {"s_meter": byte & 0x0F, "squelch_open": not byte & 0x80, "tone_match": not byte & 0x40,
            "disc_centered": not byte & 0x20}


def parse_tx_status(byte):
    """CMD F7 reply, valid while transmitting (Note 4): bits 0-3 PO meter, bit 4 dummy, bit 5 split, bit 6 high SWR,
    bit 7 PTT. Seen on the radio (2026-12-04): 0xFF in RX, 0x22 keyed with split on at LOW power, so bit 7 = 0 is
    keyed (as Hamlib reads it) and bit 5 = 1 is split on (the manual's "split off" reads the other way)."""
    return {"ptt": not byte & 0x80, "po": byte & 0x0F, "high_swr": bool(byte & 0x40), "split": bool(byte & 0x20)}


def parse_tx_meters(b):
    """CMD BD reply while transmitting: PWR (as the PO of F7) and ALC, 0-15 each. Checked against the radio's display on
    2026-12-28 (ALC within one bar); the second byte (probably SWR and MOD) is not used."""
    return {"po": b[0] >> 4, "alc": b[0] & 0x0F}


def open_serial(device, baud):
    """The port with RTS and DTR low from the first moment (8N2, as the FT-897 CAT wants)."""
    import serial
    port = serial.Serial()
    port.port, port.baudrate = device, baud
    port.bytesize, port.parity, port.stopbits = serial.EIGHTBITS, serial.PARITY_NONE, serial.STOPBITS_TWO
    port.timeout, port.write_timeout = READ_TIMEOUT_S, 1.0
    port.rtscts = port.dsrdtr = port.xonxoff = False
    port.rts = port.dtr = False
    port.open()
    port.rts = port.dtr = False
    return port


class Ft897:
    """One radio on one serial port. cat=False: the port only keys PTT (an interface without CAT lines)."""

    def __init__(self, device, baud=4800, ptt="rts", cat=True, allowed=None, opener=open_serial,
                 clock=time.monotonic, hold_s=HOLD_S, max_s=MAX_S, tracer=None):
        if ptt not in ("rts", "dtr", "cat", "none"):
            raise ValueError("ptt is rts, dtr, cat or none")
        if baud not in BAUDS:
            raise ValueError(f"baud is one of {BAUDS}")
        if ptt == "cat" and not cat:
            raise ValueError("PTT by CAT needs cat=True")
        self.device, self.baud, self.ptt_method, self.cat = device, baud, ptt, cat
        self.allowed = allowed            # allowed(hz) -> band name or None; None = PTT always refused
        self.tracer = tracer              # tracer(entry): every CAT exchange and PTT line change (catlog.py)
        self.opener, self.clock = opener, clock
        self.hold_s, self.max_s = hold_s, max_s
        self.lock = threading.RLock()
        self.port = None
        self.tx_on = False
        self.tx_since = self.tx_seen = 0.0
        self.alc_fails = 0                # BD without a full reply in a row, in this transmission
        self.tx_reason = ""               # why the last PTT ended
        self.freq_hz = None               # last frequency read or set
        self.mode = None
        self._watch = None
        self._stop = threading.Event()

    # ---------- port ----------
    def open(self):
        with self.lock:
            if self.port is None:
                self.port = self.opener(self.device, self.baud)
                self._stop.clear()
                self._watch = threading.Thread(target=self._watchdog, name="ft897-ptt-watchdog", daemon=True)
                self._watch.start()
                atexit.register(self.close)
        return self

    def close(self):
        with self.lock:
            if self.port is not None:
                try:
                    self._ptt_line(False, "closed")
                finally:
                    self._stop.set()
                    try:
                        self.port.close()
                    finally:
                        self.port = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()

    # ---------- CAT ----------
    def _cmd(self, cmd, p=b"\x00\x00\x00\x00", reply=0):
        if not self.cat:
            raise RuntimeError("this interface has no CAT")
        with self.lock:
            if self.port is None:
                raise RuntimeError("port not open")
            self.port.reset_input_buffer()
            f = frame(cmd, p)
            t0, w0 = time.time(), time.perf_counter()
            self.port.write(f)
            if not reply:
                # The FT-897 acknowledges a command without data with one byte (0x00, seen on the radio 2026-12-04):
                # read it here, else it is taken as the first byte of the next reply.
                self._trace(f, self.port.read(1), t0, w0, "ack")
                return b""
            data = self.port.read(reply)
            self._trace(f, data, t0, w0, reply)
            if len(data) != reply:
                raise TimeoutError(f"CAT: {len(data)} of {reply} bytes for command {cmd:02X} (radio off, wrong "
                                   f"rate or no CAT line)")
            return data

    def _trace(self, f, data, t0, w0, want):
        if self.tracer:
            try:
                self.tracer({"t": t0, "ms": (time.perf_counter() - w0) * 1000, "tx": bytes(f), "rx": bytes(data),
                             "want": want})
            except Exception:             # the debug log must never break the radio
                pass

    def _trace_note(self, text, ok=None):
        if self.tracer:
            try:
                self.tracer({"t": time.time(), "note": text, "ok": ok})
            except Exception:
                pass

    garbled = 0         # bad replies of READ FREQUENCY so far (RF on the CAT line): TUNE looks at it (txauto.py)

    def read_freq_mode(self):
        """(Hz, mode name) of the current VFO. A garbled reply (no mode code, not BCD, outside the radio's coverage) is
        asked again; still garbled: the last good reading stands (or ValueError without one). Seen 2026-12-07 on 30 m:
        the first read after PTT ON gave 25 11 37 54 2E (251.1375 MHz, mode 0x2E) and the band check ended TX."""
        with self.lock:
            bad = None
            for _ in range(READ_TRIES):
                try:
                    data = self._cmd(CMD_READ_FREQ_MODE, reply=5)
                except TimeoutError as e:   # keyed: bytes lost to RF (3 or 4 of 5 seen); not keyed: the radio is off
                    if not self.tx_on:
                        raise
                    bad = e
                    self.garbled += 1
                    continue
                try:
                    hz = bcd_to_freq(data[:4])
                    if data[4] not in MODE_NAMES or not any(a <= hz <= b for a, b in COVERAGE_HZ):
                        raise ValueError(f"no frequency + mode: {bytes(data).hex(' ')}")
                except ValueError as e:
                    bad = e
                    self.garbled += 1
                    continue
                self.freq_hz, self.mode = hz, MODE_NAMES[data[4]]
                return self.freq_hz, self.mode
            if self.freq_hz is None:
                raise ValueError(f"CAT: garbled frequency reply ({bad})")
            self._trace_note(f"garbled frequency reply {READ_TRIES}x ({bad}): the last one kept, "
                             f"{self.freq_hz / 1e6:.5f} MHz", False)
            return self.freq_hz, self.mode

    def set_freq(self, hz):
        """Tunes the current VFO (10 Hz steps). Also allowed while transmitting: the satellite Doppler on the uplink
        moves the TX frequency, but never out of the allowed bands."""
        with self.lock:
            if self.tx_on and not (self.allowed and self.allowed(hz)):
                self._ptt_line(False, "tuned out of the TX bands")
                raise ValueError(f"{hz / 1e6:.5f} MHz is outside the TX bands: PTT off")
            self._cmd(CMD_SET_FREQ, freq_to_bcd(hz))
            self.freq_hz = int(round(hz / 10.0)) * 10

    def set_mode(self, mode):
        code = MODES.get(mode.upper())
        if code is None or mode.upper() == "WFM":
            raise ValueError(f"mode is one of {[m for m in MODES if m != 'WFM']}")
        self._cmd(CMD_SET_MODE, bytes([code, 0, 0, 0]))
        self.mode = mode.upper()

    def rx_status(self):
        return parse_rx_status(self._cmd(CMD_READ_RX, reply=1)[0])

    def tx_status(self):
        """The F7 PO / HIGH SWR meter. While keyed a lost reply byte (RF on the CAT line) is asked again; still lost:
        the last reading stands (the port is not let go, which would end the transmission)."""
        with self.lock:
            for _ in range(READ_TRIES):
                try:
                    self._last_tx = parse_tx_status(self._cmd(CMD_READ_TX, reply=1)[0])
                    return self._last_tx
                except TimeoutError:
                    if not self.tx_on:
                        raise
            return getattr(self, "_last_tx", None) or parse_tx_status(0x80)

    def tx_alc(self):
        """The ALC meter 0-15 while keyed, None = not known (too early, no reply, a radio without BD). A missing reply
        never ends the transmission and costs at most ALC_TRIES timeouts of it."""
        with self.lock:
            if not self.tx_on or self.alc_fails >= ALC_TRIES or self.clock() - self.tx_since < ALC_FROM_S:
                return None
            try:
                alc = parse_tx_meters(self._cmd(CMD_READ_METERS, reply=2))["alc"]
            except TimeoutError:
                self.alc_fails += 1
                return None
            self.alc_fails = 0
            return alc

    def split(self, on):
        self._cmd(CMD_SPLIT_ON if on else CMD_SPLIT_OFF)

    def toggle_vfo(self):
        self._cmd(CMD_VFO_TOGGLE)

    # ---------- PTT ----------
    def ptt(self, on, tx_hz=None):
        """on=True keys the radio (and counts as a keepalive), on=False releases it. tx_hz: the TX frequency when it
        cannot be read (no CAT); with CAT the radio's own frequency is checked. Returns the band name."""
        with self.lock:
            if not on:
                self._ptt_line(False, "released")
                return None
            if self.port is None:
                raise RuntimeError("port not open")
            if self.cat:
                tx_hz = self.read_freq_mode()[0]
            if tx_hz is None:
                raise ValueError("TX frequency unknown (no CAT): give tx_hz")
            band = self.allowed(tx_hz) if self.allowed else None
            if not band:
                self._ptt_line(False, "out of TX bands")
                raise ValueError(f"{tx_hz / 1e6:.5f} MHz is outside the allowed TX bands")
            now = self.clock()
            self.tx_seen = now
            if not self.tx_on:
                self._ptt_line(True, "")
                self.tx_since = now
                self.alc_fails = 0
            return band

    def keepalive(self):
        with self.lock:
            if self.tx_on:
                self.tx_seen = self.clock()

    def stop_tx(self, reason):
        """PTT off now with the reason (e.g. HIGH SWR): the keepalives of the page / FT8 then see TX ended."""
        with self.lock:
            if self.tx_on:
                self._ptt_line(False, reason)

    def _ptt_line(self, on, reason):
        if self.port is None:
            self.tx_on = False
            return
        if self.ptt_method == "rts":
            self.port.rts = on
            self._trace_note(f"RTS {'HIGH: PTT ON' if on else 'LOW: PTT OFF'}{f' ({reason})' if reason else ''}")
        elif self.ptt_method == "dtr":
            self.port.dtr = on
            self._trace_note(f"DTR {'HIGH: PTT ON' if on else 'LOW: PTT OFF'}{f' ({reason})' if reason else ''}")
        elif self.ptt_method == "cat":
            self._cmd(CMD_PTT_ON if on else CMD_PTT_OFF)
        if self.tx_on and not on:
            self.tx_reason = reason
        self.tx_on = on and self.ptt_method != "none"

    def check(self):
        """One watchdog step (the thread calls it every 0.1 s; tests call it with a fake clock)."""
        with self.lock:
            if not self.tx_on:
                return
            now = self.clock()
            if now - self.tx_seen > self.hold_s:
                self._ptt_line(False, "no PTT keepalive")
            elif now - self.tx_since > self.max_s:
                self._ptt_line(False, "time limit")

    def _watchdog(self):
        while not self._stop.wait(0.1):
            try:
                self.check()
            except Exception as e:     # a dead port: drop PTT state, the next ptt() reports the error
                self.tx_on = False
                self.tx_reason = f"watchdog: {e}"

    def state(self):
        return {"device": self.device, "baud": self.baud, "ptt_method": self.ptt_method, "cat": self.cat,
                "open": self.port is not None, "tx": self.tx_on, "tx_reason": self.tx_reason,
                "freq_hz": self.freq_hz, "mode": self.mode}


def probe(device, bauds=BAUDS, opener=open_serial):
    """Looks for the radio's CAT on a port without keying it: the read-frequency command at each rate.
    Returns (baud, Hz, mode) or None. RTS and DTR stay low the whole time."""
    for baud in bauds:
        rig = Ft897(device, baud=baud, ptt="none", opener=opener)
        try:
            rig.open()
            hz, mode = rig.read_freq_mode()
            return baud, hz, mode
        except (TimeoutError, ValueError):
            continue
        finally:
            rig.close()
    return None


if __name__ == "__main__":
    # Read-only check: python rig897.py COM5  -> finds the CAT rate and reads the frequency, never keys the radio.
    import sys
    found = probe(sys.argv[1] if len(sys.argv) > 1 else "COM5")
    print(f"CAT found: {found[0]} Bd, {found[1] / 1e6:.5f} MHz {found[2]}" if found else
          "no CAT reply (interface without CAT lines, radio off or port busy)")
