# 7. Key generation and secrets

Everything secret in Noyyal, in one place: what it is, how to create it, where it lives, what happens if you change or lose it.

## Summary

| Secret | Secret? | Created by | Lives in | If lost | Back up? |
|---|---|---|---|---|---|
| Backend sign-in key `GARDEN_JWT_SECRET` | Yes | `openssl rand -hex 32` | `/etc/garden/backend.env` | Make a new one; people re-sign-in | With the server backup |
| Backend broker password | Yes | `openssl rand -hex 24` | `/etc/mosquitto/passwd-backend` (hashed) and `backend.env` | Set a new one in both | With the server backup |
| Each controller's password | Yes | The backend, when you add a system | The controller's flash and the broker's `passwd` (hashed) | Rotate in the app, re-enter on the controller | No (rotate instead) |
| User passwords | Yes | The admin / the user | Database (scrypt hash) | Reset them (admin or `noyyal-admin set-password`) | With the database |
| **Broker TLS key** `garden.key` | **Yes** | `sudo garden-make-cert` | `/etc/mosquitto/certs/garden.key` | **New key and re-flash every controller** | **Yes** |
| Broker public key `server_key.h` | No | Printed by `garden-make-cert` | Firmware folder, inside every controller | Print again from the server | Keep with the firmware |
| Setup Wi-Fi password `SETUP_AP_PASSWORD` | Yes | You choose it (`openssl rand -hex 8`) | Your `device_config.h` (next to the sketch) | Flash over USB with a new one | Keep with the firmware keys |
| **Firmware signing key** `private.key` | **Yes** | `openssl genrsa` (docs/05) | Your PC only | **New pair and re-flash every controller over USB** (or, if the old key is still safe, rotate it over the network: docs/05, "Key rotation") | **Yes, two places** |
| Firmware signing public key `sign_key.h` | No | `openssl rsa -pubout` | Firmware folder, inside every controller | Derive it again from `private.key` | Keep with the firmware |
| OTA password | none | Not stored: the backend makes a one-time password for every update | nowhere | n/a | n/a |
| Firebase service-account key | **Yes** | Firebase console | `/etc/garden/fcm-service-account.json` | Generate a new one | See "Firebase" below |
| Firebase app values (4) | No | `google-services.json` | `App/lib/firebase_config.dart` | Re-read from the Firebase console | With the app code |
| Android signing keystore `.jks` + passwords | **Yes** | `keytool` (docs/02) | Your PC | You can no longer update the installed app | **Yes, two places** |

## 1. Backend sign-in key

```bash
openssl rand -hex 32          # put in /etc/garden/backend.env as GARDEN_JWT_SECRET=...
```

It signs the short-lived (30 minute) access tokens. Changing it makes every current access token invalid; the app quietly gets
a new one with its refresh token, so people usually notice nothing. Refresh tokens also die by themselves: 90 days after the password sign-in at the latest, and a used-up token being presented again ends that phone's session and shows up in the activity log as "token reuse". (A phone whose answer was lost and which retries only after more than 24 hours can cause one too: it simply signs in again. A retry within 24 hours is forgiven if the phone has not used its new token yet.) **To sign everyone out for real**, also clear the stored refresh tokens:

```bash
sudo -u garden sqlite3 /var/lib/garden/garden.db "DELETE FROM refresh_tokens;"
sudo systemctl restart garden-backend
```

Do both if you think a phone was lost or a token was leaked.

## 2. The backend's broker password

```bash
openssl rand -hex 24                                            # copy it: this is the new password
sudo mosquitto_passwd /etc/mosquitto/passwd-backend backend     # asks for it twice (nothing on a command line, nothing in your shell history)
sudo chown mosquitto:mosquitto /etc/mosquitto/passwd-backend    # mosquitto_passwd rewrites the file: make sure the broker can still read it
sudo chmod 640 /etc/mosquitto/passwd-backend
sudoedit /etc/garden/backend.env                                # change the GARDEN_MQTT_PASS= line, save
sudo systemctl restart mosquitto garden-backend
ls -l /etc/mosquitto/passwd-backend                             # -rw-r----- mosquitto mosquitto
```

## 3. Controller (system) passwords

Created automatically (16 characters, no look-alike letters) when an admin adds a system; the broker keeps only a hash.
To change: Admin, Systems, the system's menu (three dots), **New controller password** (the old one stops working at once), then enter the new one on
the controller's setup page (docs/06 step 6). Do this after losing a controller or if you suspect a leak. A controller's flash
holds its password and your Wi-Fi password in plain form (the ESP8266 cannot encrypt flash), so treat physical access as access.

## 4. The broker's TLS key (most important to keep)

This is what lets a controller know it is talking to *your* broker and not to someone on the Wi-Fi pretending to be it.
It is an elliptic-curve key (P-256). The controllers trust the **key itself** (pinning), not a certificate authority, so the
certificate's date does not matter and nothing expires.

**Generate** (once, on the server):

```bash
sudo garden-make-cert                # creates /etc/mosquitto/certs/garden.key and garden.crt, prints server_key.h
```

The same by hand, if you ever want to see what the script does:

