"""FT8 SNR report computed as WSJT-X does (ft8.snr_2500): a simulated FT8 signal in white noise at a known SNR
(2500 Hz) through the decoder's grid. PyFT8's own value was a dynamic range clipped at +24."""
import unittest

import numpy as np

import ft8
import ft8tx

FS = 12000
MSG = "CQ OM0ABC JN88"


def simulate(snr_db, rng, f_hz=1500.0, upto_s=15.0):
    """upto_s: audio received up to this many seconds after the grid's start (the decode comes then; WSJT-X's early
    pass is at 11.8 s), at most 15 s, so no grid row is written twice."""
    bits77 = ft8tx.pack77(MSG)
    ft8._bits77[("CQ", "OM0ABC", "JN88")] = bits77
    tones = ft8tx.symbols(MSG)
    wave = ft8tx.waveform(tones, f_hz, fs=FS).astype(np.float64)
    wave /= np.sqrt(np.mean(wave[np.abs(wave) > 0] ** 2))         # signal power 1 while sending
    sigma2 = 10 ** (-snr_db / 10) * (FS / 2) / 2500               # noise power 1/SNR in 2500 Hz
    pre = FS                                                       # the slot starts 0.5 s before the grid's hop 0
    x = rng.normal(0, np.sqrt(sigma2), 16 * FS)
    x[pre:pre + len(wave)] += wave
    x = x[:int(upto_s * FS)]
    g = ft8._Grid(ft8.MAX_FREQ)
    g.tfgrid_ptr = ft8.pft8.HPC - 1
    g.feed((x * 1000).astype(np.float32))
    f0 = int(round(f_hz / 3.125))
    best = None
    got = g.hop_n - 6                                              # rows filled so far (the decoder sees no others)
    for h0 in range(60):                                          # time alignment as the Costas search finds it
        k = np.arange(79)
        k = k[h0 + 4 * k < got]
        sc = np.mean(g.tfgrid[0][h0 + 4 * k, f0 + 2 * np.array(tones)[k]])
        if best is None or sc > best[0]:
            best = (sc, h0)
    return ft8.snr_2500(g, {"decode_result": ("CQ", "OM0ABC", "JN88"), "h0_idx": best[1], "f0_idx": f0,
                          "fHz": 3.125 * f0, "dt": best[1] / 25 - 0.5})


@unittest.skipIf(ft8.IMPORT_ERROR, "PyFT8 not available")
class TestSnr(unittest.TestCase):
    def test_known_snr(self):
        rng = np.random.default_rng(7)
        for true in (-20, -15, -10, -5, 0, 5, 10, 20, 30):
            got = np.mean([simulate(true, rng) for _ in range(3)])
            self.assertLess(abs(got - true), 1.5, f"{true} dB -> {got:.1f}")

    def test_floor(self):
        self.assertEqual(simulate(-30, np.random.default_rng(1)), -24)

    def test_early_decode(self):
        """Decoded before the end of the signal (here 12 s into the slot, the last ~1.6 s not received): the report
        right away from what came, within 1.5 dB of the whole-signal one."""
        for true in (-15, 0, 15):
            rng = np.random.default_rng(3)
            full = np.mean([simulate(true, rng) for _ in range(3)])
            rng = np.random.default_rng(3)
            early = np.mean([simulate(true, rng, upto_s=11.5) for _ in range(3)])
            self.assertLess(abs(early - full), 1.5, f"{true} dB: early {early:.1f}, whole {full:.1f}")


if __name__ == "__main__":
    rng = np.random.default_rng(7)
    for s in (-26, -24, -20, -15, -10, -5, 0, 5, 10, 15, 20, 25, 30, 40):
        print(s, [simulate(s, rng) for _ in range(4)])
