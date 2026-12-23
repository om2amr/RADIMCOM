[← Documentation](../README.md)

# ADS-B: aircraft on 1090 MHz

Aircraft transponders answer the secondary radars (Mode S) and most of them also broadcast their own identity, position,
altitude and speed twice a second or more (ADS-B, "extended squitter"), all on **1090 MHz**. RADIMCOM decodes it itself
(`adsb.py`, numpy only, no external program) from the raw samples of the VFO.

## Turning it on

- **DECODERS › ADS-B › ON** (or the **1090.000** key): the VFO goes to 1090.000 MHz at **2.4 MS/s** (an Airspy stays at
  its 2.5 MS/s), the audio of the VFO is muted.
- ACARS, VDL2, DAB, ISM, HFDL and AIS need the dongle elsewhere: ADS-B turns them off, and each of them turns ADS-B off.
- **OFF** gives the previous sample rate back.
- Not on a chained VFO (one that shares the dongle of another VFO).
- Antenna: anything resonant at 1090 MHz (a 6.9 cm quarter-wave whip over a ground plane, a collinear) outdoors with a clear
  horizon. Range is line of sight: 100–300 km for airliners at cruise level; a short whip indoors hears the nearest aircraft only.
  A 1090 MHz filter / LNA in front of the dongle helps much near strong FM, GSM or DVB-T transmitters.

## What is decoded

