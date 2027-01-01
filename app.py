"""RADIMCOM: RTL-SDR (HF via upconverter, VHF/UHF direct), waterfall, tuning and audio in the browser.

Frequencies in the interface are real frequencies. On HF the dongle is tuned to the frequency
+ lo_offset_hz (upconverter LO, e.g. 100 MHz: 3.6 MHz -> 103.6 MHz), above 30 MHz
(upconverter mode "auto") directly.
"""
import atexit
import base64
import calendar
import json
import os
import queue
import re
import sys
import threading
import time
import wave

# One thread for the matrix library of numpy / scipy, set before their import. Its thread pool (one per CPU thread)
# reserves about 67 MB for each: 1 GB per process on a 16-thread PC. The receivers already run side by side.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
from flask import Flask, Response, jsonify, request, send_file, send_from_directory

from paths import BASE, data

VFOS_PATH = data("vfos.json")

# The output goes to data/server_logs/ (serverlog.py): a new log at the start, the VFO processes write into it.
if __name__ == "__main__":
    import serverlog
    if "--vfo" in sys.argv:
        serverlog.attach()
    else:
        serverlog.start()

# Without arguments: the launcher, which starts one receiver (process) per VFO (without vfos.json: VFO A without a
# source, paths.no_source_setup).
if __name__ == "__main__" and "--vfo" not in sys.argv:
    import launcher
    launcher.main()
    sys.exit(0)

import audiofx
import audiolat
import multiwatch
import nrx
import location
import antennas
import memories
import scanner as scanner_mod
import satellites
import datafiles
import sysload
import update_check
import vectormaps
import webguard
try:
    import sattrack       # needs the sgp4 package (upgrade.bat installs it)
    import satplan
except ImportError:
    sattrack = None
import lq8
from ft8 import FT8_FREQS, Ft8Decoder
from wspr import WSPR_FREQS, WsprDecoder
from msk144 import MSK144_FREQS, Msk144Decoder
import q65 as q65_mod
import bpsk as bpsk_mod
import community_out
import community_vfo
import navtex as navtex_mod
import cellscan as cellscan_mod
import gnss as gnss_mod
import findme as findme_mod
import tetra as tetra_mod
import tetrascan
import lrpt as lrpt_mod
import atc as atc_mod
import iqplay
import meteor
import meteor_rec as meteor_rec_mod
import spotting
from cw import CwDecoder
from rtty import RttyDecoder, station_list as rtty_station_list
from packet import PacketDecoder
from pocsag import PocsagDecoder
from sonde import SondeDecoder
from daylog import LOG_DIR, DayLog, TextLog
import recorder as recorder_mod
from recorder import Recorder
from iqrec import IqRecorder
from retro import RetroBuffer
import closedown
import rotor as rotor_module
from wefax import WefaxDecoder
from sstv import SstvDecoder
from acars import ACARS_FREQS, AcarsDecoder
from vdl2 import VDL2_CENTER, VDL2_RATE, VDL2_REGIONS, Vdl2Decoder, region_freqs
from vdl2 import RS_GAP_HZ as VDL2_RS_GAP_HZ, RS_PASS_HZ as VDL2_RS_PASS_HZ, pick_rate as vdl2_pick_rate
from dsd import PROTOCOLS as DSD_PROTOCOLS, SLOTS as DSD_SLOTS, DsdDecoder
import drm as drm_mod
import freedv as freedv_mod
from sdr import DRM_MODE, FREEDV_MODE
from sdr import NOTCH_DB_MIN, NOTCH_DB_MAX, NOTCH_TAU_MIN_S, NOTCH_TAU_MAX_S   # NF card
from dab import CHANNEL_HZ, DAB_CHANNELS, DAB_DEFAULT, DAB_MIN_RATE, DAB_RATE, DabDecoder
from dab import pick_rate as dab_pick_rate
import ism as ism_mod
from ism import ISM_DEFAULT, ISM_FREQS, ISM_RATE, IsmDecoder
import hfdl as hfdl_mod
from hfdl import HfdlDecoder
import ais as ais_mod
from ais import AisDecoder
import adsb as adsb_mod
from adsb import RATE as ADSB_RATE, AdsbDecoder
import fr24 as fr24_mod
import noisecancel
from tonesq import norm_ctcss, norm_dcs
from sdr import (WF_FFT, DSD_BW, DSD_FILTERS, SAM_SIDEBANDS, HUM_BASES, HUM_WIDTH_MIN_HZ, HUM_WIDTH_MAX_HZ, AFI_MAX_HZ, AFI_MIN_HZ, DNR_LEVEL_MAX, DNR_LEVEL_MIN, NB_LEVEL_MAX, NB_LEVEL_MIN, NB_WIDTH_MAX_US, NB_WIDTH_MIN_US, EXP_DEPTH_MAX_DB, EXP_DEPTH_MIN_DB, EXP_SENS_MAX, EXP_SENS_MIN, EXP_HOLD_MAX_MS, EXP_HOLD_MIN_MS, ALC_HANG_MIN_MS, ALC_HANG_MAX_MS, ALC_DECAY_MIN_MS, ALC_DECAY_MAX_MS, ASQ_MAX_DB, ASQ_MIN_DB, DECIM, DSD_MODE, HPF_MAX_HZ, HPF_MIN_HZ, LPF_MAX_HZ, LPF_MIN_HZ, MODES, SQUELCH_OFF,
                 SAGC_PARAMS, UPCONV_MAX_HZ, ZOOMS, Receiver, list_devices, lowpass, sagc_params, zoom_of)


def vfo_from_args():
    """--vfo NAME: this process is the receiver of VFO NAME from vfos.json (own dongle, port, settings)."""
    if "--vfo" not in sys.argv:
        return None
    name = sys.argv[sys.argv.index("--vfo") + 1]
    if os.path.exists(VFOS_PATH):
        with open(VFOS_PATH, encoding="utf-8") as f:
            vfos = json.load(f)["vfos"]
    else:
        from paths import no_source_setup
        vfos = no_source_setup()["vfos"]
    return next(v for v in vfos if v["name"] == name), vfos


VFO, ALL_VFOS = vfo_from_args() or (None, [])
# VFO chaining (iqshare.py): "chain": "A" in vfos.json = this VFO uses the dongle of VFO A.
OWNER = next((v for v in ALL_VFOS if VFO and v["name"] == VFO.get("chain")), None)
CHAINED = [v["name"] for v in ALL_VFOS if VFO and v.get("chain") == VFO["name"]]   # VFOs fed by this one
# dongle settings: on a chained VFO they are sent to the owner VFO, which applies them to the dongle
DONGLE_KEYS = ("gain", "rtl_agc", "smart_agc", "sagc", "bias_tee", "ppm", "sample_rate")
CONFIG_PATH = data(VFO["config"] if VFO else "config.json")
SAMPLE_RATES = (1024000, 1536000, 2048000, 2100000, 2400000)   # 2.1 MS/s = VDL2 (105 kS/s × 20)
# The Airspy R2 has fixed rates; its 10 MS/s is not offered, the DSP is not made for it (audio = rate / DECIM).
DRIVER_SAMPLE_RATES = {"airspy": (2500000,)}
UPCONV_MODES = ("auto", "on", "off")


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


