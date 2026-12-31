/* tetra_rx: TETRA downlink receiver of RADIMCOM (lib\tetra\tetra_rx.exe, built by installer/build_tetra.sh, used by
 * tetra.py). MIT licence, like RADIMCOM. Written from EN 300 392-2 (clauses 5, 8, 9); its channel coding was checked bit
 * by bit against osmo-tetra.
 *
 *   tetra_rx <sample rate>     stdin: complex float32 I/Q of the VFO channel, stdout: text lines
 *
 *   I/Q -> mixer (AFC) -> root raised cosine at the symbol instants (Gardner timing loop) -> pi/4-DQPSK, differential
 *   -> soft bits -> burst synchronisation -> descrambling, deinterleaving, Viterbi, CRC -> blocks as hex
 *
 * Lines (mn fn tn = TDMA multiframe, frame, timeslot; um = downlink usage marker of the slot, > 3 = traffic):
 *   Q <locked> <offset Hz> <SNR dB> <blocks good> <blocks bad>     every 0.5 s
 *   S mn fn tn um <hex>        SYNC block (60 bits)
 *   1 / 2 mn fn tn um <hex>    half slot block 1 / 2 (124 bits: SCH/HD, BNCH, STCH)
 *   F mn fn tn um <hex>        full slot block (268 bits: SCH/F)
 *   V mn fn tn um <hex>        traffic slot: 432 soft bits, int8 each (+ = 0)
 *   v mn fn tn um <hex>        the same with the first half stolen for signalling
 *
 * No decryption of any kind: an encrypted block is only passed on, tetra.py marks it and leaves it closed.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#define PI 3.14159265358979323846
#define SYM_RATE 18000.0
#define ROLLOFF 0.35
#define HALF_SPAN 5              /* matched filter: +- this many symbols */
#define PHASES 64                /* its interpolation steps per input sample */
#define MAX_TAPS 160
#define BURST 255                /* symbols of a timeslot */
#define RING 1024                /* differential symbols kept (a power of two) */
#define AFC_SYMS 256
#define SYNC_POS 107             /* symbol of the synchronisation training sequence in the SYNC burst */
#define SYNC_LEN 19
#define NORM_POS 122             /* normal training sequence */
#define NORM_LEN 11
#define SYNC_MIN 0.75f           /* correlation of the sync sequence that is tried */
#define TRAIN_MIN 0.50f          /* a burst with less than this in its training sequence is counted as lost */
#define LOST_BURSTS 70           /* this many lost in a row (1 s): the synchronisation is given up */

typedef struct { float re, im; } cf;

/* ---------- channel coding (clause 8) ---------- */

static const uint8_t train_n[22] = {1,1,0,1,0,0,0,0,1,1,1,0,1,0,0,1,1,1,0,1,0,0};
static const uint8_t train_p[22] = {0,1,1,1,1,0,1,0,0,1,0,0,0,0,1,1,0,1,1,1,1,0};
static const uint8_t train_y[38] = {1,1,0,0,0,0,0,1,1,0,0,1,1,1,0,0,1,1,1,0,1,0,0,1,1,1,0,0,0,0,0,1,1,0,0,1,1,1};

static uint32_t scramb_init = 3;

static void descramble(uint32_t r, float *b, int n)
{
	for (int i = 0; i < n; i++) {
		/* taps 32 26 23 22 16 12 11 10 8 7 5 4 2 1, counted from the newest bit */
		uint32_t x = r ^ r >> 6 ^ r >> 9 ^ r >> 10 ^ r >> 16 ^ r >> 20 ^ r >> 21 ^ r >> 22 ^ r >> 24 ^ r >> 25 ^
			     r >> 27 ^ r >> 28 ^ r >> 30 ^ r >> 31;
		x &= 1;
		r = r >> 1 | x << 31;
		if (x)
			b[i] = -b[i];
	}
}

static int crc_ok(const uint8_t *b, int n)
{
	uint16_t c = 0xffff;
	for (int i = 0; i < n; i++) {
		c ^= (uint16_t)(b[i] << 15);
		c = c & 0x8000 ? (uint16_t)(c << 1 ^ 0x1021) : (uint16_t)(c << 1);
	}
	return c == 0x1d0f;
}

