"""SQLite storage shared by the API (app.py) and the admin tool (manage.py)."""
import time
import json
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("GARDEN_DB", "/var/lib/garden/garden.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT UNIQUE NOT NULL,
    pw_hash    TEXT NOT NULL,
    is_admin   INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    token_ver  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS devices (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    max_run_sec INTEGER NOT NULL,
    max_daily_sec INTEGER NOT NULL DEFAULT 10800,
    tz_min      INTEGER NOT NULL,
    cfg_ver     INTEGER NOT NULL DEFAULT 1,
    schedules   TEXT NOT NULL DEFAULT '[]',
    catch_up    INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS device_access (
    user_id   INTEGER NOT NULL REFERENCES users(id)   ON DELETE CASCADE,
    device_id TEXT    NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, device_id)
);
CREATE TABLE IF NOT EXISTS login_ok_ips (
    ip      TEXT PRIMARY KEY,
    last_ok INTEGER NOT NULL               -- last successful sign-in or token refresh from this address
);
CREATE TABLE IF NOT EXISTS blocked_ips (
    ip         TEXT PRIMARY KEY,
    blocked_at INTEGER NOT NULL,
    until      INTEGER NOT NULL DEFAULT 0      -- 0 = until an admin unblocks it
);
CREATE TABLE IF NOT EXISTS push_tokens (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notify_prefs (
    user_id   INTEGER NOT NULL REFERENCES users(id)   ON DELETE CASCADE,
    device_id TEXT    NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    enabled   INTEGER NOT NULL,
    PRIMARY KEY (user_id, device_id)
);
CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          INTEGER NOT NULL,
    actor       TEXT    NOT NULL,
    action      TEXT    NOT NULL,
    device_id   TEXT,
    device_name TEXT,           -- the name at that time (the system may be deleted later)
    command_id  TEXT,
    detail      TEXT    NOT NULL DEFAULT '{}',
    result      TEXT
);
CREATE INDEX IF NOT EXISTS audit_ts  ON audit(ts);
CREATE INDEX IF NOT EXISTS audit_cmd ON audit(command_id);
CREATE TABLE IF NOT EXISTS refresh_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL,
    family     TEXT    NOT NULL DEFAULT '',   -- one phone's chain of tokens (each refresh continues it)
    rotated_at INTEGER NOT NULL DEFAULT 0,    -- 0 = the current token of its chain; else when it was used up
    session_start INTEGER NOT NULL DEFAULT 0, -- when the chain began (password sign-in): caps its total life
    retried    INTEGER NOT NULL DEFAULT 0     -- 1 = this token was used twice (or retired by a second use): never forgiven late
);
"""


@contextmanager
def connect():
    """One short-lived connection per use (thread-safe). Commits on success."""
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def migrate(con):
    """Bring an older database up to date."""
    cols = [r["name"] for r in con.execute("PRAGMA table_info(users)")]
    if "is_admin" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
    if "token_ver" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN token_ver INTEGER NOT NULL DEFAULT 0")
    dcols = [r["name"] for r in con.execute("PRAGMA table_info(devices)")]
    if "catch_up" not in dcols:
        con.execute("ALTER TABLE devices ADD COLUMN catch_up INTEGER NOT NULL DEFAULT 0")
    if "max_daily_sec" not in dcols:
        con.execute("ALTER TABLE devices ADD COLUMN max_daily_sec INTEGER NOT NULL DEFAULT 10800")
    rcols = [r["name"] for r in con.execute("PRAGMA table_info(refresh_tokens)")]
    if rcols and "family" not in rcols:
        con.execute("ALTER TABLE refresh_tokens ADD COLUMN family TEXT NOT NULL DEFAULT ''")
        con.execute("ALTER TABLE refresh_tokens ADD COLUMN rotated_at INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE refresh_tokens ADD COLUMN session_start INTEGER NOT NULL DEFAULT 0")
        # tokens from an older version: each is its own chain, and its life counts from now
        con.execute("UPDATE refresh_tokens SET family=token_hash, session_start=?", (int(time.time()),))
    rcols = [r["name"] for r in con.execute("PRAGMA table_info(refresh_tokens)")]
    if rcols and "retried" not in rcols:
        con.execute("ALTER TABLE refresh_tokens ADD COLUMN retried INTEGER NOT NULL DEFAULT 0")
    if rcols:
        con.execute("CREATE INDEX IF NOT EXISTS refresh_family ON refresh_tokens(family)")


def init():
    with connect() as con:
        # Write-ahead log: readers and the one writer do not block each other (the file stays one
        # database; `sqlite3 .backup` copes with it, a plain file copy would need the -wal file too).
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        migrate(con)


# ------------------------------------------------------------- permissions
# A "user" here is a dict: {"id": int, "username": str, "is_admin": bool}.
# Admins see every system. Everyone else sees only the systems granted to them.

def count_admins(con):
    return con.execute("SELECT COUNT(*) AS c FROM users WHERE is_admin=1").fetchone()["c"]


def visible_devices(con, user):
    if user["is_admin"]:
        return con.execute("SELECT * FROM devices ORDER BY created_at, id").fetchall()
    return con.execute(
        "SELECT d.* FROM devices d JOIN device_access a ON a.device_id = d.id "
        "WHERE a.user_id=? ORDER BY d.created_at, d.id", (user["id"],)).fetchall()


def get_visible_device(con, user, dev_id):
    if user["is_admin"]:
        return con.execute("SELECT * FROM devices WHERE id=?", (dev_id,)).fetchone()
    return con.execute(
        "SELECT d.* FROM devices d JOIN device_access a ON a.device_id = d.id "
        "WHERE d.id=? AND a.user_id=?", (dev_id, user["id"])).fetchone()


def user_device_ids(con, user_id):
    return [r["device_id"] for r in con.execute(
        "SELECT device_id FROM device_access WHERE user_id=? ORDER BY device_id", (user_id,))]


def set_user_devices(con, user_id, device_ids):
    """Replace the list of systems a user can see. Nothing changes if any id is unknown."""
    ids = list(dict.fromkeys(device_ids))
    for dev_id in ids:
        if not con.execute("SELECT 1 FROM devices WHERE id=?", (dev_id,)).fetchone():
            raise ValueError(f"Unknown system: {dev_id}")
    con.execute("DELETE FROM device_access WHERE user_id=?", (user_id,))
    con.executemany("INSERT INTO device_access(user_id, device_id) VALUES (?,?)",
                    [(user_id, d) for d in ids])


# ------------------------------------------------- addresses that signed in successfully
def note_login_ok(con, ip, now):
    con.execute("INSERT OR REPLACE INTO login_ok_ips(ip, last_ok) VALUES (?,?)", (ip, int(now)))


def is_known_ip(con, ip, now, days):
    row = con.execute("SELECT last_ok FROM login_ok_ips WHERE ip=?", (ip,)).fetchone()
    return bool(row) and now - row["last_ok"] < days * 86400


def purge_known_ips(con, older_than_ts):
    return con.execute("DELETE FROM login_ok_ips WHERE last_ok < ?", (int(older_than_ts),)).rowcount


# ------------------------------------------------------------- IP blocklist
def is_ip_blocked(con, ip, now):
    row = con.execute("SELECT until FROM blocked_ips WHERE ip=?", (ip,)).fetchone()
    if not row:
        return False
    if row["until"] and row["until"] <= now:      # a timed block that has run out
        con.execute("DELETE FROM blocked_ips WHERE ip=?", (ip,))
        return False
    return True


def block_ip(con, ip, now, hours):
    until = 0 if hours <= 0 else int(now + hours * 3600)
    con.execute("INSERT OR REPLACE INTO blocked_ips(ip, blocked_at, until) VALUES (?,?,?)",
                (ip, int(now), until))


def unblock_ip(con, ip):
    return con.execute("DELETE FROM blocked_ips WHERE ip=?", (ip,)).rowcount > 0


def unblock_all(con):
    return con.execute("DELETE FROM blocked_ips").rowcount


def list_blocked(con):
    return con.execute("SELECT ip, blocked_at, until FROM blocked_ips ORDER BY blocked_at").fetchall()


# ------------------------------------------------------------ notifications
MAX_PUSH_TOKENS_PER_USER = 5


def save_push_token(con, user_id, token, now):
    """Remember a phone's push token for this user. A token moves to whoever registered it last
    (one phone, signed in as someone else). Each user keeps their 5 newest tokens."""
    con.execute("INSERT OR REPLACE INTO push_tokens(token, user_id, updated_at) VALUES (?,?,?)",
                (token, user_id, now))
    con.execute(
        "DELETE FROM push_tokens WHERE user_id=? AND token NOT IN "
        "(SELECT token FROM push_tokens WHERE user_id=? ORDER BY updated_at DESC, rowid DESC LIMIT ?)",
        (user_id, user_id, MAX_PUSH_TOKENS_PER_USER))


MAX_REFRESH_TOKENS_PER_USER = 20
# A used-up token is kept this long, so that using it again (a copy somebody took) is recognised.
REFRESH_REUSE_KEEP_SEC = 3 * 86400   # no longer used for deleting (used-up tokens are kept until they expire)
MAX_USED_REFRESH_PER_USER = 3000     # about 30 days of refreshes every 30 minutes for two phones


USED_REFRESH_KEEP_SEC = 7 * 86400   # used-up tokens younger than this are never forgotten to make room


def flooded_family(con, user_id):
    """The chain that holds most of this user's used-up tokens, if there are more than MAX_USED_REFRESH_PER_USER
    of them (after trim_refresh_tokens kept every recent one); else None."""
    n = con.execute("SELECT COUNT(*) FROM refresh_tokens WHERE user_id=? AND rotated_at>0", (user_id,)).fetchone()[0]
    if n <= MAX_USED_REFRESH_PER_USER:
        return None
    r = con.execute("SELECT family, COUNT(*) c FROM refresh_tokens WHERE user_id=? AND rotated_at>0 "
                    "GROUP BY family ORDER BY c DESC LIMIT 1", (user_id,)).fetchone()
    return r["family"] if r and r["family"] else None


def trim_refresh_tokens(con, user_id):
    """Tidy one user's tokens. Expired ones go first. Used-up ones are KEPT until they expire (a copy used
    days later must still be recognised as a reuse and not look like an unknown token), but at most
    MAX_USED_REFRESH_PER_USER of them. Then the user keeps their 20 newest CURRENT tokens (used-up ones do not
    take slots)."""
    now = int(time.time())
    con.execute("DELETE FROM refresh_tokens WHERE user_id=? AND expires_at < ?", (user_id, now))
    # Over the cap, only used-up tokens OLDER than USED_REFRESH_KEEP_SEC are forgotten. A pile of recent ones is a
    # flood, handled by flooded_family(): forgetting them would let the alarm for a copied token be flushed away.
    con.execute(
        "DELETE FROM refresh_tokens WHERE user_id=? AND rotated_at>0 AND rotated_at<? AND token_hash NOT IN "
        "(SELECT token_hash FROM refresh_tokens WHERE user_id=? AND rotated_at>0 ORDER BY rowid DESC LIMIT ?)",
        (user_id, now - USED_REFRESH_KEEP_SEC, user_id, MAX_USED_REFRESH_PER_USER))
    con.execute(
        "DELETE FROM refresh_tokens WHERE user_id=? AND rotated_at=0 AND token_hash NOT IN "
        "(SELECT token_hash FROM refresh_tokens WHERE user_id=? AND rotated_at=0 ORDER BY rowid DESC LIMIT ?)",
        (user_id, user_id, MAX_REFRESH_TOKENS_PER_USER))


def purge_refresh_tokens(con, now):
    con.execute("DELETE FROM refresh_tokens WHERE expires_at < ?", (int(now),))


def drop_family(con, family):
    """End one phone's whole chain of tokens (sign-out, or a used-up token was used again)."""
    if not family:                      # never "WHERE family=''": that would end every legacy token of every user
        return 0
    return con.execute("DELETE FROM refresh_tokens WHERE family=?", (family,)).rowcount


