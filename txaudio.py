"""Sound card output for transmitting through a radio's data/mic input: Player plays a whole transmission (FT8 tones,
ft8qso.py), Stream plays live audio as it comes (the processed microphone of MIC TX, mictx.py), BlockStream plays
audio known in advance on a card kept open (CW TX, cwtx.py); and a short capture helper.

Devices are chosen by (part of) their name, never by index: indexes change when a USB device comes or goes. The same
card is offered by several Windows APIs; WASAPI is preferred (shared mode, the card's own rate, usually 48 kHz), then
DirectSound, then MME (MME cuts names to 31 characters).

A transmission is played by its own thread in 2048-frame blocks, so stop() ends it within ~45 ms; the start can be
scheduled to a time (the FT8 slot). Mono audio goes to both channels of a stereo device (WSJT-X "Both").

Cost: nothing runs between transmissions; while playing, one thread copies blocks (well under 1 % of a core).
"""
import threading
import time

import numpy as np

import txmon

API_ORDER = ("Windows WASAPI", "Windows DirectSound", "MME")
BLOCK = 2048
# Outputs that are no card of their own: the Windows default output (whatever it is now) and Remote Desktop's
# "Remote Audio" (the PC connected over RDP, while the session brings the sound there the real cards are hidden).
# Chosen as the radio's output they send the transmit audio somewhere else than the radio.
NOT_A_CARD = ("remote audio", "primary sound driver", "microsoft sound mapper")


def is_card(name):
    """False for the outputs of NOT_A_CARD."""
    n = str(name or "").lower()
    return not any(n.startswith(x) for x in NOT_A_CARD)

# The modulation meter of the VFO window (TX row): the peak of the audio going to the radio, from whichever player or
# stream plays it. One max(abs) per block, only while something plays.
METER_HOLD_S = 0.3              # a peak is held this long, then the next block's peak replaces it
METER_IDLE_S = 0.5              # no block for this long: no level (nothing is being sent)
_meter = {"peak": 0.0, "held": 0.0, "at": 0.0, "src": None}


def _measure(x, rate, src=None):
    """One block given to the card by the player / stream src."""
    p, now, m = float(np.max(np.abs(x))) if len(x) else 0.0, time.monotonic(), _meter
    if p == 0.0 and src is not m["src"] and now - m["at"] < METER_IDLE_S:
        return      # MIC armed plays silence while another player sends: cut into its audio it looked like splatter
    m["src"] = src
    if p >= m["peak"] or now - m["held"] > METER_HOLD_S:
        m["peak"], m["held"] = p, now
    m["at"] = now
    t = _tail
    if now - t["want"] < SPEC_WANT_S:          # the last samples, only while the AF FFT of the page asks for them
        t["x"], t["rate"] = np.concatenate((t["x"], x))[-SPEC_N:], rate
    txmon.feed(x, rate)                         # TX MON: kept only while a page listens


def level():
    """dBFS peak of the audio sent to the radio in the last moment, None while nothing is being sent."""
    m = _meter
    if time.monotonic() - m["at"] > METER_IDLE_S:
        return None
    return round(max(-60.0, 20 * np.log10(max(m["peak"], 1e-6))), 1)


# The AF FFT of the page (AFFT key, static/afset.js) while transmitting: the spectrum of the audio going to the radio
# (after the processing of MIC TX, the FT8 tones, TUNE). The players keep the last SPEC_N samples only while the page has
# asked within SPEC_WANT_S; one FFT per request (~10 per second while the AF FFT is open in TX). Cost: well under 0.1 %
# of a core in TX with the AF FFT open, nothing otherwise; ~16 KB.
SPEC_N = 2048
SPEC_WANT_S = 2.0
SPEC_TOP_HZ = 4000.0
_tail = {"x": np.zeros(0, np.float32), "rate": 48000, "want": 0.0}
_hann = np.hanning(SPEC_N).astype(np.float32)


def spectrum():
    """{bin_hz, db: [dBFS from 0 Hz to SPEC_TOP_HZ]} of the audio sent to the radio now (a full-scale sine = 0 dB),
    None while nothing is sent (or the samples are not there yet)."""
    t = _tail
    t["want"] = time.monotonic()
    x = t["x"]
    if level() is None or len(x) < SPEC_N:
        return None
    mag = np.abs(np.fft.rfft(x * _hann)) / (SPEC_N / 4)      # Hann: a sine of amplitude A -> A
    bin_hz = t["rate"] / SPEC_N
    n = min(len(mag), int(SPEC_TOP_HZ / bin_hz) + 2)
    return {"bin_hz": bin_hz, "db": np.round(20 * np.log10(mag[:n] + 1e-9), 1).tolist()}


