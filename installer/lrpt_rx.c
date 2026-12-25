/* lrpt_rx: the LRPT receiver of RADIMCOM (lrpt.py) for weak signals. Built by installer/build_lrpt.sh.
 *
 *   lrpt_rx SAMPLERATE [-f HZ] [-n NAME [-t UNIXTIME] [-p NAME]...]     stdin: IQ, 16 bit signed, the carrier within some
 *                                                                        200 Hz of HZ (0), rms about 100
 *   -n: the name of this receiver (VFO), -p: the names of others that may receive the same pass on other antennas; their
 *   signal is added to ours. -t: time of the first sample. For tests: -v (each frame to stderr, twice: more),
 *   -d FILE (the good frames), -w S (how long to wait for the others)
 *
 * No loops that can slip: the symbol clock and the carrier are estimated over a window around each moment, from the two
 * lines that z^2 of an OQPSK signal has at 2f +- the symbol rate. Their phases give the clock (their difference) and the
 * carrier (their sum). The clock is so sure that the place of the frames is kept through a fade.
 * A frame (1024 bytes, 114 ms) is then decoded as a whole and again and again:
 *   - BCJR decoder (exact probabilities) over the convolutional code with the differential code in its trellis
 *   - Reed-Solomon with the least sure bytes as erasures; it has 4 code words, each one that comes out is known data
 *     for the next run of the BCJR decoder, and so are the sync word and the header that follows from the last frame
 *   - the decided symbols correct the carrier and the level (no squaring loss)
 *
 * stdout: records, 4 bytes "LR" type 0, uint32 length, payload (little endian):
 *   'S' every 0.5 s of samples: float carrier Hz, int32 locked, int32 runs of the last frame (-1 = bad), float Es/N0 dB of all
 *       the receivers together, uint32 good frames, uint32 bad frames, int32 receivers in the last frame, 128 symbols int8 I, Q
 *   'P' one packet of the picture (112 x 8 pixels): uint16 apid, uint16 packet number, uint16 block (0 ... 182, step 14),
 *       uint16 day, uint32 ms of the day, 14 x 8 x 8 bytes (block, row, column)
 */
#include <complex.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
#include <windows.h>
#ifndef NOPIC
#include "meteor_decode/parser/mpdu_parser.h"
#include "meteor_decode/parser/mcu_parser.h"
#define LAST_BLOCK (MCU_PER_LINE - MCU_PER_MPDU)
#endif

typedef float complex cf;
typedef double complex cd;

#define RS 72000.0
#define FRAME 8192            /* symbols (= bits) of a frame */
#define TAU (2*M_PI)

static double _fs, _f0;
static int _verbose;
static FILE *_dump;

static cf cisf_(double p) { return cos(p) + I*sin(p); }

/* ---------- Reed-Solomon (255, 223), 4 interleaved, first root 112, primitive element alpha^11 ---------- */

static uint8_t _ex[512], _lg[256];      /* powers of beta = alpha^11 */
static uint8_t _noise[255];

static uint8_t gmul(uint8_t a, uint8_t b) { return a && b ? _ex[_lg[a] + _lg[b]] : 0; }
static uint8_t gdiv(uint8_t a, uint8_t b) { return a ? _ex[_lg[a] + 255 - _lg[b]] : 0; }

static void
rs_tables(void)
{
	int i, j, x = 1, a[255];
	uint8_t s = 0xFF;

	for (i=0; i<255; i++) {
		a[i] = x;
		x <<= 1;
		if (x > 255) x ^= 0x187;
	}
	for (i=0; i<510; i++) _ex[i] = a[i * 11 % 255];
	for (i=0; i<255; i++) _lg[_ex[i]] = i;
	for (i=0; i<255; i++) for (j=0; j<8; j++) {
		_noise[i] = _noise[i] << 1 | (s & 1);
		s = s >> 1 | ((s >> 7 ^ s >> 5 ^ s >> 3 ^ s) & 1) << 7;
	}
}

/* c: 255 bytes; era: positions of ne erasures. Returns the number of wrong bytes outside the erasures, -1 = not decodable
 * with at least `spare` check bytes left over */
static int
rs_decode(uint8_t *c, const uint8_t *era, int ne, int spare)
{
	uint8_t S[32], L[33] = {1}, B[33], T[33], O[32], d, x, num, den, pos[32], val[32];
	int i, j, n, any = 0, l, np = 0, deg;

	for (i=0; i<32; i++) {
		x = 0;
		for (j=0; j<255; j++) x = (x ? _ex[_lg[x] + (112+i) % 255] : 0) ^ c[j];     /* the first byte = the highest power */
		S[i] = x;
		any |= x;
	}
	if (!any) return 0;
	for (i=0; i<ne; i++) for (j=i+1; j>0; j--) L[j] ^= gmul(L[j-1], _ex[254 - era[i]]);
	memcpy(B, L, sizeof(B));
	l = ne;
	for (n=ne; n<32; n++) {
		d = 0;
		for (i=0; i<=n; i++) d ^= gmul(L[i], S[n-i]);
		memmove(B+1, B, 32);
		B[0] = 0;
		if (!d) continue;
		for (i=0; i<33; i++) T[i] = L[i] ^ gmul(d, B[i]);
		if (2*l <= n + ne) {
			l = n + 1 + ne - l;
			for (i=0; i<33; i++) B[i] = gdiv(L[i], d);
		}
		memcpy(L, T, sizeof(L));
	}
	for (deg=32; deg>0 && !L[deg]; deg--);
	if (deg != l || 2*(l - ne) + ne > 32 - spare) return -1;
	for (i=0; i<32; i++) for (O[i]=0, j=0; j<=i; j++) O[i] ^= gmul(S[i-j], L[j]);
	for (j=0; j<255; j++) {               /* byte j = power 254-j; root of the locator at beta^-(254-j) */
		const int r = (255 - (254-j)) % 255;
		x = 0;
		for (i=deg; i>=0; i--) x = (x ? _ex[_lg[x] + r] : 0) ^ L[i];
		if (x) continue;
		num = 0;
		for (i=31; i>=0; i--) num = (num ? _ex[_lg[num] + r] : 0) ^ O[i];
		den = 0;
		for (i=1; i<=deg; i+=2) if (L[i]) den ^= _ex[(_lg[L[i]] + r * (i-1)) % 255];
		if (!den || np >= 32) return -1;
		pos[np] = j;
		/* e = X^(1-112) * O(1/X) / L'(1/X) */
		x = gdiv(num, den);
		val[np++] = x ? _ex[(_lg[x] + r * 111) % 255] : 0;
	}
	if (np != deg) return -1;
	for (i=0; i<np; i++) c[pos[i]] ^= val[i];
	return l - ne;
}

