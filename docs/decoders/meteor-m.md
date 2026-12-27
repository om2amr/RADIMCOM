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
  When 137.9 or 137.1 MHz is not in the band of the VFO, ON tunes it to 137.5 MHz, where both are.
- **Both frequencies are watched.** The satellites are switched between 137.9 and 137.1 MHz from the ground now and then. Until good
  frames come, both are measured every 4 s and the decoder goes to the one with the signal. It stays watched only while
  both are in the band: a VFO tuned elsewhere shows `off` at the missing one.
- **80k signal: not decoded** means that the satellite sends in its other mode (80 kBd). The decoder can only do 72 kBd.
- Doppler correction and mode of the VFO do not matter, the decoder takes the raw samples and corrects them itself. It
  excludes the other decoders on the IQ (DAB, ACARS, VDL2, ISM, AIS, ADS-B, HFDL, SONDE, CELLS, GPS).
- A finished pass (at least 4 rows of 8 lines) is saved in `data\lrpt`: `.png` (the picture with borders, north up) and
  `.npz` (the channels as received, so every view can be made again later). The name holds the UTC time of the first line,
  the satellite and the VFO (`meteor-m_20261225_085716_N2-3_B`); the list shows the VFO too.
- **Two antennas are better than one:** with METEOR-M on on several VFOs that have dongles of their own, their signals are added up
  before they are decoded, by itself. Each still saves its own picture. A weaker antenna helps too, and one that hears nothing
  does no harm. On the recordings below this gave 1.6 times the frames of the better antenna alone. SIGNAL shows how many VFOs are added up.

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
| **SIGNAL** | frequency, SNR (Es/N0; a picture needs about 1 dB) and the number of VFOs added up, good frames and share of bad ones, what is left of the carrier offset after the Doppler correction (the clock error of the dongle), the symbols (four separate clouds = a good signal). Until good frames come: the level of both channels (`.9: 2.1 · .1: 8.4 dB` = 137.9 and 137.1 MHz), 3.5 dB and more is taken for a signal |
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
   Doppler shift from the orbital elements, and looks for the two lines that the squared OQPSK signal has, every 4 s. After
   good frames the offset found is used again even without the lines. While the receiver runs without good frames, the
   search goes on: a signal on the other channel that is at least 3 dB stronger takes it over, at once from 7 dB, below that
   after two measurements at the same place (the empty channel gave up to 6 dB on our recordings).
2. `lib\lrpt\lrpt_rx2.exe` is our own receiver for weak signals (OQPSK, 72 kBd, convolutional code 1/2, K = 7,
   Reed–Solomon 255/223 four times interleaved):
   - No loops that could slip. The clock and the carrier are calculated from the two lines of the squared signal around each
     moment, so the place of the frames is kept through a fade.
   - The start of the frames is looked for by adding up the sync words of many frames.
   - Each frame (0.11 s) is decoded as a whole, up to 8 times. A BCJR decoder gives the probability of every bit; Reed–Solomon
     takes the least sure bytes as lost. Every one of the 4 code words that comes out is certain for the next run and helps the
     others, and so do the sync word and the header that follows from the frame before.
   - The decided symbols make the carrier and the level more exact for the next run.
   - The receivers of several VFOs exchange their symbols (shared memory), find the time shift between them and add them up,
     each with the weight of its quality. For this a frame waits up to 0.45 s. When the sum fails, the own signal alone is tried.
   - A frame passes only when Reed–Solomon with at least 4 check bytes to spare accepts it. In simulated passes no wrong
     frame got through.
3. Each row gets its place from the time the satellite wrote into it, so lost data leave a gap where it belongs.
4. The place of a pixel on the Earth follows from the orbit, the time of the line and the angle of the mirror (110.4°
   across). The camera is taken to look at the centre of the Earth, with a small correction of its mounting (roll, yaw) and
   of the time for each satellite. For N2-4 they were fitted to the coasts of four passes, by day and at night: the lines
   then lie within about a pixel (1 km under the satellite). For N2-3 they are not checked yet.
   The channels of the camera do not see quite the same point; channels 1 and 4 are moved onto channel 2 by whole pixels
   (up to 3), so that the colour pictures have no coloured edges. Channels 3, 5 and 6 are not measured and stay as they are.
5. For 3D the server sends a net of points (every 4 rows, every 14 pixels) and the graphics card stretches the picture over it.

`lrpt_rx2.exe` is built by `installer/build_lrpt.sh` from our `installer/lrpt_rx.c`; the packets and the JPEG strips are read by
parts of [meteor_decode](https://github.com/dbdexter-dev/meteor_decode) by dbdexter (MIT). Ideas of the geometry and the colour views:
[SatDump](https://github.com/SatDump/SatDump) (no code of it is used). Borders: Natural Earth 1:10m.

## Cost

Measured 2026-12-24 and 25 on the development PC (i7-10700K), RTL-SDR at 2.048 MS/s:

| | CPU (% of one core) |
|---|---|
| Off, or on and no Meteor-M over the horizon | 0 (no program runs) |
| Over the horizon, searching for the signal | about 21 % |
| Receiving | about 12 % `lrpt.py` + 10 % `lrpt_rx`, 15 % when it adds up two VFOs |
| Receiver running without good frames, both channels measured (2026-12-27, replay) | about 25 % `lrpt.py`; about 13 % before it measured both |
| 3D, server | 8 ms once for a whole pass (212 KB) |
| 3D, browser | 0.1 ms for each redraw, only when something changes |

3D takes about 40 MB of the memory of the graphics card for a pass (calculated); it is freed when 3D is switched off.

## Tested

In JN88WQ: five live passes of N2-4 (highest elevation 11–56°, day and night) and one of N2-3. From one pass recorded
on two receivers came 41 % of the blocks from the vertical, 28 % from the yagi and 46 % from both joined (between the first and
the last line received). The highest
(signal + noise) / noise was 8.7 dB on the vertical and 6.4 dB on the yagi. 3D was tested with saved pictures and a pass
played back line by line.
