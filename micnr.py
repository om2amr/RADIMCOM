"""MIC NR: spectral noise reduction of MIC TX's microphone (SETTINGS › FT-897 › MIC › NR).

The room's noise (fan, PC, hum, street) is taken out of the voice all the time, also under the words; DEXP only turns
down the pauses. The receiver's two algorithms of the DNR key, with frames sized for the 16 kHz capture of MIC TX:

    DNR  sdr.SpectralNR: noise = the minimum of the smoothed power over ~1.5 s (needs pauses between the words),
         Wiener gain from the decision-directed a-priori SNR. For a steady noise.
    NR4  nrx.SpecBleach: noise from the speech presence probability (SPP-MMSE), follows a changing noise within a
         fraction of a second without pauses; smoother rest of the noise.

Level 1-10 = the gain floor, as the DNR key: 6 ... 30 dB under the input where there is only noise.
In the chain right after the microphone's EQ (MIC CHECK), before Treble, the pre-emphasis and the compressor, so the
compressor does not lift the noise again and DEXP sees the cleaned voice.

The noise learnt stays between transmissions (and TEST): the microphone is captured only while PTT is held, a new
estimate at each PTT would take the first ~1.5 s of every over. Only the audio buffers start empty.

N = 512, H = 128 at 16 kHz: 32 ms frames, 31 Hz bins (the receiver's 1024 at ~37 kHz: ~37 Hz), 75 % overlap.
Delay 32 ms. Cost: one 512-point FFT pair per 8 ms, only while the microphone is processed (TX / TEST) with NR on.
"""
import nrx
import sdr

ALGOS = ("", "dnr", "nr4")      # "" = off
LEVEL_DEFAULT = 3               # as the DNR key: stronger makes the voice rough
LEVEL_MIN, LEVEL_MAX = 1, 10


class Dnr(sdr.SpectralNR):
    N, H = 512, 128


class Nr4(nrx.SpecBleach):
    N, H = 512, 128


def make(algo, fs, level=LEVEL_DEFAULT):
    """A new reducer (None for off)."""
    if not algo:
        return None
    nr = {"dnr": Dnr, "nr4": Nr4}[algo](fs)
    nr.level = level
    return nr


class Keeper:
    """MIC TX's reducer, kept with its noise estimate from one transmission to the next."""

    def __init__(self):
        self.nr, self.key = None, None

    def get(self, algo, fs, level):
        """The reducer for a new transmission (None for off): the same one while algo and fs stay, its audio buffers
        emptied (no tail of the last over), the noise it learnt kept."""
        if not algo:
            return None
        if self.key != (algo, fs):
            self.nr, self.key = make(algo, fs), (algo, fs)
        else:
            nr = self.nr
            nr.inp[:] = 0
            nr.ola[:] = 0
            nr.pending[:] = 0
        self.nr.level = level
        return self.nr