def purge_blocked_ips(con, now):
    """Timed blocks that have run out (until=0 means blocked until removed by hand)."""
    return con.execute("DELETE FROM blocked_ips WHERE until>0 AND until<?", (int(now),)).rowcount


def remove_all_push_tokens(con, user_id):
    return con.execute("DELETE FROM push_tokens WHERE user_id=?", (user_id,)).rowcount


def remove_push_token(con, token, user_id=None):
    if user_id is None:
        return con.execute("DELETE FROM push_tokens WHERE token=?", (token,)).rowcount
    return con.execute("DELETE FROM push_tokens WHERE token=? AND user_id=?",
                       (token, user_id)).rowcount


def set_notify(con, user_id, device_id, enabled):
    con.execute("INSERT OR REPLACE INTO notify_prefs(user_id, device_id, enabled) VALUES (?,?,?)",
                (user_id, device_id, 1 if enabled else 0))


def notify_enabled(con, user_id, device_id):
    """Notifications are ON unless the user switched them off for that system."""
    row = con.execute("SELECT enabled FROM notify_prefs WHERE user_id=? AND device_id=?",
                      (user_id, device_id)).fetchone()
    return True if row is None else bool(row["enabled"])


def notification_recipients(con, device_id):
    """Push tokens of every user who can see this system and has not switched it off.
    Admins see every system; other users need access. Each user decides only for themselves."""
    return con.execute(
        "SELECT t.token AS token, t.user_id AS user_id "
        "FROM push_tokens t JOIN users u ON u.id = t.user_id "
        "WHERE (u.is_admin = 1 OR EXISTS (SELECT 1 FROM device_access a "
        "                                 WHERE a.user_id = u.id AND a.device_id = ?)) "
        "AND NOT EXISTS (SELECT 1 FROM notify_prefs p "
        "                WHERE p.user_id = u.id AND p.device_id = ? AND p.enabled = 0) "
        "ORDER BY t.user_id, t.token", (device_id, device_id)).fetchall()


