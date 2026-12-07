"""RADIMCOM mobile: a light page (/m on the launcher's port) for a phone or a remote desktop browser.

One VFO at a time (switch with the keys or a swipe): frequency, step, mode, squelch, S-meter, a narrow waterfall and the
audio, at about 1/10 of the data of the full page:
  - waterfall: the rows of the VFO (its zoom section) cut to BINS points (max of the neighbours, a narrow carrier stays)
    and to ROW_S (max of the rows in between): 256 bytes 8 times a second, about 22 kbit/s with base64
  - audio: mono, decimated to about 16 kHz (WFM about 32 kHz) with a short FIR, instead of 16-bit stereo at the full
    audio rate of the VFO (about 1 Mbit/s), as one MP3 stream (32 kHz, 320 kbit/s) for an <audio> element: the same
    sound with the screen on and off (a phone goes on playing an <audio> in the background, it stops a fetch() stream
    there), about 1 s late (started from a backlog: Chrome on Android needs a 32 kB block before it plays)

The work is done once per VFO and shared by all mobile clients (MobileFeed); the feed hangs on the Hub of the VFO only
while a mobile client is connected, so with none it costs nothing.

The launcher serves the page and forwards /m/v/<VFO>/<path> to the port of that VFO (register_launcher): one port for
everything, ready for a tunnel (Tailscale, later Cloudflare).
"""
import base64
import json
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
from flask import Response, jsonify, request, send_from_directory

BINS = 256              # waterfall points sent to the phone
ROW_S = 0.125           # one waterfall row each 125 ms (8 rows/s)
METER_S = 0.2           # S-meter at most 5 times a second
AUDIO_HZ = 16000        # target audio rate (NFM / AM / SSB / CW ...)
AUDIO_WFM_HZ = 32000    # WFM
FIR_TAPS = 31
KEEPALIVE_S = 5.0       # SSE comment while nothing comes (the proxy and tunnels keep the link)
# the keys of the VFO state the page needs (the whole state is large and changes often)
STATUS_KEYS = ("status", "tune_hz", "center_hz", "mode", "bandwidth", "squelch", "smeter", "sample_rate", "range",
               "out_of_band", "zoom", "vfo", "error")
# what the launcher forwards to a VFO (nothing else of the VFO is reachable through /m)
PROXY_PATHS = ("api/m/events", "api/m/mp3", "api/set")


def _lowpass(cut):
    """Windowed-sinc low pass, cut = cutoff / input rate."""
    n = np.arange(FIR_TAPS) - (FIR_TAPS - 1) / 2
    h = np.sinc(2 * cut * n) * np.hamming(FIR_TAPS)
    return (h / h.sum()).astype(np.float32)


class _Tap:
    """Stands in the Hub's list of client queues (Hub._put calls put_nowait); passes each item to fn at once."""

    def __init__(self, fn):
        self.fn = fn
        self.skip = set()

    def put_nowait(self, item):
        try:
            self.fn(item)
        except Exception as e:          # never break the DSP thread that feeds the Hub
            print(f"mobile: {e!r}")

    def get_nowait(self):
        raise queue.Empty


def _offer(qs, item):
    """Hand item to each client; a slow one loses its oldest item (the delay does not grow)."""
    for q in qs:
        try:
            q.put_nowait(item)
        except queue.Full:
            try:
                q.get_nowait()
                q.put_nowait(item)
            except (queue.Empty, queue.Full):
                pass


