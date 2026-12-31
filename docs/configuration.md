[← README](../README.md) · [Documentation](README.md)

# Configuration

## `vfos.json`: assigning dongles to VFOs

```json
{
  "port": 8434,
  "vfos": [
    { "name": "A", "serial": "SDR00001", "port": 8441, "config": "config_A.json",
      "note": "HF via upconverter",
      "init": { "upconv": "auto", "lo_offset_hz": 100000000, "ppm": 0 } },
    { "name": "B", "serial": "SDR00002", "port": 8442, "config": "config_B.json", "init": { "ppm": 0 } },
    { "name": "C", "serial": "SDR00003", "port": 8443, "config": "config_C.json", "init": { "ppm": 0 } },
    { "name": "D", "driver": "lime", "serial": "1D3C...", "port": 8444, "config": "config_D.json",
      "note": "LimeSDR, VHF/UHF direct" }
  ]
}
```

- `serial` is the dongle's serial number in EEPROM (for a LimeSDR its serial number, `driver: "lime"`; for an Airspy its 64-bit serial number as 16 hex digits, `driver: "airspy"`).
  Network sources: `driver: "rtltcp"` with `serial` = `host:port` or `SERIAL@host` (a dongle of an rtl_tcp server), and
  `driver: "spyserver"` with `serial` = `host:port` (an Airspy SpyServer). The servers to look at are in
  `"rtltcp_servers"` (SpyServers as `sdr://host:port`).
- `port` is the port of that VFO's receiver. The page talks to it directly.
- `config` is the VFO settings file. On first start it is created from `config.json` plus the values from `init`.
  After that each VFO remembers its own tuning, mode, filters, squelch, gain and ppm.
- `"allowed_hosts": ["radio.example.org"]` (optional, beside `port`): names of your own under which you open RADIMCOM, for example
  through a reverse proxy. An IP address, a name without a dot and names ending in `.local`, `.lan`, `.home`, `.internal`,
  `.fritz.box` or `.ts.net` need no entry. Another name gets `403`, because a foreign web page could use it to control RADIMCOM.
  A change works at once.

## SDR SOURCES: assigning sources to VFOs

**SETTINGS › SDR SOURCES** writes `vfos.json` from the running RADIMCOM (the former SDR setup window):

- **Sources:** the local devices (RTL-SDR, LimeSDR, Airspy on USB) and the network ones as cards. A USB dongle open in a running
  VFO is shown with its USB name, index, tuner and *in use by VFO X* (the VFO reports it; a busy dongle cannot be read over USB).
  ⟳ opens a dialog: **SAVED SERVERS** (ticked = asked for its dongles; an unticked one stays in the list and is saved by
  APPLY, only its dongles are not shown) and **NETWORKS** (the networks of this PC to scan for rtl_tcp servers, as SCAN LAN
  in REMOTE DONGLES). **SCAN** looks for the USB dongles again (always), asks the ticked servers and scans the ticked
  networks (about 15 s each); CANCEL or Esc does nothing. The ticks are remembered (`data\rtltcp_scan.json`).
- **State of a network source:** a green dot = its server serves it; a grey dashed block with **STOPPED** = the rtl_tcp
  of the dongle is stopped on its rtltcp-manager (STOP); a grey dotted block with **OFFLINE** = a dongle of a VFO whose
  saved server does not answer. The pool lists running ones first, then stopped, then offline. Small keys on the right
  of a block of an rtltcp-manager: ▶ START, ■ STOP (asks first, and says which VFO uses it) and ⇄ rtl_tcp ↔ SpyServer
  (asks first); ✕ takes a saved server out of the list. A stopped dongle can be given to a VFO: APPLY starts it first
  (waits up to 10 s until its server runs) and applies nothing if that fails.
- **ADS-B receivers:** SETTINGS › ADS-B RECEIVERS (was FR24 RECEIVER): a list of BaseStation (SBS-1) sources, each with a
  name, address (host:port, 30003 by default) and a tick; their aircraft are joined by ICAO address for the COMPOSITE map
  and DECODERS › ADS-B (FR24). A Raspberry Pi whose ADS-B decoder runs is added by itself (AUTO). Kept in
  `data\fr24.json` ("receivers"; the single receiver of older versions becomes the first one).
