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

## D2. Controller setup network
- [ ] `GardenValve-Setup` asks for a password to join (your `SETUP_AP_PASSWORD`); a wrong one is refused.
- [ ] Open the setup page again: the System password field is **empty**, and View Source of the page shows no password. Saving with that field empty keeps the old password (the controller still connects).
- [ ] Switch your home router off, power the controller on: after about 30 s `GardenValve-Setup` appears (with a password). Switch the router on: within a few minutes the controller connects by itself.
- [ ] A Start command with no duration (for example `mosquitto_pub ... '{"cmd":"on","id":"aaaaaaaa","exp":<future time>}'` as the backend) is refused with reason `bad` (valve stays closed).

## E. Internet access and login
- [ ] On mobile data, `/api/health` and `/api/ip` work; `/api/ip` shows `"ip_rules_active": true`.
- [ ] Sign in from the app over mobile data.
- [ ] Five wrong passwords from one address blocks it (use a spare phone or hotspot, not your main one).
- [ ] `noyyal-admin blocked` lists it, `noyyal-admin unblock <ip>` frees it.
- [ ] A locked account says "try again in N seconds", and a user name that does not exist says the same after 5 tries.
- [ ] Five wrong "current password" entries in Change password block the address too, and `noyyal-admin audit` shows them as "Wrong current password".
- [ ] A blocked address becomes free by itself after 24 hours (or `noyyal-admin unblock`).
- [ ] `curl -s -o /dev/null -w '%{http_code}\n' -H 'content-type: application/json' --data-binary @<a 100 KB file> https://<server>.<tailnet>.ts.net:10000/api/login` prints `413`.
- [ ] `ls -ld /var/lib/garden` shows `drwx------` and `ls -l /var/lib/garden` only `-rw-------`.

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

## I. Firmware updates from the server
- [ ] `noyyal-admin flash <id> <file> --dry-run` passes, then the real flash works.
- [ ] A wrong OTA password fails safely.
- [ ] The valve is closed during the flash.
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
