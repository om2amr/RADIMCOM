[← Documentation](../README.md)

# METEOR-M: pictures of the weather satellites (LRPT)

METEOR-M receives the pictures of the Russian weather satellites **Meteor-M N2-3** and **N2-4** on 137.9 or 137.1 MHz and
shows them line by line during the pass, with coastlines and state borders, as a flat picture or **on a globe (3D)**. A
picture is 1568 pixels wide, about 2800 km on the ground, 1 km a pixel under the satellite.

![METEOR-M with 3D on: a daytime pass of Meteor-M N2-4 over Europe laid on the globe, with coastlines and borders; the map shows where blocks were lost](../images/meteor_m_3d.png)

## What you need

- **An antenna for 137 MHz** with a free view of the sky. In the comparison below a vertical for 2 m / 70 cm (X200N)
  received more than a 2 m yagi on a rotor.
- **A dongle of its own** with at least about 1 MS/s; not a chained VFO. Made and tested with an RTL-SDR at 2.048 MS/s.
- **Orbital elements** (SATELLITES tab, downloaded by itself) and the station location (SETTINGS › STATION): the Doppler
  correction, the times of the passes and the borders come from them.

## Use

- DECODERS tab → WEATHER → **METEOR-M** → **ON** and leave it on: it waits for the passes and receives each of them by itself.
  When neither 137.9 nor 137.1 MHz is in the band of the VFO, ON tunes it to 137.5 MHz, where both are.
- Doppler correction and mode of the VFO do not matter, the decoder takes the raw samples and corrects them itself. It
  excludes the other decoders on the IQ (DAB, ACARS, VDL2, ISM, AIS, ADS-B, HFDL, SONDE, CELLS, GPS).
- A finished pass (at least 4 rows of 8 lines) is saved in `data\lrpt`: `.png` (the picture with borders, north up) and
  `.npz` (the channels as received, so every view can be made again later). The name holds the UTC time of the first line.

| Control | |
|---|---|
| **LIVE** / a saved pass | which picture is shown |
| **AUTO** / a view | AUTO shows colours (221) by day and infrared at night. Also 321 and each channel alone; only what the received channels allow. Infrared is inverted: cold clouds are white |
| **BORDERS** | coastlines (yellow) and state borders (red), the circle is your station |
| **CONTRAST** | stretches each channel to the full range of brightness |
| **3D** | the picture on the globe, below |
| **PNG** | downloads the flat picture as shown, full size, north up |
| **DELETE** | deletes the saved pass shown (both files) |

| Block | Shows |
|---|---|
| **SATELLITE** | the Meteor-M over the horizon, its elevation and azimuth, what the decoder does |
| **SIGNAL** | frequency, SNR, good frames and share of bad ones, what is left of the carrier offset after the Doppler correction (the clock error of the dongle), the symbols (four separate clouds = a good signal) |
| **PICTURE** | time of the first and last line (UTC), lines, share of lost blocks, channels, saved or not |
| **NEXT PASSES** | AOS, satellite and highest elevation of the next four |

### 3D

The picture lies on the globe where the satellite saw it. Drag turns the globe, the wheel zooms (up to 25×).

- Lost blocks are transparent, the map of the globe shows there instead of black.
- The day, the night and the gray line around a saved picture are those of the time of the pass.
- During a pass the picture grows line by line; over the last line is the satellite at its height, with rays to both ends
  of the line.
- One pass at a time. Without WebGL2 only the flat picture is there.

### What the colours of the gaps mean

Black (in 3D the map): nothing received. **Yellow or blue strips:** one of the channels of a colour view was lost, the
others are there. Gaps of up to 3 rows are filled from their neighbours. The eastern or northern part of a picture near
sunrise or sunset is dark because it is night there.

## N2-3 is weaker than N2-4

The antenna of N2-3 did not open fully after the launch, so its signal is weak and depends on the direction. The same station
received about 4 minutes of one pass (25° high, two thirds of the blocks in them) and nothing of another (85°). A pass of N2-3 without a picture
is no fault of the receiver.

## How it works

1. `lrpt.py` cuts the channel (about 250 kS/s) out of the raw samples, takes away steady carriers (interference) and the
   Doppler shift from the orbital elements, and looks for the line of the OQPSK in the 4th power of the signal every 4 s. The
   frequency and the offset found are tried first after a fade.
2. `lib\lrpt\lrpt_rx.exe` demodulates it (OQPSK, 72 kBd) and decodes it: Viterbi (rate 1/2, K = 7), frame
   synchronisation, Reed–Solomon, JPEG. The differential code (NRZ-M) is taken off **after** the Viterbi decoder; taking it
   off the soft symbols before, as meteor_decode does, lost 2–3 dB: on the same recordings 2–5 times fewer blocks.
3. Each row gets its place from the time the satellite wrote into it, so lost data leave a gap where it belongs.
4. The place of a pixel on the Earth follows from the orbit, the time of the line and the angle of the mirror (110.4°
   across), with a small correction of the mounting of the camera for each satellite. For N2-4 it was measured on the
   coasts of a real picture (the shift is below a pixel); for N2-3 it is not checked yet.
5. For 3D the server sends a net of points (every 4 rows, every 14 pixels) and the graphics card stretches the picture over it.

`lrpt_rx.exe` is built by `installer/build_lrpt.sh` from our `installer/lrpt_rx.c` and parts of
[meteor_demod](https://github.com/dbdexter-dev/meteor_demod) and
[meteor_decode](https://github.com/dbdexter-dev/meteor_decode) by dbdexter (MIT). Ideas of the geometry and the colour views:
[SatDump](https://github.com/SatDump/SatDump) (no code of it is used). Borders: Natural Earth 1:10m.

## Cost

Measured 2026-12-24 and 25 on the development PC (i7-10700K), RTL-SDR at 2.048 MS/s:

| | CPU (% of one core) |
|---|---|
| Off, or on and no Meteor-M over the horizon | 0 (no program runs) |
| Over the horizon, searching for the signal | about 21 % |
| Receiving | about 12 % `lrpt.py` + 4.5 % `lrpt_rx` |
| 3D, server | 8 ms once for a whole pass (212 KB) |
| 3D, browser | 0.1 ms for each redraw, only when something changes |

3D takes about 40 MB of the memory of the graphics card for a pass (calculated); it is freed when 3D is switched off.

## Tested

In JN88WQ: five live passes of N2-4 (highest elevation 11–56°, day and night) and one of N2-3. From one pass recorded
on two receivers came 41 % of the blocks from the vertical, 28 % from the yagi and 46 % from both joined (between the first and
the last line received). The highest
(signal + noise) / noise was 8.7 dB on the vertical and 6.4 dB on the yagi. 3D was tested with saved pictures and a pass
played back line by line.
