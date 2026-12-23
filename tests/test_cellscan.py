"""CELLS (cellscan.py): GSM, LTE and NB-IoT downlinks made here from the 3GPP specifications, in noise, with a
frequency offset, through the scanner as the receiver feeds it."""
import os
import sys
import threading
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cell_gsm as G     # noqa: E402
import cell_lte as L     # noqa: E402
import cell_nbiot as NB  # noqa: E402
import cellscan          # noqa: E402

RNG = np.random.default_rng(7)


def noise(n, amp):
    return amp * (RNG.standard_normal(n) + 1j * RNG.standard_normal(n)) / np.sqrt(2)


# ---------- GSM ----------

def gmsk(bits, sps):
    """GMSK (BT 0.3) of a bit stream, sps samples a symbol, with the differential encoding of TS 45.004."""
    a = 1 - 2.0 * (bits ^ np.concatenate(([1], bits[:-1])))
    t = (np.arange(-2 * sps, 2 * sps + 1)) / sps
    g = np.exp(-2 * (np.pi * 0.3 * t) ** 2 / np.log(2))
    g = np.convolve(g, np.ones(sps))
    imp = np.zeros(len(a) * sps)
    imp[::sps] = a
    f = np.convolve(imp, g / g.sum(), "same")
    return np.exp(1j * np.pi / 2 * np.cumsum(f))


def cc(u):
    u = np.concatenate((np.zeros(4, int), u))
    k = np.arange(4, len(u))
    c = np.empty(2 * len(k), int)
    c[0::2] = u[k] ^ u[k - 3] ^ u[k - 4]
    c[1::2] = u[k] ^ u[k - 1] ^ u[k - 3] ^ u[k - 4]
    return c


def with_parity(d, poly, deg):
    p = G._poly_rem(d, poly, deg) ^ ((1 << deg) - 1)
    return np.array(list(d) + [p >> (deg - 1 - i) & 1 for i in range(deg)] + [0] * 4)


def sch_burst(bsic, fn):
    t1, t2, t3 = fn // 1326, fn % 26, fn % 51
    t3p = (t3 - 1) // 10
    d = np.zeros(25, int)
    for v, places in ((bsic >> 3, (7, 6, 5)), (bsic & 7, (4, 3, 2)), (t1, (1, 0, 15, 14, 13, 12, 11, 10, 9, 8, 23)),
                      (t2, (22, 21, 20, 19, 18)), (t3p, (17, 16, 24))):
        for i, p in enumerate(places):
            d[p] = v >> (len(places) - 1 - i) & 1
    e = cc(with_parity(d, G.SCH_POLY, 10))
    return np.concatenate(([0] * 3, e[:39], G.SYNC_BITS, e[39:], [0] * 3))


