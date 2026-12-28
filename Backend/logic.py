"""Pure logic for the garden backend.

No framework or network imports in this file, so everything here can be
unit-tested with just the standard library (see test_logic.py).
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import unicodedata
import secrets
import threading
import time
from bisect import bisect_right

# ---- limits (keep MIN_MAX_RUN_SEC / HARD_CEILING_SEC in sync with the firmware) ----
MIN_MAX_RUN_SEC = 10
HARD_CEILING_SEC = 2 * 3600
DEFAULT_MAX_RUN_SEC = 900        # default "maximum water time" for a new system
DEFAULT_TZ_MIN = 330             # UTC+5:30
MAX_SCHEDULES = 3
MAX_EVERY = 30                   # "every N days" schedules: N from 2 to this
MIN_ANCHOR_DAY = 18000           # a schedule's first day, as days since 1970-01-01 (18000 = year 2019)
MAX_ANCHOR_AHEAD_DAYS = 1        # ... and at most tomorrow: a wrong phone date must not park a schedule for months
INTERVAL_MIN_FW = (1, 0, 22)     # the first firmware that understands "every N days"
MIN_PASSWORD_LEN = 12
DEFAULT_MAX_DAILY_SEC = 3 * 3600  # default "maximum water per 24 hours" for a new system
MIN_MAX_DAILY_SEC = 60
MAX_MAX_DAILY_SEC = 6 * 3600

ACK_TIMEOUT_SEC = 20             # no acknowledgement after this long = "no answer"
CMD_TTL_SEC = 60                 # a command must reach the controller within this time (the firmware accepts an
                                 # expiry up to 120 s ahead of its own clock, so clocks may differ by about 60 s)
COMMAND_ID_RE = re.compile(r"^[0-9a-f]{8}$")

DEVICE_ID_RE = re.compile(r"^g[0-9a-f]{8}$")
USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,32}$")


def parse_username(raw):
    """(name, valid). A name is valid only if it is plain ASCII to begin with: .lower() alone turns some other
    characters into ASCII ones (the Kelvin sign K becomes k), which would make a look-alike an alias."""
    raw = str(raw).strip()
    name = raw.lower()
    return name, raw.isascii() and bool(USERNAME_RE.fullmatch(name))


def _bad_char(ch):
    """Control, format (bidi marks, zero-width characters), private-use, surrogate and unassigned
    characters, and line/paragraph separators: they can hide or fake text in a log or a notification."""
    cat = unicodedata.category(ch)
    return cat[0] == "C" or cat in ("Zl", "Zp")


def clean_name(value):
    """A system name as typed: surrounding spaces removed, and it must not be empty or contain
    characters that cannot be shown safely. Raises ValueError otherwise."""
    name = str(value).strip()
    if not name:
        raise ValueError("The name cannot be empty")
    if any(_bad_char(ch) for ch in name):
        raise ValueError("The name contains characters that are not allowed")
    return name


def clean_text(text):
    """Replace such characters, so nothing typed by a stranger can change what a terminal shows,
    fake an extra log line or reorder the text around it."""
    return "".join("?" if _bad_char(ch) else ch for ch in str(text))


_PW_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no look-alike characters (easy to type)


# The most common passwords (lower case). A password is also refused if only digits or symbols were
# added at the ends of one of these ("Password123!" = "password").
_COMMON_PASSWORDS = frozenset("""
password passw0rd p@ssword p@ssw0rd pass word qwerty qwertyuiop qwertyuiopasdfghjkl asdfghjkl zxcvbnm
qwertyui asdfgh zxcvbn letmein welcome welcome1 admin administrator root toor login master hello
hello123 helloworld iloveyou ilovegod ilovemyself monkey dragon football baseball basketball soccer
cricket hockey tennis abc123 abcdefgh abcdefghij abcdefghijkl abcd1234 trustno1 sunshine princess
superman batman spiderman starwars pokemon naruto shadow master michael jennifer jordan jessica
charlie donald freedom whatever computer internet security changeme default guest test testing
secret secret123 mypassword mypass myname access killer hunter ranger harley summer winter spring
autumn flower garden gardening water watering noyyal swift garden-server freepbx asterisk mosquitto
india india123 bharat chennai bangalore mumbai delhi kolkata hyderabad coimbatore tamilnadu kerala
iloveu iloveyou2 lovely loveyou number1 bigdaddy chocolate cookie cheese banana orange purple
yankees cowboys ferrari mercedes toyota honda nissan suzuki hyundai tata mahindra ganesh krishna
rama shiva sairam om123 jaishriram namaste correcthorse correcthorsebatterystaple passwordpassword
welcomehome iloveyou1 letmein123 trustnoone sunshine1 qazwsxedc zaq12wsx
""".split())

# Letters people swap for look-alike digits and symbols ("pa55w0rd" is "password"); 1 can stand for i or l.
_LEET_I = str.maketrans("0134578@$!", "oieastbasi")
_LEET_L = str.maketrans("0134578@$!", "oleastbasl")
# Runs along keyboard rows: reject 8 or more keys in a row ("1q2w3e4r5t6y", "asdfghjkl").
_KEY_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890", "1q2w3e4r5t6y7u8i9o0p", "1qaz2wsx3edc4rfv5tgb")
_KEY_RUN = 8


def check_password_policy(password, username=None):
    """Raise ValueError (a message that is safe to show) if a NEW password is too guessable.
    The length rule is enforced separately (MIN_PASSWORD_LEN)."""
    pw = str(password)
    try:
        pw.encode("utf-8")
    except UnicodeEncodeError:       # e.g. a lone surrogate: cannot be stored, and must not become a 500
        raise ValueError("The password contains a character that cannot be used")
    if len(pw) < MIN_PASSWORD_LEN:
        raise ValueError(f"The password must be at least {MIN_PASSWORD_LEN} characters")
    low = pw.lower()
    core = re.sub(r"^[^a-z]+|[^a-z]+$", "", low)          # without digits/symbols at the ends
    if low in _COMMON_PASSWORDS or core in _COMMON_PASSWORDS:
        raise ValueError("That password is too common. Use a longer phrase that only you know")
    for table in (_LEET_I, _LEET_L):
        # digits/symbols at the ends are cut off first ("pa55w0rd1234" -> "pa55w0rd" -> "password"), and the
        # look-alike swaps are also undone on the whole text ("@dmin" -> "admin")
        for variant in (core.translate(table), low.translate(table),
                        re.sub(r"^[^a-z]+|[^a-z]+$", "", low.translate(table))):
            if variant in _COMMON_PASSWORDS:
                raise ValueError("That password is too common. Use a longer phrase that only you know")
    if len(set(low)) < 5:
        raise ValueError("That password repeats too few different characters")
    for k in range(1, len(low) // 2 + 1):          # one short piece repeated ("abcdefabcdef")
        if len(low) % k == 0 and low[:k] * (len(low) // k) == low:
            raise ValueError("That password is one short piece repeated. Use a longer phrase that only you know")
    for row in _KEY_ROWS:
        for text in (row, row[::-1]):
            for i in range(0, len(text) - _KEY_RUN + 1):
                if text[i:i + _KEY_RUN] in low:
                    raise ValueError("That password follows a keyboard pattern. Use a longer phrase that only you know")
    name = (username or "").strip().lower()
    if len(name) >= 3 and name in low:
        raise ValueError("The password must not contain the user name")
    if low.isdigit() or low in "01234567890123456789" or low in "abcdefghijklmnopqrstuvwxyz":
        raise ValueError("That password is a simple sequence")


# ---------------------------------------------------------------- passwords
# N=2^15, r=8, p=3 uses 32 MiB and is equivalent to the OWASP minimum for scrypt. Old hashes (N=2^14, p=1)
# still verify and are replaced by a new one at the next successful sign-in (needs_rehash).
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 15, 8, 3
_SCRYPT_MAXMEM = 80 * 1024 * 1024        # also the limit for a stored hash: N up to 2^16 with r=8 (64 MiB)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def _unb64(text: str) -> bytes:
    return base64.b64decode(text)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                        p=_SCRYPT_P, dklen=32, maxmem=_SCRYPT_MAXMEM)
    return "scrypt$%d$%d$%d$%s$%s" % (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _b64(salt), _b64(dk))


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, dk = stored.split("$")
        if scheme != "scrypt":
            return False
        # a tampered database must not be able to make a login use huge amounts of CPU/memory
        if not (2 ** 10 <= int(n) <= 2 ** 16 and int(n) & (int(n) - 1) == 0
                and 1 <= int(r) <= 8 and 1 <= int(p) <= 8):
            return False
        expected = _unb64(dk)
        got = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=int(n), r=int(r),
                             p=int(p), dklen=len(expected), maxmem=_SCRYPT_MAXMEM)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


def needs_rehash(stored: str) -> bool:
    """True when this stored hash was made with weaker settings than the current ones."""
    try:
        scheme, n, r, p, _salt, _dk = stored.split("$")
        # weaker in ANY setting counts (a higher N must not hide a lower p)
        return scheme == "scrypt" and (int(n) < _SCRYPT_N or int(r) < _SCRYPT_R or int(p) < _SCRYPT_P)
    except ValueError:
        return False


# Verified against when the username does not exist, so a wrong username and a
# wrong password take the same time.
DUMMY_HASH = hash_password(secrets.token_hex(8))


# ------------------------------------------------------------ device identity
def new_device_id() -> str:
    return "g" + secrets.token_hex(4)


def new_device_password() -> str:
    return "".join(secrets.choice(_PW_ALPHABET) for _ in range(16))


def parse_device_topic(topic: str):
    """'garden/g1234abcd/state' -> ('g1234abcd', 'state'); anything else -> None."""
    parts = topic.split("/")
    if (len(parts) == 3 and parts[0] == "garden" and DEVICE_ID_RE.fullmatch(parts[1])
            and parts[2] in ("state", "online", "ack")):
        return parts[1], parts[2]
    return None


# ------------------------------------------------------------------- config
def _int(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number")
    if not lo <= value <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return value


def validate_config(max_run_sec, tz_min, schedules, max_daily_sec=DEFAULT_MAX_DAILY_SEC, now=None):
    """Validate a full device config. Returns cleaned values or raises ValueError
    with a message that is safe to show to the user."""
    max_run = _int(max_run_sec, "Maximum water time (s)", MIN_MAX_RUN_SEC, HARD_CEILING_SEC)
    tz = _int(tz_min, "Timezone offset (min)", -720, 840)
    max_daily = _int(max_daily_sec, "Maximum water per 24 hours (s)", MIN_MAX_DAILY_SEC, MAX_MAX_DAILY_SEC)
    if not isinstance(schedules, list) or len(schedules) > MAX_SCHEDULES:
        raise ValueError(f"At most {MAX_SCHEDULES} schedules are allowed")

    clean = []
    for i, s in enumerate(schedules, 1):
        label = f"Schedule {i}"
        if not isinstance(s, dict):
            raise ValueError(f"{label} is malformed")
        en = s.get("en")
        if not isinstance(en, bool):
            raise ValueError(f"{label}: 'en' must be true or false")
        days = _int(s.get("days"), f"{label} days", 0, 127)
        hour = _int(s.get("h"), f"{label} hour", 0, 23)
        minute = _int(s.get("m"), f"{label} minute", 0, 59)
        dur = _int(s.get("dur"), f"{label} duration (s)", MIN_MAX_RUN_SEC, HARD_CEILING_SEC)
        every = _int(s.get("every", 0), f"{label} repeat interval (days)", 0, MAX_EVERY)
        if every == 1:
            raise ValueError(f"{label}: 'every 1 day' is the same as every day: pick all the days instead")
        anchor = 0
        if every >= 2:
            # Every N days, counted from a first day. The day number is the LOCAL date (the system's timezone)
            # as days since 1970-01-01, so the controller needs nothing but its own clock to decide.
            today = int((time.time() if now is None else now) + tz * 60) // 86400
            anchor = _int(s.get("anchor", 0), f"{label} first day", MIN_ANCHOR_DAY, today + MAX_ANCHOR_AHEAD_DAYS)
            days = 127                       # unused in this mode (kept so older readers still see a valid mask)
        elif en and days == 0:
            raise ValueError(f"{label}: pick at least one day")
        if dur > max_run:
            raise ValueError(f"{label}: duration {dur} s is more than the "
                             f"maximum water time ({max_run} s)")
        clean.append({"en": en, "days": days, "h": hour, "m": minute, "dur": dur,
                      "every": every, "anchor": anchor})
    period, runs = _expand_runs(clean)
    # Two schedules must not run at the same time: the controller starts only one valve run at a
    # time, so the later one would be skipped without a word. (The pattern repeats, so Saturday 23:50 for
    # 20 minutes also collides with Sunday 00:00.)
    ext = sorted(runs + [(st + period, d, i) for st, d, i in runs])
    live = []                                    # (end, schedule number) of runs still open at this start
    for st, d, i in ext:
        live = [x for x in live if x[0] > st]
        for _end, j in live:
            if j != i:
                ia, ib = min(i, j), max(i, j)
                ca, cb = clean[ia - 1], clean[ib - 1]
                raise ValueError(
                    f"Schedule {ia} ({ca['h']:02d}:{ca['m']:02d}, {ca['dur']} s) and schedule {ib} "
                    f"({cb['h']:02d}:{cb['m']:02d}, {cb['dur']} s) overlap. The controller waters one "
                    "run at a time, so the later one would be skipped. Start it after the earlier one ends.")
        live.append((st + d, i))
    # The controller counts the water of any rolling 24 hours, not of a calendar day: when a run starts
    # it counts every run that ENDED in the 24 hours before that moment, at full length, and trims the
    # new run to what is left. So for every run: the other runs that ended in the 24 hours before its
    # start, plus its own length, must fit in the maximum water per 24 hours (the pattern repeats).
    # The controller rounds every finished run up to a whole second, so each counts one more.
    ends = sorted((st + d + k * period, d + 1) for st, d, _ in runs for k in (-1, 0, 1))
    end_times = [e for e, _ in ends]
    prefix = [0]
    for _, w in ends:
        prefix.append(prefix[-1] + w)
    daynames = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
    for st, d, idx in sorted(runs):
        lo, hi = bisect_right(end_times, st - 86400), bisect_right(end_times, st)
        total = d + 1 + prefix[hi] - prefix[lo]
        if total > max_daily:
            day, rest = divmod(st, 86400)
            c = clean[idx - 1]
            when = (f"every {c['every']} days" if c["every"] >= 2 else daynames[(day + 4) % 7])
            raise ValueError(
                f"Schedule {idx} ({when} {rest // 3600:02d}:{rest % 3600 // 60:02d}) would be cut short: "
                f"it and the runs that ended in the 24 hours before it add up to {total} s, more than the maximum water "
                f"per 24 hours ({max_daily} s). Shorten a schedule or raise the daily limit")
    return {"max_run_sec": max_run, "tz_min": tz, "schedules": clean, "max_daily_sec": max_daily}


def next_config_version(old, now):
    """Version number for a changed configuration: always higher than the old one, and based on the
    clock so that even after a database restore it is higher than any number issued before."""
    return max(int(old) + 1, int(now))


def _expand_runs(clean):
    """Every run of the enabled schedules over one full repeat of the pattern, as (start second, length,
    schedule number). The pattern repeats after the least common multiple of 7 days (weekday schedules)
    and every interval in use. Day 0 is Thursday 1 January 1970, like the controller's own day count."""
    active = [(i, c) for i, c in enumerate(clean, 1) if c["en"]]
    period_days = 1
    for _, c in active:
        period_days = math.lcm(period_days, c["every"] if c["every"] >= 2 else 7)
    runs = []
    for idx, c in active:
        tod = (c["h"] * 60 + c["m"]) * 60
        for d in range(period_days):
            if c["every"] >= 2:
                on = (d - c["anchor"]) % c["every"] == 0
            else:
                on = bool(c["days"] & (1 << ((d + 4) % 7)))
            if on:
                runs.append((d * 86400 + tod, c["dur"], idx))
    return period_days * 86400, runs


