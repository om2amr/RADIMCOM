#!/bin/bash
# RADIMCOM remote dongle server for the OLD Raspberry Pi 1 (Model A / A+ / B / B+ and Zero: ARMv6, one slow core,
# 256-512 MB RAM). Same result as install_rtltcp.sh, tuned for this weak hardware. Use Raspberry Pi OS Lite
# 32 bit (armhf, Bookworm or Trixie) and, if you can, wired Ethernet (Pi 1 has no Wi-Fi; a USB Wi-Fi stick
# shares the single slow USB 2.0 bus with the dongle).
#
#   scp -r rpi pi@<pi>:          (this folder: install_rtltcp_pi1.sh + rtltcp_manager.py + community_pi.py)
#   ssh pi@<pi> "sudo bash rpi/install_rtltcp_pi1.sh"
#
# Differences from the Pi 3 / 4 script (install_rtltcp.sh):
#   - the build runs on one core with low priority (make -j1): expect about 5-10 minutes; a temporary swap
#     file is added while building when RAM + swap is below 700 MB (removed again afterwards)
#   - fewer packages (no Wi-Fi tools, no recommended extras), smaller rtl_tcp buffer (BUFFERS=100 instead of 500)
#   - the SPY Server (SPYSERVER=1) is skipped: Airspy only ships an ARMv7+ build, it does not run on ARMv6
#     (FORCE_SPYSERVER=1 tries it anyway)
#   - practical limit: about 1.0-1.4 MS/s per dongle (RX CHAIN / DECODERS in RADIMCOM must stay below that);
#     2.4 MS/s drops samples on this CPU and USB bus. One dongle is comfortable, two are the limit.
#
# What it does:
#   1. builds the rtl-sdr-blog driver (rtl_tcp, rtl_test, rtl_eeprom; works with V3, V4 and the generic
#      dongles) into its own folder /opt/rtlsdr-blog: a librtlsdr already on the system (Debian package or
#      an own build used by rtl_433, SoapySDR, wmbusmeters ...) stays untouched and is not used by us
#   2. blacklists the DVB-T kernel driver that grabs the dongles
#   3. installs the service rtltcp-manager: one rtl_tcp per dongle by serial, fixed port per serial
#      (first 1234, then 1235 ...), dongles plugged in later start by themselves,
#      list for RADIMCOM: http://<pi>:1233/dongles.json
# Running it again updates everything and keeps /etc/rtltcp (settings and the port map).
#
# Optional SPY Server: skipped on ARMv6 (see above), only for forcing:
#   ssh pi@<pi> "sudo FORCE_SPYSERVER=1 SPYSERVER=1 bash rpi/install_rtltcp_pi1.sh"
# downloads spyserver from airspy.com into /opt/spyserver. It is free but closed source and its terms are
# Airspy's: it is not part of RADIMCOM. Which dongle uses it is chosen in RADIMCOM (SETTINGS > RTL_TCP SERVER)
# or in /etc/rtltcp/servers.conf ("SDR2_101 = spyserver"); its port is the rtl_tcp port + 4321 (1234 -> 5555).
#
# rtl_tcp has no password: anyone on the network can use the dongles. Keep the Pi in your LAN only.
set -euo pipefail

RTLSDR_REPO="https://github.com/rtlsdrblog/rtl-sdr-blog.git"
RTLSDR_REF="${RTLSDR_REF:-master}"
SRC_DIR="/usr/local/src/rtl-sdr-blog"
PREFIX="/opt/rtlsdr-blog"
SPYSERVER="${SPYSERVER:-0}"
FORCE_SPYSERVER="${FORCE_SPYSERVER:-0}"
SWAPFILE="/var/tmp/rtltcp-build.swap"
SPY_DIR="/opt/spyserver"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo bash $0"; exit 1; }
[ -f "$HERE/rtltcp_manager.py" ] || { echo "rtltcp_manager.py must be next to $0"; exit 1; }

step() { echo; echo "=== $* ==="; }

step "0/5 hardware check"
ARCH="$(uname -m)"
MODEL="$(tr -d '\0' < /sys/firmware/devicetree/base/model 2>/dev/null || echo unknown)"
MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
echo "board: $MODEL; cpu: $ARCH; RAM: ${MEM_MB} MB; cores: $(nproc)"
case "$ARCH" in
    armv6l) ;;
    *) echo "note: this is not an ARMv6 board ($ARCH); install_rtltcp.sh is the better choice, continuing anyway" ;;
