"""CW TX (experimental): text sent as Morse code by the FT-897 held by this VFO, at a chosen speed (WPM).

How it goes on the air: the same path as FT8 TX and its TUNE. The radio is in DIG (USER-U, SSB) and gets a keyed audio
tone on its DATA input; an SSB transmitter turns one audio tone a into one carrier at dial + a, so switching the tone
on and off is on-off keying of a single carrier: on the air the same signal as A1A CW from the key jack. What makes it
clean is the shape of the keying: each mark rises and falls with a raised cosine of RISE_S (5 ms, as a good CW
transmitter; a hard on / off would splatter key clicks), and the audio level stays below the radio's ALC (the level of
FT8 TX AUDIO / TUNE, PEAK = TUNE's 0.5), so the ALC does not pump on every mark. Unlike the key jack it is not QSK:
PTT stays keyed for the whole text (as semi break-in with a long delay) and the receiver is muted meanwhile.

The carrier: while CW TX is armed (rigfollow.cw_tx) a VFO in CW goes to the radio as DIG CW_TX_DIAL_HZ lower
(rigfollow.CW_TX_MAP), a VFO in USB as DIG on its own frequency. The carrier is dial + tone, so any frequency within
the radio's TX passband (tone TONE_MIN..TONE_MAX, ~ -1.2..+1.25 kHz around a CW VFO) is reached by the tone alone,
without retuning the radio: TX at the VFO (zero beat with what the VFO is tuned to) or at the station the CW
decoder follows (its amber row).

The keying is computed as it goes out: a list of key-down intervals for the whole text (a few kB), and ~85 ms blocks of
tone x envelope, rendered up to PREP_S ahead, go to a txaudio.BlockStream opened while armed (opening it at the moment of
PTT gave a burst of noise on the air, mictx.py). A thread of its own only writes them: with the 10 ms callbacks of
txaudio.Stream a busy server tore holes into the marks (68 marks instead of 43 measured), so other characters went out.
STOP ends the mark now on the air with its normal fall, then PTT off.
Timing (PARIS): dot = 1.2 / WPM s, dash 3, gaps 1 / 3 / 7 dots. Prosigns as <AR> <SK> <BT> <KN> (also + = AR, = = BT).

Cost: nothing while off; armed: one output stream playing silence (~0.3 % of a core); sending: +~0.3 % of a core,
< 1 MB.
"""
import bisect
import json
import os
import re
import threading
import time
from collections import deque

import numpy as np
from flask import jsonify, request

SETTINGS_FILE = "cwtx.json"
# The ready texts [label, text] of the page (EDIT there changes them). {CALL} = HIS CALL, {RST} = RST, the rest from
# SETTINGS › STATION; filled in by static/cwtx.js. Each default fits into MAX_S at 10 WPM.
TEXTS = [
    ["CQ", "CQ CQ CQ DE {MYCALL} {MYCALL} K"],
    ["ANSWER", "{CALL} DE {MYCALL} {MYCALL} K"],
    ["REPORT", "{CALL} DE {MYCALL} = UR {RST} {RST} = NAME {NAME} = QTH {QTH} = HW? {CALL} DE {MYCALL} K"],
    ["73", "{CALL} DE {MYCALL} = TNX FER QSO 73 <SK>"],
    ["QRZ?", "QRZ? DE {MYCALL} K"],
    ["AGN?", "PSE AGN?"],
]
TEXT_KEYS = ("CALL", "MYCALL", "RST", "NAME", "QTH", "LOC")
TEXTS_MAX, LABEL_MAX, TEXT_MAX = 8, 10, 200
DEFAULTS = {"wpm": 20, "tx_at": "vfo", "text": "", "texts": TEXTS}
WPM_MIN, WPM_MAX = 5, 45
MAX_CHARS = 400
MAX_S = 110.0           # one text at most this long on the air (rig897.MAX_S = 120 s ends any transmission)
RISE_S = 0.005          # raised-cosine rise / fall of a mark (0-100 %)
PEAK = 0.5              # the tone's peak before the FT8 TX level: as TUNE (ft8qso._tune), below the ALC
TONE_MIN, TONE_MAX = 300.0, 2550.0   # the tone inside the radio's flat DATA passband (100-2750 Hz measured)
TX_DELAY_S = 0.2        # PTT before the first mark (relays settle, as FT8's Tx delay)
TAIL_S = 0.25           # PTT after the last mark has left the card (WASAPI's own buffer)
PREP_S = 3.0            # keying rendered ahead of the card
KEEPALIVE_S = 0.4
USB_PITCH_HZ = 700.0    # TX at the VFO of a USB VFO: the carrier this far above the dial (sdr.CW_PITCH)

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....", "I": "..",
    "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-", "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-", "5": ".....", "6": "-....",
    "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "/": "-..-.", "=": "-...-", "+": ".-.-.", "-": "-....-",
    ":": "---...", "'": ".----.", "(": "-.--.", ")": "-.--.-", "@": ".--.-.", "!": "-.-.--", '"': ".-..-.",
}


