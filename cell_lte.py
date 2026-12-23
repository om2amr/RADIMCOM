"""LTE cell search for CELL SCAN (cellscan.py): PSS / SSS -> physical cell id, PBCH -> MIB.

Only the 6 central resource blocks (1.08 MHz) are needed, so everything runs at 1.92 MS/s (FFT 128, 15 kHz
subcarriers), which an RTL dongle gives. Written from 3GPP TS 36.211 (sequences, CRS, PBCH mapping) and TS 36.212
(PBCH coding); srsRAN only served as a check.

  * PSS: Zadoff-Chu, roots 25 / 29 / 34 (N_ID_2 = 0 / 1 / 2), last OFDM symbol of slots 0 and 10;
  * SSS: two interleaved m-sequences (N_ID_1 = 0..167), the symbol before the PSS; which half of the frame tells
    subframe 0 from 5 (frame timing);
  * PBCH: slot 1, symbols 0..3, 72 subcarriers; MIB = bandwidth, PHICH, SFN, number of antenna ports (CRC mask).
"""
import numpy as np
from fractions import Fraction
from scipy.signal import resample_poly

FS = 1920000          # samples / s of the 6 central RBs
N = 128               # FFT size at FS
CP0, CP = 10, 9       # normal cyclic prefix: first symbol of a slot, the other six
SLOT = CP0 + N + 6 * (CP + N)    # 960 samples = 0.5 ms
FRAME = 20 * SLOT                 # 19200 samples = 10 ms
PSS_ROOTS = (25, 29, 34)


# ---------------------------------------------------------------- sequences (TS 36.211 6.11)

def pss_seq(nid2):
    """62 PSS values d(n) (TS 36.211 6.11.1.1)."""
    u = PSS_ROOTS[nid2]
    n = np.arange(62)
    m = np.where(n < 31, n * (n + 1), (n + 1) * (n + 2))
    return np.exp(-1j * np.pi * u * m / 63)


def _mseq(taps):
    """x(i+5) = sum of x(i+t) for t in taps (mod 2), x(0..4) = 0,0,0,0,1; returns 1 - 2x (31 values)."""
    x = [0, 0, 0, 0, 1] + [0] * 26
    for i in range(26):
        x[i + 5] = sum(x[i + t] for t in taps) % 2
    return 1 - 2 * np.array(x)


_S_T = _mseq((2, 0))           # s~: x(i+5) = x(i+2) + x(i)
_C_T = _mseq((3, 0))           # c~: x(i+5) = x(i+3) + x(i)
_Z_T = _mseq((4, 2, 1, 0))     # z~: x(i+5) = x(i+4) + x(i+2) + x(i+1) + x(i)