/* ---------- BCJR decoder: rate 1/2, K = 7, G1 0x79, G2 0x5B, behind NRZ-M ---------- */
/* c = the bits after the differential code, b[k] = c[k] ^ c[k-1] the data. State = the last 6 c, the newest on top.
 * Register r = c[k] << 6 | state; both codes have the oldest bit, so r ^ 1 gives the inverted outputs. */

#define PAD 96                /* steps before and after a frame */
#define STEPS (FRAME + 2*PAD)
static float _s1[128] __attribute__((aligned(32))), _s2[128] __attribute__((aligned(32))), _sb[128] __attribute__((aligned(32)));
static int _enc[128];

static void
trellis_init(void)
{
	int r, g1, g2, b;

	for (r=0; r<128; r++) {
		g1 = __builtin_parity(r & 0x79);
		g2 = __builtin_parity(r & 0x5B);
		b = (r >> 6 ^ r >> 5) & 1;
		_enc[r] = g1 << 1 | g2;
		_s1[r] = g1 ? 1 : -1;
		_s2[r] = g2 ? 1 : -1;
		_sb[r] = b ? 1 : -1;
	}
}

/* L1, L2: ln p(1)/p(0) of the coded bits, La: of the data; out: Lb of the data, tanh(L/2) of the coded bits */
static void
bcjr(const float *L1, const float *L2, const float *La, int n, float *Lb, float *d1, float *d2)
{
	static float al[STEPS+1][64] __attribute__((aligned(32)));
	static float g[STEPS][8];                /* the 8 branch probabilities: g1 g2 b */
	float be[64] __attribute__((aligned(32))), nb[64] __attribute__((aligned(32))), w[128] __attribute__((aligned(32)));
	float e[64] __attribute__((aligned(32))), o[64] __attribute__((aligned(32)));
	int k, s, t;
	static int ty[128], init;

	if (!init) {
		for (s=0; s<128; s++) ty[s] = _enc[s] << 1 | (_sb[s] > 0);
		init = 1;
	}
	for (k=0; k<n; k++) {
		const float a = expf(0.5f*L1[k]), b = expf(0.5f*L2[k]), c = expf(0.5f*La[k]);
		const float ia = 1/a, ib = 1/b, ic = 1/c;
		g[k][0] = ia*ib*ic; g[k][1] = ia*ib*c; g[k][2] = ia*b*ic; g[k][3] = ia*b*c;
		g[k][4] = a*ib*ic; g[k][5] = a*ib*c; g[k][6] = a*b*ic; g[k][7] = a*b*c;
	}
	for (s=0; s<64; s++) al[0][s] = 1/64.0f;
	for (k=0; k<n; k++) {
		const float *A = al[k];
		float *N = al[k+1], sum = 0;
		float ge[64] __attribute__((aligned(32))), go[64] __attribute__((aligned(32)));
		for (s=0; s<32; s++) {
			e[s] = e[s+32] = A[2*s];
			o[s] = o[s+32] = A[2*s+1];
		}
		for (s=0; s<64; s++) ge[s] = g[k][ty[2*s]];
		for (s=0; s<64; s++) go[s] = g[k][ty[2*s+1]];
		for (s=0; s<64; s++) N[s] = e[s]*ge[s] + o[s]*go[s];
		for (s=0; s<64; s++) sum += N[s];
		sum = 1/sum;
		for (s=0; s<64; s++) N[s] = N[s]*sum + 1e-30f;
	}
	for (s=0; s<64; s++) be[s] = 1/64.0f;
	for (k=n-1; k>=0; k--) {
		const float *A = al[k];
		float p[8] = {0}, sum = 0;
		/* branch r: from state r & 63 to r >> 1 */
		for (s=0; s<64; s++) w[2*s] = be[s];
		for (s=0; s<64; s++) w[2*s+1] = be[s];
		for (s=0; s<128; s++) w[s] *= g[k][ty[s]];
		for (s=0; s<64; s++) nb[s] = w[s] + w[s+64];
		for (s=0; s<64; s++) w[s] *= A[s];
		for (s=0; s<64; s++) w[s+64] *= A[s];
		for (t=0; t<128; t++) p[ty[t]] += w[t];
		{
			const float b1 = p[1]+p[3]+p[5]+p[7], b0 = p[0]+p[2]+p[4]+p[6], g11 = p[4]+p[5]+p[6]+p[7], g10 = p[0]+p[1]+p[2]+p[3];
			const float g21 = p[2]+p[3]+p[6]+p[7], g20 = p[0]+p[1]+p[4]+p[5], q = 1/(b1+b0);
			Lb[k] = logf((b1 + 1e-30f)/(b0 + 1e-30f));
			d1[k] = (g11-g10)*q;
			d2[k] = (g21-g20)*q;
		}
		for (s=0; s<64; s++) sum += nb[s];
		sum = 1/sum;
		for (s=0; s<64; s++) be[s] = nb[s]*sum + 1e-30f;
	}
}

/* ---------- samples -> matched filter, the lines per block of 1 ms ---------- */

#define ZR (1<<21)            /* ring of samples, > 8 s */
#define MR 8192               /* ring of 1 ms blocks */
#define SPAN 8                /* symbols of the matched filter to each side */
#define PH 64                 /* its fractions of a sample */
static cf _z[ZR];
static int64_t _nz;           /* samples read */
static cf _up[MR], _dn[MR];   /* sum of y^2 turned by -+72 kHz */
static float _pw[MR];         /* mean |y|^2 */
static int64_t _nm;           /* blocks done */
static double _ms;            /* samples per block */
static int _taps;
static float *_mf;            /* (PH+1) x taps */

static double
rrc(double t)
{
	const double a = 0.6;
	const double q = 4*a*t;
	if (fabs(t) < 1e-9) return 1 - a + 4*a/M_PI;
	if (fabs(fabs(q) - 1) < 1e-7) return a/sqrt(2) * ((1+2/M_PI)*sin(M_PI/4/a) + (1-2/M_PI)*cos(M_PI/4/a));
	return (sin(M_PI*t*(1-a)) + q*cos(M_PI*t*(1+a))) / (M_PI*t*(1-q*q));
}

static void
mf_init(void)
{
	const int h = ceil(SPAN*_fs/RS);
	int i, p;
	double e = 0, t;

	_taps = 2*h + 2;
	_mf = malloc(sizeof(*_mf) * (PH+1) * _taps);
	for (p=0; p<=PH; p++) for (i=0; i<_taps; i++) {
		t = (i - h - (double)p/PH) * RS/_fs;
		_mf[p*_taps + i] = fabs(t) > SPAN ? 0 : rrc(t) * (0.5 + 0.5*cos(M_PI*t/SPAN));
	}
	for (i=0; i<_taps; i++) e += _mf[i]*_mf[i];
	for (i=0; i<(PH+1)*_taps; i++) _mf[i] /= sqrt(e);       /* white noise keeps its power */
}

