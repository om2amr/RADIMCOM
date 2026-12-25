/* lrpt_rx: the live LRPT receiver of RADIMCOM (lrpt.py) on the demodulator of meteor_demod and the decoder of
 * meteor_decode (dbdexter, MIT). Built by installer/build_lrpt.sh.
 *
 *   lrpt_rx SAMPLERATE [RANGE_HZ]     stdin: IQ, 16 bit signed, the carrier within +-RANGE_HZ (3500) of 0 Hz, rms about 100
 *
 * The bits are decoded here, not by decode.c of meteor_decode: that takes the differential code (NRZ-M) off the soft
 * symbols before the Viterbi decoder, which costs 2 to 3 dB. The code is linear, so the difference can be taken from the
 * decoded bits as well; the Viterbi decoder then sees the symbols as received.
 *
 * stdout: records, 4 bytes "LR" type 0, uint32 length, payload (little endian):
 *   'S' every 0.5 s of samples: float carrier Hz, int32 locked, int32 rs (-1 = bad frame), int32 channel errors per mille,
 *       uint32 good frames, uint32 bad frames, 128 symbols int8 I, Q
 *   'P' one packet of the picture (112 x 8 pixels): uint16 apid, uint16 packet number, uint16 block (0 ... 182, step 14),
 *       uint16 day, uint32 ms of the day, 14 x 8 x 8 bytes (block, row, column)
 */
#include <complex.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "meteor_demod/demod.h"
#include "meteor_demod/dsp/pll.h"
#include "meteor_decode/ecc/descramble.h"
#include "meteor_decode/ecc/rs.h"
#include "meteor_decode/parser/mpdu_parser.h"
#include "meteor_decode/parser/mcu_parser.h"

#define SYMRATE 72000
#define SYMS 128
#define CARRIER_BW 0.6f       /* narrower than PLL_BW (1): the Doppler is taken away before, more frames of a weak signal */
#define BER_LOCK 0.16f         /* channel errors: noise alone gives 0.19 after the Viterbi decoder */
#define BER_CHECK 0.10f        /* above this the other ways to pair the symbols are tried too */
#define LAST_BLOCK (MCU_PER_LINE - MCU_PER_MPDU)

static int _fs, _count, _sym_n, _rs = -1;
static float _ber = 0.5;
static uint32_t _good, _bad;
static int8_t _syms[2*SYMS];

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
	struct { float hz; int32_t locked, rs, vit; uint32_t good, bad; } s;

	s.hz = pll_get_freq() * SYMRATE / (2*M_PI) * 2;
	s.locked = pll_get_locked();
	s.rs = _rs;
	s.vit = _ber * 1000;
	s.good = _good;
	s.bad = _bad;
	record('S', &s, sizeof(s), _syms, sizeof(_syms));
	fflush(stdout);
}

/* One IQ sample from stdin; 0 at the end */
static int
next_sample(float complex *z)
{
	static int16_t buf[2*4096];
	static size_t n, i;

	if (i >= n) {
		n = fread(buf, 4, 4096, stdin);
		i = 0;
		if (!n) return 0;
	}
	*z = buf[2*i] + I*buf[2*i+1];
	i++;
	if (++_count >= _fs/2) {
		_count = 0;
		status();
	}
	return 1;
}

/* The next soft value (I, Q, I, Q ...); 0 at the end */
static int
next_soft(int *v)
{
	static int q, have_q;
	float complex z;

	if (have_q) {
		have_q = 0;
		*v = q;
		return 1;
	}
	do {
		if (!next_sample(&z)) return 0;
	} while (!demod_oqpsk(&z));
	*v = _syms[2*_sym_n] = fmaxf(-127, fminf(127, crealf(z)/2));
	_syms[2*_sym_n+1] = q = fmaxf(-127, fminf(127, cimagf(z)/2));
	have_q = 1;
	_sym_n = (_sym_n + 1) % SYMS;
	return 1;
}

/* Viterbi decoder, rate 1/2, K = 7, G1 0x79, G2 0x5B. State = the last 6 bits, the newest on top. ------------------- */

#define BLK 1024             /* bits per block */
#define TAIL 96              /* bits after a block that the traceback needs */

