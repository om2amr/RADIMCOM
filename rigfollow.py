"""SETTINGS › FT-897: the Yaesu FT-897 follows the frequency and mode of one VFO over CAT (rig897.py).

One radio for the whole station, its settings in data\\rig.json:
  {"vfo": "A" (the VFO it follows, "" = off), "port": "COM5", "baud": 38400 (0 = find it), "dig": "auto"}.
Every VFO process reads the file (only when it changed, checked every RELOAD_S); only the VFO named there opens the
serial port, so a page can change the setting through any VFO and the old holder lets the port go within a second.

Follow is one way: a change of the VFO's frequency or mode is sent to the radio (at most every STEP_S), turning the
radio's knob does not move the VFO. The radio's own frequency, mode and S-meter are read every POLL_S for the page.

Mode map: USB, LSB, CW, AM, FM as they are; DSD -> FM; WFM and DRM leave the radio's mode alone. USB becomes DIG
(the DATA jack's audio is used for TX only in DIG and PKT; menu 038 DIG MODE = USER-U, 036 / 039 at 0 Hz):
"on" always, "auto" while an FT8 / WSPR / MSK144 / Q65 / RTTY decoder runs on the VFO, "off" never.
While MIC TX is armed (voice, mictx.py) VOICE_MAP wins: USB -> DIG, LSB -> DIG LSB_SHIFT_HZ lower, FM -> PKT; PTT is refused
in other modes and until the radio has the voice mode. While CW TX is armed (cwtx.py) CW_TX_MAP: CW -> DIG
CW_TX_DIAL_HZ lower, USB -> DIG.

PTT ("ptt": "off" by default, or "cat" = CAT 08/88, "rts" / "dtr" = a line of the port): the PTT key and SPACE of the
page, through /api/tx of the VFO holding the radio (app.py). Keyed only inside the TX bands of app.tx_band (the radio's
own frequency is read before keying), split is switched off first (the radio transmits on the frequency it shows; for a
satellite the Doppler correction tracks, or a repeater, it is retuned to the uplink / input with its mode just before
keying and back after: tx_target), the
page's keepalive every 300 ms holds it (rig897 watchdog: 1.5 s without it, or 120 s, ends it). After the watchdog or a
retune out of the bands ended a transmission, it is not keyed again until the page releases PTT. While transmitting the
radio ignores CAT frequency changes (seen 2026-12-04); its PO meter and HIGH SWR are read instead of the S-meter, and the
holder VFO is silent with AGC+ held (on_change -> app.py, Receiver.set_tx_blank). The port is opened with RTS / DTR
low (rig897.open_serial), so opening it never keys the radio.
Cost: the holder wakes 10x/s to compare two numbers, one CAT write per change and one read per second (~3 ms of
CPU each); while PTT is held one more read every 300 ms. The other VFOs only look at the file's time once a second.
Memory ~1 MB (pyserial).
"""
import json
import os
import threading
import time
import urllib.request

from flask import jsonify, request

import catlog
import rig897

RIG_FILE = "rig.json"
DEFAULTS = {"vfo": "", "port": "", "baud": 0, "dig": "auto", "ptt": "off", "ppm": 0.0,
            "rpt_2m": True, "rpt_2m_khz": -600, "rpt_70": True, "rpt_70_khz": -7600,
            "tx_wide": False, "meter": "pwr", "alc_max": 3, "tune_drive": True}   # tune_drive: TUNE looks for DRIVE
