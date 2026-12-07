"""DECODERS › FT8 › TX: FT8 contacts through the FT-897 (rigfollow.py) and a sound card into its DATA jack.

The VFO process that holds the radio (data\\rig.json, PTT on) runs this; its FT8 decoder feeds on_decode(). Like
WSJT-X: CQ in the chosen slot (even / odd), a double click on a decode answers that station, the auto-sequence of
ft8tx.Qso moves on with every decode addressed to us (Tx1 grid -> Tx2 report -> Tx3 R+report -> Tx4 RR73 -> Tx5 73),
the QSO is logged to data\\logs\\ft8_qso.adi when RR73 goes out or RRR / RR73 comes in. A message of our own can be
sent once (SEND), TUNE sends a steady tone (at most TUNE_MAX_S) for the tuner and the DATA level.

Safety: nothing goes out unless the user switched TX on (ENABLE TX, CQ, an answer, SEND or TUNE); a QSO gives up after
`retries` unanswered sends, a CQ / any TX ends WATCHDOG_S after the last action of the user (WSJT-X "Tx watchdog"); HALT
stops at once. AUTO ANSWER (on by default): a station calling us while no QSO runs (after one, or TX off) is answered
like a double click, only within WATCHDOG_S of the user's last action and not after HALT. HUNT (ft8hunt.py) calls
the new stations calling CQ one after the other (hunt_answer), always split, its QSOs logged with the comment "A"; a
double click on a CQ DX not meant for us is refused once (ft8hunt.dx_refusal). PTT goes through rigfollow.RigFollow.ptt (TX band check, split off, rig897 keepalive watchdog), the
holder VFO is silent while transmitting.

Settings for the whole station (data\\ft8tx.json): {"device": sound card name, "gain_db": level, "audio_hz": TX
offset, "retries": 3, "sync": true, "skip_grid": false (Tx1 = "DX MYCALL -07" instead of the grid), "auto_answer": true}. The callsign is the one of SETTINGS › GENERAL › SPOTS, the grid the first 4
characters of the station locator.

TX and RX audio frequency: RX is where we listen (the station we answer: its decodes are marked on the page), TX where
we transmit. SYNC (default, like WSJT-X without "Hold Tx Freq"): one moves the other, answering a station moves both to
its frequency. SPLIT: both are set apart, answering moves only RX.

Cost: nothing runs while TX is off. While on, one thread wakes 5x/s to look at the clock; per message the waveform
(12.64 s at 48 kHz, 2.4 MB) is computed once in ~20 ms, playing it is well under 1 % of a core.
"""
import json
import os
import re
import threading
import time

import numpy as np
from flask import jsonify, request

import ft8tx
import location
import spotting

SETTINGS_FILE = "ft8tx.json"
ADIF_FILE = os.path.join("logs", "ft8_qso.adi")
DEFAULTS = {"device": "", "gain_db": -10.0, "audio_hz": 1500, "retries": 3, "sync": True, "skip_grid": False, "auto_answer": True}
LEAD_S = 0.6          # the message of the next slot is chosen this long before the slot (decodes of the slot before)
# CQ / an answer / SEND in our slot already running: still sent at once up to this far into it. Measured 2026-12-07
# with WSJT-X's decoder (jt9 -8 -d 3, the start cut as below, 6 tries each): -10 and -16 dB decoded 6/6 up to 5.5 s,
# at 6 s -16 dB 1/6, at 7 s nothing; -19 dB only up to ~3 s whatever the limit. Sending the whole message late fails
# from 3 s on (its DT / end out of the decoder's reach).
LATE_START_S = 5.5
LATE_DT_S = 1.1       # ... the first 1.1 s of lateness sent whole (DT +1.3 s with the 0.2 s TX delay, well inside every
                      # decoder's search and ending before 14.5 s), only lateness beyond it cut from the message start
DX_BUSY_S = 20.0      # our partner's message to another station counts this long (its last slot)
WATCHDOG_S = 360.0    # no action of the user for this long: TX off (WSJT-X Tx watchdog, 6 min)
TUNE_MAX_S = 30.0
HISTORY = 40          # lines of the QSO window (sent and received messages to / from us)
LOGGED_KEEP = 20


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {k: type(v)(d.get(k, v)) for k, v in DEFAULTS.items()}


