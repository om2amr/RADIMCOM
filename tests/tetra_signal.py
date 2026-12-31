"""A TETRA downlink signal for the tests of tetra.py and tetra_rx (EN 300 392-2, clauses 8 and 9): PDUs -> channel coding
-> bursts -> pi/4-DQPSK baseband. The coded bursts were compared bit by bit with the encoder of osmo-tetra."""
import numpy as np

SYM_RATE = 18000.0
TRAIN_N = "1101000011101001110100"
TRAIN_P = "0111101001000011011110"
TRAIN_Q = "1011011100000110101101"
TRAIN_Y = "11000001100111001110100111000001100111"
FREQ_CORR = "1" * 8 + "0" * 64 + "1" * 8
RM = (0x9b60, 0x2de0, 0xfc20, 0xe03c, 0x983a, 0x5436, 0x2c2e, 0xffdf, 0x8339, 0x42b5, 0x21ad, 0x1273, 0x096b, 0x04e7)
PHASE = {"00": 1, "01": 3, "11": -3, "10": -1}       # steps of 45 degrees
STEP_BITS = {v: k for k, v in PHASE.items()}


def b(value, n):
    return format(value, f"0{n}b")


def crc16(bits):
    c = 0xffff
    for x in bits:
        c ^= int(x) << 15
        c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xffff
    return b(c ^ 0xffff, 16)


def scramble(bits, code):
    r, out = code, []
    for x in bits:
        k = 0
        for t in (32, 26, 23, 22, 16, 12, 11, 10, 8, 7, 5, 4, 2, 1):
            k ^= r >> (32 - t) & 1
        r = r >> 1 | k << 31
        out.append(str(int(x) ^ k))
    return "".join(out)


def scramb_code(mcc, mnc, cc):
    return (mcc << 20 | mnc << 6 | cc) << 2 | 3


