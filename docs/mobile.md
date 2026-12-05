# Mobile page (/m)

A light page for a phone or a remote desktop browser: `http://<PC>:8434/m` (the launcher's port, one port for all
VFOs, ready for a tunnel such as Tailscale). It can be added to the home screen of a phone as an app.

One VFO at a time: the **VFO keys** on top or a **swipe** left / right on the display switch it. The page shows the
frequency (a tap types a new one), the mode, bandwidth and squelch, the S-meter as a bar and a needle meter, a narrow
**spectrum and waterfall** with **− / +** zoom, the **MEM** key with 8 memories per VFO kept in this browser (a tap
tunes there; an empty slot, or **STORE** and a tap, keeps the frequency and mode), the tuning step with **− / +**, the **MODE** keys, **PLAY**, **VOL** and **SQL** (squelch in dBFS,
the left end = off).

It sends about 1/10 of the data of the full page:

- **Waterfall:** the VFO's own rows (its zoom section) cut to 256 points (the maximum of the neighbours, so a narrow
  carrier stays) and 8 rows a second, about 22 kbit/s.
- **Audio:** mono at about 16 kHz (WFM about 32 kHz) as one MP3 stream (32 kHz, 320 kbit/s) for the browser's audio
  player, so a phone goes on playing with the screen off; about 1 s late.

The work is done once per VFO and shared by all mobile clients; with no mobile client connected it costs nothing.
Through `/m` only the mobile events, the audio and the VFO settings of the page are reachable, nothing else of the VFOs.
