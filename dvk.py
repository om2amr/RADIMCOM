"""DVK (Digital Voice Keyer): recorded voice messages transmitted by the FT-897 through MIC TX's chain.

The recordings are made in SETTINGS › TRANSCEIVER › DVK from the page's microphone (static/dvk.js, the same capture as MIC
TX: no echo cancelling, noise suppression or auto gain) and kept as they came: 16-bit WAV at the capture rate with the
same ×1/HEADROOM as MIC TX's blocks (data\\dvk\\<id>.wav, the list in data\\dvk\\dvk.json). One of them is the one the
DVK key (TX group, over PTT) sends; a right click on the key switches DVK / DVK LOOP (the message again after a pause
until DVK, PTT or SPACE is pressed, at most LOOP_MAX_MIN, static/dvk.js).

Sending: the page keys PTT as for TUNE (its keepalive, app.js's ptt object with dvk: true) and this module feeds the
recording, in BLOCK_S blocks kept AHEAD_S ahead of the card, to MicTx.audio(): the same chain as the live microphone
(Comp, Clip, Treble, the EQ of the microphone it was recorded with, LSB turned over, FM with TSQ-C / TSQ-D), the same
level and card, so a change of MIC TX AUDIO changes the DVK too, except Mic: that is set for the live microphone as it is
now, a recording gets its own gain from its speech level (own_mic_db, with AUTO LEVEL settled in advance: mictx.settle; not in
FREEDV, which levels the voice itself). TONE / 2-TONE left on are switched off: a message goes out, never a tone. MIC is armed for the message when it was not (the
radio goes to DIG / PKT) and disarmed after it. USB, LSB and FM only, as MIC TX (the DATA input works in DIG / PKT).

PLAY in SETTINGS (preview, nothing is transmitted): micsetup.playback(), as MIC CHECK's PLAY: MIC = as recorded, USB /
LSB through the SSB processor and the radio's passband (BW TEST), FM as an FM receiver hears it; AM = the voice
through the compressor and limiter only (no envelope clipper; DVK cannot send AM, only hear how it would sound).

Cost (measured 2026-12-12): nothing while idle; sending 2.8 % of one core with MIC TX's chain (a thread waking every
20 ms); the recording in memory only while it is sent (16 kHz: 32 kB per second, MAX_S = 1.9 MB). A preview: one pass
of the chain over the recording, 0.2 s of CPU for 10 s.
"""
import json
import os
import re
import threading
import time

import numpy as np
from flask import Response, jsonify, request

DIR = "dvk"
INDEX = "dvk.json"
MAX_S = 60.0            # one recording at most this long (rig897 ends any transmission after 120 s)
MAX_ITEMS = 20
NAME_MAX, DESC_MAX = 40, 500
PAUSE_MIN, PAUSE_MAX = 1, 120
DEFAULTS = {"items": [], "sel": "", "loop": False, "pause_s": 8}
BLOCK_S = 0.05          # one block to MicTx.audio, as the page's microphone
AHEAD_S = 0.2           # audio kept in the card's stream ahead of it
TX_DELAY_S = 0.2        # PTT before the first word (relays settle, as CW TX / FT8)
KEY_WAIT_S = 5.0        # the radio must be keyed within this time after play (DIG / PKT switch + PTT retries)
TAIL_S = 0.25           # PTT after the last sample has left the card (WASAPI's own buffer)
WHAT = ("mic", "am", "usb", "lsb", "fm")
_lock = threading.Lock()   # the index is written by the servers of all VFOs: read fresh, written atomically


def _safe_id(s):
    s = str(s or "")
    return s if re.fullmatch(r"[0-9a-z]{6,24}", s) else ""


def own_mic_db(x, rate):
    """Mic for a recording: its speech at the level MIC CHECK aims at (miccheck.TARGET_DB); None = no speech found."""
    import miccheck
    import mictx
    import micsetup
    if len(x) < micsetup.FRAME:
        return None
    speech, _ = micsetup.frames(x, rate)
    if not speech.any():
        return None
    fr = x[:len(speech) * micsetup.FRAME].reshape(-1, micsetup.FRAME)[speech]
    lo, hi = mictx.LIMITS["mic_db"]
    return float(np.clip(miccheck.TARGET_DB - 10 * np.log10(np.mean(fr ** 2)), lo, hi))