def new_interval_schedules(old, new):
    """Enabled every-N-days schedules in `new` that are not already, unchanged, enabled in `old`.
    Only these need a controller that understands them: switching an unrelated schedule must not fail
    just because the controller is offline or has not reported its firmware."""
    def key(s):
        return (s.get("h"), s.get("m"), s.get("dur"), s.get("every", 0), s.get("anchor", 0))

    def is_interval(s):
        return bool(s.get("en")) and isinstance(s.get("every", 0), int) and s.get("every", 0) >= 2

    have = {key(s) for s in (old or []) if is_interval(s)}
    return [s for s in (new or []) if is_interval(s) and key(s) not in have]


def fw_supports_interval(fw):
    """True when the firmware version a controller reported ("1.0.22") understands "every N days". A
    controller on older firmware would ignore the interval and water every day, so the server refuses."""
    try:
        parts = tuple(int(x) for x in str(fw).split("."))
    except ValueError:
        return False
    return len(parts) == 3 and parts >= INTERVAL_MIN_FW


def device_config_payload(ver, max_run_sec, tz_min, schedules, catch_up=False,
                          max_daily_sec=DEFAULT_MAX_DAILY_SEC):
    """The retained message a controller reads from garden/<id>/config."""
    return {"ver": ver, "maxRunSec": max_run_sec, "maxDailySec": max_daily_sec, "tzMin": tz_min,
            "catchUp": bool(catch_up), "schedules": schedules}


