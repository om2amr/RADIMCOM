# Community mode of the rtltcp-manager

**Optional and off by default.** A Raspberry Pi running the [rtltcp-manager](rtltcp-manager.md) 1.5.2 or newer can share what its
decoders hear, and the state of its dongles, with the RADIMCOM community MQTT server (protocol v1). The local LAN MQTT of the manager
(`radimcom/v1/local/rtltcp/<host>/…`, commands, Home Assistant) is a separate branch and is **never** sent to the community.

CW, RTTY, POCSAG, SSTV, WEFAX, DAB, DSD and satellites are never shared (the server has no such decoders and none can be enabled).

## Switch it on

`POST /community` on the manager (port 1233, from a private address, `Content-Type: application/json`), or the file
`/etc/rtltcp/community.json` (mode 600; the install scripts create it as `{"on": false}` and never overwrite it). `GET /community`
shows the settings without the password.

| Field | Meaning |
|---|---|
| `on` | `true` to share; `false` stops it. Needs `server` and `userid`, and a place unless `prec` is `hidden` |
| `server`, `port` | the community broker (port 8883 with TLS, 1883 without) |
| `tls`, `tls_verify`, `ca` | TLS; the certificate is checked by default, `ca` is an optional file of certificate authorities |
| `user`, `password` | the account on the broker; an empty password keeps the stored one, `clear_password: true` removes it |
| `userid` | `<nick>-<code>`, 3–40 letters, digits, `_` or `-` (like `Dano-1459`) |
| `grid6` or `loc` | the Maidenhead locator (6 characters) of the server, or `{"lat", "lon"}` |
| `prec` | `grid6` (default, about 4 × 2.5 km), `grid4`, `exact` (lat / lon with 4 decimals) or `hidden` |
| `decoders` | any of `adsb`, `ism`, `sonde` (none by default; nothing else is accepted) |
| `ctl_enabled` | allows the commands below (off by default) |

```
curl -H "Content-Type: application/json" -d '{"on": true, "server": "broker.example", "tls": true, "user": "u", "password": "p",
  "userid": "Dano-1459", "grid6": "JN88WQ", "decoders": ["adsb", "ism"]}' http://<pi>:1233/community
```

## In RADIMCOM

SETTINGS › RTL_TCP SERVER › the card of the server has a **Community** row (needs rtltcp-manager 1.5.2 with `community_pi.py`;
UPDATE brings both). It shows *off*, or the state (connected to server:port as userid, the decoders, *commands on*). **SET UP** /
**SETTINGS** opens the form and **SEND** saves it and sends it to the server, which switches the community on; **OFF** switches it
off. The settings are kept once on this PC in `data\rtltcp_community.json` (the password never goes back to the page), so several
servers share one account. Nothing runs on the PC for it: a small file and one HTTP POST per click. The HTTP side is
`POST /api/rtltcp/community` ([API](../API/API.md)).

## Cost

Off: one sleeping thread, no socket, the hooks of the decoders return at once. On: one MQTT connection and one thread; a message
is queued (at most 1000, the oldest is dropped) and sent by that thread, so a slow server never holds a decoder. ADS-B is read
from the decoder's `aircraft.json` once per 10 s. The numbers measured on a Pi are in the change log of the release.

## Topics

`<u>` is the user ID, `<h>` the host name of the server (letters, digits, `_`, `-`). Everything of a Pi is below its own branch
`<D>` = `radimcom/v1/community/<u>/device/Pi-<h>` (since rtltcp-manager **1.5.3**; 1.5.2 used other topics and can not share with the
server of the community any more: update it).

