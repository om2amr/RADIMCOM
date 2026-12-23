"""NB-IoT cells for CELL SCAN (cellscan.py): NPSS -> timing and CFO, NSSS -> physical cell id (0..503), NPBCH -> MIB-NB,
NPDSCH -> SIB1-NB (networks, tracking area, cell identity).

Written from 3GPP TS 36.211 10.2.7 (NPSS / NSSS) and 10.2.8 (the half-subcarrier shift of the NB-IoT downlink);
srsRAN only served as a check of the Hadamard rows of the NSSS. Uses the LTE numerology of cell_lte (1.92 MS/s,
FFT 128, normal CP): an NB-IoT carrier is one 180 kHz PRB, its 12 subcarriers at (k + 1/2) x 15 kHz, k = -6..5,
around the carrier centre.

  * NPSS: subframe 5 of every frame, symbols 3..13 on subcarriers 0..10: Zadoff-Chu 11, root 5, times a cover code;
    found by a differential correlation over its 11 symbols (keeps a CFO of several kHz);
  * NSSS: subframe 9 of the even frames, symbols 3..13 on all 12 subcarriers: Zadoff-Chu 131 (root from the cell id)
    times a Hadamard row (rows 0 / 31 / 63 / 127) and a phase ramp that tells the frame number mod 8.
"""
import numpy as np

import cell_lte as L

N = L.N
FS = L.FS
SUBFRAME = 2 * L.SLOT
COVER = np.array([1, 1, 1, 1, -1, -1, 1, 1, 1, -1, 1])
HALF_SC = 7500.0                     # NB-IoT subcarriers sit half a subcarrier off the LTE grid


