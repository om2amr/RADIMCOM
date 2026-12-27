/* freedv_rx: the FreeDV (RADE V1 and V2) receiver of RADIMCOM (freedv.py). Built by installer/build_freedv.sh.
 *
 *   freedv_rx [--v1 | --v2] [--v1-lsb]
 *
 * The modem and the vocoder are librade (https://github.com/freedv/rade_c, David Rowe and others, BSD 2-clause; FARGAN of
 * Opus), the callsigns come through rade_text of freedv-backend (Mooneer Salem, BSD 2-clause; the version before RADE V2 for
 * V1). This file only joins them:
 *
 *   stdin   I/Q, float32, 8 kHz, the middle of the signal (USB dial + 1500 Hz) at 0 Hz
 *           -> filter +-1.1 kHz -> slow AGC -> both receivers (V1 rests while V2 has a signal)
 *   stdout  the decoded voice, 16 bit mono, 16 kHz (nothing without a signal)
 *   stderr  one JSON line every 0.5 s of samples and at every change:
 *           v 0 = no signal, 1 / 2 = RADE V1 / V2 received; snr dB in 3 kHz; off = offset of the signal from the tuning, Hz;
 *           mis -1 / 1 = V2 signal too low / high to be received; ppm = clock error of the sender against ours (V2);
 *           call = callsign of this over; eoo = number of "end of over" marks since the start
 *
 * --v1-lsb: V1 is sent in LSB (the custom below 10 MHz), its spectrum is inverted. V1 at 7177 LSB and V2 at 7174 USB have
 * the same middle, so one tuning receives both.
 * The transmitter (fdvtx.py), one over per run:   freedv_rx --tx 1|2 --call CALL [--v1-lsb]
 *   stdin   the voice, 16 bit mono, 16 kHz; its end = the end of the over
 *   stdout  the signal for the radio in USB (700-2300 Hz around 1500 Hz), float32 mono, 8 kHz, peak about 1; it ends with
 *           the "end of over" mark (V1 has the callsign in it, V2 repeats it all the time)
 * V2 receives only +-31 Hz off the tuning but tells the direction up to +-94 Hz: the AFC here moves by steps of 50 Hz.
 */
#include <fcntl.h>
#include <io.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <complex>
#include <string>
#include <vector>

#include "rade_api.h"
#include "rade_bpf.h"
#include "rade_speech.h"

typedef std::complex<float> cf;
typedef void *text_t;
typedef void (*text_cb)(text_t, const char *, int, void *);
extern "C" {   /* rade_text of both versions, its names changed by build_freedv.sh */
text_t rt1_create(); void rt1_set_rx_callback(text_t, text_cb, void *); void rt1_rx(text_t, float *, int);
void rt1_enable_stats_output(text_t, int);
text_t rt2_create(); void rt2_set_rx_callback(text_t, text_cb, void *); void rt2_rx_symbol(text_t, float);
void rt2_rx_reset(text_t); void rt2_enable_stats_output(text_t, int);
void rt1_generate_tx_string(text_t, const char *, int, float *, int);
void rt2_generate_tx_string(text_t, const char *, int); float rt2_tx_next_symbol(text_t);
}

static const float FS = 8000.0f, MID = 1500.0f;     /* the modem wants the signal around 1500 Hz */
static const int BLOCK = 160, TAPS = 97;            /* 20 ms */
static const float PASS_HZ = 1100.0f, LEVEL = 0.7f; /* rms of the transmitter's signal at its nominal level */
static const float AFC_STEP = 50.0f, AFC_MAX = 150.0f;
static const long AFC_WAIT = 3 * 8000, AFC_FORGET = 60 * 8000;

/* A phase that turns by hz each second. */
struct Nco {
    double ph = 0;
    cf next(float hz) {
        ph += 2 * M_PI * hz / FS;
        if (ph > M_PI) ph -= 2 * M_PI; else if (ph < -M_PI) ph += 2 * M_PI;
        return cf((float)cos(ph), (float)sin(ph));
    }
};

struct Rx {
    int ver;
    bool inv;                        /* spectrum inverted (LSB) */
    float afc = 0;                   /* moved by the AFC, Hz */
    struct rade *r;
    rade_speech_dec *speech;
    text_t text;
    Nco nco;
    std::vector<cf> in;
    std::vector<float> feat, eoo_bits;
    int n_bits, sync = 0, eoo = 0;
    std::string call;

    static void on_text(text_t, const char *s, int n, void *me) { ((Rx *)me)->call.assign(s, n); }

