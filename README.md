# Noyyal 1.0.56

A home garden watering system you own end to end.

* **Controllers**: ESP8266 (Wemos/LOLIN D1 mini) + relay + solenoid valve. Schedules run on the controller itself.
* **Backend**: Python (FastAPI) + Mosquitto on your home Debian server, published to the internet with Tailscale Funnel (no domain needed).
* **App**: Android app "Noyyal" (Flutter) with login, systems, Start/Stop, schedules, notifications and an admin area.

```
 Phone (Noyyal app) ──HTTPS──► Tailscale Funnel ──► Backend (127.0.0.1:8765) ──► SQLite
                                                       │  MQTT, this machine only (127.0.0.1:1883)
                                                       ▼
                                                  Mosquitto ◄──TLS 8883 (LAN)──► Controllers (valve + relay)
                                                       │
                       Firebase Cloud Messaging ◄──────┘ (optional: watering notifications)
```

## Folder map

| Folder | What is in it |
|---|---|
| `Backend/` | The server: `app.py` (API), `manage.py` (admin tool), tests, and `deploy/` (service file, broker config, scripts) |
| `Firmware/garden_valve/` | The Arduino sketch (`garden_valve.ino`), `server_key.h` (the broker's public key) and `sign_key.h` (your firmware signing public key); you generate both |
| `App/` | `lib/` (all the app's Dart code) and `android-res/` (launcher icon + notification icon) |
| `docs/` | The guides below |

## Documentation: read in this order for a first install

| # | Guide | Use it to |
|---|---|---|
| 1 | [Initial deployment](docs/01-Initial-Deployment.md) | Set up the server, broker, backend, Funnel and the first admin |
| 2 | [Key generation and secrets](docs/07-Keys-and-Secrets.md) | Create every key/password, know where each lives, back them up (also: should I keep the Firebase JSONs?) |
| 3 | [USB flashing](docs/06-USB-Flashing-Guide.md) | Make the signing key, put the firmware on a controller the first time |
| 4 | [Building the APK](docs/02-Building-the-APK.md) | Create the Flutter project, add Firebase, build and install the app |
| 5 | [Test checklist](docs/08-Test-Checklist.md) | Check everything works before you rely on it |
| - | [OTA updates](docs/05-OTA-Guide.md) | Sign a firmware on your PC and update a controller from the server, no cable |
| - | [Maintenance](docs/03-Maintenance.md) | Daily commands, backups, updating, **known limits**, troubleshooting |
| - | [API reference](docs/04-API.md) | Every endpoint and the MQTT message format |

## How it keeps the water under control

* **Maximum water time**: each system has one. Every opening, manual or scheduled, is capped by it, and the controller enforces it by itself (hard ceiling **2 hours** per run, built into the firmware and the server; to change it, edit `HARD_CEILING_SEC` in both and re-flash). Only an admin can change it.
* **Maximum water per day** (default **3 hours**, admin setting, never more than **6 hours**: `MAX_MAX_DAILY_SEC` in the firmware and the server): the valve is open at most that long in total in any 24 hours. The controller counts it from its own running time, not from the clock, so a wrong or spoofed time cannot add water. A power cut starts a fresh 24 hours.
* A new **Start while already watering is refused** (so repeated presses cannot extend a run).
* Every Start carries an **expiry (60 s)**: a delayed message is ignored. The controller **confirms or refuses** each command and the app shows which.
* The valve is **closed whenever power is lost** and when the controller restarts. Optional **catch-up** resumes a schedule whose time window is still open after a restart.
* A controller works from its **stored schedules even if the server or internet is down**, as long as it stays powered: it keeps the time it has. After a **power cut** it needs the internet again (to get the time) before it can start any schedule; until then it waters nothing. So a power cut that also takes the router down skips waterings until the internet is back (there is no battery clock; only an added DS3231 clock module would change that). A crash or reset does not clear the daily water budget (a power cut does).
* What is *not* in 1.0.x: an independent hardware cutoff. A software bug, a stuck relay or a relay input that is not held off (a floating input; docs/06 "Relay off state") could still leave the valve open, and the controller cannot see it. **Fit one** (docs/03, "Independent cutoff"): a time switch or a second adapter on a timer for the valve's own supply, so the valve cannot open outside your watering window whatever the relay does. If a flood would be costly, add a mechanical timer or a second relay on its own timer.

## Security summary

* App to server: HTTPS (Tailscale Funnel). Sign-in with short-lived tokens; per-account lockout; **an address is blocked for 24 hours after 5 wrong passwords** (IPv6 by /64), including wrong "current password" entries; request bodies over 32 KB are refused.
* Sign-in flood brake: if sign-ins fail in bulk (60 in 10 minutes, from anyone), only addresses that signed in during the last 30 days can try for 10 minutes (extended while refused attempts keep coming, at most one hour in all), so made-up user names from many addresses cannot exhaust the server. Failed sign-ins for unknown names are logged in sampled form and the activity log has a hard size cap.
* Broker: controllers connect with TLS 1.2 on the **LAN card only**, and a controller cannot take another client's MQTT client id (the backend's, for example).
* Firmware is accepted only if signed, from the very first moment after power-on (including while the setup page is open), and the setup page's upload, erase, info and restart pages are disabled. If `sign_key.h` cannot be read, the controller turns network updates off completely (USB only) and says so on the serial monitor.
* Passwords are stored with scrypt (32 MiB, OWASP-equivalent); a signed-in user is limited to 30 Start/settings requests per minute, 20 successful sign-ins and 5 password changes per hour (Stop has no request budget at all, so it is never refused; a burst of Stops for one system is published once a second at most **only while the valve is reported closed**; while it is reported open, every Stop is published); the public health endpoint reveals nothing but "ok".
* Controller setup Wi-Fi (`GardenValve-Setup`) is **password protected**, and the saved controller password is never shown on the setup page.
* Server: the database folder is private to the service user and the service runs with extra systemd restrictions (docs/03, "Server hardening").
* **Signed firmware updates**: a controller installs a network update only if it is signed with your private key (which never leaves your PC). Updates are closed by default: the backend opens a 5-minute window with a one-time password for each update (docs/05). There is no shared OTA password.
* Public address: Tailscale Funnel on port **8443**.
* What was looked at and deliberately left as it is (with the reasons) is listed in docs/03, "Known limits".
* Known limits: no rollback protection for signed updates; the update file travels unencrypted on the LAN; the setup Wi-Fi password is compiled into the firmware image, which travels unencrypted on the LAN (it only matters while a controller's setup network is open and an attacker is in radio range); the address a controller reports for its own update is trusted if it is any private LAN address (the one-time update password only opens that one controller's window); the controller's clock comes from unauthenticated NTP (the daily limit does not depend on it); a power cut resets the daily count. **Stop is deliberately never checked** (no expiry, no duplicate-id test): it must work almost every time, and a stale Stop can at worst cut a run short. Treat your LAN as trusted.
* Controller to broker: **MQTT over TLS only**, pinned to your broker's key; each controller can only read its own commands/settings and write its own status.
* Admin-only: creating systems and users, who sees what, the maximum water time, the activity log.
* Everything important is written to a permanent **activity log** (Admin > Activity, or `manage.py audit`).

## Version

1.0.56 (see `CHANGELOG.md`). Reported by the controller as `fw`, and by the backend's `/api/health` when asked from the server itself. The app changed in 1.0.7 and 1.0.8 (settings-version check, sign-out, delete warning, longer time-outs for create/delete, input checks).