def sf_sym_off(l):
    """Data start (CP skipped) of symbol l (0..13) of a subframe."""
    return (l // 7) * L.SLOT + L.sym_off(l % 7)


def _bins(n_sc):
    """FFT bins of subcarriers 0..n_sc-1 of the PRB (k = i - 6) after the half-subcarrier shift."""
    return (np.arange(n_sc) - 6) % N


NPSS_ZC = np.exp(-1j * np.pi * 5 * np.arange(11) * (np.arange(11) + 1) / 11)
_X = np.zeros(N, complex)
_X[_bins(11)] = NPSS_ZC
NPSS_TIME = np.fft.ifft(_X)                  # one NPSS symbol (no CP, no cover sign)


def to_nb(iq, fs, offset_hz):
    """The NB-IoT carrier whose centre is offset_hz from the centre of iq, at FS, its subcarriers on FFT bins."""
    return L.to_lte(iq, fs, offset_hz + HALF_SC)


def _half_rot(n):
    """The phase of the half-subcarrier tone over n samples. The NB-IoT symbols start that tone again at each symbol
    (TS 36.211 10.2.8: t counted from the symbol start), the continuous mixing of to_nb does not: each symbol whose
    data starts at sample n is multiplied back by _half_rot(n)."""
    return np.exp(2j * np.pi * HALF_SC * n / FS)


def npss_search(x):
    """Differential NPSS correlation: (subframe start sample, quality 0..1, CFO Hz) of the best match."""
    Lx = len(x)
    nfft = 1 << int(np.ceil(np.log2(Lx + N)))
    c = np.fft.ifft(np.fft.fft(x, nfft) * np.conj(np.fft.fft(NPSS_TIME, nfft)))[:Lx - N + 1]
    e = np.convolve(np.abs(x) ** 2, np.ones(N), "valid")
    return _npss_metric(c, e)


SCAN_NFFT = 49152                 # 1.92 MS/s / 49152 = 39.0625 Hz: 2.5 kHz and 100 kHz are whole bins
SCAN_BIN = FS / SCAN_NFFT
SCAN_HALF_HZ = 97.5e3             # the 180 kHz carrier and a little more (its offset)
_NPSS_F = np.fft.fft(NPSS_TIME, SCAN_NFFT)


def npss_scan(y, shifts_hz):
    """npss_search of y mixed down by each of shifts_hz (whole multiples of SCAN_BIN), with one FFT of y:
    the template moved up by the shift instead. y at most SCAN_NFFT - N samples. The quality is measured against the
    energy within +-SCAN_HALF_HZ of the carrier only: the LTE carrier right beside it, stronger the more traffic it has,
    must not lower it. Returns [(t, q, cfo)]."""
    Lx = len(y)
    Y = np.fft.fft(y, SCAN_NFFT)
    near = np.arange(-int(SCAN_HALF_HZ / SCAN_BIN), int(SCAN_HALF_HZ / SCAN_BIN) + 1)
    band = np.zeros(SCAN_NFFT // 8, complex)
    at8 = 8 * np.arange(len(band) + 1)
    mid = int(round(HALF_SC / SCAN_BIN))                            # y is HALF_SC off the carrier centre
    t = np.arange(Lx - N + 1)
    out = []
    for s in shifts_hz:
        k = int(round(s / SCAN_BIN))
        cp = np.fft.ifft(Y * np.conj(np.roll(_NPSS_F, k)))[:Lx - N + 1]
        band[near % len(band)] = Y[(near + k - mid) % SCAN_NFFT]    # at FS / 8, enough for an energy
        cum = np.interp(np.arange(Lx + 1), at8, np.concatenate(([0.0], np.cumsum(np.abs(np.fft.ifft(band)) ** 2))) / 8)
        e = cum[N:] - cum[:-N]                                      # sums of N samples
        c = cp * np.exp(-2j * np.pi * k * SCAN_BIN * t / FS)        # = the correlation of the mixed-down y
        out.append(_npss_metric(c, e))
    return out


def _npss_metric(c, e):
    offs = [sf_sym_off(l) for l in range(3, 14)]
    span = offs[-1]
    T = len(c) - span
    if T <= 0:
        return None
    acc = np.zeros(T, complex)
    pw = np.zeros(T)
    for i in range(1, 11):
        a = COVER[i] * c[offs[i]:offs[i] + T]
        b = COVER[i - 1] * c[offs[i - 1]:offs[i - 1] + T]
        acc += a * np.conj(b) * _half_rot(offs[i] - offs[i - 1])
    for i in range(11):
        pw += e[offs[i]:offs[i] + T]
    ref = np.sum(np.abs(NPSS_TIME) ** 2)
    q = np.abs(acc) / (pw * ref / 11 * 10 + 1e-12)
    t = int(np.argmax(q))
    # phase step between consecutive symbols: CFO x (symbol period); the step of the CP-shorter symbol is ~the same
    cfo = float(np.angle(acc[t]) / (2 * np.pi * (N + L.CP) / FS))
    return t, float(q[t]), cfo


def _hadamard_row(r):
    return np.array([(-1) ** bin(r & c).count("1") for c in range(128)])


_BQ = [_hadamard_row(r) for r in (0, 31, 63, 127)]


def nsss_seq(pci, theta):
    """132 NSSS values for cell id pci and theta_f index 0..3 (TS 36.211 10.2.7.2.1)."""
    n = np.arange(132)
    u = pci % 126 + 3
    q = pci // 126
    nn = n % 131
    return _BQ[q][n % 128] * np.exp(-2j * np.pi * (33 / 132 * theta) * n) * np.exp(-1j * np.pi * u * nn * (nn + 1) / 131)


NSSS_TABLE = np.array([[nsss_seq(p, th) for th in range(4)] for p in range(504)])   # (504, 4, 132)


def _sym(x, start, cfo):
    n = np.arange(start, start + N)
    return np.fft.fft(x[start:start + N] * np.exp(-2j * np.pi * cfo / FS * n)) * _half_rot(start)


def nsss_detect(x, npss_sf, cfo):
    """Cell id from the NSSS 4 subframes after the NPSS (even frame) or 14 (when the NPSS frame was odd):
    (pci, frame number mod 8 / 2 (theta), quality 0..1, the gap: 4 or 14) of the best of both."""
    # channel from the NPSS: 11 subcarriers, the 12th taken equal to the 11th
    h = np.zeros((11, 12), complex)
    for i, l in enumerate(range(3, 14)):
        Y = _sym(x, npss_sf + sf_sym_off(l), cfo)[_bins(12)]
        hl = Y[:11] / (COVER[i] * NPSS_ZC)
        h[i] = np.append(hl, hl[-1])
    hm = np.mean(h, axis=0)
    best = None
    for gap in (4, 14):
        sf = npss_sf + gap * SUBFRAME
        if sf + SUBFRAME > len(x):
            continue
        y = np.concatenate([_sym(x, sf + sf_sym_off(l), cfo)[_bins(12)] * np.conj(hm) for l in range(3, 14)])
        m = np.abs(NSSS_TABLE @ np.conj(y))                         # correlation with each hypothesis
        i = np.unravel_index(int(np.argmax(m)), m.shape)
        qv = float(m[i] / (np.sum(np.abs(y)) + 1e-12))
        if best is None or qv > best[2]:
            best = (int(i[0]), int(i[1]), qv, gap)
    return best


# ---------------------------------------------------------------- MIB-NB and SIB1-NB: whose cell it is
#
# TS 36.211 10.2.3 (NPDSCH), 10.2.4 (NPBCH), 10.2.6 (NRS), TS 36.212 6.4, TS 36.213 16.4.1 (where SIB1-NB is sent),
# TS 36.331 6.7 (the messages).

FRAME = L.FRAME
_SF_OFFS = np.array([sf_sym_off(l) for l in range(14)])
MODES = ("in-band", "in-band", "guard band", "standalone")       # operationModeInfo: same PCI, other PCI, ...
SIB1_REPS = (4, 8, 16)
SIB1_TBS = (208, 328, 440, 680)


def refine_cfo(x, npss_sf, cfo, frame):
    """The CFO from all the NPSS of x: the phase over 5 symbols (the one of npss_search is over a single symbol)."""
    acc = 0j
    t = npss_sf
    while t + SUBFRAME <= len(x):
        Y = subframe(x, int(round(t)), cfo)[3:14, :11] * np.conj(COVER[:, None] * NPSS_ZC)
        c = Y.sum(axis=1)
        acc += np.sum(c[5:] * np.conj(c[:-5]))
        t += frame
    return cfo + float(np.angle(acc)) * FS / (2 * np.pi * 5 * (N + L.CP))


def subframe(x, start, cfo):
    """The 14 x 12 resource elements of the subframe that starts at sample start."""
    at = start + _SF_OFFS
    idx = at[:, None] + np.arange(N)
    X = np.fft.fft(x[idx] * np.exp(-2j * np.pi * cfo / FS * idx), axis=1)
    return X[:, _bins(12)] * _half_rot(at)[:, None]


_NRS = {}


def nrs(pci, sf):
    """The 2 x 4 NRS values [slot symbol 5, 6, 12, 13][m = 0, 1] of subframe sf are the same for both ports."""
    if (pci, sf) not in _NRS:
        if len(_NRS) > 64:
            _NRS.clear()
        out = []
        for l in (5, 6, 12, 13):
            ns, ls = 2 * sf + l // 7, l % 7
            c = L.gold(1024 * (7 * (ns + 1) + ls + 1) * (2 * pci + 1) + 2 * pci + 1, 2 * (L.NRB_MAX + 1)).astype(float)
            m = np.arange(2) + L.NRB_MAX - 1
            out.append(((1 - 2 * c[2 * m]) + 1j * (1 - 2 * c[2 * m + 1])) / np.sqrt(2))
        _NRS[pci, sf] = np.array(out)
    return _NRS[pci, sf]


def _nrs_k(pci, port, l):
    """The two subcarriers of the NRS of a port in symbol l (5, 6, 12, 13)."""
    v = 0 if (l % 7 == 5) == (port == 0) else 3
    return (v + pci % 6) % 6 + np.array([0, 6])


def nb_channel(Y, pci, sf):
    """Channel of ports 0 and 1 over the 12 subcarriers (2 x 12): a straight line through its pilots at 4 subcarriers,
    each the mean of two symbols (the channel hardly changes in 1 ms)."""
    r = nrs(pci, sf)
    k12 = np.arange(12)
    h = []
    for port in (0, 1):
        ks, vs = [], []
        for i, l in enumerate((5, 6, 12, 13)):
            k = _nrs_k(pci, port, l)
            ks.append(k)
            vs.append(Y[l, k] / r[i])
        ks, vs = np.concatenate(ks), np.concatenate(vs)
        km = ks.mean()
        slope = np.sum((ks - km) * vs) / np.sum((ks - km) ** 2)
        h.append(vs.mean() + slope * (k12 - km))
    return np.array(h)


def nb_res(pci, l0, nrs_ports, crs_ports):
    """(symbols, subcarriers) of the data REs of a subframe from symbol l0, without the NRS and the CRS of the LTE cell
    around (crs_ports 0 = not in-band), in their order."""
    used = np.zeros((14, 12), bool)
    used[:l0] = True
    for port in range(nrs_ports):
        for l in (5, 6, 12, 13):
            used[l, _nrs_k(pci, port, l)] = True
    for port in range(crs_ports):
        for l in ((0, 4, 7, 11) if port < 2 else (1, 8)):
            v = (0 if (l % 7 == 0) == (port == 0) else 3) if port < 2 else 3 * ((port - 2 + l // 7) % 2)
            used[l, (v + pci % 6) % 6 + np.array([0, 6])] = True
    return np.nonzero(~used)


def _soft(x, start, cfo, pci, sf, ports, res, rot=1.0):
    """Soft bits (+ = 0, the stronger the surer) of the QPSK REs res of one subframe."""
    Y = subframe(x, start, cfo)
    h = nb_channel(Y, pci, sf)[:, res[1]]
    z = L.equalize(Y[res] * np.conj(rot), h[0], h[1], ports)     # rot: the phases the sender turned the REs by
    out = np.empty(2 * len(z))
    out[0::2], out[1::2] = z.real, z.imag
    return out


def _bits_int(b):
    return int("".join(map(str, b)), 2) if len(b) else 0


def parse_mib(d):
    """MIB-NB (34 bits) of TS 36.331 6.7.2."""
    mode = _bits_int(d[16:18])
    return {"sfn_msb": _bits_int(d[0:4]), "sched": _bits_int(d[6:10]), "tag": _bits_int(d[10:15]),
            "ab": bool(d[15]), "mode": mode, "mode_bits": [int(b) for b in d[18:23]]}


_NPBCH_ROT = np.array([[1, -1], [1j, -1j]])


def npbch_rot(pci, nf8):
    """Phases of the 100 NPBCH symbols in a frame with number nf8 mod 8 (TS 36.211 10.2.4.4)."""
    c = L.gold((((pci + 1) * (nf8 + 1) ** 3) << 9) + pci & 0x7FFFFFFF, 200)
    return _NPBCH_ROT[c[0::2], c[1::2]]


def decode_mib(x, frames, cfo, pci):
    """MIB-NB from frames [(start sample, frame number mod 8)] in time order: (MIB with "ports", SFN of frames[0]) or
    None. A block is sent in 8 frames, the 8 blocks of a MIB differ only by their scrambling."""
    res = nb_res(pci, 3, 2, 4)
    scr = 1 - 2.0 * L.gold(pci, 1600)
    idx = np.array(L._rm_index(50))
    for ports in (2, 1):
        groups = {}                                              # 80 ms block from the start of frames -> soft bits
        for i, (start, nf8) in enumerate(frames):
            g = (frames[0][1] + i) // 8
            s = _soft(x, start, cfo, pci, 0, ports, res, npbch_rot(pci, nf8))
            groups[g] = groups.get(g, 0) + s
        order = sorted(groups)
        for first in range(8):                                   # block number of the first group
            acc = np.zeros(150)
            for g in order:
                b = first + g
                if b % 8 == 0:
                    acc[:] = 0                                   # the next MIB: its SFN bits are others
                j = 200 * (b % 8)
                np.add.at(acc, idx[(j + np.arange(200)) % 150], groups[g] * scr[j:j + 200])
                d = L.viterbi_tb(acc, 50)
                if (L.crc16(d[:34]) ^ _bits_int(d[34:])) == L.ANT_MASK[ports] and d[:34].any():
                    mib = dict(parse_mib(d), ports=ports)
                    sfn = (mib["sfn_msb"] << 6) + 8 * (b % 8) - 8 * g + frames[0][1]
                    return mib, sfn % 1024
    return None


def crc24a(bits):
    reg = 0
    for b in bits:
        top = (reg >> 23) ^ int(b)
        reg = (reg << 1) & 0xFFFFFF
        if top:
            reg ^= 0x864CFB
    return reg


def sib1_start(sfn, pci, reps):
    """Frame (<= sfn) where the SIB1-NB transmission that could cover sfn starts: 8 subframes #4, every other frame."""
    first = {4: 16 * (pci % 4), 8: 16 * (pci % 2), 16: pci % 2}[reps]
    period = 256 // reps
    return sfn - (sfn - first) % period


def decode_sib1(x, frames, sfn0, cfo, pci, mib):
    """SIB1-NB from the same frames (the first one is SFN sfn0): the fields of parse_sib1 or None."""
    if mib["sched"] > 11:
        return None
    tbs, reps = SIB1_TBS[mib["sched"] // 3], SIB1_REPS[mib["sched"] % 3]
    crs = 0
    if mib["mode"] < 2:
        crs = 4 if mib["mode"] == 1 and mib["mode_bits"][0] else mib["ports"]
    res = nb_res(pci, 3 if mib["mode"] < 2 else 0, mib["ports"], crs)
    n_sf = 2 * len(res[0])
    D = tbs + 24
    idx = np.array(L._rm_index(D))
    acc = np.zeros(3 * D)
    scr, scr_of = None, None
    got = 0
    for i, (start, _) in enumerate(frames):
        sfn = sfn0 + i                                           # counted on over 1023, taken mod 1024 where it matters
        s0 = sib1_start(sfn, pci, reps)
        k, odd = divmod(sfn - s0, 2)
        if odd or k > 7 or start + 5 * SUBFRAME > len(x):
            continue
        if scr_of != s0:
            scr_of, scr = s0, 1 - 2.0 * L.gold((0xFFFF * 32768 + (pci + 1) * (s0 % 1024 % 61 + 1)) & 0x7FFFFFFF, 8 * n_sf)
        soft = _soft(x, start + 4 * SUBFRAME, cfo, pci, 4, mib["ports"], res)
        j = np.arange(k * n_sf, (k + 1) * n_sf)
        np.add.at(acc, idx[j % (3 * D)], soft * scr[j])
        got += 1
        if k == 7 and got >= 8:                                  # after each whole transmission
            d = L.viterbi_tb(acc, D)
            if crc24a(d[:tbs]) == _bits_int(d[tbs:]) and d[:tbs].any():
                return parse_sib1(d[:tbs])
    return None


def parse_sib1(d):
    """BCCH-DL-SCH-Message-NB with SystemInformationBlockType1-NB: the fields up to the band."""
    pos = 0

    def take(n):
        nonlocal pos
        pos += n
        return _bits_int(d[pos - n:pos])

    if take(2) != 1:                                             # c1, SIB1
        return None
    opt = [take(1) for _ in range(10)]
    take(8)                                                      # hyperSFN-MSB
    plmns = []
    mcc = None
    for _ in range(take(3) + 1):
        attach = take(1)
        if take(1):
            mcc = "".join(str(take(4)) for _ in range(3))
        mnc = "".join(str(take(4)) for _ in range(take(1) + 2))
        plmns.append({"mcc": mcc, "mnc": mnc, "reserved": take(1) == 0, "no_pdn": bool(attach)})
    out = {"plmns": plmns, "tac": take(16), "ci": take(28)}
    out["barred"] = take(1) == 0
    take(1)                                                      # intra-frequency reselection
    out["rxlev_min"] = 2 * (take(6) - 70)
    out["qual_min"] = take(5) - 34
    if opt[0]:
        out["p_max"] = take(6) - 30
    out["fbi"] = take(8) + 1
    return out


def read_cell(x, npss_sf, cfo, pci, ppm=0.0):
    """MIB-NB and SIB1-NB of the cell whose NPSS subframe is at npss_sf in x (from to_nb). ppm: the error of the
    crystal of the receiver, which also stretches the frames. Returns {} or {"mib": ..., "sib1": ... or None}."""
    frame = FRAME * (1 - ppm * 1e-6)
    first = npss_sf % frame
    cfo = refine_cfo(x, first, cfo, frame)
    # the frame number mod 8 from the NSSS (theta) of the first frames
    votes = {}
    for k in range(min(8, int((len(x) - first) / frame) - 1)):
        r = nsss_detect(x, int(round(first + k * frame)), cfo)
        if r and r[0] == pci:
            nf = (2 * r[1] - (1 if r[3] == 14 else 0) - k) % 8   # of the frame of the first NPSS
            votes[nf] = votes.get(nf, 0) + r[2]
    if not votes:
        return {}
    nf0 = max(votes, key=votes.get)
    n = int((len(x) - first + 5 * SUBFRAME) / frame)
    frames = [(int(round(first - 5 * SUBFRAME + k * frame)), (nf0 + k) % 8) for k in range(n)]
    if frames[0][0] < 0:
        frames = frames[1:]
    got = decode_mib(x, frames, cfo, pci)
    if not got:
        return {}
    mib, sfn0 = got
    return {"mib": mib, "sfn": sfn0, "cfo": cfo, "sib1": decode_sib1(x, frames, sfn0, cfo, pci, mib)}