def register(app):
    """GET /api/txfft: spectrum() of the VFO that transmits, {"db": null} while nothing is sent."""
    from flask import jsonify

    @app.route("/api/txfft")
    def api_txfft():
        return jsonify(spectrum() or {"db": None})


def _pyaudio():
    import pyaudio
    if not hasattr(pyaudio, "PyAudio"):
        raise RuntimeError("PyAudio is not installed (only the stub of ft8.py)")
    return pyaudio


def devices(kind="output"):
    """[{index, name, api, channels, rate}] of all devices with outputs (kind="output") or inputs ("input")."""
    pa = _pyaudio().PyAudio()
    try:
        out = []
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            ch = d["maxOutputChannels"] if kind == "output" else d["maxInputChannels"]
            if ch > 0:
                out.append({"index": i, "name": d["name"], "api": pa.get_host_api_info_by_index(d["hostApi"])["name"],
                            "channels": int(ch), "rate": int(d["defaultSampleRate"])})
        return out
    finally:
        pa.terminate()


def find(name, kind="output"):
    """The device whose name contains `name` (case ignored), from the most preferred API; LookupError if none."""
    key = name.lower()
    cand = [d for d in devices(kind)
            if key in d["name"].lower() or (d["api"] == "MME" and d["name"].lower() in key and len(d["name"]) >= 31)]
    if not cand:
        raise LookupError(f"no {kind} device named like '{name}'")
    rank = {a: i for i, a in enumerate(API_ORDER)}
    return min(cand, key=lambda d: rank.get(d["api"], len(API_ORDER)))


class Player:
    """Plays mono float32 audio (±1) on one output device. gain_db scales it (the radio's ALC should not act: on the
    FT-897 the DIG level is set so that the ALC meter stays low)."""

    def __init__(self, device_name, gain_db=0.0):
        self.device = find(device_name, "output")
        self.rate = self.device["rate"]
        self.channels = min(2, self.device["channels"])
        self.gain_db = gain_db
        self._thread = None
        self._stop = threading.Event()
        self.last_error = ""
        self.last_end = ""          # "done", "stopped" or "error: ..."
        self.pos = 0                # samples of the current audio written to the card so far
        self.trim_db = 0.0          # moves the level while it plays (TUNE, txauto.py), 0 again with the next play()
        self._swap = None           # (audio, frames) to go on with from pos (replace)

    @property
    def playing(self):
        return self._thread is not None and self._thread.is_alive()

    def play(self, audio, start_at=None, on_done=None):
        """Starts playing (at UNIX time start_at, or now). on_done(reason) runs in the player thread at the end."""
        if self.playing and self._stop.is_set():
            self._thread.join(1.0)          # stopped a moment ago: its stream is still closing
        if self.playing:
            raise RuntimeError("already playing")
        audio = self._scaled(audio)
        self._stop.clear()
        self.pos, self._swap, self.trim_db = 0, None, 0.0
        self._thread = threading.Thread(target=self._run, args=(audio, start_at, on_done), name="txaudio", daemon=True)
        self._thread.start()

    def _scaled(self, audio):
        audio = np.asarray(audio, np.float32) * np.float32(10 ** (self.gain_db / 20))
        np.clip(audio, -1.0, 1.0, out=audio)
        return audio

    def _frames(self, audio):
        return np.repeat(audio[:, None], self.channels, axis=1) if self.channels > 1 else audio[:, None]

    def replace(self, audio):
        """Goes on with `audio` (the same length and timing as the one playing) from the next block on, without a gap:
        the stream and PTT stay. The caller makes it equal to the old one up to past pos (ft8tx.Sender.swap)."""
        audio = self._scaled(audio)
        self._swap = (audio, self._frames(audio))

    def stop(self, wait=True):
        self._stop.set()
        if wait and self._thread is not None:
            self._thread.join(2.0)

    def _run(self, audio, start_at, on_done):
        reason = "done"
        pa = stream = None
        try:
            pyaudio = _pyaudio()
            pa = pyaudio.PyAudio()
            stream = pa.open(format=pyaudio.paFloat32, channels=self.channels, rate=self.rate, output=True,
                             output_device_index=self.device["index"], frames_per_buffer=BLOCK)
            if start_at is not None:
                while not self._stop.is_set():
                    left = start_at - time.time()
                    if left <= 0:
                        break
                    self._stop.wait(min(left, 0.05))
            frames = self._frames(audio)
            g_was = 1.0
            for i in range(0, len(frames), BLOCK):
                if self._stop.is_set():
                    reason = "stopped"
                    break
                if self._swap is not None:      # a late decode changed the message (replace)
                    (audio, frames), self._swap = self._swap, None
                x, y = audio[i:i + BLOCK], frames[i:i + BLOCK]
                g = 10 ** (self.trim_db / 20)
                if g != 1.0 or g_was != 1.0:
                    k = np.linspace(g_was, g, len(x), dtype=np.float32)       # over one block: no click
                    x, y, g_was = np.clip(x * k, -1.0, 1.0), np.clip(y * k[:, None], -1.0, 1.0), g
                _measure(x, self.rate, self)
                stream.write(np.ascontiguousarray(y).tobytes())
                self.pos = i + BLOCK
        except Exception as e:  # noqa: BLE001
            reason = f"error: {e}"
            self.last_error = str(e)
        finally:
            try:
                if stream is not None:
                    stream.stop_stream()
                    stream.close()
            finally:
                if pa is not None:
                    pa.terminate()
            self.last_end = reason
            if on_done:
                on_done(reason)


