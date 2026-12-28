# Changelog

## 1.0.57
**Backend, documentation and a small firmware change that is not yet compiled or tried** (from the review of 1.0.56). No app change.
* **The reuse alarm can no longer be flushed away.** Only the newest 3,000 used-up refresh tokens per user were kept, so a holder of a copied token could use it, refresh in a loop for about 5 hours and push the original out; the phone's later refresh then got a plain "Session expired", no `token_reuse` line, and the copy lived on. Now used-up tokens over the cap are forgotten only when older than 7 days; a pile of recent ones ends the chain that holds most of them and writes `token_chain_flood`. Each chain is also limited to 30 refreshes an hour (a phone makes 2), so flooding takes days. (Dropping any chain over the cap, as suggested, would have signed out real phones: two phones reach 3,000 used tokens in about a month.)
* **The per-name sign-in brake no longer turns into a 24-hour address block.** Each refused try counted as a wrong password, so the owner typing the right one five times from a new address was blocked. Refused tries are given back; the slow dummy password check they still run is capped at 20 per address per 15 minutes (after that they are refused at once).
* **Skipped-schedule counts are flushed hourly** by the clean-up, not only when another skip happens.
* **Firmware (not yet tried): schedules and catch-up wait for the broker's settings,** up to 20 s after the clock becomes valid, so a schedule switched off while the controller was off cannot water once from the older copy in flash. Without a broker they start after the 20 s.
* **Docs:** Known limits describe the flood rule and the name brake; docs/08 gets a check for the firmware wait.

## 1.0.56
**Backend, broker helper, app, documentation and a small firmware change that is not yet compiled or tried** (from the review of 1.0.55).
* **The test suite passes on a clean install again.** 1.0.55's sign-in and password-change limiters were not reset between the API tests, so user ids that repeat across tests ran past 20 sign-ins an hour and 26 tests got 429; the install guide stops you there. Both are reset in `setUp`, the test that signs in 23 times on purpose has a higher limit, and a new test fails if any limiter in `app.py` is missing from `setUp`.
* **Rejected new passwords no longer use up the password-change budget.** The 5-an-hour limit was counted before the same-password check and the password policy, so five rejected tries locked out a correct one for an hour. It is counted after the policy check. A regression test covers it.
* **Broker helper: deleting a login that is not there is not an error.** After a partial restore, `garden-broker-user del` exited 1, the system was already gone from the database, and the app showed a failure that could never be fixed by repeating it. The helper must be installed again.
* **App: Stop no longer re-enables the buttons while a Start or save is still running** (in-flight requests are counted).
* **Firmware (not yet tried): values typed on the setup page are saved before a failed-connection restart.** `startWifi` restarted before `saveSettings()` when the portal timed out or was left with Exit.
* **Docs:** `USE_SERVER_NTP` and `WIFI_CONNECT_TIMEOUT_SEC` are in `device_config.h`, not the sketch (three places); docs/02 says the app stays on HTTPS because it checks the address itself, not because of the manifest line; docs/08 gets the setup-page check and a compile step before each firmware release; the update section reminds you to check the password file owner before upgrading Debian or Mosquitto.

## 1.0.55
**Backend, app, documentation and a small firmware change that is not yet compiled or tried** (from the review of 1.0.54).
* **A live status report is dated by the server's clock.** The controller's own time stamp was trusted when it was within five minutes of the server's, so a controller whose clock was off by a few minutes showed wrong "Finished" times and a wrong online state. Only a stored (retained) report keeps the controller's time. The clock warning in the log now also appears for differences over 5 minutes and says status times may be wrong.
* **Unknown refresh and sign-out tokens no longer take the database write lock.** They are answered from a plain read (401 / 204); `refresh` takes its write lock only for a token that exists and re-reads the row under it.
* **Successful sign-ins and password changes are limited per user** (20 and 5 an hour, 429), so a stolen password cannot fill the 20 token slots or the log in a loop.
* **App: sign-out calls the server first**, then clears the notification registration (best effort), so closing the app early cannot leave the session open.
* **Skipped schedules are reported (firmware, not yet tried):** the controller counts schedules and catch-ups that did not start (`skips`, `skipWhy`); the backend writes at most one `schedule_skipped` activity-log line an hour per system, shown in the history.
* **Docs:** the README no longer says every Stop is merged (only while the valve is reported closed); the independent-cutoff advice is at the top of docs/06; the shared-server (FreePBX) note is at the start of docs/01; Known limits and docs/08 updated.

## 1.0.54
**Backend, app and documentation** (from the review of 1.0.53). Firmware: version number only.
* **The update instructions no longer let another local user get root (docs/03).** Every update section copied the new files to `/tmp`, then ran `sudo cp /tmp/*.py ...` and the tests as root; anyone with an account on the server (a taken-over FreePBX, say) could leave a `test_x.py` or a `jwt.py` there that was then copied in and run with root rights. The files now go to a private folder in your home directory (`~/noyyal-update`, mode 700), and the tests run as the service account (`sudo -u garden ... python -B -m unittest`). Firmware images for `noyyal-admin flash` go to `/srv/garden-fw`. A test fails if `sudo cp /tmp/` comes back.
* **Stop flooding while a controller is offline:** the Stop merge used "is a state known" and treated the text "offline" as online. It now uses the same freshness rule as Start, so a stale retained "online" (a broker crash) does not count either.
* **A Start during a delete is refused** (409 "This system is being removed"), like saving settings.
* **`.gitignore` also keeps a Firebase service-account file under its default download name** (`*-firebase-adminsdk-*.json`).
* **App: in-app notifications no longer depend on the token call.** The listener is attached first, so a failed token registration (no connection, backend down) cannot leave it unattached.
* **App: a password change no longer looks like a sign-out** to a poll that is on its way with the old tokens.
* **Docs:** the README says 60 s for a command's expiry; the catch-up limit now says any restart (crash, network update), not only a power cut.
* Looked at and left alone: nothing.

## 1.0.53
**Backend, broker helper, app and one small firmware change that is not yet tried** (from the review of 1.0.52).
* **Firmware: a waiting schedule starts only if it is still the same schedule.** A schedule that came due while the valve was open waits up to 10 s, remembered only by its slot; a new config inside that window could put another schedule there and open the valve for its duration. It now keeps a copy and starts only if time, days, interval and duration are unchanged.
* **A token thief can no longer hide the alarm by keeping the refresh limit full.** The per-user limit of 10 refreshes a minute is applied only where a new token is issued; the reuse check comes first, so a used-up token always ends its chain.
* **Stop and Start no longer wait for the activity log.** The `valve_command` line is written after the command has been published, and a failure to write it is only logged.
* **The first `Round14Tests` class was hidden by a second one of the same name** and never ran; renamed.
* **Broker helper:** an unreadable password file (grep exit status 2) now stops the change (and the existing undo restores the file) instead of replacing the file with one that holds only the new login.
* **Rotating a controller password re-checks the system after the slow password check** (no orphan broker login when it races a delete; 409 while it is being removed).
* **App:** a rotation that got no answer says the password may already have changed, like Add system.
* **Docs:** Known limits describe Mosquitto's coming requirement on the password file's owner; two docs/08 checks.

## 1.0.52
**Firmware (not yet tried on a board), app, backend and broker helper** (from the review of 1.0.51).
* **Firmware: a network update no longer wipes the daily water budget.** The update bootloader keeps its command at the start of the RTC user memory, where the budget was; a successful update overwrote it and the 24-hour count started again. The budget now sits in blocks 32 to 94 and the Wi-Fi retry marker in block 127. I could not confirm the bootloader's address from the core source here; the move is harmless if it was wrong. The update that installs this version still resets the count once.
* **Firmware: Stop now cancels a schedule that is waiting for the valve to close.** A schedule that came due while a run was open waits up to 10 s; Stop in that window closed the valve and the waiting schedule then opened it again.
* **App: a queued sign-out survives a backend that is down** (a 502 from the tunnel, a 429 or any 5xx keeps it queued, as an unreachable server does).
* **Broker helper: a controller's password is never on a command line.** `mosquitto_passwd -i` does not exist on the broker packaged with Debian 12, and the helper then used `-b`. It now writes `id:password` to a private temporary file with the shell builtin `printf`, hashes it with `mosquitto_passwd -U` and swaps it into the password file (the owner and mode are set afterwards as before). Not tested against a real broker here. The helper must be installed again (docs/03).
* **`noyyal-admin flash` no longer imports modules from the current folder** (`python -I`).
* **App: the System settings dialog scrolls** (it could overflow on a small phone with the keyboard open).

## 1.0.51
**Backend, app, documentation and one more firmware line that is not yet tried** (from the review of 1.0.50).
* **A copied refresh token is recognised however late it is used.** Used-up tokens were deleted after 3 days, so a copy used by a thief and then presented by the phone 4 days later looked like an unknown token (a plain 401, nothing logged) and the thief's session survived. Used-up tokens are now kept until they expire (at most 3000 per user), so the reuse is detected and the whole chain ends.
* **Deleting a system can no longer leave it with its schedules.** The system is read after the admin password check (it used to be read before the slow check), the wipe's version is `next_config_version(...)` (always newer than anything saved meanwhile), and saving settings or republishing is refused (409 "This system is being removed") while a system is being deleted.
* **A schedule shorter than 10 s now gets the named message** ("Schedule 2: duration ..."): the API field no longer rejects it first with a bare "greater than or equal to 10". The schedule editor in the app refuses it too. (The 1.0.50 note said the message named the schedule; it did not.)
* **A sign-out without a connection is no longer lost.** The app stores the pending sign-out (refresh token and notification token) and sends it the next time it starts with a connection. The 1.0.50 note that `deleteToken()` works offline was a claim I could not test; it needs a connection to Google as well, so it is only a best effort and the docs say so.
* **Stop merging uses the controller's state only while it is online** (an offline controller's last "valve on" no longer stops two Stops from being merged).
* **Firmware (not compiled, not tried):** when a network update is refused, an open valve is closed through the normal path first, so that the run is recorded as it really was.
* Docs: known limits and update note.

