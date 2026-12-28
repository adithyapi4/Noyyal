# 1. Initial deployment (server side)

Target: a Debian server on your home LAN with Tailscale installed and signed in. Commands use `sudo`.
It takes about 30 minutes. Do the steps in order. **Replace anything in `<angle brackets>`.**

What you end up with: Mosquitto (the broker) and the Noyyal backend running as services, the API
published on the internet through Tailscale Funnel, and one admin account.

## 0. Before you start

**This server must be one you can restart Mosquitto on.** If it also runs other services (FreePBX, for example), check their firewall and ports before step 3 and 3b: the broker's LAN listener and the firewall rules below can clash with them (docs/03, "Other services on the same computer").

* The server has a fixed LAN address (set a DHCP reservation in your router). Controllers connect to it. Write it down: `<SERVER-LAN-IP>`.
* These ports are free: `8765` (backend, local only), `1883` (broker, local only), `8883` (broker, LAN).
  Check with `sudo ss -ltnp | grep -E ':(8765|1883|8883)\b'`, which should print nothing.
* Tailscale works: `tailscale status`.
* Copy the `Noyyal/Backend` folder to the server (for example `scp -r Backend you@server:~/`). The commands below assume you are inside that folder.

## 1. Install packages

```bash
sudo apt update
sudo apt install -y mosquitto mosquitto-clients python3-venv python3-pip openssl sqlite3 sudo
```

## 2. Create the service user and install the backend

```bash
sudo useradd --system --home /var/lib/garden --create-home --shell /usr/sbin/nologin garden
sudo chmod 700 /var/lib/garden          # the database lives here: private to the service user
sudo mkdir -p /opt/garden-backend /etc/garden
sudo cp -r ./* /opt/garden-backend/
sudo python3 -m venv /opt/garden-backend/venv
sudo /opt/garden-backend/venv/bin/pip install --upgrade pip
sudo /opt/garden-backend/venv/bin/pip install -r /opt/garden-backend/requirements.txt
sudo chown -R root:root /opt/garden-backend
```

The `chown` line stops the service from being able to change its own code.

**Be honest about this first install:** the line above downloads whatever the package index serves right now, without hashes, and the lock below is then built from what was downloaded. So the first lock is *trust on first use*: it protects every later install and update, not this one. For more, build the lock once on a clean computer you trust (same Python version and platform) and copy `requirements.lock` to the server before installing, so that even the first install is checked.

**Do not skip this step.** Pin every dependency by hash, so a tampered or substituted package is refused (hashes depend on your Python and platform, so they cannot ship with the zip):

```bash
sudo /opt/garden-backend/deploy/garden-make-lock          # writes /opt/garden-backend/requirements.lock
sudo /opt/garden-backend/venv/bin/pip install --require-hashes -r /opt/garden-backend/requirements.lock
```

From now on, installs and updates use the lock: `pip install --require-hashes -r requirements.lock` (docs/03 does the same). `pip`, `pip-audit` and `httpx` in the commands here are installed unpinned, as root, into the same environment; they are tools for the checks and are not used by the service. If you want to be strict, install them only when you run the checks and remove them afterwards (`pip uninstall httpx pip-audit`).

**Firmware signature check on the server (recommended):** put the *public* signing key on the server (it is not secret, docs/07) and name it in `/etc/garden/backend.env` or your shell: `GARDEN_SIGN_PUBKEY=/etc/garden/public.key`. `noyyal-admin flash` then refuses an image signed with the wrong key before the upload starts. Without it the mistake shows only at the end of the upload, which uses up the controller's single update window; it then has to restart before the next try (the `restarting` answer).

Check the libraries for known problems: `sudo /opt/garden-backend/venv/bin/pip install pip-audit && sudo /opt/garden-backend/venv/bin/pip-audit -r /opt/garden-backend/requirements.lock`.