# "tx_wide": true, written by hand into this station's rig.json (the page neither shows nor sets it), lets the FT-897 be
# keyed in the whole TX range of a radio with the wide TX jumpers, not only in the TX bands of app.py. OFF by default.
# !!! Whoever switches it on is solely responsible for any transmission outside the bands they are licensed for.
TX_WIDE = ((1_800_000, 56_000_000), (137_000_000, 164_000_000), (420_000_000, 470_000_000))
TX_WIDE_EDGE_HZ = 5000    # the whole emission must fit in, as app.TX_EDGE_HZ
# Repeater shift (FM only): a VFO inside the repeater outputs of the IARU Region 1 band plan transmits on the input,
# output + shift. The radio is retuned to the input just before PTT (it ignores CAT tuning on the air) and back after.
#   2 m: outputs 145.600-145.7875 MHz (RV48-RV63, 12.5 kHz), input -600 kHz
#   70 cm: outputs 438.650-439.425 MHz (RU368-RU399, 12.5 kHz), input -7.6 MHz
RPT_BANDS = (("2m", 145_593_750, 145_793_750), ("70", 438_643_750, 439_431_250))
# Satellite segments of the IARU Region 1 band plan: no PTT there on the VFO's own frequency (it is a downlink); only on
# the uplink of the satellite the Doppler correction tracks.
SAT_SEGMENTS = ((145_800_000, 146_000_000), (435_000_000, 438_000_000))
TUNE_TRIES = 4        # before PTT on another frequency: the radio may refuse CAT tuning right after a TX, so it is read back
TUNE_GAP_S = 0.06
MODE_READ_S = 0.2     # a mode sent is read back after this long
MODE_BAD_N = 2        # reads in a row in another mode: the radio does not take ours (one alone: it was still switching)
PPM_MAX = 50.0        # the radio's frequency calibration, ± ppm
DIG_CHOICES = ("auto", "on", "off")
PTT_CHOICES = ("off", "cat", "rts", "dtr")
METER_CHOICES = ("pwr", "alc")   # what the VFO window shows while transmitting (txmeter.js)
# the holder VFO stays silent this much after PTT OFF. Measured 2026-12-06 (IQ of the RX tap, 5 TX ends on 20 m): the
# radio is back in ~4 ms (3 ms relay gap, no overshoot), but the samples reach the VFO ~72 ms after the CAT command
# (the dongle's and the processing's buffers); 0.15 s = that and a spare for a busier CPU.
TX_TAIL_S = 0.15
STEP_S = 0.1          # holder: how often the VFO is compared with what was sent
RELOAD_S = 1.0        # every VFO: how often the settings file is looked at
ALC_TOP = 15          # "alc_max": SSB, FT8 / LQ8 lower their level with the ALC over it (txauto.AlcGuard); 15 = never
POLL_S = 1.0          # holder: the radio's frequency, mode and S-meter
SWR_POLL_S = 0.2      # holder, while transmitting: the TX status (HIGH SWR ends TX ~SWR_GRACE_S after it; ~3 ms CAT each)
SWR_CONFIRM = 3       # HIGH SWR ends TX only when seen in this many sane reads in a row (garbled bytes in keyed CW)
SWR_CONFIRM_GAP_S = 0.03
SWR_GRACE_S = 3.0     # HIGH SWR ends TX only after it stayed this long: an automatic tuner tunes on the high SWR itself
RETRY_S = 3.0        # after an error the port is opened again this much later
# Receive ranges of the FT-897 (Operating Manual, specifications); the WFM broadcast band 76-108 MHz is receive-only.
RX_RANGES = ((100_000, 56_000_000), (76_000_000, 108_000_000), (118_000_000, 164_000_000), (420_000_000, 470_000_000))
MODE_MAP = {"USB": "USB", "LSB": "LSB", "CW": "CW", "AM": "AM", "FM": "FM", "DSD": "FM", "FREEDV": "USB"}
# MIC TX (mictx.py): the voice goes in through the DATA jack, which the radio uses only in DIG and PKT. USB = DIG
# (USER-U); LSB = DIG too, with the audio's spectrum turned over (a -> LSB_SHIFT_HZ - a) and the radio LSB_SHIFT_HZ
# lower, so the signal on the air is LSB at the VFO's frequency; FM = PKT (menu 073 PKT RATE = 1200).
# 2900: the FT-897 sends the DATA audio 100-2750 Hz flat (±1.5 dB, measured with a sweep 2026-12-11), so the voice
# 150-2800 Hz lands as 2750-100 Hz inside it (3000 put the voice's 250-300 Hz on the radio's upper edge, -4 to -10 dB)
LSB_SHIFT_HZ = 2900
# FREEDV: the modem's signal around 1500 Hz (fdvtx.py), always as USB (V1 "in LSB" is turned over by the modem)
VOICE_MAP = {"USB": ("DIG", 0), "LSB": ("DIG", -LSB_SHIFT_HZ), "FM": ("PKT", 0), "FREEDV": ("DIG", 0)}
# CW TX (cwtx.py, experimental): keyed audio tone through the DATA jack, so DIG too. A CW VFO's carrier is then reached
# with the tone CW_TX_DIAL_HZ (the middle of the flat DATA passband): the radio CW_TX_DIAL_HZ lower.
CW_TX_DIAL_HZ = 1400
CW_TX_MAP = {"CW": ("DIG", -CW_TX_DIAL_HZ), "USB": ("DIG", 0)}


BAND_JUMP_HZ = 1_000_000  # a retune this far is a band change: the mode is sent again (the radio's band memory)


def base_mode(name):
    """The radio's mode without its narrow-filter flag (FMN -> FM, DIGN -> DIG, CWN -> CW)."""
    return name[:-1] if name and name.endswith("N") else name


def repeater_tx(hz, mode, cfg):
    """(TX Hz, band) for a VFO on a repeater output in FM with that band's shift on; None otherwise."""
    if mode != "FM":
        return None
    for b, lo, hi in RPT_BANDS:
        if lo <= hz <= hi and cfg.get(f"rpt_{b}") and cfg.get(f"rpt_{b}_khz"):
            return hz + 1000 * int(cfg[f"rpt_{b}_khz"]), b
    return None


def in_range(hz):
    return any(lo <= hz <= hi for lo, hi in RX_RANGES)


def radio_mode(mode, dig):
    """The radio's mode for a VFO mode (None = leave the radio's mode as it is)."""
    m = MODE_MAP.get(mode)
    return "DIG" if m == "USB" and dig else m


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    return {k: d.get(k, v) for k, v in DEFAULTS.items()}


