"""AGC+ LINK: the audio ALC follows a tuner gain step of AGC+ at once, instead of finding it out from the audio.

Without it, AGC+ lowering the RF gain by 10 dB makes the audio 10 dB quieter until the ALC hold runs out and the gain
rises back (600 ms + ~1 s in SLOW), and the noise floor the ALC keeps (its gain ceiling) is 10 dB too high for ~2 s. A
higher RF gain is caught by the ALC attack, but its click detector and noise floor are fooled the same way.

The step is known (AGC+ chose it) but not when it lands: the dongle applies it somewhere in one of the next blocks (85 ms
each, behind the blocks already queued). So it is found in the raw samples: the power of the whole band in short pieces
(CHUNK samples, 1.3 ms at 1.536 MS/s) jumps by the step there. The noise of the band moves with the tuner gain, signals
barely move the mean of thousands of samples, so the split point is sharp. That place, carried through the delays of
the decimator, SP and the filters before the ALC, is the sample where the ALC (sdr.Channel.gain_step) moves its level,
noise floor and click state, DNR and NTH their noise estimates, and AM its carrier by the step.

Cost (measured): one power per CHUNK samples of the block, 0.12 ms per block of 131072 samples = 0.18 % of one core at
2.048 MS/s, per VFO, only while AGC+ and the link are on and the mode has an ALC (AM, LSB, USB, CW); nothing otherwise.
Memory: nothing kept but a few numbers.
"""
import numpy as np

CHUNK = 2048            # raw samples per power point (1.3 ms at 1.536 MS/s, 0.85 ms at 2.4 MS/s)
FINE = 128             # then the place to this many samples, around the chunk found (2 audio samples)
WAIT_BLOCKS = 12       # a step not found within this many blocks (~1 s) is dropped: the ALC finds it by itself
TRUST_DB = 1.5          # a measured step is used when within max(this, half the nominal one) of the nominal one
MIN_DB = 0.5            # smaller steps are left to the ALC
TAIL = 0.7              # at least this share of the points after the split must show the step


def _db(iq, n):
    """Mean power (dB) of n equal pieces of complex samples: one pass over I and Q, no temporary arrays (10× faster
    than |x|² per sample)."""
    f = np.ascontiguousarray(iq, np.complex64).view(np.float32).reshape(n, -1)
    return 10 * np.log10(np.einsum("ij,ij->i", f, f) / (f.shape[1] / 2) + 1e-20)


class GainStepLink:
    def __init__(self):
        self.reset()

    def reset(self):
        self.gain = None        # the tuner gain (dB) the samples carry, as far as known
        self.target = None      # the gain set, not landed yet
        self.ref = None         # median power (dB) of the last block: the level before a step
        self.waited = 0
        self.last = None        # (dB applied, monotonic time) of the last step, for the state

    def block(self, iq, gain_db):
        """Once a block, before the channel. gain_db: the tuner gain set now (dB), None = the link is off (resets).
        Returns (index of the raw sample the step landed at, the step in dB) or None."""
        if gain_db is None:
            if self.gain is not None:
                self.reset()
            return None
        n = len(iq) // CHUNK
        if n < 2:
            return None
        lv = _db(iq[:n * CHUNK], n)
        ref, self.ref = self.ref, float(np.median(lv))
        if self.gain is None:
            self.gain = gain_db
            return None
        if gain_db != self.gain and gain_db != self.target:
            self.target, self.waited = gain_db, 0            # a new step (or another one before the last landed)
        if self.target is None:
            return None
        want = self.target - self.gain
        if abs(want) < MIN_DB:
            self.gain, self.target = self.target, None
            return None
        if ref is None:
            return None
        s = (lv - ref) / want                                # ~0 before the step, ~1 after it
        score = np.cumsum((s - 0.5)[::-1])[::-1]             # sum over j.. of (s - 0.5): the best split is its maximum
        j = int(np.argmax(score))
        hit = None
        if score[j] > 0 and np.mean(s[j:] > 0.5) >= TAIL and (j == 0 or np.mean(s[:j] < 0.5) >= TAIL):
            before = float(np.median(lv[:j])) if j >= 2 else ref
            meas = float(np.median(lv[j:])) - before
            if abs(meas - want) <= max(TRUST_DB, abs(want) / 2):
                hit = (self._fine(iq, j, before, meas), meas)
        if hit is not None:
            self.gain, self.target = self.target, None
            return hit
        self.waited += 1
        if self.waited > WAIT_BLOCKS:                       # not seen (a small step in a busy band): the ALC copes
            self.gain, self.target = self.target, None
        return None

    @staticmethod
    def _fine(iq, j, before, step):
        """The step to FINE samples: the same split over the chunk before the one found and that one."""
        a = max(0, (j - 1) * CHUNK)
        seg = iq[a:(j + 1) * CHUNK]
        m = len(seg) // FINE
        if m < 2:
            return j * CHUNK
        s = (_db(seg[:m * FINE], m) - before) / step
        score = np.cumsum((s - 0.5)[::-1])[::-1]
        return a + int(np.argmax(score)) * FINE
