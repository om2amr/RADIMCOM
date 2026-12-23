"""GSM cell info for CELL SCAN (cellscan.py): FCCH -> SCH (BSIC, frame number) -> BCCH (System Information 3 / 4:
MCC, MNC, LAC, cell id).

Written from 3GPP TS 45.002 (bursts, 51-multiframe), TS 45.003 (SCH / CCH coding, interleaving) and TS 44.018
(System Information); gr-gsm only served as a check of the training sequences and bit order.

GMSK demodulation: with the samples at the symbol instants turned back by j^-k the burst is a real +-1 sequence
c_k = 1 - 2 d_k (the differential encoding of GSM cancels out), seen through a short channel (the Gaussian filter
plus the radio path) that is estimated from the training sequence; a 16-state MLSE (Viterbi) gives the bits.
"""
import numpy as np
from fractions import Fraction
from scipy.signal import firwin

from cell_lte import resample_mix

SYM = 1625000 / 6                 # 270833.33 symbols / s
SPS = 4
FS = SYM * SPS                     # 1083333.33 samples / s
FRAME = 1250 * SPS                 # TDMA frame = 8 x 156.25 symbols
CH_TAPS = 5

SYNC_BITS = np.array([int(c) for c in "1011100101100010000001000000111100101101010001010111011000011011"])
TSC = [np.array([int(c) for c in s]) for s in (
    "00100101110000100010010111", "00101101110111100010110111", "01000011101110100100001110",
    "01000111101101000100011110", "00011010111001000001101011", "01001110101100000100111010",
    "10100111110110001010011111", "11101111000100101110111100")]


def arfcn_hz(n, uplink=False):
    """Downlink (or uplink) frequency of a GSM-900 / DCS-1800 ARFCN (TS 45.005)."""
    if 1 <= n <= 124:
        f = 935e6 + 0.2e6 * n
    elif n == 0 or 955 <= n <= 1023:
        f = 935e6 + 0.2e6 * (n - 1024 if n else 0)
    elif 512 <= n <= 885:
        f = 1805.2e6 + 0.2e6 * (n - 512)
        return f - 95e6 if uplink else f
    else:
        return None
    return f - 45e6 if uplink else f


def hz_arfcn(f):
    """ARFCN of a downlink frequency (Hz) on the 200 kHz raster, or None."""
    k = round((f - 935e6) / 0.2e6)
    if abs(f - (935e6 + 0.2e6 * k)) < 1e3:
        if 1 <= k <= 124 or k == 0:
            return k
        if -69 <= k <= -1:                       # E-GSM and R-GSM (railways): ARFCN 955..1023
            return k + 1024
    k = round((f - 1805.2e6) / 0.2e6)
    if abs(f - (1805.2e6 + 0.2e6 * k)) < 1e3 and 0 <= k <= 373:
        return 512 + k
    return None


# ---------------------------------------------------------------- front end

def to_gsm(iq, fs, offset_hz):
    """The channel around offset_hz (from the centre of iq) at 4 samples / symbol, filtered to +-100 kHz."""
    r = Fraction(int(round(FS * 3)), int(fs) * 3).limit_denominator(4000)
    y = resample_mix(iq, fs, offset_hz, r.numerator, r.denominator)
    return np.convolve(y, _CHAN_FIR, "same")             # 65 taps: direct, no large FFT arrays


_CHAN_FIR = firwin(65, 90e3, fs=FS).astype(np.float32)   # the channel only: the neighbours 200 kHz away are strong


def _movsum(v, L):
    """Sums of L consecutive values ("valid" length)."""
    c = np.concatenate(([0], np.cumsum(v, dtype=np.complex128 if np.iscomplexobj(v) else np.float64)))
    return c[L:] - c[:-L]


FINE_LAG = 32 * SPS