Run the tests. They should end with `OK`. (The test client (`httpx`, or `httpx2` if the pinned Starlette asks for that: the warning in the test output names it) is only needed for `test_api.py`, which tests the whole sign-in and settings API against a temporary database;
without it those tests are skipped and the output says `skipped=19`. With the pinned versions they all pass. If one fails, keep the whole output and do not start the service until you know why.)

```bash
cd /opt/garden-backend && sudo ./venv/bin/pip install httpx && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
```

Install the helper commands:

```bash
sudo install -m 755 deploy/noyyal-admin       /usr/local/bin/noyyal-admin
sudo install -m 755 deploy/garden-make-cert   /usr/local/sbin/garden-make-cert
sudo install -m 755 deploy/garden-broker-user /usr/local/sbin/garden-broker-user
```

## 3. Broker: encryption key, users, permissions

**3a. Create the broker's TLS key.** It prints the file the firmware needs (`server_key.h`):

```bash
sudo garden-make-cert
```

Copy `Firmware/garden_valve/server_key.example.h` to `server_key.h` (same folder, on your PC) and put the text between the two dashed lines in the copy
(the sketch stops with "server_key.h is missing" until the copy exists, and a new zip can never overwrite your real file). What this key is and how to keep it safe: `docs/07-Keys-and-Secrets.md`.

**3b. Broker configuration and permissions:**

```bash
sudo cp deploy/mosquitto-garden.conf /etc/mosquitto/conf.d/garden.conf
sudo cp deploy/mosquitto-acl         /etc/mosquitto/acl
sudo cp deploy/mosquitto-acl-backend /etc/mosquitto/acl-backend
```

The controllers' port (8883) should answer on your **LAN card only**, not on every network the server has (Tailscale, for example).
Find the card that your LAN uses and switch that setting on:

```bash
LAN_IF=$(ip -o -4 route show to default | awk '{print $5}' | head -1); echo "LAN card: $LAN_IF"     # e.g. eth0 or enp3s0
ip -br a show "$LAN_IF"                                  # check: this card has your LAN address (192.168.x.x or 10.x.x.x)
sudo sed -i "s/^# bind_interface eth0$/bind_interface $LAN_IF/" /etc/mosquitto/conf.d/garden.conf
grep -n bind_interface /etc/mosquitto/conf.d/garden.conf   # must show the line without a leading '#'
# after Mosquitto has been (re)started in step 3e: sudo ss -ltnp | grep 8883   # must show <LAN address>:8883, never *:8883 or 0.0.0.0:8883
```

If that card does not come up before Mosquitto starts after a reboot, Mosquitto exits with "Interface ... does not
support IPv4 configuration" and, without the next step, stays down for good (the controllers keep watering from their
stored schedules but nothing reaches the app). **Install this small drop-in now** (it waits for the network and keeps
retrying every 5 s):

```bash
sudo mkdir -p /etc/systemd/system/mosquitto.service.d
sudo cp /opt/garden-backend/deploy/mosquitto-wait-for-network.conf /etc/systemd/system/mosquitto.service.d/wait-for-network.conf
sudo systemctl daemon-reload && sudo systemctl restart mosquitto
systemctl show mosquitto -p Restart -p RestartUSec      # expect Restart=on-failure and RestartUSec=5s
```

If Mosquitto still does not start, check `sudo journalctl -u mosquitto -n 20` and `sudo tail -5 /var/log/mosquitto/mosquitto.log`.
Servers with a fixed LAN address can use `listener 8883 <that address>` instead.

The two ports have separate logins (`per_listener_settings true`): `backend` exists only in `passwd-backend` for port 1883, the controllers only in `passwd` for port 8883. If Mosquitto will not start with an empty `passwd`, check `sudo journalctl -u mosquitto -n 20`; it should simply have no users until you add a system.

