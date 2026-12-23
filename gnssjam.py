"""GNSS jamming watch from ADS-B: the accuracy the aircraft report for their own GNSS position (NACp, and NIC of the
position message), the way gpsjam.org maps it, but from what this station receives.

An aircraft whose GNSS receiver is jammed falls back to inertial / DME navigation and reports a low NACp / NIC (or none);
with spoofing it may report a good accuracy of a wrong position, which this does not see. Only aircraft that report
NACp (ADS-B version 1 and 2) are counted: version 0 has no such field.

Quality of one aircraft: 2 = degraded (NACp < 5 or NIC < 5: EPU ≥ 0.5 NM), 1 = reduced (NACp < 8 or NIC < 6),
0 = OK. Each aircraft with a position adds its worst quality to a grid cell (0.25° × 0.375°, about 28 km) of a 5 min
bucket, at most every 10 s. The map shows the cells of the last hour / 24 hours.

Cost: a dict update every 10 s per aircraft, the summary every 10 s: far below 0.1 % of one core; memory at most a few
thousand cells × aircraft over 24 h (well under 1 MB)."""

import collections
import math

BUCKET_S = 300
KEEP_S = 24 * 3600
DLAT, DLON = 0.25, 0.375
SAMPLE_S = 10
NOW_S = 60                    # aircraft heard within this many seconds count in the summary "now"


def quality(st):
    """0 OK, 1 reduced, 2 degraded; None when the aircraft does not report NACp."""
    nacp, nic = st.get("nacp"), st.get("nic")
    if nacp is None:
        return None
    if nacp < 5 or (nic is not None and nic < 5):
        return 2
    if nacp < 8 or (nic is not None and nic < 6):
        return 1
    return 0


class GnssWatch:
    def __init__(self):
        self.buckets = collections.OrderedDict()     # bucket -> {(i, j): {icao: worst quality}}
        self.changed = False

    def add(self, icao, lat, lon, st, now):
        q = quality(st)
        if q is None or lat is None:
            return
        bk = int(now // BUCKET_S)
        cell = (math.floor(lat / DLAT), math.floor(lon / DLON))
        d = self.buckets.get(bk)
        if d is None:
            d = self.buckets[bk] = {}
            while self.buckets and next(iter(self.buckets)) < bk - KEEP_S // BUCKET_S:
                self.buckets.popitem(last=False)
        c = d.setdefault(cell, {})
        if c.get(icao, -1) < q:
            c[icao] = q
            self.changed = True

    def cells(self, window_s, now):
        """[[south, west, aircraft, reduced, degraded]] of the cells of the last window_s seconds."""
        first = int((now - window_s) // BUCKET_S)
        acc = {}
        for bk, d in self.buckets.items():
            if bk <= first:
                continue
            for cell, ac in d.items():
                m = acc.setdefault(cell, {})
                for icao, q in ac.items():
                    if m.get(icao, -1) < q:
                        m[icao] = q
        return [[round(i * DLAT, 3), round(j * DLON, 3), len(m), sum(1 for q in m.values() if q == 1),
                 sum(1 for q in m.values() if q == 2)] for (i, j), m in acc.items()]

    def info(self, aircraft, now):
        """Summary for the page: the aircraft now (all of them, with or without a position) and the cells."""
        cnt = [0, 0, 0]
        bad = []
        for a in aircraft:
            if now - a["last"] > NOW_S:
                continue
            q = quality(a["st"])
            if q is None:
                continue
            cnt[q] += 1
            if q:
                bad.append([a["icao"], a["flight"], q])
        return {"ok": cnt[0], "reduced": cnt[1], "degraded": cnt[2], "bad": bad,
                "cells_1h": self.cells(3600, now), "cells_24h": self.cells(KEEP_S, now), "t": round(now, 1)}

    def clear(self):
        self.buckets.clear()
        self.changed = True