class Hub:
    """Broadcasts waterfall/state (SSE) and audio (HTTP stream) to connected browsers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events = []
        self.audio = []
        self.paused = set()     # browser tabs (their id) with the spectrum / waterfall paused: no "wf" events to them

    def _add(self, lst, maxsize):
        q = queue.Queue(maxsize=maxsize)
        with self.lock:
            lst.append(q)
        return q

    def _remove(self, lst, q):
        with self.lock:
            if q in lst:
                lst.remove(q)

    @staticmethod
    def _put(qs, item):
        for q in qs:
            if isinstance(item, tuple) and item[0] in getattr(q, "skip", ()):
                continue                 # PAUSE of the spectrum / waterfall: this client gets no rows (saves the link)
            try:
                q.put_nowait(item)
            except queue.Full:
                # Slow client: drop the oldest item so the delay does not grow.
                try:
                    q.get_nowait()
                    q.put_nowait(item)
                except (queue.Empty, queue.Full):
                    pass

    def wants(self, kind):
        """Does any connected browser take events of this kind (not paused for it)?"""
        with self.lock:
            return any(kind not in getattr(q, "skip", ()) for q in self.events)

    def event(self, kind, data):
        with self.lock:
            qs = list(self.events)
        self._put(qs, (kind, json.dumps(data)))

    def audio_chunk(self, pcm):
        with self.lock:
            qs = list(self.audio)
        self._put(qs, pcm)


cfg = load_config()
if cfg.get("tx_enabled") and not cfg.get("tx_ack_at"):
    cfg["tx_enabled"] = False      # enabled before the disclaimer existed: it has to be accepted first
if VFO:
    dongle = OWNER or VFO
    cfg["vfo"], cfg["serial"], cfg["port"] = VFO["name"], dongle.get("serial", ""), VFO["port"]
    cfg["driver"] = dongle.get("driver", "rtl")
    if OWNER:
        import iqshare
        cfg["chain"] = {"owner": OWNER["name"], "port": iqshare.iq_port(OWNER)}
        cfg["vdl2"] = False          # VDL2 needs its own centre and sample rate
        cfg["dab"] = False           # DAB too
        cfg["ism"] = False           # ISM too
    else:
        cfg.pop("chain", None)
if "smart_agc" not in cfg and not cfg.get("chain"):
    # AGC+ on by default (1.1beta2, smart clipping), not for a network source: on a SpyServer the gain is the server's,
    # over rtl_tcp every step goes over the network; a VFO where it was switched off keeps it off
    cfg["smart_agc"] = cfg.get("driver", "rtl") not in ("spyserver", "rtltcp")
# VDL2, DAB and ISM need the rates and raw samples of an RTL dongle (over USB or rtl_tcp)
RTL_DONGLE = cfg.get("driver", "rtl") in ("rtl", "rtltcp")
if not RTL_DONGLE:
    cfg["ism"] = False
SPY_IQ_RATES = ()        # SpyServer: the rates whose whole band comes as I/Q (the others only as its spectrum)
if cfg.get("driver") == "spyserver":
    # SpyServer: the rates its server allows (asked once at start; spyserver.py)
    import spyserver
    if community_vfo.is_member_src(cfg.get("serial")):       # the VFO of a member of the community: its address and code of now
        try:
            _addr, _ticket = community_vfo.resolve(cfg["serial"])
            DRIVER_SAMPLE_RATES["spyserver"], SPY_IQ_RATES = spyserver.rates_for(_addr, ticket=_ticket)
            if SPY_IQ_RATES:
                cfg["cmty_rates"] = [DRIVER_SAMPLE_RATES["spyserver"], SPY_IQ_RATES]
        except RuntimeError as e:                             # at the start of RADIMCOM the launcher is not ready yet
            DRIVER_SAMPLE_RATES["spyserver"] = ()
            print(f"VFO {cfg['vfo']}: {e}")
        if not DRIVER_SAMPLE_RATES["spyserver"] and cfg.get("cmty_rates"):
            DRIVER_SAMPLE_RATES["spyserver"], SPY_IQ_RATES = map(tuple, cfg["cmty_rates"])      # as they were the last time
    else:
        DRIVER_SAMPLE_RATES["spyserver"], SPY_IQ_RATES = spyserver.rates_for(cfg.get("serial", ""))
    if not DRIVER_SAMPLE_RATES["spyserver"]:
        DRIVER_SAMPLE_RATES["spyserver"] = SPY_IQ_RATES = (int(cfg.get("sample_rate") or 912000),)
if cfg.get("driver") in DRIVER_SAMPLE_RATES:
    SAMPLE_RATES = DRIVER_SAMPLE_RATES[cfg["driver"]]
    if cfg["sample_rate"] not in SAMPLE_RATES:
        cfg["sample_rate"] = SAMPLE_RATES[0]
# DAB also on a SpyServer that sends a band wide enough (its rate resampled to 2.048 MS/s in dab.py, FULL IQ on)
DAB_IN_RATE = DAB_RATE if RTL_DONGLE else dab_pick_rate(SPY_IQ_RATES) if cfg.get("driver") == "spyserver" else None
DAB_NA = ("" if DAB_IN_RATE else
          f"DAB needs a SpyServer band of at least {DAB_MIN_RATE / 1e6:g} MS/s (this one allows up to "
          f"{max(SPY_IQ_RATES, default=0) / 1e6:g} MS/s)" if cfg.get("driver") == "spyserver" else
          f"DAB is not supported on {cfg.get('driver')} (RTL-SDR or SpyServer only)")
if not DAB_IN_RATE:
    cfg["dab"] = False
# VDL2 likewise: a SpyServer rate resampled to a multiple of 105 kS/s in vdl2.py
VDL2_IN_RATE = VDL2_RATE if RTL_DONGLE else vdl2_pick_rate(SPY_IQ_RATES) if cfg.get("driver") == "spyserver" else None
VDL2_NA = ("" if VDL2_IN_RATE else
           f"VDL2 needs a SpyServer band of at least {-(-(2 * VDL2_RS_PASS_HZ + VDL2_RS_GAP_HZ) // 105000) * 0.105:g} MS/s "
           f"(this one allows up to {max(SPY_IQ_RATES, default=0) / 1e6:g} MS/s)" if cfg.get("driver") == "spyserver" else
           f"VDL2 is not supported on {cfg.get('driver')} (RTL-SDR or SpyServer only)")
if not VDL2_IN_RATE:
    cfg["vdl2"] = False
if cfg.get("vdl2") and cfg.get("center_hz") == 136850000:
    cfg["center_hz"] = float(VDL2_CENTER)     # VDL2 left on with the centre of older versions: now a channel, on the DC spike
    cfg["tune_hz"] = float(VDL2_CENTER)
hub = Hub()
save_lock = threading.Lock()
save_timer = None


def save_config_later():
    """Saves the settings (frequency, mode…) with a delay, so tuning does not write all the time."""
    global save_timer

    def save():
        with save_lock:
            tmp = CONFIG_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(findme_mod.saved_cfg(iqplay.saved_cfg(cfg, receiver)), f, indent=2, ensure_ascii=False)   # IQ PLAYER: own values
                f.flush()
                os.fsync(f.fileno())     # without it a power cut can leave a file full of zero bytes
            try:                         # previous good version → .bak (launcher restores it if the file breaks)
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    old = f.read()
                json.loads(old)
                with open(CONFIG_PATH + ".bak", "w", encoding="utf-8") as f:
                    f.write(old)
                    f.flush()
                    os.fsync(f.fileno())
            except (OSError, ValueError):
                pass
            os.replace(tmp, CONFIG_PATH)

    if save_timer:
        save_timer.cancel()
    save_timer = threading.Timer(2.0, save)
    save_timer.daemon = True
    save_timer.start()


# ---------- daily decoder logs (turned on with LOG in the decoder card) ----------

LOG_KEYS = ("ft8", "wefax", "cw", "rtty", "sstv", "acars", "dsd", "ism", "packet", "pocsag", "hfdl", "ais", "adsb", "wspr", "msk144", "meteor", "q65", "bpsk", "navtex", "atc", "drm", "freedv")
_tag = cfg.get("vfo") or ""
logs = {"ft8": DayLog("ft8", _tag), "wefax": DayLog("wefax", _tag), "sstv": DayLog("sstv", _tag), "dsd": DayLog("dsd", _tag), "ism": DayLog("ism", _tag), "packet": DayLog("packet", _tag), "pocsag": DayLog("pocsag", _tag), "hfdl": DayLog("hfdl", _tag), "ais": DayLog("ais", _tag), "adsb": DayLog("adsb", _tag),
        "cw": TextLog("cw", _tag), "rtty": TextLog("rtty", _tag)}
logs["wspr"] = DayLog("wspr", _tag)
logs["msk144"] = DayLog("msk144", _tag)
logs["q65"] = DayLog("q65", _tag)
logs["bpsk"] = DayLog("bpsk", _tag)
logs["navtex"] = DayLog("navtex", _tag)
logs["atc"] = DayLog("atc", _tag)
logs["drm"] = DayLog("drm", _tag)
logs["freedv"] = DayLog("freedv", _tag)
logs["meteor"] = DayLog("meteor", _tag)
_saved_logged = {"wefax": None, "sstv": None}


def log_on(key):
    return bool(cfg.get("logs", {}).get(key, False))


def _mhz(hz):
    return f"{hz / 1e6:.6f} MHz"


def _adsb_log(aircraft):
    """ADS-B: one line per aircraft at most once a minute (hundreds of messages a second would flood the log)."""
    if not aircraft or not log_on("adsb"):
        return
    for a in aircraft:
        f = [a["icao"], a["flight"] or "-"]
        if a["squawk"]:
            f.append(f"sq {a['squawk']}")
        if a["emergency"]:
            f.append(a["emergency"].upper())
        if a["alt"] is not None:
            f.append(f"{a['alt']} ft")
        if a["gs"] is not None:
            f.append(f"{a['gs']:.0f} kt")
        if a["track"] is not None:
            f.append(f"trk {a['track']:.0f}")
        if a["vrate"] is not None:
            f.append(f"{a['vrate']:+d} ft/min")
        if a["lat"] is not None:
            f.append(f"pos {a['lat']:.4f} {a['lon']:.4f}")
            if a["dist_km"] is not None:
                f.append(f"{a['dist_km']:.0f} km az {a['az']}")
        if a["category"]:
            f.append(a["category"])
        lvl = f" {a['level']:.0f} dB" if a["level"] is not None else ""
        logs["adsb"].write(f"{_mhz(adsb_mod.FREQ_HZ)}{lvl} " + " ".join(f) + f" | {a['n']} msgs")


community_buf = None


def _pi_hosts():
    """The addresses of the Raspberry Pi servers: their receivers are not sent to the community by this PC."""
    import rtltcp
    out = set()
    for s in rtltcp.servers_in_use(_vfos_cfg()):
        host = rtltcp.split_server(s)[0]
        out |= {host, rtltcp.ip_of(host)}
    return out


def decoder_event(kind, data):
    """Decoder event to the browser and (if LOG is on) a line to the daily log."""
    if kind == "adsb":
        _adsb_log(data.pop("log", []))
    hub.event(kind, data)
    if community_buf is not None:
        community_buf.event(kind, data)     # what the community may get (community_out.py)
    if kind in ("ft8", "wspr"):
        try:
            spotting.decode(kind, data)     # PSK Reporter / WSPRnet, if set in SETTINGS › GENERAL › SPOTS
        except Exception:
            pass
    try:
        if kind == "ft8" and log_on("ft8"):
            logs["ft8"].write(f"{_mhz(data['freq_hz'])} {data['snr']:+d} dB DT {data['dt']:+.1f} "
                              f"{data['df']} Hz | {data['msg']}")
        elif kind == "wspr" and log_on("wspr"):
            logs["wspr"].write(f"{_mhz(data['freq_hz'])} {data['snr']:+d} dB DT {data['dt']:+.1f} drift {data['drift']:+d} | {data['msg']}")
        elif kind == "q65" and log_on("q65"):
            logs["q65"].write(f"{_mhz(data['freq_hz'])} {data['mode']} {data['snr']:+d} dB DT {data['dt']:+.1f} {data['df']} Hz | {data['msg']}")
        elif kind == "bpsk" and log_on("bpsk"):
            logs["bpsk"].write(f"{_mhz(data['freq_hz'])} {data['baud']} Bd {data['framing']} {data['snr']:.1f} dB | "
                               f"{data['sat'] + ' ' if data['sat'] else ''}{data['text']} | {data['hex']}")
        elif kind == "atc" and log_on("atc"):
            logs["atc"].write(atc_mod.log_line(data), data.get("t"))
        elif kind == "navtex" and log_on("navtex"):
            logs["navtex"].write(navtex_mod.log_line(data))
        elif kind == "drm" and log_on("drm"):
            logs["drm"].write(drm_mod.log_line(data))
        elif kind == "freedv" and log_on("freedv"):
            logs["freedv"].write(freedv_mod.log_line(data), data["t"])
        elif kind == "msk144" and log_on("msk144"):
            logs["msk144"].write(f"{_mhz(data['freq_hz'])} {data['snr']:+d} dB DF {data['df']} Hz frames {data['nav']} | {data['msg']}")
        elif kind == "meteor" and log_on("meteor"):
            logs["meteor"].write(f"{_mhz(data['freq_hz'])} {data['doppler']:+d} Hz {data['snr']:.1f} dB {data['dur']:.2f} s {data['kind']}"
                                 f"{meteor.log_name(data)}", data["ts"])     # the time of the echo; | the satellite / aircraft, H
        elif kind == "dsdcall" and log_on("dsd"):
            slot = f" slot {data['slot']}" if data["slot"] else ""
            alias = f" | {data['alias']}" if data["alias"] else ""
            logs["dsd"].write(f"{_mhz(data['freq_hz'])} {data['proto']}{slot} {data['type'] or 'call'}{' data' if data.get('data') else ''} to {data['tgt'] or '?'} "
                              f"from {data['src'] or '?'} {data['duration']:.1f} s{' ENC' if data['enc'] else ''}{alias}")
        elif kind == "ism" and data["n"] == 1 and not data.get("again") and not data.get("raw") and log_on("ism"):     # a repeated message only once
            dev = f" id {data['dev_id']}" if data["dev_id"] else ""
            ch = f" ch {data['channel']}" if data["channel"] else ""
            rssi = f" {data['rssi']} dB" if data["rssi"] is not None else ""
            logs["ism"].write(f"{_mhz(data['freq_hz'])}{rssi} {data['model']}{dev}{ch} | {data['text']}")
        elif kind == "hfdl" and log_on("hfdl"):
            who = " ".join(x for x in (data["flight"], data["reg"], data["icao"] and f"ICAO {data['icao']}") if x)
            pos = f" pos {data['lat']:.3f} {data['lon']:.3f}" if data["lat"] is not None else ""
            lbl = f" label {data['label']}" if data["label"] else ""
            sig = f" {data['sig']} dB" if data["sig"] is not None else ""
            text = data["text"].replace("\n", " / ")
            logs["hfdl"].write(f"{_mhz(data['freq_hz'])}{sig} {'↓' if data['dir'] == 'down' else '↑'} {data['gs'] or '?'} "
                               f"{who or '-'} {data['kind']}{lbl}{pos}" + (f" | {text}" if text else ""))
        elif kind == "ais" and log_on("ais"):
            who = " ".join(x for x in (f"MMSI {data['mmsi']}", data["name"] and f"'{data['name']}'", data["callsign"]) if x)
            pos = f" pos {data['lat']:.4f} {data['lon']:.4f}" if data["lat"] is not None else ""
            nav = " ".join(x for x in (data["sog"] is not None and f"{data['sog']} kt", data["cog"] is not None and f"COG {data['cog']}°",
                                       data["hdg"] is not None and f"HDG {data['hdg']}°") if x)
            lvl = f" {data['level']} dB" if data["level"] is not None else ""
            logs["ais"].write(f"{_mhz(data['freq_hz'])}{lvl} ch {data['channel']} {who} {data['type_name']}{pos}"
                              f"{' ' + nav if nav else ''}{' | ' + data['text'] if data['text'] else ''} | {data['nmea']}")
        elif kind == "packet" and log_on("packet"):
            logs["packet"].write(f"{_mhz(data['freq_hz'])} {data['baud']} Bd | {data['tnc2']}")
        elif kind == "pocsag" and log_on("pocsag"):
            text = data["text"].replace("\n", " / ")
            q = f" ({data['bad']} lost)" if data["bad"] else ""
            logs["pocsag"].write(f"{_mhz(data['freq_hz'])} {data['baud']} Bd RIC {data['ric']} F{data['func']} "
                                 f"{data['kind']}{q}" + (f" | {text}" if text else ""))
        elif kind == "cwtext" and log_on("cw"):
            f = cw.dial + (cw.tone or 0.0)
            logs["cw"].add(data["t"], f"{_mhz(f)} {round(1200 / cw.dot_ms)} WPM")
        elif kind == "rttytext" and log_on("rtty"):
            logs["rtty"].add(data["t"], f"{_mhz(cfg['tune_hz'])} {cfg['mode']} {rtty.baud} Bd "
                                        f"{round(rtty.shift or 0)} Hz")
        elif kind in ("sstvdone", "wefaxstate", "wefaxnew"):
            # an image was just saved: file name to the log (each only once)
            key = "sstv" if kind == "sstvdone" else "wefax"
            dec = sstv if key == "sstv" else wefax
            name = getattr(dec, "saved", None)
            if name and name != _saved_logged[key]:
                _saved_logged[key] = name
                if log_on(key):
                    logs[key].write(f"{_mhz(cfg['tune_hz'])} {cfg['mode']} | saved {key}/{name}")
    except Exception:
        pass            # a log error must not stop the decoder


ft8 = Ft8Decoder(on_decode=lambda d: decoder_event("ft8", d),
                 on_cycle=lambda t: hub.event("ft8cycle", {"time": t}))
wspr_dec = WsprDecoder(on_decode=lambda d: decoder_event("wspr", d), on_cycle=lambda i: hub.event("wsprcycle", i))
msk_dec = Msk144Decoder(on_decode=lambda d: decoder_event("msk144", d))
q65_dec = q65_mod.Q65Decoder(on_decode=lambda d: decoder_event("q65", d), on_cycle=lambda i: hub.event("q65cycle", i))
bpsk_dec = bpsk_mod.BpskDecoder(on_decode=lambda d: decoder_event("bpsk", d), on_stat=lambda d: hub.event("bpskstat", d))
navtex_dec = navtex_mod.NavtexDecoder(on_event=decoder_event)
cell_scan = cellscan_mod.CellScanner(on_event=decoder_event)
tetra_dec = tetra_mod.Tetra(on_event=lambda kind, data: hub.event(kind, data))   # DECODERS › UTILITY › TETRA: only to the page, no log
gnss_rx = gnss_mod.Gnss(on_event=decoder_event)       # DECODERS › UTILITY › GPS (pocket_trk of PocketSDR)
lrpt_rx = lrpt_mod.Lrpt(on_event=lambda kind, d: hub.event(kind, d), vfo=(VFO or {}).get("name", ""))   # DECODERS › WEATHER › METEOR-M
atc_stt = atc_mod.AtcStt(on_event=decoder_event, on_state=lambda: hub.event("status", state()))   # ATC key: airband speech to text
meteors = meteor.MeteorCounter(_tag, on_echo=lambda e: decoder_event("meteor", e))


def wefax_retune(old_hz, new_hz):
    """WEFAX AFC: the signal centre is off 1900 Hz -> retune the VFO (USB only; not while the Doppler correction
    or ATU tunes, nor when somebody tuned elsewhere meanwhile). In its own thread: called from the receiver thread."""
    if cfg["mode"] != "USB" or cfg["tune_hz"] != old_hz or receiver.atune.active:
        return
    if doppler is not None and doppler.on:
        return
    threading.Thread(target=rotor_set_freq, args=(float(new_hz),), name="wefax-afc", daemon=True).start()


wefax = WefaxDecoder(on_event=decoder_event, on_retune=wefax_retune)
cw = CwDecoder(on_event=decoder_event, mode="skimmer")    # always the skimmer: all stations in the table
rtty = RttyDecoder(on_event=decoder_event)
_qth_cache = [0.0, None]


def own_station():
    """(lat, lon) of the station (MENU › SETUP › LOCATION), for the APRS distances; read at most once a minute."""
    if time.monotonic() - _qth_cache[0] > 60:
        _qth_cache[0] = time.monotonic()
        try:
            st_ = location.load()
            _qth_cache[1] = (float(st_["lat"]), float(st_["lon"]))
        except Exception:
            _qth_cache[1] = None
    return _qth_cache[1]


packet = PacketDecoder(on_event=decoder_event, station=own_station)
pocsag = PocsagDecoder(on_event=decoder_event)
sonde = SondeDecoder(on_event=decoder_event, station=own_station, log_dir=os.path.join(LOG_DIR, "radiosonde"), tag=_tag)

sstv = SstvDecoder(on_event=decoder_event)
acars = AcarsDecoder(on_event=hub.event, tag=_tag)
acars.log_on = log_on("acars")
dsd = DsdDecoder(on_event=decoder_event)
drm_dec = drm_mod.DrmDecoder(on_event=decoder_event)     # DRM mode: Dream (lib\drm\dream.exe)
freedv_dec = freedv_mod.FreedvDecoder(on_event=decoder_event, version=cfg.get("freedv_version", "auto"))   # FREEDV mode
if cfg.get("dsd_protocol") in DSD_PROTOCOLS:
    dsd.protocol = cfg["dsd_protocol"]
if cfg.get("dsd_slot") in DSD_SLOTS:
    dsd.slot = cfg["dsd_slot"]
dsd.afc_on = cfg.get("dsd_afc", True)
if float(cfg.get("dsd_filter", DSD_BW)) not in DSD_FILTERS:
    cfg["dsd_filter"] = DSD_BW
dsd.filter_hz = float(cfg.get("dsd_filter", DSD_BW))


def dsd_retune(old_hz, new_hz):
    """DSD AFC: the signal is off the tuned frequency -> retune the VFO onto it (not while the Doppler correction tunes,
    nor when somebody tuned elsewhere meanwhile). In its own thread: called from the receiver thread."""
    if cfg["mode"] != DSD_MODE or cfg["tune_hz"] != old_hz:
        return
    if doppler is not None and doppler.on:
        return
    threading.Thread(target=rotor_set_freq, args=(float(new_hz),), name="dsd-afc", daemon=True).start()


dsd.on_retune = dsd_retune
vdl2 = Vdl2Decoder(on_acars=acars.accept_vdl2, on_atn=acars.accept_atn, on_state=lambda i: hub.event("vdl2state", i),
                  on_pos=acars.accept_pos)


def dab_tune(hz):
    """welle-cli asks for a DAB ensemble: the VFO goes there at 2.048 MS/s, a SpyServer at DAB_IN_RATE (called from the
    rtl_tcp thread)."""
    if cfg.get("tune_hz") != hz or cfg.get("sample_rate") != DAB_IN_RATE:
        receiver.update({"sample_rate": DAB_IN_RATE, "center_hz": float(hz), "tune_hz": float(hz)})
    cfg["dab_channel"] = dab.channel
    save_config_later()


dab = DabDecoder(on_tune=dab_tune, on_state=lambda i: hub.event("dabstate", i))
ism = IsmDecoder(on_event=decoder_event, on_state=lambda i: hub.event("ismstate", i))
hfdl = HfdlDecoder(on_event=decoder_event, on_state=lambda i: hub.event("hfdlstate", i))
ais = AisDecoder(on_event=decoder_event, on_state=lambda i: hub.event("aisstate", i))
adsb = AdsbDecoder(on_event=decoder_event, on_state=lambda i: hub.event("adsbstate", i), station=own_station,
                   range_path=data("adsb_range.json"))     # the range map is one for the station (all VFOs)
adsb.ext_on = bool(cfg.get("adsb_fr24"))   # FR24 ticked in the ADS-B card: the ADS-B RECEIVER joins its aircraft in
fr24 = fr24_mod.Fr24Feed(station=own_station, keep=lambda: (adsb.enabled and adsb.ext_on) or bool(community_buf and community_buf.wanted("fr24")))   # SETTINGS › ADS-B RECEIVER
fr24.on_update = adsb.ext_update
_saved_logged.update(wefax=getattr(wefax, "saved", None), sstv=getattr(sstv, "saved", None))


def tx_capable():
    """The VFO can transmit (LimeSDR); transmitting must still be enabled in SET (tx_enabled)."""
    if OWNER:
        return False                 # chained VFO: the owner VFO has the transmitter
    return cfg.get("driver") == "lime" or hasattr(receiver.sdr, "tx_start")


def audio_muted():
    """These decoders work on the raw samples or the baseband; the audio of their VFO would only be noise.
    A running scan pauses ACARS, so its audio is heard (the raw-sample decoders do not let a scan start)."""
    if receiver.scan.on and not (vdl2.enabled or ism.enabled or hfdl.enabled or ais.enabled or adsb.enabled):
        return False
    return (acars.enabled or vdl2.enabled or ism.enabled or hfdl.enabled or ais.enabled or adsb.enabled
            or sonde.enabled)      # SONDE: the audio of a sonde is only noise (single or MULTI)


CMTY_SRC = community_vfo.label(cfg.get("serial")) if cfg.get("driver") == "spyserver" else ""


def state():
    capable = tx_capable()
    return rig_tx_state(dict(receiver.state(), ft8=ft8.enabled, ft8_proto=ft8.proto, ft8_error=ft8.error, wspr=wspr_dec.enabled, wspr_error=wspr_dec.error, wspr_info=wspr_dec.info, wspr_prog=wspr_dec.progress(), msk144=msk_dec.enabled, msk144_error=msk_dec.error, msk144_info=msk_dec.info, meteor=meteors.enabled, meteor_error=meteors.error, meteor_info=meteors.info, wefax=wefax.enabled, cw=cw.enabled, rtty=rtty.enabled, packet=packet.enabled, pocsag=pocsag.enabled, sonde=sonde.enabled, sonde_multi=sonde.multi,
                sstv=sstv.enabled, acars=acars.enabled, vdl2=vdl2.enabled, vdl2_error=vdl2.error, vdl2_na=VDL2_NA, vdl2_region=vdl2.region, cpdlc=acars.cpdlc_on,
                dsd=dsd.info(), dab=dab.enabled, dab_error=dab.error, dab_na=DAB_NA, dab_channel=dab.channel, dab_sids=cfg.get("dab_sids") or {}, ism=ism.enabled, ism_error=ism.error, ism_raw=ism.raw, hfdl=hfdl.enabled, hfdl_error=hfdl.error, ais=ais.enabled, ais_error=ais.error, adsb=adsb.enabled, adsb_error=adsb.error, ism_hz=cfg.get("ism_hz", ISM_DEFAULT), audio_muted=audio_muted(), recording=recorder.state(), iq_rec=iq_recorder.state(), retro=retro.state(), **q65_dec.status(), **bpsk_dec.status(), **navtex_dec.status(), **freedv_dec.status(),**cell_scan.status(), **gnss_rx.status(), **tetra_dec.status(), **lrpt_rx.status(), **atc_stt.status(), **drm_dec.status(),logs={k: log_on(k) for k in LOG_KEYS},
                **doppler_trsp(), antenna=cfg.get("antenna", ""),
                **(globals()["nc_session"].state() if "nc_session" in globals() else {}),   # NC (noisecancel.py)
                spy=receiver.spy_server.brief() if receiver.spy_server else None,   # SpyServer clients: VFO display icon (spyshare.py)
                spy_cm=receiver.spy_server.member_state() if receiver.spy_server else None,    # shared with the community (community_vfo.py)
                cmty_src=CMTY_SRC,                       # "Dano · VFO A": the VFO of a member this one listens to
                cmty_serial=cfg.get("serial") if CMTY_SRC else "",     # cmty:<uid>/<host>/<vfo>: the same, whole (the cards tell the devices apart)
                tx_capable=capable, tx_enabled=bool(cfg.get("tx_enabled", False)),
                can_tx=capable and bool(cfg.get("tx_enabled", False)) and hasattr(receiver.sdr, "tx_start")))


def rig_tx_state(d):
    """The FT-897 held by this VFO (rigfollow.py) transmits through the same PTT key, SPACE and /api/tx as the LimeSDR."""
    rf = globals().get("rig_follow")      # None while the module is still loading
    if rf is None or not rf.holds():
        return d
    why, on = rf.why_no_tx(), rf.transmitting()
    d["tx_why"] = why                     # also with PTT OFF: the PTT key says where to switch it on
    fs = globals().get("ft8_station")
    if fs is not None:
        d["ft8tx"] = fs.status()          # DECODERS › FT8 › TX (ft8qso.py)
    mt = globals().get("mic_tx")
    if mt is not None:
        d["mictx"] = mt.status()          # the MIC key (mictx.py)
    ct = globals().get("cw_tx")
    if ct is not None:
        d["cwtx"] = ct.status()           # DECODERS › CW › TX (cwtx.py)
    tt = rf.tx_target()
    d["rig_rpt_hz"] = tt[0] if tt else None     # PTT goes to this repeater input / satellite uplink (rigfollow.tx_target)
    d["rig_tx_what"] = tt[2] if tt else ""
    d["rig_tx_mode"] = (rf.air_mode() if on else tt[1]) if tt else ""   # LSB for USB on an inverting transponder
    d["rig_swr_fault"] = rf.swr_fault             # HIGH SWR ended TX: the message under the clock (txmeter.js)
    if rf.ptt_here():
        d.update(rig_ptt=True, tx=bool(d.get("tx")) or on, can_tx=on or not why)
    if on:
        import txaudio
        d["tx_mod"] = txaudio.level()     # the TX row of the VFO window (txmeter.js): peak of the audio to the radio
        if d["tx_mod"] is not None:       # + the Windows volume after it, for its tooltip (only while audio is sent)
            d["tx_vol"] = outvol.cached(ft8_station.cfg["device"])
        r = rf.radio or {}
        if r.get("tx"):                   # the PO row of the VFO window (txmeter.js): PO meter 0-15, HIGH SWR flag
            d["rig_po"], d["rig_high_swr"] = r.get("po"), bool(r.get("high_swr"))
            if rf.shows_alc():            # SETTINGS › FT-897 › TX meter: ALC 0-15 in the PO row (not FM), None = not known
                d["rig_alc"] = r.get("alc")
        ta = globals().get("tx_auto")
        if ta is not None and ta.state["state"]:
            d["tx_auto"] = ta.state       # TUNE looks for the level (txauto.py): shown in the TX MOD row
    return d


def doppler_trsp():
    """Satellite and transponder shown in blue in the name frame of the VFO while the Doppler correction tunes it."""
    if doppler is not None and doppler.on:
        return {"trsp_sat": doppler.name, "trsp_name": doppler.label or "Doppler",
                "trsp_hz": round(doppler.f_sat)}                   # as the satellite sends it, without Doppler (community.py)
    return {"trsp_name": "", "trsp_sat": ""}


def cw_band():
    """Where to look for the CW tone relative to the tuned frequency: in the passband of the current mode."""
    mode = cfg["mode"]
    bw = float(cfg.get("bandwidth", {}).get(mode, 3000))
    if mode == "USB":
        return (150.0, bw)
    if mode == "LSB":
        return (-bw, -150.0)
    return (-bw / 2, bw / 2)


def on_baseband(base, fs, dial_hz):
    if receiver.scan.on:
        return                           # SCAN: the decoders of this VFO are paused (they would get every channel)
    ft8.feed(base, fs, dial_hz)
    wspr_dec.feed(base, fs, dial_hz)
    msk_dec.feed(base, fs, dial_hz)
    q65_dec.feed(base, fs, dial_hz)
    bpsk_dec.feed(base, fs, dial_hz)
    navtex_dec.feed(base, fs, dial_hz)
    tetra_dec.feed(base, fs, dial_hz)
    meteors.feed(base, fs, dial_hz)
    wefax.feed(base, fs, dial_hz)
    if cw.enabled:
        cw.feed(base, fs, dial_hz, cw_band())
    if rtty.enabled:
        rtty.feed(base, fs, dial_hz, cw_band())
    if packet.enabled:
        packet.feed(base, fs, dial_hz)
    if pocsag.enabled:
        pocsag.feed(base, fs, dial_hz)
    if sonde.enabled:
        sonde.feed(base, fs, dial_hz)
    acars.feed(base, fs, dial_hz)


recorder = Recorder()
# REC IQ: the raw samples of the dongle to WAV (SDR# style) in the subfolder iq of the recordings folder (iqrec.py)
iq_recorder = IqRecorder(lambda: os.path.join(recorder_mod.day_folder(recorder.folder), "iq"), (VFO or {}).get("name", ""))
# PRE-REC (retro.py): the last minute of raw IQ in RAM, replayed by Alt+click on the waterfall (retro.py)
retro = RetroBuffer((VFO or {}).get("name", ""))
import bwtest  # noqa: E402
bw_capture = bwtest.Capture()   # BW TEST: this VFO as the receiver of a test (SETTINGS › FT-897)
bwtest.apply_saved(data(bwtest.RESULT_FILE))   # the measured passband: LSB shift of MIC TX, FT8 TX range
retro.set(on=bool(cfg.get("retro", False)), seconds=cfg.get("retro_s", 60))
# REC / REC SQ / REC IQ that were on before the server stopped go on again (saved by /api/set, not by the shutdown)
for _kind, _key in (("cont", "rec"), ("squelch", "rec_sq")):
    try:
        recorder.set(_kind, bool(cfg.get(_key, False)))
    except ValueError as _e:
        print(f"{_key} not restored: {_e}", flush=True)
iq_recorder.set(bool(cfg.get("rec_iq", False)))
# GRAVES REC (meteor_rec.py): the echoes as MP3 (and their IQ) into the recordings folder, beside the page event
meteor_rec = meteor_rec_mod.MeteorRec(meteors, lambda: recorder.folder, retro, (VFO or {}).get("name", ""), _tag)
_meteor_echo = meteors.on_echo
meteors.on_echo = lambda e: (_meteor_echo(e), meteor_rec.echo(e))


def _dab_recording():
    """REC / REC SQ with DAB: the MP3 of the station playing (welle-cli, a second listener beside the browser) goes
    into the recording as it comes. Follows a change of the station or channel; stops with the buttons or DAB off."""
    while True:
        time.sleep(0.5)
        if not (dab.enabled and any(t.on for t in recorder.tracks.values())):
            continue
        channel = dab.channel
        sid = (cfg.get("dab_sids") or {}).get(channel)
        if not sid:
            continue
        label = sid
        try:
            label = next((s["label"] for s in dab.mux().get("services", []) if s.get("sid") == sid and s.get("label")), sid)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        try:
            stream = dab.audio(sid)
        except OSError:
            time.sleep(2)                          # welle-cli not ready yet
            continue
        hz = CHANNEL_HZ.get(channel, 0)
        try:
            for chunk in stream:
                recorder.feed_mp3(chunk, hz, label)
                if not (dab.enabled and dab.channel == channel and (cfg.get("dab_sids") or {}).get(channel) == sid
                        and any(t.on for t in recorder.tracks.values())):
                    break
        finally:
            stream.close()


threading.Thread(target=_dab_recording, daemon=True, name="dab-rec").start()


def on_audio(pcm):
    if dab.enabled or audio_muted():      # DAB: the audio is welle-cli's MP3
        return
    audiolat.produced(pcm)                # SETTINGS › RADIMCOM › AUDIO LATENCY (audiolat.py)
    hub.audio_chunk(pcm)
    if tetra_dec.enabled:                 # TETRA voice is not recorded
        return
    mw = receiver.mw.rec_parts(recorder.tracks["squelch"].on)   # MULTIWATCH: REC SQ per demodulator
    recorder.feed(pcm, receiver.fs / DECIM, cfg["tune_hz"], cfg["mode"], mw)


find_me = findme_mod.FindMe(                      # ROTOR CONTROL › FIND_ME: the direction of the tuned signal
    findme_mod.Vfo(lambda: receiver, cfg, OWNER["name"] if OWNER else ""),
    findme_mod.http_rotor((ALL_VFOS[0] if VFO else cfg).get("port", 8434)), data(findme_mod.FILE), VFO["name"] if VFO else "")
receiver = Receiver(
    cfg,
    on_row=lambda row, center, span, full, full_c, full_span, n=1: hub.event("wf", {
        "c": center, "span": span, "n": n, "row": base64.b64encode(row).decode(),   # n rows (one per FFT), oldest first
        **({"fc": full_c, "fspan": full_span, "full": base64.b64encode(full).decode()} if full else {})}),
    on_audio=on_audio,
    on_status=lambda: hub.event("status", state()),
    on_baseband=on_baseband,
    on_demod=lambda audio, fs: None if receiver.scan.on else sstv.feed(audio, fs),
    on_meter=lambda db: (hub.event("meter", {"db": round(db, 1)}), find_me.feed(db, receiver.sagc.clip)),
    on_dsd=dsd.process,
    on_drm=drm_dec.process,
)
if CMTY_SRC:                                     # the VFO of a member: its owner sets the gain, AGC+ here would be blind
    receiver.owner_gain, cfg["smart_agc"] = True, False
receiver.on_wide = lambda db: hub.event("wide", {"db": round(db, 2)})   # SUN NOISE › Meter WIDE: the noise of the whole band
receiver.on_freedv = freedv_dec.process
receiver.on_tetra = tetra_dec.audio       # TETRA: its voice (or silence) instead of the audio
receiver.on_voice = lambda audio, env, fs: atc_stt.feed(audio, env, fs, cfg["tune_hz"], cfg["mode"])   # ATC: before LPF / HPF
receiver.want_rows = lambda: hub.wants("wf")   # no spectrum / waterfall rows built while no browser takes them
dsd.set_enabled(cfg["mode"] == DSD_MODE)
# one decoder on the IQ (IQ_ONE): a config from an older version may have several on (e.g. DAB with SONDE); the first of
# this order stays, the others are left off
_iq_on = [k for k in ("dab", "adsb", "vdl2", "acars", "ism", "hfdl", "ais", "sonde") if cfg.get(k)]
for _k in _iq_on[1:]:
    cfg[_k] = False
ft8.proto = "LQ8" if cfg.get("ft8_proto") == "LQ8" else "FT8"
ft8.set_enabled(cfg.get("ft8", False))
wspr_dec.set_enabled(cfg.get("wspr", False))
msk_dec.set_enabled(cfg.get("msk144", False))
q65_dec.configure(cfg)
bpsk_dec.configure(cfg)
navtex_dec.configure(cfg)
cell_scan.configure(cfg)
gnss_rx.configure(cfg)
tetra_dec.configure(cfg)


def tetra_retune(old_hz, new_hz):
    """TETRA AFC: the VFO onto the carrier (not while the Doppler correction or SCAN tunes, nor when somebody tuned
    elsewhere meanwhile)."""
    if cfg["tune_hz"] != old_hz or receiver.scan.on or (doppler is not None and doppler.on):
        return
    threading.Thread(target=rotor_set_freq, args=(new_hz,), name="tetra-afc", daemon=True).start()


tetra_dec.on_retune = tetra_retune
lrpt_rx.configure(cfg)
meteors.set_enabled(cfg.get("meteor", False))
wefax.slant_ppm = float(cfg.get("wefax_slant_ppm", 0.0))
wefax.afc_vfo = bool(cfg.get("wefax_afc_vfo", True))
wefax.set_enabled(cfg.get("wefax", False))
cw.set_options(span=(cfg.get("cw_opts") or {}).get("span"))
cw.set_enabled(cfg.get("cw", False))
try:
    rtty.set_options(cfg.get("rtty_opts") or {})
except (TypeError, ValueError):
    pass
rtty.set_enabled(cfg.get("rtty", False))
packet.set_options(cfg.get("packet_opts") or {})
packet.set_enabled(cfg.get("packet", False))
pocsag.set_options(cfg.get("pocsag_opts") or {})
pocsag.set_enabled(cfg.get("pocsag", False))
sonde.set_enabled(cfg.get("sonde", False))
sonde.set_multi(cfg.get("sonde_multi", True))
sonde.set_types(cfg.get("sonde_types"))
sstv.set_enabled(cfg.get("sstv", False))
acars.set_enabled(cfg.get("acars", False) and not cfg.get("vdl2", False))


def on_raw(raw, fs, center_hz):
    iq_recorder.feed(raw, fs, center_hz)
    bw_capture.feed(raw, fs, center_hz)   # BW TEST (bwtest.py): the raw IQ in RAM only while a test listens here
    retro.feed(raw, fs, center_hz)
    vdl2.feed_raw(raw, fs, center_hz)
    dab.feed_raw(raw, fs, center_hz, receiver.lo)
    ism.feed_raw(raw, fs, center_hz)
    hfdl.feed_raw(raw, fs, center_hz)
    if ais.enabled:
        ais.feed_raw(raw, fs, center_hz, receiver.raw_band())
    adsb.feed_raw(raw, fs, center_hz)
    cell_scan.feed_raw(raw, fs, center_hz)
    gnss_rx.feed_raw(raw, fs, center_hz)
    lrpt_rx.feed_raw(raw, fs, center_hz)
    if sonde.enabled and sonde.multi:
        sonde.feed_wide(raw, fs, center_hz, visible_view(fs, center_hz))
    if cw.enabled and cw.span == "visible":
        cw.feed_raw(raw, fs, center_hz, visible_view(fs, center_hz))


def visible_view(fs, center_hz):
    """(lo, hi) Hz of the spectrum shown on the waterfall (the whole band before the first line)."""
    start = receiver.view_start
    if start is None:
        return center_hz - fs / 2, center_hz + fs / 2
    bin_hz = fs / WF_FFT
    lo = center_hz - fs / 2 + start * bin_hz
    return lo, lo + fs / zoom_of(cfg)


receiver.on_raw = on_raw
# a VFO of a member comes as narrow as the voice needs (compact.py), these take more of the channel
receiver.wide_dec = lambda: any(d.enabled for d in (cw, rtty, packet, pocsag, sonde, bpsk_dec, navtex_dec, wefax, acars, meteors))
receiver.raw_bw = lambda: ais_mod.iq_width(cfg["tune_hz"]) if ais.enabled else 0   # SpyServer with Full IQ off: both AIS channels
receiver.on_spurs = save_config_later
vdl2.set_region(cfg.get("vdl2_region", "eu"))
vdl2.set_enabled(cfg.get("vdl2", False))
acars.set_vdl2(vdl2.enabled)
if cfg.get("dab_channel") in CHANNEL_HZ:
    dab.channel = cfg["dab_channel"]          # the page shows the saved channel also while DAB is off
dab.in_rate = DAB_IN_RATE or DAB_RATE
vdl2.in_rate = VDL2_IN_RATE if VDL2_IN_RATE != VDL2_RATE else None   # a SpyServer rate: resampled in vdl2.py
if cfg.get("dab") and DAB_IN_RATE and not OWNER:
    dab.set_enabled(True, cfg.get("dab_channel", DAB_DEFAULT))


def sync_dsd(mode=None):
    """dsd-fme runs only in the DSD mode and not under DAB (DAB keeps the mode of the VFO, but its sound comes from
    welle-cli: dsd-fme would only decode noise there)."""
    dsd.set_enabled((mode or cfg["mode"]) == DSD_MODE and not dab.enabled)
    drm_dec.set_enabled((mode or cfg["mode"]) == DRM_MODE and not dab.enabled)    # Dream likewise (DRM mode)
    freedv_dec.set_enabled((mode or cfg["mode"]) == FREEDV_MODE and not dab.enabled)


sync_dsd()
ism.set_raw(cfg.get("ism_raw", False))
if cfg.get("ism") and RTL_DONGLE and not OWNER:
    ism.set_enabled(True)
if cfg.get("hfdl") and not OWNER:
    hfdl.set_enabled(True)
if cfg.get("ais") and not OWNER:
    ais.set_enabled(True)
if cfg.get("adsb") and not OWNER:
    adsb.set_enabled(True)


def sync_cpdlc():
    """The CPDLC card has no button of its own: it runs with either link (ACARS or VDL2)."""
    acars.set_cpdlc(acars.enabled or vdl2.enabled)


sync_cpdlc()

app = Flask(__name__, static_folder="static")


def remote_source():
    """The host of a receiver at another place this VFO listens to ("" = our station): nothing it hears is reported as ours."""
    import rtltcp
    return rtltcp.remote_source(cfg.get("driver"), cfg.get("serial"))


community_buf = community_out.register(app, adsb, lambda: cfg.get("driver"),
                                       lambda: bool(globals().get("doppler") and doppler.on) or bool(remote_source()),
                                       fr24, lambda: _pi_hosts())
app.register_blueprint(vectormaps.bp)   # vector maps of the decoder maps (/api/vectormaps…)


def same_host(req):
    """Only pages of this RADIMCOM may give rotor commands (any port, the VFOs have their own)."""
    from urllib.parse import urlsplit
    origin = req.headers.get("Origin")
    return not origin or urlsplit(origin).hostname == urlsplit(req.host_url).hostname


# The VFO page runs on the launcher's port and talks to the receivers of the individual VFOs through their ports: allowed
# for it (CORS), refused for the page of anybody else.
webguard.register(app, cors=True)


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/update")
def api_update():
    """Newer version on GitHub Releases (update_check.py). With the launcher the page asks the launcher instead."""
    return jsonify(update_check.info())


@app.route("/api/whatsnew", methods=["GET", "POST"])
def api_whatsnew():
    """What's new in this version (INSTALL.txt); POST = the window was closed, not shown again until the next version."""
    return jsonify(update_check.whats_new_seen() if request.method == "POST" else update_check.whats_new())