| DF | Message | Gives |
|---|---|---|
| 17 | ADS-B (transponder) | flight / call sign and emitter category; airborne position (barometric or GNSS altitude) and surface position; ground speed and track or airspeed and heading, vertical rate; squawk and emergency; target state (TC29: selected altitude and heading, QNH, autopilot modes); operational status (TC31: ADS-B version, capabilities, accuracy); TCAS RA broadcast (TC28); alert / SPI |
| 18 | ADS-B of non-transponder devices, TIS-B / ADS-R (relayed by the ground) | the same; TIS-B / ADS-R aircraft are marked **T** |
| 11 | All-call reply | the address of an aircraft (an unknown address must come twice within 30 s) |
| 0, 4, 16, 20 | Altitude replies | barometric altitude, on the ground, alert / SPI; DF16 also a TCAS RA |
| 5, 21 | Identity replies | squawk, alert / SPI |
| 20, 21 | Comm-B (the register a radar read out) | see [EHS](#ehs-the-comm-b-registers) |

DF0 / 4 / 5 / 16 / 20 / 21 carry no address of their own: their CRC is overlaid with it. They are accepted only when that
address belongs to an aircraft heard within the last minute (in DF11 or DF17).

### How

1. The magnitude of every sample (a table lookup for the bytes of an RTL dongle) is integrated: the energy of any half
   microsecond is then the difference of two values, read at fractional sample positions. So the decoder works at any
   sample rate from 2 MS/s, best at 2.4 MS/s or more.
2. Preambles (0.5 µs pulses at 0, 1, 3.5 and 4.5 µs, quiet between them) are looked for at every sample of the block at
   once; the best one within a microsecond is kept.
3. Each preamble is sliced at 5 sub-sample phases into 112 bits: a bit is 1 when its first half has more energy than
   the second.
4. The CRC (24 bits, polynomial 0xFFF409) of all candidates is computed at once: it is linear, so it is the XOR of the
   syndromes of the bits that are 1 (a table of 112 values).
5. A DF17 / DF18 with a wrong CRC: if the syndrome is that of a single bit, that bit is flipped; otherwise up to 3 of the
   5 least certain bits (where both halves had nearly the same energy) are tried. Corrected messages are accepted only
   for an aircraft already heard and counted as **fixed**.
6. Positions (CPR, Compact Position Reporting): the first one from an even and an odd message less than 10 s apart
   (global decoding), the next ones from a single message and the last position (local decoding). A position that would
   mean more than about 1500 kt since the last one, or a first one over 700 km from the station, is thrown away.
   Surface positions need a reference: the station location or the last position.

## The card

- Header: ON, **1090.000**, INFO (this description in short), the counters (aircraft, with a position, messages, messages
  per second, fixed, dropped blocks), the views, a filter, **LOG** and **CLR**.
- **AIRCRAFT**: country flag (from the ICAO address block), ICAO address (→ globe.adsb.fi), flight (→ adsb.lol), squawk
  (7500 / 7600 / 7700 and an emergency in red, the row too, and first in the list), altitude in feet (**G** = GNSS height,
  ▲▼ climbing / descending, "ground"), vertical speed, ground speed (or IAS / TAS), track (or heading), position and its
  age (a click shows it on the MAP), **distance and azimuth from the station location** (SETTINGS › STATION),
  emitter category, signal of the last message (dBFS), **TX kHz** (see [Transmit frequency](#transmit-frequency-tx-khz)),
  number of messages and the time since the last one. An aircraft not heard for a minute is grey; after 10 minutes it is
  removed.
- **MAP**: dark OpenStreetMap, the aircraft turned to their track (yellow; ground = dark yellow; emergency = magenta;
  selected = red; grey after a minute) with flight and altitude, their decoded positions as a white trail, the QTH with
  rings at 50, 100, 200 and 300 km, and the list beside it (a click centres the aircraft and opens its details). A click on
  an aircraft (or in the list) opens the **detail panel** in the top right corner of the map (see
  [The detail panel](#the-detail-panel-of-an-aircraft)); a click on the map or its × closes it. The
  □ key opens the map alone in a new browser tab (`?map=adsb`). **Precipitation** (animated radar, last 30 min) and **Trails** switches in the top right corner; the map keeps its view ([Decoder maps](../features.md#decoder-maps)).
- **RANGE** (a checkbox shown with the MAP): the long-term coverage of the station. Each decoded position is put in a 2°
  sector around the station location; the farthest one in each sector is kept for aircraft up to **10 000 ft** (green),
  **20 000 ft** (yellow), **30 000 ft** (orange) and at any altitude (**max**, violet), and drawn as an outline; a dot marks
  the farthest point of each band (distance, altitude and UTC time in the tooltip). Only a position confirmed by a previous
  one of the same aircraft (less than 2 minutes before) counts. An aircraft heard here (a valid message within 30 s)
  without a position of its own counts with the position adsb.fi sees (at most 30 s old; "position from adsb.fi" in the
  tooltip): good for checking the antenna and receiver with aircraft that only answer the radars. Kept in `data\adsb_range.json` over restarts (saved once
  a minute and at OFF, merged with what is in the file); a station location moved more than 2 km starts it again.
  **CLR RANGE** (click twice, SURE?) empties it.
- **adsb.fi**: each aircraft is looked up once on adsb.fi (adsb.lol when adsb.fi does not answer; at most one request a
  second, needs internet): registration and type go to the **Reg / Type** column (description in the tooltip). An aircraft
  heard here without a position of its own – it answered only the radars (DF0 / 4 / 5 / 11 …) or no position message has
  come yet – is looked up again every 30 s and gets the position adsb.fi sees: **blue** in the list (position, distance,
  azimuth, call sign) and a blue aircraft on the MAP. A position decoded here always wins.
- **FR24** (check box in the card; the receivers set up in SETTINGS › ADS-B RECEIVERS): the aircraft of the station's
  ADS-B receivers (the local Flightradar24 receiver, any dump1090 / readsb box, the ADS-B decoder of a Raspberry Pi in
  REMOTE DONGLES; their BaseStation streams on TCP 30003, joined by the ICAO address) join those decoded here, marked **F**
  after the ICAO address (cyan = only that receiver hears it). The MAP option **FR24 RECEIVER** draws them as a cyan layer
  of their own. The SBS stream has no registration or type: they come from adsb.fi – one request for all aircraft within
  250 NM of the station, at most once a minute and only while the receiver is connected and an aircraft is still
  unknown; one by one (/hex) the few that request did not have. Only aircraft heard by the receiver get them, nothing
  from adsb.fi is added. Measured: about 0.16 s of CPU per request (~0.3 % of a core at one a minute), the cache of up
  to 2000 aircraft below ~1.5 MB.
- **GNSS JAM** (a checkbox shown with the MAP, with **1 h / 24 h**) and the **GNSS** chip beside the counters: see
  [GNSS jamming](#gnss-jamming).
- **MESSAGES**: the last 300 decoded messages: UTC, signal, ICAO, DF, kind and the decoded data. The kind is coloured by
  type: amber identification, green position, blue velocity, teal state / squawk, violet EHS registers, grey radar
  replies, red TCAS RA and emergencies. A click on a row holds the list still (SCROLL PAUSED); the mouse wheel resumes it.
- **WIND**: wind and temperature aloft over the station, see [Wind aloft](#wind-aloft-wind).
- **LOG**: `data\logs\adsb_YYYY-MM-DD.txt` (UTC), one line per aircraft at most once a minute: ICAO, flight, squawk,
  altitude, speed, track, vertical rate, position with distance and azimuth, category, signal and number of messages.

## The detail panel of an aircraft

The panel sits in the top right corner of the MAP (in the map opened in its own tab too). Its height follows the map, and
it has its own scroll bar. The mouse wheel over it scrolls the panel, not the map. The panel is drawn again with every
update; the scroll position and the open COMM-B REGISTERS stay.

- The first line: flight, ICAO address and country.
- A table with a fixed row for each value. A value not received yet stays empty, so the rows do not move.
  - **FLIGHT**: squawk, altitude, vertical rate, ground speed, track, position, distance and azimuth, **Alert**.
  - **AIRCRAFT**: registration, type, model, category, signal, messages, last message, links (adsb.fi, adsb.lol).
  - **AUTOPILOT**: autopilot, altitude hold, VNAV, LNAV, approach, selected altitude (and its source: MCP / FCU or FMS),
    selected heading, QNH (from TC29 and the Comm-B register 4,0).
  - **SYSTEMS**: ADS-B version, TCAS, 1090ES IN, UAT IN, antenna, IDENT, heading reference, TX offset (from TC31).
  - **AIR DATA**: IAS, TAS, Mach, heading, roll, wind, OAT, GNSS − baro altitude (from 5,0 / 6,0 and the ADS-B velocity).
  - **ACCURACY**: GNSS state, NIC with its radius of containment (Rc), NACp with its position error (EPU), NACv, SIL,
    GVA, NIC baro, SDA.
- **COMM-B REGISTERS n / m** (click to open; the state is kept): one row per register. A row shows the decoded value, or
  "supported · none received yet", "format not public" or "not decoded". Once the aircraft has sent its register 1,7
  (the list of the registers it supports), only those are listed and n / m counts them; the tooltip of the title
  describes each register.
- Values from adsb.fi or adsb.lol (not received here) are **blue**.

**Alert** shows, in this order: an emergency squawk, a TCAS RA, **IDENT** (SPI: the pilot pressed IDENT, usually when
the controller asks) or **squawk changed** (the alert flag a transponder raises for about 18 s after its code was
changed). IDENT and squawk changed stay for 30 s after the last message with them. They come from the FS field of the
radar replies (DF4 / 5 / 20 / 21), from the surveillance status of the ADS-B position and from the receiver of SETTINGS
› ADS-B RECEIVER (the alert and SPI fields of the SBS stream).

## EHS: the Comm-B registers

The radars read registers out of the transponders (Mode S Enhanced Surveillance). The reply (DF20 / DF21) carries 56 bits
of data but does not say which register it is. RADIMCOM tells them apart by their layout, and it accepts one only when its
values fit what the same aircraft sends in ADS-B (speed, track, altitude). Once the aircraft's register 1,7 is known, only
the registers it lists are considered. An ambiguous reply is dropped.

| BDS | Content | Decoded |
|---|---|---|
| 1,7 | the list of supported registers (GICB capability) | yes |
| 2,0 | flight / call sign | yes |
| 3,0 | ACAS active resolution advisory | yes (TCAS RA) |
| 4,0 | selected altitude (MCP / FCU, FMS), QNH, autopilot modes | yes |
| 4,4 | meteorological routine report (wind, temperature, pressure, humidity) | yes |
| 4,5 | meteorological hazards (turbulence, wind shear, microburst, icing, wake vortex, temperature, pressure, radio height) | yes |
| 5,0 | track and turn (roll, track, ground speed, track rate, TAS) | yes |
| 5,1 / 5,2 | position report, coarse / fine | yes |
| 6,0 | heading and speed (magnetic heading, IAS, Mach, vertical rates) | yes |
| 2,1, 4,1–4,3, 5,3 | registration, next waypoint, air-referenced state vector | no (listed) |
| 4,8, 5,4–5,6, 5,F | VHF channels, waypoints, quasi-static parameters | no: the layout is only in ICAO Doc 9871, which is not public |

### TCAS RA

A resolution advisory of the collision avoidance (CLIMB, DESCEND, LEVEL OFF…, and the threat when it is sent). It comes
from the Comm-B register 3,0, from the air-air reply DF16 and from the ADS-B RA broadcast (TC28). The aircraft turns red
with **RA** by its squawk for a minute. The voice of TCAS is heard only in the cockpit and is never transmitted.

### Wind aloft (WIND)

True airspeed and heading (magnetic heading + the declination of the WMM2025 model, computed in `magdec.py`) against the
ground speed and track give the wind at the altitude of each aircraft. They come from a 5,0 and a 6,0 of the same
aircraft at most 5 s apart, only while it flies straight. The speed of sound (TAS / Mach) gives the temperature (OAT and
its difference from the ISA). The WIND view averages them in 2000 ft layers over the last 30 minutes. First values on the air:
223–229°, 41–58 kt at cruise levels.

## Transmit frequency (TX kHz)

Every transponder sends on its own frequency within 1090 ± 1 MHz. The narrow humps beside 1090.000 on the spectrum are
these carriers. The phase change from sample to sample inside the pulses of each decoded message gives the frequency
(the noise between the pulses is removed first). The value is the median of the last 48 messages of the aircraft. It
includes the error of the dongle (1 ppm = 1.1 kHz). Checked against the spectrum on a 20 s IQ recording: 114.9 kHz vs
the hump at 116, 24.5 vs 25.

## GNSS jamming

Aircraft with ADS-B version 1 or 2 report how accurate their own GNSS position is (NACp, and NIC from the position
message). A position is **degraded** when NACp < 5 or NIC < 5 and **reduced** when NACp < 8 or NIC < 6.

- The **GNSS** chip beside the counters: OK, or how many aircraft heard in the last minute had a low accuracy. A click
  opens the map with the layer.
- The **GNSS JAM** layer of the MAP: cells of 0.25° × 0.375° (about 28 km) of the last hour or 24 hours, coloured as on
  gpsjam.org: green OK, amber more than 2 % reduced, red more than 10 % degraded. One position of each aircraft is counted
  at most every 10 s. Kept while ADS-B runs; CLR empties it.

Jamming shows as many low values in one area. Spoofing (a good accuracy reported for a wrong position) is not seen this
way.

## Cost

Measured on the station (30 messages a second):

- **TX kHz**: about 0.25 % of one core (a 20 s IQ recording decoded offline, with and without it).
- **EHS, TC29 / TC31, accuracy, GNSS watch**: 2–3 µs per message, below 0.1 % of one core even at 300 messages a second.
- **Memory**: a few hundred bytes per aircraft; the GNSS cells of 24 hours and the wind layers well below 1 MB.
- The detail panel costs nothing more than the popup it replaced.

## HTTP API

`GET /api/adsb` (state, last messages, aircraft with their trails, the wind layers and the GNSS state), `POST /api/adsb {"action": "clear"}` or
`{"action": "clear_range"}`, `GET /api/adsb_range` (the range map: station, bands, sectors),
`POST /api/set {"adsb": true|false}`; events `adsb` (once a second) and `adsbstate`. See [API](../../API/API.md).
