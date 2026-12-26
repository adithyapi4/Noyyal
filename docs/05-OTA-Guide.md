# 5. OTA guide: updating a controller's firmware from the server

OTA ("over the air") sends a new firmware to a controller over your LAN. **Flashing is done from the server, never from the app.**
The valve is closed while the controller updates.

**One-time requirements**
1. The controller already runs Noyyal firmware that has `OTA_PASSWORD` set and was flashed over **USB** once (docs/06).
2. The server has `espota.py` and the OTA password (below).

If either is missing, use the USB guide instead.

## A. One-time setup

### A1. Choose an OTA password and put it in two places

Make a long random value, for example `openssl rand -hex 16`. It must be the same in both places:

* **Firmware**, in `garden_valve.ino`: `const char OTA_PASSWORD[] = "<the value>";` (empty means OTA is off)
* **Server**, in `/etc/garden/backend.env`: `GARDEN_OTA_PASSWORD=<the value>`.
  Only `noyyal-admin flash` uses it and it reads the file each time, so no restart is needed.

Every controller shares this one password, so treat it as sensitive (docs/07). The OTA service only listens on your LAN.

### A2. Get `espota.py`

It is part of the Arduino ESP8266 package you installed with the Arduino IDE. On Windows find it at

```
C:\Users\<you>\AppData\Local\Arduino15\packages\esp8266\hardware\esp8266\<version>\tools\espota.py
```

Copy it to the server as `/opt/garden-backend/tools/espota.py`:

```powershell
scp "C:\Users\<you>\AppData\Local\Arduino15\packages\esp8266\hardware\esp8266\<version>\tools\espota.py" you@server:~/espota.py
```
```bash
sudo mkdir -p /opt/garden-backend/tools && sudo install -m 644 ~/espota.py /opt/garden-backend/tools/espota.py
```

(Another place? Set `GARDEN_ESPOTA=/path/espota.py` in `backend.env` or pass `--espota`.)

## B. Build the firmware file

1. Arduino IDE, with the board settings from docs/06 (**Flash Size must be "4MB (FS:1MB OTA:~1019KB)"**).
2. Raise `FW_VERSION` in `garden_valve.ino` (for example `"1.0.1"`) so you can see the update worked.
3. Menu **Sketch, Export Compiled Binary**.
4. In the sketch folder open the `build` folder and find **`garden_valve.ino.bin`**. Use that one.
   Do **not** use `garden_valve.ino.with_bootloader.bin`: it is only for USB and the server refuses it.
5. Copy it to the server: `scp garden_valve.ino.bin you@server:~/`
   (`noyyal-admin` runs as the `garden` user. If it says it cannot read the file, because your home folder is private, copy the file
   to `/tmp` and use that path instead, then delete it.)

## C. Flash

```bash
noyyal-admin list                                                   # find the system id, e.g. g1a2b3c4d
noyyal-admin flash g1a2b3c4d ~/garden_valve.ino.bin --dry-run       # checks everything, uploads nothing
noyyal-admin flash g1a2b3c4d ~/garden_valve.ino.bin                 # asks to confirm, then uploads (about a minute)
```

What it does: checks the file (plain `.bin`, plausible size, first byte `0xE9`), looks up the controller's LAN address from
its last status report, checks it is a private LAN address, uploads with the OTA password, then waits for the controller to come back
and prints the new firmware version. The attempt and its result are written to the activity log.

Options: `--ip 192.168.1.50` if you know the address (or the controller has not reported one), `--yes` to skip the question,
`--espota PATH`.

Do one controller at a time and check it in the app before doing the next.

## D. If it fails

| Message or symptom | Fix |
|---|---|
| `GARDEN_OTA_PASSWORD is not set` | Add it to `/etc/garden/backend.env` |
| `espota.py not found` | Step A2 |
| "The controller is not online" | Power it, or give `--ip` |
| "has not reported its IP address" | It runs very old firmware; flash over USB once (docs/06) |
| "not a private LAN address" | The controller must be on your home network |
| "too big for network updates" | In the Arduino IDE set **Flash Size 4MB (FS:1MB OTA:~1019KB)**, export again |
| "with_bootloader image" | Use `garden_valve.ino.bin` |
| Upload runs and fails / authentication error | `OTA_PASSWORD` in the running firmware differs from `GARDEN_OTA_PASSWORD`. Flash over USB with the right value |
| "No response from device" | A firewall between server and controller; the controller also connects **back to the server** on a random port during upload. Allow LAN traffic both ways |
| Upload finished but the version did not change | Wait a minute; check the app's info line or `noyyal-admin audit`; make sure you raised `FW_VERSION` |
| The controller does not come back | Power-cycle it. If it still does not boot, flash over USB (docs/06). Your settings (ID, password, schedules) are kept in flash and survive updates |

## E. Good habits

* Test a new build on a spare controller or with the valve disconnected first.
* Keep the `.bin` of every version you flash (name it `garden_valve-1.0.1.bin`) so you can roll back.
* A broker key change (`garden-make-cert --renew`) requires re-flashing **every** controller with the new `server_key.h`. Until then they cannot connect to the
  broker, so the server cannot look up their address: give it with `--ip` (the address is in your router's device list), or flash over USB. Do not renew the key unless you must.
* OTA is not signed firmware, and the update travels unencrypted on your LAN. Anyone on your LAN who knows the OTA password could flash a controller,
  and one password is shared by all controllers, so one extracted from a controller's flash opens all of them. Keep the password secret and the
  controllers on a trusted network (not a guest or shared Wi-Fi). While `espota.py` runs, the password is visible in the server's process list
  (docs/03, "Server hardening"). Signed updates and per-controller passwords are not part of 1.0.1.
