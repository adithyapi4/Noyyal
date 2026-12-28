# 4. API reference (Noyyal 1.0.57)

Base address: `https://<server>.<tailnet>.ts.net:8443` (or `http://127.0.0.1:8765` on the server).
All bodies are JSON (`Content-Type: application/json`). Interactive docs are **off** by default
(`GARDEN_DEBUG_DOCS=1` turns on `/docs` and `/openapi.json`; do not leave that on while public).

## Conventions

**Sign in** with `POST /api/login`, then send `Authorization: Bearer <access_token>` on every other call.
The access token lasts 30 minutes, but it also stops working at once when its phone is signed out, its session is ended by reuse detection, the user is deleted or the 90 days run out (it carries the id of its token chain); the refresh token lasts 30 days from its last use, but a phone has to sign in with the password again at least every 90 days. A refresh token is used once (each refresh returns a new pair; a used token still works for 120 seconds, see below; a SECOND use inside those 120 seconds also ends the live token the first use received, so a copied token is caught). A used token is also forgiven LATER (a phone whose answer was lost retries whenever the app next calls the server), for up to 24 hours after its use, as long as it is the last one used up in its chain, the token it produced was never used, and it was never used twice: that is a retry, and it gets a fresh pair. Otherwise, using a used-up token again after those 120 seconds ends that phone's whole chain of tokens and writes a `token_reuse` line to the activity log. The access token carries a counter that changes whenever the user's password is changed or reset, so **all older access tokens stop working at once**.

**Errors** come back as `{"detail": "<message safe to show>"}` with these codes:

