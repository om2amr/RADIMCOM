[← README](../README.md)

# RADIMCOM documentation

| Page | Contents |
|---|---|
| [Installation and running](installation.md) | the setup and RADIMCOM.exe (app window, tray), requirements, drivers (Zadig, D3XX), running from the sources, third-party DLLs |
| [rtltcp-manager](rtltcp-manager.md) | the service on a Raspberry Pi that serves RTL-SDR dongles (rtl_tcp, SPY Server), runs decoders on the Pi, publishes to MQTT; install script, files, HTTP and LAN MQTT |
| [Community (Pi)](community.md) | optional sharing of what a Pi server decodes (ADS-B, ISM, radiosondes) with the community MQTT server: settings, topics, message format, commands |
| [Features](features.md) | the complete feature list |
| [Community (Pi)](community.md) | optional sharing of what a Raspberry Pi server decodes with the community MQTT server: topics, message format, settings, commands |
| [Remote dongles](remote-dongles.md) | dongles on a Raspberry Pi over the network: rtl_tcp and SPY Server, install script, rtltcp-manager, diagram |
| [QRM – local interference remover](qrm.md) | a second antenna as the reference: the comb of switching supplies taken out of the whole I/Q band, DEEP, the reference antenna, limits, cost |
| [Shortwave (HF) with an upconverter](hf-upconverter.md) | LO of common upconverters, CONV / BYPASS, setup |
| [Controls](controls.md) | tuning, VFO window, frequency display, function keys, SETTINGS, MEM |
| [Configuration](configuration.md) | `vfos.json`, SDR SOURCES, network sources (rtl_tcp, SpyServer), VFO chaining, `setup_sdr.py`, TX with LimeSDR, `eeprom_tool.py`, import from SDR#, HTTP API |
| [Propagation (PROP)](propagation.md) | space weather, HF bands at the station for the next 24 h, ionosondes, magnetogram, aurora oval, FT8 BAND TEST |
| [Yaesu FT-897](ft897.md) | CAT follow of a VFO, PTT, HIGH SWR guard, MIC (voice from the page), TUNE, ATUNE (a tuner learns a whole band), FT8 TX like WSJT-X, HUNT, repeater shift, CTCSS / DCS, CAT log |
| [HAMLOG](hamlog.md) | the station log: FT8 QSOs by themselves, typed-in QSOs, imports, ADIF export, QRZ.com, QSL (LoTW, eQSL, QRZ.com), eQSL AUTO UPLOAD, DX spot, CONTEST log (Cabrillo / EDI), SPEC + WF |
| [Mobile page (/m)](mobile.md) | a light page for a phone: one VFO, waterfall, audio as MP3, memories |
| [Satellite tracking](satellites.md) | passes, map, Doppler correction, K3NG rotor, rotor control map (RCTRL), FIND_ME |
| [Development](development.md) | block diagram, files, the `data\` folder, backup and upgrade |

Decoders:

| Page | Contents |
|---|---|
| [CW](decoders/cw.md) | Morse decoder and skimmer (up to 16 stations at once, 64 in the whole visible spectrum), soft decisions |
| [Aircraft data link](decoders/aircraft.md) | ACARS, VDL2, CPDLC, ADS-C |
| [POCSAG](decoders/pocsag.md) | pager messages, 512 / 1200 / 2400 Bd, error correction |
| [HFDL](decoders/hfdl.md) | aircraft data link on HF (2.9–22 MHz) via dumphfdl |
| [SONDE](decoders/sonde.md) | radiosondes (weather balloons) on 400–406 MHz: RS41, DFM, M10, M20, MULTI, map, history |
| [AIS](decoders/ais.md) | ships on 161.975 / 162.025 MHz, own GMSK decoder, map |
| [ADS-B](decoders/adsb.md) | aircraft on 1090 MHz, own Mode S / ADS-B decoder, map |
| [ATC speech to text](decoders/atc.md) | **experimental:** the airband voice written as text by a local Whisper model, callsigns matched to the aircraft, ADS-B prompt; heavy on the CPU |
| [COMPOSITE map](composite.md) | positions from the decoders of all VFOs on one map, joined aircraft, history, feed format |
| [DAB / DAB+](decoders/dab.md) | digital broadcast radio via welle-cli |
| [DSD](decoders/dsd.md) | digital voice (DMR, P25, D-Star, YSF, NXDN, …) via DSD-FME |
| [FREEDV](decoders/freedv.md) | digital voice of radio amateurs on HF (RADE V2 / V1): receiving, transmitting, FreeDV Reporter |
| [ISM](decoders/ism.md) | 433 / 868 MHz devices via rtl_433 |
| [CELLS](decoders/cells.md) | GSM, LTE and NB-IoT cells: the information the base stations broadcast, sweep of the mobile bands, own decoder |
| [TETRA](decoders/tetra.md) | experimental: cells, timeslots, calls, messages and clear voice of a TETRA base station, no decryption |
| [GPS](decoders/gps.md) | GPS L1 C/A: satellites, position fix, GPS time, SYNC PC, clock error of the dongle, via pocket_trk of PocketSDR |
| [METEOR-M](decoders/meteor-m.md) | pictures of the weather satellites Meteor-M N2-3 and N2-4 (LRPT, 137 MHz), borders, on a 3D globe |
| [MSK144](decoders/msk144.md) | Meteor scatter (MSK144) on 6 m and 2 m, own decoder, no PC clock needed |
| [GRAVES](decoders/meteors.md) | Echoes of the GRAVES radar (143.050 MHz): meteors per hour and day, head echoes (also faint ones), satellites and aircraft told apart by their physics and identified, fine waterfall, sound, recordings |
| [NAVTEX](decoders/navtex.md) | Maritime safety information on 518 / 490 / 4209.5 kHz and HF MSI, own SITOR-B decoder |
| [Q65 / JT65](decoders/q65.md) | The slow weak-signal modes of WSJT-X via jt9 (HF, scatter, EME) |
| [BPSK](decoders/bpsk.md) | BPSK satellite telemetry 1200–9600 Bd (FUNcube family, AX.25) |
| [LQ8](decoders/lq8.md) | LQ8 (HB9IPH): the signal of FT8, a QSO in 4 transmissions; RX, TX, the live map of lq8.org, logging |
| [WSPR](decoders/wspr.md) | WSPR beacons on HF and 6 m via wsprd (WSJT-X), map, PC clock sync |
| FT8, WEFAX, CW, RTTY, SSTV, PACKET | described under [Function keys → DECODE](controls.md#function-keys) |

HTTP API: [API/API.md](../API/API.md).
