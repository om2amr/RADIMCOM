[← README](../../README.md) · [Documentation](../README.md)

# FREEDV: digital voice on HF

The **FREEDV** key in the MODE group (under DRM) receives and transmits [FreeDV](https://freedv.org), the digital voice of
radio amateurs on shortwave: **RADE V2** (FreeDV 3.0 and newer) and **RADE V1** (FreeDV 2.x). The older modes 700D, 700E
and 1600 are left out. The modem and the vocoder are those of the FreeDV team, in a separate program
`lib\freedv\freedv_rx.exe`; it is part of the setup, nothing else has to be installed.

> [!NOTE]
> **Tested on the air:** V2 receiving and transmitting on 80 m, with one QSO so far; the transmitted signal was checked
> with a second receiver up to full power.
> **Not tested on the air yet:** transmitting in V1. It was only decoded back on the PC.

## Receiving

1. Press **FREEDV**. The **FREEDV** tab opens (next to SPECTRUM, there only in this mode).
2. Pick a **calling frequency** in the head of the tab, or click the frequency of a station in the list on the right.
3. Leave the version on **AUTO**: it listens to V2 and V1 at once. V2 or V1 alone listens only to that one.

Without a FreeDV signal the VFO is silent, so noise is never heard. The VFO always shows the **USB dial frequency**.
V1 is sent in LSB below 10 MHz (except on 60 m) with the dial 3 kHz higher; that is the same place on the band, so stay
on the USB frequency for both. The channel is fixed at 2.7 kHz.

| Block | Meaning |
|---|---|
| STATION | The callsign sent with the voice. V2 repeats it during the over, V1 sends it only at the end. |
| VERSION | The version received and its sideband. |
| SIGNAL | SNR in 3 kHz. V2 is understandable down to about −2 dB on a fading path, V1 to about 0 dB. |
| TUNING | Offset of the signal, followed by AFC. V2 is caught within about ±90 Hz, V1 within ±50 Hz. ▲ / ▼: the signal is higher / lower, tune there. |
| OVER | Length of this over. |

Each over is a row of the list below: time, frequency (a click tunes there), callsign, version, SNR, offset and length.
**LOG** writes them to `data\logs\freedv`. **SPEC + WF** shows the spectrum and the waterfall in the top third of the tab.
LPF and HPF work on the decoded voice; AFI and MULTIWATCH do not work in this mode.

## FreeDV Reporter

The right side of the tab lists the stations of [qso.freedv.org](https://qso.freedv.org): callsign, distance, frequency,
version, transmitting or not, the last station each of them heard with the SNR, and its message. Those that hear you come
first. **BAND** shows only the band of this VFO. A click on a frequency tunes there (for V1 in LSB to the right USB dial).

**QRV** puts your own station into this list. It is off by default and is remembered.

- **What is sent:** callsign and the 6-character locator (SETTINGS › STATION; a square of about 5 × 6 km, public), the program and its version,
  receive only or not, the frequency, whether you transmit, the message you typed, and the callsigns you decode with
  their SNR. The list is **public**.
- With QRV off the list is only read, and only while a page shows the tab; nothing about your station is sent.
- Leaving the FREEDV mode takes the station off the list. An IQ file or a VFO of another station (COMMUNITY) is never
  reported.
- A station can ask you to change the frequency; the request shows above the list and a click tunes there.

## Transmitting

It needs a VFO that the [FT-897](../ft897.md) follows, PTT switched on, and your callsign in SETTINGS › STATION.

1. Press **MIC**, then hold **PTT** or SPACE and talk. Without MIC the PTT is refused, because the radio would send its
   own microphone as SSB. DVK messages go out in FREEDV too (not tried on the air yet).
2. The radio goes to DIG, as for USB. The version is the one chosen in the tab; with **AUTO** it is the one last heard on
   this frequency within 10 minutes, otherwise V2.
3. After PTT is released the radio stays keyed for about half a second more, until the end of the over is out.

Your callsign goes out with the voice. V1 carries at most 8 characters of it. FREEDV cannot be sent through an inverting
satellite transponder.

**The voice.** Only EQ, NR and Mic of SETTINGS › FT-897 › MIC are used; Comp, Clip, Treble and Band are not, because the encoder wants
natural speech. The loudness is then set by itself (−23 LUFS as in FreeDV, by −12 to +18 dB) and kept for the next over. A
louder voice does not give more power.

### Setting the power

FreeDV goes out without pauses, so the radio gets much hotter than in SSB. Its level is the **FREEDV** slider in
SETTINGS › TRANSCEIVER › FT-897 › TX LEVEL, independent of the SSB level: 0 dB is the maximum, 3 dB less is half the power.

**TUNE** of the FREEDV tab finds it by itself:

1. Set the power on the radio. Use a dummy load or a free frequency.
2. Press **TUNE**: a steady 1 kHz tone goes out, at most 30 s; another click or SPACE stops it. It waits until the antenna
   tuner is done, then looks for the level with the most power at which the ALC of the radio is **0**, in about 5 to 10 s.
   The TX MOD row shows the level tried (`FDV −10.5`, amber) and found (green).
3. The result is saved as the FREEDV level and TUNE ends by itself a second later. DRIVE does not change, so FT8 and SSB keep their power. TUNE ended earlier, HIGH
   SWR or no ALC from the radio leave the old value.

The tone has the same peak as FreeDV, V2 and V1, so with the ALC at 0 there it should stay at 0 in an over too.

The FREEDV level is one for all bands and **DRIVE** (one value per band, for SSB, FT8 and CW TX too) is added to it. So press
TUNE of the FREEDV tab again after a change of the band or of the power, and after the TUNE of the TX keys or of FT8, which
changes DRIVE.

By hand: start at −25 dB (the default), press PTT and add 1 to 2 dB at a time while the ALC stays at 0. Keep the average power
at about half of the radio's PEP or less.

On the station's FT-897 **−9 dB** was right at full power on 80 m, −2.5 dB on 10 m; −3 dB drove its ALC almost to the maximum. The VFO window shows the ALC with SETTINGS › FT-897 › RADIO › TX meter = ALC. The peaks of V1 are about 2.5 dB higher than those of V2: check the
ALC again when you change the version.

**The ALC over 0 lowers the level by itself**, separately for V1 and V2, see [FT-897](../ft897.md#too-much-alc-lowers-the-level).

**Is the signal clean?** V2 is about 0.9 kHz wide, V1 about 1.6 kHz. In the AF spectrum while transmitting, the scale is
90 dB high, so the low shoulders about 30 dB under a V2 signal are normal.

## Log

**QSO ▸ HAMLOG** in the head of the tab puts the QSO into the NEW QSO form of [HAMLOG](../hamlog.md): the last station whose
callsign was received (within an hour), the time of its first over, the frequency, the mode, 59 / 59, and the version with
the SNR as the comment. Nothing is logged yet: check it, change what you need and press **LOG QSO** or Enter. When no
callsign was received, type it there. An unfinished QSO in the form is replaced only after you confirm it.

The mode in HAMLOG is **FREEDV**, taken from the VFO. In ADIF it is `MODE=DIGITALVOICE`,
`SUBMODE=FREEDV`, also for eQSL.

## Cost

Measured, in % of one CPU core:

| Part | CPU | Memory |
|---|---|---|
| Receiving (V2 and V1 at once) | 4–5 % | 12 MB |
| Encoder while transmitting | 0.5 % | – |
| Automatic voice level while transmitting | 0.25 % | – |
| FreeDV Reporter | 0.05 % | 0.7 MB |

Nothing runs in the other modes.

## Credits

RADE and its C version `rade_c` by David Rowe and the FreeDV team, `rade_text` of `freedv-backend` by Mooneer Salem, Opus
(FARGAN vocoder). Licences: [NOTICE.md](../../NOTICE.md).