| Topic | Content |
|---|---|
| `<D>/dec/adsb` | every 10 s the aircraft that changed, in one message per dongle: `{"ac": [{icao, call, alt_ft, gs_kt, trk, lat, lon, sq, n, level, seen_pos}]}`, `seen_pos` (since **1.5.4**) = seconds from the last position to the sending of the message. `lat`, `lon` and `seen_pos` are there only when the position is new since the message before |
| `<D>/dec/ism` | one message of rtl_433 each; the same packet again within a minute is not sent |
| `<D>/dec/sonde` | one frame per radiosonde and 5 s |
| `radimcom/v1/community/sys/config` (read) | since **1.5.4**, retained, from the server: `{"v": 1, "rates": {"adsb_s": 10, "sonde_s": 5, "ism_repeat_s": 60, "state_s": 300}}` in seconds (limits 5–300, 2–300, 10–3600, 60–300); without it these defaults apply |
| (all `dec/…`) | since **1.5.4** a value already sent is not sent again: a message holds what names the object (`icao`; `serial`, `type`, `freq_hz`; `model`, `id`, `channel`) and what changed. The receiver merges it with what it has. An object not heard for 10 min (aircraft: 30 s) is sent whole again |
| `<D>/station-state` | the state of the station (retained, QoS 1): at the start, at a change and every 5 min |
| `<D>/status` | `online` / `offline` (retained, QoS 1, last will) |
| `<D>/cmd/<verb>` | commands, only with *Commands* on |
| `<D>/cmd/ack` | the answer to a command |

The manager publishes nothing else, and it refuses any topic that is not under its own `<D>/`.

### Envelope of the decoded data

```json
{"v": 1, "id": "6f1c9a2e-…", "ts": "2026-12-18T11:20:24.084Z", "uid": "Dano-1459", "sw": "rtltcp 1.5.3",
 "loc": {"lat": 48.688, "lon": 17.875, "grid": "JN88WQ", "prec": "grid6"},
 "vfo": "MYPI.SDR3.2_101", "dev": "rtl_tcp", "freq_hz": 868300000, "dec": "ism", "data": {…}}
```

`vfo` is `<host>.<dongle serial>`. With a precision other than `exact`, the fields that tell the place of the station (`dist_km`,
`az`, `el` …) are removed from `data`.

### State of the station

`<D>/station-state`: `v`, `ts`, `uid`, `sw`, `loc`, `host`, `uptime_s`, `share` (`decoders`, `ctl`) and `vfos[]`, one row per
dongle: `vfo`, `name`, `on`, `dev`, `server` (`rtl_tcp`, `spyserver`, `adsb`, `rtl433`, `sonde`, `ais`), `decoders`, `gain`, `ppm`, `ant`.

## What this PC sends

SETTINGS › NETWORK › COMMUNITY, row **I send** (ADS-B of the VFOs, ADS-B of your receiver, Sondes, ISM; all off at first, works
only with *Share my station*). Row **ISM kinds** says which ISM devices go out; only *Weather* is ticked at first.

- What the VFOs of this RADIMCOM decode and what your own ADS-B receiver (FR24, dump1090) hears. Nothing from a Raspberry Pi
  (those send for themselves; a receiver whose address is one of your Pi servers is left out), nothing from adsb.fi, nothing from
  a log read back, and nothing of a VFO that follows a satellite.
- The same topics, message form and intervals as the Pis; what was sent is not sent again, also when a second VFO hears it.
- **ISM**: the ticked kinds are sent also when the device is a neighbour's.
- What did not change is not sent again, but the whole object goes out from time to time (aircraft 50 s, sonde 60 s, ISM
  device 10 min), so who starts listening later gets it too.
- With *Show me in the list of members* off the data carries no position and the others see it as **anonym**. A Raspberry
  Pi sends the position by its own precision setting; RADIMCOM does not show it for such a member.
- The CONNECTION panel shows the decoded messages and kB of the last hour.

Cost, measured: about 9 µs per decoded ADS-B message and 15 µs per ISM row in the VFO (0.5 % of one core at 500 messages a
second), 1 ms in the launcher for a message with 100 aircraft, under 1 MB of memory. Off: one test per decoded message.

## Other members in RADIMCOM

The COMPOSITE DECODER pages ADS-B, RADIOSONDE and ISM and the COMPOSITE MAP show what other members hear
(`static/cod_cm.js`): one source **COMMUNITY** (switch it off like any other), the member's name in the Source column,
and on the map a violet symbol for an aircraft or sonde only they hear. The page asks the launcher for
`/api/community/dec?kind=adsb|sonde|ism&since=N`, answered as `{"on": true, "n": <next N>, "msgs": [<envelopes>]}`.
The launcher subscribes a kind only while a page asks for it (60 s after the last request it is unsubscribed), checks each
message field by field, drops the own ones and keeps them in memory only. Choose the kinds in SETTINGS > NETWORK >
COMMUNITY > Community data (off by default). Launcher cost: nothing when nobody looks; about 1 ms per ADS-B message of 30
aircraft, so under 1 % of a core with 20 stations. Messages carry only what
changed, so the newest values are kept per member, receiver and object.