# -------------------------------------------------------------- audit trail
# Rows are never tied to users or systems by a foreign key: the record of what happened
# stays even after a system or a user is deleted. Old rows are removed by audit_purge().

def _detail_json(detail):
    """The detail as JSON that is always valid: too long to keep means a marker, never a cut-off string."""
    text = json.dumps(detail or {}, separators=(",", ":"), default=str)
    return text if len(text) <= 2000 else '{"truncated":true}'


def audit_add(con, now, actor, action, device_id=None, device_name=None,
              command_id=None, detail=None, result=None):
    if device_id and device_name is None:
        row = con.execute("SELECT name FROM devices WHERE id=?", (device_id,)).fetchone()
        device_name = row["name"] if row else None
    cur = con.execute(
        "INSERT INTO audit(ts, actor, action, device_id, device_name, command_id, detail, result) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (int(now), str(actor)[:64], action, device_id, device_name, command_id,
         _detail_json(detail), result))
    return cur.lastrowid


def audit_set_result(con, command_id, result, extra=None):
    row = con.execute("SELECT id, detail FROM audit WHERE command_id=? ORDER BY id DESC LIMIT 1",
                      (command_id,)).fetchone()
    if not row:
        return False
    detail = json.loads(row["detail"] or "{}")
    detail.update(extra or {})
    con.execute("UPDATE audit SET result=?, detail=? WHERE id=?",
                (result, _detail_json(detail), row["id"]))
    return True