/* the filter output at the time t (samples) */
static cf
mf_at(double t)
{
	const int64_t i = floor(t);
	const float *h = _mf + (int)lrint((t - i)*PH) * _taps;
	int64_t k = i - (_taps/2 - 1);
	float re = 0, im = 0;
	const float *z;
	float tmp[2*256];
	int j;

	if (k < 0) return 0;
	k &= ZR-1;
	if (k + _taps > ZR) {
		for (j=0; j<_taps; j++) {
			tmp[2*j] = crealf(_z[(k+j) & (ZR-1)]);
			tmp[2*j+1] = cimagf(_z[(k+j) & (ZR-1)]);
		}
		z = tmp;
	} else z = (const float*)&_z[k];
	for (j=0; j<_taps; j++) {
		re += h[j]*z[2*j];
		im += h[j]*z[2*j+1];
	}
	return re + I*im;
}

static void
lines(void)
{
	while (_nz > (_nm+1)*_ms + _taps) {
		const int64_t a = ceil(_nm*_ms), b = ceil((_nm+1)*_ms);
		cd up = 0, dn = 0;
		double pw = 0, w = TAU*RS/_fs;
		cd r = cexp(-I*fmod(w*a, TAU)), st = cexp(-I*w);
		int64_t i;

		for (i=a; i<b; i++) {
			const cf y = mf_at(i);
			const cd q = (cd)y*y;
			up += q*r;
			dn += q*conj(r);
			r *= st;
			pw += crealf(y)*crealf(y) + cimagf(y)*cimagf(y);
		}
		_up[_nm % MR] = up/(b-a);
		_dn[_nm % MR] = dn/(b-a);
		_pw[_nm % MR] = pw/(b-a);
		_nm++;
	}
}

/* ---------- clock and carrier over a window ---------- */

#define LOOK 1500             /* ms the clock looks ahead and back */
#define HOP 100               /* ms between its points */
#define HR 256
#define SEG 50
static double _nu;            /* carrier line, Hz of 2f */
static double _psi, _rate;    /* clock phase (rad) at the last point, its change in Hz */
static double _hpsi[HR], _hnu[HR], _hq[HR], _hF[HR];   /* the points: clock phase, line Hz, quality, phase of the line */
static int64_t _nh;           /* points done; point h is at (h+0.5)*HOP ms */
static int _acq, _weak;       /* clock known; points without the lines */
static double _nu_good = 1e9; /* the carrier line when the last frame came out */

static cd
sumline(const cf *u, int64_t a, int n, double hz)
{
	cd s = 0, r = 1, st = cexp(-I*TAU*hz*_ms/_fs);
	int i;
	for (i=0; i<n; i++) {
		if (a+i >= 0) s += u[(a+i) % MR]*r;
		r *= st;
	}
	return s;
}

static double
nu_score(int64_t c, double hz, double rate, int half, int seg)
{
	double p = 0;
	int64_t a;
	for (a=c-half; a+seg<=c+half; a+=seg) {
		const cd x = sumline(_up, a, seg, hz+rate), y = sumline(_dn, a, seg, hz-rate);
		p += creal(x)*creal(x)+cimag(x)*cimag(x) + creal(y)*creal(y)+cimag(y)*cimag(y);
	}
	return p;
}

/* One point of the clock, at c ms; needs c+LOOK blocks */
static void
clock_point(void)
{
	const int64_t c = _nh*HOP + HOP/2;
	const int ns = 2*LOOK/SEG;
	const double ms = _ms/_fs;              /* s per block */
	cd P[2*LOOK/SEG], s, best = 0;
	double hz, b = -1, x, sum = 0, d, bd = 0, bn = _nu, psi, wide, step;
	int i;

	/* the carrier line: anywhere until the first good frame, later near the place it had */
	if (!_acq) {
		const double w = _nu_good < 1e8 ? 24 : 440, m = _nu_good < 1e8 ? _nu_good : 0;
		for (hz=m-w; hz<=m+w; hz+=2) if ((x = nu_score(c, hz, 0, 800, 200)) > b) { b = x; bn = hz; }
		_nu = bn;
	}
	b = -1;
	for (hz=_nu-6; hz<=_nu+6; hz+=0.5) if ((x = nu_score(c, hz, _acq ? _rate : 0, 800, 200)) > b) { b = x; bn = hz; }
	/* the clock: the product of the two lines over the window */
	for (i=0; i<ns; i++) {
		const int64_t a = c - LOOK + i*SEG;
		P[i] = sumline(_up, a, SEG, bn)*conj(sumline(_dn, a, SEG, bn));
		sum += cabs(P[i]);
	}
	wide = _acq ? 0.4 : 5;
	step = 0.04;
	b = -1;
	for (d=-wide; d<=wide+1e-9; d+=step) {
		const double r = (_acq ? _rate : 0) + d;
		s = 0;
		for (i=0; i<ns; i++) s += P[i]*cexp(-I*2*TAU*r*((i+0.5)*SEG - LOOK)*ms);
		if (cabs(s) > b) { b = cabs(s); bd = d; best = s; }
	}
	b /= sum + 1e-30;                       /* 1 = all the segments agree; noise gives about 0.2, in the wide search 0.4 */
	psi = _psi + TAU*_rate*HOP*ms;
	{
		double e = carg(best)/2 - psi;       /* the clock line has two turns per symbol pair: the nearest */
		e -= rint(e/M_PI)*M_PI;
		if (!_acq) {
			if (b > 0.55) {
				_acq = 1;
				_weak = 0;
				_nu = bn;
				_rate = bd;
				psi += e;
			}
		} else if (b > 0.33) {
			x = b > 0.6 ? 1 : (b - 0.33)/0.27;  /* a weak window corrects less */
			psi += x*0.5*e;
			_rate += x*0.3*bd;
			_nu += x*0.7*(bn - _nu);
			_weak = 0;
		} else if (++_weak > 40) _acq = 0;      /* 4 s without the lines: a new search */
	}
	_psi = psi;
	i = _nh % HR;
	_hpsi[i] = psi;
	_hnu[i] = _nu;
	_hq[i] = b;
	_hF[i] = _nh ? _hF[(_nh-1) % HR] + TAU*0.5*(_hnu[(_nh-1) % HR] + _nu)*HOP*ms : 0;
	_nh++;
}

