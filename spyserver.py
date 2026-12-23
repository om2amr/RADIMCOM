"""Remote SDR on an Airspy SpyServer (sdr://host:port, default port 5555) with the same interface as RtlSdr in sdr.py.

SpyServer serves an Airspy R2 / Mini, an Airspy HF+ or an RTL-SDR to many clients over TCP. A client gets the I/Q of
a part of the band the device receives: its own centre (inside the band of the device) and its own rate (the full
rate of the device divided by 2^n, n >= the minimum decimation the server allows). Only the first client (or the only
one) may change the device centre and gain ("can control"); the others tune inside what it receives.

The VFO gets driver "spyserver" and its address in "serial": "host:port". read_async sends complex64 blocks (±1),
like the Airspy and LimeSDR drivers.

Protocol (little endian), as published by Airspy and implemented by SDR# / SDR++:
  client -> server  command: u32 type, u32 body size, body (HELLO = protocol version + client name, SET_SETTING =
                    u32 setting + u32 value)
  server -> client  message: u32 protocol id, u32 type (low 16 bits), u32 stream type, u32 sequence, u32 body size,
                    body (DEVICE_INFO, CLIENT_SYNC, then I/Q blocks while streaming is on)
"""
import math
import socket
import struct
import threading
import time
import zlib

import numpy as np

try:
    import compact
except ImportError:          # a Raspberry Pi with a manager older than 1.5.7 has no compact.py: no COMPACT there
    compact = None

DEFAULT_PORT = 5555
PROTOCOL_VERSION = (2 << 24) | (0 << 16) | 1700
CLIENT_NAME = b"RADIMCOM"
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 6.0
RCVBUF = 4 << 20
MIN_RATE = 500000            # lower rates are not offered: the audio is rate / 64 (sdr.DECIM)
MAX_RATE = 2600000           # the DSP is made for up to ~2.5 MS/s (an Airspy R2 at 10 MS/s is divided down)
# FULL IQ off (SETTINGS › VFO › Source; the default, as the "Full IQ" option of SDR# unticked): the server sends only a
# narrow I/Q around the tuned channel (decoding one VFO) and its own FFT of the whole band for the spectrum display
# (airspy.com/quickstart). The I/Q is upsampled here to the sample rate of the VFO and shifted to its place in the band,
# so the DSP of RADIMCOM stays as it is; the spectrum / waterfall come from the FFT stream (sdr.py _waterfall).
IQ_MIN_BW = 12000            # narrow I/Q: at least this, else twice the filter of the mode (the server has rate / 2^n)
IQ_RETUNE = 0.3              # the I/Q centre follows the channel once it is more than this x the I/Q rate away
MOVED_S = 3                  # a sync that does not fit counts as the owner's tuning only so long after ours
STREAM_FFT_IQ = 5            # streaming mode FFT + IQ
SET_FFT_FORMAT, SET_FFT_FREQUENCY, SET_FFT_DECIMATION = 200, 201, 202
SET_FFT_DB_OFFSET, SET_FFT_DB_RANGE, SET_FFT_DISPLAY_PIXELS = 203, 204, 205
MSG_UINT8_FFT = 301
# The FFT stream, measured on an Airspy HF+ server (2026-11-30, against the FFT of its own I/Q): a line of DISPLAY_PIXELS
# bytes from the lowest frequency up, over MaximumBandwidth / 2^FFT_DECIMATION around FFT_FREQUENCY (correlation 0.96;
# 0.5–0.6 for the full rate or 0.8 of it); a byte is linear in dB, range / 255 dB a step; a positive DB_OFFSET raises the
# values (+40 moved the noise from 147 to 218). The absolute level is matched to the own FFT of the narrow I/Q (sdr.py).
FFT_PIXELS = 2048            # = WF_BINS of sdr.py, the width of the waterfall line in the browser
RELAY_16BIT = 80000          # S/s: over the relay of the community server a wider I/Q comes in 8 bits (_apply_format)
FFT_DB_RANGE = 150
FFT_DB_OFFSET = -40          # the noise near byte 80, strong signals ~100 dB above it under 255

