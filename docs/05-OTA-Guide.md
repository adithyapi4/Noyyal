# 5. OTA guide: updating a controller's firmware from the server

OTA ("over the air") sends a new firmware to a controller over your LAN. **Flashing is done from the server, never from the app.**
The valve is closed while the controller updates.

Two protections work together (since Noyyal 1.0.2):

* **Signed firmware.** A controller installs a network update only if it carries a signature made with your **private signing key**.
  The matching public key is inside the controller (`sign_key.h`). The private key stays on your PC, never on the server, so even
  someone who takes over the server or learns the network password cannot make a controller run their own firmware.
* **A window that opens only when you ask.** Network updates are closed by default. `noyyal-admin flash` asks the controller, over the
  encrypted MQTT link, to accept an update for 5 minutes with a **one-time password** that exists only for that update. There is no
  shared OTA password any more, in the firmware or on the server.

**One-time requirements**
0. **One window per start-up (1.0.24 and later).** The update service is not running on the controller until the server opens a window, and the ESP8266 core keeps the first password it is given. So when a window ends without an update, the controller restarts (as soon as the valve is closed) and the next window starts clean. If an update fails and you run `noyyal-admin flash` again within the same 5 minutes, the controller refuses once and restarts: wait about a minute and run it again.
0. `noyyal-admin flash` passes the one-time update password to `espota.py` through standard input, not on a command line, so other users on the server cannot read it with `ps`.
1. The controller already runs Noyyal 1.0.2 or newer firmware (with your `sign_key.h`) flashed over **USB** once (docs/06).
2. The server has `espota.py` (A2 below).
3. You made a signing key pair and keep `private.key` safe (A1).

If something is missing, use the USB guide instead.

## A. One-time setup

### A1. Make the signing key pair (on your PC)

You need OpenSSL. On Windows the easiest source is Git for Windows (`C:\Program Files\Git\usr\bin\openssl.exe`); on Linux and macOS it is already there.
Do this in a folder that is **not** the sketch folder:

```bash
openssl genrsa -out private.key 2048     # (optional: add -aes256 to protect the key with a passphrase; signing then asks for it each time.
                                                  #  If the signing step hangs waiting for it, type the passphrase or sign without one; the key on its own PC drive is still the main protection)
openssl rsa -in private.key -outform PEM -pubout -out public.key
```

* `public.key` is pasted into `Firmware/garden_valve/sign_key.h` (docs/06, step 2). It is not secret.
* `private.key` **is secret and must never be lost**: it is the only thing that can sign updates. Back it up in two places, encrypted
  (docs/07). If it is lost you can still flash over USB, with a new key pair and a new `sign_key.h`. If it leaks, anyone who also reaches
  your LAN and the update window could install firmware, so make a new pair and re-flash every controller over USB.
* Do not put `private.key` in the sketch folder: the Arduino IDE would then sign automatically on Linux and macOS, and the file would end up wherever you copy the folder.

### A2. Get `espota.py` (on the server)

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
In the same folder as `espota.py` there is `signing.py`; you need that one on your PC in step B.

## B. Build and sign the firmware (on your PC)

1. Arduino IDE, with the board settings from docs/06 (**Flash Size must be "4MB (FS:1MB OTA:~1019KB)"**).
2. Raise `FW_VERSION` in `garden_valve.ino` (for example `"1.0.20"`) so you can see the update worked.
3. Menu **Sketch, Export Compiled Binary**.
4. In the sketch folder open the `build` folder and find **`garden_valve.ino.bin`**. Use that one.
   Do **not** use `garden_valve.ino.with_bootloader.bin`: it is only for USB and the server refuses it.
