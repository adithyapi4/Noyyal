"""Garden backend: login, systems (devices), valve control and schedules.

The Android app talks to this over HTTPS (via Tailscale Funnel). This process
talks to the D1s through the local Mosquitto broker. Run with ONE worker:
live device state is kept in memory.
"""
import hashlib
import ipaddress
import json
import logging
import os
import secrets
import sqlite3
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import jwt
import paho.mqtt.client as mqtt
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import db
import logic
import push

log = logging.getLogger("uvicorn.error")

JWT_SECRET = os.environ.get("GARDEN_JWT_SECRET", "")
def _env_int(name, default, low=1, high=None):
    """A setting from the environment, kept within [low, high]; a typo never crashes the start-up."""
    try:
        v = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    v = max(low, v)
    return min(high, v) if high is not None else v


def _env_float(name, default, low=0.0):
    try:
        v = float(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return default if v != v or v in (float("inf"), float("-inf")) else max(low, v)     # NaN and infinity fall back to the default


MQTT_HOST = os.environ.get("GARDEN_MQTT_HOST", "127.0.0.1")
MQTT_PORT = _env_int("GARDEN_MQTT_PORT", 1883, 1, 65535)
MQTT_USER = os.environ.get("GARDEN_MQTT_USER", "backend")
MQTT_PASS = os.environ.get("GARDEN_MQTT_PASS", "")
VERSION = "1.0.57"
FCM_CREDENTIALS = os.environ.get("GARDEN_FCM_CREDENTIALS", "")
AUDIT_KEEP_DAYS = _env_int("GARDEN_AUDIT_DAYS", 400)
AUDIT_MAX_ROWS = _env_int("GARDEN_AUDIT_MAX_ROWS", 200000)   # hard cap, whatever the age
BROKER_HELPER = os.environ.get("GARDEN_BROKER_HELPER", "/usr/local/sbin/garden-broker-user")

ACCESS_TTL = 30 * 60              # access token: 30 minutes
REFRESH_TTL = 30 * 24 * 3600      # refresh token: 30 days (renewed each time it is used)
SESSION_MAX_SEC = 90 * 24 * 3600  # but a phone must sign in with the password again at least every 90 days
DEFAULT_ON_SEC = 600              # used when the app does not say how long to water

throttle = logic.LoginThrottle()        # sign-in, per username (real or made up, so both look the same)
event_limiter = logic.RateLimiter(max_events=30, window_sec=3600)   # watering events per system per hour
NAME_FAIL_MAX = _env_int("GARDEN_NAME_FAIL_MAX", 10)
name_fails = logic.FailCounter(max_fails=NAME_FAIL_MAX, window_sec=900, max_keys=5000)   # failures per name, any address
_no_address_total = [0]
_no_address_lock = threading.Lock()
no_address_log = logic.SampledLog(1, 3600)      # sign-ins that arrived with no client address
dropped_events = {}                             # system id -> watering events not announced this hour
pw_throttle = logic.LoginThrottle()     # "change my password", per username
# A signed-in user may send at most this many Start/Stop/settings requests per minute.
user_limiter = logic.RateLimiter(max_events=30, window_sec=60, max_keys=500)
# Stop is never refused: it has no request budget at all (a looping client must not be able to make the owner's
# Stop button fail). So that nobody can flood the broker with it, a Stop for a system that already had one
# published less than STOP_COALESCE_SEC ago is answered with that Stop's id instead of being published again.
STOP_COALESCE_SEC = 1.0
_stop_sent = {}         # system id -> (monotonic time, command id) of the last Stop that was published
_stop_audited = {}      # system id -> when its last Stop was written to the activity log


# Admin actions that restart or reload the broker (a restart drops every controller for a few seconds).
broker_limiter = logic.RateLimiter(max_events=10, window_sec=3600, max_keys=10)
signin_limiter = logic.RateLimiter(max_events=20, window_sec=3600, max_keys=500)      # successful sign-ins per user per hour
pwchange_limiter = logic.RateLimiter(max_events=5, window_sec=3600, max_keys=500)     # password changes per user per hour
chain_limiter = logic.RateLimiter(max_events=30, window_sec=3600, max_keys=2000)       # refreshes per token chain per hour (a phone does 2)
brake_refusals = logic.FailCounter(max_fails=20, window_sec=900, max_keys=5000)      # name-brake refusals per address (cost cap, no block)
refresh_limiter = logic.RateLimiter(max_events=10, window_sec=60, max_keys=500)   # refreshes per user per minute


def policy(password, username):
    try:
        logic.check_password_policy(password, username)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def rate_limit_broker():
    if not broker_limiter.allow("broker"):
        raise HTTPException(429, "Too many system changes in the last hour. Wait and try again")


def valid_name(value):
    try:
        return logic.clean_name(value)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def rate_limit_user(user):
    if not user_limiter.allow(user["id"]):
        raise HTTPException(429, "Too many requests. Wait a moment and try again")
MAX_BODY_BYTES = 32 * 1024              # larger request bodies are refused with 413

# An address with this many failed logins inside 24 hours is blocked (an IPv6 address counts as its
# whole /64). The block lasts GARDEN_IP_BLOCK_HOURS (default 24); 0 = until an admin runs
# "noyyal-admin unblock".
IP_FAIL_MAX = _env_int("GARDEN_IP_FAIL_MAX", 5)
IP_BLOCK_HOURS = _env_float("GARDEN_IP_BLOCK_HOURS", 24.0)
ip_fails = logic.FailCounter(max_fails=IP_FAIL_MAX, window_sec=24 * 3600)
BLOCKED_MSG = "Too many failed attempts. This address is blocked."

# Global brake: when more than LOGIN_FLOOD_MAX sign-ins fail within LOGIN_FLOOD_MINUTES (from anyone),
# for the next LOGIN_FLOOD_MINUTES only addresses that signed in successfully during the last
# KNOWN_IP_DAYS days may try. Everyone else is refused at once, without the slow password check.
LOGIN_FLOOD_MAX = _env_int("GARDEN_LOGIN_FLOOD_MAX", 60)
LOGIN_FLOOD_MINUTES = _env_int("GARDEN_LOGIN_FLOOD_MINUTES", 10)
KNOWN_IP_DAYS = 30
flood = logic.FloodGuard(max_fails=LOGIN_FLOOD_MAX, window_sec=LOGIN_FLOOD_MINUTES * 60,
                         hold_sec=LOGIN_FLOOD_MINUTES * 60)
# Failed sign-ins for user names that do not exist are written to the activity log only up to this
# many per hour; the rest are counted and written as one summary line.
unknown_name_log = logic.SampledLog(limit=20, window_sec=3600)
_known_written = {}      # address key -> when it was last written to the database (limits writes)


INVALID_ADDRESS = "invalid-address"     # see client_ip(): a forwarded header that holds no usable address


def note_known_address(ip):
    """Remember that this address signed in or refreshed successfully (at most one write per hour)."""
    if not ip or ip == INVALID_ADDRESS:      # the shared "no usable address" bucket is never a known address
        return
    key, now = logic.ip_key(ip), time.time()
    if now - _known_written.get(key, 0) < 3600:
        return
    try:
        with db.connect() as con:
            db.note_login_ok(con, key, now)
        _known_written[key] = now
        if len(_known_written) > 5000:
            _known_written.clear()
    except Exception:
        log.exception("Could not remember a known address")


def is_known_address(ip):
    if not ip or ip == INVALID_ADDRESS:
        return False
    with db.connect() as con:
        return db.is_known_ip(con, logic.ip_key(ip), time.time(), KNOWN_IP_DAYS)


def flood_failure():
    """Count a failed sign-in (it cost a password check); write one line when the brake turns on."""
    if flood.failure():
        audit("system", "login_flood", fails=LOGIN_FLOOD_MAX, minutes=LOGIN_FLOOD_MINUTES, days=KNOWN_IP_DAYS)
        log.warning("Many failed sign-ins: unknown addresses are refused for %d minutes", LOGIN_FLOOD_MINUTES)


def client_ip(request: Request):
    """The caller's address as reported by the trusted proxy in front of us (Tailscale), or
    None when we only see the proxy itself. uvicorn (started with --proxy-headers) replaces the
    peer address with the forwarded one, taking the rightmost untrusted entry, so a value the
    caller sends in their own X-Forwarded-For cannot hide their real address.
    With no usable address, per-IP rules are skipped rather than applied to the proxy, which
    would block everyone at once.
    One exception: when the request DOES carry an X-Forwarded-For header but what uvicorn took from it is not
    an address at all (a proxy that mishandles it, or someone sending nonsense through it), the request
    is not left without rules. All such requests share one bucket, INVALID_ADDRESS, which the usual
    five-wrong-passwords block and the sign-in brakes apply to."""
    host = request.client.host if request.client else None
    try:
        addr = ipaddress.ip_address(host)
    except (ValueError, TypeError):
        if host and "x-forwarded-for" in request.headers:
            return INVALID_ADDRESS
        return None
    return None if addr.is_loopback else str(addr)


def no_address_count():
    """Sign-ins since start that had no client address (0 is what you want to see)."""
    return _no_address_total[0]


def refuse_if_blocked(ip):
    if not ip:
        return
    with db.connect() as con:
        blocked = db.is_ip_blocked(con, logic.ip_key(ip), time.time())
    if blocked:
        raise HTTPException(403, BLOCKED_MSG)


def _block_now(key):
    with db.connect() as con:
        already = db.is_ip_blocked(con, key, time.time())
        if not already:
            db.block_ip(con, key, time.time(), IP_BLOCK_HOURS)
    ip_fails.forget(key)
    if not already:
        log.warning("BLOCKED %s after %d failed logins", key, IP_FAIL_MAX)
        audit("system", "ip_blocked", ip=key)


def reserve_ip(ip):
    """Counts a sign-in attempt from this address BEFORE the slow password check, so parallel
    requests cannot all get a free check. Returns the key to give to ip_failed()/ip_ok()."""
    if not ip:
        return None
    key = logic.ip_key(ip)
    if not ip_fails.reserve(key):
        _block_now(key)
        raise HTTPException(403, BLOCKED_MSG)
    return key


def ip_failed(key):
    """The attempt failed. Blocks the address (403) when it has used up its attempts."""
    if key and ip_fails.is_full(key):
        _block_now(key)
        raise HTTPException(403, BLOCKED_MSG)


def ip_ok(key):
    """The attempt succeeded: give the counted attempt back."""
    if key:
        ip_fails.refund(key)


def check_password_counted(password, stored, ipk, throttle_obj, throttle_key):
    """check_password for a request whose attempt was already counted (address and name): when the answer is
    an error and no verdict (the server being busy), the attempt is given back."""
    try:
        return check_password(password, stored)
    except Exception:
        ip_ok(ipk)
        throttle_obj.refund(throttle_key)
        raise


# A password check is slow and needs 32 MiB of memory, so only a few run at the same time.
_verify_slots = threading.BoundedSemaphore(4)
THREAD_POOL = 100


def check_password(password, stored):
    # A short wait only: a burst of logins must not keep worker threads (the same pool a Stop request uses) busy.
    if not _verify_slots.acquire(timeout=3):
        raise HTTPException(503, "The server is busy, try again in a moment")
    try:
        return logic.verify_password(password, stored)
    finally:
        _verify_slots.release()


def hash_password(password):
    """Making a hash needs the same 32 MiB as checking one: share the same few slots."""
    if not _verify_slots.acquire(timeout=3):
        raise HTTPException(503, "The server is busy, try again in a moment")
    try:
        return logic.hash_password(password)
    finally:
        _verify_slots.release()


# ===================================================================== MQTT
class Bridge:
    """Keeps the latest state of every device and sends commands / configs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.states = {}      # device id -> (state dict, reported_at)
        self.online = {}      # device id -> "online" | "offline"
        self.known = set()    # ids of systems that exist; messages for any other id are ignored
        self.retiring = set()  # systems being deleted right now: nothing may republish their settings
        self.on_report = None   # called with (id, state, reported_at) for every status report
        self.on_forget = None   # called with the id of a deleted system
        self.actors = {}        # system id -> (username, "on" | "off", time) of the last button press
        self.commands = {}      # system id -> {command id: entry} (the 5 most recent)
        self.fw_seen = {}       # system id -> last firmware version reported
        # A controller reports every 30 s and on every change. Someone holding one controller's MQTT password
        # could send thousands a second; beyond this many a minute the extra reports are dropped unread.
        self.report_limiter = logic.RateLimiter(max_events=120, window_sec=60, max_keys=2000)
        self._skew_warned = {}          # system id -> when a clock-difference warning was last logged
        self.on_ack = None      # called with (id, entry) when a controller answers a command
        self.on_firmware = None # called with (id, old, new) when the reported firmware changes
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="garden-backend")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 30)

    def start(self):
        self.client.username_pw_set(MQTT_USER, MQTT_PASS)
        self.client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()      # first: the DISCONNECT packet is sent by the network loop, which must still run
        self.client.loop_stop()

    def connected(self):
        return self.client.is_connected()

    # ---- incoming
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT connect failed: %s", reason_code)
            return
        log.info("MQTT connected")
        # Do NOT subscribe before the list of systems is known: with an empty list every controller
        # message would be ignored. If the database cannot be read now, retry in the background
        # (a paho callback must not block for long, and disconnect() would switch reconnecting off).
        if not self._setup(client):
            log.error("Could not read systems from the database; trying again every 5 s")
            threading.Thread(target=self._setup_retry, args=(client,), daemon=True).start()

    def _setup(self, client):
        try:
            with db.connect() as con:
                rows = con.execute("SELECT * FROM devices").fetchall()
        except Exception:
            log.exception("Could not read systems from the database")
            return False
        # Learn which systems exist BEFORE subscribing, so stale retained messages of
        # deleted systems are ignored instead of being remembered.
        with self.lock:
            self.known = {r["id"] for r in rows}
        client.subscribe([("garden/+/state", 1), ("garden/+/online", 1), ("garden/+/ack", 1)])
        for row in rows:
            publish_latest(row["id"])         # the stored row as it is NOW, serialised with the saves
        return True

    def _setup_retry(self, client):
        while client.is_connected():
            time.sleep(5)
            if not client.is_connected() or self._setup(client):
                return

    def _on_message(self, client, userdata, msg):
        # paho's network thread has no handler of its own: an exception here would end it, and the
        # backend would silently stop receiving anything. Whatever a controller sends, keep going.
        try:
            self._handle_message(msg)
        except Exception:
            log.exception("Ignored a message that could not be processed (topic %s)", msg.topic)

    def _handle_message(self, msg):
        parsed = logic.parse_device_topic(msg.topic)
        if not parsed or len(msg.payload) > 2048:
            return
        dev, kind = parsed
        payload = msg.payload.decode("utf-8", "replace")
        now = time.time()
        with self.lock:
            if dev not in self.known:
                return
            if kind == "online":
                if payload:
                    self.online[dev] = payload
                else:
                    self.online.pop(dev, None)
                return
            if kind == "ack":
                ack = logic.sanitize_ack(logic.parse_json(payload))
                entry = self.commands.get(dev, {}).get(ack["id"]) if ack else None
                if entry is None:
                    return                     # unknown or malformed: ignore
                # Only the first answer counts, and it must name the command that was sent: a repeated or
                # mismatched ack (someone holding this controller's password) must cause no more work.
                if entry["ok"] is not None or ack["cmd"] != entry["action"]:
                    return
                entry.update(ok=ack["ok"], reason=ack["reason"], acked_at=now)
            elif not payload:
                self.states.pop(dev, None)
                return
        if kind == "ack":
            if self.on_ack:
                self.on_ack(dev, dict(entry))
            return
        if not self.report_limiter.allow(dev):
            return
        with self.lock:
            state = logic.sanitize_state(logic.parse_json(payload))
            if state is None:
                log.warning("Discarded a malformed status report from %s", dev)
                return
            ts = state.get("ts")
            numeric = isinstance(ts, (int, float)) and not isinstance(ts, bool)
            if not msg.retain:
                # A live report is dated by THIS computer's clock: the controller's own clock may be wrong
                # (or stuck), and a wrong time would show wrong "Finished" times and a wrong online state.
                reported = now
            elif numeric and abs(ts - now) < 300:
                reported = ts
            else:
                # A stored (retained) report from an earlier session, or one with no usable time:
                # never present it as fresh. A real old time stays; no usable time means "unknown".
                reported = ts if numeric and 0 < ts < now else None
            self.states[dev] = (state, reported)
            if numeric and not msg.retain and abs(ts - now) > 20:
                # The controller's clock and this computer's clock disagree: commands carry an expiry time, so
                # a large difference makes Starts fail. Say so, at most once an hour per system.
                if len(self._skew_warned) > 2000:
                    self._skew_warned.clear()
                if now - self._skew_warned.get(dev, 0) > 3600:
                    self._skew_warned[dev] = now
                    log.warning("Clock difference of %d s between %s and this computer: Starts may be refused "
                                "(expired/bad), and status or Finished times may be wrong. Check NTP on both.", int(ts - now), dev)
            old_fw, new_fw = self.fw_seen.get(dev), state.get("fw")
            if new_fw:
                self.fw_seen[dev] = new_fw
        if old_fw and new_fw and old_fw != new_fw and self.on_firmware:
            self.on_firmware(dev, old_fw, new_fw)
        if self.on_report:                 # outside the lock: it only queues work
            self.on_report(dev, state, reported)

    def note_actor(self, dev, username, action):
        with self.lock:
            self.actors[dev] = (username, action, time.time())

    def actor_of(self, dev, ev):
        """Who pressed the button for this event, if it was within the last two minutes."""
        with self.lock:
            entry = self.actors.get(dev)
        if not entry or time.time() - entry[2] > 120:
            return None
        username, action, _ = entry
        if ev["event"] == "started" and action == "on" and ev.get("source") == "manual":
            return username
        if ev["event"] == "stopped" and action == "off" and ev.get("reason") == "manual_off":
            return username
        return None

    def register_command(self, dev, cid, action, username, duration):
        with self.lock:
            box = self.commands.setdefault(dev, {})
            box[cid] = {"id": cid, "action": action, "user": username, "duration": duration,
                        "sent_at": time.time(), "ok": None, "reason": "", "acked_at": None}
            while len(box) > 5:
                box.pop(next(iter(box)))

    def drop_command(self, dev, cid):
        with self.lock:
            self.commands.get(dev, {}).pop(cid, None)

    def latest_command(self, dev, now):
        """The most recent command (shown for 10 minutes), as the app displays it."""
        with self.lock:
            box = self.commands.get(dev)
            entry = dict(list(box.values())[-1]) if box else None
        if not entry or now - entry["sent_at"] > 600:
            return None
        return logic.command_view(entry, now)

    def snapshot(self, dev):
        with self.lock:
            state, reported = self.states.get(dev, (None, None))
            return state, self.online.get(dev), reported

    # ---- outgoing
    def publish_config(self, row):
        payload = logic.device_config_payload(
            row["cfg_ver"], row["max_run_sec"], row["tz_min"], json.loads(row["schedules"]),
            bool(row["catch_up"]), row["max_daily_sec"])
        self.client.publish(f"garden/{row['id']}/config",
                            json.dumps(payload, separators=(",", ":")), qos=1, retain=True)

    def send_command(self, dev, payload):
        """Commands are never retained, so a device that reconnects later cannot
        replay an old 'on'."""
        if not self.connected():
            return False
        info = self.client.publish(f"garden/{dev}/cmd",
                                   json.dumps(payload, separators=(",", ":")),
                                   qos=1, retain=False)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            return True
        if info.rc == mqtt.MQTT_ERR_NO_CONN:
            # The link dropped between the check above and the publish. paho keeps a QoS 1 message and sends it
            # after reconnecting, so it may still reach the controller (within its 60 s expiry). Not "failed":
            # the app then shows the real outcome (confirmed, or no answer).
            log.warning("Command for %s queued while the broker link dropped", dev)
            return "queued"
        return False

    def add_known(self, dev):
        with self.lock:
            self.known.add(dev)

    def forget(self, dev):
        with self.lock:
            self.known.discard(dev)
            self.states.pop(dev, None)
            self.online.pop(dev, None)
            self.actors.pop(dev, None)
            self.commands.pop(dev, None)
            self.fw_seen.pop(dev, None)
        if self.on_forget:
            self.on_forget(dev)

    def retire_device(self, row):
        """Best effort, only reaches a controller that is online right now: stop any
        watering and wipe its stored schedules, so it cannot keep running them."""
        dev = row["id"]
        self.retiring.add(dev)       # before the wipe goes out: the controller will report the wipe's higher version
        wipe = logic.device_config_payload(logic.next_config_version(row["cfg_ver"], time.time()), row["max_run_sec"],
                                           row["tz_min"], [], False, row["max_daily_sec"])
        if self.connected():
            self.client.publish(f"garden/{dev}/config",
                                json.dumps(wipe, separators=(",", ":")), qos=1, retain=False)
            self.send_command(dev, {"cmd": "off"})

    def clear_device(self, dev):
        """Remove every retained message of a deleted system. Deleting its login restarts
        the broker, so wait until this backend is connected again first."""
        deadline = time.time() + 30
        while not self.connected() and time.time() < deadline:
            time.sleep(0.5)
        if not self.connected():
            log.error("Could not clear retained messages of %s: broker not reachable", dev)
            return
        for suffix in ("config", "state", "online"):
            info = self.client.publish(f"garden/{dev}/{suffix}", None, qos=1, retain=True)
            try:
                info.wait_for_publish(timeout=5)
            except (ValueError, RuntimeError):
                log.warning("Clearing garden/%s/%s may not have completed", dev, suffix)
        self.forget(dev)


bridge = Bridge()


def _recipients(dev):
    with db.connect() as con:
        row = con.execute("SELECT name FROM devices WHERE id=?", (dev,)).fetchone()
        if not row:
            return None, []
        return row["name"], [r["token"] for r in db.notification_recipients(con, dev)]


def _drop_dead_token(token):
    with db.connect() as con:
        db.remove_push_token(con, token)


def audit(actor, action, dev=None, name=None, command_id=None, result=None, **detail):
    """Write one line to the permanent activity log. Never raises: a logging problem must
    not stop a valve command or a login."""
    try:
        with db.connect() as con:
            db.audit_add(con, time.time(), actor, action, device_id=dev, device_name=name,
                         command_id=command_id, detail=detail, result=result)
    except Exception:
        log.exception("Could not write the activity log")


_WHO = {"schedule": "schedule", "catchup": "schedule (catch-up)"}


def _audit_watering(ev):
    who = bridge.actor_of(ev["dev"], ev)
    if ev["event"] == "started":
        who = who or _WHO.get(ev.get("source"), "controller")
        audit(who, "watering_started", ev["dev"], source=ev.get("source"),
              duration=ev.get("duration"))
    else:
        who = who or "controller"
        audit(who, "watering_stopped", ev["dev"], reason=ev.get("reason"), ran=ev.get("ran"))


def _audit_ack(dev, entry):
    try:
        with db.connect() as con:
            db.audit_set_result(con, entry["id"], "confirmed" if entry["ok"] else
                                (entry["reason"] or "refused"))
    except Exception:
        log.exception("Could not record a controller acknowledgement")


_dropped_lock = threading.Lock()


def _allow_event(dev_id):
    if event_limiter.allow(dev_id):
        return True
    with _dropped_lock:
        dropped_events[dev_id] = dropped_events.get(dev_id, 0) + 1
    return False


notifier = push.Notifier(push.FcmSender(FCM_CREDENTIALS), _recipients, _drop_dead_token,
                         actor_of=bridge.actor_of, on_event=_audit_watering,
                         allow_event=_allow_event)
def _on_report(dev, state, reported):
    notifier.feed(dev, state, reported)
    _heal_config_version(dev, state)
    _note_skips(dev, state)


_skips_seen = {}     # system id -> the controller's skip counter at the last report
_skips_pending = {}  # system id -> [skips not yet written to the log, last reason, time of the last line]


def _note_skips(dev, state):
    """A schedule that did not start (valve busy, daily limit) leaves no other trace: the controller counts them
    and this writes at most one activity-log line an hour per system. The first report after this program
    starts is only the baseline."""
    n = state.get("skips")
    if not isinstance(n, (int, float)):
        return
    last = _skips_seen.get(dev)
    if len(_skips_seen) > 2000:
        _skips_seen.clear(); _skips_pending.clear()
    _skips_seen[dev] = n
    if last is None:
        return
    new = n - last if n >= last else n          # a lower counter means the controller restarted
    if new <= 0:
        return
    p = _skips_pending.setdefault(dev, [0, None, -3600.0])
    p[0] += int(new)
    p[1] = state.get("skipWhy")
    now = time.monotonic()
    if now - p[2] >= 3600:
        audit("controller", "schedule_skipped", dev, count=p[0], why=p[1])
        p[0], p[2] = 0, now


_publish_lock = threading.Lock()


def publish_latest(dev_id):
    """Publish the CURRENT stored settings of a system. Two saves racing each other both end up
    publishing the final row, so the retained settings can never be older than the database."""
    if dev_id in bridge.retiring:
        return None            # being deleted: its stored schedules were wiped on purpose and must not come back
    with _publish_lock:
        with db.connect() as con:
            row = con.execute("SELECT * FROM devices WHERE id=?", (dev_id,)).fetchone()
        if row:
            bridge.publish_config(row)
        return row


_healed_audited = {}    # system id -> when the activity log last got a "healed" line for it
_heal_checked = {}    # system id -> when its reported version was last compared with the database


def _heal_config_version(dev, state):
    """A controller that runs a configuration NEWER than the database knows (the database was restored
    from a backup): move the version past it and publish the stored settings again, so the controller
    takes them and the app does not show a wrong "applied"."""
    if dev in bridge.retiring:
        return        # being deleted: its wipe carries a higher version on purpose, and must not be undone
    try:
        v = state.get("cfgVer")
        # A reported version far ahead of the clock-based numbering cannot be genuine: following it would
        # push the next saves toward 2^32, which the controller cannot hold. Ignore it (an hour of margin:
        # versions are the clock at the time of the save, plus a few when several saves land in one second).
        if (not isinstance(v, int) or isinstance(v, bool) or v <= 0 or v >= 2 ** 32 - 1
                or v > time.time() + 3600):
            return
        # A controller reports every few seconds; someone holding one controller's password could send
        # these in a flood. Compare with the database at most once every 5 s per system.
        now = time.monotonic()
        if now - _heal_checked.get(dev, -10) < 5:
            return
        if len(_heal_checked) > 2000:
            _heal_checked.clear()
        _heal_checked[dev] = now
        with db.connect() as con:                  # a plain read first: no write lock on every report
            row = con.execute("SELECT cfg_ver FROM devices WHERE id=?", (dev,)).fetchone()
        if not row or v <= row["cfg_ver"]:
            return
        with db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT cfg_ver FROM devices WHERE id=?", (dev,)).fetchone()
            if not row or v <= row["cfg_ver"]:
                return
            con.execute("UPDATE devices SET cfg_ver=? WHERE id=?",
                        (logic.next_config_version(v, time.time()), dev))
            row = con.execute("SELECT * FROM devices WHERE id=?", (dev,)).fetchone()
        log.warning("Controller %s runs configuration version %s, newer than the database: "
                    "publishing the stored settings again", dev, v)
        publish_latest(dev)
        # The healing itself always happens; the activity-log line is written once an hour per system, so a
        # flood of rising versions cannot push useful entries out of the log.
        if now - _healed_audited.get(dev, -3600.0) >= 3600:
            if len(_healed_audited) > 2000:
                _healed_audited.clear()
            _healed_audited[dev] = now
            audit("system", "config_version_healed", dev, **{"from": v, "to": row["cfg_ver"]})
    except Exception:
        log.exception("Could not reconcile the configuration version of %s", dev)


bridge.on_report = _on_report
bridge.on_forget = notifier.forget
bridge.on_ack = _audit_ack
_fw_audited = {}    # system id -> when the activity log last got a "firmware changed" line for it


VALVE_AUDIT_PER_HOUR = 60       # activity-log lines per system per hour, for Starts and for Stops separately
_valve_audited = {}             # (system id, "on"/"off") -> [start of the hour window, lines written, lines left out]


def _valve_audit_flush(dev=None, op=None, entry=None):
    """Say once how many command lines were left out (a flood must leave a trace)."""
    items = [((dev, op), entry)] if entry is not None else list(_valve_audited.items())
    for (d, o), e in items:
        if e[2]:
            audit("system", "valve_log_suppressed", d, op=o, count=e[2])
            e[2] = 0


def _valve_audit_allowed(dev, op):
    """A looping client may not push real history out of the log. Starts and Stops have a quota each (so a flood of
    one cannot hide the other); past it the commands are still carried out, only the log lines are left out,
    and one summary line says how many."""
    now = time.monotonic()
    key = (dev, "on" if op == "on" else "off")
    e = _valve_audited.get(key)
    if e is None:
        if len(_valve_audited) > 2000:
            _valve_audited.clear()
        e = _valve_audited[key] = [now, 0, 0]
    if now - e[0] >= 3600:
        _valve_audit_flush(key[0], key[1], e)
        e[0], e[1] = now, 0
    if e[1] >= VALVE_AUDIT_PER_HOUR:
        e[2] += 1
        return False
    e[1] += 1
    return True


def _audit_firmware(dev, old, new):
    """One line an hour per system: a forged flood of changing version strings must not push real history out."""
    now = time.monotonic()
    if now - _fw_audited.get(dev, -3600.0) < 3600:
        return
    if len(_fw_audited) > 2000:
        _fw_audited.clear()
    _fw_audited[dev] = now
    audit("controller", "firmware_changed", dev, **{"from": old, "to": new})


bridge.on_firmware = _audit_firmware


def broker_user(action, dev_id, password=None):
    """Add / change / remove a device's MQTT login via the small root helper."""
    try:
        result = subprocess.run(
            ["sudo", "-n", BROKER_HELPER, action, dev_id],
            input=(password + "\n") if password else None,
            text=True, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        log.exception("broker helper could not run")
        raise HTTPException(502, "Could not update broker credentials")
    if result.returncode != 0:
        log.error("broker helper failed (%s): %s", result.returncode, result.stderr.strip())
        raise HTTPException(502, "Could not update broker credentials")


# ===================================================================== app
_stop_purge = threading.Event()


def _report_dropped_events():
    """Write one line per system whose watering events were held back by the hourly limit."""
    with _dropped_lock:
        counts = dict(dropped_events)
        dropped_events.clear()
    for dev_id, n in counts.items():
        with db.connect() as con:
            row = con.execute("SELECT name FROM devices WHERE id=?", (dev_id,)).fetchone()
        audit("system", "events_dropped", dev_id, row["name"] if row else None, count=n)


def _flush_skips():
    """Skips counted after the hour's log line are written here, so they do not wait for the next skip."""
    now = time.monotonic()
    for dev, p in list(_skips_pending.items()):
        if p[0] and now - p[2] >= 3600:
            audit("controller", "schedule_skipped", dev, count=p[0], why=p[1])
            p[0], p[2] = 0, now


def _purge_audit():
    _flush_skips()
    try:
        with db.connect() as con:
            db.audit_purge(con, time.time() - AUDIT_KEEP_DAYS * 86400)
            db.audit_trim(con, AUDIT_MAX_ROWS)
            db.purge_known_ips(con, time.time() - KNOWN_IP_DAYS * 86400)
            db.purge_refresh_tokens(con, time.time())
            db.purge_blocked_ips(con, time.time())
    except Exception:
        log.exception("Could not remove old activity log lines")
    _valve_audit_flush()
    n = unknown_name_log.flush()
    if n:
        audit("system", "login_failed_suppressed", count=n)


def _purge_loop():
    while not _stop_purge.wait(3600):           # every hour, so a long-running service stays tidy
        # One failing step (for example "database is locked") must not end this thread for good:
        # the size cap of the activity log depends on it.
        for step in (_purge_audit, _report_dropped_events):
            try:
                step()
            except Exception:
                log.exception("Hourly clean-up step %s failed; it will be tried again next hour",
                              step.__name__)


@asynccontextmanager
async def lifespan(app):
    if len(JWT_SECRET) < 32:
        raise RuntimeError("GARDEN_JWT_SECRET must be set (at least 32 characters)")
    if not MQTT_PASS:
        raise RuntimeError("GARDEN_MQTT_PASS must be set")
    try:    # room for a Stop next to slow requests (the default pool has 40 threads for every endpoint)
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = THREAD_POOL
    except Exception:
        log.warning("Could not enlarge the worker thread pool; the default stays")
    db.init()
    _purge_audit()
    threading.Thread(target=_purge_loop, name="audit-purge", daemon=True).start()
    bridge.start()
    notifier.start()
    yield
    _stop_purge.set()
    notifier.stop()
    bridge.stop()


_docs = os.environ.get("GARDEN_DEBUG_DOCS") == "1"
app = FastAPI(
    title="Noyyal backend", version=VERSION, lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _docs else None,
)


@app.middleware("http")
async def _no_store(request, call_next):
    """Tokens, a controller's password and the activity log must never be kept by a cache or a proxy."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def _validation_error(request, exc):
    """FastAPI's own 422 answer echoes the rejected input back, and a lone surrogate in it (\\ud800 in a JSON
    body) makes that crash with a 500. Say only where and why, never what was sent."""
    problems = [{"loc": [str(p) for p in e.get("loc", ())], "msg": str(e.get("msg", "invalid"))}
                for e in exc.errors()[:10]]
    return JSONResponse(status_code=422, content={"detail": problems})


# ------------------------------------------------------------------ models
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=200)


class LogoutIn(RefreshIn):
    push_token: str | None = Field(default=None, min_length=20, max_length=4096)


class DeviceCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    admin_password: str = Field(min_length=1, max_length=256)     # the admin's OWN current password


class ValveIn(BaseModel):
    action: Literal["on", "off"]
    duration_sec: int | None = Field(default=None, ge=logic.MIN_MAX_RUN_SEC, le=logic.HARD_CEILING_SEC)


class ScheduleIn(BaseModel):
    en: bool
    days: int = Field(ge=0, le=127)          # bit0 = Sunday ... bit6 = Saturday
    h: int = Field(ge=0, le=23)
    m: int = Field(ge=0, le=59)
    dur: int = Field(ge=1, le=logic.HARD_CEILING_SEC)   # the minimum (10 s) is checked in validate_config, which names the schedule
    # 0 = on the chosen weekdays; 2..30 = every N days, counted from the local day number "anchor"
    # (days since 1970-01-01 in the system's timezone) and then "days" is not used.
    every: int = Field(default=0, ge=0, le=logic.MAX_EVERY)
    anchor: int = Field(default=0, ge=0, le=1_000_000)


class ConfigIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    max_run_sec: int | None = Field(default=None, ge=logic.MIN_MAX_RUN_SEC,
                                    le=logic.HARD_CEILING_SEC)
    max_daily_sec: int | None = Field(default=None, ge=logic.MIN_MAX_DAILY_SEC,
                                      le=logic.MAX_MAX_DAILY_SEC)
    tz_min: int | None = Field(default=None, ge=-720, le=840)
    catch_up: bool | None = None
    schedules: list[ScheduleIn] | None = Field(default=None, max_length=logic.MAX_SCHEDULES)
    # The configuration version the app was showing when the person pressed Save. If someone else
    # changed the schedules since, the save is refused (409) instead of overwriting their change.
    base_ver: int | None = Field(default=None, ge=0)
    # Needed only when a limit goes UP (a stolen session must not be able to lift the safety limits).
    admin_password: str | None = Field(default=None, min_length=1, max_length=256)


class PushTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=4096)


class NotifyIn(BaseModel):
    enabled: bool


class AdminConfirmIn(BaseModel):
    admin_password: str = Field(min_length=1, max_length=256)     # the admin's OWN current password


class UserCreateIn(BaseModel):
    admin_password: str = Field(min_length=1, max_length=256)     # the admin's OWN current password
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=logic.MIN_PASSWORD_LEN, max_length=256)


class PasswordResetIn(BaseModel):
    admin_password: str = Field(min_length=1, max_length=256)     # the admin's OWN current password
    new_password: str = Field(min_length=logic.MIN_PASSWORD_LEN, max_length=256)


class PasswordChangeIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=logic.MIN_PASSWORD_LEN, max_length=256)


class UserDevicesIn(BaseModel):
    admin_password: str = Field(min_length=1, max_length=256)     # the admin's OWN current password
    device_ids: list[Annotated[str, Field(max_length=32)]] = Field(max_length=50)


# -------------------------------------------------------------------- auth
def _sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


REFRESH_GRACE_SEC = 120     # a phone whose answer was lost may retry within this time without being signed out


def issue_tokens(con, user_id, family=None, session_start=None):
    """A password sign-in starts a new chain (family). A refresh continues the chain it came from, and the
    chain can never live longer than SESSION_MAX_SEC from its start."""
    now = int(time.time())
    family = family or secrets.token_urlsafe(9)
    session_start = session_start or now
    tv = con.execute("SELECT token_ver FROM users WHERE id=?", (user_id,)).fetchone()["token_ver"]
    access = jwt.encode({"sub": str(user_id), "iat": now, "exp": now + ACCESS_TTL,
                         "typ": "access", "tv": tv, "fam": family}, JWT_SECRET, algorithm="HS256")
    refresh = secrets.token_urlsafe(32)
    con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, session_start) "
                "VALUES (?,?,?,?,?)",
                (_sha256(refresh), user_id, min(now + REFRESH_TTL, session_start + SESSION_MAX_SEC),
                 family, session_start))
    db.trim_refresh_tokens(con, user_id)
    return {"access_token": access, "refresh_token": refresh,
            "token_type": "bearer", "expires_in": ACCESS_TTL}


def current_user(authorization: str = Header(default="")):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Not signed in")
    try:
        claims = jwt.decode(authorization[7:], JWT_SECRET, algorithms=["HS256"],
                            options={"require": ["exp", "iat", "sub"]})
        user_id = int(claims["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Session expired")
    if claims.get("typ") != "access":
        raise HTTPException(401, "Session expired")
    fam = claims.get("fam")
    if not isinstance(fam, str) or not fam:
        raise HTTPException(401, "Session expired")
    with db.connect() as con:
        row = con.execute("SELECT id, username, is_admin, token_ver FROM users WHERE id=?",
                          (user_id,)).fetchone()
        # The access token belongs to one phone's chain of refresh tokens. Signing out, a replayed token
        # (reuse detection), a deleted user or the end of the 90 days all remove or expire that chain, and
        # the access token stops working with it at once instead of living on for its last 30 minutes.
        alive = row and con.execute(
            "SELECT 1 FROM refresh_tokens WHERE family=? AND user_id=? AND expires_at>=? LIMIT 1",
            (fam, user_id, int(time.time()))).fetchone()
    # "tv" changes whenever the password is changed or reset, which ends every older access token at once.
    if not row or claims.get("tv") != row["token_ver"] or not alive:
        raise HTTPException(401, "Session expired")
    return {"id": row["id"], "username": row["username"], "is_admin": bool(row["is_admin"])}


def require_admin(user=Depends(current_user)):
    if not user["is_admin"]:
        raise HTTPException(403, "Only an admin can do this")
    return user


@app.post("/api/login")
def login(body: LoginIn, request: Request):
    ip = client_ip(request)
    refuse_if_blocked(ip)
    busy = flood.active_for()
    if busy and not is_known_address(ip):
        flood.refused()                 # refused before any password check: it costs almost nothing
        raise HTTPException(429, f"Sign-in is limited for a few minutes. Try again in {max(1, busy // 60)} minute(s)")
    ipk = reserve_ip(ip)

    begun = [False]     # has the per-name throttle counted this attempt?

    def verify(pw, pw_hash):
        # An error that is no verdict about the password (the server being busy, a database error) must
        # not count against the caller's address or the name.
        try:
            return check_password(pw, pw_hash)
        except Exception:
            ip_ok(ipk)
            if begun[0]:
                throttle.refund(lock_key)
            raise
    key, name_ok = logic.parse_username(body.username)
    if ip is None:
        with _no_address_lock:
            _no_address_total[0] += 1
        allowed, count = no_address_log.take()
        if allowed:
            audit("system", "login_no_address", count=1 + (count or 0))
    # The lock is per (name, address): a stranger can lock only their own address out of a name,
    # never the owner's. Without an address the name alone is used.
    lock_key = f"{key}|{logic.ip_key(ip)}" if ip else key
    if name_fails.is_full(key) and not is_known_address(ip):
        # Many failures for this name from all over: only addresses that signed in before may try.
        # (1.0.57) A refused try is not a wrong password: it must not count toward the 24 h address block, or the owner
        # typing the right password from a new address would get blocked. The slow check is capped per address instead.
        if brake_refusals.reserve(logic.ip_key(ip) if ip else "none"):
            verify(body.password, logic.DUMMY_HASH)
        flood_failure()
        ip_ok(ipk)
        raise HTTPException(429, "Too many attempts. Try again later")
    wait = throttle.begin(lock_key)
    if wait:
        # Same work as a real attempt, so a locked name cannot be told apart by speed.
        verify(body.password, logic.DUMMY_HASH)
        flood_failure()
        log.warning("Login attempt for locked name %r from %s", name_for_log(key, name_ok, False), ip or "unknown address")
        ip_failed(ipk)
        raise HTTPException(429, f"Too many attempts. Try again in {wait} seconds")
    begun[0] = True
    row = None
    if name_ok:
        try:
            with db.connect() as con:
                row = con.execute("SELECT id, pw_hash FROM users WHERE username=?", (key,)).fetchone()
        except Exception:
            ip_ok(ipk)
            throttle.refund(lock_key)
            raise
    ok = verify(body.password, row["pw_hash"] if row else logic.DUMMY_HASH)
    if row and ok:
        throttle.success(lock_key)
        ip_ok(ipk)
        seen_hash = row["pw_hash"]            # the hash that was just verified: the session is issued only if it is still current
        if logic.needs_rehash(seen_hash):               # an older, weaker hash: replace it now
            try:
                new_hash = hash_password(body.password)
                with db.connect() as con:
                    # only if the password is still the one that was verified: a reset in between must win
                    if con.execute("UPDATE users SET pw_hash=? WHERE id=? AND pw_hash=?",
                                   (new_hash, row["id"], seen_hash)).rowcount == 1:
                        seen_hash = new_hash
            except Exception:
                log.exception("Could not upgrade a password hash")
        with db.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            # The password check is slow. If the password was reset or changed while it ran, the old password
            # must not get a session that outlives that reset.
            now_row = con.execute("SELECT pw_hash FROM users WHERE id=?", (row["id"],)).fetchone()
            if not now_row or now_row["pw_hash"] != seen_hash:
                raise HTTPException(401, "This password was changed just now. Sign in again")
            if not signin_limiter.allow(row["id"]):
                raise HTTPException(429, "Too many sign-ins for this user in the last hour. Try again later")
            con.execute("DELETE FROM refresh_tokens WHERE expires_at < ?", (int(time.time()),))
            tokens = issue_tokens(con, row["id"])
        note_known_address(ip)
        audit(key, "login", ip=ip)
        return tokens
    # Wrong username or password (a made-up name is counted like a real one).
    shown_in_log = name_for_log(key, name_ok, bool(row))
    throttle.fail(lock_key)
    if name_fails.reserve(key) and name_fails.is_full(key):    # the failure that fills it: say so once
        audit(shown_in_log[:64], "login_name_brake")
    flood_failure()
    log.warning("Failed login for %r from %s", shown_in_log, ip or "unknown address")
    if row:
        audit(key[:64], "login_failed", ip=ip)            # a real account: at most a few per address per 15 minutes
    else:
        allowed, suppressed = unknown_name_log.take()     # made-up names: sampled, so a flood cannot fill the log
        if suppressed:
            audit("system", "login_failed_suppressed", count=suppressed)
        if allowed:
            audit(shown_in_log[:64], "login_failed", ip=ip)
    ip_failed(ipk)
    raise HTTPException(401, "Wrong username or password")


LATE_RETRY_MAX_SEC = 24 * 3600     # a lost refresh answer is forgiven this long after the token was used, no longer


def _late_retry_ok(con, row, token_hash, now):
    """A phone whose refresh answer was lost retries whenever the app next calls the server: minutes or hours
    later, long after REFRESH_GRACE_SEC. That is told apart from a stolen copy by what happened to the chain
    since: within LATE_RETRY_MAX_SEC (24 hours) of its use, the token is forgiven only if it is the LAST one used up (nothing newer was used), the token it
    produced was never used (the chain still ends in an unused one), and it was never used twice before. Once
    anyone uses a second token of the chain, or the same one twice, an old token is caught as before."""
    if row["retried"] or now - row["rotated_at"] > LATE_RETRY_MAX_SEC:
        return False
    fam = row["family"] or token_hash
    if con.execute("SELECT 1 FROM refresh_tokens WHERE family=? AND rotated_at>=? AND token_hash!=? LIMIT 1",
                   (fam, row["rotated_at"], token_hash)).fetchone():
        return False
    return con.execute("SELECT 1 FROM refresh_tokens WHERE family=? AND rotated_at=0 AND expires_at>? LIMIT 1",
                       (fam, now)).fetchone() is not None


@app.post("/api/refresh")
def refresh(body: RefreshIn, request: Request):
    # Deliberately NOT blocked by the address block: a refresh token has 256 random bits (nothing to
    # guess), and phones that share an address with someone who mistyped must keep their session.
    token_hash = _sha256(body.refresh_token)
    reused = None
    flood_user = None
    ended = False
    with db.connect() as con:
        # An unknown token (the usual junk) is answered from a plain read, without taking the write lock.
        if con.execute("SELECT 1 FROM refresh_tokens WHERE token_hash=?", (token_hash,)).fetchone() is None:
            raise HTTPException(401, "Session expired")
        # One writer at a time from the first read: a password reset that deletes this user's tokens cannot
        # slip in between reading the token and issuing the new one.
        con.execute("BEGIN IMMEDIATE")
        now = time.time()
        row = con.execute("SELECT user_id, expires_at, family, rotated_at, session_start, retried "
                          "FROM refresh_tokens WHERE token_hash=?", (token_hash,)).fetchone()
        if not row or row["expires_at"] < now:
            raise HTTPException(401, "Session expired")
        # The app refreshes about every 30 minutes. A client doing it in a loop would push other phones'
        # tokens out of the user's 20 slots, so this is limited per user (a wrong token never gets here).
        # (The limit applies only where a new token is issued, below: a reuse of a used-up token must always
        # reach its check, or a thief who keeps the limit full could keep the owner from ever raising the alarm.)
        late = bool(row["rotated_at"]) and now - row["rotated_at"] > REFRESH_GRACE_SEC
        if late and not _late_retry_ok(con, row, token_hash, now):
            # A token that was already used up is being used again, after the short grace period. Either a
            # copy was taken, or this phone is replaying an old one: end this chain. The thief and the phone
            # both lose it (the owner just signs in again); other phones' chains are not touched.
            db.drop_family(con, row["family"] or token_hash)
            # A copied token is a security event: stop this user's notifications too (their phones register
            # again the next time the app is opened).
            db.remove_all_push_tokens(con, row["user_id"])
            who = con.execute("SELECT username FROM users WHERE id=?", (row["user_id"],)).fetchone()
            reused = who["username"] if who else "?"
        else:
            if not refresh_limiter.allow(row["user_id"]):
                raise HTTPException(429, "Too many refreshes. Wait a moment")
            if not chain_limiter.allow(row["family"] or token_hash):
                raise HTTPException(429, "Too many refreshes. Wait a while")
            # Fail closed: a pile of recent used-up tokens means a flood (a real phone makes about 2 an hour), and
            # forgetting the oldest would let the alarm for a copied token be flushed away. End that chain instead.
            flooded = db.flooded_family(con, row["user_id"])
            if flooded:
                db.drop_family(con, flooded)
                db.remove_all_push_tokens(con, row["user_id"])
                who = con.execute("SELECT username FROM users WHERE id=?", (row["user_id"],)).fetchone()
                flood_user = who["username"] if who else "?"
                ended = flooded == (row["family"] or token_hash)
            if not ended:
                # Rotate: the used token stays usable for REFRESH_GRACE_SEC more seconds, so that a phone whose
                # answer got lost on a weak connection can ask again instead of being signed out.
                second_use = bool(row["rotated_at"])
                if not second_use and con.execute(
                        "UPDATE refresh_tokens SET rotated_at=? WHERE token_hash=? AND rotated_at=0",
                        (int(now), token_hash)).rowcount != 1:
                    # Another request with the same token won the race a moment ago. That is exactly what the
                    # grace period is for: carry on if it was rotated just now, otherwise the token is gone.
                    again = con.execute("SELECT rotated_at FROM refresh_tokens WHERE token_hash=?",
                                        (token_hash,)).fetchone()
                    if not again or not again["rotated_at"] or now - again["rotated_at"] > REFRESH_GRACE_SEC:
                        raise HTTPException(401, "Session expired")
                    second_use = True
                if second_use:
                    # The same token is used a second time inside the grace period: a retry after a lost answer,
                    # or a copy. Whatever the FIRST use was given is retired now (it stays valid only for the
                    # grace period). So the two users cannot carry on side by side: whoever holds the retired one
                    # presents it later and is caught by the reuse check above, which ends the whole chain.
                    con.execute("UPDATE refresh_tokens SET rotated_at=?, retried=1 WHERE family=? AND rotated_at=0",
                                (int(now), row["family"] or token_hash))
                    con.execute("UPDATE refresh_tokens SET retried=1 WHERE token_hash=?", (token_hash,))
                try:
                    tokens = issue_tokens(con, row["user_id"], row["family"] or token_hash,
                                          row["session_start"] or int(now))
                except (TypeError, sqlite3.IntegrityError):      # the user was deleted a moment ago
                    raise HTTPException(401, "Session expired")
    if flood_user is not None:
        audit(flood_user, "token_chain_flood")
    if reused is not None:      # (the deletion above is committed by leaving the block normally)
        audit(reused, "token_reuse")
        raise HTTPException(401, "Session expired")
    if ended:
        raise HTTPException(401, "Session expired")
    if not late:                # a forgiven late retry could be a copy: it must not earn a "known address" pass
        note_known_address(client_ip(request))
    return tokens


@app.post("/api/logout", status_code=204)
def logout(body: LogoutIn):
    th = _sha256(body.refresh_token)
    with db.connect() as con:
        row = con.execute("SELECT user_id, family FROM refresh_tokens WHERE token_hash=?", (th,)).fetchone()
        if row is None:
            return Response(status_code=204)      # nothing to end: no write lock for unknown tokens
        if row and body.push_token:
            # Signing out also stops this phone's notifications, even if the earlier
            # "unregister" call could not get through.
            db.remove_push_token(con, body.push_token, row["user_id"])
        # The whole chain ends, including the copy of this token that a rotation left in its grace period
        # (or a copy of the old one could still open a new session after "sign out").
        con.execute("DELETE FROM refresh_tokens WHERE token_hash=?", (th,))
        if row and row["family"]:
            db.drop_family(con, row["family"])
    return Response(status_code=204)


# ----------------------------------------------------------------- devices
def get_device(user, dev_id):
    if not logic.DEVICE_ID_RE.fullmatch(dev_id):
        raise HTTPException(404, "Unknown system")
    with db.connect() as con:
        row = db.get_visible_device(con, user, dev_id)
    if not row:
        raise HTTPException(404, "Unknown system")   # same answer for "hidden" and "missing"
    return row


def device_view(row, user=None):
    state, online, reported_at = bridge.snapshot(row["id"])
    notify = True
    if user is not None:
        with db.connect() as con:
            notify = db.notify_enabled(con, user["id"], row["id"])
    return {
        "id": row["id"],
        "name": row["name"],
        "notify": notify,        # this user's own switch; nobody else can change it
        "config": {
            "version": row["cfg_ver"],
            "max_run_sec": row["max_run_sec"],
            "max_daily_sec": row["max_daily_sec"],
            "tz_min": row["tz_min"],
            "catch_up": bool(row["catch_up"]),
            "schedules": json.loads(row["schedules"]),
        },
        "status": logic.build_status(state, online, reported_at, row["cfg_ver"], time.time()),
        "command": bridge.latest_command(row["id"], time.time()),
    }


@app.get("/api/ip")
def my_address(request: Request, user=Depends(current_user)):
    """Shows a signed-in user the address this server sees. Use it to check that per-IP
    blocking can work: call it from a phone on mobile data."""
    ip = client_ip(request)
    return {"ip": ip, "ip_rules_active": ip is not None}


@app.get("/api/health")
def health(request: Request):
    """Public: only "ok". Asked from this machine itself (no address and no forwarding header at
    all), the details too."""
    forwarded = any(h in request.headers for h in ("x-forwarded-for", "forwarded", "x-real-ip"))
    if client_ip(request) is None and not forwarded:
        return {"ok": True, "mqtt": bridge.connected(), "version": VERSION,
                "logins_without_address": no_address_count()}
    return {"ok": True}


@app.get("/api/devices")
def list_devices(user=Depends(current_user)):
    with db.connect() as con:
        rows = db.visible_devices(con, user)
    return [device_view(r, user) for r in rows]


@app.get("/api/devices/{dev_id}")
def get_one_device(dev_id: str, user=Depends(current_user)):
    return device_view(get_device(user, dev_id), user)


@app.post("/api/devices", status_code=201)
def create_device(body: DeviceCreateIn, request: Request, user=Depends(require_admin)):
    dev_name = valid_name(body.name)
    confirm_admin(user, body.admin_password, request)
    rate_limit_broker()
    dev_id = logic.new_device_id()
    with db.connect() as con:
        if con.execute("SELECT 1 FROM devices WHERE id=?", (dev_id,)).fetchone():
            raise HTTPException(500, "Please try again")   # id clash; practically never
    password = logic.new_device_password()
    try:
        broker_user("add", dev_id, password)
    except HTTPException:
        try:                         # the helper may have finished just after our time limit: leave no login behind
            broker_user("del", dev_id)
        except HTTPException:
            pass
        raise
    try:
        with db.connect() as con:
            con.execute(
                "INSERT INTO devices(id, name, max_run_sec, max_daily_sec, tz_min, cfg_ver, schedules, created_at) "
                "VALUES (?,?,?,?,?,1,'[]',?)",
                (dev_id, dev_name, logic.DEFAULT_MAX_RUN_SEC, logic.DEFAULT_MAX_DAILY_SEC,
                 logic.DEFAULT_TZ_MIN, int(time.time())))
    except Exception:
        try:                         # never let a failed clean-up hide the real error
            broker_user("del", dev_id)
        except Exception:
            log.exception("Could not remove the broker login of %s after a failed insert", dev_id)
        raise
    row = get_device(user, dev_id)
    bridge.add_known(dev_id)
    bridge.publish_config(row)
    audit(user["username"], "system_created", dev_id, name=row["name"])
    view = device_view(row, user)
    # Shown once: type these into the controller's setup page. Only a hash is kept by the broker.
    view["credentials"] = {"device_id": dev_id, "password": password}
    return view


@app.post("/api/devices/{dev_id}/rotate-password")
def rotate_password(dev_id: str, body: AdminConfirmIn, request: Request, user=Depends(require_admin)):
    get_device(user, dev_id)
    confirm_admin(user, body.admin_password, request)       # slow: the system is checked again after it
    get_device(user, dev_id)
    if dev_id in bridge.retiring:
        raise HTTPException(409, "This system is being removed")
    rate_limit_broker()
    password = logic.new_device_password()
    broker_user("set", dev_id, password)
    audit(user["username"], "system_password_rotated", dev_id)
    return {"device_id": dev_id, "password": password}


@app.delete("/api/devices/{dev_id}", status_code=204)
def delete_device(dev_id: str, body: AdminConfirmIn, request: Request, user=Depends(require_admin)):
    get_device(user, dev_id)
    confirm_admin(user, body.admin_password, request)       # slow: the row is read AFTER it (see below)
    row = get_device(user, dev_id)                          # the settings as they are now, not before the check
    rate_limit_broker()
    # 1. If the controller is online: close the valve and wipe its stored schedules.
    try:
        bridge.retire_device(row)
        time.sleep(1.5)                              # let it apply that before it is cut off
        # 2. Remove the system from the database FIRST, so that when the broker restarts the
        #    backend does not republish this system's config on reconnect.
        with db.connect() as con:
            con.execute("DELETE FROM devices WHERE id=?", (dev_id,))
    except BaseException:
        bridge.retiring.discard(dev_id)              # the delete did not happen: the system is an ordinary one again
        raise
    audit(user["username"], "system_deleted", dev_id, name=row["name"])   # only once it has happened
    bridge.forget(dev_id)
    try:
        # 3. Remove its broker login. The helper restarts the broker, which also
        #    disconnects the controller if it is still connected.
        try:
            broker_user("del", dev_id)
        except HTTPException:
            audit(user["username"], "system_login_left_behind", name=row["name"], id=dev_id)
            raise HTTPException(
                502, f"The system was removed, but its broker login could not be removed. "
                     f"On the server run: sudo {BROKER_HELPER} del {dev_id}")
    finally:
        # 4. Clear every retained message left behind (config, state, online).
        try:
            bridge.clear_device(dev_id)
        finally:
            bridge.retiring.discard(dev_id)
    return Response(status_code=204)


@app.post("/api/devices/{dev_id}/valve")
def valve(dev_id: str, body: ValveIn, user=Depends(current_user)):
    row = get_device(user, dev_id)                  # access first: an unknown or hidden system costs no budget
    if body.action == "on":
        if dev_id in bridge.retiring:
            raise HTTPException(409, "This system is being removed")
        rate_limit_user(user)
        # The same rule the app shows: online only while the last report is fresh (a retained "online" message
        # outlives a controller that lost power or a broker that crashed).
        state, online_msg, reported_at = bridge.snapshot(dev_id)
        seen = logic.build_status(state, online_msg, reported_at, row["cfg_ver"], time.time())["online"]
        if seen is None:
            raise HTTPException(409, "Waiting for this system to report. Try again in a few seconds")
        if seen is not True:
            raise HTTPException(409, "This system is offline")
        _stop_sent.pop(dev_id, None)          # a Start in between: the next Stop is a new one, never "the same Stop"
        duration = body.duration_sec or min(DEFAULT_ON_SEC, row["max_run_sec"])
        if duration > row["max_run_sec"]:
            raise HTTPException(
                422, f"Duration is more than the maximum water time ({row['max_run_sec']} s)")
        current = logic.build_status(state, None, reported_at, row["cfg_ver"], time.time())
        if current["valve"] == "on":
            raise HTTPException(409, "Already watering. Stop it first if you want to restart.")
        payload = {"cmd": "on", "duration": duration}
    else:
        duration = None
        last = _stop_sent.get(dev_id)
        st_now, _on, _rep = bridge.snapshot(dev_id)
        # "On" counts only while the controller is really online (the same freshness rule a Start uses): an offline
        # controller's last "on" is not current, and neither is a stale retained "online" after a broker crash.
        really_online = logic.build_status(st_now, _on, _rep, row["cfg_ver"], time.time())["online"] is True
        valve_open_now = really_online and isinstance(st_now, dict) and st_now.get("valve") == "on"
        # Only coalesce while the valve is reported closed: if it is open (a schedule may have started in that
        # second) this Stop is a new one and must be sent.
        if last and not valve_open_now and time.monotonic() - last[0] < STOP_COALESCE_SEC:
            # The same Stop is already on its way: answer with it (the app follows its id), do not publish again.
            return {"sent": True, "command": {"cmd": "off", "id": last[1]}, "command_id": last[1]}
        payload = {"cmd": "off"}          # always allowed: even if it looks offline, and with no request budget
    # Every command carries an id (the controller echoes it in its answer) and an expiry time
    # (a controller that gets it late ignores it).
    cid = logic.new_command_id()
    payload["id"] = cid
    payload["exp"] = int(time.time()) + logic.CMD_TTL_SEC
    bridge.register_command(dev_id, cid, body.action, user["username"], duration)
    # A Stop is always sent, but a burst of them is one line in the log: otherwise a looping client could push
    # real watering history out of the log's size limit.
    want_log = body.action == "on" or time.monotonic() - _stop_audited.get(dev_id, -10) >= 5
    if want_log and body.action != "on":
        if len(_stop_audited) > 2000:
            _stop_audited.clear()
        _stop_audited[dev_id] = time.monotonic()
    if not bridge.send_command(dev_id, payload):
        bridge.drop_command(dev_id, cid)
        _audit_ack(dev_id, {"id": cid, "ok": False, "reason": "not_sent"})
        raise HTTPException(503, "Message service unavailable, try again")
    bridge.note_actor(dev_id, user["username"], body.action)
    if want_log and _valve_audit_allowed(dev_id, body.action):
        # Logged AFTER the command has gone out: a busy or locked database must never delay a Stop.
        try:
            audit(user["username"], "valve_command", dev_id, command_id=cid, op=body.action, duration=duration)
        except Exception:
            log.exception("Could not write the valve_command log line")
    if body.action != "on":
        if len(_stop_sent) > 2000:
            _stop_sent.clear()
        _stop_sent[dev_id] = (time.monotonic(), cid)
    return {"sent": True, "command": payload, "command_id": cid}


@app.put("/api/devices/{dev_id}/config")
def put_config(dev_id: str, body: ConfigIn, request: Request, user=Depends(current_user)):
    rate_limit_user(user)
    get_device(user, dev_id)                        # 404 for unknown or hidden systems
    # Everyone who can see a system may edit its schedules. The safety cap
    # (maximum water time), the name and the timezone are admin-only.
    if not user["is_admin"] and (body.name is not None or body.max_run_sec is not None
                                 or body.max_daily_sec is not None
                                 or body.tz_min is not None or body.catch_up is not None):
        raise HTTPException(403, "Only an admin can change the name, maximum water time, "
                                 "maximum water per day, timezone or catch-up setting")
    if body.schedules is not None and body.base_ver is None:
        # Without the version the client read, a stale list would silently replace newer schedules.
        raise HTTPException(428, "Send base_ver (the settings version you read) together with schedules")
    new_name = valid_name(body.name) if body.name is not None else None
    # A password that comes with a limit change is checked FIRST (it is slow, and must not run while the write
    # lock is held). Whether the save really RAISES a limit is decided below, inside the transaction, against
    # the value that is stored at that moment: a lowering by someone else cannot turn a raise into "free".
    confirmed = False
    if (body.max_run_sec is not None or body.max_daily_sec is not None) and body.admin_password:
        confirm_admin(user, body.admin_password, request)
        confirmed = True
    with db.connect() as con:
        # Read, check and write in ONE transaction: another save cannot slip in between and then be
        # undone (for example an admin's lower maximum water time restored by a schedule edit).
        con.execute("BEGIN IMMEDIATE")
        old = db.get_visible_device(con, user, dev_id)
        if not old:
            raise HTTPException(404, "Unknown system")
        if dev_id in bridge.retiring:
            raise HTTPException(409, "This system is being removed")
        if body.schedules is not None and body.base_ver is not None and body.base_ver != old["cfg_ver"]:
            raise HTTPException(409, "These settings were changed by someone else in the meantime. "
                                     "The latest settings are shown now: check them and save again")
        name = new_name if new_name is not None else old["name"]
        max_run = body.max_run_sec if body.max_run_sec is not None else old["max_run_sec"]
        max_daily = body.max_daily_sec if body.max_daily_sec is not None else old["max_daily_sec"]
        if (max_run > old["max_run_sec"] or max_daily > old["max_daily_sec"]) and not confirmed:
            raise HTTPException(403, "Raising a limit needs your own password")
        tz_min = body.tz_min if body.tz_min is not None else old["tz_min"]
        catch_up = body.catch_up if body.catch_up is not None else bool(old["catch_up"])
        schedules = ([s.model_dump() for s in body.schedules] if body.schedules is not None
                     else json.loads(old["schedules"]))
        if body.schedules is not None and logic.new_interval_schedules(json.loads(old["schedules"]), schedules):
            # A controller on older firmware ignores the interval and would water EVERY day.
            fw = (bridge.snapshot(dev_id)[0] or {}).get("fw")
            if not logic.fw_supports_interval(fw):
                raise HTTPException(
                    422, "An every-N-days schedule needs firmware 1.0.22 or later on the controller "
                         f"({'it reports ' + str(fw) if fw else 'it has not reported its firmware yet: is it online?'}). "
                         "Update the controller first, or pick weekdays")
        try:
            clean = logic.validate_config(max_run, tz_min, schedules, max_daily)
        except ValueError as exc:
            if body.schedules is None:     # the change itself is fine, but an existing schedule no longer fits
                raise HTTPException(422, f"Not saved: {exc}. Change that schedule first, then try again")
            raise HTTPException(422, str(exc))
        if (name == old["name"] and clean["max_run_sec"] == old["max_run_sec"]
                and clean["max_daily_sec"] == old["max_daily_sec"] and clean["tz_min"] == old["tz_min"]
                and bool(catch_up) == bool(old["catch_up"])
                and json.dumps(clean["schedules"]) == old["schedules"]):
            # Nothing would change. A new version would be published anyway, and the controller rewrites its flash
            # file for every version: an empty or unchanged save must cost nothing.
            return device_view(old, user)
        con.execute(
            "UPDATE devices SET name=?, max_run_sec=?, max_daily_sec=?, tz_min=?, schedules=?, catch_up=?, "
            "cfg_ver=? WHERE id=?",
            (name, clean["max_run_sec"], clean["max_daily_sec"], clean["tz_min"],
             json.dumps(clean["schedules"]), 1 if catch_up else 0,
             logic.next_config_version(old["cfg_ver"], time.time()), dev_id))
        row = db.get_visible_device(con, user, dev_id)
    changed = []
    for key, label in (("name", "name"), ("max_run_sec", "maximum water time"),
                       ("max_daily_sec", "maximum water per day"),
                       ("tz_min", "timezone"), ("catch_up", "catch-up"),
                       ("schedules", "schedules")):
        if old[key] != row[key]:
            changed.append(label if key == "schedules" else f"{label} {old[key]} → {row[key]}")
    if changed:
        audit(user["username"], "config_changed", dev_id, changed=changed)
    publish_latest(dev_id)
    return device_view(row, user)


# ----------------------------------------------------------- notifications
@app.post("/api/push-token", status_code=204)
def register_push_token(body: PushTokenIn, user=Depends(current_user)):
    """The app registers this phone so it can receive watering notifications."""
    rate_limit_user(user)
    with db.connect() as con:
        db.save_push_token(con, user["id"], body.token, int(time.time()))
    return Response(status_code=204)


@app.post("/api/push-token/unregister", status_code=204)
def unregister_push_token(body: PushTokenIn, user=Depends(current_user)):
    rate_limit_user(user)
    with db.connect() as con:
        db.remove_push_token(con, body.token, user["id"])
    return Response(status_code=204)


@app.put("/api/devices/{dev_id}/notifications")
def set_notifications(dev_id: str, body: NotifyIn, user=Depends(current_user)):
    """Switch notifications for one system on or off, for the signed-in user only.
    There is deliberately no way to change this for someone else, admin or not."""
    rate_limit_user(user)
    row = get_device(user, dev_id)
    with db.connect() as con:
        db.set_notify(con, user["id"], dev_id, body.enabled)
    return device_view(row, user)


# ------------------------------------------------------------------- users
def _user_row(con, user_id):
    row = con.execute("SELECT id, username, is_admin FROM users WHERE id=?",
                      (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Unknown user")
    return row


def _user_view(con, row):
    return {
        "id": row["id"],
        "username": row["username"],
        "is_admin": bool(row["is_admin"]),
        # admins see everything, so their list is not used
        "device_ids": [] if row["is_admin"] else db.user_device_ids(con, row["id"]),
    }


@app.get("/api/me")
def me(user=Depends(current_user)):
    return user


@app.post("/api/me/password")
def change_my_password(body: PasswordChangeIn, request: Request, user=Depends(current_user)):
    ip = client_ip(request)
    refuse_if_blocked(ip)
    ipk = reserve_ip(ip)
    wait = pw_throttle.begin(user["username"])
    if wait:
        ip_failed(ipk)
        raise HTTPException(429, f"Too many attempts. Try again in {wait} seconds")
    with db.connect() as con:
        row = con.execute("SELECT pw_hash FROM users WHERE id=?", (user["id"],)).fetchone()
    if not row:                                       # deleted between the sign-in check and here
        ip_failed(ipk)
        raise HTTPException(401, "Please sign in again")
    if not check_password_counted(body.old_password, row["pw_hash"], ipk, pw_throttle, user["username"]):
        pw_throttle.fail(user["username"])
        audit(user["username"], "password_change_failed", ip=ip)
        ip_failed(ipk)
        raise HTTPException(403, "Current password is wrong")
    pw_throttle.success(user["username"])
    ip_ok(ipk)
    if body.new_password == body.old_password:
        raise HTTPException(422, "The new password must be different from the current one")
    policy(body.new_password, user["username"])
    # Counted only now: rejected new passwords (same as the old one, policy) must not use up the hourly budget,
    # or someone changing a possibly stolen password could be locked out by their own typing.
    if not pwchange_limiter.allow(user["id"]):
        raise HTTPException(429, "Too many password changes in the last hour. Try again later")
    new_hash = hash_password(body.new_password)
    with db.connect() as con:
        # Only if the password is still the one that was just checked (an admin's reset in between must win).
        if con.execute("UPDATE users SET pw_hash=?, token_ver=token_ver+1 WHERE id=? AND pw_hash=?",
                       (new_hash, user["id"], row["pw_hash"])).rowcount != 1:
            raise HTTPException(409, "Your password was changed in the meantime. Sign in again")
        con.execute("DELETE FROM refresh_tokens WHERE user_id=?", (user["id"],))  # sign out others
        db.remove_all_push_tokens(con, user["id"])   # and cut off their notifications too (this phone registers again)
        tokens = issue_tokens(con, user["id"])      # this device stays signed in
    audit(user["username"], "password_changed")
    return tokens


def name_for_log(key, valid, known):
    """What may be written to the logs for a name typed at sign-in. A real account's name is fine. An unknown name
    can be a password pasted into the wrong box (12+ lowercase letters and digits fit the name pattern), so it
    is logged only as a short fingerprint: enough to see the same name repeat, useless to read."""
    if not valid:
        return "invalid-name"
    if known:
        return key
    return "unknown-" + hashlib.sha256(key.encode()).hexdigest()[:8]


def confirm_admin(admin, password: str, request: Request) -> None:
    """The admin proves it is them (their OWN current password), through the same attempt limits as a password
    change. Used for the actions that could turn a stolen 30-minute token into something permanent."""
    ip = client_ip(request)
    refuse_if_blocked(ip)
    ipk = reserve_ip(ip)
    wait = pw_throttle.begin(admin["username"])
    if wait:
        ip_failed(ipk)
        raise HTTPException(429, f"Too many attempts. Try again in {wait} seconds")
    with db.connect() as con:
        own = con.execute("SELECT pw_hash FROM users WHERE id=?", (admin["id"],)).fetchone()
    if not own:
        ip_failed(ipk)
        raise HTTPException(401, "Please sign in again")
    if not check_password_counted(password, own["pw_hash"], ipk, pw_throttle, admin["username"]):
        pw_throttle.fail(admin["username"])
        audit(admin["username"], "admin_confirm_failed", ip=ip)
        ip_failed(ipk)
        raise HTTPException(403, "Your own password is wrong")
    pw_throttle.success(admin["username"])
    ip_ok(ipk)


@app.get("/api/users")
def list_users(admin=Depends(require_admin)):
    with db.connect() as con:
        rows = con.execute("SELECT id, username, is_admin FROM users ORDER BY id").fetchall()
        return [_user_view(con, r) for r in rows]


@app.post("/api/users", status_code=201)
def create_user(body: UserCreateIn, request: Request, admin=Depends(require_admin)):
    """Creates a regular user with no systems. Admin accounts are only made with manage.py."""
    confirm_admin(admin, body.admin_password, request)
    name, valid = logic.parse_username(body.username)
    if not valid:
        raise HTTPException(422, "Username must be 3-32 characters: a-z 0-9 . _ -")
    policy(body.password, name)
    pw_hash = hash_password(body.password)            # before the database is opened: hashing waits for a slot
    try:
        with db.connect() as con:
            if con.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                raise HTTPException(409, "That username is taken")
            cur = con.execute(
                "INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,0,?)",
                (name, pw_hash, int(time.time())))
            view = _user_view(con, _user_row(con, cur.lastrowid))
    except sqlite3.IntegrityError:                    # two requests with the same name at the same moment
        raise HTTPException(409, "That username is taken")
    audit(admin["username"], "user_created", user=name)
    return view


@app.delete("/api/users/{user_id}", status_code=204)
def delete_user(body: AdminConfirmIn, request: Request, user_id: int = Path(ge=1, le=2 ** 62),
                admin=Depends(require_admin)):
    if user_id == admin["id"]:
        raise HTTPException(400, "You cannot delete your own account")
    confirm_admin(admin, body.admin_password, request)
    with db.connect() as con:
        target = _user_row(con, user_id)["username"]
        con.execute("DELETE FROM users WHERE id=?", (user_id,))
    audit(admin["username"], "user_deleted", user=target)
    return Response(status_code=204)


@app.put("/api/users/{user_id}/devices")
def set_user_devices(body: UserDevicesIn, request: Request, user_id: int = Path(ge=1, le=2 ** 62),
                     admin=Depends(require_admin)):
    """Choose exactly which systems this user can see (replaces the previous list)."""
    confirm_admin(admin, body.admin_password, request)
    with db.connect() as con:
        row = _user_row(con, user_id)
        if row["is_admin"]:
            raise HTTPException(422, "Admins can already see every system")
        try:
            db.set_user_devices(con, user_id, body.device_ids)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        view = _user_view(con, row)
    audit(admin["username"], "user_access_changed", user=row["username"],
          systems=body.device_ids)
    return view


@app.put("/api/users/{user_id}/password", status_code=204)
def reset_password(body: PasswordResetIn, request: Request, user_id: int = Path(ge=1, le=2 ** 62),
                   admin=Depends(require_admin)):
    # A stolen 30-minute token must not turn into a permanent takeover: the admin proves it is them,
    # through the same attempt limits as a password change. Your own password goes through /api/me/password.
    if user_id == admin["id"]:
        raise HTTPException(400, "Change your own password under Account, not here")
    confirm_admin(admin, body.admin_password, request)
    with db.connect() as con:
        target = _user_row(con, user_id)["username"]
        policy(body.new_password, target)
        con.execute("UPDATE users SET pw_hash=?, token_ver=token_ver+1 WHERE id=?",
                    (hash_password(body.new_password), user_id))
        con.execute("DELETE FROM refresh_tokens WHERE user_id=?", (user_id,))
        db.remove_all_push_tokens(con, user_id)       # a reset cuts off everything: notifications too
    audit(admin["username"], "user_password_reset", user=target)
    return Response(status_code=204)


# ------------------------------------------------------------------- activity log
@app.get("/api/audit")
def activity_log(limit: int = Query(100, ge=1, le=500), before: int | None = Query(None, ge=0, le=2 ** 62),
                 device_id: str | None = Query(None, max_length=24), admin=Depends(require_admin)):
    """The permanent record of who did what (admins only), newest first."""
    now = time.time()
    with db.connect() as con:
        rows = db.audit_list(con, limit=limit, before_id=before, device_id=device_id)
    return [logic.audit_line(r, now) for r in rows]


# Refuse oversized request bodies before they are read (must stay the last line: uvicorn runs "app:app").
app = logic.BodyLimit(app, MAX_BODY_BYTES)