CMD_HELLO, CMD_GET_SETTING, CMD_SET_SETTING, CMD_PING = 0, 1, 2, 3
SET_STREAMING_MODE, SET_STREAMING_ENABLED, SET_GAIN = 0, 1, 2
SET_IQ_FORMAT, SET_IQ_FREQUENCY, SET_IQ_DECIMATION, SET_IQ_DIGITAL_GAIN = 100, 101, 102, 103
STREAM_IQ = 1
FORMAT_UINT8, FORMAT_INT16, FORMAT_INT24, FORMAT_FLOAT = 1, 2, 3, 4
MSG_DEVICE_INFO, MSG_CLIENT_SYNC, MSG_PONG, MSG_READ_SETTING = 0, 1, 2, 3
MSG_UINT8_IQ, MSG_INT16_IQ, MSG_INT24_IQ, MSG_FLOAT_IQ = 100, 101, 102, 103
DEVICE_TYPES = {1: "Airspy One", 2: "Airspy HF+", 3: "RTL-SDR"}
MAX_BODY = 1 << 22


def split_addr(addr):
    """'sdr://host:5555', 'host:5555' or 'host' -> (host, port)."""
    a = (addr or "").strip()
    if "://" in a:
        a = a.split("://", 1)[1]
    a = a.split("/", 1)[0].strip()
    if a.count(":") == 1:
        host, port = a.rsplit(":", 1)
        return host.strip(), int(port)
    if not a:
        raise ValueError("empty SpyServer address")
    return a, DEFAULT_PORT


def _recv_exact(sock, n):
    buf = bytearray(n)
    view = memoryview(buf)
    got = 0
    while got < n:
        k = sock.recv_into(view[got:], n - got)
        if k == 0:
            raise RuntimeError("the SpyServer closed the connection")
        got += k
    return buf


class _Conn:
    """One connection: hello, device info and client sync, commands, messages."""

    def __init__(self, addr, timeout=CONNECT_TIMEOUT_S, ticket=""):
        if addr.startswith("relay:"):           # a community VFO through the server of the community (community_tunnel.py)
            import community_tunnel
            self.where = "over the relay"
            self.sock = community_tunnel.connect(addr[6:])
            self.sock.settimeout(timeout)
        else:
            self.host, self.port = split_addr(addr)
            self.where = f"{self.host}:{self.port}"
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
            except OSError as e:
                raise RuntimeError(f"cannot connect to the SpyServer {self.where} ({e})")
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
        except OSError:
            pass
        self.lock = threading.Lock()
        self.flags = 0
        self.info = None
        self.sync = None
        self.command(CMD_HELLO, struct.pack("<I", PROTOCOL_VERSION) + CLIENT_NAME
                     + (b" " + ticket.encode() if ticket else b""))        # the code of a community VFO (community_vfo.py)
        end = time.time() + timeout
        while (self.info is None or self.sync is None) and time.time() < end:
            self.read_message()
        if self.info is None or self.sync is None:
            self.close()
            raise RuntimeError(f"{self.where} did not answer like a SpyServer")

    def command(self, ctype, body=b""):
        with self.lock:
            self.sock.sendall(struct.pack("<II", ctype, len(body)) + body)

    def setting(self, setting, value):
        self.command(CMD_SET_SETTING, struct.pack("<II", setting, int(value) & 0xFFFFFFFF))

    def read_message(self):
        """-> (type, body). DEVICE_INFO and CLIENT_SYNC are kept in self.info / self.sync."""
        _pid, mtype, _stream, _seq, size = struct.unpack("<5I", _recv_exact(self.sock, 20))
        if size > MAX_BODY:
            raise RuntimeError(f"SpyServer {self.where}: a message of {size} bytes, the stream is broken")
        body = _recv_exact(self.sock, size) if size else bytearray()
        self.flags = mtype >> 16              # IQ: the digital gain the server applied, in dB (as SDR++ reads it)
        mtype &= 0xFFFF
        if mtype == MSG_DEVICE_INFO and len(body) >= 48:
            f = struct.unpack("<12I", body[:48])
            self.info = dict(zip(("type", "serial", "max_rate", "max_bw", "decim_stages", "gain_stages", "max_gain",
                                  "min_hz", "max_hz", "resolution", "min_decim", "forced_format"), f))
        elif mtype == MSG_CLIENT_SYNC and len(body) >= 36:
            f = struct.unpack("<9I", body[:36])
            self.sync = dict(zip(("can_control", "gain", "device_hz", "iq_hz", "fft_hz", "iq_min_hz", "iq_max_hz",
                                  "fft_min_hz", "fft_max_hz"), f))
        return mtype, body

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def rates(info):
    """[(rate of the VFO, decimation on the server, upsampling here)], from the highest within MIN_RATE..MAX_RATE.
    The least decimation of the server (min_decim) limits its I/Q only, its FFT shows the whole band of the device: so
    also the wider rates are offered, their spectrum and waterfall come from the FFT (Full IQ off), the I/Q is upsampled
    (net_bands, _apply_band). A device that has less in all gets its highest rate upsampled here by 2^n to at least
    MIN_RATE: the DSP of RADIMCOM needs that (audio = rate / 64), the edges of the band shown stay empty."""
    out = []
    for d in range(info["decim_stages"] + 1):
        r = info["max_rate"] >> d
        if MIN_RATE <= r <= MAX_RATE:
            out.append((r, d, 1))
    if not out:
        r, up = info["max_rate"] >> info["min_decim"], 1
        while r and r * up < MIN_RATE:
            up *= 2
        if r and r * up <= MAX_RATE:
            out.append((r * up, info["min_decim"], up))
    return out


