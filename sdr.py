"""RTL-SDR (via librtlsdr and ctypes), LimeSDR (lime.py) or Airspy R2 (airspy.py) and DSP for RADIMCOM
(HF via upconverter, VHF/UHF direct).

Chain: IQ samples -> shift to the tuned frequency (NCO) -> polyphase FIR and decimation /64
-> channel filter by mode (AM/FM/LSB/USB) -> demodulation -> AGC -> 16-bit audio.
The waterfall line is computed from the same samples.
"""
import ctypes
import os
import queue
import threading
import time

import numpy as np
import scipy.fft as scipy_fft
from scipy.ndimage import uniform_filter1d
from scipy.signal import lfilter as _lfilter
from collections import deque

import audiofx
import multiwatch
import nrx
import wfcomp
import alclink
import audiolat
from autotune import AutoTune
from gainctl import (SAGC_PARAMS, SAGC_SETTLE, SmartAgc, Target, analyse, kind_for, sagc_params,  # noqa: F401
                     warning)
from scanner import Scanner
from tonesq import CTCSS_DEFAULT_HZ, DCS_DEFAULT, TONE_HPF_HZ, ToneSquelch

BASE = os.path.dirname(os.path.abspath(__file__))
LIB_DIR = os.path.join(BASE, "lib")

DECIM = 64            # input rate / DECIM = channel and audio rate
READ_SAMPLES = 131072  # samples per read (~85 ms at 1.536 MS/s)
WIDE_EDGE = 0.1        # wide noise: this part of the band at each edge is left out (the roll-off of the SDR's filter)
WIDE_DC = 0.005        # ... and this part around the centre (what is left of the DC spike)
WF_BINS = 2048        # points in the waterfall line sent to the browser (about the width of the window, as SDR#)
WF_FFT = 32768        # fine FFT (47 Hz/point at 1.536 MS/s); the zoom takes a section of it
UPSAMPLED_KEEP = 0.85 # an upsampled band (a narrow SpyServer): the part of it shown, the filter skirts beyond are filled
# SpyServer FFT (Full IQ off): own dB (WF_FFT bins) = byte x range / 255 + this, until it is matched to the narrow I/Q
# (measured on an Airspy HF+ server at FFT_DB_OFFSET -40 and 23 Hz bins: noise byte ~79 = -90 dB)
SPY_FFT_CAL = -137.0
WF_SEGMENTS = READ_SAMPLES // WF_FFT   # = waterfall rows per block: one row per FFT, not their average (as SDR#)
# Zoom presets (the zoom bar's cells and − / +); any zoom from 1 to ZOOM_MAX is valid (the wheel zooms smoothly).
# At 16× the section has exactly WF_BINS points of the fine FFT.
ZOOMS = (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)
ZOOM_MAX = ZOOMS[-1]
WF_FFT2 = 2 * WF_FFT  # above 16×: a finer FFT (23 Hz/point at 1.536 MS/s, 3 segments with 50 % overlap), only when needed
# Deep zoom: when the section fits in the channel (input / DECIM, centred on the tuned frequency), its rows come from an
# FFT of the channel instead of the whole band: WF_DEEP points of it are ~3 Hz each (8192 at 24 kS/s: a 0.34 s window,
# the limit of a fine point is physics: B Hz needs 1 / B s of signal). Only while zoomed in that far.
WF_DEEP = 8192
DEEP_FILL = 0.75      # the section's half width may be at most this part of the channel filter's cutoff (flat there)
# H_k (harmonic numbers): the mean of the strongest of k noise points is H_k × the mean noise (exponential power)
_HARM = np.concatenate(([1.0], np.cumsum(1.0 / np.arange(1, 4097)))).astype(np.float32)


def zoom_of(cfg):
    """The zoom of a VFO's config as a number in [1, ZOOM_MAX] (an old config holds whole numbers)."""
    try:
        z = float(cfg.get("zoom", 1))
    except (TypeError, ValueError):
        return 1.0
    return min(float(ZOOM_MAX), max(1.0, z)) if z == z else 1.0


def wf_squeeze(p, n=WF_BINS):
    """(rows, m) power -> (rows, n) power, the waterfall line's points.

    m > n: each point is max(mean, strongest / H_k) of its k bins: on noise the strongest of k bins over H_k averages the
    mean (the floor stays where it was, +0.4 dB), while a carrier in one bin is no longer diluted k times (at 1×, 16 bins a
    point: +6 dB over the mean). A flat level (a filled band edge, repeated server points) keeps its mean.
    m < n: the nearest bin, repeated (a section with fewer points than the line)."""
    m = p.shape[1]
    if m == n:
        return p
    if m < n:
        return p[:, (np.arange(n) * m) // n]
    edges = (np.arange(n) * m) // n
    cnt = np.diff(np.append(edges, m))
    mean = np.add.reduceat(p, edges, axis=1) / cnt.astype(np.float32)
    peak = np.maximum.reduceat(p, edges, axis=1) / _HARM[np.minimum(cnt, len(_HARM) - 1)]
    return np.maximum(mean, peak)
WF_DB_MIN = -130.0
WF_DB_STEP = 0.5
MODES = ("AM", "FM", "WFM", "LSB", "USB", "CW", "DSD", "DRM", "FREEDV")
TNF_MODES = ("AM", "LSB", "USB", "CW")      # the tracking notches act only in these (static/app.js renderAudioFx)
DSD_MODE = "DSD"       # digital voice (dsd.py): FM discriminator to the decoder, its voice to the audio output
DSD_BW = 12500.0       # channel width of the DSD mode; fixed, 12.5 kHz covers the protocols it decodes
# FILTER of the DSD tab: the filter before the discriminator can be narrower than the channel (DMR occupies about
# ±4.5 kHz: less noise into the decoder on a weak signal); the scale of the discriminator stays that of DSD_BW
DSD_FILTERS = (12500.0, 11000.0, 10000.0, 9000.0, 8000.0)
DRM_MODE = "DRM"       # digital broadcasting (drm.py): the channel baseband to Dream, its audio to the output
DRM_BW = 10000.0       # channel width of the DRM mode; fixed (S-meter, the channel on the waterfall)
FREEDV_MODE = "FREEDV"   # ham digital voice (freedv.py): the channel baseband to freedv_rx, its voice to the output
FREEDV_BW = 2700.0       # the channel of USB, fixed (S-meter, the channel on the waterfall)
UPCONV_MAX_HZ = 30e6   # in auto mode only HF (below 30 MHz) goes through the upconverter
TUNER_MIN_HZ = 24e6    # R820T tuner range without a converter
V4_MIN_HZ = 0.5e6      # RTL-SDR Blog V4: HF direct (its driver switches on the built-in upconverter below 28.8 MHz)
TUNER_MAX_HZ = 1766e6
# Tuning range by device type (driver in vfos.json / config).
# LimeSDR Mini officially starts at 10 MHz; lower (via the NCO) it receives weaker, but usable.
TUNER_LIMITS = {"rtl": (TUNER_MIN_HZ, TUNER_MAX_HZ), "rtltcp": (TUNER_MIN_HZ, TUNER_MAX_HZ), "lime": (1e6, 3500e6), "airspy": (24e6, 1750e6)}
TUNER_LIMITS["spyserver"] = (0.0, 1800e6)     # SpyServer: the opened device tells its own range (spyserver.py)
TUNER_LIMITS["none"] = TUNER_LIMITS["rtl"]        # no SDR assigned yet (paths.no_source_setup): as an RTL-SDR
SSB_LOW_CUT = 300.0   # Hz, lower edge of the SSB passband
CW_PITCH = 700.0      # Hz, tone pitch of a CW signal tuned exactly to the frequency
SQUELCH_OFF = -120.0  # dBFS, squelch at this level and below is off
SQUELCH_HANG_S = 0.02  # s, how long the squelch stays open after the signal drops
FM_NARROW_MAX = 18000.0   # FM up to this width in the narrow channel (input / DECIM), wider via WideFm (up to 50 kHz)
SQUELCH_SUB = 8      # the squelch decides 8× per block (~8 ms) so it does not cut off the start of a transmission
BAND_EDGE = 0.95      # chained VFO: usable part of the shared band (the edges are cut by the dongle filter)
ASQ_WINDOW_S = 15.0   # s, auto squelch: second estimate = ASQ_PCT percentile of the channel power over this time
ASQ_PCT = 10          # percentile, for the channel power over time and for the spectrum points
ASQ_SPAN = 0.7        # part of the dongle band (around its centre) whose spectrum gives the noise density
ASQ_SMOOTH = 0.2      # EMA of the spectral noise estimate per block
ASQ_DEFAULT_DB = 6.0  # dB, auto squelch opens this much above the noise floor
ASQ_MIN_DB, ASQ_MAX_DB = 2.0, 30.0
SQUELCH_MODES = ("AM", "FM", "WFM")   # each mode has its own level (airband AM differs from broadcast)
_w = np.hanning(WF_FFT)
ASQ_WIN_K = float(_w.sum() ** 2 / (_w ** 2).sum())   # Hann: waterfall point power (sine-normalised) -> noise power per point
# a low percentile of the spectrum points (each an average of WF_SEGMENTS FFTs) lies this many dB under the mean noise
ASQ_PCT_BIAS_DB = float(-10 * np.log10(np.percentile(
    np.random.default_rng(0).exponential(size=(WF_SEGMENTS, 50000)).mean(axis=0), ASQ_PCT)))
del _w
NOTCH_MODES = ("AM", "LSB", "USB")    # automatic notch (in CW it would cut out the signal itself)
NOTCH_DB_DEFAULT, NOTCH_DB_MIN, NOTCH_DB_MAX = 15.0, 6.0, 30.0       # NF level: a tone this far above its neighbourhood
NOTCH_TAU_DEFAULT_S, NOTCH_TAU_MIN_S, NOTCH_TAU_MAX_S = 1.0, 0.3, 3.0  # NF response: power averaged over this time
AGC_MODES = ("AM", "LSB", "USB", "CW")  # audio AGC (ALC); FM and WFM have a constant level from the demodulator
AGC_TARGET = 0.3                        # target audio peak with AGC
AGC_BLOCK = 120                         # samples, the ALC block (2.5 ms at 48 kHz)
# EXP (expander of DNR): turns the audio down between words, where it is near the noise floor; speech stays at full level.
EXP_DEPTH_DEFAULT_DB = 12.0             # how much the noise between words is turned down
EXP_DEPTH_MIN_DB, EXP_DEPTH_MAX_DB = 3.0, 30.0
EXP_SENS_DEFAULT = 5.0                  # sensitivity of the voice detector, 1 (only clear speech) … 10 (weak speech)
EXP_SENS_MIN, EXP_SENS_MAX = 1.0, 10.0
EXP_FRAC_MAX, EXP_FRAC_MIN = 0.25, 0.04 # fraction of standing-out bins that opens it at sensitivity 1 … 10 (5: ~0.11)
EXP_BIN_DB = 10.0                       # a bin stands out this much over its noise floor (pure HF noise: ≤ 5 % of bins)
EXP_FRAME_S = 0.016                     # detector FFT frame (hop: half of it)
EXP_BAND_HZ = (250.0, 3000.0)           # bins looked at (within the passband)
EXP_SMOOTH = 0.6                        # bin power smoothing per hop
EXP_NF_UP_DB_S, EXP_NF_DOWN_DB_S = 5.0, 30.0   # per-bin noise floor: rises / falls at most this fast
EXP_HOLD_S = 0.1                        # stays open this long after the last speech frame (bridges the gaps in a word)
EXP_HOLD_MIN_MS, EXP_HOLD_MAX_MS = 20, 1000   # manual hold range (AUTO off)
EXP_RELEASE_S = 0.08                    # then closes to the full depth in this time
# EXP AUTO: the expander sets itself from its own statistics, so it neither chops speech nor opens on noise.
EXP_AUTO_SENS = (2.0, 9.0)              # range of the automatic sensitivity
EXP_AUTO_FALSE_STEP = 0.5               # an opening with at most 2 speech frames (a noise blip): sensitivity down
EXP_AUTO_WEAK_N = 5                     # this many near-threshold frames while closed (weak speech missed) …
EXP_AUTO_WEAK_STEP = 0.3                # … sensitivity up
EXP_CHOP_S = 0.3                        # a reopening this soon after closing, after speech this long, is a chop …
EXP_AUTO_HOLD = (0.18, 0.35, 0.22)      # … the hold grows 50 ms (min, max, start); 3 s without a chop it shrinks 10 ms
EXP_AUTO_HOLD_STEP = 0.05
EXP_AUTO_DEPTH = (8.0, 18.0, 1.0)       # depth = the measured speech-to-noise ratio, within 8 … 18 dB
EXP_AUTO_WIN_S = 6.0                    # the speech and noise powers of the last this many seconds give the SNR,
EXP_AUTO_MIN_FRAMES = 20                # at least this many of each (~0.2 s), every EXP_AUTO_UPDATE_S
EXP_AUTO_UPDATE_S = 0.2
# FAST (NTH › EXP › FAST): for weak signals – opens sooner and does not drop in the middle of a word:
EXP_FAST_SMOOTH = 0.35                  # less smoothing of the bin powers: a syllable stands out one hop sooner
EXP_FAST_KEEP = 3.0                     # stays open while over 1/3 of the threshold (normally 1/2)
EXP_FAST_HOLD_MIN_S = 0.25              # hold at least this
EXP_FAST_RELEASE_S = 0.15               # closes slower (normally EXP_RELEASE_S)
# ALC (SETTINGS › AUDIO › ALC): after a peak the gain holds this long, then rises with this time constant (ms);
# SLOW / FAST (default SLOW); FAST also while NTH › EXP › FAST is on (weak speech loud again sooner, the expander turns the lifted noise down)
ALC_HANG_MS, ALC_DECAY_MS = 600, 1000
ALC_FAST_HANG_MS, ALC_FAST_DECAY_MS = 400, 100
ALC_HANG_MIN_MS, ALC_HANG_MAX_MS = 0, 2000
ALC_DECAY_MIN_MS, ALC_DECAY_MAX_MS = 100, 5000
# Clicks and QRN crashes: a peak ALC_IMPULSE_DB over the level that is down again (under ALC_IMPULSE_END_DB, the
# channel filter rings ~8 ms after it) within ALC_IMPULSE_MS turns the gain down only while it lasts; then the level and
# the hold go back to where they were (no hold after every crash). A syllable is longer.
ALC_IMPULSE_MS, ALC_IMPULSE_DB, ALC_IMPULSE_END_DB = 15.0, 6.0, 1.5
# ALC+ (SETTINGS › AUDIO › ALC, default on): follows QSB. AM: the carrier, low-passed at ALCP_AM_HZ, against its level
# over ALCP_AM_SLOW_S puts a fade back at once (at most ALCP_AM_MAX_DB), and is the DC too. SSB / CW: while the peak
# of the last ALCP_WIN_MS stays ALCP_SNR_DB over the gain ceiling of the noise, a lower level is a fade, not a pause:
# the level comes down to that peak with ALCP_RISE_MS, without the hold; in a pause the hold works as without ALC+.
ALCP_AM_HZ, ALCP_AM_SLOW_S, ALCP_AM_MAX_DB = 10.0, 3.0, 15.0
ALCP_WIN_MS, ALCP_RISE_MS, ALCP_SNR_DB = 300.0, 150.0, 6.0
ALCP_MODES = ("LSB", "USB", "CW")
# Gain ceiling: the gain rises at most until the noise floor (minimum block RMS of the last ALC_NF_SEGS ×
# ALC_NF_SEG_S, its block peaks ~ALC_NF_CREST × the RMS) is ALC_NOISE_DB under the target, so the noise between overs
# does not come up to the speech level (pumping).
ALC_NOISE_DB = 6.0                      # 8–10 dB already held weak speech (SNR 6 dB) down in the bench
ALC_NF_SEG_S, ALC_NF_SEGS = 0.25, 8
ALC_NF_CREST = 3.0
ALC_NF_SMOOTH = 0.12                    # block power smoothing of the noise floor (~8 blocks)
ALC_NF_NOISE_CREST = 1.8                # a quietest part with a lower crest factor is a steady tone, not the noise
# … and the audio is delayed by one hop (~8 ms), so the opening comes before the syllable (look-ahead)
EXP_AUTO_FAST_S = 3.0                  # after a retune / new mode: double steps, the depth taken at once, …
EXP_AUTO_FAST_NF_UP_DB_S = 20.0         # … and the noise floor of each bin rises this fast (a noisier band)
# LIM (soft limiter): instead of the hard clip at ±1 a soft knee; with ALC the level is also driven by LIM_DRIVE,
# the AGC overshoots (attack, smoothed gain) are rounded off instead of cut.
LIM_DRIVE = 1.6                         # +4 dB
LIM_KNEE, LIM_CEIL = 0.5, 0.95


def soft_limit(x, knee=LIM_KNEE, ceil=LIM_CEIL):
    """Linear up to the knee, above it a tanh curve that never exceeds ceil."""
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    y = x.copy()
    r = ceil - knee
    y[over] = np.sign(x[over]) * (knee + r * np.tanh((a[over] - knee) / r))
    return y
READ_CB = ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_void_p)


class ResetRequested(Exception):
    """The user wants to close and reopen the dongle."""


_lib = None


def load_lib():
    global _lib
    if _lib is None:
        os.add_dll_directory(LIB_DIR)
        lib = ctypes.CDLL(os.path.join(LIB_DIR, "librtlsdr.dll"))
        lib.rtlsdr_get_device_count.restype = ctypes.c_uint32
        lib.rtlsdr_get_device_name.restype = ctypes.c_char_p
        lib.rtlsdr_get_device_name.argtypes = [ctypes.c_uint32]
        lib.rtlsdr_get_device_usb_strings.argtypes = [ctypes.c_uint32] + [ctypes.c_char_p] * 3
        lib.rtlsdr_open.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32]
        for name, args in {
            "rtlsdr_close": [], "rtlsdr_set_sample_rate": [ctypes.c_uint32],
            "rtlsdr_set_center_freq": [ctypes.c_uint32], "rtlsdr_set_tuner_gain_mode": [ctypes.c_int],
            "rtlsdr_set_tuner_gain": [ctypes.c_int], "rtlsdr_set_freq_correction": [ctypes.c_int],
            "rtlsdr_reset_buffer": [], "rtlsdr_get_tuner_gains": [ctypes.POINTER(ctypes.c_int)],
            "rtlsdr_read_async": [READ_CB, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32],
            "rtlsdr_cancel_async": [], "rtlsdr_set_bias_tee": [ctypes.c_int], "rtlsdr_set_agc_mode": [ctypes.c_int],
        }.items():
            getattr(lib, name).argtypes = [ctypes.c_void_p] + args
        _lib = lib
    return _lib


def list_devices():
    """Connected dongles [{index, name, vendor, product, serial}]. The USB data may not be readable
    from a dongle that is currently open; then they stay empty."""
    lib = load_lib()
    out = []
    for i in range(lib.rtlsdr_get_device_count()):
        bufs = [ctypes.create_string_buffer(256) for _ in range(3)]
        rc = lib.rtlsdr_get_device_usb_strings(i, *bufs)
        vendor, product, serial = (b.value.decode(errors="replace").strip() if rc == 0 else "" for b in bufs)
        out.append({"index": i, "name": (lib.rtlsdr_get_device_name(i) or b"").decode(errors="replace"),
                    "vendor": vendor, "product": product, "serial": serial})
    return out


def index_by_serial(serial):
    """Index of the dongle with a serial number (the index may change after replugging USB, the number does not)."""
    lib = load_lib()
    lib.rtlsdr_get_index_by_serial.argtypes = [ctypes.c_char_p]
    idx = lib.rtlsdr_get_index_by_serial(serial.encode())
    if idx < 0:
        raise RuntimeError(f"dongle {serial} not found")
    return idx


def open_device(cfg):
    """Opens the device by cfg["driver"] (rtl / rtltcp / spyserver / lime / airspy); the classes have the same interface."""
    serial = cfg.get("serial")
    if cfg.get("chain"):
        # chained VFO: the samples come from the VFO that owns the dongle (iqshare.py)
        from iqshare import ChainedSdr
        return ChainedSdr(cfg["chain"]["port"], cfg["chain"]["owner"])
    if cfg.get("driver", "rtl") == "lime":
        from lime import LimeSdr
        return LimeSdr(READ_SAMPLES, serial=serial, index=int(cfg["device"]))
    if cfg.get("driver", "rtl") == "airspy":
        from airspy import AirspySdr
        return AirspySdr(READ_SAMPLES, serial=serial, index=int(cfg["device"]))
    if cfg.get("driver", "rtl") in ("rtltcp", "spyserver"):
        # RTL-SDR dongle on another computer; "serial" is its network address: rtl_tcp (rtltcp.py) or an Airspy
        # SpyServer (spyserver.py). "serial@host" follows what the server's rtltcp-manager runs for the dongle now
        # (switched in SETTINGS › REMOTE DONGLES), so the VFO only reconnects.
        if serial.startswith("cmty:"):
            from community_vfo import resolve
            from spyserver import SpyServerSdr
            return SpyServerSdr(READ_SAMPLES, *resolve(serial))      # a member of the community: address and code of now
        from rtltcp import served_by, spyserver_addr
        proto = served_by(serial) or ("spyserver" if cfg.get("driver") == "spyserver" else "rtl_tcp")
        if proto == "spyserver":
            from spyserver import SpyServerSdr
            return SpyServerSdr(READ_SAMPLES, spyserver_addr(serial))
        from rtltcp import RtlTcpSdr
        return RtlTcpSdr(READ_SAMPLES, serial)
    return RtlSdr(index_by_serial(serial) if serial else int(cfg["device"]))


USB_RESET_AFTER = 3     # failed opens in a row (the dongle is on the bus but sends nothing) before its USB is reset
USB_RESET_EVERY = 30    # then again after this many more failures (~5 min)


class _UsbDevDesc(ctypes.Structure):
    _fields_ = [("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8), ("bcdUSB", ctypes.c_uint16),
                ("bDeviceClass", ctypes.c_uint8), ("bDeviceSubClass", ctypes.c_uint8),
                ("bDeviceProtocol", ctypes.c_uint8), ("bMaxPacketSize0", ctypes.c_uint8),
                ("idVendor", ctypes.c_uint16), ("idProduct", ctypes.c_uint16), ("bcdDevice", ctypes.c_uint16),
                ("iManufacturer", ctypes.c_uint8), ("iProduct", ctypes.c_uint8), ("iSerialNumber", ctypes.c_uint8),
                ("bNumConfigurations", ctypes.c_uint8)]


def _libusb_reset(serial):
    """libusb_reset_device on the dongle with this serial number (it must be closed). No admin rights needed."""
    os.add_dll_directory(LIB_DIR)
    u = ctypes.CDLL(os.path.join(LIB_DIR, "libusb-1.0.dll"))
    u.libusb_get_device_list.restype = ctypes.c_ssize_t
    u.libusb_get_device_list.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))]
    u.libusb_free_device_list.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int]
    u.libusb_get_device_descriptor.argtypes = [ctypes.c_void_p, ctypes.POINTER(_UsbDevDesc)]
    u.libusb_open.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    u.libusb_get_string_descriptor_ascii.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_int]
    u.libusb_reset_device.argtypes = [ctypes.c_void_p]
    u.libusb_close.argtypes = [ctypes.c_void_p]
    u.libusb_exit.argtypes = [ctypes.c_void_p]
    ctx = ctypes.c_void_p()
    if u.libusb_init(ctypes.byref(ctx)) != 0:
        return False, "libusb_init failed"
    devs = ctypes.POINTER(ctypes.c_void_p)()
    n = 0
    try:
        n = u.libusb_get_device_list(ctx, ctypes.byref(devs))
        for i in range(max(n, 0)):
            d = _UsbDevDesc()
            if u.libusb_get_device_descriptor(devs[i], ctypes.byref(d)) != 0 or d.idVendor != 0x0BDA \
                    or d.idProduct not in (0x2832, 0x2838) or not d.iSerialNumber:
                continue
            h = ctypes.c_void_p()
            if u.libusb_open(devs[i], ctypes.byref(h)) != 0:
                continue                            # e.g. another VFO has its dongle open
            try:
                buf = ctypes.create_string_buffer(256)
                if u.libusb_get_string_descriptor_ascii(h, d.iSerialNumber, buf, 256) < 0 \
                        or buf.value.decode(errors="replace").strip() != serial:
                    continue
                rc = u.libusb_reset_device(h)
                return rc == 0, f"libusb_reset_device (code {rc})"
            finally:
                u.libusb_close(h)
        return False, "dongle not found on USB"
    finally:
        if n > 0:
            u.libusb_free_device_list(devs, 1)
        u.libusb_exit(ctx)