def _m0m1(nid1):
    qp = nid1 // 30
    q = (nid1 + qp * (qp + 1) // 2) // 30
    mp = nid1 + q * (q + 1) // 2
    m0 = mp % 31
    return m0, (m0 + mp // 31 + 1) % 31


def sss_seq(nid1, nid2, sf5=False):
    """62 SSS values of subframe 0 (or 5 when sf5) (TS 36.211 6.11.2.1)."""
    m0, m1 = _m0m1(nid1)
    i = np.arange(31)
    s0, s1 = _S_T[(i + m0) % 31], _S_T[(i + m1) % 31]
    c0, c1 = _C_T[(i + nid2) % 31], _C_T[(i + nid2 + 3) % 31]
    z0, z1 = _Z_T[(i + m0 % 8) % 31], _Z_T[(i + m1 % 8) % 31]
    d = np.empty(62)
    if not sf5:
        d[0::2], d[1::2] = s0 * c0, s1 * c1 * z0
    else:
        d[0::2], d[1::2] = s1 * c0, s0 * c1 * z1
    return d


SSS_TABLE = np.array([[sss_seq(n1, n2, sf5) for n1 in range(168) for sf5 in (False, True)] for n2 in range(3)])
# SSS_TABLE[nid2][2 * nid1 + sf5] -> 62 values


def map62(d):
    """62 values on the subcarriers -31..-1, +1..+31 of an FFT N (index 0 = DC)."""
    X = np.zeros(N, complex)
    X[np.arange(-31, 0) % N] = d[:31]
    X[np.arange(1, 32)] = d[31:]
    return X


def take62(X):
    return np.concatenate((X[np.arange(-31, 0) % N], X[1:32]))


PSS_TIME = [np.fft.ifft(map62(pss_seq(k))) for k in range(3)]    # 128 samples each, no CP


# ---------------------------------------------------------------- front end

def mix(iq, offset_hz, fs, blk=4096, n0=0):
    """iq moved down by offset_hz, in complex64 (an outer product of two short tables: no array of phases as long
    as iq in float64); n0 = the index of iq[0] in a longer signal (the phase goes on from there)."""
    n = len(iq)
    nb = -(-n // blk)
    w = -2 * np.pi * offset_hz / fs
    a = np.exp(1j * w * np.arange(blk)).astype(np.complex64)
    b = np.exp(1j * w * (n0 + blk * np.arange(nb))).astype(np.complex64)
    out = np.empty(nb * blk, np.complex64)
    out[:n] = iq
    out[n:] = 0
    out = out.reshape(nb, blk)
    out *= b[:, None]
    out *= a[None, :]
    return out.reshape(-1)[:n]


def resample_mix(iq, fs, offset_hz, up, down, block=200000):
    """mix + resample_poly in blocks of ~block input samples (+ an overlap for the filter), so that the temporary arrays
    stay small: the blocks start on multiples of down, so each block's output lands exactly after the one before."""
    n = len(iq)
    blk = max(1, block // down) * down
    pad = down * max(1, -(-10 * max(up, down) // (up * down)) + 1)     # >= the half length of the filter (inputs)
    n_out = -(-n * up // down)
    out = np.empty(n_out, np.complex64)
    for s in range(0, n, blk):
        a, b = max(0, s - pad), min(n, s + blk + pad)
        y = resample_poly(mix(iq[a:b], offset_hz, fs, n0=a), up, down)    # complex64 in, complex64 out
        o0 = (s - a) * up // down
        o1 = o0 + (min(n, s + blk) - s) * up // down
        k0 = s * up // down
        k1 = min(n_out, k0 + o1 - o0)
        out[k0:k1] = y[o0:o0 + k1 - k0]
    return out


def to_lte(iq, fs, offset_hz):
    """The band around offset_hz (from the centre of iq) at FS samples/s."""
    r = Fraction(FS, int(fs)).limit_denominator(1000)
    return resample_mix(iq, fs, offset_hz, r.numerator, r.denominator)


def symbol(x, start, cfo):
    """FFT of the 128 samples from start (the CP already skipped), CFO removed."""
    n = np.arange(start, start + N)
    return np.fft.fft(x[start:start + N] * np.exp(-2j * np.pi * cfo / FS * n))


def sss_detect(x, pss_pos, nid2, cfo):
    """N_ID_1 and the half frame from the SSS just before the PSS at pss_pos: (nid1, sf5, quality 0..1)."""
    sss_pos = pss_pos - (N + CP)
    if sss_pos < 0:
        return None
    h = take62(symbol(x, pss_pos, cfo)) / pss_seq(nid2)          # channel from the PSS
    y = take62(symbol(x, sss_pos, cfo)) * np.conj(h)
    m = SSS_TABLE[nid2] @ y                                       # 336 hypotheses
    a = np.abs(m)
    i = int(np.argmax(a))
    return i // 2, bool(i % 2), float(a[i] / (np.sum(np.abs(y)) + 1e-12))


# ---------------------------------------------------------------- Gold sequence, CRS (TS 36.211 7.2, 6.10.1)

def gold(c_init, length):
    """Pseudo-random sequence c(n) of TS 36.211 7.2 (Nc = 1600)."""
    nc = 1600
    tot = nc + length
    x1 = np.zeros(tot + 31, np.uint8)
    x2 = np.zeros(tot + 31, np.uint8)
    x1[0] = 1
    for i in range(31):
        x2[i] = (c_init >> i) & 1
    for n in range(tot):
        x1[n + 31] = x1[n + 3] ^ x1[n]
        x2[n + 31] = x2[n + 3] ^ x2[n + 2] ^ x2[n + 1] ^ x2[n]
    return x1[nc:nc + length] ^ x2[nc:nc + length]


NRB_MAX = 110


def crs_values(pci, ns, l):
    """The 12 CRS values of the 6 central RBs in slot ns, symbol l (r(m') with m' = m + 110 - 6)."""
    c = gold(1024 * (7 * (ns + 1) + l + 1) * (2 * pci + 1) + 2 * pci + 1, 4 * NRB_MAX)
    m = np.arange(12) + NRB_MAX - 6
    return ((1 - 2.0 * c[2 * m]) + 1j * (1 - 2.0 * c[2 * m + 1])) / np.sqrt(2)


def take72(X):
    """The 72 subcarriers of the 6 central RBs (DC skipped), lowest first."""
    return np.concatenate((X[np.arange(-36, 0) % N], X[1:37]))


def _interp(pos, val):
    k = np.arange(72)
    return np.interp(k, pos, val.real) + 1j * np.interp(k, pos, val.imag)


def sym_off(l):
    """Data start of symbol l (0..6) from the start of its slot."""
    return CP0 + N + (l - 1) * (CP + N) + CP if l else CP0


def cp_cfo(x, start, n_sym=140):
    """Fine CFO (Hz, ±7.5 kHz) from the cyclic prefixes of n_sym symbols from a slot start."""
    acc = 0j
    pos = start
    for s in range(n_sym):
        cp = CP0 if s % 7 == 0 else CP
        if pos + cp + N > len(x):
            break
        a = x[pos:pos + cp]
        acc += np.vdot(x[pos + N:pos + N + cp], a)
        pos += cp + N
    return float(-np.angle(acc) / (2 * np.pi * N / FS))


def channel(x, slot_start, pci, ns, cfo):
    """Channel estimates [port][symbol 0..3] over the 72 subcarriers from the CRS of ports 0 and 1 in symbols 0 and
    4: interpolated in frequency, then linearly in time."""
    vs = pci % 6
    est = {}
    for l in (0, 4):
        Y = take72(symbol(x, slot_start + sym_off(l), cfo))
        r = crs_values(pci, ns, l)
        for port in (0, 1):
            v = (0 if l == 0 else 3) if port == 0 else (3 if l == 0 else 0)
            k = 6 * np.arange(12) + (v + vs) % 6
            est[port, l] = _interp(k, Y[k] / r)
    return [[est[p, 0] + (est[p, 4] - est[p, 0]) * l / 4 for l in range(4)] for p in (0, 1)]


# ---------------------------------------------------------------- PBCH (TS 36.211 6.6, TS 36.212 5.3.1)

def pbch_res(pci):
    """(symbol, subcarrier index 0..71) of the 240 PBCH REs in their order."""
    vs = pci % 3
    res = []
    for l in range(4):
        for k in range(72):
            if l < 2 and k % 3 == vs:
                continue                 # reserved for the CRS of 4 ports
            res.append((l, k))
    return res


def pbch_symbols(x, frame_start, pci, cfo):
    """The 240 received PBCH REs and the channel at each: (y, h0, h1)."""
    slot = frame_start + SLOT                                     # slot 1
    Y = [take72(symbol(x, slot + sym_off(l), cfo)) for l in range(4)]
    h = channel(x, slot, pci, 1, cfo)
    res = pbch_res(pci)
    y = np.array([Y[l][k] for l, k in res])
    return y, np.array([h[0][l][k] for l, k in res]), np.array([h[1][l][k] for l, k in res])


def equalize(y, h0, h1, ports):
    """QPSK soft symbols for 1 port (MRC) or 2 ports (SFBC, TS 36.211 6.3.4.3)."""
    if ports == 1:
        return y * np.conj(h0)
    r0, r1 = y[0::2], y[1::2]
    g0, g1 = h0[0::2], h1[0::2]
    x = np.empty_like(y)
    x[0::2] = np.conj(g0) * r0 + g1 * np.conj(r1)
    x[1::2] = np.conj(g0) * r1 - g1 * np.conj(r0)
    return x


def qpsk_soft(x):
    s = np.empty(2 * len(x))
    s[0::2], s[1::2] = x.real, x.imag
    return s / (np.mean(np.abs(s)) + 1e-12)                       # + = bit 0


# rate matching of the convolutional code (TS 36.212 5.1.4.2)
_PERM = [1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31, 0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6,
         22, 14, 30]


def _rm_index(D):
    """For the circular buffer of the 3 streams of length D: the coded bit (3 * k + stream) of each buffer place,
    -1 for the dummy (null) places."""
    C = 32
    R = -(-D // C)
    nd = R * C - D
    out = []
    for s in range(3):
        y = [-1] * nd + [3 * k + s for k in range(D)]
        mat = [y[r * C:(r + 1) * C] for r in range(R)]
        out += [mat[r][_PERM[c]] for c in range(C) for r in range(R)]
    return [i for i in out if i >= 0]


_RM40 = np.array(_rm_index(40))


def rate_dematch(soft, D=40):
    """Soft bits of the 3*D coded bits (interleaved d0 d1 d2 per input bit) from E received soft bits."""
    idx = _RM40 if D == 40 else np.array(_rm_index(D))
    out = np.zeros(3 * D)
    np.add.at(out, idx[np.arange(len(soft)) % len(idx)], soft)
    return out


# tail-biting convolutional code, K = 7, G = 133, 171, 165 (octal) (TS 36.212 5.1.3.1)
_G = (0o133, 0o171, 0o165)


def _parity(v):
    return bin(v).count("1") & 1


# state = the last 6 input bits, newest in bit 5; input b gives register (b << 6) | state
_OUT = np.array([[[1 - 2 * _parity(((b << 6) | s) & g) for g in _G] for b in (0, 1)] for s in range(64)])  # [s][b][3]
_NEXT = np.array([[((b << 5) | (s >> 1)) for b in (0, 1)] for s in range(64)])


def conv_encode(bits):
    s = 0
    for b in bits[-6:]:
        s = (b << 5) | (s >> 1)
    out = []
    for b in bits:
        out += [(1 - o) // 2 for o in _OUT[s][b]]
        s = _NEXT[s][b]
    return out


def viterbi_tb(soft, D):
    """Tail-biting Viterbi (wrap-around, 3 passes) of 3*D soft bits (+ = 0): the D decoded bits."""
    sm = soft.reshape(D, 3)
    seq = np.concatenate((sm, sm, sm))
    T = len(seq)
    metric = np.zeros(64)
    prev = np.zeros((T, 64), np.int16)
    bitd = np.zeros((T, 64), np.uint8)
    # predecessors of each state: ns = (b << 5) | (s >> 1) -> s in {2*(ns & 31), 2*(ns & 31) + 1}, b = ns >> 5
    ns = np.arange(64)
    p0, p1 = 2 * (ns & 31), 2 * (ns & 31) + 1
    b = ns >> 5
    o0, o1 = _OUT[p0, b], _OUT[p1, b]
    for t in range(T):
        m0 = metric[p0] + o0 @ seq[t]
        m1 = metric[p1] + o1 @ seq[t]
        pick = m1 > m0
        metric = np.where(pick, m1, m0)
        prev[t] = np.where(pick, p1, p0)
        bitd[t] = b
    s = int(np.argmax(metric))
    bits = np.zeros(T, np.uint8)
    for t in range(T - 1, -1, -1):
        bits[t] = bitd[t][s]
        s = prev[t][s]
    return bits[D:2 * D]


def crc16(bits):
    """CRC16 of TS 36.212 5.1.1 (D^16 + D^12 + D^5 + 1), register 0."""
    reg = 0
    for b in bits:
        fb = ((reg >> 15) & 1) ^ int(b)
        reg = (reg << 1) & 0xFFFF
        if fb:
            reg ^= 0x1021
    return reg


ANT_MASK = {1: 0x0000, 2: 0xFFFF, 4: 0x5555}
BANDWIDTH = {0: 1.4, 1: 3, 2: 5, 3: 10, 4: 15, 5: 20}
_SCR = {}


def decode_mib(x, frame_start, pci, cfo):
    """MIB of the frame starting at frame_start: dict or None (CRC failed)."""
    if frame_start < 0 or frame_start + 2 * SLOT > len(x):
        return None
    if pci not in _SCR:
        _SCR[pci] = 1 - 2.0 * gold(pci, 1920)
    y, h0, h1 = pbch_symbols(x, frame_start, pci, cfo)
    for ports in (2, 1):
        soft = qpsk_soft(equalize(y, h0, h1, ports))
        for j in range(4):                                       # SFN mod 4 unknown: 4 parts of the scrambling
            d = viterbi_tb(rate_dematch(soft * _SCR[pci][480 * j:480 * (j + 1)]), 40)
            crc = crc16(d[:24])
            rx = int("".join(map(str, d[24:])), 2)
            for n_ant, mask in ANT_MASK.items():
                if crc ^ mask == rx:
                    v = int("".join(map(str, d[:24])), 2)
                    bw = BANDWIDTH.get(v >> 21)
                    return {"ports": n_ant, "bw_mhz": bw, "phich_ext": bool((v >> 20) & 1),
                            "phich_ng": ("1/6", "1/2", "1", "2")[(v >> 18) & 3], "sfn": (((v >> 10) & 0xFF) << 2) | j}
    return None


def pss_search(x):
    """Correlation of x (at FS) with the 3 PSS: returns (nid2, position of the symbol start without CP, peak/mean,
    CFO Hz from the phase between the two halves)."""
    best = None
    L = len(x)
    nfft = 1 << int(np.ceil(np.log2(L + N)))
    Xf = np.fft.fft(x, nfft)
    p = np.convolve(np.abs(x) ** 2, np.ones(N), "valid")       # energy of each 128 window
    for k in range(3):
        h = PSS_TIME[k]
        h1, h2 = np.zeros(N, complex), np.zeros(N, complex)
        h1[:N // 2], h2[N // 2:] = h[:N // 2], h[N // 2:]
        c1 = np.fft.ifft(Xf * np.conj(np.fft.fft(h1, nfft)))[:L - N + 1]
        c2 = np.fft.ifft(Xf * np.conj(np.fft.fft(h2, nfft)))[:L - N + 1]
        m = np.abs(c1 + c2) ** 2 / (p * np.sum(np.abs(h) ** 2) + 1e-12)     # normalised 0..1
        i = int(np.argmax(m))
        if best is None or m[i] > best[2]:
            cfo = np.angle(c2[i] * np.conj(c1[i])) / (2 * np.pi * (N / 2) / FS)
            best = (k, i, float(m[i]), float(cfo))
    return best