def clean(body, old):
    c = dict(old)
    if "device" in body:
        c["device"] = str(body["device"] or "").strip()
        import txaudio
        if c["device"] and not txaudio.is_card(c["device"]):
            raise ValueError(f"'{c['device']}' is not the radio's sound card (the Windows default or Remote Desktop "
                             "audio): choose the card wired to the DATA input")
    if "gain_db" in body:
        g = float(body["gain_db"])
        if not -40.0 <= g <= 0.0:
            raise ValueError("level -40..0 dB")
        c["gain_db"] = round(g, 1)
    if "audio_hz" in body:
        c["audio_hz"] = audio_hz(body["audio_hz"])
    if "sync" in body:
        c["sync"] = bool(body["sync"])
    if "skip_grid" in body:
        c["skip_grid"] = bool(body["skip_grid"])
    if "auto_answer" in body:
        c["auto_answer"] = bool(body["auto_answer"])
    if "retries" in body:
        r = int(body["retries"])
        if not 1 <= r <= 20:
            raise ValueError("retries 1..20")
        c["retries"] = r
    return c


def audio_hz(x):
    """An audio frequency of the lowest tone, checked: the whole signal (+50 Hz) stays in the passband."""
    f = int(round(float(x)))
    if not ft8tx.F_MIN <= f <= ft8tx.F_MAX - 50:
        raise ValueError(f"audio frequency {ft8tx.F_MIN:.0f}-{ft8tx.F_MAX - 50:.0f} Hz")
    return f


def adif_records(path):
    """The records of an ADIF file written by us (one record per line) as {field: value}, oldest first."""
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return out
    for line in lines:
        if "<eor>" not in line.lower():
            continue
        f, rest = {}, line
        while "<" in rest:
            tag, _, rest = rest.partition("<")[2].partition(">")
            name, _, n = tag.partition(":")
            if not n.isdigit():
                continue
            f[name.lower()] = rest[:int(n)]
            rest = rest[int(n):]
        out.append(f)
    return out


def my_station():
    """(callsign, 4-character grid); the callsign of SETTINGS › GENERAL › SPOTS, the grid of the station locator."""
    call = (spotting.load().get("callsign") or "").strip().upper()
    grid = (location.load().get("locator") or "")[:4].upper()
    return call, grid


