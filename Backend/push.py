"""Push notifications through Firebase Cloud Messaging (FCM, HTTP v1 API).

Needs only PyJWT[crypto] (to sign the service-account login) and the standard library.
Nothing here touches the web framework, so it can be tested on its own.
"""
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt

import logic

log = logging.getLogger("uvicorn.error")

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"


def _urllib_post(url, headers, body, timeout=10):
    """POST and return (status, text). Network failures raise OSError."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


class FcmSender:
    def __init__(self, credentials_path, http_post=_urllib_post, clock=time.time):
        self.configured = False
        self._post, self._clock = http_post, clock
        self._lock = threading.Lock()
        self._access, self._access_exp = None, 0.0
        if not credentials_path:
            return
        try:
            with open(credentials_path, encoding="utf-8") as f:
                sa = json.load(f)
            self._sa = {k: sa[k] for k in ("project_id", "client_email", "private_key")}
            self._token_uri = sa.get("token_uri") or DEFAULT_TOKEN_URI
            if not (isinstance(self._token_uri, str) and self._token_uri.startswith("https://")):
                raise ValueError("token_uri must start with https://")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.error("Push notifications are off: cannot use %s (%s)", credentials_path, exc)
            return
        self.configured = True

    def _access_token(self):
        now = self._clock()
        with self._lock:
            if self._access and now < self._access_exp - 60:
                return self._access
            assertion = jwt.encode(
                {"iss": self._sa["client_email"], "scope": FCM_SCOPE, "aud": self._token_uri,
                 "iat": int(now), "exp": int(now) + 3600},
                self._sa["private_key"], algorithm="RS256")
            body = urllib.parse.urlencode({
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion}).encode()
            status, text = self._post(self._token_uri,
                                      {"Content-Type": "application/x-www-form-urlencoded"}, body)
            if status != 200:
                raise RuntimeError(f"Google sign-in failed: HTTP {status} {text[:200]}")
            data = json.loads(text)
            self._access = data["access_token"]
            self._access_exp = now + int(data.get("expires_in", 3600))
            return self._access

    def send(self, device_token, title, body, data=None, tag=None):
        """Returns "ok", "invalid" (that phone's token is no longer valid) or "error"."""
        try:
            access = self._access_token()
            android = {"priority": "HIGH", "ttl": "600s"}     # a late "started watering" is worse than none
            if tag:
                android["notification"] = {"tag": tag}     # a newer message replaces an older one
            message = {"message": {
                "token": device_token,
                "notification": {"title": title, "body": body},
                "data": {str(k): str(v) for k, v in (data or {}).items()},
                "android": android,
            }}
            url = f"https://fcm.googleapis.com/v1/projects/{self._sa['project_id']}/messages:send"
            status, text = self._post(
                url, {"Authorization": f"Bearer {access}",
                      "Content-Type": "application/json; charset=UTF-8"},
                json.dumps(message).encode())
        except Exception as exc:       # network, key or JSON problem: never break the caller
            log.warning("Push notification failed: %s", exc)
            return "error"
        if status == 200:
            return "ok"
        if status == 401:
            with self._lock:
                self._access = None    # force a fresh sign-in next time
        # Only "this phone's token is dead" removes a token. A bare 404 can also mean a wrong
        # project ID, which must never wipe everyone's tokens.
        if "UNREGISTERED" in text:
            return "invalid"
        if "INVALID_ARGUMENT" in text and "registration token" in text.lower():
            return "invalid"           # a malformed token (any other 400 may be our own message: keep tokens)
        log.warning("Push notification rejected: HTTP %s %s", status, text[:200])
        return "error"


class Notifier:
    """Watches status reports and sends a push for each watering start / stop.

    lookup(system_id)  -> (name or None, [push tokens of everyone who should be told])
    drop_token(token)  -> forget a token the push service says is dead
    actor_of(id, ev)   -> username of whoever pressed the button, or None
    """

    def __init__(self, sender, lookup, drop_token, actor_of=lambda dev, ev: None,
                 tracker=None, tick_sec=5, on_event=None, allow_event=None):
        self.sender, self.lookup, self.drop_token, self.actor_of = sender, lookup, drop_token, actor_of
        self.on_event = on_event      # called for every watering start/stop, push set up or not
        self.allow_event = allow_event  # allow_event(system_id) -> False drops the event (rate limit)
        self.tracker = tracker or logic.WateringTracker()
        self.tick_sec = tick_sec
        self._q = queue.Queue(maxsize=200)
        self._dq = queue.Queue(maxsize=200)   # events waiting for a push (a second worker sends them)
        self._stop = threading.Event()
        self._thread = None
        self._dthread = None

    @property
    def enabled(self):
        return self.sender.configured

    def start(self):
        # The worker always runs: it also feeds the activity log. Sending needs push set up.
        self._thread = threading.Thread(target=self._run, name="notifier", daemon=True)
        self._thread.start()
        # Sending can be slow (every FCM call may wait for up to 10 s, once per token). It has its own
        # worker so that a slow or unreachable FCM never delays the activity log or fills the first queue.
        self._dthread = threading.Thread(target=self._deliver_loop, name="notifier-send", daemon=True)
        self._dthread.start()
        if self.enabled:
            log.info("Push notifications are on")
        else:
            log.info("Push notifications are off (set GARDEN_FCM_CREDENTIALS to turn them on)")

    def stop(self):
        self._stop.set()
        for t in (self._thread, self._dthread):
            if t:
                t.join(timeout=5)

    # called from the MQTT thread: must be quick
    STALE_REPORT_SEC = 300

    def feed(self, dev, state, reported_at):
        # A stored (retained) report from before a restart has no usable time, or an old one: it says
        # nothing about what is happening now, and must not start a "finished" timer.
        if reported_at is None or time.time() - reported_at > self.STALE_REPORT_SEC:
            return
        ev = self.tracker.update(dev, state, reported_at)
        if ev:
            try:
                self._q.put_nowait(ev)
            except queue.Full:       # a misbehaving controller must not grow memory without limit
                log.warning("Notification queue full, dropped an event for %s", dev)

    def forget(self, dev):
        self.tracker.forget(dev)

    def deliver(self, ev):
        name, tokens = self.lookup(ev["dev"])
        if not name or not tokens:
            return 0
        title, body = logic.notification_text(ev, name, self.actor_of(ev["dev"], ev))
        sent = 0
        for token in tokens:
            result = self.sender.send(token, title, body,
                                      data={"device_id": ev["dev"], "event": ev["event"]},
                                      tag=ev["dev"])
            if result == "ok":
                sent += 1
            elif result == "invalid":
                self.drop_token(token)
        return sent

    def _run(self):
        while not self._stop.is_set():
            events = []
            try:
                events.append(self._q.get(timeout=self.tick_sec))
            except queue.Empty:
                pass
            events += self.tracker.tick()
            for ev in events:
                try:
                    # Only starts are limited: a stop is bounded by the starts, and dropping one would
                    # leave a "started" with no "stopped".
                    if ev["event"] == "started" and self.allow_event and not self.allow_event(ev["dev"]):
                        log.warning("Too many watering events from %s: dropped one", ev["dev"])
                        continue
                    if self.on_event:
                        self.on_event(ev)
                    if self.enabled:
                        try:
                            self._dq.put_nowait(ev)
                        except queue.Full:
                            log.warning("Push queue full (is FCM unreachable?): no push for one event of %s", ev["dev"])
                except Exception:      # keep the worker alive whatever happens
                    log.exception("Could not handle a watering event")

    def _deliver_loop(self):
        while not self._stop.is_set():
            try:
                ev = self._dq.get(timeout=self.tick_sec)
            except queue.Empty:
                continue
            try:
                self.deliver(ev)
            except Exception:
                log.exception("Could not deliver a notification")
