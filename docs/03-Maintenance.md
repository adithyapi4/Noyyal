# 3. Maintenance commands

All on the server. `noyyal-admin` is the shortcut installed in the deployment guide
(it runs `manage.py` as the `garden` service user). `noyyal-admin --help` lists everything.

## Everyday checks

```bash
sudo systemctl status garden-backend mosquitto --no-pager     # both should say active (running)
curl -s http://127.0.0.1:8765/api/health                      # {"ok":true,"mqtt":true,"version":"1.0.0"}
sudo journalctl -u garden-backend -f                          # live backend log (Ctrl+C to stop)
sudo journalctl -u garden-backend --since "1 hour ago" --no-pager
sudo journalctl -u mosquitto -n 50 --no-pager
tailscale funnel status                                       # is it published?
```

Start, stop, restart: `sudo systemctl start|stop|restart garden-backend` (or `mosquitto`).
Restarting the backend is safe: controllers keep their schedules and keep working.
Restarting Mosquitto drops the controllers for a few seconds; they reconnect by themselves.

## Users and access

```bash
noyyal-admin list                                  # users, who sees which system, and all systems
noyyal-admin create-user alice                     # a regular user (asks for a password, min 10 characters)
noyyal-admin create-user bob --admin               # another admin
noyyal-admin set-password alice                    # reset a forgotten password
noyyal-admin promote alice | demote alice | delete-user alice
noyyal-admin grant alice g1234abcd                 # let alice see that system
noyyal-admin revoke alice g1234abcd
```

Admins can do all of this in the app too (Admin screen). The command line is for the first admin and for emergencies.
Deleting a user also removes their sign-ins, notification settings and phone tokens. Their name stays in old
activity-log lines.

## IP blocking

An address is blocked after 5 wrong passwords (`GARDEN_IP_FAIL_MAX`), permanently unless `GARDEN_IP_BLOCK_HOURS` is set.

```bash
noyyal-admin blocked                  # list blocked addresses
noyyal-admin unblock 203.0.113.7      # free one address
noyyal-admin unblock all
```

If you block yourself, use the command above from the server. To check that blocking works at all, open
`https://<server>.<tailnet>.ts.net:10000/api/ip` from a phone on mobile data: you must see your own address.
If it shows `"ip":null`, the Funnel proxy is not passing the caller's address; blocking by address is then inactive
(the per-account lockout, 5 wrong passwords = 15 minutes, still works). Never "fix" this by trusting a header from the internet.

## Activity log

```bash
noyyal-admin audit                    # newest 50 entries
noyyal-admin audit -n 200 --device g1234abcd
noyyal-admin audit-purge --days 90    # delete entries older than 90 days
noyyal-admin audit-purge --days 0     # delete everything
```

The same list is in the app: Admin, Activity. Entries older than `GARDEN_AUDIT_DAYS` (400) are removed when the backend starts.

## Backups

What matters, and where it is:

| What | Where | Why |
|---|---|---|
| Database (users, systems, schedules, activity log) | `/var/lib/garden/garden.db` | Everything the app shows |
| Secrets file | `/etc/garden/backend.env` | Sign-in signing key, broker password, OTA password |
| Broker logins and rules | `/etc/mosquitto/passwd`, `/etc/mosquitto/acl`, `/etc/mosquitto/conf.d/garden.conf` | Controllers' passwords |
| **Broker TLS key** | `/etc/mosquitto/certs/garden.key` (+ `garden.crt`) | Losing it means re-flashing every controller (docs/07) |
| Push key (if used) | `/etc/garden/fcm-service-account.json` | Notifications |

A consistent copy of the database while the service is running:

```bash
sudo -u garden sqlite3 /var/lib/garden/garden.db ".backup '/var/lib/garden/backup-$(date +%F).db'"
```

A simple full backup into one archive (store it OFF this server, it contains secrets, so keep it private or encrypt it):

```bash
sudo tar czf ~/noyyal-backup-$(date +%F).tar.gz /var/lib/garden/backup-*.db /etc/garden /etc/mosquitto/passwd /etc/mosquitto/acl /etc/mosquitto/conf.d/garden.conf /etc/mosquitto/certs
sudo chown $USER ~/noyyal-backup-*.tar.gz && chmod 600 ~/noyyal-backup-*.tar.gz
```

Restore: install as in docs/01, stop the backend (`sudo systemctl stop garden-backend`), put the files back, make sure
ownership is as in docs/01 (database `garden:garden`, `/etc/garden/backend.env` `root:garden 640`,
`/etc/mosquitto/passwd` `mosquitto:mosquitto 640`), restart `mosquitto` then `garden-backend`.

## Updating the backend to a new version