```bash
sudo openssl ecparam -name prime256v1 -genkey -noout -out /etc/mosquitto/certs/garden.key
sudo openssl req -new -x509 -key /etc/mosquitto/certs/garden.key -sha256 -days 3650 \
     -subj "/CN=garden-broker" -addext "subjectAltName=DNS:garden-broker" -out /etc/mosquitto/certs/garden.crt
sudo openssl ec -in /etc/mosquitto/certs/garden.key -pubout       # this PEM block is what goes into server_key.h
sudo chown root:mosquitto /etc/mosquitto/certs/garden.* && sudo chmod 640 /etc/mosquitto/certs/garden.key
```

* **`garden.key`** (private) never leaves the server. Back it up (an encrypted copy off the server).
* **`server_key.h`** (public) goes into every controller's firmware. It is safe to keep in the project and in your notes.
* **Re-print** it any time: `sudo garden-make-cert` (it never changes an existing key).
* **Check** that a controller's file matches the server: `sudo openssl ec -in /etc/mosquitto/certs/garden.key -pubout` must show
  the same lines as `server_key.h`.
* **Replace** (`sudo garden-make-cert --renew`) only if the private key may have leaked. Afterwards every controller must be re-flashed with
  the new `server_key.h` over USB (docs/06; network updates cannot reach a controller that cannot connect to the broker), and `sudo systemctl restart mosquitto`.
  Until a controller is re-flashed it cannot connect.

## 5. Firmware signing key and network updates

Network updates (docs/05) are protected by a signature, not by a shared password.

```bash
openssl genrsa -out private.key 2048                              # SECRET: signs firmware. Your PC only.
# Optional, recommended if your PC is shared or its disk is not encrypted: protect the file with a passphrase instead
#   openssl genrsa -aes256 -out private.key 2048     (every signing and every `openssl rsa -in private.key ...` then asks for it; keep it with the key's backups)
openssl rsa -in private.key -outform PEM -pubout -out public.key  # not secret: pasted into sign_key.h
```

* **`private.key`**: never on the server, never in the sketch folder, never in git. Back it up encrypted in two places. Lost or leaked: make a new pair
  and flash every controller over USB with the new `sign_key.h`.
* **`sign_key.h`** (public): goes into every controller. Safe to keep in the project and your notes. To check that it belongs to your key,
  `openssl rsa -in private.key -pubout` must print the same lines.
* There is **no OTA password** to keep: for every update `noyyal-admin flash` makes a one-time password, sends it to the controller over the
  encrypted MQTT link, uses it once and forgets it.

### Setup Wi-Fi password

`SETUP_AP_PASSWORD` protects the controller's own setup network (`GardenValve-Setup`). Anyone who joins it can reconfigure the controller, so
treat it like a password to the controller. It sits in your `device_config.h` (and so inside every controller), so keep that file out of git and out of anything you share (section 8).
To change it, flash the controller over USB with the new value.

## 6. Firebase (notifications): which JSON files to keep

Firebase gives you two different JSON files. They are very different:

**a) `google-services.json`** (the app's Firebase settings). **Not a secret.** The same values are inside every app that uses
Firebase. You only copy four values from it into `App/lib/firebase_config.dart`, and you can download it again at any time
(Firebase console, Project settings, Your apps). **Yes, keep a copy** with your project notes, but it is not critical and it
does not go in the Flutter project folder.

**b) The service-account key** (`<project>-firebase-adminsdk-....json`). **A real secret**: anyone holding it can send notifications
as your project. It is shown to you only once when you generate it; if you lose it you cannot download it again, you generate a **new** one.
So:

* The working copy is on the server: `/etc/garden/fcm-service-account.json`, owner `root`, group `garden`, mode `640`.
* **Delete the copy in your PC's Downloads folder** after copying it to the server (on the server: `shred -u <file>` for the temporary copy).
* A backup is optional, because a new key is always available. If you want one, keep it **encrypted** (password manager attachment or
  an encrypted archive), and never in the project folder, in chat or e-mail, or on a shared drive.
* **If it leaks or a copy is lost where others could find it:** Google Cloud console, IAM and Admin, Service accounts, open the
  `firebase-adminsdk` account, Keys: **delete that key**. Then generate a new one in Firebase (Project settings, Service accounts,
  Generate new private key), install it as above and `sudo systemctl restart garden-backend`.

Install on the server (replace the file name):

```bash
sudo install -m 640 -o root -g garden ~/<downloaded-key>.json /etc/garden/fcm-service-account.json
echo 'GARDEN_FCM_CREDENTIALS=/etc/garden/fcm-service-account.json' | sudo tee -a /etc/garden/backend.env
sudo systemctl restart garden-backend
sudo journalctl -u garden-backend -n 5 --no-pager      # "Push notifications are on"
shred -u ~/<downloaded-key>.json
```

## 7. Android signing key (keystore)

Created once with `keytool` (docs/02, step 6). The `.jks` file and its two passwords (in `android/key.properties`) must be kept
**forever**: Android refuses to update an installed app that was signed with a different key. Keep it in two places (for example
a password manager plus an encrypted USB stick). It is not needed on the server.

## 8. What never to share or commit

`backend.env`, `fcm-service-account.json`, `garden.key`, the `.jks` file, `key.properties`, any password, `private.key` (firmware signing), your `device_config.h` (it holds `SETUP_AP_PASSWORD`), any database backup
(it contains password hashes and the activity log). The project's `.gitignore` already lists `device_config.h`, `server_key.h`, `sign_key.h`, `*.key`, `*.pem`, `*.signed`, `backend.env`,
`*service-account*.json` and the database files; if you add the Flutter project to git, also ignore `key.properties` and `*.jks`.