## 1.0.50
**Backend, app, documentation and one firmware change that is not yet tried** (from the review of 1.0.49).
* **A sign-in can no longer outlive a password reset.** The password check is slow; a reset that landed while it ran still got the old password a session (carrying the new token version, so the reset did not end it). The session is now issued only if the stored password is still the one that was verified (checked inside the same write transaction), otherwise "This password was changed just now. Sign in again" (401). The password-hash upgrade at sign-in and the password change (`/api/me/password`) are conditional on the same check, so neither can overwrite a reset (a change that loses answers 409). A refresh now takes the write lock before it reads its token, so a reset cannot slip in between reading the token and issuing the new one.
* **App: a refresh racing a sign-out or a password change no longer signs you out by mistake, or writes old tokens back.** The answer (success or 401) is applied only if the stored token is still the one the request was made with.
* **App: signing out also drops the phone's notification registration with Google (`deleteToken`)**, which works offline, so a sign-out without a connection no longer leaves notifications going to that phone.
* **Firmware (not compiled, not tried on a controller):** a network update that is not a firmware image (a filesystem upload) is refused in `onStart`, before anything is written. In core 3.1.2 a filesystem upload is written in place and the signature is only checked at the end, so a refused unsigned image had already overwritten `settings.json` and `config.json`. Check it with the controller at hand (docs/08); the version number is raised in step with the rest, but leave the controllers as they are until then.
* **OTA commands expire after 60 s** like Start commands (`flash.py` used 30 s): a controller clock 30 to 60 s ahead could start watering but refuse an update with `expired`. A test keeps the two numbers equal.
* **A schedule must run at least 10 s**, like a manual Start (a 1 to 9 s schedule only clicked the relay). A stored shorter schedule is reported by name the next time settings are saved.
* **Docs:** the 30 s expiry wording is now 60 s (docs/03, backend and firmware comments); known limits describe a schedule skipped while a manual run is open (it is logged only on the controller's serial monitor); the update note for this version.
* Looked at and left alone: `-DATOMIC_FS_UPDATE` (it changes how the whole update path writes, and nothing here can compile or test it).

## 1.0.49
**Backend and documentation** (from the review of 1.0.48). App and firmware: version number only.
* **A Stop can no longer be swallowed by the 1-second coalescing.** A Stop within a second of the previous one got the old command's id back and was not sent. If a schedule opened the valve in that second, the second Stop was lost. Now two Stops are merged only while the valve is reported closed.
* **Commands now expire after 60 s instead of 30 s.** The firmware refuses a Start whose expiry is past its own clock (`expired`) or more than 120 s ahead of it (`bad`), so with 30 s the clocks could differ by 30 s one way and 90 s the other; with 60 s it is 60 s both ways. Commands are never retained, so the longer window adds no replay risk. A controller clock that differs from the server's by more than 20 s is now logged as a warning (at most once an hour per system).
* **Refresh-token reuse can only end its own chain.** `drop_family` ignores an empty family (it would have ended every user's legacy tokens), and the reuse branch uses `family or token_hash` like every other call site. Not reachable today (the migration fills the family); now it cannot be.
* **Docs:** an address block also refuses admin confirmations and changing your own password (docs/03, docs/04; `noyyal-admin unblock`); docs/08's heap check uses `noyyal-admin status` instead of a password on a command line; docs/01 describes `GARDEN_SIGN_PUBKEY` (wrong-key images are refused before the upload); docs/02 says to restrict the Firebase API key to the package and the signing SHA-1; known limits: passwords are used as typed (no Unicode normalisation, because it would break existing hashes).
* Looked at and left alone: exempting confirmations from the address block (a stolen token plus guesses at the admin password is exactly what the block is for); the `mosquitto_sub -P` lines in the docs/08 isolation checks (test-only, already documented as visible in `ps`).

## 1.0.48
**Backend, app (one line) and documentation** (from the review of 1.0.47). Firmware: version number only.
* **A flood of Stops can no longer use up the Start history, or the reverse.** The 1.0.47 limit of 120 `valve_command` log lines an hour per system is now 60 for Starts and 60 for Stops, counted separately. Past the limit the commands are still carried out and only the log lines are left out, and one summary line ("N more Start/Stop commands were not listed individually") is written when the hour ends or at the next cleanup. Stop is still never limited or delayed.
* **A Start that was not needed is no longer a green "Confirmed".** It has its own status, `noop`, with the text "Already watering: your Start was not needed." The app shows it with a neutral icon (a one-line change); an older app shows the same text in the error colour.
* **Docs:** docs/06 has the flyback diode for relay-module builds (1N4007 across the valve, stripe to +12 V); docs/04 is back in step with the code (limits 7200 s and 21600 s, `admin_password` on create-system and delete-user, `every` and `anchor` in the schedule, `relayOps`, `rst`, `heap`, `maxBlock` and the ack reasons `too_short`, `too_soon`, `no_key`, `restarting`, the `noop` status, the current health version); docs/07 says 24 hours for a lost refresh answer and that `.gitignore` lists `backend.env`; the backup command in docs/03 uses an explicit home path; docs/01 and docs/03 say that the first lock is trust on first use, that the unpinned tools are not part of the service, and the update steps install from the lock by default; known limits describe a logout without a connection.
* Looked at and left alone: nothing queued for a logout that cannot reach the server (more state for a rare case).

## 1.0.47
**Backend and documentation** (from the review of 1.0.46). No app change; the firmware changes only its version number.
* **Test fix:** the 1.0.46 tests of the delete fix used a test double whose `retiring` set was a bare mock, so they could not work. The double now has a real set (and `retire_device` fills it). The product code was already correct.
* **The activity log keeps its real history under a flood of commands.** `valve_command` lines are now limited to 120 an hour per system (Stops were already limited to one per 5 s). Past that the commands are still carried out; only the extra log lines are left out.
* **Two Starts that cross are no longer shown as a failure.** If two people (or an API client) start the same system at nearly the same moment, the controller refuses the second ("already watering") and the app used to show that refusal for 10 minutes although the valve was open. It now shows "Confirmed by the controller: valve was already open."
* **Docs:** docs/03 known limits say that a service on the same computer (FreePBX) that is taken over can reach loopback-only listeners, and what to do about it; docs/01 names `httpx2` as the alternative test client when the pinned Starlette asks for it.

## 1.0.46
**Backend, firmware and documentation** (from the review of 1.0.45). No app change.
* **Fixed: deleting an online system could bring its schedules back.** The delete sends the controller an empty configuration with the next version number and gives it 1.5 s to apply it. The controller then reports that higher version, which the backend's "the database was restored from a backup" healing took for a stale database: it raised the version and published the stored settings, schedules included, while the controller was still connected. The controller ended up with its old schedules and no server. A system that is being deleted is now left alone by the healing (it is released again if the delete fails). Water limits, the daily limit and any independent cutoff always bounded this.
* **Firmware: a configuration that cannot be saved is no longer reported as applied.** `saveConfig()` and `saveSettings()` now say whether the write worked. The valve follows a new configuration at once either way, but the state report names the version that is on flash, so the app shows "applied" only for a configuration that survives a power cut. A failed save is retried once a minute and logged on the serial monitor.
* **Firmware: the old file is no longer deleted before the new one is in place.** Where LittleFS refuses to replace a file by renaming over it, the old file is moved aside to `.bak` and put back if the new one cannot be placed; a write that is cut short or fills the disk is detected (the number of bytes written must match). At start, a missing or unreadable `config.json` or `settings.json` is read from its `.bak`.
* `noyyal-admin`'s hint about the firmware folder uses `$USER` instead of a fixed user name.
* **Docs:** the `curl` login examples in docs/01, docs/04 and docs/08 build the JSON with Python, so a password containing `"`, `\` or `%` works (the 1.0.43 `printf` version broke on those); the outdated "tests never run against FastAPI" warning is gone; docs/03 has a backup cleanup line (30 days) and notes that backups hold password and token hashes; the known limits say that admin confirmations count toward the 24-hour address block, that the API accepts intervals the app does not offer, and describe the save hardening; two new checks in docs/08 (a setting survives a power cut; deleting an online system wipes its schedules).
* Looked at and left alone: lowering a limit is refused while a schedule is longer than the new limit (the message names the schedule; silently shortening a watering plan would be worse).

## 1.0.45
**Backend, one firmware compile-time check, and documentation** (from the review of 1.0.44). No app change.
* **A lost refresh answer is forgiven for 24 hours only.** 1.0.40 let a used-up token be redeemed again as long as the phone had not used its new one, and nothing bounded that except the 3-day cleanup of old tokens. Now it works only within 24 hours of the token's use; later, the token is treated as reused (the chain ends and `token_reuse` is logged) as before. A phone that stays offline for more than a day after a lost answer signs in again. The address that redeems a late retry is no longer recorded as a "known address" (which exempted it from the sign-in brakes for 30 days).
* **A garbage forwarded address no longer switches the per-address rules off.** If a request carries an `X-Forwarded-For` header but uvicorn takes no usable address from it, the request used to get no address and so skipped the 5-wrong-passwords block and the sign-in brakes. All such requests now share one bucket, `invalid-address`, to which those rules apply, and it is never recorded as a known address. Requests without the header behave as before. With Funnel the real address is always the rightmost entry, so you should never see this; if `/api/ip` ever shows `invalid-address`, the proxy setup needs fixing (docs/01 has a second pass/fail check with a forged non-address value).
* **Firmware: a build whose `HARD_CEILING_SEC` is above 65,535 s is refused at compile time.** A schedule's duration is a 16-bit number, so a longer ceiling would have wrapped a long run to a shorter one. No behaviour change at the default of 2 hours.
* Environment numbers: `inf` is treated like a typo (falls back to the default), as `nan` already was.
* **Docs:** the known-limits wording for the floating relay input is now exact (it applies with `RELAY_FLOAT_OFF 1`; the example config uses `0`; if you use `1`, the independent cutoff is required); docs/07 shows the optional passphrase for the firmware signing key (`openssl genrsa -aes256`); the update steps for 1.0.44 to 1.0.45.
* Looked at and left alone: a partly accepted config is saved once per boot per version (by design: valid fields are kept, and a version is looked at only once); a "stopped" notification without a "started" after a dropped flood event (cosmetic, only under a forged flood); undisposed text controllers in the settings dialog (harmless; not worth an app rebuild); `bind_interface` (already checked in docs/01 with `ss -ltnp | grep 8883`).

## 1.0.44
**The stable build.** Backend and documentation only; no app change and no firmware change (only the version numbers).
* **Backend:** each entry in the list of systems sent to "set a user's systems" is limited to 32 characters. Before, a 5000-character value got past the input check and was echoed back in the "unknown system" error. Now it is refused at once (422) without being repeated. (Admin only and harmless; tightened for tidiness.)
* **Docs/03: a consolidated "Known limits" section** listing everything that was looked at, understood and deliberately left as it is, with the reason (watering safety, sign-in and sessions, server and network, firmware, app). The notes that were scattered through the update sections moved there.
* **Docs/06: use ESP8266 core 3.1.2** (pick the version in the Boards Manager; do not upgrade without re-testing the server connection), because the firmware reads the server key in a way that depends on that core.
* **Docs/03: the update steps copy every backend file**, so skipping a version cannot leave the server with mixed files (this happened between 1.0.42 and 1.0.43). The steps work from any earlier 1.0.x backend.
* Docs/03: fixed the version shown in the 1.0.43 update section's health check.
* Decided and recorded, no change: moving the backend to a Unix socket (uvicorn then either drops the client address or trusts the client's own `X-Forwarded-For`); a timezone setting in the app or `noyyal-admin` (kept out on purpose); the sudo helper that prevents `NoNewPrivileges`; the broker connection limit; the copy-password button.

## 1.0.43
**Backend only** (from the review of 1.0.42). No app change, and no firmware change (only its version number).
* **A repeated or mismatched ack is ignored.** An ack was matched by command id only, so someone holding one controller's MQTT password could repeat an ack for a command still in the recent-commands list and trigger a database write and a notification each time. Now only the first answer counts and it must name the command that was sent.
* **A detected token reuse also removes that user's push registrations**, so a copied sign-in token no longer leaves notifications flowing to a phone that has been signed out. The user's phones register again the next time the app is opened.
* **Docs: no password on a command line.** The `curl` examples in docs/01, docs/04 and docs/08 now read the password with `read -rs` and send it on stdin, so it is not visible in `ps`.
* Recorded as known limits in docs/03: the trusted `X-Forwarded-For` from the local proxy; no timezone field in the app; the push registration after a 90-day forced sign-out.
* Looked at and left alone: ESP8266 core 3.0.0 or later has a 64-bit `time_t` (as far as I know), so the `uint32_t` time casts run to 2106; check the core version in the Boards Manager.

## 1.0.42
**Backend only** (from the review of 1.0.41). No app change, and no firmware change (only its version number).
* **A forged firmware string can no longer flood the activity log.** Every change of a controller's reported firmware wrote a log line, and those lines are among the last to be trimmed, so thousands of forged reports could push real watering and settings history out. Now at most one "firmware changed" line an hour per system is written. Whoever needs this must hold one controller's MQTT password (LAN side).
* **A per-system limit on status reports** (120 a minute, far more than a controller sends; the rest are dropped unread). This also stops a forged flood of status messages from causing work or watering events.
* **The sign-in flood brake can no longer be held on for ever.** Refused attempts extended the hold each time 60 of them arrived in 10 minutes, so one address sending 6 or more requests a minute kept it on indefinitely (and the changelog and docs said 10 minutes). It now never lasts longer than one hour from when it first turned on, then switches off; a real flood turns it on again, and a single address sending junk runs into the normal 5-wrong-passwords block.
* Docs: the one-hour limit; the catch-up behaviour after a manual Stop (documented as a known limit); the README says that an unreadable `sign_key.h` turns all network updates off.
* Looked at and left alone: a deny-all signature verifier for an unreadable `sign_key.h` (the controller already refuses network updates in that case through two other layers, and the suggested code could not be compiled or tested here); a "stopped manually" marker for catch-up (the short-term memory does not survive a power cut, which is the case in question, and flash writes at every Stop would wear it); allowing the tailnet range through the flood brake (your phone arrives through Funnel).

## 1.0.41
**Backend and app** (from the review of 1.0.40). No firmware change (only its version number).
* **App: a sign-in that fails half way leaves nothing behind.** `login()` stored the tokens and the server address before loading the profile. If that last step failed on a network blip, the login screen showed an error but the next start was signed in, and the new address stayed in memory. Any failure now clears the stored session and restores the previous address.
* **Backend: a clean MQTT shutdown.** `Bridge.stop()` stopped the network loop before sending DISCONNECT, so the packet never went out. The order is swapped.
* **Backend: the 413 "request too large" answer now carries `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`** like every other answer (it is produced outside the middleware that adds them).
* Looked at and left alone: admins acting on other admins (one admin only); the late-retry window of 1.0.40 stays as it is (binding it to an address would defeat the case it fixes, because a phone retrying after a lost answer is usually on a different network); a timezone moved far behind its old value can make a stored "every N days" first day too late for the next save until the local date catches up (needs a change of up to 26 hours, self-heals within a day); the dependency ranges in `requirements.txt` (the hash-locked install in docs/01 is the protection; check that `/opt/garden-backend/requirements.lock` exists); shared-address block, broker connection cap and the controller-reported address for `flash` (documented); `flash.parse_status` joining payloads (only the CLI's pre-flash check).

## 1.0.40
**Backend, app and firmware** (from the review of 1.0.39).
* **A lost refresh answer no longer forces a new sign-in.** If the server rotated the token but the phone never got the answer, a retry later than 120 s was treated as theft: the whole chain was ended and `token_reuse` logged. A used token is now also forgiven late when it is the last one used up in its chain, the token it produced was never used, and it was never used twice before. Such a retry gets a fresh pair. If anyone has used a newer token, or the same one twice, the old token is caught as before and the chain ends. A copied old token can win only once, and the phone's next refresh then raises the `token_reuse` alarm. (Database: one new column `retried`, added by itself at start.)
* **Firmware: the daily-budget clock is saved every 10 minutes** (RTC memory, no flash wear). After a crash or reset, the idle hours since the last run used to be lost, so an old run looked recent and could shorten or skip the next watering. At most about 10 minutes of downtime is still lost. A power cut still starts with an empty budget.
* **App:** when "add system" gets no answer, the message now says the system may have been created and to look for it in the list and use "Rotate password".
* Renamed a local variable in `login()` that shadowed the `valid_name()` function.
* Looked at and left alone: the sign-in brakes can lock out the owner on a new address for up to 10-15 minutes (existing sessions and known addresses keep working; restart clears it); the admin-confirmation counter shared with "change my password"; admins acting on other admins (one admin only); a stop and restart between two heartbeats looks like one run; no certificate pinning.

## 1.0.39
**Backend, app and firmware** (from the review of 1.0.38). Everything here is an edge case.
* **App: a new system's password could be lost.** Adding a system reloaded the list before showing the one-time controller password, and leaving the screen during that reload skipped the dialog. The dialog now comes first, on the app's root navigator, and the list reloads afterwards. Rotating a password does the same.
* **Firmware: `RELAY_PIN` must differ from `PORTAL_PIN`.** The build now stops if they are equal (the setup button's pull-up would otherwise drive an active-high relay at every start). Docs/06 lists the pins that are safe for a relay (D1, D2, D5, D6, D7) and those to avoid (D3, D4, D8, D0).
* **Firmware: no second start after a restart with "catch up" on.** If the controller woke in the start minute of a short schedule and catch-up decided it was too late to run, the normal check then started it again from the full length. The wake-up minute is now marked handled in both cases.
* **Backend: environment numbers are range-checked.** `GARDEN_MQTT_PORT`, `GARDEN_AUDIT_DAYS`, `GARDEN_AUDIT_MAX_ROWS`, `GARDEN_NAME_FAIL_MAX`, `GARDEN_LOGIN_FLOOD_*` and `GARDEN_IP_BLOCK_HOURS` no longer crash the start on a typo, and cannot be set to values that break sign-in (`GARDEN_NAME_FAIL_MAX=0` used to refuse every address not seen in 30 days).
* **Backend: made-up names can no longer push a locked name out of the sign-in table.** When the table is full, unlocked entries are forgotten before locked ones.
* **Push:** the service account's `token_uri` must start with `https://`, otherwise push stays off and the log says why.
* Docs/01 reads the backend password with `read -rs` so it is not kept in shell history.
* Looked at and left alone: `put_config` still rate-limits before checking access (stops free probing of system ids); the broker's `max_connections 32` (a firewall limit is not reliable here, see 1.0.33).

## 1.0.38
**Backend only** (from the review of 1.0.37). No app change, and no firmware change (the firmware version number moves with the release; flash only if you want it).
* **An unchanged save no longer creates a new settings version.** `PUT /api/devices/{id}/config` always bumped the version and published the config, even for `{}` or for the same values, and a controller rewrites its flash file for every new version. Any user with access to a system could do this 30 times a minute, and pressing Save in the app without a change did it once. The server now compares the cleaned values with the stored ones and, when nothing differs, answers with the current settings without touching the database or the broker. A real change behaves exactly as before. (There is deliberately no extra per-system cap on saves: it could be used to stop an admin lowering a limit in an emergency.)
* Responses now carry `X-Content-Type-Options: nosniff`. `noyyal-admin status <id>` now also prints "Settings version" (the version the controller last applied).
* A test fails if the largest possible config message (3 schedules, every field at its widest, 319 bytes today) would no longer fit the controller's 1024-byte MQTT buffer, which drops an oversized message silently. Raise `MAX_SCHEDULES` only together with that buffer.
* `.gitignore` also covers `key.properties`, `*.jks`, `*.keystore`, `google-services.json` and `local.properties`.
* Looked at and left alone: a controller that was offline when its system was deleted keeps its stored schedules (they obey the same limits; retire it by power-off or USB reset first, as the delete warning says); the sign-in brake against one name (documented, recovery in docs/03); the admin-confirmation counter shared with "change my password"; the reported IP used by `flash` (documented); the setup-page update block's reliance on route order (still to be checked on a real controller, docs/08).

## 1.0.37
**Backend and firmware** (from the review of 1.0.36). No app change.
* **Activity text for failed admin confirmations.** A wrong password typed to confirm an admin action (delete, rotate, raise a limit, add a system, create a user, choose systems, reset a password) was logged as "Wrong current password when X tried to change it". It now has its own action, shown as "Wrong password when X confirmed an admin action". The text is built on the server, so the app needs no rebuild. Old log lines keep their old wording.
* **Firmware: a partly rejected config is looked at once.** A config with a rejected field never advances the stored version, so every broker reconnect re-applied the retained config and rewrote flash. Each such version is now ignored after the first look, until the next boot. A schedule entry that is not an object (for example `[1]`) is now treated as a rejected field instead of being silently accepted as a disabled schedule. Both only matter if server and firmware ever disagree, since the backend does not send either case.
* Docs: how to clear the per-name sign-in brake (it ages out in about 15 minutes; `sudo systemctl restart garden-backend` clears it at once; `noyyal-admin unblock` does not), and a matching troubleshooting row.
* Looked at and left alone: refresh-token grace stays 120 s (a longer grace does not help a phone that retries hours later, and lets a copied token live longer unnoticed); every save still revalidates the stored schedules (needed when a maximum run time is lowered); the dynamic-security plugin; Stop being best-effort over MQTT (the controller's own timer and the independent cutoff are the answer); NTP; FLAG_SECURE stays optional (docs/02 step 8b).

## 1.0.36
**Firmware, backend and app** (from the review of 1.0.35).
* **Firmware: a waiting schedule can no longer water for the maximum time.** The 1.0.34 wait for a back-to-back schedule remembered only the slot number. If a new config deleted or switched off that schedule within the 10 seconds, the slot read as duration 0, and `openValve(0)` treated 0 as "the maximum", up to 2 hours. The wait now checks that the schedule is still enabled with a duration above 0, and `openValve` refuses a run with no length instead of defaulting to the maximum (every caller already passes a real length; this also covers an enabled schedule saved with duration 0).
* Firmware: a broker connection attempt is not started while the valve is within 15 seconds of closing (it was 8, which was never measured against real handshake times). The independent 12 V cutoff (docs/03) remains the real answer for a stuck valve.
* **Admin password for deleting a user and adding a system.** Same check and attempt limits as the other account actions. The app asks. An old app cannot do these two until rebuilt.
* **Raising a limit cannot be raced.** Whether a save raises a limit is now decided inside the write transaction, against the value stored at that moment. A password that comes with the save is checked first.
* `noyyal-admin flash`: a controller reporting an IP that is not text (a number, a list) gives a clear error instead of a traceback.
* Docs: removed the leftover "tell me" / "send me" wording; the update steps now include a check that `logins_without_address` is still 0 after a Tailscale update.
* Looked at and left alone: the `/api/health` details being visible if the proxy ever stops sending forwarding headers (version and broker status only; the check above catches the cause), and ignored `LittleFS` write results (not visible remotely; the backend re-sends the config).

## 1.0.35
**Firmware, backend and app** (from the review of 1.0.34).
* **A Stop is never answered with an old Stop.** Stop, then Start, then Stop within a second used to return the first Stop's id without publishing the second. A Start now clears the "same Stop" record.
* **Typed passwords no longer reach the logs.** A password pasted into the username box fits the name pattern, and was written to the journal and to Admin > Activity as an unknown name. Unknown names are now logged only as `unknown-<8 hex>` (the same name gives the same fingerprint). Real account names still show.
* **Controller password rotation cannot fail half-way.** `garden-broker-user` restores the previous password file when the broker will not restart (or the helper fails), instead of leaving a new password that only takes effect at the broker's next restart.
* **Admin password for the dangerous actions.** Deleting a system, rotating a controller password and RAISING max water time per run or per day now need the admin's own password (same checks and attempt limits as a password reset). Lowering a limit, or saving the same one, never asks. The app prompts. An old app cannot do these until rebuilt.
* Backend: `GARDEN_IP_FAIL_MAX` below 1 or not a number no longer crashes at start; a user deleted mid-request gets 401, not 500; the backend's broker permission is `garden/#`, not `#` (copy `deploy/mosquitto-acl-backend` to `/etc/mosquitto/acl-backend` and restart the broker).
* **Firmware:** a connection attempt to an unreachable broker (several seconds) is not started while the valve is within 8 seconds of closing, so the close is never held up by it. A config whose `schedules` is not a list is no longer "applied".
* `App/check_android.py` (Python, works on Windows) checks that `allowBackup` and `usesCleartextTraffic` are on the `<application>` tag, the two permissions are real `<uses-permission>` lines, the notification icon file exists, `minSdk` is 23 or higher (a `flutter.minSdkVersion` value gives a warning) and `pubspec.lock` is there, ignoring commented-out text. Docs: firmware files go through `/srv/garden-fw` (group `garden`, not world-writable) instead of `/tmp`; the hash lock is no longer optional-sounding.
* Looked at and left alone: the applying of a partly valid config piece by piece (only the backend publishes configs, and it checks every field first), the shared-address sign-in brake (documented trade-off), the FCM token takeover and the vague app network messages.

## 1.0.34
**Firmware, backend and app** (from the review of 1.0.33).
* **Firmware: back-to-back schedules.** A schedule that came due while the previous run was still open (the first one ending in the same second) was dropped with "valve already open" and never retried. It now waits up to 10 seconds for the valve to close and then starts, through the normal daily and per-run limits. Until a controller is flashed, leave a one-minute gap between back-to-back schedules.
* **Admin password for two more actions.** Creating a user and changing which systems a user can see now require the admin's OWN password (same checks and attempt limits as a password reset), so a stolen 30-minute token cannot plant a permanent account. The app asks for it (the new-user form has a field; choosing systems for an existing user asks once). An old app cannot do these two things until rebuilt; everything else in it keeps working.
* Backend: after a broker reconnect the stored settings are republished through the same serialised path as saves; a failed clean-up in "add system" can no longer hide the real error; `noyyal-admin status` and `flash` clean up the text a controller reports before printing it.
* Firmware folder: `server_key.example.h` and `sign_key.example.h` replace the empty `server_key.h` and `sign_key.h`. Copy each to its real name (your existing real files keep working); the sketch stops with a clear "is missing" message otherwise, and unzipping a new version can no longer overwrite your keys with empty ones.
* Docs: the refresh-token grace is 120 s (it said 30), a repeated sentence removed.

## 1.0.33
**Backend and app** (from the review of 1.0.32). No firmware change.
* **A Stop is never refused.** Stop had its own allowance of 60 a minute per user, shared by all systems, so a looping client on the owner's account could make the owner's Stop answer 429. Stop now has no request budget at all. To keep a looping client from flooding the broker, a Stop for a system that already had one published less than a second ago is answered with that Stop's id instead of being published again, and a Stop whose publish failed can be retried at once. The README said "never refused"; it is now true.
* **Access is checked before any budget is charged.** A Start for a system you cannot see, or one that does not exist, no longer uses up your 30 Starts a minute.
* **A reported config version more than an hour ahead of the clock is ignored** (it was a day). Versions are the clock at the time of the save plus a few for saves within one second, so an hour is plenty.
* App: the server address must be `https://host[:port]` only (no user name, path, query or fragment). A schedule save refused because of the first-day range now adds "Check that your phone's date and time are correct".
* Docs: the portal button is `PORTAL_PIN` in `device_config.h` (docs/06 and docs/08 said D5).
* Looked at and left alone: the shared-address sign-in block and the offline-controller delete (documented trade-offs), the broker's default `bind_interface` (docs/01 turns it on, docs/08 checks it), anti-rollback for signed images, the setup password inside the image.

## 1.0.32
**Backend and firmware** (from the review of 1.0.31). The app's delete warning already told you about an offline controller, so the app is unchanged in behaviour.
* **Start is refused for a controller that only looks online.** `valve()` still checked the raw broker flag, so a controller that had lost power or a crashed broker's retained "online" message let a Start through (it failed safe after 20 s, but it contradicted 1.0.31). It now uses the same rule as the app's status: online only while the last report is under 90 s old; "waiting" if nothing has been heard since the backend started.
* **The controller rejects wrongly typed or out-of-range config fields** instead of keeping the old value and still reporting "applied". A string, a float or a negative number where an unsigned value belongs, an `h`, `m`, `days` or `dur` outside the server's own limits, or a non-boolean `en` or `catchUp` now keeps the old settings version (the app shows "not applied") and disables that schedule. A `ver` that is present but not a valid unsigned 32-bit number is ignored (it used to read as 0, which means "always accepted").
* **The off level is written again once a second** while the valve is closed, when the output is driven (`RELAY_FLOAT_OFF 0`). It corrects an output disturbed by noise; it does not help a floating input or a stuck contact, and it is not counted in `relayOps`. Nothing changes for `RELAY_FLOAT_OFF 1`.
* **Docs: driving the relay properly** (docs/06 step 3b): a MOSFET switch on the valve's negative lead, or an NPN stage for a relay module, both with defined off levels; a recipe for watching `/api/health` with Uptime Kuma; the limits of the setup password in the image and of the update target address.
* `noyyal-admin` logs the person who ran it (`cli:youruser`), not the service user.
* Looked at and left alone: `audit-purge --days -1` (it does what `--days 0` is documented to do), the clock-based config version (it takes a database reset on top of a clock jump), account lockout, `backend.env` readable by the service user.

## 1.0.31
**Backend, firmware and a small app update** (from the 1.0.30 review, and the overnight flood of 7 Dec: a relay that kept clicking while the app said the valve was closed).
* **A dead controller no longer looks online.** The app trusted the broker's retained "online" message, which survives a hard broker crash or a power cut. A controller is now online only while its last report is at most 90 s old (it reports every 30 s). A stored report of unknown age shows "Waiting" until the next heartbeat. Start is not offered for an offline controller.
* **Your pins and passwords moved to `device_config.h`** (copy `device_config.example.h`). Updates never overwrite it, so placeholder pins can never come back, and `SETUP_AP_PASSWORD` is no longer in the `.ino`. The sketch refuses to compile until `CONFIG_CHECKED` is set to 1. A `.gitignore` lists the private files.
* **Relay diagnostics.** The controller reports `relayOps` (how often the firmware changed the relay since boot) and the restart reason. New `noyyal-admin status <id>` shows them: a relay that clicks while the counter stands still is hardware, not firmware. Also in `/api` status as `relay_ops` and `reset_reason`.
* **Wi-Fi after a network update.** Two controllers dropped into setup mode right after an update and connected after a power-cycle. After a soft restart the controller now tries the saved Wi-Fi for 30 s, and if that fails it resets once and tries again the normal way. The marker lives in RTC word 63 and is read back before the reset, so it cannot loop.
* **Docs for the relay's off state:** `RELAY_FLOAT_OFF 1` only works with a module that has its own pull-up; how to test it, an NPN stage for modules that do not, a "relay is silent when off" test with a soak test (docs/08 A2), the independent cutoff options (docs/03), and a troubleshooting row for a relay that clicks by itself.
* App: a message when a form is submitted with a blank field; the role is re-read about once a minute; optional screenshot blocking (docs/02 step 8b).
* Documented, not changed: a schedule can be skipped when the clock becomes valid inside its own minute (catch-up off); a sign-in lockout trade-off; schedules shorter than 10 s (left as before).
* Known after this release: the relay is still driven directly by one GPIO. Whether the 1.0.30 relay chatter was the supply, the module's floating input or something else is not established; the diagnostics above exist to find out. It does not replace the independent cutoff.

## 1.0.30
**Backend, firmware and a Mosquitto drop-in** (from the review of 1.0.29 and a real outage on 6 Dec). The app is unchanged.
* **Mosquitto now survives a reboot.** After the Sunday upgrade-and-reboot the broker started 4 s after power-up, before the LAN card had its address, exited with "Interface enp4s0 does not support IPv4 configuration", and systemd gave up after 5 tries in one second. Nothing reached the app (both systems showed "Waiting for the system") and no notices were sent until it was started by hand. New `deploy/mosquitto-wait-for-network.conf` waits for the network and retries every 5 s without limit. Installed in docs/01 step 3b; update steps in docs/03.
* **Setup-page changes are saved.** The controller saved its server, ID and password only when the Wi-Fi page reported "saved". Submitting only the Setup page (the usual way to fix an `rc=5`) kept the values until the next restart and then lost them. It now saves whenever the entries differ from what was loaded.
* **A copied refresh token can no longer carry on beside the phone** (backend). A token used a second time within its 2-minute grace now retires what the first use was given, so the two cannot run side by side: whoever holds the retired token is caught the next time it is used and the whole chain ends. A phone retrying after a lost answer is not affected.
* **`Cache-Control: no-store` on every `/api` answer** (sign-in, refresh and the one that shows a controller's password).
* **A failed "add system" leaves no broker login behind** if the helper finished just after its time limit.
* **Firmware consistency:** an out-of-range `tzMin` and more than three schedules now also keep the old settings version (the app shows "not applied"), like every other rejected field.
* docs/04: the refresh grace is 2 minutes (it said 30 seconds).
* Looked at and left alone: a proxy limiting Funnel to non-admin endpoints (the app's admin screens use that address), systemd hardening (brings back the `NoNewPrivileges` problem), secrets in the ESP8266's flash (inherent; `rotate-password` is the answer), FreePBX sharing the host.
* Tests: the new firmware rules, the refresh fork, the header, the cleanup, and the drop-in file.

## 1.0.29
**Backend only** (from the review of 1.0.28). No firmware or app change.
* **A status report with a nonsense signal strength is kept.** The ESP8266 reports +31 as its signal strength while Wi-Fi is down, and the whole report used to be thrown away, leaving the app with stale state. Now only that one field is dropped. Every other bad field still rejects the report.
* **Stronger password rules.** Look-alike swaps are undone before the common-password check (`pa55w0rd1234`, `P@ssw0rd2024!`), a password that is one short piece repeated (`Abcdefabcdef`) is refused, and so is a run of 8 keys along a keyboard row (`1q2w3e4r5t6y`). The common list got a few well-known phrases. Existing passwords are not affected.
* **User names must be plain ASCII to begin with.** Before, `.lower()` ran first, so the Kelvin sign K counted as `k` and a look-alike could be an alias of the same account. Applies to sign-in, the Users screen and `noyyal-admin`.
* **Small fixes:** a stored hash is upgraded if ANY scrypt setting is weaker (a higher N no longer hides a lower p); the flash runner stops after 15 minutes (exit code 124) instead of waiting for ever; the "sign-ins without an address" counter has a lock; `noyyal-admin create-user` says "That user already exists." if two creations race, instead of a traceback.
* Looked at and left alone: forged `X-Forwarded-For` from a local process (needs code running on the server), the sign-in lockout trade-offs (the out-of-band unblock is `noyyal-admin unblock`), a schedule skipped after a stall of over 60 s (changing the firing logic untested on the device is the bigger risk), and the points already documented. The one remaining hardware risk is a welded relay: a second relay in series from another pin would cover it (not built).
* Tests: password cases from the review, look-alike names, rehash on any weaker setting, the flash time limit, the lock and the race handling.

## 1.0.28
**Backend and firmware** (from the review of 1.0.27). The app is unchanged.
* **No more rapid relay cycling.** The server refuses a Start shorter than 10 s (before: 1 s), and the controller refuses a manual Start within 10 s of the valve closing (`too_soon`) or shorter than 10 s (`too_short`). Schedules are exempt from the off time. Stop is never limited.
* **The settings version is only taken over when every part was accepted** (firmware). Before, an out-of-range limit was ignored but the new version was still reported as applied, so the app could say "applied" while an old limit was in force. A rejected part now leaves the old version, so the app shows "not applied".
* **A Stop no longer queues behind slow requests** (backend). The worker thread pool is 100 (was 40) and a login waits at most 3 s (was 10) for one of the 4 password-check slots, answering "server busy" otherwise.
* docs/03: troubleshooting rows for a controller that lost the router's Wi-Fi (power-cycle it to get the setup page) and for the new 10 s rules.
* Looked at and left alone: restarting after a long Wi-Fi loss (a restart loses the clock, so a router outage would skip waterings that the running controller still does), the sign-in lockout trade-off, personal names in the docs (only matter if the repo is published), the exact-minute schedule check, relay pulse at boot (float-off handles it).
* To check on the server: a 5 KB publish to port 8883 as a controller must be refused (`message_size_limit` sits before the listeners; I could not test Mosquitto here).

## 1.0.27
**Backend and firmware** (from the review of 1.0.26). The app is unchanged.
* **Pinned libraries.** `requirements.txt` now pins `fastapi==0.165.0` and `starlette==1.10.0` (the pair the server runs, and all tests pass on it) and bounds the others below the next major version. Before, only lower bounds were given, so a fresh install could pick a newer FastAPI/Starlette combination that was reported to fail on every request.
* **Daily-budget storage kept out of the bootloader's area** (firmware). It keeps 29 runs (was 32), so it fits in the first 64 words of RTC memory, and a compile-time check (`static_assert`) keeps it so. The saved layout changed, so the first restart after this update ignores the old copy once.
* **Clearer refusals for a network update** (firmware and backend). `no_key` (sign_key.h unreadable: flash over USB) and `restarting` (a window was already used since start-up; wait a minute) replace one vague `bad` that always blamed sign_key.h.
* **Stop stays unchecked, on purpose.** Stop carries no expiry or duplicate-id check on the controller: it must work almost every time, and the only cost of a stale Stop is a run cut short. Written down in README (known limits) so nobody "fixes" it.
* Looked at and left alone: deleted system with an offline controller, address block on a shared carrier IP, the 8883 listener binding (docs step 3b), X-Forwarded-For from local processes, timezone change vs anchor (the app cannot change the timezone), the TLS connect blocking for a few seconds.
* Tests: the pinned lines, the refusal texts, the 29-run limit and the size check.

## 1.0.26
**Backend and app** (from the review of 1.0.25); the firmware only has a new version number.
* **Changing your password now also removes your push tokens.** Before, it signed your other phones out but left their notification registrations, so a stolen phone kept getting "started by <user>" notices. The app registers the phone you changed the password on again straight away.
* **A Start whose message was queued while the broker link dropped is no longer shown as failed.** If the link dropped between the check and the publish, the library keeps the message and sends it after reconnecting, so the controller could still run it while the app said "failed". That case now counts as sent: the app shows the real outcome (confirmed, or no answer). When the broker is plainly not connected, nothing is queued and the app still says the service is unavailable.
* **A lost refresh answer can be retried for 2 minutes** (grace period was 30 s) without ending the session as "token reuse".
* The activity log never stores cut-off JSON: a detail over 2000 characters becomes `{"truncated":true}`.
* docs/03: the "expired / bad" answer to a Start points to the clock check.
* Tests: push tokens removed on password change, queued publish, 100 s refresh retry, valid-JSON audit detail; the old grace tests now wait 200 s.

## 1.0.25
**Backend** (three small fixes from the last review) and a version number in the firmware and app. No firmware behaviour changed.
* **Switching an unrelated schedule no longer fails (422) while the controller is offline.** The "every N days needs firmware 1.0.22 or later" check now applies only to an every-N-days schedule that is new, switched on or changed (`logic.new_interval_schedules`). Before, any save with an enabled interval schedule needed the controller to be online and to have reported its firmware.
* **Push notices expire after 10 minutes** (FCM time-to-live, was 1 hour), so a phone that was offline does not show "started watering" long after the fact.
* **`config_version_healed` is written to the activity log at most once an hour per system.** The settings are still healed every time; only the log line is limited, so a stolen controller password cannot flood the log with it.
* README: says plainly that a power cut that also takes down the router skips waterings until the internet is back, because the controller has no battery clock (a DS3231 clock module would be the only fix).
* Tests: `new_interval_schedules` cases, an API test for the unrelated toggle while offline, push TTL and audit limit checks.

## 1.0.24
**Firmware only** (the backend and app have only a new version number). Network updates did not work: `noyyal-admin flash` always ended in "Authentication Failed" (controller log: `Firmware update error 0`).
* **Cause (found with a stock-library control test on ESP8266 core 3.1.2):** the core keeps the first password it is given to `ArduinoOTA` and silently ignores every later `setPassword()`/`setPasswordHash()`, even after restarting the service. The firmware started the service at boot with a random password and tried to replace it with the server's one-time password when a window opened, so the one-time password was never accepted.
* **Fix:** the update service is no longer started at boot. It is started when the server opens a window, with that window's one-time password as its first and only password. When the window ends without an update the controller restarts as soon as the valve is closed (that closes the service and forgets the password). A successful update restarts it as before. Outside a window no network port for updates is open at all, which is stronger than before. One consequence: if an update fails and you run the command again in the same window, the controller refuses once and restarts; run it again about a minute later.
* The daily water budget survives that restart (it is kept in RTC memory since 1.0.23).
* docs/02 has a new section 8a: how to build the app when the Flutter project already exists (replace only `lib`, raise the build number, keep the signing key and `google-services.json`).
* docs/05 and docs/08 describe the new behaviour. Flash 1.0.24 once over USB; network updates work from then on.

## 1.0.23
**Backend, firmware and app**, from the review of 1.0.22.
* **First day of an every-N-days schedule** can now only be today or tomorrow (the server refuses a later date). A phone with a wrong date can no longer save a schedule that looks enabled but waters nothing for months. In the app the **Today** choice is greyed out once the start time has passed, because the first watering would otherwise be N days later.
* **The app's refresh loop could freeze for good** if the server stopped answering half way through a reply: the time limit now covers the whole answer, not just the first part.
* **The daily water budget survives a crash or reset** (firmware). The runs of the last 24 hours are kept in the ESP8266's RTC memory, which survives crashes, watchdog resets, the reset button and update reboots (not a power cut). If the valve was open when the board reset, that whole planned run is counted. Time spent down counts as zero, so the budget is never more generous. This stops a crash or brownout loop (with catch-up on) from watering a full budget again on every boot.
* **Admin and other screens** no longer hang or crash on an unexpected answer: they catch every error, like the home and system screens already did. **Android Back** no longer closes the new-system password dialog (the password is shown only once).
* Firmware prints a **warning** if the broker key's curve is not P-256 (it does not refuse: the field was not verified on core 3.1.2). Re-test the key repair whenever the ESP8266 core is updated.
* Docs: README now says that after a power cut the internet is needed before schedules start; docs/05 no longer says the update password shows in `ps`.
* Tests: the API tests reset the refresh limiter, which made one test fail only in a full run.
* **`noyyal-admin flash` failed with `espota.py: error: no such option: -t`.** The `espota.py` that ships with ESP8266 core 3.1.2 has no timeout option, and the flasher passed one (`-t 15`) that was never tried against the real script. It is removed; espota's own timeout applies.
* `noyyal-admin flash` no longer ends in a Python traceback when it cannot read the firmware file (your home folder is private to the `garden` user it runs as): it now says to copy the file to `/tmp` and gives the exact commands.

## 1.0.22
**Backend, firmware and app.** Repeat options for schedules, and a 3 minute manual run.
* **Repeat options.** A schedule can now repeat "Every day", "Every other day", "Every 3 days", 4, 5, 6, 7, 10 or 14 days (the server accepts 2 to 30), or keep using the weekdays you pick. An every-N-days schedule counts from a first day you choose (today or tomorrow, shown with its date); editing it later keeps counting from the same first day unless you choose again. The first day is a local date in the system's timezone, so the controller needs nothing but its own clock.
* **Firmware 1.0.22 is needed for it.** A controller on older firmware does not know the new setting and would water every day, so the server refuses to save an every-N-days schedule until the controller reports firmware 1.0.22 or later (and says so). Weekday schedules work as before. The controller also disables an every-N-days schedule whose interval it cannot read, rather than watering daily.
* The overlap and the "maximum water per 24 hours" checks now look at a full repeat of the pattern (up to the least common multiple of 7 and the intervals used), so an every-2-days and an every-3-days schedule that meet every 6 days are caught.
* **Water now** gets a **3 min** choice next to 1, 5, 10 ... min.
* Backend change is in `logic.py` and `app.py`; the database needs no change (the two new schedule fields are stored inside the schedule list; older schedules read as "weekdays").
* Includes 1.0.21: the optional `RELAY_FLOAT_OFF` firmware setting.

## 1.0.21
**Firmware** (`garden_valve.ino`); the backend only has a new version number. Found while wiring the first relay.
* **New option `RELAY_FLOAT_OFF`** for an active-low relay module that cannot be switched fully off from the ESP's 3.3 V (green LED stays lit or dim, the relay stays in or chatters although the controller says "closed"). With `#define RELAY_FLOAT_OFF 1` (and `RELAY_ON_LEVEL = LOW`) "off" releases the pin, so the module's own pull-up to 5 V holds the relay off, and "on" pulls it low. The default is 0: behaviour is unchanged.
* The relay is set through one place (`relayOff()`/`relayWrite()`), also at start-up.
* Reminder in docs/06: a relay module's polarity must be checked on the bench (idle: LED off and NO-COM open), and no pulldown resistor on an active-low input.

## 1.0.20
**Firmware** (`garden_valve.ino`); the backend only has a new version number. Found on the first real controller.
* **Fixed: "TLS error 27 (invalid signature)", the controller never connected.** With ESP8266 Arduino core 3.1.2, `BearSSL::PublicKey` hands an EC key to the TLS code as a 64-byte point **without its leading `04` marker**. That point is invalid, so every handshake failed after 70 ms although the key in `server_key.h` was exactly right (the broker, its key and the signature were all fine: a handshake without pinning worked, and so did one with the `04` put back). The firmware now puts the marker back, and refuses to connect if the key is still not a usable P-256 point. If a later core returns a correct point, nothing changes. Found with a diagnostic sketch; the repair was verified on the controller (connect in about 1.1 s).
* A failed connection now prints the TLS error code and text to the serial monitor, not just `rc=-2`.
* Not needed: any broker change. Remove the `OPENSSL_CONF` override and `openssl-p256.cnf` from troubleshooting if you added them (docs/03).

## 1.0.19
**Firmware and backend** (`garden_valve.ino`, `logic.py`). Nothing is flashed yet, so flash this one.
* **Lower safety ceilings, built in:** no single run may be longer than **2 hours** (was 4) and the maximum water per day can be set to at most **6 hours** (was 24). The defaults are unchanged (15 minutes per run, 3 hours per day). The firmware refuses anything above these, whatever the server sends, so one bad config message cannot undo the protection. The server has the same two numbers, and a test now compares the firmware's constants with the server's, so they cannot drift apart.
* **Commands must expire within 120 seconds** (normal ones live 30 s). A Start or network-update command claiming a much longer life is refused, so a copy replayed after a reboot (when the list of seen ids is empty) cannot work.
* **A configuration with `"ver":0` no longer resets the stored version** (versions only go up).
* **Status message carries `heap` and `maxBlock`** (free memory) so you can watch for a leak over a week (docs/08).
* Corrected the comment about the broker ACL: controllers were already limited to reading `cmd`/`config` and writing `state`/`ack`/`online`.
* Looked at and left alone: RTC module (the optional LAN NTP covers the server side), the blocking while the broker is down (a few seconds at most; fine for drip irrigation), `MAX_SCHEDULES` constant, the `SETUP_AP_PASSWORD` header, version lock-out (the server ignores absurd versions and versions follow its clock).

## 1.0.18
**Backend only** (`app.py`, `manage.py`); app and firmware unchanged apart from the version number.
* **Access tokens now end with their session.** An access token carries the id of its phone's token chain, and the server checks that the chain still exists. Signing out, reuse detection, deleting a user or the 90-day limit stop the access token immediately, instead of leaving it valid for up to 30 more minutes. After the update every phone refreshes once, silently.
* **A burst of Stops no longer floods the activity log.** The Stop limit is 60 a minute (it was 300), and a burst of Stops is written to the log once per 5 seconds per system. The commands themselves are always sent. (Otherwise a looping client could push real watering history out of the log's size limit.)
* A refresh for a user who was deleted a moment ago answers 401 instead of 500. Removed an unused import from `manage.py`.
* Docs: capacitors and supply notes for the LM2596 (docs/06), "delete a system only while its controller is online" (docs/03).
* Looked at and left alone: deleted offline controllers keep their schedules (the app warns; bounded by the daily limit), the sudo helper versus full sandboxing (architecture; no known weakness), the firmware catch-up edge case for schedules shorter than ~70 s, `SETUP_AP_PASSWORD` in the sketch, `Cache-Control` headers.

## 1.0.17
Small fixes from the sixteenth review. **Backend only** (`app.py`, `logic.py`); app and firmware unchanged apart from the version number. None of this was urgent.
* **Two refreshes with the same token at the same moment** no longer sign the phone out: the loser of the race now notices the token was rotated just now and carries on (the 30-second grace period was meant for exactly this). Test: two threads, six trials (it fails without the fix).
* **A password containing a lone surrogate character** (not typeable on a keyboard, but accepted by the JSON parser) is now refused with a message instead of an error 500.
* **A flood of status messages from one controller** (someone holding a controller's password) now causes at most one database comparison per 5 seconds per system, instead of one per message.
* **Docs:** the README and docs/03 no longer say Stop shares the 30-a-minute budget; docs/02 no longer demands "No issues found" from `flutter analyze` (info lines are normal with new Flutter versions).
* Looked at and left alone, by choice: forwarded-header trust on localhost (needs a compromised local process), unpinned `requirements.txt` (your server is pinned by `garden-make-lock`), runs under 10 s refused near the daily limit, stale cached admin flag in the app.

## 1.0.16
Found during the first real deployment. **Only `deploy/garden-backend.service` changes** (plus docs and a test); nothing else is touched.
* **Adding a system failed with "Could not update broker credentials".** The service file set several systemd hardening options (`LockPersonality`, `RestrictRealtime`, `RestrictAddressFamilies`, `SystemCallArchitectures`, `ProtectKernelModules`, `ProtectClock`, ...). These are built on seccomp, so systemd silently turned on "no new privileges", and `sudo` (used for the broker helper) refuses to run with that flag. My comment in the file claimed they worked together with the helper; that was wrong. The unit now keeps only `PrivateTmp`, `ProtectHome` and `ProtectControlGroups`. A test fails if any option that blocks `sudo` is added, and docs/01, docs/03 and docs/08 check `NoNewPrivs: 0`.
* Upgrade: copy the file, `daemon-reload`, restart (docs/03). If you removed the lines by hand already, nothing to do.
* I could not run systemd here, so this was found by you, not by my tests: the lesson is that "works on the real server" checks (docs/08) matter more than anything I can run.

## 1.0.15
Fifteenth round of review fixes: **backend, app and docs** (firmware: version number only, re-flashing is optional). Nothing is deployed yet, so use this build as it is. Upgrade steps: docs/03.
* **Stop can no longer be refused by the request budget.** Start and settings requests share a budget of 30 a minute per user; Stop used to share it, so a looping client or a stolen token could make the owner's Stop fail with 429 while the valve was open. Stop now has its own limit of 300 a minute (only to protect the broker). Test: 35 Starts, then a Stop that still gets 200.
* **A new password must differ from the current one** (422).
* **The settings dialog sends only what you changed.** It showed the daily limit rounded to two decimals of hours and sent all four fields back, so 4799 s became 4788 s just by renaming the system. Saving with nothing changed now sends nothing.
* **The app always says something when it fails:** an answer that is not JSON (a captive Wi-Fi page, a wrong address that answers 200) gives "The answer could not be read. Check the server address."; sign-in and the Start/Stop/save actions also catch unexpected errors instead of leaving a spinner with no message.
* **Docs:** the `X-Forwarded-For` check is now also in docs/01 step 6, and docs/08 has tests for the above and for the OTA window closing.
* Not changed: the OTA window password. The ESP8266 core's `setPassword()` may ignore a call made while a handshake is open, which would leave the old one-time password in place after the window closes. I cannot check the core here, so docs/08 has a test; if it fails, opening and closing the OTA listener (`begin`/`end`) is the fix (needs your core version).

## 1.0.14
Fourteenth round of review fixes: **backend, app and docs** (firmware: version number only, re-flashing is optional). Nothing is deployed yet, so use this build as it is. Upgrade steps: docs/03.
* **Stolen refresh tokens are noticed.** Every password sign-in starts a chain of refresh tokens (one per phone). A used-up token is kept for 3 days; presenting one again after its 30-second grace period ends that phone's whole chain and writes a `token_reuse` line to the activity log. Whoever refreshed first (the owner or a thief) is signed out, and the owner signs in again; other phones are not touched. A thief who refreshes within the 30-second window of the owner is not caught (that is what the grace period costs). Tests: replay, other phone unaffected, logout ends the chain, upgrade of an old database.
* **A session cannot live forever.** However often it is refreshed, a phone must sign in with the password again after 90 days.
* **Used-up tokens no longer take slots:** the cap of 20 counts only current tokens.
* **The app no longer fails at launch** if the phone's secure storage cannot be read (after a lock-screen or keystore change): it clears it and shows the sign-in screen.
* **`noyyal-admin` reads `backend.env` for every command** (a `GARDEN_DB` set there was ignored by everything but `flash`), and promote, demote, delete-user, grant and revoke write the cleaned-up user name to the activity log.
* **The list of systems stops polling while another screen is open** (it had asked every 5 s on top of the detail screen's 3 s).
* **Docs:** `ss -ltnp | grep 8883` after the broker restart (docs/01), the WiFiManager route check, token-reuse and launch tests (docs/08), the name-brake trade-off (docs/03).
* Not changed (by choice): `bind_interface` stays a documented step (it needs your card's name), the per-name brake trade-off.

## 1.0.13
Thirteenth round of review fixes: **backend and app** (firmware: version number only, re-flashing is optional). Nothing is deployed yet, so use this build as it is. Upgrade steps: docs/03.
* **A slow push no longer delays the activity log or loses events.** The worker that writes the log hands pushes to a second worker with its own queue. If Firebase is slow or unreachable, only the pushes wait (and, once that queue is full, are dropped with a log line); "started" and "stopped" lines appear at once. A test uses a push that hangs.
* **A compromised controller cannot push the settings version toward 2^32.** A reported version more than a day ahead of the clock-based numbering is ignored (it could never be genuine).
* **Password change and admin reset give back an attempt that ended in "server busy"** (503), like sign-in does. Test: eight busy answers in a row, then a plain 403, not a 15-minute lock.
* **Refresh tokens:** refreshing more than 10 times a minute for one user gives 429, and tokens that already ran out (the old side of a rotation) no longer count toward the 20 slots, so a looping client cannot push another phone's session out.
* **`base_ver` is required when schedules are sent** (428 without it), so any other client cannot silently replace newer schedules. The app always sent it.
* **"System deleted" is written after the deletion**, not before, so a failed delete leaves no such line.
* **Sudoers line lists the exact argument shape** (`add|set|del` plus `g` and 8 hex digits) instead of `*`. You must replace the line (docs/03). `sudo visudo -c` checks the syntax; I could not run sudo here.
* **App:** `1e307` as a time or limit no longer throws (the product overflowed to infinity); inputs are also bounded.
* Not changed (by choice): clock source for command expiry (documented NTP trade-off, the water ceiling does not depend on the clock; the optional LAN clock helps), credentials shown on screen at creation (selectable on purpose so you can copy them; screenshot blocking is not added), and the one extra database connection per system in the list of systems (a handful of systems, no measurable cost).

## 1.0.12
Twelfth round of review fixes: **backend and app** (firmware only gets its version number: re-flashing is optional). Nothing is deployed yet, so use this build as it is. Upgrade steps: docs/03.
* **The app no longer overwrites someone else's settings.** The screen refreshes every few seconds, also while an edit dialog is open, so a stale edit used to go out with the fresh version number and pass the server's check. The version is now taken before the dialog opens and the save is refused (with a message and a refresh) if the settings changed meanwhile. This also fixes "Delete" removing the wrong schedule after a change. Schedule toggles and the system-settings dialog use the same rule.
* **`create_user` really uses the shared hashing limiter** (the 1.0.11 change missed this call). A test now fails if anything in `app.py` calls `logic.hash_password` directly. Two requests that create the same name at the same moment give 409, not 500.
* **Stop is always enabled** in the app, even while a Start or a save is waiting.
* **Catch-up runs say so** ("Resumed by a schedule after a restart") instead of "Started manually".
* **Huge numeric ids** in `/api/users/{id}...` give 422 instead of a 500.
* **Activity log:** promote, demote and unblock lines now name the user or address.
* **Sign-in:** an error that is no verdict about the password (the server being busy, a database error) no longer counts against the caller's address or the name's attempts. A test checks that eight "busy" answers in a row leave the address unblocked.
* **Name brake can no longer be wiped by junk names:** when the table of counted names is full, the names with the fewest failures are dropped first, so thousands of made-up names cannot erase the count for `admin`. Test: 6000 junk names, `admin`'s eight earlier failures stay.
* **App, small:** no "Set password" on your own row (the server always refused it); a server address typed as `HTTPS://...` works; a 404 on refresh leaves the screen only when it is the one in front, not an open dialog; push-token refreshes are listened for even if the first token is not ready.
* Not changed (by choice): the filesystem-update (`U_FS`) signature question (run the docs/08 test), `/api/health` detail behind Funnel (run the `/api/ip` check once from mobile data after deploying), the sudo helper, plaintext controller credentials and the MD5-based update password (all documented).
* Not compiled: I have no Dart or ESP8266 toolchain here. The app changes are small, but `flutter analyze` on your PC is the first thing to run (docs/02).

## 1.0.11
Eleventh round of review fixes: **backend, broker configuration, firmware (1.0.11) and docs** (no app change). Nothing has been deployed yet, so use this build as it is. Upgrade steps: docs/03.
* **Separate broker logins per port** (`per_listener_settings true`): the full-access `backend` login now exists only for port 1883 (this machine); controllers' logins only for 8883 (the LAN). New files `deploy/mosquitto-acl-backend` and `/etc/mosquitto/passwd-backend`; `/etc/mosquitto/passwd` now holds only controllers. I could not run Mosquitto: use the new docs/08 line that checks `backend` is refused on 8883.
* **Backend password rotation (docs/07) no longer risks the broker:** it prompts for the password (nothing in `ps` or history) and sets `mosquitto:mosquitto 640` after `mosquitto_passwd` rewrites the file.
* **`garden-broker-user` tests `mosquitto_passwd -i` by what it does**, on a throw-away file, not by searching the help text; it also creates the controllers' password file if missing. Tested with stand-in programs for the three cases (works, no `-i`, accepts it but stores nothing).
* **Sign-out is final:** it also deletes the token a refresh just replaced (it stayed valid for 30 s). Other phones' sessions are untouched.
* **Expired timed address blocks** are deleted in the hourly clean-up (`blocked_ips`).
* **Schedule check counts one more second per run:** the controller rounds each finished run up to a whole second, so a plan that exactly fills the daily limit was trimmed by a few seconds. Such a plan is now refused by that margin. The controller simulation in the tests uses the same rounding.
* **Password hashing for change, reset and create** uses the same four slots as sign-in, so they cannot run in parallel and use the 32 MiB each.
* **Firmware:** `config.json` and `settings.json` are written to a temporary file and renamed, so a power cut mid-save cannot corrupt them (a corrupt `settings.json` meant the setup page after a restart). A controller that restarts inside the minute of a schedule treats that minute as handled and no longer starts it again with a fresh budget (with "catch up after a restart" on, the catch-up decides instead).
* **Docs:** relay power-up note (active-low boards can click the valve open while booting: use an active-high module or a pull-up), new checklist lines (including the cleartext-traffic check for the app build).
* **Asked for but not done:** refusing filesystem (U_FS) updates in the firmware. I could not confirm the right call in the ESP8266 core without compiling, and a wrong call would break the build. Run the docs/08 test with an unsigned `.littlefs.bin` instead; it needs the one-time update password anyway.
* Not changed (by choice): sign-in lockout behind shared or rotating addresses (documented trade-off), `max_connections 32` (the broker has no connect timeout; raising the number only moves it), `NoNewPrivileges` (the sudo helper needs it off), the blocking MQTT connect (up to 3 s), no certificate pinning in the app, `ver: 0` accepted (only the backend can publish settings).

## 1.0.10
Tenth round of review fixes plus an optional local clock: **backend, firmware (1.0.10) and app**. Nothing has been deployed yet, so just use this build. Upgrade steps: docs/03.
* **Schedule check now matches the controller exactly** (my 1.0.9 rule was still too loose, about 1 plan in 10 was shortened): the controller trims a run to what is left of the 24-hour budget at its start, counting every run that ended in the last 24 hours at full length. A run is now accepted only if its own length plus those runs fit in the daily limit. A daily plan therefore needs the limit to cover its total plus its longest run. A test simulates the controller on 1500 random plans and requires that every accepted plan runs in full.
* **Admin password reset needs the admin's own password** (checked like a password change, same attempt limits) and refuses your own account there, so a stolen 30-minute token no longer becomes a permanent account takeover. The app asks for it, and now has a "new password again" field in both password dialogs.
* **Optional LAN clock** (`USE_SERVER_NTP`, off by default): the controller asks your server (the address it already uses for the broker) for the time first, so schedules run after a power cut with the internet down. The internet servers stay as fallback. Setup (chrony) in docs/03, "Clock without internet".
* **Broker helper** reads the new controller password through `mosquitto_passwd -i` (standard input) when the installed version has that option, otherwise the old `-b`. docs/03 no longer shows `mosquitto_pub -P` on a command line.
* **Smaller fixes:** malformed or oversized request values (`/api/audit?before=huge`, a lone surrogate in JSON) now give a plain 422 that does not echo the input, not a 500; the MQTT connect handler retries a failed database read every 5 s in the background (and subscribes only once it succeeds) instead of ignoring every controller message until the next reconnect; the 30 events per hour limit applies to "started" only, so a start is never left without its stop; the app's poll timer catches any error; README showed the wrong version (a test now checks every place that names the version).
* Not changed (by choice): carrier-NAT behaviour of the address brakes, `>=` in requirements (use `garden-make-lock`), no per-token revocation (no "sign out everywhere"), credentials unencrypted in controller flash (the chip cannot encrypt them; protect physical access), the daily budget restarting on reboot (use the hardware cutoff in the README).

## 1.0.9
Ninth round of review fixes: **backend, firmware (now 1.0.9) and app**. Upgrade steps: docs/03 ("Updating from 1.0.8 to 1.0.9"). You have not flashed a controller yet, so flash this build first.
* **Refresh is no longer blocked by the address block.** After 5 wrong passwords from one address, phones that share it (a household, carrier NAT) kept getting 403 when their 30-minute token expired, even for Stop. Only signing in is blocked now; refresh tokens have 256 random bits, so there is nothing to guess.
* **Schedule validation matches the controller:** the daily total is checked over a rolling 24 hours (across midnight and the end of the week), not per calendar weekday. Mon 22:00 for 2 h plus Tue 20:00 for 2 h with a 3 h limit used to save and then be cut short; it is now refused, naming the run.
* **Rotating a system's password** waits up to 90 s in the app (like create and delete), so a slow broker restart no longer hides the new password.
* **Database:** write-ahead logging (readers no longer wait for the writer); the config-version check no longer takes a write lock on every status report (a plain read first, the lock only when a controller reports a newer version). Restore steps in docs/03 mention the extra `-wal`/`-shm` files.
* **Settings publish in order:** after a save the backend publishes the current stored row (under a small lock), so two saves at the same moment cannot leave an older retained config on the broker.
* **`noyyal-admin`:** `set-password` also removes the user's push tokens (like the API reset). `flash` no longer puts the one-time update password on the `espota.py` command line (passed on standard input through a small runner; tested with a stand-in `espota.py`), and reads `GARDEN_DB` from the env file.
* **Key checks:** `garden-make-cert` computes the public key outside the here-document, so an openssl failure stops the script instead of writing an empty `server_key.h`; the firmware asserts a realistic minimum length for `server_key.h` (150) and `sign_key.h` (200).
* **Small:** `fullmatch` for the id and user-name patterns (a trailing newline no longer matches); docs/04 says 12 characters for passwords.
* Not changed (by choice): `requirements.txt` keeps `>=`; the hash lock (`garden-make-lock`, docs/01) is the enforced route, because hashes depend on your Python and platform and cannot ship with the package.

## 1.0.8
Eighth round of review fixes: **backend, firmware (now 1.0.8) and app**. Upgrade steps: docs/03 ("Updating from 1.0.7 to 1.0.8"). **Everyone signs in again once.** You have not flashed a controller yet, so flash this build first.
* **Passwords:** minimum 12 characters, a list of common passwords (also with digits/symbols added at the ends) is refused, as are passwords containing the user name, repeating too few characters or simple sequences. The per-name sign-in brake is stricter: 10 failures per 15 minutes (about 960 guesses a day at most; `GARDEN_NAME_FAIL_MAX`). Refresh tokens last 30 days (renewed on use), not 90.
* **Access tokens end when the password changes:** a per-user token counter (in the token) changes on every password change or reset (also `noyyal-admin set-password`), so older access tokens stop working at once, not after 30 minutes.
* **Spurious "watering stopped" notification fixed:** stored (retained) reports with no usable time, or older than 5 minutes, no longer start the timer that produces a "Finished (timer)" event after a backend restart.
* **Junk push tokens** (the push service answers INVALID_ARGUMENT "not a valid registration token") are removed like dead ones; other 400 errors keep the tokens.
* **Lowering the maximum water time** below an existing schedule now says which kind of problem it is ("Not saved: ... Change that schedule first").
* **Version overflow:** a controller reporting a settings version of 2^32-1 or more is ignored, so the next version always fits the firmware.
* **Names** now also refuse bidi and zero-width characters and other invisible Unicode (also replaced in log text).
* **Firmware:** the uptime counter is advanced on every pass of the main loop, so a long broker outage with an idle valve cannot make the daily water window forget old runs.
* **App:** create and delete system wait up to 90 s (the one-time controller password is no longer lost on a slow server); `NaN`/`Infinity` typed into a number box no longer crashes; password hints say 12 characters.
* **Broker helper:** lock wait is 10 s (shorter than the backend's 20 s limit). sudoers now lists the helper's three actions instead of `*`. docs/03 says plainly that the sudo helper is a trade-off against `NoNewPrivileges`.
* **Docs:** `mosquitto_sub` examples no longer put the broker password on the command line; the "16 MB" figure is 32 MiB; a dangling sentence in docs/01 is fixed; `pip-audit` is part of the install; keep `pubspec.lock`; optional `-aes256` for the signing key; the "manage.py flash" prompt no longer claims watering is stopped for you.
* **Tests:** new `test_api.py` tests sign-in, sessions, settings and systems through the real API with a temporary database (needs `pip install httpx`; skipped otherwise). They could not be run against FastAPI where this package was written, only the same endpoint code called directly (38 checks), so a failure may be a mistake in the test.
* Not added (by choice): "sign out all devices", app lock, TOTP for admins, Mosquitto dynamic security instead of the sudo helper.

## 1.0.7
Seventh round of review fixes: **backend, firmware (now 1.0.7) and app**. Upgrade steps: docs/03 ("Updating from 1.0.6 to 1.0.7"). You have not flashed a controller yet, so flash this build first.
* **Concurrent settings saves:** a schedule save could silently restore an admin's older maximum water time. Reading, checking and writing are now one transaction. The app sends the version it saw (`base_ver`); if someone else saved first, the save is refused (409) and the screen reloads.
* **Settings versions:** based on the clock (always above any earlier number, even after restoring an old backup). The controller now ignores any version that is not newer than its own (an old retained setting can no longer replace a newer one). If a controller reports a newer version than the database knows (restored backup), the backend moves past it and sends the stored settings again.
* **Overlapping schedules** (same start, or one still running when the next starts, across midnight and the week end) are refused with a message naming both; the controller would have skipped the later one silently.
* **Sessions:** a rotated refresh token stays valid for 30 more seconds, so a lost answer on a weak connection no longer signs the user out; at most 20 refresh tokens per user; expired ones are purged hourly.
* **Notifications:** a password reset removes the user's push tokens; signing out sends the phone's token so the server drops it even if the separate call failed; the three notification endpoints are rate-limited like the others.
* **Stored (retained) status reports** with no usable time are no longer shown as fresh: the valve shows as unknown until the controller reports live.
* **Hourly clean-up thread** can no longer die from one error (it keeps the activity-log size cap and known-address purge running); the dropped-events counter has a lock.
* **Deleting a system:** if its broker login cannot be removed, the admin gets the exact command to run, and an audit line is written; the delete dialog says an offline controller keeps its stored schedules.
* **Names** are trimmed, and cannot be empty or contain control characters (since 1.0.6).
* **Broker helper** takes a lock (two overlapping runs cannot lose a change); service gets `MemoryMax=512M`; stale "16 MB" comments corrected (it is 32 MiB per password check).
* **Optional signature check on the server:** `noyyal-admin flash ... --pubkey public.key` (or `GARDEN_SIGN_PUBKEY`) verifies the RSA signature before opening the update window. The size check now follows the real layout of signed files (signature, then its length).
* **Dependencies:** raised the minimum versions (PyJWT 2.10.1, FastAPI 0.115.6, ...). Backup archive is created under `umask 077`. docs/03: the activity log is explained as a record, not tamper-proof evidence; `hidepid=2` is recommended with a FreePBX check.
* Not changed (by choice): refresh-token reuse detection (a lost answer would look like theft), password rules (10 characters minimum), keeping the daily water budget across a power cut, the `max_connections` limit on a trusted LAN.

## 1.0.6
Sixth round of review fixes. **The firmware changes (now 1.0.6) and the backend changes.** You have not flashed any controller yet, so flash this build first; the app is unchanged. Upgrade steps for an existing 1.0.5 install: docs/03 ("Updating from 1.0.5 to 1.0.6").
* **Firmware, replay protection:** Start and network-update commands must carry a proper id (letters/digits, up to 16), and each id is accepted once (the last 16 are remembered in RAM). A repeated copy of a command is ignored, so it cannot reopen the valve after it was stopped.
* **Firmware, schedules:** each schedule remembers the minute it last started, so a clock step backwards cannot start it twice.
* **Rollback:** documented key rotation as the practical anti-rollback for this chip (docs/05, docs/07). No code change.
* **Names:** system names are trimmed and refused when empty or containing control characters (creating and renaming); notification text is cleaned as well.
* **Broker:** the controllers' port now has `socket_domain ipv4` (a global IPv6 address on the LAN card no longer exposes it) and `max_connections 32`; docs/01 has an outside/IPv6 test.
* **Admin actions:** at most 10 create/rotate/delete actions per hour (each can restart or reload the broker).
* Documented, not changed: stray network-update packets can abort an update while the window is open (retry); the "copy password" clipboard clear works only while the app is in the foreground.
* Not changed (by choice): keeping the daily water budget across a power cut (docs: it resets).

## 1.0.5
Fifth round of review fixes. **Only the backend changes** (firmware stays 1.0.4; the app is unchanged). Upgrade steps: docs/03 ("Updating from 1.0.4 to 1.0.5").
* **Account lockout no longer works against you:** the 5-wrong-passwords lock is now per (user name, address), so a stranger can lock only their own address out of your name. A second brake per name (50 failures in 15 minutes from anywhere) lets only addresses that signed in during the last 30 days try that name.
* **Log forging / terminal escapes:** user names that are not a valid name format are logged as `invalid-name`, and control characters are stripped from every activity-log line (backend and `noyyal-admin audit`).
* **Fail-open made visible:** sign-ins that arrive with no client address are counted (`logins_without_address` in the local `/api/health`) and audited (one line per hour); `/api/health` details are shown only when there is no address **and** no `X-Forwarded-For`/`Forwarded`/`X-Real-IP` header. The forged-header test in docs/01 is now a pass/fail step after the first deployment.
* **Dropped watering events are audited:** when the 30-per-hour notification limit holds events back, one line per system and hour says how many.
* **Dependencies:** docs/01 install now includes `garden-make-lock` and `pip install --require-hashes`.
* **Android:** `android:usesCleartextTraffic="false"` added explicitly (docs/02). No certificate pinning (Funnel certificates renew about every 60 days).
* Not changed (by choice): rewriting broker passwords without `mosquitto_passwd -b` (the hash format cannot be tested here), `hidepid=2` (stays an optional hardening step), exposing the API only over Tailscale (the app must work over the plain internet).

## 1.0.4
Fourth round of review fixes. **The firmware changes: update your controllers** (a signed network update works from 1.0.2 on, docs/05). Backend upgrade steps: docs/03, "Updating the backend" ("Updating from 1.0.3 to 1.0.4"). The app is unchanged.
* **Firmware, important:** the setup Wi-Fi page could accept an **unsigned** firmware upload, because WiFiManager always registers its `/update` page (the menu only hides the link) and the signature check was installed only after the page was started. The check is now installed first thing after power-on, and the upload, erase, info and restart pages of the setup portal answer 404 (they are registered first, with an empty upload handler so the library's own cannot receive a file).
* **Passwords:** scrypt N=2^15, r=8, p=3 (32 MiB, OWASP-equivalent) instead of N=2^14, p=1. Older hashes still work and are replaced at the next successful sign-in.
* **Rate limit per user:** at most 30 Start/Stop/settings requests per minute. When the activity log reaches its size cap, routine lines (Start/Stop, watering, settings) are removed first, so security and admin lines stay longest.
* **Public endpoints:** `/api/health` answers only `{"ok":true}` to the public (details only when asked from the server itself); `/api/ip` now needs a sign-in.
* **Dependencies:** `deploy/garden-make-lock` creates a hash-locked `requirements.lock` on your server (hashes depend on your Python and platform, so none can ship); `pip install --upgrade pip` added to the install steps; docs for `--require-hashes` and `pip-audit`.
* **systemd:** `ProtectProc=invisible`, `RestrictAddressFamilies` (including netlink and unix sockets for sudo) and `SystemCallArchitectures=native`. `NoNewPrivileges` and `ProtectSystem=strict` stay off because of the sudo broker helper (documented limit).
* Docs and checklist updated (new section D3 for the setup portal and signing).
* Not changed (by choice): a root-owned spool service instead of sudo, per-(user name, address) lockout, hiding notification text, the other low items.

## 1.0.3
Third round of review fixes: sign-in flooding and two broker settings. **Only the backend and the broker configuration change.** The firmware (still 1.0.2) and the app need no update. Upgrade steps: docs/03, "Updating the backend" ("Updating from 1.0.2").
* **Sign-in flood brake (new):** more than 60 failed sign-ins in 10 minutes, from anyone, turn on a brake for 10 minutes: only addresses that signed in or refreshed a session during the last 30 days may try; others are refused at once, without the slow password check, so real phones keep working. It stays on while refused attempts keep coming. Settings: `GARDEN_LOGIN_FLOOD_MAX`, `GARDEN_LOGIN_FLOOD_MINUTES`.
* **Activity log flood-proof (new):** failed sign-ins for user names that do not exist are written at most 20 per hour (the rest become one summary line); the brake writes one line when it starts; the log is capped at `GARDEN_AUDIT_MAX_ROWS` (200000) lines whatever their age, and the daily purge now runs hourly.
* **Broker:** `use_username_as_clientid true` on the controllers' port, so a controller cannot connect with the backend's client id and knock it off the broker; and the controllers' port is bound to your **LAN card** (docs/01 step 3b does it for you).
* Docs: new "Sign-in flood brake" section (docs/03), new settings (docs/01), API (docs/04), new checklist items (docs/08).
* Not changed (from the review, by choice): per-(user name, address) lockout with growing delays, stale push tokens after a password reset, hiding notification text on the lock screen, the other low-severity items.

## 1.0.2
Second round of fixes from the independent review, plus signed firmware updates and a daily water limit.
**Upgrading from 1.0.1:** new backend, service file and broker settings (docs/03, "Updating the backend"); controllers must be re-flashed once over USB (the update method changed, and the sketch needs a `sign_key.h`). The app's Admin settings gain a new field.
* **Daily water limit (new):** every system has a "maximum water per day", 3 hours by default (admin setting, app and API `max_daily_sec`). The controller enforces it itself, counted from its own uptime, not the clock, over any rolling 24 hours: manual, scheduled and catch-up runs are shortened or refused when nothing is left, and the app shows what is left. Schedules that add up to more than the limit on one weekday are rejected. A power cut starts a fresh 24 hours.
* **Signed firmware updates (new):** a controller installs a network update only if it carries a signature made with your private key (`sign_key.h` holds the public half; `private.key` stays on your PC). `noyyal-admin flash` now takes the signed `.bin.signed` file.
* **OTA closed by default (new):** the backend opens a 5-minute update window over the encrypted MQTT link with a one-time password. The shared `OTA_PASSWORD` and `GARDEN_OTA_PASSWORD` are gone.
* Login limit: attempts are counted before the slow password check (with a lock), so parallel requests cannot get extra tries; only 4 password checks run at once; same for change-password.
* A crafted MQTT message (for example deeply nested JSON) can no longer stop the backend's MQTT thread: nested JSON is ignored and every handler error is logged; the broker now refuses messages over 4 KB and speaks TLS 1.2 only (optional `bind_interface` line).
* Access tokens must carry `exp`, `iat` and `sub`. A push token is deleted only when Google says it is unregistered (a bare 404 no longer wipes tokens). The activity log is purged daily; a system can raise at most 30 watering events per hour. The app clears a copied password from the clipboard after a minute.
* Firmware: the setup network wait is 240 s (was 30 s; set `WIFI_CONNECT_TIMEOUT_SEC` for your router) and its menu is only Wi-Fi, Setup and Exit.
* Funnel is published on port **8443** (was 10000 in the guides).
* Docs: new signing guide (docs/05), key list (docs/07), daily limit and hardening notes (docs/03), API (docs/04), test checklist (docs/08).
* Not changed: rollback protection for signed updates, refresh-token reuse detection, the per-user (not per-address) account lockout, an independent hardware cutoff. Untested on real hardware.

## 1.0.1
Security fixes from an independent review. Upgrading from 1.0.0 needs a new service file and the new backend (docs/03, "Updating the backend"); controllers keep working with 1.0.0 firmware, but update them to get the setup-network fix. **The firmware now needs `SETUP_AP_PASSWORD` set before it compiles.**
* Firmware: the setup Wi-Fi `GardenValve-Setup` is protected by a password you choose (`SETUP_AP_PASSWORD`, required); the saved controller password is no longer put in the setup page (an empty field keeps it); a Start command without a duration is refused (`bad`) instead of running for the full maximum.
* Backend: wrong "current password" in Change password is throttled, counted as a failed sign-in (address block) and written to the activity log; locked-account answers no longer reveal whether a user name exists (and take the same time); failures are tracked per /64 for IPv6; the default address block is now 24 hours (was permanent); request bodies over 32 KB get 413; a refresh token can no longer be used twice by simultaneous requests; `noyyal-admin flash` reads the controller status through the MQTT library instead of passing the broker password to `mosquitto_sub`.
* Service: private database folder (`/var/lib/garden` mode 700, `UMask=0077`) and more systemd restrictions.
* Docs: new "Server hardening" section (private folder, hiding other users' processes, pinning library versions), documented trade-offs (account lockout, unsigned OTA, unauthenticated time), updated setup, test checklist and API reference.
* Not changed: signed or per-controller OTA, refresh-token reuse detection, an independent hardware cutoff.

## 1.0.0
First complete release.
* Controllers: Start/Stop, up to three schedules, maximum water time, catch-up after restart, TLS-only MQTT (port 8883, pinned broker key), command acknowledgement, "already watering" protection, network (OTA) updates.
* Backend: users and admin role, per-user system access, IP blocklist (5 failures), watering notifications (FCM, per-user per-system switch), activity log, server-side firmware flashing, clean deletion of systems and users.
* App: Material 3 light/dark blue theme, systems list and detail, schedules, notifications switch, admin (systems, users, activity), launcher and notification icons.