def clean(body, vfo_names):
    """Checks a settings change from the page; raises ValueError with the reason."""
    c = dict(DEFAULTS)
    c["vfo"] = str(body.get("vfo") or "")
    if c["vfo"] and c["vfo"] not in vfo_names:
        raise ValueError(f"no VFO {c['vfo']}")
    c["port"] = str(body.get("port") or "").strip()
    if c["vfo"] and not c["port"]:
        raise ValueError("choose the serial port of the radio's CAT")
    c["baud"] = int(body.get("baud") or 0)
    if c["baud"] and c["baud"] not in rig897.BAUDS:
        raise ValueError(f"CAT rate is one of {rig897.BAUDS} (or find it)")
    c["dig"] = str(body.get("dig") or "auto")
    if c["dig"] not in DIG_CHOICES:
        raise ValueError(f"USB as DIG is one of {DIG_CHOICES}")
    c["ptt"] = str(body.get("ptt") or "off")
    if c["ptt"] not in PTT_CHOICES:
        raise ValueError(f"PTT is one of {PTT_CHOICES}")
    c["meter"] = str(body.get("meter") or "pwr")
    if c["meter"] not in METER_CHOICES:
        raise ValueError(f"the TX meter is one of {METER_CHOICES}")
    c["alc_max"] = int(body.get("alc_max", DEFAULTS["alc_max"]))
    if not 0 <= c["alc_max"] <= ALC_TOP:
        raise ValueError(f"Max ALC is 0 to {ALC_TOP}")
    c["tune_drive"] = bool(body.get("tune_drive", DEFAULTS["tune_drive"]))
    for b, _lo, _hi in RPT_BANDS:
        c[f"rpt_{b}"] = bool(body.get(f"rpt_{b}", DEFAULTS[f"rpt_{b}"]))
        k = int(round(float(body.get(f"rpt_{b}_khz", DEFAULTS[f"rpt_{b}_khz"]))))
        if not -10_000 <= k <= 10_000:
            raise ValueError("a repeater shift is -10000 to +10000 kHz")
        c[f"rpt_{b}_khz"] = k
    c["ppm"] = round(float(body.get("ppm") or 0), 2)
    if abs(c["ppm"]) > PPM_MAX:
        raise ValueError(f"the frequency calibration is ±{PPM_MAX:.0f} ppm")
    return c


def save(path, c):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=1)
    os.replace(tmp, path)