def audit_list(con, limit=100, before_id=None, device_id=None):
    sql, args = "SELECT * FROM audit WHERE 1=1", []
    if before_id:
        sql += " AND id < ?"
        args.append(before_id)
    if device_id:
        sql += " AND device_id = ?"
        args.append(device_id)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    out = []
    for r in con.execute(sql, args):
        d = dict(r)
        try:
            d["detail"] = json.loads(d["detail"] or "{}")
        except ValueError:
            d["detail"] = {}
        out.append(d)
    return out


def audit_purge(con, older_than_ts):
    return con.execute("DELETE FROM audit WHERE ts < ?", (int(older_than_ts),)).rowcount


# Lines that routine use produces in bulk. When the log is over its size limit these go first, so
# security and admin lines (sign-ins, blocks, users, systems, firmware) are kept the longest.
ROUTINE_ACTIONS = ("valve_command", "valve_log_suppressed", "schedule_skipped", "watering_started", "watering_stopped", "config_changed")


def audit_trim(con, max_rows):
    """Keeps at most max_rows lines, whatever their age (a flood cannot fill the disk). The oldest
    routine lines are removed first; only if that is not enough, the oldest lines of any kind."""
    excess = con.execute("SELECT COUNT(*) AS c FROM audit").fetchone()["c"] - int(max_rows)
    if excess <= 0:
        return 0
    marks = ",".join("?" * len(ROUTINE_ACTIONS))
    deleted = con.execute(
        f"DELETE FROM audit WHERE id IN (SELECT id FROM audit WHERE action IN ({marks}) ORDER BY id LIMIT ?)",
        (*ROUTINE_ACTIONS, excess)).rowcount
    if deleted < excess:
        deleted += con.execute("DELETE FROM audit WHERE id IN (SELECT id FROM audit ORDER BY id LIMIT ?)",
                               (excess - deleted,)).rowcount
    return deleted