def slot_parity_of(time_text):
    """"12:34:45" (the decode's slot start) -> 1 (odd: :15 / :45), 0 (even)."""
    try:
        return (int(str(time_text)[-2:]) // 15) % 2
    except ValueError:
        return None


def _slot_ts(time_text, now):
    """"12:34:45" (a decode's slot start, UTC) -> its unix time: the latest such time not after now (+1 min of slack);
    None when it is not a time."""
    try:
        h, m, s = (int(x) for x in str(time_text).split(":"))
    except ValueError:
        return None
    ts = now - now % 86400 + h * 3600 + m * 60 + s
    return ts - 86400 if ts > now + 60 else ts


class RigPtt:
    """ft8tx.Sender's rig: PTT through the FT-897 follower (its band check and watchdog). keepalive raises when the
    radio stopped transmitting (watchdog, the page's PTT released, out of band), so the audio stops too."""

    def __init__(self, follow):
        self.follow = follow

    def ptt(self, on, tx_hz=None):
        self.follow.ptt(on)

    def keepalive(self):
        rig = self.follow.rig
        if rig is None or not rig.tx_on:
            raise RuntimeError(f"TX ended ({rig.tx_reason if rig is not None and rig.tx_reason else 'radio'})")
        rig.keepalive()


class Ft8Station:
    def __init__(self, path, adif_path, follow, decoder, notify, player_factory=None, clock=time.time):
        self.path, self.adif_path = path, adif_path
        self.follow, self.decoder, self.notify, self.clock = follow, decoder, notify, clock
        self.player_factory = player_factory or self._player
        self.cfg = load(path)
        self.mtime = None
        self.lock = threading.RLock()
        self.sender = None             # ft8tx.Sender, made with the first transmission (opens the sound card)
        self.player_key = None
        self.armed = False             # TX on (the auto-sequence / CQ / one message / TUNE may transmit)
        self.kind = "idle"             # "qso" (CQ or an answer), "once" (SEND), "tune"
        self.qso = None
        self.once_msg = None
        self.parity = 0
        self.last_action = 0.0
        self.user_off = True             # HALT / ENABLE TX off by the user (or nothing started yet): no AUTO ANSWER
        self.why_off = ""              # why TX went off by itself (watchdog, no answer, error)
        self.history = []              # {t, dir: "tx" | "rx", msg, snr}
        self.logged = self._read_logged()
        self.n_logged = self._count_logged()
        self._thread = None
        self._wake = threading.Event()
        self._my, self._my_at = ("", ""), -1e9
        self.rx_hz = self.cfg["audio_hz"]    # where we listen (the page marks decodes near it)
        self.late_ok = False                 # the next message may start late in a running slot (a fresh action)
        self.dx_last = None                  # our partner's newest message to someone else / CQ: {to, x, t}
        self._skipped_slot = None
        self._km_cache = (None, None)
        self.hunter = None                   # ft8hunt.Hunter (HUNT), set by app.py
        self._dx_refused = None              # (message, time): a CQ DX refused once; the same double click again goes

    # ---------- HUNT (ft8hunt.py) ----------
    def hunting(self):
        return self.hunter is not None and self.hunter.on

    def my_call(self):
        return self._me()[0]

    def changed(self):
        self._changed()

    def hunt_free(self):
        """Nothing is being sent or waits to be sent: HUNT may call the next station."""
        return not self.armed and not (self.sender is not None and self.sender.busy)

    def hunt_answer(self, d, tx_hz):
        """HUNT answers decode d (a CQ) like a double click, transmitting on tx_hz (RX on the station's frequency)."""
        with self.lock:
            self._set_hz(tx_hz, "tx")
            self.command({"cmd": "answer", "msg": d.get("msg"), "snr": d.get("snr"), "time": d.get("time"),
                          "df": d.get("df"), "hunt": True})
            if self.qso is not None:
                self.qso.hunt = True

    # ---------- the sound card ----------
    def _player(self, device, gain_db):
        import txaudio
        return txaudio.Player(device, gain_db=gain_db)

    def _sender(self):
        key = (self.cfg["device"], self.cfg["gain_db"])
        if self.sender is None or self.player_key != key:
            if not self.cfg["device"]:
                raise ValueError("choose the sound card of the radio's DATA input (SETTINGS › FT-897)")
            player = self.player_factory(*key)
            self.sender = ft8tx.Sender(RigPtt(self.follow), player, audio_hz=float(self.cfg["audio_hz"]))
            self.player_key = key
        self.sender.audio_hz = float(self.cfg["audio_hz"])
        return self.sender

    # ---------- why not ----------
    def why_no_tx(self):
        """Why nothing can be sent now ("" = it can)."""
        if ft8tx.IMPORT_ERROR:
            return ft8tx.IMPORT_ERROR
        call, grid = self._me()
        if not call:
            return "no callsign (SETTINGS › GENERAL › SPOTS)"
        try:
            ft8tx.check_message(f"CQ {call} {grid}")
        except ft8tx.MessageError:
            return f"{call} / {grid} cannot be sent as a standard FT8 message"
        if not self.cfg["device"]:
            return "no sound card chosen (SETTINGS › FT-897 › FT8 TX)"
        if not self.decoder.enabled:
            return "the FT8 decoder is off"
        transmitting = self.sender is not None and self.sender.busy
        why = "" if transmitting else self.follow.why_no_tx()
        if why:
            return why
        mode = (self.follow.radio or {}).get("mode")
        if mode and not transmitting and mode not in ("DIG", "DIGN", "PKT", "PKTN"):
            return f"the radio is in {mode}, not DIG (the DATA audio goes out only in DIG: SETTINGS › FT-897 USB as DIG)"
        return ""

    # ---------- commands from the page ----------
    def command(self, body):
        cmd = body.get("cmd")
        self.reload()
        with self.lock:
            if cmd == "hunt":                    # HUNT on / off (ft8hunt.py)
                if self.hunter is None:
                    raise ValueError("HUNT is not available")
                if not body.get("on"):
                    self.hunter.stop("")
                    self._changed()
                    return
                why = self.why_no_tx()
                if why:
                    raise ValueError(why)
                self.user_off = False
                self.last_action = self.clock()
                self.hunter.start()
                self._changed()
                return
            if cmd in ("halt", "cq") or (cmd == "enable" and not body.get("on")):
                if self.hunting():
                    self.hunter.stop("")
            if cmd == "halt":
                self._off("halted")
                self.user_off = True             # no AUTO ANSWER until the user starts TX again
                return
            if cmd == "enable":
                if not body.get("on"):
                    self.armed = False           # the transmission running now ends normally
                    self.why_off = ""
                    self.user_off = True
                    self._changed()
                    return
                if self.kind == "idle" or (self.kind == "qso" and self.qso and self.qso.state in ("idle", "done")):
                    raise ValueError("nothing to send: CQ, double click a decode or SEND a message")
                self._arm()
                return
            if cmd == "audio_hz":                # {"hz", "which": "tx" (default) | "rx"}
                self._set_hz(body.get("hz"), body.get("which") or "tx")
                self._changed()
                return
            if cmd == "sync":
                self.cfg = clean({"sync": bool(body.get("on"))}, self.cfg)
                if self.cfg["sync"]:
                    self.rx_hz = self.cfg["audio_hz"]
                self._save()
                self._changed()
                return
            if cmd in ("skip_grid", "auto_answer"):   # Tx1 = report instead of the grid (WSJT-X "Skip Tx1") / AUTO ANSWER
                self.cfg = clean({cmd: bool(body.get("on"))}, self.cfg)
                self._save()
                self._changed()
                return
            if cmd == "parity":
                self.parity = 1 if int(body.get("parity") or 0) else 0
                if self.qso and self.kind == "qso" and self.qso.state == "cq":
                    self.qso.parity = self.parity
                self.last_action = self.clock()
                self._changed()
                return
            why = self.why_no_tx()
            if why:
                raise ValueError(why)
            call, grid = my_station()
            if cmd == "cq":
                self.parity = 1 if int(body.get("parity") or 0) else 0
                q = ft8tx.Qso(call, grid, retries=self.cfg["retries"])
                q.call_cq(self.parity)
                self.qso, self.kind, self.dx_last, self.late_ok = q, "qso", None, True
                self._arm()
            elif cmd == "answer":
                p = slot_parity_of(body.get("time"))
                if p is None:
                    raise ValueError("the decode has no slot time")
                text = str(body.get("msg") or "")
                if not body.get("auto") and not body.get("hunt") and self.hunter is not None:
                    self._dx_check(text, call)
                q = ft8tx.Qso(call, grid, retries=self.cfg["retries"])
                q.answer(text, float(body.get("snr") or 0), p, skip_grid=self.cfg["skip_grid"], prev=self.qso)
                if q.dx == call:
                    raise ValueError("that is our own message")
                if q.message() is None:
                    raise ValueError("nothing to answer in that message")
                self.qso, self.kind, self.parity, self.late_ok = q, "qso", q.parity, True
                m = ft8tx.parse(text)       # the double clicked message itself may show the DX busy with another station
                self.dx_last = {"to": m["to"], "x": m["x"], "t": self.clock()} if m and m["to"] != call else None
                if body.get("df") is not None:   # listen on the station's frequency (SYNC: transmit there too)
                    try:
                        self._set_hz(body["df"], "rx")
                    except ValueError:
                        pass
                if not body.get("auto"):        # an AUTO ANSWER: on_decode has put the line in already
                    self._hist("rx", str(body.get("msg")), body.get("snr"), body.get("time"), body.get("df"))
                self._arm()
            elif cmd == "again":                  # after GAVE UP: the station called again where it stopped
                q = self.qso
                if self.kind != "qso" or q is None or not q.call_again():
                    raise ValueError("no given up QSO to go on with: double click a decode of the station")
                self.parity, self.late_ok = q.parity, True
                self._hist("note", f"{q.dx}: called again", None)
                self._arm()
            elif cmd == "send":
                msg = ft8tx.check_message(str(body.get("msg") or ""))
                ft8tx.pack77(msg)
                self.parity = 1 if int(body.get("parity") or 0) else 0
                self.once_msg, self.kind, self.late_ok = msg, "once", True
                self._arm()
            elif cmd == "tune":
                if not body.get("on"):
                    if self.kind == "tune":
                        self._off("")
                    return
                if self.sender is not None and self.sender.busy:
                    raise ValueError("a transmission is running")
                self.kind = "tune"
                self._arm()
            else:
                raise ValueError(f"unknown command {cmd}")

    def _dx_check(self, text, my_call):
        """A double click on a CQ DX not meant for us (or on a station remembered from one): refused with the reason;
        the same double click again within 15 s goes anyway."""
        import ft8hunt
        m = ft8tx.parse(text)
        km = self.decoder._km(m["from"]) if m and hasattr(self.decoder, "_km") else None
        why = ft8hunt.dx_refusal(text, km, my_call, self.hunter.dx)
        if not why:
            return
        r = self._dx_refused
        if r and r[0] == text and self.clock() - r[1] < 15:
            self._dx_refused = None
            return
        self._dx_refused = (text, self.clock())
        raise ValueError(f"{why}: not called (double click again to call anyway)")

    def _set_hz(self, hz, which):
        f = audio_hz(hz)
        if which == "rx":
            self.rx_hz = f
        if which == "tx" or (self.cfg["sync"] and not self.hunting()):   # HUNT: always split
            if f != self.cfg["audio_hz"]:
                self.cfg = clean({"audio_hz": f}, self.cfg)
                self._save()
            if self.cfg["sync"] and not self.hunting():
                self.rx_hz = f

    def _arm(self):
        self.armed = True
        self.why_off = ""
        self.user_off = False
        self.last_action = self.clock()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="ft8-tx", daemon=True)
            self._thread.start()
        self._wake.set()
        self._changed()

    def _off(self, why):
        """TX off now: the running transmission stops, PTT released."""
        self.armed = False
        self.why_off = why
        if self.kind == "tune":
            self.kind = "idle"
        sender = self.sender
        if sender is not None and sender.busy:
            threading.Thread(target=sender.stop, daemon=True).start()
        self._wake.set()
        self._changed()

    # ---------- decodes ----------
    def on_decode(self, d):
        """Every FT8 decode of this VFO (decoder thread)."""
        t = (d.get("msg") or "").split()
        if len(t) < 2:
            return
        if self.hunter is not None:              # CQ DX list, TX frequency occupancy, HUNT's CQs
            self.hunter.on_decode(d, self._me()[0])
        t[0] = ft8tx.bare(t[0])                  # "<OM0ABC> EG1SANTA RR73": to us from a nonstandard call
        q = self.qso
        if q is not None and q.dx and t[0] != self._me()[0]:
            m = ft8tx.parse(" ".join(t))
            if m and m["from"] == q.dx:          # our partner's message to someone else (or CQ): is it busy?
                stop = None
                with self.lock:
                    self.dx_last = {"to": m["to"], "x": m["x"], "t": self.clock()}
                    self._hist("dx", " ".join(t), d.get("snr"), d.get("time"), df=d.get("df"))
                    # a decode comes 13-17 s after its slot, often after our next slot was chosen (LEAD_S): our call
                    # already going out over its QSO is stopped (WSJT-X auto_sequence "auto stop to avoid accidental
                    # QRM") and does not count as a try; the next slot is skipped by _dx_busy
                    s = self.sender
                    if self._dx_busy() and s is not None and s.busy and s.message == ft8tx.normalize(q.message() or ""):
                        stop = s
                        q.sent = max(0, q.sent - 1)
                        self._hist("note", f"{q.dx} works {m['to']}: our TX stopped", None)
                    self._changed()
                if stop is not None:             # outside the lock: the sender's on_done (_sent) takes it
                    stop.stop()
            return
        if t[0] != self._me()[0]:
            return
        msg = " ".join(t)
        with self.lock:
            self._hist("rx", msg, d.get("snr"), d.get("time"), d.get("df"))
            q = self.qso
            if self.kind == "qso" and q is not None and q.state not in ("idle", "done"):
                if q.on_decode(msg, d.get("snr", 0), slot_parity_of(d.get("time"))):
                    self.parity = q.parity
                    if d.get("df") is not None:     # listen where our QSO partner is (SPLIT: TX stays, SYNC: moves too)
                        try:
                            self._set_hz(d["df"], "rx")
                        except ValueError:
                            pass
                    if self.armed:
                        self.last_action = self.clock()   # the QSO moves on: the watchdog starts again
                    self._log_if_done()
                    if q.state == "done":
                        self._qso_done()
            elif self.kind == "qso" and q is not None and q.late_end(msg):
                self._hist("note", f"{q.dx}: {msg.split()[-1]} after our last try: QSO logged", None)
                self._log_if_done()
            elif self._auto_answer_ok(msg):
                try:                             # answered like a double click on it (TX switched on)
                    self.command({"cmd": "answer", "msg": msg, "snr": d.get("snr"), "time": d.get("time"),
                                  "df": d.get("df"), "auto": True})
                    if self.hunting() and self.qso is not None:
                        self.qso.hunt = True     # made by the automation: "A" in the log
                except ValueError as e:          # e.g. nothing to answer in it, the radio not ready
                    self.why_off = f"auto answer: {e}"
            self._changed()

    def _auto_answer_ok(self, msg):
        """A station calls us while no QSO runs: answer it by itself? Only with AUTO ANSWER on, the user active (within
        the TX watchdog time, no HALT / ENABLE TX off since), nothing else being sent, and not the partner of the QSO
        just finished (its repeated RR73 / 73)."""
        if not self.cfg.get("auto_answer") or self.user_off or self.kind in ("once", "tune"):
            return False
        if self.clock() - self.last_action > WATCHDOG_S and not self.hunting():
            return False
        if self.hunting() and not self.hunt_free():
            return False
        m = ft8tx.parse(msg)
        if not m or (self.qso is not None and self.qso.state == "done" and m["from"] == self.qso.dx):
            return False
        return True

    def _me(self):
        """(callsign, grid), read again at most every 10 s (decodes come in dozens per cycle, the page asks often)."""
        now = time.monotonic()
        if now - self._my_at > 10:
            self._my_at, self._my = now, my_station()
        return self._my

    # ---------- the loop (only while armed) ----------
    def _run(self):
        while True:
            with self.lock:
                if not self.armed:
                    break
                if self.clock() - self.last_action > WATCHDOG_S and self.kind != "tune":
                    self._off(f"TX watchdog: {WATCHDOG_S / 60:.0f} min without an action")
                    break
            sender = self.sender
            if sender is not None and sender.busy:
                self._wake.wait(0.2)
                self._wake.clear()
                continue
            try:
                if self.kind == "tune":
                    self._tune()
                    continue
                # the first message after CQ / an answer / SEND goes at once in our slot even when late
                late = (LATE_START_S, LATE_DT_S) if self.late_ok else (ft8tx.LATE_S, 0.0)
                start, _ = ft8tx.next_start(self.clock(), self.parity, *late)
                left = start - self.clock()
                if left > LEAD_S:
                    self._wake.wait(min(0.2, left - LEAD_S))
                    self._wake.clear()
                    continue
                with self.lock:
                    if not self.armed:
                        break
                    slot = int(start // ft8tx.CYCLE_S)
                    if self._dx_busy():
                        if self._skipped_slot != slot:   # once per slot: the QSO window says why nothing went out
                            self._skipped_slot = slot
                            self._hist("note", f"{self.qso.dx} works {self.dx_last['to']}: our slot skipped", None)
                            self._changed()
                    else:
                        msg = self._next_message()
                        if msg is None:
                            continue
                        s = self._sender()
                        s.send(msg, self.parity, on_done=self._sent, late_s=late[0], dt_max=late[1])
                        self.late_ok = False
                        self._hist("tx", msg, None, df=self.cfg["audio_hz"], at=start)
                        self._changed()
                        continue
                self._wake.wait(0.3)                     # a skipped slot: look again (a late CQ / RR73 of the DX)
                self._wake.clear()
            except Exception as e:  # noqa: BLE001  (refused PTT, no sound card, bad message)
                with self.lock:
                    self._off(f"error: {e}")
                break
        self._changed()

    def _dx_busy(self):
        """Our partner's newest message (of the last 20 s) sends a report (-11 / R-11) to another station: that QSO
        runs, we wait instead of calling over it. A CQ of the DX, its call with a grid to the other (no QSO yet, it may
        not answer: we call on) or its RR73 / 73 / RRR to the other (tail-ending) lets us go."""
        q, d = self.qso, self.dx_last
        if self.kind != "qso" or q is None or q.state in ("cq", "rr73", "73", "done", "idle") or d is None:
            return False
        if self.clock() - d["t"] > DX_BUSY_S:
            return False
        return d["to"] not in ("CQ", "QRZ", "DE", q.my) and bool(re.fullmatch(r"R?[+-]\d\d", d["x"]))

    def _next_message(self):
        if self.kind == "once":
            msg, self.once_msg = self.once_msg, None
            if msg is None:
                self.armed, self.kind = False, "idle"
            return msg
        q = self.qso
        if self.kind != "qso" or q is None:
            self.armed = False
            return None
        msg = q.next_message()
        self._log_if_done()
        if msg is None:
            self.armed = False
            self.why_off = {"done": "QSO complete", "idle": f"no answer after {q.retries} tries"}.get(q.state, "")
            if q.state == "idle" and q.gave_up_in:
                # in the QSO window right after the decodes of the slot without an answer (now: just before our slot)
                self._hist("note", f"{q.dx}: no answer after {q.retries} tries, gave up (double click: call again)", None)
        return msg

    def _tune(self):
        s = self._sender()
        rate = s.player.rate
        n = int(TUNE_MAX_S * rate)
        tone = (0.5 * np.sin(2 * np.pi * self.cfg["audio_hz"] / rate * np.arange(n))).astype(np.float32)
        ramp = int(0.02 * rate)
        tone[:ramp] *= np.linspace(0, 1, ramp, dtype=np.float32)
        tone[-ramp:] *= np.linspace(1, 0, ramp, dtype=np.float32)
        s.message = "TUNE"
        self.follow.tune_hold = True             # HIGH SWR does not end a TUNE (rigfollow: the tuner needs it)
        s.play(tone, self.clock(), on_done=self._tune_done)
        self._changed()

    def _tune_done(self, result):
        self.follow.tune_hold = False
        with self.lock:
            if self.kind == "tune":
                self.kind = "idle"
                self.armed = False
                self.why_off = "" if result in ("sent", "stopped") else result
        self._changed()

    def _sent(self, result):
        if result not in ("sent", "stopped"):
            with self.lock:
                self._off(result)
        with self.lock:
            if self.kind == "once" and self.once_msg is None:
                self.armed, self.kind = False, "idle"
            q = self.qso
            if self.kind == "qso" and q is not None and q.state == "73" and q.sent >= 1 and result == "sent":
                q._go("done")                    # 73 goes once: the QSO is over now, not at the next slot
                self._qso_done()
        self._wake.set()
        self._changed()

    def _qso_done(self):
        if self.armed:
            self.armed = False
            self.why_off = "QSO complete"
            self._wake.set()

    # ---------- log ----------
    def _dx_grid_km(self, q):
        """(grid, km) of our partner: its grid from the QSO, else the one the decoder heard from it before; km from our
        whole locator (great circle to the centre of its square), None without a grid."""
        grid = q.dx_grid
        if not grid and q.dx:
            st = getattr(self.decoder, "stations", None)
            s = st.get(q.dx) if isinstance(st, dict) else None
            grid = (s or {}).get("grid") or ""
        if not grid:
            return "", None
        if self._km_cache[0] == grid:            # the status asks often: the location file read once per grid
            return grid, self._km_cache[1]
        try:
            import ft8
            here = location.load()
            km = ft8.km_between((here["lat"], here["lon"]), location.locator_to_latlon(grid))
        except (ValueError, KeyError, OSError):
            km = None
        self._km_cache = (grid, km)
        return grid, km

    def _log_if_done(self):
        q = self.qso
        if q is None or q.log is None or getattr(q, "_written", False):
            return
        q._written = True
        grid, km = self._dx_grid_km(q)
        if grid and not q.log.get("gridsquare"):
            q.log["gridsquare"] = grid           # its grid heard earlier (it answered us with a report only)
        if km is not None:
            q.log["distance"] = str(km)          # ADIF DISTANCE (km)
        if getattr(q, "hunt", False):
            q.log["comment"] = "A"               # made by HUNT (ft8hunt.py), not by hand
        hz = self.follow.radio_hz()
        freq = hz + self.cfg["audio_hz"] if hz else None
        line = ft8tx.adif_record(q.log, freq_hz=freq)
        try:
            os.makedirs(os.path.dirname(self.adif_path), exist_ok=True)
            new = not os.path.exists(self.adif_path)
            with open(self.adif_path, "a", encoding="utf-8") as f:
                if new:
                    f.write("RADIMCOM FT8 QSO log\n<adif_ver:5>3.1.4 <programid:8>RADIMCOM <eoh>\n")
                f.write(line + "\n")
        except OSError as e:
            self.why_off = f"QSO not written to the log: {e}"
        self.logged.insert(0, self._logged_entry(q.log, freq))
        self.n_logged += 1
        del self.logged[LOGGED_KEEP:]

    @staticmethod
    def _logged_entry(f, freq):
        return {"call": f.get("call", ""), "grid": f.get("gridsquare", ""), "sent": f.get("rst_sent", ""),
                "rcvd": f.get("rst_rcvd", ""), "date": f.get("qso_date", ""), "time": f.get("time_on", ""),
                "freq_hz": freq, "km": int(f["distance"]) if str(f.get("distance") or "").isdigit() else None}

    def _count_logged(self):
        try:
            with open(self.adif_path, encoding="utf-8") as f:
                return f.read().lower().count("<eor>")
        except OSError:
            return 0

    def _read_logged(self):
        """The newest QSOs of the ADIF file (for the QSO LOG after a restart)."""
        out = []
        for f in reversed(adif_records(self.adif_path)[-LOGGED_KEEP:]):
            freq = float(f["freq"]) * 1e6 if f.get("freq") else None
            out.append(self._logged_entry(f, freq))
        return out

    def worked(self):
        """{band: [calls]} of every QSO in the ADIF file and in HAMLOG (the decode table strikes those calls out on their
        band, with or without NEEDED / HUNT)."""
        out = {}
        for f in adif_records(self.adif_path):
            band = (f.get("band") or "").lower()
            if not band and f.get("freq"):
                band = ft8tx.band_of(float(f["freq"]) * 1e6) or ""
            if f.get("call") and band:
                out.setdefault(band, set()).add(f["call"].upper())
        if self.hunter is not None:              # + the whole HAMLOG (imported logs too), read only, a few ms
            w = self.hunter.worked
            w.load()
            for call, bands in w.calls.items():
                for b in bands:
                    out.setdefault(b, set()).add(call)
        return {b: sorted(c) for b, c in out.items()}

    # ---------- state ----------
    def _hist(self, direction, msg, snr, slot=None, df=None, at=None):
        """One line of the QSO window with its audio frequency (df: received = the station's, TX = ours); a received
        one keeps its slot time too (a double click answers it). Its time is the slot start, like in the decode list
        (at: TX slot start; slot: "HH:MM:SS" of a decode), not the moment it was decoded / keyed (~13 s / ~1 s off)."""
        now = self.clock()
        if at is None and slot:
            at = _slot_ts(slot, now)
        h = {"t": now if at is None else at, "dir": direction, "msg": msg, "snr": snr, "df": df}
        if slot:
            h["slot"] = slot
        self.history.append(h)
        del self.history[:-HISTORY]

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=1)
        os.replace(tmp, self.path)

    def set_settings(self, body):
        with self.lock:
            self.cfg = clean(body, load(self.path))
            self._save()
        self._changed()
        return self.cfg

    def _changed(self):
        try:
            self.notify()
        except Exception as e:  # noqa: BLE001  (the page's update must never stop a transmission)
            print(f"FT8 TX: status update failed: {e}")

    def reload(self):
        """The settings again when another VFO saved them (the file's time, looked at with every status)."""
        try:
            mt = os.path.getmtime(self.path)
        except OSError:
            mt = None
        if mt != self.mtime:
            self.mtime = mt
            self.cfg = load(self.path)

    def status(self):
        self.reload()
        q, s = self.qso, self.sender
        busy = s is not None and s.busy
        call, grid = self._me()
        if self.cfg["sync"] and not self.hunting():
            self.rx_hz = self.cfg["audio_hz"]
        d = {"armed": self.armed, "kind": self.kind, "parity": self.parity, "audio_hz": self.cfg["audio_hz"],
             "rx_hz": self.rx_hz, "sync": self.cfg["sync"], "skip_grid": self.cfg["skip_grid"], "auto_answer": self.cfg["auto_answer"],
             "why": self.why_no_tx(), "why_off": self.why_off, "my_call": call, "my_grid": grid,
             "tx": busy and self.follow.transmitting(), "busy": busy,
             "tx_msg": s.message if busy else None, "tx_start": s.start_at if busy else None,
             "watchdog_left": max(0, round(WATCHDOG_S - (self.clock() - self.last_action))) if self.armed else None,
             "history": self.history[-12:], "logged": self.logged, "n_logged": self.n_logged,
             "device": self.cfg["device"], "gain_db": self.cfg["gain_db"], "retries": self.cfg["retries"]}
        if self.hunter is not None:
            d["hunt"] = self.hunter.status()
        if self.kind == "once":
            d["next_msg"] = self.once_msg
        elif self.kind == "tune":
            d["next_msg"] = "TUNE"
        elif q is not None:
            grid, km = self._dx_grid_km(q)
            d.update(state=q.state, dx=q.dx, dx_grid=grid, dx_km=km, rst_sent=q.rst_sent, rst_rcvd=q.rst_rcvd,
                     tries=q.sent, next_msg=q.message())
        return d


