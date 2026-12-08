"""Sound card output for transmitting through a radio's data/mic input: Player plays a whole transmission (FT8 tones,
ft8qso.py), Stream plays live audio as it comes (the processed microphone of MIC TX, mictx.py); and a short capture
helper.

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
_meter = {"peak": 0.0, "held": 0.0, "at": 0.0}


def _measure(x):
    p, now, m = float(np.max(np.abs(x))) if len(x) else 0.0, time.monotonic(), _meter
    if p >= m["peak"] or now - m["held"] > METER_HOLD_S:
        m["peak"], m["held"] = p, now
    m["at"] = now


def level():
    """dBFS peak of the audio sent to the radio in the last moment, None while nothing is being sent."""
    m = _meter
    if time.monotonic() - m["at"] > METER_IDLE_S:
        return None
    return round(max(-60.0, 20 * np.log10(max(m["peak"], 1e-6))), 1)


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
        self.pos, self._swap = 0, None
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
            for i in range(0, len(frames), BLOCK):
                if self._stop.is_set():
                    reason = "stopped"
                    break
                if self._swap is not None:      # a late decode changed the message (replace)
                    (audio, frames), self._swap = self._swap, None
                _measure(audio[i:i + BLOCK])
                stream.write(np.ascontiguousarray(frames[i:i + BLOCK]).tobytes())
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

    def __init__(self, device_name, gain_db=0.0, prefill_s=0.12, max_s=0.5):
        self.device = find(device_name, "output")
        self.rate = self.device["rate"]
        self.channels = min(2, self.device["channels"])
        self.gain = np.float32(10 ** (gain_db / 20))
        self.prefill, self.max = int(prefill_s * self.rate), int(max_s * self.rate)
        self.buf = np.zeros(0, np.float32)
        self.priming = True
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
        x = np.clip(np.asarray(x, np.float32) * self.gain, -1.0, 1.0)
        with self.lock:
            self.buf = np.concatenate((self.buf, x))
            if len(self.buf) > self.max:
                self.buf = self.buf[-self.prefill:]

    def buffered_s(self):
        return len(self.buf) / self.rate

    def take(self, n):
        """The next n samples for the card (silence while priming or dry)."""
        with self.lock:
            if self.priming and len(self.buf) < self.prefill:
                return np.zeros(n, np.float32)
            self.priming = False
            out = self.buf[:n]
            self.buf = self.buf[n:]
            if len(out) < n:
                self.priming = True
                self.underruns += 1
                out = np.concatenate((out, np.zeros(n - len(out), np.float32)))
            return out

    def _cb(self, in_data, frame_count, time_info, status):
        x = self.take(frame_count)
        _measure(x)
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