/* Rate 2/3 punctured 16-state code (8.2.3.1), n information bits with the 4 tail bits, soft input (+ = 0). */
static void viterbi(const float *in, int n, uint8_t *out)
{
	static uint8_t from[288][16];
	static const uint8_t gen[4] = {0x13, 0x1d, 0x17, 0x1b};    /* 1+D+D4, 1+D2+D3+D4, 1+D+D2+D4, 1+D+D3+D4 (bit k = D^k) */
	static const uint8_t punct[3] = {0, 1, 4};
	static int8_t sign[32][4];
	float mother[288 * 4] = {0}, m[16], next[16];
	if (!sign[0][0])
		for (int r = 0; r < 32; r++)
			for (int g = 0; g < 4; g++)
				sign[r][g] = __builtin_parity(r & gen[g]) ? -1 : 1;
	for (int j = 0; j < n * 3 / 2; j++)
		mother[8 * (j / 3) + punct[j % 3]] = in[j];
	for (int s = 0; s < 16; s++)
		m[s] = s ? -1e9f : 0;
	for (int i = 0; i < n; i++) {
		const float *y = mother + 4 * i;
		for (int s = 0; s < 16; s++) {                   /* state = the last 4 bits, bit 0 the newest */
			int bit = s & 1, best = 0;
			float bm = -1e18f;
			for (int o = 0; o < 2; o++) {            /* o = the oldest bit, shifted out now */
				int prev = s >> 1 | o << 3, reg = prev << 1 | bit;
				const int8_t *g = sign[reg];
				float v = m[prev] + g[0] * y[0] + g[1] * y[1] + g[2] * y[2] + g[3] * y[3];
				if (v > bm)
					bm = v, best = prev;
			}
			next[s] = bm;
			from[i][s] = (uint8_t)best;
		}
		memcpy(m, next, sizeof m);
	}
	for (int i = n - 1, s = 0; i >= 0; i--) {                /* the tail ends in state 0 */
		out[i] = s & 1;
		s = from[i][s];
	}
}

/* One coded block: k channel bits, interleaver a; the information bits to out, 1 when the CRC is right. */
static int decode_block(const float *soft, int k, int a, uint32_t scr, uint8_t *out)
{
	float t4[432], t3[432];
	int n = k * 2 / 3;
	memcpy(t4, soft, k * sizeof(float));
	descramble(scr, t4, k);
	for (int i = 1; i <= k; i++)
		t3[i - 1] = t4[a * i % k];
	viterbi(t3, n, out);
	return crc_ok(out, n - 4);
}

/* AACH: (30,14) Reed-Muller code (8.2.3.2), the nearest code word; the 14 bits or -1. */
static int decode_aach(const float *soft)
{
	static const uint16_t gen[14] = {0x9b60, 0x2de0, 0xfc20, 0xe03c, 0x983a, 0x5436, 0x2c2e,
					 0xffdf, 0x8339, 0x42b5, 0x21ad, 0x1273, 0x096b, 0x04e7};
	float t[30];
	uint32_t rx = 0;
	int best = 99, val = -1;
	memcpy(t, soft, sizeof t);
	descramble(scramb_init, t, 30);
	for (int i = 0; i < 30; i++)
		rx = rx << 1 | (t[i] < 0);
	uint32_t word = 0;                                       /* all 16384 words in Gray order: one row per step */
	for (uint32_t i = 0; i < 16384; i++) {
		if (i) {
			int b = __builtin_ctz(i);                /* information bit b (0 = the last one) changes */
			word ^= 1u << (16 + b) | gen[13 - b];
		}
		int d = __builtin_popcount(word ^ rx);
		if (d < best)
			best = d, val = (int)(word >> 16);
		if (!d)
			break;
	}
	return best <= 2 ? val : -1;
}

/* ---------- bursts (clause 9) ---------- */

static cf ring[RING];
static uint64_t nsym;                    /* differential symbols so far */
static int locked, lost;
static uint64_t burst_end;               /* symbol after the current burst */
static int pending;                      /* a candidate of the sync sequence waits for its burst */
static int tn = 1, fn = 1, mn = 1, usage[5];
static int good, bad;

static cf ideal(const uint8_t *b)        /* bits -> phase step: 00 +45, 01 +135, 11 -135, 10 -45 degrees */
{
	cf c = {b[1] ? -0.70710678f : 0.70710678f, b[0] ? -0.70710678f : 0.70710678f};
	return c;
}

/* Correlation of a training sequence at symbol pos: mean of (unit symbol x conj(expected)). */
static cf correlate(uint64_t pos, const uint8_t *bits, int len)
{
	cf s = {0, 0};
	for (int i = 0; i < len; i++) {
		cf d = ring[(pos + i) & (RING - 1)], e = ideal(bits + 2 * i);
		float a = sqrtf(d.re * d.re + d.im * d.im) + 1e-20f;
		s.re += (d.re * e.re + d.im * e.im) / a;
		s.im += (d.im * e.re - d.re * e.im) / a;
	}
	s.re /= len, s.im /= len;
	return s;
}

