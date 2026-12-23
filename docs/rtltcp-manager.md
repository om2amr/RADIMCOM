[← README](../README.md) · [Documentation](README.md)

# rtltcp-manager (the service on a Raspberry Pi that serves RTL-SDR dongles)

An RTL-SDR dongle does not have to be plugged into the RADIMCOM PC: it can sit on a small Linux computer near the antenna
(a Raspberry Pi is enough). The **rtltcp-manager** (`rpi/rtltcp_manager.py`, a Python service without extra packages) serves every dongle
over the network (rtl_tcp, optionally SPY Server), can run decoders on the Pi itself (ADS-B, ISM, radiosondes, AIS), publishes its state
to MQTT and can, if asked, share what the decoders hear with the community. This page is about the server side; the files are in `rpi/`.

## Install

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

## The service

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
| `POST /update` | `{"code": …, "files": {"community_pi.py": …}}`: installs a newer rtltcp_manager.py (and community_pi.py) and restarts (`UPDATE=1`) |
| `POST /run` | `{"serial": …, "action": "start" \| "stop"}`: serve a dongle or leave it free (kept after a reboot) |
| `GET` / `POST /mqtt` | 1.4.6+: the LAN MQTT broker of this server, see below |
| `GET` / `POST /community` | 1.5.2+: the optional community mode, see [Community](community.md) |
| `POST /power` | `{"action": "reboot" \| "poweroff"}` (`POWER=1`) |

Like rtl_tcp itself, nothing has a password: keep the server in your own network.

## MQTT on the LAN (rtltcp-manager 1.4.6+)

The manager can publish its state to the MQTT broker of the LAN (RADIMCOM's SETTINGS › MQTT, or any other) and take commands from
it, so RADIMCOM finds the server by itself and Home Assistant can see and switch the dongles. Nothing runs while no broker is set.
Since **1.5.3** all topics are in the local branch `radimcom/v1/local/rtltcp/<host>` (1.5.2: `radimcom/v1/lan/rtltcp/<host>`, before:
`radimcom/rtltcp/<host>`; with the default prefix the old retained messages are cleared, RADIMCOM reads only the new branch); the optional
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

## Community (1.5.2+, optional, off by default)

The server can share what its decoders hear (ADS-B, ISM, radiosondes) and its state with the RADIMCOM community MQTT server.
Nothing is shared until it is switched on with `POST /community` (or `/etc/rtltcp/community.json`), and `{"on": false}` stops it.
Topics, message format and the optional commands: [Community](community.md).