5. Sign it with `signing.py` from the ESP8266 package (the folder from step A2), using Python 3. `openssl` must be found on the PATH
   (on Windows, add Git's `usr\bin` folder or run the command from Git Bash):

   ```bash
   python3 <path>/tools/signing.py --mode sign --privatekey /path/to/private.key \
           --bin garden_valve.ino.bin --out garden_valve.ino.bin.signed
   ```
   (On Windows use `python` instead of `python3` if that is the command that works.) The new file is a little bigger than the `.bin`: it has the signature appended.
6. Copy the **signed** file to the server: `scp garden_valve.ino.bin.signed you@server:~/`
   (`noyyal-admin` runs as the `garden` user. If it says it cannot read the file, because your home folder is private, copy the file
   to `/srv/garden-fw` and use that path instead, then delete it. Make that folder once: `sudo install -d -o youruser -g garden -m 750 /srv/garden-fw`.
   Unlike `/tmp` it is not writable by other accounts on the server.)

## C. Flash (on the server)

```bash
noyyal-admin list                                                          # find the system id, e.g. g1a2b3c4d
# optional: also check the signature on the server first (catches a file signed with the wrong key before it reaches the controller):
#   noyyal-admin flash g1a2b3c4d ~/garden_valve.ino.bin.signed --pubkey ~/public.key      (or GARDEN_SIGN_PUBKEY in backend.env)
noyyal-admin flash g1a2b3c4d ~/garden_valve.ino.bin.signed --dry-run       # checks everything, uploads nothing
noyyal-admin flash g1a2b3c4d ~/garden_valve.ino.bin.signed                 # asks to confirm, then updates (about a minute)
```

What it does: checks the file (a signed `.bin`, plausible size, first byte `0xE9`, a signature block at the end), looks up the controller's LAN address from
its last status report, checks it is a private LAN address, asks the controller to open its update window with a one-time password,
uploads, then waits for the controller to come back and prints the new firmware version. The attempt and its result are written to the activity log.
The controller itself checks the signature at the end of the upload. If it does not match, the update is thrown away and the old firmware keeps running.

Options: `--ip 192.168.1.50` if you know the address (or the controller has not reported one), `--yes` to skip the question,
`--espota PATH`.

Do one controller at a time and check it in the app before doing the next.

## D. If it fails

| Message or symptom | Fix |
|---|---|
| "Expected a signed firmware file" / "does not end with a signature" | Sign the `.bin` first (step B5) and give the `.bin.signed` file |
| `GARDEN_MQTT_PASS is not set` | It belongs in `/etc/garden/backend.env` (docs/01); the flash command needs it to open the update window |
| `espota.py not found` | Step A2 |
| "The controller is not online" | Power it, or give `--ip` (but the update window still needs it to be connected to the broker) |
| "The controller did not answer" | Offline, or its firmware is older than 1.0.2 (flash 1.0.2 over USB once) |
| "The controller's clock is not set yet" | Wait a minute after power-on, then try again |
| "The valve is open" | Stop the watering first |
| "could not read its sign_key.h" (`no_key`) | `sign_key.h` in the running firmware could not be read; flash over USB |
| "restarting to clear it" (`restarting`) | A window was already used since the controller started (only one per start-up). It restarts by itself: wait about a minute and run the flash again |
| "refused to open an update window" (`bad`) | The password sent was not acceptable; run the flash again. If it repeats, flash over USB |
| "has not reported its IP address" | It runs very old firmware; flash over USB once (docs/06) |
| "not a private LAN address" | The controller must be on your home network |
| "too big for network updates" | In the Arduino IDE set **Flash Size 4MB (FS:1MB OTA:~1019KB)**, export again |
| "with_bootloader image" | Use `garden_valve.ino.bin` (then sign it) |
| Upload runs, then fails; the old version keeps running | The firmware was signed with a different key than the `sign_key.h` inside the controller. Check that you used the matching `private.key`; compare `openssl rsa -in private.key -pubout` with `sign_key.h` |
| "Authentication Failed" | Only on firmware older than 1.0.24: the controller ignored the one-time password (found on ESP8266 core 3.1.2; flash 1.0.24 once over USB). |
| "No response from device" | A firewall between server and controller; the controller also connects **back to the server** on a random port during upload. Allow LAN traffic both ways |
| Upload finished but the version did not change | Wait a minute; check the app's info line or `noyyal-admin audit`; make sure you raised `FW_VERSION` |
| The controller does not come back | Power-cycle it. If it still does not boot, flash over USB (docs/06). Your settings (ID, password, schedules) are kept in flash and survive updates |

## E. Good habits and limits

* Test a new build on a spare controller or with the valve disconnected first.
* Keep the `.bin.signed` of every version you flash (name it `garden_valve-1.0.20.bin.signed`) so you can roll back.
  There is **no rollback protection** in the firmware itself: anyone who has an old signed file and gets the update window opened could install it. The window only opens when the backend asks, so this needs the server too.
  The ESP8266 has no secure place to keep a "minimum version", so the practical protection is **key rotation** (below).
* **Key rotation, when a release fixes a security hole:** make a second key pair (`openssl genrsa`, docs/07), put its public key in `sign_key.h` and build the
  fixed release. Sign **that one release with the OLD key** and send it to every controller (it carries the new public key inside). From then on the controllers
  trust only the new key, so every older image (signed with the old key) is refused. Sign everything after that with the new key, and keep the old private key
  only until all controllers have taken the transition release. A controller you miss stays on the old key and needs a USB flash. Ordinary releases keep the same key.
* While an update window is open (a few minutes), someone on your LAN can send stray packets to the update port and make the update fail; nothing is installed. Just run the
  flash command again. The password and the signature still protect the controller itself.
* A broker key change (`garden-make-cert --renew`) requires re-flashing **every** controller with the new `server_key.h` over USB. Until then they cannot connect to the
  broker, so the update window cannot be opened. Do not renew the key unless you must.
* A signing key change (new `private.key`) also means re-flashing every controller over USB with the new `sign_key.h`.
* The one-time update password is passed to `espota.py` through standard input (point 0 above), so it does not appear in the server's process list. It stops working
  after that update (or after 5 minutes) anyway.
* Signing protects the *firmware*. The update itself still travels unencrypted on your LAN, and anyone with a USB cable and physical access can
  flash a controller. Keep the controllers on a trusted network (not a guest or shared Wi-Fi).