**Heard twice:** the own receivers go first, as community data arrives later. For an aircraft or sonde heard here
too, the community only adds the member to the Source column and values the own data lacks; its position and values
count when they are 30 s newer (the own receivers lost it). An ISM message of the same device within 5 s of an own
one is the same packet: one row, not counted again. Cost: about 0.3 ms of browser time per read
with 200 aircraft, no work in RADIMCOM's Python.

## Listen to the VFO of a member

TAKE OVER… copies only the settings of a VFO of another member. **LISTEN…** makes the VFO itself the source of one of your VFOs:
the samples of their dongle, your decoders and tuning (`community_vfo.py`, `static/cmtyvfo.js`).

**The owner**

1. SETTINGS › NETWORK › COMMUNITY: Share my station, Show me in the list and the VFOs ticked.
2. SETTINGS › NETWORK › SPYSERVER: **Community** at the VFO. Only a VFO with its own source has it.
3. The SpyServer port of the VFO (SETTINGS › SPYSERVER, *Port*; 5555 + its order unless you set another) forwarded on the router to this PC, TCP, to the same port number (the members are told this port); the commands are in NETWORKING SETUP. The line shows
   *reachable* when the community server got through.
4. Without the port (no access to the router, a provider without a public IPv4 address) the **relay** of the community server does it,
   nothing is set up and the line shows *over the relay*. Then only members whom the admin of the community made a **VIP** can listen; the
   owner needs no VIP. (A listener never needs a forwarded port of its own.)

| | Directly (port forwarded) | Over the relay (VIP listeners) |
|---|---|---|
| I/Q | the whole band | at most 160 kHz (over 80 kHz in 8 bits): NFM, both AIS channels, no WFM, DAB, VDL2; the waterfall shows the whole band |
| Encrypted | no | yes, on both ways to the server |
| Your public IP address | the listener sees it | nobody but the server sees it |
| Data | no limit | 20 GB a month for a VIP, 80 GB for all (SSB 0.4, NFM 0.7, AIS about 1 GB an hour) |

A member who listens directly sees your public IP address. A listener may tune the dongle and uses your upload: 1–1.5 Mbit/s for a narrow channel,
up to 38 Mbit/s for the whole band. The FT-897, a transmission, a decoder that needs the dongle,
satellite tracking, SCAN, REC, MULTIWATCH and chained VFOs keep the dongle where it is (*Held by …*).
Blocked members are listed in SETTINGS › COMMUNITY, a click lets one in again.

**The listener**

1. COMMUNITY tab, the card of the VFO: *Listen* shows the listeners / places and the range, then **LISTEN…**.
2. SDR SOURCES opens with the VFO picked: click the VFO that shall listen and APPLY.
3. The VFO window shows whose VFO it is; a click on it, or **RETURN** in SDR SOURCES, gives the VFO its own source and settings
   back (kept in `data\vfo_return.json`). VFOs that shared its dongle are not given back.

Such a VFO reports nothing to PSK Reporter, WSPRnet, AMSAT or the community, cannot be shared further, and the FT-897 cannot
follow it.

**Your own other devices** (the same login under another device name, e.g. a notebook and the PC at home) can be listened to in the
same way. Their card has the tag `MY DEVICE`, SDR SOURCES lists them as `MY DEVICE · <device> <VFO>`. The connection is always direct,
never over the relay: on the same network, or with the port open from the internet (SDR SOURCES lists only those with an open port,
the card offers both). The device you sit at has no LISTEN for itself.

**How it works.** Both messages go over the broker, not retained, QoS 1, and only the two members can read them:

| Topic (under `radimcom/v1/community/`) | Message |
|---|---|
| `<owner>/device/<host>/vfo/<vfo>/req/<who asks>` | `{"v": 1, "ts", "id"}` |
| `<owner>/device/<host>/vfo/<vfo>/ans/<who asks>` | `{"v": 1, "id", "ok": true, "host", "lan", "port", "ticket"}`, over the relay `{"v": 1, "id", "ok": true, "relay", "ticket"}`, or `{"v": 1, "id", "ok": false, "why"}` |

