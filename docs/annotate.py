"""Draws the annotated screenshots of docs/images/ (yellow callout boxes with lines to the parts of the screen).

  python docs/annotate.py            all sheets
  python docs/annotate.py main       one sheet

Each sheet = a screenshot + callouts. A callout has a title, a text, the box position on the canvas (x, y, width;
the height follows the text) and the target in the coordinates of the SCREENSHOT: a point (x, y) or a region
(x, y, w, h) that gets a yellow outline. The browser lays out the boxes and draws the lines (from the box edge
to the nearest point of the target). Needs Chrome or Edge. Standard library only.
"""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from html import escape as E

HERE = os.path.dirname(os.path.abspath(__file__))
IMG = os.path.join(HERE, "images")
BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]


def C(title, text, box, target):
    return {"title": title, "text": text, "box": box, "target": target}


def row(i, n, W, gap=14):
    """(x, width) of the i-th of n boxes spread over a canvas W wide"""
    w = (W - 40 - (n - 1) * gap) // n
    return 20 + i * (w + gap), w


def boxes(n, W, y):
    return [(row(i, n, W)[0], y, row(i, n, W)[1]) for i in range(n)]


# ---------------------------------------------------------------- main screen
# screenshot 1914 x 1012 (main_annotated_base.png), placed at (OX, OY); each callout on the side nearest its part
MAIN_OX, MAIN_OY = 420, 340
MW = MAIN_OX + 1914 + 30 + 370 + 20
RX = MAIN_OX + 1914 + 30
mt = boxes(15, MW, 110)
mb = [(x + 400, y, w) for x, y, w in boxes(5, MW - 400, "B")]   # bottom row under the screenshot only