/* value of a point series at the block m */
static double
at(const double *h, double m)
{
	double x = m/HOP - 0.5;
	int64_t i = floor(x);
	if (i < 0) { i = 0; x = 0; }
	if (i > _nh-2) i = _nh-2;
	return h[i % HR] + (x-i)*(h[(i+1) % HR] - h[i % HR]);
}

/* ---------- symbols ---------- */

#define SR (1<<19)            /* ring of symbols, 7 s */
#define AV 20                 /* ms to each side of the carrier average */
static double _ts[SR];       /* time (samples) */
static cf _yi[SR], _yq[SR];   /* filter output at the time of the I and of the Q pulse, carrier taken off */
static float _amp[SR], _var[SR];   /* level of the pulses, variance of one rail */
static int64_t _ns;           /* symbols done */
static double _t;             /* time of the next symbol (samples) */
static int64_t _nth;          /* blocks with a carrier phase */
static double _th[MR];        /* carrier phase of block m (its middle) */
static float _a2[MR], _nv[MR];
#define KLINE 0.15f          /* |line| / level^2 of RRC 0.6 pulses (raised cosine after the filter) */
#define KPOW 1.7f             /* mean power / level^2 */

static void
carrier_block(void)
{
	const int64_t m = _nth;
	cd s = 0;
	double w, sw = 0, F0 = at(_hF, m), a, p, pw = 0;
	int j;

	for (j=-AV; j<=AV; j++) {
		const int64_t i = m+j;
		if (i < 0) continue;
		const double psi = at(_hpsi, i);
		w = 0.5 + 0.5*cos(M_PI*j/(AV+1));
		s += w * (_up[i%MR]*cexp(-I*psi) + _dn[i%MR]*cexp(I*psi)) * cexp(-I*(at(_hF, i) - F0));
		sw += w;
	}
	for (j=-1; j<=1; j++) if (m+j >= 0) pw += _pw[(m+j)%MR]/3;
	a = 0.5*carg(s);                        /* the carrier phase, half turns open */
	p = m ? _th[(m-1)%MR] + 0.5*(F0 - at(_hF, m-1)) : a;
	a += M_PI*rint((p - a)/M_PI);
	_th[m%MR] = a;
	_a2[m%MR] = fmax(cabs(s)/sw/2/KLINE, 1e-9);
	_nv[m%MR] = fmax((pw - KPOW*_a2[m%MR])/2, 0.05*pw);
	_nth++;
}

static void
symbols(void)
{
	const double sp = _fs/RS;
	for (;;) {
		double m = _t/_ms, psi, x, f, tq;
		int64_t i;
		if (m + 2 + 1 > _nth || _t + 2*sp + _taps > _nz) return;
		psi = at(_hpsi, m);
		/* the time where the clock line is at a whole turn: 2 pi 72000 t / fs + psi = 2 pi n */
		x = fmod(TAU*fmod(_t*RS/_fs, 1) + psi, TAU);
		x -= TAU*rint(x/TAU);
		_t -= x/TAU*sp;
		m = _t/_ms;
		i = m > 0.5 ? floor(m - 0.5) : 0;
		f = m - 0.5 - i;
		x = _th[i%MR] + f*(_th[(i+1)%MR] - _th[i%MR]);
		tq = _t + sp/2/(1 + _rate/RS);
		_ts[_ns%SR] = _t;
		_yi[_ns%SR] = mf_at(_t)*cisf_(-x);
		x += 0.5/RS*M_PI*_nu;
		_yq[_ns%SR] = mf_at(tq)*cisf_(-x);
		_amp[_ns%SR] = sqrtf(_a2[i%MR]);
		_var[_ns%SR] = _nv[i%MR];
		_ns++;
		_t += sp/(1 + _rate/RS);
	}
}

/* ---------- frames ---------- */


/* What the clock leaves open: a half symbol and a quarter turn together (bit 0), and the sign of the second rail (bit 1).
 * Pair n of the code: rails of symbol n, or Q of symbol n-1 (inverted) and I of symbol n. */
#define HYP 4
static double _acc[HYP][FRAME];
static int64_t _nc;                       /* symbols correlated with the sync word */
static int8_t _tpl[2][32];
static const uint32_t SYNC = 0x1ACFFC1D;

static float rail1(int64_t n, int h) { return h&1 ? -cimagf(_yq[(n-1)%SR]) : crealf(_yi[n%SR]); }
static float rail2(int64_t n, int h) { const float x = h&1 ? crealf(_yi[n%SR]) : cimagf(_yq[n%SR]); return h&2 ? -x : x; }

static void
sync_init(void)
{
	int i, c = 0, r = 0;
	for (i=0; i<32; i++) {
		c ^= SYNC >> (31-i) & 1;
		r = c << 6 | r >> 1;
		_tpl[0][i] = i < 6 ? 0 : _enc[r] >> 1 ? 1 : -1;
		_tpl[1][i] = i < 6 ? 0 : _enc[r] & 1 ? 1 : -1;
	}
}

static void
correlate(void)
{
	static float a[2][2][64+FRAME];       /* rails 1 and 2 for bit 0 of h, normalised */
	int h, i, j;

	while (_ns >= _nc + 512 + 32) {
		for (i=0; i<512+32; i++) {
			const int64_t n = _nc+i;
			const float g = 1/sqrtf(_var[n%SR]*(1 + _amp[n%SR]*_amp[n%SR]/_var[n%SR]));
			for (h=0; h<2; h++) {
				a[h][0][i] = n ? rail1(n, h)*g : 0;
				a[h][1][i] = rail2(n, h)*g;
			}
		}
		for (h=0; h<2; h++) {
			float x[512] = {0}, y[512] = {0};
			for (j=6; j<32; j++) {
				const float p = _tpl[0][j], q = _tpl[1][j];
				const float *u = a[h][0]+j, *v = a[h][1]+j;
				for (i=0; i<512; i++) x[i] += p*u[i];
				for (i=0; i<512; i++) y[i] += q*v[i];
			}
			for (i=0; i<512; i++) {
				double *A = &_acc[h][(_nc+i)%FRAME], *B = &_acc[h|2][(_nc+i)%FRAME];
				*A = *A*0.94 + (x[i]+y[i])*(x[i]+y[i])/52;
				*B = *B*0.94 + (x[i]-y[i])*(x[i]-y[i])/52;
			}
		}
		_nc += 512;
	}
}