def fine_df(seg, rough):
    """Frequency offset (Hz) of an FCCH tone from its phase over 32 symbols (64x finer than over one symbol); the
    +-4.2 kHz ambiguity is solved with the rough value."""
    if len(seg) <= FINE_LAG:
        return rough
    return _lag_df(np.sum(seg[FINE_LAG:] * np.conj(seg[:-FINE_LAG])), rough)    # (-j)^32 = 1


def _lag_df(acc, rough):
    """Frequency from the correlation acc at FINE_LAG, the ambiguity of FS / FINE_LAG solved with rough."""
    step = FS / FINE_LAG
    f = float(np.angle(acc)) * FS / (2 * np.pi * FINE_LAG)
    return float(f + step * round((rough - f) / step))


def find_fcch(x, min_gap=8 * FRAME):
    """FCCH bursts (a pure tone at +67.7 kHz for 142 symbols): [(start sample, frequency offset Hz)]."""
    # phase step over one symbol: +pi/2 all along an FCCH, +-pi/2 at random in other bursts (cancels out); worked
    # out in blocks so that only q (float32) spans the whole capture
    L = 130 * SPS
    n_q = len(x) - SPS - L + 1
    if n_q <= 0:
        return []
    q = np.empty(n_q, np.float32)
    blk = 1 << 16
    for a in range(0, n_q, blk):
        b = min(n_q, a + blk)
        seg = x[a:b + L - 1 + SPS]
        d = seg[SPS:] * np.conj(seg[:-SPS])
        q[a:b] = np.abs(_movsum(d, L)) / (_movsum(np.abs(d), L) + 1e-12)   # 1 = one constant frequency

    def num_at(j):
        seg = x[j:j + L + SPS]
        return np.sum(seg[SPS:] * np.conj(seg[:-SPS])) * -1j

    out = []
    over = np.flatnonzero(q > 0.8)
    k = 0
    while k < len(over):
        i = int(over[k])
        j = i + int(np.argmax(q[i:i + 40 * SPS]))
        df = np.angle(num_at(j)) * FS / (2 * np.pi * SPS)
        if abs(df) < 20e3:
            df = fine_df(x[j:j + L + SPS], df)
            out.append((j - 3 * SPS - 4 * SPS, df))         # the window sits ~in the middle of the 142 fixed bits
        k = int(np.searchsorted(over, j + min_gap))
    return out


def derotate(x, start, n_sym, phase):
    """n_sym samples at the symbol instants from start (+phase sample), turned back by j^-k."""
    idx = start + phase + SPS * np.arange(n_sym)
    if idx[0] < 0 or idx[-1] >= len(x):
        return None
    return x[idx] * (1j ** -np.arange(n_sym)).astype(complex)


def _train_matrix(bits, L=CH_TAPS):
    c = 1 - 2.0 * bits
    return np.array([c[i:i + L][::-1] for i in range(len(c) - L + 1)])


def chan_est(r, train, tpos):
    """LS channel (L taps) from the training bits at symbol tpos of r; returns (h, residual power)."""
    A = _train_matrix(train)
    y = r[tpos + CH_TAPS - 1: tpos + len(train)]
    h, *_ = np.linalg.lstsq(A, y, rcond=None)
    e = y - A @ h
    return h, float(np.mean(np.abs(e) ** 2))


def mlse(r, h):
    """Viterbi equaliser: r_k = sum h_i c_{k-i}, c = +-1; returns soft-ish values (+ = bit 0) of each symbol."""
    L = len(h)
    S = 1 << (L - 1)                                         # state = the last L-1 bits (newest in bit 0)
    ns = np.arange(S)
    b = ns & 1                                               # the new bit that leads into state ns
    pred = np.stack(((ns >> 1), (ns >> 1) | (S >> 1)))       # its two predecessors (the oldest bit 0 / 1)
    # expected sample for each (predecessor choice, new state): h0 c_new + sum h_i c_(older bits of predecessor)
    exp = np.zeros((2, S), complex)
    for p in (0, 1):
        v = h[0] * (1 - 2 * b)
        for i in range(1, L):
            v = v + h[i] * (1 - 2 * ((pred[p] >> (i - 1)) & 1))
        exp[p] = v
    T = len(r)
    metric = np.zeros(S)
    back = np.zeros((T, S), np.int8)
    for t in range(T):
        cost = metric[pred] + np.abs(r[t] - exp) ** 2           # (2, S)
        pick = cost[1] < cost[0]
        metric = np.where(pick, cost[1], cost[0])
        back[t] = pick
    s = int(np.argmin(metric))
    bits = np.zeros(T, np.uint8)
    for t in range(T - 1, -1, -1):
        bits[t] = s & 1
        s = int(pred[int(back[t][s]), s])
    return bits


