"""Magnetic declination from the World Magnetic Model WMM2025 (NOAA NCEI and BGS, public domain).

Needed for the wind aloft of ehs.py: Mode S BDS 6,0 reports the magnetic heading of an aircraft, the wind needs the true
one. The spherical harmonic sum (degree 12) follows the WMM2025 technical report; the code is modelled on pygeomag
(MIT licence). Valid 2025.0-2030.0 (the secular variation is extrapolated outside). One call is a few hundred multiplies;
the callers cache the result per 0.5 degree cell, so it runs a few times per session.
"""
import math
import time

EPOCH = 2025.0
N = 12
A_KM = 6371.2                       # geomagnetic reference radius
WGS84_A = 6378.137
WGS84_F = 1 / 298.257223563

# n m g h gdot hdot (nT, nT/year), WMM-2025, released 2024-11-13
_COF = """
1 0 -29351.8 0.0 12.0 0.0
1 1 -1410.8 4545.4 9.7 -21.5
2 0 -2556.6 0.0 -11.6 0.0
2 1 2951.1 -3133.6 -5.2 -27.7
2 2 1649.3 -815.1 -8.0 -12.1
3 0 1361.0 0.0 -1.3 0.0
3 1 -2404.1 -56.6 -4.2 4.0
3 2 1243.8 237.5 0.4 -0.3
3 3 453.6 -549.5 -15.6 -4.1
4 0 895.0 0.0 -1.6 0.0
4 1 799.5 278.6 -2.4 -1.1
4 2 55.7 -133.9 -6.0 4.1
4 3 -281.1 212.0 5.6 1.6
4 4 12.1 -375.6 -7.0 -4.4
5 0 -233.2 0.0 0.6 0.0
5 1 368.9 45.4 1.4 -0.5
5 2 187.2 220.2 0.0 2.2
5 3 -138.7 -122.9 0.6 0.4
5 4 -142.0 43.0 2.2 1.7
5 5 20.9 106.1 0.9 1.9
6 0 64.4 0.0 -0.2 0.0
6 1 63.8 -18.4 -0.4 0.3
6 2 76.9 16.8 0.9 -1.6
6 3 -115.7 48.8 1.2 -0.4
6 4 -40.9 -59.8 -0.9 0.9
6 5 14.9 10.9 0.3 0.7
6 6 -60.7 72.7 0.9 0.9
7 0 79.5 0.0 -0.0 0.0
7 1 -77.0 -48.9 -0.1 0.6
7 2 -8.8 -14.4 -0.1 0.5
7 3 59.3 -1.0 0.5 -0.8
7 4 15.8 23.4 -0.1 0.0
7 5 2.5 -7.4 -0.8 -1.0
7 6 -11.1 -25.1 -0.8 0.6
7 7 14.2 -2.3 0.8 -0.2
8 0 23.2 0.0 -0.1 0.0
8 1 10.8 7.1 0.2 -0.2
8 2 -17.5 -12.6 0.0 0.5
8 3 2.0 11.4 0.5 -0.4
8 4 -21.7 -9.7 -0.1 0.4
8 5 16.9 12.7 0.3 -0.5
8 6 15.0 0.7 0.2 -0.6
8 7 -16.8 -5.2 -0.0 0.3
8 8 0.9 3.9 0.2 0.2
9 0 4.6 0.0 -0.0 0.0
9 1 7.8 -24.8 -0.1 -0.3
9 2 3.0 12.2 0.1 0.3
9 3 -0.2 8.3 0.3 -0.3
9 4 -2.5 -3.3 -0.3 0.3
9 5 -13.1 -5.2 0.0 0.2
9 6 2.4 7.2 0.3 -0.1
9 7 8.6 -0.6 -0.1 -0.2
9 8 -8.7 0.8 0.1 0.4
9 9 -12.9 10.0 -0.1 0.1
10 0 -1.3 0.0 0.1 0.0
10 1 -6.4 3.3 0.0 0.0
10 2 0.2 0.0 0.1 -0.0
10 3 2.0 2.4 0.1 -0.2
10 4 -1.0 5.3 -0.0 0.1
10 5 -0.6 -9.1 -0.3 -0.1
10 6 -0.9 0.4 0.0 0.1
10 7 1.5 -4.2 -0.1 0.0
10 8 0.9 -3.8 -0.1 -0.1
10 9 -2.7 0.9 -0.0 0.2
10 10 -3.9 -9.1 -0.0 -0.0
11 0 2.9 0.0 0.0 0.0
11 1 -1.5 0.0 -0.0 -0.0
11 2 -2.5 2.9 0.0 0.1
11 3 2.4 -0.6 0.0 -0.0
11 4 -0.6 0.2 0.0 0.1
11 5 -0.1 0.5 -0.1 -0.0
11 6 -0.6 -0.3 0.0 -0.0
11 7 -0.1 -1.2 -0.0 0.1
11 8 1.1 -1.7 -0.1 -0.0
11 9 -1.0 -2.9 -0.1 0.0
11 10 -0.2 -1.8 -0.1 0.0
11 11 2.6 -2.3 -0.1 0.0
12 0 -2.0 0.0 0.0 0.0
12 1 -0.2 -1.3 0.0 -0.0
12 2 0.3 0.7 -0.0 0.0
12 3 1.2 1.0 -0.0 -0.1
12 4 -1.3 -1.4 -0.0 0.1
12 5 0.6 -0.0 -0.0 -0.0
12 6 0.6 0.6 0.1 -0.0
12 7 0.5 -0.1 -0.0 -0.0
12 8 -0.1 0.8 0.0 0.0
12 9 -0.4 0.1 0.0 -0.0
12 10 -0.2 -1.0 -0.1 -0.0
12 11 -1.3 0.1 -0.0 0.0
12 12 -0.7 0.2 -0.1 -0.1
"""

