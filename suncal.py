"""SUN SCAN: the rotor calibration (azimuth and elevation) from the noise of the sky, SATELLITES › SUN NOISE.

On 2 m the Sun is not alone in the sky: the centre of the Galaxy is as strong as the quiet Sun, and at the end of
December it stands only about 10 degrees from it. The warm ground and the noise of the town along the horizon come on
top. A single peak fitted to a sweep in azimuth finds the middle of all that, tens of degrees from the Sun.

So the whole picture is fitted at once. The page (static/snfast.js) sweeps the antenna in azimuth at several elevations
and in elevation through the Sun, every way there and back, in a few minutes; here the noise expected at each reading is

    P = c + g (sky + Sun + ground 290 K) + noise of the horizon in 20 degree pieces of azimuth

seen through a Gaussian beam with a ring of side lobes. The sky is the 408 MHz survey (Haslam et al. 1982, Remazeilles et al. 2015, NASA LAMBDA)
in 5 degree cells scaled to the frequency by its spectral index, turned to the place and time of each reading, and the
Sun has its flux and its position of that moment, so the turning of the Earth does not matter. Found by least squares:
the error of azimuth and elevation, the lag of the position reading against the noise, the beam width; c, g and the
noise of the horizon are not negative (NNLS). The side lobes matter: noise of the town that comes in through them pulls
a plain Gaussian several degrees off.

The uncertainty is measured, not assumed: the fit is repeated without each sweep in turn (jackknife) and with half and
twice the solar flux, without side lobes and with a coarser horizon.
"""
import base64
import json
import math
import os
import subprocess
import sys

import numpy as np

T_CMB = 2.7
SKY_INDEX = 2.55                  # brightness temperature of the galaxy ~ f^-2.55 between 100 and 500 MHz
T_GROUND = 290.0
CELL = 5.0
WIDTHS = np.array([16.0, 20.0, 25.0, 31.0, 38.0, 46.0, 56.0, 68.0])      # beam widths the maps are worked out for
GRID = 3.0                        # degrees: the grid of the maps
HORIZON_STEP = 20.0               # degrees of azimuth of one piece of the horizon
HORIZON_EL = 1.5                  # degrees: the noise of the town comes from roofs and masts a little above the horizon
MAX_LOBE = 0.08                   # side lobes against the main beam, power (-11 dB)
MAX_ERR = 30.0                    # degrees: the largest error looked for (the limit of the EL offset too)
MAX_LAG_S = 3.0
BIN_DEG = 2.5                     # the readings of a sweep are averaged (median) in bins of this size
GOOD_SIGMA = 3.0                  # degrees: a result less certain than this is not offered for APPLY
MIN_SKY_DB = 0.4                  # the Sun and the galaxy have to lift the noise at least this much
# strong radio sources left out of the map: RA, Dec (degrees), Jy at 144 MHz, spectral index
SOURCES = ((299.87, 40.73, 10900.0, 0.7), (350.85, 58.81, 11000.0, 0.77))      # Cyg A, Cas A