static void put_block(char kind, int um, const uint8_t *b, int n)
{
	static const char hex[] = "0123456789abcdef";
	char s[80];
	int k = 0;
	for (int i = 0; i < n; i += 4) {
		int v = 0;
		for (int j = 0; j < 4; j++)
			v = v << 1 | (i + j < n ? b[i + j] : 0);
		s[k++] = hex[v];
	}
	s[k] = 0;
	printf("%c %d %d %d %d %s\n", kind, mn, fn, tn, um, s);
}

static void put_voice(char kind, int um, const float *soft, int from)
{
	float t[432];
	memcpy(t, soft, sizeof t);
	/* a stolen first half is a scrambled block of its own, and so is the second half then */
	if (from)
		descramble(scramb_init, t + from, 432 - from);
	else
		descramble(scramb_init, t, 432);
	printf("%c %d %d %d %d ", kind, mn, fn, tn, um);
	for (int i = 0; i < 432; i++) {
		int v = i < from ? 0 : (int)lrintf(t[i]);
		printf("%02x", (uint8_t)(int8_t)(v > 127 ? 127 : v < -127 ? -127 : v));
	}
	putchar('\n');
}

static int bits(const uint8_t *b, int n)
{
	int v = 0;
	while (n--)
		v = v << 1 | *b++;
	return v;
}

/* The burst of 255 symbols from start on; sync: only as a SYNC burst (acquisition). Returns 1 when SB1 was good. */
static int do_burst(uint64_t start, int sync)
{
	float s[2 * BURST], half[432], sum = 0;
	uint8_t out[288];
	for (int i = 0; i < BURST; i++) {
		cf d = ring[(start + i) & (RING - 1)];
		s[2 * i] = d.im;
		s[2 * i + 1] = d.re;
		sum += fabsf(d.im) + fabsf(d.re);
	}
	float k = 90.0f * 2 * BURST / (sum + 1e-20f);
	for (int i = 0; i < 2 * BURST; i++) {
		s[i] *= k;
		s[i] = s[i] > 127 ? 127 : s[i] < -127 ? -127 : s[i];
	}
	cf cy = correlate(start + SYNC_POS, train_y, SYNC_LEN);
	cf cn = correlate(start + NORM_POS, train_n, NORM_LEN), cp = correlate(start + NORM_POS, train_p, NORM_LEN);
	if (!sync) {
		if (++tn > 4)
			tn = 1, fn++;
		if (fn > 18)
			fn = 1, mn++;
		if (mn > 60)
			mn = 1;
		float b = fmaxf(cy.re, fmaxf(cn.re, cp.re));
		if (b < TRAIN_MIN) {
			lost++;
			return 0;
		}
		lost = 0;
	}
	if (sync || (cy.re > cn.re && cy.re > cp.re)) {          /* SYNC burst: SB1, AACH, block 2 */
		int ok = decode_block(s + 94, 120, 11, 3, out);
		if (ok) {
			good++;
			tn = bits(out + 10, 2) + 1, fn = bits(out + 12, 5), mn = bits(out + 17, 6);
			scramb_init = ((uint32_t)bits(out + 31, 10) << 20 | (uint32_t)bits(out + 41, 14) << 6 |
				       (uint32_t)bits(out + 4, 6)) << 2 | 3;
			put_block('S', 0, out, 60);
		} else {
			if (sync)
				return 0;
			bad++;
		}
		if (decode_block(s + 282, 216, 101, scramb_init, out))
			good++, put_block('2', 0, out, 124);
		else
			bad++;
		return ok;
	}
	memcpy(half, s + 230, 14 * sizeof(float));               /* AACH, in two pieces around the training sequence */
	memcpy(half + 14, s + 266, 16 * sizeof(float));
	int aach = decode_aach(half), um = usage[tn];
	if (fn == 18)
		um = 0;                                          /* the control frame never carries traffic */
	else if (aach >= 0)
		um = usage[tn] = aach >> 12 ? aach >> 6 & 63 : 2;
	memcpy(half, s + 14, 216 * sizeof(float));
	memcpy(half + 216, s + 282, 216 * sizeof(float));
	if (cn.re >= cp.re) {
		if (um > 3)
			put_voice('V', um, half, 0);
		else if (decode_block(half, 432, 103, scramb_init, out))
			good++, put_block('F', um, out, 268);
		else
			bad++;
		return 1;
	}
	if (decode_block(half, 216, 101, scramb_init, out))
		good++, put_block('1', um, out, 124);
	else
		bad++;
	if (decode_block(half + 216, 216, 101, scramb_init, out))
		good++, put_block('2', um, out, 124);
	else if (um > 3)
		put_voice('v', um, half, 216);                   /* only the first half was stolen: voice */
	else
		bad++;
	return 1;
}