esac
if [ "$(getconf LONG_BIT)" != "32" ]; then
    echo "note: 64 bit system on a Pi 1 is not possible; check the image"
fi
FREE_KB="$(df --output=avail /var/tmp | tail -1 | tr -d ' ')"
[ "$FREE_KB" -gt 400000 ] || { echo "less than 400 MB free on the SD card, aborting"; exit 1; }
SWAP_ADDED=0
cleanup_swap() {
    if [ "$SWAP_ADDED" = "1" ]; then swapoff "$SWAPFILE" 2>/dev/null || true; rm -f "$SWAPFILE"; SWAP_ADDED=0; fi
}
trap cleanup_swap EXIT
TOTAL_MB=$(( MEM_MB + $(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo) ))
if [ "$TOTAL_MB" -lt 700 ]; then
    echo "RAM + swap is only ${TOTAL_MB} MB: adding a temporary 256 MB swap file for the build"
    dd if=/dev/zero of="$SWAPFILE" bs=1M count=256 status=none
    chmod 600 "$SWAPFILE"
    mkswap "$SWAPFILE" >/dev/null
    swapon "$SWAPFILE" && SWAP_ADDED=1 || echo "swap could not be enabled, continuing without it"
fi

step "1/5 packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends git cmake build-essential pkg-config libusb-1.0-0-dev python3 usbutils iproute2 curl ca-certificates

step "2/5 rtl-sdr-blog driver ($RTLSDR_REF)"
if [ -d "$SRC_DIR/.git" ]; then
    git -C "$SRC_DIR" fetch --depth 1 origin "$RTLSDR_REF"
    git -C "$SRC_DIR" checkout -f FETCH_HEAD
else
    rm -rf "$SRC_DIR"
    git clone --depth 1 --branch "$RTLSDR_REF" "$RTLSDR_REPO" "$SRC_DIR"
fi
rm -rf "$SRC_DIR/build"
mkdir -p "$SRC_DIR/build"
cd "$SRC_DIR/build"
# own prefix + RPATH: our rtl_tcp always loads our librtlsdr, nothing in /usr or /usr/local changes
cmake .. -DINSTALL_UDEV_RULES=ON -DDETACH_KERNEL_DRIVER=ON -DCMAKE_BUILD_TYPE=Release     -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_INSTALL_RPATH="$PREFIX/lib"
# one core, low priority: the Pi stays reachable over ssh during the build
nice -n 10 make -j1
make install
# tools in PATH (rtl_test, rtl_eeprom ...): links, so an own build in /usr/local/bin is never overwritten
for f in "$PREFIX"/bin/rtl_*; do
    t="/usr/local/bin/$(basename "$f")"
    if [ ! -e "$t" ] || [ -L "$t" ]; then ln -sf "$f" "$t"; else echo "kept $t (not ours)"; fi
done
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb || true
cd /

step "3/5 DVB-T kernel driver off"
cat > /etc/modprobe.d/blacklist-rtlsdr.conf <<'EOF'
# RTL-SDR dongles are used by rtl_tcp, not as DVB-T TV receivers
blacklist dvb_usb_rtl28xxu
blacklist rtl2832
blacklist rtl2832_sdr
blacklist rtl2830
blacklist r820t
EOF
for m in rtl2832_sdr dvb_usb_rtl28xxu rtl2832 rtl2830 r820t; do rmmod "$m" 2>/dev/null || true; done

step "4/5 rtltcp-manager"
id rtltcp >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin rtltcp
getent group plugdev >/dev/null || groupadd --system plugdev
usermod -aG plugdev rtltcp
getent group video >/dev/null && usermod -aG video rtltcp     # vcgencmd (power / throttling state)
# the program lives in /opt/rtltcp, owned by the service user: RADIMCOM can update it (SETTINGS > RTL_TCP SERVER)
mkdir -p /opt/rtltcp
install -m 755 -o rtltcp -g rtltcp "$HERE/rtltcp_manager.py" /opt/rtltcp/rtltcp_manager.py
# the optional community mode (off by default, rtltcp-manager 1.5.2) is a module next to the manager; the manager runs without it
if [ -f "$HERE/community_pi.py" ]; then
    install -m 644 -o rtltcp -g rtltcp "$HERE/community_pi.py" /opt/rtltcp/community_pi.py