MAIN = {
    "name": "main",
    "image": "main_annotated_base.png",
    "out": "main_annotated.png",
    "size": (MW, None),
    "origin": (MAIN_OX, MAIN_OY),
    "title": "RADIMCOM – main screen",
    "subtitle": "The head with the VFO window and the key groups, the right column with monitor, recording, tools and "
                "TX, and the lower part with the tabs (here SPECTRUM in 3D). Details in docs/controls.md.",
    "callouts": [
        # --- top row: the key groups, the logo and the clock
        C("VFO SELECT", "VFO A–H: the receiver shown in the VFO window (yellow = shown).", mt[0],
          (599, 20, 101, 117)),
        C("TUNE STEP", "Step for the mouse wheel and the arrow keys.", mt[1], (599, 142, 101, 66)),
        C("MODE", "CW, LSB, USB, FM, WFM, AM, SAM (synchronous AM), DSB.", mt[2], (716, 20, 388, 41)),
        C("DIGI + AI", "DRM, DAB / DAB+ and DSD digital voice; ATC = airband speech to text.", mt[3],
          (716, 67, 227, 41)),
        C("RX FILTER", "Filter widths of the mode; any width by dragging the passband edge.", mt[4],
          (716, 142, 101, 66)),
        C("GAIN", "AGC = automatic tuner gain; AGC+ = as high as the A/D allows (smart clipping).", mt[5],
          (827, 142, 53, 66)),
        C("TUNE", "ATU = onto the carrier after a click; MW = MULTIWATCH, more demodulators in the band.", mt[6],
          (891, 142, 53, 66)),
        C("BAND", "Ham bands 1.8 – 430 MHz, AIR, CB, FM broadcast and PMR.", mt[7], (955, 67, 149, 141)),
        C("AUDIO", "ST, SP spurs, ALC, NF, NB, NTH, DNR, HUM, ASQ, TSQ, AFI, BIN, APF, TNF, BPF, QRM, MUTE, CUE.",
          mt[8], (1119, 20, 149, 187)),
        C("PROPAGATION", "PROP = space weather and the HF bands, DX = DX cluster.", mt[9], (1284, 20, 101, 41)),
        C("TRACKING", "SAT = satellites (passes, map, Doppler), RCTRL = rotor control map.", mt[10],
          (1284, 69, 101, 41)),
        C("DEC", "The DECODERS tab: FT8, CW, RTTY, ACARS, VDL2, ADS-B, AIS, GRAVES …", mt[11], (1284, 118, 53, 41)),
        C("MEM / SCAN", "MEM = memories and the memory editor, SCAN = scanner.", mt[12], (1284, 166, 101, 41)),
        C("LOGO + VERSION", "A click opens the project on GitHub; the version turns red when a newer one is "
          "released.", mt[13], (1475, 58, 175, 32)),
        C("CLOCK + CALLSIGN", "Local time or UTC (a click switches); under it the callsign of the station "
          "(SETTINGS › STATION).", mt[14], (1500, 100, 120, 52)),
        # --- left column: the S-meter and the VFO window, from the top down
        C("S-METER", "Signal of the VFO in S-units and dBFS; while transmitting the output power in watts. Seven "
          "layouts in SETTINGS.", (20, MAIN_OY, 370), (45, 29, 239, 92)),
        C("VFO + NAME", "The VFO shown (A–H) and the memory, band plan entry, RDS station or satellite "
          "transponder on this frequency.", (20, None, 370), (303, 30, 245, 16)),
        C("SDR STATE", "Green = the dongle runs, blinking orange = connecting, grey = disconnected (hover for "
          "details).", (20, None, 370), (564, 38)),
        C("REC / MUTE / CUE", "Lit when this VFO records, is muted or is heard as CUE.", (20, None, 370),
          (533, 53, 40, 46)),
        C("FREQUENCY", "Click to type a new one (7100, 145.5 …). Mouse wheel over a digit tunes by that digit; "
          "kHz below 30 MHz, MHz above.", (20, None, 370), (308, 72, 222, 46)),
        C("TONE SQUELCH", "CTCSS tone and DCS code (TSQ-C / TSQ-D): dark = off, lit = on, box = the tone is "
          "received now.", (20, None, 370), (303, 118, 140, 11)),
        C("ANT", "The antenna of this VFO; it warns when the VFO is tuned outside the range of the antenna.",
          (20, None, 370), (448, 123)),
        C("WX / RDS", "The weather of the station (temperature, humidity, pressure, wind); on a WFM station its "
          "RDS: name, programme type and radio text.", (20, None, 370), (45, 125, 239, 75)),
        C("INFO ROW", "RX / TX, filter width, ST stereo, SQL squelch state and CONV of the upconverter.",
          (20, None, 370), (303, 135, 270, 11)),
        C("ANNUNCIATORS", "Lit functions of the VFO: mode, AGC / AGC+, NF, SP, ALC, ASQ, ATU, satellite Doppler, "
          "CUE.", (20, None, 370), (303, 151, 90, 11)),
        C("RF / SQL BARS", "RF gain (with the dB value) and the squelch level: drag, click or mouse wheel.",
          (20, None, 370), (303, 169, 270, 28)),
        # --- right column: monitor, recording, tools, TX, then the spectrum and the waterfall
        C("MONITOR", "MAIN and CUE faders (the VFO shown and the VFOs with CUE) and the L / R output meter with a "
          "CLIP LED.", (RX, MAIN_OY, 370), (1745, 30, 130, 112)),
        C("MUTE", "Speaker key: sound on / off.", (RX, None, 370), (1739, 150, 140, 26)),
        C("RECORD", "REC = MP3 of the VFO, REC SQ = only while the squelch is open, REC IQ = the whole band to WAV, "
          "PLAY = recordings and IQ PLAYER, PRE-REC = the last minute of IQ.", (RX, None, 370),
          (1739, 205, 140, 90)),
        C("TOOLS", "HAMLOG, SETTINGS (gear), COM = COMPOSITE map, COD = COMPOSITE DECODER.", (RX, None, 370),
          (1739, 325, 140, 58)),
        C("TX CONTROL", "The transceiver (FT-897): MIC = voice from the page, TUNE, DVK voice keyer, TX MON, PTT "
          "(also SPACE).", (RX, None, 370), (1739, 413, 140, 90)),
        C("QUICK GROUPS", "AF FFT (the AFFT key), QRM, DNR …: the controls of a function at hand, opened by a right "
          "click on its key; × closes.", (RX, None, 370), (1739, 518, 140, 226)),
        C("ZOOM", "Zoom of the spectrum 1× – 64×: − / +, a click on a cell or the mouse wheel.", (RX, None, 370),
          (1567, 258, 150, 18)),
        C("SPECTRUM SCALE", "Gear = spectrum settings; the bar = the dB range of the spectrum.", (RX, None, 370),
          (1685, 298, 32, 152)),
        C("SPECTRUM", "Live spectrum of the dongle band, flat or 3D (SPECTRUM SETTINGS). Click = tune, drag the "
          "passband = move it, drag its edge = filter width, wheel = step.", (RX, None, 370), (1560, 470)),
        C("WATERFALL SETTINGS", "Gear = colours and range; speed 1/8 – 4×, WF gain and the RF gain of the dongle.",
          (RX, None, 370), (1685, 543, 32, 180)),
        C("WATERFALL", "The history of the band. Drag = move the band, click = tune, Ctrl+click = one more "
          "demodulator (MULTIWATCH), Alt+click = replay from PRE-REC.", (RX, None, 370), (1560, 860)),
        # --- bottom row: the tabs, the axis and the help line, from the left
        C("HELP LINE", "Short help for the mouse and the arrow keys (↑ ↓ = next memory in view).", mb[0],
          (45, 970, 610, 16)),
        C("TABS", "SPECTRUM and the tabs the keys open: DECODERS, DX CLUSTER, HAMLOG, MEMORIES, SETTINGS …; "
          "× closes a tab.", mb[2], (40, 234, 700, 20)),
        C("PASSBAND LABEL", "Tuned frequency, mode, filter width and SNR.",
          mb[1], (420, 300, 95, 46)),
        C("MEMORY TAGS", "The memories in view as tags above the spectrum (here the FM stations).", mb[3],
          (40, 301, 1560, 72)),
        C("BAND PLAN", "The frequency axis and the band of the band plan as a coloured bar (here FM BCAST).",
          mb[4], (38, 258, 1520, 36)),
    ],
}