class _Rot:
    """The samples x shifted by -df Hz, computed only for the samples read (x[slice] or x[index array])."""

    def __init__(self, x, df):
        self.x, self.w = x, -2 * np.pi * df / FS

    def __len__(self):
        return len(self.x)

    def __getitem__(self, k):
        idx = np.arange(*k.indices(len(self.x))) if isinstance(k, slice) else np.asarray(k)
        return self.x[idx] * np.exp(1j * self.w * idx)


_SYNC_C = 1 - 2.0 * SYNC_BITS
SCH_SPAN = 80                                    # symbols searched each side of the expected SCH start


def find_sch(x, guess):
    """Start sample of the SCH burst expected near guess: the derotated samples correlated with the 64 sync bits at
    each sample phase, then the best LS channel fit within +-2 symbols of the peak; None when nothing fits."""
    lo = guess - SCH_SPAN * SPS
    n_sym = 2 * SCH_SPAN + 148
    if lo < 0 or lo + n_sym * SPS >= len(x):
        return None
    best = None
    for ph in range(SPS):
        r = x[lo + ph: lo + ph + n_sym * SPS: SPS][:n_sym] * (1j ** -np.arange(n_sym)).astype(complex)
        c = np.abs(np.correlate(r, _SYNC_C, "valid"))            # peak where the sync bits start (symbol 42)
        k = int(np.argmax(c))
        if best is None or c[k] > best[0]:
            best = (c[k], lo + ph + (k - 42) * SPS)
    top = None
    for off in range(-2 * SPS, 2 * SPS + 1):
        r = derotate(x, best[1] + off, 148, 0)
        if r is None:
            continue
        h, e = chan_est(r, SYNC_BITS, 42)
        score = float(np.sum(np.abs(h) ** 2)) / (e + 1e-12)
        if top is None or score > top[0]:
            top = (score, best[1] + off)
    return top[1] if top and top[0] > 2 else None


def demod_burst(x, start, train, tpos, search=6):
    """Bits (148) of the burst near start, the timing refined on the training sequence at tpos: (bits, start, snr dB)."""
    best = None
    for off in range(-search * SPS, search * SPS + 1):
        r = derotate(x, start + off, 148, 0)
        if r is None:
            continue
        h, e = chan_est(r, train, tpos)
        p = float(np.sum(np.abs(h) ** 2))
        score = p / (e + 1e-12)
        if best is None or score > best[0]:
            best = (score, off, r, h, e)
    if best is None:
        return None
    score, off, r, h, e = best
    bits = mlse(r, h)
    return bits, start + off, 10 * np.log10(score)


# ---------------------------------------------------------------- channel coding (TS 45.003)

def conv_decode(soft, n):
    """Viterbi of the rate 1/2, K = 5 code G0 = 1 + D3 + D4, G1 = 1 + D + D3 + D4 (+ = bit 0), n output bits; the
    encoder starts and ends in state 0 (tail bits)."""
    sm = soft.reshape(n, 2)
    metric = np.full(16, -1e9)
    metric[0] = 0
    back = np.zeros((n, 16), np.int8)
    for t in range(n):
        cand = metric[_CC_PRED] + _CC_OUT @ sm[t]              # (2, 16)
        pick = cand[1] > cand[0]
        metric = np.where(pick, cand[1], cand[0])
        back[t] = pick
    s = 0
    out = np.zeros(n, np.uint8)
    for t in range(n - 1, -1, -1):
        out[t] = s & 1
        s = int(_CC_PRED[int(back[t][s]), s])
    return out