def encode(bits, a, code):
    """Information bits -> CRC, tail, rate 2/3 code, interleaver a, scrambling."""
    t2 = bits + crc16(bits) + "0000"
    mother, reg = [], 0
    for x in t2:
        reg = (reg << 1 | int(x)) & 31
        mother += [bin(reg & g).count("1") & 1 for g in (0x13, 0x1d, 0x17, 0x1b)]
    k = len(t2) * 3 // 2
    t3 = [mother[8 * (j // 3) + (0, 1, 4)[j % 3]] for j in range(k)]
    t4 = [0] * k
    for i in range(1, k + 1):
        t4[a * i % k] = t3[i - 1]
    return scramble("".join(map(str, t4)), code)


def aach(value, code):
    w = value << 16
    for i in range(14):
        if value >> (13 - i) & 1:
            w ^= RM[i]
    return scramble(b(w, 30), code)


def _adjust(burst, first, last):
    s = sum(PHASE[burst[2 * i:2 * i + 2]] for i in range(first - 1, last))
    a = -(s % 8)
    a = a + 8 if a < -3 else a
    return STEP_BITS[a]


def sync_burst(sb1, aach_bits, blk2):
    s = TRAIN_Q[10:] + "00" + FREQ_CORR + sb1 + TRAIN_Y + aach_bits + blk2 + "00" + TRAIN_Q[:10]
    return s[:12] + _adjust(s, 8, 108) + s[14:498] + _adjust(s, 109, 249) + s[500:]


def norm_burst(blk1, aach_bits, blk2, two=False):
    s = (TRAIN_Q[10:] + "00" + blk1 + aach_bits[:14] + (TRAIN_P if two else TRAIN_N) + aach_bits[14:] + blk2 + "00"
         + TRAIN_Q[:10])
    return s[:12] + _adjust(s, 8, 122) + s[14:498] + _adjust(s, 123, 249) + s[500:]


# ---------- PDUs ----------

def sync_pdu(mcc, mnc, cc, tn, fn, mn, load=0):
    return b(0, 4) + b(cc, 6) + b(tn - 1, 2) + b(fn, 5) + b(mn, 6) + "00" + "000" + "0" + "0" + "0" + b(mcc, 10) + b(mnc, 14) \
        + "00" + b(load, 2) + "0"


def sysinfo_pdu(carrier, band, offset, la, services=0b010001100000, spacing=0, reverse=0, ext=None):
    """ext = the 20 bits of the extended services broadcast."""
    head = "10" + "00" + b(carrier, 12) + b(band, 4) + b(offset, 2) + b(spacing, 3) + b(reverse, 1) + "00" + "010" + "0011" + "0101" + "0100"
    return (head + "0" + b(77, 16) + ("11" + ext if ext else "00" + "0" * 20) + b(la, 14) + "1" * 16 + b(services, 12)).ljust(124, "0")


def resource(sdu, ssi, usage=None, enc=0, alloc=None, size=268):
    """MAC-RESOURCE with a TM-SDU, filled up with a null PDU to a block of size bits. alloc = (timeslot bitmap, carrier)."""
    addr = "110" + b(ssi, 24) + b(usage, 6) if usage else "001" + b(ssi, 24)
    tail = "0" + "0" + ("0" if alloc is None else "1" + "00" + b(alloc[0], 4) + "11" + "0" + "0" + b(alloc[1], 12) + "0" + "01")
    n = 2 + 1 + 1 + 2 + 1 + 6 + len(addr) + len(tail) + len(sdu)
    fill = -n % 8
    head = "00" + ("1" if fill else "0") + "0" + b(enc, 2) + "0" + b((n + fill) // 8, 6)
    s = head + addr + tail + sdu + ("1" + "0" * (fill - 1) if fill else "")
    if size - len(s) >= 16:
        s += "00" + "1" + "0" + "00" + "0" + b(2, 6) + "000"
        s += "1"
    return s.ljust(size, "0")


def cmce(body):
    return "0010" + "010" + body                     # BL-UDATA, CMCE


def d_setup(cid, src, e2e=0):
    return cmce(b(7, 5) + b(cid, 14) + b(1, 4) + "0" + "0" + "000" + b(e2e, 1) + "01" + "00" + "00" + "0" + "0000" + "1" + "0" + "0"
                + "1" + "01" + b(src, 24) + "0")


def d_tx_granted(cid, src, e2e=0):
    return cmce(b(11, 5) + b(cid, 14) + "00" + "0" + b(e2e, 1) + "0" + "1" + "0" + "1" + "01" + b(src, 24) + "0")


def d_tx_ceased(cid):
    return cmce(b(9, 5) + b(cid, 14) + "0" + "0")


def d_release(cid):
    return cmce(b(6, 5) + b(cid, 14) + b(13, 5) + "0")


def d_status(src, status):
    return cmce(b(8, 5) + "01" + b(src, 24) + b(status, 16) + "0")


def d_sds(src, payload):
    """User defined data 4: payload = bits from the protocol identifier on."""
    return cmce(b(15, 5) + "01" + b(src, 24) + "11" + b(len(payload), 11) + payload + "0")


def text_sds(text):
    return b(0x82, 8) + "0000" + "00" + "0" + "0" + b(9, 8) + "0" + b(1, 7) + "".join(b(c, 8) for c in text.encode("latin-1"))


def d_nwrk_broadcast(cells):
    """cells: [(id, carrier, la)]"""
    s = "0010" + "101" + "010" + "0" * 16 + "01" + "1" + "0" + "1" + b(len(cells), 3)
    for cid, carrier, la in cells:
        s += b(cid, 5) + "00" + "1" + "10" + b(carrier, 12) + "1" + "0" + "0" + "0" + "1" + b(la, 14) + "0" * 6
    return s


# ---------- modulator ----------

def modulate(bits, fs, offset_hz=0.0, snr_db=None, ppm=0.0, seed=1, start=0.3):
    """pi/4-DQPSK with a root raised cosine (0.35) at the sample rate fs; snr_db in the symbol rate bandwidth."""
    steps = np.array([PHASE[bits[i:i + 2]] for i in range(0, len(bits), 2)])
    z = np.exp(1j * np.pi / 4 * np.cumsum(steps))
    rate = SYM_RATE * (1 + ppm * 1e-6)
    n = int(len(z) * fs / rate)
    t = np.arange(n) / fs * rate + start             # in symbols
    k0 = np.floor(t).astype(int)
    y = np.zeros(n, complex)
    a = 0.35
    for d in range(-9, 11):
        k = k0 + d
        u = t - k
        u = np.where(np.abs(np.abs(4 * a * u) - 1) < 1e-6, u + 1e-5, np.where(np.abs(u) < 1e-9, 1e-9, u))
        h = (np.sin(np.pi * u * (1 - a)) + 4 * a * u * np.cos(np.pi * u * (1 + a))) / (np.pi * u * (1 - 16 * a * a * u * u))
        ok = (k >= 0) & (k < len(z))
        y[ok] += z[k[ok]] * h[ok]
    y *= np.exp(2j * np.pi * offset_hz * np.arange(n) / fs)
    if snr_db is not None:
        rng = np.random.default_rng(seed)
        s = np.sqrt(np.mean(np.abs(y) ** 2) * fs / SYM_RATE / 10 ** (snr_db / 10) / 2)
        y = y + s * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return (y * 0.1).astype(np.complex64)


class Cell:
    """Bursts of one carrier in time order; slot content by a callback."""

    def __init__(self, mcc=231, mnc=99, cc=5, carrier=1000, band=4, la=1234):
        self.mcc, self.mnc, self.cc, self.carrier, self.band, self.la = mcc, mnc, cc, carrier, band, la
        self.code = scramb_code(mcc, mnc, cc)

    def bursts(self, frames, content, fn=17):
        """content(frame index, tn, fn) -> None (idle), ("F", 268 bits), ("HH", 124 bits, 124 bits),
        ("V", usage, 432 bits type 4), ("HV", usage, 124 bits, 216 bits)."""
        out, mn = [], 1
        for i in range(frames):
            for tn in range(1, 5):
                c = content(i, tn, fn)
                if c is None:
                    sb = encode(sync_pdu(self.mcc, self.mnc, self.cc, tn, fn, mn), 11, 3)
                    si = encode(sysinfo_pdu(self.carrier, self.band, 0, self.la), 101, self.code)
                    out.append(sync_burst(sb, aach(0, self.code), si))
                elif c[0] == "F":
                    x = encode(c[1], 103, self.code)
                    out.append(norm_burst(x[:216], aach(0, self.code), x[216:]))
                elif c[0] == "HH":
                    out.append(norm_burst(encode(c[1], 101, self.code), aach(0, self.code), encode(c[2], 101, self.code), True))
                elif c[0] == "V":
                    x = scramble(c[2], self.code)
                    out.append(norm_burst(x[:216], aach(3 << 12 | c[1] << 6 | c[1], self.code), x[216:]))
                else:
                    out.append(norm_burst(encode(c[2], 101, self.code), aach(3 << 12 | c[1] << 6 | c[1], self.code),
                                          scramble(c[3], self.code), True))
            fn += 1
            if fn > 18:
                fn, mn = 1, mn + 1
        return "".join(out)