/* A new symbol is in the ring. Returns the coarse frequency correction in 90 degree steps (acquisition). */
static int on_symbol(void)
{
	if (locked) {
		if (nsym < burst_end + 1)                        /* + 1: a slip of one symbol can be seen */
			return 0;
		uint64_t start = burst_end - BURST;
		float best = -9;
		int slip = 0;
		for (int o = -1; o <= 1; o++) {
			float a = correlate(start + o + SYNC_POS, train_y, SYNC_LEN).re;
			float b = correlate(start + o + NORM_POS, train_n, NORM_LEN).re;
			float c = correlate(start + o + NORM_POS, train_p, NORM_LEN).re;
			float v = fmaxf(a, fmaxf(b, c)) + (o ? 0 : 0.1f);
			if (v > best)
				best = v, slip = o;
		}
		if (best < 0.8f)
			slip = 0;
		do_burst(start + slip, 0);
		burst_end += BURST + slip;
		if (lost > LOST_BURSTS)
			locked = 0, pending = 0, memset(usage, 0, sizeof usage);
		return 0;
	}
	if (pending) {
		if (nsym < burst_end)
			return 0;
		pending = 0;
		if (do_burst(burst_end - BURST, 1)) {
			locked = 1, lost = 0;
			burst_end += BURST;
		}
		return 0;
	}
	if (nsym < BURST)
		return 0;
	cf c = correlate(nsym - SYNC_LEN, train_y, SYNC_LEN);
	if (c.re * c.re + c.im * c.im < SYNC_MIN * SYNC_MIN)
		return 0;
	int turn = (int)lrint(atan2(c.im, c.re) / (PI / 2));     /* 4500 Hz off = 90 degrees per symbol */
	burst_end = nsym + BURST - SYNC_POS - SYNC_LEN;
	pending = 1;
	if (turn) {
		for (int i = 0; i < RING; i++) {                 /* the symbols already here turned back */
			cf d = ring[i];
			ring[i] = turn == 1 ? (cf){d.im, -d.re} : turn == -1 ? (cf){-d.im, d.re} : (cf){-d.re, -d.im};
		}
	}
	return turn;
}

/* ---------- demodulator ---------- */

static double rrc(double t)              /* root raised cosine, t in symbols */
{
	const double a = ROLLOFF;
	if (fabs(t) < 1e-9)
		return 1 + a * (4 / PI - 1);
	if (fabs(fabs(4 * a * t) - 1) < 1e-6)
		return a / sqrt(2) * ((1 + 2 / PI) * sin(PI / (4 * a)) + (1 - 2 / PI) * cos(PI / (4 * a)));
	return (sin(PI * t * (1 - a)) + 4 * a * t * cos(PI * t * (1 + a))) / (PI * t * (1 - 16 * a * a * t * t));
}

#define IN_BLOCK 2048