- **Local decoders on a Raspberry Pi:** EDIT of a dongle › SERVER / DECODER: ADS-B 1090 MHz (dump1090) or ISM 433 / 868 MHz
  (rtl_433, channel, rate, gain, after boot); ▶ / ■ on the dongle row gives the dongle to it. See
  [remote-dongles.md](remote-dongles.md#ism-decoder-rtl_433-on-the-server-rtltcp-manager-141).
- **System updates:** REMOTE DONGLES › a server card › Updates: CHECK counts the packages that can be upgraded on
  that Pi (rtltcp-manager 2.0+), UPGRADE installs them after a dialog with the warnings and an estimated time, RECOVER
  repairs a cut-off upgrade (2.1+). On from the first install (`install_rtltcp*.sh`), on older Pis with
  `rpi/enable_sysupdate.sh on`; the key is entered once by KEY and kept in `data\rtltcp_keys.json`; CHECK ALL for every
  ready server. See [remote dongles](remote-dongles.md).
- **Dongle profile:** a dongle whose rtltcp-manager (1.8+) keeps a profile for it (REMOTE DONGLES › EDIT) shows an
  amber line under its name (name · note · ppm · antenna; the tooltip has every value). A VFO that gets it as a new source takes
  over its ppm (filled in at once), upconverter, sample rate and antenna (with APPLY); a VFO that keeps its source keeps its
  own settings.
- **Network servers:** rtltcp-manager 1.7+ servers in the LAN are found by themselves (their UDP broadcast; older ones and
  plain rtl_tcp by SCAN LAN in REMOTE DONGLES): their dongles show with the tag FOUND IN LAN, their server is not saved. Other
  servers are added with **+ SERVER** (an address, ADD; ✕ on a dongle of a saved server takes the server out of the list;
  APPLY saves the list). A host alone is an rtltcp-manager (all its
  dongles), `host:port` is asked by its protocol – an rtl_tcp server sends its `RTL0` header at once, a SpyServer waits for the
  client – so a SpyServer on any port is found and saved as `sdr://host:port`.
- **DIRECTORY:** the public SpyServers of the Airspy directory (<https://airspy.com/directory/>), sorted by the distance from
  the QTH, with device, range, IQ rate, clients, full control and antenna; filters for text, device, band, a free slot and full
  control. A click on a row adds it to the servers and looks for its dongle.
- **VFO A–H:** (eight VFOs; more than four are shown on the page in two banks, see
  [VFO window](controls.md#vfo-window)) drag a source onto a VFO (or click it, then the VFO); onto a VFO that has one, the two swap; ✕ takes it off.
  An empty VFO can *share* the dongle of an earlier VFO (chaining) or IDENTIFY a USB dongle by unplugging it. Per VFO:
  ppm, HF upconverter with its LO (not for a network source) and the name on the VFO key. Each VFO shows RUNNING, STOPPED or
  CHANGED.
- **APPLY** writes `vfos.json` and restarts **only the VFOs that change** (a bubble in the middle of the screen shows them
  starting, then the page reloads); the others keep running. A VFO that keeps its source keeps its settings – frequency,
  mode, AGC and the rest of `config_X.json` – also when it moves to another letter (two VFOs that swap dongles swap their
  settings with them); a new ppm or LO restarts only that VFO; a new name restarts nothing. A new source starts from the
  defaults; the old settings of a changed VFO go to `data\config_backup\<time>\`. **REVERT** goes back to what runs.
- **SERIAL NUMBERS:** the EEPROM serials of the RTL-SDR dongles (as in the window below); a dongle open in a VFO cannot be
  written, **STOP USB VFOs** frees them first (APPLY starts them again).

## Network sources: rtl_tcp and SpyServer

- **rtl_tcp** (`driver: "rtltcp"`): an RTL-SDR dongle on another computer, with all its settings over the network; see
  SETTINGS › RTL_TCP SERVER for the server.
- **SpyServer** (`driver: "spyserver"`, spyserver.py, own client of the SpyServer protocol): an Airspy SpyServer (Airspy
  R2 / Mini / HF+ or an RTL-SDR behind it). The VFO uses the rates the server offers; a server with a narrow band (e.g. an
  HF+ with 228 kHz) is upsampled to at least 0.5 MS/s, and the VFO keeps its tuning inside the real band. On a shared server
  (no full control) the gain is set by the server and the frequency only inside the band of its owner; when the VFO's
  frequency is outside that band, the VFO is tuned into it (the log says where) instead of failing. The server may give or
  take the control at any time, the VFO goes along without a new start.
- **The whole band in the waterfall:** a server that limits its I/Q (e.g. 150 kHz) still sends the spectrum of its whole
  device, so SAMPLE RATE offers also the wider rates (up to 2.4 MS/s). Only DAB and VDL2, which need the whole band as I/Q, keep to
  the rates the server allows for it.
- **No reports from a foreign receiver:** a VFO on a network source with a public address sends nothing to PSK Reporter, WSPRnet,
  AMSAT (HEARD) and the community, because the spots would carry your locator; the counters show *not sent*. A receiver in
  your LAN or VPN (Tailscale) reports as before.
- **Narrow I/Q + the server's FFT (as SDR# with Full IQ off):** a SpyServer VFO asks the server only for the I/Q of the
  channel (about twice the bandwidth of the mode filter, at least 12 kHz, the next decimation step of the server) and for
  the server's own FFT lines (2048 pixels, the whole band of the device) for the spectrum and waterfall; the I/Q follows the
  tuning, re-tuned at the server only when the channel leaves 30 % of its band. The FFT is calibrated against the own FFT of
  the narrow I/Q, so both are on one dB scale. Measured on an Airspy HF+ server: ~83 kB/s for USB with the FFT (full I/Q at
  768 kS/s: ~3 MB/s, which most public servers cannot send without gaps); the first FFT line and I/Q come 0.0–1.0 s after
  connecting. The browser plays the audio through an adaptive buffer (0.15 s, growing up to 2 s while the network stutters,
  shrinking back after 30 s without a gap).
- In SETTINGS › VFO › RX CHAIN the **Source** card (after the bias-tee) shows the kind, address and device; with a network
  source the antenna, upconverter LO and bias-tee are greyed (they are at the server), with a shared SpyServer the gain too.
  For a SpyServer: **Full IQ** (the whole band as I/Q, as SDR#'s Full IQ: the own spectrum, but MB/s) with the live state
  *I/Q 24 kHz · 100 % · FFT 15/s* (the share of the I/Q samples that arrive, amber under 95 % = the link does not keep up,
  the audio has gaps), and **Sample bit depth** 16 / 8 bit (8 bit halves the data; greyed when the server forces one).
- **VFO window:** a network icon instead of the USB one. On a SpyServer VFO a **click on the icon pauses** it: RADIMCOM
  disconnects from the server (no data, the client slot is free for others), the icon turns amber with ⏸; another click
  connects again with the same settings. The pause is kept over a restart. The tooltip shows the data rate.

## SpyServer server: sharing a VFO

SETTINGS › SPYSERVER (`spyshare.py`): a VFO with its own dongle serves it to SpyServer clients – SDR#, SDR++, SDR
Console or another RADIMCOM – as an Airspy SpyServer (protocol 2.0.1700). A chained VFO has no dongle of its own;
share its owner.

- **Port:** one per VFO, `sdr://address:5555` for VFO A, 5556 for B …; the server listens on all network interfaces.
  Nothing listens while it is off. **ALL ON / ALL OFF** for every VFO. The **On** switch takes effect at once (the
  other fields wait for SAVE); the border of the VFO block: plain = off, amber **connecting…** while it starts and
  (with Directory ticked) until the directory reaches its port (the page then asks the directory every 15 s instead of
  60 s), amber **not reachable** when the directory lists it but cannot reach the port, green **online** (or
  **listening** without Directory) with its clients.
- **What a client gets:** the band of the dongle (centre and sample rate of the VFO). Each client picks its own
  frequency inside it and its own rate (the dongle rate / 2ⁿ); the shift and decimation run in the client's own thread.
  **Max kHz** limits the I/Q bandwidth a client may take, **max. clients** default 2. Another RADIMCOM still shows the whole
  band of the dongle in its waterfall (2.16 MHz at 2.4 MS/s); for the other programs the whole device is that narrow.
- **Client controls:** off = the clients tune only inside the band, RADIMCOM keeps the centre and the gain. On = the
  first client may also move the centre (only when its channel leaves the band) and set the gain. **Follow** (default
  on): the VFO tunes with one client (the controlling one, else the oldest).
- **Held by …:** while the VFO is needed by its own station, no client controls it and it follows none, whatever is ticked:
  the FT-897 follows this VFO, a transmission, a decoder that needs the dongle (ADS-B, VDL2, DAB …), satellite tracking, SCAN,
  REC, MULTIWATCH, or other VFOs on the same dongle. The clients stay connected and tune inside the band; the reason stands in
  the block of the VFO and in the tooltip of the mast icon. The control comes back by itself.
- **Community:** members of the RADIMCOM community may listen to this VFO with a code they get on request. It is
  independent of **On**: alone it lets nobody else in and never announces the VFO in the Airspy directory. A member controls the
  dongle whatever Control says (not while *Held by …*). **Limit**: after so many minutes a member makes room when another one
  waits or you tune the VFO (0 = none). Beside it stands whether the internet reaches the port. In the list of the clients ✕
  disconnects (a member may ask again in 10 minutes) and ⊘ blocks a member. See [Community](community.md#listen-to-the-vfo-of-a-member).
- **Spectrum display** of the clients (FFT stream as the original, 15 frames/s, 32768 bins of the whole band): one FFT
  per VFO while a client wants it.
- **INTERNET:** the public and LAN address and the state of the shared ports.
- **NETWORKING SETUP** (key beside ALL ON / ALL OFF, again = back to the VFOs): two blocks, **ROUTER · PORT
  FORWARDING** (commands for a MikroTik or another router) and **THIS PC · WINDOWS FIREWALL** (Command Prompt as
  administrator), each with COPY. They cover the ports of all VFOs with their own dongle, also those that are off, so
  the router and the PC are set up once.
- **DIRECTORY:** with Directory ticked a VFO announces itself in the Airspy directory (<https://airspy.com/directory/>)
  every 20 s while it is on; owner, e-mail and location are the same for the whole station (`data\spyshare.json`, the
  location is the station QTH rounded to ~1 km unless typed). The directory shows the server once it can reach the port.
- **VFO window:** a mast icon with the number of clients, amber while a client controls the VFO; a click opens SETTINGS ›
  SPYSERVER. A change of the sample rate of the VFO disconnects the clients.
- **Log:** every connection, rejection, disconnection, tuned frequency (held 3 s) and change by a controlling client in
  `data\logs\spyserver` (daily files, UTC, all VFOs). Attempts that are no SpyServer client (scanners of the internet) take at
  most 60 lines a minute per VFO.
- **Protection of the open port:** a connection that does not introduce itself within 30 s, or takes no data for 30 s, is
  closed and its place is free again. More than 200 commands a second from one client are slowed down.
- **Cost** (loopback test): full rate on the centre in 8 bit ~1.4 % of a CPU core per client (the bytes go out as they
  are), another frequency ~4 %, 600 kS/s in 16 bit ~10 % and 19 Mbit/s; the spectrum display ~2.5 % per VFO, ~0.2 % per
  client. 2.4 MS/s in 8 bit is about 38 Mbit/s of upload.

## VFO chaining: one dongle for several VFOs

A VFO with `"chain": "A"` instead of `serial` has no dongle of its own: it uses the samples of VFO A's dongle.
Any combination works, e.g. one dongle for VFO A–D, or two dongles with two VFOs each:

```json
{ "name": "A", "serial": "SDR00001", "port": 8441, "config": "config_A.json" },
{ "name": "B", "chain": "A", "port": 8442, "config": "config_B.json", "note": "chained to VFO A" },
{ "name": "C", "serial": "SDR00002", "port": 8443, "config": "config_C.json" },
{ "name": "D", "chain": "C", "port": 8444, "config": "config_D.json", "note": "chained to VFO C" }
```

- The owner VFO (A) controls the dongle: its tuning sets the centre of the received band. A chained VFO
  receives only inside that band (centre ± 95 % of half the sample rate, e.g. ±0.97 MHz at 2.048 MS/s). It can be
  tuned anywhere, but outside the band (or when VFO A moves away) it is silent and shows an orange **OOR** flag
  ("out of range VFO-A" on hover) until the frequency is inside the band again.
- Gain, RTL AGC, bias-tee, ppm and the sample rate belong to the dongle: changed on a chained VFO, they are sent to
  the owner VFO and apply to all VFOs on that dongle.
- A chained VFO shows a green **CHAIN** flag instead of the USB icon. VDL2 and TX are not available on it.
- The owner sends the samples to its chained VFOs over a local socket (`127.0.0.1`, VFO port + 100, e.g. 8541;
  `"iq_port"` in the owner's entry changes it).

## Initial setup: `setup_sdr.py`

```bash
python setup_sdr.py
```

The wizard (`setup.bat` on Windows) finds the connected RTL-SDRs, LimeSDRs and Airspys and assigns them to VFO A, B, C, D:
the device for a VFO is chosen by number or by unplugging it for a moment (the wizard detects which one is
missing). Typing the letter of an earlier VFO (e.g. `A`) chains the new VFO to that VFO's dongle, so one dongle
can serve several VFOs. Then it asks about the upconverter and ppm and writes `vfos.json`. If the dongles share the same serial
number (commonly `00000001`), it offers to write a unique number to the EEPROM. Old `vfos.json` and `config_X.json`
are moved to `data\config_backup\`. The receiver must be stopped during setup. With RADIMCOM running, use SETTINGS › SDR SOURCES.

ppm correction can also be set later in the SET menu of each VFO.

## Transmitting (LimeSDR)

> [!CAUTION]
> **IMPORTANT – transmitting disclaimer.** Transmitting is legal only for a holder of a valid amateur radio
> licence (or another authorisation required in your country), within the privileges of that licence and the
> regulations based on the ITU Radio Regulations, CEPT (T/R 61-01, T/R 61-02, ERC/REC 70-03), FCC Part 97 or your
> national authority. PMR446 and CB may require type-approved equipment, so an SDR transmitter may not be allowed
> there at all. An SDR is not a certified transmitter and can emit harmonics and spurious signals, so use a
> suitable filter and antenna or a dummy load. **You, the operator, are fully and solely responsible for every
> transmission and its consequences.** The software is provided "AS IS", without any warranty, and the author
> accepts no liability (see [LICENSE](../LICENSE)). Anyone who modifies or removes the TX band limits is solely
> responsible for any transmission outside the bands they are licensed for.

For a VFO with a LimeSDR, SET has an **Enable TX** switch (off by default). You can turn it on only after
you accept the disclaimer above. When enabled, PTT is holding the space bar: in FM a test message from
`data\tx_audio\test_message.wav` is sent (if it exists), otherwise a carrier.
Transmitting works only without the upconverter. Retuning ends the transmission.

The receiver allows TX only when the whole emission (tuned frequency ±5 kHz) is inside one of these bands:
ham 160 m, 80 m, 60 m, 40 m, 30 m, 20 m, 17 m, 15 m, 12 m, 10 m, 6 m, 4 m, 2 m, 70 cm, 23 cm (IARU Region 1),
CB 26.960–27.410 MHz and PMR446 446.0–446.2 MHz. Your national band plan may be narrower.

## Transmitting with the Yaesu FT-897

The same disclaimer applies. SETTINGS › FT-897 (`data\rig.json`, the whole station) chooses the VFO the radio follows
over CAT, the port and rate, PTT (OFF / CAT / RTS / DTR, off by default), the frequency calibration (Cal ppm) and the
repeater shifts (page RADIO); the page TX LEVEL sets the sound card output to the DATA jack and all the levels. See
[Yaesu FT-897](ft897.md).

## Dongle serial numbers: `eeprom_tool.py`

```bash
python eeprom_tool.py
```

Lists the connected dongles and backs up their EEPROM to `data\eeprom_backup\`.

```bash
python eeprom_tool.py write INDEX SERIAL
```

Writes a new serial number. It may be shorter than the original, not longer (the EEPROM has a fixed place for it). After writing, unplug and replug the dongle.

```bash
python eeprom_tool.py restore INDEX FILE
```

Restores the EEPROM from a backup.

## Importing memories from SDR#

Easiest from the web page: MEMORIES tab → IMPORT → LOAD FILE… and pick `frequencies.xml` from the SDR# folder. From the command line (HF upconverter entries only):

```bash
python memories.py C:\sdrsharpSW\frequencies.xml
```

## HTTP API

Everything the web page does goes through an HTTP API on each VFO's port (tuning, mode, decoders, events,
audio, memories), so the receivers can be controlled from scripts or other programs too. Description and examples:
[API/API.md](../API/API.md).