# ---------------------------------------------------------------- SATELLITES › TRACK (sat_track.png 1887 x 601)
SW = 1950
st, sb = boxes(6, SW, 110), boxes(4, SW, "B")
SAT = {
    "name": "satellites",
    "image": "sat_track.png",
    "out": "satellites_annotated.png",
    "size": (SW, None),
    "origin": (31, 285),
    "title": "RADIMCOM – SATELLITES › TRACK",
    "subtitle": "Doppler correction and the rotor for one satellite. Opened by the SAT key (TRACKING group). "
                "Details in docs/satellites.md.",
    "callouts": [
        C("TABS", "The SATELLITES tab beside SPECTRUM and DECODERS; the SAT key switches to it and back.",
          st[0], (6, 8, 292, 22)),
        C("PAGES", "PASSES = timeline of passes, MAP = world map with footprints, TRACK = Doppler + rotor, "
          "SETUP = station and the satellites on the timeline.", st[1], (12, 41, 222, 21)),
        C("SATELLITE", "A satellite of the timeline (SETUP). Doppler and rotor work on this VFO and go on when "
          "the page is closed.", st[2], (70, 80, 228, 32)),
        C("DOPPLER (RECEIVE)", "The transponder tracked, the frequency the satellite sends, the VFO frequency with "
          "the Doppler shift, the satellite's azimuth / elevation and range rate now.", st[3], (20, 143, 952, 118)),
        C("AMSAT LISTS", "LINEAR, FM, IMAGE, MISC: active satellites from AMSAT with their frequencies, kept 12 h.",
          st[4], (248, 41, 206, 21)),
        C("ROTOR PLAN", "The pass being tracked and the plan of the rotor: normal, overlap (K3NG azimuth up to 450°) "
          "or flipped (over the top), with the expected pointing error.", st[5], (984, 143, 870, 118)),
        C("TRANSMITTERS", "From SatNOGS DB. A click tunes the VFO, sets the mode and keeps correcting the Doppler "
          "shift; OFF stops the correction. Tuning by hand within the transponder keeps it.", sb[0],
          (20, 268, 952, 142)),
        C("TRACK / STOP", "TRACK follows the passes of the satellite and moves the rotor, a second press ends it. "
          "STOP stops both motors and ends the tracking.", sb[1], (984, 277, 174, 24)),
        C("POLAR PLOT", "The track of the next pass over the sky from AOS to LOS (north up, centre = zenith).",
          sb[2], (995, 336, 215, 222)),
        C("PASS DATA", "AOS, maximum elevation, LOS, length, nearest distance, Doppler range at 145.9 / 435 MHz, "
          "age of the orbital elements and the time to AOS.", sb[3], (1218, 338, 304, 166)),
    ],
}

