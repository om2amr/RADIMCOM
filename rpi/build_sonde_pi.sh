#!/bin/bash
# Radiosonde decoder of rtltcp-manager 1.4.7+ (server "sonde") on a Pi with 4 cores: builds the decoders of rs1729
# (https://github.com/rs1729/RS, GPL-3.0) into /opt/rtltcp-sonde and puts sonde_pi.py / sonde_ext.py next to the manager.
# Run on the Pi with this script, sonde_pi.py and sonde_ext.py in one folder (in RADIMCOM sonde_ext.py is one up):
#   bash build_sonde_pi.sh
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
EXT="$HERE/sonde_ext.py"; [ -f "$EXT" ] || EXT="$HERE/../sonde_ext.py"
SRC=${SRC:-$HOME/src}
DEST=/opt/rtltcp-sonde
sudo apt-get install -y -q gcc make git python3-numpy python3-scipy
mkdir -p "$SRC/rs_build"; cd "$SRC"
[ -d RS ] || git clone -q https://github.com/rs1729/RS.git
M=$SRC/RS/demod/mod
cd rs_build
gcc -Ofast -c "$M/demod_mod.c" -o demod_mod.o
gcc -O3 -c "$M/bch_ecc_mod.c" -o bch_ecc_mod.o
sudo mkdir -p "$DEST"
for p in rs41mod:bch lms6Xmod:bch meisei100mod:bch cf06ht03mod:bch dfm09mod: m10m20mod: imet54mod: mp3h1mod: mts01mod:; do
  n=${p%%:*}; extra=demod_mod.o; [ "${p#*:}" = bch ] && extra="$extra bch_ecc_mod.o"
  gcc -O3 -I"$M" "$M/$n.c" $extra -lm -o "$n"
  sudo install -m 755 "$n" "$DEST/"
  echo "  $n"
done
git -C "$SRC/RS" log -1 --format='rs1729/RS %H %cd' | sudo tee "$DEST/VERSION.txt"
sudo install -m 644 -o rtltcp -g rtltcp "$HERE/sonde_pi.py" "$EXT" /opt/rtltcp/
echo "done. Restart: sudo systemctl restart rtltcp-manager, then give a dongle to the sonde decoder in RADIMCOM."
