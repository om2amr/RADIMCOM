# HAMLOG: the station log

**HAMLOG** (the **LOG** key, MENU group) is one log of the station for every QSO: the FT8 QSOs of RADIMCOM come in by
themselves, other QSOs (SSB, CW, FM …) are typed in, and the logs of other programs are imported. The log is
`data\hamlog.sqlite`, its settings `data\hamlog.json`; the launcher serves it, so every VFO and every browser sees
the same log. Nothing runs in the background: the work is done when the tab asks (and by the AUTO UPLOAD of eQSL
or HamQSO while it is on).

## A new QSO

- **CALL:** as you type it, the right side shows its country, the distance and beam heading, what the QSO would be
  new for (**NEW COUNTRY**, **NEW BAND**, **NEW MODE**, **NEW**; **DUPE** when the band and mode are already worked,
  **LOGGED** for the QSO just made), the bands worked and the earlier QSOs (a click shows them in the log).
- **DATE / TIME** run with the clock (UTC) and stop when you start typing the call (**NOW** off: the time as entered,
  for a QSO logged later). **FREQ / BAND / MODE** come from the FT-897 when RADIMCOM holds it, otherwise from the active
  VFO (**FROM RIG** key); the reports get the usual form of the mode (59, 599, −10). **NAME / QTH / GRID** are filled
  from earlier QSOs with the call and from QRZ.com; **QRZ.COM ↗** opens the call there, **SPOT ▸** prepares a DX spot.
- **LOG QSO** (or Enter), **DELETE**, **CLEAR** (Esc). A row of the list opens the QSO for editing.

**LIST** has filters (search, band, mode, source, QSL) and statistics; **MAP** shows the grid squares worked /
confirmed (with the same filters, also in its own window).

In the LIST, **QSOs** is the number of QSOs with the station and **BANDS** the bands it was worked on (the band of the row
lit); the tooltip has the number of QSOs per band. Both count the whole log, whatever the filters, and OK1AA, OK1AA/P and
EA8/OK1AA as one station. In a list narrower than about 1480 px the bands are only in the tooltip of QSOs. Cost: one
query when the list loads, 5 ms with 2 600 QSOs.

## FT8

The QSOs of FT8 TX (`data\logs\ft8_qso.adi`) are taken in by themselves. In DECODERS › FT8 the log is used for:

- striking out the calls worked on the band;
- **NEEDED:** each sending station marked **NEW DXCC**, **NEW BAND**, **NEW GRID** or **NEW CALL**; **ALERT** beeps
  at a CQ that would be a NEW DXCC or NEW BAND (each station at most once in 15 min); **ONLY** filters the decodes;