class RigFollow:
    """The follower of one VFO process. get_vfo() -> (tune_hz, mode, digital decoder running).
    allowed(hz) -> TX band name or None (app.tx_band); on_change(tx) is called when transmitting starts or ends or the
    radio's frequency moves into or out of the TX bands (for the page's PTT key)."""

    def __init__(self, path, name, get_vfo, opener=rig897.open_serial, clock=time.monotonic, allowed=None,
                 on_change=None, get_uplink=None, foreign=False, sat_block=None):
        self.foreign = foreign            # the VFO listens to a receiver elsewhere (community_vfo.py): never holds the radio
        self.path, self.name, self.get_vfo = path, name, get_vfo
        self.get_uplink = get_uplink      # () -> (uplink Hz with Doppler, inverting) of the satellite tuned, or None
        self.sat_block = sat_block        # () -> why the satellite tracked must not be transmitted to ("" = it may)
        self.opener, self.clock = opener, clock
        self.band_of, self.on_change = allowed, on_change
        self.cat = catlog.CatLog()        # SETTINGS › DEBUG › CAT: every exchange with the radio (decoded on request)
        self.tx_req = False               # the page holds PTT (from the first press to the release)
        self.voice = False                # MIC TX armed (mictx.py): USB / LSB / FM go to the radio as VOICE_MAP
        self.cw_tx = False                # CW TX armed (cwtx.py): CW / USB go to the radio as CW_TX_MAP
        self.tx_mode = None               # the VFO mode on the air of this transmission (air_mode)
        self.rpt_tx = None                # the repeater input of the transmission now (None = simplex)
        self.back_hz = None               # after a repeater TX: the output the radio must be back on (checked by reads)
        self.notified = (False, None)     # (transmitting, TX band) last reported by on_change
        self.cfg = dict(DEFAULTS)
        self.mtime = None
        self.rig = None
        self.status, self.error = "off", ""
        self.baud = 0                     # the rate in use (found or set)
        self.sent = (None, None)          # (Hz, radio mode) last sent
        self.mode_bad = 0                 # reads in a row with the radio in another mode than the one sent (it refused it)
        self.skipped = ""                 # why the last VFO change was not sent
        self.radio = {}                   # last read: hz, mode, s_meter, squelch_open
        self.next_poll = self.retry_at = self.next_reload = 0.0
        self.next_swr = 0.0
        self.swr_fault = None             # {"t", "msg"}: HIGH SWR ended a transmission; no TX until the page's OK
        self.swr_since = None             # clock() of the first confirmed HIGH SWR of the flag now set (SWR_GRACE_S)
        self.on_release = None            # () -> True: PTT stays on until the end of the over is out (mictx.finish)
        self.why_no_freedv = None         # () -> why a FREEDV over cannot be sent ("" = it can), fdvtx.py
        self.want_alc = False             # TUNE looks for the level (txauto.py): the ALC is read whatever the meter shows
        self.alc_users = []               # senders that watch the ALC (mictx, ft8qso): f(None) -> on the air now? f(alc)
        self.alc_n = 0                    # ALC readings so far: a new one is a new number
        self.tune_hold = False            # a TUNE carrier runs (an antenna tuner needs the high SWR for a while)
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self.thread = None

    def shows_alc(self):
        """The VFO window shows the ALC: TX meter = ALC, but PWR in FM (PKT), where the ALC only holds the carrier's power."""
        return self.cfg["meter"] == "alc" and base_mode(self.radio.get("mode") or "") not in ("FM", "PKT")

    def allowed(self, hz):
        """TX band name at hz or None (= no PTT): the bands of app.tx_band, with tx_wide also the radio's TX_WIDE."""
        band = self.band_of(hz) if self.band_of else None
        if not band and self.cfg["tx_wide"] is True and any(
                lo + TX_WIDE_EDGE_HZ <= hz <= hi - TX_WIDE_EDGE_HZ for lo, hi in TX_WIDE):
            band = "wide TX"
        return band

    # ---------- settings ----------
    def reload(self, force=False):
        try:
            mt = os.path.getmtime(self.path)
        except OSError:
            mt = None
        if force or mt != self.mtime:
            self.mtime = mt
            new = load(self.path)
            if new != self.cfg:
                light = {"meter": "", "alc_max": 0, "tune_drive": True}
                only_meter = {**new, **light} == {**self.cfg, **light}
                self.cfg = new
                if not only_meter:            # only shown / read by the senders: the port (and a transmission) stays
                    self.close("settings changed")

    def holds(self):
        return bool(self.cfg["vfo"]) and self.cfg["vfo"] == self.name and bool(self.cfg["port"]) and not self.foreign

    # ---------- port ----------
    def open(self):
        port, baud = self.cfg["port"], int(self.cfg["baud"] or 0)
        self.status, self.error = "connecting", ""
        if not baud:
            self.cat.note(f"{port}: looking for the CAT rate (4800, 9600, 38400 Bd)")
            found = rig897.probe(port, opener=self.opener)
            if not found:
                raise TimeoutError("no CAT reply at 4800, 9600 or 38400 Bd (radio off, menu 059 / 019, cable)")
            baud = found[0]
        ptt = self.cfg["ptt"] if self.cfg["ptt"] in PTT_CHOICES[1:] else "none"
        rig = rig897.Ft897(port, baud=baud, ptt=ptt, allowed=self.allowed, opener=self.opener, clock=self.clock,
                           tracer=self.cat.add)
        rig.open()
        self.cat.note(f"{port} opened at {baud} Bd (8N2, RTS / DTR low), PTT {ptt.upper()}, follows VFO {self.name}", True)
        try:
            rig.read_freq_mode()
        except Exception:
            rig.close()
            raise
        self.rig, self.baud = rig, baud
        self.sent = (None, None)          # send the VFO once on every (re)connection
        self.status = "connected"

    def close(self, why=""):
        with self.lock:
            if self.rig is not None:
                try:
                    self.rig.close()
                except Exception:
                    pass
                self.rig = None
                self.cat.note(f"port closed{f' ({why})' if why else ''}")
            self.status = "off" if not self.holds() else "connecting"
            self.radio = {}
            if why:
                self.retry_at = 0.0
        self.changed()

    # ---------- the loop ----------
    def step(self):
        """One pass (the thread calls it every STEP_S; tests call it directly)."""
        now = self.clock()
        if now >= self.next_reload:
            self.next_reload = now + RELOAD_S
            self.reload()
        if not self.holds():
            if self.rig is not None:
                self.close()
            self.status = "off" if not self.cfg["vfo"] else "elsewhere"
            return
        with self.lock:
            try:
                if self.rig is None:
                    if now < self.retry_at or self._stop.is_set():     # stopped: the port is not opened again
                        return
                    self.open()
                self.follow()
                if self.rig.tx_on and now >= self.next_swr:
                    self.next_swr = now + SWR_POLL_S
                    self._swr_check()
                    users = [f for f in self.alc_users if f(None)]
                    alc = self.rig.tx_alc() if self.want_alc or users or self.shows_alc() else None
                    self.radio["alc"] = alc
                    self.alc_n += alc is not None
                    if alc is not None:
                        for f in users:
                            f(alc)
                elif not self.rig.tx_on:
                    self.radio.pop("alc", None)
                    self.swr_since = None     # every transmission (page PTT, FT8, CW, DVK) gets its own SWR_GRACE_S
                if now >= self.next_poll:
                    self.next_poll = now + POLL_S
                    hz, mode = self.rig.read_freq_mode()
                    wrong = not self.rig.tx_on and self.sent[1] and base_mode(mode) != self.sent[1]
                    self.mode_bad = self.mode_bad + 1 if wrong else 0
                    if wrong:
                        # the radio changed its mode itself (band memory, its knob): ours goes again in the next pass
                        self.cat.note(f"radio in {mode}, not {self.sent[1]}: mode sent again", False)
                        self.sent = (self.sent[0], None)
                    if self.back_hz and not self.rig.tx_on:
                        # Right after PTT OFF the radio may still refuse CAT tuning (F0, seen 2026-12-05): until it
                        # reads back on the repeater output, the output goes again.
                        if self.sent[0] is not None and abs(hz - self.sent[0]) > 10:
                            self.cat.note(f"radio still on {hz / 1e6:.4f} MHz after TX: back to the output again", False)
                            self.sent = (hz, self.sent[1])
                        else:
                            self.back_hz = None
                    if self.rig.tx_on:            # the E7 S-meter means nothing while transmitting: PO and SWR
                        tx = self.rig.tx_status()
                        self.radio = {"hz": hz, "mode": mode, "tx": True, "po": tx["po"], "high_swr": tx["high_swr"],
                                      "alc": self.radio.get("alc")}
                    else:
                        rx = self.rig.rx_status()
                        self.radio = {"hz": hz, "mode": mode, "s_meter": rx["s_meter"], "squelch_open": rx["squelch_open"]}
            except Exception as e:        # serial errors, no reply, a garbled reply: let the port go, try again
                self.error = str(e) or type(e).__name__
                self.status = "error"
                self.cat.note(f"ERROR: {self.error} — port let go, next try in {RETRY_S:.0f} s", False)
                if self.rig is not None:
                    try:
                        self.rig.close()
                    except Exception:
                        pass
                    self.rig = None
                self.retry_at = now + RETRY_S
        self.changed()

    def _swr_check(self):
        """While transmitting, every SWR_POLL_S: the radio's HIGH SWR flag, set for SWR_GRACE_S in a row (an automatic
        tuner tunes on it meanwhile), ends the transmission (not during TUNE) and blocks TX until the page's OK
        (swr_ok)."""
        tx = self.rig.tx_status()
        if not tx or not tx["ptt"]:       # the radio not (yet) on the air / no reply: the flag means nothing
            return
        self.radio.update(tx=True, po=tx["po"], high_swr=tx["high_swr"])
        if not tx["high_swr"] or self.tune_hold:
            if self.swr_since is not None and not self.tune_hold:
                self.cat.note(f"HIGH SWR gone after {self.clock() - self.swr_since:.1f} s (the tuner): TX goes on", True)
            self.swr_since = None
            return
        # Keyed CW (cwtx.py) gets single garbled F7 bytes (seen 2026-12-11 on 20 m, SWR fine): HIGH SWR, "split on"
        # with split off and "not keyed" while keyed, each in one read only. So the flag counts only in a byte that is
        # sane (keyed, split off) and again in SWR_CONFIRM - 1 quick re-reads; a real high SWR stays and is confirmed.
        for i in range(SWR_CONFIRM):
            if i:
                time.sleep(SWR_CONFIRM_GAP_S)
                tx = self.rig.tx_status()
            if not tx or not tx["ptt"] or not tx["high_swr"] or tx["split"]:
                self.cat.note(f"HIGH SWR flag not confirmed (read {i + 1} of {SWR_CONFIRM}): ignored", None)
                return
        now = self.clock()
        if self.swr_since is None:
            self.swr_since = now
            self.cat.note(f"HIGH SWR: PTT off unless it is gone within {SWR_GRACE_S:.0f} s (the tuner)", False)
        if now - self.swr_since < SWR_GRACE_S:
            return
        self.swr_since = None
        self.rig.stop_tx("HIGH SWR")
        hz = self.radio.get("hz")
        msg = f"HIGH SWR{f' on {hz / 1e6:.3f} MHz' if hz else ''} at {time.strftime('%H:%M:%S', time.gmtime())} UTC: " \
              "PTT off, check the antenna / tuner"
        self.swr_fault = {"t": time.time(), "msg": msg}
        self.cat.note(msg, False)
        print(f"FT-897: {msg}")

    def swr_ok(self):
        """The page accepted the HIGH SWR message: TX allowed again."""
        if self.swr_fault:
            self.cat.note("HIGH SWR message accepted: TX allowed again")
        self.swr_fault = None
        self.changed()

    def radio_target(self, hz, mode, digital):
        """(Hz to tell the radio, radio mode) for a frequency on the air in a VFO mode."""
        dig = self.cfg["dig"] == "on" or (self.cfg["dig"] == "auto" and digital)
        want_mode, shift = radio_mode(mode, dig), 0
        if self.voice and mode in VOICE_MAP:
            want_mode, shift = VOICE_MAP[mode]
        elif self.cw_tx and mode in CW_TX_MAP:
            want_mode, shift = CW_TX_MAP[mode]
        return self.radio_freq(hz + shift), want_mode

    def tx_target(self):
        """Where PTT transmits when not on the VFO's own frequency: (Hz on the air, VFO mode, what) for the uplink of
        the satellite the Doppler correction tracks (USB / LSB swapped on an inverting transponder) or a repeater's
        input; None = on the VFO's frequency."""
        hz, mode, _dig = self.get_vfo()
        try:
            up = self.get_uplink() if self.get_uplink else None
        except Exception:
            up = None
        if up:
            return up[0], ({"USB": "LSB", "LSB": "USB", "FREEDV": "LSB"}.get(mode, mode) if up[1] else mode), "satellite uplink"
        rpt = repeater_tx(hz, mode, self.cfg)
        return (rpt[0], mode, "repeater input") if rpt else None

    def air_mode(self):
        """The VFO mode the radio transmits in: while PTT is held the one it was keyed with (LSB for a VFO in USB on an
        inverting transponder: the voice is turned over for it, mictx.py), else the VFO's."""
        return self.tx_mode if self.tx_req and self.tx_mode else self.get_vfo()[1]

    def follow(self):
        hz, mode, digital = self.get_vfo()
        want_hz, want_mode = self.radio_target(hz, mode, digital)
        sent_hz, sent_mode = self.sent
        if self.rig.tx_on:
            # The radio ignores CAT tuning while it transmits (seen 2026-12-04) and a mode change on the air is not
            # wanted: both wait for the end of the transmission, then go out as usual.
            return
        if want_hz != sent_hz:
            if in_range(want_hz):
                self.rig.set_freq(want_hz)
                self.skipped = ""
                if sent_hz is None or abs(want_hz - sent_hz) > BAND_JUMP_HZ:
                    sent_mode = None      # a new band: the radio takes the mode it last had there, send ours again
            else:
                self.skipped = f"{want_hz / 1e6:.4f} MHz is outside the FT-897's receive ranges"
            sent_hz = want_hz
        if want_mode and want_mode != sent_mode:
            self.rig.set_mode(want_mode)
            sent_mode = want_mode
            if not self.mode_bad:         # PTT waits until it is read back (why_no_mode): soon, not in up to POLL_S
                self.next_poll = min(self.next_poll, self.clock() + MODE_READ_S)
        self.sent = (sent_hz, sent_mode)

    def radio_freq(self, hz):
        """What the radio is told for a frequency on the air: "ppm" is its own error (+ = it is higher than it shows),
        so it is told f / (1 + ppm) and really is on f (to its 10 Hz steps)."""
        return int(round(hz / (1 + float(self.cfg.get("ppm") or 0) * 1e-6) / 10.0)) * 10

    # ---------- PTT (the page's PTT key / SPACE through /api/tx) ----------
    def transmitting(self):
        rig = self.rig
        return bool(rig is not None and rig.tx_on)

    def radio_hz(self):
        """The radio's frequency: the last read, else the last sent."""
        return self.radio.get("hz") or self.sent[0]

    def tx_band(self):
        hz = self.radio_hz()
        return self.allowed(hz) if hz else None

    def ptt_here(self):
        """This VFO holds the radio and PTT is switched on in the settings (the page shows the PTT key for it)."""
        return self.holds() and self.cfg["ptt"] in PTT_CHOICES[1:]

    def why_no_tx(self):
        """Why PTT would be refused now ("" = it can be keyed)."""
        if self.cfg["ptt"] not in PTT_CHOICES[1:]:
            return "PTT of the FT-897 is OFF (SETTINGS › FT-897)"
        if not self.holds():
            return f"the FT-897 follows VFO {self.cfg['vfo']}" if self.cfg["vfo"] else "the FT-897 is OFF (SETTINGS › FT-897)"
        if self.rig is None or self.status != "connected":
            return f"the FT-897 is not connected ({self.error or self.status})"
        if self.swr_fault:
            return "HIGH SWR: TX blocked until OK under the clock"
        if self.voice:
            mode = self.get_vfo()[1]
            if mode not in VOICE_MAP:
                return f"MIC TX: USB, LSB or FM only (the VFO is {mode})"
            if self.sent[1] != VOICE_MAP[mode][0]:
                return f"MIC TX: the radio is being switched to {VOICE_MAP[mode][0]}"
            if mode == "FREEDV" and self.why_no_freedv and self.why_no_freedv():
                return self.why_no_freedv()
        elif self.get_vfo()[1] == "FREEDV":      # the radio in USB would send its own microphone as SSB
            return "FREEDV: switch MIC on (the voice goes out through the FreeDV encoder)"
        elif self.cw_tx:
            mode = self.get_vfo()[1]
            if mode not in CW_TX_MAP:
                return f"CW TX: CW or USB only (the VFO is {mode})"
            if self.sent[1] != CW_TX_MAP[mode][0]:
                return f"CW TX: the radio is being switched to {CW_TX_MAP[mode][0]}"
        tt = None if self.transmitting() else self.tx_target()
        why = "" if self.transmitting() else self.why_no_mode() or self.why_no_sat(tt)
        if why:
            return why
        if tt:                            # it transmits on the uplink / repeater input, not where it listens
            if not self.allowed(tt[0]):
                return f"the {tt[2]} {tt[0] / 1e6:.4f} MHz is outside the allowed TX bands"
            return ""
        hz = self.radio_hz()
        if not self.tx_band():
            return f"{hz / 1e6:.4f} MHz is outside the allowed TX bands" if hz else "the radio's frequency is not known yet"
        return ""

    def why_no_mode(self):
        """Why PTT is refused because the radio is not read back in the mode sent ("" = it is). Seen 2027-01-01 on 80 m: it
        stayed in FM, answered SET MODE DIG with F0 (its menu was open, at the power setting) and TUNE went out as an FM carrier."""
        # sent[1] is None between a read of the wrong mode and the next pass, which sends ours again
        want, mode = self.sent[1] or self.radio_target(*self.get_vfo())[1], self.radio.get("mode")
        if not want or mode and base_mode(mode) == want:
            return ""
        if mode and self.mode_bad >= MODE_BAD_N:
            return f"the radio is in {mode}, not {want}, and does not take the mode over CAT: is a menu open on the radio? Close it"
        return f"the radio is being switched to {want}"

    def why_no_sat(self, tt):
        """Why PTT is refused because of a satellite ("" = it is not); tt = tx_target()."""
        try:
            why = self.sat_block() if self.sat_block else ""
        except Exception as e:            # not known: better no TX than one on a downlink
            why = f"the satellite's state is not known ({e})"
        if why:
            return why
        hz, mode, digital = self.get_vfo()
        if not tt:
            if any(lo <= hz <= hi for lo, hi in SAT_SEGMENTS):
                return (f"{hz / 1e6:.4f} MHz is in a satellite segment: choose the satellite's transmitter in "
                        "SATELLITES › TRACK, PTT then goes to its uplink")
            return ""
        if mode == "FREEDV" and tt[1] != mode:
            return "inverting transponder: FREEDV cannot be sent through it"
        # the audio of FT8 / CW TX goes through the DATA jack, which the radio uses only in DIG and PKT
        if self.radio_target(hz, mode, digital)[1] == "DIG" and self.radio_target(tt[0], tt[1], digital)[1] not in ("DIG", "PKT"):
            return f"inverting transponder: digital audio cannot go out in {tt[1]}" + (" (CW TX: put the VFO in CW)" if self.cw_tx else "")
        return ""

    def tune_checked(self, hz, mode):
        """Before PTT: the radio to hz (as it is told, radio_target) and mode (None = as it is), read back until it is
        really there. ValueError when it is not: it would transmit where it listens."""
        rig, got = self.rig, "no answer"
        for i in range(TUNE_TRIES):
            if i:
                time.sleep(TUNE_GAP_S)
            rig.set_freq(hz)
            if mode:
                rig.set_mode(mode)
            rig.freq_hz = None            # a garbled read must not give back the frequency only asked for
            try:
                r_hz, r_mode = rig.read_freq_mode()
            except ValueError as e:
                got = str(e)
                continue
            if abs(r_hz - hz) <= 10 and (not mode or base_mode(r_mode) == mode):
                return
            got = f"it is on {r_hz / 1e6:.5f} MHz {r_mode}"
        raise ValueError(f"the radio did not go to {hz / 1e6:.5f} MHz {mode or ''}: {got}")

    def ptt(self, on, now=False):
        """PTT from the page: on=True keys (the first time) or keeps it keyed (every ~300 ms), on=False releases.
        Returns the TX band; ValueError with the reason when refused.
        FREEDV: a release waits for the end of the over (on_release keeps the radio keyed and then calls this with now)."""
        if not on and not now and self.on_release:
            try:
                if self.on_release():
                    return None
            except Exception as e:          # whatever happens there, PTT goes off
                print(f"FT-897: end of the over: {e}")
        try:
            with self.lock:
                rig = self.rig
                if not on:
                    if self.tx_req or (rig is not None and rig.tx_on):
                        self.cat.note("page PTT released")
                    self.tx_req = False
                    if rig is not None:
                        rig.ptt(False)
                    if self.back_hz:              # the check of the return to the output: soon, not in up to POLL_S
                        self.next_poll = min(self.next_poll, self.clock() + 0.3)
                    return None
                why = self.why_no_tx()
                if why and not (self.tx_req and rig is not None and rig.tx_on):
                    self.cat.note(f"page PTT refused: {why}", False)
                    raise ValueError(why)
                if self.tx_req and not rig.tx_on:
                    # ended by the watchdog, the time limit or a retune out of the bands: not again until released
                    self.cat.note(f"page PTT not keyed again: TX ended ({rig.tx_reason or 'stopped'})", False)
                    raise ValueError(f"TX ended ({rig.tx_reason or 'stopped'}): release PTT")
                first = not rig.tx_on
                if first:
                    self.cat.note("page PTT pressed: split off, read the frequency, key")
                    rig.split(False)      # the radio transmits on the frequency it shows (satellites too: retuned below)
                    tt = self.tx_target()
                    self.rpt_tx = tt[0] if tt else None
                    self.tx_mode = tt[1] if tt else self.get_vfo()[1]
                    if tt:                # to the uplink / repeater input now: on the air the radio takes no CAT tuning
                        to, tx_mode = self.radio_target(tt[0], tt[1], self.get_vfo()[2])
                        self.cat.note(f"{tt[2]}: TX on {tt[0] / 1e6:.6f} MHz {tt[1]}")
                        self.back_hz = to                # step() checks that it got back to the downlink / output
                        sent_mode = self.sent[1]
                        self.sent = (None, None)         # until it is read back: follow() sends the VFO again
                        try:
                            self.tune_checked(to, tx_mode)
                        except ValueError as e:
                            self.cat.note(f"PTT refused: {e}", False)
                            raise
                        self.sent = (to, tx_mode or sent_mode)   # follow() tunes back to the downlink / output after TX
                try:
                    band = rig.ptt(True)  # reads the radio's frequency, refuses it outside the bands, keys / keepalive
                except ValueError as e:
                    self.cat.note(f"PTT refused by the band check: {e}", False)
                    raise
                if first:
                    self.cat.note(f"TRANSMITTING ({band})", True)
                self.tx_req = True
                return band
        finally:
            self.changed()

    def changed(self):
        """Tells app.py when transmitting starts / ends or the TX band changes (also after the watchdog ended TX)."""
        now = (self.transmitting(), self.tx_band() if self.holds() and self.rig is not None else None)
        if self.notified[0] and not now[0]:
            rig = self.rig
            self.cat.note(f"TX OFF ({rig.tx_reason if rig is not None and rig.tx_reason else 'port closed'})")
        if now != self.notified:
            self.notified = now
            if self.on_change:
                try:
                    self.on_change(now[0])
                except Exception as e:      # the page's update must never stop the radio's loop
                    print(f"FT-897: status update failed: {e}")

    def run(self):
        while not self._stop.wait(STEP_S if self.holds() else RELOAD_S):
            self.step()

    def start(self):
        self.reload(force=True)
        self.thread = threading.Thread(target=self.run, name="ft897-follow", daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self._stop.set()
        self.close()

    def info(self):
        rig = self.rig
        return {"cfg": dict(self.cfg), "here": self.holds(), "status": self.status, "error": self.error,
                "baud": self.baud, "sent_hz": self.sent[0], "sent_mode": self.sent[1], "skipped": self.skipped,
                "radio": dict(self.radio), "vfo_name": self.name, "tx": self.transmitting(),
                "tx_reason": rig.tx_reason if rig is not None else "", "tx_why": self.why_no_tx(),
                "swr_fault": self.swr_fault}


def register(app, follow, vfos, same_host):
    """/api/rig: GET the state (asked from the VFO that holds the radio), POST the settings for the whole station.
    vfos: [{"name", "port"}] of vfos.json (empty for the standalone receiver)."""
    names = [v["name"] for v in vfos] or [follow.name]
    ports = {v["name"]: v.get("port") for v in vfos}
    member = {v["name"] for v in vfos if str(v.get("serial", "")).startswith("cmty:")}
    foreign = member | {v["name"] for v in vfos if v.get("chain") in member}

    def holder_info():
        h = follow.cfg["vfo"]
        if not h or h == follow.name or not ports.get(h):
            return follow.info()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{ports[h]}/api/rig?local=1", timeout=2) as r:
                return json.loads(r.read().decode())
        except (OSError, ValueError) as e:
            d = follow.info()
            d["status"], d["error"] = "error", f"VFO {h} does not answer: {e}"
            return d

    @app.route("/api/rig", methods=["GET"])
    def api_rig():
        follow.reload()
        d = follow.info() if request.args.get("local") else holder_info()
        d["cfg"] = dict(follow.cfg)
        d["vfos"] = names
        if request.args.get("ports"):
            try:
                from serial.tools import list_ports as lp
                d["ports"] = [{"device": p.device, "description": p.description or ""}
                              for p in sorted(lp.comports(), key=lambda p: p.device)]
            except ImportError:
                d["ports"] = []
        return jsonify(d)

    @app.route("/api/rig/swr_ok", methods=["POST"])
    def api_rig_swr_ok():
        """OK of the HIGH SWR message under the clock: TX allowed again."""
        if not same_host(request):
            return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
        follow.swr_ok()
        return jsonify({"ok": True})

    @app.route("/api/rig/cat", methods=["GET", "POST"])
    def api_rig_cat():
        """SETTINGS › DEBUG › CAT: GET ?since=N -> the decoded exchanges with the radio after N; POST {} clears the list.
        Asked through any VFO: the VFO holding the radio answers."""
        try:
            since = int(request.args.get("since", 0) or 0)
        except ValueError:
            since = 0
        if request.method == "POST" and not same_host(request):
            return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
        h = follow.cfg["vfo"]
        if not request.args.get("local") and h and h != follow.name and ports.get(h):
            req = urllib.request.Request(f"http://127.0.0.1:{ports[h]}/api/rig/cat?local=1&since={since}",
                                         data=b"{}" if request.method == "POST" else None,
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=2) as r:
                    return jsonify(json.loads(r.read().decode()))
            except (OSError, ValueError) as e:
                return jsonify({"entries": [], "seq": since, "vfo": h, "here": False, "error": f"VFO {h} does not answer: {e}"})
        if request.method == "POST":
            follow.cat.clear()
        entries, seq = follow.cat.since(since)
        return jsonify({"entries": entries, "seq": seq, "vfo": follow.name, "here": follow.holds(), "status": follow.status})

    @app.route("/api/rig", methods=["POST"])
    def api_rig_set():
        if not same_host(request):
            return jsonify({"error": "radio settings are accepted only from this RADIMCOM page"}), 403
        try:
            body = request.get_json(force=True) or {}
            c = clean(body, names)
            c["tx_wide"] = load(follow.path)["tx_wide"]    # only by hand in the file; SAVE keeps it
            if c["vfo"] in foreign:
                raise ValueError(f"VFO {c['vfo']} listens to a VFO of the community: the FT-897 cannot follow it")
            if c["ptt"] != "off" and load(follow.path)["ptt"] == "off" and not body.get("tx_ack"):
                raise ValueError("switching PTT on needs the transmitting notice accepted")
            save(follow.path, c)
        except (ValueError, TypeError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        follow.reload(force=True)
        d = follow.info()
        d["vfos"] = names
        return jsonify(d)
