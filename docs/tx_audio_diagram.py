"""Draws docs/images/tx_audio.png: the way of the transmitted audio from its source (microphone, DVK, TONE, TUNE, FT8 /
LQ8, CW TX) to the DATA input of the FT-897, with every setting on the way (mictx.py, ssbproc.py, txdsp.py, fdvtx.py,
ft8qso.py, cwtx.py, dvk.py, txdrive.py, txauto.py).

  python docs/tx_audio_diagram.py

Same drawing helpers and rendering as docs/block_diagram.py (an SVG in a page, turned into a PNG by Chrome or Edge).
The defaults and ranges are written by hand from mictx.DEFAULTS / LIMITS.
"""
import os
import subprocess
import sys
import tempfile
from html import escape as E

W, H = 2330, 2080
INK = "#1f2933"; MUTE = "#5b6875"; LINE = "#c3ccd5"
C = {"audio": "#c2570c", "tone": "#0b6fb8", "ctl": "#39434e", "fb": "#12805c"}
FILL = {"src": "#eaf3fb", "mic": "#fdf6ef", "ssb": "#fdf0e6", "fm": "#e8f6f3", "fdv": "#f3eefa", "lvl": "#fbf7e6",
        "gen": "#eaf3fb", "hw": "#e7e9ec", "fb": "#e8f6ee", "tab": "#f7f9fa"}
o = []


def rect(x, y, w, h, fill="#fff", stroke=LINE, sw=1.5, r=8, dash=None):
    d = f' stroke-dasharray="{dash}"' if dash else ''
    o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>')


def text(x, y, s, size=15, fill=INK, weight=400, anchor="start", halo=False):
    h = ' paint-order="stroke" stroke="#fff" stroke-width="5" stroke-linejoin="round"' if halo else ''
    o.append(f'<text x="{x}" y="{y}" font-family="\'Segoe UI\',Arial,sans-serif" font-size="{size}" font-weight="{weight}" '
             f'fill="{fill}" text-anchor="{anchor}"{h}>{E(s)}</text>')


def group(x, y, w, h, title, fill, sub=None):
    rect(x, y, w, h, fill=fill, stroke="#9aa6b2", r=12)
    text(x + 14, y + 26, title, 18, weight=700)
    if sub:
        text(x + 14, y + 46, sub, 13, MUTE)


def box(x, y, w, h, name, lines=(), fill="#fff", size=15):
    rect(x, y, w, h, fill=fill)
    lh = 17
    y0 = y + h / 2 - ((1 + len(lines)) * lh) / 2 + 14
    text(x + w / 2, y0, name, size, weight=700, anchor="middle")
    for i, s in enumerate(lines):
        text(x + w / 2, y0 + (i + 1) * lh, s, 13, MUTE, anchor="middle")


def path(pts, kind, end=True, dash=None, sw=2.4):
    d = "M" + " L".join(f"{a},{b}" for a, b in pts)
    o.append(f'<path d="{d}" fill="none" stroke="#fff" stroke-width="{sw + 4}"/>')
    a = f' marker-end="url(#a-{kind})"' if end else ''
    ds = f' stroke-dasharray="{dash}"' if dash else ''
    o.append(f'<path d="{d}" fill="none" stroke="{C[kind]}" stroke-width="{sw}"{ds}{a}/>')


def label(x, y, s, kind=None, anchor="middle", size=13):
    text(x, y, s, size, C[kind] if kind else MUTE, 600 if kind else 400, anchor, halo=True)