static uint32_t _good, _bad;
static int _rs = -1;
static float _es;                         /* mean Es/N0 of the frames, dB */
static int _nr;                           /* receivers in the last frame */
static int8_t _syms[256];
static int _hyp = -1;                     /* the way the frames came out last, and where */
static int64_t _start = -1;               /* first symbol of the next frame to decode */
static int64_t _last_at = -1;             /* start of the last good frame, its header */
static uint8_t _last_h[8];
static int _since;                        /* frames since */

typedef struct { uint8_t b[1020]; int ok; int it; float es, e0; int nr; } Fr;


/* ---------- other receivers of the same pass (other VFOs, other antennas) ----------
 * Each lrpt_rx puts its symbols in shared memory; the others find them and add the two signals before they decode. Both
 * clocks follow the clock of the satellite, so one shift between the symbol numbers holds for the whole pass. */

#define MAXP 7                /* partners */
#define RG 64                 /* symbols that share a level */
typedef struct {
	uint32_t magic, size;
	volatile int64_t ns, n0;          /* symbols written; the first one that is valid */
	volatile int64_t beat;            /* GetTickCount64 of the last write */
	volatile int64_t at;              /* a frame start as this receiver sees it */
	volatile int32_t hyp, end;
	volatile float x;                 /* how sure */
	int8_t y[SR][4];                  /* I, Q of _yi and _yq */
	float g[SR/RG], amp[SR/RG], var[SR/RG];     /* scale of the bytes, level, variance */
	double t[SR/RG];                  /* unix time */
} Ring;
#define MAGIC 0x4C525032

static Ring *_ring;
static double _t0;                        /* unix time of the first sample */
static int _np;
static struct { char name[80]; Ring *r; int64_t shift, tried; int have; double avg; int64_t late; } _p[MAXP];
static double _patience = 0.3;            /* s to wait for a partner that is behind */
#define DELAY (4*FRAME)       /* with partners the frames wait 0.45 s, so that the others have them too */

static void
ring_name(char *to, const char *name) { snprintf(to, 80, "Local\\radimcom_lrpt_%.40s", name); }

static void
ring_open(const char *name)
{
	char b[80];
	HANDLE h;
	ring_name(b, name);
	h = CreateFileMappingA(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, sizeof(Ring), b);
	if (!h || !(_ring = MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(Ring)))) return;
	memset(_ring, 0, offsetof(Ring, y));
	_ring->size = sizeof(Ring);
	_ring->hyp = -1;
	_ring->beat = GetTickCount64();
	__sync_synchronize();
	_ring->magic = MAGIC;
}

static void
ring_put(void)
{
	int64_t n;
	int i;
	if (!_ring) return;
	for (n=_ring->ns; n+RG<=_ns; n+=RG) {
		const int b = n/RG % (SR/RG);
		float a = 0, v = 0, g;
		for (i=0; i<RG; i++) { a += _amp[(n+i)%SR]/RG; v += _var[(n+i)%SR]/RG; }
		g = 40/sqrtf(KPOW*a*a + 2*v);
		_ring->g[b] = g;
		_ring->amp[b] = a*g;
		_ring->var[b] = v*g*g;
		_ring->t[b] = _t0 + _ts[n%SR]/_fs;
		for (i=0; i<RG; i++) {
			const cf p = _yi[(n+i)%SR]*g, q = _yq[(n+i)%SR]*g;
			int8_t *y = _ring->y[(n+i)%SR];
			y[0] = fmaxf(-127, fminf(127, rintf(crealf(p)))); y[1] = fmaxf(-127, fminf(127, rintf(cimagf(p))));
			y[2] = fmaxf(-127, fminf(127, rintf(crealf(q)))); y[3] = fmaxf(-127, fminf(127, rintf(cimagf(q))));
		}
		__sync_synchronize();
		_ring->ns = n+RG;
	}
	_ring->beat = GetTickCount64();
}

/* the partner's symbol n as rail 1 and rail 2, each with its pulse on the real axis */
static void
p_sym(const Ring *r, int64_t n, int h, cf *u, cf *v)
{
	const int8_t *a = r->y[n%SR], *b = r->y[(n-1)%SR];
	const float s = h&2 ? -1 : 1;
	if (h&1) { *u = I*(b[2] + I*b[3]); *v = s*(a[0] + I*a[1]); }
	else { *u = a[0] + I*a[1]; *v = s*(-I*(a[2] + I*a[3])); }
}

/* my symbol n as rail 1 and rail 2, each with its pulse on the real axis */
static void
my_sym(int64_t n, int h, cf *u, cf *v)
{
	*u = h&1 ? I*_yq[(n-1)%SR] : _yi[n%SR];
	*v = (h&2 ? -1 : 1)*(h&1 ? _yi[n%SR] : -I*_yq[n%SR]);
}

/* How well the partner's symbols from s0 on fit mine from n0 on: 1 = nothing in common */
static double
fit(const Ring *r, int64_t s0, int hp, int64_t n0, int hm)
{
	double c = 0, e = 0;
	int i, m;
	if (n0 < 2 || s0 < 2 || s0 < r->ns - SR + 4096 || s0 + STEPS > r->ns) return 0;
	for (i=0; i+96<=STEPS; i+=96) {
		float q = 0, w = 0;
		for (m=i; m<i+96; m++) {
			cf u, v, x, y;
			p_sym(r, s0+m, hp, &u, &v);
			my_sym(n0+m, hm, &x, &y);
			q += crealf(x)*crealf(u) + crealf(y)*crealf(v);
			w += crealf(x)*crealf(x)*crealf(u)*crealf(u) + crealf(y)*crealf(y)*crealf(v)*crealf(v);
		}
		c += q*q;
		e += w;
	}
	return c/(e + 1e-9);
}

#define BACK (13*FRAME)       /* the first search looks at a frame of 1.5 s ago: the partner has it even if its clock is off */