    Rx(int v, bool invert) : ver(v), inv(invert) {
        r = rade_open((char *)"", RADE_VERBOSE_0 | (v == 2 ? RADE_MODE_V2 : 0));
        speech = rade_speech_dec_open();
        text = v == 2 ? rt2_create() : rt1_create();
        if (v == 2) { rt2_set_rx_callback(text, on_text, this); rt2_enable_stats_output(text, 0); }
        else { rt1_set_rx_callback(text, on_text, this); rt1_enable_stats_output(text, 0); }
        feat.resize(rade_n_features_in_out(r));
        n_bits = rade_n_eoo_bits(r);
        eoo_bits.resize(n_bits + 1);
    }

    /* Offset of the signal from the tuning, Hz. The receivers count from their 1500 Hz. */
    float offset() const {
        float f = rade_freq_offset(r) + afc;
        return inv ? -f : f;
    }

    /* A block of the filtered signal; the voice goes to out (when wanted). */
    void feed(const cf *x, int n, std::vector<int16_t> *out) {
        for (int i = 0; i < n; i++) in.push_back((inv ? std::conj(x[i]) : x[i]) * nco.next(MID - afc));
        size_t pos = 0;
        for (int nin; in.size() - pos >= (size_t)(nin = rade_nin(r)); pos += nin) {
            int has_eoo = 0;
            int nf = rade_rx(r, feat.data(), &has_eoo, eoo_bits.data(), (RADE_COMP *)&in[pos]);
            int s = rade_sync(r) != 0;
            if (s && !sync) { rade_speech_dec_reset(speech); call.clear(); }
            if (nf > 0) {
                if (ver == 2) rt2_rx_symbol(text, rade_rx_get_data_symbol(r));
                for (int k = 0; k + RADE_SPEECH_NB_FEATURES <= nf; k += RADE_SPEECH_NB_FEATURES) {
                    float pcm[RADE_SPEECH_FRAME_SAMPLES];
                    rade_speech_dec_frame(speech, &feat[k], pcm);
                    if (out) for (float p : pcm) out->push_back((int16_t)lrintf(fmaxf(-1, fminf(1, p)) * 32767));
                }
            }
            if (has_eoo) {
                eoo++;
                if (ver == 1) rt1_rx(text, eoo_bits.data(), n_bits / 2);
            }
            if (ver == 2 && sync && !s) rt2_rx_reset(text);
            sync = s;
        }
        in.erase(in.begin(), in.begin() + pos);
    }
};

/* The transmitter of one over: the voice in, the signal for the radio out, at the end of the input the "end of over". */
static int transmit(int ver, bool inv, const char *call) {
    struct rade *r = rade_open((char *)"", RADE_VERBOSE_0 | (ver == 2 ? RADE_MODE_V2 : 0));
    rade_speech_enc *speech = rade_speech_enc_open();
    text_t text = ver == 2 ? rt2_create() : rt1_create();
    if (ver == 2) rt2_generate_tx_string(text, call, (int)strlen(call));
    else {
        std::vector<float> bits(rade_n_eoo_bits(r));
        rt1_generate_tx_string(text, call, (int)strlen(call), bits.data(), (int)bits.size());
        rade_tx_set_eoo_bits(r, bits.data());
    }
    size_t nf = rade_n_features_in_out(r), k = 0;
    std::vector<float> feat(nf);
    std::vector<cf> x(rade_n_tx_out(r) + rade_n_tx_eoo_out(r));
    std::vector<float> y(x.size());
    Nco nco;
    /* The transmit filter of V1: rade_tx.c has it (30 carriers by 50 Hz from 750 Hz, x 1.2) but its API leaves it off, without it 7 %
     * of the power is outside 700-2300 Hz. V2 is filtered by the library. */
    rade_bpf bpf;
    if (ver == 1) rade_bpf_init(&bpf, RADE_BPF_NTAP, FS, 1.2f * (RADE_NC - 1) * 50, 1475, (int)x.size());
    auto send = [&](int n) {     /* LSB: the audio a goes out as 2 * MID - a */
        if (ver == 1) {
            rade_bpf_process(&bpf, (RADE_COMP *)x.data(), (RADE_COMP *)x.data(), n);
            for (int i = 0; i < n; i++) x[i] /= fmaxf(1, std::abs(x[i]));
        }
        for (int i = 0; i < n; i++) y[i] = inv ? (std::conj(x[i]) * nco.next(2 * MID)).real() : x[i].real();
        fwrite(y.data(), sizeof(float), n, stdout);
        fflush(stdout);
    };
    int16_t pcm[RADE_SPEECH_FRAME_SAMPLES];
    for (bool more = true; more || k;) {
        size_t n = more ? fread(pcm, 2, RADE_SPEECH_FRAME_SAMPLES, stdin) : 0;
        if (n < RADE_SPEECH_FRAME_SAMPLES) {     /* the end: silence up to a whole frame of the modem */
            more = false;
            if (!n && !k) break;
            memset(pcm + n, 0, 2 * (RADE_SPEECH_FRAME_SAMPLES - n));
        }
        rade_speech_enc_frame(speech, pcm, &feat[k]);
        k += RADE_SPEECH_NB_FEATURES;
        if (k == nf) {
            k = 0;
            if (ver == 2) rade_tx_set_data_symbol(r, rt2_tx_next_symbol(text));
            send(rade_tx(r, (RADE_COMP *)x.data(), feat.data()));
        }
    }
    send(rade_tx_eoo(r, (RADE_COMP *)x.data()));
    return 0;
}

