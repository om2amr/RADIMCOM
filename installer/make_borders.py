"""Natural Earth 1:10m GeoJSON -> static/borders10m.npz (lrpt.py: coastlines and state borders over the satellite picture).
Usage: python installer/make_borders.py DIR static/borders10m.npz
DIR holds ne_10m_coastline, ne_10m_lakes and ne_10m_admin_0_boundary_lines_land (.geojson, public domain) from
https://github.com/nvkelso/natural-earth-vector/tree/v5.1.2/geojson

lon, lat: int32 in 1/1000 degree, differences to the point before (the first point of the file whole); start: index of the
first point of each line; kind: 0 = coast or lake, 1 = state border. Lines are simplified to TOL degrees (under half a
pixel of the picture) and no step is longer than MAX_STEP, so a long straight border bends with the picture."""
import json
import os
import sys

import numpy as np

TOL = 0.004
MAX_STEP = 0.25
LAKE_MIN_DEG = 0.5           # smaller lakes are left out


def simplify(p):
    """Douglas-Peucker without recursion."""
    keep = np.zeros(len(p), bool)
    keep[0] = keep[-1] = True
    todo = [(0, len(p) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        d = p[b] - p[a]
        q = p[a + 1:b] - p[a]
        n = float(np.hypot(*d))
        dist = np.abs(q[:, 0] * d[1] - q[:, 1] * d[0]) / n if n > 1e-9 else np.hypot(q[:, 0], q[:, 1])
        k = int(np.argmax(dist))
        if dist[k] > TOL:
            keep[a + 1 + k] = True
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return p[keep]


def densify(p):
    out = [p[:1]]
    for a, b in zip(p[:-1], p[1:]):
        n = int(np.ceil(np.abs(b - a).max() / MAX_STEP)) or 1
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.concatenate(out)


def lines(geom):
    t, c = geom["type"], geom["coordinates"]
    return {"LineString": lambda: [c], "MultiLineString": lambda: c, "Polygon": lambda: c,
            "MultiPolygon": lambda: [r for poly in c for r in poly]}[t]()


def main(src, dst):
    pts, start, kind, n = [], [], [], 0
    for name, k in (("ne_10m_coastline", 0), ("ne_10m_lakes", 0), ("ne_10m_admin_0_boundary_lines_land", 1)):
        with open(os.path.join(src, name + ".geojson"), encoding="utf-8") as f:
            data = json.load(f)
        for feat in data["features"]:
            for line in lines(feat["geometry"]) if feat["geometry"] else []:
                p = np.array([q[:2] for q in line], float)
                if len(p) < 2 or name == "ne_10m_lakes" and np.ptp(p, axis=0).max() < LAKE_MIN_DEG:
                    continue
                p = np.rint(densify(simplify(p)) * 1000).astype(np.int32)
                start.append(n)
                kind.append(k)
                pts.append(p)
                n += len(p)
    p = np.concatenate(pts)
    d = np.diff(p, axis=0, prepend=np.zeros((1, 2), np.int32))
    np.savez_compressed(dst, lon=d[:, 0], lat=d[:, 1], start=np.array(start, np.int32), kind=np.array(kind, np.uint8))
    print(f"{len(start)} lines, {n} points, {os.path.getsize(dst) / 1e6:.2f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:3])