# state = u(k-1..k-4) with u(k-1) in bit 0; state ns is reached with the bit ns & 1 from (ns >> 1) | (0 or 8)
_CC_NS = np.arange(16)
_CC_PRED = np.stack(((_CC_NS >> 1), (_CC_NS >> 1) | 8))


def _cc_out(p, ns):
    s, b = int(_CC_PRED[p, ns]), ns & 1
    u1, u3, u4 = s & 1, (s >> 2) & 1, (s >> 3) & 1
    return 1 - 2 * (b ^ u3 ^ u4), 1 - 2 * (b ^ u1 ^ u3 ^ u4)


_CC_OUT = np.array([[_cc_out(p, ns) for ns in range(16)] for p in (0, 1)], float)   # (2, 16, 2)


def _poly_rem(bits, poly, deg):
    """Remainder of bits(D) * D^deg divided by poly (bit i of poly = coefficient of D^i); first bit = highest power."""
    reg = 0
    for b in list(bits) + [0] * deg:
        reg = (reg << 1) | int(b)
        if reg >> deg & 1:
            reg ^= poly
    return reg & ((1 << deg) - 1)


SCH_POLY = (1 << 10) | (1 << 8) | (1 << 6) | (1 << 5) | (1 << 4) | (1 << 2) | 1
FIRE_POLY = (1 << 40) | (1 << 26) | (1 << 23) | (1 << 17) | (1 << 3) | 1


def _check(bits, nd, poly, deg):
    rem = _poly_rem(bits[:nd], poly, deg) ^ ((1 << deg) - 1)          # parity bits are inverted
    par = int("".join(map(str, bits[nd:nd + deg])), 2)
    return rem == par


def decode_sch(bits):
    """SCH burst bits (148) -> dict (bsic, ncc, bcc, t1, t2, t3, fn) or None."""
    e = np.concatenate((bits[3:42], bits[106:145]))
    u = conv_decode(1 - 2.0 * e, 39)
    if not _check(u, 25, SCH_POLY, 10):
        return None
    d = [int(b) for b in u[:25]]
    ncc = (d[7] << 2) | (d[6] << 1) | d[5]
    bcc = (d[4] << 2) | (d[3] << 1) | d[2]
    t1 = (d[1] << 10) | (d[0] << 9) | (d[15] << 8) | (d[14] << 7) | (d[13] << 6) | (d[12] << 5) | (d[11] << 4) \
        | (d[10] << 3) | (d[9] << 2) | (d[8] << 1) | d[23]
    t2 = (d[22] << 4) | (d[21] << 3) | (d[20] << 2) | (d[19] << 1) | d[18]
    t3 = 10 * ((d[17] << 2) | (d[16] << 1) | d[24]) + 1
    fn = 51 * 26 * t1 + 51 * ((t3 - t2) % 26) + t3
    return {"ncc": int(ncc), "bcc": int(bcc), "bsic": int(ncc * 8 + bcc), "t1": int(t1), "t2": int(t2), "t3": int(t3),
            "fn": int(fn)}