/* A partner's symbols for the frame from symbol n0 on, as it stands now; 0 = nothing there that fits */
static int
partner(int k, int64_t n0, int hm, const cf *U, const cf *V, const float *var, cf *pu, cf *pv, float *pa, float *pvar)
{
	Ring *r;
	int64_t best_s = 0;
	int i, j, h, waited = 0;
	double best = 0, c;

	if (!_p[k].r) {
		HANDLE m;
		if (GetTickCount64() < _p[k].tried + 1000) return 0;
		_p[k].tried = GetTickCount64();
		m = OpenFileMappingA(FILE_MAP_READ, FALSE, _p[k].name);
		if (!m) return 0;
		_p[k].r = MapViewOfFile(m, FILE_MAP_READ, 0, 0, sizeof(Ring));
		CloseHandle(m);
		_p[k].have = 0;
		if (!_p[k].r) return 0;
	}
	r = _p[k].r;
	if (r->magic != MAGIC || r->size != sizeof(Ring)) return 0;
	if ((r->end || GetTickCount64() > (uint64_t)r->beat + 5000) && !(_p[k].have && r->ns >= n0 + _p[k].shift + STEPS)) {
		UnmapViewOfFile(r);                          /* it stopped: a new one opens the memory again */
		_p[k].r = NULL;
		_p[k].have = 0;
		return 0;
	}
	const double patience = GetTickCount64() < (uint64_t)_p[k].late ? 0 : 1000*_patience;
	while (!_p[k].have && !r->end && waited < patience && (r->ns < 2*FRAME || r->t[(r->ns/RG-1)%(SR/RG)] < _t0 + _ts[(n0+PAD)%SR]/_fs - 1.3)) {
		Sleep(2);
		waited += 2;
	}
	if ((h = r->hyp) < 0 || r->ns < 2*FRAME) return 0;
	if (!_p[k].have) {
		const int64_t m0 = n0 - BACK, last = r->ns/RG - 1;
		int64_t n, s0;
		if (m0 < 2) return 0;
		/* its frame start nearest to our time, and the frames around */
		n = r->ns - (int64_t)((r->t[last%(SR/RG)] - (_t0 + _ts[(m0+PAD)%SR]/_fs))*RS);
		n += ((r->at - n) % FRAME + FRAME) % FRAME;
		for (j=-14; j<=14; j++) {
			s0 = n - PAD + (int64_t)j*FRAME;
			if ((c = fit(r, s0, h, m0, hm)) > best) { best = c; best_s = s0 - m0; }
		}
		if (_verbose > 1) fprintf(stderr, "partner %d search: fit %.2f shift %lld\n", k, best, (long long)best_s);
		if (best < 2.2) return 0;
		_p[k].shift = best_s;
		_p[k].avg = fmin(best, 2.5);
	}
	/* it may be a little behind */
	while (!r->end && waited < patience && r->ns < n0 + _p[k].shift + STEPS) {
		Sleep(2);
		waited += 2;
	}
	if (waited && waited >= patience) _p[k].late = GetTickCount64() + 5000;     /* never slower than the signal */
	_p[k].have = 1;
	best_s = n0 + _p[k].shift;
	best = fit(r, best_s, h = r->hyp < 0 ? h : r->hyp, n0, hm);
	if (_verbose > 1) fprintf(stderr, "partner %d fit %.2f waited %d\n", k, best, waited);
	/* the wrong place gives 1 +- 0.15: one frame says little, the average does */
	if (best > 0) _p[k].avg += 0.12*(fmin(best, 4) - _p[k].avg);
	if (_p[k].avg < 1.12) _p[k].have = 0;
	if (_p[k].avg < 1.25 && best < 1.6) return 0;
	if (best < 1e-6) return 0;
	for (i=0; i<STEPS; i++) {
		const int b = (best_s+i)/RG % (SR/RG);
		const float f = 1/sqrtf(r->var[b]);
		p_sym(r, best_s+i, h, &pu[i], &pv[i]);
		pu[i] *= f;
		pv[i] *= f;
		pa[i] = r->amp[b]*f;
		pvar[i] = 1;
	}
	/* half turns between the two: from the product over some ms */
	{
		static float c[STEPS/48];
		const int ng = STEPS/48;
		int g;
		for (g=0; g<ng; g++) {
			c[g] = 0;
			for (i=g*48; i<g*48+48; i++) c[g] += crealf(U[i])*crealf(pu[i])/sqrtf(var[i]) + crealf(V[i])*crealf(pv[i])/sqrtf(var[i]);
		}
		for (g=0; g<ng; g++) {
			float q = 0;
			for (j=-8; j<=8; j++) if (g+j >= 0 && g+j < ng) q += c[g+j]*(9-abs(j));
			if (q < 0) for (i=g*48; i<g*48+48; i++) { pu[i] = -pu[i]; pv[i] = -pv[i]; }
		}
	}
	return 1;
}

/* The carrier and the level again, from the symbols as decided: u, v = rail 1 and 2 with the pulses on the real axis */
static void
refine(const cf *u, const cf *v, const float *d1, const float *d2, cf *rot, float *amp, float *var)
{
	enum { G = 48, half = 12 };            /* symbols of a group (0.67 ms), groups to each side of the average */
	const int ng = STEPS/G;
	static cf c[STEPS/G];
	static float e[STEPS/G], p[STEPS/G];
	int g, i, j;

	for (g=0; g<ng; g++) {
		cf s = 0;
		float w = 0, q = 0;
		for (i=g*G; i<g*G+G; i++) {
			s += u[i]*d1[i] + v[i]*d2[i];
			w += d1[i]*d1[i] + d2[i]*d2[i];
			q += crealf(u[i])*crealf(u[i])+cimagf(u[i])*cimagf(u[i]) + crealf(v[i])*crealf(v[i])+cimagf(v[i])*cimagf(v[i]);
		}
		c[g] = s;
		e[g] = w;
		p[g] = q/(2*G);
	}
	for (g=0; g<ng; g++) {
		cf s = 0;
		float w = 1e-3, q = 0, sq = 0, a;
		for (j=-half; j<=half; j++) if (g+j >= 0 && g+j < ng) {
			const float t = 0.5f + 0.5f*cosf(M_PI*j/(half+1));
			s += t*c[g+j];
			w += t*e[g+j];
			if (abs(j) < 3) { q += p[g+j]; sq++; }
		}
		a = cabsf(s)/w;
		rot[g] = a > 0 ? conjf(s)/cabsf(s) : 1;
		amp[g] = a;
		var[g] = fmaxf((q/sq - KPOW*a*a)/2, 0.03f*q/sq);
	}
}

/* A code word out of soft bits (> 0 = 1, scrambled as sent), i of 4: the least sure bytes as erasures; 1 = done */
static int
word(const float *L, int i, uint8_t *e)
{
	uint8_t c[255], t[255];
	float rel[255];
	int j, k, ne, r = -1;

	for (j=0; j<255; j++) {
		float q = 0;
		uint8_t x = 0;
		for (k=0; k<8; k++) {
			const float l = L[8*j+k];
			x = x << 1 | (l > 0);
			q += log1pf(expf(-fabsf(l)));
		}
		c[j] = x ^ _noise[(4*j+i)%255];
		rel[j] = q;                                /* the higher the less sure */
		for (k=j; k>0 && rel[t[k-1]] < q; k--) t[k] = t[k-1];
		t[k] = j;
	}
	for (ne=0; ne<=26 && r<0; ne+=2) {
		memcpy(e, c, 255);
		r = rs_decode(e, t, ne, ne ? 4 : 0);
	}
	return r >= 0;
}