fi
chown rtltcp:rtltcp /opt/rtltcp
ln -sf /opt/rtltcp/rtltcp_manager.py /usr/local/bin/rtltcp-manager
mkdir -p /etc/rtltcp
# community settings: sharing is OFF until it is set up (POST /community, docs/community.md); never overwritten
if [ ! -f /etc/rtltcp/community.json ]; then
    (umask 077; printf '{\n "on": false\n}\n' > /etc/rtltcp/community.json)
fi
if [ ! -f /etc/rtltcp/rtltcp.conf ]; then
    cat > /etc/rtltcp/rtltcp.conf <<'EOF'
# rtltcp-manager settings (sudo systemctl restart rtltcp-manager after a change)
BIND=0.0.0.0            # address rtl_tcp and the dongle list listen on
FIRST_PORT=1234         # port of the first dongle, the next ones get the next free port
HTTP_PORT=1233          # http://<pi>:1233/dongles.json
BUFFERS=100             # rtl_tcp -n: max. buffered blocks when the network is slow (small: Pi 1 has little RAM)
SCAN_S=3                # how often to look for plugged / unplugged dongles
STALL_S=10              # a client that stops answering this long: its rtl_tcp restarts (0 = off)
EXTRA_ARGS=             # more rtl_tcp arguments for all dongles
IGNORE=                 # serials left to other programs (e.g. rtl_433, wmbusmeters), separated by spaces
POWER=1                 # RADIMCOM may reboot / shut down this computer (from the local network only); 0 = no
UPDATE=1                # RADIMCOM may install a newer rtltcp-manager (from the local network only); 0 = no
EOF
fi
grep -q '^UPDATE=' /etc/rtltcp/rtltcp.conf || echo 'UPDATE=1                # RADIMCOM may install a newer rtltcp-manager (LAN only); 0 = no' >> /etc/rtltcp/rtltcp.conf
grep -q '^POWER=' /etc/rtltcp/rtltcp.conf || echo 'POWER=1                 # RADIMCOM may reboot / shut down this computer (LAN only); 0 = no' >> /etc/rtltcp/rtltcp.conf
# reboot / poweroff from RADIMCOM (SETTINGS > RTL_TCP SERVER): the service user may run exactly these two commands
cat > /etc/sudoers.d/rtltcp <<'EOF'
rtltcp ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff
EOF
chmod 440 /etc/sudoers.d/rtltcp
visudo -cf /etc/sudoers.d/rtltcp >/dev/null || { echo "sudoers rule invalid, removed"; rm -f /etc/sudoers.d/rtltcp; }
touch /etc/rtltcp/ports.conf
chown -R rtltcp:rtltcp /etc/rtltcp
# System updates (CHECK / UPGRADE of this computer; the root helper rtltcp-sys, its sudoers rule and the key) are OFF by
# default: nothing of it is installed. Switch them on with "sudo bash enable_sysupdate.sh on", or already here with
# "sudo SYSUPDATE=1 bash ...". A server that has them on (SYSUPDATE=1 in rtltcp.conf) keeps them: this script rewrote the
# sudoers rule above to reboot / poweroff only, so enable_sysupdate.sh puts its part back (the key stays).
if [ "${SYSUPDATE:-0}" = "1" ] || grep -q '^SYSUPDATE=1' /etc/rtltcp/rtltcp.conf 2>/dev/null; then
    bash "$HERE/enable_sysupdate.sh" on
fi

cat > /etc/systemd/system/rtltcp-manager.service <<'EOF'
[Unit]
Description=rtl_tcp for every RTL-SDR dongle (RADIMCOM remote dongles)
After=network-online.target
Wants=network-online.target

[Service]
User=rtltcp
Group=plugdev
ExecStart=/usr/bin/python3 /opt/rtltcp/rtltcp_manager.py
Restart=always
RestartSec=3
KillMode=mixed

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable rtltcp-manager
systemctl restart rtltcp-manager

if [ "$SPYSERVER" = "1" ] && [ "$ARCH" = "armv6l" ] && [ "$FORCE_SPYSERVER" != "1" ]; then
    echo
    echo "SPY Server skipped: Airspy's ARM build needs ARMv7 or newer, this Pi 1 is ARMv6 (FORCE_SPYSERVER=1 to try)"
