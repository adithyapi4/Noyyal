# 3. Maintenance commands

All on the server. `noyyal-admin` is the shortcut installed in the deployment guide
(it runs `manage.py` as the `garden` service user). `noyyal-admin --help` lists everything.

## Everyday checks

```bash
sudo systemctl status garden-backend mosquitto --no-pager     # both should say active (running)
curl -s http://127.0.0.1:8765/api/health                      # {"ok":true,"mqtt":true,"version":"1.0.57","logins_without_address":0}
sudo journalctl -u garden-backend -f                          # live backend log (Ctrl+C to stop)
sudo journalctl -u garden-backend --since "1 hour ago" --no-pager
sudo journalctl -u mosquitto -n 50 --no-pager
tailscale funnel status                                       # is it published?
noyyal-admin status g1234abcd                                 # what the broker last heard from one controller (also while the backend is stopped)
```

To be told when something is wrong without looking: `/api/health` answers `"mqtt":true` and `"logins_without_address":0` when asked from the server itself. A non-zero `logins_without_address`
means the sign-in protection is not seeing real client addresses (Funnel header missing), and `"mqtt":false` means the backend lost the broker. Uptime Kuma (already running on this server) can watch that
answer with a keyword monitor for `"mqtt":true` and `"logins_without_address":0`, but it only works if the monitor can reach port 8765 on the host itself (inside Docker that usually means the host's address
or host networking), so check it by stopping the backend once and seeing it alert.

`noyyal-admin status` shows the age of the last report (a live controller reports every 30 s), the firmware, uptime, why it last restarted and **how many times its firmware has
changed the relay since boot**. If the relay clicks while that number stands still, the firmware is not doing it (see Troubleshooting).

Start, stop, restart: `sudo systemctl start|stop|restart garden-backend` (or `mosquitto`).
Restarting the backend is safe: controllers keep their schedules and keep working.
Restarting Mosquitto drops the controllers for a few seconds; they reconnect by themselves.

## Users and access

```bash
noyyal-admin list                                  # users, who sees which system, and all systems
noyyal-admin create-user alice                     # a regular user (asks for a password, min 12 characters, not a common password)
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

An address is blocked after 5 wrong passwords (`GARDEN_IP_FAIL_MAX`) for 24 hours (`GARDEN_IP_BLOCK_HOURS`; `0` = until you unblock it).
Wrong "current password" entries when changing a password count too. An IPv6 address is blocked as its whole /64 network
(`noyyal-admin blocked` shows it as `2001:db8:1:2::/64`; `noyyal-admin unblock` accepts any address inside it).

```bash
noyyal-admin blocked                  # list blocked addresses
noyyal-admin unblock 203.0.113.7      # free one address
noyyal-admin unblock all
```

If you block yourself, use the command above from the server. To check that blocking works at all, open
`https://<server>.<tailnet>.ts.net:8443/api/ip` from a phone on mobile data (it needs a sign-in: send `authorization: Bearer <token>`, see docs/01 step 6): you must see your own address.
If it shows `"ip":null`, the Funnel proxy is not passing the caller's address; blocking by address is then inactive
(the per-account lockout, 5 wrong passwords = 15 minutes, still works). Never "fix" this by trusting a header from the internet.

## Account lockout

Attempts are counted **before** the password is checked, so many requests sent at the same moment cannot win extra tries, and only 4 password checks run at a time.
After 5 wrong passwords for one user name **from one address** that name is locked for that address for 15 minutes ("Too many attempts").
A stranger can therefore lock only their own address out of your name, never you. It behaves the same for names that do not exist,
so the message cannot be used to find out who has an account.

Because the lock is per address, an attacker with many addresses could guess one name more freely, so there is a second brake per name:
after 10 wrong passwords for the same name within 15 minutes (about 960 guesses a day at most; `GARDEN_NAME_FAIL_MAX` changes it), from anywhere, only addresses that signed in during the last 30 days may try
that name until the failures age out (the activity log gets one "Many failed sign-ins for the name ..." line). While that is on, a real user on a brand-new
address has to wait; your usual phone and networks keep working. `noyyal-admin set-password` is never affected.
A sign-in with a name that is not a valid user name format is logged as `invalid-name`, and a valid-looking name that is not an account is logged as
`unknown-` plus a short fingerprint (so a password typed into the name box never reaches the logs).

**Clearing the per-name brake yourself.** `noyyal-admin unblock` only clears blocked addresses; the per-name count is kept in the service's memory.
It ages out by itself about 15 minutes after the last wrong attempt. To clear it at once: `sudo systemctl restart garden-backend` (a few seconds;
signed-in phones carry on, controllers are not affected). Phones that are already signed in are never affected by this brake, only new sign-ins.

A wrong password typed to CONFIRM an admin action (delete, rotate, raise a limit, add a system, create a user...) is counted like any wrong password
and shows in Activity as "Wrong password when ... confirmed an admin action".

## Sign-in flood brake

Someone who tries many made-up user names from many addresses never trips the per-address block, and each try costs the server
a slow password check (32 MiB, and only 4 run at a time). So there is a global brake: when more than 60 sign-ins fail within 10 minutes
(`GARDEN_LOGIN_FLOOD_MAX`, `GARDEN_LOGIN_FLOOD_MINUTES`), then for the next 10 minutes only addresses that **signed in successfully
during the last 30 days** (a successful sign-in or token refresh) can try. Everyone else gets "Sign-in is limited for a few minutes" at once, without a
password check, so your own phones, which refresh their sessions all the time, keep working. The brake stays on while refused attempts keep coming, but never longer than **one hour** from when it first turned on (six times the 10-minute hold). After that it switches off; if failures keep arriving it turns on again, and one address sending junk runs into the normal block after 5 wrong passwords.

* The activity log shows "Many failed sign-ins ... only addresses that signed in during the last 30 days can try" when it starts.
* Failed sign-ins for user names that do not exist are listed at most 20 per hour; the rest become one summary line ("N more failed sign-ins ...").
  Failures for real accounts are always listed (they are limited by the lockout anyway). The log is also capped at
  `GARDEN_AUDIT_MAX_ROWS` (200000) lines, so a flood cannot fill the disk.
* The same trade-off applies to the per-name brake: someone failing sign-ins for `admin` can stop that account from signing in from a *new* address for a while. Phones already signed in and known addresses are not affected.
* The cost: during an attack a **new phone or a new network** (not seen for 30 days) cannot sign in until the brake ends: about 10 minutes
  after the attack stops, and at most one hour in total. Already signed-in phones are not affected.

## Server hardening (once)

These keep other users and programs on the same server (for example FreePBX) away from Noyyal's secrets.

1. **Private data folder and unit settings.** Docs/01 step 2 sets `/var/lib/garden` to mode 700, and the service file sets `UMask=0077`
   and several `Protect...` options. Check: `ls -ld /var/lib/garden` shows `drwx------ garden garden`, and
   `ls -l /var/lib/garden/` shows only `-rw-------` files. If you installed an older version, run
   `sudo chmod 700 /var/lib/garden && sudo chmod 600 /var/lib/garden/*.db*` and install the new service file (see "Updating").