# ---------------------------------------------------------------- DAB / DAB+ (dab_decoder.png, the tab only)
DW = 1940
dt, db = boxes(6, DW, 110), boxes(5, DW, "B")
DAB = {
    "name": "dab",
    "image": "dab_decoder.png",
    "out": "dab_annotated.png",
    "crop": (20, 385, 1877, 505),
    "size": (DW, None),
    "origin": (31, 250),
    "title": "RADIMCOM – DAB / DAB+ radio",
    "subtitle": "The DAB tab, opened by the DAB key in MODE. Decoded by welle-cli, RTL-SDR only. "
                "Details in docs/decoders/dab.md.",
    "callouts": [
        C("ON", "DAB decoding on / off.", dt[0], (52, 400, 46, 20)),
        C("CHANNEL", "The Band III channel of your region (e.g. 12C), remembered per VFO with its last station.",
          dt[1], (106, 398, 172, 26)),
        C("ENSEMBLE", "The ensemble name with its country flag and the channel frequency.", dt[2],
          (284, 398, 194, 26)),
        C("STATION", "Name, programme type, DAB / DAB+, bitrate, language, error protection and codec.",
          dt[3], (708, 472, 400, 82)),
        C("NOW ON AIR", "The DLS text (artist, song). The station and DLS also show in the AD window of the head.",
          dt[4], (708, 562, 846, 54)),
        C("SIGNAL", "SNR with a quality mark (DAB+ needs roughly 8 dB or more), frequency correction and "
          "FIC CRC errors.", dt[5], (1572, 460, 290, 142)),
        C("STATION LIST", "The stations of the ensemble with DAB / DAB+ and bitrate. Click = listen, click again = "
          "stop.", db[0], (52, 460, 298, 420)),
        C("SLIDESHOW", "The picture the station sends (cover, logo, news).", db[1], (376, 470, 322, 244)),
        C("ERRORS", "Decoding errors (frame, RS, AAC), service ID and subchannel.", db[2], (364, 734, 292, 18)),
        C("ENSEMBLE", "Name, country, ID, number of stations, local time and UTC of the ensemble.", db[3],
          (1572, 612, 290, 150)),
        C("MULTIPLEX CAPACITY", "The share of each station in the multiplex; the one playing is yellow.", db[4],
          (1572, 774, 290, 100)),
    ],
}

SHEETS = [MAIN, SAT, DAB]


JS = r"""
const S = SHEET, svg = document.getElementById('lines'), NS = 'http://www.w3.org/2000/svg';
const crop = S.crop || [0, 0, 0, 0];
const ox = S.origin[0] - crop[0], oy = S.origin[1] - crop[1];   // target (screenshot) -> canvas
function el(n, a) { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); svg.appendChild(e); return e; }
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const boxes = [...document.querySelectorAll('.box')];
// layout: y null = under the previous box of the same column, "B" = the bottom row under everything
const colEnd = {}; let low = S.origin[1] + document.getElementById('shot').offsetHeight + 24;
boxes.forEach((b, i) => {
  const [x, y] = S.callouts[i].box;
  if (y === 'B') return;
  const top = y === null ? colEnd[x] + 14 : y;
  b.style.top = top + 'px';
  colEnd[x] = top + b.offsetHeight; low = Math.max(low, colEnd[x] + 30);
});
let H = low;
boxes.forEach((b, i) => { if (S.callouts[i].box[1] === 'B') { b.style.top = low + 'px'; H = Math.max(H, low + b.offsetHeight + 24); } });
H = S.size[1] || H;
document.getElementById('c').style.height = H + 'px'; svg.setAttribute('height', H);
document.body.setAttribute('data-h', H);
const ends = [];
document.querySelectorAll('.box').forEach((b, i) => {
  const c = S.callouts[i], r = b.getBoundingClientRect(), t = c.target;
  let tx, ty;
  const bx = r.left + r.width / 2, by = r.top + r.height / 2;
  if (t.length === 4) {
    const [x, y, w, h] = [t[0] + ox, t[1] + oy, t[2], t[3]];
    el('rect', {x, y, width: w, height: h, rx: 4, class: 'reg-h'});
    el('rect', {x, y, width: w, height: h, rx: 4, class: 'reg'});
    tx = clamp(bx, x, x + w); ty = clamp(by, y, y + h);
  } else { tx = t[0] + ox; ty = t[1] + oy; }
  const ax = clamp(tx, r.left, r.right), ay = clamp(ty, r.top, r.bottom);
  ends.push([ax, ay, tx, ty]);
});
// halos first, then the lines, so a line never disappears under the halo of another one
ends.forEach(([ax, ay, tx, ty]) => el('line', {x1: ax, y1: ay, x2: tx, y2: ty, class: 'halo'}));
ends.forEach(([ax, ay, tx, ty]) => el('line', {x1: ax, y1: ay, x2: tx, y2: ty, class: 'ln'}));
ends.forEach(([ax, ay, tx, ty]) => el('circle', {cx: tx, cy: ty, r: 5.5, class: 'dot'}));
"""

