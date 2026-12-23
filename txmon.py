"""TX MON: the audio going to the radio (FT8 tones, MIC TX, DVK, TUNE), back to the page to be heard while it is sent.

txaudio._measure() hands every block it sends to the card to feed(); it is kept only while a page has asked for it
within WANT_S (the TX MON key on), so nothing is done otherwise. The blocks are decimated to rate / DECIM (48 kHz ->
12 kHz: the voice and the FT8 tones lie under 3.5 kHz) and kept as 16-bit in a ring of KEEP_S; the page asks for the
samples after the last ones it got (GET /api/txmon?from=<seq>) and plays them (static/txmon.js).

LSB voice (MIC TX, DVK) goes to the radio's DIG input turned over (mictx.Inverter, a -> LSB_SHIFT_HZ - a); the
monitor turns it back, so it is heard as spoken. Whether it is LSB now: lsb_fn() of register().

Cost: nothing while TX MON is off or nothing is sent; while it is sent with TX MON on one slice + int16 per block and
~10 small requests a second (well under 0.5 % of a core), ~25 KB of ring.
"""
import threading
import time

import numpy as np

WANT_S = 1.0            # a page asked within this: the blocks are kept
KEEP_S = 1.0            # the ring keeps this much
SILENCE_S = 2.5         # silence kept after the last sound: the gaps of CW belong to it (a word gap at 5 WPM = 1.7 s)
DECIM = 4               # 48 kHz -> 12 kHz (44.1 -> 11.025)
FIRST_S = 0.15          # a page that comes in the middle of a transmission gets this much of the past first

_lock = threading.Lock()
_st = {"want": 0.0, "rate": 12000, "buf": np.zeros(0, np.int16), "seq": 0, "off": 0, "lsb": False, "inv": None,
       "at": 0.0, "quiet_s": float("inf")}
_lsb_fn = None


def feed(x, rate):
    """One block sent to the card (mono float32 ±1 at the card's rate). Called by txaudio for every block."""
    s = _st
    if time.monotonic() - s["want"] > WANT_S or not len(x):
        return                  # nobody listens
    s["quiet_s"] = 0.0 if np.any(x) else s["quiet_s"] + len(x) / rate
    if s["quiet_s"] > SILENCE_S:
        return                  # a long silence (MIC armed between overs: its stream plays zeros)
    with _lock:
        y = np.asarray(x[s["off"]::DECIM], np.float32)
        s["off"] = (s["off"] - len(x)) % DECIM            # where the next block's first kept sample lies
        out_rate = rate // DECIM
        if out_rate != s["rate"]:
            s["rate"], s["buf"], s["inv"] = out_rate, np.zeros(0, np.int16), None
        lsb = bool(_lsb_fn and _lsb_fn())
        if lsb:
            if s["inv"] is None or not s["lsb"]:
                import mictx            # only when LSB is monitored: mictx brings scipy's filters
                s["inv"] = mictx.Inverter(out_rate)       # reads LSB_SHIFT_HZ now (BW TEST may have changed it)
            y = s["inv"].process(y)
        s["lsb"] = lsb
        y = (np.clip(y, -1.0, 1.0) * 32767).astype(np.int16)
        s["buf"] = np.concatenate((s["buf"], y))[-int(KEEP_S * out_rate):]
        s["seq"] += len(y)
        s["at"] = time.monotonic()


def take(since):
    """(int16 samples after seq `since`, rate, seq after them). since < 0 or unknown: the last FIRST_S, if sent just now
    (not the end of an older transmission)."""
    s = _st
    now = s["want"] = time.monotonic()
    with _lock:
        buf, seq, rate = s["buf"], s["seq"], s["rate"]
        n = seq - since if 0 <= since <= seq else int(FIRST_S * rate) if now - s["at"] < FIRST_S else 0
        n = max(0, min(n, len(buf)))
        return (buf[len(buf) - n:] if n else buf[:0]), rate, seq


def register(app, lsb_fn=None):
    """GET /api/txmon?from=<seq>: the samples sent to the radio since seq, 16-bit little-endian mono; headers X-Rate,
    X-Seq (pass it as from next time). lsb_fn() -> True while the voice goes out as LSB (turned over for the radio)."""
    global _lsb_fn
    from flask import Response, request
    _lsb_fn = lsb_fn

    @app.route("/api/txmon")
    def api_txmon():
        try:
            since = int(request.args.get("from", -1))
        except ValueError:
            since = -1
        y, rate, seq = take(since)
        r = Response(y.astype("<i2").tobytes(), mimetype="application/octet-stream")
        r.headers["X-Rate"], r.headers["X-Seq"] = str(rate), str(seq)
        r.headers["Cache-Control"] = "no-store"
        r.headers["Access-Control-Expose-Headers"] = "X-Rate, X-Seq"
        return r
