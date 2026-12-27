# LQ8

**LQ8** (Luis Quesada HB9IPH, <https://lq8.org>, 2026) has the signal of FT8 and other messages: a whole QSO with both
locators, both reports and 73 takes **4 transmissions, one minute**. Range and speed of the signal are those of FT8. The mode
is experimental and few stations use it yet, most of them with qFT8.

It is received and transmitted in **DECODERS › FT8**: the keys **FT8 | LQ8** choose the mode of that VFO (one of them at a time;
FT8 and LQ8 stations do not hear each other). The table is cleared by the change, and a VFO on a frequency key of one mode
goes to the frequency of the other one on the same band.

| Band | 40 m | 30 m | 20 m | 17 m | 15 m | 12 m | 10 m |
|---|---|---|---|---|---|---|---|
| Dial, USB (MHz) | 7.084 | 10.146 | 14.084 | 18.106 | 21.084 | 24.925 | 28.084 |

As FT8, it needs the PC clock within ±1 s. The table, the map, NEEDED / ALERT and the log work as for FT8. Free texts are shown as
plain text: what looks like a callsign in them is only a word.

## Transmitting

Through the FT-897, with the keys of [FT8 transmitting](../ft897.md#ft8-transmitting) (CQ, AUTO CQ, double click, AUTO ANS, HUNT):

| | Message | Shown as |
|---|---|---|
| 1 | `CQ OM0ABC JN88` | CQ |
| 2 | `OM0ABC OK1ABC JN79 -05` | GRID + REPORT |
| 3 | `OK1ABC OM0ABC R+02` | R+REPORT |
| 4 | `OM0ABC OK1ABC 73` | 73 |

- There is no TX1 GRID / REPORT key: the first answer always has both. Reports go from −26 to +5 dB.
- One message can answer **two stations** at full power. RADIMCOM takes its own part out of such a message, but does not send them.
- A decode that comes late changes a transmission already running only during its first ~2 s; later the next slot has it.
- LQ4, LQ2 and LQ16 are not supported.

## The live map of lq8.org

PSK Reporter does not know LQ8, so LQ8 decodes are not reported. The map <https://lq8.org/live/> works the other way round: it shows
the stations that **transmit**, and each one announces itself. The switch **LQ8.ORG** beside the frequency keys (or SETTINGS ›
GENERAL › SPOTS, for all VFOs, off by default) announces your LQ8 transmissions there: callsign, 4-character locator, band, dial
and audio frequency, time, `RADIMCOM` with its version, and a random number that tells two radios of one callsign apart. It
is public for 10 minutes.

- Only a transmission that went out whole is announced: at once on another band, after at least 2 minutes on another
  frequency, else about every 5 minutes.
- The counter beside the switch shows what was sent and what failed (also in the daily log `logs\spots`). `refused` = the
  service did not accept it. Its interface is not documented; ours follows what qFT8 3.52 sends, under our own name.

## Logging

HAMLOG has the mode LQ8. It is not in the ADIF list yet, so the services want it differently (lq8.org, 12 / 2026):

| | Mode / submode | In RADIMCOM |
|---|---|---|
| ADIF export | `MFSK` / `LQ8` | written so |
| eQSL | `MFSK` alone | AUTO UPLOAD sends it so, with `LQ8 digital mode - https://lq8.org` as the message on the card |
| LoTW, QRZ.com | `DATA` / `LQ8` | understood on import; the export does not write it, change it in the file before uploading there |

A QSO that comes back as MFSK (eQSL) or DATA / LQ8 (LoTW, QRZ.com) is recognised as the same LQ8 QSO.

## How it works, what it costs

`lq8.py` packs and unpacks the 77-bit messages, `lq8qso.py` leads the QSO, `lq8report.py` announces it. The demodulator is that
of FT8 (`ft8.py`, PyFT8) with the Costas array of LQ8. Checked against the 49 test vectors of
[lq_lib](https://github.com/lquesada/lq_lib) (MIT); nearly any 77 bits look like a valid LQ8 message, so a message from the decoder
steps that let noise through is taken only when one of its stations was heard before.

Measured 2026-12-27 on simulated signals: at −20 dB 19 of 60 messages (FT8 16 of 60), at −18 dB 57 of 60 (FT8 59 of 60);
no false message in 400 slots of noise. CPU about 4 % of one core, as FT8; the messages take 0.3 MB. Not tried on the
air yet, neither receiving nor transmitting.