def register(app, station, same_host):
    """/api/ft8tx: POST {cmd: cq|answer|send|tune|enable|halt|audio_hz|parity, ...}; /api/ft8tx/settings: GET / POST the
    station settings (+ ?devices=1: the sound card outputs)."""

    @app.route("/api/ft8tx", methods=["POST"])
    def api_ft8tx():
        if not same_host(request):
            return jsonify({"error": "transmitting is accepted only from this RADIMCOM page"}), 403
        body = request.get_json(force=True, silent=True) or {}
        try:
            station.command(body)
        except (ValueError, TypeError, RuntimeError, LookupError, OSError) as e:
            print(f"FT8 TX: {body} refused: {e}")     # the log: why a double click / key did nothing
            return jsonify({"error": str(e)}), 400
        return jsonify(station.status())

    @app.route("/api/ft8tx/worked")
    def api_ft8tx_worked():
        """The calls of the QSO log per band (read from the file on every request: asked on page load and after a QSO)."""
        return jsonify({"n": station.n_logged, "worked": station.worked()})

    @app.route("/api/ft8tx/settings", methods=["GET", "POST"])
    def api_ft8tx_settings():
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "accepted only from this RADIMCOM page"}), 403
            try:
                station.set_settings(request.get_json(force=True) or {})
            except (ValueError, TypeError, OSError) as e:
                return jsonify({"error": str(e)}), 400
        d = {"cfg": dict(station.cfg)}
        if request.args.get("devices"):
            try:
                import txaudio
                rank = {a: i for i, a in enumerate(txaudio.API_ORDER)}
                best = {}
                for x in txaudio.devices("output"):
                    if x["api"] not in rank or not txaudio.is_card(x["name"]):
                        continue
                    k = x["name"]
                    if k not in best or rank[x["api"]] < rank[best[k]["api"]]:
                        best[k] = x
                # MME cuts names to 31 characters: those cut names are left out when the full name is there
                names = sorted(n for n in best if not any(o != n and o.startswith(n) for o in best))
                d["devices"] = [{"name": n, "api": best[n]["api"], "rate": best[n]["rate"]} for n in names]
            except Exception as e:  # noqa: BLE001
                d["devices"], d["devices_error"] = [], str(e)
        return jsonify(d)