static int
decode(int64_t at0, int h, Fr *f, const uint8_t *head, float hconf, int alone)
{
	static float L1[STEPS], L2[STEPS], La[STEPS], Lb[STEPS], d1[STEPS], d2[STEPS], x1[STEPS], x2[STEPS];
	static cf rot[STEPS/48+1], U[MAXP+1][STEPS], V[MAXP+1][STEPS];
	static float amp[STEPS/48+1], var[STEPS/48+1], A[MAXP+1][STEPS], S2[MAXP+1][STEPS];
	int nr = 1, r;
	const int64_t n0 = at0 - PAD;
	int i, j, k, it, ok = 0, last = 0, idle = 0;
	double es = 0;

	memset(La, 0, sizeof(La));
	for (i=0; i<32; i++) La[PAD+i] = SYNC >> (31-i) & 1 ? 20 : -20;
	if (head) for (i=0; i<8; i++) for (j=0; j<8; j++) La[PAD+32+8*i+j] = (head[i]^_noise[i]) >> (7-j) & 1 ? hconf : -hconf;
	for (k=0; k<STEPS; k++) {
		const int64_t n = n0+k;
		my_sym(n, h, &U[0][k], &V[0][k]);
		A[0][k] = _amp[n%SR];
		S2[0][k] = _var[n%SR];
	}
	for (i=0; i<_np && !alone; i++) nr += partner(i, n0, h, U[0], V[0], S2[0], U[nr], V[nr], A[nr], S2[nr]);
	for (k=0; k<STEPS; k++) {
		float a = 0, b = 0;
		for (r=0; r<nr; r++) {
			a += 2*A[r][k]/S2[r][k]*crealf(U[r][k]);
			b += 2*A[r][k]/S2[r][k]*crealf(V[r][k]);
			es += A[r][k]*A[r][k]/S2[r][k];
		}
		L1[k] = fmaxf(-20, fminf(20, a));
		L2[k] = fmaxf(-20, fminf(20, b));
	}
	f->nr = nr;
	f->e0 = 10*log10(es/STEPS);
	f->es = 10*log10(es/STEPS);
	for (it=0; it<8; it++) {
		bcjr(L1, L2, La, STEPS, Lb, d1, d2);
		for (i=0; i<4; i++) if (!(ok >> i & 1)) {
			float L[8*255];
			uint8_t e[255];
			for (j=0; j<255; j++) memcpy(L + 8*j, Lb + PAD+32+8*(4*j+i), 8*sizeof(*L));
			if (!word(L, i, e)) continue;
			ok |= 1 << i;
			for (j=0; j<255; j++) f->b[4*j+i] = e[j];
			for (j=0; j<255; j++) for (k=0; k<8; k++) La[PAD+32+8*(4*j+i)+k] = (e[j]^_noise[(4*j+i)%255]) >> (7-k) & 1 ? 25 : -25;
		}
		if (ok == 15) break;
		if (it < 3 || ok != last) {
			for (k=0; k<STEPS; k++) {
				const float c1 = tanhf(L1[k]/2), c2 = tanhf(L2[k]/2);
				const float p1 = fmaxf(-0.9999f, fminf(0.9999f, d1[k])), p2 = fmaxf(-0.9999f, fminf(0.9999f, d2[k]));
				x1[k] = (p1-c1)/(1-p1*c1);
				x2[k] = (p2-c2)/(1-p2*c2);
			}
			es = 0;
			memset(L1, 0, sizeof(L1));
			memset(L2, 0, sizeof(L2));
			for (r=0; r<nr; r++) {
				refine(U[r], V[r], x1, x2, rot, amp, var);
				for (k=0; k<STEPS; k++) {
					const int g = k/48 < STEPS/48 ? k/48 : STEPS/48-1;
					const float q = 2*amp[g]/var[g];
					L1[k] += q*crealf(U[r][k]*rot[g]);
					L2[k] += q*crealf(V[r][k]*rot[g]);
					es += amp[g]*amp[g]/var[g];
				}
			}
			for (k=0; k<STEPS; k++) {
				L1[k] = fmaxf(-20, fminf(20, L1[k]));
				L2[k] = fmaxf(-20, fminf(20, L2[k]));
			}
			f->es = 10*log10(es/STEPS);
		}
		idle = ok == last ? idle+1 : 0;
		last = ok;
		if (idle >= (ok ? 4 : 2)) break;      /* nothing new comes out */
	}
	f->ok = ok;
	f->it = it;
	return ok == 15;
}

/* ---------- output ---------- */

static void
record(char type, const void *a, uint32_t na, const void *b, uint32_t nb)
{
	const char head[4] = {'L', 'R', type, 0};
	const uint32_t len = na + nb;

	fwrite(head, 4, 1, stdout);
	fwrite(&len, 4, 1, stdout);
	fwrite(a, na, 1, stdout);
	if (nb) fwrite(b, nb, 1, stdout);
}

static void
status(void)
{
	struct { float hz; int32_t locked, rs; float es; uint32_t good, bad; int32_t nr; } s;

	s.hz = _nu/2;
	s.locked = _acq && _nh && _hq[(_nh-1)%HR] > 0.45;
	s.rs = _rs;
	s.es = _es;
	s.nr = _nr;
	s.good = _good;
	s.bad = _bad;
	record('S', &s, sizeof(s), _syms, sizeof(_syms));
	fflush(stdout);
}

static void
output(const Fr *f, int gap)
{
#ifndef NOPIC
	static uint8_t strip[MCU_PER_MPDU][8][8];
	static Mpdu mpdu;
	struct { uint16_t apid, seq, block, day; uint32_t ms; } p;
	ParserStatus st;

	if (gap) mpdu_parser_init();
	while ((st = mpdu_reconstruct(&mpdu, (Vcdu*)f->b)) != PROCEED) {
		if (st != PARSED) continue;
		p.apid = mpdu_apid(&mpdu);
		if (p.apid < 64 || p.apid > 69) continue;
		p.block = mpdu.data.mcu.avhrr.seq;
		if (p.block > LAST_BLOCK || p.block % MCU_PER_MPDU) continue;
		p.seq = mpdu_seq(&mpdu);
		p.day = mpdu_day(&mpdu);
		p.ms = mpdu_ms(&mpdu);
		avhrr_decode(strip, &mpdu.data.mcu.avhrr, mpdu_len(&mpdu));
		record('P', &p, sizeof(p), strip, sizeof(strip));
	}
#endif
	if (_dump) {
		fwrite(f->b, 1020, 1, _dump);
	}
}