# ------------------------------------------------------------------- status
# A controller reports every 30 s. A retained "online" message outlives a dead controller (a hard broker crash
# or a power cut publishes no last will), so "online" is only believed while the last report is this fresh.
STALE_ONLINE_SEC = 90


def _online_flag(online, state, reported_at, now):
    """True / False, or None while nothing is known."""
    if online is None:
        return None
    if online != "online":
        return False
    if not state:
        return True                       # no report at all to judge by
    if reported_at is None:
        return None                       # a stored report of unknown age: wait for a live heartbeat (within 30 s)
    return (now - reported_at) <= STALE_ONLINE_SEC


def build_status(state, online, reported_at, cfg_ver, now):
    """Turn what the device last reported into what the app shows."""
    out = {
        "online": _online_flag(online, state, reported_at, now),
        "valve": None,
        "source": None,
        "remaining_sec": 0,
        "last": None,
        "config_applied": None,
        "rssi": None,
        "fw": None,
        "time_ok": None,
        "daily_left_sec": None,
        "reported_at": None,
        "relay_ops": None,
        "reset_reason": None,
    }
    if not state:
        return out

    valve = state.get("valve")
    remaining = 0
    if valve == "on":
        if reported_at is None:
            valve = None       # a stored report of unknown age: do not claim the valve is open
        else:
            age = max(0.0, now - reported_at) if reported_at else 0.0
            remaining = max(0, int(round(state.get("remainingSec", 0) - age)))
            if remaining == 0:
                valve = "off"  # the device's own timer has closed it by now
    out.update(
        valve=valve,
        source=state.get("src") if valve == "on" else None,
        remaining_sec=remaining,
        last=state.get("last"),
        config_applied=(state.get("cfgVer") == cfg_ver),
        rssi=state.get("rssi"),
        fw=state.get("fw"),
        time_ok=state.get("timeOk"),
        daily_left_sec=state.get("dailyLeftSec"),
        reported_at=reported_at,
        relay_ops=state.get("relayOps"),
        reset_reason=state.get("rst"),
    )
    return out