elif [ "$SPYSERVER" = "1" ]; then
    step "SPY Server (optional, from airspy.com)"
    case "$(uname -m)" in
        aarch64) SPY_URL="https://airspy.com/downloads/spyserver-arm64.tgz" ;;
        armv7l|armv6l) SPY_URL="https://airspy.com/downloads/spyserver-arm32.tgz" ;;
        x86_64) SPY_URL="https://airspy.com/downloads/spyserver-linux-x64.tgz" ;;
        *) SPY_URL="" ;;
    esac
    # a 32 bit userland on a 64 bit kernel (Raspberry Pi OS 32 bit on a Pi 4/5) needs the arm32 build
    [ "$(getconf LONG_BIT)" = "32" ] && [ "$(uname -m)" = "aarch64" ] && SPY_URL="https://airspy.com/downloads/spyserver-arm32.tgz"
    if [ -z "$SPY_URL" ]; then
        echo "no spyserver build for $(uname -m), skipped"
    else
        TMP="$(mktemp -d)"
        curl -fsSL -o "$TMP/spyserver.tgz" "$SPY_URL"
        tar -xzf "$TMP/spyserver.tgz" -C "$TMP"
        BIN="$(find "$TMP" -type f -name spyserver | head -1)"
        [ -n "$BIN" ] || { echo "spyserver not found in $SPY_URL"; exit 1; }
        mkdir -p "$SPY_DIR"
        install -m 755 "$BIN" "$SPY_DIR/spyserver"
        CONF="$(find "$TMP" -type f -name spyserver.config | head -1)"
        [ -n "$CONF" ] && install -m 644 "$CONF" "$SPY_DIR/spyserver.config.dist"
        # the template of the per-dongle configs (gain, FFT ...); our lines (port, serial, rate) are added to it
        if [ ! -f /etc/rtltcp/spyserver.template ] && [ -n "$CONF" ]; then
            install -m 644 -o rtltcp -g rtltcp "$CONF" /etc/rtltcp/spyserver.template
        fi
        rm -rf "$TMP"
        echo "spyserver installed: $SPY_DIR/spyserver (from $SPY_URL)"
        systemctl restart rtltcp-manager
    fi
fi

cleanup_swap

step "5/5 check"
sleep 6
# LAN addresses only (no docker bridges, no link-local)
IP="$(hostname -I | tr ' ' '\n' | grep -vE '^(172\.1[7-9]\.|169\.254\.|$)' | head -1)"
echo "Dongles on USB:"
lsusb | grep -iE 'rtl|0bda:283|realtek' || echo "  (none connected now; they start by themselves when plugged in)"
echo
echo "Served dongles (http://$IP:1233/dongles.json):"
python3 - "$IP" <<'EOF' || true
import json, sys, urllib.request
d = json.load(urllib.request.urlopen(f"http://127.0.0.1:1233/dongles.json", timeout=3))
for x in d["dongles"]:
    state = "running" if x.get("running") else x.get("error", "starting")
    print(f"  {x['serial'] or '?':16} {x.get('product',''):24} {x.get('server','rtl_tcp'):9} {sys.argv[1]}:{x.get('port','-')}  {state}")
if not d["dongles"]:
    print("  none")
EOF
echo
echo "Done. Log: journalctl -u rtltcp-manager -f   Ports: /etc/rtltcp/ports.conf"
echo "Tools: $PREFIX/bin (rtl_test, rtl_eeprom ...); stop the service before using them on a served dongle"
if [ -s /sys/firmware/devicetree/base/model ] && grep -q "Raspberry" /sys/firmware/devicetree/base/model 2>/dev/null; then
    echo "Tip: use a good 5 V / 1 A+ supply or a powered USB hub (Pi 1 USB ports give only ~140 mA each on some boards);"
    echo "     check: vcgencmd get_throttled"
    echo "Tip: in RADIMCOM keep the sample rate of this dongle at about 1.0-1.4 MS/s or less; the Pi 1 CPU and its"
    echo "     shared USB / Ethernet chip lose samples above that. Wired Ethernet recommended."
fi

if [ "$(grep '^SYSUPDATE=' /etc/rtltcp/rtltcp.conf | cut -d= -f2 | cut -c1)" = "1" ]; then
    echo
    echo "System updates are on. Key (header X-Rtltcp-Key): $(cat /etc/rtltcp/syskey)"
    echo "RADIMCOM has no page for it yet: use it as the header X-Rtltcp-Key of POST /sys/... (enable_sysupdate.sh)."
fi
