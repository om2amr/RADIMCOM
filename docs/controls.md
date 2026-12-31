[← README](../README.md) · [Documentation](README.md)

# Controls

![The main screen with a yellow callout for each part: S-meter, VFO windows, key groups, monitor and recording, spectrum, waterfall and their controls](images/main_annotated.png)

## Tuning

| Action | How |
|---|---|
| Switch VFO | **VFO-A … VFO-D** button or click on an inactive (grey) display |
| Enter a frequency | click on the active VFO display, type e.g. `7100` (kHz) or `145.5` (MHz), units `k` / `M` / `Hz` also work; Enter (Esc cancels) |
| Tune by one step | ← → arrow keys, or mouse wheel over the spectrum or waterfall (step set by STEP) |
| Next memory | ↑ ↓ arrow keys recall the next memory above / below the tuned frequency, among those visible in the spectrum |
| Tune by a digit | mouse wheel over a digit of a VFO display tunes by that digit's place (1 Hz … 1 GHz); works on inactive VFOs too, without switching |
| Tune to a point | click in the spectrum or waterfall |
| Move the band | drag with the mouse in the waterfall, or in the spectrum outside the passband: the tuned frequency stays, the passband moves with the spectrum; dragged further, it stays at the left / right edge of the section and the frequency changes |
| Move the passband | drag the passband or its label in the spectrum: the spectrum stays in place and the frequency changes |
| Filter width | drag the filter edge in the spectrum |
| Band | buttons in the groups HF HAM, HF BROADCAST, VHF / UHF HAM, OTHER (FM BCAST tunes the last FM station listened to, DAB turns on DAB radio) |

Hovering over the spectrum or waterfall shows the frequency under the mouse.
The label above the passband shows the tuned frequency, under it the demodulation and bandwidth, and at the bottom the
current **SNR** of the channel: the mean power in the passband over the noise beside it on both sides (measured 5× a
second from the full-resolution spectrum, the same value as SNR in the AGC+ card, smoothed over about a second).
Hovering over that label opens a small audio spectrum of the active VFO, up to the end of the passband (it does not depend on
the volume or MUTE). In WFM it shows the demodulated MPX signal up to 20 kHz instead, with the 19 kHz stereo pilot.
In CW mode the bubble also shows the decoded text (the last two lines), from the CW decoder if it is on, otherwise from a separate
decoder that runs only while the bubble is open; the first characters come after ~1–3 s.

If a band or memory is outside the range of the active VFO, the receiver switches by itself to a VFO that can
receive it (e.g. an HF band to the VFO with the converter).

## VFO window

The head shows one dark display window, the selected VFO. The keys **A–H** beside it (**VFO SELECT**) select the VFO: the
selected one is lit yellow, one with an open squelch green, a transmitting one red, a recording one has a red frame; a key
without an SDR is grey. The tooltip of a key tells the frequency, mode, gain and decoders of its VFO. All VFOs (up to
eight in `vfos.json`) keep running and are heard (MAIN / CUE) whichever is selected.

**MULTI VFO:** a right click on a key A–H shows the spectrum and waterfall of that VFO beside the selected one (up to 4 VFOs,
their keys navy blue), another right click takes it away. A click on a tile selects its VFO, the places stay where they are.
The tiles only show; tuning and zoom are in the spectrum of the selected VFO. Remembered in the browser. With 4 VFOs the page
and the GPU process each take about 4–8 % of one core more, the server nothing.

**MUTE** (red) and **CUE** (orange) in the last row of AUDIO, also in the window, belong to the selected VFO. MUTE: that VFO
is silent in this browser, as MAIN and as CUE – the receiver, its decoders, recording and the scanner go on. CUE: that VFO
stays audible at CUE level while another VFO is selected. Both are remembered in the browser.

A band key or memory outside the range of the selected VFO picks a VFO that can receive it, the owner of a chained VFO
first, then one of the same four (A–D, E–H).

- **Top row:** VFO-x (boxed and yellow on the active VFO, green on an inactive one with an open squelch), the name of the
  memory / band plan / satellite transponder (lit on the active VFO; a memory with its own tag colour shows its name in that colour), a red struck-through speaker
  when a decoder (ACARS, VDL2, HFDL, AIS or ISM) has muted the audio of this VFO, and the connection state as a USB icon (a network icon for rtl_tcp
  and SpyServer; on a SpyServer VFO a click on it pauses / connects, amber with ⏸ while paused): green = SDR running,
  blinking orange = connecting (waiting, opening the dongle, LimeSDR calibration), grey = disconnected or error
  (hover for details). A chained VFO shows CHAIN, one out of the range of its dongle owner OOR.
- **Frequency** in the middle.
- **Tone squelch row** under it: the set **CTCSS** tone and **DCS** code (keys TSQ-C / TSQ-D): dark like the unlit annunciators = off or not FM,
  orange = on, lit orange box = the tone / code is received now. **TX-C** / **TX-D** instead of CTCSS / DCS = the tone is only sent (TX only).
- **Info row** under that (each item has a fixed place): RX / TX (red while transmitting), the filter width, the audio
  **HPF** and **LPF** with their cutoffs (lit when on), **ST** (WFM: lit while stereo is decoded, grey without the 19 kHz pilot or with S/M set to mono),
  **SQL** (green while the squelch is open, dark like the other inactive tags otherwise; the tooltip says set / off) and **CONV / BYPASS**, the required position of the manual
  upconverter switch (VFOs with upconverter mode auto; BYPASS in amber).
- **Annunciators** under it, lit when on and dark when off or not used in the current mode: the mode, AGC / AGC+
  (red while AGC+ sees A/D clipping), NF, SP, ALC, NB, NTH, DNR, ASQ, AFI (blinking) and the satellite icon (frequency
  corrected for Doppler by satellite tracking). **REC** and **CUE** sit above the kHz / MHz unit beside the frequency (REC red while recording, blinking while a
  file is written; CUE just above the unit, orange when on; click to toggle CUE for that VFO without switching).
- **RF GAIN** and **SQL** segment bars with their values (squelch only in AM/FM/WFM): drag, click or turn the mouse wheel over
  them. They work on inactive VFOs too, without switching.
- **ADC** bar between them (read only): the A/D converter level in dBFS, −40 … 0 dBFS (the 99.9 % peak of the samples that
  AGC+ measures, else the block peak). The scale has the colours of the AGC+ meter: **green** around the AGC+ headroom target
  for the signal kind and band (target ± dead band under full scale), **blue** too quiet, **amber** too hot, **red** the last dB
  and clipping; the value is coloured by the zone it is in. **Red** only when the A/D clipped more than the AGC+ limit in the
  last 2 s (*Overload: clipping above*, BOLD 0.03 %; that cuts the gain); a few clipped samples under it (an impulse, a
  spike, harmless) only **amber**, with their share in the tooltip. The tooltip shows both peaks, the clipping share and the target.

## Frequency display

- Below 30 MHz in **kHz**: `7.016.500` kHz, the first dot separates thousands, the second is the decimal point.
- From 30 MHz in **MHz**: `439.475.000` MHz.
- The last three (smaller) digits are Hz.

## Function keys

- **MODE**: demodulation. In the 5th column **SAM** (synchronous AM, an option of AM: a click switches to AM with SAM, another click back to the plain envelope detector) and under it its sideband **DSB / SB-L / SB-U** (click: next): DSB both sidebands, SB-L / SB-U only the lower / upper one, so an interfering station on the other side stays out. SAM recovers the carrier (a narrow 30 Hz filter behind a frequency loop that follows a carrier up to ±400 Hz off) and demodulates coherently: in a selective fade, when the carrier gets weaker than its sidebands, AM does not distort. The VFO window shows SAM, SAM-L or SAM-U as the mode. SAM works with **AGC+** (a gain step costs it less than the envelope detector: back in 150–180 ms, AM 270–390 ms); on shortwave AGC+ learns the real size of each gain step, so it does not hunt. **With a manual RF GAIN watch it:** shortwave in the evening is full of strong broadcast stations; with the gain too high the A/D clips: the **RF bar of the VFO window and its dB value turn red** (held 1 s; also whistles, splatter and false signals all over the spectrum), with it too low weak stations sink into the noise. Set it as high as it goes without turning red, and lower it again when the band gets busier. **FILTER**: bandwidth for the current mode (WFM: 50, 75, 150 or 200 kHz, default 200 kHz = the full broadcast signal with the best stereo and RDS; 150 kHz is a compromise, 50–75 kHz help with a weak station next to a strong one but distort and usually lose stereo and RDS; any width up to 250 kHz by dragging the filter edge).
- **GAIN**: AGC switches the automatic gain of the tuner on/off: the tuner sets its LNA and mixer by the strength of everything at its input and does not report the gain, so the page shows only AGC. Moving the RF GAIN slider (in the VFO window or in SETTINGS › VFO › RX CHAIN) ends AGC and sets the gain by hand; AGC off returns to the last gain set by hand. It is not the digital AGC of the RTL2832, which has its own switch in RX CHAIN and works with any tuner gain. **AGC+** (AUTO) sets the tuner gain from the A/D converter and the spectrum of the band: with **smart clipping** it drives the A/D to its top, judged by the mean clipping of the last second, probes the next tuner step and returns when it clips too much, and does not climb when more gain buys nothing (the tuner AGC of the R820T watches only its LNA and mixer, not the A/D). Its settings and meters are in SETTINGS › VFO › ADVANCED › AGC+. The gain flag under the display shows `+` and the gain; the AGC+ key gets a red underline while the A/D clips over the AGC+ limit. With the squelch set, AGC+ makes it work as auto squelch (ASQ lights up), because a fixed level would not fit the changing gain; the slider then only turns it on / off, and ASQ pressed in this state turns the squelch off.
- **TUNE**: **ATU** (autotune) in USB, LSB, AM and CW (CW: the strongest tone within ±400 Hz of the pitch is moved onto the 700 Hz pitch, a max-hold of 0.2 s frames over 1–3 s with parabolic interpolation). With ATU on, a click on a signal in the spectrum or waterfall tunes to the clicked point (without the step grid), listens for a moment and moves the tuning onto the carrier; the key blinks while listening and the passband label shows the shift (e.g. *ATU +130 Hz*) or *no signal*. Tuning by the wheel, the arrow keys, dragging or the VFO display digits starts it too, 0.7 s after the tuning rests, when it moved by at least 150 Hz. Switching ATU on autotunes the frequency tuned now at once. AM: the carrier is found within a few Hz in under 1 s. SSB: the suppressed carrier goes onto the red line (the tuned frequency), snapped onto a whole kHz when it is within 300 Hz of one (SSB stations sit on whole kHz, e.g. 14.265 MHz), otherwise rounded to 100 Hz: the edge of the voice band on the carrier side (the lower one in USB, the upper one in LSB) is found in a held spectrum of the channel (a max-hold over 0.5 s windows, so the pauses of speech do not matter, smoothed over 250 Hz, the edge where the band falls to 40 % of its peak height in dB, walking down from its peak) and the carrier lies 120 Hz beyond it – after ~2 s of speech (up to 6.5 s while nobody speaks); on real 40 m / 20 m / 17 m stations about 60 Hz from the tuning by ear (median). The last 8 analysed blocks are kept in `data/logs/atu`. Tuning elsewhere while listening cancels it.
  **MW** (MULTIWATCH) in FM (narrow, up to 18 kHz), AM, LSB, USB and CW: more demodulators in the band of the VFO.
  **Ctrl+click** (**⌘+click** on a Mac, where Ctrl+click is the right click) in the spectrum or waterfall adds one on that frequency (snapped to the STEP; up to 32, not on the first
  demodulator), Ctrl+click within half the bandwidth of one removes it, **Alt+click** on one in the spectrum mutes it,
  **dragging** it in the spectrum moves it inside the shown section (heard on the way). A plain click on one tunes the
  VFO there. **Ctrl+click on the MW key** switches MULTIWATCH on and adds a demodulator on every memory shown in the
  spectrum now (not on the first demodulator, not twice, up to 32). They all use the mode and bandwidth of the VFO and follow them; each has its own channel filter,
  squelch with the level of the VFO (ASQ included) and the same audio processing as the first one (ALC, NTH, NF, DNR, HUM,
  TNF, APF, SAM, AFI, BPF); decoders, scanner, the tone squelch and BIN stay on the first demodulator. NF, DNR and HUM
  cost CPU on each one (in % of one core: NF ~4, HUM ~1.7, DNR ~1.2–1.6, NTH EXP ~0.5, BPF ~0.4). When MULTIWATCH takes more than half of the
  time of a block, the highest numbers go without NF, DNR, HUM and NTH EXP, so the audio does not break up; *Now* in its
  settings shows *CPU LIMIT* then, its tooltip from which number. **ATU** works on them too (AM, LSB, USB, CW, with the ATU key
  on): a demodulator added or dragged listens to its own channel as the first one does (AM < 1 s, CW 1–3 s, SSB 2–6.5 s)
  and moves onto the carrier; its tag shows *ATU* meanwhile, the list *ATU…*, and the tooltip of its frequency in the
  list the result (e.g. *ATU +130 Hz*, *no signal*). A carrier on the first or another demodulator is not taken. The audio of all, the first one included, sits in the stereo
  field where it is in the spectrum shown now (the left edge left, the right edge right, outside the shown section at
  the edge; zooming or panning moves them smoothly) and is mixed into the stereo audio of the VFO; the first one is mixed mono then
  (no BIN). The marks: the first demodulator (1) amber, the added ones light green (even) / light blue (odd) with their
  number (2, 3 …, kept while others are added, moved or removed; a new one takes the lowest free number, a restart closes the gaps), the tag filled while the squelch is open, dimmed when muted. The MW key switches them all on / off (they are
  kept); WFM, wide FM, DSD, DRM, FREEDV and the scanner stop them. SETTINGS › VFO › AUDIO › **MULTIWATCH**: the list with
  number, frequency, level, place in the stereo field, **M** (mute), **S** (solo, also for the first one) and ✕,
  **CLEAR ALL**, and *Now* with the measured time per block and CPU. **REC SQ** records each demodulator into its own
  file while its squelch is open, named by its frequency (`<MHz>MHz_<mode>_<start>_SQ.mp3`, a new file when it is
  dragged elsewhere; also a muted one), the first demodulator alone in its file; a file shorter than 1.5 s is dropped
  (it would show 0 s in RECORDINGS); **REC** records the stereo mix you
  hear. Cost: one FFT of the dongle block for all of them
  and a small inverse FFT per demodulator; measured 6.2 % of a core for one, 15–17 % for 16 (1.536 MS/s); ~23 % for 32 (synthetic FM test).