int main(int argc, char **argv)
{
	double fs = argc > 1 ? atof(argv[1]) : 0;
	if (fs < 25000 || fs > 200000) {
		fprintf(stderr, "usage: tetra_rx <sample rate 25000 ... 200000 Hz>  < complex float32 I/Q\n");
		return 2;
	}
#ifdef _WIN32
	_setmode(0, _O_BINARY);
#endif
	double sps = fs / SYM_RATE;
	int taps = 2 * (int)ceil(HALF_SPAN * sps) + 1, mid = taps / 2;
	static float h[PHASES + 1][MAX_TAPS];
	for (int p = 0; p <= PHASES; p++) {
		double sum = 0;
		for (int i = 0; i < taps; i++) {
			double t = (i - mid - (double)p / PHASES) / sps, w = t / (HALF_SPAN + 0.5);
			h[p][i] = fabs(w) < 1 ? (float)(rrc(t) * cos(PI / 2 * w) * cos(PI / 2 * w)) : 0;
			sum += h[p][i];
		}
		for (int i = 0; i < taps; i++)
			h[p][i] /= (float)sum;
	}
	static cf x[IN_BLOCK + 2 * MAX_TAPS + 256], in[IN_BLOCK];
	int have = 0;
	double t = mid + sps;                    /* the next symbol instant in x */
	double step = sps, osc = 0, afc = 0;     /* afc: Hz, mixed out */
	cf prev = {0, 0}, acc = {0, 0};
	float power = 1e-12f;
	double err2 = 0;
	int acc_n = 0, err_n = 0;
	size_t got;
	while ((got = fread(in, sizeof(cf), IN_BLOCK, stdin)) > 0) {
		double dphi = -2 * PI * afc / fs;
		cf rot = {(float)cos(osc), (float)sin(osc)}, inc = {(float)cos(dphi), (float)sin(dphi)};
		for (size_t i = 0; i < got; i++) {
			cf a = in[i];
			if (!(fabsf(a.re) < 1e6f && fabsf(a.im) < 1e6f))
				a.re = a.im = 0;                 /* NaN, Inf */
			x[have].re = a.re * rot.re - a.im * rot.im;
			x[have++].im = a.re * rot.im + a.im * rot.re;
			cf r = {rot.re * inc.re - rot.im * inc.im, rot.re * inc.im + rot.im * inc.re};
			rot = r;
		}
		osc = fmod(osc + dphi * (double)got, 2 * PI);
		while (t + mid + 2 < have) {
			cf y[2];
			for (int k = 0; k < 2; k++) {            /* the half symbol before, the symbol */
				double tt = t - (k ? 0 : step / 2);
				int n0 = (int)tt, p = (int)lrint((tt - n0) * PHASES);
				const cf *q = x + n0 - mid;
				float re = 0, im = 0;
				for (int i = 0; i < taps; i++)
					re += q[i].re * h[p][i], im += q[i].im * h[p][i];
				y[k].re = re, y[k].im = im;
			}
			power += 0.005f * (y[1].re * y[1].re + y[1].im * y[1].im - power);
			float e = ((y[1].re - prev.re) * y[0].re + (y[1].im - prev.im) * y[0].im) / (power + 1e-20f);
			e = e > 1 ? 1 : e < -1 ? -1 : e;
			step -= 2e-5 * e * sps;
			if (step > sps * 1.0003) step = sps * 1.0003;    /* clocks are within 300 ppm */
			if (step < sps * 0.9997) step = sps * 0.9997;
			t += step - 0.01 * e * sps;
			cf d = {y[1].re * prev.re + y[1].im * prev.im, y[1].im * prev.re - y[1].re * prev.im};
			prev = y[1];
			ring[nsym++ & (RING - 1)] = d;
			/* AFC: the 4th power takes the data off, -1 is left */
			float m = d.re * d.re + d.im * d.im + 1e-30f;
			cf d2 = {(d.re * d.re - d.im * d.im) / m, 2 * d.re * d.im / m};
			cf d4 = {-(d2.re * d2.re - d2.im * d2.im), -2 * d2.re * d2.im};
			acc.re += d4.re, acc.im += d4.im;
			double pe = atan2(d4.im, d4.re) / 4;
			err2 += pe * pe, err_n++;
			int turn = on_symbol();
			if (turn) {
				afc += turn * SYM_RATE / 4;
				/* the mixer of this block has run already: turn what is left of it */
				double w = -2 * PI * turn * SYM_RATE / 4 / fs;
				int from = (int)t - 2 * mid - (int)(2 * sps) - 2;
				if (from < 0) from = 0;
				for (int i = from; i < have; i++) {
					cf a = x[i], r = {(float)cos(w * (i - from)), (float)sin(w * (i - from))};
					x[i].re = a.re * r.re - a.im * r.im;
					x[i].im = a.re * r.im + a.im * r.re;
				}
				osc = fmod(osc + w * (have - from), 2 * PI);
				acc.re = acc.im = 0, acc_n = 0;
			} else if (++acc_n == AFC_SYMS) {
				afc += 0.2 * atan2(acc.im, acc.re) / 4 * SYM_RATE / (2 * PI);
				if (afc > 9000 || afc < -9000)
					afc = 0;
				acc.re = acc.im = 0, acc_n = 0;
			}
			if (err_n == 9000) {
				printf("Q %d %.0f %.1f %d %d\n", locked, afc, -10 * log10(err2 / err_n + 1e-5), good, bad);
				fflush(stdout);
				err2 = 0, err_n = 0, good = bad = 0;
			}
		}
		int drop = (int)t - 2 * mid - (int)(2 * sps) - 2;        /* what the next symbols do not need */
		if (drop > 0) {
			memmove(x, x + drop, (have - drop) * sizeof(cf));
			have -= drop;
			t -= drop;
		}
		fflush(stdout);
	}
	return 0;
}