class Dvk:
    """root: the data folder; mic: mictx.MicTx of this VFO."""

    def __init__(self, root, mic, clock=time.monotonic, sleep=time.sleep):
        self.dir = os.path.join(root, DIR)
        self.mic, self.clock, self.sleep = mic, clock, sleep
        self.thread = None
        self.stop_flag = False
        self.playing = False
        self.on_air = False             # the voice is being fed: the page's monitor plays
        self.mode = ""                  # usb / lsb / fm of the message being sent
        self.left_s = 0.0
        self.error = ""
        self.armed_me = False           # MIC was armed by the DVK: disarmed after the message
        self.mic_was = None             # the page microphone's name, given back after the message (its EQ)

    # ---------- the list ----------
    def _path(self, name):
        return os.path.join(self.dir, name)

    def load(self):
        try:
            with open(self._path(INDEX), encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            d = {}
        out = dict(DEFAULTS, **{k: d[k] for k in DEFAULTS if k in d})
        out["items"] = [i for i in out["items"] if isinstance(i, dict) and _safe_id(i.get("id"))]
        if out["sel"] not in [i["id"] for i in out["items"]]:
            out["sel"] = out["items"][0]["id"] if out["items"] else ""
        return out

    def _save(self, d):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._path(INDEX + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1, ensure_ascii=False)
        os.replace(tmp, self._path(INDEX))

    def _item(self, d, iid):
        for i in d["items"]:
            if i["id"] == iid:
                return i
        raise LookupError("no such recording")

    def add(self, pcm, rate, name="", mic=""):
        """A new recording: pcm = 16-bit little-endian mono at rate, as MIC TX's blocks (×1/HEADROOM)."""
        rate = int(rate)
        if not 8000 <= rate <= 48000:
            raise ValueError(f"rate {rate} Hz")
        x = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2")
        if len(x) < rate * 0.3:
            raise ValueError("too short (at least 0.3 s)")
        x = x[:int(rate * MAX_S)]
        from scipy.io import wavfile
        with _lock:
            d = self.load()
            if len(d["items"]) >= MAX_ITEMS:
                raise ValueError(f"at most {MAX_ITEMS} recordings: delete one first")
            iid = format(int(time.time() * 1000), "x")
            os.makedirs(self.dir, exist_ok=True)
            wavfile.write(self._path(iid + ".wav"), rate, x)
            name = str(name or "").strip()[:NAME_MAX] or f"DVK {len(d['items']) + 1}"
            d["items"].append({"id": iid, "name": name, "desc": "", "rate": rate,
                               "seconds": round(len(x) / rate, 1), "mic": str(mic or "")[:120],
                               "made": time.strftime("%Y-%m-%d %H:%M")})
            if not d["sel"]:
                d["sel"] = iid
            self._save(d)
        return iid

    def edit(self, body):
        with _lock:
            d = self.load()
            cmd = body.get("cmd")
            if cmd == "set":
                if "sel" in body:
                    self._item(d, str(body["sel"]))
                    d["sel"] = str(body["sel"])
                if "loop" in body:
                    d["loop"] = bool(body["loop"])
                if "pause_s" in body:
                    d["pause_s"] = int(min(PAUSE_MAX, max(PAUSE_MIN, float(body["pause_s"]))))
            elif cmd == "edit":
                it = self._item(d, str(body.get("id")))
                if "name" in body:
                    it["name"] = str(body["name"]).strip()[:NAME_MAX] or it["name"]
                if "desc" in body:
                    it["desc"] = str(body["desc"]).strip()[:DESC_MAX]
            elif cmd == "delete":
                it = self._item(d, str(body.get("id")))
                d["items"].remove(it)
                try:
                    os.remove(self._path(it["id"] + ".wav"))
                except OSError:
                    pass
                if d["sel"] == it["id"]:
                    d["sel"] = d["items"][0]["id"] if d["items"] else ""
            else:
                raise ValueError(f"unknown cmd {cmd!r}")
            self._save(d)

    def audio(self, iid):
        """(the recording as the page's microphone: ±1 = the browser's full scale, its rate, its item)."""
        import mictx
        from scipy.io import wavfile
        d = self.load()
        it = self._item(d, _safe_id(iid) or d["sel"])
        rate, x = wavfile.read(self._path(it["id"] + ".wav"))
        return x.astype(np.float64) * (mictx.HEADROOM / 32768.0), int(rate), it

    def preview(self, iid, what):
        """PLAY: the recording as WAV, as heard in `what` (WHAT); nothing is transmitted."""
        import micsetup
        import miccheck
        x, rate, it = self.audio(iid)
        cfg = self.mic.cfg
        own = own_mic_db(x, rate)
        if own is not None:
            cfg = dict(cfg, mic_db=own)
        eq = (cfg.get("eq") or {}).get(it.get("mic", ""))
        if what == "am":                # the compressor + limiter of MicChain, no envelope clipper (FM's path)
            c = dict(cfg, preemph=False, fm_comp_db=cfg["comp_db"], fm_treble_db=cfg["treble_db"])
            y = micsetup.playback(x, rate, c, eq, "fm")
        else:
            curve = shift = None
            try:                        # the radio's measured passband (BW TEST), as MIC CHECK's PLAY
                import bwtest
                bw = bwtest.saved()
                if bw and bw.get("curve"):
                    curve = bw["curve"]
                    shift = bwtest.derive(bw["lo"], bw["hi"], (cfg["low_hz"], cfg["high_hz"]))["lsb_shift"]
            except Exception:  # noqa: BLE001  without BW TEST: the processor alone
                pass
            y = micsetup.playback(x, rate, cfg, eq, what, curve, shift)
        return miccheck.wav16(y, rate)

    # ---------- sending ----------
    def play(self):
        """Prepares the selected message and starts feeding it as soon as the page has keyed the radio."""
        self.stop()
        x, rate, it = self.audio("")
        mic = self.mic
        import rigfollow
        import mictx
        own = own_mic_db(x, rate)
        mode = mic.follow.get_vfo()[1]
        if mode not in rigfollow.VOICE_MAP:
            raise ValueError(f"USB, LSB or FM only (the VFO is {mode})")
        with mic.lock:
            if mic.tuning:
                raise ValueError("TUNE is on")
            if not mic.armed:
                mic.arm(True)           # the radio goes to DIG / PKT; ValueError when it cannot (no card, CW TX)
                self.armed_me = True
                mic.dvk_armed = True
            rin = mic.capture_rate()
            if rate != rin:
                from math import gcd
                from scipy.signal import resample_poly
                g = gcd(rin, rate)
                x = resample_poly(x, rin // g, rate // g)
            self.mic_was = mic.mic_name
            mic.stop()
            mic.mic_name = it.get("mic", "")   # the EQ of the microphone it was recorded with
            mic.dvk_mic_db, mic.tone = own, False
            c = mic.cfg if own is None else dict(mic.cfg, mic_db=own)
            mic.dvk_level = mictx.settle(x, rin, c, (c.get("eq") or {}).get(mic.mic_name), "FM" if mode == "FM" else "USB") if c.get("auto_level") else None
        pcm = (np.clip(x / mictx.HEADROOM, -1, 1) * 32767).astype("<i2")
        self.error, self.stop_flag, self.playing, self.on_air = "", False, True, False
        self.mode = mode.lower()        # the page's monitor plays the message as this mode's receiver hears it
        self.left_s = round(len(pcm) / rin, 1)
        self.thread = threading.Thread(target=self._run, args=(pcm, rin), name="dvk", daemon=True)
        self.thread.start()
        return it

    def _run(self, pcm, rate):
        mic, f = self.mic, self.mic.follow
        n, i, t0, keyed_at = int(rate * BLOCK_S), 0, self.clock(), None
        try:
            while not self.stop_flag:
                on = f.tx_req and f.transmitting()
                if keyed_at is None:
                    if on:
                        keyed_at = self.clock()
                    elif self.clock() - t0 > KEY_WAIT_S:
                        raise ValueError("the radio was not keyed")
                    self.sleep(0.02)
                    continue
                if not on:
                    break               # released (DVK, PTT, SPACE) or ended by the radio side (time limit, band)
                if self.clock() - keyed_at < TX_DELAY_S:
                    self.sleep(0.02)
                    continue
                buf = mic.queued_s()
                if i >= len(pcm):
                    if self.mode == "freedv":
                        mic.release()   # the encoder sends the rest and the end of the over, then PTT goes off
                        break
                    if buf <= 0.01:
                        self.sleep(TAIL_S)
                        break
                    self.sleep(0.02)
                    continue
                if buf < AHEAD_S:
                    self.on_air = True  # the page's monitor starts with the voice
                    mic.audio(pcm[i:i + n].tobytes(), rate)
                    i += n
                    self.left_s = round(max(0, len(pcm) - i) / rate + buf, 1)
                else:
                    self.sleep(0.02)
        except Exception as e:  # noqa: BLE001  the mode (AM, CW), the card: shown on the page
            self.error = str(e)
        finally:
            self.playing, self.left_s, self.on_air = False, 0.0, False

    def stop(self):
        """Ends the message (DVK, PTT or SPACE on the page): the voice stops at once, MIC as it was before."""
        self.stop_flag = True
        t = self.thread
        if t is not None and t is not threading.current_thread():
            t.join(1.0)
        self.thread = None
        mic = self.mic
        with mic.lock:
            mic.stop()
            mic.dvk_mic_db = mic.dvk_level = None
            if self.mic_was is not None:
                mic.mic_name, self.mic_was = self.mic_was, None
            if self.armed_me:
                self.armed_me = False
                mic.dvk_armed = False
                if mic.armed:
                    mic.arm(False)
        self.playing = self.on_air = False

    def status(self):
        d = self.load()
        d.update(playing=self.playing, on_air=self.on_air, mode=self.mode, left_s=self.left_s, error=self.error,
                 max_s=MAX_S, max_items=MAX_ITEMS)
        return d


def register(app, dvk, same_host):
    """/api/dvk: GET the list and state; POST {cmd: play | stop | set | edit | delete, ...}.
    /api/dvk/rec?rate=N&name=…&mic=…: POST a recording (16-bit). /api/dvk/play?id=…&what=mic|am|usb|lsb|fm: WAV."""

    def refused():
        return jsonify({"error": "accepted only from this RADIMCOM page"}), 403

    @app.route("/api/dvk", methods=["GET", "POST"])
    def api_dvk():
        if request.method == "POST":
            if not same_host(request):
                return refused()
            body = request.get_json(force=True, silent=True) or {}
            try:
                if body.get("cmd") == "play":
                    dvk.play()
                elif body.get("cmd") == "stop":
                    dvk.stop()
                else:
                    dvk.edit(body)
            except (ValueError, LookupError, OSError, RuntimeError) as e:
                return jsonify({"error": str(e)}), 400
        return jsonify(dvk.status())

    @app.route("/api/dvk/rec", methods=["POST"])
    def api_dvk_rec():
        if not same_host(request):
            return refused()
        a = request.args
        try:
            iid = dvk.add(request.get_data(), int(a.get("rate", 0)), a.get("name", ""), a.get("mic", ""))
        except (ValueError, TypeError, OSError) as e:
            return jsonify({"error": str(e)}), 400
        return jsonify(dict(dvk.status(), new=iid))

    @app.route("/api/dvk/play")
    def api_dvk_play():
        what = request.args.get("what", "mic")
        if what not in WHAT:
            return jsonify({"error": "what = " + ", ".join(WHAT)}), 400
        try:
            wav = dvk.preview(request.args.get("id", ""), what)
        except (LookupError, OSError, ValueError) as e:
            return jsonify({"error": str(e)}), 404
        return Response(wav, mimetype="audio/wav", headers={"Cache-Control": "no-store"})