static uint8_t _enc[128];    /* the register (7 bits) -> outputs, bit 1 = G1, bit 0 = G2 */

typedef struct {
	int32_t m[64];
	uint64_t dec[BLK+TAIL];
} Vit;

/* n steps from step k on; in: soft pairs, positive = 1 */
static void
vit_run(Vit *v, const int *in, int k, int n)
{
	int32_t next[64], a, b, bm[4];
	uint64_t d;
	int i, s;

	for (i=0; i<n; i++) {
		bm[0] = -in[2*i] - in[2*i+1];
		bm[1] = -in[2*i] + in[2*i+1];
		bm[2] = -bm[1];
		bm[3] = -bm[0];
		d = 0;
		for (s=0; s<64; s++) {
			a = v->m[(2*s) & 63] + bm[_enc[2*s]];
			b = v->m[(2*s+1) & 63] + bm[_enc[2*s+1]];
			next[s] = a >= b ? a : b;
			d |= (uint64_t)(b > a) << s;
		}
		memcpy(v->m, next, sizeof(next));
		v->dec[k+i] = d;
	}
	for (a=v->m[0], s=1; s<64; s++) if (v->m[s] > a) a = v->m[s];
	for (s=0; s<64; s++) v->m[s] -= a;
}

/* Traceback over len steps: the first n bits to out; returns the share of the channel bits that differ */
static float
vit_back(const Vit *v, const int *in, int len, int n, uint8_t *out)
{
	int i, s = 0, r, bad = 0;

	for (i=1; i<64; i++) if (v->m[i] > v->m[s]) s = i;
	for (i=len-1; i>=0; i--) {
		r = 2*s + (v->dec[i] >> s & 1);
		if (i < n) {
			out[i] = s >> 5;
			bad += ((_enc[r] >> 1) != (in[2*i] > 0)) + ((_enc[r] & 1) != (in[2*i+1] > 0));
		}
		s = r & 63;
	}
	return bad / (2.0f*n);
}

/* What the receiver cannot know: the half of a symbol the pairs start with (bit 0), the sign of the second rail (bit 1)
 * and whether that sign alternates (bit 2: NRZ-M with one inverted output). The other signs only turn all the bits. */
#define HYP 8

static void
pairs(const int *soft, int h, unsigned step, int n, int *out)
{
	int i, sg;

	for (i=0; i<n; i++) {
		sg = (h >> 1 & 1) ^ ((h >> 2 & 1) & ((step + i) & 1));
		out[2*i] = soft[2*i + (h&1)];
		out[2*i+1] = sg ? -soft[2*i+1 + (h&1)] : soft[2*i+1 + (h&1)];
	}
}

/* The frames: sync word 1ACFFC1D (or its inverse) in the bits, 1020 bytes after it --------------------------------- */

#define FRAME 8192

