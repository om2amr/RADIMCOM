# RADIMCOM HTTP API – Ver. 0.112

The web page talks to the receivers through this HTTP API, and you can use it too (scripts, curl, other programs).
Requests and responses are JSON unless stated otherwise. Errors return `{"error": "..."}` with HTTP 400 (bad input),
404 (not found) or 500 (device error).

Frequencies are always the **real** frequency in Hz (the upconverter LO is handled by the receiver).

## Ports

With `data\vfos.json` (several VFOs), the launcher starts one receiver process per VFO, each with its own port and API:

| Port | Process | API |
|---|---|---|
| 8434 | launcher | web page, `/api/vfos` |
| 8441 | VFO A | full receiver API |
| 8442 | VFO B | full receiver API |
| 8443 | VFO C | full receiver API |
| 8444 | VFO D | full receiver API |

Ports and VFO names come from `data\vfos.json` (`port` and `vfos[].port`); the table shows the default setup.
Without `vfos.json` there is a single receiver; its port is in `data\config.json`.

A chained VFO (`"chain": "A"` in `vfos.json`) shares the dongle of VFO A. VFO A sends it the samples on
`127.0.0.1`, port of VFO A + 100 (e.g. 8541; internal, not an HTTP API).

Memories (`data\memories.json`) are shared by all VFOs, so `/api/memories` gives the same data on every VFO port.

## Launcher

| Method | Path | Description |
|---|---|---|
| GET | `/` | web page |
| GET | `/api/vfos` | list of VFOs: `[{"name", "port", "serial", "note", "chain", "rotor"}]`; `chain` = name of the VFO whose dongle a chained VFO uses, otherwise `null`; `rotor` = true on the VFO whose receiver holds the rotor (the first one) |
| GET | `/api/update` | newer version on GitHub Releases, checked once after start: `{"state": "checking" / "done" / "failed" / "off", "current", "latest", "newer", "name", "url", "published", "kind" ("setup" / "zip" / "dev"), "folder", "setup_name", "setup_url", "setup_size"}`. Nothing is installed from the page: the page links the setup, the user runs it into the same folder. Off with `"update_check": false` in `vfos.json`. A receiver started without `vfos.json` answers it itself (`"update_check"` in its config) |
| GET | `/api/pimsgs?kind=ais\|sonde\|ism&since=N` | the single messages of the Pi decoders (rtltcp-manager 1.4.8+) the launcher gets through MQTT: `{run, n, sources: [{host, serial, total, last}], msgs: [{n, host, serial, rx, d}]}` with the messages after number `n`=`since` (the newest 500 of each kind and dongle are kept; `run` changes when the launcher restarts and the numbers start again). AIS messages are decoded again from their NMEA sentences, so `d` has the fields of `/api/ais`. Empty without an MQTT broker |
| GET | `/api/sondepi?since={"host\|serial": n}` | the radiosonde decoders on the Pis (a dongle given to their `sonde` decoder): `servers: [{server, host, addr, cpu_pct, temp_c, dongles: [{serial, mode, running, stopped, sonde, settings, seq, frames}]}]`, `station`. Only servers with the decoder installed; asked only while a COD page is open |
| POST | `/api/sondepi` | `{server, serial, action: "start" \| "stop" \| "settings", settings}`: gives the dongle to the Pi's radiosonde decoder (or back to rtl_tcp) and sets its decoder settings; this PC only |
| GET | `/api/rtltcp/servers` | as before; servers heard through MQTT or the broadcast of rtltcp-manager are listed with `found: true`, a running ADS-B decoder of a Pi is added to the ADS-B receivers |

## Receiver: state and control

| Method | Path | Description |
|---|---|---|
| GET | `/` | web page |
| GET | `/api/state` | full state of this VFO (see below) |
| POST | `/api/set` | change settings: send only the keys to change; returns `{"ok": true}` |
| GET | `/api/devices` | connected SDR devices |
| GET | `/api/sysload` | CPU load and memory use of the PC: `{"cpu": %, "mem": %, "mem_used": bytes, "mem_total": bytes}` |
| GET | `/api/events` | live event stream (Server-Sent Events) |
| GET | `/api/audio` | endless audio stream (raw PCM) |
| GET | `/api/mpx` | WFM: spectrum of the demodulated MPX signal, 0–20 kHz |
| POST | `/api/tx` | transmitter PTT (LimeSDR only) |
| GET | `/api/satellites` | SATELLITES tab: lists from amsat.org, `{"pages": [{"key", "title", "url", "html", "fetched", "error"}]}`; `html` is cleaned content, `fetched` is Unix time, `error` is set if the last download of that page failed. Downloads pages older than 12 hours first |
| POST | `/api/satellites` | the same, but downloads pages older than 60 s first |
| GET | `/api/sat/passes` | passes of the satellites chosen in SETUP: `?hours=` (1–72, default 48). `{"now", "hours", "setup", "tle": {"fetched", "error"}, "sats": [{"norad", "name", "tle_age_days", "tle_old"} or {"norad", "missing": true}], "passes": [{"norad", "name", "aos", "los", "max_t", "max_el", "aos_az", "los_az", "max_az", "aos_open", "los_open"}]}`; times are Unix time, angles in degrees; a pass counts when its highest elevation reaches `min_el`; `aos_open` / `los_open`: the pass is already on at the start / still on at the end. Downloads the orbital elements first when they are older than 24 hours. 503 if the sgp4 package is missing |
| GET | `/api/sat/pass` | one pass: `?norad=&aos=&los=` -> `{"norad", "name", "setup", "tle_epoch", "samples": [{"t", "az", "el", "range" (km), "rate" (km/s, + = going away), "doppler_hz_per_mhz"}]}`, a sample every 5 s |
| GET | `/api/sat/map` | world map: `{"now", "setup", "tle", "names": {norad: name}, "fields": ["t", "lat", "lon", "alt", "az", "el", "range", "rate"], "sats": [{"norad", "name", "period_min", "tle_age_days", "samples": [[...fields]]}]}` for the satellites in `map_sats`: the point below the satellite (latitude, longitude in degrees, altitude in km) and its look from the station, from half an orbit back to one orbit ahead, 240 samples each |
| GET | `/api/sat/transmitters?norad=` | active transmitters of the satellite with a downlink, from SatNOGS DB (kept in `data\sat_transmitters.json`, downloaded again after 7 days; `&refresh=1` now): `{"transmitters": [{"uuid", "description", "type", "downlink_low", "downlink_high", "uplink_low", "uplink_high", "mode", "rx_mode", "invert", "baud"}], "fetched", "error"}`, transponders first; `rx_mode` is the RADIMCOM mode used to receive it |
| GET | `/api/sat/doppler` | Doppler correction of this VFO: `{"on", "step" (Hz: the VFO is retuned when it is off by more than this, by the mode), "norad", "name", "label", "uuid", "f_nominal", "f_sat", "span", "last_set", "error", "stopped", "rate", "factor", "az", "el", "f_rx", "shift"}`; `f_sat` is the frequency sent by the satellite (moved by tuning the VFO by hand), `f_rx` the one received now, `shift` = `f_rx − f_sat` (Hz), `rate` the range rate (km/s), `stopped` why it stopped |
| POST | `/api/sat/doppler` | `{"start": {"norad", "uuid"}}` (a transmitter of `/api/sat/transmitters`; the middle of a transponder) or `{"start": {"norad", "f_hz"}}`, with `"set_mode": false` to keep the mode; `{"stop": true}` stops it. Answers like GET; 409 when the VFO refuses, 400 for a wrong start. |
| GET | `/api/sat/rotor` | satellite tracking with the rotor (only on the receiver that holds the rotor, see `/api/vfos` `rotor`; the others answer 409 `{"error", "host"}`): `{"on", "norad", "name", "state" (moving to the start, at the start, waiting for AOS, tracking), "pass": {"aos", "los", "max_el", ...}, "plan": {"mode" (normal, overlap, flipped, over top), "max_err", "mean_err" (simulated pointing error, degrees), "raw0", "raw1", "raw_min", "raw_max" (K3NG azimuth 0–450), "el_max", "options": [{"mode", "max_err", "raw0", "raw1", "move_s"}], "path": [[t, k3ng_az, el]] every 5 s}, "prep_at" (when the move to the start began: at once, when the pass was planned), "now": {"sat_az", "sat_el", "cmd_az", "cmd_el", "cmd_raw", "err"}, "note", "stopped", "control", "rotor_on"}` |
| POST | `/api/sat/rotor` | `{"start": {"norad", "force": false}}` (`force`: orbital elements older than 14 days) or `{"stop": true}`; only from this RADIMCOM page. 409 when the elements are too old. The rotor moves only while the rotor control is on (`/api/rotor` `{"start": true}`; the TRACK key of the page sends both), otherwise it only calculates; while tracking, `goto` in `/api/rotor` is refused |
| GET | `/api/sat/setup` | station and choice, shared by all VFOs: `{"setup": {"locator", "lat", "lon", "alt_m", "min_el", "sats": [norad], "map_sats": [norad]}, "tle": {"fetched", "error"}, "groups": [{"key", "title"}] (CelesTrak groups downloaded), "sats": [{"norad", "name", "tle_age_days", "groups": [key]}]}` (all satellites of the orbital elements) |
| POST | `/api/sat/setup` | any of `{"locator"}` or `{"lat", "lon"}`, `{"alt_m"}`, `{"min_el"}` (0–60), `{"sats": [norad]}`, `{"map_sats": [norad]}` (up to 20), `{"refresh_tle": true}` (download the orbital elements now); answers like GET, 400 with `error` for a wrong value, 502 if the download fails |