def net_bands(info, d0):
    """[(rate, decimation)] of the I/Q the server sends from decimation d0 down: the network bands a VFO at d0 can ask for."""
    return [(info["max_rate"] >> d, d) for d in range(max(d0, info["min_decim"]), info["decim_stages"] + 1) if info["max_rate"] >> d]


def iq_rates(info):
    """The rates whose whole band comes as I/Q (Full IQ), for the decoders that need it (DAB, VDL2)."""
    return [r for r, d, up in rates(info) if d >= info["min_decim"] and up == 1]


def pick_band(bands, bw):
    """The narrowest (rate, decimation) of bands whose usable part (0.8 of the rate) holds bw Hz; bw 0 = the widest."""
    if not bw:
        return bands[0]
    fit = [b for b in bands if b[0] * 0.8 >= bw]
    return fit[-1] if fit else bands[0]


def device_name(info):
    return DEVICE_TYPES.get(info["type"], "SDR")


def probe(addr, timeout=CONNECT_TIMEOUT_S, ticket=""):
    """Device info, client sync and the offered rates of a SpyServer (connects for a moment)."""
    c = _Conn(addr, timeout, ticket)
    try:
        plan = rates(c.info)
        return {"info": c.info, "sync": c.sync, "rates": [r for r, _, _ in plan], "iq_rates": iq_rates(c.info),
                "net_rate": plan[0][0] // plan[0][2] if plan else None,
                "name": device_name(c.info), "where": c.where}
    finally:
        c.close()


def list_devices(servers, timeout=CONNECT_TIMEOUT_S):
    """For the SDR setup: [{serial (= host:port), name, server, error?}] of the given sdr:// addresses."""
    out = []
    for server in servers or []:
        try:
            p = probe(server, timeout)
            i, s = p["info"], p["sync"]
            if not p["rates"]:
                raise RuntimeError(f"the server allows only {i['max_rate'] >> i['min_decim']} S/s, "
                                   f"RADIMCOM needs at least {MIN_RATE} S/s")
            ctl = "can control" if s["can_control"] else "shared: tunes only inside the band of the device"
            net = p["net_rate"]
            bw = f"{net / 1e3:g} kHz band" if net < MIN_RATE else f"up to {net / 1e6:g} MS/s"
            out.append({"serial": p["where"], "server": server, "name": f"SpyServer {p['name']} · {p['where']} · {bw} · {ctl}"})
        except Exception as e:  # noqa: BLE001 - any failure is shown at that server
            out.append({"serial": "", "name": "", "server": server, "error": str(e)})
    return out


def rates_for(addr, timeout=CONNECT_TIMEOUT_S, ticket=""):
    """(the rates a VFO on this server can use, for its SAMPLE RATE list; those that come whole as I/Q); (), () when the
    server does not answer."""
    try:
        p = probe(addr, timeout, ticket)
        return tuple(p["rates"]), tuple(p["iq_rates"])
    except Exception:  # noqa: BLE001
        return (), ()