The configuration also has `socket_domain ipv4` (the port answers on IPv4 only, so a global IPv6 address of the same card does not expose it) and `max_connections 32`.
If Mosquitto refuses to start and the log names one of these options, check `man mosquitto.conf` for your version. **Test from outside** that the port is not reachable:
from a phone on mobile data (or any network that is not your LAN) try your public IPv6 address if you have one (`ip -6 -br a show "$LAN_IF"`), e.g.
`nc -vz -w 5 <that IPv6 address> 8883` must time out or be refused. Optionally also allow 8883 only from your LAN in your firewall (`nft`/`ufw`); this server also runs FreePBX, so check its existing firewall first.

**3c. The backend's own broker login.** Make a long random password, note it (you need it in step 4), then create the login:

```bash
openssl rand -hex 24                                    # copy the output: this is <BACKEND-MQTT-PASSWORD>
sudo mosquitto_passwd -c /etc/mosquitto/passwd-backend backend   # paste that password twice
sudo touch /etc/mosquitto/passwd                        # the controllers' logins: empty until you add a system
sudo chown mosquitto:mosquitto /etc/mosquitto/passwd /etc/mosquitto/passwd-backend /etc/mosquitto/acl /etc/mosquitto/acl-backend
sudo chmod 640 /etc/mosquitto/passwd /etc/mosquitto/passwd-backend /etc/mosquitto/acl /etc/mosquitto/acl-backend
sudo systemctl restart mosquitto
sudo systemctl status mosquitto --no-pager | head -5
sudo ss -ltnp | grep mosquitto                          # expect 127.0.0.1:1883 and <your LAN address>:8883 (not *:8883)
```

Each controller gets its own login later, automatically, when you add a system in the app.

**3d. Let the backend add and remove controller logins, and nothing else:**

```bash
ID='g[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'     # a system id: "g" and 8 hex digits, nothing else
H=/usr/local/sbin/garden-broker-user
echo "garden ALL=(root) NOPASSWD: $H add $ID, $H set $ID, $H del $ID" | sudo tee /etc/sudoers.d/garden-backend
sudo chmod 440 /etc/sudoers.d/garden-backend && sudo visudo -c
```

## 4. Secrets file

Run these commands. The first asks for your backend password (paste it, nothing is shown), so it never lands in your shell history:

```bash
read -rsp 'Backend MQTT password: ' MQTTPW; echo
printf 'GARDEN_JWT_SECRET=%s\nGARDEN_MQTT_PASS=%s\n' "$(openssl rand -hex 32)" "$MQTTPW" | sudo tee /etc/garden/backend.env >/dev/null; unset MQTTPW
sudo chown root:garden /etc/garden/backend.env && sudo chmod 640 /etc/garden/backend.env
```

Optional lines you can add now or later with `sudo nano /etc/garden/backend.env` (one `NAME=value` per line, no quotes needed):

| Line | Meaning |
|---|---|
| `GARDEN_FCM_CREDENTIALS=/etc/garden/fcm-service-account.json` | Turns on watering notifications (docs/02 and docs/07) |
| `GARDEN_IP_BLOCK_HOURS=24` | How long a blocked address stays blocked (default 24). `0` keeps it blocked until you unblock it |
| `GARDEN_IP_FAIL_MAX=5` | Wrong passwords from one address before it is blocked (an IPv6 address counts as its whole /64) |
| `GARDEN_AUDIT_DAYS=400` | How long the activity log is kept |
| `GARDEN_AUDIT_MAX_ROWS=200000` | Hard limit on activity log lines, whatever their age (the oldest go first) |
| `GARDEN_LOGIN_FLOOD_MAX=60` and `GARDEN_LOGIN_FLOOD_MINUTES=10` | Sign-in flood brake: more than 60 failed sign-ins in 10 minutes, from anyone, limits sign-in for 10 minutes (docs/03) |
| `GARDEN_DEBUG_DOCS=1` | Leave this unset. It would publish interactive API pages |

## 5. Start the backend and create the admin