def reset_usb(serial):
    """A dongle that is on the bus but sends no data (frozen RTL2832): close/open does not wake it, a USB reset may.
    With admin rights pnputil restarts the device (like replugging it), otherwise libusb resets it.
    Returns (ok, what was done)."""
    if not serial:
        return False, "no serial number in vfos.json"
    try:
        if ctypes.windll.shell32.IsUserAnAdmin():
            import subprocess
            for pid in ("2838", "2832"):
                r = subprocess.run(["pnputil", "/restart-device", f"USB\\VID_0BDA&PID_{pid}\\{serial}"],
                                   capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
                if r.returncode == 0:
                    return True, "pnputil /restart-device"
        return _libusb_reset(serial)
    except Exception as e:
        return False, f"USB reset failed: {e}"


class RtlSdr:
    """Thin wrapper over librtlsdr.dll."""

    has_bias_tee = True
    has_rtl_agc = True
    _manual_gain = False        # the tuner is in the manual gain mode (set_gain)

    def __init__(self, index):
        self.lib = lib = load_lib()
        count = lib.rtlsdr_get_device_count()
        if index >= count:
            raise RuntimeError(f"dongle {index} not found (connected: {count})")
        # the USB strings can be read only before opening; RTL-SDR Blog V4 receives HF without a converter
        bufs = [ctypes.create_string_buffer(256) for _ in range(3)]
        product = bufs[1].value.decode(errors="replace") if lib.rtlsdr_get_device_usb_strings(index, *bufs) == 0 else ""
        self.usb_name = f"{bufs[0].value.decode(errors='replace')} {product}".strip()   # SETTINGS › SDR SOURCES
        self.usb_index = index
        self.tuner_min_hz = V4_MIN_HZ if "Blog V4" in product else TUNER_MIN_HZ
        self.dev = ctypes.c_void_p()
        rc = lib.rtlsdr_open(ctypes.byref(self.dev), index)
        if rc != 0:
            raise RuntimeError(f"cannot open dongle {index} (code {rc}, maybe another program is using it)")
        try:
            from rtltcp import TUNERS
            self.tuner_name = TUNERS.get(lib.rtlsdr_get_tuner_type(self.dev), "?")
        except Exception:
            self.tuner_name = None
        n = lib.rtlsdr_get_tuner_gains(self.dev, None)
        arr = (ctypes.c_int * max(n, 0))()
        lib.rtlsdr_get_tuner_gains(self.dev, arr)
        self.gains = [g / 10 for g in arr]
        self._cb = None

    def set_sample_rate(self, rate):
        self._check(self.lib.rtlsdr_set_sample_rate(self.dev, int(rate)), "sample rate")

    def set_center_freq(self, hz):
        self._check(self.lib.rtlsdr_set_center_freq(self.dev, int(hz)), "frequency")

    def set_gain(self, gain):
        if gain in ("auto", "", None):
            self.lib.rtlsdr_set_tuner_gain_mode(self.dev, 0)
            self._manual_gain = False
        else:
            # only once: the call sets the tuner to 0 dB until the gain follows, a 22 ms hole in the sound at every step
            # of AGC+ (measured 2026-12-18)
            if not self._manual_gain:
                self.lib.rtlsdr_set_tuner_gain_mode(self.dev, 1)
                self._manual_gain = True
            self.lib.rtlsdr_set_tuner_gain(self.dev, int(round(float(gain) * 10)))

    def set_rtl_agc(self, on):
        """Digital AGC in the RTL2832 (gain after the A/D converter), independent of the tuner gain."""
        self._check(self.lib.rtlsdr_set_agc_mode(self.dev, 1 if on else 0), "RTL2832 AGC")

    def set_bias_tee(self, on):
        """4.5 V on the antenna connector (e.g. for an upconverter or LNA)."""
        self._check(self.lib.rtlsdr_set_bias_tee(self.dev, 1 if on else 0), "bias-tee")

    def set_ppm(self, ppm):
        # Returns -2 if the value is the same as the current one; that is not an error.
        self.lib.rtlsdr_set_freq_correction(self.dev, int(ppm))

    def reset_buffer(self):
        self.lib.rtlsdr_reset_buffer(self.dev)

    def read_async(self, on_block):
        """Blocks until cancel_async is called. librtlsdr keeps several USB transfers at once,
        so no samples are lost even during processing (unlike read_sync)."""
        def cb(ptr, length, _ctx):
            on_block(np.frombuffer(ctypes.string_at(ptr, length), np.uint8))
        self._cb = READ_CB(cb)  # the reference must live while reading runs
        rc = self.lib.rtlsdr_read_async(self.dev, self._cb, None, 8, READ_SAMPLES * 2)
        if rc != 0:
            raise RuntimeError(f"read failed (code {rc})")

    def cancel_async(self):
        self.lib.rtlsdr_cancel_async(self.dev)

    def close(self):
        if self.dev:
            dev, self.dev = self.dev, None      # first: nobody uses the handle again, even when the close fails
            self.lib.rtlsdr_close(dev)

    @staticmethod
    def _check(rc, what):
        if rc != 0:
            raise RuntimeError(f"setting {what} failed (code {rc})")


# AGC+ (smart AGC): gainctl.py. Its names stay importable from here.


def lowpass(cutoff, fs, taps):
    """FIR low-pass (windowed sinc, Blackman), unity gain at DC."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / fs * n) * np.blackman(taps)
    return (h / h.sum()).astype(np.float32)


class Decimator:
    """Polyphase FIR with decimation: y[m] = sum_k h[k] x[m*D + P-1 - k]."""

    def __init__(self, fs, cutoff, decim=DECIM, phases=32):
        self.d = decim
        self.t = phases
        h = lowpass(cutoff, fs, decim * phases)
        self.h = h.astype(np.complex64)
        self.hr = h[::-1].reshape(phases, decim).astype(np.complex64)
        self.hist = np.zeros((phases - 1) * decim, np.complex64)

    def process(self, x):
        x = np.concatenate((self.hist, x))
        if len(x) < 65536:
            # Short blocks (WFM audio, RDS): faster via FFT, the result is the same.
            from scipy.signal import oaconvolve
            self.hist = x[-(self.t - 1) * self.d:]
            return oaconvolve(x, self.h, mode="valid")[::self.d].astype(np.complex64)
        rows = x.reshape(-1, self.d)
        nout = rows.shape[0] - self.t + 1
        # one GEMM z[r, t] = rows[r] . hr[t], then y[m] = sum_t z[m + t, t]: ~5x faster than a GEMV per phase
        z = rows @ self.hr.T
        y = z[:nout, 0].copy()
        for t in range(1, self.t):
            y += z[t:t + nout, t]
        self.hist = x[-(self.t - 1) * self.d:]
        return y


class Wfm:
    """Wide FM (broadcast 88–108 MHz) directly from the input samples: decimation to ~256 kHz,
    FM discriminator (75 kHz deviation), stereo decoder, 50 µs de-emphasis, 15 kHz low-pass
    and decimation to the audio rate (input / DECIM). RDS is also decoded from the MPX signal.

    Stereo: the 19 kHz pilot has an exact frequency, so its phase is measured coherently over the whole block
    (bandwidth ~16 Hz, even with a noisy MPX) and a small frequency drift is tracked between blocks.
    L−R is demodulated with a 38 kHz carrier = 2× pilot. Without a pilot or with a noisy pilot it is mono."""

    DEVIATION = 75e3
    DEEMPHASIS = 50e-6   # Europe (USA 75 µs)
    PILOT = 19e3
    PILOT_REF = 19.6e3   # neither pilot nor audio here: noise estimate for comparison with the pilot
    MPX_FFT = 4096       # MPX spectrum for the page (~62 Hz per bin at 256 kHz)

    def __init__(self, fs, bw):
        from scipy.signal import lfilter
        from rds import RdsDecoder
        self._lfilter = lfilter
        d1 = 8 if fs / 8 >= 240e3 else 4        # DECIM must be divisible by d1
        self.r1 = fs / d1
        self.dec1 = Decimator(fs, cutoff=min(bw / 2, 0.45 * self.r1), decim=d1, phases=32)
        self.dec2 = Decimator(self.r1, cutoff=min(15e3, 0.45 * fs / DECIM), decim=DECIM // d1, phases=64)
        a = 1 - np.exp(-1 / (self.r1 * self.DEEMPHASIS))
        self.b, self.a = [a], [1, a - 1]
        self.zi = np.zeros(1, np.complex128)
        self.prev = np.complex64(1)
        self.w19 = 2 * np.pi * self.PILOT / self.r1
        self.wref = 2 * np.pi * self.PILOT_REF / self.r1
        self.ph19 = self.phref = 0.0
        self.q_prev = None
        self.drift = 0.0                         # rad/block: pilot phase drift between blocks
        self.pilot_snr = 0.0
        self.stereo = False                      # pilot locked (ST flag)
        self.allow_stereo = True                 # False = forced mono (STEREO button off)
        self.hold_mono = False                   # True = a tuner gain step in this block: mono, pilot not measured
        self.st_count = 0
        self.rds = RdsDecoder(self.r1)
        self.mpx_tail = None                     # last MPX block, before the pilot is subtracted

    def mpx_spectrum(self, top_hz=20000.0):
        """Spectrum of the last MPX block from 0 to top_hz: (Hz per bin, dB list; 0 dB = sine at 75 kHz deviation).
        Computed only on request, so it costs nothing while nobody is looking."""
        x = self.mpx_tail
        if x is None:
            return None
        x = x[-self.MPX_FFT:]
        win = np.hanning(len(x))
        mag = 2 * np.abs(np.fft.rfft(x * win)) / win.sum()
        hz = self.r1 / len(x)
        db = 20 * np.log10(mag[:int(top_hz / hz) + 2] + 1e-12)
        return hz, [round(float(v), 1) for v in db]

    def process(self, iq):
        """iq: input shifted so that the tuned frequency is at 0 Hz.
        Returns (stereo audio of shape (n, 2), power in dBFS)."""
        z = self.dec1.process(iq)
        pw = np.abs(z) ** 2
        power = float(np.mean(pw)) + 1e-20
        self.sub_db = 10 * np.log10(pw.reshape(SQUELCH_SUB, -1).mean(axis=1) + 1e-20)   # for the squelch
        prev = np.concatenate(([self.prev], z[:-1]))
        self.prev = z[-1]
        mpx = (np.angle(z * np.conj(prev)) * (self.r1 / (2 * np.pi * self.DEVIATION))).astype(np.float32)
        n = len(mpx)
        self.mpx_tail = mpx
        self.rds.process(mpx)

        # Pilot: q = (A/2)·e^{jφ} for the pilot A·cos(ω·n + φ) in the middle of the block.
        ph0 = self.ph19
        k = np.arange(n)
        osc = np.exp(1j * (ph0 + self.w19 * k)).astype(np.complex64)
        self.ph19 = (ph0 + self.w19 * n) % (2 * np.pi)
        q = complex(np.mean(mpx * osc.conj()))
        ref = abs(np.mean(mpx * np.exp(-1j * (self.phref + self.wref * k))))
        self.phref = (self.phref + self.wref * n) % (2 * np.pi)
        if self.hold_mono:
            # The tuner gain changed (AGC+): its transient bends the pilot phase measured over the block, and L−R
            # decoded with it is a burst of noise. The block goes out in mono; lock, drift and SNR stay as they were.
            self.q_prev = q
            x, self.zi = self._lfilter(self.b, self.a, mpx.astype(np.complex64), zi=self.zi)
            y = self.dec2.process(x.astype(np.complex64))
            return np.clip(np.stack((y.real, y.real), axis=1) * 0.8, -1, 1).astype(np.float32), 10 * np.log10(power)
        if self.q_prev is not None:
            step = np.angle(q * np.conj(self.q_prev))
            self.drift = 0.8 * self.drift + 0.2 * step if abs(step) < 0.5 else self.drift
        self.q_prev = q
        level = 2 * abs(q)
        self.pilot_snr = 0.8 * self.pilot_snr + 0.2 * 20 * np.log10(abs(q) / (ref + 1e-12) + 1e-12)
        good = level > 0.02 and self.pilot_snr > 10
        # Hysteresis: stereo after 3 good blocks, mono after 3 bad ones.
        self.st_count = min(self.st_count + 1, 3) if good else max(self.st_count - 1, 0)
        if self.st_count == 3:
            self.stereo = True
        elif self.st_count == 0:
            self.stereo = False

        if self.stereo and self.allow_stereo:
            # Pilot phase in the block: measured in the middle + tracked drift. The pilot is subtracted (otherwise
            # 19 kHz would leak into the audio), then the 38 kHz carrier: sin(2θ'), where pilot = sin(θ') = cos(θ),
            # θ' = θ + π/2  ->  −sin(2θ).
            c = osc * np.exp(1j * (np.angle(q) + self.drift * (k - n / 2) / n)).astype(np.complex64)
            mpx = mpx - level * c.real
            diff = -2 * mpx * (c * c).imag
        else:
            diff = np.zeros(n, np.float32)
        x = mpx + 1j * diff                         # (L+R)/2 + j(L−R)/2
        x, self.zi = self._lfilter(self.b, self.a, x, zi=self.zi)
        y = self.dec2.process(x.astype(np.complex64))
        audio = np.stack((y.real + y.imag, y.real - y.imag), axis=1)
        return np.clip(audio * 0.8, -1, 1).astype(np.float32), 10 * np.log10(power)


def fm_deviation(bw):
    """Assumed FM deviation for the channel width: 12 kHz -> 5 kHz, proportionally (volume does not depend on the width)."""
    return max(bw, 300.0) * 5000.0 / 12000.0


class WideFm:
    """FM wider than FM_NARROW_MAX (up to 50 kHz): the narrow channel (input / DECIM) would cut it,
    so like Wfm: decimation from the input, channel filter, discriminator and audio decimation to input / DECIM."""

    def __init__(self, fs, bw):
        d1 = 16 if fs / 16 >= 1.25 * bw else 8        # DECIM must be divisible by d1
        self.r1 = fs / d1
        self.dec1 = Decimator(fs, cutoff=min(0.6 * bw, 0.45 * self.r1), decim=d1, phases=32)
        self.h = lowpass(bw / 2, self.r1, 127).astype(np.complex64)   # exact channel filter
        self.hist = np.zeros(len(self.h) - 1, np.complex64)
        self.dec2 = Decimator(self.r1, cutoff=min(15e3, 0.45 * fs / DECIM), decim=DECIM // d1, phases=32)
        self.scale = self.r1 / (2 * np.pi * fm_deviation(bw))
        self.prev = np.complex64(1)

    def process(self, iq):
        """iq: input shifted so that the tuned frequency is at 0 Hz. Returns (audio, power in dBFS)."""
        buf = np.concatenate((self.hist, self.dec1.process(iq)))
        self.hist = buf[-(len(self.h) - 1):]
        z = np.convolve(buf, self.h, mode="valid").astype(np.complex64)
        pw = np.abs(z) ** 2
        power = float(np.mean(pw)) + 1e-20
        pw = pw[:len(pw) - len(pw) % SQUELCH_SUB]
        self.sub_db = 10 * np.log10(pw.reshape(SQUELCH_SUB, -1).mean(axis=1) + 1e-20)   # for the squelch
        prev = np.concatenate(([self.prev], z[:-1]))
        self.prev = z[-1]
        audio = (np.angle(z * np.conj(prev)) * self.scale).astype(np.complex64)
        y = self.dec2.process(audio).real
        return np.clip(y * 0.5, -1, 1).astype(np.float32), 10 * np.log10(power)


class AutoNotch:
    """Automatic notch: in the short-time spectrum (STFT, 75 % overlap) it looks for steady tones
    (whistles, carriers) and cuts them out. Tone = mean power in a bin over ~1 s is at least NOTCH_DB above
    the median of its neighbourhood; speech moves, so it does not stand out in a long average. Delay N samples.
    Level (NOTCH_DB) and response (TAU_S) from SETTINGS › VFO › AUDIO › NF (set())."""

    N, H = 512, 128
    REF_BINS = 31          # neighbourhood for the median (±15 bins)
    WIDEN = 2              # also cut ±2 neighbouring bins (main lobe of the Hann window)

    def __init__(self, fs):
        self.fs = fs
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)
        self.set(NOTCH_DB_DEFAULT, NOTCH_TAU_DEFAULT_S)
        self.reset()

    def set(self, db, tau_s):
        """NF level (dB over the neighbourhood) and response (s); cheap, only when they change."""
        db = min(max(float(db), NOTCH_DB_MIN), NOTCH_DB_MAX)
        tau_s = min(max(float(tau_s), NOTCH_TAU_MIN_S), NOTCH_TAU_MAX_S)
        if (db, tau_s) == getattr(self, "_set", None):
            return
        self._set = (db, tau_s)
        self.NOTCH_DB, self.TAU_S = db, tau_s
        self.a = float(np.exp(-self.H / self.fs / tau_s))

    def reset(self):
        nb = self.N // 2 + 1
        self.inp = np.zeros(self.N - self.H, np.float32)
        self.ola = np.zeros(self.N, np.float32)
        self.pending = np.zeros(self.H, np.float32)
        self.avg = np.zeros(nb)
        self.gain = np.ones(nb, np.float32)
        self.notched = 0
        self.tones = 0           # tones cut now (runs of notched bins), for the NF card

    def process(self, x):
        N, H, w = self.N, self.H, self.win
        buf = np.concatenate((self.inp, x))
        nf = (len(buf) - N) // H + 1
        out = np.empty(nf * H, np.float32)
        half = self.REF_BINS // 2
        thr = 10 ** (self.NOTCH_DB / 10)
        lo = int(250 * N / self.fs)          # nothing below 250 Hz (DC, voice fundamental; SSB cuts there anyway)
        for k in range(nf):
            X = np.fft.rfft(buf[k * H:k * H + N] * w)
            self.avg = self.a * self.avg + (1 - self.a) * (X.real ** 2 + X.imag ** 2)
            padded = np.pad(self.avg, half, mode="edge")
            ref = np.median(np.lib.stride_tricks.sliding_window_view(padded, self.REF_BINS), axis=1)
            tone = self.avg > thr * ref + 1e-20
            tone[:lo] = False
            if self.WIDEN:
                t = tone.copy()
                for d in range(1, self.WIDEN + 1):
                    t[d:] |= tone[:-d]
                    t[:-d] |= tone[d:]
                tone = t
                tone[:lo] = False
            target = np.where(tone, 0.01, 1.0).astype(np.float32)
            self.gain += (target - self.gain) * 0.3   # smoothly, so it does not click
            y = np.fft.irfft(X * self.gain, N).astype(np.float32) * w / 1.5   # Hann² at 75 % = 1.5
            self.ola += y
            out[k * H:(k + 1) * H] = self.ola[:H]
            self.ola = np.concatenate((self.ola[H:], np.zeros(H, np.float32)))
        self.inp = buf[nf * H:]
        cut = self.gain < 0.5
        self.notched = int(np.count_nonzero(cut))
        self.tones = int(np.count_nonzero(cut[1:] & ~cut[:-1]) + cut[0]) if self.notched else 0
        allout = np.concatenate((self.pending, out))
        self.pending = allout[len(x):]
        return allout[:len(x)]


NB_LEVEL_DEFAULT = 5      # NB key: level 1 (only strong pulses) … 10 (also weak ones)
NB_LEVEL_MIN, NB_LEVEL_MAX = 1, 10
NB_WIDTH_DEFAULT_US = 5.0 # blanked around each pulse (µs on each side)
NB_WIDTH_MIN_US, NB_WIDTH_MAX_US = 1.0, 50.0
NB_OFF_MODES = ("WFM", "DAB")


class NoiseBlanker:
    """NB – noise blanker on the wideband samples of the dongle (before the channel filter, where a pulse of ignition,
    an electric fence or a switching supply is still a few µs long; after the filter it is smeared over the whole
    filter length and cannot be cut out). Reference = mean magnitude of each SEG of samples (~0.85 ms at 2.4 MS/s,
    follows the band). Detection on the deviation of the magnitude from its envelope (moving average over ENV_US):
    the envelope of a station moves slowly, so a pulse weaker than a strong station in the band still stands out of
    it, and the fast beats of two strong stations are part of the reference. A pulse = deviation above k × its mean
    (level 1–10: k = 16 … 7.5; on pure noise k = 8 gives 0.5 false pulses a second at 2.4 MS/s, k ≥ 9 none), only when
    the run is short (≤ MAX_RUN_US): a station is above all the time and is never blanked. The pulse and `width` µs on
    each side are set to zero (the hole of a few µs is lost in the channel filter)."""

    SEG = 2048
    MAX_RUN_US = 100.0
    ENV_US = 13.0                # envelope window: a station's envelope moves slower, a pulse stands out of it

    def __init__(self):
        self.level = NB_LEVEL_DEFAULT
        self.width_us = NB_WIDTH_DEFAULT_US
        self.pulses = 0              # pulses blanked (counter)
        self.blanked = 0             # samples blanked
        self.total = 0               # samples seen
        self.rate = 0.0              # pulses per second (last ~1 s)
        self.frac = 0.0              # fraction of the samples blanked (last ~1 s)
        self._acc = [0, 0, 0]        # pulses, blanked, samples of the current second

    def k(self):
        lv = min(max(float(self.level), NB_LEVEL_MIN), NB_LEVEL_MAX)
        return 16.0 - 8.5 * (lv - 1) / 9

    def process(self, iq, fs):
        """New array with the pulses blanked (iq itself may be shared and is not changed)."""
        n = len(iq) // self.SEG * self.SEG
        if n == 0:
            return iq
        mag = np.abs(iq)
        m = max(3, int(round(self.ENV_US * 1e-6 * fs)) | 1)     # envelope: centred moving average
        # float32 running mean in C (a quarter of the time of a float64 cumsum + its copies), the edges repeated
        dev = uniform_filter1d(mag, m, mode="nearest")
        dev -= mag
        np.abs(dev, out=dev)
        ref = dev[:n].reshape(-1, self.SEG).mean(axis=1, keepdims=True) + 1e-9
        over = (dev[:n].reshape(-1, self.SEG) > self.k() * ref).ravel()
        if len(iq) > n:                                  # a tail shorter than SEG: against the last reference
            over = np.concatenate((over, dev[n:] > self.k() * ref[-1, 0]))
        pulses = 0
        if over.any():
            # runs of `over`: the edges from an int8 diff (no int64 copy of the block), a run at the block edge closed there
            edges = np.flatnonzero(np.diff(over.view(np.int8))) + 1
            if over[0]:
                edges = np.concatenate(([0], edges))
            if over[-1]:
                edges = np.concatenate((edges, [len(over)]))
            starts, ends = edges[0::2], edges[1::2]
            short = (ends - starts) <= self.MAX_RUN_US * 1e-6 * fs
            starts, ends = starts[short], ends[short]
            pulses = len(starts)
            if pulses:
                w = int(round(self.width_us * 1e-6 * fs))
                lo, hi = np.maximum(starts - w, 0), np.minimum(ends + w, len(iq))
                blank = np.zeros(len(iq), bool)
                if pulses <= 4000:                       # usually a few: each run set directly (no pass over the block)
                    for a, b in zip(lo.tolist(), hi.tolist()):
                        blank[a:b] = True
                else:                                    # very many: +1 at each start, −1 after each end, cumsum > 0
                    mark = np.zeros(len(iq) + 1, np.int32)
                    np.add.at(mark, lo, 1)
                    np.add.at(mark, hi, -1)
                    blank = np.cumsum(mark[:-1]) > 0
                out = iq.copy()
                out[blank] = 0
                self._count(pulses, int(np.count_nonzero(blank)), len(iq), fs)
                return out
        self._count(0, 0, len(iq), fs)
        return iq

    def _count(self, pulses, blanked, n, fs):
        self.pulses += pulses
        self.blanked += blanked
        self.total += n
        a = self._acc
        a[0] += pulses
        a[1] += blanked
        a[2] += n
        if a[2] >= fs:                                   # about a second: the rates shown
            self.rate = a[0] * fs / a[2]
            self.frac = a[1] / a[2]
            self._acc = [0, 0, 0]


DNR_LEVEL_DEFAULT = 3     # DNR key: level 1 (gentle) … 10 (strong); 1.1beta1: was 5, the voice got rough
DNR_LEVEL_MIN, DNR_LEVEL_MAX = 1, 10
DNR_MODES = ("AM", "LSB", "USB", "CW")


class SpectralNR:
    """DNR – digital noise reduction: the noise is taken out of the audio all the time, also under speech (NTH only
    turns down the pauses). STFT (N = 1024, 75 % overlap, Hann analysis and synthesis); in each bin the noise power
    is the minimum of the smoothed power over the last ~1.5 s (minimum statistics, Martin 2001: speech has pauses
    and gaps between harmonics, the noise does not), times a bias; the gain is a Wiener gain from the a-priori SNR of
    the decision-directed estimate (Ephraim–Malah 1984), which keeps the residual noise smooth instead of
    "musical" (warbling tones), with a floor so the rest of the noise is lowered, not removed, and smoothed over
    neighbouring bins. Level 1–10: floor 5.7–30 dB below the input, noise overestimated 1.0–1.45 ×.
    Delay N samples (27 ms at 37.5 kHz).

    1.1beta1: the strength comes mostly from the floor, much less from overestimating the noise (was 1.0–2.35 ×,
    floor 6–24 dB). Overestimation is what takes the weak harmonics of the voice and makes it rough: at the same noise
    reduction in the pauses the voice is 1.3–1.9 dB cleaner (speech-to-distortion ratio, synthetic SSB speech at 6 dB
    SNR, tests/test_dnr.py), e.g. −16 dB of noise in the pauses: before level 7 with 8.2 dB, now level 7 with 10.1 dB."""

    N, H = 1024, 256
    SMOOTH = 0.7           # power smoothing per hop (~20 ms)
    WIN_S = 1.5            # minimum over this long
    SUBWIN = 8             # in this many sub-windows (the minimum follows a rising noise in WIN_S)
    BIAS = 1.7             # the minimum of the smoothed power is below the mean noise power
    DD = 0.98              # decision-directed weight of the last frame

    def __init__(self, fs):
        self.fs = fs
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)
        self.u = max(1, int(round(self.WIN_S * fs / self.H / self.SUBWIN)))   # frames per sub-window
        self.level = DNR_LEVEL_DEFAULT
        self.reset()

    def reset(self):
        nb = self.N // 2 + 1
        self.inp = np.zeros(self.N - self.H, np.float32)
        self.ola = np.zeros(self.N, np.float32)
        self.pending = np.zeros(self.H, np.float32)
        self.S = None                          # smoothed power
        self.mins = None                       # minimum of each past sub-window
        self.cur = None                        # minimum of the current sub-window
        self.k = 0                             # frames in the current sub-window
        self.noise = None
        self.g2p = np.ones(nb)                 # last gain², last a-posteriori SNR (decision-directed)
        self.gp = np.ones(nb)
        self.gain = np.ones(nb, np.float32)
        self.reduction_db = 0.0                # how much the noise is lowered now (shown in SETTINGS)
        self.link_step = None                  # AGC+ LINK: [input sample, power factor] to move the noise at

    def _params(self):
        lv = min(max(float(self.level), DNR_LEVEL_MIN), DNR_LEVEL_MAX)
        return 10 ** (-(3.0 + 2.7 * lv) / 20), 1.0 + 0.05 * (lv - 1)

    def _frame(self, X):
        p = X.real ** 2 + X.imag ** 2
        if self.S is None:
            self.S = p.copy()
            self.cur = p.copy()
            self.mins = np.tile(p, (self.SUBWIN, 1))
        self.S = self.SMOOTH * self.S + (1 - self.SMOOTH) * p
        self.cur = np.minimum(self.cur, self.S)
        self.k += 1
        if self.k >= self.u:                   # sub-window done: it replaces the oldest one
            self.mins = np.roll(self.mins, 1, axis=0)
            self.mins[0] = self.cur
            self.cur = self.S.copy()
            self.k = 0
        self.noise = self.BIAS * np.minimum(self.mins.min(axis=0), self.cur) + 1e-20
        floor, over = self._params()
        gamma = p / (over * self.noise)
        xi = self.DD * self.g2p * self.gp + (1 - self.DD) * np.maximum(gamma - 1.0, 0.0)
        g = xi / (1.0 + xi)
        g = np.convolve(np.pad(g, 1, mode="edge"), (0.25, 0.5, 0.25), "valid")
        g = np.maximum(g, floor)
        self.g2p, self.gp = g * g, gamma
        self.gain = g.astype(np.float32)
        return X * self.gain

    def scale(self, k2):
        """AGC+ LINK: the input power steps by k2 (a tuner gain step): the noise statistics with it."""
        if self.S is not None:
            self.S, self.cur, self.mins, self.noise = self.S * k2, self.cur * k2, self.mins * k2, self.noise * k2

    def process(self, x):
        N, H, w = self.N, self.H, self.win
        l0 = len(self.inp)
        buf = np.concatenate((self.inp, np.asarray(x, np.float32)))
        nf = (len(buf) - N) // H + 1
        out = np.empty(max(nf, 0) * H, np.float32)
        for k in range(max(nf, 0)):
            st = getattr(self, "link_step", None)            # AGC+ LINK (Channel): at the frame whose middle
            if st is not None and k * H + N // 2 - l0 >= st[0]:   # is past the step
                self.scale(st[1])
                self.link_step = None
            Y = self._frame(np.fft.rfft(buf[k * H:k * H + N] * w))
            self.ola += np.fft.irfft(Y, N).astype(np.float32) * w / 1.5   # Hann² at 75 % = 1.5
            out[k * H:(k + 1) * H] = self.ola[:H]
            self.ola = np.concatenate((self.ola[H:], np.zeros(H, np.float32)))
        self.inp = buf[max(nf, 0) * H:]
        if getattr(self, "link_step", None) is not None:
            self.link_step[0] -= len(x)
        if self.noise is not None:             # mean gain over the noise: the reduction where there is no signal
            quiet = self.gp < 2.0
            if np.any(quiet):
                self.reduction_db = round(float(-20 * np.log10(np.mean(self.gain[quiet]) + 1e-6)), 1)
        allout = np.concatenate((self.pending, out))
        self.pending = allout[len(x):]
        return allout[:len(x)]


SPUR_WIDTH_DEFAULT = 3000 # Hz, stopband of each line
SPUR_EDGE_DEFAULT = 1000  # Hz, side of the band-stop from full depth to none
SPUR_DB_DEFAULT = 40
SPUR_LEARN_S = 5.0        # LEARN: seconds of averaged spectrum
SPUR_RELEARN_S = 600.0    # SP on: LEARN again this often (the lines drift with the temperature of the supply, new ones come)
SPUR_MIN_DB = 4.0         # a line stands at least this much above its surroundings; the chain rule stops the rest
SPUR_MIN_SPACING = 12000  # Hz; below this a broadcast grid (5, 9, 10 kHz) would look like a comb
SPUR_MAX_SPACING = 250000
SPUR_TRACK_BLOCKS = 16    # how often the lines are measured again (~1 s)
SPUR_EMA = 0.97           # averaging of that measurement per block (~2 s)
SPUR_MIN_CHAIN = 4        # lines at the same spacing that make a comb; a single line is a station


def find_spurs(power, lo_edge, bin_hz, center_hz):
    """Spurs in an averaged spectrum: lines repeating at a regular spacing (a switching supply and its harmonics).
    Other peaks are stations and stay. Returns [[Hz, dB above the surroundings], ...]."""
    from scipy.ndimage import percentile_filter, uniform_filter1d
    from scipy.signal import find_peaks
    def coarse(step_hz):
        k = max(1, int(step_hz / bin_hz))
        p = power[:len(power) // k * k].reshape(-1, k).mean(axis=1)
        return lo_edge + (np.arange(len(p)) + 0.5) * bin_hz * k - bin_hz / 2, uniform_filter1d(10 * np.log10(p + 1e-20), 3), bin_hz * k

    fine_hz, fine_db, _ = coarse(250)
    hz, db, res = coarse(1000)                      # weak lines wander and split into several peaks at finer resolution
    excess = db - percentile_filter(db, 15, size=int(60000 / res) | 1)    # low and wide: under the skirts of the lines
    pk = find_peaks(excess, height=SPUR_MIN_DB, prominence=SPUR_MIN_DB, distance=max(1, int(1000 / res)))[0]
    pk = pk[np.abs(hz[pk] - center_hz) > 3000]      # the DC peak has its own filter
    tol = max(300.0, 1.5 * res)
    left, found = [(float(hz[i]), float(excess[i])) for i in pk], []
    for _ in range(3):                              # up to three different spacings
        f = np.array([p[0] for p in left])
        if len(f) < SPUR_MIN_CHAIN:
            break
        all_diffs = np.sort((f[None, :] - f[:, None])[np.triu_indices(len(f), 1)])
        diffs = all_diffs[(all_diffs >= SPUR_MIN_SPACING) & (all_diffs <= SPUR_MAX_SPACING)]
        if not len(diffs):
            break
        counts = np.searchsorted(diffs, diffs + tol) - np.searchsorted(diffs, diffs - tol)
        best = diffs[int(np.argmax(counts))]
        d = float(diffs[np.abs(diffs - best) <= tol].mean())
        n_d = np.count_nonzero(np.abs(all_diffs - d) <= tol)
        if any(d / m < SPUR_MIN_SPACING and np.count_nonzero(np.abs(all_diffs - d / m) <= tol) >= n_d / 2 for m in (2, 3, 4)):
            break                                   # really a finer grid (18 kHz here = 9 kHz stations)
        # Chains of lines d apart; one missing line does not break a chain.
        chain = list(range(len(f)))

        def root(a):
            while chain[a] != a:
                a = chain[a]
            return a

        for a in range(len(f)):
            for step in (d, 2 * d):
                b = int(np.argmin(np.abs(f - (f[a] + step))))
                if abs(f[b] - f[a] - step) <= tol:
                    chain[root(b)] = root(a)
        groups = {}
        for a in range(len(f)):
            groups.setdefault(root(a), []).append(a)
        members = {a for g in groups.values() if len(g) >= SPUR_MIN_CHAIN for a in g}
        if not members:
            break
        found += [left[a] for a in members]
        left = [p for a, p in enumerate(left) if a not in members]
    placed = []
    for h, e in found:
        near = np.abs(fine_hz - h) <= 1000
        placed.append([round(float(fine_hz[near][np.argmax(fine_db[near])]), 1), round(e, 1)])
    return sorted(placed)


SPUR_DRIFT_HZ = 300       # LEARN: Width covers a line moving this much to each side after it was learned


def spur_params(power, lo_edge, bin_hz, lines):
    """LEARN: Width, Edge and Depth of the band-stops that fit the lines found, from the same averaged spectrum.
    For each line: its core (−10 dB under its tip) gives Width, plus SPUR_DRIFT_HZ on each side; its foot (down to
    3 dB over the noise around it) gives Edge, the side beyond Width; its height over that noise gives Depth.
    A wide Edge costs little: the band-stop takes a point only down to the noise around it (spur_profile); measured on
    the 47 kHz comb of VFO A, the foot down to +6 dB (Edge 850 Hz) left 8 dB of the lines, +3 dB (~3000 Hz) 3 dB.
    The noise is taken in a ring between the line and the next one (at most 6–14 kHz away). None when no line can
    be measured. Runs once at the end of LEARN."""
    from scipy.ndimage import uniform_filter1d
    sm = uniform_filter1d(power, max(1, int(125 / bin_hz)))         # as spur_profile
    db = 10 * np.log10(sm + 1e-30)
    hz = sorted(ln[0] for ln in lines)
    w10, foot, high = [], [], []
    for k, h in enumerate(hz):
        gap = min([abs(h - o) for o in hz[max(0, k - 1):k] + hz[k + 1:k + 2]] or [SPUR_MIN_SPACING])
        a, b = int(min(6000, 0.25 * gap) / bin_hz), int(min(14000, 0.45 * gap) / bin_hz)
        i = int(round((h - lo_edge) / bin_hz))
        if b <= a or not b <= i < len(db) - b:
            continue
        noise = 10 * np.log10(np.median(np.concatenate((sm[i - b:i - a], sm[i + a:i + b]))) + 1e-30)
        q = max(1, int(250 / bin_hz))
        j = i - q + int(np.argmax(db[i - q:i + q + 1]))
        if db[j] - noise < SPUR_MIN_DB:
            continue

        def reach(level):
            lo = j
            while lo > j - a and db[lo] > level:
                lo -= 1
            hi = j
            while hi < j + a and db[hi] > level:
                hi += 1
            return (hi - lo) * bin_hz

        w10.append(reach(db[j] - 10))
        foot.append(reach(noise + 3))
        high.append(db[j] - noise)
    if not w10:
        return None
    width = int(min(10000, max(300, np.ceil((np.percentile(w10, 75) + 2 * SPUR_DRIFT_HZ) / 100) * 100)))
    edge = int(min(3000, max(0, round((np.median(foot) - width) / 2 / 50) * 50)))
    depth = int(min(60, max(10, np.ceil(np.percentile(high, 90)) + 3)))
    return width, edge, depth


def spur_profile(ema, lo_edge, bin_hz, lines, width, edge, db, shift):
    """Depth in dB over the spectrum ema: a band-stop on each line, flat over width, with sides edge Hz wide.
    Inside it each point goes down to the noise around the band-stop and no further (at most db): a line is tall in the
    middle and low at the sides, so one depth for all of them would leave its tip standing in a hole dug into the noise."""
    from scipy.ndimage import uniform_filter1d
    level = 10 * np.log10(uniform_filter1d(ema, max(1, int(125 / bin_hz))) + 1e-30)
    depth = np.zeros(len(ema), np.float32)
    reach = width / 2 + edge
    inner = int(max(reach, 1000) / bin_hz)
    outer = inner + int(2000 / bin_hz)
    r = int(reach / bin_hz) + 1
    for hz, _ in lines:
        hz += shift
        i = int(round((hz - lo_edge) / bin_hz))
        if not outer <= i < len(ema) - outer:
            continue
        noise = 10 * np.log10(np.median(np.concatenate((ema[i - outer:i - inner], ema[i + inner:i + outer]))) + 1e-30)
        band = np.arange(i - r, i + r + 1)
        d = np.abs(lo_edge + band * bin_hz - hz) - width / 2    # below 0 = in the stopband
        side = np.where(d < edge, np.cos(np.pi / 2 * np.clip(d / max(edge, 1e-9), 0, 1)) ** 2, 0.0)
        depth[band] = np.maximum(depth[band], side * np.clip(level[band] - noise, 0, db))
    return depth


class SpurFilter:
    """Learned spurs in the narrow channel: gain per FFT bin (STFT, 75 % overlap). Delay N samples."""

    N, H = 1024, 256

    def __init__(self, fs):
        self.freqs = np.fft.fftfreq(self.N, 1 / fs)
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)
        self.key = None
        self.gain = None
        self.reset()

    def reset(self):
        self.inp = np.zeros(self.N - self.H, np.complex64)
        self.ola = np.zeros(self.N, np.complex64)
        self.pending = np.zeros(self.H, np.complex64)
        self.active = False

    def process(self, x, tune_hz, depth, lo_edge, bin_hz, version):
        """x = channel with the tuned frequency at 0 Hz; depth = spur_profile over the band; version changes with it."""
        self.active = True
        key = (tune_hz, version)
        if key != self.key:
            self.key = key
            db = np.interp(self.freqs + tune_hz, lo_edge + np.arange(len(depth)) * bin_hz, depth, left=0, right=0)
            self.gain = (10 ** (-db / 20)).astype(np.float32)
        N, H, w = self.N, self.H, self.win
        buf = np.concatenate((self.inp, x))
        nf = (len(buf) - N) // H + 1
        # all frames of the block in one FFT (complex64), then overlap-added in N / H strided steps
        segs = np.lib.stride_tricks.sliding_window_view(buf, N)[::H][:nf] * w
        y = scipy_fft.ifft(scipy_fft.fft(segs, axis=1, overwrite_x=True) * self.gain, axis=1, overwrite_x=True)
        y *= w / np.float32(1.5)                                       # Hann² at 75 % = 1.5
        acc = np.zeros(nf * H + N, np.complex64)
        acc[:N] = self.ola
        for j in range(N // H):
            acc[j * H:j * H + nf * H].reshape(nf, H)[:] += y[:, j * H:(j + 1) * H]
        out = acc[:nf * H]
        self.ola = acc[nf * H:nf * H + N].copy()
        self.inp = buf[nf * H:]
        allout = np.concatenate((self.pending, out))
        self.pending = allout[len(x):]
        return allout[:len(x)]


AFI_DEFAULT_HZ = 1750.0  # Hz, mirror point of the audio frequency inversion (f -> 2*AFI - f)
AFI_MIN_HZ, AFI_MAX_HZ = 500.0, 4000.0


class FreqInverter:
    """Audio frequency inversion (voice inversion scrambler / descrambler).
    The audio band 0 .. 2·F is mirrored around F: low-pass at 2·F, multiply by a 2·F carrier, low-pass again
    (removes the upper image). The operation is its own inverse, so the same block scrambles and descrambles."""

    def __init__(self):
        self.key = None
        self.phase = 0.0

    def _setup(self, fs, hz):
        self.key = (fs, hz)
        self.carrier = min(2 * hz, 0.45 * fs)        # the carrier must stay below Nyquist
        taps = 255
        self.h = lowpass(self.carrier * 0.97, fs, taps).astype(np.float32)
        self.hist1 = np.zeros(taps - 1, np.float32)
        self.hist2 = np.zeros(taps - 1, np.float32)
        self.phase = 0.0

    def process(self, x, fs, hz):
        if self.key != (fs, hz):
            self._setup(fs, hz)
        buf = np.concatenate((self.hist1, x))
        self.hist1 = buf[-len(self.hist1):]
        y = np.convolve(buf, self.h, mode="valid")
        step = 2 * np.pi * self.carrier / fs
        y = y * (2 * np.cos(self.phase + step * np.arange(len(y))))
        self.phase = (self.phase + step * len(y)) % (2 * np.pi)
        buf = np.concatenate((self.hist2, y.astype(np.float32)))
        self.hist2 = buf[-len(self.hist2):]
        return np.clip(np.convolve(buf, self.h, mode="valid"), -1, 1).astype(np.float32)


PASS_ORDER = 6             # Butterworth order of the HPF key (and the TSQ high-pass): 36 dB per octave
LPF_DEFAULT_HZ, LPF_MIN_HZ, LPF_MAX_HZ = 3000.0, 100.0, 15000.0
HPF_DEFAULT_HZ, HPF_MIN_HZ, HPF_MAX_HZ = 300.0, 20.0, 5000.0


class PassFilter:
    """Audio low-pass or high-pass (HPF key, TSQ), an IIR because a FIR would need thousands of taps at a low
    cutoff. Input (n, 2). A change of the cutoff or on/off crossfades over one block, so it does not click."""

    def __init__(self, btype):
        from scipy.signal import butter, sosfilt
        self.btype = btype
        self._butter, self._sosfilt = butter, sosfilt
        self.key = None             # (fs, hz) of the running filter, None = off
        self.sos = self.zi = None

    def _run(self, x):
        if self.sos is None:
            return x
        y, self.zi = self._sosfilt(self.sos, x, axis=0, zi=self.zi)
        return y

    def process(self, x, fs, hz):
        """hz = cutoff, or None = off (passes the input through)."""
        y = self._run(x)
        key = (fs, hz) if hz else None
        if key != self.key:
            self.key = key
            self.sos = self.zi = None
            if key:
                # a low sample rate has a low Nyquist: the cutoff stays below it
                self.sos = self._butter(PASS_ORDER, min(hz, 0.45 * fs), self.btype, fs=fs, output="sos")
                self.zi = np.zeros((len(self.sos), 2, x.shape[1]))
            ramp = np.linspace(0.0, 1.0, len(x))[:, None]
            y = y * (1 - ramp) + self._run(x) * ramp
        return y


LPF_TRANSITION_HZ = 150.0  # LPF key: FIR transition band (−6 dB at the cutoff, ~−75 dB 100 Hz above), like the channel filter


class SharpLowpass:
    """LPF key: a linear-phase FIR (windowed sinc, Blackman), as steep as the channel filter, instead of a soft IIR.
    Input (n, 2). Same interface as PassFilter: hz = None is off, a change crossfades over one block. Delay
    (taps − 1) / 2 samples (~17 ms at 32 kHz)."""

    def __init__(self):
        from scipy.signal import oaconvolve
        self._conv = oaconvolve
        self.key = None             # (fs, hz) of the running filter, None = off
        self.h = self.hist = None

    @staticmethod
    def taps(fs):
        return int(5.5 * fs / LPF_TRANSITION_HZ) | 1

    def _run(self, x):
        if self.h is None:
            return x
        buf = np.concatenate((self.hist, x))
        self.hist = buf[len(buf) - (len(self.h) - 1):]
        return self._conv(buf, self.h[:, None], mode="valid", axes=0)

    def process(self, x, fs, hz):
        """hz = cutoff (−6 dB), or None = off (passes the input through)."""
        y = self._run(x)
        key = (fs, hz) if hz else None
        if key != self.key:
            self.key = key
            self.h = self.hist = None
            if key:
                n = self.taps(fs)
                self.h = lowpass(min(hz, 0.45 * fs), fs, n).astype(np.float64)
                self.hist = np.zeros((n - 1, x.shape[1]))
            ramp = np.linspace(0.0, 1.0, len(x))[:, None]
            y = y * (1 - ramp) + self._run(x) * ramp
        return y


HUM_MODES = ("AM", "LSB", "USB")     # HUM key: mains hum of the station (a transmitter, its studio), like the notch
HUM_BASES = (50, 60)                # Hz: the mains of the transmitter (Europe, Asia, Africa 50; the Americas 60)
HUM_WIDTH_DEFAULT_HZ, HUM_WIDTH_MIN_HZ, HUM_WIDTH_MAX_HZ = 4.0, 1.0, 8.0   # width of each notch (−3 dB)


HUM_TRACK_HZ = 1.0                  # the mains of the transmitter is followed this far from 50 / 60 Hz
HUM_WIN_S = 0.5                     # tracking window: the phase of each harmonic in its two halves gives the offset
HUM_HARMONICS = (1, 2, 3, 4, 5, 6)  # multiples of the base used for tracking (100 Hz = 2: rectified mains)
HUM_MAX_HZ = 3000.0                 # notches looked for up to here
HUM_GATE_S = 1.0                    # a harmonic is notched while it is a steady tone over this time …
HUM_GATE_LO, HUM_GATE_HI = 0.4, 0.7  # … coherent / notch power from LO (off) to HI (fully on); hum ~1, speech / noise ~0.1
HUM_SUB = 16                        # demodulation in sub-blocks of this many samples (baseband at fs / 16)
HUM_GATE_OVER = 4.0                 # … and the tone at least this much (6 dB) over the median notch power of all harmonics


class HumFilter:
    """HUM key: narrow notches at the mains frequency of the station and its multiples (50, 100, 150 … Hz; rectified
    mains: 100, 200, 300 …), but only on the harmonics where the hum really is. Each harmonic k·f is demodulated
    (x · e^−jφk, in sub-blocks of HUM_SUB samples: one matrix product for all of them), low-passed to the notch width
    (two poles, −3 dB full width = width) and put back (only the harmonics in use, at the full rate); that estimate is
    subtracted. A harmonic is notched only while its estimate is a steady tone: the coherent mean over HUM_GATE_S
    against the power in the notch – hum (a steady tone) ~1, speech and noise ~0.1 – standing over the other harmonics. The old comb notched all ~60
    harmonics up to 3 kHz at once and rang every 20 ms in the speech it took out (an echo); now 2–8 notches.
    The mains of a transmitter is not exactly 50 Hz (49.96 Hz measured on 6050 kHz): f follows the hum, from the
    phase step of its harmonics between the two halves of a 0.5 s window (only while hum is there).
    removed_db: how much the filter takes out now."""

    def __init__(self):
        self.key = None
        self.removed_db = 0.0
        self.f = 0.0
        self.active = 0                           # harmonics notched now

    def _setup(self, fs, base, width):
        self.f = float(base)
        self.base, self.width = base, width
        self.kk = np.arange(1, int(min(HUM_MAX_HZ, fs / 2 - 100) / (base - HUM_TRACK_HZ)) + 1, dtype=float)
        nk = len(self.kk)
        self.ph = np.zeros(nk)                    # phase of each harmonic's oscillator (continuous over f changes)
        self.za = np.zeros((2, nk), complex)      # notch low-pass state (two poles)
        self.coh = np.zeros(nk, complex)          # slow coherent mean of the demodulated harmonic
        self.pwr = np.full(nk, 1e-20)             # slow mean power in the notch
        self.gate = np.zeros(nk)                  # 0 … 1: how much of each notch is used
        self.last_est = np.zeros(nk, complex)     # the last sub-block estimate (interpolation into the next block)
        self._wkey = None
        self.pin = self.pout = 1e-12
        self.tn = 0                # sample in the tracking window
        self.tza = np.zeros(len(HUM_HARMONICS), complex)
        self.tzb = np.zeros(len(HUM_HARMONICS), complex)
        self.pw = 0.0

    def reset(self):
        self.key = None

    def _track(self, x, fs):
        """Sums of the harmonics in the two halves of the window; at its end f moves by the measured offset."""
        win = int(HUM_WIN_S * fs)
        half = win // 2
        k = np.array(HUM_HARMONICS, float)
        i = 0
        while i < len(x):
            m = min(len(x) - i, (half if self.tn < half else win) - self.tn)
            c = x[i:i + m]
            n = self.tn + np.arange(m)
            e = np.exp(-2j * np.pi * np.outer(k, n) * self.f / fs)
            z = e @ c
            if self.tn < half:
                self.tza += z
            else:
                self.tzb += z
            self.pw += float(np.dot(c, c))
            self.tn += m
            i += m
            if self.tn >= win:
                # a harmonic k·(f + δ) turns by 2π k δ half / fs between the halves
                w = np.abs(self.tza) * np.abs(self.tzb)
                hum = float(np.sum(np.abs(self.tza) ** 2 + np.abs(self.tzb) ** 2)) * 2 / half / max(self.pw, 1e-12)
                if hum > 0.01:                    # hum at least −20 dB of the audio: worth following
                    dk = np.angle(self.tzb * np.conj(self.tza)) * fs / (2 * np.pi * k * half)
                    delta = float(np.sum(w * k * k * dk) / max(np.sum(w * k * k), 1e-30))
                    self.f = float(np.clip(self.f + 0.7 * delta, self.base - HUM_TRACK_HZ, self.base + HUM_TRACK_HZ))
                self.tn, self.pw = 0, 0.0
                self.tza[:] = 0
                self.tzb[:] = 0

    def process(self, x, fs, base=50, width=HUM_WIDTH_DEFAULT_HZ):
        from scipy.signal import lfilter
        key = (fs, base, width)
        if key != self.key:
            self.key = key
            self._setup(fs, base, width)
        x = np.asarray(x, np.float64)
        m = len(x)
        if m == 0:
            return x.astype(np.float32)
        self._track(x, fs)
        kk = self.kk[self.kk * self.f < min(HUM_MAX_HZ, fs / 2 - 100)]
        nk = len(kk)
        w = 2 * np.pi * kk * self.f / fs                           # rad per sample of each harmonic
        # every harmonic demodulated in sub-blocks of L samples (one matrix product): baseband at fs / L
        L = HUM_SUB
        ns = -(-m // L)
        xs = np.zeros(ns * L)
        xs[:m] = x
        if self._wkey != (L, self.f, nk):
            self._wkey = (L, self.f, nk)
            self._W = np.exp(-1j * np.outer(np.arange(L), w))      # L × nk
        b = (xs.reshape(ns, L) @ self._W) / L                      # ns × nk
        if m % L:
            b[-1] *= L / (m % L)                                   # the padded last sub-block
        b *= np.exp(-1j * (self.ph[None, :nk] + np.outer(np.arange(ns) * L, w)))
        # two poles (the neighbour harmonics 50 Hz away leak in at ~−48 dB, one pole only ~−28 dB); each pole set so
        # that the pair has the −3 dB full width = width (a pair of equal poles: −3 dB at 0.644 of one pole's corner)
        a = np.exp(-np.pi * self.width / 0.644 * L / fs)
        est, self.za[:, :nk] = lfilter([(1 - a) ** 2], [1, -2 * a, a * a], b, axis=0, zi=self.za[:, :nk])
        # steady tone over the other harmonics? (coherent mean against the power in the notch, slow)
        beta = np.exp(-m / fs / HUM_GATE_S)
        self.coh[:nk] = beta * self.coh[:nk] + (1 - beta) * b.mean(axis=0)
        self.pwr[:nk] = beta * self.pwr[:nk] + (1 - beta) * np.mean(np.abs(est) ** 2, axis=0)
        tone = np.abs(self.coh[:nk]) ** 2
        ratio = tone / np.maximum(self.pwr[:nk], 1e-30)
        new = np.clip((ratio - HUM_GATE_LO) / (HUM_GATE_HI - HUM_GATE_LO), 0.0, 1.0)
        new[tone < HUM_GATE_OVER * float(np.median(self.pwr[:nk]))] = 0.0   # a random steady bit of weak noise: not hum
        old = self.gate[:nk].copy()
        self.gate[:nk] = new
        self.active = int(np.sum(new > 0.5))
        # the hum put back at the full rate only for the harmonics in use: estimate interpolated between sub-blocks
        hum = np.zeros(m)
        use = np.flatnonzero((new > 0) | (old > 0))
        if len(use):
            n = np.arange(m)
            centres = np.concatenate(([-L / 2], np.arange(ns) * L + L / 2))
            ramp = np.arange(1, m + 1) / m
            for k in use:
                prev = self.last_est[k]
                re = np.interp(n, centres, np.concatenate(([prev.real], est[:, k].real)))
                im = np.interp(n, centres, np.concatenate(([prev.imag], est[:, k].imag)))
                g = old[k] + (new[k] - old[k]) * ramp                # no click when a notch comes or goes
                hum += 2 * g * (re * np.cos(self.ph[k] + w[k] * n) - im * np.sin(self.ph[k] + w[k] * n))
        self.last_est[:nk] = est[-1]
        self.ph[:nk] = (self.ph[:nk] + w * m) % (2 * np.pi)
        out = x - hum
        self.pin = 0.9 * self.pin + 0.1 * float(np.mean(x * x) + 1e-12)
        self.pout = 0.9 * self.pout + 0.1 * float(np.mean(out ** 2) + 1e-12)
        self.removed_db = max(0.0, 10 * np.log10(self.pin / self.pout))
        return out.astype(np.float32)


SAM_SIDEBANDS = ("dsb", "lsb", "usb")   # SAM key: both sidebands, or only the lower / upper one (an interferer on the other side)
SAM_CARRIER_HZ = 30.0      # bandwidth of the carrier filter: the flywheel that holds the phase through a carrier fade
SAM_FLL_GAIN = 0.5         # block-rate frequency loop: share of the measured offset corrected each block
SAM_MAX_OFFSET_HZ = 400.0  # the loop follows a carrier at most this far from the tuned frequency
SAM_LEVEL_MS = 60.0        # carrier level taken out of the audio (DC); the level itself is left to the ALC: a carrier
                           # AGC (audio / carrier) would boost the audio exactly when a selective fade takes the carrier
SAM_LOW_HZ = 60.0          # SB-L / SB-U: audio from this frequency up (the carrier itself stays out)


class SyncAM:
    """SAM key (AM mode): synchronous AM. The carrier is recovered by a narrow filter (SAM_CARRIER_HZ) behind an NCO
    that a block-rate frequency loop keeps on the carrier; the channel is demodulated coherently with its phase, so a
    carrier weaker than its sidebands in a selective fade does not distort (the envelope detector does). The level of
    the audio is left to the ALC. Sideband: "dsb" = both, "lsb" / "usb" = only one, through a complex band-pass of that
    side (an interferer on the other side stays out)."""

    def __init__(self, fs):
        from scipy.signal import lfilter
        self._lfilter = lfilter
        self.fs = fs
        self.a = np.exp(-2 * np.pi * SAM_CARRIER_HZ / fs)
        self.al = np.exp(-1000.0 / (SAM_LEVEL_MS * fs))
        self.sb_key = None
        self.reset()

    def reset(self):
        self.f = 0.0                      # NCO frequency (Hz): the carrier offset found by the loop
        self.ph = 0.0
        self.zi = np.zeros(1, np.complex128)
        self.zl = np.zeros(1)
        self.hist = None
        self.locked = False

    def _sb_filter(self, bw, sb):
        key = (bw, sb)
        if key != self.sb_key:
            self.sb_key = key
            taps = 511
            width = max(bw / 2 - SAM_LOW_HZ, 300.0)
            mid = (SAM_LOW_HZ + width / 2) * (1 if sb == "usb" else -1)
            n = np.arange(taps) - (taps - 1) / 2
            self.h = (lowpass(width / 2, self.fs, taps) * np.exp(2j * np.pi * mid / self.fs * n)).astype(np.complex64)
            self.hist = np.zeros(taps - 1, np.complex64)
        return self.h

    def process(self, ch, bw, sb="dsb"):
        n = len(ch)
        fs = self.fs
        # NCO: the carrier offset found so far taken out
        ph = self.ph + 2 * np.pi * self.f / fs * np.arange(n)
        x = ch.astype(np.complex128) * np.exp(-1j * ph)
        self.ph = float((self.ph + 2 * np.pi * self.f / fs * n) % (2 * np.pi))
        # carrier: narrow one-pole filter (it keeps the phase while the carrier fades)
        c, self.zi = self._lfilter([1 - self.a], [1, -self.a], x, zi=self.zi)
        # frequency loop: the rest of the offset from the phase steps of the carrier, corrected over the next blocks
        if n > 1:
            step = np.angle(np.sum(c[1:] * np.conj(c[:-1])))
            self.f = float(np.clip(self.f + SAM_FLL_GAIN * step * fs / (2 * np.pi), -SAM_MAX_OFFSET_HZ, SAM_MAX_OFFSET_HZ))
            self.locked = abs(step * fs / (2 * np.pi)) < 5.0
        y = x * np.exp(-1j * np.angle(c))          # coherent: the carrier on the real axis
        re = y.real
        if sb == "dsb":
            lvl, self.zl = self._lfilter([1 - self.al], [1, -self.al], re, zi=self.zl)
            return re - lvl                          # the carrier (DC) out
        h = self._sb_filter(bw, sb)                  # one sideband: the band-pass starts above the carrier
        buf = np.concatenate((self.hist, y.astype(np.complex64)))
        self.hist = buf[-(len(h) - 1):]
        return 2 * np.convolve(buf, h, mode="valid").real


class Channel:
    """Channel filter, demodulation and AGC at rate fs (= input / DECIM)."""

    def __init__(self, fs):
        self.fs = fs
        self.taps = 255
        self.hist = np.zeros(self.taps - 1, np.complex64)
        self.prev = np.complex64(1)
        self.bfo_phase = 0.0
        self.dc = 0.0
        self.level = 1e-4
        self.hang = 0
        self.alc_reset()
        self.mode = None
        self.bw = None
        self.filt = None         # filter width when narrower than bw (DSD FILTER), None = bw
        self.h = None
        self.notch_on = False
        self.notch = AutoNotch(fs)
        self.nr_on = False       # DNR key: spectral noise reduction
        self.sam = SyncAM(fs)    # SAM key: synchronous AM (mode AM)
        self.hum = HumFilter()   # HUM key: comb notch of the mains hum of the station
        self.hum_on = False
        self.hum_base, self.hum_width = 50, HUM_WIDTH_DEFAULT_HZ
        self.sam_on = False
        self.sam_sb = "dsb"
        self.nr = SpectralNR(fs)
        self.nr_algo = nrx.ALGO_DEFAULT     # DNR algorithm: wiener (SpectralNR), nr4 (nrx.SpecBleach)
        self.nr4 = nrx.SpecBleach(fs)
        self.tnf = audiofx.Tnf()      # TNF key: notches fixed on radio frequencies (offsets from the tuned one)
        self.tnf_offsets = []
        self.tnf_width = audiofx.TNF_WIDTH_DEFAULT_HZ
        self.apf = audiofx.Apf()      # APF key (CW): peak filter on the pitch
        self.apf_on = False
        self.apf_width = audiofx.APF_WIDTH_DEFAULT
        self.agc_on = True       # off = fixed gain frozen when turned off (volume only with the slider)
        self.fixed_level = None
        self.lim_on = False      # soft limiter (DNR key)
        self.last_gain = None    # gain at the end of the last block (smooth gain)
        self.smooth_on = True    # smooth gain (SET › AGC+ section); off = the gain steps every block
        self.exp_on = False      # expander (DNR key)
        self.exp_depth_db = EXP_DEPTH_DEFAULT_DB
        self.exp_sens = EXP_SENS_DEFAULT
        self.exp_hold_s = EXP_HOLD_S   # manual hold (AUTO off)
        self.exp_gain = 1.0
        self.exp_hold = 0
        self.exp_key = None      # (fs, mode, bw) the detector STFT was set up for
        self.exp_auto = True     # EXP AUTO: sensitivity, hold and depth set by themselves
        self.exp_fast = True     # EXP FAST (default on): opens sooner, holds weak speech (EXP_FAST_*), audio delayed one hop
        self.alc_norm = (ALC_HANG_MS, ALC_DECAY_MS)            # ALC (hold ms, rise time constant ms)
        self.alc_fast = (ALC_FAST_HANG_MS, ALC_FAST_DECAY_MS)  # … while FAST (ALC switch, or NTH EXP FAST)
        self.alc_fast_on = False                               # ALC switch SLOW / FAST (default SLOW)
        self.exp_la = None       # FAST look-ahead: (the last hop of audio, its gains) not played yet
        self.ea_sens = EXP_SENS_DEFAULT
        self.ea_hold_s = EXP_AUTO_HOLD[2]
        self.ea_depth = EXP_DEPTH_DEFAULT_DB
        self.ea_snr = None
        self._ea_reset()
        self.gain_steps = []     # AGC+ LINK (alclink.py): [index in the next process() input, linear factor]
        self.link_s = None       # … the step response of the channel filter (configure)
        self.alc_plus = True     # ALC+ (ALCP_*): follows QSB
        self.qsb_a = float(np.exp(-2 * np.pi * ALCP_AM_HZ / fs))
        self.qsb_c, self.qsb_slow = 0.0, None   # ALC+ AM: the fast carrier (last sample), its slow level

    def gain_step(self, pos, db):
        """AGC+ LINK: the input steps by db from its sample pos (index in the next process() input; may be later)."""
        self.gain_steps.append([float(pos), 10 ** (db / 20), False, False, False])

    def _pre_alc_delay(self):
        """Samples between the input of process() and the input of the ALC: the channel FIR and the STFT stages."""
        d = (self.taps - 1) / 2
        if self.notch_on and self.mode in NOTCH_MODES:
            d += self.notch.N
        if self.nr_on and self.mode in DNR_MODES:
            d += self.nr_now().N
        return d

    def _scale_state(self, k, pos):
        """The level-dependent state of the stages before and around the ALC, by the factor k (AGC+ LINK); pos: the
        step in this block's input. DNR moves its noise at its frame (link_step), the ALC its state at its sample in
        agc()."""
        k2 = k * k
        live = self.nr_now() if self.nr_on and self.mode in DNR_MODES else None
        for nr in (self.nr, self.nr4):
            if nr.link_step is not None:          # one still waiting: at once
                nr.scale(nr.link_step[1])
                nr.link_step = None
            if nr is live:
                d = (self.taps - 1) / 2 + (self.notch.N if self.notch_on and self.mode in NOTCH_MODES else 0)
                nr.link_step = [pos + d, k2]
            else:
                nr.scale(k2)
        if getattr(self, "exp_s", None) is not None:
            self.exp_s, self.exp_nfb = self.exp_s * k2, self.exp_nfb * k2
        if self.fixed_level is not None:          # ALC off: the fixed gain follows too (the level heard stays)
            self.fixed_level *= k

    def nr_now(self):
        """The noise reduction of the chosen DNR algorithm."""
        return self.nr4 if self.nr_algo == "nr4" else self.nr

    def configure(self, mode, bw, filt=None):
        """filt: the filter width, if it differs from bw (the FM deviation scale still follows bw)."""
        if (mode, bw, filt) == (self.mode, self.bw, self.filt):
            return
        self.mode, self.bw, self.filt = mode, bw, filt
        # Narrow filters (CW, FM 500 Hz) need a longer FIR (Blackman transition band ~ 5.5·fs/taps).
        taps = 1023 if mode == "CW" or bw < 2500 else 255
        if taps != self.taps:
            self.taps = taps
            self.hist = np.zeros(taps - 1, np.complex64)
        n = np.arange(self.taps) - (self.taps - 1) / 2
        if mode in ("LSB", "USB"):
            # Complex band-pass: low-pass shifted to the centre of the SSB passband.
            width = max(bw - SSB_LOW_CUT, 300.0)
            mid = SSB_LOW_CUT + width / 2
            if mode == "LSB":
                mid = -mid
            h = lowpass(width / 2, self.fs, self.taps) * np.exp(2j * np.pi * mid / self.fs * n)
        else:
            h = lowpass((filt or bw) / 2, self.fs, self.taps)
        self.h = h.astype(np.complex64)
        a = np.abs(self.h)
        self.link_s = np.cumsum(a) / a.sum()       # AGC+ LINK: how a gain step comes out of the filter (0 → 1)
        self.level = 1e-4
        self.alc_reset()
        self.gain_steps = []
        self.last_gain = None
        self.exp_gain, self.exp_hold = 1.0, 0
        self.exp_key = None
        self._ea_reset()
        self.dc = 0.0
        self.notch.reset()
        self.nr.reset()
        self.nr4.reset()
        self.sam.reset()
        self.hum.reset()

    def process(self, x):
        """Returns (audio float32 in ±1, channel power in dBFS)."""
        am_cut, alc_steps = None, []
        if self.gain_steps:                       # AGC+ LINK: a tuner gain step reaches this block
            am_cut, alc_steps = self._steps_now(len(x))
        buf = np.concatenate((self.hist, x))
        self.hist = buf[-(self.taps - 1):]
        ch = np.convolve(buf, self.h, mode="valid").astype(np.complex64)
        pw = np.abs(ch) ** 2
        power = float(np.mean(pw)) + 1e-20
        smeter = 10 * np.log10(power)
        self.sub_db = 10 * np.log10(pw.reshape(SQUELCH_SUB, -1).mean(axis=1) + 1e-20)   # for the squelch
        if self.tnf_offsets:                            # TNF: after the S-meter and squelch, which see the band as it is
            ch = self.tnf.process(ch, self.fs, self.tnf_offsets, self.tnf_width)

        if self.mode == "FM":
            prev = np.concatenate(([self.prev], ch[:-1]))
            self.prev = ch[-1]
            audio = np.angle(ch * np.conj(prev)) * (self.fs / (2 * np.pi * fm_deviation(self.bw)))
            return np.clip(audio * 0.5, -1, 1).astype(np.float32), smeter

        if self.mode == "AM":
            env = np.abs(ch)
            gv, k = None, 1.0
            if am_cut is not None:                # AGC+ LINK: the carrier steps with the gain at its sample, no thump
                i, k = am_cut                     # (i: the middle of the step, spread over the filter length)
                s = self.link_s if self.link_s is not None else np.ones(1)
                gv = np.ones(len(env), np.float32)
                a = i - len(s) // 2
                gv[max(a, 0):] = k
                lo, hi = max(a, 0), min(a + len(s), len(env))
                if hi > lo:
                    gv[lo:hi] = 1 + (k - 1) * s[lo - a:hi - a]
            en = env if gv is None else env / gv  # the envelope in the gain before the step
            if self.alc_plus and self.agc_on:     # ALC+: the carrier is the reference of the fading
                c, ratio = self._am_qsb(en)
                if self.sam_on:
                    audio = self.sam.process(ch, self.bw, self.sam_sb) * ratio
                else:                             # the fast carrier is also the DC: a fade does not thump
                    audio = (en - c) * ratio * (1.0 if gv is None else gv)
                self.dc = float(c[-1])
            elif self.sam_on:
                audio = self.sam.process(ch, self.bw, self.sam_sb)
            else:
                # Carrier = DC component of the envelope; the first block sets it at once, then it is tracked.
                m = float(en.mean())
                self.dc = m if self.dc == 0.0 else 0.6 * self.dc + 0.4 * m
                audio = env - self.dc * (1.0 if gv is None else gv)
            if gv is not None:
                self.dc *= k
                self.qsb_c *= k
                if self.qsb_slow is not None:
                    self.qsb_slow *= k
        elif self.mode == "CW":
            # BFO: the signal on the tuned frequency (0 Hz) is shifted to CW_PITCH so it is heard as a tone.
            step = 2 * np.pi * CW_PITCH / self.fs
            bfo = np.exp(1j * (self.bfo_phase + step * np.arange(len(ch)))).astype(np.complex64)
            self.bfo_phase = (self.bfo_phase + step * len(ch)) % (2 * np.pi)
            audio = (ch * bfo).real
        else:
            audio = ch.real
        audio = audio.astype(np.float32)
        if self.hum_on and self.mode in HUM_MODES:      # first: the hum would push the ALC and confuse NF and DNR
            audio = self.hum.process(audio, self.fs, self.hum_base, self.hum_width)
        else:
            self.hum.removed_db = 0.0
        if self.notch_on and self.mode in NOTCH_MODES:   # before the AGC, so whistles do not push the gain down
            audio = self.notch.process(audio)
        else:
            self.notch.notched = self.notch.tones = 0
        if self.nr_on and self.mode in DNR_MODES:       # after NF (a whistle is not noise), before the ALC
            audio = self.nr_now().process(audio)
        else:
            self.nr.reduction_db = self.nr4.reduction_db = 0.0
        if self.apf_on and self.mode in audiofx.APF_MODES:     # after DNR, before the ALC (it levels the narrow tone)
            audio = self.apf.process(audio, self.fs, CW_PITCH, self.apf_width)
        if self.agc_on:
            self.fixed_level = None
            out = self.agc(audio, steps=alc_steps)
            drive = LIM_DRIVE
        else:
            # Without AGC: gain from the last AGC level (at most 40 dB, so it does not roar after starting with AGC off).
            if self.fixed_level is None:
                self.fixed_level = max(self.level, AGC_TARGET / 100)
            out = audio * (AGC_TARGET / self.fixed_level)
            drive = 1.0
        if self.exp_on:
            out = self.expander(out, audio)
        if self.lim_on:
            return soft_limit(out * drive).astype(np.float32), smeter
        return np.clip(out, -1, 1), smeter

    @staticmethod
    def _apply(x, gains, prev, block, instant_up):
        """x times the block gains as a smooth curve: a linear ramp over each block, except the direction that has to
        be at once (ALC: a falling gain, expander: an opening one), which is set at the block start."""
        starts = np.concatenate(([prev], gains[:-1])).astype(np.float32)
        now = gains > starts if instant_up else gains < starts
        starts[now] = gains[now]
        t = (np.arange(1, block + 1, dtype=np.float32) / block)[None, :]
        g = (starts[:, None] + (gains - starts)[:, None] * t).ravel()
        if len(g) < len(x):
            g = np.concatenate((g, np.full(len(x) - len(g), gains[-1], np.float32)))
        return x * g

    def alc_reset(self):
        """ALC click and noise floor state (a new mode or filter)."""
        self.alc_pre = None              # inside a possible click: (level and hold before it, its blocks so far)
        self.alc_rise = None             # the last block rose the level: (level and hold before it)
        self.nf_min, self.nf_n, self.nf_pw, self.nf_cr = (np.inf, 0.0), 0, 0.0, 0.0   # nf_min: (power, crest)
        self.nf_hist = deque(maxlen=ALC_NF_SEGS)
        self.nf = 0.0                    # noise floor RMS (0 = not known yet)
        self.alc_carry = []              # AGC+ LINK: steps to move the ALC state by at the next block start
        self.alcp_win = deque(maxlen=max(1, round(ALCP_WIN_MS / 1000 * self.fs / AGC_BLOCK)))   # ALC+: last peaks
        self.qsb_c, self.qsb_slow = 0.0, None

    def _steps_now(self, n):
        """AGC+ LINK: of the gain steps waiting, what reaches this block of n samples: the state of DNR / NTH moved
        now, (sample, factor) of the AM carrier step, [(ALC input sample the step starts at, factor)] for agc() (it
        comes out of the channel filter over its length, link_s). The rest waits."""
        fir, delay = (self.taps - 1) / 2, self._pre_alc_delay()
        am_cut, alc, keep = None, [], []
        for st in self.gain_steps:               # [pos, k, state moved, AM carrier moved, ALC told]
            pos, k = st[0], st[1]
            if not st[2] and pos < n:
                self._scale_state(k, pos)
                st[2] = True
            if not st[3] and pos + fir < n:
                if self.mode == "AM":
                    am_cut = (int(max(0, pos + fir)), k)
                st[3] = True
            if not st[4] and pos + delay - fir < n:   # (the filter spreads the step over ±fir samples)
                alc.append((int(round(pos + delay - fir)), k))
                st[4] = True
            if not all(st[2:]):
                st[0] -= n
                keep.append(st)
        self.gain_steps = keep
        return am_cut, alc

    def _am_qsb(self, en):
        """ALC+ in AM: the carrier (the envelope low-passed at ALCP_AM_HZ, below the audio) against its slow level
        (ALCP_AM_SLOW_S); the audio times slow / fast puts a fade back at once, at most ALCP_AM_MAX_DB either way.
        Returns (the carrier per sample, the ratio)."""
        a = self.qsb_a
        if self.qsb_c == 0.0:
            self.qsb_c = float(en[:64].mean())
        c, _ = _lfilter([1 - a], [1, -a], en, zi=[a * self.qsb_c])
        self.qsb_c = float(c[-1])
        m = float(c.mean())
        if self.qsb_slow is None:
            self.qsb_slow = m
        else:
            self.qsb_slow += (1 - np.exp(-len(en) / self.fs / ALCP_AM_SLOW_S)) * (m - self.qsb_slow)
        lim = 10 ** (ALCP_AM_MAX_DB / 20)
        ratio = self.qsb_slow / np.clip(c, self.qsb_slow / lim, self.qsb_slow * lim)
        return c, ratio.astype(np.float32)

    def _alc_shift(self, k):
        """AGC+ LINK: the ALC state (level, noise floor, click detector) moved by the input step k."""
        k2 = k * k
        self.level *= k
        if self.alc_pre is not None:
            self.alc_pre = (self.alc_pre[0] * k, *self.alc_pre[1:])
        if self.alc_rise is not None:
            self.alc_rise = (self.alc_rise[0] * k, self.alc_rise[1])
        self.nf *= k
        self.nf_pw *= k2
        if np.isfinite(self.nf_min[0]):
            self.nf_min = (self.nf_min[0] * k2, self.nf_min[1])
        self.nf_hist = deque(((p * k2, c) for p, c in self.nf_hist), maxlen=ALC_NF_SEGS)
        self.alcp_win = deque((p * k for p in self.alcp_win), maxlen=self.alcp_win.maxlen)

    def agc(self, x, target=AGC_TARGET, steps=()):
        """Block AGC with fast attack, hold and slow decay. The gain rises smoothly (a linear ramp over the block) and
        falls at once at the block start (the loud onset masks the step). A short click does not leave the gain down
        (ALC_IMPULSE_*), and the gain stops rising at the noise floor (ALC_NOISE_DB)."""
        block = AGC_BLOCK
        nb = len(x) // block
        if nb == 0:
            return x
        # AGC+ LINK: from where a gain step comes out of the filter to the next block start after it the input is put
        # back to the level before it (along the filter's step response, to the sample), and at that block start the
        # ALC state moves by the step (_alc_shift). Past the end of this block it goes on in the next one.
        shift, frozen = {}, set()
        if self.alc_carry or steps:
            x = x.copy()
            s = self.link_s if self.link_s is not None else np.ones(1)
            pend = self.alc_carry + [[idx, 1 / (1 + (k - 1) * s), k] for idx, k in steps]   # [start, multipliers, k]
            self.alc_carry = []
            for start, m, k in pend:
                end = start + len(m)
                b = max(0, -(-end // block))
                stop = b * block if b < nb else max(len(x), end)
                if stop > end:
                    m = np.concatenate((m, np.full(stop - end, 1 / k)))
                lo, hi = max(start, 0), min(stop, len(x))
                if hi > lo:
                    x[lo:hi] *= m[lo - start:hi - start].astype(np.float32)
                    # through the step the ALC does not attack: the put-back level is not exact over the filter's
                    # length (noise peaks, the shape of the step), and a peak there would hold the gain down
                    frozen.update(range(lo // block, min(-(-hi // block), nb)))
                if b < nb:
                    shift[b] = shift.get(b, 1.0) * k
                else:
                    self.alc_carry.append([start - len(x), m, k])
        blocks = x[:nb * block].reshape(nb, block)
        peaks = np.abs(blocks).max(axis=1)
        rms = np.sqrt(np.mean(blocks.astype(np.float64) ** 2, axis=1))
        # NTH EXP FAST: the level comes back up faster after a loud part (weak speech is loud again sooner); the noise
        # it lifts between words is turned down by the expander
        fast = self.alc_fast_on or (self.exp_on and self.exp_fast)
        hang_ms, decay_ms = self.alc_fast if fast else self.alc_norm
        decay = np.exp(-block / self.fs / (decay_ms / 1000))
        hang_blocks = int(hang_ms / 1000 * self.fs / block)
        imp_max = max(1, round(ALC_IMPULSE_MS / 1000 * self.fs / block))
        imp_k, imp_end = 10 ** (ALC_IMPULSE_DB / 20), 10 ** (ALC_IMPULSE_END_DB / 20)
        nf_seg = max(1, round(ALC_NF_SEG_S * self.fs / block))
        floor_k = ALC_NF_CREST * 10 ** (ALC_NOISE_DB / 20)
        gains = np.empty(len(peaks), np.float32)
        level, pre, rise = self.level, self.alc_pre, self.alc_rise
        plus = self.alc_plus and self.mode in ALCP_MODES      # ALC+ in SSB / CW (AM: by the carrier, _am_qsb)
        plus_k = 10 ** (ALCP_SNR_DB / 20)
        plus_rise = np.exp(-block / self.fs / (ALCP_RISE_MS / 1000))
        for i, p in enumerate(peaks):
            if i in shift:
                self.level, self.alc_pre, self.alc_rise = level, pre, rise
                self._alc_shift(shift[i])
                level, pre, rise = self.level, self.alc_pre, self.alc_rise
            if i in frozen and p < level * imp_k:        # AGC+ LINK: through a gain step the state holds
                gains[i] = target / max(level, self.nf * floor_k)   # (a real onset 6 dB over it is still caught)
                continue
            # noise floor: minimum statistics of the power smoothed over ~8 blocks (one block alone dips too deep)
            # and its crest factor: noise has ~2.2–2.5, a steady tone (carrier, FT8, RTTY) 1.4 and is not a floor
            r2 = rms[i] * rms[i]
            cr = p / rms[i] if rms[i] > 0 else 0.0
            if self.nf_pw:
                self.nf_pw = pw = self.nf_pw + ALC_NF_SMOOTH * (r2 - self.nf_pw)
                self.nf_cr = cr = self.nf_cr + ALC_NF_SMOOTH * (cr - self.nf_cr)
            else:
                self.nf_pw, self.nf_cr = pw, cr = r2, cr
            if pw < self.nf_min[0]:
                self.nf_min = (pw, cr)
            self.nf_n += 1
            if self.nf_n >= nf_seg:
                self.nf_hist.append(self.nf_min)
                self.nf_min, self.nf_n = (np.inf, 0.0), 0
                noise = [m for m, c in self.nf_hist if c >= ALC_NF_NOISE_CREST]
                self.nf = float(np.sqrt(min(noise))) if noise else 0.0
            if plus:
                self.alcp_win.append(p)
            if pre is not None:
                if p < pre[0] * imp_end:                 # down again soon: a click, as if it had not come
                    level, self.hang = pre[0], max(pre[1] - pre[2], 0)
                    pre = None
                elif pre[2] >= imp_max:                  # it lasts: a signal
                    pre = None
                else:
                    pre = (pre[0], pre[1], pre[2] + 1)
            if p > level:
                if pre is None and p > level * imp_k:
                    # the filter rings before a click too: a small rise just before it belongs to the click
                    pre = (*(rise or (level, self.hang)), 1)
                rise = (level, self.hang)
                level = p
                self.hang = hang_blocks
            else:
                rise = None
                if plus:
                    m = max(self.alcp_win)
                if plus and m < level and self.nf and m > self.nf * floor_k * plus_k:
                    level = max(level * plus_rise, m)     # ALC+: a fade (the signal is still there), no hold
                elif self.hang > 0:
                    self.hang -= 1
                else:
                    level = max(level * decay, 1e-6)
            gains[i] = target / max(level, self.nf * floor_k)
        self.level, self.alc_pre, self.alc_rise = level, pre, rise
        prev = gains[0] if self.last_gain is None else self.last_gain
        self.last_gain = float(gains[-1])
        if not self.smooth_on:                                         # old block steps
            g = np.repeat(gains, block)
            if len(g) < len(x):
                g = np.concatenate((g, np.full(len(x) - len(g), gains[-1], np.float32)))
            return x * g
        return self._apply(x, gains, prev, block, instant_up=False)

    def _ea_reset(self):
        """EXP AUTO statistics (a new mode or filter); the learned sensitivity, hold and depth stay."""
        n = int(EXP_AUTO_WIN_S / (EXP_FRAME_S / 2))
        self.ea = {"sp": deque(maxlen=n), "nz": deque(maxlen=n), "ep_len": 0, "ep_speech": 0, "last_ep": 0,
                   "since_close": None, "near": 0, "quiet": 0, "upd": 0, "fast": None}   # fast: frames left, None = set it

    def exp_retune(self):
        """Another frequency: the statistics of the old one go, AUTO adapts fast (called by the receiver thread)."""
        self._ea_reset()

    def exp_info(self):
        """The values EXP uses now (AUTO: set by themselves), for the state."""
        auto = self.exp_auto
        return {"auto": auto, "sens": round(self.ea_sens if auto else self.exp_sens, 1),
                "depth_db": round(self.ea_depth if auto else self.exp_depth_db, 1),
                "hold_ms": round(1000 * (self.ea_hold_s if auto else self.exp_hold_s)),
                "snr_db": None if self.ea_snr is None else round(self.ea_snr, 1)}

    def _exp_setup(self):
        """STFT of the expander detector for this rate and passband: frame ~16 ms, hop half of it; the bins of the
        audio passband (SSB / AM up to the filter edge, CW around the pitch), within EXP_BAND_HZ."""
        n = int(2 ** round(np.log2(EXP_FRAME_S * self.fs)))
        f = np.fft.rfftfreq(n, 1 / self.fs)
        if self.mode in ("LSB", "USB"):
            lo, hi = SSB_LOW_CUT, self.bw
        elif self.mode == "CW":
            lo, hi = CW_PITCH - self.bw / 2, CW_PITCH + self.bw / 2
        else:
            lo, hi = 0.0, self.bw / 2
        band = (f >= max(lo, EXP_BAND_HZ[0])) & (f <= min(hi, EXP_BAND_HZ[1]))
        if band.sum() < 3:                       # a very narrow filter: at least the 3 bins nearest its middle
            band = np.zeros(len(f), bool)
            band[np.argsort(np.abs(f - (lo + hi) / 2))[:3]] = True
        self.exp_n, self.exp_band = n, band
        self.exp_win = np.hanning(n)
        self.exp_hist = np.zeros(n - n // 2)     # the end of the last frame (frames overlap by half)
        self.exp_pend = np.zeros(0)               # samples after the last full hop
        self.exp_s = self.exp_nfb = None          # smoothed bin powers and their noise floors
        self.exp_la = None
        self.exp_key = (self.fs, self.mode, self.bw)

    def expander(self, x, audio):
        """Downward expander (soft noise gate) of DNR with a spectral voice detector. Every ~8 ms the last ~16 ms of
        `audio` (before any gain, so gain independent) go through an FFT; each bin of the passband has its own noise
        floor (minimum statistics, down EXP_NF_DOWN_DB_S, up EXP_NF_UP_DB_S). Speech has harmonics that stand out
        of their bins by EXP_BIN_DB even at a low overall SNR, noise is flat: a frame where more than the threshold
        fraction of bins stands out (set by the sensitivity) opens the gate at once, a frame over half of it keeps it
        open; EXP_HOLD_S after the last one the gain falls to −exp_depth_db in EXP_RELEASE_S. The whole broadband
        level jumps too much in band-limited noise to tell it from speech at HF signal-to-noise ratios."""
        if getattr(self, "exp_key", None) != (self.fs, self.mode, self.bw):
            self._exp_setup()
        n, hop = self.exp_n, self.exp_n // 2
        data = np.concatenate((self.exp_pend, audio.astype(np.float64)))
        nh = len(data) // hop
        lp = len(self.exp_pend)
        floor = 10 ** (-self.exp_depth_db / 20)
        if nh:
            full = np.concatenate((self.exp_hist, data[:nh * hop]))
            idx = np.arange(nh)[:, None] * hop + np.arange(n)[None, :]
            pw = np.abs(np.fft.rfft(full[idx] * self.exp_win, axis=1)[:, self.exp_band]) ** 2
            self.exp_hist = full[len(full) - (n - hop):]
            hop_s = hop / self.fs
            up = 10 ** (EXP_NF_UP_DB_S / 10 * hop_s)
            up_fast = 10 ** (EXP_AUTO_FAST_NF_UP_DB_S / 10 * hop_s)
            down = 10 ** (-EXP_NF_DOWN_DB_S / 10 * hop_s)
            k = 10 ** (EXP_BIN_DB / 10)
            auto = self.exp_auto
            sens = self.ea_sens if auto else self.exp_sens
            thr = EXP_FRAC_MAX * (EXP_FRAC_MIN / EXP_FRAC_MAX) ** ((min(max(sens, 1), 10) - 1) / 9)
            if auto:
                floor = 10 ** (-self.ea_depth / 20)
            if self.exp_s is None:                       # start / new filter: the median frame is the floor
                self.exp_s = np.median(pw, axis=0) + 1e-20
                self.exp_nfb = self.exp_s.copy()
            s, nfb = self.exp_s, self.exp_nfb
            fast_mode = self.exp_fast
            smooth = EXP_FAST_SMOOTH if fast_mode else EXP_SMOOTH
            keep = EXP_FAST_KEEP if fast_mode else 2.0
            hold_s = self.ea_hold_s if auto else self.exp_hold_s
            hold_hops = int(round((max(hold_s, EXP_FAST_HOLD_MIN_S) if fast_mode else hold_s) / hop_s))
            rel = 10 ** (-(self.ea_depth if auto else self.exp_depth_db)
                         / ((EXP_FAST_RELEASE_S if fast_mode else EXP_RELEASE_S) / hop_s) / 20)
            gains = np.empty(nh, np.float32)
            eg = self.exp_gain
            fpow = pw.sum(axis=1)                        # band power of each frame (before any gain)
            ea = self.ea
            if ea["fast"] is None:
                ea["fast"] = int(EXP_AUTO_FAST_S / hop_s)
            for i in range(nh):
                fast = auto and ea["fast"] > 0
                if fast:
                    ea["fast"] -= 1
                m2 = 2.0 if fast else 1.0                # fast start: double steps
                s = smooth * s + (1 - smooth) * pw[i]
                nfb = np.where(s < nfb, np.maximum(s, nfb * down), nfb * (up_fast if fast else up))
                frac = float(np.mean(s > nfb * k))
                speech = frac > thr
                if speech:
                    if self.exp_hold == 0 and eg < 1.0:  # a new opening
                        if auto and ea["since_close"] is not None and ea["since_close"] * hop_s < EXP_CHOP_S \
                                and ea["last_ep"] * hop_s >= EXP_CHOP_S:
                            self.ea_hold_s = min(EXP_AUTO_HOLD[1], self.ea_hold_s + EXP_AUTO_HOLD_STEP * m2)   # chop: hold longer
                            hold_hops = int(round((max(self.ea_hold_s, EXP_FAST_HOLD_MIN_S) if fast_mode else self.ea_hold_s) / hop_s))
                            ea["quiet"] = 0
                        ea["ep_len"], ea["ep_speech"] = 0, 0
                    eg = 1.0
                    self.exp_hold = hold_hops
                    ea["ep_speech"] += 1
                elif frac > thr / keep and eg >= 1.0:    # hysteresis: a weaker frame keeps it open
                    self.exp_hold = hold_hops
                elif self.exp_hold > 0:
                    self.exp_hold -= 1
                else:
                    if eg >= 1.0:                        # the end of an opening: it starts to close
                        if auto and ea["ep_speech"] <= 2:
                            self.ea_sens = max(EXP_AUTO_SENS[0], self.ea_sens - EXP_AUTO_FALSE_STEP * m2)   # noise blip
                        ea["last_ep"], ea["since_close"] = ea["ep_len"], 0
                    eg = max(floor, eg * rel)
                if eg >= 1.0 or self.exp_hold > 0:
                    ea["ep_len"] += 1
                elif ea["since_close"] is not None:
                    ea["since_close"] += 1
                if speech:                               # SNR statistics (AUTO and manual, shown in Now)
                    ea["sp"].append(fpow[i])
                elif eg <= floor * 1.01 and frac < thr / 4:
                    ea["nz"].append(fpow[i])
                ea["upd"] += 1
                if ea["upd"] * hop_s >= EXP_AUTO_UPDATE_S:       # the SNR (AUTO: and the depth from it), every 0.2 s
                    ea["upd"] = 0
                    if len(ea["sp"]) >= EXP_AUTO_MIN_FRAMES and len(ea["nz"]) >= EXP_AUTO_MIN_FRAMES:
                        self.ea_snr = float(10 * np.log10(np.median(ea["sp"]) / max(np.median(ea["nz"]), 1e-30)))
                        if auto:
                            lo, hi, f_ = EXP_AUTO_DEPTH
                            self.ea_depth += (1.0 if fast else 0.3) * (min(max(f_ * self.ea_snr, lo), hi) - self.ea_depth)
                if auto:
                    if self.exp_hold == 0 and eg < 1.0 and thr / 2 < frac <= thr:   # weak speech missed?
                        ea["near"] += 1
                        if ea["near"] >= EXP_AUTO_WEAK_N:
                            self.ea_sens = min(EXP_AUTO_SENS[1], self.ea_sens + EXP_AUTO_WEAK_STEP * m2)
                            ea["near"] = 0
                    elif frac < thr / 4:
                        ea["near"] = max(0, ea["near"] - 1)
                    ea["quiet"] += 1
                    if ea["quiet"] * hop_s > 3.0:        # 3 s without a chop: the hold shrinks back
                        self.ea_hold_s = max(EXP_AUTO_HOLD[0], self.ea_hold_s - 0.01)
                        ea["quiet"] = 0
                gains[i] = eg
            self.exp_s, self.exp_nfb = s, np.maximum(nfb, 1e-20)
            # gain of each sample: hop i covers data[i*hop:(i+1)*hop] (its frame ends there, so the opening is
            # in time for the syllable); the first lp samples of data were played by the last call already
            g = np.empty(len(x), np.float32)
            prev = self.exp_gain
            pos = 0
            for i in range(nh):
                end = (i + 1) * hop - lp
                if end <= 0:
                    prev = gains[i]
                    continue
                seg = end - pos
                if gains[i] >= prev:
                    g[pos:end] = gains[i]                                  # opening: at once
                else:
                    g[pos:end] = np.linspace(prev, gains[i], seg + 1, dtype=np.float32)[1:]
                prev, pos = gains[i], end
            g[pos:] = prev
            self.exp_gain = float(eg)
        else:
            g = np.full(len(x), self.exp_gain, np.float32)
        self.exp_pend = data[nh * hop:]
        if not self.exp_fast:
            self.exp_la = None
            return x * g
        # FAST look-ahead: the audio goes out one hop later, each sample with the highest gain of the next hop, so an
        # opening reaches back before the syllable (the closing comes a hop later, which only helps the word's end)
        d = self.exp_n // 2
        if self.exp_la is None or len(self.exp_la[0]) != d:
            self.exp_la = (np.zeros(d, np.float32), np.full(d, g[0] if len(g) else self.exp_gain, np.float32))
        xx = np.concatenate((self.exp_la[0], x.astype(np.float32)))
        gg = np.concatenate((self.exp_la[1], g))
        n = len(x)
        gm = np.lib.stride_tricks.sliding_window_view(gg, d + 1).max(axis=1)[:n]
        self.exp_la = (xx[n:], gg[n:])
        return xx[:n] * gm


def channel_setup(chan, c, mode, bw, dsd=False):
    """The AUDIO keys and settings of a VFO (config c) onto a Channel: the same for the live audio and RETRO."""
    filt = float(c.get("dsd_filter", DSD_BW)) if dsd else None
    chan.configure("FM" if dsd else mode, bw, filt if filt in DSD_FILTERS and filt != bw else None)
    chan.notch_on = bool(c.get("notch", False))
    chan.notch.set(c.get("notch_db", NOTCH_DB_DEFAULT), c.get("notch_tau_s", NOTCH_TAU_DEFAULT_S))
    chan.agc_on = bool(c.get("audio_agc", True))
    chan.nr_on = bool(c.get("dnr", False))                # DNR key: spectral noise reduction
    sam_on = bool(c.get("sam", False))                    # SAM key: synchronous AM
    if sam_on and not chan.sam_on:
        chan.sam.reset()
    chan.sam_on = sam_on
    chan.hum_on = bool(c.get("hum", False))               # HUM key: comb notch of the mains hum
    chan.hum_base = int(c.get("hum_base", 50)) if c.get("hum_base") in HUM_BASES else 50
    chan.hum_width = float(c.get("hum_width", HUM_WIDTH_DEFAULT_HZ))
    chan.sam_sb = c.get("sam_sb", "dsb") if c.get("sam_sb") in SAM_SIDEBANDS else "dsb"
    chan.nr.level = chan.nr4.level = int(c.get("dnr_level", DNR_LEVEL_DEFAULT))
    chan.nr_algo = c.get("dnr_algo", nrx.ALGO_DEFAULT) if c.get("dnr_algo") in nrx.ALGOS else nrx.ALGO_DEFAULT
    # TNF only in AM, SSB and CW (the key is dimmed in the other modes; the notches are kept for them)
    chan.tnf_offsets = [n - c["tune_hz"] for n in c.get("tnf_hz", [])] if c.get("tnf") and mode in TNF_MODES and not dsd else []
    chan.tnf_width = float(c.get("tnf_width", audiofx.TNF_WIDTH_DEFAULT_HZ))
    chan.apf_on = bool(c.get("apf", False))
    chan.apf_width = int(c.get("apf_width", audiofx.APF_WIDTH_DEFAULT))
    dyn = bool(c.get("dyn", False))                       # NTH key (config "dyn"): the parts ticked in SETTINGS › AUDIO
    chan.lim_on = dyn and bool(c.get("dyn_lim", True))
    chan.exp_on = dyn and bool(c.get("dyn_exp", True))
    chan.exp_depth_db = float(c.get("dyn_exp_db", EXP_DEPTH_DEFAULT_DB))
    chan.exp_sens = float(c.get("dyn_exp_sens", EXP_SENS_DEFAULT))
    chan.exp_hold_s = float(c.get("dyn_exp_hold_ms", 1000 * EXP_HOLD_S)) / 1000
    chan.exp_auto = bool(c.get("dyn_exp_auto", True))
    chan.exp_fast = bool(c.get("dyn_exp_fast", True))
    chan.alc_norm = (float(c.get("alc_hang_ms", ALC_HANG_MS)), float(c.get("alc_decay_ms", ALC_DECAY_MS)))
    chan.alc_fast_on = bool(c.get("alc_fast", False))
    chan.alc_plus = bool(c.get("alc_plus", True))
    chan.alc_fast = (float(c.get("alc_fast_hang_ms", ALC_FAST_HANG_MS)),
                     float(c.get("alc_fast_decay_ms", ALC_FAST_DECAY_MS)))
    chan.smooth_on = bool(c.get("agc_smooth", True))


def audio_pass(c, lpf, hpf, audio, fs):
    """LPF and HPF keys (config c) with the filters of one demodulator (SharpLowpass, PassFilter). Runs also in the
    block after switching off, for the crossfade."""
    lp = float(c.get("lpf_hz", LPF_DEFAULT_HZ)) if c.get("lpf") else None
    hp = float(c.get("hpf_hz", HPF_DEFAULT_HZ)) if c.get("hpf") else None
    if lp is None and hp is None and lpf.key is None and hpf.key is None:
        return audio
    mono = audio.ndim == 1                          # 2 channels always: WFM changes between mono and stereo
    x = np.stack((audio, audio), axis=1) if mono else audio
    x = hpf.process(lpf.process(x, fs, lp), fs, hp)
    return np.clip(x[:, 0] if mono else x, -1, 1).astype(np.float32)   # overshoot must not wrap in 16 bits


def wide_noise_db(power):
    """The noise floor of the whole band (dB, relative): the median of the FFT points without the edges and the centre.
    Carriers and narrow signals are in a few points only, so the median ignores them; a wide noise such as the Sun
    lifts all points. Thousands of points: far smoother than the power in a narrow filter."""
    n = len(power)
    e, d = int(n * WIDE_EDGE), max(1, int(n * WIDE_DC))
    p = np.concatenate((power[e:n // 2 - d], power[n // 2 + d:n - e]))
    return float(10 * np.log10(np.median(p) + 1e-20))


class Receiver:
    """Thread that reads from the dongle and produces waterfall lines and audio."""

    def __init__(self, cfg, on_row, on_audio, on_status, on_baseband=None, on_demod=None, on_meter=None, on_dsd=None,
                 on_drm=None):
        self.cfg = cfg
        cfg.setdefault("bandwidth", {}).setdefault("CW", 500)
        cfg["bandwidth"].setdefault("WFM", 200000)
        cfg["bandwidth"][DSD_MODE] = DSD_BW
        cfg["bandwidth"][DRM_MODE] = DRM_BW
        cfg["bandwidth"][FREEDV_MODE] = FREEDV_BW
        sq = cfg.get("squelch")
        if not isinstance(sq, dict):               # older version: one level for FM and WFM
            cfg["squelch"] = {} if sq is None else {"FM": float(sq), "WFM": float(sq)}
        if str(cfg["device"]) not in cfg.get("dongles", {}):
            self._save_profile()
        self.on_row = on_row
        self.on_audio = on_audio
        self.on_baseband = on_baseband
        self.on_demod = on_demod
        self.on_dsd = on_dsd      # DSD mode: gets the discriminator, returns the voice
        self.on_drm = on_drm      # DRM mode: gets the channel baseband, returns the decoded audio
        self.on_freedv = None     # FREEDV mode: gets the channel baseband, returns the decoded voice; app.py sets it
        self.on_tetra = None      # (audio, rate) -> the audio to be heard while the TETRA decoder is on; app.py sets it
        self.on_voice = None      # (audio float, squelch envelope or None = open, rate): app.py sets it (ATC)
        self.sq_env = None
        self.on_raw = None        # raw dongle samples (VDL2), set by app.py
        self.want_rows = None     # () -> bool, set by app.py: False = no browser takes the waterfall rows (all paused / none)
        self.on_spurs = None      # LEARN finished: the settings have to be saved, set by app.py
        self.spur_learning = False
        self.spur_found = None    # lines found by the last LEARN
        self.spur_learned_at = time.monotonic()   # the last LEARN (or SP switched on): the next one SPUR_RELEARN_S later
        self.spur_version = 0     # changes with the learned lines: the filters are rebuilt
        self.on_status = on_status
        self.save_cfg = lambda: None    # the settings to the disk (app.py)
        self.on_meter = on_meter   # S-meter level of every block; the status goes out only every 0.2 s
        self.on_wide = None        # wide noise of every block (wide_noise_db), set by app.py: SUN NOISE › Meter WIDE
        self.lock = threading.Lock()
        self.pending = {}
        self.status = "stopped"
        self.error = None
        self.gains = []
        self.wide_dec = None      # () -> bool, app.py: a decoder that takes more of the channel than a voice is on
        self.raw_bw = None        # () -> Hz, app.py: the band around the tuned frequency that a decoder of the raw samples needs (AIS)
        self.owner_gain = False   # app.py: a community source, its owner (and the owner's AGC+) sets the gain: no AGC+ here
        self.has_bias_tee = cfg.get("driver", "rtl") in ("rtl", "rtltcp", "airspy")
        self.has_rtl_agc = cfg.get("driver", "rtl") in ("rtl", "rtltcp")
        self.smeter = -150.0
        self.sagc = SmartAgc()
        self.tx_blank, self.tx_blank_until, self._blank_was = False, 0.0, False   # FT-897 transmitting (set_tx_blank)
        self._agc_spec_t = 0.0
        self.gain_glitch = 0                    # blocks left that may carry the transient of a tuner gain step (WFM: mono)
        self.wf_comp = wfcomp.GainComp()        # WF GAIN COMP: the rows corrected for the tuner gain
        self.alc_link = alclink.GainStepLink()  # AGC+ LINK: the audio ALC follows the gain steps of AGC+
        self.sq_open, self.sq_hang, self.sq_gain = True, 0, 1.0
        self.tsq = ToneSquelch()                 # TSQ-C / TSQ-D: CTCSS / DCS detector (tonesq.py)
        self.tsq_hpf = PassFilter("highpass")    # with a tone squelch on, the tone is not heard
        self.tone_open, self.tone_key = None, None   # set tone / code received; None = no tone squelch now
        self.asq_hist, self.asq_key, self.asq_floor = [], None, None   # auto squelch: (time, dB) and noise floor
        self.asq_spec, self.wf_power = None, None   # auto squelch: noise in the channel from the spectrum (dBFS)
        self.dropped = 0
        self.opened = 0
        self.sdr = None
        self.dev_tuner_min = None   # lower tuning limit reported by the opened dongle (None = by the driver)
        self.dev_tuner_max = None   # upper limit reported by the device (SpyServer)
        self.thread = None
        self._stop = threading.Event()
        self._wake = threading.Event()      # SpyServer pause: wakes the receiver thread to connect again
        # VFO chaining (iqshare.py): the owner of the dongle sends its blocks to iq_server (set by app.py);
        # a chained VFO (cfg["chain"]) follows the owner's centre, LO and sample rate.
        self.iq_server = None
        self.share_seq = 0          # block number sent with the blocks (NC of another VFO sees a lost block)
        self.nc = None              # NC noise canceller of this VFO (noisecancel.Session, set by app.py)
        self.spy_server = None      # SpyServer of this VFO for SDR# / SDR++ (spyshare.py, set by app.py)
        self.shared_lo = None
        self.out_of_band = False
        # IQ PLAYER (iqplay.py): a file played instead of the dongle; set by app.py, the VFO's own settings kept aside
        self.player = None
        self.iq_saved = None
        self.iq_snapshot = None     # the whole setting before the file: BACK TO VFO puts it back (iqplay.py)
        self.atune = AutoTune(self._autotune_done)   # ATU: click -> exact carrier (autotune.py)
        self.scan = Scanner()                        # SCAN tab: memory scanner (scanner.py), runs in _loop
        self.mw = multiwatch.MultiWatch(self)        # MULTIWATCH: more demodulators in the band (multiwatch.py)

    def _autotune_done(self, old_hz, new_hz):
        """Autotune result (from its thread): retune only if nobody has tuned elsewhere meanwhile."""
        if self.cfg["tune_hz"] == old_hz and not self.pending.get("tune_hz"):
            self.update({"tune_hz": float(new_hz)})

    @property
    def chained(self):
        return bool(self.cfg.get("chain"))

    @property
    def follows(self):
        """The centre and the sample rate come from elsewhere: the owner VFO (chained) or an IQ file (IQ PLAYER)."""
        return self.chained or self.player is not None

    # --- control from the web page (applied in the receiver thread between reads) ---

    def net_pausable(self):
        """SpyServer VFO with its own connection: can be paused (disconnected) from the network icon of the VFO display."""
        return self.cfg.get("driver", "rtl") == "spyserver" and not self.chained

    def update(self, changes):
        if "net_pause" in changes:
            changes = dict(changes)                 # (the caller's dict stays whole: app.py saves the settings by it)
            # pause = disconnect from the SpyServer (frees its client slot, no data); kept in the settings
            pause = bool(changes.pop("net_pause")) and self.net_pausable()
            with self.lock:
                self.cfg["net_pause"] = pause
                if pause and self.status not in ("paused", "error"):
                    self.pending["reset"] = True    # the loop closes the connection, then waits (_run)
            self._log("SpyServer paused (disconnected)" if pause else "SpyServer resumed")
            self._wake.set()
        with self.lock:
            self.pending.update(changes)
            if changes.get("autotune_go"):
                self.atune.arm()                    # "listen" at once, before the receiver thread starts the job
            # Dongle in error (e.g. wrong LO -> frequency outside the tuner range): dongle setting changes
            # are written immediately, so the next open attempt uses them and the error can be fixed in SET.
            if self.status == "error":
                for k in ("lo_offset_hz", "upconv", "ppm"):
                    if k in changes:
                        self.cfg[k] = changes[k]
                if self.pending.pop("iq_stop", None) and self.player is not None:
                    # IQ PLAYER, BACK TO VFO while in error: no loop to take it, so at once
                    self.player = None
                    self.cfg.update(self.iq_saved or {})
                    self.iq_saved = None
                    self._wake.set()

    @property
    def fs(self):
        return float(self.cfg["sample_rate"])

    def lo_for(self, tune_hz):
        """Upconverter LO for the given frequency: HF goes through the converter, VHF/UHF directly to the dongle.
        upconv: "auto" (converter up to UPCONV_MAX_HZ), "on" (always), "off" (never)."""
        mode = self.cfg.get("upconv", "auto")
        if mode == "off" or (mode == "auto" and tune_hz >= UPCONV_MAX_HZ):
            return 0.0
        return float(self.cfg.get("lo_offset_hz", 0))

    @property
    def lo(self):
        if self.player is not None:
            return 0.0                              # IQ file: its centre is the real frequency
        if self.chained and self.shared_lo is not None:
            return self.shared_lo                   # the owner VFO decides the upconverter LO
        return self.lo_for(self.cfg["tune_hz"])

    @property
    def tuner_min(self):
        # the opened dongle knows it better (RTL-SDR Blog V4 from 500 kHz); kept while the dongle is reopened
        return self.dev_tuner_min or TUNER_LIMITS[self.cfg.get("driver", "rtl")][0]

    @property
    def tuner_max(self):
        return self.dev_tuner_max or TUNER_LIMITS[self.cfg.get("driver", "rtl")][1]

    # Settings that belong to a specific dongle (converter, LO, crystal correction).
    PROFILE_KEYS = ("upconv", "lo_offset_hz", "ppm")

    def _save_profile(self):
        c = self.cfg
        c.setdefault("dongles", {})[str(c["device"])] = {
            "upconv": c.get("upconv", "auto"), "lo_offset_hz": c.get("lo_offset_hz", 0), "ppm": c.get("ppm", 0)}

    def _load_profile(self):
        """After switching dongles: its saved settings; a new dongle takes over the current ones."""
        c = self.cfg
        p = c.get("dongles", {}).get(str(c["device"]))
        if p:
            c.update({k: p[k] for k in self.PROFILE_KEYS if k in p})
        else:
            self._save_profile()
        if not self.tuner_min <= c["tune_hz"] + self.lo <= self.tuner_max:
            # E.g. an HF frequency on a dongle without a converter -> switch to 2 m.
            c["tune_hz"], c["mode"] = 145.5e6, "FM"
            self._recenter(c["tune_hz"])

    def start(self):
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="sdr", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self.thread:
            self.thread.join(timeout=3)

    def _net_ratio(self):
        """rtl_tcp / spyserver (rtltcp.py, spyserver.py): share of the samples arriving; logged when the network starts / stops keeping up."""
        from rtltcp import SLOW_RATIO
        r = getattr(self.sdr, "net_ratio", None) if self.status == "running" else None
        slow = r is not None and r < SLOW_RATIO
        if slow != getattr(self, "_net_slow", False):
            self._net_slow = slow
            self._log(f"network too slow: only {r * 100:.0f} % of the samples arrive (the server drops the rest);"
                      " lower the sample rate or use a faster link" if slow else "network keeps up again")
        return r

    def _log(self, msg):
        """A line in the server log (data/server_logs; serverlog.py adds the time and the VFO letter)."""
        serial = self.cfg.get("serial")
        print(f"dongle {serial}: {msg}" if serial else msg, flush=True)

    def _failed(self, err):
        """A failed open or a dongle that stopped sending: logged (not every retry), USB reset when it keeps failing."""
        self.fail_streak += 1
        n = self.fail_streak
        if n == 1 or err != self.fail_last:
            self._log(f"error: {err} (retrying every few seconds)")
        elif n % USB_RESET_EVERY == 0:
            self._log(f"error: {err} (still failing, attempt {n})")
        self.fail_last = err
        if self.cfg.get("driver", "rtl") == "rtl" and not self.chained and self.player is None and (
                n == USB_RESET_AFTER or (n > USB_RESET_AFTER and (n - USB_RESET_AFTER) % USB_RESET_EVERY == 0)):
            ok, how = reset_usb(self.cfg.get("serial"))
            self._log(f"USB reset {'done' if ok else 'failed'}: {how}")
            if not ok and not self.fail_hint:
                self.fail_hint = True
                self._log("if it does not recover: unplug and plug in the dongle (or run RADIMCOM as administrator)")

    def _run(self):
        self.fail_streak, self.fail_last, self.fail_hint = 0, None, False
        while not self._stop.is_set():
            if self.player is None and self.cfg.get("driver") == "none" and not self.chained:
                # no SDR assigned (paths.no_source_setup): no device, no samples – silent, an empty waterfall
                # (an IQ file can still be played: IQ PLAYER)
                if self.status != "no source":
                    self.sdr, self.error, self.status = None, None, "no source"
                    self.on_status()
                self._wake.wait(1)
                self._wake.clear()
                continue
            if self.cfg.get("net_pause") and self.net_pausable() and self.player is None:
                # SpyServer paused: no connection until the network icon is clicked again
                with self.lock:
                    self.pending.pop("reset", None)
                self.sdr = None
                self.error = None
                self.status = "paused"
                self.on_status()
                while self.cfg.get("net_pause") and not self._stop.is_set() and self.player is None:
                    self._wake.wait(1)
                    self._wake.clear()
                continue
            sdr = None
            reader = None
            failed = None
            try:
                self.status = "opening dongle"
                sdr = self.player or open_device(self.cfg)   # IQ PLAYER: the file is the dongle
                self.sdr = sdr
                self.opened += 1
                self.gains = sdr.gains
                c0 = self.cfg
                if c0.get("smart_agc") and not self.chained and self.gains and c0.get("gain", "auto") == "auto":
                    c0["gain"] = self.gains[len(self.gains) // 2]   # AGC+ (on by default) needs a tuner gain to start from
                    c0["rtl_agc"] = False
                self.has_bias_tee, self.has_rtl_agc = sdr.has_bias_tee, sdr.has_rtl_agc
                self.dev_tuner_min = getattr(sdr, "tuner_min_hz", None)
                self.dev_tuner_max = getattr(sdr, "tuner_max_hz", None)
                self._configure(sdr)
                if hasattr(sdr, "calibrate"):
                    # LimeSDR: DC and IQ calibration when opening (may fail on HF, does not matter).
                    self.status = "calibrating"
                    self.on_status()
                    sdr.calibrate()
                sdr.reset_buffer()
                blocks = audiolat.StampQueue(maxsize=24)   # stamps the blocks for SETTINGS › RADIMCOM › AUDIO LATENCY
                self.dropped = 0

                def on_block(raw):
                    try:
                        blocks.put_nowait(raw)
                    except queue.Full:
                        self.dropped += 1

                reader = threading.Thread(target=sdr.read_async, args=(on_block,), name="sdr-usb", daemon=True)
                reader.start()
                self.error = None
                self.status = "running"
                self._loop(sdr, blocks, reader)
            except ResetRequested:
                self.status = "restarting dongle"
                self.on_status()
            except Exception as e:  # device error: show it and try again
                self.error = failed = str(e)
                self.status = "error"
                self.on_status()
            finally:
                if sdr:
                    # a dongle that fell off the USB can make the driver crash here (OSError: access violation):
                    # without this the thread ended and the VFO stayed frozen instead of trying again
                    try:
                        if reader:
                            sdr.cancel_async()
                            reader.join(timeout=3)
                    except OSError as e:
                        self._log(f"stopping the dongle failed: {e}")
                    try:
                        sdr.close()
                    except OSError as e:
                        self._log(f"closing the dongle failed: {e} (if it does not recover: restart RADIMCOM)")
            if failed and not self._stop.is_set():
                self._failed(failed)                # after close: a USB reset needs the dongle closed
                self._wake.clear()
                self._wake.wait(5)                  # (a pause from the network icon ends the wait)

    def _configure(self, sdr):
        c = self.cfg
        if hasattr(sdr, "set_full_iq"):             # SpyServer: FULL IQ, the narrow I/Q, bit depth (spyserver.py), before the rate
            dev = sdr.shared_center(c["center_hz"] + self.lo)
            if dev is not None:                     # another client controls it: into the band it receives now
                self._log(f"shared SpyServer receives {dev / 1e6:.4f} MHz now: the VFO is tuned there")
                c["center_hz"] = c["tune_hz"] = dev - self.lo
            sdr.set_full_iq(c.get("spy_full_iq", False))
            sdr.set_iq_bw(*self._spy_iq_bw())
            sdr.set_bits(c.get("spy_bits", 16))
            sdr.set_channel(c["tune_hz"] + self.lo)
        sdr.set_sample_rate(c["sample_rate"])
        sdr.set_ppm(c.get("ppm", 0))
        sdr.set_gain(c.get("gain", "auto"))
        sdr.set_rtl_agc(c.get("rtl_agc", False))
        sdr.set_bias_tee(c.get("bias_tee", False))
        sdr.set_center_freq(c["center_hz"] + self.lo)
        # ±10 kHz, so that the 18 kHz filter (AM/FM) also passes; less at a low sample rate (alias).
        self.dec_cutoff = min(10000.0, self.fs / DECIM / 3)
        self.dec = Decimator(self.fs, cutoff=self.dec_cutoff)
        self.chan = Channel(self.fs / DECIM)
        self.binaural = audiofx.Binaural()      # BIN key: pseudo-stereo of CW / SSB / AM
        self.spur = SpurFilter(self.fs / DECIM)
        self.nb = NoiseBlanker()
        self.spur_mask, self.spur_depth, self.spur_grid, self.spur_settings = None, None, None, None
        self.spur_acc, self.spur_n, self.spur_acc_key = None, 0, None
        self.spur_ema, self.spur_ema_key, self.spur_ema_n = None, None, 0
        self.afi = FreqInverter()
        self.lpf = SharpLowpass()               # LPF key: steep FIR (HPF stays IIR, a FIR at 20 Hz would be too long)
        self.hpf = PassFilter("highpass")
        self.wfm, self.wfm_key = None, None
        self.phase = 0.0
        self._mix = None                        # (step, rotation over one block) of the channel mixer (_loop)
        self.win = np.hanning(WF_FFT).astype(np.float32)
        self.wf_norm = 1.0 / (self.win.sum() ** 2)
        self.win2 = np.hanning(WF_FFT2).astype(np.float32)
        self.wf_norm2 = 1.0 / (self.win2.sum() ** 2)
        self.view_start = None
        self.dc_zi = None
        self.view_key = None
        self.view_req = None
        self.deep_job = None                    # deep zoom: what _waterfall left for _deep_rows (after the channel)
        self.deep_buf, self.deep_tune = None, None   # the last WF_DEEP channel samples and the frequency they were mixed to
        self.win_deep = np.hanning(WF_DEEP).astype(np.float32)
        self.wf_norm_deep = 1.0 / (self.win_deep.sum() ** 2)
        self.spy_cal = None                     # SpyServer FFT: dB level matched to the narrow I/Q (_spy_fft)

    def _apply_pending(self, sdr):
        with self.lock:
            changes, self.pending = self.pending, {}
        if not changes:
            return
        c = self.cfg
        if "iq_stop" in changes:
            # IQ PLAYER, BACK TO VFO: the own settings back, the dongle opened again (in this thread: no block of the
            # file overwrites them any more)
            self.player = None
            c.update(self.iq_saved or {})
            self.iq_saved = None
            raise ResetRequested()
        if self.follows:
            # the dongle belongs to the owner VFO (or an IQ file plays): centre, sample rate and device are not ours to change
            for k in ("center_hz", "sample_rate", "device"):
                changes.pop(k, None)
        if "sample_rate" in changes and changes["sample_rate"] != c["sample_rate"]:
            c["sample_rate"] = changes["sample_rate"]
            self._recenter(c["tune_hz"])
            self._configure(sdr)
        if "spy_full_iq" in changes and hasattr(sdr, "set_full_iq"):
            # SpyServer FULL IQ: the whole band as I/Q, or the narrow I/Q of the channel + the FFT of the server
            c["spy_full_iq"] = changes["spy_full_iq"]
            sdr.set_full_iq(c["spy_full_iq"])
            if c["spy_full_iq"] and abs(c["tune_hz"] - c["center_hz"]) > self._usable() / 2 * 0.9:
                self._recenter(c["tune_hz"])
                sdr.set_center_freq(c["center_hz"] + self.lo)
        if "spy_bits" in changes and hasattr(sdr, "set_bits"):
            c["spy_bits"] = changes["spy_bits"]
            sdr.set_bits(c["spy_bits"])
        if "tune_hz" in changes and changes["tune_hz"] != c["tune_hz"] and isinstance(self.wfm, Wfm):
            self.wfm.rds.reset()                    # another station: old RDS data is not valid
        if "tune_hz" in changes and getattr(self, "chan", None) is not None \
                and abs(changes["tune_hz"] - c["tune_hz"]) > 1000:
            self.chan.exp_retune()                  # another station: DNR EXP AUTO starts its statistics again, fast
        for k in ("tune_hz", "mode", "zoom"):
            if k in changes:
                c[k] = changes[k]
        if "bandwidth" in changes:
            c.setdefault("bandwidth", {})[c["mode"]] = changes["bandwidth"]
        if "center_hz" in changes:
            c["center_hz"] = changes["center_hz"]
        elif "tune_hz" in changes:
            self._recenter(c["tune_hz"], only_if_outside=True)
        if "lo_offset_hz" in changes:
            c["lo_offset_hz"] = changes["lo_offset_hz"]
        if "upconv" in changes:
            c["upconv"] = changes["upconv"]
        if "view_hz" in changes:
            self._request_view(changes["view_hz"])
        if {"center_hz", "tune_hz", "lo_offset_hz", "view_hz", "upconv"} & changes.keys():
            sdr.set_center_freq(c["center_hz"] + self.lo)
            self.sagc.reset(SAGC_SETTLE)            # another band: the peak window starts again
        if hasattr(sdr, "set_channel"):             # SpyServer narrow I/Q: it follows the channel and its filter
            sdr.set_iq_bw(*self._spy_iq_bw())
            sdr.set_channel(c["tune_hz"] + self.lo)
        if "sagc" in changes:
            c["sagc"] = changes["sagc"]
        if ((changes.get("gain") == "auto" or changes.get("smart_agc")) and c.get("gain", "auto") != "auto"
                and not c.get("smart_agc")):
            c["gain_manual"] = c["gain"]            # AGC or AGC+ on: AGC off goes back to this gain (not to one AGC+ chose)
        if "smart_agc" in changes and not self.chained:
            c["smart_agc"] = bool(changes["smart_agc"]) and not self.owner_gain
            if c["smart_agc"]:
                if c.get("gain", "auto") == "auto" and self.gains:
                    c["gain"] = self.gains[len(self.gains) // 2]   # AGC+ starts in the middle and finds its way
                    sdr.set_gain(c["gain"])
                if c.get("rtl_agc"):                # digital gain after the A/D would hide its level
                    c["rtl_agc"] = False
                    sdr.set_rtl_agc(False)
                self.sagc.reset(SAGC_SETTLE)
        elif "gain" in changes or changes.get("rtl_agc"):
            c["smart_agc"] = False                  # a manual gain, tuner AGC or RTL AGC ends AGC+
        if "gain" in changes:
            c["gain"] = changes["gain"]
            sdr.set_gain(c["gain"])
        if "stereo_on" in changes:
            c["stereo_on"] = changes["stereo_on"]
        if "notch" in changes:
            c["notch"] = changes["notch"]
        for k in ("notch_db", "notch_tau_s"):      # NF card (SETTINGS › VFO › AUDIO)
            if k in changes:
                c[k] = changes[k]
        if "audio_agc" in changes:
            c["audio_agc"] = changes["audio_agc"]
        for k in ("dyn", "dyn_lim", "dyn_exp", "dyn_exp_auto", "dyn_exp_fast", "alc_fast", "alc_link", "alc_plus", "alc_hang_ms", "alc_decay_ms", "alc_fast_hang_ms", "alc_fast_decay_ms", "dyn_exp_db", "dyn_exp_sens", "dyn_exp_hold_ms", "agc_smooth",
                  "dnr", "dnr_level", "nb", "nb_wf", "nb_level", "nb_width_us", "sam", "sam_sb", "hum", "hum_base", "hum_width",
                  "tnf", "tnf_width", "apf", "apf_width", "bin", "dnr_algo"):
            if k in changes:
                c[k] = changes[k]
        if "tnf_click" in changes:                  # Shift+click in the spectrum: a notch added there, or the one near it removed
            c["tnf_hz"] = audiofx.tnf_toggle(c.get("tnf_hz", []), changes["tnf_click"])
            if c["tnf_hz"]:
                c["tnf"] = True
        if changes.get("tnf_clear"):
            c["tnf_hz"] = []
        self.mw.apply(changes)                      # MULTIWATCH: Ctrl+click, mute, solo (multiwatch.py)
        if "afi" in changes:
            c["afi"] = changes["afi"]
        if "autotune" in changes:
            c["autotune"] = changes["autotune"]
            if not c["autotune"]:
                self.atune.cancel()
        if changes.get("autotune_go"):
            # after the click's tune_hz above; ATU off or another mode: start() only clears the armed "listen"
            self.atune.start(c["mode"] if c.get("autotune") else None, c["tune_hz"], c["center_hz"], changes.get("autotune_from"))
        if "afi_hz" in changes:
            c["afi_hz"] = changes["afi_hz"]
        if "auto_sql" in changes:
            c["auto_sql"] = changes["auto_sql"]
        if "auto_sql_db" in changes:
            c["auto_sql_db"] = changes["auto_sql_db"]
        for k in ("ctcss_hz", "dcs_code", "tsq_tx"):
            if k in changes:
                c[k] = changes[k]
        # TSQ-C and TSQ-D: one of them at a time (as in a radio)
        if "ctcss" in changes:
            c["ctcss"] = changes["ctcss"]
            if c["ctcss"]:
                c["dcs"] = False
        if "dcs" in changes:
            c["dcs"] = changes["dcs"]
            if c["dcs"]:
                c["ctcss"] = False
        for k in ("lpf", "lpf_hz", "hpf", "hpf_hz"):
            if k in changes:
                c[k] = changes[k]
        for k in ("dc_remove", "dc_hz", "dc_db", "spur_on", "spur_hz", "spur_edge", "spur_db", "spur_shift", "wf_comp"):
            if k in changes:
                c[k] = changes[k]
        if changes.get("spur_on"):
            self.spur_learned_at = time.monotonic()   # switched on (the SP key learns at once): 10 min to the next one
        if changes.get("spur_learn"):
            self.spur_learning, self.spur_acc_key = True, None
        if changes.get("spur_clear"):
            c["spur_lines"], self.spur_found, self.spur_ema_key = [], None, None
            self.spur_version += 1
        if "rtl_agc" in changes:
            c["rtl_agc"] = changes["rtl_agc"]
            sdr.set_rtl_agc(c["rtl_agc"])
        if "ppm" in changes:
            c["ppm"] = changes["ppm"]
            sdr.set_ppm(c["ppm"])
        if "bias_tee" in changes:
            c["bias_tee"] = changes["bias_tee"]
            sdr.set_bias_tee(c["bias_tee"])
        if "squelch" in changes:
            mode = changes.get("squelch_mode", c["mode"])
            if mode in SQUELCH_MODES:
                c["squelch"][mode] = changes["squelch"]
        if set(self.PROFILE_KEYS) & changes.keys():
            self._save_profile()
        if "device" in changes and changes["device"] != c["device"]:
            c["device"] = changes["device"]
            self._load_profile()
            raise ResetRequested()
        if changes.get("reset"):
            # Closes and reopens the dongle (the loop in _run opens it again at once).
            raise ResetRequested()
        self.on_status()

    def scan_tune(self, hz, mode, bw):
        """Scanner (receiver thread): tunes a channel like a recalled memory, but without its decoder and recording."""
        c = self.cfg
        if c["tune_hz"] != hz and isinstance(self.wfm, Wfm):
            self.wfm.rds.reset()
        c["tune_hz"], c["mode"] = float(hz), mode
        if mode not in (DSD_MODE, DRM_MODE, FREEDV_MODE):
            c.setdefault("bandwidth", {})[mode] = float(bw)
        old = c["center_hz"]
        self._recenter(c["tune_hz"], only_if_outside=True)
        if c["center_hz"] != old and self.sdr:
            self.sdr.set_center_freq(c["center_hz"] + self.lo)
            self.sagc.reset(SAGC_SETTLE)

    def scan_center(self, center, tune):
        """Scanner (receiver thread): the tuner to the next window; the VFO waits on its first channel (muted)."""
        if self.follows:
            return
        c = self.cfg
        c["center_hz"], c["tune_hz"] = float(center), float(tune)
        if self.sdr:
            self.sdr.set_center_freq(c["center_hz"] + self.lo)
        self.sagc.reset(SAGC_SETTLE)

    def _usable(self):
        """Width of the band that really arrives: less than fs when the driver upsamples (a SpyServer that allows only
        a narrow band, spyserver.py), the edges of the shown band are empty then. A SpyServer with Full IQ off: the band
        of its FFT (the narrow I/Q follows the channel inside it)."""
        if getattr(self.sdr, "narrow", False):
            return min(self.fs, self.sdr.fft_span() or self.fs)
        return self.fs / max(1, getattr(self.sdr, "up", 1) or 1)

    def _spy_iq_bw(self):
        """SpyServer narrow I/Q: twice the filter of the mode (the channel and its neighbourhood for the DSP), or what a decoder needs;
        and the same without the reserve, for COMPACT (compact.py): None = no less, a decoder wider than the voice is on."""
        c = self.cfg
        mode = c["mode"]
        bw = DSD_BW if mode == DSD_MODE else DRM_BW if mode == DRM_MODE else float(c.get("bandwidth", {}).get(mode, 3000))
        raw = self.raw_bw() if self.raw_bw else 0
        wide = raw or mode in (DSD_MODE, DRM_MODE, FREEDV_MODE) or (self.wide_dec and self.wide_dec())
        return max(2 * bw, raw), None if wide else 2 * bw if mode in ("USB", "LSB", "CW") else 1.25 * bw

    def raw_band(self):
        """(from, to) Hz where the raw samples have a signal when a SpyServer sends only a narrow I/Q; None = the whole band."""
        band = self.sdr.iq_band() if getattr(self.sdr, "narrow", False) else None
        if band is None:
            return None
        mid = self.cfg["center_hz"] + band[0]
        return mid - band[1] / 2, mid + band[1] / 2

    def _recenter(self, tune, only_if_outside=False):
        """Tuned frequency outside the displayed band -> move the centre (away from the DC spike)."""
        c = self.cfg
        if self.follows:
            return                                  # the centre follows the owner VFO (or the IQ file)
        use = self._usable()
        half = use / 2 * 0.9
        if only_if_outside and abs(tune - c["center_hz"]) < half:
            return
        c["center_hz"] = max(tune + use * 0.2, self.fs / 2)

    def _request_view(self, view_hz):
        """Dragging the waterfall: the centre of the section is set by the web page. If the section leaves the received band,
        the dongle is retuned so that the section is in its centre."""
        c = self.cfg
        span = self.fs / int(c.get("zoom", 1))
        self.view_req = view_hz
        if self.follows:
            return                                  # dragging stays inside the band of the shared dongle (IQ file)
        if abs(view_hz - c["center_hz"]) + min(span, self._usable()) / 2 > self._usable() / 2 * 0.98:
            c["center_hz"] = max(view_hz, self.fs / 2)

    def _learn_spurs(self, power, lo_edge, bin_hz):
        """LEARN: averages the spectrum (retuning the dongle starts it again), then replaces the lines of this band."""
        c = self.cfg
        key = (lo_edge, bin_hz)
        if self.spur_acc_key != key:
            self.spur_acc, self.spur_n, self.spur_acc_key = np.zeros(len(power)), 0, key
        self.spur_acc += power
        self.spur_n += 1
        if self.spur_n * READ_SAMPLES / self.fs < SPUR_LEARN_S:
            return
        avg = self.spur_acc / self.spur_n
        found = find_spurs(avg, lo_edge, bin_hz, c["center_hz"])
        if found:                                   # nothing found: the lines learned before stay
            hi_edge = lo_edge + len(power) * bin_hz
            c["spur_lines"] = sorted([ln for ln in c.get("spur_lines", []) if not lo_edge <= ln[0] < hi_edge] + found)
            fit = spur_params(avg, lo_edge, bin_hz, found)   # the band-stops that fit these lines
            if fit:
                c["spur_hz"], c["spur_edge"], c["spur_db"] = fit
                c["spur_shift"] = 0                 # the lines are stored where they are now
            self.spur_ema_key = None
            self.spur_version += 1
        self.spur_found, self.spur_learning, self.spur_acc = len(found), False, None
        self.spur_learned_at = time.monotonic()
        if self.on_spurs:
            self.on_spurs()
        self.on_status()

    def _track_spurs(self, power, lo_edge, bin_hz, lines):
        """Measures the learned lines in the spectrum of now: they change with the gain, and the filter follows their shape.
        Averaged over ~2 s, so that speech on a line is not followed. The filter of the channel is rebuilt from it."""
        c = self.cfg
        key = (lo_edge, bin_hz, c.get("gain"))
        if self.spur_ema_key != key:
            self.spur_ema, self.spur_ema_key, self.spur_ema_n = power.copy(), key, SPUR_TRACK_BLOCKS
        else:
            self.spur_ema = SPUR_EMA * self.spur_ema + (1 - SPUR_EMA) * power
            self.spur_ema_n += 1
        settings = (c.get("spur_hz", SPUR_WIDTH_DEFAULT), c.get("spur_edge", SPUR_EDGE_DEFAULT),
                    c.get("spur_db", SPUR_DB_DEFAULT), c.get("spur_shift", 0))
        if self.spur_ema_n < SPUR_TRACK_BLOCKS and settings == self.spur_settings:
            return
        self.spur_ema_n, self.spur_settings = 0, settings
        width, edge, db, shift = settings
        self.spur_depth = spur_profile(self.spur_ema, lo_edge, bin_hz, lines, width, edge, db, shift)
        self.spur_mask = 10 ** (-self.spur_depth / 10)
        self.spur_grid = (lo_edge, bin_hz)
        self.spur_version += 1

    def _remove_dc(self, iq):
        """DC peak in the centre of the band. Returns new samples: raw is shared, so not in place.

        Width 0 removes only the block mean. A wider peak (LimeSDR has wide skirts) needs a high-pass, width = its cutoff.
        Suppression (dB) sets how much of what they take out is really subtracted.
        """
        if not self.cfg.get("dc_remove", True):
            self.dc_zi = None
            return iq
        k = np.float32(1 - 10 ** (-self.cfg.get("dc_db", 60) / 20))
        hz = self.cfg.get("dc_hz", 0)
        if not hz:
            self.dc_zi = None
            return iq - k * iq.mean()
        from scipy.signal import lfilter
        p = np.exp(-2 * np.pi * hz / self.fs)               # one-pole high-pass; keeps its state between blocks
        g = (1 + p) / 2
        if self.dc_zi is None:
            self.dc_zi = np.array([-g * iq[0]], np.complex64)   # start as if DC had always been there: no click
        out, self.dc_zi = lfilter(np.array([g, -g], np.float32), np.array([1, -p], np.float32), iq, zi=self.dc_zi)
        return (1 - k) * iq + k * out

    def _spy_fft(self, own, srv):
        """SpyServer with Full IQ off (spyserver.py): spectrum and waterfall rows from the FFT lines of the server
        (bytes from the lowest frequency up, over its span around its centre) on the WF_FFT bins of the band of the VFO.
        The level is matched to the own FFT of the narrow I/Q (median of the difference inside it, smoothed); outside
        the FFT of the server the floor of the line. -> (power, rows) like the own FFT (linear, fftshifted)."""
        new, last, span, fc = srv
        c = self.cfg
        lines = new or [last]                       # rows only from new lines: the waterfall runs with the FFT
        n_pix = len(last)
        bin_hz = self.fs / WF_FFT
        f = (np.arange(WF_FFT) - WF_FFT // 2) * bin_hz + (c["center_hz"] + self.lo - fc)   # from the centre of the FFT
        pos = (f / span + 0.5) * n_pix - 0.5
        inside = (pos >= 0) & (pos <= n_pix - 1)
        px = np.arange(n_pix)
        step = np.float32(self.sdr.fft_db_step)
        db = np.stack([np.interp(pos, px, ln.astype(np.float32)) for ln in lines]).astype(np.float32) * step
        band = self.sdr.iq_band() if own is not None else None
        if band is not None:
            off, width = band
            f_c = (np.arange(WF_FFT) - WF_FFT // 2) * bin_hz           # from the centre of the band of the VFO
            sel = inside & (np.abs(f_c - off) < width / 2 * 0.8)
            if np.count_nonzero(sel) > 16:
                cal = float(np.median(10 * np.log10(own[sel] + 1e-20) - db[-1][sel]))
                self.spy_cal = cal if self.spy_cal is None else 0.9 * self.spy_cal + 0.1 * cal
        if self.spy_cal is None:
            self.spy_cal = SPY_FFT_CAL
        rows = np.power(np.float32(10), (db + np.float32(self.spy_cal)) / 10, dtype=np.float32)
        if not inside.all() and inside.any():
            rows[:, ~inside] = np.percentile(rows[:, inside], 20, axis=1, keepdims=True)
        return rows.mean(axis=0), (rows if new else None)

    def _waterfall(self, iq):
        """Waterfall line: fine FFT of the whole band, from which a section is taken by zoom (WF_BINS points).

        The section moves only when the tuned frequency comes close to its edge, so the picture does not jump
        on every tuning step. iq None: a SpyServer with Full IQ off between I/Q blocks, the rows of the FFT lines of
        the server that came (the waterfall runs with them, not with the narrow I/Q)."""
        dc = self.cfg.get("dc_remove", True)
        mid = WF_FFT // 2
        power = p_segs = None
        if iq is not None:
            segs = iq[:WF_SEGMENTS * WF_FFT].reshape(WF_SEGMENTS, WF_FFT) * self.win
            spec = scipy_fft.fft(segs, axis=1, overwrite_x=True)     # complex64: ~3.5× faster than np.fft and np.abs
            p_segs = spec.real ** 2 + spec.imag ** 2                  # one spectrum per segment: the waterfall rows
            power = np.fft.fftshift(np.mean(p_segs, axis=0)) * self.wf_norm
            if dc:
                power[mid] = (power[mid - 1] + power[mid + 1]) / 2  # what is left of the DC spike after _loop removed the mean
        # A band upsampled by the driver (SpyServer NETWORK BAND, spyserver.py): outside what really arrives there is only
        # nothing and the skirts / images of the filters; filled with the noise floor of the band (an empty band, not a
        # black one that turned the band itself red and pulled the auto range down)
        srv = self.sdr.take_fft() if getattr(self.sdr, "narrow", False) else None
        srv_rows = None
        if srv is not None:                         # SpyServer, Full IQ off: the spectrum from the FFT of the server
            if iq is None and not srv[0]:
                return                              # between I/Q blocks and no new FFT line
            power, srv_rows = self._spy_fft(power, srv)
        elif iq is None:
            return
        up = int(getattr(self.sdr, "up", 1) or 1)
        oob = None
        if up > 1 and srv is None:
            half = int(WF_FFT / 2 * UPSAMPLED_KEEP / up)
            oob = (mid - half, mid + half + 1, np.float32(np.percentile(power[mid - half:mid + half + 1], 20)))
            power[:oob[0]] = oob[2]
            power[oob[1]:] = oob[2]
        self.wf_power = power                       # for the auto squelch (before the spur mask)
        if self.on_wide:
            self.on_wide(wide_noise_db(power))

        c = self.cfg
        zoom = zoom_of(c)
        span_bins = max(1, int(round(WF_FFT / zoom)))
        bin_hz = self.fs / WF_FFT
        lo_edge = c["center_hz"] - self.fs / 2
        tune_bin = (c["tune_hz"] - lo_edge) / bin_hz
        deep = self._deep_zoom(zoom)
        self.deep_job = None
        start = self.view_start
        if deep:
            # deep zoom: the channel is centred on the tuned frequency, so is the section (it moves with every step)
            self.view_req = None
            start = int(round(tune_bin - span_bins / 2))
        elif self.view_req is not None:
            # A section set by dragging on the web page is valid while the tuned frequency is in it and the zoom does not change.
            req = int(round((self.view_req - lo_edge) / bin_hz - span_bins / 2))
            req = max(0, min(WF_FFT - span_bins, req))
            if self.view_key and self.view_key[0] == zoom and req <= tune_bin <= req + span_bins:
                start = req
            else:
                self.view_req = None
        if self.view_req is None and (start is None or self.view_key != (zoom, c["center_hz"])
                or not start + 0.1 * span_bins < tune_bin < start + 0.9 * span_bins):
            start = int(round(tune_bin - span_bins / 2))
        start = max(0, min(WF_FFT - span_bins, start))
        self.view_start, self.view_key = start, (zoom, c["center_hz"])

        if (c.get("spur_on") and not self.spur_learning
                and time.monotonic() - self.spur_learned_at >= SPUR_RELEARN_S):
            # SP on: LEARN again (as the LEARN key: only the lines of this band are replaced; none found = they stay)
            self.spur_learning, self.spur_acc_key = True, None
            self.on_status()                        # the SP key blinks red while it learns
        if self.spur_learning:
            self._learn_spurs(power, lo_edge, bin_hz)   # from the spectrum before the filter
        lines = c.get("spur_lines")
        spurs = bool(c.get("spur_on") and lines)
        if spurs:
            self._track_spurs(power, lo_edge, bin_hz, lines)
            power = power * self.spur_mask
        else:
            self.spur_ema_key = None                # measured afresh when switched on again
        # The FFT above is needed anyway (auto squelch, AGC+, SP, scanner); the rows for the browsers (section, fine FFT
        # when zoomed in, encoding) only while a browser takes them: all paused (RUN / PAUSE) or none connected = skipped.
        # SpyServer with Full IQ off: rows only from new FFT lines of the server (none new in this block = no row).
        if srv is not None and srv_rows is None:
            return
        if self.want_rows is not None and not self.want_rows():
            return
        comp = self.wf_comp.update(c, power, self.gain_glitch, getattr(self.sdr, "gain_db_per_unit", 1.0),
                                   max(self.gains) if self.gains else None)

        def to_rows(p):
            """(rows, points) power -> WF_BINS bytes per row (wf_squeeze: a narrow carrier is not averaged away)."""
            db = 10 * np.log10(wf_squeeze(p) + 1e-20) - comp     # WF GAIN COMP (wfcomp.py)
            return np.clip((db - WF_DB_MIN) / WF_DB_STEP, 0, 255).astype(np.uint8).tobytes()

        # One row per FFT segment (SDR# draws each FFT): WF_SEGMENTS rows a block, sent together.
        if srv_rows is not None:
            rows = srv_rows
        else:
            rows = np.fft.fftshift(p_segs, axes=1)
            rows *= self.wf_norm
        if dc and srv_rows is None:
            rows[:, mid] = (rows[:, mid - 1] + rows[:, mid + 1]) / 2
        if oob:
            rows[:, :oob[0]] = oob[2]
            rows[:, oob[1]:] = oob[2]
        if spurs:
            rows *= self.spur_mask
        # Zoomed in: also coarse lines of the whole band, so the browser can show the history of the parts hidden
        # by the zoom when zooming out. At 1× the line itself is the whole band.
        if deep:
            # the section's rows come from the channel once _loop has made it (_deep_rows): as many as of the band
            self.deep_job = (to_rows(rows), len(rows), comp, c["center_hz"], self.fs)
            return
        if span_bins < WF_BINS and srv_rows is None:   # above 16×: finer FFTs (32×: 1 : 1, 64×: each point doubled)
            section = self._fine_section(iq, start, span_bins, spurs)
        else:
            section = rows[:, start:start + span_bins]

        view_center = lo_edge + (start + span_bins / 2) * bin_hz
        full = to_rows(rows[:len(section)]) if zoom > 1 else None     # as many as the section (above 16×: 3)
        self.on_row(to_rows(section), view_center, span_bins * bin_hz, full, c["center_hz"], self.fs, len(section))

    def _deep_zoom(self, zoom):
        """Is the section narrow enough for the channel (deep zoom, _deep_rows)? Not for a SpyServer without Full IQ (its
        rows come from the server's FFT lines, not with the blocks) and not at a zoom the fine FFT still covers (64×)."""
        if zoom <= 64 or getattr(self.sdr, "narrow", False):
            return False
        return self.fs / zoom / 2 <= DEEP_FILL * getattr(self, "dec_cutoff", 0.0)

    def _deep_rows(self, base, tune_hz):
        """Deep zoom: the section's rows from FFTs of the channel (base: this block's channel samples, input / DECIM,
        centred on tune_hz), WF_DEEP points with a Hann window, one row per row of the band (hops spread over the block).
        Sine-normalised like the band's FFT: a carrier keeps its level, the noise per point is lower (narrower points).
        A tuning step turns the kept samples to the new frequency, so the picture does not wait 0.34 s for new ones."""
        job, self.deep_job = self.deep_job, None
        if job is None or not len(base):
            return
        full, n_rows, comp, center_hz, fs = job
        rate = fs / DECIM
        buf = self.deep_buf
        if buf is None or len(buf) != WF_DEEP:
            buf = np.zeros(WF_DEEP, np.complex64)
        elif self.deep_tune != tune_hz:
            d = tune_hz - self.deep_tune
            if abs(d) < rate / 2:
                # _loop's mixer keeps its phase over a step: the turn is 0 at the newest kept sample
                buf = buf * np.exp(-2j * np.pi * d / rate * np.arange(-WF_DEEP, 0)).astype(np.complex64)
            else:
                buf = np.zeros(WF_DEEP, np.complex64)
        self.deep_tune = tune_hz
        n = len(base)
        whole = np.concatenate((buf, base.astype(np.complex64, copy=False)))
        self.deep_buf = whole[-WF_DEEP:]
        # n_rows windows ending evenly over this block (the last one at its end)
        ends = len(whole) - (n * (n_rows - 1 - np.arange(n_rows))) // n_rows
        segs = np.stack([whole[e - WF_DEEP:e] for e in ends]) * self.win_deep
        spec = np.fft.fftshift(scipy_fft.fft(segs, axis=1, overwrite_x=True), axes=1)
        k = max(1, min(WF_DEEP, int(round(WF_DEEP / zoom_of(self.cfg) * DECIM))))   # points of the section (fs / zoom)
        a = WF_DEEP // 2 - k // 2
        part = spec[:, a:a + k]
        p = (part.real ** 2 + part.imag ** 2) * self.wf_norm_deep
        db = 10 * np.log10(wf_squeeze(p) + 1e-20) - comp
        row = np.clip((db - WF_DB_MIN) / WF_DB_STEP, 0, 255).astype(np.uint8).tobytes()
        point = rate / WF_DEEP
        self.on_row(row, tune_hz + (a + k / 2 - WF_DEEP // 2) * point, k * point, full, center_hz, fs, n_rows)

    def _fine_section(self, iq, start, span_bins, spurs):
        """Above 16×: the section has fewer points of the WF_FFT spectrum than the waterfall line, so it is taken
        from WF_FFT2 spectra (Hann, 50 % overlap, one row each: 3 a block) instead of stretching the coarse points.
        Sine-normalised like the coarse one: a carrier keeps its level, the noise per point is 3 dB lower."""
        k = WF_FFT2 // WF_FFT
        segs = np.lib.stride_tricks.sliding_window_view(iq, WF_FFT2)[::WF_FFT2 // 2] * self.win2
        a, b = start * k, (start + span_bins) * k
        spec = np.fft.fftshift(scipy_fft.fft(segs, axis=1, overwrite_x=True), axes=1)[:, a:b]   # complex64
        out = (spec.real ** 2 + spec.imag ** 2) * self.wf_norm2
        mid = WF_FFT2 // 2
        if self.cfg.get("dc_remove", True) and a < mid < b - 1 and mid - 1 >= a:
            out[:, mid - a] = (out[:, mid - a - 1] + out[:, mid - a + 1]) / 2
        if spurs and self.spur_mask is not None:
            out *= np.repeat(self.spur_mask[start:start + span_bins], k)
        return out

    def _loop(self, sdr, blocks, reader):
        last_status = 0
        while not self._stop.is_set():
            self._apply_pending(sdr)
            while getattr(sdr, "firsts", None):
                self._log(sdr.firsts.pop(0))           # SpyServer: when the first FFT line / I/Q came (spyserver.py)
            try:
                if getattr(sdr, "narrow", False):
                    # SpyServer with Full IQ off: the waterfall runs with the FFT lines of the server, also while the
                    # narrow I/Q is late; a gap of 8 s before the VFO reconnects (its socket gives up after 6 s)
                    raw = None
                    for _ in range(80):
                        try:
                            raw = blocks.get(timeout=0.1)
                            break
                        except queue.Empty:
                            self._waterfall(None)
                            self._apply_pending(sdr)
                    if raw is None:
                        raise queue.Empty
                else:
                    # a SpyServer over the internet has gaps: 8 s before the VFO reconnects
                    raw = blocks.get(timeout=0.25 if self.player is not None else 8 if hasattr(sdr, "set_full_iq") else 2)
            except queue.Empty:
                if self.player is not None and reader.is_alive():
                    continue                        # IQ PLAYER paused or at the end: no blocks, not an error
                raise RuntimeError("dongle is not sending data" if reader.is_alive() else "dongle reading stopped")
            if self.fail_streak:
                self._log(f"sending data again (after {self.fail_streak} failed attempts)")
                self.fail_streak, self.fail_last = 0, None
            if isinstance(raw, tuple):              # chained VFO: (owner's metadata, samples); IQ PLAYER the same
                meta, raw = raw
                self._follow(meta, sdr)
                if self.player is not None and self.iq_server:
                    self.iq_server.publish(raw, self._share_meta())   # the chained VFOs hear the file too
            elif self.iq_server:
                self.iq_server.publish(raw, self._share_meta())
            if self.spy_server is not None and not self.chained:
                self.spy_server.publish(raw, self.fs, self.cfg["center_hz"])   # SETTINGS › SPYSERVER (spyshare.py)
            if getattr(sdr, "moved", None):
                # SpyServer: its owner tuned the dongle away while this VFO had the control: the VFO goes with it
                hz, sdr.moved = sdr.moved - self.lo, None
                off = self.cfg["tune_hz"] - self.cfg["center_hz"]
                self._log(f"the owner tuned the SpyServer to {hz / 1e6:.4f} MHz: the VFO goes with it")
                self.cfg["center_hz"], self.cfg["tune_hz"] = hz, hz + off
                sdr.set_channel(hz + off + self.lo)
                sdr.set_center_freq(hz + self.lo)
                self.save_cfg()
                self.on_status()
            if hasattr(sdr, "full_iq") and bool(self.gains) != sdr.can_control:
                self.gains = sdr.gains              # SpyServer: the control came or went while connected
            blk_s = len(raw) / (2 if raw.dtype == np.uint8 else 1) / self.fs
            blank = self.tx_blanked()               # FT-897 transmitting: no measuring, no AGC+, no audio
            if blank != self._blank_was:
                self._blank_was = blank
                if not blank:
                    self.sagc.reset(SAGC_SETTLE, acquire=False)   # the band is back: nothing learnt from the TX gap
            if not blank:
                self.sagc.measure(raw, blk_s)       # the A/D of every block: AGC+, the meters, the RF bar
            if self.cfg.get("gain", "auto") != "auto" and not self.cfg.get("smart_agc"):
                # manual RF gain: the RF bar turns red on clipping
                # (worst block over 0.3 s, the state goes out every 0.2 s and must not miss a short clip)
                clip, peak = self.sagc.clip, self.sagc.peak
                now = time.monotonic()
                if now - getattr(self, "_man_clip_t", 0) > 0.3:
                    self._man_clip_t, self._man_hold = now, (clip, peak)
                else:
                    self._man_hold = (max(self._man_hold[0], clip), max(self._man_hold[1], peak))
                self.sagc.clip, self.sagc.peak = self._man_hold
            if self.on_raw and (raw.dtype == np.complex64 or len(raw) == READ_SAMPLES * 2):
                self.on_raw(raw, self.fs, self.cfg["center_hz"])   # VDL2: raw samples to dumpvdl2
            if raw.dtype == np.complex64:
                iq = raw                            # LimeSDR, Airspy: already normalised complex samples
            elif len(raw) != READ_SAMPLES * 2:
                continue
            else:
                iq = raw.astype(np.float32).view(np.complex64)
                iq -= np.complex64(127.5 + 127.5j)
                iq *= np.float32(1 / 127.5)
            iq = self._remove_dc(iq)
            if self.nc is not None:                 # NC: the noise of the reference VFO subtracted (noisecancel.py)
                iq = self.nc.process(iq, not blank, blocks.qsize())

            c = self.cfg
            nb_on = c.get("nb") and c["mode"] not in NB_OFF_MODES
            if nb_on:                               # NB: pulses blanked in the wideband samples, before the channel
                self.nb.level = int(c.get("nb_level", NB_LEVEL_DEFAULT))
                self.nb.width_us = float(c.get("nb_width_us", NB_WIDTH_DEFAULT_US))
                if c.get("nb_wf"):                  # AUDIO › NB › WATERFALL: the waterfall shows the band blanked too
                    iq = self.nb.process(iq, self.fs)
            else:
                self.nb.rate = self.nb.frac = 0.0
            if getattr(sdr, "compact", False):      # a decoder switched on / off: the band it needs
                sdr.set_iq_bw(*self._spy_iq_bw())
            self._waterfall(iq)
            if not blank:
                self._agc_block(sdr, blocks.qsize(), blk_s)
            if self.gain_glitch > 0:
                self.gain_glitch -= 1
            if self.scan.on or self.scan.cmds:
                self.scan.block(self, blocks.qsize())   # may retune for this very block (scanner.py)

            # Channel: shift of the tuned frequency to zero, decimation, demodulation.
            c = self.cfg
            offset = c["tune_hz"] - c["center_hz"]
            n = len(iq)
            self.out_of_band = self.follows and abs(offset) > self.fs / 2 * BAND_EDGE
            if self.out_of_band or blank:
                # the owner VFO moved the dongle away: this VFO is silent until it is tuned into the band again;
                # the FT-897 transmits: silent, and the demodulator's AGC / squelch keep their state for after TX
                self.smeter = -150.0
                self.deep_job = None                # deep zoom: no channel, no rows of the section
                self.on_audio(bytes(n // DECIM * 4))
                if self.on_baseband:
                    # the decoders get silence: their time keeps running (FT8 would decode the slot before TX again,
                    # its spectrogram not overwritten, under the time of the next slot)
                    self.on_baseband(np.zeros(n // DECIM, np.complex64), self.fs / DECIM, c["tune_hz"])
                now = time.time()
                if now - last_status > 0.2:
                    last_status = now
                    self.on_status()
                continue
            if nb_on and not c.get("nb_wf"):        # after the waterfall: it shows the band as it is
                iq = self.nb.process(iq, self.fs)
            step = -2 * np.pi * offset / self.fs
            # the rotation over a block is the same while the offset stays: computed once (np.exp of a whole block
            # took ~12 ms, a third of the VFO's CPU), each block only turns it by its starting phase
            if self._mix is None or self._mix[0] != step or len(self._mix[1]) != n:
                self._mix = (step, np.exp(1j * step * np.arange(n, dtype=np.float64)).astype(np.complex64))
            shifted = iq * self._mix[1]
            shifted *= np.complex64(np.exp(1j * self.phase))
            self.phase = (self.phase + step * n) % (2 * np.pi)
            base = self.dec.process(shifted)
            spur_on = bool(c.get("spur_on") and c.get("spur_lines"))
            if spur_on:
                base = self.spur.process(base, c["tune_hz"], self.spur_depth, *self.spur_grid, self.spur_version)
            elif self.spur.active:
                self.spur.reset()
            if self.deep_job is not None:
                self._deep_rows(base, c["tune_hz"])   # deep zoom: the waterfall's section from the channel
            self._alc_link(iq, spur_on)             # AGC+ LINK (alclink.py): the ALC told where a gain step landed
            if self.on_baseband:
                self.on_baseband(base, self.fs / DECIM, c["tune_hz"])
            if self.atune.active:
                self.atune.feed(base, self.fs / DECIM, c["tune_hz"], c["mode"])
            mode = c["mode"]
            dsd = mode == DSD_MODE
            drm = mode == DRM_MODE
            bw = DSD_BW if dsd else DRM_BW if drm else float(c.get("bandwidth", {}).get(mode, 3000))
            if mode == "WFM" or (mode == "FM" and bw > FM_NARROW_MAX):
                # Wide FM does not fit the narrow channel: it is demodulated from the input samples.
                if self.wfm_key != (self.fs, mode, bw):
                    self.wfm = Wfm(self.fs, bw) if mode == "WFM" else WideFm(self.fs, bw)
                    self.wfm_key = (self.fs, mode, bw)
                self.wfm.allow_stereo = c.get("stereo_on", True)
                self.wfm.hold_mono = self.gain_glitch > 0
                audio, self.smeter = self.wfm.process(shifted)
                sub_db = self.wfm.sub_db
            else:
                channel_setup(self.chan, c, "AM" if drm else "USB" if mode == FREEDV_MODE else mode, bw, dsd)    # the keys of AUDIO (shared with RETRO)
                audio, self.smeter = self.chan.process(base)
                sub_db = self.chan.sub_db
            cal = getattr(self.sdr, "smeter_offset", 0.0)   # Lime: matched to RTL, RTL: 0
            if cal:
                self.smeter += cal
                sub_db = sub_db + cal
            if self.on_meter:
                self.on_meter(self.smeter)
            # tone squelch on the plain FM audio (before AFI, LPF and HPF would change the sub-audio band)
            self.tone_open = self._tone_squelch(audio, mode)
            if c.get("afi") and mode not in ("WFM", DSD_MODE, DRM_MODE, FREEDV_MODE) and audio.ndim == 1:   # AFI: voice inversion (de)scrambler
                audio = self.afi.process(audio, self.fs / DECIM, float(c.get("afi_hz", AFI_DEFAULT_HZ)))
            if self.on_demod:                       # demodulated audio before the squelch (SSTV)
                self.on_demod(audio if audio.ndim == 1 else audio.mean(axis=1), self.fs / DECIM)
            if dsd and self.on_dsd:                 # from here on the audio is the decoded voice
                audio = self.on_dsd(audio, self.fs / DECIM, c["tune_hz"])
            if drm and self.on_drm:                 # DRM: the audio is Dream's, decoded from the baseband
                audio = self.on_drm(base, len(audio), self.fs / DECIM, c["tune_hz"])
            if mode == FREEDV_MODE and self.on_freedv:    # FREEDV: likewise
                audio = self.on_freedv(base, len(audio), self.fs / DECIM, c["tune_hz"])
            voice = audio                           # on_voice (ATC speech to text): before LPF / HPF
            audio = self._audio_pass(audio)         # after the SSTV feed: LPF / HPF are for listening, not for decoders
            if self.tone_open is not None or self.tsq_hpf.key is not None:   # also the block after, for the crossfade
                mono = audio.ndim == 1
                x = self.tsq_hpf.process(np.stack((audio, audio), axis=1) if mono else audio, self.fs / DECIM,
                                         TONE_HPF_HZ if self.tone_open is not None else None)
                audio = (x[:, 0] if mono else x).astype(np.float32)
            if self.scan.on:
                self.scan.audio(audio, self.fs / DECIM)   # scan: recording of each activity (before the squelch)
            self._noise_floor(mode, bw, sub_db, cal)
            audio = self._squelch(audio, mode, sub_db, self.tone_gate)
            if self.on_voice:                       # the voice without LPF / HPF, gated by the same squelch
                self.on_voice(voice, self.sq_env, self.fs / DECIM)
            if audio.ndim == 1 and c.get("bin") and mode in audiofx.BIN_MODES:
                audio = self.binaural.process(audio)    # BIN key: pseudo-stereo
            if self.on_tetra and not self.scan.on:  # DECODERS › TETRA: its voice, not under the squelch
                audio = self.on_tetra(audio, self.fs / DECIM)
            audio = self.mw.process(iq, audio, mode, bw, cal, self.sq_open and self.tone_gate is not False)   # MULTIWATCH
            if audio.ndim == 1:                     # the browser always gets stereo (L, R interleaved)
                audio = np.repeat(audio[:, None], 2, axis=1)
            self.on_audio((audio * 32767).astype("<i2").tobytes())

            now = time.time()
            if now - last_status > 0.2:
                last_status = now
                self.on_status()

    def _agc_ctx(self):
        """(fs, centre, tuned frequency, mode, bandwidth, A/D bits) for gainctl.analyse."""
        c = self.cfg
        mode = c["mode"]
        bw = DSD_BW if mode == DSD_MODE else DRM_BW if mode == DRM_MODE else float(c.get("bandwidth", {}).get(mode, 3000))
        bits = 8 if c.get("driver", "rtl") in ("rtl", "rtltcp", "spyserver") else 12
        return (self.fs, c["center_hz"], c["tune_hz"], mode, bw, bits)

    def agc_target(self):
        """What AGC+ aims at now: by the mode (or ADS-B / DAB), the band and the HEADROOM setting."""
        c = self.cfg
        mode = c["mode"]
        bw = DSD_BW if mode == DSD_MODE else DRM_BW if mode == DRM_MODE else float(c.get("bandwidth", {}).get(mode, 3000))
        return Target(kind_for(mode, bool(c.get("adsb")), bool(c.get("dab"))), c["tune_hz"], self.fs > 50 * bw,
                      sagc_params(c)["headroom_adj"])

    def set_tx_blank(self, on, tail_s=0.0):
        """The FT-897 transmits (rigfollow.py): its RX tap is off, so this VFO is silent and AGC+ holds the gain (the
        audio AGC, noise reduction and squelch keep their state); tail_s more after the end of TX."""
        if not on and self.tx_blank:
            self.tx_blank_until = time.monotonic() + tail_s
        self.tx_blank = bool(on)

    def tx_blanked(self):
        return self.tx_blank or time.monotonic() < self.tx_blank_until

    def _alc_link(self, iq, spur_on):
        """AGC+ LINK: while AGC+ sets the gain and the mode has an ALC, the gain step is found in the raw samples of
        this block and handed to the channel at its sample (decimator ÷ DECIM and its delay, SP's STFT delay)."""
        c = self.cfg
        on = (c.get("alc_link", True) and c.get("smart_agc") and c.get("gain", "auto") != "auto"
              and c["mode"] in AGC_MODES and not self.out_of_band)
        hit = self.alc_link.block(iq, float(c["gain"]) * getattr(self.sdr, "gain_db_per_unit", 1.0) if on else None)
        if hit is None:
            return
        pos, db = hit
        d, t = self.dec.d, self.dec.t
        base = pos / d + (t - 1) - (t * d - 1) / (2 * d) + (self.spur.N if spur_on else 0)
        self.chan.gain_step(base, db)           # the ALC input steps by db: its level moves with it
        self.alc_link.last = (round(db, 1), time.monotonic())

    def _set_gain_now(self, sdr, gain, backlog):
        self.cfg["gain"] = gain
        sdr.set_gain(gain)
        self.gain_glitch = backlog + 3          # the step lands in one of the next blocks (those queued + 1, + spare ones)

    def _agc_block(self, sdr, backlog, blk_s):
        """AGC+ after the waterfall of a block: the band measured (every block while AGC+ runs, else 5× a second for
        the meters), then the AUTO loop."""
        c = self.cfg
        power = self.wf_power
        busy = bool(c.get("smart_agc") and not self.chained and self.gains)
        now = time.monotonic()
        if power is not None and (busy or now - self._agc_spec_t > 0.2):
            self._agc_spec_t = now
            try:
                self.sagc.meter.spec = analyse(power, *self._agc_ctx())
            except Exception:                       # a measurement must never stop the receiver
                self.sagc.meter.spec = {}
        if not busy or c.get("gain", "auto") == "auto":
            return
        # LINEARITY (imd.py): the mean spectrum of this gain, without the blocks that may still carry the old one
        self.sagc.lin.feed(power, float(c["gain"]), self.sagc.t, blk_s, self.gain_glitch > 0 or self.sagc.skip > 0,
                           c["center_hz"], self.fs)
        self.sagc.band(c["center_hz"], self.fs)
        new = self.sagc.step(None, self.gains, float(c["gain"]), blk_s, backlog, sagc_params(c),
                             getattr(sdr, "gain_db_per_unit", 1.0), self.agc_target(), measured=True)
        if new is not None:
            self._set_gain_now(sdr, new, backlog)
            self.on_status()

    def agc_state(self):
        """AGC+ meters, the line "why this gain" and a warning for the page."""
        c = self.cfg
        tgt = self.agc_target()
        p = sagc_params(c)
        m = self.sagc.meter
        s = m.spec
        gain = c.get("gain", "auto")
        if gain == "auto":
            gtxt = "auto"
        elif c.get("driver") == "airspy" and self.gains:
            gtxt = f"{float(gain):g} / {self.gains[-1]:g}"
        else:
            gtxt = f"{float(gain):.1f} dB"
        smart = bool(c.get("smart_agc")) and gain != "auto"
        out = {**tgt.as_dict(), "window": p["window_db"], "wasted": round(tgt.goal + p["wasted_db"], 1),
               "head": round(m.headroom(False), 1), "head_hold": round(m.headroom(True), 1),
               "lamp": self.sagc.t - m.clip_t < 2.0,
               "clip_ppm_2s": round(m.clip_max() * 1e6, 1), "clip_limit_ppm": p["clip_ppm"],
               "why": self.sagc.why(tgt, gtxt, p) if smart else "", "last": self.sagc.last if smart else "",
               **dict(zip(("warn_level", "warn", "warn_long"),
                          warning(m, tgt, p["wasted_db"], 0.0 if tgt.kind == "pulsed" else max(10 * p["clip_ppm"], 1e4))))}
        for k in ("margin", "snr", "floor_db", "nb_db", "nb_hz"):
            if k in s:
                out[k] = round(s[k]) if k == "nb_hz" else round(s[k], 1)
        return out

    def _share_meta(self):
        """Dongle state sent with every block to the chained VFOs."""
        c = self.cfg
        self.share_seq += 1
        return {"seq": self.share_seq, "center_hz": c["center_hz"], "lo": self.lo, "fs": c["sample_rate"], "gain": c.get("gain", "auto"),
                "gain_manual": c.get("gain_manual"), "gains": self.gains, "rtl_agc": bool(c.get("rtl_agc", False)), "smart_agc": bool(c.get("smart_agc", False)),
                "sagc": sagc_params(c), "bias_tee": bool(c.get("bias_tee", False)),
                "ppm": c.get("ppm", 0), "has_bias_tee": self.has_bias_tee, "has_rtl_agc": self.has_rtl_agc,
                "smeter_offset": getattr(self.sdr, "smeter_offset", 0.0)}

    def _follow(self, meta, sdr):
        """Chained VFO: takes over the dongle state of the owner VFO."""
        c = self.cfg
        self.shared_lo = float(meta["lo"])
        self.gains = meta.get("gains", self.gains)
        self.has_bias_tee, self.has_rtl_agc = meta.get("has_bias_tee", True), meta.get("has_rtl_agc", True)
        if meta.get("smart_agc") and "gain" in meta and meta["gain"] != c.get("gain"):
            self.gain_glitch = 4                # AGC+ of the owner VFO changed the gain: same transient here
        for k in ("gain", "gain_manual", "rtl_agc", "smart_agc", "sagc", "bias_tee", "ppm"):
            if k in meta:
                c[k] = meta[k]
        c["center_hz"] = float(meta["center_hz"])
        if int(meta["fs"]) != int(c["sample_rate"]):
            c["sample_rate"] = int(meta["fs"])
            self._configure(sdr)                    # new decimator and FFT window for the new rate

    def _audio_pass(self, audio):
        return audio_pass(self.cfg, self.lpf, self.hpf, audio, self.fs / DECIM)

    def tsq_on(self, mode=None):
        """A tone squelch (TSQ-C CTCSS or TSQ-D DCS) works now: only in FM."""
        c = self.cfg
        return (mode or c["mode"]) == "FM" and bool(c.get("ctcss") or c.get("dcs"))

    @property
    def tone_gate(self):
        """tone_open as far as it mutes the sound: None with "TX only" (tsq_tx), the tone is then only sent."""
        return None if self.cfg.get("tsq_tx") else self.tone_open

    def _tone_squelch(self, audio, mode):
        """TSQ-C / TSQ-D: True / False = the set tone / code is / is not received, None = no tone squelch."""
        c = self.cfg
        if not self.tsq_on(mode) or audio.ndim != 1:
            if self.tone_open is not None:
                self.tsq.reset()
                self.tone_key = None
            return None
        key = ("C", float(c.get("ctcss_hz", CTCSS_DEFAULT_HZ))) if c.get("ctcss") else ("D", c.get("dcs_code", DCS_DEFAULT))
        if key != self.tone_key:                # another tone / code: start again (no match carried over)
            self.tone_key = key
            self.tsq.reset()
        if c.get("ctcss"):
            return self.tsq.process(audio, self.fs / DECIM, ctcss_hz=float(c.get("ctcss_hz", CTCSS_DEFAULT_HZ)))
        return self.tsq.process(audio, self.fs / DECIM, dcs_code=c.get("dcs_code", DCS_DEFAULT))

    def _squelch(self, audio, mode, sub_db, tone=None):
        """Squelch for AM/FM/WFM: mutes the sound while the channel power is below the mode's level.
        It decides per part of a block (sub_db, ~8 ms), with 2 dB hysteresis and SQUELCH_HANG_S hold.
        In AM the carrier is measured too, so the squelch is opened by the transmission's carrier (airband).
        tone: tone squelch (TSQ-C / TSQ-D) in addition: False mutes the whole block, None = not used.
        The volume change goes smoothly over one part, so it does not click."""
        level = self.squelch_level(mode)
        parts = len(sub_db)
        gains = np.ones(parts, np.float32)
        if self.scan.on and not self.scan.paused:
            # scanning: the scanner decides (its level per channel, from the same block's spectrum)
            self.sq_open, self.sq_hang = self.scan.audio_open, 0
            gains[:] = 1.0 if self.sq_open else 0.0
        elif level <= SQUELCH_OFF:
            self.sq_open, self.sq_hang = True, 0
        else:
            part_s = len(audio) / parts / (self.fs / DECIM)
            hang = max(1, int(round(SQUELCH_HANG_S / part_s)))
            for i, p in enumerate(sub_db):
                if p > level + (-2 if self.sq_open else 2):
                    self.sq_open, self.sq_hang = True, hang
                elif self.sq_hang > 0:
                    self.sq_hang -= 1
                else:
                    self.sq_open = False
                gains[i] = 1.0 if self.sq_open else 0.0
        if tone is False:
            gains[:] = 0.0
        start = np.concatenate(([self.sq_gain], gains[:-1])).astype(np.float32)
        self.sq_gain = float(gains[-1])
        if start.min() == 1.0 and gains.min() == 1.0:
            self.sq_env = None
            return audio
        t = np.arange(len(audio) // parts, dtype=np.float32) / (len(audio) // parts)
        env = (start[:, None] + (gains - start)[:, None] * t).ravel()
        self.sq_env = env                  # the same gate for on_voice
        return audio * (env[:, None] if audio.ndim == 2 else env)

    def tune_range(self):
        """(from, to) Hz that can be tuned: by the converter and the optional limit max_hz (HF VFO)."""
        c = self.cfg
        if self.follows:
            # only the band the shared dongle (or the IQ file) receives right now
            half = self.fs / 2 * BAND_EDGE
            return c["center_hz"] - half, c["center_hz"] + half
        mode, lo = c.get("upconv", "auto"), float(c.get("lo_offset_hz", 0))
        tmin, tmax = self.tuner_min, self.tuner_max
        if mode == "off" or (mode == "on" and lo == 0):
            lo_hz, hi_hz = tmin, tmax
        elif mode == "on":
            lo_hz, hi_hz = max(0.0, tmin - lo), tmax - lo
        else:
            lo_hz, hi_hz = 0.0, tmax
        return lo_hz, min(hi_hz, float(c.get("max_hz", hi_hz)))

    def auto_sql_on(self, mode):
        """Auto squelch: the ASQ key, or AGC+ with the squelch set (a fixed level would not fit a changing gain)."""
        c = self.cfg
        if mode not in SQUELCH_MODES:
            return False
        if c.get("auto_sql"):
            return True
        return bool(c.get("smart_agc")) and self.manual_squelch(mode) > SQUELCH_OFF

    def _noise_floor(self, mode, bw, sub_db, cal=0.0):
        """Auto squelch: noise floor of the channel, measured on the noise, not on the signal.
        Main estimate: noise density from the spectrum of the dongle band (a low percentile of its points, so
        signals do not count), times the channel bandwidth. A transmission in the channel does not move it.
        It is limited by the quietest channel power over the last ASQ_WINDOW_S (crowded bands, e.g. FM broadcast,
        where the spectrum is mostly signals). Starts again after a change of frequency, mode, bandwidth or gain."""
        if not self.auto_sql_on(mode):
            self.asq_hist, self.asq_key, self.asq_floor, self.asq_spec = [], None, None, None
            return
        c = self.cfg
        key = (c["tune_hz"], mode, bw, c.get("gain"))
        if key != self.asq_key:
            self.asq_hist, self.asq_key, self.asq_spec = [], key, None
        now = time.monotonic()
        self.asq_hist.extend((now, float(p)) for p in sub_db)
        while self.asq_hist and now - self.asq_hist[0][0] > ASQ_WINDOW_S:
            self.asq_hist.pop(0)
        floor = float(np.percentile([p for _, p in self.asq_hist], ASQ_PCT))
        pw = self.wf_power
        if pw is not None:
            n = len(pw)
            lo, hi = int(n * (1 - ASQ_SPAN) / 2), int(n * (1 + ASQ_SPAN) / 2)
            mid = n // 2
            pts = np.concatenate((pw[lo:mid - 4], pw[mid + 5:hi]))   # without what is left of the DC spike
            enbw = bw if mode == "WFM" or (mode == "FM" and bw > FM_NARROW_MAX) else min(bw, 2 * self.dec_cutoff)
            # point power -> density per Hz (Hann window) -> power in the channel bandwidth; + percentile bias
            noise = float(np.percentile(pts, ASQ_PCT)) * ASQ_WIN_K / self.fs * enbw
            db = 10 * np.log10(noise + 1e-20) + ASQ_PCT_BIAS_DB + cal
            self.asq_spec = db if self.asq_spec is None else self.asq_spec + ASQ_SMOOTH * (db - self.asq_spec)
            floor = min(floor, self.asq_spec)
        self.asq_floor = floor

    def manual_squelch(self, mode):
        if mode not in SQUELCH_MODES:
            return SQUELCH_OFF
        return float(self.cfg["squelch"].get(mode, SQUELCH_OFF))

    def auto_sql_level(self):
        """Level of the auto squelch: noise floor + margin, or None before it is known."""
        if self.asq_floor is None:
            return None
        margin = float(self.cfg.get("auto_sql_db", ASQ_DEFAULT_DB))
        return round(max(self.asq_floor + margin, SQUELCH_OFF + 1), 1)

    def squelch_level(self, mode):
        """Squelch level in use: the auto squelch level when it runs, else the level set for the mode."""
        if self.auto_sql_on(mode):
            lvl = self.auto_sql_level()
            return SQUELCH_OFF if lvl is None else lvl
        return self.manual_squelch(mode)

    def mpx_spectrum(self):
        """MPX spectrum of the WFM demodulator, or None when not receiving WFM."""
        wfm = getattr(self, "wfm", None) if self.cfg["mode"] == "WFM" else None
        return wfm.mpx_spectrum() if isinstance(wfm, Wfm) else None

    def _net_bps(self):
        """Data rate of the network source in bytes/s (SpyServer counts what it receives), else None."""
        s = self.sdr
        n = getattr(s, "rx_bytes", None) if s is not None and self.status == "running" else None
        if n is None:
            self._bps_last = None
            return None
        now = time.monotonic()
        last = getattr(self, "_bps_last", None)
        if last is None or last[2] is not s or n < last[1]:
            self._bps_last = (now, n, s, None)
            return None
        if now - last[0] >= 2:
            bps = (n - last[1]) / (now - last[0])
            self._bps_last = (now, n, s, bps)
            return round(bps)
        return last[3] and round(last[3])

    def _dev_info(self):
        """The opened local device for SETTINGS › SDR SOURCES (its USB data cannot be read while it is open)."""
        s = self.sdr
        if s is None or getattr(s, "where", None):
            return None
        return {"usb": getattr(s, "usb_name", None), "index": getattr(s, "usb_index", None),
                "tuner": getattr(s, "tuner_name", None)}

    def _src_info(self):
        """Network source (rtl_tcp, SpyServer) of the opened device for SETTINGS › VFO, else None."""
        s = self.sdr
        where = getattr(s, "where", None) if s is not None else None
        if not where:
            return None
        return {"addr": where, "device": getattr(s, "tuner_name", None), "up": getattr(s, "up", 1),
                "can_control": bool(getattr(s, "can_control", True)),
                # SpyServer NETWORK BAND: the band set (0 = full), the one that comes now, the ones the server has
                # SpyServer: FULL IQ, the I/Q rate that comes now, the bit depth
                **({"full_iq": s.full_iq, "net_rate": s.net_rate, "bits": s.bits, "bits_forced": s.forced,
                    "fft_fps": s.fft_fps, "iq_pct": s.iq_pct, "compact": s.compact}
                   if hasattr(s, "full_iq") else {})}

    def state(self):
        c = self.cfg
        wfm = getattr(self, "wfm", None) if c["mode"] == "WFM" else None   # does not exist yet before the thread starts
        if not isinstance(wfm, Wfm):                # after FM -> WFM it stays WideFm until the thread's next block
            wfm = None
        return {
            "stereo": bool(wfm and wfm.stereo and c.get("stereo_on", True)),   # L-R really decoded
            "pilot": bool(wfm and wfm.stereo),                                    # 19 kHz pilot locked
            "stereo_on": bool(c.get("stereo_on", True)),
            "notch": bool(c.get("notch", False)),
            "notch_db": float(c.get("notch_db", NOTCH_DB_DEFAULT)),
            "notch_tau_s": float(c.get("notch_tau_s", NOTCH_TAU_DEFAULT_S)),
            "notch_tones": int(getattr(getattr(getattr(self, "chan", None), "notch", None), "tones", 0) or 0),
            "audio_agc": bool(c.get("audio_agc", True)),
            "dyn": bool(c.get("dyn", False)),
            "dnr": bool(c.get("dnr", False)),
            "sam": bool(c.get("sam", False)),
            "hum": bool(c.get("hum", False)),
            "hum_base": int(c.get("hum_base", 50)) if c.get("hum_base") in HUM_BASES else 50,
            "hum_width": float(c.get("hum_width", HUM_WIDTH_DEFAULT_HZ)),
            "hum_hz": round(self.chan.hum.f, 3) if getattr(self, "chan", None) is not None else 0.0,
            "hum_removed_db": round(self.chan.hum.removed_db, 1) if getattr(self, "chan", None) is not None else 0.0,
            "sam_sb": c.get("sam_sb", "dsb") if c.get("sam_sb") in SAM_SIDEBANDS else "dsb",
            "sam_offset_hz": round(self.chan.sam.f, 1) if getattr(self, "chan", None) is not None else 0.0,
            "sam_locked": bool(self.chan.sam.locked) if getattr(self, "chan", None) is not None else False,
            "nb": bool(c.get("nb", False)),
            "nb_wf": bool(c.get("nb_wf", False)),
            "nb_level": int(c.get("nb_level", NB_LEVEL_DEFAULT)),
            "nb_width_us": float(c.get("nb_width_us", NB_WIDTH_DEFAULT_US)),
            "nb_rate": round(self.nb.rate, 1) if getattr(self, "nb", None) is not None else 0.0,
            "nb_frac": round(self.nb.frac * 100, 3) if getattr(self, "nb", None) is not None else 0.0,
            "dnr_level": int(c.get("dnr_level", DNR_LEVEL_DEFAULT)),
            "tnf": bool(c.get("tnf", False)), "tnf_hz": list(c.get("tnf_hz", [])),
            "tnf_width": float(c.get("tnf_width", audiofx.TNF_WIDTH_DEFAULT_HZ)),
            "apf": bool(c.get("apf", False)), "apf_width": int(c.get("apf_width", audiofx.APF_WIDTH_DEFAULT)),
            "bin": bool(c.get("bin", False)),
            "dnr_reduction_db": self.chan.nr_now().reduction_db if getattr(self, "chan", None) is not None else 0.0,
            "dnr_algo": c["dnr_algo"] if c.get("dnr_algo") in nrx.ALGOS else nrx.ALGO_DEFAULT,
            "dyn_lim": bool(c.get("dyn_lim", True)),
            "dyn_exp": bool(c.get("dyn_exp", True)),
            "dyn_exp_db": float(c.get("dyn_exp_db", EXP_DEPTH_DEFAULT_DB)),
            "dyn_exp_sens": float(c.get("dyn_exp_sens", EXP_SENS_DEFAULT)),
            "dyn_exp_hold_ms": float(c.get("dyn_exp_hold_ms", 1000 * EXP_HOLD_S)),
            "dyn_exp_auto": bool(c.get("dyn_exp_auto", True)),
            "dyn_exp_fast": bool(c.get("dyn_exp_fast", True)),
            "alc_fast": bool(c.get("alc_fast", False)),
            "alc_link": bool(c.get("alc_link", True)),
            "alc_plus": bool(c.get("alc_plus", True)),
            "alc_link_last": (lambda l: None if l is None else {"db": l[0], "ago_s": round(time.monotonic() - l[1], 1)})(
                self.alc_link.last),
            "alc_hang_ms": c.get("alc_hang_ms", ALC_HANG_MS), "alc_decay_ms": c.get("alc_decay_ms", ALC_DECAY_MS),
            "alc_fast_hang_ms": c.get("alc_fast_hang_ms", ALC_FAST_HANG_MS),
            "alc_fast_decay_ms": c.get("alc_fast_decay_ms", ALC_FAST_DECAY_MS),
            "dyn_exp_info": self.chan.exp_info() if getattr(self, "chan", None) is not None else None,
            "agc_smooth": bool(c.get("agc_smooth", True)),
            "afi": bool(c.get("afi", False)),
            "afi_hz": float(c.get("afi_hz", AFI_DEFAULT_HZ)),
            "autotune": bool(c.get("autotune", False)),
            "autotune_info": self.atune.info(),
            "lpf": bool(c.get("lpf", False)),
            "lpf_hz": float(c.get("lpf_hz", LPF_DEFAULT_HZ)),
            "hpf": bool(c.get("hpf", False)),
            "hpf_hz": float(c.get("hpf_hz", HPF_DEFAULT_HZ)),
            "notch_active": bool(getattr(getattr(self, "chan", None), "notch", None)
                                 and self.chan.notch.notched and c["mode"] in NOTCH_MODES),
            "rds": wfm.rds.info() if wfm else None,
            "squelch": self.squelch_level(c["mode"]),      # level for the current mode
            "squelch_levels": {m: self.manual_squelch(m) for m in SQUELCH_MODES},   # set levels (slider)
            "auto_sql": bool(c.get("auto_sql", False)),            # ASQ key
            "auto_sql_on": self.auto_sql_on(c["mode"]),            # auto squelch runs (ASQ key, or AGC+ with squelch set)
            "auto_sql_db": float(c.get("auto_sql_db", ASQ_DEFAULT_DB)),
            "auto_sql_level": self.auto_sql_level() if self.auto_sql_on(c["mode"]) else None,
            "squelch_open": self.sq_open and self.tone_gate is not False,   # carrier and tone squelch together
            "scan": self.scan.info(),                              # SCAN tab (scanner.py)
            "mw": self.mw.info(),                                  # MULTIWATCH (multiwatch.py)
            "ctcss": bool(c.get("ctcss", False)),                  # TSQ-C key
            "ctcss_hz": float(c.get("ctcss_hz", CTCSS_DEFAULT_HZ)),
            "dcs": bool(c.get("dcs", False)),                      # TSQ-D key
            "dcs_code": c.get("dcs_code", DCS_DEFAULT),
            "tsq_tx": bool(c.get("tsq_tx", False)),                # the tone is only sent, it does not mute the sound
            "tsq_on": self.tsq_on() and not c.get("tsq_tx"),       # a tone squelch works (FM)
            "tone_match": bool(self.tone_open),                    # the set tone / code is received now
            "tone_metric": self.tsq.metric if self.tone_open is not None else None,   # CTCSS dB / DCS correlation
            "status": self.status,
            "error": self.error,
            "device": c["device"],
            "vfo": c.get("vfo"),
            "serial": c.get("serial"),
            "chain_owner": (c.get("chain") or {}).get("owner"),   # chained VFO: name of the VFO with the dongle
            "iq_play": self.player.state() if self.player is not None else None,   # IQ PLAYER (iqplay.py)
            "out_of_band": self.out_of_band,
            "chained_vfos": self.iq_server.count if self.iq_server else 0,
            # rtl_tcp / spyserver: what the server runs for the dongle now (it can be switched on the server)
            "driver": getattr(self.sdr, "driver", None) if self.status == "running" and getattr(self.sdr, "driver", None)
                      else c.get("driver", "rtl"),
            "net_ratio": self._net_ratio(),         # rtl_tcp: share of the samples that arrive over the network
            "net_pause": bool(self.cfg.get("net_pause")) and self.net_pausable(),   # SpyServer paused (network icon)
            "net_pausable": self.net_pausable(),
            "net_bps": self._net_bps(),             # SpyServer: bytes/s received
            "net_warn": getattr(self.sdr, "server_warn", None) if self.status == "running" else None,   # rtl_tcp server
            "has_bias_tee": self.has_bias_tee,
            "has_rtl_agc": self.has_rtl_agc,
            "src": self._src_info(),                # network source (rtl_tcp / SpyServer): address, device, control
            "dev_info": self._dev_info(),           # local device: USB name, index, tuner (SETTINGS › SDR SOURCES)
            "range": self.tune_range(),
            "tune_hz": c["tune_hz"],
            "center_hz": c["center_hz"],
            "lo_offset_hz": c.get("lo_offset_hz", 0),
            "lo_hz": self.lo,                       # LO currently used (0 = direct without a converter)
            "upconv": c.get("upconv", "auto"),
            "sample_rate": c["sample_rate"],
            "audio_rate": c["sample_rate"] / DECIM,
            "mode": c["mode"],
            "bandwidth": c.get("bandwidth", {}),
            "gain": c.get("gain", "auto"),
            "gain_manual": c.get("gain_manual"),    # the last gain set by hand: where AGC off goes back to
            "gains": self.gains,
            "rtl_agc": bool(c.get("rtl_agc", False)),
            "smart_agc": bool(c.get("smart_agc", False)),
            "adc_peak": round(float(20 * np.log10(max(self.sagc.peak, 1e-4))), 1),   # dBFS of the last block measured by AGC+
            "adc_clip": bool(self.sagc.clip > 0),
            "adc_clip_ppm": round(self.sagc.clip * 1e6, 1),
            "sagc": sagc_params(c),
            "agc": self.agc_state(),
            "ppm": c.get("ppm", 0),
            "dc_remove": bool(c.get("dc_remove", True)),
            "wf_comp": bool(c.get("wf_comp", True)), "wf_comp_db": round(self.wf_comp.offset, 1),
            "dc_hz": c.get("dc_hz", 0),
            "dc_db": c.get("dc_db", 60),
            "spur_on": bool(c.get("spur_on", False)),
            "spur_hz": c.get("spur_hz", SPUR_WIDTH_DEFAULT),
            "spur_edge": c.get("spur_edge", SPUR_EDGE_DEFAULT),
            "spur_shift": c.get("spur_shift", 0),
            "spur_db": c.get("spur_db", SPUR_DB_DEFAULT),
            "spur_count": len(c.get("spur_lines", [])),
            "spur_learning": self.spur_learning,
            "spur_found": self.spur_found,
            "bias_tee": bool(c.get("bias_tee", False)),
            "smeter": round(self.smeter, 1),            "dropped": self.dropped,
            "opened": self.opened,
            # LimeSDR: stream state in LimeSuite (lost samples, PLL retunes) for diagnostics
            "hw": self.sdr.stream_status() if hasattr(self.sdr, "stream_status") else None,
            "can_tx": hasattr(self.sdr, "tx_start"),
            "tx": bool(getattr(self.sdr, "tx_on", False)),
            "tx_info": getattr(self.sdr, "tx_info", None),
            "zoom": zoom_of(c) if zoom_of(c) != int(zoom_of(c)) else int(zoom_of(c)),
            "zooms": ZOOMS,
            "deep_zoom": self._deep_zoom(zoom_of(c)),   # the section comes from the channel (_deep_rows)
            "wf": {"bins": WF_BINS, "db_min": WF_DB_MIN, "db_step": WF_DB_STEP,
                   "rows_per_s": c["sample_rate"] / READ_SAMPLES},
        }
