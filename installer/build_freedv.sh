#!/bin/bash
# Builds freedv_rx.exe (FreeDV receiver: RADE V1 and V2) for RADIMCOM and copies it to lib\freedv: a static exe, no DLLs.
# Run from Git Bash or PowerShell:  C:\msys64\usr\bin\bash.exe -l C:/RADIMCOM/installer/build_freedv.sh
# Needs MSYS2 in C:\msys64 and internet (packages + sources).
#
# Our main program installer/freedv_rx.cpp with (none of them changed):
#   rade_c (David Rowe and others, BSD 2-clause, https://github.com/freedv/rade_c): the modem; it downloads and builds
#     Opus 1.6.1 (BSD 3-clause) for the FARGAN vocoder
#   rade_text of freedv-backend (Mooneer Salem, BSD 2-clause, https://github.com/freedv/freedv-backend): the callsigns;
#     two versions of it, V1 and V2 send them in different ways
set -e
export MSYSTEM=UCRT64
export PATH=/ucrt64/bin:/usr/bin:$PATH
DEST=${DEST:-/c/RADIMCOM/lib/freedv}
SRC=${SRC:-/c/Users/${USER:-$(whoami)}/src/freedv}
RADE_REV=9d7a950
TEXT2_REV=01468cc       # rade_text of RADE V2
TEXT1_REV=5486812f      # the last one of RADE V1
HERE="$(dirname "$(readlink -f "$0")")"

for p in git make mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-cmake; do
  pacman -Q $p >/dev/null 2>&1 || pacman -S --needed --noconfirm $p
done
mkdir -p "$SRC" "$DEST" && cd "$SRC"
[ -d rade_c ] || git clone -q https://github.com/freedv/rade_c.git
[ -d freedv-backend ] || git clone -q https://github.com/freedv/freedv-backend.git
git -C rade_c checkout -q $RADE_REV

mkdir -p rade_c/build
( cd rade_c/build && cmake -G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release .. >/dev/null && make -j"$(nproc)" rade_internal )
OPUS=$(find rade_c/build -name libopus.a | head -1)

# rade_text of both versions beside each other: own folders, the names of its functions changed (rt1_ / rt2_), its log off
rm -rf text1 text2 obj && mkdir -p obj
unpack() {   # folder, revision
  mkdir -p $1 && git -C freedv-backend archive $2 src/pipeline src/util | tar x -C $1 --strip-components=1
  cat > $1/util/logging/ulog.h <<'H'
#pragma once
#define log_trace(...) ((void)0)
#define log_debug(...) ((void)0)
#define log_info(...) ((void)0)
#define log_warn(...) ((void)0)
#define log_error(...) ((void)0)
H
}
unpack text1 $TEXT1_REV
unpack text2 $TEXT2_REV
CF="-O3 -std=gnu++20 -DNDEBUG -DIS_BUILDING_RADE_API=1 -Irade_c/src"
names() {    # rt1 / rt2: the options that rename the functions
  for f in create destroy generate_tx_string tx_next_symbol set_rx_callback rx rx_symbol rx_reset enable_stats_output \
           enable_rx_combining enable_rx_combine_confirm; do printf -- "-Drade_text_%s=%s_%s " $f $1 $f; done
  for f in ldpc_decode ldpc_encode ldpc_linear_log_map LDPCDecodeResult; do printf -- "-D%s=%s_%s " $f $1 $f; done
}
for v in 1 2; do
  for f in text$v/pipeline/{rade_text,ldpc_decode,ldpc_encode}.cpp; do
    # the names are renamed in the code only: #include "ldpc_decode.h" is not a macro
    g++ $CF $(names rt$v) -Itext$v/util -c "$f" -o obj/t$v-$(basename "$f" .cpp).o
  done
done
g++ $CF -c "$HERE/freedv_rx.cpp" -o obj/freedv_rx.o
g++ -static -s -o "$DEST/freedv_rx.exe" obj/*.o rade_c/build/src/librade_internal.a "$OPUS" -lm

{ echo "freedv_rx.exe contains:"; echo; echo "===== rade_c ====="; cat rade_c/LICENSE
  echo; echo "===== rade_text of freedv-backend ====="; git -C freedv-backend show $TEXT2_REV:LICENSE
  echo; echo "===== Opus ====="; cat "$(find rade_c/build -path '*opus*' -name COPYING | head -1)"; } > "$DEST/LICENSES.txt"
ls -la "$DEST"
