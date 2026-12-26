# Firmware (Noyyal 1.0.1)

Open `garden_valve/garden_valve.ino` in the Arduino IDE (the folder name must stay `garden_valve`).
Before it compiles you must:
1. replace `garden_valve/server_key.h` with the one printed by `sudo garden-make-cert` on the server;
2. set `SETUP_AP_PASSWORD` (8 to 63 characters): the password of the controller's own setup Wi-Fi;
3. set `RELAY_PIN` / `RELAY_ON_LEVEL` for your wiring;
4. (for network updates) set `OTA_PASSWORD`.

The edited `.ino` then holds secrets (`SETUP_AP_PASSWORD`, `OTA_PASSWORD`): do not commit or share it.

Guides: docs/06-USB-Flashing-Guide.md and docs/05-OTA-Guide.md.