def decode_cch(bursts):
    """4 normal bursts (148 bits each) of a BCCH block -> 23 bytes or None (fire code failed)."""
    c = np.zeros(456)
    for k in range(456):
        B = k % 4
        j = 2 * ((49 * k) % 57) + ((k % 8) // 4)
        e = bursts[B]
        bit = e[3 + j] if j < 57 else e[88 + (j - 57)]
        c[k] = 1 - 2.0 * bit
    u = conv_decode(c, 228)
    if not _check(u, 184, FIRE_POLY, 40):
        return None
    d = u[:184]
    return bytes(int(sum(int(d[8 * i + b]) << b for b in range(8))) for i in range(23))


# ---------------------------------------------------------------- System Information (TS 44.018)

def _plmn(b):
    mcc = f"{b[0] & 15}{b[0] >> 4}{b[1] & 15}"
    mnc3 = b[1] >> 4
    mnc = f"{b[2] & 15}{b[2] >> 4}" + ("" if mnc3 == 15 else str(mnc3))
    return mcc, mnc


def freq_list(b):
    """ARFCNs of a 16 byte cell channel / neighbour cell description (TS 44.018, 10.5.2.1b and 10.5.2.13)."""
    v = int.from_bytes(b[:16], "big")

    def bits(pos, n):                            # n bits from bit pos (0 = the first bit of the first byte)
        return (v >> (128 - pos - n)) & ((1 << n) - 1)

    if b[0] & 0xC0 == 0:                         # bit map 0: ARFCN 124 ... 1 (GSM-900)
        return [n for n in range(1, 125) if (v >> (n - 1)) & 1]
    if b[0] & 0xC8 == 0x80:                      # 1024 range: absolute ARFCNs, bit F0 = ARFCN 0
        rng, pos, orig = 1024, 6, 0
        out = [0] if bits(5, 1) else []
    elif b[0] & 0xCE in (0x88, 0x8A, 0x8C, 0x8E):
        orig, pos = bits(7, 10), 17
        out = [orig]
        if b[0] & 0xCE == 0x8E:                  # variable bit map: the 111 ARFCNs after the first one
            return sorted(out + [(orig + i) % 1024 for i in range(1, 112) if bits(pos + i - 1, 1)])
        rng = {0x88: 512, 0x8A: 256, 0x8C: 128}[b[0] & 0xCE]
    else:
        return []
    w = {}                                       # W(1), W(2) ...: a binary tree, each level one bit shorter
    k, width = 1, rng.bit_length() - 1
    while True:
        n = width - (k.bit_length() - 1)
        if n < 1 or pos + n > 128 or bits(pos, n) == 0:
            break
        w[k] = bits(pos, n)
        pos, k = pos + n, k + 1
    for k in w:
        f, i = w[k], k
        while i > 1:
            top = 1 << (i.bit_length() - 1)
            left = 2 * i < 3 * top
            i -= top // 2 if left else top       # the parent
            lev = rng >> (i.bit_length() - 1)
            f = (f + w[i] - (lev // 2 if left else 0) - 1) % (lev - 1) + 1
        out.append((orig + f) % 1024)
    return sorted(set(out))


SI_DETAILS = ("t3212_min", "rxlev_min", "txpwr_max", "hyst_db", "barred", "no_emergency", "gprs")


def _rach(b):
    """Cell barred / emergency calls not allowed, from the RACH control parameters (3 bytes)."""
    return {"barred": bool(b[0] & 2), "no_emergency": bool(b[1] & 4)}


def _selection(b):
    """Cell selection parameters (2 bytes): lowest level (dBm), highest power level of a phone, hysteresis (dB)."""
    return {"hyst_db": (b[0] >> 5) * 2, "txpwr_max": b[0] & 31, "rxlev_min": (b[1] & 63) - 110}


def _si3_gprs(rest):
    """GPRS indicator of the SI3 rest octets; L / H bits are relative to the padding 0x2B."""
    v = int.from_bytes(rest, "big")
    n = 8 * len(rest)
    pad = int.from_bytes(b"\x2b" * len(rest), "big")

    def high(pos):
        return bool(((v ^ pad) >> (n - 1 - pos)) & 1)

    pos = 1 + (15 if high(0) else 0)             # optional selection parameters
    pos += 1 + (2 if high(pos) else 0)           # power offset
    pos += 2                                     # SI2ter, early classmark sending
    pos += 1 + (3 if high(pos) else 0)           # where SI9 is
    return high(pos)


def parse_si(msg):
    """Fields of a BCCH message (23 bytes: L2 pseudo length, then the RR message)."""
    if len(msg) < 23 or msg[1] != 0x06:
        return None
    mt = msg[2]
    if mt == 0x1B:                               # SI3: cell identity, LAI, control channel, selection, RACH
        mcc, mnc = _plmn(msg[5:8])
        return {"si": 3, "ci": (msg[3] << 8) | msg[4], "mcc": mcc, "mnc": mnc, "lac": (msg[8] << 8) | msg[9],
                "t3212_min": msg[12] * 6, **_selection(msg[14:16]), **_rach(msg[16:19]), "gprs": _si3_gprs(msg[19:23])}
    if mt == 0x1C:                               # SI4: LAI, selection, RACH
        mcc, mnc = _plmn(msg[3:6])
        return {"si": 4, "mcc": mcc, "mnc": mnc, "lac": (msg[6] << 8) | msg[7], **_selection(msg[8:10]),
                **_rach(msg[10:13])}
    if mt == 0x19:                               # SI1: the channels of the cell
        return {"si": 1, "arfcns": freq_list(msg[3:19])}
    if mt in (0x1A, 0x02, 0x03):                 # SI2, 2bis, 2ter: the BCCH channels of the neighbour cells
        return {"si": {0x1A: 2, 0x02: "2bis", 0x03: "2ter"}[mt], "neigh": freq_list(msg[3:19])}
    return {"si": {0x07: "2quater", 0x00: "13"}.get(mt, f"0x{mt:02x}")}


def scan_channel(x):
    """All that can be read from the samples x of one channel (at FS): dict with sch, si list, level, snr."""
    out = {"fcch": 0, "sch": None, "si": [], "freq_off": None, "snr": None}
    fc = find_fcch(x)
    out["fcch"] = len(fc)
    if not fc:
        return out
    # 1) the exact burst timing from the SCH training sequence (the FCCH start found above is rough), after the
    #    rough frequency offset is taken out (only from the samples read: _Rot)
    df0 = float(np.median([f for _, f in fc]))
    x0 = _Rot(x, df0)
    starts = []
    for start, _ in fc:
        s = find_sch(x0, start + FRAME)
        if s is not None:
            starts.append(s)
    if not starts:
        out["freq_off"] = round(df0)
        return out
    # 2) the frequency offset from the whole FCCH bursts, now that their position is known
    acc = 0j
    for s in starts:
        f0 = s - FRAME + 5 * SPS
        seg = x[f0:f0 + 136 * SPS]
        if len(seg) > FINE_LAG:
            acc += np.sum(seg[FINE_LAG:] * np.conj(seg[:-FINE_LAG]))
    out["freq_off"] = round(_lag_df(acc, df0) if acc else df0)
    x = _Rot(x, out["freq_off"])
    snrs = []
    for start in starts:
        r = demod_burst(x, start, SYNC_BITS, 42, search=1)
        if r is None:
            continue
        bits, sstart, snr = r
        sch = decode_sch(bits)
        if sch is None:
            continue
        out["sch_ok"] = out.get("sch_ok", 0) + 1
        out.setdefault("t3s", []).append(sch["t3"])
        snrs.append(snr)
        out["sch"] = sch
        if sch["t3"] != 1:
            continue                                         # BCCH (frames 2..5) only follows the SCH of frame 1
        bursts = []
        for f in range(1, 5):
            b = demod_burst(x, sstart + f * FRAME, TSC[sch["bcc"]], 61, search=2)
            if b is None:
                break
            bursts.append(b[0])
        if len(bursts) == 4:
            msg = decode_cch(bursts)
            out["bcch"] = out.get("bcch", 0) + 1
            if msg is None:
                out["bcch_bad"] = out.get("bcch_bad", 0) + 1
            else:
                si = parse_si(msg)
                if si:
                    si["tc"] = ((sch["fn"] + 1) // 51) % 8
                    out["si"].append(si)
    if snrs:
        out["snr"] = round(float(np.median(snrs)), 1)
    return out