_C = [tuple(float(x) for x in line.split()) for line in _COF.strip().splitlines()]


def _year(t):
    tm = time.gmtime(t)
    return tm.tm_year + (tm.tm_yday - 1) / 365.25


def declination(lat, lon, alt_km=0.0, t=None):
    """Magnetic declination (degrees, east positive) at a geodetic position, height above the ellipsoid in km."""
    dt = _year(time.time() if t is None else t) - EPOCH
    phi, lam = math.radians(lat), math.radians(lon)
    # geodetic -> geocentric spherical
    e2 = WGS84_F * (2 - WGS84_F)
    sp, cp = math.sin(phi), math.cos(phi)
    rc = WGS84_A / math.sqrt(1 - e2 * sp * sp)
    p = (rc + alt_km) * cp
    z = (rc * (1 - e2) + alt_km) * sp
    r = math.hypot(p, z)
    phic = math.asin(z / r)
    ct, st = math.sin(phic), max(math.cos(phic), 1e-9)      # cos / sin of the geocentric colatitude
    # Schmidt semi-normalised associated Legendre functions and their derivatives by the colatitude
    P = [[0.0] * (N + 1) for _ in range(N + 1)]
    dP = [[0.0] * (N + 1) for _ in range(N + 1)]
    P[0][0] = 1.0
    for n in range(1, N + 1):
        if n == 1:
            P[1][1], dP[1][1] = st, ct
        else:
            k = math.sqrt((2 * n - 1) / (2 * n))
            P[n][n] = k * st * P[n - 1][n - 1]
            dP[n][n] = k * (st * dP[n - 1][n - 1] + ct * P[n - 1][n - 1])
        for m in range(n):
            q = math.sqrt(n * n - m * m)
            k2 = math.sqrt((n - 1) ** 2 - m * m) if n > 1 else 0.0
            pm2 = P[n - 2][m] if n >= 2 else 0.0
            dpm2 = dP[n - 2][m] if n >= 2 else 0.0
            P[n][m] = ((2 * n - 1) * ct * P[n - 1][m] - k2 * pm2) / q
            dP[n][m] = ((2 * n - 1) * (ct * dP[n - 1][m] - st * P[n - 1][m]) - k2 * dpm2) / q
    xp = yp = zp = 0.0
    for n, m, g, h, gd, hd in _C:
        n, m = int(n), int(m)
        g += gd * dt
        h += hd * dt
        f = (A_KM / r) ** (n + 2)
        cm, sm = math.cos(m * lam), math.sin(m * lam)
        xp += f * (g * cm + h * sm) * dP[n][m]
        yp += f * m * (g * sm - h * cm) * P[n][m] / st
        zp -= (n + 1) * f * (g * cm + h * sm) * P[n][m]
    # north component back to the geodetic frame (east does not change)
    d = phic - phi
    x = xp * math.cos(d) - zp * math.sin(d)
    return math.degrees(math.atan2(yp, x))
