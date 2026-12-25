#!/bin/bash
# Builds lrpt_rx.exe for RADIMCOM (lib\lrpt) in MSYS2, "UCRT64" environment: a static exe, no DLLs
# needed. Run from the MSYS2 UCRT64 shell:   bash /c/RADIMCOM/installer/build_lrpt.sh
# The LRPT receiver of the Meteor-M weather satellites by dbdexter (MIT, https://github.com/dbdexter-dev):
# meteor_demod = IQ -> soft (O)QPSK symbols, of meteor_decode the descrambling, Reed-Solomon, packets and JPEG;
# lrpt_rx.c (ours) joins the two with its own Viterbi decoder and frame search and gives the picture out block by block.
set -e
[ "$MSYSTEM" = "UCRT64" ] || { echo "run this in the MSYS2 UCRT64 shell (MSYSTEM=UCRT64, now: $MSYSTEM)"; exit 1; }
SRC=${SRC:-/c/Users/${USER:-$(whoami)}/src/lrpt}
DEST=${DEST:-/c/RADIMCOM/lib/lrpt}
DEMOD_REV=bf8f6eb
DECODE_REV=e7ca456
mkdir -p "$SRC" "$DEST" && cd "$SRC"

for p in git mingw-w64-ucrt-x86_64-gcc; do
  pacman -Q $p >/dev/null 2>&1 || pacman -S --needed --noconfirm $p
done
for r in meteor_demod meteor_decode; do
  [ -d $r ] || git clone -q https://github.com/dbdexter-dev/$r.git
done
git -C meteor_demod checkout -q $DEMOD_REV
git -C meteor_decode checkout -q $DECODE_REV

# RADIMCOM patches of meteor_decode (it is from 2021, before Meteor-M N2-3 / N2-4):
#  1. int_sqrt(0) used __builtin_clz(0), undefined; on x86 a division by zero on the first sample of the differential
#     decoding (-d, which these satellites need)
#  2. fill frames (virtual channel 63, most of the frames at night) were parsed as picture data: garbage and a crash
#  3. a block number outside the line is dropped, it wrote behind the picture buffer
#  4. the time of the status line overflowed 32 bits
git -C meteor_decode checkout -q -- .
patch_line() {   # file, sed expression, text that must be there after it
  sed -i "$2" "meteor_decode/$1"
  grep -qF "$3" "meteor_decode/$1" || { echo "the patch of $1 failed"; exit 1; }
}
patch_line math/int.c 's|^\tguess = 1 << ((32-__builtin_clz(x)) >> 1);|\tif (!x) return 0;\n&|' 'if (!x) return 0;'
patch_line parser/mpdu_parser.c 's/if (!vcdu_version(src) || !vcdu_type(src)) return/if (!vcdu_version(src) || !vcdu_type(src) || vcdu_type(src) == 63) return/' 'vcdu_type(src) == 63'
patch_line main.c 's|^\t\t\t/\* AVHRR image data: decode JPEG|\t\t\tif (mpdu->data.mcu.avhrr.seq > MCU_PER_LINE - MCU_PER_MPDU) break;\n&|' 'avhrr.seq > MCU_PER_LINE'
patch_line protocol/mpdu.c 's|ms = us / 1000;|ms = us / 1000 % 86400000;|' '% 86400000;'

# Windows: stdin / stdout are text by default (a 0x1A byte would end the IQ), and there is no SIGUSR1 (used there only
# to wake the status loop at the end).
cat > win_shim.h <<'H'
#include <fcntl.h>
#include <io.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
__attribute__((constructor, used)) static void binary_stdio(void) {
	_setmode(0, _O_BINARY);
	_setmode(1, _O_BINARY);
}
#define SIGUSR1 SIGABRT
#define pthread_kill(thread, sig) ((void)0)
H

# lrpt_rx.exe: our main program (installer/lrpt_rx.c) on both; compiled apart, as both have their own utils.h
HERE=/c/RADIMCOM/installer
CF="-O3 -DNDEBUG -std=gnu99 -include $SRC/win_shim.h -DVERSION=\"RADIMCOM\""
rm -rf obj && mkdir -p obj/demod obj/decode
( cd obj/demod && gcc $CF -c -I../../meteor_demod ../../meteor_demod/demod.c ../../meteor_demod/dsp/*.c )
( cd obj/decode && D=../../meteor_decode && gcc $CF -ffast-math -c -I$D -I$D/correlator -I$D/deinterleave -I$D/diffcode \
    -I$D/ecc -I$D/jpeg -I$D/math -I$D/parser -I$D/protocol $D/utils.c $D/ecc/descramble.c $D/ecc/rs.c $D/jpeg/*.c $D/math/int.c $D/parser/*.c $D/protocol/*.c )
gcc $CF -static -s -I. -Imeteor_demod -Imeteor_decode -o "$DEST/lrpt_rx.exe" "$HERE/lrpt_rx.c" obj/demod/*.o obj/decode/*.o -lm
rm -f "$DEST/meteor_demod.exe" "$DEST/meteor_decode.exe"
cp meteor_demod/LICENSE "$DEST/LICENSE_meteor_demod.txt"
cp meteor_decode/LICENSE "$DEST/LICENSE_meteor_decode.txt"
ls -l "$DEST"