CSS = """
body{margin:0;background:#16191d;font-family:'Segoe UI',Arial,sans-serif}
#c{position:relative;overflow:hidden}
#shot{position:absolute;overflow:hidden;box-shadow:0 0 0 1px #3a4048,0 10px 40px rgba(0,0,0,.6)}
h1{position:absolute;left:20px;top:14px;margin:0;color:#ffd23f;font-size:34px;font-weight:700;letter-spacing:.5px}
.sub{position:absolute;left:22px;top:60px;color:#aab3bd;font-size:16px}
.box{position:absolute;box-sizing:border-box;background:#ffd23f;border:2px solid #a07800;border-radius:7px;
     padding:7px 10px 8px;color:#1b1b1b;box-shadow:0 3px 10px rgba(0,0,0,.55);z-index:2}
.box b{display:block;font-size:16px;letter-spacing:.6px;margin-bottom:2px}
.box span{font-size:14px;line-height:1.3}
#shot img{display:block;position:relative}
#lines{position:absolute;left:0;top:0;z-index:1}
.halo{stroke:#000;stroke-opacity:.8;stroke-width:5.5;stroke-linecap:round}
.ln{stroke:#ffd23f;stroke-width:2;stroke-linecap:round}
.dot{fill:#ffd23f;stroke:#000;stroke-width:2}
.reg-h{fill:none;stroke:#000;stroke-opacity:.7;stroke-width:5}
.reg{fill:none;stroke:#ffd23f;stroke-width:2}
"""


def page(sheet):
    W, H = sheet["size"]
    ox, oy = sheet["origin"]
    with open(os.path.join(IMG, sheet["image"]), "rb") as f:
        data = base64.b64encode(f.read()).decode()
    cx, cy, cw, ch = sheet.get("crop") or (0, 0, 0, 0)
    size = f";width:{cw}px;height:{ch}px" if cw else ""
    shift = f' style="left:-{cx}px;top:-{cy}px"' if cw else ""
    boxes = "".join(
        f'<div class="box" style="left:{c["box"][0]}px;width:{c["box"][2]}px">'
        f'<b>{E(c["title"])}</b><span>{E(c["text"])}</span></div>' for c in sheet["callouts"])
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>'
            f'<div id="c" style="width:{W}px;height:{H or 3000}px">'
            f'<h1>{E(sheet["title"])}</h1><div class="sub">{E(sheet["subtitle"])}</div>'
            f'<div id="shot" style="left:{ox}px;top:{oy}px{size}"><img src="data:image/png;base64,{data}"{shift}></div>'
            f'<svg id="lines" width="{W}" height="{H or 3000}"></svg>{boxes}</div>'
            f'<script>const SHEET={json.dumps(sheet)};addEventListener("load",()=>{{{JS}}});</script></body></html>')


def render(sheet):
    browser = next((b for b in BROWSERS if os.path.exists(b)), None)
    if not browser:
        sys.exit("Chrome or Edge not found")
    W, H = sheet["size"]
    out = os.path.join(IMG, sheet["out"])
    with tempfile.TemporaryDirectory() as tmp:
        html = os.path.join(tmp, "sheet.html")
        png = os.path.join(tmp, "sheet.png")
        with open(html, "w", encoding="utf-8") as f:
            f.write(page(sheet))
        url = "file:///" + html.replace("\\", "/")
        common = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}\\profile",
                  "--virtual-time-budget=2000"]
        if H is None:   # first pass: the page lays out the boxes and says how tall it is
            dom = subprocess.run(common + [f"--window-size={W},3000", "--dump-dom", url], check=True, timeout=120,
                                 capture_output=True, text=True, encoding="utf-8").stdout
            H = int(re.search(r'data-h="(\d+)"', dom).group(1))
        subprocess.run(common + ["--force-device-scale-factor=1", f"--window-size={W},{H}", f"--screenshot={png}", url],
                       check=True, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not os.path.exists(png):
            sys.exit("the browser did not write the image")
        os.replace(png, out)
    print(f"{out}: {os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    want = sys.argv[1:]
    for s in SHEETS:
        if not want or s["name"] in want:
            render(s)