```bash
# on your PC: copy the new Backend folder to the server, e.g. ~/Backend-new
sudo -u garden sqlite3 /var/lib/garden/garden.db ".backup '/var/lib/garden/backup-before-update.db'"
sudo systemctl stop garden-backend
sudo cp -r ~/Backend-new/* /opt/garden-backend/
sudo /opt/garden-backend/venv/bin/pip install -r /opt/garden-backend/requirements.txt
sudo chown -R root:root /opt/garden-backend
cd /opt/garden-backend && sudo ./venv/bin/python -m unittest 2>&1 | tail -3 ; cd -
sudo systemctl start garden-backend && sudo journalctl -u garden-backend -n 15 --no-pager
```

The database upgrades itself. If something is wrong, stop the service, restore the backup file over
`/var/lib/garden/garden.db`, put the old code back, and start it again.
Controllers are updated separately (docs/05); apps are updated by installing a new APK (docs/02).

## Broker commands

```bash
sudo cut -d: -f1 /etc/mosquitto/passwd                 # every broker login: "backend" plus one per system
PW=$(sudo grep ^GARDEN_MQTT_PASS= /etc/garden/backend.env | cut -d= -f2)
mosquitto_sub -h 127.0.0.1 -p 1883 -u backend -P "$PW" -t 'garden/#' -v          # watch all traffic (Ctrl+C)
mosquitto_sub -h 127.0.0.1 -p 1883 -u backend -P "$PW" -t 'garden/#' -v --retained-only -W 3   # what the broker has stored
sudo ss -ltnp | grep mosquitto                         # listeners: 127.0.0.1:1883 and *:8883
```

### Removing a leftover system by hand

Normally you delete a system in the app, which cleans everything. If one is left over (for example after an
interrupted delete), with `<id>` like `g1234abcd`:

```bash
noyyal-admin list                                       # is it still in the database?
# if yes, delete it in the app (Admin, Systems). If the app cannot, remove it in the database:
sudo -u garden sqlite3 /var/lib/garden/garden.db "PRAGMA foreign_keys=ON; DELETE FROM devices WHERE id='<id>';"
sudo garden-broker-user del <id>                        # removes its broker login (restarts the broker)
PW=$(sudo grep ^GARDEN_MQTT_PASS= /etc/garden/backend.env | cut -d= -f2)
for t in config state online ack cmd; do
  mosquitto_pub -h 127.0.0.1 -p 1883 -u backend -P "$PW" -t "garden/<id>/$t" -r -n
done                                                    # clears anything retained
sudo systemctl restart garden-backend                   # forget it in memory
```

The activity log keeps a line saying it existed (name only). `noyyal-admin audit-purge` removes log lines if you want that too.

## Time

Schedules need the **controller's** clock, which it gets from internet time servers at power-on. The server's clock matters
for command expiry (30 s): keep it synchronised: `timedatectl` should say `System clock synchronized: yes`.

## Tailscale Funnel

```bash
tailscale funnel status
sudo tailscale funnel --bg --https=10000 http://127.0.0.1:8765     # turn on
sudo tailscale funnel --https=10000 off                            # turn off
```

If Funnel stops working after a Tailscale update or reboot, run the first command and, if needed, the "turn on" line again.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| App cannot sign in, "secure connection failed" | Funnel off or wrong address: check `tailscale funnel status` and `/api/health` from a phone on mobile data |
| "This address is blocked" | `noyyal-admin unblock <ip>` |
| "Too many attempts. Try again in N seconds" | That account is locked for 15 minutes after 5 wrong passwords; wait or `noyyal-admin set-password` |
| System shows Offline | Controller power/Wi-Fi; its serial monitor shows why (docs/06). TLS problem if `server_key.h` does not match the broker's key (`sudo garden-make-cert` reprints it). Wrong ID/password: rotate in the app and re-enter on the controller |
| Start says "No answer from the controller" | Old firmware (no answers), the controller lost its connection, or the server and controller clocks differ by more than 30 s |
| Start refused "clock is not set yet" | The controller has no internet time yet; wait a minute |
| `/api/health` shows `"mqtt":false` | Broker down or `GARDEN_MQTT_PASS` wrong: `sudo journalctl -u mosquitto -n 30` |
| Backend does not start | `sudo journalctl -u garden-backend -n 50`. Common: `GARDEN_JWT_SECRET` missing, or the port 8765 is in use |
| New system never appears online | The helper that adds broker logins failed: check the sudoers line (docs/01, 3d) and `sudo systemctl restart mosquitto` once |
| No notifications | Log should say "Push notifications are on"; check `GARDEN_FCM_CREDENTIALS`, the file's permissions (`root:garden 640`), the Firebase values in the app, and that the user did not switch the system's notifications off |
| Schedules ran at the wrong time | The system's timezone (admin setting). 330 minutes = India. Also check the controller got the time (app shows "clock not set" otherwise) |
| Disk full | `sudo journalctl --vacuum-time=14d`; check `/var/lib/garden` size (the database stays small) |

Do **not** add `NoNewPrivileges=yes` or `ProtectSystem=strict` to the service file: the backend uses `sudo` for the
broker helper, and those settings would break adding and removing systems.
