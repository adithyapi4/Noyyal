# Firmware (Noyyal 1.0.0)

Open `garden_valve/garden_valve.ino` in the Arduino IDE (the folder name must stay `garden_valve`).
Before it compiles you must:
1. replace `garden_valve/server_key.h` with the one printed by `sudo garden-make-cert` on the server;
2. set `RELAY_PIN` / `RELAY_ON_LEVEL` for your wiring;
3. (for network updates) set `OTA_PASSWORD`.

Guides: docs/06-USB-Flashing-Guide.md and docs/05-OTA-Guide.md.