### GET /api/state

Main fields:

| Field | Meaning |
|---|---|
| `tune_hz`, `center_hz` | tuned frequency, centre of the spectrum (Hz) |
| `mode` | `AM`, `FM`, `WFM`, `LSB`, `USB`, `CW` |
| `bandwidth` | filter width per mode, e.g. `{"USB": 2700, "FM": 12500}` |
| `gain`, `gains` | current gain (`"auto"` or dB), available gains |
| `gain_manual` | the last gain set by hand before `"auto"` or AGC+ (dB; null = none yet): the page goes back to it when AGC is switched off |
| `smart_agc`, `adc_peak`, `adc_clip`, `adc_clip_ppm` | AGC+ on; A/D peak of the last block (dBFS), whether it clipped and how many samples per million (measured while AGC+ is on) |
| `sagc` | AGC+ settings `{clip_ppm, heavy_ppm, down_db, heavy_db, low_dbfs, target_dbfs, hold_s, up_db, settle}` |
| `smeter` | signal level (dBFS) |
| `squelch`, `squelch_levels`, `squelch_open` | squelch level in use for the current mode (the auto level while auto squelch runs), levels set per mode, open now |
| `auto_sql`, `auto_sql_on`, `auto_sql_db`, `auto_sql_level` | ASQ key on; auto squelch running (ASQ, or AGC+ with the squelch set); margin above the noise floor in dB; current auto level in dBFS (`null` while not running or not measured yet) |
| `sample_rate`, `audio_rate` | dongle sample rate, audio rate (S/s) |
| `zoom`, `zooms` | spectrum zoom, allowed zooms |
| `upconv`, `lo_offset_hz`, `lo_hz` | upconverter mode (`auto`/`on`/`off`), its LO, LO in use now (0 = direct) |
| `range` | tuning range of this VFO |
| `vfo`, `serial`, `driver`, `device` | VFO name, dongle serial, `rtl`, `lime` or `airspy`, device index |
| `chain_owner`, `out_of_band`, `chained_vfos` | chained VFO: VFO that owns the dongle (`null` otherwise), tuned outside the owner's band (silent, OOR); owner VFO: number of chained VFOs connected |
| `ppm`, `rtl_agc`, `dc_remove`, `dc_hz`, `dc_db`, `spur_on`, `spur_hz`, `spur_edge`, `spur_shift`, `spur_db`, `spur_count`, `spur_learning`, `spur_found`, `audio_agc`, `notch`, `notch_active`, `bias_tee`, `stereo_on`, `stereo` (L−R decoded), `pilot` (19 kHz pilot locked), `rds` | receiver options and WFM stereo / RDS |
| `afi`, `afi_hz` | audio frequency inversion (voice scrambler / descrambler) on/off and its inversion frequency in Hz |
| `autotune`, `autotune_info` | ATU on/off; last autotune job `{id, state: "listen" \| "done" \| "none" \| "", shift_hz, how: "carrier" \| "comb" \| "edge", mode}` |
| `lpf`, `lpf_hz`, `hpf`, `hpf_hz` | audio low-pass and high-pass filter on/off and their cutoff frequencies in Hz (the BPF key switches both) |
| `status`, `error`, `opened`, `dropped`, `hw` | device status, last error, open flag, dropped blocks, LimeSDR stream info |
| `ft8`, `cw`, `rtty`, `wefax`, `sstv`, `packet`, `pocsag`, `sonde`, `acars`, `vdl2`, `cpdlc` | decoders on/off |
| `ft8_error`, `vdl2_error` | decoder errors |
| `vdl2_region` | selected VDL2 channel set, `"eu"` or `"us"` |
| `audio_muted` | the audio of this VFO is muted because the ACARS, VDL2, HFDL, AIS or ISM decoder runs |
| `recording` | `{"cont": {...}, "squelch": {...}, "dropped": n}`: REC and REC SQ, each with `on`, `open` (a file is being written), `active` (the REC blinks: REC from switching on, REC SQ while the squelch is open, not in the pause after it), `file` (current or last file in `data\recordings`), `secs` (length of the current file), `saved` (files finished since switched on), `error`; `dropped` = audio blocks lost because the disk did not keep up |
| `iq_rec` | REC IQ: `on`, `open`, `file` (current or last WAV), `secs`, `mb` (size of the current file), `rate` (samples/s), `saved`, `dropped` (blocks lost, disk too slow), `error` |
| `dab`, `dab_channel`, `dab_sids`, `dab_error` | DAB on/off, Band III channel (e.g. `12C`), last station of each channel (`{"12C": "0x5464"}`, `null` = stopped), welle-cli error |
| `logs` | daily logs on/off: `{"ft8", "wefax", "cw", "rtty", "sstv", "acars", "dsd", "ism", "packet", "pocsag", "sonde", "hfdl", "ais"}` (`acars` covers both the ACARS and the VDL2 log) |
| `trsp_name`, `trsp_sat` | transmitter and satellite of the Doppler correction (`/api/sat/doppler`) while it is on, empty otherwise |
| `trsp_hz` | only while it is on: the frequency as the satellite sends it, without Doppler (Hz) |
| `tx_capable`, `tx_enabled`, `can_tx`, `tx`, `tx_info` | transmitter (LimeSDR) |
| `wf` | waterfall format: `bins`, `db_min`, `db_step`, `rows_per_s` |

