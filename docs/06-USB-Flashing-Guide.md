# 6. USB flashing guide (first flash, and recovery)

Use this for a controller's **first** flash, for a controller you cannot reach over the network, and after a broker key change.

You need: a Wemos/LOLIN **D1 mini**, a data-capable micro-USB cable, the Arduino IDE, and the files from `Noyyal/Firmware`.
The relay and valve wiring are up to you; set the pin and level in the sketch (step 3).

## 1. Prepare the Arduino IDE (once)

1. Install the Arduino IDE (2.x).
2. File, Preferences, **Additional boards manager URLs**:
   `http://arduino.esp8266.com/stable/package_esp8266com_index.json`
3. Tools, Board, Boards Manager: search **esp8266**, install "esp8266 by ESP8266 Community".
4. Tools, Manage Libraries: install **PubSubClient** (Nick O'Leary), **ArduinoJson** (Benoit Blanchon, **version 7**) and **WiFiManager** (tzapu).
5. If the board is not seen on the USB port, install the CH340 USB driver (many D1 minis use that chip).

## 2. Get the broker key into the sketch

On the server run `sudo garden-make-cert` (docs/01 step 3a). Save its output as
`Firmware/garden_valve/server_key.h`, replacing the empty file. **The sketch will not compile with the empty file** (deliberately: it never talks unencrypted).
All controllers use the same `server_key.h`.

## 3. Edit the sketch

Open `Firmware/garden_valve/garden_valve.ino` (keep the folder name `garden_valve`). Near the top, in the "EDIT THESE" block:

* `RELAY_PIN` and `RELAY_ON_LEVEL`: the pin driving your relay and whether it switches on with HIGH or LOW. **Test with the valve disconnected first.**
* `DEFAULT_MAX_RUN_SEC`: maximum water time used until the server sends one (default 900 s). The admin changes the real one in the app.
* `OTA_PASSWORD`: set it now if you want network updates later (docs/05); the same value goes into `GARDEN_OTA_PASSWORD` on the server.
* `SETUP_AP_PASSWORD`: **required**, 8 to 63 characters. It is the Wi-Fi password of the controller's own setup network (step 6).
  The sketch will not compile while it is empty. Use a long random value (for example `openssl rand -hex 8`) and keep it with your notes: you need it whenever you
  open the setup page. All controllers can share it.
* `FW_VERSION`: shown in the app. Currently `"1.0.1"`.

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
3. Open Tools, **Serial Monitor**, speed **115200**. You should see `Garden valve controller 1.0.1`.

The first compile takes a few minutes. If it says `server_key.h is empty`, redo step 2. If it says `Set SETUP_AP_PASSWORD`, redo step 3.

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

To change these settings later (new Wi-Fi, new password after rotating): hold **pin D5 to GND** while powering on (or erase the flash, step 8)
to open the setup page again. It also opens by itself when the stored ID or server is missing, or when the home Wi-Fi cannot be reached for 30 seconds
(for example after a power cut while the router is still starting). It then stays open for 3 minutes and the controller restarts and tries again.
The setup network is always protected by `SETUP_AP_PASSWORD`, so neighbours cannot join it.

## 7. Check before connecting water

* In the app press Start for 1 minute: the Serial Monitor shows the command and the relay clicks; the app shows "Confirmed by the controller".
* Press Start again while running: refused ("Already watering").
* Unplug power during a run: the valve closes (relay off). Replug: it stays closed.

## 8. Troubleshooting

| Serial output / symptom | Meaning and fix |
|---|---|
| `server_key.h is empty` while compiling | Step 2 |
| `Set SETUP_AP_PASSWORD` while compiling | Step 3: the setup network needs a password of 8 to 63 characters |
| Your phone cannot join `GardenValve-Setup` | The password is `SETUP_AP_PASSWORD` from the sketch you flashed. If you forgot it, flash again over USB with a new one |
| `server_key.h: the key could not be read` | The file was pasted wrongly; run `sudo garden-make-cert` again and copy everything between the dashed lines |
| `MQTT connect failed, rc=-2` | The connection or the TLS handshake failed: wrong LAN IP, port 8883 blocked, broker not running (`sudo ss -ltnp \| grep 8883`), or `server_key.h` does not match the broker's key (for example after `garden-make-cert --renew`; re-flash with the current file) |
| rc=-4 / timeouts right after the Wi-Fi connects | Normal for a few seconds while TLS starts; the controller retries every 5 s |
| `rc=4` or `rc=5` | Wrong System ID or password, or the system was deleted or its password rotated in the app. Open the setup page and re-enter them (no spaces) |
| Wi-Fi never connects | Wrong Wi-Fi password: open the setup page again. The D1 mini only supports 2.4 GHz networks |
| Resets or odd behaviour | Weak USB power supply; try another cable/adapter. Report the serial output |
| Upload fails: "espcomm_sync failed" | Wrong port or cable without data lines; lower the upload speed |
| Board not recognised | Install the CH340 driver |

**Start again from scratch:** Tools, Erase Flash, "All Flash Contents", then Upload. This removes Wi-Fi, ID, password and schedules from the controller.
