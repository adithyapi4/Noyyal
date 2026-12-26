# Firmware (Noyyal 1.0.42)

Open `garden_valve/garden_valve.ino` in the Arduino IDE (the folder name must stay `garden_valve`).
Before it compiles you must:
1. copy `garden_valve/server_key.example.h` to `server_key.h` and put in it the key printed by `sudo garden-make-cert` on the server;
2. make the firmware signing key pair, copy `sign_key.example.h` to `sign_key.h` and paste the **public** key into it (docs/06 step 2b; docs/05 A1). Keep `private.key` safe, outside this folder;
3. copy `garden_valve/device_config.example.h` to `garden_valve/device_config.h` and edit the copy: `RELAY_PIN`, `RELAY_ON_LEVEL`, `RELAY_FLOAT_OFF`, `PORTAL_PIN`,
   `WIFI_CONNECT_TIMEOUT_SEC`, `USE_SERVER_NTP` and `SETUP_AP_PASSWORD` (8 to 63 characters: the password of the controller's own setup Wi-Fi). Then set `CONFIG_CHECKED` to `1`.

`device_config.h` is your own file: **an update of the project never contains it**, so the sketch can never go back to placeholder pins (that is what the example file and the
`CONFIG_CHECKED` guard are for). Keep it with your keys. It holds the setup password: do not commit or share it (the `.gitignore` in the project lists it).

Also in `garden_valve.ino` itself: `DEFAULT_MAX_RUN_SEC` and `DEFAULT_MAX_DAILY_SEC` (3 h).
There is no OTA password any more: network updates are opened by the server for each update (docs/05) and need a signed `.bin.signed`.

Guides: docs/06-USB-Flashing-Guide.md and docs/05-OTA-Guide.md.
