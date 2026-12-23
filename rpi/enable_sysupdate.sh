#!/bin/bash
# Sets up the system updates (CHECK / UPGRADE of this computer, POST /sys/... of the manager) on a Pi that runs rtltcp-manager 2.0+:
#   sudo bash enable_sysupdate.sh          shows what it would do, changes nothing
#   sudo bash enable_sysupdate.sh on       installs the helper, the sudoers rule and the key, SYSUPDATE=1
#   sudo bash enable_sysupdate.sh install  the same, but leaves SYSUPDATE as it is (0 when not set)
#   sudo bash enable_sysupdate.sh off      SYSUPDATE=0 and the sudoers rule for the helper is removed (the files stay)
#   sudo bash enable_sysupdate.sh newkey   a new key (the old one stops working)
# Running it again is safe: it installs the current helper and keeps the key (unless newkey).
# The helper /usr/local/sbin/rtltcp-sys is owned by root (the service user cannot change it) and knows fixed actions
# only. The key /etc/rtltcp/syskey is the header X-Rtltcp-Key of POST /sys/...; RADIMCOM has no page for it yet.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
MODE="${1:-show}"
CONF=/etc/rtltcp/rtltcp.conf
KEYF=/etc/rtltcp/syskey
HELPER=/usr/local/sbin/rtltcp-sys
case "$MODE" in show|on|off|install|newkey) ;; *) echo "usage: sudo bash $0 [on|off|install|newkey]"; exit 1 ;; esac
[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo bash $0 $MODE"; exit 1; }
id rtltcp >/dev/null 2>&1 || { echo "no user rtltcp: install rtltcp-manager first (install_rtltcp.sh)"; exit 1; }
[ -f "$HERE/rtltcp-sys" ] || { echo "rtltcp-sys not found next to this script"; exit 1; }

if [ "$MODE" = "show" ]; then
    echo "Would install $HELPER (root:root 755) from $HERE/rtltcp-sys"
    echo "Would write /etc/sudoers.d/rtltcp: reboot, poweroff and '$HELPER check|upgrade|recover|install-adsb|remove-adsb|install-rtl433|remove-rtl433' for the user rtltcp"
    echo "Would create the key $KEYF (rtltcp only) if missing, and add SYSUPDATE to $CONF"
    echo "Run again with 'on' to do it and allow the updates, 'install' to do it with SYSUPDATE left off."
    exit 0
fi
if [ "$MODE" != "off" ]; then
    install -m 755 -o root -g root "$HERE/rtltcp-sys" "$HELPER"
    tmp=$(mktemp)
    printf 'rtltcp ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff, %s check, %s upgrade, %s recover, %s install-adsb, %s remove-adsb, %s install-rtl433, %s remove-rtl433\n' \
        "$HELPER" "$HELPER" "$HELPER" "$HELPER" "$HELPER" "$HELPER" "$HELPER" > "$tmp"
    if visudo -cf "$tmp" >/dev/null; then
        install -m 440 -o root -g root "$tmp" /etc/sudoers.d/rtltcp
    else
        echo "sudoers rule invalid, not installed"; rm -f "$tmp"; exit 1
    fi
    rm -f "$tmp"
    mkdir -p /etc/rtltcp
    if [ ! -s "$KEYF" ] || [ "$MODE" = "newkey" ]; then
        head -c 18 /dev/urandom | base64 | tr -d '/+=\n' | head -c 20 > "$KEYF"
    fi
    chown rtltcp:rtltcp "$KEYF"; chmod 600 "$KEYF"
else
    # off also takes the root helper away from the service user (a manager replaced through POST /update cannot use it)
    if [ -f /etc/sudoers.d/rtltcp ]; then
        tmp=$(mktemp)
        printf 'rtltcp ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff\n' > "$tmp"
        if visudo -cf "$tmp" >/dev/null; then
            install -m 440 -o root -g root "$tmp" /etc/sudoers.d/rtltcp
        else
            echo "sudoers rule invalid, not changed"
        fi
        rm -f "$tmp"
    fi
fi
touch "$CONF"
grep -q '^SYSUPDATE=' "$CONF" || echo 'SYSUPDATE=0             # RADIMCOM may check for system updates (key in syskey); 1 = yes' >> "$CONF"
case "$MODE" in
on)  sed -i 's/^SYSUPDATE=[01]/SYSUPDATE=1/' "$CONF" ;;
off) sed -i 's/^SYSUPDATE=[01]/SYSUPDATE=0/' "$CONF" ;;
esac
chown rtltcp:rtltcp "$CONF"
systemctl restart rtltcp-manager 2>/dev/null || true
echo "SYSUPDATE: $(grep '^SYSUPDATE=' "$CONF" | cut -d= -f2 | cut -c1)"
[ "$MODE" = "off" ] || echo "Key (header X-Rtltcp-Key of POST /sys/...): $(cat "$KEYF")"
