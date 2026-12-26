# Firmware (Noyyal 1.0.10)

Open `garden_valve/garden_valve.ino` in the Arduino IDE (the folder name must stay `garden_valve`).
Before it compiles you must:
1. replace `garden_valve/server_key.h` with the one printed by `sudo garden-make-cert` on the server;
2. make the firmware signing key pair and paste the **public** key into `garden_valve/sign_key.h` (docs/06 step 2b; docs/05 A1). Keep `private.key` safe, outside this folder;
3. set `SETUP_AP_PASSWORD` (8 to 63 characters): the password of the controller's own setup Wi-Fi;
4. set `RELAY_PIN` / `RELAY_ON_LEVEL` for your wiring.

Also in the EDIT THESE block: `DEFAULT_MAX_RUN_SEC`, `DEFAULT_MAX_DAILY_SEC` (3 h) and `WIFI_CONNECT_TIMEOUT_SEC` (240 s: longer than your router needs to start).
There is no OTA password any more: network updates are opened by the server for each update (docs/05) and need a signed `.bin.signed`.

The edited `.ino` holds `SETUP_AP_PASSWORD`: do not commit or share it.

Guides: docs/06-USB-Flashing-Guide.md and docs/05-OTA-Guide.md.