BW = 290                                                    # width of a column's box
A, B, F, T, U, D, K = 50, 365, 680, 995, 1345, 1665, 1985   # left edges: SSB, FM, FREEDV, TONE | TUNE, FT8, CW
c = {k: x + BW // 2 for k, x in zip("ABFTUDK", (A, B, F, T, U, D, K))}


def down(col, y1, y2, kind="audio"):
    path([(c[col], y1), (c[col], y2)], kind)


# ---------- title, legend ----------
text(40, 46, "Transmit audio: from the microphone, DVK, TONE and TUNE to the DATA input of the FT-897", 30, weight=700)
text(40, 74, "Every setting on the way, for all modes. In brackets the default. Ver. 1.6beta8", 16, MUTE)
for x, k, s in ((1345, "audio", "voice / signal"), (1535, "tone", "test tone"), (1695, "ctl", "level setting"),
                (1880, "fb", "back from the radio over CAT")):
    path([(x, 69), (x + 46, 69)], k, dash="7 5" if k in ("ctl", "fb") else None)
    text(x + 54, 74, s, 14, MUTE)

# ---------- voice sources ----------
group(40, 100, 465, 140, "Microphone, live", FILL["src"], "PTT key or SPACE; MIC must be on")
box(54, 156, 437, 72, "Browser (static/mictx.js)", ["Input: which microphone. Echo cancelling, NR and auto gain are off.",
                                                   "×1/4 (12 dB of headroom), 16-bit blocks of 50 ms"])
group(520, 100, 460, 140, "DVK, a recorded message", FILL["src"], "DVK key; the same way as the live microphone (dvk.py)")
box(534, 156, 432, 72, "data\\dvk\\<id>.wav", ["the EQ of its microphone; its own Mic gain and AUTO LEVEL,",
                                               "set in advance from the recording (not in FREEDV)"])

# ---------- MIC TX ----------
group(40, 285, 1255, 1085, "MIC TX", FILL["mic"], "")
text(140, 311, "FT-897 › MIC, FM, TX LEVEL (mictx.py)", 14, MUTE)
for x, n, k in ((A, "SSB: USB, LSB", "ssb"), (B, "FM", "fm"), (F, "FREEDV: RADE V1, V2", "fdv")):
    rect(x - 5, 326, BW + 10, 1036, fill=FILL[k], stroke="#d5dbe1", r=10)
    text(x + BW / 2, 349, n, 17, weight=700, anchor="middle")
path([(272, 240), (272, 262), (512, 262)], "audio", end=False)
path([(750, 240), (750, 262), (512, 262)], "audio", end=False)
path([(512, 262), (512, 285)], "audio", end=False)
SP = 962                                                    # right edge of a box over the three columns
path([(512, 262), (512, 318), (c["A"], 318), (c["A"], 364)], "audio")
path([(512, 318), (c["B"], 318), (c["B"], 364)], "audio")
path([(512, 318), (c["F"], 318), (c["F"], 436)], "audio")
for x, n in ((A, "SSB: USB, LSB"), (B, "FM"), (F, "FREEDV: RADE V1, V2")):     # over the lines
    rect(x + 40, 330, BW - 80, 24, fill="#fff", r=6)
    text(x + BW / 2, 348, n, 16, weight=700, anchor="middle")

box(A, 366, B + BW - A, 48, "Low cut at the lower edge of Band", ["8th order high-pass (300 Hz)"])
label(c["F"] + 10, 395, "no low cut", anchor="start")
box(A, 438, F + BW - A, 48, "EQ of this microphone", ["measured by MIC CHECK, kept per microphone (flat)"])
box(A, 510, F + BW - A, 48, "NR", ["DNR or NR4, level 1–10 = 6–30 dB (off)"])
for k in "AB":
    down(k, 414, 438)
for k in "ABF":
    down(k, 486, 510)
    down(k, 558, 582)
box(A, 582, BW, 52, "Treble", ["presence at 2.2 kHz, 0…15 dB (10)"])
box(B, 582, BW, 52, "Treble, FM", ["presence at 2.2 kHz, 0…15 dB (0)"])
box(F, 582, BW, 52, "Mic", ["gain −20…+40 dB (0)"])
for k in "ABF":
    down(k, 634, 658)
box(A, 658, B + BW - A, 66, "AUTO LEVEL (on)", ["leads the voice to −20 LUFS, in FM −26; gain −20…+24 dB,",
                                                "held in the pauses, learnt per microphone (fdvlevel.py)"])
box(F, 658, BW, 66, "Its own automatic level", ["to −23 LUFS, −12…+18 dB, always on", "(fdvlevel.py)"])
for k in "ABF":
    down(k, 724, 748)

# SSB: SsbProc
box(A, 748, BW, 46, "Mic", ["gain −20…+40 dB (0)"])
box(A, 812, BW, 46, "Band", ["300–2700 Hz, analytic signal"])
box(A, 876, BW, 46, "DEXP, Depth", ["threshold (−50 dBFS), depth (20 dB)"])
box(A, 940, BW, 46, "Comp", ["0…20 dB (10), ratio 6 : 1"])
box(A, 1004, BW, 46, "Clip", ["envelope clipper 0…12 dB (3), 3 passes"])
box(A, 1068, BW, 46, "Envelope limiter", ["PEP = peak of TONE, 0.8"])
# FM: MicChain
box(B, 748, BW, 46, "FM pre-emphasis", ["+6 dB / octave, 300–3000 Hz (off)"])
box(B, 812, BW, 46, "Mic, Band", ["gain (0 dB), 300–2700 Hz"])
box(B, 876, BW, 46, "DEXP, Depth", ["the same setting, 4 dB lower"])
box(B, 940, BW, 46, "Comp, FM", ["0…20 dB (6), ratio 4 : 1"])
box(B, 1004, BW, 46, "Soft limiter", ["then the low-pass of Band"])
box(B, 1068, BW, 46, "Peak limiter", ["look-ahead, 0.9"])
for k in "AB":
    for y in (794, 858, 922, 986, 1050):
        down(k, y, y + 18)
    down(k, 1114, 1138)
# FREEDV
box(F, 748, BW, 46, "Peak limiter", ["0.9; no treble, compressor or clipper"])
down("F", 794, 812)
box(F, 812, BW, 110, "FreeDV encoder", ["freedv_rx.exe --tx (fdvtx.py)", "V2 or V1: chosen, or as the last station",
                                       "heard here; callsign; 16 → 8 kHz,", "signal around 1500 Hz"])
down("F", 922, 940)
box(F, 940, BW, 46, "Clip at 0.8", ["the short peaks of V1"])
down("F", 986, 1138)
label(c["F"] + 10, 1040, "V1 under 10 MHz: turned", anchor="start", size=12)
label(c["F"] + 10, 1056, "over by the encoder", anchor="start", size=12)

# TONE
group(T, 748, BW, 238, "TONE, 2-TONE keys", FILL["gen"], "with MIC on, keyed by PTT")
box(T + 14, 806, BW - 28, 48, "TONE", ["1 kHz, peak 0.8"])
box(T + 14, 864, BW - 28, 48, "2-TONE", ["700 + 1900 Hz, 0.4 each, PEP as TONE"], size=15)
text(T + 14, 936, "Replaces the voice: for setting the", 13, MUTE)
text(T + 14, 953, "level by PO, ALC or deviation. No ALC", 13, MUTE)
text(T + 14, 970, "cut. DVK switches both keys off.", 13, MUTE)
path([(c["T"], 986), (c["T"], 1159), (F + BW, 1159)], "tone")
rect(A, 1138, F + BW - A, 42, fill="#fff", stroke=C["tone"])
text((A + F + BW) / 2, 1164, "voice   or   TONE / 2-TONE", 15, weight=700, anchor="middle")
down("A", 1180, 1204); down("B", 1180, 1204); down("F", 1180, 1288)
box(A, 1204, BW, 60, "USB: as it is", ["LSB: spectrum turned over (a → 2900 − a),", "the radio is tuned 2.9 kHz lower"])
box(B, 1204, BW, 60, "+ CTCSS / DCS", ["TSQ-C / TSQ-D of the VFO, 0.25;", "DCS with the polarity turned over"])
down("A", 1264, 1288); down("B", 1264, 1288)
box(A, 1288, B + BW - A, 60, "Peak limiter 0.9, then ×3 to the card's rate", ["16 → 48 kHz, 85-tap low-pass"])
box(F, 1288, BW, 60, "×3 to the card's rate", ["16 → 48 kHz"])
text(T + 2, 1230, "Clip = 0: SSB goes through the", 13, MUTE)
text(T + 2, 1247, "FM column's chain (without its", 13, MUTE)
text(T + 2, 1264, "pre-emphasis) with Comp of SSB.", 13, MUTE)
text(T + 2, 1296, "TEST and MIC CHECK use the same", 13, MUTE)
text(T + 2, 1313, "blocks, but nothing goes to the card.", 13, MUTE)

# ---------- table: what sets the level ----------
TX0, TY = 1330, 100
group(TX0, TY, 960, 432, "What sets the level in each mode", FILL["tab"])
cols = [(0, "Sent"), (178, "Peak"), (262, "Level"), (426, "DRIVE"), (506, "ALC cut"), (622, "Radio"), (706, "Input level in the radio")]
for dx, s in cols:
    text(TX0 + 16 + dx, TY + 58, s, 14, weight=700)
rows = [("USB, LSB, DVK", "0.8", "SSB (−10 dB)", "yes", "over 3", "DIG", "037 DIG GAIN"),
        ("FM, DVK", "0.9", "FM (−10 dB)", "no", "no", "PKT", "071 PKT 1200"),
        ("FREEDV, DVK", "0.8", "FREEDV (−25 dB)", "yes", "over 0", "DIG", "037 DIG GAIN"),
        ("TONE, 2-TONE", "0.8", "of the VFO's mode", "not FM", "no", "DIG / PKT", "037 / 071"),
        ("FT8, LQ8", "0.5", "FT8 (−10 dB)", "yes", "over 3", "DIG", "037 DIG GAIN"),
        ("TUNE, both keys", "0.5", "FT8", "finds it", "no", "DIG", "037 DIG GAIN"),
        ("TUNE in FM", "–", "bare carrier", "no", "no", "PKT", "–"),
        ("ATUNE, BW TEST", "0.8", "SSB", "yes", "no", "DIG", "037 DIG GAIN"),
        ("CW TX", "0.5", "FT8", "yes", "no", "DIG", "037 DIG GAIN")]
for i, r in enumerate(rows):
    y = TY + 72 + i * 32
    rect(TX0 + 8, y, 944, 28, fill="#fff" if i % 2 == 0 else "#f0f3f5", stroke="none", r=4)
    for (dx, _), s in zip(cols, r):
        text(TX0 + 16 + dx, y + 19, s, 14, weight=600 if dx == 0 else 400)
text(TX0 + 16, TY + 382, "Peak: of the digital signal before Level, 1 = full scale. Level, DRIVE and the cut are dB and add up.", 13, MUTE)
text(TX0 + 16, TY + 400, "TUNE key: a tone of 0.8 lowered by 4.1 dB, so it is as strong as FT8.", 13, MUTE)
text(TX0 + 16, TY + 418, "AM, CW from a key and the other modes of the radio do not take audio from RADIMCOM.", 13, MUTE)

# ---------- generators ----------
group(U - 15, 575, BW + 20, 795, "TUNE, ATUNE, BW TEST", FILL["gen"], "MIC does not have to be on (mictx.py)")
UB = BW - 10
box(U, 640, UB, 84, "TUNE key", ["1 kHz; looks for the level by the ALC", "(at every TUNE, not in FM)",
                                 "then 2-TONE if its key is lit"])
box(U, 744, UB, 66, "ATUNE", ["right click on TUNE: 1 kHz carrier", "over the whole band, no search"])
box(U, 830, UB, 66, "BW TEST", ["a sweep instead of the tone, never", "turned over"])
box(U, 1138, UB, 60, "LSB: tone turned over", ["(a → 2900 − a); USB as it is"])
box(U + 40, 1218, UB - 40, 48, "FM: no audio", ["bare carrier, no CTCSS / DCS"])
rx = U + UB + 2
path([(U + UB / 2, 896), (U + UB / 2, 1138)], "tone")
label(U + UB / 2 + 10, 960, "one of them, keyed", anchor="start")
label(U + UB / 2 + 10, 977, "by its own key", anchor="start")
box(U, 1288, UB, 60, "×3 to the card's rate", ["16 → 48 kHz"])
path([(U + 20, 1198), (U + 20, 1288)], "tone")

group(D - 10, 575, BW + 10, 795, "FT8, LQ8", FILL["gen"], "DECODERS › FT8/LQ8 (ft8qso.py)")
box(D, 640, UB, 84, "Message", ["79 symbols, GFSK (FT8) or LQ8,", "at the TX frequency (1500 Hz),", "in its time slot"])
box(D, 744, UB, 66, "TUNE of FT8", ["1 kHz, not the TX frequency: at the edge", "of the filter the ALC would not move"])
path([(D + UB / 2, 810), (D + UB / 2, 1288)], "audio")
label(D + UB / 2 + 10, 960, "one of them, peak 0.5", anchor="start")
box(D, 1288, UB, 60, "At the card's rate", ["computed whole before it is sent"])

group(K - 10, 575, BW + 10, 795, "CW TX", FILL["gen"], "experimental (cwtx.py)")
box(K, 640, UB, 84, "Text → Morse", ["WPM; prosigns; tone 300–2550 Hz,", "the carrier = dial + tone"])
path([(K + UB / 2, 724), (K + UB / 2, 744)], "audio")
box(K, 744, UB, 66, "Keying", ["raised cosine 5 ms, no clicks", "PTT stays on for the whole text"])
path([(K + UB / 2, 810), (K + UB / 2, 1288)], "audio")
label(K + UB / 2 + 10, 960, "peak 0.5", anchor="start")
box(K, 1288, UB, 60, "At the card's rate", ["blocks of 85 ms, prepared ahead"])

# ---------- levels ----------
LY, LH = 1430, 78
gx = {"A": A, "B": B, "F": F, "U": U, "D": D, "K": K}
mid = {k: (x + BW / 2 if k in "ABF" else x + UB / 2) for k, x in gx.items()}
for k in "ABFUDK":
    path([(mid[k], 1348), (mid[k], LY)], "tone" if k == "U" else "audio")
path([(c["T"], LY), (c["T"], 1395), (mid["A"] + 90, 1395), (mid["A"] + 90, LY)], "ctl", dash="7 5")
path([(mid["F"] + 90, 1395), (mid["F"] + 90, LY)], "ctl", dash="7 5")
path([(c["T"], 1395), (mid["K"] + 90, 1395), (mid["K"] + 90, LY)], "ctl", dash="7 5")
for k in "UD":
    path([(mid[k] + 90, 1395), (mid[k] + 90, LY)], "ctl", dash="7 5")
for k, n, ls in (("A", "Level SSB", ["−40…0 dB (−10)", "+ DRIVE − ALC cut"]),
                 ("B", "Level FM voice", ["−40…0 dB (−10) = the deviation", "not the tone; no DRIVE, no cut"]),
                 ("F", "Level FREEDV", ["−40…0 dB (−25)", "+ DRIVE − ALC cut"]),
                 ("U", "Level FT8 + DRIVE", ["ATUNE, BW TEST: SSB + DRIVE", "FM: bare carrier"]),
                 ("D", "Level FT8", ["TX LEVEL › FT8 (−10)", "+ DRIVE − ALC cut"]),
                 ("K", "Level FT8", ["the same slider", "+ DRIVE"])):
    box(gx[k], LY, BW if k in "ABF" else UB, LH, n, ls, fill=FILL["lvl"], size=16)
box(T, LY, BW, LH, "DRIVE of the band", ["0…−20 dB, one value per band for all", "modes but FM (txdrive.py)"], fill=FILL["lvl"], size=16)

# ---------- card, Windows, radio ----------
BUS = 1560
for k in "ABFUDK":
    path([(mid[k], LY + LH), (mid[k], BUS)], "tone" if k == "U" else "audio", end=False)
path([(mid["A"], BUS), (mid["K"], BUS)], "audio", end=False)
path([(c["B"], BUS), (c["B"], 1590)], "audio")
box(A, 1590, F + BW - A, 64, "Sound card output (txaudio.py)", ["TX LEVEL › Output, one for all modes; only one of them sends at a time",
                                                            "voice and tones: a stream starting with a buffer of 120 ms (FREEDV up to 1.5 s)"], fill=FILL["hw"])
box(T, 1590, BW, 64, "TX MOD, TX MON", ["the peak of this audio in the VFO", "window; listening to it"])
path([(F + BW, 1622), (T, 1622)], "audio")
down("B", 1654, 1678)
box(A, 1678, F + BW - A, 50, "Windows volume of that output", ["TX LEVEL › Volume, Optimal; FM with MIC on: 0 dB by itself, the voice lowered by as much (outvol.py)"], fill=FILL["hw"])
down("B", 1728, 1752)
box(A, 1752, F + BW - A, 50, "Cable to the DATA jack of the radio", ["for all modes; the MIC jack is not used"], fill=FILL["hw"])

group(40, 1835, 1255, 205, "Yaesu FT-897", FILL["hw"])
path([(c["A"], 1802), (c["A"], 1890)], "audio")
path([(c["F"], 1802), (c["F"], 1890)], "audio")
box(A, 1890, 420, 62, "DIG (038 DIG MODE = USER-U)", ["menu 037 DIG GAIN", "SSB, FREEDV, FT8, LQ8, TUNE, CW TX"])
box(545, 1890, 425, 62, "PKT (073 PKT RATE = 1200)", ["menu 071 PKT 1200", "FM"])
box(A, 1972, 420, 54, "SSB transmitter with ALC", ["the audio passes 100–2750 Hz"])
box(545, 1972, 425, 54, "FM transmitter", ["set for ±2.5 kHz of deviation"])
path([(260, 1952), (260, 1972)], "audio")
path([(757, 1952), (757, 1972)], "audio")
box(T, 1890, BW - 10, 136, "Meters while transmitting", ["PWR and HIGH SWR: CAT F7", "ALC 0–15: CAT BD (undocumented),", "known from 0.8 s after PTT,", "5 times a second"])
path([(A + 420, 2010), (508, 2010), (508, 2033), (980, 2033), (980, 1960), (T, 1960)], "fb", dash="7 5")

# ---------- automatic level ----------
group(1330, 1590, 960, 450, "Automatic level from the ALC of the radio (txauto.py)", FILL["fb"])
SX, GX = 1352, 1832
box(SX, 1640, 436, 176, "TUNE finds DRIVE", ["most power (PWR) at ALC of at most 2 of 15,", "after the antenna tuner is done, 5 to 10 s.",
                                             "Saved only when finished; HIGH SWR, no ALC reading,", "TUNE ended early or DRIVE moved by hand",
                                             "leave the old value.", "Set the power on the radio first."], size=16)
box(GX, 1640, 436, 176, "Too much ALC lowers the level", ["FREEDV: ALC over 0. Others: over Max ALC (3).",
                                                         "Two readings in a row take 0.5, 1 or 2 dB away,", "at most 10 dB; never raised by itself.",
                                                         "Kept per mode and band until RADIMCOM ends,", "a slider, DRIVE or a finished TUNE clears it.",
                                                         "Not in FM, CW TX and with TONE."], size=16)
box(SX, 1890, 916, 62, "CAT loop (rigfollow.py, rig897.py)", ["reads PWR and ALC while transmitting; TX meter: PWR or ALC in the VFO window",
                                                             "HIGH SWR for 3 s switches PTT off (not in TUNE)"])
path([(T + BW - 10, 1921), (SX, 1921)], "fb", dash="7 5")
path([(SX + 218, 1890), (SX + 218, 1816)], "fb", dash="7 5"); label(SX + 228, 1858, "PWR, ALC", "fb", anchor="start")
path([(GX + 218, 1890), (GX + 218, 1816)], "fb", dash="7 5"); label(GX + 228, 1858, "ALC", "fb", anchor="start")
text(SX, 1984, "The order of setting: the power on the radio, the Windows volume to Optimal, then TUNE on each band.", 14)
text(SX, 2004, "After a change of the power press TUNE again.", 14)
text(SX, 2024, "TUNE of the FREEDV tab: a tone with the peak of FREEDV, ALC at 0; it sets Level FREEDV, not DRIVE.", 14)
# DRIVE found -> the DRIVE box; the cut -> the levels
path([(SX, 1728), (1310, 1728), (1310, LY + 39), (T + BW, LY + 39)], "fb", dash="7 5")
label(1302, 1690, "DRIVE found", "fb", anchor="end")
GB = 1535
path([(GX + 330, 1640), (GX + 330, GB), (mid["A"] - 90, GB), (mid["A"] - 90, LY + LH)], "fb", dash="7 5")
for k in "FD":
    path([(mid[k] - 90, GB), (mid[k] - 90, LY + LH)], "fb", dash="7 5")
label(GX + 340, 1612 - 34, "ALC cut", "fb", anchor="start")

defs = "<defs>"
for k, col in C.items():
    defs += (f'<marker id="a-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" '
             f'markerUnits="strokeWidth" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{col}"/></marker>')
defs += "</defs>"
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">{defs}'
       f'<rect width="{W}" height="{H}" fill="#fff"/>' + "".join(o) + "</svg>")
page = f'<!DOCTYPE html><html><body style="margin:0">{svg}</body></html>'

BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images", "tx_audio.png")


def render():
    browser = next((b for b in BROWSERS if os.path.exists(b)), None)
    if not browser:
        sys.exit("Chrome or Edge not found")
    with tempfile.TemporaryDirectory() as tmp:
        html = os.path.join(tmp, "diagram.html")
        png = os.path.join(tmp, "diagram.png")
        with open(html, "w", encoding="utf-8") as f:
            f.write(page)
        subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}\\profile",
                        "--force-device-scale-factor=2", f"--window-size={W},{H}", "--virtual-time-budget=1000",
                        f"--screenshot={png}", "file:///" + html.replace("\\", "/")], check=True, timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.exists(png):
            sys.exit("the browser did not write the image")
        os.replace(png, OUT)
    print(f"{OUT}: {os.path.getsize(OUT) / 1e6:.1f} MB")


if __name__ == "__main__":
    render()