# 408 MHz, 36 rows of declination from -90, 72 columns of right ascension, one byte a cell: T = 10 K exp(byte / 50)
SKY408 = (
    'FfcGMF)=VOFD@-BDJUo?CnqK)BqJgrA|fIpA|fLrA|xdyCn+i{EG;fCFflPPGBPqVGcz+YG&D6eH8nOhH8V0XFfcGMFE1}JF)}hSFfJ@9CL|*x'
    'BO)OoARiqY8yp-Q9v&YbAR;6tCn+i{E-x@JGBh+ZH8(goI5;>rH#asmHZ(IZFfJ@CEiEoDD=RB2Dk&)`Dk&!>BqJdqARrzd9vvJVA0Qqb9UUMd'
    'Bqb>=FEKJSIXXHyI5#yiG&ngrJwQQ0KRh`$G%_$RFfJ-7C@L&0E-^GSD<&i(BP1aqA0j3zGASM!93LSfARiqY9UmbjC@wKJIzUB8NJK?OMnOJ6'
    'Jv}`?LP0@4JvlZsGcz+VE-ox9EG{lDD=jT8D<>r(ARina92_MzK`<E@7#tuT9wH+mBPT90IzUNIQ(IqUWMX4pT2@g}PfbfpOi4mLI5ROYGBYzV'
    'FE1@CEh;N4C@3f?Dk&!>Bp@6b85kEB932`N92_4bBPc8|H9JODaCmTTb#ZlqeT<WXe{yPNVOv{SQcOugJUBBlH8(diFfA%3CMPE;BO)OoAtNOx'
    'CL|&q92*xH92p!P8yOuXD=#)aNmz1sbzD_ZQBqY}UTAc9g^Y`ad2wiETuw+rKRh`)I5smdEGi`<BqJjvARZqf9vvSdAs`?f932`P9v&VY8yzVy'
    'J3vBBQcy`iLq0h?LqthTOI2K5VQGD#tCW3qYgkT1LO?t|JvlTnEh#1>A|oRsARZnZ9334W9vm7N7#bKF92_1YBPB02MsaLeM>;k(Gb}7DFgH3u'
    'Nl{f)T4i&9k*ubQc4S#gMMOeFJvlctE-5A>BO)UrBO@Un92^}T85$TC78n*87Z)8PDJ(HGL}+D4J2){cDk&!>CoC&HNk>RdS6*drdWof>er#h?'
    'OG!mTKtDP%EGQ%+BO@avB_t#zAs!wc8W|Z95fvC16&M>IA}TyULPbJAKRYfVA0R3zCM+>JKte@JQd?YLW^8|^o_uXwQBg}pKRGimD<vW%A|fOu'
    'BqJgrBO)Lh85b215ET~|6c`sACo48OHat5wJ2@>QARs0pASyUQLq$YAL`qIkSYd62vY&lsT2x9xIx{mdEF&Hr93dqoB_<>yA|N0f7#S216Brs4'
    '7aJHNEiyVeGBPhHBqt~(AQ>DSB`hj2Hab8)KSM`MQCVJbl){g3TU1LxHZwCZEhQfr93mwoC@3Z-Bq1Oi7#0*26&M^B7a$-hF*Q9nEGQuv9UdAU'
    '9~c-PBq%B^F)%bcJwQD}OjKNFd7!R?Ur<UqG%YVND<~iyB_${*Dk&){Cn6vn85R^67#bfNASo&_H9SBzC?XsfA0izeBOxFqCMYT^DJ(HHIzT`^'
    'KuAzpXMU@VXI4i$H7+nNFDoS`Cn_r{C@Cr|DkdZ!85tHC8XF-XCoeEGJU%rpBp@9Y93USaAtNFtCnzc_DJn5FI6pu?LPbkeVsewDc41URH#9Rd'
    'GcG74Cn_f;9wR3xC?z5t85tKA7abxbG&nIhKRY%n9vT-A7abfP9v>kiCoL{3Cn+s5H#s^xJw!=RU2uV<j%-v&Iy5jXFDxV<Atodr8y_PmC?_W-'
    'ARQSQ8XhMoH$O8xLNh2L85R)_6BiX592z1YB{DE9DJd&4H#IReIzUNHS7&#MqIqCTKsYioGAJM&BPJps9U~<tC@L!{B_kgpBPA^<Ha|E<LNO*F'
    '8y67{5)%;>8X6xQ9V{^}Dkv&2H8(muJwr@QQ)6m(mxXOvMmsk$EhHWzCMF~wCMhN+D=jWAD=8%<Co3;9JU>54LNO;E8x;`_6BH2@7aSfQ93(C>'
    'F)S`GH$6f`Nlj8&V`E%uf|GPwNj@|%Dkmr_D=Q`>C@3Z-EG{xLFfAx6GB!CpJwZo9I4~z792ON36&M&B8y+GbA0I0*G&3|fJ3m55PEb@=T2fSD'
    'ZiISOLpn7wFEKDLFD@u3CnhH-DlRiNG%+wTI6FH#KS@hMJU1~aBN`SJ6&W8M9UdSb933PqH#<Q?Lq$hRPEbxsM@LUuUubz%MLjq;G&3|cFDND?'
    'CMhW>DK9iPI5sjeG&wgsSW8SnIW;aSBpVVD6BQjC8y_JdAs!(iB`h;JK0-r9L_a$_K0-xLR90nUPC-6BHa9vkDJCc-DJdu^DlRcIH8U_QFE~9y'
    'Nklw2GchY9AsG@64-pp{8XF)Y9v&YeBqb;+EiNxIG&MIiHa9&)OiWc~TuenfGc+_WC@L!}E-Wl8Dl9QGGBGnUHatK`NIg0^H8LzFAQ=-74i69+'
    '8yO!U92yuPA|oRuB`7K_FD@=EEH5`aKtoDkYg<Y`HZwFYEHE!EE-x)EFEBPaH#ayuLPJGJNIy6@GcYbFA{iDC5fBg-8X6!V9UU1O9v>hgBqk>+'
    'D=8-?C@C;AG&((0aC=-yK{`7+GBPkPE-^DSH#$8&K0iQ1MoCCVK{_}!GB7VF9~u`H6ciH^7a1NP8XF!R92y-TAS5FrB_kvyC@3Z>FgH3-bdq~m'
    'M@2zAIyp5lG&D6iJ3Kx?L`O+aQ&3M$LOnP&GcYhJC?Ogf7Zw#27#JKL8yX)TARHVZ9v~tjBPA*-DJmx`H9S8^U21DwP)|iVIy*TvLq<VAK|eu6'
    'M@>*vQ%*}qLq0k<H8e3UEGs1=AsibT8yg%R9v>nf9U>zmBO@j$Dl9H9Ei5fEIXgf@NK<5IWLQo{L_$G8QczA!PEJr#RasV0O-o2cLqR(^HZ(Ia'
    'F)%GDCnO{xAs`|m9vvVdA|)duCL|~;D=aTCFflbdJw81=J3mKJTwGgQUUsTiSXEY8TUlFWTUAd@OG!pUKRr7+HZw3XGA}MIEGH%;BO)RqAs`|p'
    'BqAgzD=RH6EiN!IG&MImIW;pfG&wv%Nl;i@UTI}sT~=0AR8&+_P)$llMM6J3J32TvGcGAAD=R81Dkmo=B_kvwAtNIsBqAdwDk>{4FfuVSGB7YT'
    'H8C(TF*G+kK}k+dQc_S?OiD>fN=!>hM?*n9IXE{qG&D3bFDM}&ARr(f9v>nkBqJjvAtEFuB_t#!B`7K^EG;c9Eh{W9E-fuEF)}kYIzK`~L`FtP'
    'LPSJELP0@3Jv%ryHZ?OcFfA-BDkdQxA0HhY92^}VAt56pARizjBqb;*CnY2#B_<~*CMG8-Dk>{1EG;lGGdMdtJ3Ku;I665vH#RjhF)uDIE-fl1'
    'CM6{%CnqK)CM6{!A|xdwBqSswBO)UuCMYQ?Dkdf;C@3c=Cnh8$Bqb&%CnzZ^EG;lGGc+_dDJm)|Dk>={C@3f>CnqN-CnqN-C@Lx|EGsK3D=RB2'
    'Dk&%@CnqT?Dk>@}Dk>@}Dk&)`C?_T-CnqN-CMG5)CnzT;C@3c<')



