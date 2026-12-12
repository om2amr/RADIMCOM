[← README](../README.md) · [Documentation](README.md)

# QRM – local interference remover

QRM takes the interference of your own station and its neighbours out of a whole VFO band. That means switching supplies, chargers,
inverters, LED drivers and the like. It works on the full I/Q of the dongle, 2.048 MHz wide, so the spectrum, the waterfall, the audio
and every decoder of that VFO get the clean signal at once.

It needs **a second antenna on a second dongle** (another VFO), which serves as the **reference**. QRM finds by itself which
interference both antennas hear and subtracts it. Stations that only the main antenna hears well stay.

Local interference does not stay the same: today it is one supply, tomorrow a new charger next door. So QRM has no settings
for one particular interference source. It finds the interference again every second and follows it as it changes.

- Key: **QRM** in the AUDIO group (layout B: beside the BPF key). Click = on / off; right click (layout B) = the QRM
  quick group under TX CONTROL.
- Card: **SETTINGS › VFO › RX CHAIN › QRM – Remover**: on / off, the reference VFO, DEEP depth and width, the live numbers.
- Off by default. **Nothing runs while it is off.**

## What makes it different

Classic noise cancellers (the MFJ-1026, the DX Engineering NCC-2, the Timewave ANC-4 and others) and the "diversity" modes of some SDR programs
combine the two antennas with **one** phase and **one** amplitude. That setting is right for only one frequency, usually
the one you listen to, and you set it by hand. When you tune elsewhere, you set it again.

QRM is built differently:

- **The whole band at once.** A separate weight for every 1 kHz bin over the whole 2.048 MHz: 2048 small cancellers
  side by side. Each one finds its own phase and amplitude, because the interference reaches the two antennas differently at
  every frequency.
- **After the A/D converter, before everything else.** QRM cleans the I/Q of the dongle before it is split into
  channels. The waterfall, the S-meter, squelch, AGC, the noise blanker, DNR, all decoders (FT8, CW skimmer, WSPR,
  RTTY, …) and all MULTIWATCH demodulators of the VFO get the same clean signal. An audio noise reduction (DNR, NR) cleans
  only the one channel you listen to, and only after the demodulator.
- **Automatic.** QRM finds the time offset, the frequency offset and the phase between the two dongles by itself, keeps them locked
  and finds the interference comb by itself. You have nothing to turn.
- **Two cheap, unsynchronised dongles.** The two dongles share no clock. QRM follows the drift of their crystals (LO
  offset, timing). A keychain RTL-SDR behind a 100 MHz upconverter works as the reference, and it even works better than a yagi (see below).

To our knowledge, other amateur radio software does not have this combination: the whole I/Q band, per-bin adaptive weights, and two independent dongles.

### What it does for the dynamic range

QRM works on the digital samples, **after** the A/D converter of the dongle. The converter still has to take the interference. With strong
interference it still uses up headroom, and the gain has to stay lower so that it does not clip. QRM does not change that.
Only an analog canceller before the A/D converter can relieve the converter.

Everything after the converter does gain:

- **The noise floor of the band** goes down where the interference was. Weak stations that were under the interference lines
  become visible.
- **AGC and AGC+, squelch / ASQ, the S-meter** no longer react to the interference. The AGC of a channel near a line does not
  turn the station down because of the line.
- **Decoders** no longer see the interference as a signal. The CW skimmer and FT8 do not decode the interference lines as
  stations, and the waterfall is cleaner.

So QRM improves the **usable** dynamic range of the receiver after the converter, the distance between the noise floor and the strongest
signal. The dynamic range of the converter itself stays the same.

## How it works

1. **The reference is borrowed.** When QRM is switched on, the reference VFO is tuned to the same centre and sample rate
   as this VFO. Its decoders, AGC+ and RTL AGC are switched off. QRM sets its gain itself (REF gain AUTO) from the A/D peak of
   the reference, in single steps at most once a second, so that the weights can follow. AGC+ of the VFO would move the level all the time. When QRM is switched off, the VFO is given back as it was
   (frequency, mode, gain). If the server stops meanwhile, the VFO is given back at the next start.