/* The frames that can be decoded now */
static void
frames(int64_t delay)
{
	static uint32_t last_seq;
	static int have;

	while (_start < 0 ? _ns > 3*FRAME : _ns >= _start + FRAME + PAD + 64 + delay) {
		Fr f;
		int h, i, bh = 0, bi = 0, good = 0;
		double b = -1, x, mean = 0;
		uint8_t head[8];
		const uint8_t *hp = NULL;

		if (_start < 0) _start = _nc > 2*FRAME ? _nc - 2*FRAME : PAD + 1;
		/* where the sync word is strongest over the last frames; after a good frame its place, unless another is clearly better */
		for (h=0; h<HYP; h++) for (i=0; i<FRAME; i++) {
			mean += _acc[h][i];
			if (_acc[h][i] > b) { b = _acc[h][i]; bh = h; bi = i; }
		}
		mean /= HYP*FRAME;
		if (_hyp >= 0 && (_since < 40 || _acc[_hyp][_start%FRAME] > 0.5*b)) {
			bh = _hyp;
			bi = _start%FRAME;
		}
		x = _acc[bh][bi]/mean;
		if (_ring) { _ring->at = _start - _start%FRAME + bi; _ring->x = x; _ring->hyp = x > 2.5 ? bh : -1; }
		if (bi != _start%FRAME) {
			_start += (bi - _start%FRAME + FRAME) % FRAME;
			if (_ns < _start + FRAME + PAD + 64) return;
		}
		if (_start < PAD + 1) { _start += FRAME; continue; }
		if (_last_at >= 0 && (_start - _last_at) % FRAME == 0 && (_start - _last_at)/FRAME < 60) {
			uint32_t c = (_last_h[2]<<16 | _last_h[3]<<8 | _last_h[4]) + (uint32_t)((_start - _last_at)/FRAME);
			memcpy(head, _last_h, 8);
			head[2] = c>>16; head[3] = c>>8; head[4] = c;
			hp = head;
		}
		memset(&f, 0, sizeof(f));
		if (x > 1.8 || _since < 40) {
			good = decode(_start, bh, &f, hp, 4, 0);
			if (!good && f.nr > 1) {
				Fr o = {0};
				if (decode(_start, bh, &o, hp, 4, 1)) { f = o; good = 1; }
			}
		}
		if (_verbose) fprintf(stderr, "%8.3f %d %5d x%5.1f %s it %2d ok %2d e0 %4.1f es %5.1f nu %7.2f r %6.3f q %.2f n%d  %02x%02x %u\n", _start/RS, bh, bi, x,
			good ? "GOOD" : "bad ", f.it, f.ok, f.e0, f.es, _nu/2, _rate, _hq[(int64_t)(_start/RS*1000/HOP)%HR], f.nr, f.b[0], f.b[1], good ? f.b[2]<<16|f.b[3]<<8|f.b[4] : 0);
		for (i=0; i<128; i++) {
			const int64_t n = _start + 4000 + i;
			const float g = 45/(_amp[n%SR] + 1e-9f);
			_syms[2*i] = fmaxf(-127, fminf(127, g*crealf(_yi[n%SR])));
			_syms[2*i+1] = fmaxf(-127, fminf(127, g*cimagf(_yq[n%SR])));
		}
		_nr = f.nr;
		if (f.nr) _es += 0.1f*(f.e0 - _es);
		if (good) {
			const uint32_t c = f.b[2]<<16 | f.b[3]<<8 | f.b[4];
			output(&f, !have || c != last_seq + 1);
			have = 1;
			last_seq = c;
			_good++;
			_rs = f.it;
			_hyp = bh;
			_last_at = _start;
			_nu_good = at(_hnu, _start/RS*1000);
			memcpy(_last_h, f.b, 8);
			_since = 0;
		} else {
			if (_hq[(int64_t)(_start/RS*1000/HOP)%HR] > 0.6) _bad++;      /* there is a signal at all */
			_rs = -1;
			_since++;
		}
		_start += FRAME;
	}
}

int
main(int argc, char *argv[])
{
	static int16_t buf[2*4096];
	double ph = 0;
	int64_t next;
	size_t n, i;
	int a, tail = 0;

	if (argc < 2 || (_fs = atof(argv[1])) < 3*RS) {
		fprintf(stderr, "usage: lrpt_rx SAMPLERATE [-f HZ] [-v] [-d FRAMES] < iq.cs16\n");
		return 1;
	}
	for (a=2; a<argc; a++) {
		if (!strcmp(argv[a], "-f")) _f0 = atof(argv[++a]);
		else if (!strcmp(argv[a], "-v")) _verbose++;
		else if (!strcmp(argv[a], "-d")) _dump = fopen(argv[++a], "wb");
		else if (!strcmp(argv[a], "-t")) _t0 = atof(argv[++a]);
		else if (!strcmp(argv[a], "-n")) ring_open(argv[++a]);
		else if (!strcmp(argv[a], "-w")) _patience = atof(argv[++a]);
		else if (!strcmp(argv[a], "-p") && _np < MAXP) ring_name(_p[_np++].name, argv[++a]);
	}
	_ms = _fs/1000;
	rs_tables();
	trellis_init();
	sync_init();
	mf_init();
#ifndef NOPIC
	mpdu_parser_init();
#endif
	next = _fs/2;
	for (;;) {
		n = tail ? 0 : fread(buf, 4, 4096, stdin);
		if (!n) {                              /* the end: some noise, so that the last frames come out of the windows */
			if (tail++ > 1.8*_fs/4096) break;
			for (i=0; i<8192; i++) buf[i] = rand() % 101 - 50;
			n = 4096;
		}
		for (i=0; i<n; i++) {
			_z[(_nz+i)%ZR] = (buf[2*i] + I*buf[2*i+1])*cisf_(-ph);
			ph += TAU*_f0/_fs;
			if (ph > TAU) ph -= TAU;
			if (ph < -TAU) ph += TAU;
		}
		_nz += n;
		lines();
		while (_nm > _nh*HOP + HOP/2 + LOOK) clock_point();
		while (_nh > 2 && _nth + AV + HOP < _nh*HOP) carrier_block();
		symbols();
		ring_put();
		correlate();
		frames(_np ? DELAY : 0);
		if (_nz >= next) {
			next += _fs/2;
			status();
		}
	}
	frames(0);
	status();
	if (_ring) _ring->end = 1;
	if (_verbose) {
		FILETIME t[4] = {{0}};
		GetProcessTimes(GetCurrentProcess(), t, t+1, t+2, t+3);
		fprintf(stderr, "good %u bad %u cpu %.2f s of %.1f s\n", _good, _bad, (t[2].dwLowDateTime + t[3].dwLowDateTime)/1e7, _nz/_fs);
	}
	return 0;
}
