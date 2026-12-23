#!/bin/sh
# -> /etc/letsencrypt/renewal-hooks/deploy/radimcom-community (mode 755)
# certbot runs it after every renewal. Any certificate: nginx is reloaded. The one of the community: it is also copied for
# the broker, which is reloaded (no restart, clients stay connected).
set -e
NAME=radimcom.iotsensor.link
if [ "${RENEWED_LINEAGE##*/}" = "$NAME" ]; then
  D=/etc/mosquitto-community/certs
  install -o root -g mosquitto-community -m 640 "$RENEWED_LINEAGE/privkey.pem" "$D/privkey.pem"
  install -o root -g mosquitto-community -m 640 "$RENEWED_LINEAGE/fullchain.pem" "$D/fullchain.pem"
  systemctl reload mosquitto-community
fi
systemctl reload nginx