def sky_cells(f_mhz):
    """The cells of the sky map -> (ra, dec in degrees, solid angle in sr, brightness temperature at f_mhz in K)."""
    b = np.frombuffer(base64.b85decode("".join(SKY408)), np.uint8).astype(float)
    t = (10.0 * np.exp(b / 50.0) - T_CMB) * (f_mhz / 408.0) ** -SKY_INDEX + T_CMB
    dec, ra = (v.ravel() for v in np.meshgrid(np.arange(-90 + CELL / 2, 90, CELL), np.arange(CELL / 2, 360, CELL), indexing="ij"))
    omega = math.radians(CELL) ** 2 * np.cos(np.radians(dec))
    lam = 299.792458 / f_mhz
    k2 = 2 * 1.380649e-23 / (lam * lam)
    for r, d, jy, idx in SOURCES:
        i = int((d + 90) // CELL) * int(360 / CELL) + int(r // CELL)
        t[i] += jy * (f_mhz / 144.0) ** -idx * 1e-26 / k2 / omega[i]
    return ra, dec, omega, t


def unit(az, el):
    az, el = np.radians(az), np.radians(el)
    return np.stack((np.cos(el) * np.sin(az), np.cos(el) * np.cos(az), np.sin(el)), axis=-1)


def to_azel(ra, dec, t, lat, lon):
    """Equatorial -> azimuth, elevation (degrees) at the unix time t."""
    d = t / 86400.0 + 2440587.5 - 2451545.0
    h = np.radians((280.46061837 + 360.98564736629 * d + lon - ra) % 360.0)
    la, de = math.radians(lat), np.radians(dec)
    el = np.degrees(np.arcsin(np.clip(math.sin(la) * np.sin(de) + math.cos(la) * np.cos(de) * np.cos(h), -1, 1)))
    az = np.degrees(np.arctan2(-np.cos(de) * np.sin(h), np.sin(de) * math.cos(la) - np.cos(de) * np.cos(h) * math.sin(la)))
    return az % 360.0, el


def beam(cos_angle, width):
    ang = np.degrees(np.arccos(np.clip(cos_angle, -1, 1)))
    return np.exp(-4 * math.log(2) * (ang / width) ** 2)


def lobes(cos_angle, width):
    """The side lobes: a broad ring around the main beam (times the lobe level, a parameter of the fit)."""
    ang = np.degrees(np.arccos(np.clip(cos_angle, -1, 1))) / width
    return np.exp(-4 * math.log(2) * ((ang - 1.65) / 0.9) ** 2)


def tenths(cos_angle):
    return np.round(np.degrees(np.arccos(np.clip(cos_angle.astype(np.float32), -1, 1))) * 10).astype(np.int16)


def sun_temp(sfu, f_mhz, omega):
    """Antenna temperature (K) of the Sun in the middle of a beam of the solid angle omega (sr)."""
    lam = 299.792458 / f_mhz
    return sfu * 1e-22 * lam * lam / (2 * 1.380649e-23 * omega)


def wrap(d):
    return (np.asarray(d) + 180.0) % 360.0 - 180.0


class Maps:
    """What the antenna receives around the Sun for each of WIDTHS: the sky with the ground, and each piece of the horizon."""

    def __init__(self, f_mhz, t, lat, lon, sun_az, az_half):
        self.az0, self.f_mhz = sun_az, f_mhz
        self.gx = np.arange(-az_half, az_half + GRID, GRID)
        self.gy = np.arange(-MAX_ERR - 6, 91 + GRID, GRID)
        gy, gx = np.meshgrid(self.gy, self.gx, indexing="ij")
        p = unit(gx.ravel() + sun_az, gy.ravel())
        ra, dec, om, temp = sky_cells(f_mhz)
        az, el = to_azel(ra, dec, t, lat, lon)
        above = el > 0
        # the ground: the same cells, those under the horizon
        cells, w_c = unit(az, el), om * np.where(above, temp, T_GROUND)
        strip = np.arange(-180, 180, 5.0)
        # the angles in tenths of a degree once, then each pattern is only read from a table
        ang = tenths(p @ cells.T)
        ang_h = tenths(p @ unit(strip + sun_az, 0.0 * strip + HORIZON_EL).T)
        cos_t = np.cos(np.radians(np.arange(1801) / 10.0))
        self.sums, self.strips = [], []
        for w in WIDTHS:
            for pattern in (beam, lobes):       # the sums of the main beam and of the side lobes (at level 1)
                table = pattern(cos_t, w).astype(np.float32)
                g = table[ang]
                self.sums.append(np.stack((g @ w_c.astype(np.float32), g @ om.astype(np.float32))))
                self.strips.append(table[ang_h])
        self.strip, self.half = strip, az_half + 45.0
        self.horizon(HORIZON_STEP)

    def horizon(self, step):
        """The horizon in pieces of `step` degrees of azimuth (triangles that overlap by half)."""
        n = int(math.ceil(self.half / step))
        nodes = np.arange(-n, n + 1) * step
        nodes = nodes[np.abs(nodes) < 180]
        hat = np.maximum(0, 1 - np.abs(wrap(self.strip[:, None] - nodes[None, :])) / step)
        v = [np.concatenate((a, (b @ hat).T)) for a, b in zip(self.sums, self.strips)]
        # (width, beam / lobes, sky / solid angle / pieces, el, az)
        self.v = np.stack(v).reshape((len(WIDTHS), 2, -1, len(self.gy), len(self.gx)))

    def at(self, daz, el, width, lobe):
        """(sky + ground in K, solid angle of the beam, pieces of the horizon) at true azimuths daz from the Sun of the map and elevations el."""
        fx = np.clip((daz - self.gx[0]) / GRID, 0, len(self.gx) - 1.001)
        fy = np.clip((el - self.gy[0]) / GRID, 0, len(self.gy) - 1.001)
        fw = min(max(float(np.interp(width, WIDTHS, np.arange(len(WIDTHS)))), 0), len(WIDTHS) - 1.001)
        ix, iy, iw = fx.astype(int), fy.astype(int), int(fw)
        ax, ay, aw = fx - ix, fy - iy, fw - iw
        v = 0.0
        for kw, cw in ((iw, 1 - aw), (iw + 1, aw)):
            for ky, cy in ((iy, 1 - ay), (iy + 1, ay)):
                for kx, cx in ((ix, 1 - ax), (ix + 1, ax)):
                    m = self.v[kw][:, :, ky, kx]
                    v = v + cw * cy * cx * (m[0] + lobe * m[1])
        return v[0] / v[1], v[1], v[2:]


def bin_sweep(sw, k):
    """The readings of one sweep in bins of BIN_DEG along its axis (medians: a burst does not pull them)
    -> rows (t, az, el, daz/dt, del/dt, dB, n, sweep)."""
    t, az, el, db = (np.asarray(sw[c], float) for c in ("t", "az", "el", "db"))
    ok = np.isfinite(t + az + el + db) & (el <= 90)
    t, az, el, db = t[ok], az[ok], el[ok], db[ok]
    if len(t) < 5:
        return []
    az = az[0] + wrap(az - az[0])
    x = az if sw["axis"] == "az" else el
    key = np.round(x / BIN_DEG).astype(int)
    out = []
    for b in np.unique(key):
        i = key == b
        if i.sum() < 2:
            continue
        near = np.abs(t - np.median(t[i])) < 1.5          # the speed around the bin
        va, ve = (np.polyfit(t[near] - t[0], v[near], 1)[0] if near.sum() > 3 and np.ptp(t[near]) > 0.5 else 0.0 for v in (az, el))
        out.append((np.median(t[i]), np.mean(az[i]), np.mean(el[i]), va, ve, np.median(db[i]), i.sum(), k))
    return out


def measure_lag(rows, sweeps):
    """The lag of the position reading (s) from the sweeps alone: the same way there and back has to give the same noise
    at the same place, whatever the noise is. None = no such pairs, or the noise is too flat to tell."""
    lags = np.arange(-1.0, MAX_LAG_S + 0.01, 0.1)
    total, pairs = np.zeros(len(lags)), 0
    ids = [int(k) for k in np.unique(rows[:, 7])]
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            ra, rb = rows[rows[:, 7] == a], rows[rows[:, 7] == b]
            c = 1 if sweeps[a]["axis"] == "az" else 2
            if sweeps[a]["axis"] != sweeps[b]["axis"] or np.mean(ra[:, c + 2]) * np.mean(rb[:, c + 2]) >= 0:
                continue
            if c == 1 and abs(np.median(ra[:, 2]) - np.median(rb[:, 2])) > 8:
                continue                 # another elevation
            xa, xb = ra[:, c], rb[:, c]
            if c == 1:
                xb = xa[0] + wrap(xb - xa[0])
                xa = xa[0] + wrap(xa - xa[0])
            grid = np.arange(max(xa.min(), xb.min()) + 5, min(xa.max(), xb.max()) - 5, BIN_DEG)
            if len(grid) < 8:
                continue
            pairs += 1
            for j, lag in enumerate(lags):
                ya, yb = xa + lag * ra[:, c + 2], xb + lag * rb[:, c + 2]
                oa, ob = np.argsort(ya), np.argsort(yb)
                d = np.interp(grid, ya[oa], ra[oa, 5]) - np.interp(grid, yb[ob], rb[ob, 5])
                total[j] += np.mean((d - np.median(d)) ** 2)
    j = int(np.argmin(total))
    if not pairs or j in (0, len(lags) - 1) or total[j] > 0.8 * total[int(np.argmin(np.abs(lags - lags[j] - 1.0)))]:
        return None
    return float(lags[j])


class Fit:
    def __init__(self, rows, sun, sfu, maps):
        """rows: bin_sweep of all sweeps; sun: (az, el) at each row."""
        self.r, self.maps, self.sfu = rows, maps, sfu
        self.sun_az, self.sun_el = sun
        self.db = rows[:, 5] - np.median(rows[:, 5])
        self.p = 10 ** (self.db / 10)
        self.keep = np.ones(len(rows), bool)
        self.wt = np.sqrt(np.minimum(rows[:, 6], 12) / 12.0) / self.p       # relative errors: the noise is even in dB
        self.sun_map_el = float(np.median(self.sun_el))
        self.max_lobe = MAX_LOBE
        self.lag, self.lag_tie = 0.3, 0.02       # the median filter of rotor.py; measure_lag() if it can
        self.known_width = None       # degrees from the data sheet of the antenna: ties the width loosely (± 10 %)

    def columns(self, q):
        daz, dele, lag, width, lobe = q
        r = self.r
        az, el = r[:, 1] + lag * r[:, 3] - daz, r[:, 2] + lag * r[:, 4] - dele        # where the antenna really points
        # the sky turns with the Sun: the map (of the middle of the scan) is read at the offset from the Sun
        sky, omega, _ = self.maps.at(wrap(az - self.sun_az), el - (self.sun_el - self.sun_map_el), width, lobe)
        _, _, hor = self.maps.at(wrap(az - self.maps.az0), el, width, lobe)                     # the horizon stands
        cosa = np.sum(unit(az, el) * unit(self.sun_az, self.sun_el), axis=1)
        sun = (beam(cosa, width) + lobe * lobes(cosa, width)) * sun_temp(self.sfu, self.maps.f_mhz, omega)
        return np.vstack((np.ones(len(r)), sky + sun, hor)).T

    def solve(self, q):
        from scipy.optimize import nnls
        a = self.columns(q) * self.wt[:, None]
        scale = np.maximum(np.abs(a).max(axis=0), 1e-12)
        k = self.keep
        c, _ = nnls(a[k] / scale, (self.p * self.wt)[k])
        return a / scale, c, scale

    def resid(self, q):
        a, c, _ = self.solve(q)
        # ties: the lag, the side lobes of a usual Yagi, the known width
        w = q[3] / self.known_width - 1 if self.known_width else 0.0
        return np.append(((a @ c) - self.p * self.wt)[self.keep], [self.lag_tie * (q[2] - self.lag), 0.5 * (q[4] - 0.02), w])

    def refine(self, q0):
        from scipy.optimize import least_squares
        lo = [-MAX_ERR, -MAX_ERR, -MAX_LAG_S, WIDTHS[0], 0.0]
        hi = [MAX_ERR, MAX_ERR, MAX_LAG_S, WIDTHS[-1], self.max_lobe]
        q0 = np.clip(q0, np.array(lo) + 1e-6, np.array(hi) - 1e-6)
        return least_squares(self.resid, q0, bounds=(lo, hi), x_scale=[3, 3, 0.5, 6, 0.03], diff_step=1e-3,
                             loss="soft_l1", f_scale=0.03, max_nfev=40)

    def search(self):
        """Best fit from a coarse grid of errors and beam widths, so it does not stop in a side minimum."""
        tries = []
        for w in (24.0, 34.0, 48.0):
            for a in np.arange(-24, 25, 8.0):
                for e in np.arange(-16, 17, 8.0):
                    tries.append((float(np.sum(self.resid((a, e, self.lag, w, 0.02)) ** 2)), (a, e, self.lag, w, 0.02)))
        tries.sort(key=lambda v: v[0])
        starts = []
        for _, q in tries:
            if all(abs(q[0] - s[0]) + abs(q[1] - s[1]) > 10 for s in starts):
                starts.append(q)
            if len(starts) == 3:
                break
        return min((self.refine(q) for q in starts), key=lambda s: s.cost)


def sun_track(times, setup):
    import sattrack
    import sunnoise
    lk = sattrack.look(sunnoise.SunSat(), np.asarray(times, float), setup)
    return lk["az"], lk["el"]


def calibrate(sweeps, f_hz, sfu, setup, width=None):
    """sweeps: [{axis "az" / "el", t (unix s), az, el (the rotor reads, degrees), db (noise)}] -> {ok, why, az, el (the
    rotor reads this much too high), az_sigma, el_sigma, width, lag_s, sky_db, sweeps: [{axis, x, db, fit}] for the charts}."""
    rows = [r for k, s in enumerate(sweeps) for r in bin_sweep(s, k)]
    axes = {s["axis"] for s in sweeps}
    if len(rows) < 40 or axes != {"az", "el"}:
        return {"ok": False, "why": "too few readings: a whole scan in azimuth and elevation is needed"}
    rows = np.array(rows)
    sun = sun_track(rows[:, 0], setup)
    mid = float(np.median(rows[:, 0]))
    maz = float(sun_track([mid], setup)[0][0])
    half = min(170.0, float(np.max(np.abs(wrap(rows[:, 1] - maz)))) + MAX_ERR + 5)
    maps = Maps(f_hz / 1e6, mid, setup["lat"], setup["lon"], maz, half)
    fit = Fit(rows, sun, sfu, maps)
    fit.sun_map_el = float(sun_track([mid], setup)[1][0])
    fit.known_width = min(max(float(width), WIDTHS[0] + 1), WIDTHS[-1] - 1) if width else None
    lag = measure_lag(rows, sweeps)
    if lag is not None:
        fit.lag, fit.lag_tie = lag, 1.0
    q = fit.search().x
    # without each sweep in turn
    jk = []
    ids = np.unique(rows[:, 7])
    for k in ids:
        fit.keep = rows[:, 7] != k
        jk.append(fit.refine(q).x[:2])
    fit.keep = np.ones(len(rows), bool)
    n = len(ids)
    sig = np.sqrt((n - 1) / n * np.sum((np.array(jk) - np.mean(jk, axis=0)) ** 2, axis=0))
    # another solar flux, no side lobes, a coarser horizon: how much the answer leans on the model
    var = []
    for m in (0.5, 2.0):
        fit.sfu = sfu * m
        var.append(fit.refine(q).x[:2] - q[:2])
    fit.sfu = sfu
    fit.max_lobe = 1e-4
    var.append(fit.refine(q).x[:2] - q[:2])
    fit.max_lobe = MAX_LOBE
    maps.horizon(1.5 * HORIZON_STEP)
    var.append(fit.refine(q).x[:2] - q[:2])
    maps.horizon(HORIZON_STEP)
    sig = np.sqrt(sig ** 2 + np.mean(np.square(var), axis=0) + 0.5 ** 2)
    a, c, scale = fit.solve(q)
    model = a @ c / fit.wt
    sky = a[:, 1] * c[1] / fit.wt
    sky_db = float(10 * np.log10(np.max(model) / (np.max(model) - np.ptp(sky)))) if np.ptp(sky) < np.max(model) else 99.0
    rms = float(np.sqrt(np.mean((fit.db - 10 * np.log10(np.maximum(model, 1e-9))) ** 2)))
    out = {"ok": True, "az": round(float(q[0]), 1), "el": round(float(q[1]), 1), "az_sigma": round(float(sig[0]), 1),
           "el_sigma": round(float(sig[1]), 1), "lag_s": round(float(q[2]), 2), "width": round(float(q[3])),
           "lobe_db": round(10 * math.log10(max(q[4], 1e-3))), "sky_db": round(sky_db, 2), "rms_db": round(rms, 3), "sun_az": round(maz, 1), "sun_el": round(fit.sun_map_el, 1),
           "sweeps": []}
    base = float(np.min(fit.db))
    for k in ids:
        i = rows[:, 7] == k
        s = sweeps[int(k)]
        x = wrap(rows[i, 1] - sun[0][i]) if s["axis"] == "az" else rows[i, 2]
        o = np.argsort(x)
        out["sweeps"].append({"axis": s["axis"], "dir": s.get("dir", 1), "el": round(float(np.median(rows[i, 2])), 1),
                              "x": np.round(x[o], 2).tolist(), "db": np.round((fit.db[i] - base)[o], 3).tolist(),
                              "fit": np.round((10 * np.log10(np.maximum(model[i], 1e-9)) - base)[o], 3).tolist()})
    why = ""
    if sky_db < MIN_SKY_DB:
        why = f"the Sun and the galaxy lift the noise only by {sky_db:.1f} dB: check the antenna, the preamp and the frequency"
    elif max(abs(q[0]), abs(q[1])) > MAX_ERR - 1:
        why = f"the error would be over {MAX_ERR:.0f}°: something else than the sky was measured, or the rotor is far off"
    elif not WIDTHS[0] + 0.5 < q[3] < WIDTHS[-1] - 0.5:
        why = "no beam width fits the readings: local noise was measured, not the sky"
    elif max(sig) > GOOD_SIGMA:
        why = (f"not certain enough (AZ ± {sig[0]:.1f}°, EL ± {sig[1]:.1f}°, at most ± {GOOD_SIGMA:.0f}°): too much local noise; "
               "scan again, on another frequency or at another time of day")
    if why:
        out.update(ok=False, why=why)
    return out


# ---------- the fit runs in a process of its own: a few seconds of one core must not disturb the sound of the VFO ----------

FIT_TIMEOUT_S = 60
LAST_FILE = "suncal_last.json"        # data\: the readings of the last scan and the result, to look into it later


def run(body):
    """The fit of one scan {sweeps, f, sfu, width, setup} in a process with low priority -> the answer of calibrate()."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.run([sys.executable, os.path.abspath(__file__)], input=json.dumps(body), capture_output=True,
                           encoding="utf-8", timeout=FIT_TIMEOUT_S, creationflags=flags, env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "why": f"the fit took over {FIT_TIMEOUT_S} s"}
    if p.returncode:
        print(f"SUN SCAN: the fit failed: {p.stderr[-2000:]}")
        return {"ok": False, "why": "the fit failed (see the server log)"}
    return json.loads(p.stdout)


def main():
    b = json.load(sys.stdin)
    json.dump(calibrate(b["sweeps"], b["f"], b["sfu"], b["setup"], b.get("width")), sys.stdout)


if __name__ == "__main__":
    main()
