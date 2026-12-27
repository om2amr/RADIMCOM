"""FREEDV mode, the transmitting side: MIC TX (mictx.py) sends the operator's voice as FreeDV (RADE V2 or V1).

    voice (mictx.build "FREEDV": the microphone's EQ, MIC NR, Mic gain, limiter; no compressor and no clipper, the
    vocoder wants a natural voice) -> 16 kHz -> freedv_rx.exe --tx (installer\\freedv_rx.cpp) -> 8 kHz signal around
    1500 Hz -> the card's rate -> the FT-897 in DIG (USER-U) on the VFO's frequency

One process per over (it starts in ~50 ms); nothing runs otherwise. At the end of the input it adds the "end of over"
mark, so PTT is released only after that (mictx.MicTx.finish, at most TAIL_MAX_S later).

Version: the one chosen in the FREEDV tab; with AUTO the one of the last station heard on this frequency (within
REPLY_S), otherwise V2. V1 goes out in LSB below 10 MHz as its custom is: the spectrum is turned over by the program, the
radio stays in DIG on the same frequency.
"""
import os
import queue
import subprocess
import threading
import time

import numpy as np

import freedv
from drm import PolyResampler

SCALE = 0.75              # the program's envelope peak (~1.05) -> mictx.TONE_PEAK, so its PEP is that of TONE
PAD_S = 0.15              # silence before the first block: the modem's output comes in blocks of 40 ms (V1 120 ms)
TAIL_MAX_S = 2.5          # the end of the over takes 0.4-0.7 s; after this PTT is released whatever happens
REPLY_S = 600.0
REPLY_HZ = 1000
V1_CALL_MAX = 8           # characters of the callsign V1 can carry


class Encoder:
    """One over: feed() the voice at `rate`, write(samples at `rate`) gets the signal from its own thread."""

    def __init__(self, ver, lsb, call, rate, write, popen=subprocess.Popen):
        self.ver, self.call, self.rate, self.write = ver, call, rate, write
        self.fed_s = self.out_s = 0.0
        self.error = ""
        self.done = threading.Event()        # the whole signal is out (or the program ended)
        self.q = queue.Queue(maxsize=200)
        self.aborted = False
        self.to16 = PolyResampler(rate, freedv.VOICE_RATE)
        self.to_rate = PolyResampler(freedv.MODEM_RATE, rate)
        cmd = [freedv.EXE, "--tx", str(ver), "--call", call] + (["--v1-lsb"] if ver == 1 and lsb else [])
        self.proc = popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for target, name in ((self._writer, "in"), (self._reader, "out")):
            threading.Thread(target=target, name=f"freedv-tx-{name}", daemon=True).start()

    def feed(self, y):
        """Never blocks (called with the lock of MicTx held)."""
        self.fed_s += len(y) / self.rate
        x = self.to16.run(np.asarray(y)).real
        try:
            self.q.put_nowait((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        except queue.Full:
            self.error = "the FreeDV encoder does not keep up"

    def finish(self):
        """No more voice: the program sends the rest and the end mark, then `done`."""
        try:
            self.q.put_nowait(None)
        except queue.Full:
            self.abort()

    def abort(self):
        self.aborted = True
        try:
            self.proc.kill()
        except OSError:
            pass
        try:
            self.q.put_nowait(None)          # the writer thread ends
        except queue.Full:
            pass

    def _writer(self):
        while True:
            b = self.q.get()
            try:
                if b is None or self.aborted:
                    self.proc.stdin.close()
                    return
                self.proc.stdin.write(b)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                return

    def _reader(self):
        rest, first = b"", True
        try:
            while True:
                chunk = self.proc.stdout.read1(65536)
                if not chunk or self.aborted:
                    break
                rest += chunk
                n = len(rest) & ~3
                x, rest = np.frombuffer(rest[:n], "<f4"), rest[n:]
                if first:
                    first = False
                    self.write(np.zeros(int(PAD_S * self.rate)))
                self.write(self.to_rate.run(x).real.astype(np.float64) * SCALE)
                self.out_s += len(x) / freedv.MODEM_RATE
        except (OSError, ValueError) as e:
            self.error = str(e)
        finally:
            self.done.set()
            try:
                self.proc.wait(1)
            except (OSError, subprocess.SubprocessError):
                self.proc.kill()
            self.proc.stdout.close()
            if self.proc.returncode and not self.aborted:
                self.error = f"the FreeDV encoder ended (code {self.proc.returncode})"


class FdvTx:
    """dec: freedv.FreedvDecoder of this VFO (the version chosen, the stations heard); call_fn() -> our callsign."""

    def __init__(self, dec, call_fn, encoder=Encoder):
        self.dec, self.call_fn, self.encoder = dec, call_fn, encoder

    def why(self):
        """Why a FreeDV over cannot be sent ("" = it can)."""
        if not os.path.exists(freedv.EXE):
            return freedv.NOT_INSTALLED
        if not self.call_fn():
            return "FREEDV sends your callsign: fill it in SETTINGS › STATION"
        return ""

    def version(self, hz):
        """1 or 2: the RADE version to send on hz."""
        if self.dec.version != "auto":
            return int(self.dec.version[1])
        for r in reversed(self.dec.history):
            if time.time() - (r["t"] + r["dur"]) > REPLY_S:
                break
            if abs(r["freq_hz"] - hz) <= REPLY_HZ:
                return r["v"]
        return 2

    def begin(self, hz, rate, write):
        why = self.why()
        if why:
            raise ValueError(why)
        ver, call = self.version(hz), self.call_fn()
        if ver == 1 and len(call) > V1_CALL_MAX:
            call = max(call.split("/"), key=len)[:V1_CALL_MAX]
        enc = self.encoder(ver, freedv.v1_lsb(hz), call, rate, write)
        self.dec.set_tx({"v": ver, "call": call, "t": time.time()})
        return enc

    def end(self):
        self.dec.set_tx(None)