```bash
sudo cp deploy/garden-backend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now garden-backend
sudo journalctl -u garden-backend -n 20 --no-pager      # look for "MQTT connected"
grep NoNewPrivs /proc/$(systemctl show -p MainPID --value garden-backend)/status   # must say 0, or adding a system fails (docs/03)
curl -s http://127.0.0.1:8765/api/health                # {"ok":true,"mqtt":true,"version":"1.0.56","logins_without_address":0}   (the details are shown only when asked from the server itself)

noyyal-admin create-user <your-name> --admin            # asks for a password (at least 12 characters, not a common one, not containing the user name)
```

`"mqtt":false` means the backend cannot reach the broker. Check `GARDEN_MQTT_PASS` and `sudo journalctl -u mosquitto -n 30`.

## 6. Publish to the internet (Tailscale Funnel)

Funnel only accepts ports 443, 8443 and 10000. Noyyal uses **8443**. If something else on this server already uses 8443 (the command will say so),
use 10000 instead, everywhere this guide says 8443 (and in the app's server address).

```bash
tailscale serve status ; tailscale funnel status          # see what is already published
sudo tailscale funnel --bg --https=8443 http://127.0.0.1:8765
tailscale funnel status                                   # shows https://<server>.<tailnet>.ts.net:8443 (Funnel on)
```

If it complains, open the Tailscale admin console, enable **HTTPS Certificates** (DNS page), and allow the
`funnel` attribute for this machine (the command prints a link). The public name can take a few minutes to work.

Test **from a phone on mobile data** (Wi-Fi off):

* `https://<server>.<tailnet>.ts.net:8443/api/health` shows `{"ok":true}` (nothing else: the version and broker status are not public).
* The address check needs a sign-in (create your admin user first, step 5). Get a token and ask:
  ```bash
  BASE=https://<server>.<tailnet>.ts.net:8443
  read -rsp 'Admin password: ' PW; echo
  TOKEN=$(PW="$PW" python3 -c 'import json,os;print(json.dumps({"username":"<admin>","password":os.environ["PW"]}))' | curl -s $BASE/api/login -H 'content-type: application/json' -d @- | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])'); unset PW
  curl -s $BASE/api/ip -H "authorization: Bearer $TOKEN"        # your phone's address and "ip_rules_active":true
  ```
  Then repeat the last call with `-H 'X-Forwarded-For: 1.2.3.4'` added: it must still show YOUR address, not 1.2.3.4 (if it shows 1.2.3.4, the proxy passes a client-supplied header through and address blocking could be dodged: stop, and fix the proxy setup before going on).
  Then once more with `-H 'X-Forwarded-For: garbage'`: it must again show YOUR address. If it shows `"ip":"invalid-address"`, the proxy passed the header through without adding the real address: requests like that now share one bucket (still blocked after 5 wrong passwords), but address blocking cannot tell your phones apart, so fix the proxy setup.
  If it shows `"ip":null`, blocking by address cannot work (the per-account lockout still does). See docs/03, "IP blocking".
* A forged forwarding header must not hide you: the same call with `-H 'X-Forwarded-For: 1.2.3.4'` must still show your real
  address, not `1.2.3.4`. **This is a pass/fail step: do it right after the first deployment.** If it shows the forged address, someone could
  dodge blocks or get your own address blocked: stop, and fix the proxy setup before going on. Afterwards run `curl -s http://127.0.0.1:8765/api/health` on the server:
  `logins_without_address` must stay `0` (anything else means sign-ins reach the backend without a client address, so per-address limits are not
  applying; the activity log also gets a "sign-in(s) arrived without a client address" line).

To stop publishing: `sudo tailscale funnel --https=8443 off`.

## 7. First system and first controller

1. Install the app (docs/02) and sign in with the admin account. Server field: `https://<server>.<tailnet>.ts.net:8443`.
2. Admin screen, Systems tab, add a system. The app shows a **System ID and password once**. Copy them.
3. Flash the controller, then enter those two values and the server's LAN IP on its setup page (docs/06).
4. The system shows **Online** in the app within a few seconds.

## 8. After the first successful run

* Make a backup (docs/03, "Backups") and store a safe copy of `/etc/mosquitto/certs/garden.key` (docs/07).
* Run the checklist in docs/08.