static void
frame(const uint8_t *bits, unsigned at, int inv)
{
	static uint32_t last_seq;
	static uint8_t strip[MCU_PER_MPDU][8][8];
	static Mpdu mpdu;
	struct { uint16_t apid, seq, block, day; uint32_t ms; } p;
	Cadu c;
	uint8_t *b = (uint8_t*)&c;
	unsigned i;
	ParserStatus st;

	for (i=0; i<8*sizeof(c); i++) b[i/8] = b[i/8] << 1 | (bits[(at + i) % (4*FRAME)] ^ inv);
	descramble(&c);
	_rs = rs_fix(&c.data);
	if (_rs < 0) {
		_bad++;
		return;
	}
	i = vcdu_counter(&c.data);
	if (_good && i == last_seq) return;
	if (_good && i != last_seq + 1) mpdu_parser_init();     /* a frame is missing: no packet over the gap */
	last_seq = i;
	_good++;
	while ((st = mpdu_reconstruct(&mpdu, &c.data)) != PROCEED) {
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
}

static void
bit(int b)
{
	static uint8_t ring[4*FRAME];
	static struct { unsigned at; int inv, sure; } cand[8];
	static int n_cand;
	static unsigned pos;
	static uint32_t w;
	int i, e, k;

	ring[pos % (4*FRAME)] = b;
	w = w << 1 | b;
	pos++;
	/* a frame starts 32 bits back: found by its sync word, or expected after a good one */
	e = __builtin_popcount(w ^ SYNCWORD);
	if (e <= 3 || e >= 29) {
		for (i=0; i<n_cand; i++) if (cand[i].at == pos - 32) break;
		if (i == n_cand && n_cand < 8) {
			cand[n_cand].at = pos - 32;
			cand[n_cand++].inv = e > 16;
		}
	}
	for (i=0; i<n_cand; i++) {
		if (pos - cand[i].at < FRAME || pos - cand[i].at > 2*FRAME) continue;
		k = _good;
		frame(ring, cand[i].at, cand[i].inv);
		if ((uint32_t)k != _good && n_cand < 8) {
			int j;
			for (j=0; j<n_cand; j++) if (cand[j].at == pos) break;
			if (j == n_cand) {
				cand[n_cand].at = pos;
				cand[n_cand++].inv = cand[i].inv;
			}
		}
		cand[i--] = cand[--n_cand];
	}
}

int
main(int argc, char *argv[])
{
	static int soft[2*(BLK+TAIL)+2], in[2*(BLK+TAIL)], tmp[2*(BLK+TAIL)];
	static Vit v, t, best;
	static uint8_t out[BLK];
	const int want = 2*(BLK+TAIL)+1;
	int i, k, n = 0, h = -1, hb, prev = 0, lost = 0, lost2 = 0, tick = 0;
	unsigned step = 0;
	float ber, b;

	if (argc < 2 || (_fs = atoi(argv[1])) < 2*SYMRATE) {
		fprintf(stderr, "usage: lrpt_rx SAMPLERATE [RANGE_HZ] < iq.cs16\n");
		return 1;
	}
	demod_init(CARRIER_BW, SYM_BW, _fs, SYMRATE, INTERP_FACTOR, RRC_ORDER, 1, (argc > 2 ? atof(argv[2]) : 3500) * 2*M_PI/SYMRATE);
	descramble_init();
	rs_init();
	mpdu_parser_init();
	for (i=0; i<128; i++) _enc[i] = __builtin_parity(i & 0x79) << 1 | __builtin_parity(i & 0x5B);

	for (;;) {
		while (n < want) if (!next_soft(&soft[n++])) goto end;
		/* the block and its tail, always from the state at the start of the block */
		ber = 1;
		if (h >= 0) {
			pairs(soft, h, step, BLK+TAIL, in);
			best = v;
			vit_run(&best, in, 0, BLK);
			t = best;
			vit_run(&t, in + 2*BLK, BLK, TAIL);
			ber = vit_back(&t, in, BLK+TAIL, BLK, out);
		}
		if (ber > BER_CHECK && (h < 0 || (ber > BER_LOCK && lost % 4 == 0) || lost2++ % 4 == 0) && (h >= 0 || tick++ % 4 == 0)) {           /* lost, or the carrier loop slipped by a quarter turn: another way fits better? */
			hb = -1;
			b = h >= 0 ? ber - 0.02f : BER_LOCK;
			if (b > BER_LOCK) b = BER_LOCK;
			for (k=0; k<HYP; k++) {
				static Vit u, u0;
				static uint8_t o[BLK];
				float x;
				if (k == h) continue;
				pairs(soft, k, step, BLK+TAIL, tmp);
				memset(&u, 0, sizeof(u));
				vit_run(&u, tmp, 0, BLK);
				u0 = u;
				vit_run(&u, tmp + 2*BLK, BLK, TAIL);
				x = vit_back(&u, tmp, BLK+TAIL, BLK, o);
				if (x < b) {
					b = x;
					hb = k;
					best = u0;
					memcpy(out, o, sizeof(out));
				}
			}
			if (hb >= 0) {
				h = hb;
				ber = b;
			}
		}
		_ber += 0.1f * ((ber < 0.5f ? ber : 0.5f) - _ber);
		if (h >= 0) {
			v = best;
			for (i=0; i<BLK; i++) {
				bit(out[i] ^ prev);
				prev = out[i];
			}
			lost = ber > BER_LOCK ? lost + 1 : 0;
			if (lost > 70) h = -1;       /* 1 s of noise */
		}
		step += BLK;
		n -= 2*BLK;
		memmove(soft, soft + 2*BLK, n * sizeof(*soft));
	}
end:
	status();
	return 0;
}
