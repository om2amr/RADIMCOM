"""HAMLOG › STATS: the detailed statistics of the log (the third view of the LOG block, next to LIST and MAP).

One question of the page (only while the STATS view is shown, again when the number of QSOs changes) runs a few
GROUP BY queries over the QSOs the search and the filters of the list show. The page then counts the countries
(callcty.js, from the callsign prefix) and the continents from the "slots" (one row per call, band and mode), as the
STATISTICS block of the tab does. Nothing runs while the view is closed.

    register(app)   adds /api/hamlog/detail (called by hamlog.register, so the launcher and app.py both have it)
"""
import datetime

import hamlog

DB_MODES = ("FT8", "FT4", "LQ8", "JT65", "JT9", "Q65", "MSK144", "JS8", "FST4", "WSPR")   # reports in dB
DIST_EDGES = (500, 1000, 2000, 3000, 5000, 8000, 12000, 16000)                     # km; the last bucket is "more"


def detail(q="", band="", mode="", source="", qsl=""):
    hamlog.sync()
    where, args = hamlog._where(q, band, mode, source, qsl)
    conf = hamlog.CONF_SQL
    w_and = (where + " AND ") if where else " WHERE "
    c = hamlog._db()
    try:
        ex = lambda sql, a=args: c.execute(sql, a).fetchall()   # noqa: E731
        n = ex(f"SELECT COUNT(*) FROM qso{where}")[0][0]
        out = {"n": n}
        if not n:
            return out
        r = ex(f"SELECT MIN(ts), MAX(ts), COUNT(DISTINCT call), SUM({conf}), "
               "SUM(IFNULL(lotw_qsl_rcvd,'')='Y'), SUM(IFNULL(eqsl_qsl_rcvd,'')='Y'), SUM(IFNULL(qrz_qsl_rcvd,'')='Y'), "
               "SUM(IFNULL(qsl_rcvd,'')='Y'), SUM(IFNULL(lotw_qsl_sent,'')='Y'), SUM(IFNULL(eqsl_qsl_sent,'')='Y'), "
               f"SUM(IFNULL(qsl_sent,'')='Y') FROM qso{where}")[0]
        out.update(first=r[0], last=r[1], calls=r[2], confirmed=r[3] or 0,
                   qsl={"lotw": r[4] or 0, "eqsl": r[5] or 0, "qrz": r[6] or 0, "paper": r[7] or 0},
                   sent={"lotw": r[8] or 0, "eqsl": r[9] or 0, "paper": r[10] or 0})
        # one row per call, band and mode: the page counts countries / continents / zones from it
        out["slots"] = [[a, b or "", m or "", k, cf or 0, t0, ct or "", cq or "", it or ""] for a, b, m, k, cf, t0, ct, cq, it in ex(
            f"SELECT call, band, mode, COUNT(*), MAX({conf}), MIN(ts), MAX(UPPER(cont)), MAX(cqz), MAX(ituz) FROM qso{where} GROUP BY 1, 2, 3")]
        # when: hour of the day (per band), weekday, month, day
        out["hours"] = [[b or "", h, k] for b, h, k in ex(f"SELECT band, (ts / 3600) % 24, COUNT(*) FROM qso{where} GROUP BY 1, 2")]
        wd = [0] * 7                                            # Monday first
        for d, k in ex(f"SELECT CAST(strftime('%w', ts, 'unixepoch') AS INTEGER), COUNT(*) FROM qso{where} GROUP BY 1"):
            wd[(d + 6) % 7] = k
        out["wdays"] = wd
        out["months"] = [[m, k] for m, k in ex(f"SELECT SUBSTR(qso_date, 1, 6), COUNT(*) FROM qso{where} GROUP BY 1 ORDER BY 1")]
        days = ex(f"SELECT qso_date, COUNT(*) FROM qso{where} GROUP BY 1 ORDER BY 1")
        best = max(days, key=lambda x: x[1])
        run = top = 0
        prev = None
        for d, _ in days:                                       # the longest run of days with a QSO
            try:
                day = datetime.date(int(d[:4]), int(d[4:6]), int(d[6:8]))
            except (TypeError, ValueError):
                continue
            run = run + 1 if prev and (day - prev).days == 1 else 1
            top, prev = max(top, run), day
        h = ex(f"SELECT ts / 3600, COUNT(*) FROM qso{where} GROUP BY 1 ORDER BY 2 DESC LIMIT 1")[0]
        out["active"] = {"days": len(days), "best_day": [best[0], best[1]], "streak": top, "best_hour": [h[0] * 3600, h[1]]}
        # how far and where: distance buckets, the best DX of each band, the beam headings (16 sectors)
        dist = [0] * (len(DIST_EDGES) + 1)
        nd = tot = 0
        for km, k in ex(f"SELECT CAST(distance AS INTEGER), COUNT(*) FROM qso{w_and}IFNULL(distance,'')<>'' GROUP BY 1"):
            dist[next((i for i, e in enumerate(DIST_EDGES) if km < e), len(DIST_EDGES))] += k
            nd, tot = nd + k, tot + km * k
        out["dist"] = {"edges": DIST_EDGES, "n": dist, "avg": round(tot / nd) if nd else None}
        out["odx"] = [[b or "", a, km, g or "", m or "", d or ""] for b, a, km, g, m, d in ex(
            f"SELECT band, call, MAX(CAST(distance AS INTEGER)), gridsquare, mode, qso_date FROM qso{w_and}IFNULL(distance,'')<>'' GROUP BY band")]
        az = [0] * 16
        for a, k in ex(f"SELECT CAST(ant_az AS INTEGER), COUNT(*) FROM qso{w_and}IFNULL(ant_az,'')<>'' GROUP BY 1"):
            az[round((a % 360) / 22.5) % 16] += k
        out["az"] = az
        # grid squares (4 characters) per band, worked / confirmed
        out["grids"] = [[b or "", g, cf or 0] for b, g, cf in ex(
            f"SELECT band, UPPER(SUBSTR(gridsquare, 1, 4)), MAX({conf}) FROM qso{w_and}LENGTH(gridsquare)>=4 GROUP BY 1, 2")
            if len(g) == 4 and g[:2].isalpha() and g[2:].isdigit()]
        # the reports of the dB modes, per band: what they gave us (S of them = our signal) and what we gave them
        ph = ", ".join("?" * len(DB_MODES))
        rep = {}
        for col, key in (("rst_sent", "s"), ("rst_rcvd", "r")):
            for b, avg, k in c.execute(
                    f"SELECT band, AVG(CAST({col} AS INTEGER)), COUNT(*) FROM qso{w_and}mode IN ({ph}) AND {col} GLOB '*[0-9]*' "
                    f"AND {col} NOT GLOB '*[^0-9+-]*' AND CAST({col} AS INTEGER) BETWEEN -40 AND 40 GROUP BY 1", [*args, *DB_MODES]):
                rep.setdefault(b or "", {})[key] = [round(avg, 1), k]
        out["reports"] = rep
        out["topcalls"] = [list(x) for x in ex(
            f"SELECT call, COUNT(*), COUNT(DISTINCT band), MAX(ts) FROM qso{where} GROUP BY call ORDER BY 2 DESC, 4 DESC LIMIT 12")]
        out["sources"] = {s or "?": k for s, k in ex(f"SELECT source, COUNT(*) FROM qso{where} GROUP BY 1 ORDER BY 2 DESC")}
    finally:
        c.close()
    return out


def register(app):
    from flask import jsonify, request

    @app.route("/api/hamlog/detail")
    def api_hamlog_detail():
        a = request.args
        return jsonify(detail(a.get("q", ""), a.get("band", ""), a.get("mode", ""), a.get("src", ""), a.get("qsl", "")))