def parse(text):
    """Text -> [(as shown, code)], code None = a word space. <XY> is a prosign (the letters' codes run together).
    Returns (tokens, characters that have no Morse code)."""
    s = " ".join(str(text or "").upper().split())
    out, bad, i = [], set(), 0
    while i < len(s):
        c = s[i]
        if c == "<":
            j = s.find(">", i)
            name = s[i + 1:j] if j > i + 1 else ""
            if name and all(ch in MORSE for ch in name):
                out.append((s[i:j + 1], "".join(MORSE[ch] for ch in name)))
                i = j + 1
                continue
        if c == " ":
            if out and out[-1][1] is not None:
                out.append((" ", None))
        elif c in MORSE:
            out.append((c, MORSE[c]))
        else:
            bad.add(c)
        i += 1
    while out and out[-1][1] is None:
        out.pop()
    return out, "".join(sorted(bad))


def timeline(tokens, wpm, rate):
    """Key-down intervals [(start, end)] in samples (50 % points of the envelope), the start sample of every token
    and the length in samples (the last fall included)."""
    u = 1.2 / float(wpm) * rate
    marks, starts, t = [], [], 0.0          # t in dots
    for _shown, code in tokens:
        starts.append(int(round(t * u)))
        if code is None:
            t += 4                          # + the 3 after the last character = 7
            continue
        for sym in code:
            d = 1 if sym == "." else 3
            marks.append((int(round(t * u)), int(round((t + d) * u))))
            t += d + 1
        t += 2                              # + the 1 after the last element = 3
    end = marks[-1][1] if marks else 0
    return marks, starts, end + int(RISE_S * rate) + 1


def render(marks, a, b, tone_hz, rate):
    """Samples a..b of the keyed tone (raised-cosine edges, phase continuous over the whole text)."""
    t = np.arange(a, b, dtype=np.float64)
    env = np.zeros(b - a)
    r = RISE_S * rate
    i = max(0, bisect.bisect_left(marks, (int(a - 2 * r - 1),)) - 1)
    while i < len(marks) and marks[i][0] - r / 2 < b:
        s, e = marks[i]
        if e + r / 2 > a:
            x = np.minimum((t - (s - r / 2)) / r, ((e + r / 2) - t) / r)
            np.maximum(env, np.clip(x, 0.0, 1.0), out=env)
        i += 1
    env = 0.5 - 0.5 * np.cos(np.pi * env)
    return (PEAK * env * np.sin(2 * np.pi * tone_hz / rate * t)).astype(np.float32)


