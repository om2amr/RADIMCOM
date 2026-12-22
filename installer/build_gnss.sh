#!/bin/bash
# Builds pocket_trk.exe for RADIMCOM (lib\gnss) in MSYS2, "UCRT64" environment: a static exe, no DLLs needed.
# Run from the MSYS2 UCRT64 shell:   bash /c/RADIMCOM/installer/build_gnss.sh
# pocket_trk is the GNSS receiver of PocketSDR by T. Takasu (BSD 2-clause, https://github.com/tomojitakasu/PocketSDR):
# tracking, navigation data and PVT. RADIMCOM feeds it the IQ of a VFO over a local TCP port (gnss.py).
# Built without SoapySDR (no DLL); AVX2 on (USE_AVX2=0 for a CPU without it).
set -e
[ "$MSYSTEM" = "UCRT64" ] || { echo "run this in the MSYS2 UCRT64 shell (MSYSTEM=UCRT64, now: $MSYSTEM)"; exit 1; }
SRC=${SRC:-/c/Users/${USER:-$(whoami)}/src}
export OS=Windows_NT          # the PocketSDR makefiles pick the Windows branch by it
DEST=${DEST:-/c/RADIMCOM/lib/gnss}
USE_AVX2=${USE_AVX2:-1}
mkdir -p "$SRC" && cd "$SRC"

pacman -S --needed --noconfirm git make mingw-w64-ucrt-x86_64-gcc

if [ ! -d PocketSDR ]; then
  git clone -q --depth 1 https://github.com/tomojitakasu/PocketSDR.git PocketSDR
fi
cd PocketSDR
echo "== PocketSDR $(git log -1 --format='%h %ci')"

# RADIMCOM patch: the TCP input (the IQ of RADIMCOM) slept 1 ms after every read of a 1 ms block, data or not; on
# Windows a sleep takes 1-2 ms or more, so it read slower than real time and RADIMCOM dropped blocks. It sleeps only
# when no data came now.
git checkout -q -- src/sdr_rcv.c
sed -i 's|^            n += strread((stream_t \*)rcv->dp, raw + n, N - n);$|            int m = strread((stream_t *)rcv->dp, raw + n, N - n); n += m;  // RADIMCOM patch|' src/sdr_rcv.c
sed -i '/RADIMCOM patch$/,+3 s|^            sdr_sleep_msec(1);$|            if (m <= 0) sdr_sleep_msec(1);|' src/sdr_rcv.c
grep -q "if (m <= 0) sdr_sleep_msec(1);" src/sdr_rcv.c || { echo "the patch of src/sdr_rcv.c failed"; exit 1; }

echo "== libraries (RTKLIB, PocketFFT, libsdr)"
cd lib/build
make -s -f librtk.mk clean >/dev/null; make -s -f librtk.mk && make -s -f librtk.mk install
make -s -f libpocketfft.mk clean >/dev/null; make -s -f libpocketfft.mk && make -s -f libpocketfft.mk install
make -s -f libsdr.mk clean >/dev/null; make -s -f libsdr.mk USE_SOAPY=0 USE_AVX2=$USE_AVX2 && make -s -f libsdr.mk install
cd ../../app/pocket_trk

echo "== pocket_trk"
make -s clean
make -s pocket_trk USE_SOAPY=0

echo "== copy to $DEST"
mkdir -p "$DEST"
strip -o "$DEST/pocket_trk.exe" pocket_trk.exe
cp ../../LICENSE.txt "$DEST/LICENSE_PocketSDR.txt"
ls -l "$DEST"
"$DEST/pocket_trk.exe" -h 2>&1 | head -3 || true