int main(int argc, char **argv) {
    bool v1 = true, v2 = true, lsb = false;
    int tx = 0;
    const char *call = "";
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--tx") && i + 1 < argc) tx = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--call") && i + 1 < argc) call = argv[++i];
        else if (!strcmp(argv[i], "--v1")) v2 = false;
        else if (!strcmp(argv[i], "--v2")) v1 = false;
        else if (!strcmp(argv[i], "--v1-lsb")) lsb = true;
        else { fprintf(stderr, "usage: freedv_rx [--v1 | --v2] [--v1-lsb]\n       freedv_rx --tx 1|2 --call CALL [--v1-lsb]\n"); return 1; }
    }
    _setmode(0, _O_BINARY);
    _setmode(1, _O_BINARY);
    setvbuf(stderr, NULL, _IOFBF, 1024);
    rade_initialize();
    if (tx) return transmit(tx == 1 ? 1 : 2, tx == 1 && lsb, call);
    Rx *a = v1 ? new Rx(1, lsb) : NULL, *b = v2 ? new Rx(2, false) : NULL;

    float h[TAPS], sum = 0;                          /* low-pass, Hamming */
    for (int i = 0; i < TAPS; i++) {
        float t = i - (TAPS - 1) / 2.0f;
        h[i] = (t == 0 ? 2 * PASS_HZ / FS : sinf(2 * (float)M_PI * PASS_HZ / FS * t) / ((float)M_PI * t)) *
               (0.54f - 0.46f * cosf(2 * (float)M_PI * i / (TAPS - 1)));
        sum += h[i];
    }
    for (float &c : h) c /= sum;

    cf buf[TAPS - 1 + BLOCK] = {}, y[BLOCK];
    std::vector<int16_t> out;
    float power = 0;
    long n = 0, moved = 0, heard = 0, said = 0;
    std::string last;
    Rx *cur = b ? b : a;                             /* the one that had the last signal */
    while (fread(buf + TAPS - 1, sizeof(cf), BLOCK, stdin) == (size_t)BLOCK) {
        n += BLOCK;
        float p = 0;
        for (int i = 0; i < BLOCK; i++) {
            cf s = 0;
            for (int k = 0; k < TAPS; k++) s += h[k] * buf[i + k];
            y[i] = s;
            p += std::norm(s);
        }
        memmove(buf, buf + BLOCK, (TAPS - 1) * sizeof(cf));
        p /= BLOCK;
        if (!std::isfinite(p)) continue;
        power = power <= 0 ? p : power + 0.02f * (p - power);     /* 1 s */
        float g = LEVEL / sqrtf(power + 1e-20f);
        for (cf &s : y) s *= g;

        out.clear();
        int mis = 0;
        if (b) {
            b->feed(y, BLOCK, &out);
            mis = rade_mistune(b->r);
            if (b->sync) heard = n;
            else if (mis && n - moved > AFC_WAIT && fabsf(b->afc + mis * AFC_STEP) <= AFC_MAX) {
                b->afc += mis * AFC_STEP;
                moved = heard = n;
            } else if (b->afc && n - heard > AFC_FORGET) b->afc = 0;
        }
        if (a && !(b && b->sync)) a->feed(y, BLOCK, &out);
        if (!out.empty()) { fwrite(out.data(), 2, out.size(), stdout); fflush(stdout); }

        Rx *rx = b && b->sync ? b : a && a->sync ? a : NULL;
        if (rx) cur = rx;                /* the callsign of V1 comes with the end of the over, when the sync is gone */
        const std::string &call = cur->call;
        int eoo = (a ? a->eoo : 0) + (b ? b->eoo : 0);
        char key[96];
        snprintf(key, sizeof key, "%d %d %d %s", rx ? rx->ver : 0, mis, eoo, call.c_str());
        if (key != last || n - said >= 4000) {
            last = key;
            said = n;
            fprintf(stderr, "{\"v\":%d,\"snr\":%.1f,\"off\":%.1f,\"mis\":%d,\"ppm\":%.1f,\"call\":\"%s\",\"eoo\":%d}\n",
                    rx ? rx->ver : 0, rx ? rade_snrdB_3k_est(rx->r) : 0.0f, rx ? rx->offset() : 0.0f, mis,
                    rx && rx->ver == 2 ? rade_clock_offset_ppm(rx->r) : 0.0f, call.c_str(), eoo);
            fflush(stderr);
        }
    }
    return 0;
}