`/api/state` also returns the constants `sample_rates`, `modes`, `ft8_freqs`, `acars_freqs`, `vdl2_freqs` (channels of the
selected region), `vdl2_region_freqs` (`{"eu": […], "us": […]}`), `vdl2_center`, `vdl2_rate`, `dab_channels` (`[[name, Hz], …]`), `ism_freqs`. The state has `ism`, `ism_error` and `ism_hz`; `GET /api/ism` gives the decoder state with the last `messages`, the `devices` (as in `ismdev`, up to 300) and the `names`; `GET /api/ism?dev=<key>` one device with its `hist` (`[[minute, messages, rssi, snr, {field: number}], …]`, one point per minute for 24 h; 404 for an unknown key). `POST /api/ism` with `{"action": "clear"}` clears the messages and devices, `{"action": "name", "key": …, "name": …, "pin": bool, "hide": bool}` changes one device (any of the three; empty name = the model name) and gives all `names`. `{"action": "rawmark", "id": <row id>, "name": …}` marks the signal of a RAW row: its device key `RAW|<MHz> <kind>|` gets the name and a `sig` (`f` Hz, `mod`, `guess`, `p` pulses) in the names, later RAW packages that match it carry `dev` and update that device; an empty name removes the mark (404 when the row is gone). HFDL: `hfdl_bands` (`[{lo, hi, center, n}]` in Hz) and
`hfdl_stations` (`[{id, name, lat, lon, freqs_khz}]`); the state has `hfdl` and `hfdl_error`; `GET /api/hfdl` gives the decoder
state (`channels` decoded now, `heard` ground stations, counters) with the last `messages`, `POST /api/hfdl` with `{"action": "clear"}` clears them. Each message has `ac` (ADS-B data, `{"found": false}` when not seen, `null` while
`lookup` is true); the event `hfdlinfo` (`{id, ac}`) brings it later. AIS: `ais_center` (162000000) and `ais_channels` (`[161975000, 162025000]`);
the state has `ais` and `ais_error`; `GET /api/ais` gives the decoder state (`channels` decoded now, `levels` per channel in dBFS, counters) with the last
`messages` (each with `type`, `type_name`, `mmsi`, `cc`, `country`, `station`, `name`, `callsign`, `shiptype`, `status`, `lat`, `lon`, `sog`, `cog`, `hdg`,
`dest`, `text`, `nmea`, `channel`, `freq_hz`, `level`, `time`) and `ships` (the newest data of each station: the same fields plus `pos_time`, `imo`, `size`,
`draught`, `eta`, `first`, `last`, `n`); `POST /api/ais` with `{"action": "clear"}` clears them. The event `ais` carries a message with `ship`,
the newest data of its station; `aisstate` the decoder state. ADS-B: `adsb_freq` (1090000000); the state has `adsb` and `adsb_error`;
`GET /api/adsb` gives the decoder state (`count`, `fixed` = messages with corrected bits, `dropped`, `rate` messages per second, `aircraft`,
`with_pos`, `fs`, `running`) with the last 300 `messages` (`time`, `hex`, `df`, `icao`, `kind`, `text`, `level` dBFS, `fixed`) and `aircraft`
(`icao`, `flight`, `category`, `cat`, `squawk`, `emergency`, `alt`, `alt_geo`, `gs`, `track`, `hdg`, `ias`, `tas`, `vrate`, `sel_alt`, `qnh`,
`lat`, `lon`, `pos_time`, `dist_km`, `az`, `ground`, `tisb`, `level`, `n`, `first`, `last`, `net` (adsb.fi / adsb.lol: `found`, `src`,
`reg`, `type`, `desc`, `callsign`, `lat`, `lon`, `seen_pos`, `alt`, `gs`, `track`, `dist_km`, `az`, `time`; null before the lookup) and `trail`, the last 200 positions as
`[lat, lon, time, alt]`); `POST /api/adsb` with `{"action": "clear"}` clears them, `{"action": "clear_range"}` clears the range map. `GET /api/adsb_range` gives the
range map (kept in `data\adsb_range.json`): `qth`, `since`, `bin_deg` (2), `bands` (`10000`, `20000`, `30000`, `max`: sector → the farthest
position in it) and `max_km` of each band. The event `adsb` comes once a second with `ac` (the
aircraft changed since the last one, without `trail`), `msgs` (new messages, at most 60), `gone` (ICAO addresses dropped after 10 min) and `info`;
`adsbstate` the decoder state. CELLS (GSM / LTE / NB-IoT cells): the state has `cellscan`; `GET /api/cellscan` gives the decoder state (`enabled`, `phase`, `scans`, `last_scan`,
`error`, `next_in` seconds to the next scan, `sweep` = `null` or `{"band", "step", "steps", "all"}`), the `bands` this VFO can sweep (`[{"id", "label"}]`), `stale_s` and the cells in `list`: `key`,
`tech` (`GSM`, `LTE`, `NB-IoT`), `freq_hz`, `freq_off_hz`, `band`, `chan`, `pci` (the BSIC of a GSM cell, see `id_name`), `level_db`, `first`, `last`, `seen` and, when decoded, `mcc`, `mnc`, `op`, `lac` / `tac`, `ci`,
`bw_mhz`, `ports`, `mode`, `plmns`, `arfcns`, `neigh`… `POST /api/cellscan` with `{"sweep": "800"}` (a band id or `"all"`) starts a sweep (409 with `error` when it cannot), `{"sweep": null}` stops it and tunes back; `DELETE` clears the list.
TETRA: the state has `tetra`, `tetra_afc`, `tetra_slot`; `GET /api/tetra` gives the decoder state and the lists `calls`, `sds` (messages) and `cells`. `POST /api/tetra` with `{"clear": true}` clears the calls and messages, `{"cell": key, "note": text}` writes the note of a cell, `{"cell": key, "delete": true}` removes it. Encrypted calls are only listed. `POST /api/tetra/scan` with `{"on": true}` / `{"on": false}` starts / stops TETRA BAND SCAN (**it tunes the VFO** and puts it back at the end; the answer has `error` when it cannot start); its state is `scan` in `/api/tetra`: `on`, `step`, `steps`, `i`, `n`, `hz`, `tetra`, `cells`, `error`.

### POST /api/set

Send any combination of these keys:

