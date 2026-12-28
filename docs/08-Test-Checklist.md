# 8. Test checklist (before you rely on it)

Tick each line. Start with **A**, with the valve closed or the water supply off. If something fails, note what you pressed, what you saw
and the time; `noyyal-admin audit` and `sudo journalctl -u garden-backend -n 50` usually show what happened.

## A. Valve safety
- [ ] Start 1 minute from the app: the valve closes by itself at 1 minute.
- [ ] Press Start again while running: "Already watering", and the timer is **not** extended.
- [ ] Press Stop mid-run: valve closes, the app shows "Confirmed by the controller: valve closed".
- [ ] Set the maximum water time small (1 min, as admin): a longer Start is refused; a schedule longer than it is rejected.
- [ ] Pull the controller's power during a run: valve closed after power returns, watering does not resume (catch-up off).
- [ ] Turn off the server or Wi-Fi during a run: the valve still closes at the timer.
- [ ] Press Start while the controller is offline: the app says the system is offline.
- [ ] Unplug a controller and wait 2 minutes: the app shows it **Offline** and Start is not offered (this must also hold after a server restart; it no longer depends on the broker's last-will message).

## A2. The relay is silent when off (do this before the valve is connected, and again after any wiring change)
- [ ] Valve disconnected, controller powered, relay off: **no clicking at all** for 10 minutes. Listen, and watch the relay's green LED.
- [ ] Press Start and Stop 20 times (leave more than 10 s between presses): exactly one click on and one click off each time, and nothing in between.
- [ ] Leave it powered for 24 hours in the place it will live. No click at all, and `noyyal-admin status <id>` shows `Relay changes since boot` equal to 2 x the number of presses (plus 1 for the boot).
- [ ] If the relay ever clicks while `Relay changes since boot` stands still, it is the hardware (supply, module or wiring), not the firmware: do not connect the valve.
- [ ] Reconnect the valve only when all of the above is clean, and stay for the first real run: Stop must close the water and the relay must stay silent afterwards.
- [ ] With the independent cutoff fitted (docs/03), try a Start outside its window: the valve must not open.

## B. Command acknowledgements
- [ ] Start shows "Sent...", then "Confirmed by the controller".
- [ ] Just after power-on (clock not set yet), Start gives "clock is not set yet".
- [ ] Controller unplugged while you press Stop: after about 20 s it says "No answer from the controller".

## C. Schedules and power cuts
- [ ] A schedule for 2 minutes from now starts on time and stops at its duration.
- [ ] Three schedules can be saved; a fourth is refused.
- [ ] A disabled schedule does not run.
- [ ] Power cut across a schedule time with catch-up off: that run is skipped.
- [ ] Same with catch-up on, power back inside the window: it waters for the time that is left.
- [ ] Power back after the window: nothing runs.
- [ ] Restart the server during a schedule: the controller still runs it.

## D. Encryption and broker
- [ ] Serial monitor says `MQTT connected (TLS)`.
- [ ] From another LAN machine, `mosquitto_pub -h <server LAN ip> -p 1883 ...` is refused.
- [ ] A controller cannot command itself: with `mosquitto_sub -h 127.0.0.1 -u backend -P <pw> -t 'garden/<id>/cmd'` running, publishing to that topic as the controller
      (`mosquitto_pub -h <server LAN ip> -p 8883 --cafile /etc/mosquitto/certs/garden.crt --insecure -u <id> -P <pw> -t garden/<id>/cmd -m '{}'`) shows nothing.
- [ ] The controller reconnects after: a Mosquitto restart, a Wi-Fi drop, a server reboot.
- [ ] Watch free memory/resets in the serial monitor for a few hours.
- [ ] Port 8883 answers on the LAN card only: `sudo ss -ltnp | grep 8883` shows `<LAN address>:8883`, not `*:8883`, and from another device on the tailnet `openssl s_client -connect <server tailnet ip>:8883` is refused.
- [ ] A controller cannot take over another client: `mosquitto_sub -h <server LAN ip> -p 8883 --cafile /etc/mosquitto/certs/garden.crt --insecure -u <id> -P <pw> -i garden-backend -t 'garden/<id>/state' -W 5`
      connects, and the backend stays connected: `curl -s http://127.0.0.1:8765/api/health` still says `"mqtt":true` and the app still updates. (Without `use_username_as_clientid` the real backend would be dropped.)
- [ ] After `sudo systemctl restart mosquitto`, `noyyal-admin list` and `noyyal-admin flash <id> <file> --dry-run` work while `/api/health` keeps `"mqtt":true`.
- [ ] A message over 4 KB is refused by the broker (`message_size_limit`), and `openssl s_client -connect <server LAN ip>:8883 -tls1_1` fails (TLS 1.2 only).
- [ ] Oddly shaped messages do not hurt the backend: as the controller's login (docs/08 D, ACL check), publish `python3 -c "print('['*2000+']'*2000)"` to `garden/<id>/state`; afterwards `sudo journalctl -u garden-backend -n 20` shows at most a "could not be processed" line and the app still updates the system's status.

## D1. Daily water limit
- [ ] Admin, system settings: "Maximum water per day (hours)" shows 3. Set it to 0.05 (3 minutes) for the test.
- [ ] Start a 2 minute run, let it finish, then Start another 2 minutes: it runs only about 1 minute and stops by itself ("daily water limit was reached").
- [ ] A third Start is refused: "The daily water limit ... is used up". The app's info line shows `Per day ... (0 s left)`.
- [ ] A schedule at that time does not open the valve (Serial Monitor: `daily limit`).
- [ ] Saving three schedules that add up to more than the limit on one day is refused with a message.
- [ ] Unplugging and replugging the controller gives a fresh 24 hours. Set the limit back to 3 hours afterwards.
- [ ] Change the server's clock or switch the schedule time by hand: the limit does not change (it does not use the clock).

## D2. Controller setup network
- [ ] `GardenValve-Setup` asks for a password to join (your `SETUP_AP_PASSWORD`); a wrong one is refused.
- [ ] Open the setup page again (the setup page has only Wi-Fi, Setup and Exit; no Erase, Update or Info): the System password field is **empty**, and View Source of the page shows no password. Saving with that field empty keeps the old password (the controller still connects).
- [ ] Switch your home router off, power the controller on: nothing appears for about 4 minutes, then `GardenValve-Setup` appears (with a password). With the router starting slowly (about 150 s) the controller joins your Wi-Fi by itself and the setup network never appears.
- [ ] A Start command with no duration (for example `mosquitto_pub ... '{"cmd":"on","id":"aaaaaaaa","exp":<future time>}'` as the backend) is refused with reason `bad` (valve stays closed).

## D3. Setup portal and signing (join `GardenValve-Setup` from a PC or phone; hold the setup button (`PORTAL_PIN` in `device_config.h`) to GND at power-on to open it)
- [ ] The Serial Monitor shows `Firmware updates must be signed` **before** the Wi-Fi/portal messages.
- [ ] In the portal, `http://192.168.4.1/update`, `/u`, `/erase`, `/info` and `/restart` all answer "Not found" (404). The portal's main page shows only Wi-Fi, Setup and Exit.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' -F "update=@garden_valve.ino.bin" http://192.168.4.1/u` prints `404` and the controller still runs the old firmware afterwards.
- [ ] A network update with a **correctly built but unsigned** `.bin` (`noyyal-admin flash ... ` refuses it, so try `espota.py` by hand inside an open window) is rejected by the controller; its serial output shows an update error and the old firmware keeps running.

## E. Internet access and login
- [ ] On mobile data, `/api/health` shows only `{"ok":true}`; `/api/ip` with a sign-in token shows your address and `"ip_rules_active": true`, and without a token it says "Not signed in".
- [ ] `curl -s http://127.0.0.1:8765/api/health` on the server shows `mqtt` and `version` as well.
- [ ] Sign in from the app over mobile data.
- [ ] Five wrong passwords from one address blocks it (use a spare phone or hotspot, not your main one).
- [ ] Many wrong passwords sent at the same moment do not get more than 5 checks: from your PC, `for i in $(seq 1 40); do curl -s -o /dev/null -w '%{http_code} ' -H 'content-type: application/json' -d '{"username":"nobody","password":"x"}' https://<server>.<tailnet>.ts.net:8443/api/login & done; wait` shows at most five `401` and then `403`/`429`. (This blocks your own address for 24 h: use `noyyal-admin unblock` afterwards.)
- [ ] The same `/api/ip` call (with your token) with `-H 'X-Forwarded-For: 1.2.3.4'` still shows your real address.
- [ ] `noyyal-admin blocked` lists it, `noyyal-admin unblock <ip>` frees it.
- [ ] The sign-in lock is per address: after 5 wrong passwords for your admin name from a spare network, your own phone can still sign in as that admin.
- [ ] A name with odd characters (`curl -d '{"username":"a\u001b[31mb","password":"x"}' ...`) is logged as `invalid-name`, and `noyyal-admin audit` shows no control characters.
- [ ] `curl -s http://127.0.0.1:8765/api/health` shows `"logins_without_address":0`; the same call with `-H 'X-Forwarded-For: 1.2.3.4'` returns only `{"ok":true}`.
- [ ] A locked account says "try again in N seconds", and a user name that does not exist says the same after 5 tries.
- [ ] Five wrong "current password" entries in Change password block the address too, and `noyyal-admin audit` shows them as "Wrong current password".
- [ ] A blocked address becomes free by itself after 24 hours (or `noyyal-admin unblock`).
- [ ] Flood brake (needs a spare network that your phones do not use, for example a hotspot on another phone). A real flood of 60 needs many addresses, so make the limits small for this test:
      add `GARDEN_LOGIN_FLOOD_MAX=10` and `GARDEN_IP_FAIL_MAX=100` to `/etc/garden/backend.env` and `sudo systemctl restart garden-backend`. From the spare network send 15 failed sign-ins with different made-up names:
      `for i in $(seq 1 15); do curl -s -o /dev/null -w '%{http_code} ' -H 'content-type: application/json' -d "{\"username\":\"nobody$i\",\"password\":\"x\"}" https://<server>.<tailnet>.ts.net:8443/api/login; done`.
      The first 10 answer `401`, the rest `429` ("Sign-in is limited for a few minutes").
- [ ] While the brake is on, your normal phone on its usual network (it signed in within 30 days) still signs in. `noyyal-admin audit` shows one "Many failed sign-ins" line and the made-up names, not more than 20 an hour, and a summary line within the hour.
- [ ] Afterwards remove the two lines from `backend.env`, run `sudo systemctl restart garden-backend` and `noyyal-admin unblock <the spare network's address>` if it was blocked.
- [ ] About 10 minutes after the last attempt the brake ends by itself.
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' -H 'content-type: application/json' --data-binary @<a 100 KB file> https://<server>.<tailnet>.ts.net:8443/api/login` prints `413`.
- [ ] `ls -ld /var/lib/garden` shows `drwx------` and `ls -l /var/lib/garden` only `-rw-------`.
- [ ] One user pressing Start/Stop (or saving settings) more than 30 times in a minute gets "Too many requests"; normal use never does.
- [ ] `sudo sqlite3 /var/lib/garden/garden.db "select substr(pw_hash,1,18) from users"` shows `scrypt$32768$8$3$` for users who signed in or changed their password since 1.0.4.
- [ ] `systemctl show garden-backend -p ProtectProc -p RestrictAddressFamilies` shows `invisible` and the four families, and the service is running (`systemctl is-active garden-backend`).

## F. Users and permissions
- [ ] A new regular user sees no systems.
- [ ] After access is granted they see only that system and have no admin button.
- [ ] They cannot change name, maximum water time, timezone or catch-up; they can edit schedules and Start/Stop.
- [ ] Removing access makes the system disappear from their list.
- [ ] Changing your own password signs out your other sessions.
- [ ] An admin can reset another user's password.

## G. Notifications
- [ ] A manual Start notifies the other users with access (and you if someone else pressed it).
- [ ] A scheduled run sends "started" and "stopped".
- [ ] A user switching a system's notifications off stops only their own; the admin's switch is separate.
- [ ] A user without access receives nothing.
- [ ] After sign-out a phone no longer receives that user's notifications.
- [ ] Works with the app open, closed, in the background, and after the phone restarts.

## H. Systems and deletion
- [ ] Add a system and flash its controller: it shows Online.
- [ ] Use "New controller password" on it: the old one stops working; the controller reconnects with the new one.
- [ ] Delete a system: it leaves the list; the controller goes offline; `mosquitto_sub ... --retained-only -W 3` shows nothing for it.
- [ ] Delete a user: their sessions end.

## I. Firmware updates from the server (docs/05)
- [ ] `noyyal-admin flash <id> <file>.bin.signed --dry-run` passes, then the real flash works.
- [ ] A plain unsigned `.bin` is refused by `noyyal-admin flash` ("Expected a signed firmware file").
- [ ] Firmware signed with a **different** key (make a throwaway key pair) is uploaded but rejected by the controller: it keeps its old version and keeps working. (The Serial Monitor shows a firmware update error.)
- [ ] With no flash running, a plain `python3 espota.py -i <controller ip> -p 8266 -a anything -f <file>` from another LAN machine gets no answer and no update (the update service is not even running while no window is open).
- [ ] Flash while the valve is open: refused ("The valve is open").
- [ ] The valve is closed during a real flash, and the update window closes by itself afterwards (Serial Monitor: `Network update window closed` after 5 minutes if no update ran).
- [ ] The new firmware version shows in the app and in the activity log.

## J. Activity log
- [ ] Admin, Activity lists commands with their confirmation, watering start/stop, settings changes, sign-ins, failed sign-ins, blocks.
- [ ] `noyyal-admin audit` shows the same.
- [ ] A deleted system still appears by name in old lines.

## K. App
- [ ] Launcher icon and notification icon look right, in light and dark mode.
- [ ] The app title is "Noyyal"; the server field starts with `https://`.
- [ ] Rotating the phone, dark mode and returning from the background all behave.
- [ ] Airplane mode gives a clear error, not a crash.
- [ ] From outside your LAN (mobile data, IPv6 if you have a global address) port 8883 is not reachable.
- [ ] Creating a system named only spaces is refused ("The name cannot be empty"); a name with leading/trailing spaces is saved trimmed.
- [ ] More than 10 create/rotate/delete actions within an hour are answered with "Too many system changes" (try rotating the same test system's password repeatedly).
- [ ] Controller: send the same Start twice by repeating one published command id (`mosquitto_pub -h 127.0.0.1 -p 1883 -u backend -P ... -t garden/<id>/cmd -m '{"cmd":"on","id":"test0001","exp":<now+30>,"duration":20}'` twice, with the valve stopped in between): the second is ignored (serial monitor: "id already seen").
- [ ] Two schedules at the same time (06:00 and 06:00) are refused with a message naming both; 06:00 for 10 minutes followed by 06:10 is accepted.
- [ ] With two phones open on the same system, save a schedule on one, then on the other without refreshing: the second shows "changed by someone else" and reloads.
- [ ] An admin changes the maximum water time while a user saves a schedule (try both quickly): the lower maximum is still there afterwards.
- [ ] Reset a user's password in the app: that user's phone no longer gets watering notifications (sign in again to get them back).
- [ ] Delete a test system while the controller is switched off: the app warns that an offline controller keeps its schedules.
- [ ] Controller (serial monitor): publish an old, lower settings version for a system; the controller ignores it ("Config" line does not appear).
- [ ] A new password that is short, common ("Password123!") or contains the user name is refused, in the app and with `noyyal-admin create-user`.
- [ ] After changing a password, the old session on another phone is signed out within seconds (not after 30 minutes).
- [ ] After 10 wrong passwords for one name from different addresses, only addresses that signed in before can still try that name (activity log: "Many failed sign-ins ...").
- [ ] Create and delete a system on a slow connection: the app waits (up to 90 s) instead of saying "server did not answer".
- [ ] Typing `NaN` or `Infinity` as a number in the settings dialog or the schedule editor shows the "enter a number" message instead of crashing.
- [ ] After restarting the backend while a controller's valve was open and reported earlier, no "Finished (timer)" notification arrives.
- [ ] `sudo -u garden sudo -n /usr/local/sbin/garden-broker-user del g12345678` is allowed by sudo (it then reports an unknown id or does nothing), and `... del g12345678 extra` and `... del ../x` are refused by sudo.
- [ ] With push notifications set up, stop the server's internet access for a minute (or point `GARDEN_FCM_CREDENTIALS` at a file that cannot reach Google) and water: the activity log still shows "started" and "stopped" at once.
- [ ] Entering `1e307` as the maximum water time in the app shows a message and does not crash.
- [ ] Two phones open the same system. On phone A open a schedule to edit it and wait; on phone B change a setting and save; then save on A: A is told the settings changed and nothing is overwritten (also for the system settings dialog).
- [ ] Press Start, and while it is still working press Stop: Stop reacts at once.
- [ ] A run started by "Catch up after a restart" shows "Resumed by a schedule after a restart".
- [ ] Your own row in the Users tab has no "Set password" or "Delete user".
- [ ] Typing the server address as `HTTPS://name.ts.net:8443` works; `http://...` is refused.
- [ ] `mosquitto_pub -h <server LAN ip> -p 8883 --cafile /etc/mosquitto/certs/garden.crt --insecure -u backend -P <backend password> -t garden/x/cmd -m '{}'` is **refused** (not authorised): the `backend` login works only on port 1883.
- [ ] `ls -l /etc/mosquitto/passwd /etc/mosquitto/passwd-backend` show `-rw-r----- mosquitto mosquitto`, also after you follow docs/07 section 2 to change the backend password. The broker keeps running afterwards.
- [ ] Sign in on two phones, sign out on one right after it refreshed: the other phone stays signed in; the signed-out token cannot be reused.
- [ ] Pull the power from a controller while the app saves new settings (repeat a few times): afterwards it still connects to the server without showing its setup page.
- [ ] A controller restarted a few seconds after a schedule's start minute does not start that schedule again (serial monitor shows no "Schedule" line); one restarted before that minute starts it normally.
- [ ] (1.0.52 firmware, once) The daily budget survives a network update: water for a minute, check the daily time left in the app, run `noyyal-admin flash`, and compare. It must be the same minus nothing more (before 1.0.52 the count started again from zero). The update that installs 1.0.52 itself still resets it once.
- [ ] (1.0.52 firmware, once) Stop cancels a waiting schedule: set a schedule for the next minute while a manual run is open, press Stop within 10 s of the schedule's minute, and check the valve stays closed.
- [ ] (1.0.53 firmware, once) A waiting schedule that is replaced does not start the other one: with a manual run open, edit schedule 1 (so it is a different one) inside the 10 s after the minute it was due, and check the valve does not open when the run ends (the Serial Monitor says "changed or switched off: not started").
- [ ] (1.0.55 firmware, once) A skipped schedule is reported: start a manual run, set a schedule for the next minute so it is due while the run is open (it is skipped after its 10 s wait), then within a minute open the app's history. After the next hour boundary (or the first line) it should say "1 scheduled run(s) did not start: the valve was still open ...". The Serial Monitor says "Skipped: busy". If the sketch does not compile on `noteSkip`, tell me.
- [ ] (1.0.56 firmware, once) Setup values survive a failed connection: open the setup page (hold the portal button), submit only the Setup parameters (system ID or server) without choosing a Wi-Fi network, then leave with Exit or wait for the timeout. After the restart the setup page should show the new values. If it does not, tell me.
- [ ] (1.0.57 firmware, once) Schedules wait for the broker's settings: with catch-up on, switch off a schedule in the app while the controller is unplugged (the app shows it as not applied), then power it on shortly before that schedule's time or within its catch-up window. The valve must stay closed. The Serial Monitor shows the config being applied first. With the broker stopped, a controller must still start its schedules about 20 s after the clock is set.
- [ ] (before each firmware release) Compile the sketch with `arduino-cli compile --fqbn esp8266:esp8266:d1_mini Firmware/garden_valve` (or the Arduino IDE's Verify) before flashing: the firmware tests only read the source text and do not catch a build error.
- [ ] (once, the broker helper) Create a throwaway system, rotate its password, and check that the controller list still shows the old systems connected and `ls -l /etc/mosquitto/passwd` still says `mosquitto mosquitto` with mode `-rw-r-----`; then delete the throwaway system.
- [ ] (once) With the OTA window open for a test controller, an **unsigned** `.littlefs.bin` upload is refused. If it is accepted, report it: filesystem updates are then not covered by the signature check. (1.0.50 firmware: any filesystem upload is now refused at once, before anything is written, and the Serial Monitor says "Network update refused: only firmware images are accepted"; afterwards the controller restarts with `settings.json` intact. That block is not yet compiled or tried: if the sketch does not compile on `getCommand`, remove it from `setupOta()` and tell me. Also confirm that a normal signed firmware update still works.)
- [ ] After building the app: `adb shell dumpsys package com.example.noyyal | grep -i usesCleartext` does not show cleartext traffic as allowed.
- [ ] Resetting another user's password in the app asks for your own password and the new one twice; a wrong own password is refused; resetting your own account there is refused.
- [ ] With three daily runs of 1 h and a 3 h limit the app refuses the plan; with a 4 h limit it saves.
- [ ] (only if you turned on `USE_SERVER_NTP`) `sudo chronyc clients` lists a controller after it starts; with chrony stopped the controller still gets its time from the internet.
- [ ] Schedules Monday 22:00 for 2 h and Tuesday 20:00 for 2 h with a 3 h daily limit are refused with a message that names the Tuesday run.
- [ ] After 5 wrong passwords from your phone's address (use a spare network), a phone that was already signed in from that address still works after its 30-minute token runs out; only signing in is refused.
- [ ] Rotate a system's password on a slow connection: the app waits and shows the new password.
- [ ] While `noyyal-admin flash` uploads, `ps aux | grep espota` in a second window shows no password.
- [ ] `garden-make-cert` with a damaged key file stops with an error message and writes no `server_key.h`.
- [ ] Copying a new system's password: after a minute the clipboard no longer holds it (while the app is still open).
- [ ] `adb shell dumpsys package com.example.noyyal | grep -i allowBackup` does not list `ALLOW_BACKUP` (or: Android Settings shows no cloud backup for the app).
- [ ] In the portal, open every address your installed WiFiManager version serves (look in its `WiFiManager.cpp` for the `server->on("/...")` lines, or try `/status`, `/wifisave`, `/param`, `/paramsave`, `/exit`, `/close`): the dangerous ones (update, erase, restart, info, status) answer 404, and only Wi-Fi/Setup/Exit remain.
- [ ] Token reuse (from the server, use a spare test user): `read -rsp 'Password: ' PW; echo` then `R1=$(PW="$PW" python3 -c 'import json,os;print(json.dumps({"username":"<user>","password":os.environ["PW"]}))' | curl -s -X POST http://127.0.0.1:8765/api/login -H 'Content-Type: application/json' -d @- | python3 -c 'import sys,json;print(json.load(sys.stdin)["refresh_token"])')`, then refresh it once (`curl -s -X POST http://127.0.0.1:8765/api/refresh -H 'Content-Type: application/json' -d "{\"refresh_token\":\"$R1\"}"`, note the new token as `R2`), wait 40 seconds, and refresh `R1` again: it answers 401, `R2` now answers 401 too, a phone of the same user signed in separately keeps working (but its push notifications stop until the app is opened again), and the activity log shows "A used-up sign-in token ... was presented again".
- [ ] A saved setting survives a power cut (1.0.46): change a system's maximum water time in the app, wait for "applied", unplug the controller, plug it in again, and after it is online check `noyyal-admin status`: "Settings version" is the new one and the maximum water time is the one you set.
- [ ] Deleting an online system wipes its schedules (1.0.46): give a spare controller a schedule, delete its system in the app, then watch the controller's serial monitor: it applies the empty configuration and does not receive another one. (Without the serial monitor: after the delete, reconnect it as a new system with the same data and check that it has no schedule.)
- [ ] Open a system, go back: the list of systems keeps updating (it pauses only while another screen is in front).
- [ ] (optional) On an Android phone, change the lock screen type, then open the app: it opens at the sign-in screen, not a blank or crashing screen.
- [ ] Stop always works: in the app press Start (offline controller is fine for this test) more than 30 times quickly, or run 35 Start calls from `curl` with your token; the 31st Start gets 429 ("Too many requests"), a Stop right after still goes through.
- [ ] Admin settings: change only the system's name; the maximum water per day does not change (set it to 1h 20 min = 1.33 h first, then rename, and look at the info line). Changing nothing and pressing Save sends nothing.
- [ ] Type a wrong server address that is a normal website (for example `https://example.com`) on the sign-in screen: a message appears ("could not be read" or similar), the spinner stops.
- [ ] Change password to the same password: refused with a message.
- [ ] OTA window closes properly (docs/05): start a real flash that you then cancel (or open a window and do not upload), wait for the window to end (the serial monitor prints "Network update window closed: restarting once the valve is closed", then the controller restarts). While the controller is running normally, `espota` must get no answer at all ("No response from device"): the update service is not running outside a window. Then start another flash: it must work again (a new window means a new start).
- [ ] A second window in the same start-up: open a window (a flash that fails or is cancelled), then run `noyyal-admin flash` again within the 5 minutes. The controller refuses once and restarts ("A window was already used since this start-up"); run the command again after about a minute and it must work.
- [ ] `grep NoNewPrivs /proc/$(systemctl show -p MainPID --value garden-backend)/status` says `0`, and adding a system in the app works (no "Could not update broker credentials").
- [ ] The ceilings: in the app set a system's maximum water time to 150 minutes, and its maximum water per day to 7 hours: both are refused with a message. 120 minutes and 6 hours are accepted.
- [ ] Heap watch (one week): `noyyal-admin status <id>` now and then (or after a few days; it prints the last report without putting any password on a command line): `heap` and `maxBlock` should wander around a steady value (heap about 20000 to 30000 bytes with TLS). A number that keeps falling day after day means a memory leak: report the numbers.
- [ ] First connect of a new controller: the serial monitor shows `MQTT connected (TLS)` after a second or two (the signature check takes about a second). A failure after about 70 ms with "TLS error 27" means the key is being read wrongly: report your ESP8266 core version.
