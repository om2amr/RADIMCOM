[← Documentation](../README.md)

# TETRA (experimental)

TETRA is a digital trunked radio used by transport companies, industry, airports and emergency services. This decoder receives
the **downlink of a base station** and shows the cell, its four timeslots, the calls and the short messages, and plays the voice
of calls that are not encrypted.

> **Nothing is decrypted.** Encrypted calls (air interface or end-to-end) are marked **ENC** and stay muted.
> **"Not encrypted" does not mean public:** in many countries it is forbidden to listen to transmissions that are not meant for you, or to
> record, use or pass on what you heard. Receive only what the law of your country allows.
> Voice and messages are not recorded, logged or shared by RADIMCOM.

## Installation

TETRA is an optional task of the setup, off by default; the setup shows a legal notice first. The receiver is part of RADIMCOM. The
**speech codec is not in the package**: the setup, or `install_tetra.bat` at any time later, downloads the C code from etsi.org and the small
compiler TinyCC (about 0.9 MB, both checked by SHA-256) and compiles it on your PC. Without it everything but the voice works.
See [NOTICE.md](../../NOTICE.md).

## Use

1. DECODERS tab → UTILITY → **TETRA** → **ON**. The sample rate of the dongle must be 1.6 MS/s or more. The mode does not matter.
2. Tune to a TETRA carrier: a steady block 25 kHz wide, in Europe mostly in 380–400 and 410–430 MHz.
3. **AFC** tunes the VFO exactly to a carrier that is up to about 6 kHz away.
4. **HEAR** chooses the timeslot: **AUTO** takes the first clear call and stays on it until it ends.

| Block | Shows |
|---|---|
| **CELL** | network (country and network code), location area, uplink frequency, load, highest power of a radio and weakest signal allowed in the cell, encryption with the security class (when the cell announces it), services |
| **SIGNAL** | lock, SNR (amber under 9 dB: blocks start to be lost), errors, frequency offset |
| **SLOT 1–4** | what is in each timeslot now, the called group or radio and the radio that speaks |
| **OTHER CARRIERS** | neighbour cells and calls on other carriers of this cell; a click tunes there |
| **CELLS** | all cells heard, shared by all VFOs, with your own note (`data\tetra_cells.json`, also in the backup); a click tunes to it |
| **CALLS** | the calls: called group or radio, speaking radio, length, CLEAR or the kind of encryption |
| **MESSAGES** | short data messages (SDS) that are not encrypted |

**CLR** clears the calls and messages. A memory can switch TETRA on (its decoder in the MEMORIES editor).

Voice is not recorded: REC and REC SQ are grey while TETRA is on. A recording that was already on goes on when TETRA is off.

A call that nothing is known about yet stays muted on a network that uses encryption, so the beginning of a clear call can be missing there.

## How it works

`tetra_rx.exe` (own code, `installer/tetra_rx.c`, after EN 300 392-2) demodulates the π/4-DQPSK channel of the VFO and decodes the channel coding.
`tetra.py` reads the protocol layers above it and gives the voice of a clear call to `tetra_voice.exe`, whose output replaces the audio of the VFO.

## Cost

Measured on the development PC, % of one core: receiver about 0.5 % and 3 MB, the Python part about 0.1 %, the voice about 0.3 % and 3 MB more while a
clear call is heard. Nothing runs while TETRA is off.

## Tested

On real cells in Slovakia and Austria: cells, neighbours, timeslots, encrypted calls and short messages. The **voice was tested only with synthetic
signals**: no clear call has been heard on the air yet.