def bcch_bursts(msg, bcc):
    d = np.array([b >> i & 1 for b in msg for i in range(8)])
    c = cc(with_parity(d, G.FIRE_POLY, 40))
    e = np.zeros((4, 114), int)
    for k in range(456):
        e[k % 4, 2 * (49 * k % 57) + k % 8 // 4] = c[k]
    return [np.concatenate(([0] * 3, r[:57], [1], G.TSC[bcc], [1], r[57:], [0] * 3)) for r in e]


SI3 = bytes([0x49, 0x06, 0x1B, 0x11, 0x28, 0x32, 0xF1, 0x10, 0x07, 0xD8]) + b"\x2b" * 13     # CI 4392, 231-01, LAC 2008


def gsm_signal(secs, bsic, fn0=1326 * 600 + 40):
    bits = []
    for n in range(int(secs * G.SYM / 1250) + 1):
        fn = fn0 + n
        m = fn % 51
        fr = RNG.integers(0, 2, 1250)
        if m % 10 == 0 and m < 50:
            fr[:148] = 0
        elif m % 10 == 1 and m < 50:
            fr[:148] = sch_burst(bsic, fn)
        elif 2 <= m <= 5:
            fr[:148] = bcch_bursts(SI3, bsic & 7)[m - 2]
        bits.append(fr)
    return gmsk(np.concatenate(bits), G.SPS)


# ---------- LTE ----------

def lte_signal(frames, pci, sfn0, bw=3):
    """The 6 central RBs of an FDD cell with 2 antenna ports: PSS, SSS, CRS, PBCH, QPSK elsewhere; both ports reach
    the receiver through different gains."""
    gains = (0.9, 0.5j)
    mib = [int(b) for b in f"{bw:03b}" + "0" + "10"]
    out = []
    coded = {}
    scr = 1 - 2 * L.gold(pci, 1920).astype(int)
    for fr in range(frames):
        sfn = sfn0 + fr
        if sfn >> 2 not in coded:
            d = mib + [int(b) for b in f"{sfn >> 2 & 255:08b}"] + [0] * 10
            crc = L.crc16(d) ^ 0xFFFF
            c = np.array(L.conv_encode(d + [crc >> (15 - i) & 1 for i in range(16)]))
            coded[sfn >> 2] = (1 - 2 * c[L._RM40[np.arange(1920) % 120]]) * scr
        e = coded[sfn >> 2][480 * (sfn % 4):][:480]
        q = (e[0::2] + 1j * e[1::2]) / np.sqrt(2)
        tx = [np.empty(240, complex), np.empty(240, complex)]
        tx[0][0::2], tx[0][1::2] = q[0::2], q[1::2]
        tx[1][0::2], tx[1][1::2] = -np.conj(q[1::2]), np.conj(q[0::2])
        res = L.pbch_res(pci)
        for ns in range(20):
            for l in range(7):
                g = np.zeros(72, complex)
                data = (RNG.choice([-1, 1], 72) + 1j * RNG.choice([-1, 1], 72)) / np.sqrt(2)
                g += data * 0.7
                if ns in (0, 10) and l in (5, 6):
                    g[:] = 0
                    g[5:67] = L.pss_seq(pci % 3) if l == 6 else L.sss_seq(pci // 3, pci % 3, ns == 10)
                if ns == 1 and l < 4:
                    g[:] = 0
                    for i, (ll, k) in enumerate(res):
                        if ll == l:
                            g[k] = gains[0] * tx[0][i] + gains[1] * tx[1][i]
                if l in (0, 4):
                    r = L.crs_values(pci, ns, l)
                    for port in (0, 1):
                        v = (0 if l == 0 else 3) if port == 0 else (3 if l == 0 else 0)
                        g[6 * np.arange(12) + (v + pci % 6) % 6] = gains[port] * r
                X = np.zeros(128, complex)
                X[np.arange(-36, 0)], X[1:37] = g[:36], g[36:]
                t = np.fft.ifft(X) * 12
                out.append(np.concatenate((t[-(L.CP0 if l == 0 else L.CP):], t)))
    return np.concatenate(out)


# ---------- NB-IoT ----------

def sib1_bits(tac, ci):
    """SIB1-NB of 328 bits: 231-06 (reserved for the operator) and 231-02 (its MCC left out), as a shared cell."""
    b = "01" + "0" * 10 + "0" * 8 + "001"
    b += "0" + "1" + "001000110001" + "0" + "00000110" + "0"
    b += "0" + "0" + "0" + "00000010" + "1"
    b += f"{tac:016b}{ci:028b}" + "1" + "0" + f"{70 - 62:06b}" + f"{4:05b}" + f"{19:08b}"
    return [int(x) for x in b.ljust(328, "0")]


def nb_coded(d, crc, n_crc, n):
    """Payload + CRC, tail-biting code and rate matching to n bits, as +-1."""
    full = d + [crc >> (n_crc - 1 - i) & 1 for i in range(n_crc)]
    c = np.array(L.conv_encode(full))
    idx = np.array(L._rm_index(len(full)))
    return 1 - 2 * c[idx[np.arange(n) % len(idx)]]


def nb_signal(frames, pci, sfn0=0, sib1=None, sched=5):
    """A guard-band NB-IoT carrier with two antenna ports: NPSS, NSSS, NRS, MIB-NB and SIB1-NB, QPSK elsewhere."""
    gains = (0.8, 0.6j)
    out = []
    res_b, res_s = NB.nb_res(pci, 3, 2, 4), NB.nb_res(pci, 0, 2, 0)
    n_sf = 2 * len(res_s[0])
    scr_b = 1 - 2 * L.gold(pci, 1600).astype(int)
    sib = nb_coded(sib1, NB.crc24a(sib1), 24, 8 * n_sf) if sib1 else None
    reps = NB.SIB1_REPS[sched % 3]
    mibs = {}

    def put(g, res, e, rot=1.0):
        q = (e[0::2] + 1j * e[1::2]) / np.sqrt(2)
        p0, p1 = q.copy(), np.empty_like(q)
        p1[0::2], p1[1::2] = -np.conj(q[1::2]), np.conj(q[0::2])
        g[res] = (gains[0] * p0 + gains[1] * p1) * rot

    for fr in range(frames):
        sfn = sfn0 + fr
        if sfn >> 6 not in mibs:
            d = [int(b) for b in f"{sfn >> 6 & 15:04b}" + "00" + f"{sched:04b}" + "00101" + "0" + "10" + "10000" + "0" * 11]
            mibs[sfn >> 6] = nb_coded(d, L.crc16(d) ^ 0xFFFF, 16, 1600) * scr_b
        for sf in range(10):
            G_ = (RNG.choice([-1, 1], (14, 12)) + 1j * RNG.choice([-1, 1], (14, 12))) / np.sqrt(2)
            if sf == 5:
                G_[3:] = 0
                G_[3:, :11] = NB.COVER[:, None] * NB.NPSS_ZC
            elif sf == 9 and sfn % 2 == 0:
                G_[3:] = NB.nsss_seq(pci, sfn // 2 % 4).reshape(11, 12)
            else:
                if sf == 0:
                    b = sfn // 8 % 8
                    put(G_, res_b, mibs[sfn >> 6][200 * b:200 * b + 200], NB.npbch_rot(pci, sfn % 8))
                s0 = NB.sib1_start(sfn, pci, reps)
                if sf == 4 and sib is not None and (sfn - s0) % 2 == 0 and sfn - s0 < 16:
                    k = (sfn - s0) // 2
                    scr = 1 - 2 * L.gold((0xFFFF * 32768 + (pci + 1) * (s0 % 61 + 1)) & 0x7FFFFFFF, 8 * n_sf).astype(int)
                    put(G_, res_s, (sib * scr)[k * n_sf:(k + 1) * n_sf])
                for port in (0, 1):
                    for i, l in enumerate((5, 6, 12, 13)):
                        G_[l, NB._nrs_k(pci, port, l)] = gains[port] * NB.nrs(pci, sf)[i]
            for l in range(14):
                cp = L.CP0 if l % 7 == 0 else L.CP
                t = np.arange(-cp, 128)                        # t = 0 at the data start of each symbol (10.2.8)
                out.append(np.exp(2j * np.pi * (np.arange(-6, 6)[None, :] + 0.5) * t[:, None] / 128) @ G_[l] / 4)
    return np.concatenate(out)


def to_dongle(x, fs_x, fs, offset_hz, secs):
    """x at the rate fs_x placed offset_hz from the centre of a dongle running at fs."""
    t = np.arange(int(secs * fs)) / fs
    p = t * fs_x
    i = np.minimum(p.astype(int), len(x) - 2)
    y = x[i] + (x[i + 1] - x[i]) * (p - i)
    return y * np.exp(2j * np.pi * offset_hz * t)


def u8(x):
    v = np.empty(2 * len(x), np.float32)
    v[0::2], v[1::2] = x.real, x.imag
    return np.clip(np.rint(v * 127.5 + 127.5), 0, 255).astype(np.uint8)


class Coding(unittest.TestCase):
    def test_tail_biting_viterbi(self):
        b = RNG.integers(0, 2, 40)
        s = 1 - 2.0 * np.array(L.conv_encode(list(b))) + 0.5 * RNG.standard_normal(120)
        self.assertEqual(list(L.viterbi_tb(s, 40)), list(b))

    def test_arfcn(self):
        for n in (0, 1, 67, 124, 955, 975, 1023, 512, 885):
            self.assertEqual(G.hz_arfcn(G.arfcn_hz(n)), n)
        self.assertEqual(G.arfcn_hz(67), 948.4e6)
        self.assertEqual(cellscan.lte_band(806e6), (20, 6300))

    def test_frequency_lists(self):
        def put(*fields):                          # (bit position, width, value) -> 16 bytes
            v = 0
            for pos, n, x in fields:
                v |= x << (128 - pos - n)
            return v.to_bytes(16, "big")
        self.assertEqual(G.freq_list(put((4, 1, 1), (127, 1, 1), (2, 2, 3))), [1, 124])           # bit map 0 + BA-IND
        # variable bit map: ORIG 1020, the 2nd and the 111th after it (over 1023 -> 0)
        self.assertEqual(G.freq_list(put((0, 7, 0x47), (7, 10, 1020), (18, 1, 1), (127, 1, 1))), [107, 1020, 1022])
        # 1024 range: F1 = 600, F2 = (600 - 512 + 100) smod 1023 = 188, F3 = (600 + 500) smod 1023 = 77, and ARFCN 0
        self.assertEqual(G.freq_list(put((0, 2, 2), (5, 1, 1), (6, 10, 600), (16, 9, 100), (25, 9, 500))), [0, 77, 188, 600])
        # 512 range: ORIG 700, F1 = 100, F2 = (100 - 256 + 200) smod 511 = 44
        self.assertEqual(G.freq_list(put((0, 7, 0x44), (7, 10, 700), (17, 9, 100), (26, 8, 200))), [700, 744, 800])

    def test_system_information(self):
        s = G.parse_si(bytes([0x49, 6, 0x1B, 0x11, 0x28, 0x32, 0xF1, 0x10, 7, 0xD8, 0x49, 3, 40, 0x28, 0x65, 0x08, 0x79, 0, 0])
                       + bytes([0x2B, 0x2B ^ 0x80, 0x2B, 0x2B]))
        self.assertEqual((s["ci"], s["lac"], s["t3212_min"], s["hyst_db"], s["txpwr_max"], s["rxlev_min"], s["barred"], s["gprs"]),
                         (4392, 2008, 240, 6, 5, -102, False, False))
        rest = 0x2B2B2B2B ^ (1 << (31 - 5))        # the GPRS indicator is the 6th bit when nothing optional is sent
        s = G.parse_si(SI3[:16] + bytes([0x7B, 4, 0]) + rest.to_bytes(4, "big"))
        self.assertEqual((s["gprs"], s["barred"], s["no_emergency"]), (True, True, True))

    def test_gsm_bursts(self):
        fn = 1326 * 600 + 21 + 51 * 4
        r = G.decode_sch(sch_burst(27, fn))
        self.assertEqual((r["bsic"], r["fn"]), (27, fn))
        self.assertEqual(G.decode_cch(bcch_bursts(SI3, 3)), SI3)
        bad = sch_burst(27, fn)
        bad[3:42] ^= RNG.integers(0, 2, 39)
        self.assertIsNone(G.decode_sch(bad))

    def test_block_resampler(self):
        from scipy.signal import resample_poly
        x = noise(700001, 1).astype(np.complex64)
        a = L.resample_mix(x, 2400000, 123456.0, 4, 5)
        b = resample_poly(L.mix(x, 123456.0, 2400000), 4, 5)
        self.assertEqual(len(a), len(b))
        self.assertLess(np.abs(a - b)[:-20].max(), 1e-4)


class Scan(unittest.TestCase):
    def setUp(self):
        self.ev = []
        self.sc = cellscan.CellScanner(lambda k, d: self.ev.append((k, d)))
        self.sc.enabled = True
        self._settle = cellscan.SETTLE_S
        cellscan.SETTLE_S = 0.0

    def tearDown(self):
        self.sc.set_enabled(False)
        cellscan.SETTLE_S = self._settle

    def feed(self, raw, fs, center):
        n0 = self.sc.scans
        self.sc.feed_raw(raw[:2], fs, center)
        for k in range(0, len(raw), 262144):
            self.sc.feed_raw(raw[k:k + 262144], fs, center)
        end = time.monotonic() + 60
        while self.sc.scans == n0 and time.monotonic() < end:
            time.sleep(0.02)
        self.assertIsNone(self.sc.error)
        self.assertEqual(self.sc.scans, n0 + 1)
        return self.sc.cell_list()

    def test_gsm(self):
        fs = 2400000
        x = 0.4 * to_dongle(gsm_signal(1.5, 27), G.FS, fs, -300e3 + 700, 1.3) + noise(int(1.3 * fs), 0.15)
        c, = self.feed(u8(x), fs, 948.7e6)
        self.assertEqual((c["tech"], c["freq_hz"], c["pci"], c["mcc"], c["mnc"], c["lac"], c["ci"]),
                         ("GSM", 948.4e6, 27, "231", "01", 2008, 4392))
        self.assertAlmostEqual(c["freq_off_hz"], 700, delta=60)
        self.assertEqual(c["op"], "Orange SK")

    def test_lte(self):
        fs = 2400000
        x = 0.25 * to_dongle(lte_signal(8, 328, 513), L.FS, fs, 200e3 + 500, 0.079)
        x = np.concatenate((x, np.zeros(int(1.3 * fs) - len(x))))
        c, = self.feed(u8(x + noise(len(x), 0.05)), fs, 795.8e6)
        self.assertEqual((c["tech"], c["freq_hz"], c["pci"], c["bw_mhz"], c["ports"]), ("LTE", 796e6, 328, 10, 2))
        self.assertAlmostEqual(c["freq_off_hz"], 500, delta=100)

    def test_nbiot(self):
        fs = 2400000
        x = 0.2 * to_dongle(nb_signal(8, 301), L.FS, fs, -80e3 - 2.5e3 + 300, 0.079)
        x = np.concatenate((x, np.zeros(int(1.3 * fs) - len(x))))
        c, = self.feed(u8(x + noise(len(x), 0.1)), fs, 820.68e6)
        self.assertEqual((c["tech"], c["pci"]), ("NB-IoT", 301))
        self.assertAlmostEqual(c["freq_hz"], 820.5978e6, delta=150)
        self.assertAlmostEqual(c["freq_off_hz"], 300, delta=150)

    def test_nbiot_network(self):
        """A short capture finds the cell and asks for a long one; that gives the network from SIB1-NB, also over the
        end of a MIB (SFN 1020 -> 0) and with the crystal of the receiver 2 ppm off."""
        fs, ppm = 2400000, 2e-6
        sig = nb_signal(134, 301, sfn0=1000, sib1=sib1_bits(506, 38927562))
        df = 820.5975e6 * ppm
        x = to_dongle(sig, L.FS / (1 - ppm), fs, 820.5975e6 + df - 820.68e6, 1.3) * 0.2
        raw = u8(x + noise(len(x), 0.1))
        c, = self.feed(raw[:int(0.25 * fs) * 2], fs, 820.68e6)
        self.assertEqual((c["pci"], c.get("tac"), self.sc.longer), (301, None, True))
        read, waited = self.sc._nb_network, []
        self.sc._nb_network = lambda *a: (waited.append(self.sc.longer), read(*a))[1]
        c, = self.feed(raw, fs, 820.68e6)
        self.assertEqual(waited, [True])                       # still set while it works: the sweep must not go on
        self.assertEqual((c["mcc"], c["mnc"], c["op"], c["tac"], c["ci"], c["mode"], c["ports"], c["rxlev_min"], c["barred"]),
                         ("231", "02", "Telekom SK", 506, 38927562, "guard band", 2, -124, False))
        self.assertEqual([(p["op"], p["reserved"]) for p in c["plmns"]], [("O2 SK", True), ("Telekom SK", False)])
        self.assertFalse(self.sc.longer)

    def test_nbiot_second_try(self):
        fs = 2400000
        raw = u8(to_dongle(nb_signal(134, 301), L.FS, fs, -82.5e3, 1.3) * 0.2 + noise(int(1.3 * fs), 0.1))   # no SIB1-NB
        self.feed(raw[:int(0.25 * fs) * 2], fs, 820.68e6)
        for again in (True, False):
            self.assertTrue(self.sc.longer)
            self.feed(raw, fs, 820.68e6)
            self.assertEqual(self.sc.longer, again)
            if not again:
                break

    def test_nbiot_resource_elements(self):
        self.assertEqual(len(NB.nb_res(328, 3, 2, 4)[0]), 100)                 # NPBCH, TS 36.211 10.2.4
        self.assertEqual([len(NB.nb_res(5, 0, p, 0)[0]) for p in (1, 2)], [160, 152])
        self.assertEqual([NB.sib1_start(s, 3, 4) for s in (48, 63, 111, 112)], [48, 48, 48, 112])

    def test_noise_gives_no_cell(self):
        fs = 2400000
        for center in (796e6, 948.4e6):
            self.assertEqual(self.feed(u8(noise(int(1.3 * fs), 0.3)), fs, center), [])

    def test_nbiot_beside_loaded_lte(self):
        """The NPSS quality is not lowered by a strong LTE carrier right beside (its guard band holds the NB-IoT)."""
        x = nb_signal(4, 328)[:2 * L.FRAME + L.FRAME // 2]
        X = np.zeros(len(x), complex)                              # noise 20 dB over the NB-IoT, from 105 kHz up
        f = np.fft.fftfreq(len(x), 1 / L.FS)
        sel = (f > 105e3) & (f < 800e3)
        X[sel] = noise(int(sel.sum()), 1.0)
        lte = np.fft.ifft(X)
        lte *= 10 * np.sqrt(np.mean(np.abs(x) ** 2) / np.mean(np.abs(lte) ** 2))
        y = (x + lte) * np.exp(-2j * np.pi * NB.HALF_SC / L.FS * np.arange(len(x)))
        (_, q, _), = NB.npss_scan(y * np.exp(2j * np.pi * NB.HALF_SC / L.FS * np.arange(len(x))), [NB.HALF_SC])
        self.assertGreater(q, 0.8)

    def test_gain_step_restarts_the_capture(self):
        gain = [40.0]
        self.sc.gain = lambda: gain[0]
        block, f = np.full(40000, 127, np.uint8), 796e6             # 20000 samples; the capture needs 240000
        self.sc.feed_raw(block, 2400000, f)
        for _ in range(4):
            self.sc.feed_raw(block, 2400000, f)
        self.assertEqual(len(self.sc.blocks), 4)
        gain[0] = 43.4                                               # AGC+ steps in the middle
        self.sc.feed_raw(block, 2400000, f)
        self.assertEqual((self.sc.blocks, self.sc.need), ([], 0))
        self.sc.feed_raw(block, 2400000, f)
        self.assertEqual(len(self.sc.blocks), 1)
        self.sc._moved_at -= cellscan.GAIN_WAIT_S                    # later a step no longer matters
        gain[0] = 44.5
        self.sc.feed_raw(block, 2400000, f)
        self.assertEqual(len(self.sc.blocks), 2)

    def test_no_mobile_band_takes_nothing(self):
        for _ in range(3):
            self.sc.feed_raw(np.zeros(100000, np.uint8), 2400000, 145.5e6)
        self.assertEqual((self.sc.blocks, self.sc.phase), ([], "idle"))

    def test_off_takes_nothing(self):
        self.sc.enabled = False
        self.sc.feed_raw(np.zeros(1000, np.uint8), 2400000, 796e6)
        self.assertEqual((self.sc.blocks, self.sc.pending), ([], None))


class Sweep(unittest.TestCase):
    """The VFO takes a new frequency LAG_S after it was asked for, as the receiver thread does."""
    LAG_S = 0.05

    def setUp(self):
        self.sc = cellscan.CellScanner(lambda k, d: None)
        self.sc.enabled = True
        self.pos = (145.5e6, 145.9e6)
        self.steps = []

    def tearDown(self):
        self.sc.set_enabled(False)

    def tune(self, f, c):
        def taken():
            self.pos = (f, c)
            self.sc.last_scan = {"center_hz": c}          # the scan of this step is done at once
            self.sc.scans += 1
            self.sc._done.set()
        self.steps.append(f)
        threading.Timer(self.LAG_S, taken).start()

    def start(self, *bands, fs=2400000, tune=None):
        return self.sc.start_sweep(bands, fs, lambda: self.pos, tune or self.tune)

    def wait(self):
        self.sc._sweep_thread.join(30)
        self.assertIsNone(self.sc.sweep)

    def test_whole_band_and_back(self):
        self.assertIsNone(self.start("800"))
        self.wait()
        f = self.steps[:-1]
        self.assertEqual(self.pos, (145.5e6, 145.9e6))
        self.assertEqual(len(f), 25)
        self.assertTrue(all(b - a <= 1.28e6 for a, b in zip(f, f[1:])))
        self.assertTrue(f[0] - 791e6 <= 0.64e6 and 821e6 - f[-1] <= 0.64e6)

    def test_tuned_by_hand_stays(self):
        def tune(f, c):
            if len(self.steps) == 2:
                self.sc._done.wait(0.2)
                self.pos = (100e6, 100e6)
                self.steps.append(f)
                return "busy"                             # the user was faster
            self.tune(f, c)
        self.start("800", tune=tune)
        self.wait()
        self.assertEqual((self.pos, len(self.steps)), ((100e6, 100e6), 3))

    def test_tuned_by_hand_during_a_scan(self):
        def tune(f, c):
            self.steps.append(f)
            self.pos = (f, c)                             # and no scan comes
        self.start("800", tune=tune)
        time.sleep(0.2)
        self.pos = (100e6, 100e6)
        self.wait()
        self.assertEqual((self.pos, len(self.steps)), ((100e6, 100e6), 1))

    def test_another_band_takes_over(self):
        self.start("800")
        time.sleep(0.3)
        self.assertIsNone(self.start("900"))
        self.wait()
        self.assertEqual(self.pos, (145.5e6, 145.9e6))
        self.assertAlmostEqual(max(self.steps), 959.4e6, delta=0.1e6)

    def test_on_sweeps_all(self):
        asked, cfg = [], {}
        self.sc.enabled = False
        self.sc.sweeper = asked.append
        wait, cellscan.AUTO_SWEEP_S = cellscan.AUTO_SWEEP_S, 0.05

        def samples():
            for _ in range(10):
                self.sc.feed_raw(np.zeros(1000, np.uint8), 2400000, 145.5e6)
                time.sleep(0.02)

        def off():
            self.sc.apply({"cellscan": False}, cfg)
            asked.clear()

        try:
            for then, want in ((None, ["all"]), ("900", ["900"]), ("off", [])):
                self.sc.apply({"cellscan": True}, cfg)
                if then == "off":
                    self.sc.apply({"cellscan": False}, cfg)
                elif then:
                    self.sc.request_sweep(then)           # a band key just after ON: only that band
                samples()
                self.assertEqual(asked, want)
                off()
            self.sc.apply({"cellscan": True, "cellscan_sweep": False}, cfg)      # recalled from a memory: stays there
            samples()
            self.assertEqual((asked, self.sc.enabled), ([], True))
            off()
            self.sc.apply({"cellscan": True}, cfg)        # on a paused VFO: waits for the samples
            time.sleep(0.2)
            self.assertEqual(asked, [])
            samples()
            self.assertEqual(asked, ["all"])
            off()
            self.sc.configure({"cellscan": True})         # the start of the server with CELLS left on
            samples()
            self.assertEqual(asked, ["all"])
            off()
            self.sc.configure({"cellscan": False})
            samples()
            self.assertEqual(asked, [])
        finally:
            cellscan.AUTO_SWEEP_S = wait

    def test_refused(self):
        self.assertIn("sample rate", self.start("800", fs=1024000))
        self.assertIn("cannot receive", self.start("x"))


if __name__ == "__main__":
    unittest.main()
