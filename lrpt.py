"""METEOR-M: the pictures of the Russian weather satellites Meteor-M N2-3 and N2-4, live (DECODERS › WEATHER › METEOR-M).
LRPT on 137.9 or 137.1 MHz: OQPSK 72 kBd, convolutional code + Reed-Solomon, JPEG strips of 3 channels of the MSU-MR
camera (1568 pixels = 2800 km across, ~1 km a pixel, 6.5 lines a second).

    raw samples of the VFO --queue--> worker: channel filter and decimation to ~250 kS/s, Doppler from the orbital
    elements (sattrack.py) + the residual carrier (the two lines of the squared OQPSK) --stdin--> lib\\lrpt\\lrpt_rx2.exe
    (ours, installer/lrpt_rx.c; packets and JPEG of meteor_decode by dbdexter) --stdout--> strips -> Picture

The lrpt_rx of several VFOs with their own dongles and antennas add up their signals before they decode.

The satellite is the Meteor-M over the horizon, the frequency the one of the two on which the signal is: until frames come,
both are measured every 4 s (when both are inside the band of the VFO), also while lrpt_rx already tries one of them. A
signal of 80 kBd, the other mode of these satellites, is only reported. While no Meteor-M is up nothing is calculated and no program runs.

Picture: one pass. A row of it is a scan of 8 lines, put in its place by the time the satellite wrote in it, so lost data
leave a gap where it belongs; short gaps are filled from their neighbours for viewing. The place of a pixel follows from
the orbit, the time of the line and the angle of the mirror (110.4 degrees across); borders() turns it round: the pixel
of a point on the ground, for the coastlines and state borders (static/borders10m.npz, Natural Earth 1:10m) over the
picture. Ideas of the scan geometry and of the composites: SatDump (no code of it is used).

A finished pass is saved in data\\lrpt: .npz (the channels as received, times and orbital elements, so every view can be
made again) and .png (the default view with borders).

Cost: see docs/decoders/meteor-m.md.
"""
import collections
import json
import math
import os
import queue
import re
import struct
import subprocess
import threading
import time
import zlib

import numpy as np

from paths import data

EXE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib", "lrpt", "lrpt_rx2.exe")
BORDERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "borders10m.npz")
SAVE_DIR = data("lrpt")
CHANNELS_HZ = (137.9e6, 137.1e6)
TUNE_CENTER_HZ = 137.5e6     # both channels in one band, the DC spike between them
SATS = {57166: "Meteor-M N2-3", 59051: "Meteor-M N2-4"}
HALF_BW_HZ = 75e3            # half of the channel that must be inside the band
OUT_FS = 250e3               # about: the sample rate for lrpt_rx (the dongle's divided by a whole number)
CUT_HZ = 80e3
SEG = 16                     # filter length in output samples
QUEUE_BLOCKS = 48            # ~3 s of RTL blocks
TICK_S = 1.0                 # the satellite over the horizon is looked for this often
ACQ_S = 2.0                  # samples for one carrier search
ACQ_EVERY_S = 4.0
ACQ_DB = 3.5                 # the lines of the signal over the median; noise gives up to 2.5 dB
ACQ_RANGE_HZ = 9000.0
SURE_DB = 7.0                # the empty channel gave up to 6 dB: from here one measurement is enough to change the channel,
BETTER_DB = 3.0              # and it must be this much stronger than the channel received now
SAME_HZ = 200.0              # below it two in a row, this close to each other
BAUD = 72e3
BAUD_80K = 80e3              # the other mode of the Meteor-M: seen, not decoded
FRAMES_S = 10.0              # good frames this recently: the channel is right, the other one is not measured
NO_SIGNAL_S = 30.0           # lrpt_rx sees no lines for this long: the carrier is searched again
NOTCH_N = 4096               # FFT of the notch filter
NOTCH_SEG = 32               # bins of one piece of its noise floor (~2 kHz)
NOTCH_LIMIT = 3.0            # a bin this much over the floor is a carrier of a spur
NOTCH_S = 0.5                # averaging of the spectrum
EMIT_S = 1.0
RMS = 100.0                  # level lrpt_rx wants

# the camera (MSU-MR): norad -> (roll in degrees, seconds added to the time of a row, yaw in degrees). N2-4: fitted to the
# coasts of four passes of 24 and 25 Dec 2026, northbound by day and southbound at night; N2-3: SatDump's, not checked yet
WIDTH = 1568
SCAN_DEG = 110.4
CAMERA = {59051: (0.343, -0.47, 0.20), 57166: (-0.19, -0.5, 0.0)}
CAMERA_OTHER = (0.0, 0.0, 0.0)
# where a channel sees the same point as channel 2: norad -> {apid: (pixels right, lines later)}, measured on day pictures
SHIFT = {59051: {64: (0, 1), 67: (2, -1)}, 57166: {67: (3, 3)}}
ROW_S = 1.2311               # one scan of 8 lines (measured: 82 rows in 100.952 s)
LINE_S = ROW_S / 8
BLOCK_PX = 112               # one packet: 14 JPEG blocks
MESH_ROWS, MESH_PX = 4, 14     # the net of points that puts the picture on the globe
FILL_ROWS = 3              # gaps up to this many rows are filled for viewing
PASS_GAP_S = 600.0           # a picture this long without new rows is finished
MIN_ROWS = 4                 # shorter ones are not saved
SAVE_RE = re.compile(r"^meteor-m_\d{8}_\d{6}_N2-\d(_[A-Za-z0-9]{1,8})?$")      # the VFO at the end since 1.6beta2
MAX_BODY_ROWS = 1500

APID_CH = {64: 1, 65: 2, 66: 3, 67: 4, 68: 5, 69: 6}
CH_TEXT = {1: "0.5-0.7 µm, visible", 2: "0.7-1.1 µm, near infrared", 3: "1.6-1.8 µm, snow / cloud",
           4: "3.5-4.1 µm, infrared", 5: "10.5-11.5 µm, thermal", 6: "11.5-12.5 µm, thermal"}


# ---------- the picture ----------