2. **Frequency offset.** The two dongles never tune exactly the same. A cheap dongle behind an upconverter can be off by
   tens to hundreds of Hz. QRM compares the whitened power spectra of both bands (65536-point FFT, ±5 kHz searched) and finds the
   offset to a few Hz. It is then removed from the reference. No calibration on a time signal (RWM, DCF77) is needed:
   the calibrated main VFO and the interference itself are the calibration.
3. **Time offset.** The two sample streams arrive with different delays, tens of ms, and the delay changes after every restart.
   GCC-PHAT (a whitened cross-correlation) over ±64 ms finds it to the sample.
4. **Fine frequency.** The phase step of the cross-spectrum from one 8 ms chunk to the next, over the bins whose
   step stays the same for 0.3 s, gives the rest of the frequency offset to a fraction of a Hz.
5. **Tracking.** A phase / delay loop keeps the two dongles together: 2nd order for the LO, 2nd order for the delay, plus
   whole-sample timing steps. Two RTL-SDR Blog V4 dongles step their timing by whole samples. A keychain dongle drifts smoothly
   instead (0.9 ppm, about 1.8 samples/s), and its crystal wanders by several Hz in 10 s. The delay loop learns that drift
   rate. With a 1st-order delay loop the lines far from the centre lost their coherence one after another: on 14 MHz the lock
   fell from 30 bins to 0 in 10 s, and on 80 m from 104 to 36.
6. **The interference comb.** A switching supply makes a comb of lines: f0 + n·Δ, its harmonics. Every second QRM
   looks for the bins that are **coherent** between the two antennas (γ² > 0.7 over 0.2 s, > 0.4 over 2 s) and **steady**
   in power, and fits a grid f0 + n·Δ through them (spacing 10–250 kHz). It refines the spacing by least squares
   and makes sure it did not pick a sub-multiple. Only bins within ±1.5 kHz of the grid are subtracted. A station is
   coherent too, but it is not on the grid, so it stays. A steady carrier (an AM station, a beacon, an FT8 tone) stays too.
7. **Subtraction.** For each subtracted bin the Wiener weight w = S_AC / S_CC (the cross spectrum over the reference
   spectrum, averaged over 0.2 s) and the output A − w·C. STFT with NFFT 2048 (1 kHz bins), √Hann window, 50 %
   overlap. Weights of bins that drop off the grid fade out over 2 s. The output is one block (64 ms) late,
   because the reference of the same time must have arrived.
8. **DEEP (optional).** The subtraction can take only what the reference hears. The limit is 10·log(1 / (1 − γ²)): with
   γ² = 0.9 it is 10 dB, with 0.99 it is 20 dB. What is left of the lines and the "humps" around them (the supply's
   frequency jitter, which the reference does not hear) is turned down by the DEEP depth within ± the width of
   each line. It never goes under the local noise floor (the 15th percentile over two comb spacings). Where it would, noise
   of that floor fills in, so no black hole is left in the waterfall. At 30 dB the bin is a notch: a station exactly
   there goes down with it. A smaller depth leaves part of it.

## Settings

| Setting | Range | Default | What it does |
|---|---|---|---|
| QRM | on / off | off | the subtraction |
| Reference | another VFO with its own dongle | C | the antenna that hears the interference. Changing it while QRM is on switches to the new reference |
| REF gain AUTO | on / off | on | QRM sets the RF gain of the reference itself: one gain step a second towards an A/D peak of −10 … −3 dBFS, as much gain as the reference takes without clipping. It starts from the last gain found for that VFO (40.2 dB the first time). Another band needs another gain: on 14 MHz the interference reached the keychain reference weaker than on 80 m |
| REF gain | the gain steps of the reference dongle | (AUTO) | the gain by hand, kept per reference VFO; moving the slider turns AUTO off. Keep REF ADC below about −1 dBFS |
| DEEP | 0 … 30 dB | 30 | how much the rest of the lines is turned down after the subtraction; 0 = off (and its CPU too) |
| Width ± | 1 … 15 kHz | 2 | how far from each line DEEP works. 2 kHz = the line itself; ±8 kHz = most of its hump, but a third of the band; ±15 kHz = two thirds |