| Code | Meaning |
|---|---|
| 401 | Not signed in, wrong password, or session expired (refresh or sign in again) |
| 403 | Not allowed for this user (admin-only action), or the caller's address is blocked (a blocked address is refused for signing in, and also for every action that asks for the admin's own password and for changing your own password, even with the right password; `/api/refresh` and ordinary calls with a valid token (watering, reading status, schedules) still work from a blocked address, so phones that share an address keep their session; `noyyal-admin unblock` lifts the block) |
| 404 | No such system. A system you cannot see gives the same answer as one that does not exist |
| 409 | Conflict: controller offline, or already watering; username taken |
| 422 | Invalid value; the message says which (for field errors `detail` can be a list) |
| 413 | Request body larger than 32 KB |
| 429 | A user sent more than 30 Start/settings requests in a minute, or more than 20 successful sign-ins or 5 password changes in an hour (also refreshes: 10 a minute per user and 30 an hour per session chain; limited where a new token is issued (**Stop is not part of that budget and is never refused with 429**: a Stop for a system that already had one published less than a second ago is answered with that Stop's `command_id` instead of being sent again; a burst of Stops is written to the activity log once per 5 seconds per system); or: account temporarily locked after repeated wrong passwords (the same for names that do not exist), or too many wrong "current password" entries, or the global sign-in brake is on (`POST /api/login` only: "Sign-in is limited for a few minutes", sent at once to addresses that have not signed in during the last 30 days) |
| 503 | The internal message service is unavailable, or the server is busy checking other passwords: try again |

**Roles.** *Admin*: sees every system, adds/deletes systems, manages users, sets maximum water time/name/timezone/catch-up,
reads the activity log. *User*: sees only the systems granted to them; may Start/Stop, edit schedules, set their own notifications.

**Ids.** A system id looks like `g` + 8 hex characters (`g1a2b3c4d`). Durations are in seconds. `days` in a schedule is a
bitmask: bit0 = Sunday ... bit6 = Saturday (127 = every day, 62 = Monday to Friday).

## Objects

**System** (returned by the device endpoints):

```json
{
  "id": "g1a2b3c4d",
  "name": "Front lawn",
  "notify": true,
  "config": {
    "version": 4,
    "max_run_sec": 900,
    "max_daily_sec": 10800,
    "tz_min": 330,
    "catch_up": false,
    "schedules": [ {"en": true, "days": 127, "h": 6, "m": 0, "dur": 600, "every": 0, "anchor": 0} ]
  },
  "status": {
    "online": true, "valve": "off", "source": null, "remaining_sec": 0, "last": "timeout",
    "config_applied": true, "daily_left_sec": 9000, "rssi": -58, "fw": "1.0.57", "time_ok": true, "reported_at": 1790000000.5,
    "relay_ops": 14, "reset_reason": "power_on"
  },
  "command": { "id": "a1b2c3d4", "action": "on", "status": "confirmed",
               "message": "Confirmed by the controller: valve opened.", "at": 1790000000.1 }
}
```

* `notify`: the caller's own switch for this system (default true).
* `status.online`: `true` only while the controller's last report is at most 90 seconds old (it reports every 30 s). A retained "online" message from the broker is not enough: after a
  hard broker crash or a power cut it outlives a dead controller. `false` = the broker says offline, or the last report is older than that. `null` = nothing known yet, or a stored report whose age is unknown
  (it clears within 30 s when the controller is alive).
* `status.relay_ops`: how many times the controller's firmware has changed the relay output since it last restarted. If the relay clicks while this number stands still, the firmware is not doing it (hardware: docs/03 troubleshooting).
  `status.reset_reason`: why the last restart happened: `power_on`, `restart`, `reset_pin`, `hw_watchdog`, `soft_watchdog`, `exception`. Both are `null` for older firmware. `valve`: `"on"`/`"off"`/`null`.
  `source`: why it is on: `manual`, `schedule`, `catchup`. `last`: why it last closed: `timeout`, `manual_off`, `boot`, `ota`...
  `config_applied`: the controller has confirmed the latest `config.version`.
  `daily_left_sec`: water still allowed in the next 24 hours (`config.max_daily_sec` minus what the controller used), or `null` if not reported.
* `command` (or `null`): the most recent Start/Stop for 10 minutes. `status` is `sent` (waiting), `confirmed`, `noop` (a Start that was not needed because the valve was already open), `rejected`
  or `no_response` (nothing after 20 s).

## Sign-in and session

| Call | Body | Returns |
|---|---|---|
| `POST /api/login` | `{"username","password"}` | `{"access_token","refresh_token","token_type":"bearer","expires_in":1800}` |
| `POST /api/refresh` | `{"refresh_token"}` | a new token pair. The old refresh token works for 2 more minutes only (so a lost answer can be retried; a second use inside that time retires what the first use was given), then stops, and presenting it again ends that phone's session (and is logged); a user keeps at most 20 current ones; more than 10 refreshes a minute for one user: 429 |
| `POST /api/logout` | `{"refresh_token","push_token"?}` | 204. With `push_token` the server also stops notifications to that phone |
| `GET /api/me` | | `{"id","username","is_admin"}` |
| `POST /api/me/password` | `{"old_password","new_password"}` (min 12 chars, not a common password, not containing the user name, different from the current one: 422 otherwise) | new token pair; other sessions are signed out. A wrong `old_password` gives 403 and counts like a failed sign-in (throttle, address block, activity log) |

## Systems

| Call | Who | Body | Returns |
|---|---|---|---|
| `GET /api/devices` | any | | list of systems the caller can see |
| `GET /api/devices/{id}` | any | | one system |
| `POST /api/devices` | admin | `{"admin_password","name"}` (the admin's **own** password, as above) | 201, the system plus `"credentials":{"device_id","password"}` (**shown once**) |
| `POST /api/devices/{id}/rotate-password` | admin | `{"admin_password"}` (the admin's **own** password: wrong 403, missing 422) | `{"device_id","password"}` (new controller password; old one stops working) |
| `DELETE /api/devices/{id}` | admin | `{"admin_password"}` (own password, as above; a JSON body on DELETE) | 204. Stops the valve, wipes its schedules, removes its broker login and retained messages. 502 if the login could not be removed (the system is already gone then; the message says the `garden-broker-user del` command to run) |
| `POST /api/devices/{id}/valve` | any | `{"action":"on"\|"off","duration_sec"?}` | `{"sent":true,"command":{...},"command_id":"a1b2c3d4"}` |
| `PUT /api/devices/{id}/config` | any\* | any of `name`, `max_run_sec`, `max_daily_sec`, `tz_min`, `catch_up`, `schedules`, `admin_password` (**required only when `max_run_sec` or `max_daily_sec` goes up**: 403 without it or with a wrong one; lowering or keeping a limit never needs it), and `base_ver` (the `config.version` the caller saw; **required** with `schedules` (missing: 428); a different current version gives 409 "changed by someone else") | the updated system |
| `PUT /api/devices/{id}/notifications` | any | `{"enabled":true\|false}` | the system. **Only changes the caller's own setting** |

\* Non-admins may only send `schedules`. `name`, `max_run_sec`, `max_daily_sec`, `tz_min`, `catch_up` give 403.

**Valve rules.** `on`: 409 if the controller is offline (its last report is more than 90 s old, the same rule as `status.online`), if nothing has been heard from it since the backend started ("waiting"), or if it is already watering; 422 if `duration_sec` is more than the
system's `max_run_sec` (default duration when omitted: 600 s, or the maximum if that is lower). `off` is always accepted.
A 200 means "sent", not "done": watch `command.status`. If the controller's daily limit is used up it answers `rejected` (reason `daily_limit`).

**Config rules.** `max_run_sec` 10 to 7200 (2 h; default 900); `max_daily_sec` 60 to 21600 (6 h; default 10800 = 3 h); at most 3 schedules, each with `dur` from 10 s (the same minimum as a manual Start) up to `max_run_sec`;
enabled schedules must not overlap, and for every run: its own length plus the runs that ended in the 24 hours before its start (across midnight and the end of the week) must add up to no more than `max_daily_sec`. This is what the controller does, so a refused plan is one it would have cut short; each `{"en","days","h","m","dur"}` with `dur` at most
`max_run_sec`; an enabled schedule needs at least one day; `tz_min` -720 to 840 (India = 330). A `schedules` list replaces
the whole list. Enabled schedules must not overlap (same start, or one still running when the next starts, also across midnight and the
week end): 422 naming the two. Names are trimmed and cannot be empty or contain control characters. Every successful change raises `config.version`
and is pushed to the controller; versions are based on the clock (always higher than any before, even after a restored backup), so treat them as
opaque numbers. Reading, checking and writing happen in one database transaction, so two saves at the same time cannot undo each other's safety settings.

## Users (admin only)

| Call | Body | Returns |
|---|---|---|
| `GET /api/users` | | `[{"id","username","is_admin","device_ids":[...]}]` (admins show an empty list: they see everything) |
| `POST /api/users` | `{"admin_password","username","password"}` (the admin's **own** current password is required: wrong 403, counted like a failed password change; username 3 to 32 of `a-z 0-9 . _ -`, password min 12) | 201, the user (regular user, no systems). Admins are created with `noyyal-admin create-user --admin` |
| `DELETE /api/users/{id}` | admin | `{"admin_password"}` (own password; a JSON body on DELETE) | 204 (you cannot delete yourself) |
| `PUT /api/users/{id}/devices` | `{"admin_password","device_ids":["g..."]}` (own password required, as above) | the user. Replaces the list of systems they can see |
| `PUT /api/users/{id}/password` | `{"admin_password","new_password"}`: the admin's **own** current password is required (wrong: 403, counted like a failed password change). 400 for your own id (use `/api/me/password`) | 204. Signs that user out everywhere |

## Notifications

| Call | Body | Returns |
|---|---|---|
| `POST /api/push-token` | `{"token"}` (the phone's Firebase token) | 204. Each user keeps their 5 newest tokens |
| `POST /api/push-token/unregister` | `{"token"}` | 204 |

A notification goes to every admin and every user with access to the system, except users who switched it off for that system.

## Activity log and diagnostics

| Call | Who | Returns |
|---|---|---|
| `GET /api/audit?limit=100&before=<id>&device_id=<id>` | admin (`limit` 1 to 500; `before` 0 or more; other values: 422) | newest first: `[{"id","ts","actor","kind","text"}]`; `kind` is `control`, `config`, `admin`, `security` or `system`. Page with `before` = the last `id` received |
| `GET /api/health` | none | `{"ok":true}`. Asked from the server itself (no forwarded address and no `X-Forwarded-For`/`Forwarded`/`X-Real-IP` header) it also has `"mqtt":true,"version":"1.0.57","logins_without_address":0` |
| `GET /api/ip` | any signed-in user | `{"ip":"203.0.113.7","ip_rules_active":true}`. `ip` is `null` when the server only sees the proxy |

## Example session

```bash
BASE=https://<server>.<tailnet>.ts.net:8443
read -rsp 'Password: ' PW; echo        # typed here, so it is not in `ps` or your shell history
TOKEN=$(PW="$PW" python3 -c 'import json,os;print(json.dumps({"username":"alice","password":os.environ["PW"]}))' | curl -s $BASE/api/login -H 'content-type: application/json' \
        -d @- | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])'); unset PW
curl -s $BASE/api/devices -H "authorization: Bearer $TOKEN"
curl -s $BASE/api/devices/g1a2b3c4d/valve -H "authorization: Bearer $TOKEN" \
     -H 'content-type: application/json' -d '{"action":"on","duration_sec":120}'
curl -s $BASE/api/devices/g1a2b3c4d/valve -H "authorization: Bearer $TOKEN" \
     -H 'content-type: application/json' -d '{"action":"off"}'
```

## MQTT contract (backend and controller)

Topics under `garden/<id>/`. The broker lets a controller (username = its id) **publish** only `state`, `online`, `ack`
and **read** only `cmd`, `config`. The backend (`backend` login) can do everything. Controllers connect with TLS on 8883.

| Topic | Direction | Content |
|---|---|---|
| `cmd` | to controller, never retained | `{"cmd":"on","duration":600,"id":"a1b2c3d4","exp":1790000030}`, `{"cmd":"off","id":"..."}`, `{"cmd":"status"}`, `{"cmd":"ota","id":"...","exp":...,"pw":"<one-time password>","win":300}`. A Start without `exp` or `duration`, with a past `exp`, or while the controller has no clock is refused. `ota` opens a network-update window (docs/05); only the backend can send it |
| `ack` | from controller | `{"id","cmd","ok":true\|false,"reason":"","valve":"on"\|"off"}`. `reason` when `ok` is false: `expired`, `no_time`, `already_on`, `bad`, `daily_limit` (Start refused, nothing left today), `valve_on` (`ota` refused while watering), `too_short` (a duration below the minimum), `too_soon` (a Start right after a close), `no_key` (`ota` refused: the controller cannot read its signing key), `restarting` (`ota`: a window was already used since start-up; the controller restarts and must be asked again). `already_off` on an `ok` Stop |
| `config` | to controller, retained | `{"ver":4,"maxRunSec":900,"maxDailySec":10800,"tzMin":330,"catchUp":false,"schedules":[{"en":true,"days":127,"h":6,"m":0,"dur":600,"every":0,"anchor":0}]}` |
| `state` | from controller, retained | `{"valve","src","remainingSec","last","maxRunSec","dailyLeftSec","cfgVer","timeOk","ts","rssi","uptime","fw","ip","relayOps","rst","heap","maxBlock"}`; `relayOps` counts the firmware's own relay changes since start (the relay clicking while it stands still means the firmware is not doing it), `rst` is the last restart reason, `heap` and `maxBlock` the free memory (a slow fall over days means a leak) |
| `online` | from controller, retained | `online` / `offline` (the last-will message) |

The backend discards any `state` or `ack` message that is malformed (wrong types, out-of-range numbers, unknown id).

`cfgVer` is the configuration version that is **saved on the controller's flash** (1.0.46). The valve follows a new configuration as soon as it arrives, but the version is reported only once the save has worked (it retries once a minute), so the app shows "applied" only for a configuration that survives a power cut. The API accepts an interval of 2 to 30 days for "every N days"; the app offers 2, 3, 4, 5, 6, 7, 10 and 14.