# ------------------------------------------------------------- status report
def _num(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if v != v or v in (float("inf"), float("-inf")) or not lo <= v <= hi:
        return None
    return int(v)


def _txt(v, max_len):
    return v if isinstance(v, str) and len(v) <= max_len else None


def sanitize_state(raw):
    """Check a status report from a controller field by field. Returns a clean dict that
    contains only known fields, or None if anything present is malformed (the whole message
    is then discarded, so a bad report can never break the API later). The one exception is the signal
    strength: a nonsense value there is dropped on its own."""
    if not isinstance(raw, dict) or raw.get("valve") not in ("on", "off"):
        return None
    out = {"valve": raw["valve"]}
    specs = {                                   # key: (kind, a, b)
        "remainingSec": ("num", 0, HARD_CEILING_SEC),
        "maxRunSec": ("num", 0, HARD_CEILING_SEC),
        "dailyLeftSec": ("num", 0, MAX_MAX_DAILY_SEC),
        "cfgVer": ("num", 0, 2 ** 32),
        "rssi": ("num", -150, 0),
        "uptime": ("num", 0, 2 ** 40),
        "relayOps": ("num", 0, 2 ** 32),        # times the firmware changed the relay output since boot
        "skips": ("num", 0, 2 ** 32),           # schedules that did not start since boot
        "ts": ("num", 0, 2 ** 40),
        "src": ("txt", 24, None), "last": ("txt", 24, None),
        "fw": ("txt", 16, None), "ip": ("txt", 45, None), "rst": ("txt", 24, None), "skipWhy": ("txt", 16, None),   # rst: why the last restart happened
    }
    for key, (kind, a, b) in specs.items():
        if key not in raw:
            continue
        v = _num(raw[key], a, b) if kind == "num" else _txt(raw[key], a)
        if v is None:
            if key == "rssi":        # the ESP8266 reports +31 while Wi-Fi is down: keep the rest of the report
                continue
            return None
        out[key] = v
    if "timeOk" in raw:
        if not isinstance(raw["timeOk"], bool):
            return None
        out["timeOk"] = raw["timeOk"]
    return out


# --------------------------------------------------------- command acknowledgement
def new_command_id() -> str:
    return secrets.token_hex(4)


def sanitize_ack(raw):
    """A controller's answer to a command: {"id","cmd","ok","reason"}. None if malformed."""
    if not isinstance(raw, dict):
        return None
    cid, cmd, ok = raw.get("id"), raw.get("cmd"), raw.get("ok")
    if not (isinstance(cid, str) and COMMAND_ID_RE.fullmatch(cid)) or cmd not in ("on", "off", "ota") \
            or not isinstance(ok, bool):
        return None
    reason = raw.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 24:
        return None
    return {"id": cid, "cmd": cmd, "ok": ok, "reason": reason}


REJECT_TEXT = {
    "expired": "The command reached the controller too late, so it ignored it. Try again.",
    "no_time": "The controller's clock is not set yet, so it refused to start. Try again in a minute.",
    "already_on": "The controller says it is already watering.",
    "bad": "The controller could not understand the command.",
    "daily_limit": "The daily water limit (counted over the last 24 hours) is used up, so the controller did not start.",
    "valve_on": "The valve is open, so the controller did not open its update window.",
    "too_soon": "The valve was closed a moment ago. Wait about 10 seconds, then start again.",
    "too_short": "A run must be at least 10 seconds.",
    "no_key": "The controller could not read its sign_key.h, so it refuses network updates. Flash it over USB.",
    "restarting": "The controller is restarting to clear an old update window. Try again in a minute.",
}


def parse_json(text):
    """json.loads that returns None for anything unusable, including text nested so deeply
    that the parser itself gives up (RecursionError is not a ValueError)."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def command_view(entry, now):
    """What the app shows for the latest command. entry: id, action, sent_at, ok (None = no
    answer yet), reason."""
    if entry["ok"] is None:
        if now - entry["sent_at"] > ACK_TIMEOUT_SEC:
            status = "no_response"
            msg = "No answer from the controller. The command may not have been carried out."
        else:
            status, msg = "sent", "Sent. Waiting for the controller to confirm…"
    elif not entry["ok"] and entry["action"] == "on" and entry.get("reason") == "already_on":
        # Two Starts crossed (two people, or an API client): the first one worked, so this is not a failure.
        status = "noop"                 # neither a failure nor a success: the valve was open already
        msg = "Already watering: your Start was not needed."
    elif entry["ok"]:
        status = "confirmed"
        if entry["action"] == "on":
            msg = "Confirmed by the controller: valve opened."
        elif entry.get("reason") == "already_off":
            msg = "Confirmed by the controller: valve was already closed."
        else:
            msg = "Confirmed by the controller: valve closed."
    else:
        status = "rejected"
        msg = REJECT_TEXT.get(entry.get("reason"), "The controller refused the command.")
    return {"id": entry["id"], "action": entry["action"], "status": status,
            "message": msg, "at": entry["sent_at"]}


# ------------------------------------------------------------------ audit text
_SRC_TEXT = {"schedule": "by a schedule", "manual": "manually", "catchup": "to catch up a missed schedule"}


def audit_line(row, now):
    """One human-readable activity line for an audit row (a dict from db.audit_list)."""
    a, d = row["action"], row.get("detail") or {}
    who, name = row["actor"], row.get("device_name") or row.get("device_id") or "a system"
    kind, text = "system", a.replace("_", " ")
    if a == "valve_command":
        kind = "control"
        verb = "Start" if d.get("op") == "on" else "Stop"
        dur = f" ({fmt_duration(d['duration'])})" if d.get("duration") else ""
        res = row.get("result")
        if res == "confirmed":
            tail = "confirmed by the controller"
        elif res is None:
            tail = "no answer yet" if now - row["ts"] <= ACK_TIMEOUT_SEC else "no answer from the controller"
        elif res == "not_sent":
            tail = "could not be sent"
        else:
            tail = "refused by the controller (" + res.replace("_", " ") + ")"
        text = f"{who} pressed {verb}{dur} on {name}: {tail}"
    elif a == "watering_started":
        kind = "control"
        dur = f", up to {fmt_duration(d['duration'])}" if d.get("duration") else ""
        text = f"{name} started watering {_SRC_TEXT.get(d.get('source'), '')}{dur}".replace("  ", " ")
    elif a == "watering_stopped":
        kind = "control"
        ran = f" after {fmt_duration(d['ran'])}" if d.get("ran") else ""
        text = f"{name} stopped watering ({_STOP_TEXT.get(d.get('reason'), 'stopped').lower()}){ran}"
    elif a == "config_changed":
        kind = "config"
        text = f"{who} changed {name}: " + (", ".join(d.get("changed", [])) or "settings")
    elif a in ("system_created", "system_deleted", "system_password_rotated"):
        kind = "admin"
        text = {"system_created": f"{who} added the system {name}",
                "system_deleted": f"{who} deleted the system {name}",
                "system_password_rotated": f"{who} reset the controller password of {name}"}[a]
    elif a in ("user_promoted", "user_demoted", "ip_unblocked"):
        kind = "admin"
        text = {"user_promoted": f"{who} made {d.get('user', 'a user')} an administrator",
                "user_demoted": f"{who} made {d.get('user', 'a user')} a regular user",
                "ip_unblocked": f"{who} unblocked the address {d.get('ip', '?')}"}[a]
    elif a in ("user_created", "user_deleted", "user_password_reset", "user_access_changed",
               "password_changed"):
        kind = "admin"
        target = d.get("user", "")
        text = {"user_created": f"{who} created the user {target}",
                "user_deleted": f"{who} deleted the user {target}",
                "user_password_reset": f"{who} reset the password of {target}",
                "user_access_changed": f"{who} changed which systems {target} can see",
                "password_changed": f"{who} changed their own password"}[a]
    elif a == "login":
        kind, text = "security", f"{who} signed in"
    elif a == "login_failed":
        kind, text = "security", f"Failed sign-in for {who}" + (f" from {d['ip']}" if d.get("ip") else "")
    elif a == "password_change_failed":
        kind, text = "security", f"Wrong current password when {who} tried to change it" + (
            f" (from {d['ip']})" if d.get("ip") else "")
    elif a == "admin_confirm_failed":
        kind, text = "security", f"Wrong password when {who} confirmed an admin action" + (
            f" (from {d['ip']})" if d.get("ip") else "")
    elif a == "config_version_healed":
        kind, text = "security", (f"{name or 'A system'} ran newer settings than the database knows "
                                  "(a restored backup?): the stored settings were sent again")
    elif a == "system_login_left_behind":
        kind, text = "security", (f"System {name or ''} was removed, but its broker login could not be removed "
                                  f"(run: garden-broker-user del {d.get('id', '?')})")
    elif a == "login_no_address":
        kind, text = "security", (f"{d.get('count', '?')} sign-in(s) arrived without a client address, "
                                  "so per-address limits did not apply (check the Funnel/proxy set-up)")
    elif a == "events_dropped":
        kind, text = "security", (f"{d.get('count', '?')} watering event(s) for {name or 'a system'} were not "
                                  "announced in the last hour (notification rate limit)")
    elif a == "token_chain_flood":
        kind, text = "security", (f"A sign-in session of {who} was ended: it used up far more refresh tokens than a "
                                  "phone ever does. Change the password if you did not expect this")
    elif a == "token_reuse":
        kind, text = "security", (f"A used-up sign-in token of {who} was presented again: that phone's session "
                                  "was ended (a copy may have been taken; the phone signs in again)")
    elif a == "login_name_brake":
        kind, text = "security", (f"Many failed sign-ins for the name {who}: only known addresses may "
                                  "try it for a while")
    elif a == "schedule_skipped":
        why = {"busy": "the valve was still open from an earlier run", "daily_limit": "the daily water limit was reached",
               "already_started": "it had already started that minute"}.get(d.get("why"), "the controller did not say why")
        kind, text = "system", (f"{d.get('count', '?')} scheduled run(s) did not start: {why} (last reason)")
    elif a == "valve_log_suppressed":
        kind, text = "security", (f"{d.get('count', '?')} more {'Start' if d.get('op') == 'on' else 'Stop'} "
                                  "commands were not listed individually (flood protection; they were carried out)")
    elif a == "login_failed_suppressed":
        kind, text = "security", (f"{d.get('count', '?')} more failed sign-ins for unknown user names "
                                  "were not listed individually (flood protection)")
    elif a == "login_flood":
        kind, text = "security", (f"Many failed sign-ins ({d.get('fails', '?')} in a few minutes): for "
                                  f"{d.get('minutes', '?')} minutes only addresses that signed in during the last "
                                  f"{d.get('days', '?')} days can try")
    elif a == "ip_blocked":
        kind, text = "security", f"Address {d.get('ip', '?')} was blocked after too many failed sign-ins"
    elif a == "firmware_changed":
        kind, text = "system", f"{name} now runs firmware {d.get('to', '?')} (was {d.get('from', '?')})"
    elif a == "firmware_flash":
        kind = "system"
        text = f"{who} flashed {name} with {d.get('file', 'firmware')}: " + (
            "finished" if row.get("result") == "ok" else "failed")
    return {"id": row["id"], "ts": row["ts"], "actor": clean_text(who), "kind": kind, "text": clean_text(text)}


# ----------------------------------------------------------- login throttle
class LoginThrottle:
    """After max_fails wrong passwords for a name, lock that name for lock_sec.

    Thread safe. Use begin() BEFORE the slow password check (it counts the attempt, so parallel
    requests cannot all get a free check), fail() after a wrong password and success() after a
    right one (which forgets the name)."""

    def __init__(self, max_fails=5, window_sec=900, lock_sec=900, max_keys=5000):
        self.max_fails, self.window_sec, self.lock_sec = max_fails, window_sec, lock_sec
        self.max_keys = max_keys
        self._d = {}   # key -> [attempt_count, first_attempt_time, locked_until]
        self._lock = threading.Lock()

    def blocked(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            entry = self._d.get(key)
            return max(0, int(entry[2] - now)) if entry else 0

    def begin(self, key, now=None):
        """Counts one attempt. Returns 0 when the attempt may be checked, else the seconds left."""
        now = time.time() if now is None else now
        with self._lock:
            entry = self._d.get(key)
            if entry and entry[2] > now:
                return max(1, int(entry[2] - now))
            if not entry or now - entry[1] > self.window_sec:
                entry = [0, now, 0]
            if entry[0] >= self.max_fails:          # this many checks are already counted: lock
                entry[0], entry[1], entry[2] = 0, now, now + self.lock_sec
                self._d[key] = entry
                return self.lock_sec
            entry[0] += 1
            self._d[key] = entry
            if len(self._d) > self.max_keys:        # bound memory (names can be made up by anyone)
                for k in [k for k, e in self._d.items() if e[2] <= now and now - e[1] > self.window_sec]:
                    del self._d[k]
                if len(self._d) > self.max_keys:
                    for k in sorted(self._d, key=lambda k: (self._d[k][2] > now, self._d[k][1]))[: len(self._d) - self.max_keys]:
                        del self._d[k]
            return 0

    def fail(self, key, now=None):
        """The password was wrong. Locks the name when this was the last attempt it gets."""
        now = time.time() if now is None else now
        with self._lock:
            entry = self._d.get(key)
            if entry and entry[0] >= self.max_fails:
                entry[0], entry[1], entry[2] = 0, now, now + self.lock_sec

    def success(self, key):
        with self._lock:
            self._d.pop(key, None)

    def refund(self, key):
        """Give back an attempt that begin() counted but that never got a verdict (the server was busy)."""
        with self._lock:
            entry = self._d.get(key)
            if entry and entry[0] > 0:
                entry[0] -= 1


class FailCounter:
    """Counts attempts per key inside a rolling window (thread safe).

    reserve() counts an attempt BEFORE it is checked and says whether it may go ahead; refund()
    takes it back after a success; is_full() says whether the key has used up its attempts.
    record() counts a failure directly and returns True when the key reaches max_fails."""

    def __init__(self, max_fails=5, window_sec=86400, max_keys=10000):
        self.max_fails, self.window_sec, self.max_keys = max_fails, window_sec, max_keys
        self._d = {}   # key -> list of attempt times
        self._lock = threading.Lock()

    def _recent(self, key, now):
        return [t for t in self._d.get(key, []) if now - t < self.window_sec]

    def _bound(self):
        if len(self._d) > self.max_keys:
            # Bound memory. Forget the keys with the FEWEST attempts first (oldest among those): made-up
            # names that each failed once go before a real name that has piled up failures, so flooding
            # with junk cannot wipe out the count for "admin".
            weakest = sorted(self._d, key=lambda k: (len(self._d[k]), self._d[k][-1]))
            for k in weakest[: len(self._d) - self.max_keys]:
                del self._d[k]

    def reserve(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            if len(recent) >= self.max_fails:
                self._d[key] = recent
                return False
            recent.append(now)
            self._d[key] = recent
            self._bound()
            return True

    def refund(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            if recent:
                recent.pop()
            if recent:
                self._d[key] = recent
            else:
                self._d.pop(key, None)

    def is_full(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            return len(self._recent(key, now)) >= self.max_fails

    def forget(self, key):
        with self._lock:
            self._d.pop(key, None)

    def record(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            recent = self._recent(key, now)
            recent.append(now)
            if len(recent) >= self.max_fails:
                self._d.pop(key, None)
                return True
            self._d[key] = recent
            self._bound()
            return False


class RateLimiter:
    """At most max_events per key in any window_sec. allow() returns False once a key is over."""

    def __init__(self, max_events=30, window_sec=3600, max_keys=2000):
        self.max_events, self.window_sec, self.max_keys = max_events, window_sec, max_keys
        self._d = {}
        self._lock = threading.Lock()

    def allow(self, key, now=None):
        now = time.time() if now is None else now
        with self._lock:
            recent = [t for t in self._d.get(key, []) if now - t < self.window_sec]
            if len(recent) >= self.max_events:
                self._d[key] = recent
                return False
            recent.append(now)
            self._d[key] = recent
            if len(self._d) > self.max_keys:
                for k in sorted(self._d, key=lambda k: self._d[k][-1])[: len(self._d) - self.max_keys]:
                    del self._d[k]
            return True

    def forget(self, key):
        with self._lock:
            self._d.pop(key, None)


class FloodGuard:
    """A global brake on failed sign-ins (thread safe). When more than max_fails sign-ins fail within
    window_sec, regardless of who sends them, the guard turns on for hold_sec. While it is on, the
    caller refuses sign-in attempts from addresses it does not know, before the slow password check.
    Refused attempts that keep coming extend it, but never past max_total_sec after it first turned on
    (default: six holds): without that cap one address sending a few requests a minute could keep it on
    for ever. After the cap it switches off; a real flood of failures simply turns it on again."""

    def __init__(self, max_fails=60, window_sec=600, hold_sec=600, max_total_sec=None):
        self.max_fails, self.window_sec, self.hold_sec = max_fails, window_sec, hold_sec
        self.max_total_sec = max_total_sec if max_total_sec is not None else 6 * hold_sec
        self._times = []
        self._until = 0.0
        self._started = 0.0
        self._lock = threading.Lock()

    def _add(self, now):
        self._times = [t for t in self._times if now - t < self.window_sec]
        self._times.append(now)
        return len(self._times) >= self.max_fails

    def failure(self, now=None):
        """A sign-in failed. Returns True exactly once, when this failure turns the guard on."""
        now = time.time() if now is None else now
        with self._lock:
            full = self._add(now)
            if full and now >= self._until:
                self._until = now + self.hold_sec
                self._started = now
                self._times = []
                return True
            return False

    def refused(self, now=None):
        """An attempt was refused while the guard was on; enough of them keep it on."""
        now = time.time() if now is None else now
        with self._lock:
            if self._add(now) and now < self._until:
                self._until = max(self._until, min(now + self.hold_sec, self._started + self.max_total_sec))
                self._times = []

    def active_for(self, now=None):
        """Seconds the guard will stay on (0 = off)."""
        now = time.time() if now is None else now
        with self._lock:
            return max(0, int(self._until - now + 0.999)) if now < self._until else 0


class SampledLog:
    """Lets the first `limit` events of each window through; counts the rest so the caller can write
    them as one summary line (thread safe)."""

    def __init__(self, limit=20, window_sec=3600):
        self.limit, self.window_sec = limit, window_sec
        self._start = None
        self._n = 0
        self._suppressed = 0
        self._lock = threading.Lock()

    def _roll(self, now):
        """Starts a new window when the old one is over; returns how many events the old one suppressed."""
        done = 0
        if self._start is None or now - self._start >= self.window_sec:
            done = self._suppressed
            self._start, self._n, self._suppressed = now, 0, 0
        return done

    def take(self, now=None):
        """Returns (allowed, suppressed_in_previous_window)."""
        now = time.time() if now is None else now
        with self._lock:
            summary = self._roll(now)
            if self._n < self.limit:
                self._n += 1
                return True, summary
            self._suppressed += 1
            return False, summary

    def flush(self, now=None):
        """For a timer: the suppressed count of a finished window (0 if none)."""
        now = time.time() if now is None else now
        with self._lock:
            if self._start is not None and now - self._start >= self.window_sec and self._suppressed:
                n = self._suppressed
                self._start, self._n, self._suppressed = None, 0, 0
                return n
            return 0


# ------------------------------------------------------- address keys
def ip_key(value):
    """The key used for blocking and counting failures. IPv4 is used as is. An IPv6 address is
    reduced to its /64 network, because one subscriber normally gets a whole /64 and could
    otherwise change address on every attempt. Accepts "2001:db8:1:2::/64" too."""
    text = str(value).strip()
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError:
            return text
        return str(net) if net.version == 6 and net.prefixlen == 64 else text
    if addr.version == 6:
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


# ------------------------------------------------------- request size limit
class BodyLimit:
    """ASGI wrapper that refuses request bodies larger than `limit` bytes (413) before they are
    read into memory. Works for Content-Length and for chunked bodies. No framework imports."""

    def __init__(self, app, limit=32 * 1024):
        self.app, self.limit = app, limit

    async def _reject(self, send):
        body = b'{"detail":"Request too large"}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode()), (b"connection", b"close"),
                                (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    too_big = int(value) > self.limit
                except ValueError:
                    too_big = True
                if too_big:
                    return await self._reject(send)
        state = {"over": False, "started": False, "total": 0}

        async def limited():
            msg = await receive()
            if msg["type"] == "http.request":
                state["total"] += len(msg.get("body", b""))
                if state["total"] > self.limit:
                    state["over"] = True
                    return {"type": "http.disconnect"}
            return msg

        async def guarded(msg):
            if state["over"]:
                return
            if msg["type"] == "http.response.start":
                state["started"] = True
            await send(msg)

        try:
            await self.app(scope, limited, guarded)
        except Exception:
            if not state["over"]:
                raise
        if state["over"] and not state["started"]:
            await self._reject(send)


# ------------------------------------------------------- watering start / stop
class WateringTracker:
    """Turns the stream of status reports into one "started" and one "stopped" event per run.

    - The first report seen for a system after the backend starts is only remembered.
    - If a controller goes offline mid-run, tick() reports the stop once its own timer must
      have ended (the controller closes the valve by itself), and the real report that
      arrives later does not produce a second event.
    """
    GRACE_SEC = 20

    def __init__(self):
        self._lock = threading.Lock()
        self._s = {}   # system id -> {"on": bool, "end": float | None, "since": float | None}

    def update(self, dev, state, reported_at, now=None):
        now = time.time() if now is None else now
        on = state.get("valve") == "on"
        left = state.get("remainingSec")
        left = left if isinstance(left, (int, float)) and not isinstance(left, bool) else 0
        end = (reported_at or now) + left if on else None
        with self._lock:
            prev = self._s.get(dev)
            if prev is None:
                self._s[dev] = {"on": on, "end": end, "since": None}
                return None
            if on and not prev["on"]:
                self._s[dev] = {"on": True, "end": end, "since": now}
                return {"dev": dev, "event": "started", "source": state.get("src"), "duration": left}
            if on:
                prev["end"] = end
                return None
            if prev["on"]:
                ran = int(now - prev["since"]) if prev["since"] else None   # None if we missed the start
                self._s[dev] = {"on": False, "end": None, "since": None}
                return {"dev": dev, "event": "stopped", "reason": state.get("last"), "ran": ran}
            return None

    def tick(self, now=None):
        now = time.time() if now is None else now
        out = []
        with self._lock:
            for dev, s in self._s.items():
                if s["on"] and s["end"] is not None and now > s["end"] + self.GRACE_SEC:
                    ran = int(s["end"] - s["since"]) if s["since"] else None
                    s.update(on=False, end=None, since=None)
                    out.append({"dev": dev, "event": "stopped", "reason": "timer", "ran": ran})
        return out

    def forget(self, dev):
        with self._lock:
            self._s.pop(dev, None)


def fmt_duration(sec):
    sec = int(round(sec / 5.0) * 5) if sec >= 10 else int(sec)
    hours, rest = divmod(sec, 3600)
    minutes, seconds = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    if seconds and not hours:
        parts.append(f"{seconds} s")
    return " ".join(parts) or "0 s"


_STOP_TEXT = {
    "timeout": "Finished",
    "timer": "Finished",
    "manual_off": "Stopped manually",
    "daily_limit": "Stopped: the daily water limit was reached",
    "boot": "Stopped: the controller restarted",
    "ota": "Stopped for a firmware update",
}


def notification_text(ev, name, actor=None):
    """(title, body) for a watering event. `actor` is who pressed the button, when known."""
    name = clean_text(name)
    if ev["event"] == "started":
        if ev.get("source") == "schedule":
            how = "Scheduled run"
        elif ev.get("source") == "catchup":
            how = "Resumed a missed schedule after a restart"
        else:
            how = "Started manually" + (f" by {actor}" if actor else "")
        dur = ev.get("duration")
        return f"{name}: watering started", (f"{how} · up to {fmt_duration(dur)}" if dur else how)
    reason = ev.get("reason")
    body = _STOP_TEXT.get(reason, "Stopped")
    if reason == "manual_off" and actor:
        body += f" by {actor}"
    if ev.get("ran") and reason in ("timeout", "timer", "manual_off"):
        body += f" after {fmt_duration(ev['ran'])}"
    return f"{name}: watering stopped", body