- **STEP**: tuning step: 10 Hz, 100 Hz, 1 kHz, 10 kHz in every mode, WFM included. WFM remembers its own chosen step, the other modes share one (in the browser). **Zoom** (1×–1024×) is the bar in the top right corner of the frequency scale: − / + and a click on a cell go to the presets (1×, 2×, 4× … 1024×), the mouse wheel over it, or **Ctrl + wheel** (a touchpad pinch) over the spectrum and waterfall, zooms smoothly by 15 % a notch (values like 3.4×). A new zoom is shown at once and glides to it (about 70 ms): the spectrum, scale and (with WEBGL) the waterfall are drawn from the picture on the screen, stretched or squeezed, until the rows of the new section come from the server. Above 16× the points come from a finer FFT of their own (23 Hz each at 1.536 MS/s). Above 64×, when the section fits in the channel of the VFO (input / 64, at 2 MS/s from 128×), it is a **deep zoom**: its rows come from an FFT of the channel (8192 points, about 3 Hz each, a 0.34 s window, so it reacts a bit slower), 1024× shows about 2 kHz; the section is centred on the tuned frequency and moves with every tuning step (it cannot be dragged aside), and the zoom value is green (about +1 % of one core, only while zoomed in so far). When several FFT points make one point of the waterfall line (1× to 8×), the point is the larger of their mean and their strongest point scaled to the noise: the noise floor stays (+0.4 dB) and a narrow carrier is not averaged away (about +6 dB at 1×). With **WEBGL** on (waterfall settings) a waterfall wider than its place on the screen shows the strongest point of each screen column (by its place in the palette), not a blend of the neighbours, and the waterfall moves smoothly: a new row slides in a little on every frame (60 a second) over the time of one row, instead of the picture jumping a whole line (the newest row shows up to one row later). One row of the waterfall is one point of the screen, also on a scaled page. **Waterfall speed** (WF, 1/8 – 4×) is the same bar in the top right corner of the waterfall: below 1× several rows are averaged into one line (slower, longer history), above 1× each row is drawn taller (faster); the setting is kept in the browser. **Waterfall settings**: the gear in a square above the speed bar; with the mouse over it a half transparent window opens with the **colour scheme** (Classic, Inferno, Viridis, Turbo, Ice, Matrix; only new rows take the new colours), **colour range** and **colour offset**, and **GAIN COMP** (WF GAIN COMP, `wfcomp.py`, on by default): the RF gain of the tuner is taken off the waterfall and the spectrum, so their colours do not jump when AGC+ or you change the gain (each row keeps the correction of its time; each real step measured on the noise floor of the band; not with the tuner AGC; the S-meter and squelch stay in dBFS). Kept in the browser. **Spectrum settings**: the same gear and bar in the top right corner of the spectrum; the bar (dB) moves the **zero** (bottom edge of the spectrum) against the noise floor, −20 … +20 dB in 5 dB steps, the gear opens the **colour schemes** of the spectrum (background gradient / curve: Graphite, Waterfall, Night blue, Phosphor, Amber, Dusk, Ember, Steel). Kept in the browser. **Own colours:** a double click (or right click) on a scheme in SPECTRUM SETTINGS, WATERFALL SETTINGS or the GRAVES waterfall settings opens a bubble beside it: for the waterfall the colour stops from weak to strong signal (colour and position in %, the ends fixed at 0 / 100 %, **+** adds a stop after this one, **✕** removes one) and the background, for the spectrum the background top / middle / bottom and the curve (not *Waterfall*, which takes the waterfall's colours). Changes show at once (the waterfall in its new rows; also the spectrum *Waterfall* scheme and GRAVES when they use that scheme), are kept in the browser per scheme, and **RESET** brings back the built-in colours; ✕, Esc or a click outside closes it.
- **DEC** (group DECODE): turns on the CW, FT8, PACKET, RTTY, SSTV, WEFAX, ACARS, ADS-B, HFDL, VDL2, AIS or ISM decoder (DAB and DSD are keys in MODE with their own tabs). The panels are in the
  **DECODERS** tab next to SPECTRUM; turning a decoder on opens it, a green dot signals a new message/image.
  **One decoder at a time** on a VFO: switching one on (its ON key, a band key, a memory, the ISM key) switches the running
  one off. The tab names the running decoder in green (*DECODERS FT8*), its key has a lit green bar on top also while another
  page is open, and the tab opens on the page of the running decoder (with none, on the page last chosen on this VFO).
- **COM** (group DECODE, under DEC): shows / hides the **COMPOSITE** tab – one map with the positions from the decoders of all
  VFOs (ADS-B, ACARS / VDL2, HFDL, AIS, SONDE), the same aircraft joined, details on the right. See [COMPOSITE map](composite.md).
- **ATC** (group DECODE, under COM; **experimental, heavy on the CPU**): speech to text of the airband (AM 118–137 MHz)
  by a local Whisper model, the callsigns matched to the aircraft of ADS-B / FR24 on the COMPOSITE map. See
  [ATC speech to text](decoders/atc.md).
  Every panel has a LOG checkbox for the daily log:
  - FT8: band buttons (160 m – 10 m) and CLR. The station map has a faint WW locator (Maidenhead) grid: fields
    (JN) always, squares (JN88) from zoom 5, subsquares (JN88wq) from zoom 10.
    Next to each call is **our report**, the SNR we hear the station with, as a filled chip (green ≥ 0 dB, amber
    down to −12 dB, red below; also in the station list and as "RX … dB" in the popup); the reports the stations give
    each other in the messages stay plain yellow text. The keys **GRID** and **RX** in the STATIONS bar switch the grid
    and the report next to the calls on / off (remembered in the browser; the report stays in the list and the popup).

    ![DECODERS tab with the FT8 decoder on 80 m: one 15 s cycle of decoded messages, CQ calls in green](images/decoders_ft8.png)

  - WEFAX: stations (DWD Pinneberg 3855/7880/13882.5 kHz, Northwood GYA 2618.5/4610/8040/11086.5 kHz), LPM/IOC (Auto or fixed),
    NEW and PNG; a click in the image sets that spot as the left edge. Finished images are saved to `data\wefax\`.
    **SLANT** (ppm) with **ALIGN** straightens a slanted image: click two points on a line that should be vertical; it is kept after a restart.
    **AFC VFO** (on by default): once the decoder locks, the VFO is retuned so that the signal centre is at 1900 Hz in USB, without a break in the image.
    Next to the live image a gallery of the last 12 saved images: a click opens one, × deletes it, **DEL ALL** deletes all.

  - CW: a skimmer – a table of up to 16 stations decoded at once (frequency, call, country, WPM, SNR and as much of the
    text as the width takes); SPAN = filter passband, Wide ±3.4 kHz or Visible (the whole spectrum shown on the
    waterfall, up to 64 stations). A click opens a row: the whole text of the station,
    its operator profile and TUNE; the opened station is the followed one (LOG, TUNE in the
    header), AUTO follows the strongest again, CLR empties the table (stations on the air come back with empty text). The decoder measures the noise and the mark level
    itself, so it does not depend on the ALC or the volume.
    Details: [CW decoder](decoders/cw.md).
  - RTTY: SHIFT, BAUD and POLARITY (Auto or fixed), CLR. The info line has backlit badges (speed, shift, polarity
    NORM / REV, Baudot shift LTRS / FIGS; green while locked, blinking while searching), the SNR as an LED bar and the
    known transmission at the frequency (DWD Pinneberg, amateur RTTY segments). **KNOWN…** lists these transmissions:
    choosing one tunes the VFO there (USB, the signal in the passband) and switches the decoder on. Amber **NO BAUDOT** = a strong FSK
    signal whose characters keep failing the start / stop check (synchronous or encrypted data): its text is not
    written (with Auto speed the other speeds are tried first, **CHECKING Bd**). The text runs out like on a teletype
    with a blinking cursor; characters after recent framing errors are dim amber; the UTC time is in the left margin
    at each new line and after a pause. Right of the text a tuning indicator, switched with
    **CROSS** (crossed ellipses: mark horizontal, space vertical, a sharp + = well tuned), **WF** (mini waterfall of the
    passband with the tones M / S; a click there = look for the tones only around that point, **AUTO** = whole passband
    again), **BARS** (mark / space level above the noise, tuning error needle ±50 Hz) and **EYE** (eye diagram).

    ![RTTY decoder receiving the DWD weather broadcast: 50 Bd, 445 Hz shift and reverse polarity detected automatically](images/decoders_rtty.png)

  - SSTV: frequencies (80m–10m, ISS FM), mode selection (Auto by VIS), STOP, PNG and a gallery of recent
    images (saved to `data\sstv\`). Modes Martin M1/M2, Scottie S1/S2/DX, Robot 36/72, PD 50–290;
    AFC and slant correction are automatic. Filter at least 2.7 kHz.

    ![SSTV decoder: band keys, mode Auto (VIS), and the gallery of the last received images](images/decoders_sstv.png)

  - PACKET: AX.25 at 1200 Bd AFSK (APRS 144.800 MHz, ISS 145.825 MHz) and 9600 Bd FSK/GFSK/GMSK G3RUH (satellites),
    both at once (BAUD) and independent of the mode and filter (FM is demodulated from the baseband; 9600 Bd needs at
    least 1.536 MS/s). SCRAMBLER Auto tries 9600 Bd with and without the G3RUH scrambler. AFC shows the tuning error of
    the last 9600 Bd frame. Views: FRAMES (APRS meaning in blue over the raw text, binary telemetry as hex),
    STATIONS (APRS stations with the distance and bearing from the station set in SETTINGS › STATION) and MAP
    (OpenStreetMap; the □ key in its top right corner opens it alone in a new browser tab); the filter field narrows both. Frames with a wrong checksum are only counted.
    Graph on the right: SPECTRUM of the signal around the tuned frequency (averaged, MAX hold; S/N, 99 % bandwidth,
    live 9600 Bd AFC as a green line) or EYE, the eye diagram in real time (9600 / 1200 Bd), with the eye opening now
    and in the last good frame, and at 9600 Bd the deviation and the live AFC.
  - ACARS (classic link, AM 2400 bit/s): channel buttons 131.525 / 131.725 / 131.825 / 136.900 MHz, CLR; **INFO** shows / hides
    the description (hidden by default, also for VDL2);
    click the registration or flight to open the ADS-B map. Plain ACARS, FANS-1/A CPDLC and ADS-C are shown
    with coloured tags.

    ![ACARS card on 131.725 MHz: ADS-C position reports with route, track and speed, and plain ACARS messages, aircraft type and position from ADS-B](images/decoders_acars_legacy.png)

  - ISM: see [ISM decoder](decoders/ism.md).
  - CELLS (GSM, LTE and NB-IoT cells): ON sweeps all the mobile bands of the VFO once and tunes it back, then the band it
    receives is watched; SWEEP keys for one band or all. A click on a cell opens its details. See [CELLS](decoders/cells.md).
  - TETRA (experimental, 380–470 MHz): the cell, timeslots, calls and messages of the tuned carrier, and the voice of clear calls;
    HEAR = the timeslot, AFC, CLR. A click on another carrier or a cell tunes to it. See [TETRA](decoders/tetra.md).
  - GPS (1575.42 MHz, needs an active antenna and the bias tee): ON tunes the VFO to L1; FIX, GPS TIME with SYNC PC,
    RECEIVER, SKY and SATELLITES blocks. See [GPS](decoders/gps.md).
  - METEOR-M (weather satellites, 137.9 / 137.1 MHz): ON tunes the VFO when needed, waits for the passes and receives them by
    itself; LIVE or a saved pass, view (AUTO, colours, channels), BORDERS, CONTRAST, 3D (the picture on a globe), PNG, DELETE.
    See [METEOR-M](decoders/meteor-m.md).
  - HFDL (aircraft data link on HF, 2.9–22 MHz): band buttons centre the VFO on an HFDL band; all HFDL channels
    inside the band of the VFO are decoded at once and the audio of the VFO is muted. See [HFDL decoder](decoders/hfdl.md).
  - AIS (ships, 161.975 / 162.025 MHz): the 162.000 button centres the VFO between the two channels, both are decoded
    at once from the raw samples and the audio of the VFO is muted; MESSAGES / SHIPS / MAP. See [AIS decoder](decoders/ais.md).
  - VDL2 (VDL Mode 2, digital): one centre button 136.500 MHz (re-centres the VFO at 2.1 MS/s; all channels of the region
    are decoded at once), EU and US region buttons, the number of channels (list in the tooltip) and frame count, CLR. Plain ACARS, CPDLC, ADS-C
    and European ATN CPDLC in one table, see [Aircraft data link](decoders/aircraft.md).
    RTL-SDR only, not supported on LimeSDR or Airspy.

- **AUDIO**:
  - One decoder on the IQ of a VFO: DAB, ACARS, VDL2, ISM, AIS, ADS-B, HFDL, SONDE, CELLS, GPS and METEOR-M exclude each other (switching one on
    switches the others off; their sample rate, centre and gain come back).
  - While a decoder works on the raw IQ samples (VDL2, ISM, HFDL, AIS, ADS-B, ACARS, SONDE; the VFO has no audio then) or DAB
    plays, the keys that act only on the audio (S/M, NF, HPF, LPF, ALC, NTH, AFI, ASQ, TSQ-C, TSQ-D, DNR, HUM) are inactive, with
    the reason first in their tip. With DAB the FILTER keys, NB and SP too (NB and SP not while a baseband decoder – FT8, CW, RTTY, …
    – runs beside). With a raw-IQ decoder the FILTER, NB and SP keys stay active: they change only the S-meter then (said in their tip).
    SETTINGS › VFO › AUDIO is faded under a note. The settings are kept and work again once the decoder is off.
  - S/M: WFM stereo / mono (mono = less noise on weak stations).
  - AFI: audio frequency inversion (voice inversion scrambler / descrambler) in all modes except WFM. The audio is mirrored around
    the inversion frequency (SET, AUDIO tab, 500–4000 Hz, default 1750 Hz); the same setting scrambles and descrambles. REC and the decoders get the descrambled audio.
  - NF: automatic notch filter for AM/LSB/USB, finds and removes steady tones (whistles, carriers) by ~40 dB and
    leaves speech. It also feeds the SSTV decoder, so turn it off for SSTV.
  - BPF: audio high-pass (HPF) and low-pass (LPF) filter in all modes except DAB (LPF as steep as
    the channel filter: −6 dB at the cutoff, −80 dB 100 Hz above; HPF 36 dB per octave; together a band-pass). One key for both
    (until 1.4beta4 two keys, HPF and LPF): click = both on / off, lit while either is on; mouse wheel over the left half = HPF
    cutoff, over the right half = LPF cutoff; right click = AF SETTINGS, where the HPF / LPF labels switch each side
    alone. The cutoffs are also typed in SET.
  - QRM: local interference remover. A second antenna (another VFO) is the reference, and the comb of switching supplies
    is taken out of the whole I/Q band of the VFO. Right click = QRM quick group (AUTO, reference gain, DEEP depth and width). See
    [QRM](qrm.md).
    The AF FFT darkens what they cut off. You hear and REC the filtered audio, decoders still get the full audio.
  - SP: remove spurs from local sources. A press forgets all stored spur lines of the VFO, learns the band received now
    (LEARN, ~5 s, the key blinks red) and switches the removal on (steady yellow); another press switches it off.
    Learn on a quiet band. The band-stop is set in SETTINGS › VFO › ADVANCED.
  - ASQ: auto squelch in AM/FM/WFM. The squelch level follows the noise in the channel plus a margin (6 dB by default, SET, AUDIO tab, 2–30 dB).
    The noise is measured in the spectrum of the dongle band (the quietest 10 % of its points, converted to the channel bandwidth), so a signal in
    the channel, even a long one, does not raise the level and close it; in a crowded band (e.g. FM broadcast) the quietest channel power over the
    last 15 s is used when it is lower. The measurement starts again after a change of frequency, mode, bandwidth or gain. The SQL bar
    of the VFO window follows the level in use; so does the yellow mark on the S-meter.
  - TSQ-C / TSQ-D: tone squelch in FM – CTCSS (sub-audio tone, 50 standard tones 67.0–254.1 Hz) or DCS (digital code at
    134.4 bit/s, 104 standard codes, polarity N or I). It adds to the squelch of the SQL bar or ASQ: the audio passes only while
    that squelch is open and the set tone / code is received; without the SQL bar and ASQ the tone alone opens it. One of them at
    a time. Opens ~0.3 s after the tone starts, closes ~0.5 s after it stops; the tone is filtered out of what you hear
    (300 Hz high-pass). Tone / code: mouse wheel over the key, or SETTINGS › VFO › AUDIO (the DCS polarity only there).
    As in every radio, a DCS code is the same as its cyclic shifts, so e.g. 023N also opens on 047I.
    **Right click = TX only** (again = RX + TX; also SETTINGS › VFO › AUDIO › **Tone used for**; common to both keys): the tone is sent
    through the FT-897 but the receiver is not muted without it, for a repeater that needs the tone and does not send it. The keys then
    read **TX-C** / **TX-D**, and the VFO window still shows whether the tone is received.
  - ALC: automatic audio level in AM/LSB/USB/CW; off = fixed gain. Its gain rises smoothly (a ramp, no clicks); the switch
    *Smooth ALC gain* by AGC+ in SETTINGS › VFO › RX CHAIN › ADVANCED turns that off.
    **SETTINGS › AUDIO › ALC** (per VFO): on a louder signal the gain falls at once, then it *holds* and comes back up with
    the *rise* time constant (−10 dB back in about hold + 1.15 × rise). **FAST** (default: hold 400 ms, rise 100 ms) or
    **SLOW** (hold 600 ms, rise 1000 ms), each with its own times (hold 0–2000 ms, rise 100–5000 ms, DEFAULT). While NTH ›
    EXP › FAST is on, FAST is used even with SLOW chosen. The value beside the title and the tooltip of the ALC key say
    which one runs now (*SLOW*, *FAST*, *FAST (NTH EXP FAST)*, with *· ALC+* while ALC+ is on).
    **ALC+** (switch in the same card, default on) follows QSB. In AM the carrier is the reference: the carrier, low-passed
    at 10 Hz, against its level of the last ~3 s puts a fade back at once (at most 15 dB either way); it is also the DC,
    so a fade does not thump (with SAM only the level). In SSB / CW the ALC keeps the peaks of the last 0.3 s: while they
    stay 6 dB over the gain ceiling of the noise, a lower level is a fade, not a pause, and the gain comes up within
    ~0.15 s without the hold; in a pause (only noise) the hold works as without ALC+, so the noise is not pumped up. Off =
    the plain ALC. Cost: +0.04 % of one core per VFO (AM +0.11 %).
    **AGC+ LINK** (switch, default on): when AGC+ changes the RF gain, the sound would step with it until the ALC finds out
    (a lower gain: quieter for hold + rise, the noise floor of the ALC wrong for ~2 s). With the link the step is found in
    the raw samples where it lands (the power of the whole band jumps, to 128 samples), carried through the delays of the
    decimator, SP, the filter, NF and DNR, and the ALC (its level, noise floor, click detector, ALC+ peaks), the noise of
    DNR (at its frame), NTH and the AM carrier move by it at that very sample, along the step response of the filter. A
    10 dB step leaves the sound within ±0.1 dB (USB). *Now* shows the last step and how long ago. Also on a chained VFO
    (it follows the owner's AGC+). Cost: 0.18 % of one core per VFO while AGC+ runs in AM / SSB / CW, nothing otherwise.
  - NTH – Noise Threshold (beside ALC; called DNR before 1.0beta1, config key `dyn`): weak voices out of the noise in AM/LSB/USB/CW – the noise between words is turned down, the speech
    stays at full level. Switches on the parts ticked in SETTINGS › AUDIO (both by default):
    **EXP** – expander (soft noise gate) with a voice detector: between words the audio is turned down by the depth
    (default 12 dB), speech stays at full level. The detector looks at the spectrum every 8 ms – speech has harmonics that
    stand out of the noise even when it is hardly louder, HF noise is flat. *Sensitivity* 1–10 (default 5): weak speech
    chopped → raise it; noise opening it → lower it; *Hold* 20–1000 ms (default 100): words chopped → longer (both only with AUTO off). In CW it watches only the CW passband.
    **EXP AUTO** (default on): sensitivity, hold and depth set themselves – a noise blip lowers the sensitivity, missed weak
    speech raises it, a chop (reopening soon after closing) makes the hold longer, the depth follows the measured SNR
    (8–18 dB); *Now* shows the values in use and the measured SNR (also with AUTO off). It settles in about 2–3 s, after a retune it starts again fast.
    **EXP FAST** (default on, with AUTO) for weak signals: the voice detector smooths less (a syllable is caught one step sooner), the
    audio goes out ~8 ms later so the opening comes before the syllable (look-ahead), it stays open down to 1/3 of the
    threshold (normally 1/2), holds at least 250 ms and closes in 150 ms (normally 80). On simulated weak speech (−3 dB
    over 6 kHz) the share of speech turned down fell from 100 % to 9 %; more of the noise between words stays open. It also
    switches the ALC to FAST.
    The VFO window shows **NTH** (green, in the annunciator row after ALC) while it is on.
    **LIM** – soft limiter instead of the hard clipping, the peaks are rounded; with ALC +4 dB louder.
  - DNR – Digital Noise Reduction (under NTH): in AM/LSB/USB/CW the noise is taken out all the time, also under speech
    (NTH only turns down the pauses; both can be on). Short-time spectrum (27 ms frames, 75 % overlap): the noise of each
    band is the minimum of its smoothed power over the last 1.5 s (minimum statistics), each band gets a Wiener gain from
    the decision-directed SNR (Ephraim–Malah: the rest of the noise stays smooth, no warbling tones), with a floor. After NF,
    before the ALC. **Level** 1–10 in SETTINGS › AUDIO (default 5): the noise lowered by at most 6–24 dB (5: 14 dB);
    *Now* shows the reduction. On synthetic speech in SSB noise (level 5): the SNR under speech +3.4 dB at 15 dB SNR,
    +4.6 dB at 6 and 0 dB, the noise in pauses −12 to −14 dB. The VFO window shows **DNR** after NTH. ~2 % of a CPU core.
    **Algorithm** (SETTINGS › AUDIO › DNR): **WIENER** (the above), **NR4** – spectral bleaching after libspecbleach: the
    noise follows a speech presence probability (not the minimum of 1.5 s, so it adapts at once), the gains are smoothed
    over time and frequency, less "music noise" and about 3 dB less speech lost than WIENER at the same noise reduction.
    The tooltip of the DNR key shows the algorithm and the level; it stays up while the mouse wheel changes the level.
  - NB – Noise Blanker (right of NTH; all modes except WFM and DAB): pulses of ignition, electric fences, switching
    supplies or radar are blanked in the wideband samples of the dongle, before the channel filter, where they are still
    a few µs long. A pulse is a short jump (≤ 100 µs) of the magnitude out of the envelope of the band (13 µs moving
    average): a strong station in the band is above all the time and is never touched, the beats of two strong stations
    belong to the reference. The pulse and *Width* µs on each side (default 5) are set to zero. **Level** 1–10 (default 5)
    in SETTINGS › AUDIO: 1 only strong pulses, 10 also weak ones (on pure noise none blanked up to level 8);
    *Now* shows pulses a second and the share blanked. The waterfall stays unblanked. Synthetic test (2.4 MS/s, 100
    pulses a second): pulses 10× the noise in the channel 6 dB lower, 30× 15 dB lower, under a station 40 dB stronger
    than the wanted one 6.5 dB lower. 6–10 % of a CPU core while on. The VFO window shows **NB** before NTH.
  - HUM – mains hum filter (under NB; AM/LSB/USB): takes out the hum a station carries from the mains of its
    transmitter or studio. Narrow notches at the mains frequency and its multiples (50, 100, 150, 200 … Hz up to 3 kHz;
    a rectifier hums at 100 Hz and its harmonics), but **only on the harmonics where the hum is**: each one is followed
    separately and notched while it is a steady tone over 1 s standing 6 dB over the other harmonics (typically 2–8
    notches; they come and go smoothly). It takes ~1–1.5 s to catch the hum. Speech and music without hum stay untouched,
    and there is no echo (the former comb of all ~60 notches rang every 20 ms in the speech it took out, −12 dB; now
    −28 dB); the hum goes down by 20–28 dB under speech. The mains of a transmitter is not exactly 50 Hz (49.96 Hz
    measured on 6050 kHz): the filter follows it within ±1 Hz, from the phase of the harmonics. SETTINGS › VFO › AUDIO:
    **Mains** 50 / 60 Hz (the Americas), **Width** 1–8 Hz (wider takes more of a hum that fades with the station),
    *Now* the mains found and how much is taken out. First in the audio chain, before NF, DNR and the ALC.
  - TNF – tracking notch filters (after HUM; AM, SSB and CW; dimmed in the other modes and while there is no notch yet): **Shift+click** on the
    spectrum or waterfall sets a notch on a carrier there, a Shift+click within 150 Hz of one removes it (up to 16). The
    notches sit on the RF frequency in the complex baseband, before the demodulator, so they stay on the carriers when
    the VFO is retuned or the mode changes, and they are drawn as faint red bands in the spectrum and waterfall. SETTINGS › VFO › AUDIO:
    **Width** 10–500 Hz (default 50), **CLEAR** removes all, the list of the notches. Pressing TNF with no notch set yet
    only switches it on; NF still takes out tones it finds by itself.
  - APF – audio peak filter (CW): two band-pass sections at the 700 Hz pitch, **50 / 100 / 200 Hz** wide (SETTINGS › VFO ›
    AUDIO), after DNR; for digging a weak CW signal out of the noise. The filter rings a little at 50 Hz.
  - BIN – binaural (CW, USB, LSB, AM; headphones): the audio goes through a Hilbert filter so the left and right ear get
    it 90° apart in phase; the signal seems to sit inside the head and the noise around it, which the brain separates
    better. Mono loudspeakers hear it unchanged.
  - In SETTINGS › VFO › AUDIO each of these keys has its block (TNF, APF, BIN, NB, HUM, DNR, …); the block of a key that
    is off is greyed, but can still be set.
  - RECS: the **RECORDINGS** tab in the bottom part (beside SPECTRUM, DECODERS, SATELLITES), see [Recordings](#recordings) below. Like MEM, the key
    shows or hides the tab for all VFOs and is remembered in the browser.
- **TRACKING** group:
  - **SAT**: the satellite key switches to the SATELLITES tab and back, see [Satellite tracking](satellites.md).
  - **RCTRL**: shows or hides the **ROTOR CONTROL** tab (for all VFOs, remembered in the browser): a map to aim the rotor at a place (page MAP), and page SETTINGS: on top the switches of the sources that move the rotor (the CONNECTION page until 1.0beta2), under them the rotor controller itself (below; until 1.0beta2 in SETTINGS › GENERAL › ROTOR), see [Rotor control map](satellites.md#rotor-control-map); page FIND_ME turns the antenna all the way round and finds the direction of the tuned signal, see [FIND_ME](satellites.md#find_me-the-direction-of-a-signal).
    - **SETTINGS** (RCTRL page): the antenna rotor of the station, one for all VFOs (it does not change with the active VFO). **ON / OFF** at the top left: OFF only says that the rotor link is off;
      ON opens the link with the serial port chosen under it and shows the rest: a **polar plot** (north up, centre = zenith) and beside it an **elevation column**
      0–180° (over 90° the antenna looks back over the top). The orange cross / orange arrow is the antenna now, the green ring the requested direction (only while the rotor is on its way); beside them the actual AZ / EL (orange) and the requested AZ / EL (green). The shown position is filtered, so the ~1 % noise of the readings does not flicker. A click on the polar plot
      turns the antenna to that azimuth and elevation, a click on the column sets only the elevation (not while TRACK moves the rotor). Keys **STOP** (both motors),
      **RESET** (clears a fault, orange while there is one) and **MONITOR** (shows AZ / EL in the AD, see below; one switch for all VFOs, remembered in the browser).
      Then the **azimuth calibration**. The settings are in `data\rotor.json`; the serial port is held by the receiver of the first VFO in `vfos.json`,
      the page sends the rotor commands there whichever VFO is active. See [Satellite tracking](satellites.md).
- **TX** group (the Yaesu FT-897, see [Yaesu FT-897](ft897.md)): **PTT** (as tall as two keys; hold it or SPACE to
  transmit, grey with the reason where the VFO cannot), **MIC** (arms the page's microphone: the radio goes to DIG for
  USB / LSB, PKT for FM) and **TUNE** (keys the radio for a tuner, at most 30 s: a 1 kHz tone in USB / LSB, the carrier
  in FM; right click: **ATUNE**, the carrier over the whole ham band for a [tuner with memories](ft897.md#atune-the-tuner-learns-a-whole-band)). While anything transmits the page plays no VFO (MUTE lit) and the VFO window shows the TX frequency in red.
- **Volume** (top right, MONITOR): vertical MAIN (active VFO) and CUE faders with a dB scale between them (+3 … −∞ dB; 0 = no gain),
  stereo L/R level meter with the dB numbers (0 dB = −6 dBFS), a peak hold of 1 s and a round CLIP LED above each column (0 dBFS reached).
  Below them the speaker key is MUTE (green LED = sound on, red = muted). Under it are three recording keys for the active VFO, which work independently of each other and go on with the page closed:
  - **REC** records everything until switched off, also the silence of a closed squelch. After 15 minutes it continues in a new file.
  - **REC SQ** records only while there is audio (open squelch), each session in its own file. A session ends when the squelch stays closed for 1 s; that silence is not saved, and a burst shorter than 0.3 s is dropped. In modes without a squelch, or with the squelch off, one session runs until the key is switched off, with no length limit.
  - <a id="retro"></a>**PRE-REC** (under REC IQ, its dark blue LED lit while it keeps the IQ): **tuning back in time.** On the waterfall a dark blue bar at the left edge marks the rows still held, a dashed line with *PRE-REC 60 s* where the buffer ends. While it is on, the raw IQ of the dongle of
    the last seconds stays in RAM (the key shows how many). **Alt+click on the waterfall** at a row and frequency plays
    that moment: up to 20 s from that time, at that frequency (a click inside the passband of the VFO plays its own tuning; elsewhere the clicked signal goes to the middle of the passband, so in USB / LSB click on the voice, not on the dial), demodulated with the mode, filter and all the AUDIO keys of the VFO as they are
    set now – NB, NF, DNR, HUM, TNF, APF, SAM, NTH, ALC, AFI, LPF / HPF, BIN – but no squelch (AM, FM, LSB, USB, CW) and played in the browser while the live audio is turned down to 10 %; a bar at the bottom
    shows the time, the progress and **STOP**. SETTINGS › GENERAL › RECORDINGS: **Keep** 10 / 30 / 60 / 120 / 300 s
    (default 60) and **SAVE IQ**, which writes the whole buffer as an IQ WAV like REC IQ (`…_IQ_PREREC.wav`, in the `iq`
    folder of today), so the last minute can be recorded after the fact. RAM: RTL at 2.4 MS/s 4.8 MB a second (60 s =
    290 MB), LimeSDR / Airspy twice that; nothing while PRE-REC is off. The buffer starts again when the sample rate
    changes; a replay ends where the centre frequency of the dongle moved. Per VFO, remembered.
  - **REC IQ** (dark blue LED) records the whole IQ of the dongle – the full band at its sample rate, before any filter or demodulator – as SDR# does: a WAV file with I in the left and Q in the right channel, 8 bit unsigned from an RTL-SDR (its bytes as they come, lossless), 16 bit from LimeSDR and Airspy, in the subfolder `iq` of the recordings folder (default `data\recordings\iq`). The name gives the UTC start and the centre frequency the way SDR# writes it, `RADIMCOM_A_20261117_101500Z_145500000Hz_IQ.wav`, and an `auxi` chunk (SpectraVue / HDSDR) holds the start, stop and centre too, so SDR#, SDR++ and HDSDR play it at the right frequency. A new file starts when the centre or the sample rate changes (tuning inside the band does not) and before a file reaches 2 GB; the header is updated every 5 s, so a file cut off by a crash still opens. It is big: RTL at 2.4 MS/s writes 4.8 MB/s (about 290 MB a minute), 16 bit twice that. The tooltip shows the size and the blocks lost if the disk does not keep up. A chained VFO records the IQ of the dongle it shares.

  Files go to the recordings folder (default `data\recordings`, can be changed in **SETTINGS › GENERAL › RECORDINGS**: a full path, created if missing, one folder for all VFOs; a running recording finishes its file in the old folder) as MP3, 128 kbps, named by the frequency and mode at the start of the file and its start time: `145.500000MHz_FM_20261105_155300.mp3`. If that frequency is in the memories, the name of the memory comes first, with `_` instead of spaces: `Piestany_TWR_118.575000MHz_AM_20261105_155300.mp3`. Retuning during a recording does not start a new file; a change of the sample rate does. A key shows the time of the current file while writing, and it is lit without a time while waiting for audio. **REC** beside the frequency of each VFO window (above CUE) shows the same: red, blinking while audio goes into the file (REC always, REC SQ while the squelch is open), steady while REC SQ waits for the squelch. They blink slowly, all at the same rate (1 s on, 1 s off). Like the audio of the VFO, recording pauses while ACARS, VDL2 or ISM runs. **DAB** is recorded too: the MP3 of the station playing (160 kbit/s from welle-cli, saved as it comes, no re-encoding), the file named by the station (`Radio_FM_187.072000MHz_DAB_20261115_191200.mp3`), a new file when the station changes; REC SQ records DAB the same as REC (DAB has no squelch).

  <a id="recordings"></a>**RECORDINGS tab** (AUDIO → RECS): **RECS** / **SCAN RECS** on the left choose the folder (remembered in the browser): RECS = every MP3 file of REC / REC SQ in the recordings folder (the folder is shared by all VFOs), SCAN RECS = the recordings of the scanner (MP3, older ones WAV) (REC on the SCAN page) in its subfolder `scan`. Newest first: start time,
  memory name (channel of the scan), frequency, mode, length (MP3 from the size: 128 kbps, DAB 160 kbps, scan 64 kbps; WAV from its header), size and the file name. A file being written has a blinking red dot; its length grows
  while the tab is open (the list is read again every 10 s while a recording runs, ⟳ reads it at once). A click on a row plays the file in the browser
  with the player in the head of the tab: ▶ / ▮▮ (also the PLAY key), seeking in the bar, the player's own volume (not MAIN, so the live audio keeps
  playing; MUTE it if you want). A file being written plays what is saved so far. **NEXT** (on by default) continues with the next older file when one
  ends, so the short sessions of REC SQ play one after another; the filter box narrows the list to rows whose name, memory, kHz, mode or date contains
  the text (NEXT follows the filtered list). ✕ at the end of a row deletes the file after a question; a file being written cannot be deleted.

  ![RECORDINGS tab: the player with PLAY, seek bar and volume, NEXT, the filter, and the list of MP3 files with start, frequency, mode, length, size and file name](images/recordings.png)

- **MENU → SET (gear)**: settings. While the gear key is lit, the bottom part has a **SETTINGS** tab
  (beside SPECTRUM, DECODERS and SATELLITES); the open pages are remembered in the browser.
  The gear is one switch for all VFOs; switching it off hides the tab. Pages GENERAL, STATION, SDR SOURCES (which source each
  VFO receives from, see [SDR SOURCES](configuration.md#sdr-sources-assigning-sources-to-vfos)), VFO, RTL_TCP SERVER,
  DATA/LOG (the logs and data files) and DEBUG (where RADIMCOM spends its time):
  - **GENERAL**: settings of the whole station, the same on every VFO.
    - **SKINS**: finish of the panel – dark brushed aluminium (default), black (darker) brushed aluminium, light brushed aluminium, mahogany or paint. A click on a colour of the RAL chart
      (36 common RAL Classic shades, screen approximations) or an own colour sprays the panel with it; on a light colour the print and the logo turn dark.
      Keys, displays and the screen stay the same. Remembered in the browser.
    - **S-METER**: layout (needle, bar graph, LED bar, VFD display, amber needle (default), 7-segment, peak bar), remembered in the browser for all VFOs.
    - **TUNING**: touchpad wheel speed (1–10, default 4; left = slower), remembered in the browser for all VFOs. A mouse wheel notch is always one step. **Automatic LSB / USB / AM** (on by default, remembered in the browser): in LSB or USB, tuning into another ham band switches to its usual sideband (LSB on 160, 80 and 40 m; USB on 60 m, 30 m and above, and on 2200 / 630 m); tuning into a shortwave broadcast band (120, 90, 75, 60, 49, 41, 31, 25, 22, 19, 16, 15, 13 and 11 m) in LSB, USB, CW or FM switches to AM, and from it into a ham band in AM back to that band's sideband; a mode chosen by hand inside a band stays.
    - **LOCATION**: the station location, shared by all VFOs: Maidenhead **locator** (4, 6 or 8 characters; gives the centre of its square) or **latitude** and **longitude**,
      the **altitude**, and **CHOOSE ON MAP** (an OpenStreetMap map, the tiles need internet: click the place of the antenna, then **SAVE**). Used by the satellites
      (passes, Doppler, rotor tracking), the packet decoder (APRS distances and map), HFDL and AIS (maps). A new installation starts at 0.0 / 0.0; an older
      installation takes over the station of SATELLITES › SETUP. Saved in `data\location.json`.
    - **ANTENNAS**: the antennas of the station, shared by all VFOs (`data\antennas.json`): one row per antenna with **name**, **type** (discone, vertical,
      dipole, yagi, longwire, loop, mag loop, QFH, active whip …), its **bands in MHz** (one or several, e.g. `144-146, 430-440` for a dual-band vertical or the bands of a multiband dipole), polarization, gain, height, outdoor / indoor, on the rotor,
      the **chain** between the antenna and the dongle (LNA, filters, switch) and a note; the **VFO** keys of a row choose which VFOs receive on that antenna
      (one antenna per VFO: lighting a VFO in one row clears it in the others; a VFO that is not running is grey). **+ ADD**, ✕ deletes a row,
      **SAVE** saves the whole list and the choice of the VFOs. One VFO can also choose its antenna in **SETTINGS › VFO › RX CHAIN › ANTENNA** (block 0 of the block diagram).
      **ANT** in the VFO window (row with CTCSS / DCS / ATU): green while the VFO is tuned within one of the bands of its antenna, **amber** outside them (wrong antenna
      or a switch to turn), grey for an antenna without bands, dark without an antenna; its tooltip names the antenna.
    - **RECORDINGS**: the folder of the recordings of all VFOs (see [REC](#recordings)).
    - <a id="spots"></a>**SPOTS** (`spotting.py`, `data\spotting.json`, the same on all VFOs): a **callsign** and an
      **antenna** text, and two switches: **PSK Reporter** (every VFO with FT8 on reports the stations it hears to
      pskreporter.info, collected and sent once per five minutes, each station once per hour and band) and **WSPRnet**
      (every VFO with WSPR on reports its spots to wsprnet.org after each 2-minute cycle). Without a callsign nothing is
      sent; the receiver locator is the station location, and nothing is sent while it is not set. The counts sent by
      this VFO are shown here and beside the **PSK REPORTER** / **WSPRNET** switches of the decoders; spots that could not
      be sent go to the daily log `logs\spots`. The third switch, **lq8.org live map**, announces our own LQ8 transmissions
      (not what is heard), see [LQ8](decoders/lq8.md#the-live-map-of-lq8org).
    - <a id="backup"></a>**BACKUP** (`backup.py` in the launcher, for the whole station):
      - **Backup**: tick what goes into the ZIP – **VFO settings** (`config_A…D.json` and the template `config.json`: frequency,
        mode, filters, AGC+, audio, decoders), **VFO sources** (`vfos.json`: which dongle, rtl_tcp or SpyServer each VFO uses),
        **memories** and their groups, **station** (location, antennas, rotor, recordings folder), **satellites** (chosen ones
        and groups), **ISM devices** (names, pins, devices heard), **map API keys** (`mapkeys.json`, marked *secret* and not
        ticked by default: the file then holds the keys) and the **page settings** of this browser (its localStorage: layout,
        open tabs and pages, filters, map settings). **DOWNLOAD BACKUP** saves `RADIMCOM_backup_<date>_<time>.zip`. Logs,
        recordings and decoder pictures are not settings (SETTINGS › DATA/LOG exports them).
      - **Restore**: **CHOOSE FILE…** or **RESTORE…** at a backup of `RADIMCOM\backup\`; the items the backup holds are listed
        to tick, **RESTORE** stops the VFOs, writes the files, starts the VFOs again and reloads the page (the page settings are
        written into the browser). **VFO sources** from another PC: a VFO whose USB dongle is not on this PC stays without a
        source, with a warning – on a new PC set up the dongles first in SETTINGS › SDR SOURCES, then restore the VFO
        settings; network sources (rtl_tcp, SpyServer) are taken over.
      - **Factory reset** in two steps: **FACTORY RESET…**, then type `RESET` and **ERASE EVERYTHING**. A full backup (every
        item, the keys and the page settings too) goes to `RADIMCOM\backup\RADIMCOM_before_reset_<date>_<time>.zip` first,
        then all the files of the items are deleted (the template `config.json` stays), the browser forgets the page settings
        and RADIMCOM restarts like a new installation: RADIMCOM.exe opens the SDR setup (see
        [Installation](installation.md#sdr-setup-in-the-window)). Logs, recordings, decoder pictures and histories stay.

    ![SETTINGS › GENERAL › SKINS: the finishes of the panel (dark, black and light brushed aluminium, mahogany, RAL paint) and the RAL colour chart](images/settings_skins.png)

    ![SETTINGS › GENERAL › S-METER: the seven S-meter layouts, amber needle chosen](images/settings_smeter.png)

  - **VFO**: settings of one VFO. On the left the keys **VFO-A … VFO-D** (one without an SDR is grey);
    the lit one is the active VFO and is joined to the card on the right, which holds its settings. A press on another key switches the
    active VFO (as the keys A–H) and SETTINGS stays open. The card has the pages:
    - **RX CHAIN** (SDR DONGLE until 1.1beta1)
      - **Block diagram** at the top: the path of the signal antenna → upconverter → bias-tee → tuner → A/D (RTL2832) → USB → DC removal → SP spurs removal → spectrum / VFOs,
        with the crystal (ppm) clocking the tuner and the A/D, and AGC+, which reads the A/D level and sets the tuner gain (green dashed loop).
        Each block has a number, and the card of its setting has the same number (SP = 10 and AGC+ = 11 on the ADVANCED page);
        a click on a block highlights its card, switching to ADVANCED for SP and AGC+. A grey block has no setting for this dongle or VFO (a VFO with a fixed dongle). Shown for RTL-SDR dongles only, not for LimeSDR or Airspy.
      - **Antenna** (block 0): the antenna this VFO receives on, from SETTINGS › GENERAL › ANTENNAS, with its range and whether the tuned frequency is in it.
      - **Source** (after the bias-tee): the local device (kind and serial), the VFO it is chained to, or the network source (rtl_tcp /
        SpyServer, address, device, real band and upsampling, control). With a network source the antenna, upconverter LO and bias-tee are greyed
        with the reason in their tooltip, with a shared SpyServer also the tuner gain.
      - Without `vfos.json` (single receiver) the dongle selection and the upconverter mode (auto / on / off).
      - **Bandwidth**: the width of the band the dongle receives (sample rate) = the width of the spectrum and waterfall.
      - **Correction (ppm)** and **Upconverter LO (MHz)**. Each dongle keeps its own values by its serial number
        (`data\dongle_cal.json`), so they come back when it is put on another VFO or two VFOs swap their dongles.
      - Tuner gain (manual or automatic) and **RTL2832 digital gain** (its digital AGC, RTL-SDR only).
      - **Remove DC peak** (on by default): removes the peak of the dongle in the centre of the band, from the waterfall and from the received signal. **Width** (up to 1000 Hz) also
        takes out its wide skirts, which LimeSDR needs, but weakens signals that close to the centre. **Suppression** (0–60 dB) sets how deep the removal goes.
      - **Bias-tee** 4.5 V (if the SDR has it). Turn it on only when the upconverter or preamplifier really needs it.
      - **RESET SDR DONGLE**: closes the dongle and opens it again with the same settings (frequency, gain, bandwidth); for a stopped spectrum or a USB error.
    - **ADVANCED**
      - **Dongles and VFOs**: every dongle from `data\vfos.json` with its serial number, the VFOs it serves (chained ones too) and its note; State ✓ when the VFO receiver has the dongle open and running
        (an error with its reason in the tooltip), connected RTL dongles without a VFO as *free*. The dongle these settings apply to is highlighted. Assignment changes need a full server restart.
      - **SP – Spurs removal**: for a switching power supply and the like. **LEARN** finds lines at a regular spacing of 12 kHz or more in the band received now, so learn on a quiet band.
        Each line gets a band-stop set by **Width**, **Edge**, **Shift** and **Depth**, which takes it down to the noise around it. Cleans the waterfall and the channel you listen to (not WFM and wide FM).
        A signal on a spur is removed with it.
      - **AGC+** (inspired by the auto gain of OnAir, adswill/OnAir; `gainctl.py`):
        - **Meter strip**: the A/D level bar (the 99.9 % peak of the samples from −40 dBFS to full scale, a tick at the headroom
          target; green at the target, amber too hot or a few clipped samples, red clipping over the AGC+ limit, blue too quiet) and the **CLIP** lamp (held 2 s); under it the
          headroom, the noise floor over the A/D's own noise (with its goal and the *gain wasted* line), the channel SNR, the signal
          kind and band; the first **warning** in plain words (clipping, a strong signal nearby with its frequency and level, gain
          too low, antenna noise far over the A/D's) and with AUTO **why** the gain is where it is and its last decision.
        - **AUTO** (the AGC+ key) = **smart clipping** (1.1beta2, the result of hours of testing and tuning on real signals of
          the short-wave bands; better also on FM broadcast, DAB and airband AM): no headroom target – the tuner gain drives the
          A/D to its top. It is judged by the **mean clipping of the last second** at the gain (*Overload: clipping above*,
          0.1 % by default), not by single blocks: on HF a block now and then clips 0.5 % while the mean stays at 0.04 % and the
          reception is best there. Down: the mean over the limit (by *cut*), or one block over 10× the limit (at least 1 %) at
          once (6 / 9 / 14 / 30 dB at 0.1 / 1 / 5 / 20 % clipped). No clipping: up by at most *up* every *between steps*. Some
          clipping under the limit: it **probes the next tuner step** (whatever its size – the R828D / R820T steps are
          0.5–4 dB); a probe that goes over returns at once to the step before and leaves a ceiling under it for 20 s, doubled
          each time the same step fails again (up to 5 min), so on a steady band it settles and probes rarely. A quieter band
          (headroom 3 dB more and 4× less clipping for 10 s) clears the ceiling and it climbs again at once; a louder one cuts at
          once. No step up while the noise floor is more than *gain wasted* over its goal (narrow 10 dB, FM 5, DAB 8; HF +2).
          *Settle*: blocks ignored after a change. *Headroom: target ±* and *dead band* are used only for **ADS-B**, which keeps
          the headroom of its pulses (3 dB from the 2 s peak-hold, as before 1.1beta2).
          **What it gives:** the most out of the RF signal while keeping the quality – on 40 m LSB about 30 dB of gain with the
          band's noise 22–28 dB over the A/D's (before: 3.7 dB and 6–10 dB, the weak stations drowned in the A/D), at the cost
          of less reserve for very strong signals, which AGC+ guards by the clipping. Together with the audio **NTH** and, where
          needed, **DNR**, weak signals get much more readable. If a crowded band shows false signals (intermodulation), a
          lower *gain wasted* stops the climb sooner.
        - **Defaults:** clipping limit 0.1 % (mean of 1 s), cut 2 dB, up 6 dB, between steps 1.5 s, gain wasted 18 dB, settle 2;
          a VFO saved with the former defaults (BOLD, clipping 0.03 %) gets the new ones. The presets CONSERV., CAREFUL and
          MODERATE were dropped in 1.1beta1. The A/D level and clipping of the AGC+ card are the same as those of the VFO
          window (the 99.9 % peak; the clipping of the worst block of 2 s, red only over the limit).
          The warning and the *why* line keep their place (one and two lines, the whole text in the tooltip), so nothing below jumps.
          A legend under the sliders explains headroom, floor, % and the times. With WFM the blocks around a gain step are played in
          mono, so the stereo does not turn to noise. Settings of AGC+ from before 1.0beta2 are not taken over.
        - **LINEARITY** (`imd.py`, part of AUTO): the tuner can make intermodulation (phantom stations) before the A/D without
          one sample clipping. The spectra of the whole band at two neighbouring gains are compared line by line (only
          steady lines, the band edges left out): a real signal moves with the gain one to one, a third-order product about
          three times as much, one from a front end in compression hardly at all. A probe up that shows intermodulation goes
          back down and holds a ceiling under it (2 min, doubled each time on the band, at most 15 min, lifted at once when
          the strongest stations fade); at the top a step down is tried now and then.
          After a probe that went back down it looks once more: lines that stayed are a signal that came on meanwhile, not
          intermodulation, and it climbs on.
      - **Where AGC+ and ALC work** (beside AGC+): a diagram of the signal path – tuner, A/D, DC · SP, NB, channel filter, demodulator, then the audio NOTCH, DNR, ALC, NTH, AFI,
        HPF · LPF and SQL. AGC+ (green) reads the raw A/D samples before any filter and sets only the tuner gain; a gain step plays that WFM block in mono,
        and with the squelch set AGC+ makes it auto squelch (ASQ). The ALC is the audio gain after the demodulator (AM, SSB, CW; *Smooth ALC gain*).
        Below: what AUTO does with each block (the signal kind and band in the title) – by the **A/D headroom** (overload → cut, under the
        target − dead band → down, the dead band → stays, room → up) and by the **floor over the A/D's noise** (3 dB over *gain wasted* →
        a step down, over it → no step up, under the goal → up 3 dB); then an overload and the way back (cut, *settle*, the ceiling, back
        to the gain before).
        Live: AUTO / OFF, the tuner gain in TUNER, the A/D peak in A/D (red on clipping), the target, goal and
        *gain wasted* line, *now* over both scales and a white mark on each (with AGC+ or a manual gain).
        The labels show the values of the sliders; a click on a block or a setting highlights its slider or card (NB, DNR, NTH, AFI, HPF · LPF and SQL on the AUDIO page).
      - **DEFAULT** keys (also on BASIC, AUDIO, GENERAL › TUNING, in the waterfall settings and the scan options): set the values of their card back to the defaults;
        on AGC+ it sets the defaults, on SP the learned lines stay.
      - **S-meter: S9 =**: calibration of the S-meter of this VFO (the level in dBFS shown as S9; was on UI › S-METER).
    - **AUDIO**: AFI inversion frequency, the ASQ (auto squelch) margin above the noise (2–30 dB), the CTCSS tone (TSQ-C) and DCS code with polarity (TSQ-D), RX + TX or TX only for the tone, HPF and LPF frequency. The squelch level itself is set by the SQL bar of the VFO window.
    - **TX** (LimeSDR only): Enable TX, see [Transmitting (LimeSDR)](configuration.md#transmitting-limesdr).

    ![SETTINGS › VFO › RX CHAIN: keys VFO-A … D, the block diagram of the signal path from the antenna to the screen with numbered blocks, and the cards with correction, bandwidth, tuner gain, bias-tee, DC peak removal and RESET SDR DONGLE](images/settings_vfo.png)
  - **STATION**: a simplified scheme of the whole receiver, live (like the AGC+ diagram). On top the station: **QTH**
    (locator), **ROTOR** (port, azimuth / elevation, target, tracking, errors), **DOPPLER** (the satellite followed and on which
    VFO) and **AUDIO** (the MAIN VFO, the VFOs on CUE and the muted ones), in one compact line. Below one row per VFO (each kind of block in its own colour with
    a small icon in the corner) with its frequency and name, from the antenna to
    the speaker: **ANTENNA** (amber OUT OF RANGE outside its range, ROTOR when on the rotor), the **dongle** as one block (RTL-SDR, AIRSPY or
    LimeSDR with its serial; UPCONV, BIAS-T, ppm, a shared dongle) with two blocks inside: **TUNER** (gain, AGC+ / manual / auto)
    → **A/D** (sample rate, peak of the raw samples, red when clipping); under the dongle **AGC+** (it runs in RADIMCOM, not in the
    dongle) in a dashed blue loop: **peak** from the A/D into AGC+, **gain** from AGC+ up into the TUNER (on / off, the headroom
    and its target in dB, "by VFO-X" on a shared dongle, → ASQ when it switched the auto squelch on); the dashed green line **tunes** shows where the VFO frequency
    goes: into the TUNER as the **centre** of the dongle (it moves only when the frequency leaves the band; on a shared dongle the
    owner VFO sets it) and as the **offset** from that centre into the **MIXER**. **IQ** (DC → NB on the wideband samples, in this order; "pass" with both off – the samples go through it all the same),
    **MIXER** (the digital mixer shifting the offset, e.g. −486.6 kHz, to zero, decimation ÷ 64 to the channel rate), **SP** (spur removal on that
    baseband, before the filter – the decoders on the baseband get it too; "pass" while off),
    **FILTER** (width), **DEMOD** (mode, SAM with its lock, DAB channel, stereo, RDS), **AUDIO** (its stages joined by arrows in the order the
    sound goes through them: HUM → NF → DNR → ALC → NTH → AFI → LPF → HPF → SQL, the squelch amber while closed; under it the **SQL** line (the set squelch)
    – both fed by **S-METER** under FILTER / DEMOD (the power in the channel after the filter, S units and dBFS; an arrow from
    the filter into it and a **level** line from it up into AUDIO) – and the **ASQ** line (auto squelch)
    with the channel power / the opening level in dBFS, a blue dashed line **AGC+ → ASQ ON / OFF** into the ASQ chip
    from the AGC+ block – ON when AGC+ with the squelch set switches the auto squelch on; under it a second one,
    **AGC+ → ALC LINK / OFF**, up into AUDIO under the ALC chip (in AM / SSB / CW; LINK while AGC+ runs and AGC+ LINK is
    on; the chip reads **ALC+** while ALC+ is on); with **DSD** a block **DSD** (the voice decoder, protocol, errors)
    stands between DEMOD and AUDIO, AUDIO is then only LPF → HPF and its output carries the decoded voice; with **DAB** a line DAB AUDIO → OUT (or → CUE while the VFO is heard on CUE) goes from the right side of IQ DECODERS
    to the right and up into the start of the two output wires) and **DECODERS** (the ones on the baseband of the channel or the audio, red with an error, the RX
    Doppler). Out of AUDIO go two wires into two vertical **buses** over all the rows, with the speaker heads on top
    (the level of the MAIN and CUE faders, MUTED with the MUTE of the MONITOR): **OUT** into the green **MAIN** bus –
    green and connected (a dot on the bus) while that VFO is MAIN, grey and open otherwise – and **CUE** into the orange
    **CUE** bus – orange and connected while CUE of that VFO is on and another VFO is MAIN (it crosses the MAIN bus without a dot).
    Either wire is **MUTED** (red, dashed, open) by the MUTE key of the VFO or while a raw-sample decoder mutes its audio.
    DECODERS are fed where they really take the signal, independently of OUT and CUE (so also when muted): the
    baseband decoders (FT8, CW, RTTY, PACKET, POCSAG, WEFAX, ACARS, SONDE without MULTI) demodulate the channel themselves
    from the baseband after MIXER and SP, before FILTER – a violet line from the arrow between SP and FILTER over the row
    into DECODERS, labelled with their names (*baseband → SONDE*); SSTV takes the demodulated audio – a third wire out of
    AUDIO (violet with SSTV on, grey otherwise). DEMOD shows under the mode a small
    picture of the demodulation (sidebands around the carrier, one tone for CW, the FM waveform, OFDM for DAB, symbols for DSD). REC / REC SQ and the scanner are chips beside the VFO name. **SPECTRUM · WATERFALL** hangs under IQ: the FFT of the whole band of the dongle (its width in MHz), fed by a line from between DC and NB (after the DC removal, before the noise blanker, so the band is shown as it is); *ON SCREEN* for the VFO shown, *background* for the others. Decoders on the **raw IQ** (VDL2, DAB, ISM, HFDL, AIS, ADS-B, SONDE MULTI) take the samples straight from the A/D,
    before DC, NB and the channel filter: they branch off under the A/D into their own block **IQ DECODERS**, and the blocks they
    bypass (DEMOD, AUDIO) are faded and hatched; IQ, MIXER, SP and FILTER stay drawn as active (the tip says: only for the S-meter now) – they still feed
    the **S-METER**, which stays lit and correct (e.g. for turning the antenna for the strongest DAB signal); they stay fully lit while
    a baseband decoder runs beside.
    With the **RX Doppler** of a satellite on, its orange chip in DECODERS leads an orange line **DOPPLER → VFO** along the bottom
    of the row back into the VFO block: the correction retunes the VFO frequency. Lit = on, faint = off. It is
    read-only (a click on a row does nothing). The open page is remembered in the browser.
  - <a id="debug"></a>**DEBUG**, two sub-tabs over the whole width. **GLOBAL** (`static/debug.js`, `dbgstats.py`): where
    RADIMCOM spends its time, as text to copy into a report. **START** / **STOP** / **RESET** / **COPY**; it keeps
    measuring while other tabs are open.
    - **Page:** frames (how many came late, the worst), the busy share of the main thread, long tasks, everything that ran
      with its own and total time (every global function, the events of the servers by kind, clicks, timers, animation
      frames, each with its place in the code), slow frames as the browser reports them (with forced layout), requests
      by VFO and path, JS heap and the size of the DOM.
    - **Servers:** CPU and memory of every process (launcher, each VFO, the window) and of every thread of each VFO, with
      the lines of Python where it works (sampled 50 times a second, `/api/debug/threads`).

    **ATC-AI** (`static/atc.js`, `atc.py`): the ATC speech to text of the VFO shown (experimental): START / STOP, LOG,
    the Whisper settings for the whole station (BEAM, THREADS, FALLBACK, NO TIMESTAMPS, ADS-B PROMPT, GAP, PROMPT,
    HOTWORDS), the transcripts with the callsign, navpoint or *map yes / no*, and the prompt each transcript got. See
    [ATC speech to text](decoders/atc.md#settings--debug--atc-ai).

- **MENU → LOG**: the station log. While the LOG key is lit, the bottom part has a **HAMLOG** tab: a new QSO with the
  call's earlier QSOs, the log with filters and a map of the grids, DX SPOT, IMP / EXP, QRZ.COM and QSL. See
  [HAMLOG](hamlog.md).
- **MENU → MEM**: frequency memories. While the MEM key is lit, the bottom part has a **MEMORIES** tab (beside DECODERS,
  SATELLITES and SETTINGS) that covers the spectrum and waterfall like the other tabs; the MEM key is one switch for all VFOs,
  switching it off hides the tab, and the open page is remembered in the browser. The pages:
  - **CHANNELS**, **GROUPS**, **IMPORT**, **EXPORT**: the [memory editor](#memory-editor). CHANNELS is also the list to
    recall memories from: a click on a row selects it (Ctrl+click adds or removes rows), a double click tunes the memory
    (frequency, mode, width; a DAB memory turns DAB on with its channel, and the decoder and recording of a memory are
    switched on), and ✎ at the start of the row opens it in the form. The memory the VFO is
    tuned to is highlighted, and the table scrolls to it (the order stays) when the page opens and when the VFO moves to
    another memory.
  Memories in the visible part of the spectrum show their name on a tag at the top of the spectrum (green, or the colour
  chosen in the editor; a red ● before the name = recalling it starts a recording); click a tag to recall the memory.

- <a id="scan"></a>**MENU → SCAN**: scanner. While the SCAN key is lit, the bottom part has a **SCAN** tab (one switch for all VFOs;
  the tab shows the scan of the active VFO, the LED of the key blinks (in the colour of its lit legend) while it scans and the tab has a green ●). The scan runs on the active VFO only,
  the other VFOs keep working. From the top:
  - **What is scanned – four tiles** (each shows its number of channels); the one chosen is lit and points with an arrow at the card with its settings:
    - **MEMORY**: the stored channels – **CHANNELS** chips: ALL, ★ FAVOURITES and one chip per memory group, each with the number of memories scanned.
      Mode and bandwidth come from each memory. Memories with SCAN unchecked, DAB and DSD memories and channels out of the range of the VFO are left out
      (the reason is in the State column).
    - **VISIBLE BAND**: the part of the spectrum shown now, taken at START (zoom or move the spectrum first). **MODE** keys (AM / FM; SSB and CW have no carrier for the squelch, WFM has FM BCAST)
      choose the demodulation and switch the VFO to it; the bandwidth is the one the VFO uses for that mode, the grid half of it. The tuner is **not moved**:
      the spectrum and waterfall stay as they are and the whole band shown is scanned at once (but ~6 % at each edge of the dongle band, listed as left out).
    - **RANGE**: **PRESET** chips (airband 118–137 MHz AM 8.33 kHz, PMR446, 2 m, 70 cm, LPD433, marine VHF, CB) fill FROM / TO MHz, STEP kHz, MODE and BW kHz;
      the **MODE** keys choose the demodulation (BW is set to the bandwidth the VFO uses for it) and switch the VFO to it too. A range wider than the band of
      the dongle is scanned window by window (the tuner moves).
      **STORE FOUND**: every frequency heard for at least 1 s becomes a memory in the group **Scan YYYY-MM-DD** (not when a memory is already there).
    - **FM BCAST**: the FM broadcast band **88–108 MHz in WFM** (fixed), searched for stations with its own algorithm: grid 50 kHz, only the core ±18 kHz of
      each channel is measured and a station is taken only where it is the strongest point ±100 kHz around, so the VFO lands on the **centre** of the station,
      not on its side (the tuner centre sits halfway between two grid points, away from the DC spike). Each station is heard **LISTEN** s (8), then the scan
      goes on to the next station up the band and after 108 MHz from 88 MHz again. **◀ ▶** step between the stations found. The bandwidth is that of the VFO
      for WFM (at least 150 kHz). **STORE FOUND**: each station becomes a WFM memory in the group **FM YYYY-MM-DD**, named by its RDS PS when it has one.
    A click on another tile while scanning **stops the scan** (START scans the new source); a click on another chip or mode key continues the scan with it at once. At START of a VISIBLE BAND / RANGE scan the VFO shows the mode scanned.
  - **Keys**: **START / STOP** is one key. Only while scanning: **HOLD / CONTINUE** (hold on the channel; the normal squelch of the VFO works), **✕ LOCK OUT** (leave the channel heard now out until STOP, as ✕ in its row), **SKIP** (leave the
    channel and skip it for 5 min), **◀ ▶** (hold on the previous / next channel). Tuning by hand or recalling a memory holds the scan too.
    **● REC**: each activity is recorded to an MP3 file (64 kbit/s mono; subfolder `scan` of the recordings folder) with the 0.5 s before the signal came back.
  - **⚙** (the key shows a summary; a click opens the settings, mostly set once):
    - **AUTO SQUELCH** (recommended, on by default): a channel without its own SQ opens at its noise floor + **MARGIN** dB; off = the squelch level of the mode
      (when that squelch is off too, the auto squelch is used, so no channel is left out or held open by noise). The noise floor of a channel is learned from its own measurements while it is quiet (spurs, the DC spike and local noise included).
    - **CONTINUE**: **AFTER SIGNAL** = the set seconds after the signal drops (a reply is heard), **AT ONCE**, **AFTER TIME** = after the set seconds even while it lasts.
    - **PRIORITY EVERY**: priority channels in another tuner window are checked this often while another channel is heard (0 = off; in the same window they win at once).
    - **CARRIER LOCKOUT** (OFF, 30 s, 1, 2, 3, 5, 10, 30 min): a channel open longer than this without a break is locked out until STOP.
    - **PICK** (VISIBLE BAND / RANGE): NEXT = the first active channel after the last one heard, STRONGEST = the strongest one.
    - **KEEP HISTORY**: the activities and the recordings of the scan are deleted after this many days (31).
  - The status display beside the keys: SCANNING (a moving line) / LISTENING / PRIORITY LOOK / HOLD, the channel, a bar with its level (green) and squelch
    (yellow line), ● REC, and the numbers of the scan (channels, channels per second, tuner window, locked out, left out, stored).
  - The tab scrolls: the tiles and the card go up and away, the bar of keys stays on top and the page below fills the rest
    of the height (the wheel over the table first scrolls the tiles away, then the rows).
  - Page **CHANNELS**: memories – **SCAN**, **SQ** (own level, dBFS), **ASQ** (own margin, dB) and **PRIO** are edited in place (saved in the memory, a running scan
    takes them at once); **☑ ALL** / **☐ NONE** next to the page keys tick / untick SCAN of every memory listed (the source chosen); a band / range – only the channels heard, active or locked out, without the memory columns (SCAN, Name, BW, SQ, ASQ, PRIO). Level, Noise and SQL are the live values in dBFS, Hits = how many times it stopped
    there, Last = time of the last activity. **✕** in a row locks the channel out until STOP (red ✕ and the state LOCKED OUT; a click again scans it again; the tooltip says which). The states are coloured labels (🔊 HEARD, HOLD, ● signal, SKIP n min, LOCKED OUT). The columns are as wide as their content.
  - Page **ACTIVITY**: what was heard – time, VFO, frequency, name, mode, length, max. level, SNR, note (carrier lockout); **▶** plays the recording, a double click
    tunes the frequency, **CSV** saves the rows shown. Page **HEATMAP**: seconds of activity per hour for the 60 busiest frequencies, the busiest first (local time); a click tunes. THIS SCAN shows a timeline (one column per hour since the start of the scan, the days above, scrolls sideways and follows the newest hour, at most 14 days); the history shows the hours of the day 0–23 summed over the days.
  - In **ACTIVITY** a row at the frequency of a memory (within 500 Hz) shows the name of the memory when it has none and the note of the memory in Note.
  - **SHOW** (both pages): **THIS SCAN** (default) = only what the scan of this VFO heard since it was started on this source. A START of **another source, group or
    range** (also another visible band) begins a new scan, so both pages start empty; a STOP and START of the same source continues it. **CLR** empties them by hand.
    Nothing is deleted from the disk: **TODAY / 7 DAYS / 31 DAYS / ALL KEPT** show the history of all VFOs (`data\logs\scan_YYYY-MM-DD.csv`), kept KEEP HISTORY days.
  - How it scans: every block (~85 ms) the power of **all channels in the band of the dongle** is measured from the spectrum, so they are checked at once;
    the tuner moves only to the next window (~¾ of the sample rate). Of overlapping neighbours only the strongest opens. Only frequency, mode and width of a
    memory are used (its decoder and recording are ignored). In the spectrum the range scanned is a blue strip and locked out channels are grey ✕ marks.
  - While a VFO scans, its baseband decoders (FT8, WEFAX, CW, RTTY, PACKET, SSTV, ACARS) pause; DAB, VDL2, ISM, HFDL and AIS must be off.

  ![SCAN tab: the tiles MEMORY, VISIBLE BAND, RANGE (2280 airband channels) and FM BCAST, the memory group chips, START, REC and the auto squelch summary, and the CHANNELS page with SCAN, SQ, ASQ and PRIO of each airband memory](images/scan.png)


**AD (additional display)**: the part of the glass under the S-meter shows one thing at a time, by priority:

1. **Error messages** (red), e.g. a refused setting, TX, a recording error, DAB on a dongle that cannot do it. A message stays until it is
   accepted by **OK**; it is a red window in the middle of the screen. More waiting messages show *+n*, the next one comes after OK.
2. **Rotor AZ / EL** while **MONITOR** is on (RCTRL › SETTINGS), with the requested direction while the rotor is on its way (or LINK OFF, NOT CONNECTED, FAULT).
3. **DAB now on air** while a DAB station plays: the DAB / DAB+ tag, the station name, the SNR of the ensemble (green from 12 dB, yellow from 8 dB, red below)
   and the DLS text (artist / song) under them; a text wider than the window runs to its end and back (the whole text is in the tooltip).
4. **RDS** (station name, RadioText, PI, PTY, TP/TA); empty without RDS.

The clock (under the logo) switches between local time and UTC with a click. Bars in SETTINGS › DEBUG › GLOBAL show the CPU load and
memory use of the PC running RADIMCOM (amber over 70 %, red over 90 %). A click on the RADIMCOM logo opens the project on GitHub. When a newer version is released, the logo turns red; hovering shows the new version and a click opens its release page in a new tab.
The page is laid out for at least 1920 × 820 px and scaled to the browser window, so the layout does not reflow in small windows.

## Memory editor

The memory editor was written by **Brano ([brjanicek](https://github.com/brjanicek))**. It is the pages **CHANNELS**, **GROUPS**, **IMPORT** and
**EXPORT** of the MEMORIES tab. Changes are saved at once (except the IMPORT and EXPORT lists).

![MEMORIES › CHANNELS: search, group filter, favourites and duplicates, SAVE CURRENT and NEW, the bulk keys for ticked channels, and the table of the AIR group with its group note](images/memory_editor.png)

- **CHANNELS**: every memory in a table: star, name, frequency, mode, bandwidth, tone, decoder, record, groups, tag and note. Show one group
  or `(no group)`, search name, note, group or kHz, and click a **column header** to sort by it (again = the other way round;
  by **Groups** the table has a section per group, a channel in two groups is listed under both, with the note of the
  group). The columns have fixed widths; a text that does not fit is cut and shown whole as the tooltip. **⧉ duplicates** shows only the channels on the same
  frequency (within 50 Hz) and mode as another one; ⧉ marks them in the list too.
  More than 200 rows are shown in **pages** (◀ / ▶ with `1–200 / 3456` at the right of the top bar); a group cut by the
  page gets its title again (`continued`), the page of the tuned channel is shown when it changes or the tab opens, and
  the tick box in the header selects the channels of all pages.
  A click on a row selects it (Ctrl+click adds or removes more rows), a double click recalls the channel, and ✎ at the start of the row opens it in the form on the right (✎ is hidden while more rows are selected; while the form is open the tick boxes are hidden and a click on a row opens that channel in the form; with unsaved changes in the form it asks first). **★ only** shows only the starred channels;
  **＋ SAVE CURRENT** fills a new channel with the tuned frequency, mode and width (and DAB channel), **＋ NEW** an empty one. The form shows the basics: the **name**, the **mode** (AM, FM, WFM, LSB,
  USB, CW, DAB, DSD), the **frequency** – or for the mode **DAB** a dropdown of the **DAB channels** in its place (the
  frequency is the centre of the channel) – and the **groups**. **ADVANCED** shows the other settings under them (the
  basics stay where they are; shown or hidden is remembered in the browser): bandwidth (fixed for DAB and DSD), **decoder** (switched on when the channel is recalled, and its page shown in DECODERS: FT8, WEFAX, CW, RTTY,
  SSTV, PACKET, ACARS, VDL2 or ISM), **record** (a recording to MP3 started when the channel is recalled: **ON** = REC,
  everything; **SQ** = REC SQ, only while the squelch is open; **ASQ** = REC SQ with the auto squelch switched on, AM, FM
  and WFM; **OFF** = none, the default; a recording or ASQ that recalling a channel started stops when the VFO leaves
  the channel (another frequency, mode or channel); one switched on by hand, or a key pressed by hand meanwhile, stays), DAB channel (mode **DAB**: the frequency is
  the centre of the channel; **DAB** and **DSD** have a fixed width), the **groups** (a list, one per line, scrolls when long: tick any number, or type a new one and press Enter),
  the **tone** (only FM: a CTCSS tone or DCS code, set with the TSQ-C / TSQ-D keys when the channel is recalled; none = both keys off;
  **TX** = only sent, **RX+TX** = the receiver also opens only with it; a memory saved without this field takes the tone from its note or name,
  e.g. `CTCSS 88.5` or `(T88.5)`, as TX),
  a **note**, the **tag in the spectrum** (shown or hidden, default shown) with its **colour** (↺ = the default green) and
  the star, and the **location** of the station on the channel: **LAT** / **LON** in decimal degrees (north and east
  positive, both or neither, empty = none; **CHOOSE ON MAP** opens an OpenStreetMap map in place of the table: a click
  fills LAT / LON, the note shows the azimuth and distance from the station (red dot), SAVE keeps it; the table shows LAT, LON and the **AZ**imuth and **Dist**ance from the
  station location of SETTINGS › STATION, empty while that is not set). It warns when another channel is on the same frequency and mode. **＋ NEW** fills it from the tuner.
  Select or tick channels for the bar above the table (with none selected, it acts on the channel open in the form): pick a group in the list (or **＋ new group…** and type its name) and add them to it (**＋ TO GROUP**, they stay in their other groups),
  remove them from it (the group list and both keys are off with no channel selected and while the form is open: the groups of that channel are set in the form), star or unstar them, show or hide their tags, set or reset their
  colour (**SET** / **DEFAULT**), put them on the export list (**⇩ TO EXPORT**) or delete them.
- **GROUPS**: every group with the number of its channels and its **note** (saved when you leave the field). **＋ ADD GROUP**
  adds an empty group. Per group, as icons: **☰** shows its channels in CHANNELS, **✎** renames it, **⎘** copies it (a new group with copies of its
  channels, which can then be changed without touching the original) and **🗑** deletes it (asks whether the channels that are in no
  other group are deleted too, or kept without a group). Tick groups to **MERGE** them into one (asks for its name; the
  notes are joined), to delete them or to put their channels on the export list.

- **IMPORT**: **LOAD FILE…** reads one or more files and recognises their format by the content: a RADIMCOM export
  (JSON, also the older lists of 0.111 and 0.112, or CSV), SDR# `frequencies.xml`, the SDR++ frequency manager
  (`frequency_manager_config.json`, each list becomes a group), gqrx `bookmarks.csv` (tags become groups, the colour of
  the first tag the tag colour) or a CHIRP CSV (name, frequency, mode and comment as the note). Files without groups put
  their channels into a group named after the file (SDR++ / gqrx / CHIRP); the message says which format was found. The channels go to a list first,
  nothing is saved yet: edit any field there, see which are new, which are already in the memories (⧉ with the name) and which
  have an error (red, not selected). All valid channels are selected; **NEW ONLY** selects those not in the memories,
  **SET GROUP** puts the selected ones into one group. **IMPORT SELECTED** saves them; the others stay in the list, so you can
  edit and import them later. A list over 100 rows has pages (◀ ▶), as in EXPORT; the keys work with all of them. Groups of a JSON file are shown with their notes, which are imported with the channels.
- **EXPORT**: put channels on the list: a whole group (**＋ GROUP**), the starred ones, all, or ticked channels and groups from the
  other pages. Changes in the list only go into the file. Untick a channel to leave it out, and choose per channel (or for
  all in the header) whether its tag **colour**, its **tag** shown / hidden, its **note** and its location (**LAT/LON**) are exported. The groups of the
  list are shown above it with their notes, each with a tick whether its note is exported. **JSON** keeps everything,
  **CSV** (`;`, UTF-8, opens in Excel) has the columns `name;frequency_hz;mode;bandwidth_hz;groups;decoder;record;dab_channel;favourite;note;color;show_tag;lat;lon;tone`
  (groups separated by `|`) and is read back by IMPORT; group notes go only into JSON.

The memories are in `data\memories.json`, the groups with their notes and empty groups in `data\memory_groups.json`.
Each memory keeps its first group in the old `group` field, so older versions still read the file; before the first change
the file of the older version is copied to `memories.json.bak`.