class MobileFeed:
    """The mobile streams of one VFO, made once and shared by its mobile clients."""

    def __init__(self, hub, state_fn):
        self.hub, self.state_fn = hub, state_fn
        self.lock = threading.Lock()
        self.ev_clients, self.mp3_clients = [], []
        self.ev_tap, self.au_tap = _Tap(self._on_event), _Tap(self._on_audio)
        self.mp3 = Mp3Stream()
        self.row, self.row_c, self.row_span, self.row_t = None, 0.0, 0.0, 0.0
        self.meter_t = 0.0
        self.mode, self.rate = None, 0.0               # from the status of the VFO (status())
        self._reset_audio(None, None)

    # ----- clients -----
    def _join(self, clients, tap, hub_list, maxsize):
        """A client queue; the tap hangs on the Hub from the first client."""
        q = queue.Queue(maxsize=maxsize)
        with self.lock:
            clients.append(q)
            first = len(clients) == 1
        if first:
            with self.hub.lock:
                if tap not in hub_list:
                    hub_list.append(tap)
        return q

    def _leave(self, clients, tap, hub_list, q):
        with self.lock:
            if q in clients:
                clients.remove(q)
            last = not clients
        if last:
            with self.hub.lock:
                if tap in hub_list:
                    hub_list.remove(tap)

    def status(self, st=None):
        st = st if st is not None else self.state_fn()
        out = {k: st.get(k) for k in STATUS_KEYS if k in st}
        bw = st.get("bandwidth")
        if isinstance(bw, dict):
            out["bandwidth"] = bw.get(st.get("mode"))
        self.mode = st.get("mode", self.mode)
        self.rate = float(st.get("audio_rate") or self.rate or 0)
        out["m_rate"] = self._out_rate()                # the page opens the audio again when it changes
        return out

    def _out_rate(self):
        rate = self.rate or AUDIO_HZ
        target = AUDIO_WFM_HZ if self.mode == "WFM" else AUDIO_HZ
        return int(round(rate / max(1, int(round(rate / target)))))

    # ----- events (Hub SSE: status, meter, wf) -----
    def _on_event(self, item):
        kind, data = item
        now = time.monotonic()
        if kind == "wf":
            d = json.loads(data)
            raw = np.frombuffer(base64.b64decode(d["row"]), np.uint8)
            n = max(1, int(d.get("n", 1)))
            pts = raw.size // n
            if pts < BINS or pts % BINS:
                return
            row = raw[:n * pts].reshape(n, BINS, pts // BINS).max(axis=(0, 2))
            if self.row is None or d["c"] != self.row_c or d["span"] != self.row_span:
                self.row = row                              # retuned / zoomed: the old rows are not mixed in
                self.row_c, self.row_span = d["c"], d["span"]
            else:
                np.maximum(self.row, row, out=self.row)
            if now - self.row_t >= ROW_S:
                self.row_t = now
                msg = json.dumps({"c": self.row_c, "span": self.row_span,
                                  "row": base64.b64encode(self.row.tobytes()).decode()})
                self.row = None
                self._send_ev("wf", msg)
        elif kind == "meter":
            if now - self.meter_t >= METER_S:
                self.meter_t = now
                self._send_ev("meter", data)
        elif kind == "status":
            self._send_ev("status", json.dumps(self.status(json.loads(data))))

    def _send_ev(self, kind, msg):
        with self.lock:
            qs = list(self.ev_clients)
        _offer(qs, (kind, msg))

    def events(self):
        q = self._join(self.ev_clients, self.ev_tap, self.hub.events, 40)

        def gen():
            try:
                yield "retry: 2000\n\n"
                yield f"event: status\ndata: {json.dumps(self.status())}\n\n"
                while True:
                    try:
                        kind, msg = q.get(timeout=KEEPALIVE_S)
                        yield f"event: {kind}\ndata: {msg}\n\n"
                    except queue.Empty:
                        yield ": ping\n\n"
            finally:
                self._leave(self.ev_clients, self.ev_tap, self.hub.events, q)

        return Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ----- audio (Hub: 16-bit stereo PCM at the audio rate of the VFO) -----
    def _reset_audio(self, rate, mode):
        self.in_rate, self.in_mode = rate, mode
        if rate is None:
            self.factor, self.taps, self.hist = 1, None, None
            return
        target = AUDIO_WFM_HZ if mode == "WFM" else AUDIO_HZ
        self.factor = max(1, int(round(rate / target)))
        self.taps = _lowpass(0.45 / self.factor) if self.factor > 1 else None
        self.hist = np.zeros(FIR_TAPS - 1, np.float32)
        self.phase = 0

    def _on_audio(self, pcm):
        if not self.rate:
            self.status()                               # first block: mode and audio rate of the VFO
        if self.rate != self.in_rate or self.mode != self.in_mode:
            self._reset_audio(self.rate, self.mode)
        x = np.frombuffer(pcm, "<i2").astype(np.float32).reshape(-1, 2).mean(axis=1) / 32768.0
        if self.taps is not None:
            buf = np.concatenate((self.hist, x))
            y = np.convolve(buf, self.taps, "valid")       # len(x) points
            self.hist = buf[-(FIR_TAPS - 1):]
            out = y[self.phase::self.factor]
            self.phase = (self.phase - len(y)) % self.factor
        else:
            out = x
        if not out.size:
            return
        self._send_audio(int(round(self.in_rate / self.factor)), out)

    def _send_audio(self, rate, out):
        """One block of mobile audio (float -1..1 at rate) into the MP3 stream of the phones."""
        with self.lock:
            mp = list(self.mp3_clients)
        b = self.mp3.encode(rate, out)
        if b:
            _offer(mp, b)

    def out_rate(self):
        """The rate of the mobile audio for the current mode and audio rate of the VFO."""
        return self.status()["m_rate"]

    def audio_mp3(self):
        """The audio of the page: an MP3 stream for an <audio> element, which a phone browser goes on playing with the
        screen off. Chrome on Android gives the decoder the stream in 32 kB blocks only, so it starts with the backlog
        (the last MP3_BACK_BYTES, about 1 s) at once. The MP3 is always 32 kHz: a change of the audio rate (WFM) goes on
        in the same stream."""
        self.status()
        q = self._join(self.mp3_clients, self.au_tap, self.hub.audio, 64)
        back = self.mp3.backlog()

        def gen():
            try:
                if back:
                    yield back
                while True:
                    try:
                        yield q.get(timeout=SILENCE_S)
                    except queue.Empty:
                        b = self.mp3.silence(self.out_rate())   # no audio (a decoder mutes the VFO): the stream goes on
                        if b:
                            yield b
            finally:
                self._leave(self.mp3_clients, self.au_tap, self.hub.audio, q)
                with self.lock:
                    idle = not self.mp3_clients
                if idle:
                    self.mp3.reset()                    # no phone listens: no encoder, no backlog

        return Response(gen(), mimetype="audio/mpeg", headers={"Cache-Control": "no-cache, no-store"})


SILENCE_S = 1.0
MP3_RATE = 32000        # the MP3 is always 32 kHz (MPEG-1): the audio rate of the VFO may change inside one stream
MP3_KBPS = 320          # near lossless for radio audio; Chrome's 32 kB block = 0.8 s
MP3_BACK_BYTES = 64000  # backlog sent at the start (1.6 s): Chrome on Android starts at once only with about 1.7 s in
                        # its buffer (it waited for more with 1 s), so the delay is the same and PLAY is quicker


class Mp3Stream:
    """One LAME encoder per VFO, running while a phone listens (lameenc, as the recorder), with the last
    MP3_BACK_BYTES of its output kept for a new listener."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            self.enc, self.rate, self.chunks, self.size = None, None, [], 0

    def encode(self, rate, x):
        try:
            import lameenc
        except ImportError:
            return b""
        with self.lock:
            if self.enc is None or rate != self.rate:
                # a new input rate (WFM <-> other): a new encoder, its frames go on in the same 32 kHz stream
                self.enc = lameenc.Encoder()
                self.enc.set_bit_rate(MP3_KBPS)
                self.enc.set_in_sample_rate(rate)
                self.enc.set_out_sample_rate(MP3_RATE)
                self.enc.set_channels(1)
                self.enc.set_quality(2)             # 2 = best
                self.rate = rate
            b = bytes(self.enc.encode(np.clip(np.round(x * 32767), -32767, 32767).astype("<i2").tobytes()))
            if b:
                self.chunks.append(b)
                self.size += len(b)
                while self.size - len(self.chunks[0]) >= MP3_BACK_BYTES:
                    self.size -= len(self.chunks.pop(0))
            return b

    def backlog(self):
        """The kept MP3 from the start of a frame (the oldest chunk may begin inside one): MPEG-1, 32 kHz."""
        with self.lock:
            b = b"".join(self.chunks)
        i = min((k for k in (b.find(s) for s in (b"\xff\xfb", b"\xff\xfa")) if k >= 0), default=-1)
        return b[i:] if i >= 0 else b""

    def silence(self, rate):
        return self.encode(rate, np.zeros(int(rate * SILENCE_S), np.float32))


def register(app, hub, state_fn):
    """VFO process: /api/m/events (SSE: status, meter, waterfall), /api/m/mp3 (the audio)."""
    feed = MobileFeed(hub, state_fn)
    app.add_url_rule("/api/m/events", "m_events", feed.events)
    app.add_url_rule("/api/m/mp3", "m_mp3", feed.audio_mp3)
    return feed


# ---------- launcher: the page and the forwarding to the VFOs ----------
def _forward(port, sub):
    url = f"http://127.0.0.1:{port}/{sub}"
    if request.query_string:
        url += "?" + request.query_string.decode("latin-1")
    body = request.get_data() if request.method == "POST" else None
    req = urllib.request.Request(url, data=body, method=request.method,
                                 headers={"Content-Type": request.headers.get("Content-Type", "application/json")})
    try:
        resp = urllib.request.urlopen(req, timeout=3 * KEEPALIVE_S + 5)
    except urllib.error.HTTPError as e:
        return Response(e.read(), e.code, mimetype=e.headers.get_content_type())
    except OSError as e:
        return jsonify({"error": f"VFO not reachable: {e}"}), 502
    if not sub.startswith("api/m/"):
        try:
            return Response(resp.read(), resp.status, mimetype=resp.headers.get_content_type())
        finally:
            resp.close()

    def gen():
        try:
            while True:
                b = resp.read1(65536)
                if not b:
                    break
                yield b
        except OSError:
            pass
        finally:
            resp.close()

    return Response(gen(), resp.status, mimetype=resp.headers.get_content_type(),
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def register_launcher(app, vfos_fn):
    """/m = the page, /m/v/<VFO>/<path> = forwarded to that VFO (only PROXY_PATHS)."""

    @app.route("/m")
    @app.route("/m/")
    def m_page():
        return send_from_directory(app.static_folder, "m.html")

    @app.route("/m/v/<name>/<path:sub>", methods=["GET", "POST"])
    def m_forward(name, sub):
        if sub not in PROXY_PATHS:
            return jsonify({"error": "not available on the mobile page"}), 404
        v = next((v for v in vfos_fn() if v["name"] == name), None)
        if v is None:
            return jsonify({"error": f"no VFO {urllib.parse.quote(name)}"}), 404
        return _forward(int(v["port"]), sub)