class Stream:
    """Live mono audio to one output device (MIC TX): write() float32 blocks at the device's rate as they come; a
    callback stream plays them after a jitter buffer of prefill_s. When the buffer runs dry it plays silence and waits
    for prefill_s again; more than max_s waiting drops the oldest (the delay never grows past it). gain_db scales it."""
    FRAMES = 480                # 10 ms at 48 kHz per callback
    FADE_S = 0.005              # the sound begins, ends, is cut and changes its level with this ramp: no click, no splatter

    def __init__(self, device_name, gain_db=0.0, prefill_s=0.12, max_s=0.5):
        self.device = find(device_name, "output")
        self.rate = self.device["rate"]
        self.channels = min(2, self.device["channels"])
        self.gain = np.float32(10 ** (gain_db / 20))
        self.prefill, self.max = int(prefill_s * self.rate), int(max_s * self.rate)
        self.buf = np.zeros(0, np.float32)
        self.priming = True
        self.fade = max(1, int(self.FADE_S * self.rate))
        self.up = 0.5 - 0.5 * np.cos(np.pi * np.arange(self.fade, dtype=np.float32) / self.fade)
        self.g_was = self.gain      # the gain of the last sample written
        self.join = False           # splice(): the next sound begins with the ramp
        self.underruns = 0
        self.lock = threading.Lock()
        self.pa = self.stream = None

    def start(self):
        pyaudio = _pyaudio()
        self._continue = pyaudio.paContinue
        self.pa = pyaudio.PyAudio()
        try:
            self.stream = self.pa.open(format=pyaudio.paFloat32, channels=self.channels, rate=self.rate, output=True,
                                       output_device_index=self.device["index"], frames_per_buffer=self.FRAMES,
                                       stream_callback=self._cb)
        except Exception:
            self.pa.terminate()
            self.pa = None
            raise
        return self

    def write(self, x):
        x, g = np.asarray(x, np.float32), self.gain
        if g != self.g_was and len(self.buf) and len(x) >= self.fade:      # the level was moved while it plays
            k = np.full(len(x), g, np.float32)
            k[:self.fade] = self.g_was + (g - self.g_was) * self.up
        else:
            k = g
        self.g_was = g
        if self.join and len(x) >= self.fade:
            self.join, x = False, x.copy()
            x[:self.fade] *= self.up
        x = np.clip(x * k, -1.0, 1.0)
        with self.lock:
            self.buf = np.concatenate((self.buf, x))
            if len(self.buf) > self.max:
                old, self.buf = self.buf, self.buf[-self.prefill:].copy()
                if len(self.buf) >= self.fade:
                    self.buf[:self.fade] = old[:self.fade] * (1 - self.up) + self.buf[:self.fade] * self.up

    def buffered_s(self):
        return len(self.buf) / self.rate

    def splice(self):
        """What is written next does not continue the last sound (a new processing chain): 5 ms down, 5 ms up."""
        with self.lock:
            if len(self.buf) >= self.fade:
                self.buf = self.buf.copy()
                self.buf[-self.fade:] *= self.up[::-1]
                self.join = True

    def take(self, n):
        """The next n samples for the card (silence while priming or dry). A buffer that runs out within FADE_S after
        them ends here: the fade is made of the sound itself, so nothing is left for a click."""
        with self.lock:
            if self.priming and len(self.buf) < self.prefill:
                return np.zeros(n, np.float32)
            if self.priming and len(self.buf) >= self.fade:
                self.buf = self.buf.copy()
                self.buf[:self.fade] *= self.up
            self.priming = False
            out = self.buf[:n]
            if len(self.buf) >= n + self.fade:
                self.buf = self.buf[n:]
                return out
            self.priming = True
            self.underruns += 1
            self.buf = self.buf[:0]
            y = np.zeros(n, np.float32)
            y[:len(out)] = out
            m = min(self.fade, len(out))
            if m:
                y[len(out) - m:len(out)] *= self.up[::-1][-m:]
            return y

    def _cb(self, in_data, frame_count, time_info, status):
        x = self.take(frame_count)
        _measure(x, self.rate, self)
        if self.channels > 1:
            x = np.repeat(x[:, None], self.channels, axis=1)
        return x.tobytes(), self._continue

    def close(self):
        try:
            if self.stream is not None:
                self.stream.stop_stream()
                self.stream.close()
        finally:
            self.stream = None
            if self.pa is not None:
                self.pa.terminate()
                self.pa = None