class Picture:
    """One pass: the strips of each channel put on common rows (8 lines each)."""

    def __init__(self, norad, name, tle, t_pc):
        self.norad, self.name, self.tle = norad, name, tle
        self.lock = threading.RLock()
        self.t = []                  # time of each row (unix, satellite clock made UTC)
        self.img = {}                # apid -> (rows, 8, WIDTH) uint8, with room to grow
        self.have = {}               # apid -> (rows, 14) bool
        self.created = t_pc
        self.touched = time.monotonic()
        self.freq = None
        self.file = ""               # saved as
        self._levels = {}            # apid -> (lo, hi), (rows they were measured at)

    @property
    def rows(self):
        return len(self.t)

    @staticmethod
    def utc(ms, t_pc):
        """The satellite's time of day (its clock runs in UTC or Moscow time) -> unix time, None when it makes no sense."""
        t = math.floor(t_pc / 86400) * 86400 + ms / 1000
        h = round((t_pc - t) / 3600)
        t += h * 3600
        return t if abs(t_pc - t) < 300 else None

    def _row_of(self, t):
        """Row index for a time; new rows are added at the end. None = before the picture or nonsense."""
        if not self.t:
            self.t.append(t)
            return 0
        k = len(self.t) - 1 + round((t - self.t[-1]) / ROW_S)
        if k < 0 or k > len(self.t) + PASS_GAP_S / ROW_S:
            return None
        while len(self.t) <= k:      # the rows between are lost ones
            self.t.append(t - (k - len(self.t)) * ROW_S)
        return k

    def add(self, apid, block, ms, px, t_pc):
        """One packet: px (14, 8, 8) of the row with the time ms, from pixel block * 8 on."""
        t = self.utc(ms, t_pc)
        if t is None:
            return False
        with self.lock:
            k = self._row_of(t)
            if k is None:
                return False
            if apid not in self.img:
                self.img[apid] = np.zeros((256, 8, WIDTH), np.uint8)
                self.have[apid] = np.zeros((256, 14), bool)
            for a in self.img:
                if len(self.img[a]) <= k:
                    n = max(k + 1, len(self.img[a]) * 3 // 2) - len(self.img[a])
                    self.img[a] = np.concatenate([self.img[a], np.zeros((n, 8, WIDTH), np.uint8)])
                    self.have[a] = np.concatenate([self.have[a], np.zeros((n, 14), bool)])
            self.img[apid][k, :, block * 8:block * 8 + BLOCK_PX] = px.transpose(1, 0, 2).reshape(8, BLOCK_PX)
            self.have[apid][k, block // 14] = True
            self.touched = time.monotonic()
        return True

    def apids(self):
        with self.lock:
            return sorted(a for a in self.img if self.have[a][:self.rows].any())

    def missing(self):
        """Share of the packets that did not come (0 ... 1)."""
        with self.lock:
            n = self.rows
            h = [self.have[a][:n] for a in self.img]
            return 1 - float(np.mean([x.mean() for x in h])) if h and n else 0.0

    def channel(self, apid, a, b):
        """Rows a ... b of a channel as lines (8 per row), short gaps filled from the rows above and below, moved onto
        channel 2 (SHIFT)."""
        n = self.rows
        a0, b0 = max(0, a - FILL_ROWS - 1), min(n, b + FILL_ROWS + 1)
        if apid not in self.img:
            return np.zeros(((b - a) * 8, WIDTH), np.uint8)
        img, have = self.img[apid][a0:b0].copy(), self.have[apid][a0:b0]
        for c in np.flatnonzero(~have.all(axis=0)):
            ok = np.flatnonzero(have[:, c])
            x = slice(c * BLOCK_PX, (c + 1) * BLOCK_PX)
            for p, q in zip(ok[:-1], ok[1:]):
                if 1 < q - p <= FILL_ROWS + 1:
                    m = (q - p - 1) * 8
                    w = ((np.arange(m) + 1) / (m + 1))[:, None]
                    img[p + 1:q, :, x] = (img[p, 7, x] * (1 - w) + img[q, 0, x] * w + 0.5).astype(np.uint8).reshape(-1, 8, BLOCK_PX)
        img = img.reshape(-1, WIDTH)
        dx, dy = SHIFT.get(self.norad, {}).get(apid, (0, 0))
        if not dx and not dy:
            return img[(a - a0) * 8:(b - a0) * 8]
        y = np.arange((a - a0) * 8, (b - a0) * 8)
        return img[np.clip(y + dy, 0, len(img) - 1)][:, np.clip(np.arange(WIDTH) + dx, 0, WIDTH - 1)]

    def levels(self, apid):
        """(lo, hi) of the stretch of a channel: its 1 % and 99.5 % levels, measured again when the picture grew by a third."""
        n = self.rows
        old = self._levels.get(apid)
        if old and n < old[1] * 1.33 + 8:
            return old[0]
        with self.lock:
            have = self.have[apid][:n]
            px = self.img[apid][:n, ::4, ::7]                       # 224 columns, 16 a packet
            v = px.transpose(0, 2, 1).reshape(n, 14, -1)[have]
        if not v.size:
            return 0.0, 255.0
        lo, hi = np.percentile(v, (1, 99.5))
        hi = max(hi, lo + 24)
        if old and abs(lo - old[0][0]) < 8 and abs(hi - old[0][1]) < 8:
            lo, hi = old[0]                                         # no reason to draw everything again
        self._levels[apid] = ((float(lo), float(hi)), n)
        return self._levels[apid][0]


VIEWS = {   # key: (title, apids red green blue, inverted)
    "221": ("221 natural", (65, 65, 64), False), "321": ("321 snow / cloud", (66, 65, 64), False),
    "ch1": ("channel 1", (64,) * 3, False), "ch2": ("channel 2", (65,) * 3, False), "ch3": ("channel 3", (66,) * 3, False),
    "ch4": ("channel 4 IR", (67,) * 3, True), "ch5": ("channel 5 IR", (68,) * 3, True), "ch6": ("channel 6 IR", (69,) * 3, True),
}


def views(pic):
    """The views the channels of a picture allow."""
    have = set(pic.apids())
    return [k for k, (_, rgb, _) in VIEWS.items() if have.issuperset(rgb)]


def auto_view(pic):
    """The view that shows the most: colours by day, infrared at night (the visible channels nearly black)."""
    v = views(pic)
    dark = "ch1" in v and pic.levels(64)[1] < 60
    order = ("ch5", "ch6", "ch4", "221", "ch1") if dark else ("221", "321", "ch2", "ch1", "ch5", "ch6", "ch4", "ch3")
    return next((k for k in order if k in v), v[0] if v else "")


def compose(pic, view, stretch, a, b):
    """Rows a ... b as RGB lines (8 (b - a), WIDTH, 3) uint8."""
    _, rgb, inv = VIEWS[view]
    out = np.empty(((b - a) * 8, WIDTH, 3), np.uint8)
    done = {}
    with pic.lock:
        for i, apid in enumerate(rgb):
            if apid not in done:
                lo, hi = pic.levels(apid) if stretch else (0.0, 255.0)
                lut = np.clip((np.arange(256) - lo) * 255 / (hi - lo), 0, 255)
                lut = (255 - lut if inv else lut).astype(np.uint8)
                g = pic.channel(apid, a, b)
                c = lut[g]
                c[g == 0] = 0                      # lost data stay black in an inverted view too
                done[apid] = c
            out[:, :, i] = done[apid]
    return out


def stretch_key(pic, view, stretch):
    """Changes when rows already drawn look different now (new levels)."""
    if not stretch:
        return "0"
    return "_".join(f"{pic.levels(a)[0]:.0f}-{pic.levels(a)[1]:.0f}" for a in sorted(set(VIEWS[view][1])))


def png(rgb):
    h, w = rgb.shape[:2]

    def chunk(kind, d):
        return struct.pack(">I", len(d)) + kind + d + struct.pack(">I", zlib.crc32(kind + d))
    raw = np.zeros((h, 1 + w * 3), np.uint8)
    raw[:, 1:] = rgb.reshape(h, -1)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw.tobytes(), 4)) + chunk(b"IEND", b""))