Live numbers in the card: STATE (starting, acquire, tracking, locked, and why it is not locked), COMB (spacing found), DEEP (how
much of the rest it takes now), CUT (expected suppression by the subtraction, from the coherence), BINS (bins subtracted),
LAG (time offset of the reference), LO (frequency offset), STEPS (timing steps followed), CPU, REF ADC (the A/D peak of the
reference over 1 s: amber from −3 dBFS, red CLIP above −1 dBFS).
The quick group (layout B) has QRM, AUTO (REF gain), REF gain, the DEEP depth and width (mouse wheel one gain step / 1 dB / 1 kHz), COMB
and the SUB and DEEP bars.

## The reference antenna

- It must hear **the interference** as strongly as possible, and **the stations** as weakly as possible. Put it near the source (the house, the
  supply), or use an antenna that does not suit the band at all: a V/UHF antenna, a short wire.
- It needs its **own dongle** (a second VFO). A chained VFO on the same dongle is the same signal and cannot be the reference.
- How well the reference hears the interference sets the limit. Measured on 80 m, 47 kHz comb of a switching supply:

| Reference | Hears the comb | Coherence γ² | Subtraction | With DEEP 30 dB |
|---|---|---|---|---|
| VFO C: V/UHF yagi, RTL-SDR Blog V4 | weakly | 0.7–0.9 | −8 … −11 dB | lines −13 … −30 dB, humps −11 … −21 dB |
| VFO E: keychain RTL-SDR + 100 MHz upconverter, own wire, 80 m | +20 … +28 dB over its floor | 0.9–0.99 | −13.5 … −15 dB (~105 bins) | rest −25 dB |
| the same on 14 MHz (comb 9–12 dB over its floor, full gain) | weakly | 0.8–0.9 | ~−7 dB (16–36 bins) | |

Strong stations (FT8 3573 kHz, AM 3855 / 3955 kHz) stayed at 0.0 dB in all tests.

The keychain dongle had a −68 … −112 Hz offset that wandered by about 5 Hz in 10 s, and a 36–90 ms time offset
that differed after each restart. QRM found and followed all of it by itself.

## Limits

- **Only a comb.** QRM takes interference that comes as lines on a regular grid (switching supplies and other periodic
  sources). Broadband hiss without lines (e.g. a plasma TV) is not on any grid. Pulses (ignition, fences) belong to the
  noise blanker (NB).
- **Only what both antennas hear.** The subtraction cannot go deeper than the coherence allows (above). The rest is DEEP's job.
- **The comb drifts.** The grid is found every second, and a grid not found is kept for 10 s.
- **A station exactly on a line** loses part of its signal there. With DEEP 30 dB it loses all of it in that 1 kHz bin.
- **Transmit:** while the FT-897 transmits, the weights and the loop hold (no learning from our own signal).
- **The reference VFO is not yours while QRM is on.** It is tuned with this VFO and its decoders are off.

## Cost

Measured on the station (SETTINGS profiler, card CPU):

| | CPU (% of one core) | Memory |
|---|---|---|
| QRM on, DEEP 0 | ~16–19 % (module), VFO process +22 % | +11 MB (reference ring 8 MB) |
| QRM on, DEEP 1–30 dB | ~21–24 % (one more FFT of the band per frame) | the same |
| QRM off | 0 | 0 |

Acquiring the lock (GCC-PHAT over ±64 ms, the coarse offset) runs only until the lock is found.

## HTTP API

`POST /api/set` of the VFO: `nc` (on / off), `nc_ref` (the reference VFO), `nc_deep_db` (0 … 30), `nc_deep_khz` (1 … 15).
The status has `nc`, `nc_ref`, `nc_refs`, `nc_deep_db`, `nc_deep_khz` and `nc_info` (state, locked, bins, db, deep_db,
comb_khz, lag_ms, lo_hz, steps, late, cpu, ref_peak_db). See [API](../API/API.md).

Code: `noisecancel.py` (the canceller and the borrowing of the reference), `static/nc.js` and `static/nc.css` (key, card, quick group).
