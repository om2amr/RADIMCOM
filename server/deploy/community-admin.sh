#!/bin/sh
# -> /usr/local/sbin/community-admin (755): sudo community-admin list | approve | block | unblock | delete | vip | unvip <userid> | add-admin <name>
cd /opt/community-server && exec sudo -u community-server env PYTHONDONTWRITEBYTECODE=1 \
  COMMUNITY_LOGIN=/etc/community-server/broker_login venv/bin/python community_server.py admin "$@"