# ---------- where the pixels are ----------

_E2 = 1 / 298.257223563 * (2 - 1 / 298.257223563)
_EARTH_W = 7.2921159e-5


def ecef(lat, lon):
    """Points on the ground (degrees) -> (n, 3) km."""
    la, lo = np.radians(lat), np.radians(lon)
    n = 6378.137 / np.sqrt(1 - _E2 * np.sin(la) ** 2)
    return np.stack([n * np.cos(la) * np.cos(lo), n * np.cos(la) * np.sin(lo), n * (1 - _E2) * np.sin(la)], axis=-1)


def frame(sat, t):
    """The camera at the unix times t: position (n, 3) km, unit vectors down, along the flight, to the left (n, 3).
    Down is the centre of the Earth, not the vertical of the ellipsoid (up to 2.8 km on the ground): left free in the fit
    it came out at 88 % of the way from the vertical to the centre."""
    import sattrack
    _, delay, yaw = CAMERA.get(sat.satnum, CAMERA_OTHER)
    _, x, y, z, vx, vy, vz = sattrack._ecef(sat, np.asarray(t, float) + delay)
    r = np.stack([x, y, z], axis=-1)
    v = np.stack([vx - _EARTH_W * y, vy + _EARTH_W * x, vz], axis=-1)      # the attitude follows the orbit, not the ground
    down = -r / np.linalg.norm(r, axis=-1, keepdims=True)
    along = v - np.sum(v * down, axis=-1, keepdims=True) * down
    along /= np.linalg.norm(along, axis=-1, keepdims=True)
    left = np.cross(along, down)                                           # the mirror scans from right to left
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    return r, down, along * c - left * s, left * c + along * s


def project(sat, times, pts):
    """Ground points (n, 3) -> (row coordinate in rows, x in pixels, seen) of the picture whose rows have the unix times."""
    n = len(pts)
    row, x, seen = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, bool)
    if not n or len(times) < 2:
        return row, x, seen
    times = np.asarray(times, float)
    step = max(1, round(10 / ROW_S))
    k = np.unique(np.r_[np.arange(0, len(times), step), len(times) - 1])
    tk = times[k]
    tk, k = np.r_[tk[0] - 10, tk, tk[-1] + 10], np.r_[k[0] - 10 / ROW_S, k, k[-1] + 10 / ROW_S]
    r, _, along, _ = frame(sat, tk)
    g = pts @ along.T - np.sum(r * along, axis=1)                  # > 0: the point is still ahead of the scan
    turn = (g[:, :-1] >= 0) & (g[:, 1:] < 0)
    near = pts @ r.T > 0.93 * 6371.0 * np.linalg.norm(r, axis=1)   # the crossing on this side of the Earth
    turn &= near[:, :-1]
    i = np.flatnonzero(turn.any(axis=1))
    if not len(i):
        return row, x, seen
    j = turn[i].argmax(axis=1)
    f = g[i, j] / (g[i, j] - g[i, j + 1])
    t = tk[j] + f * (tk[j + 1] - tk[j])
    for _ in range(2):                                             # exact: the point in the plane of the scan
        r, down, along, left = frame(sat, t)
        d = pts[i] - r
        t = t + np.sum(d * along, axis=1) / 6.6                    # km/s over the ground, about
    r, down, along, left = frame(sat, t)
    d = pts[i] - r
    ang = np.degrees(np.arctan2(np.sum(d * left, axis=1), np.sum(d * down, axis=1))) + CAMERA.get(sat.satnum, CAMERA_OTHER)[0]
    row[i] = np.interp(t, tk, k)
    x[i] = (ang / SCAN_DEG + 0.5) * WIDTH
    seen[i] = np.sum(-d * pts[i], axis=1) > 0                      # not behind the horizon
    return row, x, seen & (np.abs(x - WIDTH / 2) < WIDTH / 2 + 200)


def mesh(tle, times, a, b):
    """The picture on the globe: where the rows a, a + MESH_ROWS ... b lie, every MESH_PX pixels, as unit vectors
    (rows, columns, 3) in the direction of the geodetic latitude and longitude. b = the end of the row b - 1."""
    times = np.asarray(times, float)
    k = np.r_[np.arange(a, b, MESH_ROWS), b]
    t = np.where(k < len(times), times[np.minimum(k, len(times) - 1)], times[-1] + (k - len(times) + 1) * ROW_S)
    sat = _sat(tle)
    r, down, _, left = frame(sat, t)
    ang = np.radians((np.arange(0, WIDTH + 1, MESH_PX) / WIDTH - 0.5) * SCAN_DEG - CAMERA.get(sat.satnum, CAMERA_OTHER)[0])
    d = down[:, None] * np.cos(ang)[None, :, None] + left[:, None] * np.sin(ang)[None, :, None]
    q = np.array([1, 1, 1 / (1 - _E2)]) / 6378.137 ** 2                    # the ellipsoid: sum(q * p * p) = 1
    r = r[:, None]
    A, B, C = np.sum(q * d * d, -1), np.sum(q * r * d, -1), np.sum(q * r * r, -1) - 1
    s = (-B - np.sqrt(np.maximum(0, B * B - A * C))) / A                   # the nearer crossing; the scan never misses the Earth
    n = (r + s[..., None] * d) * q                                         # its normal there = the geodetic direction
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def cover(pic, view, a, b):
    """(rows, 14) True where the view has a picture (any of its channels, the short gaps of channel() too)."""
    out = np.zeros((b - a, 14), bool)
    a0, b0 = max(0, a - FILL_ROWS - 1), min(pic.rows, b + FILL_ROWS + 1)
    for apid in set(VIEWS[view][1]):
        if apid not in pic.have:
            continue
        h = pic.have[apid][a0:b0].copy()
        for c in np.flatnonzero(~h.all(axis=0)):
            ok = np.flatnonzero(h[:, c])
            for p, q in zip(ok[:-1], ok[1:]):
                if q - p <= FILL_ROWS + 1:
                    h[p:q, c] = True
        out |= h[a - a0:b - a0]
    return out


_borders = {}