- **HUNT** (see [FT-897](ft897.md#hunt)), which calls the new stations by itself;
- the **QSO LOGGED** bubble over the FT8 map after a QSO.

## IMP / EXP

- Logs found on this computer: **Swisslog** (.mdb, read through the Microsoft Access driver of Windows), **N1MM
  Logger+** (.s3db), the ADIF logs of **WSJT-X**, **JTDX**, **JS8Call** and **fldigi**; any ADIF file (also dropped on
  the tab).
- **FOLLOW** (beside a found ADIF log): its new QSOs come into HAMLOG by themselves, like RADIMCOM's own FT8 log.
- A QSO already in the log (the same call, band and mode within 3 min) is not added again, so an import can be repeated.
- **ADIF export** of the log, with the filters of the list. The mode **FREEDV** is `MODE=DIGITALVOICE`, `SUBMODE=FREEDV` in ADIF,
  in the export, the import and for eQSL. **LQ8** is `MFSK` / `LQ8`, for eQSL `MFSK` alone (LoTW and QRZ.com: see
  [LQ8](decoders/lq8.md#logging)).

## QRZ.COM

With a QRZ.com login the call is looked up as it is typed (name, town, country; the grid only with an XML
subscription); answers are kept 30 days, a call not found one day. An error shows QRZ.com's own reason (e.g. no
subscription). The requests go out as `RADIMCOM/<version>`.

## QSL

- **DOWNLOAD** the confirmations of **LoTW**, **eQSL** and the **QRZ.com logbook** (the QRZ.com Logbook API needs a QRZ
  subscription) since the last download; the QSOs of the log are marked confirmed.
- **eQSL AUTO UPLOAD:** every QSO logged from the moment it is switched on goes to eQSL by itself (looked for every
  minute, at most 20 a round, a duplicate counts as sent); the eQSL inbox is downloaded every 6 h, and the QSOs others
  confirmed on eQSL (E) are uploaded from our side too, which confirms them. The block shows the last round (added,
  duplicates, refused, queued, an error). One uploader for the whole station, nothing while it is off.
- **HamQSO AUTO UPLOAD** ([hamqso.app](https://hamqso.app), not eQSL.cc): enter your personal port from HamQSO (Profile ›
  Receive from other programs; keep it private, whoever knows it can send QSOs with your callsign). Every QSO logged from
  the moment it is switched on goes to your HamQSO log (looked for every minute, at most 20 a round); older QSOs are not
  sent. HamQSO never answers, so "sent" is not "saved": its Status card shows what arrived. **TEST** sends a message
  without a QSO. A QSO changed or deleted here later stays as it was in HamQSO.
- LoTW upload is not built yet (it needs TQSL).

## DX SPOT

A spot of the QSO (kHz, call, a comment of at most 30 characters) to a DX cluster node (DX Spider, CC Cluster,
AR-Cluster) over telnet with your callsign as the login (and a password when the node asks). **TEST LOGIN** logs in and out
without spotting. A node that does not know us gets our name and QTH (from QRZ.com) and our locator once.

## SPEC + WF

The **SPEC + WF** key (in the LIST / MAP / STATS row, and in the QSOs block of CONTEST) shows the frequency scale, the
spectrum and the waterfall in the top third of the tab (heights 2 : 3); the log gets the rest and only its QSO list
scrolls. There the spectrum shows no memory tags and the spectrum / waterfall settings (gears, dB and speed bars) are
hidden; on the SPECTRUM tab everything is as before. The HAMLOG blocks and CONTEST remember the key each for itself.
No extra cost: the spectrum and waterfall are drawn as always.

## CONTEST

The **CONTEST** key turns the tab into a contest log (contest.py, static/contest.js). The QSOs of a contest are kept with
it and every valid QSO is also written into HAMLOG (with CONTEST_ID, STX_STRING, SRX_STRING).

- **The contest** (block CONTEST): choose one or start a new one in **SETUP › NEW CONTEST** from a template. The line under
  it shows the template's rules (exchange, serial numbers, dupes, export) and what you send. **CTY ⟳** downloads the
  newest cty.dat (AD1C, [country-files.com](https://www.country-files.com/)) into `data\cty.dat`: the countries,
  continents and CQ / ITU zones of the calls. Without it a copy another program left on the PC is used.
- **Templates:** General HF (RST + serial, DXCC per band), CQ WW DX SSB / CW (CQ zone), CQ WPX SSB / CW (prefixes),
  IARU HF (ITU zone / HQ), OK-OM DX CW (OK / OM send their district, the rest a serial; rules of 2025) and VHF / UHF
  IARU Region 1 (RST + serial + locator, one point per km, serial numbers **per band**). More templates can be added
  in `data\contests.json` (a list of objects with the fields of `contest.TEMPLATES`).
- **The QSO line:** FREQ and MODE follow the VFO (FOLLOW) until you type them. While the call is typed: **DUPE** (red),
  what would be new (zone, country, prefix, district), the country with continent and zones, the bands worked before;
  the received zone / locator is filled in when known. The serial number is given by the server when the QSO is logged.
  Keys: **SPACE** in CALL = to the exchange, **Enter** = LOG (first to an empty exchange), a dupe needs a second Enter,
  **Esc** = clear and stop TX.
- **F1–F8:** in CW the CW text goes out through CW TX (DECODERS › CW › CW TX must be armed), in SSB / FM the DVK
  message chosen for the key. Texts and messages in SETUP › F-KEYS; `{MYCALL} {CALL} {EXCH} {NR} {RST} {LOC}` are filled
  in. STOP TX (or Esc) stops it.
- **SCORE / RATE:** QSOs, points, multipliers, claimed score, a line per band; QSOs per hour over the last 10 and 60
  minutes, X-QSOs and dupes, ODX on VHF.
- **The list:** a click on a row opens it for editing (SAVE). **×** marks an **X-QSO**: not scored, its serial number
  stays (nothing is renumbered), it goes to Cabrillo as `X-QSO:` and leaves HAMLOG; **↺** makes it valid again.
- **Export:** **EXPORT CABRILLO** (Cabrillo 3.0, header from SETUP › THIS CONTEST) or, for VHF, **EDI** per band
  (REG1TEST, IARU Region 1). **SETUP › THIS CONTEST › EDI BANDS**: `145` writes the bands as 145 / 435 MHz for the contest
  robots that want them (OK / OM); empty or `144` = 144 / 432 MHz.

Cost: nothing in the background; the score is counted once after each change (2 000 QSOs: 30 ms, then 0.6 ms from the
cache), the check while typing a call 4 ms, cty.dat ~1 MB while the server runs.

## Backup

SETTINGS › GENERAL › BACKUP has the item **HAMLOG** (the log and its settings, including the passwords of the
services: keep the backup safe).