class SpyServerSdr:
    """SpyServer client; the methods match RtlSdr (sdr.py)."""

    has_bias_tee = False
    has_rtl_agc = False
    fft_db_step = FFT_DB_RANGE / 255         # dB per step of an FFT byte

    def __init__(self, block, addr, ticket=""):
        self.block = block
        self.moved = None          # with the control: the owner tuned the device away, its centre now (sdr.py goes there)
        self._asked = 0.0          # when the I/Q centre was asked for
        self.c = _Conn(addr, ticket=ticket)
        self.where = self.c.where
        i = self.c.info
        self.tuner_name = device_name(i)
        self.tuner_min_hz = float(i["min_hz"])
        self.tuner_max_hz = float(i["max_hz"])
        self.rates = rates(i)
        self.rate = None
        self.up = 1
        self._next_up = None       # new upsampling, taken over by the reading thread (its FIR state is not shared)
        self.base = None           # (decimation, upsampling) of the VFO sample rate at the full band
        self.bands = []            # [(rate, decimation)] the I/Q bands the server has at that sample rate
        self.full_iq = False       # FULL IQ off = narrow I/Q around the channel + the FFT of the server (as SDR#)
        # COMPACT (compact.py): asked from a VFO of a member of the community (it is a RADIMCOM); an older one ignores it
        self.ask_compact = bool(ticket)
        self.compact = False       # it comes so now
        self.tight_bw = IQ_MIN_BW  # the band the channel needs without any reserve for tuning (sdr.py)
        self.div = 0               # division of the rate of the device asked for
        self._fft_unpack = compact.FftUnpacker()
        self.iq_bw = IQ_MIN_BW     # narrow I/Q: the band the channel needs (sdr.py, by the filter of the mode)
        self.net_rate = None       # rate of the I/Q that comes over the network now
        self.mode = None           # streaming mode sent
        self.chan = None           # tuned channel (device Hz), the narrow I/Q follows it
        self.iq_hz = None          # I/Q centre asked (device Hz, before ppm)
        self.shift = 0.0           # iq_hz - centre: the I/Q shifted by it to its place in the band (reading thread)
        self._next_shift = None
        self._phase = 0.0
        self._fft_hz = None        # FFT centre sent (server Hz)
        # what really comes (SETTINGS › VFO › Source, the log): FFT lines a second, the share of the I/Q samples
        self.fft_fps = None
        self.iq_pct = None
        self.firsts = []           # "FFT after 0.4 s", "I/Q after 0.3 s" once after the connection (sdr.py logs them)
        self._t0 = None
        self._win = [0.0, 0, 0]    # window start, FFT lines, I/Q samples
        self.fft_lock = threading.Lock()
        self.fft_new = []          # FFT lines (uint8) since sdr.py took them last
        self.fft_last = None
        self.freq = None
        self.ppm = 0
        self.lost = 0
        self.rx_bytes = 0          # received over the network (the data rate in the tooltip of the network icon)
        self._stop = False
        self._seq = None
        self.dec = None            # decimation asked now (IQ_DIGITAL_GAIN depends on it)
        self.gain_idx = None       # gain index set by us (Airspy R2 / Mini: IQ_DIGITAL_GAIN depends on it)
        self.forced = i["forced_format"] in (FORMAT_UINT8, FORMAT_INT16, FORMAT_FLOAT)   # the server allows only one
        self.fmt = self.want_fmt = i["forced_format"] if self.forced else FORMAT_INT16
        self.relay = addr.startswith("relay:")
        self.c.setting(SET_STREAMING_MODE, STREAM_IQ)
        self.mode = STREAM_IQ
        self.c.setting(SET_IQ_FORMAT, self.fmt)

    @property
    def can_control(self):
        """The server gives the control out and takes it back while connected (each CLIENT_SYNC says it)."""
        return bool((self.c.sync or {}).get("can_control"))

    @property
    def gains(self):
        return list(range(self.c.info["max_gain"] + 1)) if self.can_control else []

    def _synced(self):
        """A new CLIENT_SYNC (reading thread): without the control, the I/Q asked for may lie outside the band the device
        receives now (the control was taken, or the owner tuned away). The server then sends another frequency than the
        display shows, so connect again: the VFO goes to the band received (shared_center)."""
        s = self.c.sync or {}
        if self.iq_hz is None or not s.get("iq_max_hz"):
            return
        if not s["iq_min_hz"] <= self._srv_hz(self.iq_hz) <= s["iq_max_hz"]:
            if self.can_control:                 # right after our own tuning an older sync may still come
                if time.monotonic() - self._asked > MOVED_S:
                    self.moved = s["device_hz"] / (1 + self.ppm * 1e-6)
                return
            raise RuntimeError(f"SpyServer {self.where} receives {s['device_hz'] / 1e6:.3f} MHz now and this client does not control it")

    @property
    def bits(self):
        return {FORMAT_UINT8: 8, FORMAT_INT16: 16, FORMAT_FLOAT: 32}.get(self.fmt, 16)

    def set_bits(self, bits):
        """SAMPLE BIT DEPTH (as in SDR++): 8 = UINT8 (half the data, 48 dB), else INT16; a server that forces one keeps it."""
        if self.forced:
            return
        self.want_fmt = FORMAT_UINT8 if int(bits or 16) == 8 else FORMAT_INT16
        self._apply_format()

    def _apply_format(self):
        """The bit depth asked for; a wide I/Q over the relay of the community goes in 8 bits (no more data than a narrow one in 16)."""
        fmt = FORMAT_UINT8 if self.relay and not self.forced and (self.net_rate or 0) > RELAY_16BIT else self.want_fmt
        if fmt != self.fmt:
            self.fmt = fmt
            self.c.setting(SET_IQ_FORMAT, fmt)

    def _digital_gain(self):
        """IQ_DIGITAL_GAIN as SDR++ computes it (computeDigitalGain): +3.01 dB per decimation stage, so the noise of a
        narrower band does not sink into the low bits; Airspy R2 / Mini also the gain left unused by the device."""
        d = self.dec or 0
        if self.c.info["type"] == 1:
            g = self.gain_idx if self.gain_idx is not None else (self.c.sync or {}).get("gain", 0)
            return int((self.c.info["max_gain"] - g) + d * 3.01)
        return int(d * 3.01)

    def set_sample_rate(self, rate):
        rate = int(rate)
        plan = next((p for p in self.rates if p[0] == rate), None)
        if plan is None:
            ok = ", ".join(f"{r / 1e6:g}" for r, _, _ in self.rates) or "none"
            raise RuntimeError(f"SpyServer {self.where}: {rate / 1e6:g} MS/s is not offered (it allows {ok} MS/s)")
        self.rate = rate
        self.base = plan[1], plan[2]
        self.bands = net_bands(self.c.info, plan[1])
        self._apply_band()

    def set_full_iq(self, on):
        """FULL IQ: the whole band of the VFO as I/Q (on), or the narrow I/Q of the channel + the FFT of the server."""
        on = bool(on)
        if on != self.full_iq:
            self.full_iq = on
            if self.base is not None:
                self._apply_band()

    def set_iq_bw(self, bw, tight=None):
        """Narrow I/Q: the band the channel needs (Hz); a narrower or wider server rate only when it changes the choice.
        tight: the same for COMPACT, whose band follows every tuning step (None = bw)."""
        self.iq_bw = max(IQ_MIN_BW, int(bw))
        self.tight_bw = self.iq_bw if tight is None else tight
        if self.base is None or self.full_iq:
            return
        if pick_band(self.bands, self.iq_bw)[1] != self.dec:
            self._apply_band()
        elif self.ask_compact and self._division() != self.div:
            self._apply_compact()

    def _division(self):
        i = self.c.info
        return compact.division(i["max_rate"], self.base[0], self.tight_bw, 1 << i["min_decim"])

    def _apply_compact(self):
        """Asks for COMPACT at the narrow I/Q, takes it back at FULL IQ."""
        div = 0 if self.full_iq else self._division()
        if div != self.div:
            self.div = div
            self.c.setting(compact.SET_COMPACT, div)

    @property
    def narrow(self):
        """Narrow I/Q + the FFT of the server (the spectrum display comes from the FFT, sdr.py)."""
        return not self.full_iq and self.base is not None

    def fft_span(self):
        """Width (Hz) of an FFT line: MaximumBandwidth / 2^decimation (measured, see FFT_PIXELS)."""
        return self.c.info["max_bw"] / (1 << self.base[0]) if self.base else 0.0

    def _apply_band(self):
        d0, up0 = self.base
        r, d = (self.bands[0] if self.full_iq else pick_band(self.bands, self.iq_bw)) if self.bands else (None, d0)
        mode = STREAM_IQ if self.full_iq else STREAM_FFT_IQ
        if mode != self.mode:
            self.mode = mode
            self.c.setting(SET_STREAMING_MODE, mode)
            self._fft_hz = None
            if mode == STREAM_FFT_IQ:
                for k, v in ((SET_FFT_FORMAT, FORMAT_UINT8), (SET_FFT_DISPLAY_PIXELS, FFT_PIXELS),
                             (SET_FFT_DB_OFFSET, FFT_DB_OFFSET), (SET_FFT_DB_RANGE, FFT_DB_RANGE)):
                    self.c.setting(k, v)
        if mode == STREAM_FFT_IQ:
            self.c.setting(SET_FFT_DECIMATION, d0)      # the FFT over the band of the VFO
        self.c.setting(SET_IQ_DECIMATION, d)
        self.dec = d
        self.c.setting(SET_IQ_DIGITAL_GAIN, self._digital_gain())
        self.net_rate = r
        self.compact = False               # until the first such block comes
        if self.ask_compact:
            self._apply_compact()
        self._apply_format()
        self._next_up = up0 << (d - d0)    # the VFO rate stays: the narrower band upsampled to it (self.up set there)
        self.iq_hz = None
        if self.freq is not None:
            self._tune()

    def _set_up(self, up):
        """Upsampling by up (1 = none): a low-pass FIR, run over the stream with its history (overlap)."""
        self.up = up
        if up > 1:
            from scipy.signal import firwin
            self._h = (firwin(16 * up + 1, 0.9 / up) * up).astype(np.float32)
            self._hist = np.zeros(-(-len(self._h) // up), np.complex64)

    def _upsample(self, x):
        from scipy.signal import upfirdn
        L = len(self._hist)
        buf = np.concatenate((self._hist, x))
        self._hist = buf[-L:]
        y = upfirdn(self._h, buf, self.up)
        return y[L * self.up:(L + len(x)) * self.up].astype(np.complex64)

    def set_center_freq(self, hz):
        if self.freq != float(hz):
            self.freq = float(hz)
            self._tune()

    def set_channel(self, hz):
        """The tuned channel (device Hz): the narrow I/Q follows it once it nears the edge of the I/Q band."""
        hz = float(hz)
        if hz != self.chan:
            self.chan = hz
            if self.narrow and self.freq is not None:
                self._tune()

    def _srv_hz(self, hz):
        return int(round(hz * (1 + self.ppm * 1e-6)))          # no ppm on the server: shift the frequency

    def _tune(self):
        """Full IQ: the I/Q on the centre. Narrow: the FFT on the centre, the I/Q on the channel (moved only when the
        channel nears the edge of the I/Q band), shifted here back to its place in the band."""
        if self.narrow:
            fft = self._srv_hz(self.freq)
            if fft != self._fft_hz:
                self._fft_hz = fft
                self.c.setting(SET_FFT_FREQUENCY, fft)
            ch = self.chan if self.chan is not None else self.freq
            r = self.net_rate or self.iq_bw
            want = ch if self.compact or self.iq_hz is None or abs(ch - self.iq_hz) > r * IQ_RETUNE else self.iq_hz
        else:
            want = self.freq
        hz = self._srv_hz(want)
        s = self.c.sync or {}
        if not self.can_control and s.get("iq_max_hz") and not s["iq_min_hz"] <= hz <= s["iq_max_hz"]:
            raise RuntimeError(f"SpyServer {self.where} is shared: it tunes only {s['iq_min_hz'] / 1e6:.3f}–"
                               f"{s['iq_max_hz'] / 1e6:.3f} MHz now (another client controls the device)")
        if want != self.iq_hz or not self.narrow:
            self._asked = time.monotonic()
            self.c.setting(SET_IQ_FREQUENCY, hz)
        self.iq_hz = want
        self._next_shift = want - self.freq

    def shared_center(self, hz):
        """A shared server (another client controls it) whose band does not hold hz (device Hz): the centre of the
        band it receives now, where the VFO goes (as SDR# shows it); None = hz is fine."""
        s = self.c.sync or {}
        if self.can_control or not s.get("iq_max_hz") or s["iq_min_hz"] <= self._srv_hz(hz) <= s["iq_max_hz"]:
            return None
        return s["device_hz"] / (1 + self.ppm * 1e-6)

    def take_fft(self):
        """The FFT lines of the server since the last call ([] = none new) and the last one: (lines, last, span Hz,
        centre Hz of the line); None while there is no FFT (Full IQ, nothing came yet)."""
        if not self.narrow or self.fft_last is None:
            return None
        with self.fft_lock:
            new, self.fft_new = self.fft_new, []
        # the centre we asked for: servers do not send a new CLIENT_SYNC after FFT_FREQUENCY, its fft_hz stays at the
        # value of the connection (the whole line then lay outside the band, a flat spectrum); the server keeps the
        # FFT inside fft_min_hz..fft_max_hz of the sync
        s = self.c.sync or {}
        hz = self._fft_hz or s.get("fft_hz")
        if hz and s.get("fft_max_hz"):
            hz = min(max(hz, s["fft_min_hz"]), s["fft_max_hz"])
        fc = hz / (1 + self.ppm * 1e-6) if hz else self.freq
        return new, self.fft_last, self.fft_span(), fc

    def iq_band(self):
        """(offset of the narrow I/Q from the centre, its usable width) in Hz, or None with Full IQ."""
        if not self.narrow or self.iq_hz is None or self.freq is None:
            return None
        return self.iq_hz - self.freq, (self.net_rate or 0) * 0.8

    def set_gain(self, gain):
        if not self.can_control or gain in ("auto", "", None):
            return                     # no AGC setting in the protocol; a shared server keeps its gain
        self.gain_idx = max(0, min(len(self.gains) - 1, int(round(float(gain)))))
        self.c.setting(SET_GAIN, self.gain_idx)
        if self.c.info["type"] == 1 and self.dec is not None:
            self.c.setting(SET_IQ_DIGITAL_GAIN, self._digital_gain())   # Airspy R2 / Mini: it depends on the gain

    def set_bias_tee(self, on):
        pass

    def set_rtl_agc(self, on):
        pass

    def set_ppm(self, ppm):
        self.ppm = int(ppm)
        if self.freq is not None:
            self._tune()

    def reset_buffer(self):
        pass

    def read_async(self, on_block):
        """Blocks until cancel_async (or a network error): blocks of self.block complex64 samples."""
        self.c.sock.settimeout(READ_TIMEOUT_S)
        self.c.setting(SET_STREAMING_ENABLED, 1)
        self._t0 = time.monotonic()
        self._win = [self._t0, 0, 0]
        seen = set()
        buf = np.empty(self.block, np.complex64)
        fill = 0
        try:
            while not self._stop:
                try:
                    mtype, body = self.c.read_message()
                except socket.timeout:
                    if self._stop:
                        return
                    raise RuntimeError(f"SpyServer {self.where}: no data for {READ_TIMEOUT_S:g} s")
                except (OSError, RuntimeError) as e:
                    if self._stop:
                        return
                    raise RuntimeError(f"SpyServer {self.where}: {e}")
                self.rx_bytes += 20 + len(body)
                now = time.monotonic()
                packed = None
                if mtype == compact.MSG_COMPACT_IQ:
                    try:
                        packed = compact.unpack_iq(body)
                    except (RuntimeError, ValueError, struct.error, zlib.error) as e:
                        raise RuntimeError(f"SpyServer {self.where}: {e}")
                kind = ("FFT" if mtype in (MSG_UINT8_FFT, compact.MSG_COMPACT_FFT) else
                        "I/Q" if packed or mtype in (MSG_INT16_IQ, MSG_UINT8_IQ, MSG_FLOAT_IQ) else None)
                if kind and kind not in seen:
                    seen.add(kind)
                    self.firsts.append(f"first {kind} {now - self._t0:.1f} s after the start")
                if kind == "FFT":
                    self._win[1] += 1
                elif packed:
                    self._win[2] += len(packed[0])
                elif kind:
                    self._win[2] += len(body) // (2 * {MSG_INT16_IQ: 2, MSG_UINT8_IQ: 1}.get(mtype, 4))
                if now - self._win[0] >= 2:
                    dt = now - self._win[0]
                    self.fft_fps = round(self._win[1] / dt, 1) if self.narrow else None
                    self.iq_pct = round(self._win[2] / dt / self.net_rate * 100) if self.net_rate else None
                    self._win = [now, 0, 0]
                # the digital gain the server applied (dB, high 16 bits of the type) taken out again, as SDR++ does:
                # the levels (S-meter) stay the same at any decimation and bit depth
                g = 10 ** (self.c.flags / 20) if self.c.flags else 1.0
                if packed:
                    x = packed[0].view(np.float32)
                elif mtype == MSG_INT16_IQ:
                    x = np.frombuffer(body, "<i2").astype(np.float32) * np.float32(1 / (32768 * g))
                elif mtype == MSG_UINT8_IQ:
                    x = (np.frombuffer(body, np.uint8).astype(np.float32) - 128) * np.float32(1 / (128 * g))
                elif mtype == MSG_FLOAT_IQ:
                    x = np.frombuffer(body, "<f4") * np.float32(1 / g)   # (SDR++ multiplies here, against its other paths)
                elif kind == "FFT":
                    try:
                        line = np.frombuffer(body, np.uint8).copy() if mtype == MSG_UINT8_FFT else self._fft_unpack(body)
                    except zlib.error as e:
                        raise RuntimeError(f"SpyServer {self.where}: {e}")
                    if not len(line):
                        continue
                    with self.fft_lock:
                        self.fft_last = line
                        self.fft_new = self.fft_new[-7:] + [line]
                    continue
                else:
                    if mtype == MSG_CLIENT_SYNC:
                        self._synced()
                    continue           # status, sync, pong
                src = np.ascontiguousarray(x[: len(x) // 2 * 2], np.float32).view(np.complex64)
                if packed:
                    # every block says itself how wide it is and where its centre lies
                    up = self.base[1] * packed[2] >> self.base[0] if self.base else 0
                    if not up or packed[2] % (1 << self.base[0]) or self.full_iq:
                        continue                       # still on the way from before a change of the band
                    if not self.compact or self.net_rate != self.c.info["max_rate"] / packed[2]:
                        self.compact, self.net_rate = True, self.c.info["max_rate"] / packed[2]
                    if up != self.up:
                        self._set_up(up)
                    self.shift = packed[1] / (1 + self.ppm * 1e-6) - (self.freq or 0.0)
                elif self._next_up is not None:
                    up, self._next_up = self._next_up, None
                    self._set_up(up)
                if self.up > 1:
                    src = self._upsample(src)
                if not packed and self._next_shift is not None:
                    self.shift, self._next_shift = self._next_shift, None
                if self.shift and self.rate:
                    # narrow I/Q around the channel: to its place in the band of the VFO (continuous phase)
                    step = 2 * np.pi * self.shift / self.rate
                    ph = self._phase + step * np.arange(len(src))
                    src = src * np.exp(1j * ph).astype(np.complex64)
                    self._phase = float((self._phase + step * len(src)) % (2 * np.pi))
                pos = 0
                while pos < len(src):
                    n = min(self.block - fill, len(src) - pos)
                    buf[fill:fill + n] = src[pos:pos + n]
                    fill += n
                    pos += n
                    if fill == self.block:
                        on_block(buf)
                        buf = np.empty(self.block, np.complex64)
                        fill = 0
        finally:
            try:
                self.c.setting(SET_STREAMING_ENABLED, 0)
            except OSError:
                pass

    def cancel_async(self):
        self._stop = True
        try:
            self.c.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        self._stop = True
        self.c.close()
