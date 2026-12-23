[← Back to README](../README.md)

# COMPOSITE DECODER (COD)

The **COD** tab has one page for each kind of decoder that joins the data of **all VFOs and of the remote decoders** (the
decoders of the Raspberry Pis, the ADS-B receivers). The frame (the tree of pages) is `static/cod.js`; the pages are
`static/cod_air.js` (ADS-B, RADIOSONDE), `static/cod_ais.js` (AIS) and `static/cod_ism.js` (ISM), the shared parts are
`static/cod_core.js` and `static/cod_pi.js`.

| Page | What it joins |
|---|---|
| ADS-B | the ADS-B decoders of all VFOs, the ADS-B receivers (FR24 box, dump1090 / readsb, the ADS-B decoder of a Pi) |
| RADIOSONDE | the SONDE decoders of all VFOs and the sonde decoder of a Pi (`/api/sondepi`) |
| AIS | the AIS decoders of all VFOs and the AIS decoder of a Pi |
| ISM | the ISM decoders of all VFOs and the rtl_433 decoder of a Pi |

Every page has **SOURCES** (one chip per VFO / remote decoder / sharing network: a click switches it on or off for the page
and for its map), a **STATS** key, the list of objects or devices and **MESSAGES**, the single messages of all sources.
The same message heard by several sources is **one row**; its **Source** column lists all the sources (the sondes by
frame, AIS by the message, ADS-B by the aircraft and the message type). The list columns can be dragged to any width.

**ISM: the page of a device.** A click on a card opens its values, a table of the sources that hear it and the charts of the
[ISM decoder](decoders/ism.md): every measured value, signal and messages over 1 / 6 / 24 h, with the common cursor and the zoom.
The history of all sources is joined by the minute; a packet heard by two of them counts once. A VFO gives up to 24 h. For a Pi
and the community the charts are made from their single messages, so they can be shorter. Measured with the page open: main
thread of the browser 30.6 % of a core, 27.7 % with COD closed; the server gets one request per VFO that hears the device, when
the page opens and after each new message of it.

## MAP

The **MAP** of an ADS-B, RADIOSONDE or AIS page is the [COMPOSITE map](composite.md) with one kind of object: the same
settings (the keys in the browser are shared with the COMPOSITE tab, so a change is seen in both), only the settings of
the other kinds are left out; the centre and the zoom are kept per page. Its SOURCES are the sources of the page and the
sharing network of that kind (adsb.fi, SondeHub, aisstream). In full screen and in a window of its own the **Sources** bar
and the **Stats** window work as on the COMPOSITE map. The MAP of the RADIOSONDE page has a **PROFILE** key: the profile
of the selected sonde (temperature, humidity, wind, altitude) in a window over the map, which is dragged by its title.
The same radiosonde from a local decoder and from SondeHub (the type in front of the serial is ignored) and the same ship
from AIS and aisstream (by MMSI) are one object.

## The Pis

The Pis are found through MQTT (see [rtltcp-manager](rtltcp-manager.md)), the broadcast of their manager is the fallback.
Nothing is asked from a Pi while no COD page is open. The single messages of the Pi decoders come through the MQTT
connection of the station (`/api/pimsgs`), the radiosondes from `/api/sondepi`, the aircraft from the BaseStation stream
of the ADS-B decoder (SETTINGS › ADS-B RECEIVERS, added by itself while the decoder of a Pi runs).

## Cost

Nothing runs while the COD tab is closed. An open page reads the VFOs, `/api/pimsgs` and the other feeds every 2–5 s and
draws only what is on the screen; the MAP view reads the COMPOSITE feeds (every 5 s) and has no timer of its own.
Estimated: below 1 % of one core in the browser with the pages of the stations of one house, a few MB of memory for the
messages (the newest 500 of each kind and dongle on the server). Not measured with the SETTINGS profiler for this text.
