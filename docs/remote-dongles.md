[← README](../README.md) · [Documentation](README.md)

# Remote dongles (rtl_tcp and SPY Server)

An RTL-SDR dongle does not have to be plugged into the RADIMCOM PC. It can sit on a small Linux computer near the antenna
(a Raspberry Pi is enough) and send its samples over the network. RADIMCOM uses such a dongle like a USB one: a VFO gets
it in the SDR setup and the receiver, the waterfall and the decoders work the same.

![Remote dongles: PC, network and server](images/remote_dongles.svg)

Two ways to serve a dongle, chosen per dongle on the server:

| | rtl_tcp | SPY Server |
|---|---|---|
| Software | rtl-sdr-blog driver, open source, built by the install script | Airspy's server of SDR#, free but closed source, downloaded from airspy.com |
| Clients | one | up to 4 at once: the first controls the dongle, the others listen inside its band (e.g. SDR# next to RADIMCOM) |
| Sample rates | all RADIMCOM rates (1.024 … 2.4 MS/s) | the dongle's rate (2.048 MS/s by default) and its halves; decimation on the server |
| Network | 8 bit I/Q: 32.8 Mb/s at 2.048 MS/s | 8 bit at the full rate, 16 bit when decimated (1.024 MS/s: also 32.8 Mb/s, more dynamic range) |
| Gain | tuner gain, tuner AGC, RTL AGC, AGC+ | tuner gain and AGC+ (no tuner / RTL AGC) |
| Bias-tee | yes | no |
| VDL2, DAB, ISM | yes | no (they need rtl_tcp) |
| CPU on a Pi 3B+ | low | about half a core per dongle |

rtl_tcp is the default. SPY Server is worth it when the dongle should also be shared with SDR# / SDR++.

## The server

### Install

On a clean, current OS (tested: Raspberry Pi OS Lite 64-bit, Trixie, on a Pi 3B+; any current Debian based Linux):

1. Raspberry Pi Imager: Raspberry Pi OS Lite, hostname, user, WiFi and SSH set in *OS customisation*.
2. Plug in the dongles. Each one needs its **own serial number** (two dongles with 00000001 cannot be told apart):
   `rtl_eeprom -d <index> -s SDR1_060` (use a serial with a letter, digits only are read as an index).
3. Copy the `rpi` folder of RADIMCOM to the Pi and run the script:

```
scp -r rpi pi@<pi>:
ssh pi@<pi> "sudo bash rpi/install_rtltcp.sh"                 # rtl_tcp only
ssh pi@<pi> "sudo SPYSERVER=1 bash rpi/install_rtltcp.sh"     # rtl_tcp + SPY Server
```

The script (about 3 minutes on a Pi 3B+ with a fast network, most of it packages and compiling):

| Step | What |
|---|---|
| 1 packages | git, cmake, compiler, libusb, python3, curl … |
| 2 driver | builds the rtl-sdr-blog driver into `/opt/rtlsdr-blog` (works with V3, V4 and generic dongles); a librtlsdr already on the system stays untouched |
| 3 DVB-T off | blacklists the kernel TV driver that would grab the dongles |
| 4 service | user `rtltcp`, `/opt/rtltcp/rtltcp_manager.py`, systemd service `rtltcp-manager`, `/etc/rtltcp`, sudoers rule for reboot / poweroff |
| SPY Server | with `SPYSERVER=1`: downloads the build for the CPU (arm64, arm32 or x64) from airspy.com into `/opt/spyserver` |
| 5 check | lists the dongles and their ports |

Running it again updates everything and keeps `/etc/rtltcp`. SPY Server needs glibc 2.34 or newer: it does not run on
Raspberry Pi OS 11 (Bullseye) or older.

SPY Server is Airspy's software with Airspy's terms; it is not part of RADIMCOM and is never copied into it. The script
only downloads it from airspy.com when asked.

### rtltcp-manager

The service looks at the USB bus every 3 s and keeps one server running for every dongle:

- a new dongle gets the next free port from 1234 and keeps it (`/etc/rtltcp/ports.conf`), whichever USB socket it is in;
- the dongle is served by rtl_tcp or spyserver as `/etc/rtltcp/servers.conf` says (default rtl_tcp);
  the spyserver port is the rtl_tcp port + 4321 (1234 → 5555, 1235 → 5556);
- for spyserver it writes `/etc/rtltcp/spyserver/<serial>.config` from `spyserver.template` plus its own lines (port,
  device, rate). spyserver opens an RTL dongle only by its librtlsdr index, so the manager looks the index up by the
  serial and restarts the spyservers when a dongle is plugged in or out;
- a server that dies is started again; an rtl_tcp whose client stopped answering for 10 s is restarted, so the client
  can connect again (rtl_tcp takes only one client);
- it measures the data rate, WiFi signal, CPU, temperature, power (under-voltage) and the clock.

HTTP on port 1233 (JSON; the POSTs only from private addresses and only as `application/json`):

| Request | |
|---|---|
| `GET /dongles.json` | dongles: serial, USB path, product, `server` (rtl_tcp / spyserver), `port`, `running` |
| `GET /status.json` | the computer: model, OS, CPU, RAM, disk, temperature, power, network, clients, 10 min history |
| `POST /server` | `{"serial": "SDR2_101", "server": "spyserver"}`: switches what serves the dongle |
| `POST /restart` | `{"serial": …}`: restarts the server of one dongle |
| `POST /update` | `{"code": …}`: installs a newer rtltcp_manager.py (`UPDATE=1`) |
| `POST /power` | `{"action": "reboot" \| "poweroff"}` (`POWER=1`) |

Like rtl_tcp itself, nothing has a password: keep the server in your own network.

**Version numbers of the manager.** Since the branch 1.4beta4 the manager is numbered by the RADIMCOM branch plus a patch
counter: **1.4.N** (1.4.1, 1.4.2 … 1.4.10). The older managers have two parts (1.7, 1.9, 2.0 … 2.5): RADIMCOM counts them as
older than every 1.4.N, so a Pi with an old manager is offered the UPDATE to 1.4.1 and, after it, nothing until 1.4.2.
Features are asked by name (`RTL_CAPS` in `static/app.js`: the first manager that has the feature, 1.4.1 and newer have all of
them); a key that needs a newer manager says "Needs rtltcp-manager 1.4.1 or newer". The rule is tested by
`tests/test_rtltcp_version.py` (Python and node).

**RADIMCOM 1.6** changed the manager (no commands from web pages, LISTEN between your own devices) but not its number, 1.5.7. A Pi
with an older manager gets it with UPDATE; a Pi that already has 1.5.7 is not offered one: copy the `rpi` folder of 1.6 to it and run
`install_rtltcp.sh` again ([above](#install)), the settings in `/etc/rtltcp` stay.

### Files on the server

| Path | |
|---|---|
| `/etc/rtltcp/rtltcp.conf` | settings: `FIRST_PORT`, `HTTP_PORT`, `BUFFERS`, `STALL_S`, `IGNORE` (serials left to other programs), `POWER`, `UPDATE`, `SPYSERVER`, `SPY_PORT_OFFSET`, `SPY_RATE`, `SPY_CLIENTS` |
| `/etc/rtltcp/ports.conf` | serial = rtl_tcp port |
| `/etc/rtltcp/servers.conf` | serial = rtl_tcp \| spyserver |
| `/etc/rtltcp/spyserver.template` | the rest of the spyserver config (initial gain, FFT, buffers) |
| `/etc/rtltcp/profiles.json` | 1.8+: the profile of each dongle (serial -> name, ppm, upconverter, sample rate, server after boot, antenna, decoders after boot, note), set from REMOTE DONGLES › EDIT; written atomically, kept by UPDATE |
| `/usr/local/sbin/rtltcp-sys` | 2.0+: the root helper of UPDATES (owned by root, the service user cannot change it; fixed actions only) |
| `/etc/rtltcp/syskey` | 2.0+: the key RADIMCOM sends with POST /sys/... (enable_sysupdate.sh makes it; readable by the service user only) |
| `/var/lib/rtltcp-sys/check.json` | 2.0+: the result of the last CHECK / UPGRADE / RECOVER (time, ok, upgradable, package names, MB to download, how long apt-get update and the job took, interrupted dpkg) |
| `/var/lib/rtltcp-sys/upgrade.log` | 2.1+: the output of the last UPGRADE |
| `/etc/rtltcp/sysjob.json` | 2.1+: the job running now (left there when the manager stops during it: marked as cut off at the next start) |
| `/usr/bin/dump1090-mutability` | 2.4+: the ADS-B decoder (apt package, installed by INSTALL ADS-B; its own service is masked) |
| `/dev/shm/rtltcp-adsb/<serial>/` | 2.3+: aircraft.json / stats.json of the running decoder (in RAM, rewritten every 2 s) |
| `/etc/rtltcp/boot_id` | 1.9+: the boot whose profile boot state was applied (so a restart or UPDATE of the service does not apply it again) |
| `/opt/rtlsdr-blog` | driver and tools (`rtl_test`, `rtl_eeprom` …; stop the service before using them on a served dongle) |
| `/opt/spyserver` | spyserver and its original `spyserver.config.dist` |
| `/opt/rtltcp/rtltcp_manager.py` | the service (`.prev` = the version before the last update) |
| `/opt/rtltcp/community_pi.py` | 1.5.2+: the optional community mode (see [Community](community.md)); the manager runs without it. UPDATE sends it with the manager |
| `/etc/rtltcp/mqtt.json` | 1.4.6+: the LAN MQTT broker of this server (mode 600) |
| `/etc/rtltcp/community.json` | 1.5.2+: the community settings, `{"on": false}` until they are set up (mode 600) |

Log: `journalctl -u rtltcp-manager -f`. After editing a file: `sudo systemctl restart rtltcp-manager`.

## In RADIMCOM

- **SDR setup › Network dongles:** `192.168.1.50` (all dongles of that server's rtltcp-manager), `host:1234` (one plain
  rtl_tcp) or `host:5555` (one plain spyserver), separated by commas. The dongles appear in the device list
  (dashed tag) and are given to VFOs like USB ones.
- **SETTINGS › REMOTE DONGLES:** one card per server: link, ping, CPU, RAM, power, clock, charts (data rate, ping, WiFi),
  the dongles with their VFO, data rate and the share of samples that arrive. Keys: **RESTART** (one dongle),
  **UPDATE** (newer rtltcp-manager),
  **RESTART SERVER**, **SHUTDOWN**. What serves a dongle is chosen in its profile (EDIT › *Mode*).
- **Finding servers in the LAN:** rtltcp-manager 1.7+ sends one small UDP broadcast every 10 s to port 1232
  (`{"rtltcp_manager": 1, "host", "port", "version", "dongles"}`). RADIMCOM listens on UDP 1232 and shows every server
  heard in the last 60 s that is not in SDR SOURCES yet, with the tag FOUND IN LAN; it sends nothing and does not scan.
  Older managers and plain rtl_tcp do not announce: the **SCAN LAN** key scans the local /24 once (ports 1233–1240),
  only when pressed. Windows Firewall must allow inbound UDP 1232 for RADIMCOM's python.exe (allow it when Windows
  asks on the first start).
- **Dongle profile (rtltcp-manager 1.8+):** the **EDIT** key in the Profile column of a dongle opens a small dialog:
  name (up to 30 characters, 1.9) and a note (up to 120 characters) on top, then the block **ANTENNA** (name, type as in
  SETTINGS › GENERAL › ANTENNAS, frequency range, gain in dBi) and the block **SERVER / DECODER**: a drop-down *Mode* (rtl_tcp /
  SPY SERVER / ADS-B 1090 MHz / ISM 433 / 868 MHz), with only the fields that choice uses (PPM always; rtl_tcp and
  SPY Server: sample rate and upconverter; the decoders: their settings) and **After boot**. The sample rate (a list: VFO default, 1.024 / 1.536 / 2.048 / 2.1 (VDL2) / 2.4 MS/s, the rates of RADIMCOM; each with
  its data rate, 16 bits per sample: 16 / 25 / 33 / 34 / 38 Mb/s; stored as `bandwidth_hz`, the manager 1.9 accepts only
  these; an older odd value loads and shows as VFO default; an amber note under it when all running dongles of the
  server at their profile rates (2.048 where none) need more than 65 % of its link speed (`link.bitrate_mbps` of
  status.json), on a Pi 1 / Zero (`model`; Ethernet on the USB 2.0 of the dongles) more than 60 Mb/s; only a warning).
  **Start after save** (next to SAVE, on by default): SAVE also starts the chosen mode on the Pi at once (switches the
  server, starts a stopped dongle, restarts a running decoder so it takes the new settings; it asks first when a VFO
  would lose the dongle); unchecked, the profile is only saved.
  SAVE sends it to the manager (`POST /profile {"serial", "profile"}`, only JSON and only from the LAN, values checked and
  clamped there); it keeps it in `/etc/rtltcp/profiles.json` and lists it as `"profile"` of the dongle in
  `/dongles.json` and `/status.json` (older RADIMCOM versions ignore it). A VFO that gets the dongle as a **new source**
  in SDR SOURCES takes it over: ppm, upconverter (starts on HF), bandwidth and the antenna (an antenna of the station
  with the same name, else it is added to ANTENNAS). A VFO that keeps its source keeps its own settings. With a manager
  older than 1.8 EDIT is greyed: press UPDATE on its card (it installs the `rpi/rtltcp_manager.py` shipped with this
  RADIMCOM). Cost: one small JSON file on the Pi, read once at start; nothing runs for it.
- **After boot (1.9+):** the chosen server / decoder with **ON** / **OFF** / **Last state** is applied once after
  each boot of the Pi (a new boot id; not when only the service restarts or is updated). The keys START / STOP / ⇄
  change the running state at once and it lasts until the next boot; then the profile wins. "Last state" (the
  default) keeps a dongle running or stopped as it was before the reboot.
  SPY Server is offered only where the Pi has spyserver installed (manager 1.9 tells it per dongle as
  `spyserver_installed`): elsewhere the profile offers rtl_tcp only, the ⇄ key in SDR SOURCES is greyed; a boot server "spyserver" on such a Pi falls back to rtl_tcp (logged).
- **SPY Server settings of a dongle (rtltcp-manager 1.4.4+):** with *Mode* = SPY SERVER the profile has **Port** (empty =
  rtl_tcp port + 4321), **Clients** (empty = `SPY_CLIENTS`, 4), **Max kHz** (empty = the whole band), **Control** (a client
  may move the centre and set the gain, also RADIMCOM's VFO; on by default), **Directory** (the public Airspy list; off by
  default), **MHz** range, **Antenna** (empty = the profile's antenna), **Description** and the address a client types.
  They are stored as `"spy"` in profiles.json and written into `/etc/rtltcp/spyserver/<serial>.config` when spyserver
  starts; with *Start after save* a running SPY Server is restarted when they changed (it asks first when a VFO uses it).
  A profile never saved with them behaves as before. Not available, unlike RADIMCOM's own SpyServer (SETTINGS ›
  SPYSERVER): *Follow*, a separate *Gain* permission (part of *Control*) and the table of clients. Cost: no extra CPU or
  memory on the Pi (a few lines in a config file); spyserver itself costs what it did before.
- **RADIMCOM's own SpyServer on the Pi (rtltcp-manager 1.4.5+, optional):** *Server* = RADIMCOM SpyServer in the profile.
  The manager runs `spyshare_pi.py` (one process per dongle) with RADIMCOM's `spyshare.py`; RADIMCOM sends the three
  files to the Pi on SAVE (`POST /spyfiles`, only with `UPDATE=1`). Needs a Pi with 4 cores and `python3-scipy`
  (`sudo apt install python3-scipy`; the install script adds it with `SPYSERVER=1`). Adds **Gain**, **Center MHz**, the
  profile's ppm and sample rate, and a table of clients (kS/s, MHz, Mbit/s, CPU, Lost) under the dongle row. No *Follow*
  (there is no VFO). The dongle is read only while a client is connected. On the Pi the decimation filter is shorter and
  the spectrum not averaged (a little aliasing at the edges of a narrowed channel). Measured on a Pi 3B+ at 2.048 MS/s,
  one client, % of one core (Airspy's spyserver in brackets): idle 0.4 (1.4); full rate 8 bit 4 (25); full rate 16 bit 30
  (24); 256 kS/s 42 (39); 32 kS/s 40 (32); 32 kS/s with spectrum 70 (45). RAM ~115 MB (~9 MB). Airspy's stays the
  default.
- **LISTEN of the community (rtltcp-manager 1.5.5+):** members may listen to a dongle of the Pi like to a shared VFO
  ([Community](community.md#listen-to-a-dongle-of-a-pi)), with the PC switched off.
- A VFO with `serial@host` follows the switch by itself: it reconnects in a few seconds with the other protocol.
- The VFO icon is a network icon: green = running, orange = the network does not carry all samples (< 97 %), red =
  no connection, ⚡ = a server warning (under-voltage, heat) or *listen only* (another spyserver client controls the dongle).

### MQTT on the LAN (rtltcp-manager 1.4.6+)

The manager can publish its state to the MQTT broker of the LAN (RADIMCOM's SETTINGS › MQTT, or any other) and take commands from
it, so RADIMCOM finds the server by itself and Home Assistant can see and switch the dongles. Nothing runs while no broker is set.
Since **1.5.3** all topics are in the local branch `radimcom/v1/local/rtltcp/<host>` (1.5.2: `radimcom/v1/lan/rtltcp/<host>`, before: `radimcom/rtltcp/<host>`); the optional
field `prefix` of `POST /mqtt` replaces it. A saved prefix of the old default is replaced by the new default at the first start.
The branch is only for the LAN: it is never sent to the community server.

| Topic below `<prefix>` | |
|---|---|
| `online` | `1` / `0` (retained; `0` is the last will) |
| `status` | JSON of the server every 30 s (retained): version, `ip`, `port`, uptime, CPU, temperature, memory, `dongles`, `decoders` |
| `dongle/<serial>` | JSON of one dongle every 30 s (retained) |
| `adsb/<serial>`, `ais/<serial>` | decoder numbers every 30 s (retained) |
| `ism/<serial>`, `sonde/<serial>`, `ais/<serial>/message` | one JSON message of the decoder each (not retained) |
| `cmd`, `cmd/dongle/<serial>`, `cmd/power` | commands (1.4.10+): `start`, `stop`, `restart`, `server`, `reboot`, `poweroff` (`ON` / `OFF` / `RESTART` for a dongle); the answer is `cmd/result` |

With "ha" on (the default), Home Assistant MQTT discovery is published under `homeassistant/…` (a switch and a restart button per
dongle, reboot and shut down buttons, the CPU temperature).

### Community (rtltcp-manager 1.5.2+, optional, off by default)

The server can share what its decoders hear (ADS-B, ISM, radiosondes) and its state with the RADIMCOM community MQTT server. The
**COMMUNITY** row of the server card (REMOTE DONGLES › MORE INFO) sets it up: server, port, TLS, user and password, user ID, locator
and its precision, the decoders to share, and whether the community may send a short list of commands. RADIMCOM keeps the settings
once (`data\rtltcp_community.json`) and sends them to the server; the password never goes to the page. **Nothing is shared until
SEND is pressed**, and OFF stops it. Topics, message format and commands: [Community](community.md).

### System updates (rtltcp-manager 2.0+: CHECK; 2.1+: UPGRADE, RECOVER)

The server card has an **Updates** row: a state tag (DISABLED, NOT SET UP, NOT CHECKED, UP TO DATE, N UPDATES,
REBOOT NEEDED, CHECKING / UPGRADING / RECOVERING, FAILED, INTERRUPTED; the tooltip lists the packages), the time of the
last check / upgrade (and how long the last upgrade took against its estimate) or, while it runs, the progress
("setting up 12/37 · 9 min · …"; the tooltip has the last 5 log lines), and the keys **CHECK**, **UPGRADE**, **RECOVER**
(only after a failure or an interrupted dpkg) and **KEY**. **CHECK ALL** at the top starts CHECK on every ready server.

- **CHECK** runs `apt-get update` and a *simulated* `apt-get upgrade`: how many packages, how many MB to download.
  Nothing is installed. ~30 s on a Pi 3B+, several minutes on a Pi 1.
- **UPGRADE** opens a dialog first: the packages, a WARNING (the VFOs that use the server's dongles, do not switch the
  server off, no automatic restart, under-voltage and low disk space when the server reports them), the **estimated
  time** and **Stop the dongles during the upgrade** (on by default for a Pi 1 / Zero, off for newer boards; the last
  choice per server is kept in `data\rtltcp_ui.json`). The helper runs `apt-get upgrade` without questions and keeps the
  configuration files changed on the Pi (`--force-confdef --force-confold`), with `nice` and the idle I/O class, at most
  8 h, the log in `/var/lib/rtltcp-sys/upgrade.log`. It refuses with less than 300 MB free on `/`. It never restarts the
  Pi: REBOOT NEEDED then asks for the RESTART key. Stopped dongles are served again afterwards (only those that ran
  before, also when it fails). rtl_tcp itself is not an apt package (it is built in /opt/rtlsdr-blog) and is not changed.
- **RECOVER** finishes an upgrade that was cut off (power, network): `dpkg --configure -a`, then `apt-get -f install`.
- While a job runs, the manager refuses UPDATE and RESTART / SHUT DOWN (they would cut off dpkg). A manager that
  stopped during a job marks it as cut off when it starts again (FAILED, RECOVER).
- **The estimate** (minutes): `(fixed + packages × per package) × f`: on a Pi 1 / Zero / Model A, B 2–5 + 1.5–3.5 per
  package, on a Pi 2 / 3 1–2 + 0.05–0.15, on newer boards 1–2 + 0.03–0.1; `f` = the last `apt-get update` of this server
  ÷ the usual one of its class (120 / 30 / 10 s), kept within 1–3 (a slow server only makes it longer). Measured: a
  Pi 3B+ upgraded 101 packages (514 MB) in 8 min 14 s. It is only an estimate: the card shows the real time afterwards.

Setting it up:

- **New install:** `install_rtltcp.sh` / `install_rtltcp_pi1.sh` set it up and switch it on, and print
  "Key for RADIMCOM: …" at the end. `SYSUPDATE=0 sudo bash rpi/install_rtltcp.sh` installs it switched off.
- **A Pi installed before:** update rtltcp-manager (UPDATE key), copy `rpi/rtltcp-sys` and `rpi/enable_sysupdate.sh`
  to the Pi (next to each other) and run `sudo bash enable_sysupdate.sh on` (without an argument it only shows what it
  would do; `off` switches it off; `newkey` makes a new key). Running it again is safe and installs the newest helper.
- In RADIMCOM: **KEY** on the server card, paste the key, SAVE.

Security: the manager runs as the user `rtltcp` without root. sudoers lets it run exactly
`/usr/local/sbin/rtltcp-sys check|upgrade|recover` (plus reboot / poweroff as before). The helper is owned by root and
lives outside `/opt/rtltcp` (which UPDATE can rewrite), knows fixed actions only and gets no text from the network.
`POST /sys/...` needs `SYSUPDATE=1` and the key (header `X-Rtltcp-Key`, compared in constant time), and as every POST
only JSON from the local network (the key travels unencrypted in the LAN). One job at a time (a lock in the helper, a
second request gets 409). RADIMCOM keeps the keys in `data\rtltcp_keys.json` and never sends them to the page.

Cost: nothing runs while no job runs (status.json reads two small files); apt-get runs only after a key, as its own
process (on a Pi 1 ~60–100 MB RAM).

### ADS-B decoder on the server (rtltcp-manager 2.3+)

A dongle can decode ADS-B on the Pi itself instead of sending its I/Q to a VFO: the network carries a few kB/s of
aircraft messages instead of ~33 Mb/s, and RADIMCOM needs no VFO and no CPU for it. While the decoder runs it has the
whole dongle: no VFO can use it, and SDR SOURCES does not offer it.

1. **INSTALL ADS-B** (EDIT of a dongle › SERVER / DECODER; needs the Updates of the server set up: helper + KEY):
   `apt-get install --no-install-recommends dump1090-mutability` by the root helper (`rtltcp-sys install-adsb`): the
   Raspberry Pi OS / Debian trixie package with RTL-SDR input (armhf, so also the Pi 1), without lighttpd: no web page,
   no map (its static map files stay unused on the disk). Debian's readsb package (used by 2.3) has no RTL-SDR input at all
   ("Unknown device type: rtlsdr"): 2.4 installs dump1090-mutability and removes that readsb. The decoder's own service
   is masked before the install, so only rtltcp-manager runs it. A few minutes on a Pi 1, ~3 MB on the SD card. Progress
   and the result: the Updates row (INSTALLING). `rtltcp-sys remove-adsb` removes it. A readsb built with RTL-SDR
   support can be used instead: `ADSB_BIN=/usr/local/bin/readsb` in /etc/rtltcp/rtltcp.conf.
2. **EDIT** the dongle: SERVER / DECODER = ADS-B 1090 MHz, the tuner gain (49.6 dB max … AGC), After boot = ON / OFF /
   Last state. The ppm of the profile is used.
3. **▶ ADS-B** on the dongle row gives the dongle to the decoder (POST /server "adsb"), **■ ADS-B** gives it back to
   rtl_tcp. The row shows ADS-B / SBS 30003, and a small window under it the state, messages per second, all messages,
   aircraft (with a position), signal / noise, gain, CPU of the decoder, dropped samples, the last 20 aircraft (ICAO, flight, altitude, speed,
   position, RSSI, seen) and the last log line. ▾ folds the list.
4. The aircraft: the decoder sends BaseStation (SBS-1) lines on TCP 30003 and Beast on 30005. RADIMCOM adds the server to
   **SETTINGS › ADS-B RECEIVERS** by itself (AUTO, ticked) as soon as REMOTE DONGLES sees the decoder running; untick it to
   leave it out (the tick stays yours). From there the aircraft go to the COMPOSITE map and to DECODERS › ADS-B (FR24).

One ADS-B decoder per server (fixed ports). It runs with nice 10 and at most 256 MB of address space; when it exits,
the manager starts it again after 15 s (its last lines are in the small window and in `journalctl -u rtltcp-manager`).

Cost (estimates, to be measured on the Pis): the decoder at 2.4 MS/s takes about 60–80 % of the single core of a Pi 1 (the
other dongle of the same Pi may lose samples; on .228 with 182 MB RAM it is not recommended), about 15–25 % of one core of
a Pi 3, 20–40 MB of RAM. The manager reads two small JSON files from RAM at most every 2 s while RADIMCOM asks (< 1 % CPU).
RADIMCOM: one TCP connection per receiver in use, ~0.1–0.5 % CPU. Nothing runs while no dongle has the decoder.

### ISM decoder (rtl_433) on the server (rtltcp-manager 1.4.1+)

A dongle can run rtl_433 on the Pi itself: 433 / 868 MHz sensors, TPMS, remotes and meters are decoded where the antenna is,
and RADIMCOM gets a few messages a second instead of 4–8 Mb/s of I/Q (VFO ISM). Same pattern as the ADS-B decoder: one
decoder per dongle, the dongle is taken for it (no VFO can use it, SDR SOURCES does not offer it), a Pi with two dongles can
run it on both. No port, no map, nothing to set up in RADIMCOM besides the small window.

1. **INSTALL ISM** (EDIT of a dongle › SERVER / DECODER = ISM 433 / 868; needs the Updates of the server set up): the root
   helper runs `apt-get install --no-install-recommends rtl-433` (`rtltcp-sys install-rtl433`; Debian trixie / Raspberry Pi OS
   25.02, armhf, ~350 kB download, ~1 MB on the disk, no service to mask). `rtltcp-sys remove-rtl433` removes it.
2. **EDIT** the dongle: Channel 433.92 MHz (EU ISM) / 433.42 MHz (Somfy and others) / 434.42 MHz (car keys) / 868.3 MHz
   (sensors, FSK, with `-Y autolevel`) / 868.95 MHz (wM-Bus meters, with autolevel); Sample rate 250 kS/s (default, the cheapest: the RTL2832 makes it itself) or 1.024 MS/s;
   Gain (default AGC: a fixed 40 dB overloaded on .248 and heard nothing; the profile's ppm is used too); **Minimum SNR**
   (off / 6 / 9 / 12 dB: weaker messages are dropped, they are noise read as a device, e.g. a tyre sensor of a passing car;
   the window shows how many were dropped); **RAW packages** (rtl_433 `-A`: packages no decoder read become RAW rows);
   After boot = ON / OFF / Last state. Only these checked values go into the command line
   (`rtl_433 -c 0 -d :SERIAL -f … -s … -g … -p … -F json -M time:off -M level -M protocol -C si`, `-Y autolevel` at 868 MHz,
   `-A` for RAW), no free arguments.
3. **▶ ISM** on the dongle row gives the dongle to the decoder (POST /server "rtl433"), **■ ISM** gives it back to rtl_tcp.
   The small window under the row shows the state, messages per minute, all messages, devices (model + id) and models, mean
   RSSI / SNR / noise, gain, CPU of the decoder, and the last 20 rows (time, model, id, the values with units, ×N, RSSI; the
   fields are in the tooltip). The rows are merged as in the ISM tab (`ism.py`): the same message of a device again within
   60 s is one row with a count (×N, moved to the top); one packet read by two decoders of rtl_433 is one row "A / B"
   (the names are learnt as aliases); a Wireless M-Bus meter is one row for an hour with its latest message and only the useful
   fields; a RAW package (modulation guess, pulses, width, a triq.org pulse view link in the tooltip) waits 1.5 s for a decoded
   message of the same package and is shown only when none came. **DEVICES** switches to the devices heard (count, last seen, last values); ▾ folds it.
4. The manager keeps the last 200 messages in memory (`GET /decoder/messages?kind=rtl433&serial=…&since=N` returns those after
   number N) and the counters; status.json carries the numbers, the last 20 messages and 20 devices (about 12 kB).

It runs with nice 10 and at most 192 MB of address space; when it exits the manager starts it again after 15 s, twice as
late after each quick exit (up to 4 times). Its last lines are in the small window.

Cost, measured on a Pi 3B+ (.248, manager 1.4.2, 433.92 MHz, AGC, 2026-12-11): rtl_433 at 250 kS/s 4–6 % of one core (the
manager's reading of /proc), 9.9 MB RSS, 40–46 messages a minute and 30 devices in 5 minutes; at 1.024 MS/s 15–19 % of a core
and the same devices, so 250 kS/s is enough for one channel. No throttling, 43 °C. A Pi 1 is slower (about 3–4 times per
core; not measured). Nothing runs while the decoder is off. The gain matters more than the rate: a fixed 40 dB overloaded on
sensors a few metres away and decoded nothing for 5 minutes, AGC (the default) decoded at once. RADIMCOM does no extra work: the page reads the
status it reads anyway.

## Troubleshooting

| Problem | |
|---|---|
| orange icon, *network too slow* | WiFi too weak or 2.4 GHz: use 5 GHz or a cable, a lower sample rate, or SPY Server with 1.024 MS/s |
| ⚡ under-voltage | the Pi supply is too weak: 5.1 V / 2.5 A with a short cable, or the dongles on a powered USB hub |
| *spyserver cannot give 2.4 MS/s* | SPY Server has only its rate and halves: set 2.048 or 1.024 MS/s in the VFO, or change `SPY_RATE` |
| *listen only* | another client (SDR#) connected first and controls frequency and gain; RADIMCOM receives inside its band |
| dongle missing | `lsusb`; same serial twice (`journalctl` says so) → `rtl_eeprom -s`; serial in `IGNORE` |
| spyserver does not start | `ldd /opt/spyserver/spyserver` (an OS older than Bookworm lacks glibc 2.34) |
