# RADIMCOM community server

The MQTT broker, the registration API and the admin pages of the RADIMCOM community (protocol:
[docs/community.md](../docs/community.md)). These files are for the server only; they are not part of the installation
package. No password, key or certificate belongs in this folder.

| Service | What it does | Address |
|---|---|---|
| `mosquitto-community` | MQTT broker | `radimcom.iotsensor.link:8883` (TLS) |
| `community-server` | registration API, admin pages | `https://radimcom.iotsensor.link/api/v1/`, `/admin/` (nginx → `127.0.0.1:8020`) |
| `community-server` | relay for shared VFOs | `https://radimcom.iotsensor.link/relay/v1/` (nginx → `127.0.0.1:8021`) |

## Admin

The first admin is made on the server; the command prints the password and the TOTP secret for an authenticator app:

```
sudo community-admin add-admin <name>            # also gives a new login to an admin who lost it
sudo community-admin list
sudo community-admin approve <userid>            # prints the key for the user
sudo community-admin block|unblock|delete <userid>
sudo community-admin vip|unvip <userid>          # may listen through the relay
```

Everything else is in the admin pages. Without `[mail]` in `/etc/community-server/config.ini` no e-mail is sent: the admin sees the
key once and sends it. After a change of the configuration: `sudo systemctl restart community-server`.

The page **MQTT** is for debugging: it lists the topics that exist on the broker (search by a part of the name); a click shows the
last 50 messages of a topic, JSON indented, and LIVE refreshes the page every 3 seconds. A click on a part of the topic, or a filter
with `+` and `#`, shows more topics together. It also shows the commands (`cmd`) of the members and the
answers for shared VFOs (`ans`, with the address of the owner). The server reads the messages only
while the page is in use and for 5 minutes after; they stay in memory (at most 16 MB) and are never saved. A topic without a stored
message appears with its first message after the page was opened.

The text of the terms (`terms.txt`) is a draft.

## Registration API

JSON over HTTPS; an error is `{"error": "…"}` with the HTTP code. `userid` is `<nick>-<4 digits>`, `install_id` a UUID.

| Request | Body → answer |
|---|---|
| `GET /api/v1/info` | → `version`, `mqtt {host, port, tls}`, `decoders`, `terms` |
| `POST /api/v1/register` | `userid, nick, grid6, install_id, email, terms: true`, optional `callsign, note, sw` → 202 `PENDING`; 409 = taken |
| `GET /api/v1/register/<userid>?install_id=` | → `status`, `key_issued`, `reason` (rejected), `reset` (asked for a new key) |
| `POST /api/v1/activate` | `userid, install_id, key` → `mqtt {host, port, tls, user, password}`, `api_token`; 403 wrong key, 410 expired, 429 too many attempts |
| `POST /api/v1/me/reset` | `userid, install_id` → 202: asks the admin for a new key (lost login, new computer) |
| `GET`, `PATCH`, `DELETE /api/v1/me` | own account; PATCH: `email, note, callsign` |
| `POST /api/v1/me/password` | → `mqtt` with a new password; the old login is disconnected |
| `POST /api/v1/me/portcheck` | `ports` (at most 8 numbers) → `ip`, `ports {"5555": true}`, `relay` (is the relay on): the server opens a TCP connection back, only to the address the request came from; 60 an hour |
| `POST /api/v1/me/relay` | `vfo` (`<host>/<vfo>`), `listener` (userid) → `id` of the relay session; 403 = the listener is not a VIP, 429 = the data of this month is used up |

The `me` requests (not `reset`) need `Authorization: Bearer <api_token>`. Limits for one address and hour: 5 registrations, 5 resets,
20 activations, 120 status requests. The key has 8 characters, is valid for 7 days, for one use and 5 attempts. Keys, passwords and
tokens are stored only as hashes.

## Relay

`community_relay.py` joins an owner who cannot forward a port with a listener. It needs no port of its own: both come through nginx on 443.
Only a **VIP** may listen through it (the admin: the VIP key on the page of the user, lit = is a VIP; off for everybody at first); any active member may share.
Taking the VIP away, BLOCK and the limits cut a running connection within 30 s. The section `[relay]` of `config.ini` has the limits: the rate of
one listener, GB of a calendar month of one VIP and of all together (Amazon charges for the data sent), the listeners at once. An empty
`listen` switches the relay off. The samples are neither read nor stored; the bytes are counted in the table `relay_usage` and shown on
the pages of the user and RELAY, which also lists who listens to whom now (from memory, refreshed every 5 s). A restart of `community-server` ends the connections; RADIMCOM connects again within about a minute.

# The broker

The broker is a **separate Mosquitto instance** (`mosquitto-community`) with its own system user, configuration, data and
log. Another Mosquitto on the same machine is not touched.

| | |
|---|---|
| Users | `radimcom.iotsensor.link:8883`, TLS 1.2 or newer, one account per userid, no anonymous access |
| Administration | `127.0.0.1:1884`, only on the server |
| Configuration | `/etc/mosquitto-community/` |
| Accounts, ACLs, retained messages | `/var/lib/mosquitto-community/` (back this folder up) |
| Log | `/var/log/mosquitto-community/mosquitto.log` |

## Rights