class BlockStream:
    """Mono audio known in advance to one output device, kept open between the texts (CW TX). play() runs in a thread of
    its own and does nothing but blocking writes of blocks made ready ahead (block()): the card holds latency_s of
    sound, so a busy server does not tear holes into it (a hole in a Morse dash makes another character of it). Keep
    numpy out of that loop: every larger operation gives the GIL away and waits for it again."""
    BLOCK = 4096                # frames per write; the card's buffer is two of them (~0.17 s at 48 kHz)

    def __init__(self, device_name, gain_db=0.0):
        self.device = find(device_name, "output")
        self.rate = self.device["rate"]
        self.channels = min(2, self.device["channels"])
        self.gain = np.float32(10 ** (gain_db / 20))
        self.latency_s = 0.0
        self.sent = 0               # blocks of the current play() given to the card
        self.error = ""
        self.pa = self.stream = None

    def start(self):
        pyaudio = _pyaudio()
        self.pa = pyaudio.PyAudio()
        try:
            self.stream = self.pa.open(format=pyaudio.paFloat32, channels=self.channels, rate=self.rate, output=True,
                                       output_device_index=self.device["index"], frames_per_buffer=self.BLOCK)
            self.latency_s = self.stream.get_output_latency()
        except Exception:
            self.close()
            raise
        return self

    def block(self, x):
        """Mono float32 samples -> a block for play()."""
        x = np.clip(np.asarray(x, np.float32) * self.gain, -1.0, 1.0)
        return np.repeat(x, self.channels).tobytes()

    def play(self, queue, stop, fall_s):
        """Writes the blocks of the deque `queue` until a None in it; stop (an Event): the next block falls to silence
        within fall_s and nothing follows. An error is left in self.error."""
        self.sent, self.error = 0, ""
        try:
            while True:
                if not queue:
                    time.sleep(0.002)
                    continue
                b = queue.popleft()
                if b is None:
                    return
                if stop.is_set():
                    y = np.frombuffer(b, np.float32).reshape(-1, self.channels).copy()
                    n = min(len(y), int(fall_s * self.rate))
                    y[:n] *= (0.5 + 0.5 * np.cos(np.pi * np.arange(n) / n)).astype(np.float32)[:, None]
                    y[n:] = 0
                    self.stream.write(y.tobytes())
                    return
                self.stream.write(b)
                self.sent += 1
        except Exception as e:  # noqa: BLE001  the card went away
            self.error = str(e) or type(e).__name__

    def measure(self, x):
        """The level meter, AF FFT and TX MON for a block that was sent (mono, before the gain); not from play()."""
        _measure(np.clip(x * self.gain, -1.0, 1.0), self.rate, self)

    def close(self):
        try:
            if self.stream is not None:
                self.stream.stop_stream()
                self.stream.close()
        finally:
            self.stream = None
            if self.pa is not None:
                self.pa.terminate()
                self.pa = None


def record(device_name, seconds, rate=None, start_event=None):
    """Mono float32 capture of `seconds` from an input device (for tests and the future microphone path);
    returns (audio, rate). start_event is set once the stream runs."""
    pyaudio = _pyaudio()
    dev = find(device_name, "input")
    rate = rate or dev["rate"]
    ch = min(2, dev["channels"])
    pa = pyaudio.PyAudio()
    try:
        stream = pa.open(format=pyaudio.paFloat32, channels=ch, rate=rate, input=True,
                         input_device_index=dev["index"], frames_per_buffer=BLOCK)
        if start_event is not None:
            start_event.set()
        chunks, n = [], int(seconds * rate)
        got = 0
        while got < n:
            data = np.frombuffer(stream.read(BLOCK, exception_on_overflow=False), np.float32)
            chunks.append(data.reshape(-1, ch).mean(axis=1))
            got += len(chunks[-1])
        stream.stop_stream()
        stream.close()
        return np.concatenate(chunks)[:n], rate
    finally:
        pa.terminate()
