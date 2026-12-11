[← Documentation](../README.md)

# ATC speech to text (experimental)

> [!WARNING]
> **An experimental feature that we are still tuning.** The text is often incomplete or wrong (callsigns, numbers,
> waypoints); never take it for what was really said. **Watch the CPU:** Whisper is by far the heaviest part of
> RADIMCOM – while a transmission is transcribed it takes several CPU cores at full load, and on a busy frequency it
> transcribes nearly all the time. On a weaker PC the audio of the VFOs may skip; then lower **THREADS** (below) or
> switch ATC off.

The voice of an airband channel in AM is written as text by a local AI model, on the CPU of this PC, without any
cloud service. A callsign heard is matched to an aircraft that our ADS-B / FR24 sees and selected on the COMPOSITE map.
Files `atc.py`, `static/atc.js`.

## Install

The model is not in the setup package (about 1.7 GB with faster-whisper):

- **Setup:** tick *Download the ATC speech to text* on the tasks page (offered again when a new setup brings another
  Python), or
- **later:** run `install_atc.bat` in the RADIMCOM folder (faster-whisper into `lib\whisper`, the model into the
  Hugging Face cache of the user, `%USERPROFILE%\.cache\huggingface`; it stays there after an uninstall).

Model: [jacktol/whisper-medium.en-fine-tuned-for-ATC-faster-whisper](https://huggingface.co/jacktol/whisper-medium.en-fine-tuned-for-ATC-faster-whisper)
(Whisper medium.en fine-tuned on ATC radio, CTranslate2 int8). The airline telephony (RYR → "Ryanair") comes from
[OpenFlights](https://openflights.org/data) (`openflights_airlines.dat`, Open Database License).

## Use

- **ATC** key (group DECODE, under COM): on / off for the VFO. It works only in **AM on the airband 118–137 MHz**;
  elsewhere the key is dimmed. The key blinks fast while a transmission is transcribed, slowly while the model loads
  (the first start after a while, ~10 s), red on an error.
- **A transmission** is the voice from the squelch opening to its closing: set the squelch (SQL bar or ASQ) so that
  it opens only on speech. Transmissions shorter than 1.5 s are left out (mostly clicks and "roger", they cost CPU and
  bring no callsign), longer than 30 s are cut. Whisper gets the voice after the demodulator, before LPF / HPF and the
  volume, brought to −20 dBFS.
- **The text** appears in the transcript box of the COMPOSITE map (bottom right) with the callsigns coloured; the AD
  under the clock shows the state. A callsign that fits an aircraft on the map selects it (without moving the map); a
  partly heard one (e.g. *Air China two three four* for CCA1234) is joined to the aircraft that fits best (≈).
- **Daily log:** LOG in SETTINGS › DEBUG › ATC-AI or SETTINGS › DATA/LOG → `data\logs\atc\YYYY\MM\DD\atc_YYYY-MM-DD.txt`
  (UTC, frequency, length, level, the text and the callsigns).

## ADS-B prompt (automatic)

Whisper takes a text given before the audio (*initial prompt*) as heard just before the transmission, and then writes
the words in it right more often. RADIMCOM puts there the **callsigns of the aircraft around, spoken** as the
controller says them (RYR4KP → "Ryanair four kilo papa", a registration spelled out):

- **Source:** our own ADS-B and the ADS-B RECEIVER of all VFOs (local data first). When none of them has had any aircraft
  for 60 s, the aircraft that adsb.fi sees within 160 NM of the station are used instead.
- The aircraft within 300 km heard in the last 2 minutes, airborne first, then the nearest; gathered every 15 s, only
  while ATC is on.
- Whisper keeps only the last 223 tokens of a prompt. The callsigns are therefore added, nearest first, only while the
  PROMPT (below) and they fit (counted with the tokenizer of the model): the PROMPT is never cut. Typically 15–20
  callsigns.
- A text with 3 or more callsigns of the prompt in it is Whisper reading the prompt on noise: it is dropped.
- On by default; **ADS-B PROMPT** in DEBUG › ATC-AI › WHISPER switches it off (e.g. for an A/B comparison). Our test
  (2026-12-01): clearly more callsigns found with it.

## SETTINGS › DEBUG › ATC-AI

The transcripts and the Whisper settings. The settings are **one for the whole station** (`data\atc.json`), taken at
the next transcript of every VFO.

- **START / STOP** (= the ATC key), the state, **LOG**, **CLR** (the list on this page only).
- **WHISPER:**
  - **BEAM** 1–5 (default 5): how many guesses Whisper keeps. 1 is only ~4 % faster and finds fewer callsigns.
  - **THREADS** 1 … the CPU threads of the PC (default 8): the CPU threads Whisper uses. More = the text sooner, but
    while it transcribes those cores are taken from the receivers (the audio of a VFO may skip); fewer = slower text,
    the audio safe. 4 instead of 8 is about 20 % slower. A change loads the model again on each VFO with ATC (a few
    seconds, at its next transmission).
  - **FALLBACK** (default on): a text that looks wrong (repeated words, low certainty) is tried once more at
    temperature 0.4. Off = one try only.
  - **NO TIMESTAMPS:** no times of the segments (not used), a little less CPU.
  - **ADS-B PROMPT:** above.
  - **GAP** 0.1–2.0 s (default 0.1 s): how long the squelch stays closed before the transmission goes to Whisper.
    Shorter = the text sooner, a pause in a sentence may cut it; longer = whole sentences, a quick reply may join.
  - **PROMPT** (off by default; a text for the Bratislava / Wien area filled in): the stations and phrases of your area,
    spelled as you want them in the text. Keep it short (no airlines: the ADS-B prompt brings those around), so it
    leaves room for the callsigns. Commas and full stops belong there: Whisper copies the style of the prompt.
  - **HOTWORDS:** words Whisper should prefer, e.g. the waypoints of your area. They have their own room of 223 tokens
    beside the prompt. Write them as words separated by spaces (`Mareg Ergom Rajka`): capitals and commas cost more
    tokens (50 five-letter waypoints: 116 tokens like this, 192 as `MAREG, ERGOM, …`).
  - **DEFAULT:** all back.
- **TRANSCRIPTS**, the newest on top: UTC, MHz, the text, **→ the callsign** found (≈ = joined by its number to the
  aircraft that fits best) and the last column: the **navpoint** said (yellow, a five-letter name of the HOTWORDS found
  in the text; more of them: the first one and +N, all in the tooltip), else **map yes / no** (an aircraft with that
  callsign on the COMPOSITE map; **map ?** when the map was not open). The tooltip of the time: the length, level, the
  time it took and the Whisper settings it was made with (e.g. *beam 5, 8 threads, prompt, ADS-B prompt 16, hotwords*).
- **THE PROMPT WHISPER GOT** (right): **NOW** – the prompt the next transmission gets (refreshed every 15 s while the
  page is open), the callsigns in it (green = new since the last look, *gone* = left), their source (*own ADS-B / FR24*
  or *adsb.fi*); under it the prompt, hotwords and settings of the transcript clicked (or the newest).

## Cost

Measured on the author's station (a PC with 16 CPU threads, RADIMCOM running, 40–150 airband transmissions):

| | |
|---|---|
| CPU per transmission | about 40–70 core·seconds (with 8 threads: ~5–8 s with 8 cores busy) |
| Speed | ~1.5–2× real time; a 5 s transmission takes ~7 s |
| Memory | ~0.9 GB more for each VFO with ATC on (each loads its own model) |
| ATC off | nothing runs, no memory (the model is loaded at the first ATC on) |

A queue of 8 transmissions: when the CPU does not keep up, the oldest one is dropped.

Tested and not used (2026-12-01, details in the development notes): Whisper *small* fine-tunes (~2× faster, 27–35 %
fewer callsigns), voice activity detection (drops weak AM speech), whisper.cpp (the same speed), several transmissions
in one 30 s window (−15 % CPU, callsigns lost or swapped).