| Key | Value |
|---|---|
| `tune_hz` | tuned frequency (Hz); checked against the tuner range and the upconverter. A chained VFO accepts any frequency; outside the owner's band it is silent (`out_of_band`) |
| `center_hz` | centre of the spectrum (Hz) |
| `view_hz` | visible part of the spectrum (Hz) |
| `mode` | `AM`, `FM`, `WFM`, `LSB`, `USB`, `CW` |
| `bandwidth` | Hz, for the current (or the sent) mode: WFM 50000–250000, FM 500–50000, others 100–18000 |
| `gain` | dB or `"auto"`; ends AGC+ |
| `sagc` | AGC+ settings: an object with some of `clip_ppm` (0–1000), `heavy_ppm` (1–100000), `down_db` (0.5–15), `heavy_db` (1–30), `low_dbfs` (−40…−1), `target_dbfs` (−30…0), `hold_s` (0.1–30 s, default 0.2), `up_db` (0.5–30), `settle` (0–20 blocks), merged into the current ones; `null` = all by default |
| `smart_agc` | true = AGC+: the tuner gain is set from the A/D level (no clipping, as high as possible); turns the RTL2832 digital AGC off |
| `rtl_agc`, `dc_remove`, `audio_agc`, `notch`, `afi`, `lpf`, `hpf`, `stereo_on`, `bias_tee`, `autotune` | true / false |
| `nb`, `nb_level`, `nb_width_us` | NB key (noise blanker, all modes except WFM / DAB) on / off; level 1–10 (default 5); width 1–50 µs blanked on each side of a pulse (default 5). State also `nb_rate` (pulses a second) and `nb_frac` (% of the samples blanked) |
| `hum`, `hum_base`, `hum_width` | HUM key (mains hum comb notch, AM/LSB/USB) on / off; mains `50` (default) or `60` Hz; width of each notch 1–8 Hz (default 4). State also `hum_hz` (the mains frequency followed) and `hum_removed_db` |
| `sam`, `sam_sb` | SAM key (synchronous AM, in the mode AM) on / off; sideband `dsb` (default), `lsb` or `usb`. State also `sam_offset_hz` (carrier offset found) and `sam_locked` |
| `dnr`, `dnr_level` | DNR key (spectral noise reduction, AM/LSB/USB/CW) on / off; level 1–10 (default 5). State also `dnr_reduction_db` (how much the noise is lowered now) |
| `dyn`, `dyn_exp`, `dyn_lim`, `dyn_exp_auto`, `dyn_exp_db`, `dyn_exp_sens`, `dyn_exp_hold_ms` | NTH key (noise threshold; the key was called DNR before 1.0beta1) and its parts: expander, soft limiter, AUTO, depth 3–30 dB, sensitivity 1–10, hold 20–1000 ms |
| `autotune_go` | true: find the carrier of the signal at `tune_hz` (send with it) and retune onto it; needs `autotune` on and USB / LSB / AM |
| `dc_hz` | width of the DC peak removal, 0 – 1000 Hz (default 0 = the peak itself only; above 0 = cutoff of a high-pass that also takes out its skirts) |
| `dc_db` | depth of the DC peak removal, 0 – 60 dB (default 60) |
| `spur_on` | use the learned spurs, true / false (default false) |
| `spur_hz`, `spur_edge`, `spur_db` | band-stop on each spur: stopband 100 – 10000 Hz (default 3000), width of each side 0 – 3000 Hz (default 1000), depth at most 0 – 60 dB (default 40; each point goes down to the noise around the band-stop and no further) |
| `spur_shift` | moves all spur band-stops, -1000 – 1000 Hz (default 0) |
| `nc`, `nc_ref` | QRM key (local interference remover, `noisecancel.py`; the API keeps the old name NC) on / off; `nc_ref` = the name of the reference VFO (another VFO with its own dongle; default C). While on, the reference VFO is borrowed (its decoders off, tuned to this VFO's centre and sample rate) and given back as it was when QRM goes off. A reference that another VFO holds is refused (400 with `error`). State: `nc`, `nc_ref`, `nc_refs` (the possible references), `nc_holds` (the reference this VFO holds now, also while it is being given back; null = none) and, while on, `nc_info` = `state`, `locked`, `bins` (adapted 1 kHz bins), `db` (expected suppression of them), `lag_ms`, `lo_hz`, `steps` (timing steps followed), `late`, `comb_khz` (spacing of the comb found; only its lines are subtracted), `deep_db`, `cpu` (% of one core), `ref_peak_db` |
| `nc_deep_khz` | QRM DEEP width, 1 … 15 kHz (default 2, kept in the config): how far from each comb line DEEP notches |
| `nc_deep_db` | QRM DEEP depth, 0 … 30 dB (default 30, kept in the config; 0 = off): what the subtraction leaves of the comb lines and their humps (± `nc_deep_khz`) is turned down this much, never under the local floor (noise of the floor fills in). 30 = a notch (a station there is lost too); `nc_info.deep_db` = how much of that rest it takes now. About 5 % of one core more while above 0 |
| `nc_deep_auto` | QRM finds `nc_deep_db` and `nc_deep_khz` itself, once a second (default true, false when `nc_deep_db` was 0); the status then has the values in use. Setting one of the two turns it off and keeps the other as it is. `nc_info.notch` = true: above 30 MHz without a phase lock, DEEP alone works (`db` and `lag_ms` are null) |
| `nc_ref_gain` | `"auto"` (default: QRM sets it from the A/D peak of the reference, −10 … −3 dBFS) or the RF gain (dB) of the reference VFO while QRM borrows it, kept per reference VFO; the status has `nc_ref_gain` (the gain now) and `nc_ref_gain_auto`; its AGC+ and RTL AGC are off while borrowed and come back with QRM off. The status has `nc_ref_gains` (the gain steps of that dongle) and `nc_info.ref_peak_db` (its A/D peak over 1 s, dBFS; above −1 it clips) |
| `nc_deep` | the older DEEP switch, still accepted: true = `nc_deep_db` 30, false = 0; in the status: depth above 0 |
| `iq_share` | true: this VFO starts its IqServer (VFO port + 100) if it has none, so that the NC of another VFO gets its samples |
| `spur_learn`, `spur_clear` | `true`: learn the spurs of the band received now (5 s; `spur_learning` while running, `spur_found` = lines found); forget all learned spurs |
| `afi_hz` | AFI inversion frequency, 500 – 4000 Hz (default 1750; audio is mirrored f → 2·afi_hz − f) |
| `lpf_hz` | LPF cutoff, 100 – 15000 Hz (default 3000) |
| `hpf_hz` | HPF cutoff, 20 – 5000 Hz (default 300). With both filters on, `hpf_hz` above `lpf_hz` gives silence (the web UI keeps them in order, the API does not) |
| `squelch` | dBFS, -120 (off) to 0; optional `squelch_mode` = the mode it applies to |
| `auto_sql` | ASQ auto squelch on / off (AM, FM, WFM) |
| `auto_sql_db` | auto squelch margin above the noise floor, 2 – 30 dB (default 6) |
| `sample_rate` | 1024000, 1536000, 2048000, 2100000, 2400000; on an Airspy VFO 2500000 |
| `zoom` | 1, 2, 4, 8, 16, 32, 64 |
| `ppm` | frequency correction (integer) |
| `upconv` | `auto`, `on`, `off` |
| `lo_offset_hz` | upconverter LO, 0 to 1 000 000 000 Hz |
| `device` | device index (single-receiver mode) |
| `reset` | `true` = reset the dongle |
| `ft8`, `cw`, `rtty`, `wefax`, `sstv`, `packet`, `pocsag`, `sonde`, `acars`, `vdl2` | decoders on / off (`sonde` mutes the audio of the VFO, `audio_muted`). `vdl2: true` switches the VFO to 2.1 MS/s around 136.500 MHz and turns ACARS off (RTL-SDR only); `acars: true` turns VDL2 off |
| `sonde_multi` | SONDE MULTI on / off: all sondes in the visible spectrum (400–406 MHz) decoded at once (default on) |
| `vdl2_region` | VDL2 channel set: `"eu"` or `"us"`. Restarts dumpvdl2 with the new channels |
| `dab_sid` | remembers the station of the current DAB channel (`"0x5464"`, `null` = stopped) |
| `dab`, `dab_channel` | DAB on / off and channel. `dab: true` starts welle-cli and switches the VFO to 2.048 MS/s on the channel centre (ACARS and VDL2 off, RTL-SDR only); `dab: false` restores the sample rate; `dab_channel` alone retunes a running DAB |
| `hfdl`, `hfdl_band` | HFDL decoder on / off; `hfdl_band` (index into `hfdl_bands`) centres and tunes the VFO on the middle of that band and turns HFDL on (ACARS, VDL2, DAB and ISM off). HFDL decodes all channels inside the band of the VFO and mutes its audio; not on a chained VFO |
| `cellscan`, `cellscan_sweep` | CELLS decoder on / off (the other IQ decoders off); switching it on sweeps all the mobile bands of the VFO once and tunes it back, with `cellscan_sweep: false` in the same request it stays on its frequency; not on a chained VFO |
| `tetra`, `tetra_slot`, `tetra_afc` | TETRA decoder on / off; the timeslot to be heard (`auto`, `1`–`4`); AFC (the VFO is tuned exactly to the carrier) |
| `ais`, `ais_center` | AIS decoder on / off; `ais_center: true` centres and tunes the VFO on 162.000 MHz in FM (between the two AIS channels, both are decoded) and turns AIS on (ACARS, VDL2, DAB, ISM and HFDL off). AIS decodes the channels inside the band of the VFO and mutes its audio; not on a chained VFO |
| `ism_raw` | ISM: also show packages no decoder read (rtl_433 pulse analyzer), saved per VFO |
| `ism`, `ism_hz` | ISM decoder on / off and preset (one of `ism_freqs`). `ism: true` starts rtl_433, mutes the audio and switches the VFO to 2.048 MS/s on that preset in AM (ACARS, VDL2 and DAB off, RTL-SDR only); `ism: false` restores the sample rate; `ism_hz` alone re-centres a running decoder |
| `rec`, `rec_sq` | MP3 recording on / off: `rec` everything, a new file after 15 min; `rec_sq` only with an open squelch, each session in its own file |
| `rec_iq` | REC IQ on / off: the raw IQ of the dongle to WAV (SDR# style) in the subfolder `iq` of the recordings folder |
| `log` | daily logs, e.g. `{"log": {"cw": true, "ft8": false}}` |
| `tx_enabled` | allow transmitting (only on a VFO that can transmit) |

### GET /api/events (Server-Sent Events)

On connect a `status` event with the full state, then:

| Event | Data |
|---|---|
| `status` | full state (as `/api/state`) after a change |
| `wf` | waterfall row |
| `meter` | S-meter level in dBFS, `{"db": -73.5}`, for every block of samples (as often as `wf`) |
| `ft8`, `ft8cycle`, `ft8stclear` | FT8 decode (with `ts`, and `call` / `grid` / `lat` / `lon` of the transmitting station when the message has them); start of a 15 s cycle; the station map was cleared |
| `cwchan`, `cwtext`, `cwstate` | CW: new characters of a station (`id`, `t`, per-character confidence `c` 0–9); the same for the followed station only (`t`, `c`: log); decoder state once a second (followed station, `channels` with the end of their text and timing `profile`) |
| `rttytext`, `rttystate` | RTTY text (`q`: one character per text character, "1" sure / "0" after recent framing errors); decoder state |
| `rttyviz` | RTTY tuning indicator data, 10× a second, only for about 3 s after each `POST /api/rtty {"action": "viz"}` |
| `packet`, `packetstate` | PACKET: one valid AX.25 frame (see `/api/packet`); decoder state (counters, AFC, error) |
| `pocsag`, `pocsagstate` | POCSAG: one pager message (see `/api/pocsag`); decoder state (counters) |
| `sonde`, `sondestate` | SONDE: one radiosonde frame (see `/api/sonde`); decoder state (counters, offset) |
| `packetspec` | PACKET spectrum, 4× per second while asked for: `db` (2·`k`+1 values, dB relative to a full-scale carrier, the tuned frequency in the middle), `df` (Hz per value), `afc_live` (9600 Bd AFC, Hz, or null) |
| `packeteye` | PACKET eye diagram, 4× per second while asked for: `rate`, `n` points per trace, `full` (full scale: Hz at 9600, 1.2 at 1200), `data` (base64 int8 traces, value/full·127), `open` and `open_frame` (eye opening % now / in the last good frame), `dev_hz`, `afc_live` (9600 only) |
| `wefaxrow`, `wefaxstate`, `wefaxnew`, `wefaxtrim`, `wefaxreload` | WEFAX image rows, state, new image, trimmed image, image changed (slant correction: load it again) |
| `sstvrow`, `sstvstate`, `sstvnew`, `sstvdone` | SSTV image rows, state, new image, finished image |
| `acars`, `acarsinfo`, `acarsstate` | ACARS / VDL2 message, later added details (ADS-B lookup), state |
| `cpdlc`, `cpdlcstate` | CPDLC message, state |
| `vdl2state` | VDL2 decoder state |
| `dabstate` | DAB state (channel, welle-cli connected, dongle on channel, error) |
| `adsb`, `adsbstate` | ADS-B: changed aircraft and new messages once a second; decoder state (see `/api/adsb`) |
| `cellscan`, `cellscanstate` | CELLS: a cell found or updated; decoder state (see `/api/cellscan`) |
| `tetra`, `tetracells`, `tetracall`, `tetrasds` | TETRA: the decoder state, the cells, a call, a message (see `/api/tetra`) |
| `ism`, `ismstate` | ISM device message (the same `id` again = the repeat count `n` of a message grew); decoder state (`enabled`, `error`, `count`, `dropped`, `running`, `raw`, `raw_count`, `channels` = centres of the rtl_433 channels, `channel_rates` = their sample rates); a RAW row has `raw: true`, `view` (triq.org link) and `flex`. A decoded message has `fields` (its values, numbers as numbers) and `dev` (device key `model|id|channel`); `ismstate` has `rate` (messages per minute, the last 60 minutes, the oldest first) |
| `ismdev` | an ISM device after a new message of it: `key`, `model`, `dev_id`, `channel`, `first`, `last`, `n`, `fields`, `freq_hz`, `rssi`, `snr`, `mod`, `protocol`, `mic`, `new` (not heard on this PC in 60 days), `times` (message times of the last hour), `series` ([t, °C, %] per 5 min, 24 h), `act` ([t, messages] per 5 min, 24 h) |
| `ismnames` | names, pins and hidden ISM devices changed: `{key: {name, pin, hide}}` (`data\ism_devices.json`, all VFOs) |

A comment line `: ping` is sent every 15 s when nothing else happens.

### GET /api/audio

Endless stream of 16-bit signed little-endian stereo PCM (L, R interleaved). Headers `X-Sample-Rate` and
`X-Channels` give the format.

### GET /api/mpx

`{"hz_per_bin": 62.5, "db": [...]}`: spectrum of the demodulated MPX signal from 0 to 20 kHz, taken before the 19 kHz pilot
is removed. 0 dB is a sine at 75 kHz deviation. Outside WFM, `db` is empty and `hz_per_bin` is 0.

### POST /api/tx

`{"ptt": true}` starts transmitting on `tune_hz`, `{"ptt": false}` stops. Only on a LimeSDR VFO, with
`tx_enabled` on and the upconverter off. While transmitting, `{"ptt": true}` must be repeated at least every
1.5 s (keepalive), otherwise a watchdog turns TX off; one transmission is limited to 120 s. In FM mode the TX audio file is sent if present. Returns the state.

## Decoders

| Method | Path | Description |
|---|---|---|
| GET | `/api/dsd` | DSD mode: `enabled`, `installed`, `error`, `protocol`, `slot`, detected `proto` and `cc`, running calls in `active`, finished calls in `calls` (a DMR data transmission is there too, with its kind in `data` and its description in `alias`), the allowed values in `protocols` and `slots`; `dmr` (null without a DMR signal): `vendor`, `system`, `net`, `site`, `rest` (rest channel) and `slots`, the state of each time slot: `{"1": "idle", "2": "data"}` (`idle`, `voice`, `data`, `control`) |
| POST | `/api/dsd` | `{"protocol": "auto"}` and/or `{"slot": "both"}` (restarts the decoder), `{"action": "clear"}` |
| GET | `/api/freedv` | FREEDV mode: `installed`, `running`, `error`, `version` (chosen), the signal now (`v`, `snr`, `off`, `call`), our own over in `tx`, overs heard in `history`, calling frequencies in `freqs` |
| POST | `/api/freedv` | `{"version": "auto"}` (`auto`, `v2`, `v1`), `{"clear": true}` |
| GET, POST | `/api/freedv/reporter` | FreeDV Reporter: the state and the stations (`?rev=N`: the list only when it has changed); POST `{"qrv": true}` puts this station into the public list, `{"message": "…"}` |
| GET | `/api/ft8` | recent FT8 decodes |
| GET, DELETE | `/api/ft8/stations` | FT8 stations heard in the last 24 h (call, locator + lat/lon, newest message, SNR, frequency, `ts`, `n`); DELETE clears them |
| GET | `/api/cw` | CW skimmer: `span`, the followed station (`cur`, `follow`, `station`, `tone_hz`, `freq_hz`, `wpm`, `snr_db`), all `channels` (tone, frequency, WPM, SNR, call, key type, the last 300 characters `text` with `conf`, timing profile), `text` of the followed station and its confidence `conf` (one digit 0–9 per character). `?id=3`: the whole text of one station (`text`, `conf`; 404 when it is gone) |
| POST | `/api/cw` | `{"action": "clear"}`; `{"action": "follow", "id": 3}` follows a skimmer station (`null` = automatic, the strongest); `{"action": "options", "span": "filter" \| "wide"}` (saved to the config) |
| GET | `/api/rtty` | RTTY decoder info and text; also `q`, `figs`, `sync`, `probing`, `frames_ok`, `focus_hz`, `station` (known transmission at the frequency) and `stations` (`[{name, group, kind, hz}]`, the KNOWN… list) |
| POST | `/api/rtty` | `{"action": "clear"}` and/or `{"opts": {...}}` (decoder options, saved to the config); `{"action": "viz"}` sends `rttyviz` events for the next ~3 s (the page renews it every 2 s); `{"action": "focus", "hz": <Hz or null>}` looks for the tones only around that audio frequency (`null` = the whole passband) |
| GET | `/api/pocsag` | POCSAG decoder: state (`ok` messages, `batches`, `corrected` bits, `bad` codewords, `rates`), the last 500 `messages` (`ric`, `func`, `baud`, `inverted`, `kind` = `alpha` / `numeric` / `tone`, `text`, both readings `alpha` and `numeric`, `corrected`, `bad`) and the `rics` (newest message of each address) |
| GET | `/api/sonde` | radiosonde decoder: state (`ok` frames, `bad`, `headers` found, `fixed` bytes corrected, `offset_hz` of the signal from the dial, `last_rx`, `multi`, `view` [lo, hi] Hz searched by MULTI, `channels` [{`hz`, `level_db`, `type`, `serial`, `frames`, `age_s`, `offset_hz`}] of MULTI), the last 300 `frames` (`type` RS41 / DFM, `serial`, `frame`, `lat`, `lon`, `alt` m, `vh` m/s, `dir`, `vv` m/s, `sats`, `batt` V, `gps_time`, `dist` km, `az`, `el`, `ecc`, `inverted`, `encrypted`) and the `sondes` (newest data of each, `max_alt`, `burst`, `burst_alt`, flight path `pts` = [lat, lon, alt, time]) |
| POST | `/api/sonde` | `{"action": "clear"}`; `{"action": "forget", "serial": "W1234567"}` removes one sonde; `{"action": "rec_iq", "secs": 120}` records the baseband of the VFO channel (complex64, ≤ 900 s) into `data\sonde_iq\<date>_<time>_<MHz>_<rate>.cf32` (`rec_iq` in `/api/sonde` while it runs: `file`, `secs`, `of`; `rec_iq_last` = the last finished file), `{"action": "rec_iq_stop"}` stops it. `/api/sonde` also lists the rs1729 `decoders` found in `lib\sonde` |
| GET | `/api/sonde/history?days=1..7` | flights of all VFOs from the radiosonde log of the last days: [{`serial`, `type`, `file`, `first`, `last`, `max_alt`, `burst`, `lat`, `lon`, `alt`, `freq_hz`, `pts` [[lat, lon, alt]] (at most 300)}] |
| GET | `/api/sonde/sites` | radiosonde launch sites in Europe: `sites` (`id`, `name`, `lat`, `lon`, `alt`, `types` [{`name`, `mhz`, `decoded`}], `times` ["day:hh:mm" UTC, day 0 = daily, 1–7 = Mon–Sun], `ascent_rate`, `descent_rate`, `burst_altitude`, own sites `own: true` and `note`), `fetched`, `loading` (download from SondeHub running), `error`, `extra_error` (a broken `data\sonde_sites_extra.json`), `source`. The SondeHub list is downloaded in the background when missing or older than a week |
| POST | `/api/pocsag` | `{"action": "clear"}` and/or `{"opts": {"rate": "all" \| "512" \| "1200" \| "2400"}}` (saved to the config) |
| GET | `/api/packet` | PACKET decoder: state, the last 500 `frames` and the APRS `stations` (newest first) |
| POST | `/api/packet` | `{"action": "clear"}` and/or `{"opts": {"rate": "both" \| "1200" \| "9600", "scrambler": "auto" \| "on" \| "off"}}` (saved to the config); `{"action": "eye", "rate": 9600 \| 1200}` sends `packeteye` events for the next 4 s, `{"action": "spectrum"}` the same for `packetspec` (the page renews it every 2 s) |
| GET | `/api/acars` | ACARS / VDL2 messages; VDL2 ones have `vdl2.gs` (ground station address) and `vdl2.gs_loc` (`BTS/LZIB`, `-` if not known), `vdl2.gs_city` (`Bratislava`, empty if not known) and `vdl2.gs_info` (entry in the ground station list, `LHBP Budapest Hungary 136.825`, empty if not there). A message with `lookup: true` gets an `acarsinfo` event with the ADS-B data; the web page shows its row after that |
| POST | `/api/acars` | `{"action": "clear"}` |
| GET | `/api/cpdlc` | CPDLC messages |
| POST | `/api/cpdlc` | `{"action": "clear"}` |
| GET | `/api/vdl2` | VDL2 decoder info |
| GET | `/api/dab` | DAB ensemble: `ensemble`, `ensemble_short`, `ensemble_id`, `country`, `snr`, `freq_corr`, `fic_errors`, `utc`, `local`, `capacity_cu`, `services` (`sid`, `label`, `short`, `pty`, `language`, `type` DAB / DAB+, `bitrate`, `protection`, `cu`, `subch`, `encrypted`, `channels`, `mode`, `samplerate`, `dls`, `mot_time`, error counters) |
| GET | `/api/dab/audio/<sid>` | MP3 audio stream of a service (welle-cli decodes it while somebody listens) |
| GET | `/api/dab/slide/<sid>` | last slideshow picture (JPEG / PNG), 204 if none |
| GET | `/api/wefax` | WEFAX decoder info |
| POST | `/api/wefax` | `{"action": "new"}` new image, `{"action": "phase", "x": 0.0–1.0}` set the line start, `{"lpm_mode": ...}`, `{"ioc_mode": ...}`, `{"slant_ppm": -3000–3000}` slant correction (saved; the image so far is straightened too), `{"afc_vfo": true/false}` AFC retunes the VFO onto the signal (centre 1900 Hz, USB; saved), `{"delete": "<file name>"}` or `{"delete": "all"}` (saved images) |
| GET | `/api/wefax/image.png` | current WEFAX image (PNG) |
| GET | `/api/wefax/files/<name>` | saved WEFAX image |
| GET | `/api/sstv` | SSTV decoder info |
| POST | `/api/sstv` | `{"mode": "auto"}` or a mode name, `{"action": "stop"}`, `{"delete": "<file name>"}` or `{"delete": "all"}` (saved images) |
| GET | `/api/sstv/image.png` | current SSTV image (PNG) |
| GET | `/api/sstv/files/<name>` | saved SSTV image |

## Memories

A memory: `{"id", "name", "group", "groups", "freq_hz", "mode", "bw", "fav", "decoder", "record", "note", "color", "tag"}`, and `"dab_channel"` (e.g. `"12C"`) on a DAB memory. Modes: `AM`, `FM`, `WFM`, `LSB`, `USB`, `CW`, `DAB`, `DSD`. A DAB memory has the mode `DAB` (older versions stored the DAB channel with another mode; such memories are read as `DAB`); `bw` is fixed for `DAB` (1536000) and `DSD` (12500).
`groups` is the list of its groups (may be empty), `group` the first of them (kept for older clients). `decoder` is switched on
when the memory is recalled in the page: `""` (none), `ft8`, `wefax`, `cw`, `rtty`, `sstv`, `packet`, `pocsag`, `sonde`, `acars`, `vdl2` or `ism`.
`note` up to 200 characters. `color` is the colour of its tag in the spectrum, `#rrggbb` or `""` (default green); `tag` false hides the tag.

| Method | Path | Description |
|---|---|---|
| GET | `/api/rotor` | antenna rotor of the station (settings in `data\rotor.json`; only on the receiver that holds the rotor, see `/api/vfos` `rotor`; the others answer 409 `{"error", "host"}`): `on`, `connected`, `device`, `az`, `el`, `target`, `target_raw` (K3NG azimuth 0–450 given by the satellite tracking, else null), `tracker` (the satellite tracking moves the rotor), `aim` ([az, el] of the tracked satellite while it is above the horizon), `source` (`manual` or `tracker`), `control`, `fault`, `error`, `next_pass` (`{"sat", "event": "AOS" or "LOS", "seconds"}` of the tracked satellite); `k3ng_az` (the K3NG azimuth 0–450 from its left stop, followed by RADIMCOM), `k3ng_guess` (true while it is not yet known whether K3NG is at 0–90 or 360–450), `az_cal` ([true azimuth at K3NG 0, at K3NG 450]); `az`, `target` and `aim` are true azimuths; `?ports=1` adds the serial `ports` |
| POST | `/api/rotor` | any of `{"enabled": true/false, "port", "usb_serial"}` (link on / off, saved), `{"start": true}` (rotor control on: the satellite tracking may move it), `{"stop": true}` (stop the rotor, control off), `{"reset": true}` (clear a fault), `{"goto": [az, el]}` (true azimuth 0–360, elevation 0–180; refused while the satellite tracking moves the rotor), `{"az_cal": [az0, az450]}` (true azimuth at K3NG 0 and at K3NG 450, saved; `[0, 450]` = no correction). **Moves the antenna.** Refused with 403 from a page of another host |
| GET | `/api/findme` | FIND_ME of this VFO: `state` (`idle`, `run`, `back` = the antenna turns to the maximum, or back to where it was when there is none), `msg`, `error`, `with_el`, `done` (0–1), `axis`, `pos` ([az, el]), `level`, `live` (the bars while it runs), `result`; `?saved=1` adds the `saved` results (newest first). A result: `id`, `t`, `hz`, `mode`, `gain`, `vfo`, `antenna`, `at_el`, `doubts`, and `az` / `el` (`el` null when not measured) with `bars` (dB under the maximum in steps of `bin` degrees, null = not measured), `peak`, `width` (−3 dB), `second` (`{"at", "db"}`), `lag`, `rms`, `flat` |
| POST | `/api/findme` | `{"start": true, "el": true/false, "at_el": 0–90}` starts it (409 with `error` when it cannot), `{"stop": true}`, `{"delete": id}`. **Moves the antenna.** While it runs, `/api/set` refuses the gain and AGC keys with 409. Refused with 403 from a page of another host |
| GET | `/api/memories` | all memories |
| POST | `/api/memories` | add: `{"name", "group" or "groups", "freq_hz", "mode", "bw"}` and optionally `"fav"`, `"decoder"`, `"record"` (`"off"` default, `"on"`, `"sq"` or `"asq"`: recording started at recall), `"note"`, `"color"`, `"tag"`, `"lat"` and `"lon"` (location of the station, decimal degrees, both or neither; `null` = none); returns the new memory with its `id`. Name up to 80 characters, group up to 40, frequency 0–1766 MHz, `bw` clamped to the mode's range. With `dab_channel` the frequency is the centre of that channel and the mode `DAB`; the mode `DAB` without `dab_channel` takes the channel whose centre is within 10 kHz of `freq_hz` (400 if none) |
| PATCH | `/api/memories/<id>` | change any of `{"name", "groups", "group", "freq_hz", "mode", "bw", "fav", "dab_channel", "decoder", "record", "note", "color", "tag", "lat", "lon", "scan", "scan_sq", "scan_asq", "scan_prio"}` (`group` replaces all groups with one), or `{"groups_add": [...]}` / `{"groups_remove": [...]}`; the memory is checked like a new one (400 with `error` if invalid, `bw` clamped to the mode's range). `dab_channel` sets the frequency to the centre of the channel (mode `DAB`), `null` or `""` removes it; a `mode` other than `DAB` without `dab_channel` removes it too. Returns the changed memory |
| POST | `/api/memories/bulk` | several memories at once: `{"ids": [...], "changes": {...}}` applies the same changes (the fields of PATCH, e.g. `{"groups_add": ["HAM"]}`, `{"fav": true}` or `{"color": "#ff8800"}`) to each, all or none; returns `{"changed": [...]}`. `{"ids": [...], "delete": true}` deletes them; returns `{"deleted": n}`. Unknown ids are ignored |
| GET | `/api/memory_groups` | every group, by name: `[{"name", "note", "count"}]` (groups of `data\memory_groups.json` and those used by memories) |
| POST | `/api/memory_groups` | group editor, `{"action": ...}`: `"add"` `{"name", "note"}`, `"note"` `{"name", "note"}`, `"rename"` `{"name", "new"}`, `"copy"` `{"name", "new"}` (copies of its memories in the new group), `"delete"` `{"name", "delete_memories": true/false}` (memories in no other group are deleted, or kept without a group), `"merge"` `{"names": [...], "into", "note"}` (`note` optional: the notes are joined). Returns `{"groups", "memories"}`; 400 with `error` (e.g. the name exists) |
| POST | `/api/memories/preview` | reads memories for an import list, **without saving**: `{"format": "auto", "text", "filename"}` (any supported file, recognised by its content: RADIMCOM JSON / CSV, SDR# `frequencies.xml`, SDR++ frequency manager JSON, gqrx `bookmarks.csv`, CHIRP CSV), `{"format": "sdrsharp", "path"}`, `{"format": "sdrsharp_xml", "text"}`, `{"format": "json", "data"}` (a RADIMCOM export) or `{"format": "csv", "text"}`. Returns `{"entries", "groups", "files", "format"}` (`format`: name of the format found): each entry as a memory with `"duplicate"` (name of a memory on the same frequency and mode, or `""`), or with `"error"` |
| POST | `/api/memories/import_entries` | adds `{"entries": [...], "groups": [{"name", "note"}]}` (entries as for POST `/api/memories`); all or none (400 names the wrong entry). Group notes are added for new groups and for groups without a note. Returns `{"added": [...]}` |
| DELETE | `/api/memories/<id>` | delete |
| POST | `/api/memories/import` | import from SDR#: `{"path": "C:\\SDRSharp"}`. Reads `frequencies.xml` in the folder and in profile subfolders (e.g. `Instances\Profile1`), or a single profile folder / `frequencies.xml`. Duplicates (same frequency and name) are skipped. Returns `{"added", "skipped", "files", "errors"}` |

`POST /api/memories/import_json` imports a RADIMCOM export in one step (a list, or `{"groups", "memories"}` from the editor): each entry needs `freq_hz` (or `dab_channel`) and `mode`, and every imported memory gets a new `id`. Duplicates (same frequency and name) and invalid entries are skipped. Returns `{"added", "skipped"}`.

Export (MEMORIES tab → EXPORT) is done in the browser from `GET /api/memories` and `GET /api/memory_groups`.

## Recordings

The MP3 files of REC / REC SQ in the recordings folder (default `data\recordings`, set in SETTINGS › GENERAL › RECORDINGS) (RECORDINGS tab). The folder is shared by all VFOs, so every VFO port gives the same list.

| Method | Path | Meaning |
|---|---|---|
| GET | `/api/recordings` | `?kind=rec` (default, MP3 of REC / REC SQ) or `?kind=scan` (MP3 of the scanner, older ones WAV, subfolder `scan`); the files, newest first: `[{"name", "size", "mtime", "secs", "hz", "mode", "start", "memory", "writing"}]` (`secs` from the size at 128 kbps; `hz`, `mode`, `start` (`YYYY-MM-DD HH:MM:SS`, local time) and `memory` from the file name, empty for a foreign file; `writing` = being recorded now) |
| GET | `/api/recordings/<name>` | the file, `?kind=` as above (`audio/mpeg` or `audio/wav`, Range requests work) |
| DELETE | `/api/recordings/<name>` | delete, `?kind=` as above; 400 with `error` for a file being written or an unknown name |
| GET | `/api/antennas` | antennas of the station (SETTINGS › GENERAL › ANTENNAS): `{"antennas": [{"id", "name", "type", "ranges", "pol", "gain_dbi", "outdoor", "height_m", "rotor", "chain", "note"}], "types", "polarizations"}`; `ranges` = the bands `[[lowest Hz, highest Hz], …]` (several for a multiband antenna, `[]` = not given), `null` = not given |
| POST | `/api/antennas` | `{"antennas": [...]}` replaces the whole list (max. 50; an antenna without `id` gets one from its name); 400 with `error` for a missing name, unknown type / polarization or a band with lowest ≥ highest frequency; only from this RADIMCOM page (403 otherwise). Saved in `data\antennas.json`, shared by all VFOs. The antenna of a VFO: `/api/set` `{"antenna": "<id>"}` (`""` = none), in the status as `antenna` |
| GET | `/api/recording_folder` | `{"folder", "custom", "default"}`: the folder in use, the one set (`""` = default) and the default `data\recordings` |
| POST | `/api/recording_folder` | `{"folder": "<full path>"}` sets it (created if missing, must be writable), `""` = back to the default; 400 with `error` for a relative or unusable path; only from this RADIMCOM page (403 otherwise). Saved in `data\recordings.json`, all VFOs use it at once |

## Scan

Scanner of the VFO (SCAN tab, `scanner.py`). It runs in the receiver of the VFO; `/api/state` and the `status` event carry `scan` (the fields of GET without `list`, `excluded_list` and `log`).

| Method | Path | Meaning |
|---|---|---|
| GET | `/api/scan` | `{"on", "paused", "state"` (`off` / `search` / `listen` / `peek` / `hold`), `"opts", "rate"` (channels measured per second), `"channels", "windows", "window", "excluded", "locked", "stored", "message", "range"` (`[from, to]` Hz of a range scan), `"locked_f"` (Hz of the channels locked out), `"rec_file"` (WAV being written), `"cur"` (channel heard: `{"id", "name", "freq_hz", "mode", "power", "level", "prio"}` or null), `"list"` (memories: every channel; range: the channels heard, active or locked, at most 400: `{"id", "name", "freq_hz", "mode", "power", "floor", "level", "active", "hits", "last", "locked", "lock_s"}`, dBFS), `"excluded_list"` (`[{"id", "name", "freq_hz", "mode", "why"}]`, at most 200), `"log"` (the last 200 activities of this VFO), `"saved_opts"`, `"presets"}` |
| POST | `/api/scan` | `{"action": "start", "opts": {...}}` starts (409 while DAB / VDL2 / ISM / HFDL / AIS is on, 400 without a channel or with more than 20000 grid channels); `"stop"`, `"pause"`, `"resume"`, `"skip"` (5 min), `"lockout"` (until stop), `"step"` with `"dir": 1 / -1`, `"opts"` (only saves). Options: `"source"` (`all` / `fav` / `group` / `range` / `view`), `"group"`, `"from_hz"`, `"to_hz"`, `"step_hz"`, `"mode"`, `"bw"` (range / view), `"pick"` (`next` / `strongest`), `"asq"` (bool), `"margin"` (1–30 dB), `"resume"` (`delay` / `carrier` / `time`), `"hang_s"` (0–60), `"time_s"` (1–600), `"prio_s"` (0–60, 0 = no look into other windows), `"carrier_min"` (0–120, 0 = off), `"rec"`, `"log"`, `"store"` (bool); saved in the VFO config (`scan`) |
| GET | `/api/scan/log` | activities of all VFOs from `data\logs\scan_YYYY-MM-DD.csv`, newest first: `?days=1..365`, `?limit`, or `?session=<id>` (only that scan session, over all kept days); `{"days", "session", "rows": [{"time_utc", "vfo", "freq_hz", "name", "mode", "duration_s", "max_dbfs", "snr_db", "file", "note", "session"}], "fields"}` |
| GET | `/api/scan/heatmap` | occupancy from the log, `?days=1..365` or `?session=<id>`, `?top=60`: `{"days", "rows": [{"freq_hz", "name", "mode", "total", "count", "hours": [24 × seconds, local time]}]}` |
| GET | `/api/scan/rec/<file>` | a recording of an activity (MP3, older ones WAV; subfolder `scan` of the recordings folder) |

Scan session: GET `/api/scan` also returns `"session_id"` (and `"session"` of the running scan). A START whose source differs (memories: `source` + `group`; range / view: from, to, step, mode, bw) begins a new session; POST `{"action": "clear"}` begins one by hand and returns `{"ok", "session_id"}`. More POST actions: `{"action": "lock" | "unlock", "id": <channel id>}` (one channel out until STOP / back in). Options: `"mem"` (`all` / `fav` / `group`: the memory source kept while `source` is `range` / `view`), `"keep_days"` (1–365, default 31: older logs and WAV recordings of the scan are deleted at server start and at START); `"log"` is gone (always written).

The memory fields used by the scan: `"scan"` (false = never scanned), `"scan_sq"` (own level −120…0 dBFS or null), `"scan_asq"` (own ASQ margin 1–30 dB or null), `"scan_prio"` (0 / 1), set by PATCH `/api/memories/<id>`. Search & store adds memories in the group `Scan YYYY-MM-DD` and sends the event `memories`.

## Vector maps

Airspaces, airports, navaids, reporting points and obstacles drawn on the decoder maps (`vectormaps.py`, `static/vectormaps.js`). The data is downloaded from openAIP per country (the API has no area filter) and kept in `data\vectormaps\<source>_<CC>.json`, one folder for all VFOs, so the maps work offline. Each file is a GeoJSON FeatureCollection with the properties `kind` (`airspace` / `airport` / `navaid` / `point` / `obstacle` / `tx` / `chan` / `own`), `cat` (the part: `CTR`, `TMA`, `R`, ... / `intl`, `civil`, ... / `VOR-DME`, `NDB`, ...), `name`, `ident`, `cls` (ICAO class or `SUA`), `freq` (`[{"f": MHz, "name", "type"}]`), `lower` / `upper` (`{"v", "u": "ft" | "m" | "FL", "ref": "GND" | "MSL" | "STD"}`), `elev`, `height` (m), `src`, `srcId`, and `hidden: true` for an object hidden by the user. The root object holds `"radimcom": {version, name, source, country, fetched, license, attribution, view}`; `view` = `{on, cats, lbl, maxFL, style}` is what is shown (`style`: `{"kind.cat": {"c", "w", "d", "o", "fc", "fo", "r", "sym", "lc", "ls", "lz", "sz"}}`, only what differs from the defaults) (the same in all files except `on`).

| Method | Path | Meaning |
|---|---|---|
| GET | `/api/vectormaps` | `{"maps": [{"id", "name", "source", "country", "fetched", "stale"` (older than 28 days), `"license", "attribution", "n", "size", "cats": {kind: {cat: count}}, "geo": {"point", "line", "area"}}], "view": {"cats", "lbl", "maxFL", "srcs": {source: on}, "maps": {id: on}, "hidden": [keys], "stored"}, "staleDays"}` |
| GET | `/api/vectormaps/<id>` | the GeoJSON of a map |
| DELETE | `/api/vectormaps/<id>` | removes a downloaded map |
| POST | `/api/vectormaps/openaip` | `{"country": "SK"}` downloads that country from openAIP (key from `data\mapkeys.json`) and answers `{"map": {...}}` as in the list; what was shown and hidden is kept. 400 without a key or with a wrong country, 502 when openAIP fails |
| POST | `/api/vectormaps/ourairports` | `{"country": "SK"}` cuts that country out of OurAirports (airports with frequencies and runways, navaids, runway strips as kind `aero` part `runway`; the world CSV files kept a day in `data\vectormaps\_ourairports`) and answers `{"map": {...}}`; 400 when the country has nothing, 502 when OurAirports fails |
| POST | `/api/vectormaps/osm` | `{"country": "SK"}` downloads the transmitter sites of that country from OpenStreetMap (Overpass API) as kind `tx` (parts `bcast`, `radar`, `ham`, `comm`, `mobile`; `operator`, `height`) and the aerodrome layout as kind `aero` (parts `aerodrome`, `runway`, `apron`, `taxiway`, `helipad`; runways and helipads without an area become strips of their width) and answers `{"map": {...}}`; 400 when there are none, 502 when Overpass fails or is busy |
| POST | `/api/vectormaps/ifr` | `{"country": "CZ"}` downloads the IFR waypoints of that country as map `ifr_<CC>`, kind `wpt` (parts `enroute`, `terminal`): the EUROCONTROL FRA points of its FIRs (`fra`, `fraRole` E/X/I, `fraAD` A/D, `arr`, `dep`, `fl`, `fraArea`, `airac`; the xlsx kept a day in `data\vectormaps\_eurocontrol`) and, for SK, DE, AT, FI, the national INSPIRE service (`fir`, `valid`); answers `{"map": {...}}`; 400 for a country with no waypoints, 502 when the services fail |
| POST | `/api/vectormaps/memories` | makes the map `memories` of the MEMORIES channels with a location (kind `chan`, one part per first group, the group names in `radimcom.catNames` and in the list as `catNames`); GET `/api/vectormaps` makes it again when `memories.json` changed |
| POST | `/api/vectormaps/file` | `{"name", "geojson"}` stores an own file as the map `file_<name>` (the same name replaces it); objects with a known `kind` and `cat` keep them, the others become kind `own` with the parts `area` / `line` / `point`; answers `{"map": {...}}`, 400 without objects, 413 over 30 MB |
| POST | `/api/vectormaps/fua` | downloads the activated airspaces of Slovakia (LPS SR, gis.lps.sk/vfrm: AUP / UUP and national areas) as the map `fua_SK`, kind `fua` (parts `active`, `planned`; `start`, `end` UTC, `lower`, `upper`, `type`, `activity`), and answers `{"map": {...}}`; while it exists `GET /api/vectormaps` has it downloaded again in the background every 2 minutes; 502 when the site fails |
| POST | `/api/vectormaps/note` | `{"key": "openaip:<id>", "name", "note"}` stores the own name and note of an object (key `src:srcId` as in `hidden`; both empty removes them) in `data\vectormaps_notes.json` and answers `{"notes": {...}}`; `GET /api/vectormaps` also answers `notes` |
| POST | `/api/vectormaps/view` | `{"cats": {"kind" or "kind.cat": bool}, "lbl": {kind: bool}, "maxFL", "style", "srcs": {source: bool}, "maps": {id: bool}, "hidden": ["<src>:<srcId>", ...]}` stores what is shown into every map file (only the files that change are rewritten); answers `{"view"}` |

## Community (community.py)

The account and the connection to the community server; its protocol is in [server/README.md](../server/README.md). The POST requests
work only from the page of this RADIMCOM and answer the same as `GET /api/community`.

| Method | Path | |
|---|---|---|
| GET | `/api/community` | the account, what is shared and the connection; never the password or the token |
| POST | `/api/community` | what is shared: `share`, `receive`, `listed`, `share_vfo`, `connect` (bool), `prec` (`grid6` / `grid4` / `exact` / `hidden`), `qth`, `msg`, `device` (name of this PC, 1–20 of `A-Z a-z 0-9 _ -`, not `Pi-…`) |
| GET | `/api/community/info` | the terms of the server |
| GET | `/api/community/dec` | `?kind=adsb\|sonde\|ism&since=N`: the decoded data of the other members, `{"on", "n", "msgs"}`; subscribed only while asked |
| GET | `/api/community_out` | on a VFO, from this PC only: `?kinds=adsb,sonde,ism,fr24`, the new decoded data of its own receivers for the launcher to send |
| GET | `/api/community/users` | the state; with `?rev=N` of the last answer also the members when something changed. `devs` of a member = its devices: `host`, `pi`, `up`, `ts` |
| GET | `/api/community/user/<userid>` | one member with `devs` and the `vfos` of each; 404 when not in the list |
| GET | `/api/community/vfo` | sharing of the VFOs with the members: `why` (empty = ready), `ip`, `ports` (`{"5555": true}` = reachable), `error`, `blocked` |
| POST | `/api/community/vfo/listen` | `{"uid", "host", "vfo"}`: asks the owner, tries the connection and offers the VFO in SDR SOURCES; the answer is its device |
| POST | `/api/community/vfo/block` | `{"uid", "on"}`: a member may not listen to any VFO here |
| POST | `/api/community/vfo/ticket` | from this PC only: `{"src": "cmty:…"}` → `{"addr", "ticket"}` for a VFO process |
| POST | `/api/sources/return` | `{"vfo"}`: the VFO that listens to a member gets its own source and settings back |
| POST | `/api/community/register`, `activate`, `password`, `ask_key`, `delete`, `forget` | the account |

## Remote dongle servers (rtltcp)

### POST /api/rtltcp/community

The optional community mode of a server (rtltcp-manager 1.5.2+, see [Community](../docs/community.md)); only from the page of this
RADIMCOM and only for a server of `vfos.json`.

```json
{"server": "192.168.1.50", "action": "get" | "send" | "off", "settings": {…}}
```

- `get`: the saved settings (`server`, `port`, `tls`, `tls_verify`, `user`, `userid`, `grid6`, `prec`, `decoders`, `ctl_enabled`, `has_password`; never the password).
- `send`: saves `settings` in `data\rtltcp_community.json` and sends them to the server, which switches the community on. An empty password keeps the saved one.
- `off`: the server leaves the community.

The manager takes the same settings at `POST /community` (and shows them, without the password, at `GET /community` and as `community` in `/status.json`).

## Examples

```bash
# VFO list
curl http://localhost:8434/api/vfos

# state of VFO A
curl http://localhost:8441/api/state

# tune VFO C to PMR01, FM 12.5 kHz
curl -X POST http://localhost:8443/api/set -H "Content-Type: application/json" -d "{\"tune_hz\":446006250,\"mode\":\"FM\",\"bandwidth\":12500}"

# FT8 decoder on VFO A on
curl -X POST http://localhost:8441/api/set -H "Content-Type: application/json" -d "{\"ft8\":true}"

# add a memory
curl -X POST http://localhost:8441/api/memories -H "Content-Type: application/json" -d "{\"name\":\"CB19\",\"group\":\"CB\",\"freq_hz\":27185000,\"mode\":\"FM\",\"bw\":10000}"

# star a memory
curl -X PATCH http://localhost:8441/api/memories/<id> -H "Content-Type: application/json" -d "{\"fav\":true}"

# follow the events
curl -N http://localhost:8441/api/events
```

```python
import json, urllib.request

def api(port, path, body=None, method=None):
    req = urllib.request.Request(f"http://localhost:{port}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))

print(api(8441, "/api/state")["tune_hz"])
api(8443, "/api/set", {"tune_hz": 145500000, "mode": "FM"})
```

## Security

The API has no login. It listens on all network interfaces (`host` 0.0.0.0, can be changed in `data\vfos.json` /
config). Anyone on the network can tune the receivers, change memories or, with TX enabled, key the LimeSDR. Use it on a
trusted network only.

Web pages of other hosts are refused with `403` (`webguard.py`), so that a page of a stranger opened in a browser of your
network cannot use the API:

- a foreign `Origin` header, or `Sec-Fetch-Site: cross-site` without an `Origin`; a page on the same host may use it from any port,
- a `Host` name that is not local. An IP address, a name without a dot and names such as `radio.local`, `radio.lan` or
  `radio.fritz.box` always pass.

Programs (curl, Python, Home Assistant …) send no `Origin` and work as before. A name of your own goes into
[`allowed_hosts`](../docs/configuration.md#vfosjson-assigning-dongles-to-vfos).
