/* tetra_voice: the main program around the TETRA speech decoder of ETSI (EN 300 395-2, its C code is downloaded from
 * etsi.org by installer/build_tetra.sh and is not part of RADIMCOM), used by tetra.py.
 *
 *   stdin:  records of 433 bytes: flag + 432 soft bits (int8, + = 0) of one traffic slot
 *           flag 0 = voice, 1 = the first half was stolen for signalling, 2 = as 0 but a new call (decoder reset)
 *   stdout: per record 480 samples, int16, 8 kHz (60 ms)
 */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

typedef int16_t Word16;
extern Word16 Desinterleaving_Speech(Word16 *in, Word16 *out);
extern Word16 Desinterleaving_Signalling(Word16 *in, Word16 *out);
extern Word16 Channel_Decoding(short first_pass, Word16 stealing, Word16 *in, Word16 *out);
extern void Init_Decod_Tetra(void);
extern void Bits2prm_Tetra(Word16 *bits, Word16 *prm);
extern void Decod_Tetra(Word16 *prm, Word16 *synth);
extern void Post_Process(Word16 *sig, Word16 len);

int main(void)
{
	static Word16 in[432], coded[432], speech[286], serial[138], prm[24], pcm[480];
	int8_t rec[433];
	short first = 1;
#ifdef _WIN32
	_setmode(0, _O_BINARY);
	_setmode(1, _O_BINARY);
#endif
	Init_Decod_Tetra();
	while (fread(rec, 1, sizeof rec, stdin) == sizeof rec) {
		Word16 stolen = rec[0] == 1;
		if (rec[0] == 2)
			Init_Decod_Tetra();
		for (int i = 0; i < 432; i++)
			in[i] = rec[1 + i] < -127 ? -127 : rec[1 + i];
		if (stolen) {
			memcpy(coded, in, 216 * sizeof(Word16));
			Desinterleaving_Signalling(in + 216, coded + 216);
		} else {
			Desinterleaving_Speech(in, coded);
		}
		Word16 bad2 = Channel_Decoding(first, stolen, coded, speech);
		Word16 bad1 = stolen || bad2;
		first = 0;
		for (int f = 0; f < 2; f++) {
			serial[0] = f ? bad2 : bad1;               /* bad frame: the decoder repeats and fades */
			memcpy(serial + 1, speech + 137 * f, 137 * sizeof(Word16));
			Bits2prm_Tetra(serial, prm);
			Decod_Tetra(prm, pcm + 240 * f);
			Post_Process(pcm + 240 * f, 240);
		}
		fwrite(pcm, sizeof(Word16), 480, stdout);
		fflush(stdout);
	}
	return 0;
}