@app.route("/api/state")
def api_state():
    return jsonify(dict(state(), sample_rates=SAMPLE_RATES, modes=MODES, ft8_freqs=FT8_FREQS, lq8_freqs=lq8.FREQS, wspr_freqs=WSPR_FREQS, msk144_freqs=MSK144_FREQS, acars_freqs=ACARS_FREQS,
                        vdl2_freqs=region_freqs(vdl2.region), vdl2_region_freqs={r: region_freqs(r) for r in VDL2_REGIONS}, vdl2_center=VDL2_CENTER, vdl2_rate=VDL2_IN_RATE or VDL2_RATE, tx_bands=TX_BANDS,
                        dab_channels=DAB_CHANNELS, ism_freqs=ISM_FREQS, hfdl_bands=hfdl_mod.BANDS,
                        hfdl_stations=hfdl_mod.STATIONS, ais_center=ais_mod.CENTER_HZ, ais_channels=sorted(ais_mod.CHANNELS), adsb_freq=adsb_mod.FREQ_HZ))


# ---------- transmitting (PTT) ----------
# While PTT is held the browser sends {"ptt": true} every ~300 ms. If they stop coming (closed tab,
# lost connection, missed key release), a watchdog turns transmitting off within TX_HOLD_S. TX_MAX_S is
# a fixed limit for one transmission.
TX_HOLD_S = 1.5
TX_MAX_S = 120
# Transmitting is off by default; it is enabled in SET (cfg "tx_enabled", LimeSDR only).
# In FM mode PTT transmits the test message from tx_audio/test_message.wav in a loop (if it exists),
# otherwise an unmodulated carrier.
TX_AUDIO = data("tx_audio", "test_message.wav")
TX_FM_DEV = 2500.0     # deviation for a 12.5 kHz channel
TX_GAP_S = 0.7         # silence between repetitions of the message
# !!! DO NOT EXTEND THESE LIMITS. Anyone who modifies or removes them is solely responsible for any
# !!! transmission outside the bands they are licensed for (see LICENSE, "Radio transmission notice").
# TX is allowed only inside these bands (IARU Region 1 / CEPT). The whole emission must fit in:
# the tuned frequency ± TX_EDGE_HZ (FM ±2.5 kHz deviation + 3 kHz audio). Checked here on the server,
# so no client can transmit outside them. National rules may be narrower - the operator is responsible.
TX_BANDS = [
    (1_810_000, 2_000_000, "160 m"),
    (3_500_000, 3_800_000, "80 m"),
    (5_351_500, 5_366_500, "60 m"),
    (7_000_000, 7_200_000, "40 m"),
    (10_100_000, 10_150_000, "30 m"),
    (14_000_000, 14_350_000, "20 m"),
    (18_068_000, 18_168_000, "17 m"),
    (21_000_000, 21_450_000, "15 m"),
    (24_890_000, 24_990_000, "12 m"),
    (26_960_000, 27_410_000, "CB 27 MHz"),
    (28_000_000, 29_700_000, "10 m"),
    (50_000_000, 52_000_000, "6 m"),
    (70_000_000, 70_500_000, "4 m"),
    (144_000_000, 146_000_000, "2 m"),
    (430_000_000, 440_000_000, "70 cm"),
    (446_000_000, 446_200_000, "PMR446"),
    (1_240_000_000, 1_300_000_000, "23 cm"),
]
TX_EDGE_HZ = 5000


def tx_band(hz):
    """Name of the TX band that holds the whole emission at hz, otherwise None."""
    for lo, hi, name in TX_BANDS:
        if lo + TX_EDGE_HZ <= hz <= hi - TX_EDGE_HZ:
            return name
    return None


tx_lock = threading.Lock()
tx_seen = 0.0
tx_since = 0.0
tx_audio = None


def load_tx_audio():
    """WAV (mono, 16 bit) -> (audio ±1 limited to 3 kHz, sample rate); loaded once."""
    global tx_audio
    if tx_audio is None:
        with wave.open(TX_AUDIO) as w:
            rate = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())
        x = x.mean(axis=1).astype(np.float32)
        x = np.convolve(x, lowpass(3000.0, rate, 127), mode="same")
        x /= max(float(np.abs(x).max()), 1e-9)
        x = np.concatenate((x, np.zeros(int(TX_GAP_S * rate), np.float32)))
        tx_audio = (x, rate)
    return tx_audio


def tx_off(reason):
    sdr = receiver.sdr
    if sdr is not None and getattr(sdr, "tx_on", False):
        sdr.tx_stop()
        print(f"TX off ({reason})", flush=True)
        hub.event("status", state())


def tx_watchdog():
    while True:
        time.sleep(0.2)
        with tx_lock:
            sdr = receiver.sdr
            if sdr is None or not getattr(sdr, "tx_on", False):
                continue
            now = time.time()
            if now - tx_seen > TX_HOLD_S:
                tx_off("no PTT keepalive")
            elif now - tx_since > TX_MAX_S:
                tx_off("time limit")


@app.route("/api/tx", methods=["POST"])
def api_tx():
    global tx_seen, tx_since
    body = request.get_json(force=True, silent=True) or {}
    sdr = receiver.sdr
    if not hasattr(sdr, "tx_start") and rig_follow.ptt_here():   # the FT-897 held by this VFO (rigfollow.py)
        try:
            rig_follow.ptt(bool(body.get("ptt")))
        except (ValueError, RuntimeError, OSError) as e:          # refused, or a serial error: PTT is off
            return jsonify(error=str(e)), 400
        return jsonify(state())
    if sdr is None or not hasattr(sdr, "tx_start"):
        return jsonify(error="this VFO cannot transmit"), 400
    if body.get("ptt") and cfg["mode"] == DSD_MODE:
        return jsonify(error="no transmitting in the DSD mode (receive only)"), 400
    if body.get("ptt") and not cfg.get("tx_enabled", False):
        return jsonify(error="TX is disabled (enable it in SET)"), 400
    with tx_lock:
        if not body.get("ptt"):
            tx_off("PTT released")
            return jsonify(state())
        if receiver.lo:
            return jsonify(error="TX only without the upconverter (set upconverter OFF)"), 400
        tune = float(cfg["tune_hz"])
        if not tx_band(tune):
            tx_off("out of TX bands")
            return jsonify(error=f"{tune / 1e6:.4f} MHz is outside the allowed TX bands (ham, CB, PMR446)"), 400
        tx_seen = time.time()
        if not sdr.tx_on:
            try:
                fm = None
                if cfg["mode"] == "FM" and os.path.exists(TX_AUDIO):
                    audio, rate = load_tx_audio()
                    fm = (audio, rate, TX_FM_DEV)
                info = sdr.tx_start(tune, fm=fm)
            except Exception as e:
                return jsonify(error=str(e)), 500
            tx_since = tx_seen
            print(f"TX on {info}", flush=True)
            hub.event("status", state())
    return jsonify(state())


threading.Thread(target=tx_watchdog, name="tx-watchdog", daemon=True).start()


@app.route("/api/ft8", methods=["GET", "DELETE"])
def api_ft8():
    """The newest decodes; DELETE (CLR) clears them, the stations heard and the QSO window."""
    if request.method == "DELETE":
        ft8.clear()
        ft8_station.clear_window()
        hub.event("ft8clear", {})
        hub.event("ft8stclear", {})
        return jsonify(ok=True)
    return jsonify(list(ft8.decodes))


@app.route("/api/ft8/stations", methods=["GET", "DELETE"])
def api_ft8_stations():
    """Stations heard in the last 24 h (call, locator + lat/lon, newest message, SNR, frequency, time);
    DELETE clears them (CLR of the station map)."""
    if request.method == "DELETE":
        ft8.clear_stations()
        hub.event("ft8stclear", {})
        return jsonify(ok=True)
    return jsonify(ft8.station_list())


@app.route("/api/wspr")
def api_wspr():
    return jsonify(list(wspr_dec.decodes))


@app.route("/api/retro/clip", methods=["POST"])
def api_retro_clip():
    """PRE-REC: {"t": unix time, "hz": frequency} -> WAV of up to 20 s demodulated from the IQ kept in RAM, with the mode,
    filter and all the AUDIO keys of this VFO (no squelch); X-Retro-Start / X-Retro-Seconds say what it is."""
    body = request.get_json(force=True) or {}
    try:
        t, hz = float(body["t"]), float(body["hz"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "t and hz must be numbers"}), 400
    wav, info = retro.clip_wav(t, hz, dict(cfg))       # the whole AUDIO chain of this VFO as it is set now
    if wav is None:
        return jsonify({"error": info}), 404
    return Response(wav, mimetype="audio/wav", headers={"X-Retro-Start": f"{info['start']:.2f}",
                                                         "X-Retro-Seconds": str(info["seconds"]), "Cache-Control": "no-store"})