`why` = `off`, `blocked`, `full`, `kicked`, `limit`, `relay`, `quota`, `vip`. The ticket is good for 10 minutes and while the connection lasts; it goes in the
client name of the SpyServer HELLO (`RADIMCOM <ticket>`). The source in `vfos.json` is `cmty:<userid>/<host>/<vfo>`, without the
address: the VFO asks for it before every connection. The owner answers at most 6 requests a minute from one member.

The relay (`server/community_relay.py`, here `community_tunnel.py`): the owner gets a session from the server (`POST me/relay`) and sends its
id as `relay`. Both sides open `https://<server>/relay/v1/<id>` (port 443, `Upgrade: radimcom-relay`) with their own API token and the
server joins the two connections; the owner keeps a spare one ready while the session lives (10 minutes after the last use).
Measured on one PC without TLS: the tunnel 0.2–0.6 % of one core at each side; nothing without a session.

### Listen to a dongle of a Pi

rtltcp-manager 1.5.5+, a dongle served by **RADIMCOM's own SpyServer** (Airspy's cannot check the code of a member). The members
use it like any shared VFO; nothing changes for them or on the server.

1. SETTINGS › SPYSERVER share of the station as above (Share my station, Show me in the list, Share my VFOs).
2. REMOTE DONGLES, COMMUNITY row of the Pi: **ALLOW LISTEN**. The Pi joins the community with the account of this RADIMCOM
   and gets its **API token** (sent over your LAN, kept in `/etc/rtltcp/community.json`, mode 600): whoever controls the Pi can
   act under the account. **STOP LISTEN** takes it back.
3. ✎ of the dongle: *Server* RADIMCOM SpyServer, tick **Community**, SAVE.
4. Without a forwarded port the relay is used (VIP listeners). With one, forward a port of its own for every Pi and dongle, to the same port number (the SpyServer port of the dongle: ✎ › *Port*, else its rtl_tcp port + 4321).

The members see the dongle as *VFO A*, *B* … (not by its name), as a source it is called by the Pi and the letter, e.g. `Pi-SDRPI3 A`.
**USE AS SDR SOURCE** is on its card in the COMMUNITY tab and in SETTINGS › SDR SOURCES. To listen to a Pi of your own from another
device of yours, the Pi needs the manager of RADIMCOM 1.6 ([update](remote-dongles.md#rtltcp-manager)).
With Community ticked the dongle is not listed in the public
Airspy directory, a client without a code is let in only from your LAN, and your own client on the LAN controls the dongle before
the members (when all places are taken and your client comes, the newest member is disconnected). The list of blocked members is
the one of RADIMCOM at the time of ALLOW LISTEN.

Cost on the Pi: while nobody listens, one look at the state every 5 s (0.5 ms on a PC, estimated 0.1 % of one core of a Pi 3B+)
and a port check every 30 min. A listener costs what a client of this SpyServer costs ([Remote dongles](remote-dongles.md)),
over the relay plus the TLS tunnel (estimated 3-8 % of one core; not yet measured on a Pi).

## Commands (only with *Commands* on)

The manager subscribes `<D>/cmd/#` and runs **only** this list. Retained messages are ignored, at most 6 commands
come through in 10 s, the payload is JSON of at most 2 kB. Nothing else is run: no reboot, no power off, no update, no shell.

| Topic (`<D>/cmd/`) | Payload | |
|---|---|---|
| `start`, `stop` | `{"serial", "id"}` | the dongle is served or not (like START / STOP in RADIMCOM) |
| `start`, `stop` | `{"serial", "target": "decoder", "decoder": "adsb"｜"ism"｜"sonde"}` | gives the dongle to the decoder, or back to rtl_tcp; only a decoder that is shared |
| `set` | `{"serial", "gain"}` | gain of the decoder on the dongle, −10 (AGC) … 50 dB |
| `set` | `{"serial", "preset"}` or `{"serial", "freq_hz"}` | ISM: a preset (`433.92`, `868.3` …); sonde: 400–406.5 MHz, or 0 to search |
| `status` | `{}` | the state is published again |

The answer on `<D>/cmd/ack`: `{"id", "verb", "serial", "ok", "status", "ts"}` and `"error"` when it failed (`status` is an HTTP-like
code: 400 bad input, 403 not allowed, 404 unknown dongle, 429 too many commands).
