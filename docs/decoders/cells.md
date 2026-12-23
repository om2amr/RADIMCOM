[← Documentation](../README.md)

# CELLS: the mobile network around you (GSM, LTE, NB-IoT)

Every base station tells all the phones around which network it belongs to and how to use it. CELLS reads this broadcast
information out of the band of the VFO and lists the cells heard. **No calls, no messages and no data of users are
received**: only what a cell sends to everybody.

Own decoder, no external program: `cellscan.py` (the scan), `cell_gsm.py`, `cell_lte.py`, `cell_nbiot.py`. An RTL-SDR dongle at
2.4 MS/s is enough.

## What is decoded

| System | Found by | Decoded |
|---|---|---|
| **GSM** | channels on the 200 kHz raster | operator (MCC-MNC), LAC, cell id, BSIC, traffic and neighbour channels, GPRS, minimum level, hysteresis, phone power, T3212 (System Information 1–4) |
| **LTE** | channels on the 100 kHz raster | EARFCN, physical cell id (PCI), width of the carrier, antenna ports, PHICH (MIB) |
| **NB-IoT** | carriers inside an LTE carrier, in its guard band or standalone | all the networks of the cell, TAC, cell id with the base station (eNB), PCI, minimum level and quality, device power (MIB-NB, SIB1-NB) |

- **The operator of an LTE cell** is in its SIB1, sent over the whole 10–20 MHz of the carrier: more than an RTL dongle
  takes. When an NB-IoT carrier with the same PCI belongs to the cell, its operator is shown as an estimate (**≈**).
- **LTE-M** has no carrier of its own: it runs inside an LTE cell and is not told apart.
- Operators of Slovakia, the Czech Republic, Austria, Hungary and Poland are shown by name, the others as the MCC-MNC
  number.

## Bands

| Key | Band |
|---|---|
| **700** | LTE B28, 758–788 MHz |
| **800** | LTE B20, 791–821 MHz, with NB-IoT |
| **900** | GSM-R, GSM-900 and LTE B8, 921–960 MHz |
| **1800** | DCS-1800 and LTE B3, 1805–1880 MHz |
| **2100** | LTE B1, 2110–2170 MHz |

Only the bands the dongle can tune to have a key (a dongle with the R820T / R828D tuner: 700, 800 and 900).

## Use

- DECODERS tab → UTILITY → **CELLS** → **ON**. It **sweeps all the bands** of the VFO once and tunes the VFO back where
  it was: 83 steps in about 2 min 45 s for 700 + 800 + 900 MHz. The line beside the keys shows the band and the step.
- **STOP** ends the sweep and tunes back. **Tuning by hand** ends it too; the VFO then stays where you put it.
- After the sweep the band the VFO receives is looked at about every 12 s. Outside the mobile bands nothing runs.
- A **SWEEP** key repeats one band, **ALL** all of them.
- A server started with CELLS left on sweeps once too, as soon as the VFO has samples.
- CELLS takes the raw samples of the dongle: it excludes the other decoders on the IQ (DAB, ACARS, VDL2, ISM, AIS, ADS-B, HFDL,
  SONDE) and does not work on a chained VFO.

### The table

System, frequency, channel, network, LAC / TAC, cell id, BSIC / PCI, width, level, ppm, details and the time last seen. A cell not
seen for 15 minutes is dimmed. The **filter** searches all of it; **CLR** clears the list.

- **dB** is the level over the quietest tenth of the received band, not dBm. It is low for an LTE carrier that fills the whole band.
- **ppm** is the frequency error of the dongle's crystal, as the base stations are exact: a handy check of the PPM setting.

### The detail panel

**A click on a row** opens a panel with everything the cell said about itself: identity, channel (downlink, uplink, band), signal,
rules for the phones, and the lists of traffic and neighbour channels (those received here are green). Each item has a short explanation
in its tooltip.

- **TUNE** tunes the VFO to the carrier.
- **＋ MEM** opens the form of a new memory, filled in with the cell.
- **＋ ADD ALL** (above the table) stores all the cells of the table, with a filter only those shown, in the memory group
  CELLS: one memory per carrier, those already stored are left out. Recalling such a memory switches CELLS on without a sweep.

## How it works

The scan does not run on the stream. It copies a short capture of raw samples, works on it in its own thread and rests.

1. **Capture:** 1.25 s where GSM can be, 0.1 s elsewhere. It starts once the VFO has stayed put for 0.5 s and AGC+ has stopped
   changing the gain (waited for at most 3 s).
2. **GSM:** a channel at least 10 dB over the floor is searched for the FCCH (frequency burst); then come the SCH (BSIC, timing) and the
   BCCH (equaliser, Viterbi, parity).
3. **LTE:** PSS and SSS give the PCI and the frame timing, the PBCH gives the MIB. The 6 central resource blocks (1.08 MHz) are enough.
4. **NB-IoT:** the NPSS, measured against the energy of its own 200 kHz only (a loaded LTE carrier right beside must not hide
   it), then the NSSS (PCI), MIB-NB and SIB1-NB. SIB1-NB needs one more capture of 1.25 s.
5. A cell known in full is decoded again only after 5 minutes; until then only its level is updated.

Written from the 3GPP specifications.

## Cost

Measured on the development PC, % of one core at 2.4 MS/s:

| | CPU | Memory |
|---|---|---|
| Off | 0 | 0 |
| On, one band watched | about +5 % | no change measured |
| Sweep of 900 MHz | 42 % (the whole VFO process; 5–8 % before) | up to +110 MB at its peak |
| Sweep of 800 MHz | 64 % (the whole VFO process; 5–8 % before) | about +60 MB at its peak |

## Tested

On real signals in Slovakia: GSM of Orange, Telekom, O2 and the railway GSM-R, LTE on 800 and 900 MHz, NB-IoT in the LTE guard
band. The 700 MHz band was swept, with no cell found there. From the specification or synthetic signals only: NB-IoT inside an LTE carrier and with one antenna port. Not tested:
1800 and 2100 MHz. The MIB of an LTE cell with 4 antenna ports is not decoded yet.