@app.route("/api/retro/save", methods=["POST"])
def api_retro_save():
    """PRE-REC SAVE: the whole buffer as an IQ WAV into the iq folder of today's recordings."""
    try:
        path = retro.save_iq(os.path.join(recorder_mod.day_folder(recorder.folder), "iq"))
    except (OSError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(ok=True, file=os.path.basename(path), mb=round(os.path.getsize(path) / 1e6))


@app.route("/api/msk144", methods=["GET", "DELETE"])
def api_msk144():
    """MSK144 decodes (msk144.py); DELETE clears them."""
    if request.method == "DELETE":
        msk_dec.clear()
        return jsonify(ok=True)
    return jsonify(list(msk_dec.decodes))


@app.route("/api/wspr/stations", methods=["GET", "DELETE"])
def api_wspr_stations():
    """WSPR stations heard in the last 24 h (the same fields as /api/ft8/stations + drift, dBm); DELETE clears them."""
    if request.method == "DELETE":
        wspr_dec.clear_stations()
        return jsonify(ok=True)
    return jsonify(wspr_dec.station_list())


@app.route("/api/wefax", methods=["GET"])
def api_wefax():
    return jsonify(wefax.info())


@app.route("/api/wefax", methods=["POST"])
def api_wefax_cmd():
    body = request.get_json(force=True)
    try:
        wefax.command(body)
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    if "slant_ppm" in body:
        cfg["wefax_slant_ppm"] = wefax.slant_ppm     # clock error of this VFO's SDR: kept across restarts
        save_config_later()
    if "afc_vfo" in body:
        cfg["wefax_afc_vfo"] = wefax.afc_vfo
        save_config_later()
    return jsonify(wefax.info())


@app.route("/api/wefax/image.png")
def api_wefax_image():
    png = wefax.image_png()
    if png is None:
        return "", 204
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


@app.route("/api/wefax/files/<name>")
def api_wefax_file(name):
    return send_from_directory(wefax.save_dir, name)


@app.route("/api/sstv", methods=["GET"])
def api_sstv():
    return jsonify(sstv.info())


@app.route("/api/sstv", methods=["POST"])
def api_sstv_cmd():
    try:
        sstv.command(request.get_json(force=True))
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(sstv.info())


@app.route("/api/sstv/image.png")
def api_sstv_image():
    png = sstv.image_png()
    if png is None:
        return "", 204
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


@app.route("/api/sstv/files/<name>")
def api_sstv_file(name):
    return send_from_directory(sstv.save_dir, name)


@app.route("/api/cw", methods=["GET"])
def api_cw():
    if request.args.get("id"):
        # whole text of one station (its row opened in the table)
        t = cw.channel_text(int(request.args["id"]))
        return jsonify(t) if t else (jsonify({"error": "station gone"}), 404)
    return jsonify(cw.info())


@app.route("/api/cw", methods=["POST"])
def api_cw_cmd():
    body = request.get_json(force=True)
    action = body.get("action")
    if action == "clear":
        cw.clear()
    elif action == "follow":
        # station picked in the skimmer list (id) or back to automatic (null)
        cw.follow(body.get("id"))
    elif action == "options":
        # the skimmer span (filter passband or WIDE), kept in the config
        cw.set_options(span=body.get("span"))
        cfg["cw_opts"] = {"span": cw.span}
        save_config_later()
    return jsonify(cw.info())


@app.route("/api/rtty", methods=["GET"])
def api_rtty():
    return jsonify(dict(rtty.info(), stations=rtty_station_list()))


@app.route("/api/rtty", methods=["POST"])
def api_rtty_cmd():
    body = request.get_json(force=True)
    if body.get("action") == "clear":
        rtty.clear()
    if body.get("action") == "viz":                 # renewed by the page every ~2 s while the RTTY page is open
        rtty.want_viz()
    if body.get("action") == "focus":               # click in the mini waterfall; hz null = the whole passband
        try:
            rtty.set_focus(None if body.get("hz") is None else float(body["hz"]))
        except (TypeError, ValueError):
            return jsonify({"error": "bad RTTY focus"}), 400
    if "opts" in body:
        try:
            rtty.set_options(body["opts"])
        except (TypeError, ValueError):
            return jsonify({"error": "bad RTTY option"}), 400
        cfg["rtty_opts"] = rtty.opts
        save_config_later()
    return jsonify(rtty.info())


@app.route("/api/packet", methods=["GET"])
def api_packet():
    return jsonify(packet.info())


@app.route("/api/packet", methods=["POST"])
def api_packet_cmd():
    body = request.get_json(force=True)
    packet.command(body)
    if isinstance(body.get("opts"), dict):
        cfg["packet_opts"] = packet.opts
        save_config_later()
    return jsonify(packet.info(frames=False))


@app.route("/api/pocsag", methods=["GET"])
def api_pocsag():
    return jsonify(pocsag.info())


@app.route("/api/pocsag", methods=["POST"])
def api_pocsag_cmd():
    body = request.get_json(force=True)
    pocsag.command(body)
    if isinstance(body.get("opts"), dict):
        cfg["pocsag_opts"] = pocsag.opts
        save_config_later()
    return jsonify(pocsag.info(msgs=False))


@app.route("/api/sonde/sites")
def api_sonde_sites():
    """Radiosonde launch sites in Europe for the SONDE map (SondeHub list, cached a week, + data/sonde_sites_extra.json)."""
    import sonde_sites
    return jsonify(sonde_sites.sites())


@app.route("/api/wind")
def api_wind():
    """GFS wind profiles of the 0.25° cells along a predicted sonde flight (?cells=48.75_17.25,49.00_17.50),
    downloaded from Open-Meteo once per GFS run and kept in data/wind (wind.py)."""
    import re
    import wind
    keys = [k for k in request.args.get("cells", "").split(",") if re.fullmatch(r"-?\d{1,2}\.\d{2}_-?\d{1,3}\.\d{2}", k)]
    return jsonify(wind.cells(keys))


@app.route("/api/spacewx")
def api_spacewx():
    """Space weather for the PROP tab and the header chip: NOAA SWPC feeds (sun, solar wind, Kp, scales, alerts),
    downloaded when stale and kept in data/spacewx, and the band conditions at the station (spacewx.py)."""
    import spacewx
    q = location.load()
    return jsonify(spacewx.summary(q.get("lat"), q.get("lon")))


@app.route("/api/spacewx/aurora.jpg")
def api_spacewx_aurora():
    """The NOAA aurora map of the northern hemisphere for PROP › AURORA (spacewx.py, cached in data/spacewx)."""
    import spacewx
    b = spacewx.aurora_image()
    return (b, 200, {"Content-Type": "image/jpeg", "Cache-Control": "no-cache"}) if b else ("not available", 503)


@app.route("/api/spacewx/sun.gif")
def api_spacewx_sun():
    """The Sun of the day (spaceweather.com, SDO HMI) beside the aurora map on PROP (spacewx.py, cached in data/spacewx)."""
    import spacewx
    b = spacewx.sun_image()
    return (b, 200, {"Content-Type": "image/gif", "Cache-Control": "no-cache"}) if b else ("not available", 503)


import dxcluster  # noqa: E402
dxcluster.register(app)     # /api/dxcluster for a receiver without the launcher (the launcher has its own)
import hamlog  # noqa: E402
hamlog.register(app)        # /api/hamlog: the HAMLOG tab (LOG key), for a receiver without the launcher (the launcher has its own)
import contest  # noqa: E402
contest.register(app)       # /api/contest: HAMLOG › CONTEST, for a receiver without the launcher (the launcher has its own)
import hamcal  # noqa: E402
hamcal.register(app)        # /api/hamcal: SETTINGS › CALENDAR, for a receiver without the launcher (the launcher has its own)
import pskheard  # noqa: E402
pskheard.register(app)      # /api/pskheard: who heard our signal (PSK Reporter), for a receiver without the launcher
import sunnoise  # noqa: E402
sunnoise.register(app)      # /api/sunnoise: SATELLITES › SUN NOISE (Sun / Moon position, flux, G/T)
meteor.register(app, meteors, own_station)    # /api/meteors: DECODERS › GRAVES (meteor echoes, hourly / daily counts)
meteor_rec_mod.register(app, meteor_rec)      # /api/meteors/rec: GRAVES REC (the echoes into RECORDINGS)
q65_mod.register(app, q65_dec)      # /api/q65: DECODERS › Q65 / JT65 (jt9 of WSJT-X)
bpsk_mod.register(app, bpsk_dec)    # /api/bpsk: DECODERS › BPSK (satellite telemetry: FUNcube AO-40 FEC, AX.25)
cellscan_mod.register(app, cell_scan, receiver)    # /api/cellscan: DECODERS › CELLS (GSM / LTE / NB-IoT cells)
gnss_mod.register(app, gnss_rx, receiver)    # /api/gnss: DECODERS › GPS (position, time, satellites)
findme_mod.register(app, find_me, same_host)    # /api/findme: ROTOR CONTROL › FIND_ME
tetra_mod.register(app, tetra_dec)    # /api/tetra: DECODERS › TETRA (cell, calls, messages)
tetrascan.register(app, tetra_dec, receiver,    # /api/tetra/scan: which carriers of the band belong to which cell
                   lambda: "FIND_ME" if find_me.locked() else "the Doppler correction" if doppler is not None and doppler.on else None)
lrpt_mod.register(app, lrpt_rx, receiver)    # /api/lrpt: DECODERS › METEOR-M (pictures of the weather satellites)
navtex_mod.register(app, navtex_dec)    # /api/navtex: DECODERS › NAVTEX (SITOR-B maritime safety information)
drm_mod.register(app, drm_dec)      # /api/drm: the DRM tab (DRM mode: Dream's state, the stations heard)
freedv_mod.register(app, freedv_dec, cfg, save_config_later)    # /api/freedv: the FREEDV tab (the overs heard, the version)
atc_mod.register(app, atc_stt, lambda on: (cfg.__setitem__("atc", on), save_config_later()))   # /api/atc: ATC key
if cfg.get("atc"):
    atc_stt.set_enabled(True)       # the model loads in the background
fr24_mod.register(app, fr24)        # /api/fr24: the ADS-B RECEIVER (SETTINGS › ADS-B RECEIVER, COMPOSITE, ADS-B)
def _atc_aircraft(own=False):
    """ATC ADS-B prompt: the aircraft of this VFO; own = for its own prompt: keeps the ADS-B RECEIVER connected (it
    closes after 60 s without a request), the other VFOs asking do not."""
    if own:
        fr24.want()
    return (adsb.aircraft_list(trails=False) if adsb.enabled else []) + fr24.aircraft_list(time.time())


atc_stt.set_sources(_atc_aircraft, [v["port"] for v in ALL_VFOS if VFO and v["name"] != VFO["name"]],
                    lambda: _atc_adsbfi())       # adsb.fi only when no VFO has aircraft of its own
iqplay.register(app, receiver, recorder, lambda: (save_config_later(), hub.event("status", state())))   # /api/iqplay: IQ PLAYER
spotting.register(app, same_host, _tag, remote_source)   # /api/spotting: SETTINGS › GENERAL › SPOTS (PSK Reporter from FT8, WSPRnet from WSPR)
import station  # noqa: E402
station.register(app, same_host)          # /api/station: SETTINGS › STATION (callsign, operator, QTH, location, antenna)
import spyshare  # noqa: E402


receiver.save_cfg = save_config_later


def spy_hold():
    """Why a SpyServer client must not tune this VFO now ("" = it may); asked while a client is connected (spyshare.py)."""
    g = globals()
    if "rig_follow" not in g:
        return "starting"                # not known yet whether the radio follows this VFO
    if rig_follow.holds():
        return "FT-897"                  # the radio follows the VFO: a client would retune the transmitter
    if cfg.get("tx_enabled") and tx_capable():
        return "TX"                      # LimeSDR: the VFO frequency is the TX frequency
    for name, on in (*SCAN_RAW_DECODERS, ("ACARS", lambda: acars.enabled), ("SONDE", lambda: sonde.enabled)):
        if on():
            return name
    if g.get("doppler") and doppler.on:
        return "satellite"
    if receiver.scan.on:
        return "SCAN"
    if any(t.on for t in recorder.tracks.values()) or iq_recorder.on:
        return "REC"
    if receiver.mw.holds():
        return "MULTIWATCH"
    return f"VFO {', '.join(CHAINED)}" if CHAINED else ""     # they use this dongle too


receiver.spy_server = spyshare.SpyShare(   # SETTINGS › SPYSERVER: this VFO's dongle for SDR# / SDR++ (one port per VFO)
    receiver, cfg, spyshare.default_port(next((i for i, v in enumerate(ALL_VFOS) if VFO and v["name"] == VFO["name"]), 0)),
    lambda: (save_config_later(), hub.event("status", state())), owner=OWNER["name"] if OWNER else None, guard=spy_hold, foreign=CMTY_SRC)
spyshare.register(app, receiver.spy_server, save_config_later)   # /api/spyshare
if sattrack is not None:
    import amsatstatus  # noqa: E402
    amsatstatus.register(app, same_host, remote_source)  # /api/sat/amsat: AMSAT status of the satellites, HEARD = our report
import rigfollow  # noqa: E402


def rig_tx_changed(tx):
    """FT-897 TX on / off or its TX band changed: its RX tap is off while it transmits, so this VFO is silent and AGC+
    waits (sdr.Receiver.set_tx_blank); the page gets the PTT key's state."""
    receiver.set_tx_blank(tx, rigfollow.TX_TAIL_S)
    if not tx and globals().get("mic_tx") is not None:
        mic_tx.stop()                     # MIC TX: the sound card is let go with the end of the transmission
    hub.event("status", state())


rig_follow = rigfollow.RigFollow(   # SETTINGS › FT-897: the radio follows one VFO over CAT (data\rig.json, whole station)
    data(rigfollow.RIG_FILE), VFO["name"] if VFO else "A",
    lambda: (cfg["tune_hz"], cfg["mode"], ft8.enabled or wspr_dec.enabled or msk_dec.enabled or q65_dec.enabled or rtty.enabled),
    allowed=tx_band, on_change=rig_tx_changed, foreign=bool(CMTY_SRC),
    get_uplink=lambda: globals().get("doppler") and doppler.uplink(),   # satellite uplink of the Doppler correction
    sat_block=lambda: globals().get("doppler") and doppler.tx_block()).start()
rigfollow.register(app, rig_follow, ALL_VFOS, same_host)   # /api/rig
import ft8qso  # noqa: E402
ft8_station = ft8qso.Ft8Station(   # DECODERS › FT8 › TX: FT8 contacts through the FT-897 held by this VFO
    data(ft8qso.SETTINGS_FILE), data(ft8qso.ADIF_FILE), rig_follow, ft8, lambda: hub.event("status", state()))
ft8_station.on_lq8_sent = spotting.lq8_sent   # the live map of lq8.org, if set in SETTINGS › GENERAL › SPOTS
_ft8_on_decode = ft8.on_decode
ft8.on_decode = lambda d: (_ft8_on_decode(d), ft8_station.on_decode(d))
# the audio waterfall: HUNT's rows (6.25 Hz, 2 per second) only by the VFO holding the radio, the page's finer ones
# (3.125 Hz, 4 per second) on every VFO decoding FT8
ft8.on_row = lambda row, edge, parity: (rig_follow.holds() and not rig_follow.transmitting()   # TX: RX muted, not quiet
                                        and ft8_station.hunter.on_row(row, edge, parity))
ft8.on_page_row = lambda row, edge, parity: hub.event("ft8wf", {"row": base64.b64encode(row).decode(), "edge": edge, "p": parity})
ft8.page_rows_wanted = lambda: hub.wants("ft8wf")   # also without the radio (RX only); not for nobody (~0.7 % of a core)
import ft8hunt  # noqa: E402
ft8_station.hunter = ft8hunt.Hunter(ft8_station, data("hamlog.sqlite"),   # FT8 TX › HUNT, CQ DX check of a double click
                                    rarity_path=data("ft8_rarity.json"),   # how rarely we hear each country
                                    skip_path=data("ft8_hunt_skip.json"))  # calls HUNT must not call (right click)
ft8qso.register(app, ft8_station, same_host)   # /api/ft8tx
import mictx  # noqa: E402
mic_tx = mictx.MicTx(   # MIC key: the page's microphone through the FT-897's DATA input (SSB as DIG, FM as PKT)
    data(mictx.SETTINGS_FILE), rig_follow, lambda: ft8_station.cfg["device"], lambda: hub.event("status", state()),
    vfo_cfg=lambda: receiver.cfg)   # TSQ-C / TSQ-D of this VFO: sent under the FM voice
import txdrive  # noqa: E402
tx_drive = txdrive.Drive(data(txdrive.FILE), rig_follow, TX_BANDS)   # DRIVE: the audio level per band
mic_tx.drive_fn = ft8_station.drive_fn = tx_drive.db
txdrive.register(app, tx_drive, same_host)   # /api/txdrive
import txauto  # noqa: E402
tx_auto = mic_tx.auto = ft8_station.auto = txauto.AlcTune(   # TUNE finds the most power with the ALC at almost 0 -> DRIVE
    rig_follow, tx_drive, lambda: hub.event("status", state()))
mic_tx.ft8_db = lambda: ft8_station.cfg["gain_db"]
mic_tx.band_fn = ft8_station.band_fn = tx_drive.band      # the cut because of the ALC is kept per band (txauto.AlcGuard)
tx_auto.guards = [mic_tx.guard, ft8_station.guard]
import fdvtx  # noqa: E402
mic_tx.fdv = fdvtx.FdvTx(freedv_dec, station.callsign)   # FREEDV mode: MIC TX sends FreeDV
rig_follow.why_no_freedv = mic_tx.fdv.why
import freedvrep  # noqa: E402
freedv_rep = freedvrep.Reporter(   # FREEDV tab: the stations of qso.freedv.org, key QRV = our own station there
    freedv_dec, cfg, save_config_later, ident=lambda: (station.callsign(), station.location_part()["locator"]), dial=lambda: cfg["tune_hz"],
    version=mic_tx.fdv.version, rx_only=lambda: not rig_follow.holds() or bool(mic_tx.fdv.why()), software=hamlog._user_agent().replace("/", " "),
    foreign=lambda: "an IQ file is played" if receiver.player is not None else "the receiver of another station" if CMTY_SRC else "")
freedv_dec.on_enabled, freedv_dec.on_heard = freedv_rep.wake, freedv_rep.on_heard
freedvrep.register(app, freedv_rep, same_host)   # /api/freedv/reporter
freedv_rep.wake()                   # started in the FREEDV mode with QRV on
ft8_station.mic_off = lambda: mic_tx.armed and mic_tx.arm(False)   # FT8 TX on: MIC TX off, one source of TX audio
mictx.register(app, mic_tx, same_host)   # /api/mictx
import cwtx  # noqa: E402
cw_tx = cwtx.CwTx(   # DECODERS › CW › TX (experimental): text as Morse, a keyed tone through the DATA input (DIG)
    data(cwtx.SETTINGS_FILE), rig_follow, lambda: ft8_station.cfg["device"], lambda: ft8_station.cfg["gain_db"] + tx_drive.db(),
    lambda: hub.event("status", state()),
    busy_fn=lambda: ("MIC TX is on" if mic_tx.armed else "FT8 TX is on (HALT it first)" if ft8_station.armed
                     or (ft8_station.sender is not None and ft8_station.sender.busy) else ""))
cwtx.register(app, cw_tx, same_host)   # /api/cwtx
import miccheck  # noqa: E402
miccheck.register(app, mic_tx, same_host)   # /api/miccheck: MIC CHECK, the EQ of each microphone
import dvk  # noqa: E402
dvk.register(app, dvk.Dvk(data(), mic_tx), same_host)   # /api/dvk: DVK key, SETTINGS › TRANSCEIVER › DVK
bw_test = bwtest.BwTest(data(bwtest.RESULT_FILE), rig_follow, mic_tx, bw_capture, VFO["name"] if VFO else "A",
                        {v["name"]: v.get("port") for v in ALL_VFOS})
bwtest.register(app, bw_test, bw_capture, same_host)   # /api/bwtest, /api/bwtest/rx
import atune  # noqa: E402
atune.register(app, atune.Atune(   # /api/atune: ATUNE, the tuning carrier over the whole ham band (an automatic tuner learns it)
    rig_follow, mic_tx, bw_capture, lambda hz: rotor_set_freq(hz), TX_BANDS, TX_EDGE_HZ,
    busy_fn=lambda: ("FT8 TX is on (HALT it first)" if ft8_station.armed else "CW TX is on (DECODERS › CW)" if rig_follow.cw_tx
                     else "BW TEST is running" if bw_test.thread is not None and bw_test.thread.is_alive()
                     else "SCAN is running" if receiver.scan.on and not receiver.scan.paused else "")), same_host)
import txaudio  # noqa: E402
txaudio.register(app)   # /api/txfft: the AF FFT of the page while transmitting
import txmon  # noqa: E402
txmon.register(app, lambda: (mic_tx.session or {}).get("mode") == "LSB")   # /api/txmon: TX MON key (LSB turned back)
import outvol  # noqa: E402
outvol.register(app, data(outvol.SETTINGS_FILE), lambda: ft8_station.cfg["device"], same_host,
                fm_up=lambda: mic_tx.fm_volume is not None and mic_tx.fm_volume.name is not None)   # /api/outvol
mic_tx.fm_volume = outvol.FmVolume(data(outvol.SETTINGS_FILE))    # MIC in FM: the volume up, the deviation needs it
if rig_follow.holds():                                            # only the VFO of the radio: not during another one's over
    mic_tx.fm_volume.recover()
import dbgstats  # noqa: E402
dbgstats.register(app)      # /api/debug/threads: SETTINGS › DEBUG (CPU of each thread, where they work)
import sonde_remote  # noqa: E402


def _sondepi_servers():
    import rtltcp
    vc = _vfos_cfg()
    rtltcp.listen_start()
    return rtltcp.servers_in_use(vc) + rtltcp.servers_found(vc)


sonde_remote.register(app, _sondepi_servers, own_station, same_host)   # /sondepi: radiosondes decoded on the Pis
audiolat.register(app)      # /api/audio/latency: SETTINGS › RADIMCOM › AUDIO LATENCY (stamps of the audio blocks)
import mobile  # noqa: E402
mobile.register(app, hub, state)   # /api/m/events, /api/m/mp3: the light page /m (phone), only while a phone is on

@app.route("/api/sonde", methods=["GET"])
def api_sonde():
    return jsonify(sonde.info())


@app.route("/api/sonde/logs")
def api_sonde_logs():
    """Flights in the radiosonde log (data/logs/radiosonde), newest first."""
    return jsonify(sonde.logs())


@app.route("/api/sonde/history")
def api_sonde_history():
    """Flights of all VFOs from the radiosonde log of the last ?days=1..7 (map history 1D / 7D)."""
    try:
        days = int(request.args.get("days", 1))
    except ValueError:
        days = 1
    return jsonify(sonde.history(days))


@app.route("/api/sonde/log")
def api_sonde_log():
    """One logged flight as a sonde with its flight path (?file=YYYY-MM-DD_serial.jsonl)."""
    s = sonde.log_sonde(request.args.get("file", ""))
    return (jsonify(s), 200) if s else (jsonify({"error": "no such log"}), 404)


@app.route("/api/sonde", methods=["POST"])
def api_sonde_cmd():
    sonde.command(request.get_json(force=True))
    return jsonify(sonde.info(frames=False))


@app.route("/api/acars", methods=["GET"])
def api_acars():
    return jsonify(acars.info())


@app.route("/api/acars", methods=["POST"])
def api_acars_cmd():
    if request.get_json(force=True).get("action") == "clear":
        acars.clear()
    return jsonify(acars.info())


@app.route("/api/cpdlc", methods=["GET"])
def api_cpdlc():
    return jsonify(acars.cpdlc_info())


@app.route("/api/cpdlc", methods=["POST"])
def api_cpdlc_cmd():
    if request.get_json(force=True).get("action") == "clear":
        acars.clear_cpdlc()
    return jsonify(acars.cpdlc_info())


@app.route("/api/dsd", methods=["GET"])
def api_dsd():
    if request.args.get("debug") is not None:          # DEBUG box of the DSD tab: only the new lines of dsd-fme
        return jsonify(dsd.debug(int(request.args.get("debug") or 0)))
    return jsonify(dict(dsd.info(), calls=dsd.history(), protocols=list(DSD_PROTOCOLS), slots=list(DSD_SLOTS)))


@app.route("/api/dsd", methods=["POST"])
def api_dsd_cmd():
    body = request.get_json(force=True)
    protocol, slot = body.get("protocol"), body.get("slot")
    if protocol is not None and protocol not in DSD_PROTOCOLS:
        return jsonify({"error": "unknown DSD protocol"}), 400
    if slot is not None and slot not in DSD_SLOTS:
        return jsonify({"error": "unknown DSD slot"}), 400
    if body.get("action") == "clear":
        dsd.clear()
    if "afc" in body:
        dsd.afc_on = cfg["dsd_afc"] = bool(body["afc"])
        save_config_later()
        hub.event("status", state())
    if "filter" in body:
        try:
            hz = float(body["filter"])
        except (TypeError, ValueError):
            hz = None
        if hz not in DSD_FILTERS:
            return jsonify({"error": "unknown DSD filter width"}), 400
        dsd.filter_hz = cfg["dsd_filter"] = hz
        save_config_later()
        hub.event("status", state())
    if protocol is not None or slot is not None:
        dsd.set_options(protocol, slot)
        cfg["dsd_protocol"], cfg["dsd_slot"] = dsd.protocol, dsd.slot
        save_config_later()
        hub.event("status", state())
    return jsonify(dsd.info())


@app.route("/api/vdl2", methods=["GET"])
def api_vdl2():
    return jsonify(vdl2.info())


def spy_full_iq(key, on, changes):
    """SpyServer: DAB and VDL2 need the whole band (FULL IQ), not the narrow I/Q of a channel. on: FULL IQ on, the
    setting before kept as <key>_prev_full_iq (a decoder just switched off may have given it back in changes);
    off: that setting back."""
    if cfg.get("driver") != "spyserver":
        return
    if on:
        cfg[f"{key}_prev_full_iq"] = bool(changes.pop("spy_full_iq", cfg.get("spy_full_iq", False)))
        changes["spy_full_iq"] = True
    elif f"{key}_prev_full_iq" in cfg:
        changes["spy_full_iq"] = cfg.pop(f"{key}_prev_full_iq")


def set_vdl2(on, changes):
    """VDL2 on: the VFO goes to 2.1 MS/s around 136.500 MHz (all VDL2 channels of the region), classic ACARS off.
    VDL2 off: the previous sample rate comes back. RTL-SDR, or a SpyServer with a band wide enough (at VDL2_IN_RATE,
    FULL IQ on while VDL2 runs); not on a chained VFO."""
    if on and (not VDL2_IN_RATE or OWNER):
        on = False
    if on == vdl2.enabled:
        return
    cfg["vdl2"] = on
    if on:
        cfg["vdl2_prev_rate"] = changes.get("sample_rate", cfg["sample_rate"])   # ISM off may have just given it back
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        changes.update(sample_rate=VDL2_IN_RATE, center_hz=float(VDL2_CENTER), tune_hz=float(VDL2_CENTER), mode="AM")
        spy_full_iq("vdl2", True, changes)
    else:
        if cfg.get("vdl2_prev_rate") in SAMPLE_RATES and cfg["vdl2_prev_rate"] != VDL2_IN_RATE:
            changes["sample_rate"] = cfg.pop("vdl2_prev_rate")
        spy_full_iq("vdl2", False, changes)
    vdl2.set_enabled(on)
    acars.set_vdl2(on)


# One decoder on the IQ of a VFO: these take the raw samples (or the baseband) for themselves, mute the audio of the VFO
# (DAB plays its own) and most hold the dongle on their band, so at most one of them runs; switching one on switches the
# others off (their sample rate, centre and gain come back). Request key -> decoder.
IQ_ONE = {"dab": "dab", "acars": "acars", "vdl2": "vdl2", "ism": "ism", "ais": "ais", "ais_center": "ais", "adsb": "adsb",
          "hfdl": "hfdl", "hfdl_band": "hfdl", "sonde": "sonde", "cellscan": "cellscan", "gnss": "gnss", "lrpt": "lrpt"}


def iq_only(keep, changes):
    """Switches off every IQ decoder of IQ_ONE except keep; True when one was on."""
    was = False
    if keep != "cellscan" and cell_scan.apply({"cellscan": False} if cell_scan.enabled else {}, cfg):
        was = True
    if keep != "lrpt" and lrpt_rx.apply({"lrpt": False} if lrpt_rx.enabled else {}, cfg):
        was = True
    if keep != "gnss" and gnss_rx.apply({"gnss": False} if gnss_rx.enabled else {}, cfg):
        was = True
    if keep != "dab" and dab.enabled:
        set_dab(False, changes); was = True
    if keep != "vdl2" and cfg.get("vdl2"):
        set_vdl2(False, changes); was = True
    if keep != "ism" and cfg.get("ism"):
        set_ism(False, changes); was = True
    if keep != "acars" and cfg.get("acars"):
        cfg["acars"] = False
        acars.set_enabled(False); was = True
    if keep != "adsb" and adsb.enabled:
        set_adsb(False, changes); was = True
    if keep != "hfdl" and hfdl.enabled:
        set_hfdl(False); was = True
    if keep != "ais" and ais.enabled:
        set_ais(False); was = True
    if keep != "sonde" and cfg.get("sonde"):
        cfg["sonde"] = False
        sonde.set_enabled(False); was = True
    if was:
        sync_cpdlc()
    return was


def set_dab(on, changes, channel=None):
    """DAB on: welle-cli starts and the VFO goes to the ensemble at 2.048 MS/s (ACARS and VDL2 off).
    DAB off: the previous sample rate comes back. RTL-SDR, or a SpyServer with a band wide enough (FULL IQ on while
    DAB runs, its previous setting back after); not on a chained VFO."""
    if on and (not DAB_IN_RATE or OWNER):
        on = False
    if on == dab.enabled:
        if on and channel and channel != dab.channel:
            dab.set_channel(channel)
        return
    cfg["dab"] = on
    if on:
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        set_vdl2(False, changes)
        cfg["dab_prev_rate"] = changes.pop("sample_rate", cfg["sample_rate"])    # VDL2 or ISM off may have just given it back
        ch = channel if channel in CHANNEL_HZ else cfg.get("dab_channel", DAB_DEFAULT)
        f = float(CHANNEL_HZ.get(ch, CHANNEL_HZ[DAB_DEFAULT]))
        changes.update(sample_rate=DAB_IN_RATE, center_hz=f, tune_hz=f)
        spy_full_iq("dab", True, changes)
        dab.set_enabled(True, ch)
    else:
        dab.set_enabled(False)
        if cfg.get("dab_prev_rate") in SAMPLE_RATES and cfg["dab_prev_rate"] != DAB_IN_RATE:
            changes["sample_rate"] = cfg.pop("dab_prev_rate")
        spy_full_iq("dab", False, changes)
    sync_dsd(changes.get("mode"))


def set_ism(on, changes):
    """ISM on: rtl_433 starts, the audio is muted and the VFO goes to the last ISM frequency at 2.048 MS/s (ACARS, VDL2 and DAB off).
    RTL AGC and tuner AGC go on (AGC+ and Remove DC peak off). ISM off: the previous sample rate, gain, RTL AGC, AGC+
    and Remove DC peak come back.
    RTL-SDR only, not on a chained VFO."""
    if on and (not RTL_DONGLE or OWNER):
        on = False
    if on == ism.enabled:
        return
    cfg["ism"] = on
    if on:
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        set_vdl2(False, changes)
        set_dab(False, changes)
        sync_cpdlc()
        cfg["ism_prev_rate"] = changes.pop("sample_rate", cfg["sample_rate"])
        # short bursts at unknown levels: RTL2832 AGC + tuner AGC; the gain settings before come back at ISM off
        cfg["ism_prev_gain"] = {"gain": changes.pop("gain", cfg.get("gain", "auto")),
                                "rtl_agc": bool(changes.pop("rtl_agc", cfg.get("rtl_agc", False))),
                                "smart_agc": bool(changes.pop("smart_agc", cfg.get("smart_agc", False))),
                                "dc_remove": bool(changes.pop("dc_remove", cfg.get("dc_remove", False)))}
        f = float(cfg.get("ism_hz", ISM_DEFAULT))
        changes.update(sample_rate=ISM_RATE, center_hz=f, tune_hz=f, mode="AM", gain="auto", rtl_agc=True, smart_agc=False,
                       dc_remove=False)
    else:
        if cfg.get("ism_prev_rate") in SAMPLE_RATES and cfg["ism_prev_rate"] != ISM_RATE:
            changes["sample_rate"] = cfg.pop("ism_prev_rate")
        prev = cfg.pop("ism_prev_gain", None)
        if isinstance(prev, dict):
            for k in ("gain", "rtl_agc", "smart_agc", "dc_remove"):
                if k in prev:
                    changes.setdefault(k, prev[k])
    ism.set_enabled(on)


@app.route("/api/hfdl", methods=["GET"])
def api_hfdl():
    return jsonify(dict(hfdl.info(), messages=hfdl.messages()))


@app.route("/api/hfdl", methods=["POST"])
def api_hfdl_cmd():
    if request.get_json(force=True).get("action") == "clear":
        hfdl.clear()
    return jsonify(hfdl.info())


def set_hfdl(on):
    """HFDL on: dumphfdl decodes all HFDL channels inside the band the VFO receives and the audio of the VFO is muted
    (like ACARS / VDL2: the decoder does not use it). The sample rate and centre stay; the band buttons set the centre.
    Not on a chained VFO: the owner VFO decides its centre."""
    on = bool(on) and not OWNER
    cfg["hfdl"] = on
    hfdl.set_enabled(on)


@app.route("/api/ais", methods=["GET"])
def api_ais():
    return jsonify(dict(ais.info(), messages=ais.messages(), ships=ais.ship_list()))


@app.route("/api/ais", methods=["POST"])
def api_ais_cmd():
    if request.get_json(force=True).get("action") == "clear":
        ais.clear()
    return jsonify(ais.info())


def set_ais(on):
    """AIS on: the AIS channels (161.975 / 162.025 MHz) inside the band the VFO receives are decoded from the raw samples
    and the audio of the VFO is muted (like HFDL). The sample rate and centre stay; the 162.000 button centres the VFO
    between the two channels. Not on a chained VFO: the owner VFO decides its centre."""
    on = bool(on) and not OWNER
    cfg["ais"] = on
    ais.set_enabled(on)
    receiver.update({"raw_bw": True})        # a narrow I/Q of a SpyServer gets the width AIS needs, or its own back


@app.route("/api/adsb", methods=["GET"])
def api_adsb():
    return jsonify(dict(adsb.info(), messages=adsb.messages()[-300:], aircraft=adsb.aircraft_list(), wind=adsb.winds(),
                           gnss=adsb.gnss_info()))


@app.route("/api/adsb", methods=["POST"])
def api_adsb_cmd():
    action = request.get_json(force=True).get("action")
    if action == "clear":
        adsb.clear()
    elif action == "clear_range":
        adsb.range.clear()
    elif action == "fr24":                # the ADS-B RECEIVER as another source of aircraft (fr24.py)
        cfg["adsb_fr24"] = bool(request.get_json(force=True).get("on"))
        adsb.set_ext(cfg["adsb_fr24"])
        fr24.want()
        save_config_later()
    return jsonify(dict(adsb.info(), fr24_rx=fr24.info()))


def _emerg_sq(sq):
    """The 4th element of a trail point: the squawk, only an emergency one (7500 / 7600 / 7700), so the map draws
    that part of the trail red; nothing otherwise (the points stay short)."""
    return [sq] if sq in ("7500", "7600", "7700") else []


def _sonde_pts(pts):
    """The points of a sonde's flight for the COMPOSITE map: [lat, lon, alt, t], at most ~600, the newest always kept
    (the landing predictor starts from it)."""
    out = [p[:4] for p in pts[::max(1, len(pts) // 600)]]
    if pts and (not out or out[-1] != pts[-1][:4]):
        out.append(pts[-1][:4])
    return out


def _positions_live():
    """COMPOSITE map: everything with a position from the decoders running on this VFO, in one shape for all
    sources (also a test of a format to merge the feeds of several stations):
    {"t", "sources": [running source keys], "items": [{"src", "id", "label", "lat", "lon", "alt_m", "t", "trail": [[lat, lon, t, (emergency squawk)]…],
     "air": aircraft details or absent}], "gs": [{"src", "id", "label", "lat", "lon", "t"}]}  – alt_m in metres (None = not known),
     t = UNIX seconds; air = {"hex", "reg", "flight", "type", "desc", "alt_ft", "gs_kt", "squawk", "ground", "gs", "n"}."""
    now = time.time()
    items, gs, srcs = [], [], []

    def air(old, hex_="", reg="", flight="", ac=None, **kw):
        """Aircraft details joined over the messages: newer values win, empty ones keep the older."""
        d = dict(old or {"hex": "", "reg": "", "flight": "", "type": "", "desc": "", "alt_ft": None, "gs_kt": None,
                         "squawk": "", "ground": False, "gs": "", "n": 0})
        ac = ac if isinstance(ac, dict) and ac.get("found") else {}
        new = {"hex": (hex_ or "").upper(), "reg": reg or ac.get("reg", ""), "flight": (flight or ac.get("callsign", "") or "").strip(),
               "type": ac.get("type", ""), "desc": ac.get("desc", ""), "alt_ft": ac.get("alt_ft", ac.get("alt")),
               "gs_kt": ac.get("gs_kt", ac.get("gs")), "squawk": ac.get("squawk", ""), "ground": ac.get("ground"),
               "track": ac.get("track")}   # heading from the ADS-B lookup: for an aircraft with one position only
        new.update(kw)
        for k, v in new.items():
            if v not in (None, "") and k != "n":
                d[k] = v
        d["n"] = kw.get("n", d["n"] + 1)
        return d

    def vdl2_hex(m):
        """24-bit ICAO address of the aircraft of an ACARS / VDL2 message (as acarsAirHex in app.js)."""
        if m.get("atn"):
            a = m.get("reg") or ""
        else:
            v = m.get("vdl2") or {}
            a = (v.get("src") if m.get("dir") == "down" else v.get("dst")) or ""
        return a.upper() if re.fullmatch(r"[0-9A-Fa-f]{6}", a) and a.lower() != "ffffff" else ""

    def item(src, iid, label, lat, lon, t, alt_m=None, trail=None, **extra):
        if lat is None or lon is None:
            return
        items.append(dict(src=src, id=iid, label=label, lat=round(lat, 5), lon=round(lon, 5), alt_m=alt_m,
                          t=round(t or now, 1), trail=trail or [], **extra))

    if adsb.enabled:
        srcs.append("adsb")
        for a in adsb.aircraft_list():
            if not a.get("n"):
                continue          # only from the ADS-B RECEIVER: the COMPOSITE has it as its own source (FR24)
            alt = a.get("alt")
            net = a.get("net") if isinstance(a.get("net"), dict) else None
            item("adsb", a["icao"], (a.get("flight") or "").strip() or a["icao"], a.get("lat"), a.get("lon"),
                 a.get("pos_time") or a.get("last"), None if alt is None else round(alt * 0.3048),
                 [[p[0], p[1], p[2]] + _emerg_sq(p[4] if len(p) > 4 else "") for p in a.get("trail", [])], track=a.get("track"),
                 air=air(None, a["icao"], "", a.get("flight"), net, alt_ft=alt, gs_kt=a.get("gs"), squawk=a.get("squawk"),
                         ground=bool(a.get("ground")), vs_fpm=a.get("vrate"), n=a.get("n", 0)))
    if ais.enabled:
        srcs.append("ais")
        for s in ais.ship_list():
            item("ais", str(s["mmsi"]), s.get("name") or s.get("callsign") or str(s["mmsi"]), s.get("lat"), s.get("lon"),
                 s.get("pos_time") or s.get("last"), track=s.get("cog") if s.get("hdg") is None else s.get("hdg"),
                 ship={k: v for k, v in s.items() if not k.startswith("_")})
    if sonde.enabled:
        srcs.append("sonde")
        for s in sonde.info().get("sondes", []):
            item("sonde", s["serial"], f'{s["serial"]} {s.get("type", "")}'.strip(), s.get("lat"), s.get("lon"),
                 s.get("pos_time") or s.get("last"), None if s.get("alt") is None else round(s["alt"]),
                 [[p[0], p[1], p[3]] for p in s.get("pts", [])], burst=bool(s.get("burst")),
                 sonde={**{k: v for k, v in s.items() if k != "pts" and not k.startswith("_")},
                        # the points of the flight [lat, lon, alt, t] (at most ~600): the landing predictor on the map
                        "pts": _sonde_pts(s.get("pts") or [])})
    if hfdl.enabled:
        srcs.append("hfdl")
        acs = {}
        for m in hfdl.messages():
            if m.get("lat") is None:
                continue
            key = (m.get("icao") or "").upper() or m.get("reg") or m.get("flight")
            if not key:
                continue
            a = acs.setdefault(key, {"label": "", "trail": [], "air": None})
            a["label"] = m.get("flight") or m.get("reg") or a["label"] or key
            a["trail"].append([m["lat"], m["lon"], m.get("time") or now] + _emerg_sq((m.get("ac") or {}).get("squawk") if isinstance(m.get("ac"), dict) else ""))
            a["air"] = air(a["air"], m.get("icao"), m.get("reg"), m.get("flight"), m.get("ac"), gs=m.get("gs"))
        for key, a in acs.items():
            tr = sorted(a["trail"], key=lambda p: p[2])[-200:]
            item("hfdl", key, a["label"], tr[-1][0], tr[-1][1], tr[-1][2], trail=tr, air=a["air"])
        for s in hfdl_mod.STATIONS:
            if s["lat"] is not None:
                gs.append({"src": "hfdl", "id": str(s["id"]), "label": s["name"], "lat": s["lat"], "lon": s["lon"], "t": None})
    if acars.enabled or vdl2.enabled:
        src = "vdl2" if vdl2.enabled else "acars"
        srcs.append(src)
        a_info = acars.info()
        acs = {}

        def add(key, label, lat, lon, t, sq=""):
            if not key or lat is None or lon is None:
                return
            a = acs.setdefault(key, {"label": key, "trail": [], "air": None})
            if label:
                a["label"] = label
            a["trail"].append([lat, lon, t] + _emerg_sq(sq))

        for p in a_info["positions"]:
            add(p["addr"], None, p["lat"], p["lon"], p["t"])
            if p["addr"] in acs:
                acs[p["addr"]]["air"] = air(acs[p["addr"]]["air"], p["addr"], gs=p.get("gs_loc") if p.get("gs_loc") != "-" else "")
        for m in a_info["messages"]:
            ac = m.get("ac") if isinstance(m.get("ac"), dict) and m["ac"].get("found") else None
            pos = (m.get("cpdlc") or {}).get("pos") if isinstance(m.get("cpdlc"), dict) else None
            hx = vdl2_hex(m)
            reg = "" if m.get("atn") else (m.get("reg") or "")
            key = hx or reg or m.get("flight")
            gsl = ((m.get("vdl2") or {}).get("gs_loc") or "").replace("-", "")
            if key in acs:   # an aircraft with a position: its details also from the messages without one
                acs[key]["air"] = air(acs[key]["air"], hx, reg, m.get("flight"), ac, gs=gsl)
            if not ac and not pos:
                continue
            label = m.get("flight") or (ac or {}).get("callsign") or reg
            try:
                t = calendar.timegm(time.strptime(f'{m["date"]} {m["time"]}', "%Y-%m-%d %H:%M:%S"))
            except (KeyError, TypeError, ValueError):
                t = now
            if pos:
                add(key, label, pos.get("lat"), pos.get("lon"), t)
            if ac:
                add(key, label, ac.get("lat"), ac.get("lon"), t, ac.get("squawk"))
            if key in acs and not acs[key]["air"]:
                acs[key]["air"] = air(None, hx, reg, m.get("flight"), ac, gs=gsl)
        for key, a in acs.items():
            tr = sorted(a["trail"], key=lambda p: p[2])[-200:]
            item(src, key, a["label"], tr[-1][0], tr[-1][1], tr[-1][2], trail=tr, air=a["air"] or air(None, key if re.fullmatch(r"[0-9A-F]{6}", key) else ""))
        for g in a_info["gs_pos"]:
            gs.append({"src": src, "id": g["addr"], "label": g.get("gs_loc") or g["addr"], "lat": g["lat"], "lon": g["lon"], "t": g.get("t")})
    return {"t": round(now, 1), "sources": srcs, "items": items, "gs": gs}


# ----- COMPOSITE history: what the decoders of this VFO saw in the last COM_KEEP_S, kept over a server restart -----
COM_KEEP_S = 6 * 3600       # an object not seen for longer drops out of the history
COM_TRAIL = 500             # trail points kept per object
COM_EVERY_S = 30            # the history takes the live positions this often (also while the COMPOSITE tab is closed)
COM_SAVE_S = 120            # and is written to data\composite_<VFO>.json this often
COM_FILE = data(f"composite_{_tag or 'main'}.json")
_com_lock = threading.Lock()
_com_items, _com_gs, _com_srcs = {}, {}, {}   # "src:id" -> item / ground station; source -> last time it ran


def _com_load():
    try:
        with open(COM_FILE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    now = time.time()
    with _com_lock:
        for it in d.get("items", []):
            if isinstance(it, dict) and now - (it.get("t") or 0) < COM_KEEP_S:
                _com_items[f'{it["src"]}:{it["id"]}'] = it
        for g in d.get("gs", []):
            if isinstance(g, dict):
                _com_gs[f'{g["src"]}:{g["id"]}'] = g
        _com_srcs.update({k: v for k, v in d.get("sources", {}).items() if now - v < COM_KEEP_S})


def _com_update(live):
    """Live positions into the history: the newest record of each object, its trail joined with the stored one."""
    now = time.time()
    with _com_lock:
        for src in live["sources"]:
            _com_srcs[src] = now
        for it in live["items"]:
            k = f'{it["src"]}:{it["id"]}'
            old = _com_items.get(k)
            if old and old.get("trail"):
                tr = {round(p[2], 1): p for p in old["trail"]}
                tr.update({round(p[2], 1): p for p in it["trail"]})
                it = dict(it, trail=[tr[t] for t in sorted(tr)][-COM_TRAIL:])
            _com_items[k] = it
        for g in live["gs"]:
            _com_gs[f'{g["src"]}:{g["id"]}'] = g
        for k in [k for k, it in _com_items.items() if now - (it.get("t") or 0) > COM_KEEP_S]:
            del _com_items[k]
        for k in [k for k, t in _com_srcs.items() if now - t > COM_KEEP_S]:
            del _com_srcs[k]
        for k in [k for k, g in _com_gs.items() if g["src"] not in _com_srcs]:
            del _com_gs[k]


def _com_save():
    with _com_lock:
        d = {"t": round(time.time(), 1), "sources": dict(_com_srcs), "items": list(_com_items.values()), "gs": list(_com_gs.values())}
    tmp = COM_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, separators=(",", ":"))
        os.replace(tmp, COM_FILE)
    except OSError:
        pass


def _com_loop():
    last_save = time.time()
    while True:
        time.sleep(COM_EVERY_S)
        try:
            _com_update(_positions_live())
        except Exception as e:      # a decoder changing its data meanwhile: try again next time
            print(f"composite history: {e}", file=sys.stderr)
        if time.time() - last_save >= COM_SAVE_S:
            last_save = time.time()
            _com_save()


_com_load()
threading.Thread(target=_com_loop, name="composite-history", daemon=True).start()
atexit.register(_com_save)   # a normal stop also keeps the last minutes
atexit.register(meteors.save)   # and the meteor counts of the current minute


@app.route("/api/positions", methods=["GET"])
def api_positions():
    """COMPOSITE map: the live positions of this VFO joined with its history (COM_KEEP_S, kept over a restart).
    Items only in the history have "hist": true; "sources" = running now, "hist_sources" = only in the history."""
    live = _positions_live()
    _com_update(live)
    keys = {f'{it["src"]}:{it["id"]}' for it in live["items"]}
    with _com_lock:
        items = [it if k in keys else dict(it, hist=True) for k, it in _com_items.items()]
        gs = list(_com_gs.values())
        hist_srcs = [x for x in _com_srcs if x not in live["sources"]]
    return jsonify({"t": live["t"], "sources": live["sources"], "hist_sources": hist_srcs, "items": items, "gs": gs})


# ----- COMPOSITE sharing: aircraft around the station from adsb.fi (open data, 1 request per second at most) -----
_share_afi = {"t": 0.0, "key": None, "data": None}
_share_lock = threading.Lock()
SHARE_AFI_KEEP = ("hex", "flight", "r", "t", "desc", "alt_baro", "gs", "track", "lat", "lon", "squawk", "seen_pos", "category")


@app.route("/api/share/adsbfi", methods=["GET"])
def api_share_adsbfi():
    """The aircraft adsb.fi sees within ?dist= NM (10–250) of the station: {"t", "aircraft": [adsb.fi records, the
    fields of SHARE_AFI_KEEP]}. Asked from adsb.fi at most every 4 s; the windows filter what they show."""
    import urllib.request
    try:
        dist = max(10, min(250, int(request.args.get("dist", 100))))
    except ValueError:
        dist = 100
    try:
        return jsonify(_adsbfi_get(dist))
    except LookupError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:          # no internet, adsb.fi down or rate limited
        return jsonify(error=f"adsb.fi: {e}"), 502


def _adsbfi_get(dist):
    """The aircraft of adsb.fi within dist NM of the station (asked at most every 4 s, shared by the COMPOSITE and the
    ATC prompt); LookupError without the station location, other exceptions when adsb.fi does not answer."""
    import urllib.request
    loc = location.load()
    lat, lon = loc.get("lat"), loc.get("lon")
    if lat is None or lon is None or (not lat and not lon):
        raise LookupError("the station location is not set (MENU › SETUP › LOCATION)")
    key = (round(lat, 3), round(lon, 3), dist)
    with _share_lock:
        if _share_afi["key"] == key and time.time() - _share_afi["t"] < 4:
            return _share_afi["data"]
        url = f"https://opendata.adsb.fi/api/v2/lat/{lat:.4f}/lon/{lon:.4f}/dist/{dist}"
        req = urllib.request.Request(url, headers={"User-Agent": "RADIMCOM"})
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.load(r)
        ac = d.get("aircraft") or d.get("ac") or []
        out = {"t": round(time.time(), 1), "aircraft": [{k: a[k] for k in SHARE_AFI_KEEP if k in a} for a in ac if a.get("lat") is not None]}
        _share_afi.update(t=time.time(), key=key, data=out)
    return out


def _atc_adsbfi():
    """ATC prompt without our own ADS-B / FR24: the aircraft of adsb.fi within ATC_AFI_NM, in the shape of
    adsb.aircraft_list (flight, dist_km, ground, last)."""
    from adsb import distance_km
    loc = location.load()
    now = time.time()
    out = []
    for a in _adsbfi_get(ATC_AFI_NM)["aircraft"]:
        out.append({"flight": (a.get("flight") or "").strip(), "ground": a.get("alt_baro") == "ground", "last": now,
                    "dist_km": round(distance_km(loc["lat"], loc["lon"], a["lat"], a["lon"]), 1)})
    return out


ATC_AFI_NM = 160                    # ~300 km = atc.ADSB_MAX_KM


# ----- COMPOSITE sharing: radiosondes around the station from SondeHub (open API, no key) -----
_share_sh = {"t": 0.0, "key": None, "data": None, "trails": {}}
_share_sh_lock = threading.Lock()
SHARE_SH_KEEP = ("serial", "type", "subtype", "manufacturer", "lat", "lon", "alt", "vel_v", "vel_h", "heading", "datetime",
                 "frequency", "temp", "humidity", "uploader_callsign", "frame")


@app.route("/api/share/sondehub", methods=["GET"])
def api_share_sondehub():
    """The radiosondes SondeHub heard within ?dist= km (10–800) of the station in the last ?last= s (600–86400):
    {"t", "sondes": [the newest record of each (fields of SHARE_SH_KEEP), "t" = its time, "trail": [[lat, lon, alt, t]…]]}.
    Asked from SondeHub at most every 15 s; the trails are made here from the records asked (the last 6 h)."""
    import calendar, gzip, urllib.request
    try:
        dist = max(10, min(800, int(request.args.get("dist", 300))))
        last = max(600, min(86400, int(request.args.get("last", 10800))))
    except ValueError:
        dist, last = 300, 10800
    loc = location.load()
    lat, lon = loc.get("lat"), loc.get("lon")
    if lat is None or lon is None or (not lat and not lon):
        return jsonify(error="the station location is not set (MENU › SETUP › LOCATION)"), 400
    key = (round(lat, 3), round(lon, 3), dist, last)
    with _share_sh_lock:
        if _share_sh["key"] == key and time.time() - _share_sh["t"] < 15:
            return jsonify(_share_sh["data"])
        url = f"https://api.v2.sondehub.org/sondes?lat={lat:.4f}&lon={lon:.4f}&distance={dist * 1000}&last={last}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "RADIMCOM", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                d = json.loads(raw)
        except Exception as e:      # no internet or SondeHub busy
            return jsonify(error=f"SondeHub: {e}"), 502
        now, out, trails = time.time(), [], _share_sh["trails"]
        for serial, rec in (d.items() if isinstance(d, dict) else []):
            if not isinstance(rec, dict) or rec.get("lat") is None or rec.get("lon") is None:
                continue
            try:
                t = calendar.timegm(time.strptime(str(rec.get("datetime", ""))[:19], "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                t = now
            item = {k: rec[k] for k in SHARE_SH_KEEP if k in rec}
            item["t"] = t
            tr = trails.setdefault(serial, [])
            if not tr or tr[-1][3] < t:
                tr.append([round(rec["lat"], 5), round(rec["lon"], 5), round(rec.get("alt") or 0), t])
            while tr and now - tr[0][3] > 6 * 3600:
                tr.pop(0)
            item["trail"] = tr[-400:]
            out.append(item)
        for serial in [k for k, tr in trails.items() if not tr or now - tr[-1][3] > 6 * 3600]:
            del trails[serial]
        data = {"t": round(now, 1), "sondes": out}
        _share_sh.update(t=now, key=key, data=data)
    return jsonify(data)


# ----- COMPOSITE sharing: ships around the station from aisstream.io (WebSocket, free API key in data\mapkeys.json) -----
class ShareAis:
    """One WebSocket to aisstream.io while windows ask (stops 5 min after the last request): the position reports and
    static data of the ships in a box around the station, kept 30 min. A plain stdlib WebSocket client (no extra package)."""
    HOST, PATH, KEEP_S, IDLE_S = "stream.aisstream.io", "/v0/stream", 1800, 300

    def __init__(self):
        self.lock = threading.Lock()
        self.ships = {}            # mmsi -> record (+ "trail": [[lat, lon, t]…])
        self.box = None            # (lat, lon, dist NM) subscribed
        self.want = None
        self.asked = 0.0
        self.status = "off"
        self.thread = None

    def get(self, lat, lon, dist):
        with self.lock:
            self.asked = time.time()
            self.want = (round(lat, 3), round(lon, 3), dist)
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True, name="aisstream")
                self.thread.start()
            now = time.time()
            for m in [m for m, r in self.ships.items() if now - r["t"] > self.KEEP_S]:
                del self.ships[m]
            return {"t": round(now, 1), "status": self.status, "ships": list(self.ships.values())}

    # --- the WebSocket ---
    def _connect(self):
        import base64, socket, ssl
        sock = socket.create_connection((self.HOST, 443), timeout=60)   # the handshake can take many seconds
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=self.HOST)
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET {self.PATH} HTTP/1.1\r\nHost: {self.HOST}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: RADIMCOM\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = sock.recv(4096)
            if not c:
                raise OSError("closed during the handshake")
            buf += c
        head, rest = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise OSError(head.split(b"\r\n")[0].decode(errors="replace"))
        return sock, rest

    @staticmethod
    def _send(sock, data, op=1):
        import struct
        p = data.encode() if isinstance(data, str) else data
        n = len(p)
        h = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n) if n < 65536
                                  else bytes([0xFF]) + struct.pack(">Q", n))
        m = os.urandom(4)
        sock.sendall(h + m + bytes(b ^ m[i % 4] for i, b in enumerate(p)))

    def _frames(self, sock, buf):
        import struct

        def need(n):
            nonlocal buf
            while len(buf) < n:
                c = sock.recv(65536)
                if not c:
                    raise OSError("closed")
                buf += c
            out, buf = buf[:n], buf[n:]
            return out
        msg = b""
        while True:
            b0, b1 = need(2)
            op, n = b0 & 15, b1 & 127
            if n == 126:
                n = struct.unpack(">H", need(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", need(8))[0]
            mask = need(4) if b1 & 0x80 else None
            p = need(n)
            if mask:
                p = bytes(b ^ mask[i % 4] for i, b in enumerate(p))
            if op == 9:
                self._send(sock, p, 10)      # ping -> pong
            elif op == 8:
                raise OSError("closed by aisstream " + p[2:].decode(errors="replace"))
            elif op in (0, 1, 2):
                msg += p
                if b0 & 0x80:
                    yield msg
                    msg = b""

    def _run(self):
        import math
        while time.time() - self.asked < self.IDLE_S:
            try:
                with open(MAPKEYS_PATH, encoding="utf-8") as f:
                    key = (json.load(f) or {}).get("aisstream", "")
            except (OSError, ValueError):
                key = ""
            if not key:
                self.status = "no API key"
                time.sleep(10)
                continue
            box = self.want
            lat, lon, dist = box
            dlat = dist / 60.0
            dlon = dlat / max(0.2, math.cos(math.radians(lat)))
            sock = None
            try:
                self.status = "connecting"
                sock, rest = self._connect()
                self._send(sock, json.dumps({"APIKey": key, "BoundingBoxes": [[[lat - dlat, lon - dlon], [lat + dlat, lon + dlon]]],
                                             "FilterMessageTypes": ["PositionReport", "StandardClassBPositionReport",
                                                                    "ExtendedClassBPositionReport", "ShipStaticData"]}))
                sock.settimeout(90)
                self.box, self.status = box, "connected"
                for raw in self._frames(sock, rest):
                    if self.want != self.box or time.time() - self.asked > self.IDLE_S:
                        break                 # another box wanted / nobody asks: close, maybe open again
                    self._take(json.loads(raw))
            except Exception as e:           # no internet, aisstream busy or a bad key
                self.status = f"error: {e}"
                time.sleep(15)
            finally:
                if sock is not None:         # also after an error: the socket is not left open
                    try:
                        sock.close()
                    except OSError:
                        pass
        self.status = "off"

    def _take(self, d):
        if "error" in d:
            raise OSError(str(d["error"]))
        md, kind = d.get("MetaData") or {}, d.get("MessageType")
        mmsi = md.get("MMSI")
        if not mmsi or kind == "SubscriptionConfirmation":
            return
        msg = (d.get("Message") or {}).get(kind) or {}
        now = time.time()
        with self.lock:
            r = self.ships.get(mmsi)
            if r is None:
                cc, country, station = ais_mod.mmsi_info(int(mmsi))   # the flag from the MID of the MMSI, as the AIS decoder
                r = self.ships[mmsi] = {"mmsi": mmsi, "name": "", "callsign": "", "shiptype_n": None, "destination": "",
                                        "lat": None, "lon": None, "sog": None, "cog": None, "hdg": None, "status_n": None,
                                        "t": now, "trail": [], "cc": cc, "country": country, "station": station}
            name = (md.get("ShipName") or "").strip()
            if name:
                r["name"] = name
            if kind == "ShipStaticData":
                r["callsign"] = (msg.get("CallSign") or "").strip() or r["callsign"]
                r["shiptype_n"] = msg.get("Type", r["shiptype_n"])
                r["destination"] = (msg.get("Destination") or "").strip() or r["destination"]
                return
            lat, lon = msg.get("Latitude", md.get("latitude")), msg.get("Longitude", md.get("longitude"))
            if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
                return
            sog, cog, hdg = msg.get("Sog"), msg.get("Cog"), msg.get("TrueHeading")
            r.update(lat=round(lat, 5), lon=round(lon, 5), t=now, sog=sog if sog is not None and sog < 102.2 else None,
                     cog=cog if cog is not None and cog < 360 else None, hdg=hdg if hdg is not None and hdg < 360 else None,
                     status_n=msg.get("NavigationalStatus", r["status_n"]))
            tr = r["trail"]
            if not tr or tr[-1][0] != r["lat"] or tr[-1][1] != r["lon"]:
                tr.append([r["lat"], r["lon"], round(now, 1)])
            while tr and now - tr[0][2] > 900:
                tr.pop(0)


share_ais = ShareAis()


@app.route("/api/share/aisstream", methods=["GET"])
def api_share_aisstream():
    """The ships aisstream.io reported within ?dist= NM (10–250) of the station in the last 30 min:
    {"t", "status", "ships": [{"mmsi", "name", "callsign", "shiptype_n", "destination", "lat", "lon", "sog", "cog", "hdg",
    "status_n", "t", "trail"}]}. The WebSocket runs while windows ask (it closes 5 min after the last request)."""
    try:
        dist = max(10, min(250, int(request.args.get("dist", 50))))
    except ValueError:
        dist = 50
    loc = location.load()
    lat, lon = loc.get("lat"), loc.get("lon")
    if lat is None or lon is None or (not lat and not lon):
        return jsonify(error="the station location is not set (MENU › SETUP › LOCATION)"), 400
    return jsonify(share_ais.get(lat, lon, dist))


# ----- keys of map services (OpenAIP), one file for the station: every window and computer has them -----
MAPKEYS_PATH = data("mapkeys.json")


@app.route("/api/mapkeys", methods=["GET", "POST"])
def api_mapkeys():
    """GET: {"openaip": key or ""}. POST {"openaip": key}: stores it ("" removes it)."""
    try:
        with open(MAPKEYS_PATH, encoding="utf-8") as f:
            keys = json.load(f)
        if not isinstance(keys, dict):
            keys = {}
    except (OSError, ValueError):
        keys = {}
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        for name in ("openaip", "aisstream"):
            if name in d:
                k = str(d.get(name) or "").strip()
                if k and not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", k):
                    return jsonify(error="the key has letters, digits, - and _ only"), 400
                keys[name] = k
        with open(MAPKEYS_PATH, "w", encoding="utf-8") as f:
            json.dump(keys, f)
    return jsonify(openaip=keys.get("openaip", ""), aisstream=keys.get("aisstream", ""))


# ----- own map layers (GeoJSON; KML / GPX are turned into GeoJSON in the browser): one folder for all VFOs -----
MAPLAYER_DIR = data("maplayers")
MAPLAYER_MAX = 20 * 1024 * 1024     # bytes of one layer


def _maplayer_path(lid):
    return os.path.join(MAPLAYER_DIR, lid + ".json") if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", lid or "") else None


@app.route("/api/maplayers", methods=["GET", "POST"])
def api_maplayers():
    """GET: the layers [{id, name, t, n, size}]. POST {"name", "geojson"}: stores a new layer, answers its id."""
    os.makedirs(MAPLAYER_DIR, exist_ok=True)
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        name = str(d.get("name") or "").strip()[:80]
        gj = d.get("geojson")
        if not name or not isinstance(gj, dict) or gj.get("type") not in ("FeatureCollection", "Feature"):
            return jsonify(error="a name and GeoJSON (FeatureCollection) are needed"), 400
        raw = json.dumps({"name": name, "t": round(time.time()), "geojson": gj}, separators=(",", ":"))
        if len(raw) > MAPLAYER_MAX:
            return jsonify(error=f"the layer is too big (over {MAPLAYER_MAX // 1048576} MB)"), 413
        lid = (re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:40] or "layer") + "_" + format(int(time.time() * 1000), "x")
        with open(_maplayer_path(lid), "w", encoding="utf-8") as f:
            f.write(raw)
        return jsonify(id=lid)
    out = []
    for fn in sorted(os.listdir(MAPLAYER_DIR)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(MAPLAYER_DIR, fn)
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            gj = d.get("geojson") or {}
            n = len(gj.get("features") or []) if gj.get("type") == "FeatureCollection" else 1
            out.append({"id": fn[:-5], "name": d.get("name") or fn[:-5], "t": d.get("t"), "n": n, "size": os.path.getsize(path)})
        except (OSError, ValueError, AttributeError):
            continue
    return jsonify(layers=out)


@app.route("/api/maplayers/<lid>", methods=["GET", "DELETE"])
def api_maplayer(lid):
    """GET: the GeoJSON of a layer. DELETE: removes it."""
    path = _maplayer_path(lid)
    if not path or not os.path.exists(path):
        return jsonify(error="no such layer"), 404
    if request.method == "DELETE":
        os.remove(path)
        return jsonify(ok=True)
    with open(path, encoding="utf-8") as f:
        return jsonify(json.load(f).get("geojson") or {})


@app.route("/api/adsb_range", methods=["GET"])
def api_adsb_range():
    if adsb.enabled:
        adsb.range.save(force=True)
    else:
        adsb.range.reload()               # the VFO that runs ADS-B writes the file: show what it has saved
    return jsonify(adsb.range.info())


# ---------- SETTINGS › LOGS: the file tree of the logs and data (datafiles.py), the histories of the maps ----------

@app.route("/api/data/roots")
def api_data_roots():
    """The folders of SETTINGS › LOGS › FILES with their size."""
    return jsonify(datafiles.roots())


@app.route("/api/data/list")
def api_data_list():
    """One folder: ?root=logs&dir=hfdl/2026/11 → its subfolders and files."""
    try:
        return jsonify(datafiles.list_dir(request.args.get("root", ""), request.args.get("dir", "")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/data/text")
def api_data_text():
    """The end of a text file for the viewer (?root, ?path)."""
    try:
        return jsonify(datafiles.read_text(request.args.get("root", ""), request.args.get("path", "")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except OSError as e:
        return jsonify({"error": e.strerror or str(e)}), 500


@app.route("/api/data/file")
def api_data_file():
    """One file (?root, ?path); ?dl=1 downloads it. Text as text/plain (UTF-8), images as images."""
    try:
        _, path = datafiles.resolve(request.args.get("root", ""), request.args.get("path", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not os.path.isfile(path):
        return jsonify({"error": "no such file"}), 404
    low = path.lower()
    mime = "text/plain; charset=utf-8" if low.endswith(datafiles.TEXT_EXT) else None
    return send_from_directory(os.path.dirname(path), os.path.basename(path), mimetype=mime, conditional=True,
                               as_attachment=request.args.get("dl") == "1")


@app.route("/api/data/zip")
def api_data_zip():
    """A folder as a ZIP (?root, ?dir): the export of logs, sonde flights, images … to another PC."""
    import tempfile
    import zipfile
    try:
        root, folder = datafiles.resolve(request.args.get("root", ""), request.args.get("dir", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not os.path.isdir(folder):
        return jsonify({"error": "no such folder"}), 404
    tmp = tempfile.SpooledTemporaryFile(max_size=64 << 20)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for top, _, names in os.walk(folder):
            for n in names:
                if not n.startswith("."):
                    p = os.path.join(top, n)
                    try:
                        z.write(p, os.path.relpath(p, os.path.dirname(folder)))
                    except OSError:
                        pass                   # a file being written by another VFO: left out
    tmp.seek(0)
    rel = os.path.relpath(folder, os.path.dirname(root)).replace(os.sep, "_").replace("/", "_")
    return send_file(tmp, mimetype="application/zip", as_attachment=True,
                     download_name=f"RADIMCOM_{rel}_{time.strftime('%Y%m%d')}.zip")


@app.route("/api/data/delete", methods=["POST"])
def api_data_delete():
    """{"root": key, "paths": [files and folders]} → deleted (a folder with all in it)."""
    body = request.get_json(force=True, silent=True) or {}
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        return jsonify({"error": "paths must be a list of paths"}), 400
    try:
        return jsonify(datafiles.delete_paths(str(body.get("root", "")), paths))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/data/upload", methods=["POST"])
def api_data_upload():
    """Files into a folder (form: root, dir, file …): the import of logs, sonde flights … from another PC. A sonde
    flight (<YYYY-MM-DD>_<serial>.jsonl) uploaded anywhere under logs/radiosonde goes to its day folder."""
    key, rel = request.form.get("root", ""), request.form.get("dir", "")
    out, errors = [], []
    for f in request.files.getlist("file"):
        name = os.path.basename((f.filename or "").replace("\\", "/"))
        r = rel
        m = datafiles.SONDE_RE.match(name)
        if key == "logs" and m and (rel == "radiosonde" or rel.startswith("radiosonde/")):
            r = os.path.relpath(datafiles.date_dir("radiosonde", m.group("d"), "."), ".").replace(os.sep, "/")
        try:
            out.append(datafiles.save_upload(key, r, name, f.stream)["saved"])
        except (ValueError, OSError) as e:
            errors.append(f"{name}: {e}")
    return jsonify({"saved": out, "errors": errors}), (200 if out or not errors else 400)


@app.route("/api/history")
def api_history():
    """The histories this VFO keeps (SETTINGS › LOGS › HISTORY): the COMPOSITE map (its own, data/composite_<VFO>.json)
    and the ADS-B range (one for the station)."""
    with _com_lock:
        by_src = {}
        for it in _com_items.values():
            by_src[it.get("src", "?")] = by_src.get(it.get("src", "?"), 0) + 1
    try:
        size = os.path.getsize(COM_FILE)
    except OSError:
        size = 0
    rng = adsb.range.info()
    try:
        rsize = os.path.getsize(data("adsb_range.json"))
    except OSError:
        rsize = 0
    return jsonify({"vfo": _tag, "composite": {"file": COM_FILE, "size": size, "items": sum(by_src.values()),
                                               "by_src": by_src, "keep_h": COM_KEEP_S // 3600},
                    "adsb_range": {"file": data("adsb_range.json"), "size": rsize, "since": rng["since"],
                                   "sectors": len(rng["bands"].get("all", {})), "max_km": rng["max_km"].get("all")}})


@app.route("/api/history/<store>", methods=["GET"])
def api_history_export(store):
    """Export: the history as JSON to download (composite = the map of this VFO, adsb_range = the range)."""
    if store == "composite":
        with _com_lock:
            d = {"radimcom": "composite", "vfo": _tag, "t": round(time.time(), 1), "sources": dict(_com_srcs),
                 "items": list(_com_items.values()), "gs": list(_com_gs.values())}
    elif store == "adsb_range":
        d = dict(adsb.range.info(), radimcom="adsb_range")
        d.pop("max_km", None)
    else:
        return jsonify({"error": "unknown history"}), 404
    resp = jsonify(d)
    resp.headers["Content-Disposition"] = (f'attachment; filename="RADIMCOM_{store}{"_" + _tag if store == "composite" and _tag else ""}'
                                           f'_{time.strftime("%Y%m%d_%H%M")}.json"')
    return resp


@app.route("/api/history/<store>", methods=["POST"])
def api_history_cmd(store):
    """{"action": "clear"} or {"action": "import", "data": <an exported JSON>} (merged: the newer record of an object,
    the farther point of a range sector; the composite keeps only what is younger than its 6 h)."""
    body = request.get_json(force=True, silent=True) or {}
    action, d = body.get("action"), body.get("data")
    if store == "composite":
        if action == "clear":
            with _com_lock:
                _com_items.clear()
                _com_gs.clear()
                _com_srcs.clear()
            _com_save()
            return jsonify({"ok": True})
        if action == "import" and isinstance(d, dict) and isinstance(d.get("items"), list):
            now, n = time.time(), 0
            with _com_lock:
                for it in d["items"]:
                    if not (isinstance(it, dict) and it.get("src") and it.get("id") is not None):
                        continue
                    if now - (it.get("t") or 0) >= COM_KEEP_S:
                        continue
                    k = f'{it["src"]}:{it["id"]}'
                    old = _com_items.get(k)
                    if old is None or (it.get("t") or 0) > (old.get("t") or 0):
                        _com_items[k] = it
                        n += 1
                for g in d.get("gs") or []:
                    if isinstance(g, dict) and g.get("src") and g.get("id") is not None:
                        _com_gs.setdefault(f'{g["src"]}:{g["id"]}', g)
                for s, t in (d.get("sources") or {}).items():
                    if isinstance(t, (int, float)) and now - t < COM_KEEP_S:
                        _com_srcs[s] = max(_com_srcs.get(s, 0), t)
            _com_save()
            return jsonify({"ok": True, "imported": n,
                            "old": len(d["items"]) - n})
    elif store == "adsb_range":
        if action == "clear":
            adsb.range.clear()
            return jsonify({"ok": True})
        if action == "import" and isinstance(d, dict):
            try:
                n = adsb.range.merge(d)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            return jsonify({"ok": True, "imported": n})
    else:
        return jsonify({"error": "unknown history"}), 404
    return jsonify({"error": "bad action or data"}), 400


def set_adsb(on, changes):
    """ADS-B on: the VFO goes to 1090 MHz at 2.4 MS/s (2.5 MS/s stays on an Airspy) and the Mode S / ADS-B messages are
    decoded from the raw samples (adsb.py); the audio of the VFO is muted and the decoders that need the dongle elsewhere
    (ACARS, VDL2, DAB, ISM, HFDL, AIS) are turned off. ADS-B off: the previous sample rate comes back. Not on a chained VFO."""
    on = bool(on) and not OWNER
    if on == adsb.enabled:
        return
    cfg["adsb"] = on
    if on:
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        set_vdl2(False, changes)
        set_dab(False, changes)
        set_ism(False, changes)
        sync_cpdlc()
        set_hfdl(False)
        set_ais(False)
        rate = changes.pop("sample_rate", cfg["sample_rate"])
        cfg["adsb_prev_rate"] = rate
        if ADSB_RATE in SAMPLE_RATES:
            rate = ADSB_RATE
        changes.update(sample_rate=rate, center_hz=float(adsb_mod.FREQ_HZ), tune_hz=float(adsb_mod.FREQ_HZ), mode="AM")
    elif cfg.get("adsb_prev_rate") in SAMPLE_RATES and cfg["adsb_prev_rate"] != cfg["sample_rate"]:
        changes["sample_rate"] = cfg.pop("adsb_prev_rate")
    adsb.set_enabled(on)


@app.route("/api/ism", methods=["GET"])
def api_ism():
    if request.args.get("dev"):                # one device with its 24 h history (its tab in DEVICES)
        d = ism.device_history(request.args["dev"])
        return jsonify(d) if d else (jsonify(error="unknown device"), 404)
    if request.args.get("devices"):            # COMPOSITE DECODER › ISM: the devices and names only, no message rows
        return jsonify(dict(ism.info(), devices=ism.device_list(), names=ism_mod.load_names()))
    return jsonify(dict(ism.info(), messages=ism.messages(), devices=ism.device_list(), names=ism_mod.load_names()))


@app.route("/api/ism", methods=["POST"])
def api_ism_cmd():
    body = request.get_json(force=True)
    if body.get("action") == "clear":
        ism.clear()
    elif body.get("action") == "name" and body.get("key"):
        # name, pin or hide of one device (data/ism_devices.json, all VFOs): the other pages get it with the next load
        try:
            names = ism_mod.set_name(str(body["key"]), body.get("name"), body.get("pin"), body.get("hide"))
        except OSError as e:
            return jsonify(error=str(e)), 500
        hub.event("ismnames", names)
        return jsonify(names=names)
    elif body.get("action") == "rawmark":
        # a RAW signal (e.g. a car key) gets a name: its later packages are that device
        try:
            names = ism.mark_raw(int(body.get("id", -1)), str(body.get("name") or ""))
        except (OSError, ValueError) as e:
            return jsonify(error=str(e)), 500
        if names is None:
            return jsonify(error="the row is gone"), 404
        hub.event("ismnames", names)
        return jsonify(names=names)
    return jsonify(ism.info())


@app.route("/api/dab")
def api_dab():
    return jsonify(dab.mux())


@app.route("/api/dab/history/<sid>")
def api_dab_history(sid):
    """Songs played by the station (DLS texts), newest first, from data/dab_history/."""
    if not re.fullmatch(r"(0x)?[0-9a-fA-F]{1,8}", sid):
        return jsonify([])
    return jsonify(dab.history.get(sid))


@app.route("/api/dab/slide/<sid>")
def api_dab_slide(sid):
    r = dab.slide(sid)
    if r is None:
        return "", 204
    return Response(r[0], mimetype=r[1], headers={"Cache-Control": "no-store"})


@app.route("/api/dab/audio/<sid>")
def api_dab_audio(sid):
    try:
        gen = dab.audio(sid)
    except OSError as e:
        return jsonify({"error": f"DAB audio: {e}"}), 503
    return Response(gen, mimetype="audio/mpeg", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/sysload")
def api_sysload():
    """CPU and memory of RADIMCOM and of the whole PC (indicator under the S-meter; the launcher also splits it by VFO)."""
    return jsonify(sysload.load())


@app.route("/api/devices")
def api_devices():
    try:
        return jsonify(list_devices())
    except OSError as e:  # librtlsdr.dll missing etc.
        return jsonify({"error": str(e)}), 500


@app.route("/api/dongles")
def api_dongles():
    """SETTINGS › RX CHAIN › ADVANCED: the dongles in vfos.json with their VFOs and the connected RTL dongles."""
    try:
        with open(VFOS_PATH, encoding="utf-8") as f:
            vfos = json.load(f).get("vfos", [])
    except (OSError, ValueError):
        vfos = []
    out = {"vfos": [{k: v.get(k) for k in ("name", "serial", "driver", "chain", "note")} for v in vfos],
           "connected": [], "error": None}
    try:
        out["connected"] = list_devices()
    except OSError as e:  # librtlsdr.dll missing etc.
        out["error"] = str(e)
    return jsonify(out)


def _vfos_cfg():
    try:
        with open(VFOS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


@app.route("/api/rtltcp/servers")
def api_rtltcp_servers():
    """SETTINGS › RTL_TCP: state of the rtl_tcp servers (saved ones and those the VFOs use), asked in parallel."""
    import rtltcp
    from concurrent.futures import ThreadPoolExecutor
    vc = _vfos_cfg()
    servers = rtltcp.servers_in_use(vc)
    rtltcp.listen_start()                             # hears the UDP announcements of rtltcp-manager 1.4.8+ (no LAN scan)
    found = rtltcp.servers_found(vc)                  # + the Pis found through MQTT (pi_mqtt.py)
    with ThreadPoolExecutor(max_workers=max(1, min(8, len(servers) + len(found)))) as ex:
        out = list(ex.map(lambda s: rtltcp.server_status(s, vc), servers + found))
    for x in out[len(servers):]:
        x["found"] = True                             # heard / found in the LAN, not saved in the SDR sources
    for x in out:
        x["syskey"] = bool(rtltcp.sys_key(x["server"]))   # only whether a key is saved, never the key
        x["stop_pref"] = rtltcp.stop_pref(x["server"])    # the last choice of the UPGRADE dialog (None: by the board)
        st = x.get("status") or {}
        for dec in st.get("decoders") or []:              # manager 2.3: a running ADS-B decoder -> ADS-B RECEIVERS
            if dec.get("kind") == "adsb" and dec.get("running") and isinstance(dec.get("port"), int):
                try:
                    fr24.auto_add(x["server"], x["host"], dec["port"], f"ADS-B {st.get('hostname') or x['host']}")
                except (OSError, ValueError):
                    pass
    import rtltcp_community
    return jsonify({"servers": out, "latest_manager": rtltcp.latest_manager()[0], "scan": rtltcp.scan_state(),
                    "listen": rtltcp.listen_state(), "community_station": rtltcp_community.station_public()})


@app.route("/api/rtltcp/scan", methods=["POST"])
def api_rtltcp_scan():
    """SETTINGS › REMOTE DONGLES › SCAN LAN: one manual scan of the local network (for servers that do not announce)."""
    import rtltcp
    if not same_host(request):
        return jsonify({"error": "not allowed"}), 403
    body = request.get_json(force=True, silent=True) or {}
    extra = _vfos_cfg().get("rtltcp_scan")
    if isinstance(body.get("nets"), list):            # the networks ticked in the dialog; only offered ones count
        offered = [n["net"] for n in rtltcp.networks(extra)]
        ticked = [n for n in offered if n in {str(x) for x in body["nets"]}]
        rtltcp.save_scan_selection(offered, ticked)
        rtltcp.scan_start(nets=ticked)
    else:
        rtltcp.scan_start(extra)
    return jsonify({"scan": rtltcp.scan_state()})


@app.route("/api/rtltcp/networks")
def api_rtltcp_networks():
    """The SCAN LAN dialog: every network of this PC with the remembered tick."""
    import rtltcp
    return jsonify({"networks": rtltcp.networks(_vfos_cfg().get("rtltcp_scan"))})


def _rtltcp_post(action):
    """Common part of the RTL_TCP SERVER keys: only this RADIMCOM's pages, only servers of vfos.json."""
    import rtltcp
    if not same_host(request):
        return None, None, (jsonify({"error": "not allowed"}), 403)
    body = request.get_json(force=True, silent=True) or {}
    server = str(body.get("server", ""))
    vc = _vfos_cfg()
    if server not in rtltcp.servers_in_use(vc) and server not in rtltcp.servers_found(vc):
        return None, None, (jsonify({"error": "unknown server"}), 400)
    return rtltcp, (server, body), None


@app.route("/api/rtltcp/restart", methods=["POST"])
def api_rtltcp_restart():
    """{"server": …, "serial": "SDR1_060"}: restarts the rtl_tcp of one dongle."""
    rtltcp, args, err = _rtltcp_post("restart")
    if err:
        return err
    res = rtltcp.server_restart_dongle(args[0], str(args[1].get("serial", "")))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/sys/<action>", methods=["POST"])
def api_rtltcp_sys(action):
    """{"server": …, "stop_dongles": bool}: UPDATES › CHECK (apt-get update + simulated upgrade, manager 2.0+),
    UPGRADE and RECOVER (2.1+) on the server, with its saved key. "key" is the KEY dialog (below)."""
    if action == "key":
        return api_rtltcp_sys_key()
    rtltcp, args, err = _rtltcp_post("sys")
    if not err and action not in rtltcp.SYS_ACTIONS:
        return jsonify({"error": "unknown action"}), 404
    if err:
        return err
    stop = args[1].get("stop_dongles") is True
    if action == "upgrade":
        rtltcp.save_stop_pref(args[0], stop)
    res = rtltcp.server_sys(args[0], action, stop)
    return jsonify(res), (200 if res.get("ok") else 502)


def api_rtltcp_sys_key():
    """{"server": …, "key": "…"}: UPDATES › KEY: saves the key of a server in data\rtltcp_keys.json ("" removes it)."""
    rtltcp, args, err = _rtltcp_post("syskey")
    if err:
        return err
    res = rtltcp.save_sys_key(args[0], args[1].get("key", ""))
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/rtltcp/mqtt", methods=["POST"])
def api_rtltcp_mqtt():
    """{"server": …, "action": "station" | "off"}: the MQTT of an rtltcp-manager (1.4.6+): publishes its status and decoder
    messages to the broker of SETTINGS > MQTT ("station") or stops doing so."""
    rtltcp, args, err = _rtltcp_post("mqtt")
    if err:
        return err
    res = rtltcp.server_mqtt(args[0], str(args[1].get("action", "")))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/run", methods=["POST"])
def api_rtltcp_run():
    """{"server": …, "serial": "SDR1_060", "action": "start" | "stop"}: serve one dongle or not."""
    rtltcp, args, err = _rtltcp_post("run")
    if err:
        return err
    res = rtltcp.server_run(args[0], str(args[1].get("serial", "")), str(args[1].get("action", "")))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/profile", methods=["POST"])
def api_rtltcp_profile():
    """{"server": …, "serial": "SDR1_060", "profile": {...} | null}: the profile of one dongle, kept on its rtltcp-manager
    (1.8+): what a VFO takes over when it gets the dongle as a new source (SETTINGS › SDR SOURCES)."""
    rtltcp, args, err = _rtltcp_post("profile")
    if err:
        return err
    profile = args[1].get("profile")
    if isinstance(profile, dict) and (profile.get("spy") or {}).get("engine") == "radimcom":
        res = rtltcp.server_spy_files(args[0])         # RADIMCOM's own SpyServer goes to the Pi first
        if not res.get("ok"):
            return jsonify(res), 502
    res = rtltcp.server_profile(args[0], str(args[1].get("serial", "")), profile)
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/server", methods=["POST"])
def api_rtltcp_server():
    """{"server": …, "serial": "SDR1_060", "to": "rtl_tcp" | "spyserver"}: what serves one dongle."""
    rtltcp, args, err = _rtltcp_post("server")
    if err:
        return err
    res = rtltcp.server_switch(args[0], str(args[1].get("serial", "")), str(args[1].get("to", "")))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/update", methods=["POST"])
def api_rtltcp_update():
    """{"server": …}: installs rpi/rtltcp_manager.py of this RADIMCOM on the server."""
    rtltcp, args, err = _rtltcp_post("update")
    if err:
        return err
    res = rtltcp.server_update(args[0])
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/community", methods=["POST"])
def api_rtltcp_community():
    """{"server": …, "action": "get" | "send" | "station" | "on" | "off", "settings": {…}}: the optional community mode of an rtltcp-manager
    (1.5.2+, rtltcp_community.py): "get" gives the saved settings (no password), "send" saves and sends them (the server
    shares its decoders with the community server), "station" sends the account of this RADIMCOM, "off" switches it off."""
    rtltcp, args, err = _rtltcp_post("community")
    if err:
        return err
    import rtltcp_community
    action = str(args[1].get("action", ""))
    if action == "get":
        return jsonify(rtltcp_community.public())
    res = rtltcp_community.apply(args[0], action, args[1].get("settings"))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/rtltcp/power", methods=["POST"])
def api_rtltcp_power():
    """{"server": "192.168.1.50", "action": "reboot" | "poweroff"}: only for a server in vfos.json."""
    import rtltcp
    if not same_host(request):
        return jsonify({"error": "not allowed"}), 403
    body = request.get_json(force=True, silent=True) or {}
    server = str(body.get("server", ""))
    vc = _vfos_cfg()
    if server not in rtltcp.servers_in_use(vc) and server not in rtltcp.servers_found(vc):
        return jsonify({"error": "unknown server"}), 400
    res = rtltcp.server_power(server, str(body.get("action", "")))
    return jsonify(res), (200 if res.get("ok") else 502)


@app.route("/api/satellites", methods=["GET", "POST"])
def api_satellites():
    """SATELLITES tab: the lists from amsat.org; POST downloads them again."""
    return jsonify(satellites.load(refresh=request.method == "POST"))


SGP4_MISSING = {"error": "the sgp4 package is not installed: run upgrade.bat"}


@app.route("/api/sat/passes")
def api_sat_passes():
    """Timeline: passes of the chosen satellites over the next hours (default 48)."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    try:
        hours = float(request.args.get("hours", 48))
    except ValueError:
        return jsonify({"error": "hours must be a number"}), 400
    return jsonify(sattrack.passes(hours))


@app.route("/api/sat/pass")
def api_sat_pass():
    """One pass in detail: samples every 5 s (azimuth, elevation, range, range rate, Doppler shift per MHz)."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    try:
        return jsonify(sattrack.pass_detail(request.args["norad"], request.args["aos"], request.args["los"]))
    except KeyError as e:
        return jsonify({"error": f"missing or unknown: {e}"}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/sat/map")
def api_sat_map():
    """World map: ground tracks of the satellites chosen for the map, half an orbit back to one orbit ahead."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    return jsonify(sattrack.world_map())


@app.route("/api/sat/transmitters")
def api_sat_transmitters():
    """Active transmitters of one satellite with a downlink (SatNOGS DB, kept for 7 days); ?refresh=1 downloads again."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    try:
        norad = int(request.args["norad"])
    except (KeyError, ValueError):
        return jsonify({"error": "norad must be a number"}), 400
    return jsonify(sattrack.transmitters(norad, refresh=bool(request.args.get("refresh"))))


@app.route("/api/sat/bands")
def api_sat_bands():
    """Satellites with a frequency in the 2 m / 70 cm amateur band (band filter of SATELLITES › SETUP)."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    return jsonify(sattrack.bands())


@app.route("/api/sat/doppler", methods=["GET", "POST"])
def api_sat_doppler():
    """Doppler correction of this VFO: GET the state; POST {"stop": true} or
    {"start": {"norad", "uuid"} or {"norad", "f_hz"}, "set_mode": true/false}."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    if request.method == "POST":
        body = request.get_json(force=True) or {}
        if body.get("stop"):
            doppler.stop("stopped by hand")
        start = body.get("start")
        if start:
            try:
                norad = int(start["norad"])
                name = next((r["name"] for r in sattrack.catalog()["sats"] if r["norad"] == norad), "")
                if start.get("uuid"):
                    t = sattrack.transmitter(norad, start["uuid"])
                    if not t:
                        return jsonify({"error": "unknown transmitter"}), 404
                    lo, hi = float(t["downlink_low"]), float(t["downlink_high"] or 0) or None
                    f, span, label, mode = (lo + hi) / 2 if hi else lo, (lo, hi), t["description"], t["rx_mode"]
                    uplink = {"lo": float(t["uplink_low"] or 0), "hi": float(t["uplink_high"] or 0) or None,
                              "invert": bool(t.get("invert"))}   # the FT-897's PTT goes there (rigfollow.tx_target)
                else:
                    f = float(start["f_hz"])
                    span, label, mode, uplink = (None, None), f"{f / 1e6:.4f} MHz", None, None
                    if not 1e6 <= f <= 6e9:
                        raise ValueError("frequency 1 MHz to 6 GHz")
            except (KeyError, TypeError, ValueError) as e:
                return jsonify({"error": f"wrong start: {e}"}), 400
            err = doppler.start(norad, f, name, label, start.get("uuid", ""), span, mode if body.get("set_mode", True) else None,
                                uplink)
            if err:
                return jsonify({"error": err}), 409
            hub.event("status", state())
        elif body.get("stop"):
            hub.event("status", state())
    return jsonify(doppler.info())


@app.route("/api/sat/rotor", methods=["GET", "POST"])
def api_sat_rotor():
    """Own satellite tracking with the rotor (held by the first VFO, see ROTOR_HERE): GET the state and the plan of the pass;
    POST {"start": {"norad", "force": true/false, "aos": the chosen pass, else the next one}} or {"stop": true}."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    if not ROTOR_HERE:
        return rotor_elsewhere()
    if request.method == "POST":
        if not same_host(request):
            return jsonify({"error": "rotor commands are accepted only from this RADIMCOM page"}), 403
        body = request.get_json(force=True) or {}
        if body.get("stop"):
            sat_tracker.stop("stopped by hand")
        start = body.get("start")
        if start:
            try:
                norad, aos = int(start["norad"]), float(start.get("aos") or 0)
            except (KeyError, TypeError, ValueError):
                return jsonify({"error": "start: norad and aos must be numbers"}), 400
            err = sat_tracker.start(norad, force=bool(start.get("force")), aos=aos)
            if err:
                return jsonify({"error": err}), 409
    return jsonify(sat_tracker.info())


@app.route("/api/location", methods=["GET", "POST"])
def api_location():
    """Station location (MENU › SETUP › LOCATION), shared by the satellites, packet, HFDL and AIS:
    POST {"locator"} or {"lat", "lon"}, optionally "alt_m"; returns the whole location."""
    if request.method == "POST":
        body = request.get_json(force=True) or {}
        try:
            location.save({k: body[k] for k in ("locator", "lat", "lon", "alt_m") if k in body})
        except (TypeError, ValueError) as e:
            return jsonify({"error": str(e)}), 400
        _qth_cache[0] = 0.0          # APRS distances use the new place at once
    return jsonify(location.load())


@app.route("/api/antennas", methods=["GET", "POST"])
def api_antennas():
    """Antennas of the station (SETTINGS › GENERAL › ANTENNAS, data\\antennas.json), shared by all VFOs.
    POST {"antennas": [...]} replaces the whole list; returns {"antennas", "types", "polarizations"}."""
    if request.method == "POST":
        if not same_host(request):
            return jsonify({"error": "the antennas can be changed only from this RADIMCOM page"}), 403
        body = request.get_json(force=True, silent=True) or {}
        try:
            antennas.save(body.get("antennas"))
        except (TypeError, ValueError) as e:
            return jsonify({"error": str(e)}), 400
        hub.event("status", state())
    return jsonify({"antennas": antennas.load(), "types": antennas.TYPES, "polarizations": antennas.POLARIZATIONS})


@app.route("/api/sat/setup", methods=["GET", "POST"])
def api_sat_setup():
    """Minimum elevation and the satellites on the timeline (shared by all VFOs), with the station location of
    /api/location; GET also lists all satellites of the orbital elements. POST {"refresh_tle": true} downloads the elements again."""
    if sattrack is None:
        return jsonify(SGP4_MISSING), 503
    if request.method == "POST":
        body = request.get_json(force=True) or {}
        if body.get("refresh_tle"):
            state = sattrack.tle_state(refresh=True)
            if state["error"]:
                return jsonify({"error": f"download failed: {state['error']}"}), 502
        changes = {k: body[k] for k in ("locator", "lat", "lon", "alt_m", "min_el", "sats", "map_sats") if k in body}
        if changes:
            try:
                sattrack.save_setup(changes)
            except (TypeError, ValueError) as e:
                return jsonify({"error": str(e)}), 400
    return jsonify(dict(sattrack.catalog(), setup=sattrack.load_setup()))


@app.route("/api/memories", methods=["GET"])
def api_memories():
    return jsonify(memories.load())


@app.route("/api/memories", methods=["POST"])
def api_memory_add():
    """Adds a memory: {"name", "group" or "groups", "freq_hz" or "dab_channel", "mode", "bw"} and optionally
    "fav", "decoder", "note", "color", "tag"."""
    try:
        m = memories.from_dict(request.get_json(force=True), CHANNEL_HZ)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as e:
        return jsonify({"error": str(e) or "invalid entry"}), 400
    return jsonify(memories.add(m))


# ---------- SCAN tab: memory scanner (scanner.py runs in the receiver thread) ----------

SCAN_RAW_DECODERS = (("DAB", lambda: dab.enabled), ("VDL2", lambda: vdl2.enabled), ("ISM", lambda: ism.enabled),
                     ("HFDL", lambda: hfdl.enabled), ("AIS", lambda: ais.enabled), ("ADS-B", lambda: adsb.enabled),
                     ("CELLS", lambda: cell_scan.enabled), ("GPS", lambda: gnss_rx.enabled), ("METEOR-M", lambda: lrpt_rx.enabled))


def scan_store(entry):
    """Search & store (scanner thread → here): an active frequency of a range into the group "Scan YYYY-MM-DD",
    unless a memory is already there (same mode, within memories.DUP_HZ)."""
    def run():
        try:
            m = memories.from_dict(entry, CHANNEL_HZ)
            if not memories.duplicate_of(m, memories.load()):
                memories.add(m)
                hub.event("memories", {"added": m["id"]})
        except (OSError, ValueError, KeyError, TypeError):
            pass
    threading.Thread(target=run, name="scan-store", daemon=True).start()


receiver.scan.on_store = scan_store


def scan_session(opts=None, new=False):
    """Session of the scan of this VFO (cfg "scan_session" {"id", "sig"}): ACTIVITY and HEATMAP of THIS SCAN show only
    its activities. A START of another source / range (another signature) or CLR (new=True) begins a new one."""
    cur = cfg.get("scan_session") or {}
    sig = scanner_mod.signature(opts) if opts else cur.get("sig", "")
    if new or not cur.get("id") or sig != cur.get("sig"):
        cur = {"id": f"{cfg.get('vfo') or ''}{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() // 1000000 % 1000:03d}",
               "sig": sig}
        cfg["scan_session"] = cur
        save_config_later()
    return cur["id"]


def scan_prune():
    """Activities and WAV recordings of the scan older than keep_days (⚙ of the SCAN tab) are deleted."""
    days = scanner_mod.norm_opts(None, cfg.get("scan"))["keep_days"]

    def run():
        datafiles.migrate()             # flat logs before 1.1 → logs/<source>/YYYY/MM/DD (once)
        recorder_mod.migrate()          # recordings of the flat folders before 1.1 → YYYY/MM/DD (once; then nothing to do)
        scanner_mod.prune(days)
    threading.Thread(target=run, name="scan-prune", daemon=True).start()


scan_prune()


@app.route("/api/scan", methods=["GET"])
def api_scan():
    """State of the scan of this VFO with the live values of the channels (list), the channels left out, the last
    activities of this VFO (log), the saved options and the range presets."""
    return jsonify(dict(receiver.scan.info(full=True), saved_opts=scanner_mod.norm_opts(None, cfg.get("scan")),
                        session_id=(cfg.get("scan_session") or {}).get("id", ""),
                        presets=[dict(zip(("name", "from_hz", "to_hz", "step_hz", "mode", "bw"), p))
                                 for p in scanner_mod.PRESETS]))


@app.route("/api/scan/log")
def api_scan_log():
    """Activity log of all VFOs (data/logs/scan_YYYY-MM-DD.csv, UTC), newest first: ?days=1..365, ?limit;
    ?session=<id> only the activities of that scan session (THIS SCAN; read over all kept days)."""
    session = request.args.get("session")
    days = min(max(request.args.get("days", 1, type=int), 1), 365)
    if session is not None:
        days = scanner_mod.norm_opts(None, cfg.get("scan"))["keep_days"]
    limit = min(max(request.args.get("limit", 1000, type=int), 1), 20000)
    return jsonify({"days": days, "session": session, "rows": scanner_mod.read_log(days, limit, session=session),
                    "fields": scanner_mod.LOG_FIELDS})


@app.route("/api/scan/heatmap")
def api_scan_heatmap():
    """Occupancy from the log: frequency × hour of the day (local time), seconds of activity; ?days=1..365,
    ?session=<id> only that scan session."""
    session = request.args.get("session")
    days = min(max(request.args.get("days", 7, type=int), 1), 365)
    if session is not None:
        days = scanner_mod.norm_opts(None, cfg.get("scan"))["keep_days"]
    return jsonify(scanner_mod.heatmap(days, top=min(max(request.args.get("top", 60, type=int), 1), 300),
                                       session=session))


@app.route("/api/scan/rec/<name>")
def api_scan_rec(name):
    """A recording of the scan by its name in the log: found in its day folder (recorder.find; older ones moved there)."""
    path = recorder.find(name) if name.lower().endswith((".wav", ".mp3")) else None
    if not path:
        return jsonify({"error": "No such recording (deleted?)"}), 404
    return send_from_directory(os.path.dirname(path), os.path.basename(path), conditional=True,
                               mimetype="audio/mpeg" if path.lower().endswith(".mp3") else "audio/wav")


@app.route("/api/scan", methods=["POST"])
def api_scan_cmd():
    """{"action": "start", "opts": {...}} / "stop" / "pause" / "resume" / "skip" / "lockout" / "unlock" /
    "step" ({"dir": 1 | -1}) / "lock" / "unlock" ({"id": channel}) / "clear" (CLR: a new session, ACTIVITY and HEATMAP
    of THIS SCAN start empty) / "opts" (only saves the options)."""
    body = request.get_json(force=True, silent=True) or {}
    action = body.get("action")
    try:
        opts = scanner_mod.norm_opts(body.get("opts"), cfg.get("scan"))
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    if action in ("start", "opts"):
        saved = opts
        if action == "start" and opts["source"] == "view":   # VISIBLE BAND: the RANGE settings stay as they were
            prev = scanner_mod.norm_opts(None, cfg.get("scan"))
            saved = dict(opts, **{k: prev[k] for k in ("from_hz", "to_hz", "step_hz", "mode", "bw")})
        cfg["scan"] = saved
        save_config_later()
        if action == "opts" and receiver.scan.on:   # REC, squelch, continue … take effect in the running scan at once
            receiver.scan.command("opts", opts=opts)
    if action == "start":
        busy = [name for name, on in SCAN_RAW_DECODERS if on()]
        if busy:
            return jsonify({"error": f"switch off {', '.join(busy)} on this VFO first (it holds the dongle)"}), 409
        if receiver.status != "running":
            return jsonify({"error": f"receiver is not running ({receiver.status})"}), 409
        err = receiver.scan.start(memories.load(), opts, receiver, session=scan_session(opts))
        if err:
            return jsonify({"error": err}), 400
        scan_prune()
    elif action == "clear":
        sid = scan_session(new=True)
        receiver.scan.command("session", session=sid)
        return jsonify({"ok": True, "session_id": sid})
    elif action in ("lock", "unlock") and body.get("id") is not None:
        receiver.scan.command(action, id=str(body["id"]))
    elif action in ("stop", "pause", "resume", "skip", "lockout", "unlock"):
        receiver.scan.command(action)
    elif action == "step":
        receiver.scan.command("step", dir=1 if int(body.get("dir", 1)) >= 0 else -1)
    elif action != "opts":
        return jsonify({"error": "unknown scan action"}), 400
    return jsonify({"ok": True})


def _others_writing():
    """Full paths the scan and REC IQ of this VFO write now (REC / REC SQ: recorder.writing); never deleted."""
    out = set()
    if getattr(receiver.scan, "rec_wav", None) is not None and getattr(receiver.scan, "rec_path", ""):
        out.add(receiver.scan.rec_path)
    if iq_recorder.out is not None and iq_recorder.path:
        out.add(iq_recorder.path)
    return out


@app.route("/api/recordings", methods=["GET"])
def api_recordings():
    """One folder of the recordings tree (RECORDINGS tab): ?dir=YYYY/MM/DD[/iq] ("" = the root) → its subfolders
    (count and size of the recordings in them) and its recordings (REC, REC SQ, SCAN, DAB, IQ)."""
    try:
        return jsonify(recorder.list_dir(request.args.get("dir", ""), _others_writing()))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/recordings/file", methods=["GET"])
def api_recording_file():
    """One recording, ?path=YYYY/MM/DD/<name>; Range requests work, so the browser can seek while playing."""
    try:
        path = recorder.resolve(request.args.get("path", ""))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not os.path.isfile(path) or not path.lower().endswith(recorder_mod.AUDIO_EXT):
        return jsonify({"error": "No such recording"}), 404
    return send_from_directory(os.path.dirname(path), os.path.basename(path), conditional=True,
                               mimetype="audio/wav" if path.lower().endswith(".wav") else "audio/mpeg",
                               as_attachment=request.args.get("dl") == "1")


@app.route("/api/recordings/delete", methods=["POST"])
def api_recordings_delete():
    """{"paths": [relative paths of files and folders]} → deleted (folders with all inside; files being written stay)."""
    body = request.get_json(force=True, silent=True) or {}
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        return jsonify({"error": "paths must be a list of paths"}), 400
    try:
        return jsonify(recorder.delete_paths(paths, _others_writing()))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/api/recordings/star", methods=["POST"])
def api_recordings_star():
    """{"path": relative path of a recording, "on": true / false} → stars it (★ in RECORDINGS) or not."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        recorder.set_star(str(body.get("path", "")), bool(body.get("on")))
    except (ValueError, OSError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True})


@app.route("/api/recording_folder", methods=["GET", "POST"])
def api_recording_folder():
    """Folder of the recordings (SETTINGS › GENERAL › RECORDINGS), shared by all VFOs: {"folder", "custom", "default"};
    POST {"folder": "<full path>"} sets it, "" = the default data\\recordings. Files being written finish in the old folder."""
    if request.method == "POST":
        if not same_host(request):
            return jsonify({"error": "the folder can be changed only from this RADIMCOM page"}), 403
        body = request.get_json(force=True, silent=True) or {}
        folder = body.get("folder", "")
        if not isinstance(folder, str):
            return jsonify({"error": "folder must be text"}), 400
        try:
            return jsonify(recorder_mod.save_folder(folder))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except OSError as e:
            return jsonify({"error": f"cannot save: {e}"}), 500
    return jsonify(recorder_mod.settings())


@app.route("/api/memory_groups", methods=["GET"])
def api_memory_groups():
    return jsonify(memories.groups())


@app.route("/api/memory_groups", methods=["POST"])
def api_memory_group_action():
    """Group editor: {"action": "add" | "note" | "rename" | "copy" | "delete" | "merge", ...}; returns
    {"groups", "memories"} after the change."""
    try:
        gs = memories.group_action(request.get_json(force=True, silent=True) or {})
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"groups": gs, "memories": memories.load()})


@app.route("/api/memories/preview", methods=["POST"])
def api_memory_preview():
    """Reads memories for the import list without saving them: {"format": "auto", "text", "filename"} (any format
    of memories.FORMATS, recognised by its content), {"format": "sdrsharp", "path"} (SDR# folder or
    frequencies.xml), {"format": "sdrsharp_xml", "text"}, {"format": "json", "data"} or {"format": "csv", "text"}.
    Returns {"entries", "groups", "files", "format"}; see memories.preview."""
    b = request.get_json(force=True, silent=True) or {}
    fmt, gs, files = b.get("format"), [], []
    fmt_name = {"sdrsharp": "SDR#", "sdrsharp_xml": "SDR# frequencies.xml", "json": "RADIMCOM JSON",
                "csv": "RADIMCOM CSV"}.get(fmt, "")
    try:
        if fmt == "auto":
            fmt_name, raw, gs = memories.parse_any(str(b.get("text", "")), str(b.get("filename", "")))
        elif fmt == "sdrsharp":
            files = memories.sdrsharp_files(b.get("path", ""))
            raw = [e for f in files for e in memories.parse_sdrsharp_xml(f)]
        elif fmt == "sdrsharp_xml":
            raw = memories.parse_sdrsharp_xml(str(b.get("text", "")))
        elif fmt == "json":
            raw, gs = memories.parse_json(b.get("data"))
        elif fmt == "csv":
            raw = memories.parse_csv(str(b.get("text", "")))
        else:
            raise ValueError("unknown format")
    except (OSError, ValueError, TypeError, memories.ET.ParseError) as e:
        return jsonify({"error": str(e) or "cannot read the file"}), 400
    return jsonify({"entries": memories.preview(raw, CHANNEL_HZ), "groups": gs, "files": files, "format": fmt_name})


@app.route("/api/memories/import_entries", methods=["POST"])
def api_memory_import_entries():
    """Adds the chosen entries of the import list: {"entries": [...], "groups": [{"name", "note"}]}.
    All or nothing; returns {"added": [...]}."""
    b = request.get_json(force=True, silent=True) or {}
    try:
        added = memories.import_entries(b.get("entries"), CHANNEL_HZ, b.get("groups") or [])
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"added": added})


@app.route("/api/memories/import", methods=["POST"])
def api_memory_import():
    """Imports SDR# memories: {"path": SDR# folder (profile subfolders included) or one frequencies.xml}."""
    try:
        files = memories.sdrsharp_files(request.get_json(force=True).get("path", ""))
    except (ValueError, OSError) as e:
        return jsonify({"error": str(e)}), 400
    added = skipped = 0
    done, errors = [], []
    for path in files:
        try:
            a, s = memories.import_sdrsharp(path, lo_offset_hz=None)
        except (ValueError, OSError, memories.ET.ParseError) as e:
            errors.append(f"{path}: {e}")
            continue
        added, skipped = added + a, skipped + s
        done.append(path)
    if not done:
        return jsonify({"error": "; ".join(errors)}), 400
    return jsonify({"added": added, "skipped": skipped, "files": done, "errors": errors})


@app.route("/api/memories/import_json", methods=["POST"])
def api_memory_import_json():
    """Imports memories from a JSON list (the format of the MEM export)."""
    try:
        added, skipped = memories.import_json(request.get_json(force=True, silent=True), CHANNEL_HZ)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"added": added, "skipped": skipped})


@app.route("/api/memories/bulk", methods=["POST"])
def api_memory_bulk():
    """Several memories at once: {"ids": [...], "delete": true} or {"ids": [...], "changes": {"group": ..., "fav": ...}}."""
    b = request.get_json(force=True, silent=True) or {}
    ids = b.get("ids")
    if not isinstance(ids, list) or not ids:
        return jsonify({"error": "ids missing"}), 400
    if b.get("delete"):
        return jsonify({"deleted": memories.delete_many(ids)})
    try:
        changed = memories.update_many(ids, b.get("changes"), CHANNEL_HZ)
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        return jsonify({"error": str(e) or "invalid entry"}), 400
    return jsonify({"changed": changed})


@app.route("/api/memories/<mid>", methods=["PATCH"])
def api_memory_update(mid):
    try:
        m = memories.update(mid, request.get_json(force=True), CHANNEL_HZ)
    except (KeyError, TypeError, ValueError, OverflowError) as e:
        return jsonify({"error": str(e) or "invalid entry"}), 400
    if m and receiver.scan.on:
        receiver.scan.command("update", mem=m)     # SCAN / SQ / ASQ / PRIO take effect in the running scan at once
    return (jsonify(m), 200) if m else (jsonify({"error": "not found"}), 404)


@app.route("/api/memories/<mid>", methods=["DELETE"])
def api_memory_delete(mid):
    return (jsonify({"ok": True}), 200) if memories.delete(mid) else (jsonify({"error": "not found"}), 404)


def forward_to_owner(changes):
    """Chained VFO: a dongle setting (gain, ppm, sample rate…) goes to the owner VFO; None = OK, else the error."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{OWNER['port']}/api/set", data=json.dumps(changes).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=3):
            return None
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read()).get("error") or str(e)
        except ValueError:
            return str(e)
    except OSError:
        return f"VFO {OWNER['name']} (owner of the shared dongle) is not reachable"


# the decoders of the DECODERS tab: at most one runs on a VFO (switching one on switches the others off)
ONE_DECODER = ("cw", "ft8", "packet", "pocsag", "rtty", "sstv", "wefax", "wspr", "msk144", "meteor", "q65", "bpsk", "acars", "adsb", "hfdl", "vdl2", "ais",
               "sonde", "ism", "navtex", "cellscan", "gnss", "lrpt", "tetra")
# NC noise canceller: another VFO's antenna as the noise reference (noisecancel.py)
nc_session = receiver.nc = noisecancel.Session(receiver, VFO, ALL_VFOS, cfg, save_config_later, ONE_DECODER + ("dab",))


@app.route("/api/set", methods=["POST"])
def api_set():
    body = request.get_json(force=True)
    if find_me.locked() and {"gain", "smart_agc", "rtl_agc", "sagc"} & body.keys():
        return jsonify({"error": "FIND_ME is measuring with a fixed gain: STOP it first (ROTOR CONTROL)"}), 409
    changes = {}
    turned_on = {k for k in ONE_DECODER if body.get(k) is True}
    if body.get("hfdl_band") is not None:
        turned_on.add("hfdl")                 # a band of HFDL switches HFDL on
    if body.get("ais_center"):
        turned_on.add("ais")
    if turned_on:
        now = state()
        for k in ONE_DECODER:
            if k not in turned_on and now.get(k):
                body[k] = False               # only one decoder: the one running goes off
    try:
        for k in ("tune_hz", "center_hz", "lo_offset_hz", "view_hz"):
            if k in body:
                changes[k] = float(body[k])
        if not 0 <= changes.get("lo_offset_hz", 0) <= 1e9:
            raise ValueError("upconverter LO must be 0 to 1000 MHz")
        if "upconv" in body:
            if body["upconv"] not in UPCONV_MODES:
                raise ValueError("unknown upconverter mode")
            changes["upconv"] = body["upconv"]
        if (OWNER or receiver.player is not None) and "tune_hz" in changes:
            # chained VFO / IQ PLAYER: any frequency is accepted; outside the owner's band (the file's) it is silent and shows OOR
            if changes["tune_hz"] < 0:
                raise ValueError("frequency out of range")
        elif "tune_hz" in changes or "upconv" in changes:
            # HF below the tuner's lower limit (R820T 24 MHz, RTL-SDR Blog V4 0.5 MHz, LimeSDR Mini 10 MHz, Airspy R2 24 MHz) can only be received
            # through an upconverter; upper limit R820T 1766 MHz, LimeSDR Mini 3500 MHz, Airspy R2 1750 MHz.
            tune = changes.get("tune_hz", cfg["tune_hz"])
            mode = changes.get("upconv", cfg.get("upconv", "auto"))
            lo = 0.0 if mode == "off" or (mode == "auto" and tune >= UPCONV_MAX_HZ) else cfg.get("lo_offset_hz", 0)
            tmin, tmax = receiver.tuner_min, receiver.tuner_max
            if "max_hz" in cfg and tune > cfg["max_hz"]:
                raise ValueError(f"this VFO tunes only up to {cfg['max_hz'] / 1e6:g} MHz")
            if tune < 0 or (lo == 0 and tune < tmin) or tune + lo > tmax:
                raise ValueError("frequency out of range" if lo or tune >= tmin
                                 else f"below {tmin / 1e6:g} MHz an upconverter is needed (enable it in SET)")
        if "device" in body:
            changes["device"] = int(body["device"])
        if "mode" in body:
            if body["mode"] not in MODES:
                raise ValueError("unknown mode")
            changes["mode"] = body["mode"]
        if "bandwidth" in body:
            bw = float(body["bandwidth"])
            m = changes.get("mode", cfg["mode"])
            lo, hi = {"WFM": (50000, 250000), "FM": (500, 50000)}.get(m, (100, 18000))
            if not lo <= bw <= hi:
                raise ValueError(f"{m} bandwidth must be {lo:g} to {hi:g} Hz")
            changes["bandwidth"] = bw
        if "gain" in body:
            g = body["gain"]
            changes["gain"] = "auto" if g in ("auto", "", None) else float(g)
        if "stereo_on" in body:
            changes["stereo_on"] = bool(body["stereo_on"])
        if "notch" in body:
            changes["notch"] = bool(body["notch"])
        if "notch_db" in body:                     # NF card: level and response
            changes["notch_db"] = min(max(float(body["notch_db"]), NOTCH_DB_MIN), NOTCH_DB_MAX)
        if "notch_tau_s" in body:
            changes["notch_tau_s"] = min(max(float(body["notch_tau_s"]), NOTCH_TAU_MIN_S), NOTCH_TAU_MAX_S)
        if "audio_agc" in body:
            changes["audio_agc"] = bool(body["audio_agc"])
        for k in ("dyn", "dyn_lim", "dyn_exp", "dyn_exp_auto", "dyn_exp_fast", "alc_fast", "alc_link", "alc_plus", "agc_smooth", "dnr", "nb", "nb_wf", "sam", "hum",
                  "tnf", "tnf_clear", "apf", "bin"):
            if k in body:
                changes[k] = bool(body[k])
        if "dnr_algo" in body:
            if body["dnr_algo"] not in nrx.ALGOS:
                return jsonify({"error": "dnr_algo must be " + ", ".join(nrx.ALGOS)}), 400
            changes["dnr_algo"] = body["dnr_algo"]
        if "tnf_click" in body:                    # TNF: Shift+click in the spectrum (Hz)
            changes["tnf_click"] = float(body["tnf_click"])
        changes.update(multiwatch.parse(body))     # MULTIWATCH: Ctrl+click, MW key, mute / solo (multiwatch.py)
        if "tnf_width" in body:
            changes["tnf_width"] = min(max(float(body["tnf_width"]), audiofx.TNF_WIDTH_MIN_HZ), audiofx.TNF_WIDTH_MAX_HZ)
        if "apf_width" in body:
            if int(body["apf_width"]) not in audiofx.APF_WIDTHS:
                return jsonify({"error": "apf_width must be " + ", ".join(map(str, audiofx.APF_WIDTHS))}), 400
            changes["apf_width"] = int(body["apf_width"])
        if "hum_base" in body:
            if body["hum_base"] not in HUM_BASES:
                return jsonify({"error": "hum_base must be 50 or 60"}), 400
            changes["hum_base"] = int(body["hum_base"])
        if "hum_width" in body:
            changes["hum_width"] = min(max(float(body["hum_width"]), HUM_WIDTH_MIN_HZ), HUM_WIDTH_MAX_HZ)
        if "sam_sb" in body:
            if body["sam_sb"] not in SAM_SIDEBANDS:
                return jsonify({"error": "sam_sb must be " + ", ".join(SAM_SIDEBANDS)}), 400
            changes["sam_sb"] = body["sam_sb"]
        if "nb_level" in body:
            changes["nb_level"] = int(min(max(round(float(body["nb_level"])), NB_LEVEL_MIN), NB_LEVEL_MAX))
        if "nb_width_us" in body:
            changes["nb_width_us"] = min(max(float(body["nb_width_us"]), NB_WIDTH_MIN_US), NB_WIDTH_MAX_US)
        if "dnr_level" in body:
            changes["dnr_level"] = int(min(max(round(float(body["dnr_level"])), DNR_LEVEL_MIN), DNR_LEVEL_MAX))
        if "dyn_exp_db" in body:
            changes["dyn_exp_db"] = min(max(float(body["dyn_exp_db"]), EXP_DEPTH_MIN_DB), EXP_DEPTH_MAX_DB)
        if "dyn_exp_sens" in body:
            changes["dyn_exp_sens"] = min(max(float(body["dyn_exp_sens"]), EXP_SENS_MIN), EXP_SENS_MAX)
        for key, lo, hi in (("alc_hang_ms", ALC_HANG_MIN_MS, ALC_HANG_MAX_MS), ("alc_fast_hang_ms", ALC_HANG_MIN_MS, ALC_HANG_MAX_MS),
                            ("alc_decay_ms", ALC_DECAY_MIN_MS, ALC_DECAY_MAX_MS), ("alc_fast_decay_ms", ALC_DECAY_MIN_MS, ALC_DECAY_MAX_MS)):
            if key in body:
                changes[key] = min(max(float(body[key]), lo), hi)
        if "dyn_exp_hold_ms" in body:
            changes["dyn_exp_hold_ms"] = min(max(float(body["dyn_exp_hold_ms"]), EXP_HOLD_MIN_MS), EXP_HOLD_MAX_MS)
        if "afi" in body:
            changes["afi"] = bool(body["afi"])
        if "autotune" in body:
            changes["autotune"] = bool(body["autotune"])
        if body.get("autotune_go"):
            changes["autotune_go"] = True
            if body.get("autotune_from") is not None:     # wheel / drag: the frequency the gesture started from (autotune.py)
                changes["autotune_from"] = float(body["autotune_from"])
        if "auto_sql" in body:
            changes["auto_sql"] = bool(body["auto_sql"])
        if "auto_sql_db" in body:
            changes["auto_sql_db"] = min(max(float(body["auto_sql_db"]), ASQ_MIN_DB), ASQ_MAX_DB)
        for key in ("ctcss", "dcs", "tsq_tx"):    # TSQ-C / TSQ-D keys (the receiver keeps only one of them on), TX only
            if key in body:
                changes[key] = bool(body[key])
        if "ctcss_hz" in body:
            changes["ctcss_hz"] = norm_ctcss(body["ctcss_hz"])
        if "dcs_code" in body:
            changes["dcs_code"] = norm_dcs(body["dcs_code"])
        if "afi_hz" in body:
            hz = float(body["afi_hz"])
            if not AFI_MIN_HZ <= hz <= AFI_MAX_HZ:
                raise ValueError(f"AFI frequency must be {AFI_MIN_HZ:g} to {AFI_MAX_HZ:g} Hz")
            changes["afi_hz"] = hz
        for key, lo, hi in (("lpf", LPF_MIN_HZ, LPF_MAX_HZ), ("hpf", HPF_MIN_HZ, HPF_MAX_HZ)):
            if key in body:
                changes[key] = bool(body[key])
            if key + "_hz" in body:
                hz = float(body[key + "_hz"])
                if not lo <= hz <= hi:
                    raise ValueError(f"{key.upper()} frequency must be {lo:g} to {hi:g} Hz")
                changes[key + "_hz"] = hz
        if "rtl_agc" in body:
            changes["rtl_agc"] = bool(body["rtl_agc"])
        if "smart_agc" in body:
            changes["smart_agc"] = bool(body["smart_agc"])
        if "sagc" in body:
            # AGC+ settings: given ones are checked and merged into the current ones; null = all by default
            new = {} if body["sagc"] is None else sagc_params(cfg)
            for k, v in (body["sagc"] or {}).items():
                if k not in SAGC_PARAMS:
                    raise ValueError(f"unknown AGC+ setting {k}")
                _d, lo, hi = SAGC_PARAMS[k]
                if not lo <= float(v) <= hi:
                    raise ValueError(f"AGC+ {k} must be {lo:g} to {hi:g}")
                new[k] = float(v)
            changes["sagc"] = new
        if "dc_remove" in body:
            changes["dc_remove"] = bool(body["dc_remove"])
        if "wf_comp" in body:                      # WF GAIN COMP (wfcomp.py)
            changes["wf_comp"] = bool(body["wf_comp"])
        if "dc_hz" in body:
            hz = int(body["dc_hz"])
            if not 0 <= hz <= 1000:
                raise ValueError("DC peak width must be 0 to 1000 Hz")
            changes["dc_hz"] = hz
        if "dc_db" in body:
            db = int(body["dc_db"])
            if not 0 <= db <= 60:
                raise ValueError("DC peak suppression must be 0 to 60 dB")
            changes["dc_db"] = db
        if "spur_on" in body:
            changes["spur_on"] = bool(body["spur_on"])
        if "spur_hz" in body:
            hz = int(body["spur_hz"])
            if not 100 <= hz <= 10000:
                raise ValueError("Spur width must be 100 to 10000 Hz")
            changes["spur_hz"] = hz
        if "spur_edge" in body:
            hz = int(body["spur_edge"])
            if not 0 <= hz <= 3000:
                raise ValueError("Spur edge must be 0 to 3000 Hz")
            changes["spur_edge"] = hz
        if "spur_shift" in body:
            hz = int(body["spur_shift"])
            if not -1000 <= hz <= 1000:
                raise ValueError("Spur shift must be -1000 to 1000 Hz")
            changes["spur_shift"] = hz
        if "spur_db" in body:
            db = int(body["spur_db"])
            if not 0 <= db <= 60:
                raise ValueError("Spur suppression must be 0 to 60 dB")
            changes["spur_db"] = db
        for key in ("spur_learn", "spur_clear"):
            if body.get(key):
                changes[key] = True
        if "ppm" in body:
            changes["ppm"] = int(body["ppm"])
        if "spy_full_iq" in body:             # SpyServer FULL IQ (off = narrow I/Q + the FFT of the server)
            if (dab.enabled or vdl2.enabled) and not body["spy_full_iq"]:
                raise ValueError(f"{'DAB' if dab.enabled else 'VDL2'} needs FULL IQ (the whole band): switch it off first")
            changes["spy_full_iq"] = bool(body["spy_full_iq"])
        if "spy_bits" in body:                # SpyServer sample bit depth: 8 or 16
            changes["spy_bits"] = 8 if int(body["spy_bits"]) == 8 else 16
        if "zoom" in body:
            z = float(body["zoom"])               # any zoom from 1× to the last preset (the wheel zooms smoothly)
            if not ZOOMS[0] <= z <= ZOOMS[-1]:
                raise ValueError("unsupported zoom")
            changes["zoom"] = int(z) if z == int(z) else round(z, 3)
        if "net_pause" in body:
            changes["net_pause"] = bool(body["net_pause"])   # SpyServer: disconnect / connect (network icon)
        if "bias_tee" in body:
            changes["bias_tee"] = bool(body["bias_tee"])
        if "squelch" in body:
            changes["squelch"] = min(max(float(body["squelch"]), SQUELCH_OFF), 0.0)
            if body.get("squelch_mode") in MODES:
                changes["squelch_mode"] = body["squelch_mode"]
        if body.get("reset"):
            changes["reset"] = True
        if "sample_rate" in body:
            sr = int(body["sample_rate"])
            if sr not in SAMPLE_RATES:
                raise ValueError("unsupported sample rate")
            changes["sample_rate"] = sr
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e)}), 400
    if "antenna" in body:
        aid = str(body["antenna"] or "")
        if aid and not antennas.get(aid):
            return jsonify({"error": "unknown antenna (SETTINGS › GENERAL › ANTENNAS)"}), 400
        cfg["antenna"] = aid
        save_config_later()
        hub.event("status", state())
    if "ft8_proto" in body:                          # FT8 | LQ8: what the FT8 decoder receives and FT8 TX sends
        try:
            changed = ft8.set_proto(str(body["ft8_proto"]))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        if changed:
            cfg["ft8_proto"] = ft8.proto
            ft8_station.mode_changed()
            save_config_later()
            hub.event("ft8clear", {})
            hub.event("status", state())
    if "ft8" in body:
        cfg["ft8"] = bool(body["ft8"])
        ft8.set_enabled(cfg["ft8"])
        save_config_later()
        hub.event("status", state())
    if "wspr" in body:
        wspr_dec.set_enabled(bool(body["wspr"]))
        cfg["wspr"] = wspr_dec.enabled
        save_config_later()
        hub.event("status", state())
    if q65_dec.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if bpsk_dec.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if cell_scan.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if lrpt_rx.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if tetra_dec.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if gnss_rx.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if navtex_dec.apply(body, cfg):
        save_config_later()
        hub.event("status", state())
    if "msk144" in body:
        msk_dec.set_enabled(bool(body["msk144"]))
        cfg["msk144"] = msk_dec.enabled
        save_config_later()
        hub.event("status", state())
    if "meteor" in body:
        meteors.set_enabled(bool(body["meteor"]))
        cfg["meteor"] = meteors.enabled
        save_config_later()
        hub.event("status", state())
    if "wefax" in body:
        cfg["wefax"] = bool(body["wefax"])
        wefax.set_enabled(cfg["wefax"])
        save_config_later()
        hub.event("status", state())
    if "cw" in body:
        cfg["cw"] = bool(body["cw"])
        cw.set_enabled(cfg["cw"])
        save_config_later()
        hub.event("status", state())
    if isinstance(body.get("log"), dict):
        cur = dict(cfg.get("logs", {}))
        for k, v in body["log"].items():
            if k in LOG_KEYS:
                cur[k] = bool(v)
                if not v and k in ("cw", "rtty"):
                    logs[k].flush()          # write out the unfinished line
        cfg["logs"] = cur
        acars.log_on = log_on("acars")
        save_config_later()
        hub.event("status", state())
    if "rtty" in body:
        cfg["rtty"] = bool(body["rtty"])
        rtty.set_enabled(cfg["rtty"])
        save_config_later()
        hub.event("status", state())
    if "packet" in body:
        cfg["packet"] = bool(body["packet"])
        packet.set_enabled(cfg["packet"])
        save_config_later()
        hub.event("status", state())
    if "pocsag" in body:
        cfg["pocsag"] = bool(body["pocsag"])
        pocsag.set_enabled(cfg["pocsag"])
        save_config_later()
        hub.event("status", state())
    on_iq = {d for k, d in IQ_ONE.items() if body.get(k)}
    if len(on_iq) == 1 and iq_only(next(iter(on_iq)), changes):   # one decoder on the IQ: the one switched on stays
        save_config_later()
        hub.event("status", state())
    if "sonde" in body:
        cfg["sonde"] = bool(body["sonde"])
        sonde.set_enabled(cfg["sonde"])
        save_config_later()
        hub.event("status", state())
    if "sonde_multi" in body:
        cfg["sonde_multi"] = bool(body["sonde_multi"])
        sonde.set_multi(cfg["sonde_multi"])
        save_config_later()
        hub.event("status", state())
    if "sonde_types" in body:
        t = body["sonde_types"]
        cfg["sonde_types"] = [str(x) for x in t] if isinstance(t, list) else None
        sonde.set_types(cfg["sonde_types"])
        save_config_later()
    if "tx_enabled" in body:
        if not tx_capable():
            return jsonify({"error": "this VFO cannot transmit"}), 400
        if body["tx_enabled"] and not body.get("tx_ack"):
            return jsonify({"error": "TX can be enabled only after accepting the TX disclaimer"}), 400
        cfg["tx_enabled"] = bool(body["tx_enabled"])
        if cfg["tx_enabled"]:
            cfg["tx_ack_at"] = time.strftime("%Y-%m-%d %H:%M:%S")   # when the operator accepted the disclaimer
        if not cfg["tx_enabled"]:
            with tx_lock:
                tx_off("TX disabled")
        save_config_later()
        hub.event("status", state())
    if "sstv" in body:
        cfg["sstv"] = bool(body["sstv"])
        sstv.set_enabled(cfg["sstv"])
        save_config_later()
        hub.event("status", state())
    if any(body.get(k) for k in ("acars", "vdl2", "dab", "ism", "hfdl", "hfdl_band", "ais", "ais_center")) and adsb.enabled:
        set_adsb(False, changes)               # those take the dongle away from 1090 MHz
        save_config_later()
        hub.event("status", state())
    if body.get("acars") or body.get("vdl2"):
        set_dab(False, changes)                # the dongle cannot be at 131/136 MHz and in Band III at once
        set_ism(False, changes)                # nor at 433 / 868 MHz
    if "acars" in body:
        cfg["acars"] = bool(body["acars"])
        if cfg["acars"]:
            set_vdl2(False, changes)          # one link at a time: the dongle is either at 131.x or 136.x
        acars.set_enabled(cfg["acars"])
        sync_cpdlc()
        save_config_later()
        hub.event("status", state())
    if "vdl2" in body:
        set_vdl2(bool(body["vdl2"]), changes)
        sync_cpdlc()
        save_config_later()
        hub.event("status", state())
    if "vdl2_region" in body:
        if body["vdl2_region"] not in VDL2_REGIONS:
            return jsonify({"error": "vdl2_region must be one of " + ", ".join(VDL2_REGIONS)}), 400
        vdl2.set_region(body["vdl2_region"])
        cfg["vdl2_region"] = vdl2.region
        save_config_later()
        hub.event("status", state())
    if "dab_sid" in body:
        sid = body["dab_sid"]
        if sid is not None and not re.fullmatch(r"0x[0-9a-fA-F]{1,8}", str(sid)):
            return jsonify({"error": "unknown DAB station"}), 400
        cfg["dab_sids"] = dict(cfg.get("dab_sids") or {}, **{dab.channel: sid})    # last station of each channel, None = stopped
        save_config_later()
        hub.event("status", state())
    if body.get("dab"):
        set_ism(False, changes)
    if "dab" in body or "dab_channel" in body:
        ch = body.get("dab_channel")
        if ch is not None and ch not in CHANNEL_HZ:
            return jsonify({"error": "unknown DAB channel"}), 400
        set_dab(bool(body.get("dab", dab.enabled)), changes, ch)
        if ch:
            cfg["dab_channel"] = ch
        save_config_later()
        hub.event("status", state())
    if "ism_hz" in body:
        if body["ism_hz"] not in ISM_FREQS:
            return jsonify({"error": "unknown ISM frequency"}), 400
        cfg["ism_hz"] = body["ism_hz"]
        if ism.enabled:
            changes.update(center_hz=float(body["ism_hz"]), tune_hz=float(body["ism_hz"]))
    if "ism" in body:
        set_ism(bool(body["ism"]), changes)
    if "ism_raw" in body:
        cfg["ism_raw"] = bool(body["ism_raw"])
        ism.set_raw(cfg["ism_raw"])
    if "ism" in body or "ism_hz" in body or "ism_raw" in body:
        save_config_later()
        hub.event("status", state())
    if any(body.get(k) for k in ("acars", "vdl2", "dab", "ism", "ais")) and hfdl.enabled:
        set_hfdl(False)                       # those take the dongle to VHF / UHF: no HFDL channel there
        save_config_later()
        hub.event("status", state())
    if any(body.get(k) for k in ("vdl2", "dab", "ism", "hfdl")) and ais.enabled:
        set_ais(False)                        # those move the dongle away from 162 MHz
        save_config_later()
        hub.event("status", state())
    if "hfdl_band" in body:
        try:
            band = hfdl_mod.BANDS[int(body["hfdl_band"])]
        except (TypeError, ValueError, IndexError):
            return jsonify({"error": "unknown HFDL band"}), 400
        set_vdl2(False, changes)
        set_dab(False, changes)
        set_ism(False, changes)
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        sync_cpdlc()
        changes.update(center_hz=float(band["center"]), tune_hz=float(band["center"]), mode="USB")   # the audio is muted: the whole band is decoded
        if "hfdl" not in body:
            set_hfdl(True)
        save_config_later()
        hub.event("status", state())
    if "hfdl" in body:
        set_hfdl(body["hfdl"])
        save_config_later()
        hub.event("status", state())
    if body.get("ais_center"):
        set_vdl2(False, changes)
        set_dab(False, changes)
        set_ism(False, changes)
        if cfg.get("acars"):
            cfg["acars"] = False
            acars.set_enabled(False)
        sync_cpdlc()
        set_hfdl(False)
        changes.update(center_hz=float(ais_mod.CENTER_HZ), tune_hz=float(ais_mod.CENTER_HZ), mode="FM")   # between the channels: both are decoded
        if "ais" not in body:
            set_ais(True)
        save_config_later()
        hub.event("status", state())
    if "ais" in body:
        set_ais(body["ais"])
        save_config_later()
        hub.event("status", state())
    if "adsb" in body:
        set_adsb(body["adsb"], changes)
        save_config_later()
        hub.event("status", state())
    try:
        if "rec" in body:
            recorder.set("cont", bool(body["rec"]))
        if "rec_sq" in body:
            recorder.set("squelch", bool(body["rec_sq"]))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if "rec_iq" in body:
        iq_recorder.set(bool(body["rec_iq"]))
    if any(k in body for k in ("nc", "nc_ref", "nc_deep", "nc_deep_khz", "nc_deep_db", "nc_ref_gain", "nc_deep_auto")):   # NC
        err = nc_session.set(body.get("nc"), body.get("nc_ref"), body.get("nc_deep"), body.get("nc_deep_khz"),
                             body.get("nc_deep_db"), body.get("nc_ref_gain"), body.get("nc_deep_auto"))
        if err:
            hub.event("status", state())                    # the key on the page goes back
            return jsonify({"error": err}), 400
        hub.event("status", state())
    if body.get("iq_share") and receiver.iq_server is None and VFO:   # this VFO lent as the NC reference of another
        import iqshare
        receiver.iq_server = iqshare.IqServer(iqshare.iq_port(VFO))
    if "retro" in body or "retro_s" in body:
        retro.set(on=bool(body["retro"]) if "retro" in body else None,
                  seconds=body.get("retro_s"))
        cfg["retro"], cfg["retro_s"] = retro.on, retro.seconds
        save_config_later()
        hub.event("status", state())
    if "rec" in body or "rec_sq" in body or "rec_iq" in body:
        cfg["rec"], cfg["rec_sq"] = recorder.tracks["cont"].on, recorder.tracks["squelch"].on
        cfg["rec_iq"] = iq_recorder.on
        save_config_later()
        hub.event("status", state())
    if "tune_hz" in changes and changes["tune_hz"] != cfg.get("tune_hz"):
        with tx_lock:
            tx_off("retuned")      # TX stays on the frequency it started on; retuning ends it (new PTT = band check again)
    if OWNER:
        forward = {k: changes.pop(k) for k in DONGLE_KEYS if k in changes}
        for k in ("center_hz", "lo_offset_hz", "upconv", "device"):
            changes.pop(k, None)     # the owner VFO decides where the dongle is
        if forward:
            err = forward_to_owner(forward)
            if err:
                return jsonify({"error": err}), 502
    if changes.get("mode") == DSD_MODE:
        with tx_lock:
            tx_off("DSD mode")     # receive only
    if receiver.scan.on and not receiver.scan.paused and ("tune_hz" in changes or "mode" in changes):
        receiver.scan.command("pause", why="tuned by hand")   # tuning by hand holds the scan (START continues)
    receiver.update(changes)
    if receiver.spy_server and ("tune_hz" in changes or "center_hz" in changes):
        receiver.spy_server.owner_tuned()      # a member of the community over its time limit makes room (spyshare.py)
    if "mode" in changes:
        sync_dsd(changes["mode"])
    if set(changes) - {"reset"}:
        save_config_later()
    return jsonify({"ok": True})


# ---------- antenna rotor (rotor.py), satellite tracking (satplan.py) and Doppler correction (sattrack.py) ----------

def rotor_set_freq(hz):
    """Frequency from the Doppler correction: goes the same way as tuning on the page. None = OK, else the error."""
    with app.test_client() as c:
        res = c.post("/api/set", json={"tune_hz": hz})
    return None if res.status_code == 200 else (res.get_json() or {}).get("error", "refused")


def rotor_set_mode(mode):
    with app.test_client() as c:
        res = c.post("/api/set", json={"mode": mode})
    return None if res.status_code == 200 else (res.get_json() or {}).get("error", "refused")


# One rotor for the whole station (SETTINGS › GENERAL › ROTOR), not tied to a VFO: its settings are in data\rotor.json
# and its serial port is held by one process, the first VFO of vfos.json (or the receiver without vfos.json).
# The page sends all rotor commands and the rotor tracking of the satellites there (/api/vfos: "rotor": true).
ROTOR_PATH = data("rotor.json")
ROTOR_HERE = not VFO or VFO["name"] == ALL_VFOS[0]["name"]
ROTOR_HOST = None if ROTOR_HERE else ALL_VFOS[0]["name"]
if not VFO:
    rotor_module.migrate(ROTOR_PATH, [CONFIG_PATH])    # standalone receiver; with VFOs the launcher does it
cfg.pop("rotor", None)                                  # kept in the VFO config up to 0.114beta1
rotor_cfg = rotor_module.load_settings(ROTOR_PATH)
rotor_save_lock = threading.Lock()
rotor_save_timer = None


def save_rotor_later():
    """Saves data\\rotor.json with a delay (the K3NG azimuth changes while the rotor turns)."""
    global rotor_save_timer

    def save():
        with rotor_save_lock:
            try:
                rotor_module.save_settings(ROTOR_PATH, rotor_cfg)
            except OSError as e:
                print(f"Rotor: settings not saved: {e}")

    if rotor_save_timer:
        rotor_save_timer.cancel()
    rotor_save_timer = threading.Timer(1.0, save)
    rotor_save_timer.daemon = True
    rotor_save_timer.start()


def rotor_elsewhere():
    """This VFO does not hold the rotor: the error answer of its rotor endpoints."""
    return jsonify({"error": f"the rotor is run by VFO {ROTOR_HOST}", "host": ROTOR_HOST}), 409


rotor_link = rotor_module.RotorLink()
doppler = sattrack.Doppler(rotor_set_freq, lambda: cfg["tune_hz"], lambda: cfg["mode"], rotor_set_mode) if sattrack else None
sat_tracker = satplan.Tracker(rotor_link.rotor, linked=lambda: rotor_module.links_of(rotor_cfg)["sat"]) if sattrack else None


def rotor_raw_moved(raw):
    """Saves the K3NG azimuth (0-450): after a restart it tells 0-90 from 360-450."""
    rotor_cfg["k3ng_az"] = raw
    save_rotor_later()


rotor_link.rotor.on_raw = rotor_raw_moved


def start_rotor():
    r = rotor_cfg
    cal = r.get("az_cal") or [0.0, rotor_module.K3NG_SPAN]
    rotor_link.rotor.set_cal(*cal)
    rotor_link.rotor.set_el_off(r.get("el_off") or 0.0)
    if rotor_link.rotor.raw is None and r.get("k3ng_az") is not None:
        rotor_link.rotor.raw_hint = float(r["k3ng_az"])
    return rotor_link.start(r.get("port", ""), r.get("usb_serial", ""))


def rotor_info():
    """Rotor state with what the SAT window shows of the satellite tracking: where the satellite is (aim)
    and the time to its next AOS or LOS (next_pass)."""
    info = rotor_link.info()
    info["links"] = rotor_module.links_of(rotor_cfg)      # RCTRL › CONNECTION
    info["sat_on"] = bool(sat_tracker is not None and sat_tracker.on)
    info["aim"], info["next_pass"] = None, None
    if sat_tracker is not None and sat_tracker.on:
        t = sat_tracker.info()
        now, p = time.time(), t["pass"]
        if t["now"].get("sat_az") is not None and t["now"].get("sat_el", -1) >= 0:
            info["aim"] = [t["now"]["sat_az"], t["now"]["sat_el"]]
        if p:
            event, at = ("AOS", p["aos"]) if now < p["aos"] else ("LOS", p["los"])
            if at > now:
                info["next_pass"] = {"sat": t["name"], "event": event, "seconds": round(at - now)}
    return info


@app.route("/api/rotor", methods=["GET"])
def api_rotor():
    if not ROTOR_HERE:
        return rotor_elsewhere()
    info = rotor_info()
    if request.args.get("ports"):
        try:
            info["ports"] = rotor_module.list_ports()
        except ImportError:
            info["error"] = "pyserial is not installed: run upgrade.bat"
    return jsonify(info)


@app.route("/api/rotor", methods=["POST"])
def api_rotor_cmd():
    if not same_host(request):
        return jsonify({"error": "rotor commands are accepted only from this RADIMCOM page"}), 403
    if not ROTOR_HERE:
        return rotor_elsewhere()
    body = request.get_json(force=True)
    rotor = rotor_link.rotor
    if body.get("stop"):
        rotor.stop_control()
    if body.get("reset"):
        rotor.reset_fault()
    if "az_cal" in body:
        try:
            az0, az450 = (float(v) for v in body["az_cal"])
        except (TypeError, ValueError):
            return jsonify({"error": "calibration: two numbers, true azimuth at K3NG 0 and at K3NG 450"}), 400
        if not rotor_module.cal_ok(az0, az450):
            return jsonify({"error": "calibration: azimuth at K3NG 0 from -180 to 360, at 450 between 400 and 500 more"}), 400
        rotor_cfg["az_cal"] = [az0, az450]
        save_rotor_later()
        rotor.set_cal(az0, az450)
    if "el_off" in body:
        try:
            el_off = float(body["el_off"])
        except (TypeError, ValueError):
            return jsonify({"error": "elevation offset: a number of degrees"}), 400
        if not -30 <= el_off <= 30:
            return jsonify({"error": "elevation offset: from -30 to 30 degrees"}), 400
        rotor_cfg["el_off"] = el_off
        save_rotor_later()
        rotor.set_el_off(el_off)
    if body.get("start") and not rotor.running:
        body["enabled"] = True     # rotor control also turns the link on, with the port saved in SET
    if "enabled" in body:
        saved = dict(rotor_cfg, enabled=bool(body["enabled"]))
        for k in ("port", "usb_serial"):
            if k in body:
                saved[k] = str(body[k])
        if saved["enabled"] and not (saved.get("port") or saved.get("usb_serial")):
            return jsonify({"error": "choose the serial port in SETTINGS › GENERAL › ROTOR"}), 409
        rotor_cfg.clear()
        rotor_cfg.update(saved)
        save_rotor_later()
        err = start_rotor() if saved["enabled"] else rotor_link.stop()
        if err:
            return jsonify({"error": err}), 409
    if isinstance(body.get("links"), dict):
        # RCTRL › CONNECTION: which sources of the wanted AZ / EL move the rotor
        links = rotor_module.links_of(rotor_cfg)
        links.update({k: bool(v) for k, v in body["links"].items() if k in rotor_module.LINK_SOURCES})
        rotor_cfg["links"] = links
        save_rotor_later()
        if sat_tracker is not None:
            sat_tracker.relink()
    if body.get("start"):
        err = rotor.start_control()
        if err:
            return jsonify({"error": err}), 409
    if "goto" in body:
        src = body.get("source")
        if src in rotor_module.LINK_SOURCES and not rotor_module.links_of(rotor_cfg)[src]:
            return jsonify({"error": f"{rotor_module.LINK_NAMES[src]} is disconnected from the rotor (RCTRL › CONNECTION)"}), 409
        try:
            az, el = (float(v) for v in body["goto"])
        except (TypeError, ValueError):
            return jsonify({"error": "azimuth and elevation must be numbers"}), 400
        if not (0 <= az <= 360 and 0 <= el <= rotor_module.MAX_EL_DEG):
            return jsonify({"error": "azimuth must be 0 to 360, elevation 0 to 180"}), 400
        err = rotor.goto(az, el)
        if err:
            return jsonify({"error": err}), 409
    return jsonify(rotor_info())


@app.route("/api/mpx")
def api_mpx():
    """WFM: spectrum of the demodulated MPX signal (0-20 kHz, with the 19 kHz pilot); empty in other modes."""
    r = receiver.mpx_spectrum()
    return jsonify({"hz_per_bin": r[0], "db": r[1]} if r else {"hz_per_bin": 0, "db": []})


@app.route("/api/events/pause", methods=["POST"])
def api_events_pause():
    """{"cid": tab id, "paused": bool}: PAUSE / RUN of the spectrum and waterfall of one browser tab – while paused
    the server sends it no "wf" rows (they are most of the data of the event stream)."""
    body = request.get_json(force=True, silent=True) or {}
    cid, paused = str(body.get("cid", ""))[:40], bool(body.get("paused"))
    if not cid:
        return jsonify({"error": "cid missing"}), 400
    with hub.lock:
        (hub.paused.add if paused else hub.paused.discard)(cid)
        for q in hub.events:
            if getattr(q, "cid", None) == cid:
                q.skip = {"wf"} if paused else set()
    return jsonify({"paused": paused})


@app.route("/api/events")
def api_events():
    q = hub._add(hub.events, 60)
    q.cid = request.args.get("cid", "")[:40]
    # paused tab, or a map tab (?nowf=1) that draws no waterfall
    q.skip = {"wf"} if (q.cid and q.cid in hub.paused) or request.args.get("nowf") else set()

    def gen():
        try:
            yield "retry: 2000\n\n"
            yield f"event: status\ndata: {json.dumps(state())}\n\n"
            while True:
                try:
                    kind, data = q.get(timeout=15)
                    yield f"event: {kind}\ndata: {data}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
        finally:
            hub._remove(hub.events, q)

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/api/audio")
def api_audio():
    """Endless stream of 16-bit stereo PCM (L, R interleaved, little endian) at audio_rate."""
    q = hub._add(hub.audio, 12)
    cid, rate, pos = request.args.get("cid", "")[:40], receiver.state()["audio_rate"], 0   # cid: AUDIO LATENCY (audiolat.py)

    def gen():
        nonlocal pos
        try:
            while True:
                try:
                    pcm = q.get(timeout=5)
                    pos += len(pcm)
                    audiolat.sent(cid, pcm, pos, rate)
                    yield pcm
                except queue.Empty:
                    yield b""
        finally:
            hub._remove(hub.audio, q)
            audiolat.gone(cid)

    return Response(gen(), mimetype="application/octet-stream",
                    headers={"Cache-Control": "no-cache", "X-Sample-Rate": str(int(receiver.state()["audio_rate"])),
                             "X-Channels": "2"})


def exit_with_parent():
    """The VFO process ends when the launcher ends (its input is closed)."""
    sys.stdin.read()
    if save_timer and save_timer.is_alive():       # a change of the last 2 s (the frequency …) is not lost
        save_timer.cancel()
        save_timer.function()
    closer.run()
    os._exit(0)


def close_ports():
    """The TCP ports of this VFO: the next start gets them also when this process is left hanging."""
    import tlsserve
    tlsserve.close_all()
    receiver.spy_server._stop()
    if receiver.iq_server is not None:
        receiver.iq_server.sock.close()


def stop_tracking():
    """The rotor motors stop at once, not only when its port is closed at the end."""
    if doppler is not None:
        doppler.on = False
    if sat_tracker is not None:
        sat_tracker.stop()
    rotor_link.rotor.stop_control()


def stop_recordings():
    recorder.stop_all()
    iq_recorder.stop()
    gnss_rx.shutdown()
    tetra_dec.shutdown()
    lrpt_rx.shutdown()


def stop_dongle():
    if doppler is not None:
        doppler.stop()
    receiver.stop()
    if receiver.thread:                  # cancel (up to 3 s) + close of the dongle
        receiver.thread.join(4)


# A USB / serial driver may never finish a close or a read still pending at os._exit: the process then hangs in the kernel
# until a reboot and keeps what it has not closed yet. Seen 2026-12-22 (FT-897 port / dongle) and 2026-12-26 (VFO A, before
# the FT-897 step, probably the rotor port: it kept also port 8441, so the new VFO A got no request). See closedown.py.
closer = closedown.Closer([
    ("web ports", 2.0, close_ports),
    ("rotor STOP", 2.5, stop_tracking),
    ("FT-897 port", 3.0, rig_follow.stop),
    ("recordings", 4.0, stop_recordings),
    ("dongle", 5.0, stop_dongle),
    ("rotor port", 3.0, rotor_link.stop),
])


if __name__ == "__main__":
    if VFO or os.environ.get("RADIMCOM_SHELL"):     # a receiver without vfos.json under RADIMCOM.exe ends the same way
        threading.Thread(target=exit_with_parent, daemon=True).start()
    if CHAINED:
        import iqshare
        receiver.iq_server = iqshare.IqServer(iqshare.iq_port(VFO))
        print(f"VFO {VFO['name']}: shares its dongle with VFO {', '.join(CHAINED)} (port {iqshare.iq_port(VFO)})")
    receiver.start()
    if not VFO:
        update_check.start(cfg.get("update_check", True))     # without vfos.json: no launcher to do it
    if ROTOR_HERE and rotor_cfg.get("enabled"):
        err = start_rotor()
        if err:
            print(f"Rotor: {err}")
    try:
        port = int(cfg.get("port", 8434))
        print(f"RADIMCOM: http://localhost:{port}")
        import tlsserve     # HTTPS on port + 1000: the page from another PC gets the microphone (MIC key)
        tlsserve.start(app, port, cfg.get("host", "0.0.0.0"), make=not VFO)
        tlsserve.serve(app, port, cfg.get("host", "0.0.0.0"))
    finally:
        closer.run()