def _border_data():
    """(lon, lat degrees, ECEF points, line number of each point, kind of each line), read once when first needed."""
    if not _borders:
        z = np.load(BORDERS)
        lon, lat = np.cumsum(z["lon"], dtype=np.int64) / 1000, np.cumsum(z["lat"], dtype=np.int64) / 1000
        line = np.zeros(len(lon), np.int32)
        line[z["start"][1:]] = 1
        _borders.update(pts=ecef(lat, lon).astype(np.float32), line=np.cumsum(line), kind=z["kind"])
    return _borders["pts"], _borders["line"], _borders["kind"]


def _sat(tle):
    from sgp4.api import Satrec
    return Satrec.twoline2rv(*tle)


def borders(tle, times, a=0, b=None):
    """Coastlines and state borders over the rows a ... b: [[kind, x, y, x, y, ...] ...] in pixels of the whole picture."""
    b = len(times) if b is None else b
    if b - a < 1 or len(times) < 2 or not tle:
        return []
    sat = _sat(tle)
    pts, line, kind = _border_data()
    r = frame(sat, np.asarray(times)[[a, (a + b - 1) // 2, b - 1]])[0]
    r /= np.linalg.norm(r, axis=1, keepdims=True)
    lim = 6371.0 * math.cos(math.radians(16 + 0.5 * math.degrees((times[b - 1] - times[a]) * 0.00104) / 2))
    i = np.flatnonzero((pts @ r.T.astype(np.float32) > lim).any(axis=1))
    row, x, seen = project(sat, times, pts[i].astype(np.float64))
    seen &= (row >= a - 6) & (row < b + 6)
    i, y, x = i[seen], row[seen] * 8, x[seen]
    out = []
    if not len(i):
        return out
    cut = np.flatnonzero((np.diff(i) != 1) | (np.diff(line[i]) != 0) | (np.abs(np.diff(x)) > 300) | (np.abs(np.diff(y)) > 300)) + 1
    for s in np.split(np.arange(len(i)), cut):
        if len(s) > 1:
            out.append([int(kind[line[i[s[0]]]])] + np.rint(np.stack([x[s], y[s]], 1) * 10).astype(int).ravel().tolist())
    return [[p[0]] + [v / 10 for v in p[1:]] for p in out]


def northbound(tle, times):
    """The satellite flies north: the picture is upside down (its first line is the southern one)."""
    if not tle or not times:
        return False
    r = frame(_sat(tle), [times[0], times[0] + 10])[0]
    return bool(r[1, 2] > r[0, 2])


def draw_lines(rgb, lines, y0=0):
    """Lines of borders() into the picture, one pixel wide with a dark edge, so they show on clouds too."""
    h, w = rgb.shape[:2]
    for kind, *p in lines:
        q = np.array(p).reshape(-1, 2) - (0, y0)
        n = np.maximum(1, np.ceil(np.abs(np.diff(q, axis=0)).max(axis=1)).astype(int))
        s = np.repeat(np.arange(len(n)), n)
        f = ((np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)) / np.repeat(n, n))[:, None]
        z = np.rint(q[s] * (1 - f) + q[s + 1] * f).astype(int)
        z = z[(z[:, 0] >= 1) & (z[:, 0] < w - 1) & (z[:, 1] >= 1) & (z[:, 1] < h - 1)]
        if len(z):
            rgb[z[:, 1] + 1, z[:, 0] + 1] //= 2
            rgb[z[:, 1], z[:, 0]] = LINE_RGB[kind]
    return rgb


LINE_RGB = ((255, 216, 74), (255, 107, 94))      # coast, state border


def render(pic, view, stretch=True, lines=True, up=True):
    """The whole picture as RGB, with borders, turned north up."""
    n = pic.rows
    rgb = compose(pic, view, stretch, 0, n)
    if lines:
        draw_lines(rgb, borders(pic.tle, pic.t))
    return rgb[::-1, ::-1] if up and northbound(pic.tle, pic.t) else rgb


def save(pic, folder, vfo=""):
    """Writes the pass; returns its name (without extension). With the VFO in it two VFOs that receive the same pass do
    not write over each other."""
    name = time.strftime("meteor-m_%Y%m%d_%H%M%S_", time.gmtime(pic.t[0])) + pic.name.split()[-1]
    vfo = re.sub(r"[^A-Za-z0-9]", "", vfo)[:8]
    if vfo:
        name += "_" + vfo
    os.makedirs(folder, exist_ok=True)
    n, ap = pic.rows, pic.apids()
    meta = {"norad": pic.norad, "name": pic.name, "tle": pic.tle, "freq": pic.freq}
    with pic.lock:
        arr = {f"img{a}": pic.img[a][:n] for a in ap} | {f"have{a}": pic.have[a][:n] for a in ap}
        tmp = os.path.join(folder, name + ".tmp.npz")
        np.savez_compressed(tmp, t=np.array(pic.t), meta=json.dumps(meta), **arr)
    os.replace(tmp, os.path.join(folder, name + ".npz"))
    with open(os.path.join(folder, name + ".png"), "wb") as f:
        f.write(png(render(pic, auto_view(pic))))
    pic.file = name
    return name


def load(path):
    with np.load(path) as z:
        meta = json.loads(str(z["meta"]))
        pic = Picture(meta["norad"], meta["name"], meta["tle"], float(z["t"][0]))
        pic.freq = meta.get("freq")
        pic.t = z["t"].tolist()
        for k in z.files:
            if k.startswith("img"):
                pic.img[int(k[3:])] = z[k]
                pic.have[int(k[3:])] = z["have" + k[3:]]
    pic.file = os.path.splitext(os.path.basename(path))[0]
    return pic


# ---------- the signal ----------

class Ddc:
    """The channel out of the raw band: complex band-pass and decimation in one matrix product; the output is at
    0 Hz +- the rest of the division, which mix() takes away together with the Doppler."""

    def __init__(self, fs, off_hz):
        self.fs, self.off = fs, off_hz
        self.d = max(1, round(fs / OUT_FS))
        self.fs_out = fs / self.d
        n = np.arange(SEG * self.d)
        m = (len(n) - 1) / 2
        h = np.sinc(2 * CUT_HZ / fs * (n - m)) * np.hamming(len(n))
        h = h / h.sum() * np.exp(-2j * np.pi * off_hz / fs * (n - m))
        h = h.reshape(SEG, self.d)
        # interleaved I, Q in, for each segment of the filter the re and im part out
        c = np.zeros((2 * self.d, 2 * SEG), np.float32)
        c[0::2, 0::2], c[1::2, 0::2] = h.real.T, -h.imag.T
        c[0::2, 1::2], c[1::2, 1::2] = h.imag.T, h.real.T
        self.c = c
        self.rest = np.zeros(0, np.float32)       # samples that did not fill a group
        self.hist = np.zeros((SEG - 1, 2 * SEG), np.float32)
        self.n = 0                                # output samples so far
        self.phase = 0.0

    def process(self, iq):
        """Interleaved float32 I, Q -> complex64 at fs_out (still turning by the channel offset)."""
        x = np.concatenate([self.rest, iq]) if len(self.rest) else iq
        m = len(x) // (2 * self.d)
        self.rest = x[m * 2 * self.d:].copy()
        y = np.concatenate([self.hist, x[:m * 2 * self.d].reshape(m, 2 * self.d) @ self.c])
        self.hist = y[-(SEG - 1):].copy()
        out = np.zeros((m, 2), np.float32)
        for s in range(SEG):
            out += y[s:s + m, 2 * s:2 * s + 2]
        return out.view(np.complex64).ravel()

    def mix(self, z, hz0, hz1):
        """Takes away the channel offset and a carrier moving from hz0 to hz1 over this block."""
        n = len(z)
        if not n:
            return z
        k = np.arange(1, n + 1)
        ph = self.phase + 2 * np.pi / self.fs_out * ((self.off + hz0) * k + (hz1 - hz0) * k * k / (2 * n))
        self.phase = float(ph[-1] % (2 * np.pi))
        return (z * np.exp(-1j * ph)).astype(np.complex64)


class Notch:
    """Cuts steady carriers (spurs of power supplies, of the dongle) out of the channel: they stand on one frequency while the
    LRPT spectrum is smooth. Without it the search takes them for the LRPT carrier, and they spoil the symbols."""

    def __init__(self, fs):
        self.w = np.sqrt(np.hanning(NOTCH_N + 1)[:-1]).astype(np.float32)
        self.hop = NOTCH_N // 2
        self.frames_s = fs / self.hop
        self.rest = np.zeros(self.hop, np.complex64)      # input that waits for a whole frame (half a frame is the overlap)
        self.tail = np.zeros(self.hop, np.complex64)      # output of the last frame that waits for the next one
        self.p = None                                     # mean power of the bins

    def process(self, z):
        x = np.concatenate([self.rest, z])
        m = len(x) // self.hop - 1
        if m < 1:
            self.rest = x
            return np.zeros(0, np.complex64)
        self.rest = x[m * self.hop:].copy()
        f = np.stack([x[i * self.hop:i * self.hop + NOTCH_N] for i in range(m)]) * self.w
        f = np.fft.fft(f, axis=1)
        p = np.mean(f.real ** 2 + f.imag ** 2, axis=0)
        a = 1.0 if self.p is None else min(1.0, m / (NOTCH_S * self.frames_s))
        self.p = p if self.p is None else self.p + a * (p - self.p)
        floor = np.repeat(np.median(self.p.reshape(-1, NOTCH_SEG), axis=1), NOTCH_SEG)
        bad = self.p > NOTCH_LIMIT * floor
        f[:, bad | np.roll(bad, 1) | np.roll(bad, -1)] = 0
        y = np.fft.ifft(f, axis=1) * self.w
        out = y[:, :self.hop].copy()
        out[1:] += y[:-1, self.hop:]
        out[0] += self.tail
        self.tail = y[-1, self.hop:].copy()
        return out.ravel().astype(np.complex64)


def to_float(raw):
    if raw.dtype == np.uint8:
        return (raw.astype(np.float32) - 127.5) / 127.5
    return np.asarray(raw, np.complex64).view(np.float32)


def carrier(z, fs, baud=BAUD):
    """(dB over the median, Hz) of the OQPSK within +- ACQ_RANGE_HZ. Its square has two lines, at 2f + and - the symbol rate;
    only a place with both counts, so the carrier of a spur is not taken for it. They show at 5 dB less than decoding needs."""
    n = 1 << 15
    if len(z) < n:
        return 0.0, 0.0
    a = np.clip((np.abs(np.fft.fftfreq(n, 1 / fs)) / baud - 0.2) / 0.6, 0, 1)
    h = np.cos(np.pi / 2 * a).astype(np.float32)                   # the matched filter, RRC 0.6
    w = np.hanning(n).astype(np.float32)
    k = np.arange(-int(2 * ACQ_RANGE_HZ * n / fs), int(2 * ACQ_RANGE_HZ * n / fs) + 1)
    s = round(baud * n / fs)
    up = dn = 0
    for i in range(0, len(z) - n + 1, n // 2):
        y = np.fft.ifft(np.fft.fft(z[i:i + n]) * h)
        p = np.abs(np.fft.fft(y * y * w)) ** 2
        up, dn = up + p[(k + s) % n], dn + p[(k - s) % n]
    q = np.sqrt(up / (np.median(up) or 1) * dn / (np.median(dn) or 1))
    j = int(np.argmax(q))
    return 10 * math.log10(q[j] or 1), float(k[j] * fs / n / 2)


class Lrpt:
    def __init__(self, on_event=None, clock=time.time, folder=None, vfo="", partners=()):
        self.vfo = vfo                            # name of the VFO, for the names of the saved passes
        self.partners = list(partners)            # VFOs with other dongles: their signal of the same pass is added
        self.on_event = on_event or (lambda kind, d: None)
        self._known = {}                          # norad -> (channel Hz, offset Hz) that gave good frames
        self.clock = clock                        # the time of the samples (register(): of the file in the IQ PLAYER)
        self.folder = folder or (lambda: SAVE_DIR)
        self.enabled = False
        self.phase = "off"         # off / waiting (no satellite up) / not tuned / searching / receiving / error
        self.error = None
        self.q = queue.Queue(QUEUE_BLOCKS)
        self.dropped = 0
        self.up = None             # the satellite over the horizon: {"norad", "name", "tle", "sat", "el", "az"}
        self.next = []             # coming passes
        self.pic = None
        self.old = collections.OrderedDict()      # saved passes opened: name -> Picture (the last 2)
        self.stat = None           # last status of lrpt_rx
        self.hz = None             # the channel received
        self.resid = 0.0
        self.key = None            # (fs, centre) of the samples
        self.proc = None
        self.tuner = None
        self.lock = threading.Lock()
        self._next_at = 0.0
        self._tick_at = 0.0
        self._last_emit = 0.0
        self._setup = None
        threading.Thread(target=self._worker, name="lrpt", daemon=True).start()

    # ---------- control ----------

    def configure(self, cfg):
        self.set_enabled(cfg.get("lrpt", False))

    def apply(self, body, cfg):
        """The key "lrpt" of POST /api/set; True when something changed (the caller saves the config)."""
        if "lrpt" not in body:
            return False
        was = self.enabled
        self.set_enabled(bool(body["lrpt"]))
        cfg["lrpt"] = self.enabled
        if self.enabled and not was and self.tuner:
            self.tuner()
        return True

    def set_enabled(self, on):
        self.enabled = bool(on)
        self.error = None
        self._next_at = self._tick_at = 0.0
        self.phase = "waiting" if self.enabled else "off"
        self._emit(True)

    def status(self):
        """The fields of this decoder in the VFO state."""
        return {"lrpt": self.enabled}

    def shutdown(self):
        """The server stops: the picture received so far is saved."""
        self.enabled = False
        self._stop()
        self._finish()

    # ---------- the receiver thread ----------

    def feed_raw(self, raw, fs, center_hz):
        """A raw block of the dongle (uint8 interleaved I/Q of RTL, or complex64); never blocks the receiver."""
        if not self.enabled:
            return
        self.key = (float(fs), float(center_hz))
        if self.up is None:                       # nothing over the horizon: nothing to do
            return
        try:
            self.q.put_nowait((raw, float(fs), float(center_hz), self.clock()))
        except queue.Full:
            self.dropped += 1

    # ---------- the worker ----------

    def _worker(self):
        while True:
            try:
                item = self.q.get(timeout=0.5)
            except queue.Empty:
                item = None
            try:
                self._tick()
                if item is not None and self.enabled and self.up is not None:
                    self._block(*item)
            except Exception as e:                 # the thread must live; the page shows why
                self.error, self.phase = f"{type(e).__name__}: {e}", "error"
                self._stop()
                self._emit(True)
                time.sleep(1)

    def _tick(self):
        now = time.monotonic()
        if now - self._tick_at < TICK_S:
            return
        self._tick_at = now
        if not self.enabled:
            if self.proc is not None:
                self._stop()
            if self.pic is not None and not self.pic.file:
                self._finish()
            self.up = None
            return
        t = self.clock()
        self._satellite(t)
        if self.up is None:
            if self.proc is not None:
                self._stop()
            self.phase = "waiting"
            if self.pic is not None and not self.pic.file:
                self._finish()
        elif not self._channels():
            self.phase = "not tuned"
        elif self.phase in ("waiting", "not tuned", "error"):
            self.phase, self.error = "searching", None
        if self.pic is not None and not self.pic.file and now - self.pic.touched > PASS_GAP_S:
            self._finish()
        self._emit()

    def _satellite(self, t):
        import sattrack
        s = self._setup = sattrack.load_setup()
        sats = sattrack.satellites()
        best = None
        for norad, name in SATS.items():
            if norad not in sats:
                continue
            lk = sattrack.look(sats[norad]["sat"], np.array([t]), s)
            el = float(lk["el"][0])
            if el > 0 and (best is None or el > best["el"]):
                best = {"norad": norad, "name": name, "sat": sats[norad]["sat"], "el": round(el, 1), "az": round(float(lk["az"][0]), 1)}
        if (best or {}).get("norad") != (self.up or {}).get("norad"):
            self._stop()
        self.up = best
        if time.monotonic() >= self._next_at:
            self._next_at = time.monotonic() + 300
            out = []
            for norad, name in SATS.items():
                if norad in sats:
                    out += [dict(aos=p["aos"], los=p["los"], el=p["max_el"], name=name)
                            for p in sattrack.find_passes(sats[norad]["sat"], t, 24, dict(s, min_el=10))]
            self.next = sorted(out, key=lambda p: p["aos"])[:6]

    def _channels(self):
        """The LRPT channels inside the band of the VFO."""
        if not self.key:
            return []
        fs, center = self.key
        return [f for f in CHANNELS_HZ if abs(f - center) + HALF_BW_HZ < 0.48 * fs]

    def _doppler(self, t):
        import sattrack
        rate = sattrack.look(self.up["sat"], np.array([t]), self._setup)["rate"][0]
        return -float(rate) / sattrack.C_KM_S

    def _block(self, raw, fs, center, t):
        """One raw block: to lrpt_rx when the carrier is known, otherwise kept for the search."""
        if getattr(self, "_run_key", None) != (fs, center):
            self._stop()
            self._run_key = (fs, center)
        n = len(raw) // 2 if raw.dtype == np.uint8 else len(raw)
        t0 = t - n / fs
        if self.proc is None:
            blocks = self._collect(raw, n, t0, fs)
            if blocks:
                self._search(blocks, fs, center)
            return
        d0, d1 = self._doppler(t0), self._doppler(t)
        z = self._ddc.mix(self._notch.process(self._ddc.process(to_float(raw))), d0 * self.hz + self.resid, d1 * self.hz + self.resid)
        if not len(z):
            return
        if self.stat and self.stat["locked"] and time.monotonic() - self._frames_at < FRAMES_S:
            self._acq, self._acq_z, self._acq_n, self.watch = [], [], 0, {}
        else:                                      # perhaps the wrong channel: both are measured
            self._acq_z.append(z)
            zs = self._acq_z
            blocks = self._collect(raw, n, t0, fs)
            if blocks and self._search(blocks, fs, center, np.concatenate(zs)):
                return                             # the new lrpt_rx starts after this block
        rms = float(np.sqrt(np.mean(np.abs(z) ** 2))) or 1e-6
        self._rms = rms if self._rms is None else self._rms + 0.1 * (rms - self._rms)
        out = np.clip(np.rint(z.view(np.float32) * (RMS / self._rms)), -32000, 32000).astype(np.int16)
        try:
            self.proc.stdin.write(out.tobytes())
            self.proc.stdin.flush()
        except OSError:
            self._stop()
            raise RuntimeError("lrpt_rx2.exe stopped")
        if time.monotonic() - self._good_at > NO_SIGNAL_S:        # the carrier was wrong or the signal is gone
            self._stop()

    def _collect(self, raw, n, t0, fs):
        """Keeps the blocks for a measurement; the blocks of ACQ_S when they are together and the next one is due."""
        self._acq.append((raw, t0))
        self._acq_n += n
        if self._acq_n < ACQ_S * fs:
            return None
        blocks, self._acq, self._acq_z, self._acq_n = self._acq, [], [], 0
        if time.monotonic() - self._acq_at < ACQ_EVERY_S:
            return None
        self._acq_at = time.monotonic()
        return blocks

    def _measure(self, raw, mid, fs, center, z_now):
        """self.watch: channel Hz -> (dB, offset Hz, is it 80 kBd). z_now: the channel received now, already filtered."""
        out = {}
        for hz in self._channels():
            if z_now is not None and hz == self.hz:
                z, fz, f0 = z_now, self._ddc.fs_out, self.resid
            else:
                ddc = Ddc(fs, hz - center)
                dop = self._doppler(mid) * hz
                z, fz, f0 = ddc.mix(Notch(ddc.fs_out).process(ddc.process(raw)), dop, dop)[NOTCH_N:], ddc.fs_out, 0.0
            db, f = carrier(z, fz)
            fast = False
            if db >= ACQ_DB:                       # one line of an 80 kBd signal shows here too, with half of the dB
                db80, f80 = carrier(z, fz, BAUD_80K)
                if db80 >= SURE_DB and db80 > 1.5 * db:
                    db, f, fast = db80, f80, True
            out[hz] = (db, f0 + f, fast)
        return out

    def _search(self, blocks, fs, center, z_now=None):
        """The carrier on the channels of the band; found: starts lrpt_rx on it. While lrpt_rx runs without frames (z_now) only
        a better signal on the other channel does. True: lrpt_rx was started or stopped."""
        raw = np.concatenate([to_float(b) for b, _ in blocks])
        mid = blocks[0][1] + len(raw) / 4 / fs
        last, watch = self.watch, self._measure(raw, mid, fs, center, z_now)
        best = max(((db, f, hz) for hz, (db, f, fast) in watch.items() if not fast), default=(0.0, 0.0, None))
        if any(fast for _, _, fast in watch.values()) and best[0] < ACQ_DB:
            self._stop()
            self.phase, self.watch = "80k", watch
            return True
        if z_now is not None:
            was = last.get(best[2])
            now = watch[self.hz][0] if self.hz in watch else 0.0
            if best[2] == self.hz or best[0] < max(ACQ_DB, now + BETTER_DB) or best[0] < SURE_DB and not (
                    was and was[0] >= ACQ_DB and not was[2] and abs(was[1] - best[1]) < SAME_HZ):
                self.watch = watch
                return False
            self._stop()
        self.watch = watch
        self.line_db = round(best[0], 1)
        if best[0] < ACQ_DB:                                       # the offset of this satellite and this dongle hardly moves
            known = self._known.get(self.up["norad"])
            if not known or known[0] not in self._channels():
                self.phase = "searching"
                return False
            best = (best[0], known[1], known[0])
        if not os.path.isfile(EXE):
            raise RuntimeError("lib\\lrpt\\lrpt_rx2.exe is missing (installer/build_lrpt.sh)")
        self.hz, self.resid = best[2], best[1]
        self._ddc = Ddc(fs, self.hz - center)
        self._notch = Notch(self._ddc.fs_out)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        args = [EXE, repr(float(self._ddc.fs_out))]
        if self.vfo:                               # the receivers of the VFOs add up their signals (shared memory, lrpt_rx.c)
            args += ["-n", self.vfo, "-t", f"{blocks[0][1] + len(raw) / 2 / fs:.3f}"]
            for name in self.partners:
                args += ["-p", name]
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
        self._rms, self._good_at, self._frames_at = None, time.monotonic(), 0.0
        self.phase = "receiving"
        threading.Thread(target=self._reader, args=(self.proc, dict(self.up)), name="lrpt-rx", daemon=True).start()
        return True

    def _stop(self):
        proc, self.proc = self.proc, None
        self._acq, self._acq_z, self._acq_n, self._acq_at, self.watch = [], [], 0, 0.0, {}
        self.stat, self.hz, self.line_db = None, None, None
        if self.phase == "receiving":
            self.phase = "searching"
        if proc is not None:
            try:
                proc.stdin.close()                 # it ends by itself after the samples it has
                proc.wait(2)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()

    proc = None
    phase = "off"
    _acq, _acq_z, _acq_n, _acq_at, _frames_at = [], [], 0, 0.0, 0.0
    watch = {}                 # the last measurement of the channels (_measure)
    line_db = None

    # ---------- the output of lrpt_rx ----------

    def _reader(self, proc, up):
        f = proc.stdout
        good = 0
        while True:
            head = f.read(8)
            if len(head) < 8 or head[:2] != b"LR":
                return
            body = f.read(struct.unpack("<I", head[4:])[0])
            if head[2:3] == b"S":
                hz, locked, rs, snr, ok, bad, nr = struct.unpack("<fiifIIi", body[:28])
                if proc is not self.proc:
                    continue
                if ok > good or locked:
                    self._good_at = time.monotonic()
                if ok > good:
                    self._frames_at = time.monotonic()
                    self._known[up["norad"]] = (self.hz, self.resid + hz)
                good = ok
                self.stat = {"hz": round(hz), "locked": bool(locked), "rs": rs, "good": ok, "bad": bad,
                             "snr": round(snr, 1) if locked and math.isfinite(snr) else None, "vfos": nr,
                             "sym": np.frombuffer(body, np.int8, offset=28).tolist()}
            elif head[2:3] == b"P":
                apid, _, block, _, ms = struct.unpack("<HHHHI", body[:12])
                self._strip(up, apid, block, ms, np.frombuffer(body, np.uint8, offset=12).reshape(14, 8, 8))

    def _strip(self, up, apid, block, ms, px):
        with self.lock:
            t = self.clock()
            pic = self.pic
            if pic is None or pic.norad != up["norad"] or pic.file or pic.rows and abs(t - pic.t[-1]) > PASS_GAP_S:
                self._finish()
                pic = self.pic = Picture(up["norad"], up["name"], tle_lines(up["norad"]), t)
            pic.freq = self.hz or pic.freq
            pic.add(apid, block, ms, px, t)

    def _finish(self):
        """The picture is complete: saved (once)."""
        pic = self.pic
        if pic is None or pic.file:
            return
        if pic.rows < MIN_ROWS:
            self.pic = None
            return
        try:
            save(pic, self.folder(), self.vfo)
        except OSError as e:
            pic.file = "-"
            self.error = f"not saved: {e}"
        self._emit(True)

    # ---------- the state ----------

    def saved(self):
        try:
            names = sorted((n[:-4] for n in os.listdir(self.folder()) if n.endswith(".npz")), reverse=True)
        except OSError:
            return []
        return [n for n in names if SAVE_RE.match(n)]

    def picture(self, name):
        """"live" or the name of a saved pass -> Picture or None."""
        if name in ("", "live", None):
            return self.pic
        if self.pic is not None and self.pic.file == name:
            return self.pic
        if not SAVE_RE.match(name):
            return None
        with self.lock:
            if name not in self.old:
                path = os.path.join(self.folder(), name + ".npz")
                if not os.path.isfile(path):
                    return None
                self.old[name] = load(path)
                while len(self.old) > 2:
                    self.old.popitem(last=False)
            self.old.move_to_end(name)
            return self.old[name]

    def delete(self, name):
        if not SAVE_RE.match(name):
            return False
        with self.lock:
            self.old.pop(name, None)
            if self.pic is not None and self.pic.file == name:
                self.pic = None
        for ext in (".npz", ".png"):
            try:
                os.remove(os.path.join(self.folder(), name + ext))
            except FileNotFoundError:
                pass
        return True

    def info(self):
        up, st, watch, band = self.up, self.stat, self.watch, self._channels()
        return {"enabled": self.enabled, "phase": self.phase, "error": self.error, "dropped": self.dropped,
                "sat": {k: up[k] for k in ("norad", "name", "el", "az")} if up else None,
                "hz": self.hz, "resid": round(self.resid) if self.hz else None, "line_db": self.line_db,
                "watch": [{"hz": hz, "band": hz in band, "db": round(watch[hz][0], 1) if hz in watch else None,
                           "fast": hz in watch and watch[hz][2]} for hz in CHANNELS_HZ],
                "stat": st, "next": self.next, "now": self.clock(), "pic": pic_info(self.pic) if self.pic else None}

    def _emit(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_emit < EMIT_S * 0.9:
            return
        self._last_emit = now
        self.on_event("lrpt", self.info())


def pic_info(pic):
    v = views(pic)
    return {"name": pic.name, "file": pic.file, "rows": pic.rows, "t0": pic.t[0] if pic.t else None,
            "t1": pic.t[-1] if pic.t else None, "north": northbound(pic.tle, pic.t), "freq": pic.freq,
            "ch": [APID_CH[a] for a in pic.apids()], "views": [[k, VIEWS[k][0]] for k in v],
            "auto": auto_view(pic) if v else "", "missing": round(pic.missing(), 4)}


def tle_lines(norad):
    """The two lines of the orbital elements of a satellite, None without them."""
    import sattrack
    try:
        with open(sattrack.TLE_PATH, encoding="ascii", errors="replace") as f:
            e = sattrack.parse_tle(f.read()).get(norad)
    except OSError:
        return None
    return [e[1], e[2]] if e else None


def register(app, lrpt, receiver):
    """/api/lrpt: the state; /rows: lines of a view; /borders: the lines over it; /png; /saved: the finished passes.
    Switching METEOR-M on tunes the VFO to 137.5 MHz when a channel is not inside its band and both would be there."""
    from flask import Response, jsonify, request

    def clock():
        """Samples of a file in the IQ PLAYER have the time of the recording (…_YYYYMMDD_HHMMSSZ… in its name)."""
        p = receiver.player
        if p is None:
            return time.time()
        m = re.search(r"(\d{8}_\d{6})Z", os.path.basename(p.path))
        if not m:
            return time.time()
        import calendar
        return calendar.timegm(time.strptime(m[1], "%Y%m%d_%H%M%S")) + p.pos / p.fs_in

    def tune():
        cfg = receiver.cfg
        fs, center = receiver.fs or 2.048e6, cfg.get("center_hz", 0)
        n, n_mid = (sum(abs(f - c) + HALF_BW_HZ < 0.48 * fs for f in CHANNELS_HZ) for c in (center, TUNE_CENTER_HZ))
        if receiver.player is not None or n and n >= n_mid:
            return

        def go():
            with app.test_client() as c:
                c.post("/api/set", json={"center_hz": TUNE_CENTER_HZ, "tune_hz": CHANNELS_HZ[0]})
        threading.Thread(target=go, daemon=True).start()       # not inside the request that switched it on

    lrpt.clock, lrpt.tuner = clock, tune

    def args():
        pic = lrpt.picture(request.args.get("pic"))
        if pic is None or not pic.rows:
            return None, "", False
        view = request.args.get("view", "")
        return pic, view if view in views(pic) else auto_view(pic), request.args.get("stretch", "1") != "0"

    @app.route("/api/lrpt")
    def api_lrpt():
        return jsonify(lrpt.info())

    @app.route("/api/lrpt/rows")
    def api_lrpt_rows():
        """RGB lines of the rows from "from" on; X-Rows: from, to, X-Key: changes when older rows look different now."""
        pic, view, stretch = args()
        if pic is None or not view:
            return "", 204
        key = f"{view}/{stretch_key(pic, view, stretch)}"
        a = max(0, request.args.get("from", 0, int))
        if request.args.get("key", key) != key:
            a = 0
        b = min(pic.rows, a + MAX_BODY_ROWS)
        if b <= a:
            return "", 204
        return Response(compose(pic, view, stretch, a, b).tobytes(), mimetype="application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Rows": f"{a},{b},{pic.rows}", "X-Key": key})

    @app.route("/api/lrpt/borders")
    def api_lrpt_borders():
        pic, _, _ = args()
        if pic is None:
            return jsonify(lines=[], to=0)
        a, b = max(0, request.args.get("from", 0, int)), pic.rows
        qth = None
        if pic.tle:
            import sattrack
            s = sattrack.load_setup()
            row, x, seen = project(_sat(pic.tle), pic.t, ecef(np.array([s["lat"]]), np.array([s["lon"]])))
            if seen[0] and 0 <= row[0] < b and 0 <= x[0] < WIDTH:
                qth = [round(float(x[0]), 1), round(float(row[0]) * 8, 1)]
        return jsonify(lines=borders(pic.tle, pic.t, a, b), to=b, qth=qth)

    @app.route("/api/lrpt/mesh")
    def api_lrpt_mesh():
        """The picture on the globe (static/lrptglobe.js), from the row "from" (a multiple of MESH_ROWS) on, little endian:
        int32 from, to, mesh rows, mesh columns, MESH_ROWS, MESH_PX; float32 lat, lon of the station, height of the
        satellite (km); float32 mesh(); uint8 cover()."""
        pic, view, _ = args()
        if pic is None or not view or not pic.tle:
            return "", 204
        import sattrack
        a, b = max(0, request.args.get("from", 0, int)) // MESH_ROWS * MESH_ROWS, pic.rows
        if b <= a:
            return "", 204
        m, s = mesh(pic.tle, pic.t[:b], a, b), sattrack.load_setup()
        km = float(np.linalg.norm(frame(_sat(pic.tle), [pic.t[b - 1]])[0][0])) - 6371
        return Response(np.array([a, b, m.shape[0], m.shape[1], MESH_ROWS, MESH_PX], "<i4").tobytes() +
                        np.array([s["lat"], s["lon"], km], "<f4").tobytes() + m.astype("<f4").tobytes() +
                        cover(pic, view, a, b).astype(np.uint8).tobytes(),
                        mimetype="application/octet-stream", headers={"Cache-Control": "no-store"})

    @app.route("/api/lrpt/png")
    def api_lrpt_png():
        pic, view, stretch = args()
        if pic is None or not view:
            return "", 404
        name = pic.file if pic.file not in ("", "-") else "meteor-m"
        return Response(png(render(pic, view, stretch, request.args.get("borders", "1") != "0")), mimetype="image/png",
                        headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{name}_{view}.png"'})

    @app.route("/api/lrpt/saved", methods=["GET", "POST"])
    def api_lrpt_saved():
        if request.method == "POST":
            name = (request.get_json(force=True) or {}).get("delete", "")
            if not lrpt.delete(str(name)):
                return jsonify(error="no such picture"), 400
        return jsonify(saved=lrpt.saved())

    @app.route("/api/lrpt/pic")
    def api_lrpt_pic():
        pic = lrpt.picture(request.args.get("pic"))
        return jsonify(pic_info(pic) if pic is not None and pic.rows else {})
