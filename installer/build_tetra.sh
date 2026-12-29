#!/bin/bash
# Builds the TETRA decoder of RADIMCOM (lib\tetra) in MSYS2, "UCRT64" environment: static exes, no DLLs needed.
# Run from the MSYS2 UCRT64 shell:   bash /c/RADIMCOM/installer/build_tetra.sh
#   tetra_rx.exe     our receiver (installer/tetra_rx.c, MIT): goes into the package
#   tetra_voice.exe  our main program around the speech decoder of ETSI EN 300 395-2. Its C code is downloaded from
#                    etsi.org here; it is ETSI's and its codec may be covered by patents, so this exe stays on the PC it
#                    was built on and never goes into the package. Without it everything but the voice works.
set -e
[ "$MSYSTEM" = "UCRT64" ] || { echo "run this in the MSYS2 UCRT64 shell (MSYSTEM=UCRT64, now: $MSYSTEM)"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-/c/Users/${USER:-$(whoami)}/src/tetra}
DEST=${DEST:-$HERE/../lib/tetra}
URL=https://www.etsi.org/deliver/etsi_en/300300_300399/30039502/01.03.01_60/en_30039502v010301p0.zip
SHA256=${SHA256:-1fe18c4773c8ccb52ef23ca5b4a0b0841b38d54ddd5d9c7d86eb8b060f132f39}
mkdir -p "$SRC" "$DEST"
pacman -Q mingw-w64-ucrt-x86_64-gcc >/dev/null 2>&1 || pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc
pacman -Q unzip >/dev/null 2>&1 || pacman -S --needed --noconfirm unzip

echo "== tetra_rx"
gcc -O3 -march=x86-64-v2 -ffast-math -fno-finite-math-only -Wall -static -s -o "$DEST/tetra_rx.exe" "$HERE/tetra_rx.c" -lm

echo "== tetra_voice (ETSI speech decoder)"
cd "$SRC"
[ -f etsi_codec.zip ] || curl -fL -o etsi_codec.zip "$URL"
echo "$SHA256 *etsi_codec.zip" | sha256sum -c - || { echo "the file of ETSI is not the expected one"; exit 1; }
rm -rf codec && mkdir codec && unzip -q -L etsi_codec.zip 'C-CODE/*' 'c-code/*' -d codec 2>/dev/null || true
cd codec/c-code
# its types are for 32 bit compilers of 1995; its messages would go into our stdout
sed -i 's/^typedef short Word16;/typedef short Word16;/; s/^typedef long  Word32;/typedef int   Word32;/' source.h channel.h
grep -q "typedef int   Word32;" source.h || { echo "the patch of source.h failed"; exit 1; }
printf '#include <stdio.h>\n#define printf(...) ((void)0)\n' > quiet.h
gcc -O2 -w -std=gnu89 -fcommon -include quiet.h -c -I. sdec_tet.c sub_sc_d.c sub_dsp.c fbas_tet.c fexp_tet.c fmat_tet.c tetra_op.c \
    cdec_tet.c sub_cd.c
gcc -O2 -Wall -c "$HERE/tetra_voice.c"
gcc -static -s -o "$DEST/tetra_voice.exe" *.o -lm
ls -l "$DEST"
