# 6. USB flashing guide (first flash, and recovery)

> **Before you run it unattended: fit an independent cutoff** (a timer or a second switch that the controller cannot override). The firmware bounds every run, but a stuck relay or a shorted MOSFET is beyond what any firmware can stop. See README "How it keeps the water under control" and docs/03 "Independent cutoff".

Use this for a controller's **first** flash, for a controller you cannot reach over the network, and after a broker key change.

You need: a Wemos/LOLIN **D1 mini**, a data-capable micro-USB cable, the Arduino IDE, and the files from `Noyyal/Firmware`.
The relay and valve wiring are up to you; set the pin and level in `device_config.h` (step 3).

## 1. Prepare the Arduino IDE (once)

1. Install the Arduino IDE (2.x).
2. File, Preferences, **Additional boards manager URLs**:
   `http://arduino.esp8266.com/stable/package_esp8266com_index.json`
3. Tools, Board, Boards Manager: search **esp8266**, and install "esp8266 by ESP8266 Community" **version 3.1.2** (choose it in the version drop-down, not "latest"). The firmware reads the server key in a way that depends on that core version, so do not upgrade the core without re-testing the controller's connection to the server (docs/08).
4. Tools, Manage Libraries: install **PubSubClient** (Nick O'Leary), **ArduinoJson** (Benoit Blanchon, **version 7**) and **WiFiManager** (tzapu).
5. If the board is not seen on the USB port, install the CH340 USB driver (many D1 minis use that chip).

## 2. Get the broker key into the sketch

On the server run `sudo garden-make-cert` (docs/01 step 3a). Save its output as
`Firmware/garden_valve/server_key.h` (make it by copying `server_key.example.h`). **The sketch will not compile without it, or with it empty** (deliberately: it never talks unencrypted).
All controllers use the same `server_key.h`.

## 2b. Get the firmware signing key into the sketch

Network updates only accept firmware signed with your private key (docs/05). Make the key pair once, on your PC, in a folder that is **not** the sketch folder:

```bash
openssl genrsa -out private.key 2048     # (optional: add -aes256 to protect the key with a passphrase; signing then asks for it each time.
                                                  #  If the signing step hangs waiting for it, type the passphrase or sign without one; the key on its own PC drive is still the main protection)
openssl rsa -in private.key -outform PEM -pubout -out public.key
```

Open `public.key`, copy everything including the `-----BEGIN PUBLIC KEY-----` and `-----END PUBLIC KEY-----` lines, and paste it between the markers in
`Firmware/garden_valve/sign_key.h` (copy `sign_key.example.h` to that name first; the key goes between `R"KEY(` and `)KEY"`). **The sketch will not compile without it, or with it empty.** All controllers use the same `sign_key.h`.
Keep `private.key` safe and backed up (docs/07): without it you can only update controllers over USB.

## 3. Edit the sketch

Your own settings are in a file of their own, so that an update of the project can never put placeholder values back:

1. In `Firmware/garden_valve/`, copy `device_config.example.h` to `device_config.h` (keep both files in the folder).
2. Edit `device_config.h`:
   * `RELAY_PIN` and `RELAY_ON_LEVEL`: the pin driving your relay and whether it switches on with HIGH or LOW. **Test with the valve disconnected first.** Pick a pin that is quiet at power-on: D1, D2, D5, D6 and D7 are fine; avoid D3, D4 and D8 (the chip reads them at boot, and D3/D4 are pulled up so the relay would click or open while starting) and D0 (it is high at boot and has no pull-up). `RELAY_PIN` must differ from `PORTAL_PIN`; the build stops with a message if they are the same.
   * `RELAY_FLOAT_OFF`: leave it `0` unless your active-low module cannot be switched off from 3.3 V. Read "Relay off state" below before using `1`.
   * `PORTAL_PIN`: the setup button (hold it to GND at power-on). It must NOT be the relay pin.
3. Set `CONFIG_CHECKED` to `1` when everything in that file is yours. The sketch refuses to compile while it is `0`.
4. Keep `device_config.h` with your keys (docs/07). It is not touched by project updates, and the `.gitignore` keeps it out of git.

`garden_valve.ino` includes it and stops with a clear message if it is missing.

**Power supply (LM2596 buck converter).** A relay switching on pulls the 5 V rail down for a moment, and a weak supply can then reset the controller (which forgets its daily-water record). Set the converter to 5.0 V with a multimeter before connecting the board, use one rated for 2 A or more, and add capacitors: a **470–1000 µF, 10 V or 16 V, low-ESR electrolytic** across 5 V and GND right at the D1 mini (long leg to 5 V; mind the stripe), a **100 nF ceramic** next to it, and a **470–1000 µF, 25 V** electrolytic across the converter's 12 V input. Keep the wires between the converter and the board short and thick. If the controller ever restarts when the valve opens, power it from its own small 5 V USB charger instead.

**Relay at power-up.** While the controller boots, its output pins can float for a moment. With an **active-low** relay board (it switches on with LOW) the valve can click open briefly at every power-up; the firmware closes it as soon as it runs, but a valve should not depend on that. Prefer an **active-high** relay module, or add a pull-up resistor (about 10 kΩ from the relay input to the board's supply) so the input rests at the "off" level, and keep the hardware cutoff described in the README. Test with the valve disconnected: power the controller up and down several times and listen to the relay.
* In `device_config.h`: `WIFI_CONNECT_TIMEOUT_SEC`: how long (default 240 s) a controller keeps trying your home Wi-Fi at power-on before it shows its setup network.
  It must be longer than your router needs to start. (For a router that takes 150 s, 240 s leaves room for the connection and DHCP.)
* In `device_config.h`: `SETUP_AP_PASSWORD`: **required**, 8 to 63 characters. It is the Wi-Fi password of the controller's own setup network (step 6).
  The sketch will not compile while it is empty. Use a long random value (for example `openssl rand -hex 8`) and keep it with your notes: you need it whenever you
  open the setup page. All controllers can share it.
* In `garden_valve.ino`: `DEFAULT_MAX_RUN_SEC`: maximum water time used until the server sends one (default 900 s). The admin changes the real one in the app.
* In `garden_valve.ino`: `DEFAULT_MAX_DAILY_SEC`: the daily water limit the controller uses until the server sends one (default 3 hours). The admin changes the real one in the app.

**Flyback diode (relay-module builds too).** A solenoid valve is a coil: when the relay opens, the coil kicks back a voltage spike that arcs the relay contacts and can reset the controller (a reset right as the valve opens or closes is the typical sign). Put a **1N4007 diode across the valve's two wires, stripe (cathode) to the +12 V side**. This assumes a 12 V DC valve; with an AC valve use an RC snubber instead. It costs almost nothing and is not optional.

**Relay off state (read this once).** With `RELAY_FLOAT_OFF 1` the controller does not drive the pin when the valve is "off": it lets it float and relies on the relay module
to hold itself off. That only works if the module has its own pull-up on the input. Many cheap boards (a small PNP transistor instead of an optocoupler) have none, and then
the "off" level is undefined: noise, humidity or Wi-Fi bursts can make the relay chatter or stay in. To check a module: power it from its 5 V, disconnect the signal wire and
measure IN to GND. About the supply voltage, steady = it has a pull-up. Near 0 V or unstable = it does not, and `RELAY_FLOAT_OFF 1` must not be used with it.
If the module cannot be switched off from 3.3 V and has no pull-up, drive it through a small NPN transistor so the pin is always driven:
GPIO through 10 kΩ to the base of an NPN (2N2222 or BC547), 100 kΩ from base to GND (holds it off while the controller boots), collector to the module's IN, emitter to GND,
and 10 kΩ from IN to the module's VCC if it has no pull-up. Then use `RELAY_ON_LEVEL HIGH` and `RELAY_FLOAT_OFF 0`. **Wire and test it with the valve disconnected before flashing:**
the transistor inverts the logic, so the old firmware settings on the new wiring (or the reverse) would hold the relay on.
Whatever you use, **the relay must be silent when off:** after Stop, listen for a minute, and see the soak test in docs/08 section A2.

**An independent cutoff is strongly recommended** (README, "How it keeps the water under control", and docs/03 "Independent cutoff").
* `FW_VERSION`: shown in the app. Currently `"1.0.57"`.

## 3b. Driving the relay properly (recommended for every new build)

The firmware can drive the output two ways. `RELAY_FLOAT_OFF 1` releases the pin when the valve is off and trusts the module to hold itself off. `RELAY_FLOAT_OFF 0` always drives the pin
(low or high) and, from 1.0.32, writes the "off" level again once a second while the valve is closed, so a glitched output is corrected within a second. The second way is the right one, and
the two wirings below make it work with a 12 V solenoid valve. Build and test either with the valve disconnected, **before** flashing: the new wiring inverts the logic compared with a floating-input module.

**Best: no relay at all, a MOSFET on the valve's negative lead** (a 12 V DC valve needs no mechanical contact):
```
 +12 V ──────────────┬──── valve + 
                     │      (flyback diode across the valve: stripe to +12 V)
                     └──── valve −  ──── drain ┐
                                               IRLZ44N (or IRL540N)
 D5 ──[ 220 Ω ]───────────────────────── gate  │
                  └──[ 100 kΩ ]── gate to source │
 GND (controller and 12 V supply together) ───── source ┘
```
* Use a **logic-level** MOSFET. The common "IRF520 module" is not: it needs about 10 V on the gate.
* The 100 kΩ from gate to source holds it off while the controller boots, resets or crashes. The 220 Ω limits the switching current from the pin.
* `device_config.h`: `RELAY_ON_LEVEL HIGH`, `RELAY_FLOAT_OFF 0`. Keep the flyback diode across the valve.
* A MOSFET can still fail shorted: keep an independent cutoff (docs/03).

**Smaller change: keep your relay module and add an NPN stage:** D5 through 10 kΩ to the base of a 2N2222 or BC547, 100 kΩ from base to GND, collector to the module's IN, emitter to GND,
10 kΩ from IN to the module's VCC if it has no pull-up of its own (measure first, see above). Same settings: `RELAY_ON_LEVEL HIGH`, `RELAY_FLOAT_OFF 0`.

Either way, run the silent-when-off tests in docs/08 section A2 before the valve is connected.

## 4. Board settings (Tools menu)

| Setting | Value |
|---|---|
| Board | **LOLIN(WEMOS) D1 R2 & mini** |
| Flash Size | **4MB (FS:1MB OTA:~1019KB)** (needed for LittleFS and network updates) |
| Upload Speed | 921600 (use 115200 if uploads fail) |
| Port | the COM port that appears when you plug the board in |

## 5. Flash

1. Connect the D1 mini by USB.
2. Click **Upload** (the arrow). It compiles, then writes. "Hard resetting via RTS pin..." means done.
3. Open Tools, **Serial Monitor**, speed **115200**. You should see `Garden valve controller 1.0.57`, `Firmware updates must be signed` and `Network updates: signed firmware only, closed until the server opens a window`.

The first compile takes a few minutes. If it says `server_key.h is empty`, redo step 2. If it says `Set SETUP_AP_PASSWORD`, redo step 3. If it says `sign_key.h is empty`, redo step 2b.

## 6. Set the controller up (setup page)

1. In the app (admin), add a system and note the **System ID** and **password** (shown once).
2. A controller with no settings starts its own Wi-Fi called **`GardenValve-Setup`**, protected by your `SETUP_AP_PASSWORD`.
   On your phone join it with that password (a setup page opens; if not, browse to `192.168.4.1`).
3. Choose your home Wi-Fi and enter its password, then fill in:
   * **Server LAN IP**: your server's LAN address (e.g. `192.168.1.10`). Not the Tailscale name.
   * **System ID** and **System password**: from the app. When you open the page again later, the saved password is **not** shown:
     leave that field empty to keep it, or type the new one.
4. Save. The controller reboots. In the Serial Monitor you should see Wi-Fi connect, then **`MQTT connected (TLS)`**.
5. In the app the system turns **Online** within seconds, and the info line shows the firmware version.

To change these settings later (new Wi-Fi, new password after rotating): hold the **setup button pin (`PORTAL_PIN` in `device_config.h`) to GND** while powering on (or erase the flash, step 8)
to open the setup page again. It also opens by itself when the stored ID or server is missing, or when the home Wi-Fi cannot be reached for 4 minutes (`WIFI_CONNECT_TIMEOUT_SEC`; a slow router after a power cut is covered by that).
It then stays open for 3 minutes and the controller restarts and tries again. While it waits for Wi-Fi the valve is closed and nothing can be scheduled (there is no clock without internet).
The setup network is always protected by `SETUP_AP_PASSWORD`, so neighbours cannot join it. Even for someone who joins it, the setup page only offers Wi-Fi
and the three settings: its firmware-upload, erase, info and restart pages answer "Not found", and the controller accepts only signed firmware (from 1.0.4 this is
checked from the very start, before the setup page exists).

## 7. Check before connecting water

* In the app press Start for 1 minute: the Serial Monitor shows the command and the relay clicks; the app shows "Confirmed by the controller".
* Press Start again while running: refused ("Already watering").
* Unplug power during a run: the valve closes (relay off). Replug: it stays closed.

## 8. Troubleshooting

| Serial output / symptom | Meaning and fix |
|---|---|
| `server_key.h is missing` / `sign_key.h is missing` while compiling | Copy the `.example.h` file to that name (steps 2 and 2b) |
| `server_key.h is empty` while compiling | Step 2 |
| `sign_key.h is empty` while compiling | Step 2b |
| `sign_key.h: the key could not be read` (Serial Monitor) | The key was pasted wrongly. Network updates stay off until you flash again over USB with a correct file |
| `Set SETUP_AP_PASSWORD` while compiling | Step 3: the setup network needs a password of 8 to 63 characters |
| Your phone cannot join `GardenValve-Setup` | The password is `SETUP_AP_PASSWORD` from the sketch you flashed. If you forgot it, flash again over USB with a new one |
| `server_key.h: the key could not be read` | The file was pasted wrongly; run `sudo garden-make-cert` again and copy everything between the dashed lines |
| `TLS error 27: Invalid signature ...` then `rc=-2` | The key was read wrongly on the chip (ESP8266 core 3.1.2 drops the leading `04` of the key point). Fixed from 1.0.20: flash 1.0.20 or later. If it still happens, see docs/03 "TLS error 27" |
| `MQTT connect failed, rc=-2` | The connection or the TLS handshake failed: wrong LAN IP, port 8883 blocked, broker not running (`sudo ss -ltnp \| grep 8883`), or `server_key.h` does not match the broker's key (for example after `garden-make-cert --renew`; re-flash with the current file) |
| rc=-4 / timeouts right after the Wi-Fi connects | Normal for a few seconds while TLS starts; the controller retries every 5 s |
| `rc=4` or `rc=5` | Wrong System ID or password, or the system was deleted or its password rotated in the app. Open the setup page and re-enter them (no spaces) |
| Wi-Fi never connects | Wrong Wi-Fi password: open the setup page again. The D1 mini only supports 2.4 GHz networks |
| Resets or odd behaviour | Weak USB power supply; try another cable/adapter. Report the serial output |
| Upload fails: "espcomm_sync failed" | Wrong port or cable without data lines; lower the upload speed |
| Board not recognised | Install the CH340 driver |

**Start again from scratch:** Tools, Erase Flash, "All Flash Contents", then Upload. This removes Wi-Fi, ID, password and schedules from the controller.