def load(path):
    c = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as fh:
            c.update({k: v for k, v in json.load(fh).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    try:
        return clean(c, DEFAULTS)
    except (ValueError, TypeError):      # a file edited by hand
        return dict(DEFAULTS)


def clean_texts(rows):
    """The ready texts from the page: without the empty ones, upper case; none left = the defaults."""
    out = []
    for row in list(rows or [])[:TEXTS_MAX]:
        label, text = (" ".join(str(x or "").upper().split()) for x in row)
        if not text:
            continue
        rest = re.sub(r"\{(%s)\}" % "|".join(TEXT_KEYS), "", text)
        if "{" in rest or "}" in rest:
            raise ValueError(f"{label or text[:LABEL_MAX]}: only " + " ".join("{%s}" % k for k in TEXT_KEYS) + " are filled in")
        out.append([(label or text)[:LABEL_MAX].strip(), text[:TEXT_MAX]])
    return out or [list(t) for t in TEXTS]


def clean(body, old):
    c = dict(old)
    if "wpm" in body:
        c["wpm"] = int(min(WPM_MAX, max(WPM_MIN, int(body["wpm"]))))
    if "tx_at" in body:
        if body["tx_at"] not in ("vfo", "station"):
            raise ValueError("TX at is vfo or station")
        c["tx_at"] = body["tx_at"]
    if "text" in body:
        c["text"] = str(body["text"])[:MAX_CHARS]
    if "texts" in body:
        c["texts"] = clean_texts(body["texts"])
    return c


class CwTx:
    """follow: rigfollow.RigFollow; device_fn() / gain_fn(): the FT8 TX AUDIO card and its level (the same DATA
    input); busy_fn() -> why another TX owns the radio ("" = free); notify(): the page's status."""

    def __init__(self, path, follow, device_fn, gain_fn, notify=None, busy_fn=None, stream_factory=None,
                 clock=time.time):
        self.path, self.follow = path, follow
        self.device_fn, self.gain_fn = device_fn, gain_fn
        self.notify, self.busy_fn = notify, busy_fn or (lambda: "")
        self.stream_factory = stream_factory or self._stream
        self.clock = clock
        self.cfg = load(path)
        self.lock = threading.RLock()
        self.stream = None
        self.job = None                  # the text going out: {text, tokens, starts, t0, tx_hz, tone, ...}
        self.thread = None
        self._stop = threading.Event()
        self.result = ""                 # "sent", "stopped" or the error of the last text
        self.error = ""

    @staticmethod
    def _stream(device, gain_db):
        import txaudio
        return txaudio.BlockStream(device, gain_db=gain_db).start()

    @property
    def armed(self):
        return bool(getattr(self.follow, "cw_tx", False))

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    # ---------- arming ----------
    def arm(self, on):
        """CW TX on: the radio goes to DIG (rigfollow.CW_TX_MAP) and the card's stream opens (silence); off: closed."""
        with self.lock:
            self.error = ""
            if on and not self.armed:
                why = self.busy_fn()
                if why:
                    raise ValueError(why)
                if not self.device_fn():
                    raise ValueError("no sound card chosen (SETTINGS › FT-897 › FT8 TX AUDIO)")
                try:
                    self.stream = self.stream_factory(self.device_fn(), float(self.gain_fn() or 0.0))
                    self._stream_key = (self.device_fn(), self.gain_fn())
                except Exception as e:  # noqa: BLE001  the card is missing or busy
                    raise ValueError(f"sound card: {e}") from e
                self.follow.cw_tx = True
            elif not on:
                self.stop()
                self.follow.cw_tx = False
                self._close_stream()
        self._changed()

    def _close_stream(self):
        if self.stream is not None:
            try:
                self.stream.close()
            except Exception:  # noqa: BLE001
                pass
            self.stream = None

    # ---------- where ----------
    def dial(self):
        """The radio's dial on the air while armed (None: the VFO's mode cannot send CW this way)."""
        import rigfollow
        hz, mode, _dig = self.follow.get_vfo()
        m = rigfollow.CW_TX_MAP.get(mode)
        return None if m is None or not hz else hz + m[1]

    def tx_range(self):
        d = self.dial()
        return (d + TONE_MIN, d + TONE_MAX) if d is not None else None

    def resolve(self, tx_hz=None):
        """(carrier Hz, tone Hz): tx_hz, or the VFO's frequency (CW: the carrier; USB: the dial + USB_PITCH_HZ, where a
        CW signal is heard at the usual pitch)."""
        d = self.dial()
        vfo_hz, mode, _dig = self.follow.get_vfo()
        if d is None:
            raise ValueError(f"CW TX: the VFO must be in CW or USB (it is {mode})")
        hz = float(tx_hz) if tx_hz else float(vfo_hz) + (USB_PITCH_HZ if mode == "USB" else 0.0)
        tone = hz - d
        if not TONE_MIN <= tone <= TONE_MAX:
            lo, hi = self.tx_range()
            raise ValueError(f"{hz / 1e3:.2f} kHz is outside the radio's TX passband now "
                             f"({lo / 1e3:.2f}-{hi / 1e3:.2f} kHz): tune the VFO to it first")
        return hz, tone

    def why_no_tx(self):
        if not self.armed:
            return "CW TX is off"
        if self.busy:
            return ""
        why = self.busy_fn() or self.follow.why_no_tx()
        if why:
            return why
        mode = (self.follow.radio or {}).get("mode")
        if mode and mode not in ("DIG", "DIGN"):
            return f"the radio is in {mode}, not DIG yet"
        return ""

    # ---------- sending ----------
    def send(self, text, wpm=None, tx_hz=None):
        with self.lock:
            if self.busy:
                raise RuntimeError("a text is being sent (STOP first)")
            why = self.why_no_tx()
            if why:
                raise ValueError(why)
            key = (self.device_fn(), self.gain_fn())
            if self.stream is None or key != getattr(self, "_stream_key", None):   # another card / level meanwhile
                self._close_stream()
                try:
                    self.stream = self.stream_factory(key[0], float(key[1] or 0.0))
                    self._stream_key = key
                except Exception as e:  # noqa: BLE001
                    raise ValueError(f"sound card: {e}") from e
            self._save(clean({"wpm": wpm if wpm is not None else self.cfg["wpm"], "text": text}, self.cfg))
            tokens, bad = parse(text)
            if not tokens:
                raise ValueError("nothing to send")
            hz, tone = self.resolve(tx_hz)
            allowed = getattr(self.follow, "allowed", None)
            if allowed and not allowed(hz):
                raise ValueError(f"{hz / 1e3:.2f} kHz is outside the allowed TX bands")
            rate = self.stream.rate
            marks, starts, total = timeline(tokens, self.cfg["wpm"], rate)
            if total / rate > MAX_S:
                raise ValueError(f"{total / rate:.0f} s at {self.cfg['wpm']} WPM: at most {MAX_S:.0f} s per text "
                                 "(split it or send faster)")
            self.job = {"text": "".join(t for t, _c in tokens), "ends": list(np.cumsum([len(t) for t, _c in tokens])),
                        "starts_s": [round(s / rate, 3) for s in starts], "dur_s": round(total / rate, 2),
                        "tx_hz": hz, "tone": round(tone, 1), "wpm": self.cfg["wpm"], "bad": bad, "t0": None,
                        "marks": marks, "total": total, "rate": rate}
            self.result = ""
            self._stop.clear()
            self.thread = threading.Thread(target=self._run, args=(self.job,), name="cw-tx", daemon=True)
            self.thread.start()
        self._changed()

    def stop(self):
        self._stop.set()
        t = self.thread
        if t is not None and t is not threading.current_thread():
            t.join(3.0)

    def _keepalive(self):
        rig = self.follow.rig
        if rig is None or not rig.tx_on:
            raise RuntimeError(f"TX ended ({rig.tx_reason if rig is not None and rig.tx_reason else 'radio'})")
        rig.keepalive()

    def _run(self, job):
        f, st, keyed = self.follow, self.stream, False
        result = "sent"
        marks, total, rate, tone = job["marks"], job["total"], job["rate"], job["tone"]
        queue, shown, pos, fed = deque(), deque(), 0, 0     # blocks for the card / the same for the meter and TX MON
        writer = None

        def fill(pos):
            """Renders up to PREP_S ahead of the card; None after the last block."""
            while pos < total and len(queue) * st.BLOCK < PREP_S * rate:
                b = min(total, pos + st.BLOCK)
                x = render(marks, pos, b, tone, rate)
                queue.append(st.block(x))
                shown.append(x)
                pos = b
                if pos >= total:
                    queue.append(None)
            return pos

        try:
            pos = fill(pos)
            f.ptt(True)                  # band check, split off; ValueError when refused
            keyed = True
            t_ka = self.clock()
            until = t_ka + TX_DELAY_S
            while self.clock() < until and not self._stop.is_set():
                self._stop.wait(0.02)
            job["t0"] = time.time() + st.latency_s
            writer = threading.Thread(target=st.play, args=(queue, self._stop, RISE_S), name="cw-tx-card", daemon=True)
            writer.start()
            end = None
            while end is None or self.clock() < end:
                pos = fill(pos)
                while fed < st.sent and shown:
                    st.measure(shown.popleft())
                    fed += 1
                if self.clock() - t_ka >= KEEPALIVE_S:
                    self._keepalive()
                    t_ka = self.clock()
                if end is None and not writer.is_alive():
                    if st.error:
                        raise RuntimeError(f"sound card: {st.error}")
                    if queue or pos < total:
                        result = "stopped"
                    end = self.clock() + st.latency_s + TAIL_S     # what the card still holds
                time.sleep(0.02)
        except Exception as e:  # noqa: BLE001  refused PTT, the radio stopped, the card
            result = f"error: {e}"
        finally:
            if writer is not None and writer.is_alive():    # TX ended by the radio: no more sound either
                self._stop.set()
                writer.join(2.0)
            if keyed:
                try:
                    f.ptt(False)
                except Exception as e:  # noqa: BLE001
                    result = f"error: PTT release failed: {e}"
            self.result = result
            if result.startswith("error"):
                print(f"CW TX: {result}")
            self._changed()

    # ---------- settings, state ----------
    def _save(self, c):
        if c == self.cfg:
            return
        self.cfg = c
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(c, fh, indent=1)
            os.replace(tmp, self.path)
        except OSError as e:
            print(f"CW TX: settings not saved: {e}")

    def set_settings(self, body):
        with self.lock:
            self._save(clean(body, self.cfg))
        self._changed()

    def status(self):
        rng = self.tx_range() if self.armed else None
        j = self.job if self.busy else None
        d = {"armed": self.armed, "busy": self.busy, "why": self.why_no_tx() if self.armed else "",
             "wpm": self.cfg["wpm"], "tx_at": self.cfg["tx_at"], "text": self.cfg["text"],
             "texts": self.cfg["texts"],
             "vfo_hz": self.follow.get_vfo()[0], "lo": rng[0] if rng else None, "hi": rng[1] if rng else None,
             "result": self.result, "error": self.error, "max_chars": MAX_CHARS, "wpm_min": WPM_MIN, "wpm_max": WPM_MAX}
        if j is not None:
            d["job"] = {k: j[k] for k in ("text", "ends", "starts_s", "dur_s", "tx_hz", "tone", "wpm", "bad", "t0")}
            d["job"]["ends"] = [int(x) for x in j["ends"]]
            d["tx"] = self.follow.transmitting()
            d["now"] = time.time()           # the page's progress: t0 against the server's clock
        return d

    def _changed(self):
        if self.notify:
            try:
                self.notify()
            except Exception as e:  # noqa: BLE001
                print(f"CW TX: status update failed: {e}")


def register(app, cwtx, same_host):
    """/api/cwtx: GET the status; POST {cmd: arm (on) | send (text, wpm, tx_hz) | stop | set (wpm, tx_at, text,
    texts: [[label, text]], [] = the defaults)}."""

    @app.route("/api/cwtx", methods=["GET", "POST"])
    def api_cwtx():
        if request.method == "POST":
            if not same_host(request):
                return jsonify({"error": "transmitting is accepted only from this RADIMCOM page"}), 403
            body = request.get_json(force=True, silent=True) or {}
            cmd = body.get("cmd")
            try:
                if cmd == "arm":
                    cwtx.arm(bool(body.get("on")))
                elif cmd == "send":
                    cwtx.send(body.get("text", ""), body.get("wpm"), body.get("tx_hz"))
                elif cmd == "stop":
                    cwtx.stop()
                elif cmd == "set":
                    cwtx.set_settings(body)
                else:
                    raise ValueError(f"unknown command {cmd!r}")
            except (ValueError, TypeError, RuntimeError, LookupError, OSError) as e:
                print(f"CW TX: {cmd} refused: {e}")
                return jsonify({"error": str(e)}), 400
        return jsonify(cwtx.status())
