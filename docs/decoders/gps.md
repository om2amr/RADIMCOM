[← Documentation](../README.md)

# GPS: position, time and satellites (GPS L1 C/A)

GPS receives the satellites of the GPS system on 1575.42 MHz (L1 C/A) out of the raw samples of a VFO and shows the
satellites in view, the position fix, GPS time against the clock of this PC and the clock error of the dongle. A
**SYNC PC** key sets the clock of this PC to GPS time.

The receiver is `pocket_trk.exe` of [PocketSDR](https://github.com/tomojitakasu/PocketSDR) by T. Takasu (BSD 2-clause,
`lib\gnss`, built by `installer/build_gnss.sh`). `gnss.py` only feeds it the samples and reads what it says.

## What you need

- **An active GPS antenna** (with its own amplifier) under the open sky; a window or a roof is not enough as a rule.
- **A dongle that hears 1.5 GHz and powers the antenna:** the bias tee of an RTL-SDR Blog V3 / V4 (SETTINGS of the
  dongle) or an external bias tee. A dongle with a TCXO keeps the Doppler search short. Tested with the RTL-SDR Blog V4
  (R828D) at 2.048 MS/s, gain 49.6 dB. An old R820T DVB-T dongle with a hand-made bias tee heard nothing at 1.5 GHz.
- Not on a chained VFO: GPS needs the raw samples of its own dongle.

## Use

- DECODERS tab → UTILITY → **GPS** → **ON**. A VFO that is not on L1 is tuned there (the centre 300 kHz above
  1575.42 MHz, so the DC of the dongle stays off the signal). Its audio is muted while GPS runs.
- The first satellites come in seconds, **the first fix in 1–3 minutes** (the receiver needs the ephemeris of 4
  satellites, sent every 30 s).
- A new centre or sample rate restarts the receiver; the tracking starts again.
- GPS takes the raw samples of the dongle: it excludes the other decoders on the IQ (DAB, ACARS, VDL2, ISM, AIS, ADS-B,
  HFDL, SONDE, CELLS).
- GPS is not offered on the public WebRC page (it would show the position of the station).

### The blocks

| Block | Shows |
|---|---|
| **FIX** | latitude, longitude, locator and the accuracy (standard deviation east / north / up); amber when the fix is older than 10 s |
| **GPS TIME** | UTC from GPS (running), **PC** = the clock of this PC minus GPS time, the **SYNC PC** key |
| **RECEIVER** | the state (starting, searching, tracking, fix), an error, the clock error of the dongle in ppm, dropped blocks |
| **SKY** | the satellites over the horizon, north up, rings at 0°, 30° and 60° elevation; filled = used in the fix, the colour = C/N0 |
| **SATELLITES** | PRN, C/N0 with a bar, Doppler, elevation, azimuth, lock time and the navigation data state |

- **PC offset:** each block of samples carries the PC time it came; the sample of the fix is looked up in them, so the
  offset is the PC clock against GPS without the delay of the processing. The USB delay of the dongle (a few ms) stays
  in. Measured: GPS −0.76 s, NTP −0.77 s on the same PC.
- **Dongle clock:** the slope of the receiver clock bias over 60 s (+ = the dongle is fast). The PPM correction of the
  dongle is the opposite. Measured on the V4: +0.43 ppm.

### SYNC PC

Sets the clock of this PC to GPS time (UTC = GPS time − 18 s). It is offered with a fix no older than 3 s. RADIMCOM
running as administrator sets the clock directly; otherwise Windows asks for the administrator consent (UAC) once for
each SYNC. For 8 s after a SYNC the PC offset is not shown (the blocks still carry times of the old clock). Measured:
0.76 s corrected, NTP after the SYNC −0.007 s.

## How it works

1. The raw IQ of the dongle goes to pocket_trk over a local TCP port (127.0.0.1): RTL bytes as signed 8 bit (the top
   bit flipped), other dongles scaled to it. A full queue drops a block and counts it (a dropped block breaks the
   sample count of the tracking).
2. pocket_trk searches PRN 1–32 (FFT acquisition), tracks them, decodes the navigation data and computes the position
   (PVT) once a second.
3. Its log (`$POS`, `$SAT`, `$CH`, `$LOG` lines) comes back over a second local TCP port and is parsed by `gnss.py`;
   the state goes to the browsers at most once a second.

The PocketSDR source is patched in one place by the build script: its TCP input slept 1 ms after every block, so on
Windows it read slower than real time and the queue overflowed.

## Cost

Measured 2026-12-22 on the development PC (i7-10700K), RTL-SDR Blog V4 at 2.048 MS/s, 6 satellites tracked live:

| | CPU (% of one core) | Memory |
|---|---|---|
| Off | 0 (nothing runs) | 0 |
| pocket_trk | about 32 % | about 35 MB |
| `gnss.py` (byte flip, sockets, log) | 0.6 % | below 1 MB |

## Tested

Live in JN88WQ with an active Libelium GPS antenna on an RTL-SDR Blog V4: 6–8 satellites, first fix after 155 s and 52 s,
accuracy about ±13 m, SYNC PC within 10 ms of NTP. GLONASS, Galileo and BeiDou are not received (PocketSDR could, at a
higher cost; not needed for position and time).