`community-server` makes and removes the accounts. `sudo -H community_account.py list | setup` works on the broker alone; `setup`
applies the rights from `community_account.py` again, also those of the existing accounts, clears the retained messages of the
topics used until December 2026, and disconnects every member for a moment (Dynamic Security does that when a role changes). It
also switches all decoders on. Run it after every change of the topics.

`<device>` = `radimcom/v1/community/<userid>/device/<host>`: `<host>` is `radimcom` (or the name the user gave the PC) or `Pi-…`.

| Topic | Write | Read |
|---|---|---|
| `<device>/status` (`online` / `offline`, the last will), `<device>/station-state`, `<device>/spot` | only the owner | all members |
| `<device>/dec/<decoder>`: `ft8 packet acars vdl2 hfdl adsb ais sonde ism` | only the owner | all members |
| `<device>/cmd/<command>` (commands for a Raspberry Pi) | only the owner | only the owner |
| `<device>/vfo/<vfo>/req/<userid>` (asks for a shared VFO) | only the member `<userid>` | only the owner of the device |
| `<device>/vfo/<vfo>/ans/<userid>` (the address and a code) | only the owner | only the member `<userid>` |
| `radimcom/v1/community/sys/announce` | admin | all members |

Everything else is refused, also a subscription to `radimcom/v1/community/#` or `…/device/+/#`, which would show the commands:
subscribe to the topics one by one, e.g. `radimcom/v1/community/+/device/+/status`. `radimcom/v1/local/` belongs to the broker at
home and has no rights here.

## Notes for clients

- A message has at most 64 kB; check the size before sending.
- With `paho-mqtt` use MQTT 3.1.1. With MQTT 5, Mosquitto 2.0.11 answers a message that is too big with a code that paho
  2.1.0 does not know, and its network thread ends.
- The client id must be unique on the broker: a second connection with the same id disconnects the first one.
- With MQTT 3.1.1 a refused message is dropped without an error.

# Installation (Ubuntu 22.04, Mosquitto 2.0.11)

On a machine with other services set `NEEDRESTART_SUSPEND=1` for `apt`, so that it does not restart them.

## Broker

1. `apt install mosquitto mosquitto-clients certbot`, then `adduser --system --group --no-create-home mosquitto-community`.
2. Folders: `/etc/mosquitto-community` and `certs` in it (root:mosquitto-community, 750), `/var/lib/mosquitto-community`
   (mosquitto-community, 700).
3. Files from `mosquitto/`:

   | File | To |
   |---|---|
   | `mosquitto.conf` | `/etc/mosquitto-community/` (640, group mosquitto-community) |
   | `mosquitto-community.service` | `/etc/systemd/system/` |
   | `logrotate` | `/etc/logrotate.d/mosquitto-community` |
   | `certbot-deploy-hook.sh` | `/etc/letsencrypt/renewal-hooks/deploy/radimcom-community` (755) |

4. Certificate: port 80 must be open to the whole internet, also for the renewals. In the port 80 server of nginx:

   ```
   location ^~ /.well-known/acme-challenge/ { root /var/www/acme; default_type text/plain; }
   location / { return 301 https://$host$request_uri; }
   ```

   ```
   certbot certonly --webroot -w /var/www/acme -d radimcom.iotsensor.link --cert-name radimcom.iotsensor.link
   ```

   Copy `fullchain.pem` and `privkey.pem` to `/etc/mosquitto-community/certs/` (root:mosquitto-community, 640). After a
   renewal the hook does it and reloads the broker; the clients stay connected.
5. Admin account, as root with `umask 077`: `mosquitto_ctrl dynsec init
   /var/lib/mosquitto-community/dynamic-security.json admin <random password>`, give the file to `mosquitto-community`, and
   write `/root/.config/mosquitto_rr` with the lines `-h 127.0.0.1`, `-p 1884`, `-u admin`, `-P <password>`.
6. `systemctl enable --now mosquitto-community`; then, as root with `HOME=/root`, `python3 community_account.py setup`
   makes the roles.
7. Open TCP 8883 in the firewall. Never open 1884.

## API and admin pages

1. `apt install python3.10-venv`, `adduser --system --group --no-create-home community-server`.
2. `community_*.py`, `terms.txt`, `templates/`, `static/` to `/opt/community-server/`, and there
   `python3 -m venv venv && venv/bin/pip install -r requirements.txt`. Link `community_account.py` to `/usr/local/sbin/`.
3. From `deploy/`: `config.ini` to `/etc/community-server/` (640, root:community-server), `community-server.service` to
   `/etc/systemd/system/`, `community-admin.sh` to `/usr/local/sbin/community-admin` (755).
4. A login on the broker: create the client `community-server` with the roles `admin` and `community-admin` and a random
   password, and write `/etc/community-server/broker_login` (640, root:community-server) with `-u community-server` and
   `-P <password>`.
5. `nginx-site.conf` to `/etc/nginx/snippets/radimcom-community.conf`, included as the last server of `http { }`; `nginx -t`,
   reload.
6. `systemctl enable --now community-server`, then make the first admin.

# Cost

Relay: about 1 % of one core for each listener (measured on a PC, without nginx and TLS), 0.9 Mbit/s for SSB, 1.5 for NFM, at most 2.7.

Measured on the server without members: broker 2.6 MB of memory, API and admin pages 27 MB. Each service is limited to 256 MB.
The page MQTT costs nothing while nobody uses it; in use 0.9 % of one core at 100 messages a second (measured on a PC).