2. **Passwords on command lines.** The one-time update password (`espota.py -a`, valid for one update only) and, for a moment, a controller password
   while it is added to the broker appear in the process list while those commands run (since 1.0.52 only the update password: the broker helper no longer puts the controller password on a command line, with or without `mosquitto_passwd -i`). Any other account on the
   server could read them with `ps`. If other people or services have shell access to this machine, hide other users'
   processes (optional; test with a reboot and keep a way to reach the console):

   ```bash
   sudo groupadd -r procview
   echo 'proc /proc proc defaults,hidepid=2,gid=procview 0 0' | sudo tee -a /etc/fstab
   sudo mkdir -p /etc/systemd/system/systemd-logind.service.d
   printf '[Service]\nSupplementaryGroups=procview\n' | sudo tee /etc/systemd/system/systemd-logind.service.d/hidepid.conf
   sudo mount -o remount /proc && sudo systemctl daemon-reload && sudo systemctl restart systemd-logind
   ```
   This is **recommended** if anything else on this server (for example FreePBX's web pages) could be misused to run commands, because
   a password written to a command line is visible in `ps` (the update password no longer is: since 1.0.9 it is passed on standard input; the broker password helper never puts a controller password on a command line either: it uses `mosquitto_passwd -i` if there is such an option, and otherwise (older builds such as Debian 12's) writes it to a private temporary file and hashes it with `-U`). After a reboot, check that FreePBX (`fwconsole`/its web page) still works. Root and members of `procview` still see everything. Undo: delete the `proc` line from `/etc/fstab` and the `hidepid.conf` file, then reboot.
3. **Pin the library versions** (with checksums) once the install works, so a later `pip install` cannot change them by surprise.
   The checksums depend on your Python version and platform, so they cannot ship with the project: create them on the server (needs internet):

   ```bash
   sudo /opt/garden-backend/deploy/garden-make-lock          # writes /opt/garden-backend/requirements.lock
   sudo /opt/garden-backend/venv/bin/pip install --require-hashes -r /opt/garden-backend/requirements.lock   # install exactly those
   sudo /opt/garden-backend/venv/bin/pip install pip-audit && sudo /opt/garden-backend/venv/bin/pip-audit -r /opt/garden-backend/requirements.lock
   ```
   The very first lock is trust on first use (it is built from what the index serves that day, docs/01); for a stricter start build it on a clean computer you trust. Keep `requirements.lock` with your backup. Update the libraries on purpose now and then: delete the lock, run `garden-make-lock` again, run the tests (docs/01 step 2), then `pip-audit`.
   Keep a copy of the exact `espota.py` you use (docs/05) alongside it.
4. **Strong password hashes.** New passwords are stored with scrypt N=2^15, r=8, p=3 (32 MiB). Hashes made by older versions still work and are replaced by a
   new one the next time that user signs in.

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
| Secrets file | `/etc/garden/backend.env` | Sign-in signing key, broker password |
| Broker logins and rules | `/etc/mosquitto/passwd`, `passwd-backend`, `acl`, `acl-backend`, `/etc/mosquitto/conf.d/garden.conf` | Controllers' passwords |
| **Broker TLS key** | `/etc/mosquitto/certs/garden.key` (+ `garden.crt`) | Losing it means re-flashing every controller (docs/07) |
| Push key (if used) | `/etc/garden/fcm-service-account.json` | Notifications |

A consistent copy of the database while the service is running:

```bash
sudo -u garden sqlite3 /var/lib/garden/garden.db ".backup '/var/lib/garden/backup-$(date +%F).db'"
```

Backups pile up in `/var/lib/garden/` and hold password and refresh-token hashes, so keep few of them: this removes the ones older than 30 days (run it now and then, or put it in a weekly cron job for root):

```bash
sudo find /var/lib/garden -maxdepth 1 -name 'backup-*.db' -mtime +30 -delete
```

A simple full backup into one archive (store it OFF this server, it contains secrets, so keep it private or encrypt it):

```bash
sudo sh -c "umask 077; tar czf /home/$USER/noyyal-backup-\$(date +%F).tar.gz /var/lib/garden/backup-*.db /etc/garden /etc/mosquitto/passwd /etc/mosquitto/passwd-backend /etc/mosquitto/acl /etc/mosquitto/acl-backend /etc/mosquitto/conf.d/garden.conf /etc/mosquitto/certs"
sudo chown $USER /home/$USER/noyyal-backup-*.tar.gz
```

Restore: install as in docs/01, stop the backend (`sudo systemctl stop garden-backend`), put the files back, make sure
ownership is as in docs/01 (database `garden:garden`, `/etc/garden/backend.env` `root:garden 640`,
`/etc/mosquitto/passwd*` and `/etc/mosquitto/acl*` `mosquitto:mosquitto 640`), restart `mosquitto` then `garden-backend`.
After a restore the database may be older than what the controllers hold. You do not have to do anything: when a controller reports a settings
version newer than the database knows, the backend moves the version past it, sends the stored settings again and writes a line in the activity log.
Check the schedules in the app afterwards.

## Updating the backend to a new version

```bash
# on your PC: copy the new Backend folder to the server, e.g. ~/Backend-new
sudo -u garden sqlite3 /var/lib/garden/garden.db ".backup '/var/lib/garden/backup-before-update.db'"
sudo systemctl stop garden-backend
sudo cp ~/Backend-new/deploy/garden-backend.service /etc/systemd/system/ && sudo systemctl daemon-reload   # unit settings change between versions
sudo cp -r ~/Backend-new/* /opt/garden-backend/
sudo /opt/garden-backend/venv/bin/pip install --upgrade pip
sudo /opt/garden-backend/venv/bin/pip install --require-hashes -r /opt/garden-backend/requirements.lock   # the locked set; if requirements.txt changed, redo garden-make-lock first (Server hardening, item 3)
sudo chown -R root:root /opt/garden-backend
cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
sudo systemctl start garden-backend && sudo journalctl -u garden-backend -n 15 --no-pager
```

The database upgrades itself (1.0.2 adds the daily water limit to every system, 3 hours). If the new version changes the broker settings
(1.0.2 added `message_size_limit` and `tls_version`; 1.0.3 adds `use_username_as_clientid` and the LAN-card setting `bind_interface`), compare `deploy/mosquitto-garden.conf` with `/etc/mosquitto/conf.d/garden.conf`, copy
the new lines over, switch on `bind_interface` as in docs/01 step 3b, and run `sudo systemctl restart mosquitto` (controllers reconnect by themselves).
**Updating from 1.0.56 to 1.0.57:** **backend, and a small firmware change that is not yet compiled or tried** (a stolen refresh token can no longer be hidden by flooding the history; refused tries while the name brake is on no longer block the owner's address for 24 hours; skipped-schedule counts are flushed every hour; schedules and catch-up wait up to 20 s after the clock is valid for the broker's settings). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.57\Backend`. No app rebuild and no broker helper change. The health check should show `"version":"1.0.57"`. The firmware can stay as it is until you are at the controller.
**Updating from 1.0.55 to 1.0.56:** **backend (and the broker helper), an app rebuild and a small firmware change that is not yet compiled or tried** (the test suite no longer fails on a clean install because of the new sign-in limits; rejected new passwords no longer use up the hourly password-change budget; deleting a system whose broker login is already gone works; the Stop button no longer re-enables Start early; settings typed on the setup page survive a failed Wi-Fi connection). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.56\Backend`; **install the broker helper again** (it changed) as in "Updating from 1.0.52 to 1.0.53". The health check should show `"version":"1.0.56"`. This is also the moment to check the password file's owner (Known limits, "Broker password file ownership") before any Debian or Mosquitto upgrade. The firmware can stay as it is until you are at the controller.
**Updating from 1.0.54 to 1.0.55:** **backend and an app rebuild, and a small firmware change that is not yet compiled or tried** (live status reports are dated by the server's clock, unknown tokens no longer take the database write lock, sign-ins and password changes are limited per user, the app signs out on the server first, and skipped schedules are reported). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.55\Backend`. The health check should show `"version":"1.0.55"`. The firmware can stay as it is: the backend simply sees no skip counter until a controller runs 1.0.55.
**Updating from 1.0.53 to 1.0.54:** **backend, the update instructions in this file, and an app rebuild** (notifications while the app is open no longer depend on the token call; a password change no longer looks like a sign-out to a poll that is in flight). The firmware only changes its version number. **Read the change in how an update is copied first:** every update section now copies the files into a private folder in your home directory (`~/noyyal-update`, mode 700) and not through `/tmp`, and runs the tests as the service account (`sudo -u garden ./venv/bin/python -B -m unittest`) and not as root. Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.54\Backend`. The health check should show `"version":"1.0.54"`.
**Updating from 1.0.52 to 1.0.53:** **backend (and the broker helper), an app rebuild and a small firmware change that is not yet tried** (a waiting schedule is checked against a copy: leave the controllers as they are until someone can check them, docs/08). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.53\Backend`, and install the broker helper again as in the next update note. The health check should show `"version":"1.0.53"`.
**Updating from 1.0.51 to 1.0.52:** **backend (and the broker helper), an app rebuild and a firmware change that is not yet tried.** The firmware moves the daily-budget memory and cancels a waiting schedule on Stop (docs/08): leave the controllers as they are until someone can check them. Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.52\Backend`, plus `sudo install -m 755 -o root -g root deploy/garden-broker-user /usr/local/sbin/garden-broker-user` (the helper's path is the one your sudoers line names: `grep -r garden-broker-user /etc/sudoers.d`). The health check should show `"version":"1.0.52"`.
**Updating from 1.0.50 to 1.0.51:** **backend, and an app rebuild** (a sign-out without a connection is now sent later; the schedule editor refuses runs under 10 s). The firmware changes one line in the network-update refusal that is still **not compiled or tried on a controller** (docs/08): leave the controllers as they are until someone can check them. Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.51\Backend`. The health check should show `"version":"1.0.51"`.
**Updating from 1.0.49 to 1.0.50:** **backend, and an app rebuild** (a sign-in can no longer outlive a password reset; the app handles a refresh racing a sign-out; a signed-out phone drops its notification registration even when offline). The firmware change (a network update may carry only a firmware image) has **not been compiled or tried on a controller**: leave the controllers as they are until someone can check them (docs/08). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.50\Backend`. The health check should show `"version":"1.0.50"`.
**Updating from 1.0.48 to 1.0.49:** **backend only** (the app and the firmware change only their version number). Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.49\Backend`. The health check should show `"version":"1.0.49"`.
**Updating from 1.0.47 to 1.0.48:** **backend, and an app rebuild** (the app shows a Start that was not needed as a neutral "Already watering"; an old app still shows the right text, in the error colour). The firmware changes only its version number. Same steps as "Updating from 1.0.45 to 1.0.46" below, with the folder `Noyyal-1.0.48\Backend`. The health check should show `"version":"1.0.48"`.
**Updating from 1.0.46 to 1.0.47:** **backend only** (the firmware and the app only change their version number; there is nothing to flash or rebuild). Same steps as the next section below ("Updating from 1.0.45 to 1.0.46"), with the folder `Noyyal-1.0.47\Backend`. The health check should show `"version":"1.0.47"`.
**Updating from 1.0.45 to 1.0.46 (the same steps work from any earlier 1.0.x backend, because every backend file is copied):** **backend, and a firmware flash for the save hardening.** No app rebuild. The backend part (deleting an online system no longer restores its schedules) matters most and can go first. The firmware part makes a failed save to flash visible and retried, and keeps a copy of the previous file; flash it when you are next at the controllers (docs/05 or docs/06), then run the two new checks in docs/08.
1. Copy all the backend files (PowerShell on your PC; adjust the folder to where you unzipped):
   ```powershell
   cd C:\Users\you\Downloads\Noyyal-1.0.46\Backend
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp (Get-ChildItem *.py | ForEach-Object Name) youruser@192.168.1.10:noyyal-update/
   ```
2. On the server (from PowerShell: `ssh -t youruser@192.168.1.10`, then):
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && sleep 2 && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK` (some tests are skipped on the server: they read the docs, app and firmware files, which are not there). The health check should show `"version":"1.0.46"`. If a test fails, keep the traceback and leave the service stopped.
3. If you are coming from a version older than 1.0.35, also follow the older sections below (broker helper, ACL, `/srv/garden-fw`), and read the app and firmware notes there.

**Updating from 1.0.44 to 1.0.45:** **backend, plus an optional firmware flash** (a compile-time check only). Copy every backend file and restart as in the section above; the health check shows `"version":"1.0.45"`.

**Updating from 1.0.43 to 1.0.44:** **backend only.** Copy every backend file and restart, as in the section above; the health check shows `"version":"1.0.44"`.

**Updating from 1.0.42 to 1.0.43:** **backend only.** No app rebuild and no flash (they only carry the new version number).
1. Copy the files (on your PC):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
2. On the server:
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.43"`. If a test fails, keep the traceback and leave the service stopped.

**Updating from 1.0.41 to 1.0.42:** **backend only.** No app rebuild and no flash (the app and firmware only carry the new version number).
1. Copy the files (on your PC):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
2. On the server:
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.42"`. If a test fails, keep the traceback and leave the service stopped.

**Updating from 1.0.40 to 1.0.41:** **backend and app** (no firmware change; the firmware version number only moves with the release, so you do not need to flash).
1. Backend (copy on your PC, then on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.41"`. If a test fails, keep the traceback and leave the service stopped.
2. App (optional): replace `lib/api.dart` and rebuild as in docs/02. A sign-in that fails half way (for example on a network blip right after the password was accepted) now leaves nothing behind, so the next start does not open signed in.

**Updating from 1.0.39 to 1.0.40:** **backend, app and firmware.** Do the backend first; the app and firmware parts can follow in any order.
1. Backend (copy on your PC, then on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/db.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/db.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.40"`. The database gets one new column (`retried`) by itself at the start. If a test fails, keep the traceback and leave the service stopped.
2. App: replace `lib/admin_screen.dart` and rebuild as in docs/02 (only a clearer message when "add system" gets no answer).
3. Firmware: copy the new `garden_valve.ino` next to your own `device_config.h`, `server_key.h` and `sign_key.h`, build and flash (docs/05 or docs/06). Nothing changes in normal watering; the daily-budget clock is now also saved every 10 minutes, so a reset long after the last run no longer counts that run as recent.

**Updating from 1.0.38 to 1.0.39:** **backend, app and firmware** (the firmware and app parts are edge cases; do them when convenient, in any order).
1. Backend (copy on your PC, then on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/push.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/push.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.39"`. If a test fails, keep the traceback and leave the service stopped.
2. App: replace `lib/admin_screen.dart` (or copy the whole `App/lib` folder) and rebuild as in docs/02. Adding a system or rotating a password now shows the new password first, even if you leave the screen while it is being created.
3. Firmware: copy the new `garden_valve.ino` next to your own `device_config.h`, `server_key.h` and `sign_key.h`, build, and flash as in docs/05 or docs/06. It adds a compile-time check that the relay and setup-button pins differ and fixes a double start after a restart with "catch up" on.
4. If you set any `GARDEN_*` number in `/etc/garden/backend.env`, it is now range-checked (a typo or `GARDEN_NAME_FAIL_MAX=0` no longer breaks start-up or sign-in). Check the log after the start: `sudo journalctl -u garden-backend -n 15 --no-pager`.

**Updating from 1.0.37 to 1.0.38:** **backend only.** No app rebuild and no flash.
1. Copy the files (on your PC):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ```
2. On the server:
   ```bash
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.38"`. If a test fails, keep the traceback and leave the service stopped.
3. Check the headers: `curl -sI http://127.0.0.1:8765/api/health | grep -i nosniff` prints `x-content-type-options: nosniff`.
4. Check the no-change save: open a system in the app and press Save without changing anything (or save the same maximum water time again). The "Settings version" line of `noyyal-admin status <id>` (what the controller last applied; `status` prints it from 1.0.38) does not move, and Activity gets no "settings changed" line.

**Updating from 1.0.36 to 1.0.37:** **backend and firmware** (no app rebuild).
1. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK`; the health check should show `"version":"1.0.37"`. If a test fails, keep the traceback and leave the service stopped.
2. Firmware (optional, no hurry): it only changes what happens if the server and the controller ever disagree about a config. Flash it with your next firmware change.
3. Check: type a wrong password in a confirm box (for example on rotate), then open Admin, Activity: the line reads "Wrong password when ... confirmed an admin action".

**Updating from 1.0.35 to 1.0.36:** **backend, app and firmware.** Do the backend and the app together (the old app cannot delete a user or add a system against the new backend).
1. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/flash.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/flash.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health
   ```
   The tests should end in `OK` (a line such as "The update did not finish within 0 minutes" in the output is a test of the flash time limit, not an error). The health check should show `"version":"1.0.36"` and `"logins_without_address":0`. If a test fails, keep the traceback and leave the service stopped.
2. App: copy `App/lib` over yours and rebuild (docs/02 step 8a). Adding a system and deleting a user now ask for your own password.
3. Firmware (recommended): build next to YOUR `device_config.h`, `server_key.h` and `sign_key.h` and flash as usual. It fixes the waiting-schedule case and refuses a run with no length.
4. After any Tailscale update, run the health check again: `logins_without_address` must still be `0`. If it is not, the proxy has stopped sending forwarding headers and the per-address protections are off (docs/01, the forged-header test).

**Updating from 1.0.34 to 1.0.35:** **backend, broker permission, app and firmware.** Do the backend and the app together (the old app cannot delete a system, rotate a password or raise a limit against the new backend).
1. Backend and helpers (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/manage.py Backend/test_*.py Backend/deploy/garden-broker-user Backend/deploy/mosquitto-acl-backend youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo cp ~/noyyal-update/garden-broker-user /opt/garden-backend/deploy/ && sudo cp ~/noyyal-update/mosquitto-acl-backend /opt/garden-backend/deploy/
   sudo chown root:root /opt/garden-backend/*.py
   sudo install -m 755 ~/noyyal-update/garden-broker-user /usr/local/sbin/garden-broker-user     # the copy the backend actually runs (docs/01)
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   ```
   Then the broker permission, which needs a broker restart (controllers reconnect by themselves):
   ```bash
   sudo cp /opt/garden-backend/deploy/mosquitto-acl-backend /etc/mosquitto/acl-backend
   sudo systemctl restart mosquitto && sleep 5 && sudo systemctl start garden-backend
   curl -s http://127.0.0.1:8765/api/health          # "version":"1.0.35", "mqtt":true
   ```
   The tests should end in `OK`. If one fails, keep the traceback and leave the service stopped. If the app says "Waiting for the system" after this, `sudo cp` the OLD `acl-backend` back (`#`) and restart Mosquitto, and report it with the output of `sudo journalctl -u mosquitto -n 30`.
2. App: copy `App/lib` over yours, rebuild (docs/02 step 8a), and run `python App\check_android.py <your project>` once (docs/02 step 0). Deleting a system, rotating a password and raising a maximum water time now ask for your own password.
3. Firmware (optional): build next to YOUR `device_config.h`, `server_key.h` and `sign_key.h` and flash as usual. It only changes how the controller behaves while the broker is unreachable and when a config is malformed.
4. Folder for firmware files (once): `sudo install -d -o youruser -g garden -m 750 /srv/garden-fw`, then use it instead of `/tmp`.
5. Check: raise a maximum water time in the app: it asks for your password; lowering it does not.

**Updating from 1.0.33 to 1.0.34:** **backend, app and firmware.** Do the backend and the app together (the old app cannot create users or choose their systems against the new backend).
1. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health          # "version":"1.0.34"
   ```
   The tests should end in `OK`. If one fails, keep the traceback and leave the service stopped.
2. App: copy `App/lib` over yours and rebuild (docs/02 step 8a). Check: Admin, New user now has a "Your own password" field; choosing systems for an existing user asks for it.
3. Firmware (optional but it is the schedule fix): in the new `Firmware/garden_valve` folder copy `device_config.h`, `server_key.h` and `sign_key.h` (YOUR real files; the zip only has `.example.h` versions of the keys now), build, and `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`.
4. Check: two schedules 15 minutes apart with a 15-minute run both start (the second may log "waiting up to 10 s").

**Updating from 1.0.32 to 1.0.33:** **backend and app** (no firmware change: nothing to flash).
1. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health          # "version":"1.0.33"
   ```
   The tests should end in `OK`. This release changes the Stop path, and the API tests for it can only run on the server, so if one fails, keep the traceback and leave the service stopped.
2. App (optional): copy `App/lib` over yours and rebuild (docs/02 step 8a). The server address field now accepts only `name.ts.net:8443` or `https://name.ts.net:8443` (no path, user name, query or fragment).
3. Check: press Stop in the app several times in a row: every press answers "sent", none is refused. Pressing Start on a system you cannot see (or one that does not exist) no longer uses up your Start allowance.

**Updating from 1.0.31 to 1.0.32:** **backend, firmware and the app** (the app change is only a clearer delete warning that was already there, so the app does not need to be rebuilt).
1. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health          # "version":"1.0.32"
   ```
   The tests should end in `OK`. A Start for a controller whose last report is old is now refused with "This system is offline", the same rule the app shows.
2. Firmware: keep your `device_config.h` as it is (it is not part of the update), build `garden_valve.ino` as before and `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`.
   The controller now rejects a config whose fields have the wrong type or are out of range, instead of quietly keeping the old value; the app then shows "not applied" (the backend never sends such a config, so you should not see it).
3. After a CLI action the activity log now shows `cli:<your login>` (for example `cli:youruser`) instead of `cli:garden`.
4. If you move to a driven relay output (docs/06 step 3b), the controller also writes the off level once a second. Nothing to do for a floating setup: that line is not compiled in.

**Updating from 1.0.30 to 1.0.31:** **backend, firmware and the app** (the app change is small and optional). The firmware needs a one-time change on your side: your settings move to a file of their own.
1. Backend (on the server), the same way as before:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health          # "version":"1.0.31"
   noyyal-admin status g1234abcd                                                           # replace with your system id
   ```
   The test run should end in `OK`. A controller that is switched off now shows **Offline** within 90 seconds, even if the broker still says "online".
2. Firmware: **new in 1.0.31, your pins and passwords are no longer inside `garden_valve.ino`.** Before you build:
   * In `Firmware/garden_valve/`, copy `device_config.example.h` to `device_config.h`.
   * Edit `device_config.h` with YOUR values from your current build: `RELAY_PIN`, `RELAY_ON_LEVEL`, `RELAY_FLOAT_OFF`, `PORTAL_PIN`, `USE_SERVER_NTP`, `WIFI_CONNECT_TIMEOUT_SEC`, and `SETUP_AP_PASSWORD` (the same one as now, copy it from your edited `.ino`).
   * Set `CONFIG_CHECKED` to `1`. The sketch refuses to compile while it is `0`.
   * Use your own `server_key.h` and `sign_key.h` as before, and Flash Size **4MB (FS:1MB OTA:~1019KB)**.
   * From now on you keep `device_config.h`, and a new project version never overwrites it. **Do not flash until the relay pin, level and float-off lines match your build exactly**; a wrong relay level or pin can hold the valve open.
   * Then build, sign and `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`. The first update to 1.0.31 resets the daily water record once (a flash always does).
3. New in the firmware: the controller reports `relayOps` and the restart reason, it keeps your setup settings, and after a soft restart it resets once and retries if the saved Wi-Fi does not connect (docs/03 Troubleshooting).
4. App (optional): copy `App/lib` over yours and rebuild (docs/02 step 8a). It adds a "Fill in every field" message to the dialogs and re-reads your role about once a minute. To block screenshots of the sign-in and password screens, see "Optional: block screenshots" in docs/02.
5. Checks: `noyyal-admin status <id>` shows `Firmware: 1.0.31` and the restart reason; unplug a controller and the app shows Offline within 2 minutes; run docs/08 section A2 on any controller whose relay wiring you changed.

**Updating from 1.0.29 to 1.0.30:** **backend, firmware and the Mosquitto drop-in** (the app is unchanged).
1. Mosquitto (do this first; it is the fix for "Waiting for the system" after a reboot):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/deploy/mosquitto-wait-for-network.conf youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo mkdir -p /etc/systemd/system/mosquitto.service.d
   sudo cp ~/noyyal-update/mosquitto-wait-for-network.conf /etc/systemd/system/mosquitto.service.d/wait-for-network.conf
   sudo systemctl daemon-reload && sudo systemctl restart mosquitto
   systemctl show mosquitto -p Restart -p RestartUSec        # Restart=on-failure, RestartUSec=5s
   sudo ss -ltnp | grep mosquitto                            # 127.0.0.1:1883 and <LAN address>:8883
   ```
   (If you already created your own drop-in with the same settings, keep one of them.)
2. Backend (on the server):
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/test_*.py Backend/deploy/mosquitto-wait-for-network.conf youruser@192.168.1.10:noyyal-update/
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/test_*.py /opt/garden-backend/ && sudo cp ~/noyyal-update/mosquitto-wait-for-network.conf /opt/garden-backend/deploy/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.30"
   ```
   The test run should say `OK`. This release changes how refresh tokens are handled, so the first run of the new sign-in tests happens here: if one fails, keep the traceback and do not start the service until it has been looked at.
3. Firmware: build `garden_valve.ino` next to YOUR `sign_key.h` and `server_key.h` (D5 / LOW / float-off 1 / portal D6) and `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`.
4. Check the new firmware keeps setup-page changes: open the setup portal (docs/06), change ONLY the password on the Setup page, press Exit, then power-cycle. The controller must still connect to the broker.
5. Check Mosquitto after a reboot: `sudo reboot`, then `systemctl status mosquitto --no-pager | head -5` and `sudo ss -ltnp | grep mosquitto`. Both ports must be listening and the app must show the systems Online without you doing anything.

**Updating from 1.0.28 to 1.0.29:** **backend only**. The firmware and the app are unchanged (no need to flash or rebuild).
1. Copy the changed files, restart and run the tests:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/flash.py Backend/manage.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/flash.py ~/noyyal-update/manage.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.29"
   ```
2. Check: in the app (Admin > Users) try to create a user with the password `pa55w0rd1234`: it must be refused as too common. A new password such as `purple-giraffe-tractor-84` is accepted. Existing passwords keep working, and the rules apply only when a password is set or changed.

**Updating from 1.0.27 to 1.0.28:** **backend and firmware** (the app is unchanged).
1. Backend:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/logic.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/logic.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.28"
   ```
   The server now refuses a Start under 10 s, waits at most 3 s (was 10) for a free password slot, and keeps 100 worker threads (was 40) so a Stop never queues behind slow requests.
2. Firmware: build `garden_valve.ino` next to YOUR `sign_key.h` and `server_key.h` (D5 / LOW / float-off 1 / portal D6) and `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`. With the old firmware everything keeps working; only the 10 s off time and the version-after-validation fix need the new one.
3. Check: start a 1-minute run, press Stop, and press Start again at once: the app says to wait about 10 seconds; after 10 s it starts. Schedules are not affected by the 10 s rule.

**Updating from 1.0.26 to 1.0.27:** **backend and firmware** (the app is unchanged).
1. Backend: copy the files, restart and run the tests:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/flash.py Backend/logic.py Backend/app.py Backend/requirements.txt Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/flash.py ~/noyyal-update/logic.py ~/noyyal-update/app.py ~/noyyal-update/requirements.txt ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py /opt/garden-backend/requirements.txt
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.27"
   ```
   `requirements.txt` now pins `fastapi==0.165.0` and `starlette==1.10.0`, the pair your server runs and passes the tests on. **Do not reinstall the libraries on this server**: it already has them. The file only matters when you build a new server: install from it, run the tests, then `sudo /opt/garden-backend/deploy/garden-make-lock`. Keep a copy of your working set too: `sudo /opt/garden-backend/venv/bin/pip freeze > ~/requirements-working.txt`.
2. Firmware: build `garden_valve.ino` next to YOUR `sign_key.h` and `server_key.h` (EDIT THESE block: D5 / LOW / float-off 1 / portal D6), then `noyyal-admin flash <id> /srv/garden-fw/<file>.bin`. The previous firmware cannot give the new, clearer refusal messages, but it accepts this update as usual. The first restart ignores the old saved daily budget once (its layout changed), so it starts counting from zero.
3. Check the daily budget survives an update (once, to settle a doubt about the bootloader's memory):
   * Start a 1-minute manual run and let it finish; note "water left today" in the app.
   * Flash the same firmware again over the network, wait for it to come back online.
   * "Water left today" must show the same value (less nothing, plus nothing): the 1 minute is still counted. If it shows the full amount again, the daily budget was not restored: report it.
4. Check the messages: flash twice in a row without waiting. The second must say it is restarting to clear the old window (not "is sign_key.h readable?").

**Updating from 1.0.25 to 1.0.26:** **backend and app**; the firmware only gets a new version number (optional).
1. Backend: copy these files to the server (the tests too, so the server's test run matches), then restart:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/app.py Backend/db.py Backend/logic.py Backend/push.py Backend/test_*.py youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/app.py ~/noyyal-update/db.py ~/noyyal-update/logic.py ~/noyyal-update/push.py ~/noyyal-update/test_*.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/*.py
   cd /opt/garden-backend && sudo -u garden ./venv/bin/python -B -m unittest 2>&1 | tail -3 ; cd -
   sudo systemctl start garden-backend && curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.26"
   ```
   The test run should say `OK` (a few skipped is normal). No database change.
2. App: replace `lib` only, set `version: 1.0.26+1` (or higher) in `pubspec.yaml`, build and install (docs/02 section 8a). With the old app everything still works; only "register this phone again after changing the password" is missing, so after a password change you would sign out and in once to get notifications back.
3. Check: on the phone, change your password. Then start and stop a watering and confirm you still get the notification. A second phone signed in with the same user is signed out, as before, and no longer receives notifications until it signs in again.
4. Firmware (optional): only the version text changes.

**Updating from 1.0.24 to 1.0.25:** the **backend** carries the fixes; the firmware and the app only get a new version number, so both are optional.
1. Backend (do this one): copy these three files from the new `Backend/` folder to the server, then restart:
   ```bash
   ssh youruser@192.168.1.10 "rm -rf noyyal-update && mkdir -m 700 noyyal-update"      # a private folder: never copy updates through /tmp (any local user could plant a file there)
   scp Backend/logic.py Backend/app.py Backend/push.py youruser@192.168.1.10:noyyal-update/
   ssh youruser@192.168.1.10
   sudo systemctl stop garden-backend
   sudo cp ~/noyyal-update/logic.py ~/noyyal-update/app.py ~/noyyal-update/push.py /opt/garden-backend/
   sudo chown root:root /opt/garden-backend/{logic,app,push}.py
   sudo systemctl start garden-backend && sudo journalctl -u garden-backend -n 15 --no-pager
   curl -s http://127.0.0.1:8765/api/health        # "version":"1.0.25"
   ```
   No database change. Do not touch `.env`, the database or the keys.
2. Firmware (optional): open the new `garden_valve.ino` next to YOUR `sign_key.h` and `server_key.h`, set the EDIT THESE block as before (D5 / LOW / float-off 1 / portal D6), build, then `noyyal-admin flash <id> /tmp/garden_valve.ino.bin` as usual. Skip it if you do not mind the app showing 1.0.24 for the controller.
3. App (optional): replace `lib`, set `version: 1.0.25+1` (or higher) in `pubspec.yaml`, build (docs/02 section 8a).
4. Check: with the controller switched off or unplugged, enable or disable a weekday schedule in the app. It must save (before, it could fail with a 422 when an every-N-days schedule existed).

**Updating from 1.0.23 to 1.0.24:** **firmware only** (flash it over USB this time: the network update of older firmware cannot work, see below). The backend and the app are unchanged except for the version number, so copying `app.py` is optional. Network updates now work: the controller starts its update service only when the server opens a window (see docs/05). Check with `noyyal-admin flash <id> <file>`: it must end with "Done. The controller is back and reports firmware 1.0.24".

**Updating from 1.0.22 to 1.0.23:** copy `Backend/logic.py` and `Backend/app.py` to `/opt/garden-backend/` and restart the service (no database change), install the new app, and flash firmware 1.0.23. To check the budget: start a 5 minute run, press the board's reset button after 2 minutes, then look at the app: "left today" must be about 5 minutes lower than before the run, not back to the full amount.

**Updating from 1.0.21 (or earlier) to 1.0.22:** this adds the schedule repeat options (every day, every other day, every N days) and the 3 minute "Water now" choice.
1. Copy `Backend/logic.py` and `Backend/app.py` to `/opt/garden-backend/`, then `sudo systemctl restart garden-backend`. The database needs no change.
2. Install the new app (build the APK as in docs/02, section 8a, if the project already exists; the version is 1.0.22+1).
3. Flash firmware 1.0.22 on each controller (docs/06 over USB, or the backend's OTA command). **An every-N-days schedule can only be saved once the controller reports firmware 1.0.22 or later**; until then the app shows an error and the weekday options keep working. After flashing, set `RELAY_FLOAT_OFF` and the pins in the sketch as before.
4. To check: in the app add a schedule, choose "Every other day", pick today or tomorrow, and save. The list shows "Every other day · from Thu 3 Dec". Use a start time 2 minutes ahead with "Today" and watch the controller start it, and confirm it does not start the next day.

**Updating from 1.0.20 to 1.0.21:** firmware only gets the optional `RELAY_FLOAT_OFF` setting (docs/06); the backend only changes its version number. Flash it only if your relay module needs it.

**Updating from 1.0.19 to 1.0.20:** **firmware** (flash over USB, or network update) fixes "TLS error 27" on ESP8266 core 3.1.2; the backend is unchanged except for its version number (copying `app.py` is optional: it only changes the number shown by `/api/health`). No broker change is needed: **if you added the `OPENSSL_CONF` override and `openssl-p256.cnf` while troubleshooting, remove them** (`sudo rm /etc/systemd/system/mosquitto.service.d/override.conf /etc/mosquitto/openssl-p256.cnf && sudo systemctl daemon-reload && sudo systemctl restart mosquitto`); the broker works with its normal settings.
**Updating from 1.0.18 to 1.0.19:** backend (`app.py`, `logic.py`) **and firmware** (not flashed yet? then just flash this one). Server: copy `app.py` and `logic.py` to `/opt/garden-backend/` and restart. Controllers: the firmware changes (commands must expire within 120 s; a config with version 0 can no longer lower the stored version; two fields `heap` and `maxBlock` in the status message; and the safety ceilings are now **2 hours per run and 6 hours per day**, in the firmware and in the server together). A controller already flashed with 1.0.18 keeps working, but still has the old ceilings until it is flashed over USB or by network update (docs/05); the server will refuse settings above the new ceilings in the meantime. If a system already has a larger maximum water time or daily limit, lower it in the app before updating.
**Updating from 1.0.17 to 1.0.18:** backend only (only `app.py` and `manage.py` change; the app and firmware have only the version number). Copy `app.py` and `manage.py` to `/opt/garden-backend/` and restart the backend. Everyone's access token from before the restart stops working once (the new tokens carry a session id), so each phone refreshes silently and carries on; nothing to do by hand. **Before deleting a system, make sure its controller is online** (or unplug it first and erase its flash when you re-flash it), because an offline controller never receives the wipe and keeps its stored schedules.
**Updating from 1.0.16 to 1.0.17:** backend only (`app.py` and `logic.py`; the app and firmware are unchanged apart from the version number, so there is nothing to rebuild or re-flash). Copy the two files into `/opt/garden-backend/` and restart the backend (steps in the release notes below); no database, broker, sudoers or service-file change.
**Updating from 1.0.15 to 1.0.16:** only `deploy/garden-backend.service` changes (hardening lines removed that made `sudo` fail): copy it to `/etc/systemd/system/`, `sudo systemctl daemon-reload && sudo systemctl restart garden-backend`, and check `NoNewPrivs: 0` as above. If you already removed those lines by hand you have nothing to do.
**Updating from 1.0.14 to 1.0.15:** backend and app change (firmware: version number only). Nothing to do by hand: no database, broker or sudoers change.
**Updating from 1.0.13 to 1.0.14:** backend and app change (firmware: version number only). The database upgrades itself: the refresh-token table gets three columns, and tokens that are signed in now count their 90 days from the upgrade. No broker or sudoers change. `noyyal-admin` now reads `/etc/garden/backend.env` for every command, so run it as before (a `GARDEN_DB` set there is now honoured everywhere).
**Updating from 1.0.12 to 1.0.13:** backend and app change (firmware: version number only). One manual step: replace the sudoers line (docs/01, step 3d) with the new one that allows only a real system id as argument, then `sudo visudo -c`. Own scripts that call `PUT /api/devices/{id}/config` with `schedules` must now send `base_ver` (the `config.version` they read).
**Updating from 1.0.11 to 1.0.12:** backend and app change; the controller firmware is unchanged apart from its version number, so flashing it again is optional. Nothing in the database or the broker changes: copy the backend files, restart `garden-backend`, install the new app.
**Updating from 1.0.10 to 1.0.11:** backend, `deploy/garden-broker-user`, the **broker configuration** (separate logins per port), controller firmware (1.0.11) and docs change. Broker steps (from the new `Backend` folder):
```bash
sudo cp deploy/mosquitto-garden.conf  /etc/mosquitto/conf.d/garden.conf      # then redo the bind_interface line, docs/01 step 3b
sudo cp deploy/mosquitto-acl          /etc/mosquitto/acl
sudo cp deploy/mosquitto-acl-backend  /etc/mosquitto/acl-backend
sudo sh -c 'grep "^backend:" /etc/mosquitto/passwd > /etc/mosquitto/passwd-backend'   # the backend login moves to its own file
sudo sed -i '/^backend:/d' /etc/mosquitto/passwd
sudo chown mosquitto:mosquitto /etc/mosquitto/passwd* /etc/mosquitto/acl*; sudo chmod 640 /etc/mosquitto/passwd* /etc/mosquitto/acl*
sudo cp deploy/garden-broker-user /usr/local/sbin/garden-broker-user
sudo systemctl restart mosquitto garden-backend
```
Then run the new checklist line in docs/08 (the `backend` login must be refused on port 8883). Schedules: the daily-limit check counts one extra second per run (the controller rounds each run up), so a plan that fills the limit exactly is refused by a few seconds. Signing out now ends the token a refresh just replaced as well.
**Updating from 1.0.9 to 1.0.10:** backend, `deploy/garden-broker-user` (copy it over `/usr/local/sbin/garden-broker-user`, as in the install steps), **controller firmware** and app change. Nothing in the database changes.
Things to know: the app's "reset password" for another user now asks for **your own** password too (and refuses your own account: use Account, Change password); a saved schedule plan that your daily limit would cut short is refused, as before, but now also when it only fails at the start of a run (see "Daily water limit": a plan repeated daily needs its total plus its longest run); the optional clock setting above is off unless you turn it on.
**Updating from 1.0.8 to 1.0.9:** backend, `deploy/garden-make-cert` (only used again if you renew the broker key) and **controller firmware** (1.0.9: stricter checks that `sign_key.h` and `server_key.h` really contain a key) change; the app changes slightly (longer time-out when changing a password of a system). Copy the files and restart.
The database switches to write-ahead logging by itself at the first start (two extra files `garden.db-wal` and `garden.db-shm` appear next to it: back up with `sqlite3 .backup` as in this chapter, not by copying the single file). A saved schedule plan that would have been cut short by the controller (see "Maximum water per day") is accepted until you next change the settings, and is then refused with a message.
**Updating from 1.0.7 to 1.0.8:** backend, **controller firmware** (1.0.8) and app change. Copy the files, install the new `deploy/garden-broker-user`, replace the sudoers line
(docs/01) and restart; the database is upgraded by itself. **Everyone has to sign in again once** (old sessions carry no token counter). Passwords are only checked when they are set or changed, so existing
ones keep working, but anyone with a password shorter than 12 characters or a common one will be refused if they change it to a similar one.
**Updating from 1.0.6 to 1.0.7:** backend, **controller firmware** (1.0.7: settings versions only go up) and app change. Copy the files, install the new `deploy/garden-broker-user`
(`sudo install -m 750 ... /usr/local/sbin/`, as in docs/01), the new `deploy/garden-backend.service` (adds `MemoryMax=512M`), run `sudo systemctl daemon-reload`, and restart. Raise the libraries
(`requirements.txt` floors changed: redo `garden-make-lock` and the `--require-hashes` install, docs/01). Controllers update over the network (docs/05). Backend and firmware
work together in any order: an older controller ignores nothing it needs, and the newer one accepts any version number the backend now sends.
**Updating from 1.0.5 to 1.0.6:** the backend, the broker configuration (new `socket_domain ipv4` and `max_connections 32` lines in the 8883 listener: copy them from `deploy/mosquitto-garden.conf`, then `sudo systemctl restart mosquitto`) and the **controller firmware** change. Controllers on 1.0.4 can be updated over the network with a signed 1.0.6 build (docs/05); the app needs no update.
**Updating from 1.0.4 to 1.0.5:** only the backend changes (copy the files, restart, as above). The firmware (still 1.0.4) and the app need no update; the Android manifest gains one explicit line (docs/02), only needed when you next rebuild the app. After the restart check that `/api/health` on the server shows `"logins_without_address":0`.
**Updating from 1.0.3 to 1.0.4:** the backend (new service file, stronger password hashes, request limits) and the **controller firmware** change. The firmware fix matters:
until a controller runs 1.0.4, anyone who has joined its setup Wi-Fi (behind your `SETUP_AP_PASSWORD`) could upload unsigned firmware through the setup page.
Controllers running 1.0.2 or 1.0.3 can be updated over the network with a signed 1.0.4 build (docs/05); the app needs no update.
**Updating from 1.0.2:** the backend and the broker configuration change (and the firmware, as above).
After the restart check that `/api/health` still says `"mqtt":true` and that running `noyyal-admin list` does not break it (the admin tools and the
backend both log in as `backend`; the new client-id setting applies to port 8883 only).
**Updating from 1.0.1 or older:** controllers running older firmware cannot be updated over the network to 1.0.2 (the update method changed):
flash them once over USB (docs/06). Run `sudo chmod 700 /var/lib/garden` too (docs section "Server hardening").
If something is wrong, stop the service, restore the backup file over
`/var/lib/garden/garden.db` (and delete `/var/lib/garden/garden.db-wal` and `garden.db-shm` if they exist: the database uses a write-ahead log, and an old log must not be applied to a restored file), put the old code back, and start it again.
Controllers are updated separately (docs/05); apps are updated by installing a new APK (docs/02, section 8a: how to do it when the project already exists).

## Broker commands

```bash
sudo cut -d: -f1 /etc/mosquitto/passwd                 # the controllers' logins: one per system (the backend's is in passwd-backend)
# One-time: keep the broker password out of command lines (anyone on this server could see it with `ps`).
# mosquitto_sub reads its default options from ~/.config/mosquitto_sub (check `man mosquitto_sub`, "FILES", for your version):
mkdir -p ~/.config && umask 077 && printf -- '-h 127.0.0.1 -p 1883 -u backend -P %s\n' "$(sudo grep ^GARDEN_MQTT_PASS= /etc/garden/backend.env | cut -d= -f2)" > ~/.config/mosquitto_sub
mosquitto_sub -t 'garden/#' -v                      # watch all traffic (Ctrl+C)
mosquitto_sub -t 'garden/#' -v --retained-only -W 3   # what the broker has stored
sudo ss -ltnp | grep mosquitto                         # listeners: 127.0.0.1:1883 and <your LAN address>:8883
```

### Removing a leftover system by hand

Normally you delete a system in the app, which cleans everything. If one is left over (for example after an
interrupted delete), with `<id>` like `g1234abcd`:

```bash
noyyal-admin list                                       # is it still in the database?
# if yes, delete it in the app (Admin, Systems). If the app cannot, remove it in the database:
sudo -u garden sqlite3 /var/lib/garden/garden.db "PRAGMA foreign_keys=ON; DELETE FROM devices WHERE id='<id>';"
sudo garden-broker-user del <id>                        # removes its broker login (restarts the broker)
OPT=$(mktemp); chmod 600 "$OPT"                         # the password goes in a file, not on the command line
printf -- '-u backend\n-P %s\n' "$(sudo grep ^GARDEN_MQTT_PASS= /etc/garden/backend.env | cut -d= -f2)" > "$OPT"
for t in config state online ack cmd; do
  mosquitto_pub -o "$OPT" -h 127.0.0.1 -p 1883 -t "garden/<id>/$t" -r -n
done; rm -f "$OPT"                                      # clears anything retained
sudo systemctl restart garden-backend                   # forget it in memory
```

**The activity log is a record for you, not evidence.** It is a normal database table: whoever controls the server (or the backend's account)
can change or delete lines, and the size limits delete the oldest. For a copy nobody on this server can edit, send the journal off the machine
(`journalctl -u garden-backend`, which also holds the failed sign-ins, forwarded to another computer). There is no signed or chained log.

The activity log keeps a line saying it existed (name only). `noyyal-admin audit-purge` removes log lines if you want that too.

## Independent cutoff

Everything above is software. A relay that is not held off, a welded contact or a wiring fault would leave the valve open and the controller cannot see it (it only knows what it
told the relay). A cheap independent cutoff limits the damage to a known window. Pick one:

* **A. A 12 V DC time switch in series with the valve's + wire** (best). A programmable time-of-day switch module with its own clock and a relay rated for at least 3 A DC.
  Program it to close only in your watering windows, for example 06:00 to 06:30. The controller stays powered all night, so its clock and daily water record are not reset.
  It needs a small wiring change on the valve's + line.
* **B. A second small 12 V adapter for the valve only**, plugged into a timer plug or a Wi-Fi smart plug with a schedule and an auto-off or countdown setting. The existing adapter keeps
  powering the controller. A smart plug can also be switched off remotely when you are away; its app is an extra dependency.
* **C. A mains timer on the shared adapter** (simplest, stopgap only). It also cuts the controller: every nightly cut resets the daily water record, and after each power-up the controller
  needs the internet again for the time before it can start a schedule.

Whichever you use: check the valve's current on its label (0.3 to 1 A is usual, with a higher switch-on surge) and leave margin, make the window slightly longer than your longest
scheduled run and no longer, and **test that the valve cannot open outside the window** by pressing Start in the app at a time the timer has it cut.

## Daily water limit

Every system has a **maximum water per day** (admin setting, default **3 hours**): the valve may be open at most that long in total in any 24 hours,
whether started by hand, by a schedule or by catch-up. The controller counts it from its own running time, **not from the clock**, so a wrong or
spoofed time cannot give extra water. What it does at the limit:

* A Start (or schedule) when nothing is left is refused: the app says "The daily water limit ... is used up"; the activity log shows the refusal.
* A run that would go past the limit is shortened to what is left; a run that hits the limit stops ("Stopped: the daily water limit was reached").
* The app shows `Per day 3 h (2 h left)` under the system.
* Schedules must fit: the controller counts a **rolling** 24 hours, so every run plus the runs in the 24 hours before its end (across midnight and the end of the week) must stay within the limit. Example: with a 3 h limit, Monday 22:00 for 2 h plus Tuesday 20:00 for 2 h is refused, although each day alone is 2 h. The controller counts a run that ended in the last 24 hours at its full length, so a plan that repeats every day needs a limit of its daily total **plus its longest run** (three daily runs of 15 minutes need 1 h; the default 3 h leaves plenty). The app tells you which run would be cut short.
* **A power cut or restart starts a fresh 24 hours** (the controller does not remember across power loss). This is a safety net against mistakes, not accounting.

## Time

Schedules need the **controller's** clock, which it gets from internet time servers at power-on. The server's clock matters
for command expiry (60 s): keep it synchronised: `timedatectl` should say `System clock synchronized: yes`.

### Clock without internet (optional)
After a power cut the router often comes back before the internet does, and a controller with no clock runs no schedules. You can let
the controller ask **your server** for the time first (it asks the address you entered as "Server LAN IP" in its setup page), with the
internet servers as a fallback. It also means nobody outside the house can shift the controller's clock.
1. On the server: `sudo apt install chrony`. Add to `/etc/chrony/chrony.conf` (use your own LAN range):
   ```
   allow 192.168.1.0/24
   local stratum 10
   ```
   then `sudo systemctl restart chrony`. UDP port 123 must be reachable from the controllers (the FreePBX firewall is off on this server). `local stratum 10` makes the server hand out its own clock when it has no internet; keep the server's clock right (battery-backed hardware clock) for that case.
2. In `device_config.h` change `#define USE_SERVER_NTP 0` to `1`, then flash the controller (the update procedure in docs/05, or USB).
3. Check: after a controller starts, `sudo chronyc clients` lists its address. To test the fallback, stop chrony (`sudo systemctl stop chrony`) and power-cycle a controller: its clock should still be set within a minute or two from the internet.
Leave it at `0` if you do not want a time service on the server: everything works as before, with internet time only.

## Tailscale Funnel

```bash
tailscale funnel status
sudo tailscale funnel --bg --https=8443 http://127.0.0.1:8765     # turn on
sudo tailscale funnel --https=8443 off                            # turn off
```

If Funnel stops working after a Tailscale update or reboot, run the first command and, if needed, the "turn on" line again.

## Known limits

Things that were looked at, understood and deliberately left as they are, with the reason. None of them needs action; they are written down so that nobody has to rediscover them.

**Other services on the same computer**
* **Loopback-only is not a wall against a compromised local service.** The backend (port 8765) and the broker's local listener only accept connections from the same computer, so nothing outside can reach them directly, but a service on that computer that gets taken over can. FreePBX (a large, frequently attacked web application) is the realistic example. Keep FreePBX's web and SIP ports off the public internet (or in a container or on another machine), keep it updated, and treat the garden backend as only as safe as the rest of that server. The sign-in brakes, the admin confirmation and the controller's own limits still apply to anything that reaches the API.

**Broker password file ownership**
* The broker helper keeps `/etc/mosquitto/passwd` owned by `mosquitto:mosquitto` (mode 640), which is what Mosquitto 2.0 needs. Mosquitto already warns that a future version will refuse a password file that is not owned by root. **Before upgrading the server's Debian release or Mosquitto, check this** (`journalctl -u mosquitto | grep -i owned`): the helper's `chown` line and the file's owner would then have to change to `root` (with the group `mosquitto` able to read it) or the controllers cannot connect.

**Passwords and Unicode**
* **Passwords are used exactly as typed** (no Unicode normalisation). A non-ASCII password typed through a different keyboard or input method could encode differently and fail to match. Normalising now would break every existing non-ASCII password hash, so it is left alone: use ASCII characters for the admin password, or sign in with the same input method each time.

**Signing out**
* **A sign-out without a connection is sent later.** The app forgets its session at once and keeps the sign-out (refresh token and notification token) in its secure storage; it is sent the next time the app starts with a connection. Until then the refresh token stays valid on the server (up to 30 days, 90 from the password sign-in), and if the app is uninstalled first it is never sent: use "sign everyone out" in docs/07 (delete the `refresh_tokens` rows) or reset the user's password. Asking Google to drop the phone's notification registration (`deleteToken`) is tried as well, but it needs a connection too, so do not count on it offline.

**Watering safety**
* **Stop is not checked on the controller** (no expiry or duplicate-id check) on purpose: it must be carried out almost certainly. It travels over MQTT and is best-effort like everything on the network; the controller's own run time and the daily limit still close the valve by themselves.
* **A schedule that starts while a manual run is open is skipped** (1.0.55: the controller counts it and reports why, and the activity log gets one line an hour per system: "N scheduled run(s) did not start: ..."; before 1.0.55 only the serial monitor knew). The manual run keeps its own time limit; the skipped schedule runs again at its next day. A schedule is also not made up afterwards (catch-up covers a controller that was off, not one that was busy). The counter starts again at each controller restart, and the first report after the backend starts is only a baseline. Counts left over at the end of an hour are written by the hourly clean-up (1.0.57); a restart can lose up to an hour of them. Not yet compiled or tried (docs/08).
* **A run is always bounded on the controller**, but a hardware fault (a stuck relay, a relay module that chatters) is not something firmware can fix. With `RELAY_FLOAT_OFF 1` (the example config uses `0`) the relay input is left floating while the valve is "off", which is the riskiest wiring: if you use it, treat the independent cutoff as required, not optional. The proper transistor or MOSFET stage is in docs/06, and an independent timer in the water line is described under "Independent cutoff" below. Check your own `device_config.h`.
* **"Catch up after a restart" resumes a schedule after a manual Stop.** If you press Stop inside a schedule's window and the controller restarts before the window ends (a power cut, but also a crash, a Wi-Fi-triggered restart or a network update), catch-up waters again for the time left, within the maximum run time and the daily limit. With catch-up off (the default) this does not happen. Not fixed because the controller's short-term memory does not survive a power cut, and writing to flash at every Stop would wear it.
* **With catch-up off, a schedule is skipped** if the clock only becomes valid inside its own minute (for example power returns at 06:00:05). The minute counts as handled so that a crash and quick restart cannot start the same run twice.
* **The daily-water record** is saved to short-term memory every 10 minutes and at every run. A soft reset loses at most about 10 minutes of that; a power cut starts with an empty record.
* **A stop and a restart between two 30-second status reports** looks like one continuous run, so that notification and log line can be missing.
* **Controller clock:** network time is not authenticated. A wrong clock can move a schedule's start, but it cannot make a run longer than the limits, which are counted by the controller itself.

**Sign-in and sessions**
* **The sign-in brakes can lock the owner out of a *new* address** (since 1.0.57 the refused tries do not count toward the 24-hour address block; one address gets at most 20 refused tries per 15 minutes through the slow check, after which they are refused at once). After 10 wrong passwords for a name (15 minutes) or 60 failed sign-ins from anywhere (10 minutes, extended while refused attempts keep coming, one hour at most), only addresses that signed in during the last 30 days may try. Phones that are already signed in and known addresses are not affected; `sudo systemctl restart garden-backend` clears the brakes.
* **Five wrong passwords block an address for 24 hours,** and that includes wrong passwords typed into the "Your own password" confirmation dialogs (a 12-character password mistyped five times on a phone keyboard blocks your own home address; new sign-ins from it are then refused, and so is every admin action that asks for your own password and changing your own password, even with the right password; watering, status and schedule calls of existing sessions keep working). Everyone behind one carrier address (CGNAT) shares the block. Refreshing an existing session is not affected; `noyyal-admin unblock` lifts it. Counting confirmations is deliberate: a stolen admin token is exactly what it protects against.
* **Admin password confirmations share one counter** with "change my password". Someone holding a stolen admin token (30 minutes) could lock those confirmations for 15 minutes.
* **Refresh tokens and the reuse alarm** (1.0.57). A copied refresh token is caught when the phone presents its old one (the next refresh, about 30 minutes later). Used-up tokens are kept until they expire; past 3,000 per user only those **older than 7 days** are forgotten, and a pile of recent ones (a real phone makes about 2 refreshes an hour) is treated as a flood: that chain is ended and the activity log says "token chain flood". Each chain is limited to 30 refreshes an hour, so flooding takes days, not hours. A phone that stays offline for longer than the flood takes could still find its token forgotten and get a plain "Session expired" with no alarm: if you see that without a reason, change your password (it ends every session).
* **A lost refresh answer is forgiven later** (1.0.40), for 24 hours (1.0.45): a used-up token is accepted again if it was used less than 24 hours ago, is the last one used up, the token it produced was never used and it was never used twice. A copied old token can win only once; the phone's next refresh then raises the alarm. The address that redeems such a late retry is not recorded as a known address. Tying it to an address would break the case it fixes (a phone retrying on a different network). A phone that is offline for more than a day after a lost answer simply signs in again.
* **The 120-second refresh grace** (a phone whose answer got lost may ask again) stays as it is.
* **A forced sign-out** (the 90-day limit) does not remove the phone's push registration; only Sign out, a password change, a reset or a detected token reuse do. Push tokens belong to the user, not to a session.
* **There is one admin.** An admin can reset or delete another admin's account; with one admin this cannot matter. Use `noyyal-admin` if you ever add a second.
* **No certificate pinning** in the app (it trusts the phone's certificate store).
* **`/api/refresh` and `/api/logout` have no per-address limit** for bad tokens: a bad token costs one hash and one plain read (no write lock since 1.0.55), and the tokens are 256 bits. Successful sign-ins (20 an hour) and password changes (5 an hour) are limited per user, answered with 429.

**Server and network**
* **The service trusts `X-Forwarded-For` from `127.0.0.1`** (the Funnel proxy). A program running on the server itself that can reach `127.0.0.1:8765` could claim any client address and sidestep the per-address block; it still faces the per-name counter, the slow password check and the 12-character minimum. A Unix socket does not fix this: uvicorn then either ignores the address entirely or trusts the client's own leftmost `X-Forwarded-For` entry. Keep the `/api/ip` checks from docs/01 (a forged `1.2.3.4` and a forged `garbage`) and repeat them after a Tailscale upgrade. A header that holds no usable address at all puts the request in one shared "invalid-address" bucket (1.0.45) instead of skipping the per-address rules.
* **The backend runs without `NoNewPrivileges` and `ProtectSystem`** because it calls `sudo garden-broker-user`. The sudoers rule and the script are tightly scoped (the system-id pattern is enforced in both).
* **The broker accepts 32 connections**, and unauthenticated sockets count. A host on your LAN holding 32 of them stops controllers reconnecting; the valves keep working from their stored schedules and the backend uses a separate listener. A firewall limit is not reliable here because FreePBX rewrites the firewall at every boot.
* **`noyyal-admin flash` uses the address the controller reports** and shows it with a y/N prompt; the update password is one-time and the image is signed.
* **Dependencies:** `requirements.txt` has ranges for most packages. The protection is the hash-locked install (docs/01, "Do not skip this step"); check that `/opt/garden-backend/requirements.lock` exists.
* **Timezone:** a system's timezone is kept at +5:30. The API accepts `tz_min`, but neither the app nor `noyyal-admin` changes it. A schedule's "first day" can be too late for a save for up to a day after a very large timezone change.
* **The app offers every 2, 3, 4, 5, 6, 7, 10 or 14 days; the API accepts any 2 to 30.** A schedule saved through the API with another interval shows in the app with a custom label.
* **A system deleted while its controller is offline** keeps its stored schedules and keeps watering by them (it cannot be told), until it is reset or reconfigured.

**Firmware**
* **Use ESP8266 core 3.1.2** (docs/06). The server key is read in a way that depends on that core's internals.
* **Setup-portal password** is shared by all controllers (it only opens the setup page, never updates).
* **The portal's `/update` blocking** relies on the order in which the core registers its routes; the board test is in docs/08.
* **A configuration that could not be saved to flash** (1.0.46) is still followed by the valve at once, but the controller reports the version that is on flash, so the app does not show "applied" until the save has worked. It retries once a minute and logs on the serial monitor. A save that cannot replace the old file keeps the old file as `config.json.bak`, which is used if `config.json` is missing or unreadable at the next start. Until the broker answers after a restart, a controller that has a clock but no broker connection runs the configuration that was last saved (within the compiled-in ceilings); the broker hands over the newest one again at reconnect.
* **If `sign_key.h` cannot be read**, the controller turns network updates off completely (USB only) and says so on the serial monitor.

**App**
* **The copy-password button** cannot clear the clipboard once the app is in the background (Android refuses). Use it only when you are about to paste; the optional `FLAG_SECURE` setting in docs/02 hides the dialog from screenshots.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| A controller shows offline for a long time after you changed the router's Wi-Fi name or password | It keeps trying the old details and keeps watering from its stored schedules (its clock keeps running), but it never reopens its setup page by itself, on purpose: a restart would lose its clock and skip waterings. Power-cycle it (unplug, plug in): after about 4 minutes without a connection the `GardenValve-Setup` Wi-Fi appears, and you enter the new details (docs/06 step 6). |
| The relay clicks on and off by itself while the app says the valve is closed (or the valve was found open with no log) | **Close the tap and unplug the valve's 12 V first.** Run `noyyal-admin status <id>` twice a minute apart: if `Relay changes since boot` stands still, the firmware is not toggling it. Check the 5 V at the module (UCC to GND) and the voltage at IN to GND while it happens; a floating input (`RELAY_FLOAT_OFF 1` on a module without a pull-up), a sagging 5 V rail or a shared-ground spike are the usual causes (docs/06 "Relay off state"). Do not reconnect the valve until docs/08 section A2 passes, and fit an independent cutoff (above). |
| A controller comes back in setup mode (`GardenValve-Setup`) right after a network update, but connects after a power-cycle | Seen on the ESP8266 after a soft restart. From 1.0.31 the controller handles it itself: after a soft restart it tries the saved Wi-Fi for 30 s, and if that fails it resets once and tries again the normal way. Unplugging it for 10 seconds does the same by hand. If it still opens setup mode, the Wi-Fi details really are wrong or the router is out of reach. |
| A controller shows Offline in the app though the broker still says "online" | Intended since 1.0.31: the app trusts a controller only while its last report is under 90 s old. A dead controller after a hard broker crash or a power cut no longer looks online. |
| After a reboot or power cut both systems stay on "Waiting for the system" and no notices arrive | Mosquitto did not start (the LAN card had no address yet) and systemd gave up. Check `systemctl status mosquitto`; start it with `sudo systemctl reset-failed mosquitto; sudo systemctl start mosquitto`, then install the drop-in from docs/01 step 3b (wait for the network, retry every 5 s) so it never needs doing by hand. The controllers kept watering from their stored schedules meanwhile, but nothing could be reported while the broker was down. |
| "Wait about 10 seconds" / "A run must be at least 10 seconds" | New in 1.0.28: a manual Start is refused for 10 s after the valve closed, and a run shorter than 10 s is refused, to spare the relay and valve. |
| App cannot sign in, "secure connection failed" | Funnel off or wrong address: check `tailscale funnel status` and `/api/health` from a phone on mobile data |
| The service does not start after an update | Remove the hardening lines (`PrivateTmp`, `ProtectHome`, `ProtectControlGroups`) from `/etc/systemd/system/garden-backend.service` one at a time, then `sudo systemctl daemon-reload && sudo systemctl restart garden-backend`. Check `sudo journalctl -u garden-backend -n 30`. |
| "Too many requests" in the app | One user sent more than 30 Start/settings requests in a minute (Stop is not counted there). Wait a minute |
| "Sign-in is limited for a few minutes" | The flood brake is on (see "Sign-in flood brake"). Wait; it ends by itself, or sign in from a phone that signed in during the last 30 days |
| "This address is blocked" | `noyyal-admin unblock <ip>` (blocks last 24 hours unless you changed `GARDEN_IP_BLOCK_HOURS`) |
| "Request too large" (413) | A request body over 32 KB was refused. Normal app use never does this |
| "Too many attempts. Try again in N seconds" | That account is locked for 15 minutes after 5 wrong passwords; wait or `noyyal-admin set-password`. If it is the per-name brake (new phone or network, "Many failed sign-ins for the name" in Activity), wait about 15 minutes or `sudo systemctl restart garden-backend` |
| Serial monitor: `TLS error 27: Invalid signature` | Only on controllers flashed with 1.0.19 or older on core 3.1.2: the key's point was read without its leading `04`, so every handshake failed at once (70 ms). Flash 1.0.20 or later. Telling sign: the failure takes about 70 ms; a real signature check takes about a second. |
| System shows Offline | Controller power/Wi-Fi; its serial monitor shows why (docs/06). TLS problem if `server_key.h` does not match the broker's key (`sudo garden-make-cert` reprints it). Wrong ID/password: rotate in the app and re-enter on the controller |
| Start says "No answer from the controller" | Old firmware (no answers), the controller lost its connection, or the server and controller clocks differ by more than about 60 s (the answer `expired` or `bad`: check `timedatectl` on the server and `time_ok` in the app) |
| Start refused "clock is not set yet" | The controller has no internet time yet; wait a minute |
| Start refused "daily water limit ... used up" | The system already watered its maximum in the last 24 hours (see "Daily water limit"). Wait, or an admin raises the limit; a power cut also resets it |
| Setup page `GardenValve-Setup` shows after every power cut | The router takes longer than `WIFI_CONNECT_TIMEOUT_SEC` (default 240 s) to start: raise it in `device_config.h` and flash again (docs/06) |
| `/api/health` shows `"mqtt":false` | Broker down or `GARDEN_MQTT_PASS` wrong: `sudo journalctl -u mosquitto -n 30` |
| Backend does not start | `sudo journalctl -u garden-backend -n 50`. Common: `GARDEN_JWT_SECRET` missing, or the port 8765 is in use |
| New system never appears online | The helper that adds broker logins failed: check the sudoers line (docs/01, 3d) and `sudo systemctl restart mosquitto` once |
| No notifications | Log should say "Push notifications are on"; check `GARDEN_FCM_CREDENTIALS`, the file's permissions (`root:garden 640`), the Firebase values in the app, and that the user did not switch the system's notifications off |
| Schedules ran at the wrong time | The system's timezone (admin setting). 330 minutes = India. Also check the controller got the time (app shows "clock not set" otherwise) |
| Disk full | `sudo journalctl --vacuum-time=14d`; check `/var/lib/garden` size (the database stays small) |

Do **not** add `NoNewPrivileges=yes` or `ProtectSystem=strict` to the service file: the backend uses `sudo` for the
broker helper, and those settings would break adding and removing systems. The same goes for every systemd option built on seccomp (`LockPersonality`, `RestrictRealtime`, `RestrictAddressFamilies`, `SystemCallArchitectures`, `ProtectKernelTunables`, `ProtectKernelModules`, `ProtectKernelLogs`, `ProtectClock`, `SystemCallFilter`, ...): systemd then sets "no new privileges" by itself, and `sudo` fails with "The \"no new privileges\" flag is set" (adding a system gives "Could not update broker credentials"). Check with `grep NoNewPrivs /proc/$(systemctl show -p MainPID --value garden-backend)/status`: it must say 0.
This is a real trade-off: if the backend were taken over, the attacker could also use that helper. What it can do is limited (the helper accepts only a
system id and a password in a fixed format, and the sudoers line lists its three actions), but it can change or remove any controller's login.
Mosquitto's "dynamic security" plugin could replace the helper and allow the full sandbox; that is a larger change to how logins are managed and is not
part of this package.
