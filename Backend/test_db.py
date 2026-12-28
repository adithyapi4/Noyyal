"""Permission and migration tests for db.py. Run with:  python3 -m unittest -v"""
import os
import sqlite3
import tempfile
import unittest

import db


def add_user(con, name, admin=False):
    cur = con.execute("INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,?,0)",
                      (name, "x", 1 if admin else 0))
    return {"id": cur.lastrowid, "username": name, "is_admin": admin}


def add_device(con, dev_id, created=0):
    con.execute("INSERT INTO devices(id, name, max_run_sec, tz_min, cfg_ver, schedules, created_at) "
                "VALUES (?,?,900,330,1,'[]',?)", (dev_id, dev_id, created))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "t.db")
        db.init()

    def tearDown(self):
        self.tmp.cleanup()


class Visibility(Base):
    def test_admin_sees_everything_user_sees_only_granted(self):
        with db.connect() as con:
            admin = add_user(con, "admin", True)
            alice = add_user(con, "alice")
            bob = add_user(con, "bob")
            for i, d in enumerate(("g00000001", "g00000002", "g00000003")):
                add_device(con, d, i)
            db.set_user_devices(con, alice["id"], ["g00000001", "g00000003"])
        with db.connect() as con:
            self.assertEqual([r["id"] for r in db.visible_devices(con, admin)],
                             ["g00000001", "g00000002", "g00000003"])
            self.assertEqual([r["id"] for r in db.visible_devices(con, alice)],
                             ["g00000001", "g00000003"])
            self.assertEqual(db.visible_devices(con, bob), [])
            self.assertIsNotNone(db.get_visible_device(con, admin, "g00000002"))
            self.assertIsNone(db.get_visible_device(con, alice, "g00000002"))
            self.assertIsNone(db.get_visible_device(con, bob, "g00000001"))
            self.assertIsNone(db.get_visible_device(con, admin, "g0000nope"))

    def test_set_user_devices_replaces_and_dedupes(self):
        with db.connect() as con:
            alice = add_user(con, "alice")
            add_device(con, "g00000001")
            add_device(con, "g00000002")
            db.set_user_devices(con, alice["id"], ["g00000001", "g00000001"])
            self.assertEqual(db.user_device_ids(con, alice["id"]), ["g00000001"])
            db.set_user_devices(con, alice["id"], ["g00000002"])
            self.assertEqual(db.user_device_ids(con, alice["id"]), ["g00000002"])
            db.set_user_devices(con, alice["id"], [])
            self.assertEqual(db.user_device_ids(con, alice["id"]), [])

    def test_unknown_system_changes_nothing(self):
        with db.connect() as con:
            alice = add_user(con, "alice")
            add_device(con, "g00000001")
            db.set_user_devices(con, alice["id"], ["g00000001"])
            with self.assertRaises(ValueError):
                db.set_user_devices(con, alice["id"], ["g00000001", "g99999999"])
            self.assertEqual(db.user_device_ids(con, alice["id"]), ["g00000001"])

    def test_deleting_a_device_or_user_removes_access_rows(self):
        with db.connect() as con:
            alice = add_user(con, "alice")
            add_device(con, "g00000001")
            db.set_user_devices(con, alice["id"], ["g00000001"])
            con.execute("DELETE FROM devices WHERE id='g00000001'")
            self.assertEqual(db.user_device_ids(con, alice["id"]), [])
            add_device(con, "g00000002")
            db.set_user_devices(con, alice["id"], ["g00000002"])
            con.execute("DELETE FROM users WHERE id=?", (alice["id"],))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM device_access").fetchone()[0], 0)

    def test_count_admins(self):
        with db.connect() as con:
            add_user(con, "a", True)
            add_user(con, "b", True)
            add_user(con, "c")
            self.assertEqual(db.count_admins(con), 2)


class Blocklist(Base):
    def test_permanent_block_until_unblocked(self):
        with db.connect() as con:
            self.assertFalse(db.is_ip_blocked(con, "5.6.7.8", 1000))
            db.block_ip(con, "5.6.7.8", 1000, hours=0)
        with db.connect() as con:                         # survives a new connection (restart)
            self.assertTrue(db.is_ip_blocked(con, "5.6.7.8", 10 ** 9))
            self.assertFalse(db.is_ip_blocked(con, "5.6.7.9", 1000))
            self.assertTrue(db.unblock_ip(con, "5.6.7.8"))
            self.assertFalse(db.unblock_ip(con, "5.6.7.8"))
            self.assertFalse(db.is_ip_blocked(con, "5.6.7.8", 1000))

    def test_timed_block_expires(self):
        with db.connect() as con:
            db.block_ip(con, "9.9.9.9", 1000, hours=1)
            self.assertTrue(db.is_ip_blocked(con, "9.9.9.9", 1000 + 3599))
            self.assertFalse(db.is_ip_blocked(con, "9.9.9.9", 1000 + 3600))
            self.assertEqual(db.list_blocked(con), [])    # the expired row was removed

    def test_blocking_twice_and_unblock_all(self):
        with db.connect() as con:
            db.block_ip(con, "1.1.1.1", 1000, 0)
            db.block_ip(con, "1.1.1.1", 2000, 0)
            db.block_ip(con, "2.2.2.2", 2000, 0)
            self.assertEqual(len(db.list_blocked(con)), 2)
            self.assertEqual(db.unblock_all(con), 2)
            self.assertEqual(db.list_blocked(con), [])

    def test_old_database_gets_the_table(self):
        with db.connect() as con:
            con.execute("DROP TABLE blocked_ips")
        db.init()
        with db.connect() as con:
            db.block_ip(con, "3.3.3.3", 1, 0)
            self.assertTrue(db.is_ip_blocked(con, "3.3.3.3", 2))


class Migration(unittest.TestCase):
    def test_old_database_without_is_admin_is_upgraded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "old.db")
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                        "username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, "
                        "created_at INTEGER NOT NULL)")
            con.execute("INSERT INTO users(username, pw_hash, created_at) VALUES ('old','x',0)")
            con.commit()
            con.close()
            db.DB_PATH = path
            db.init()
            db.init()   # running it twice must be harmless
            with db.connect() as con:
                row = con.execute("SELECT is_admin FROM users WHERE username='old'").fetchone()
                self.assertEqual(row["is_admin"], 0)

class MigrationTests(unittest.TestCase):
    def test_older_database_gets_the_daily_limit_column(self):
        import sqlite3
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.executescript("""
            CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, pw_hash TEXT, created_at INTEGER);
            CREATE TABLE devices(id TEXT PRIMARY KEY, name TEXT, max_run_sec INTEGER NOT NULL,
                                 tz_min INTEGER NOT NULL, cfg_ver INTEGER NOT NULL DEFAULT 1,
                                 schedules TEXT NOT NULL DEFAULT '[]', created_at INTEGER);
            INSERT INTO devices VALUES('g1','Lawn',900,330,1,'[]',1);""")
        db.migrate(con)
        self.assertEqual(con.execute("SELECT max_daily_sec FROM devices").fetchone()[0], 10800)
        db.migrate(con)                       # running it again changes nothing

class KnownAddressAndTrimTests(Base):
    def test_known_address_expires(self):
        with db.connect() as con:
            self.assertFalse(db.is_known_ip(con, "203.0.113.7", 1000, 30))
            db.note_login_ok(con, "203.0.113.7", 1000)
            self.assertTrue(db.is_known_ip(con, "203.0.113.7", 1000 + 29 * 86400, 30))
            self.assertFalse(db.is_known_ip(con, "203.0.113.7", 1000 + 31 * 86400, 30))
            self.assertEqual(db.purge_known_ips(con, 1000 + 31 * 86400), 1)

    def test_audit_trim_keeps_newest(self):
        with db.connect() as con:
            for i in range(50):
                db.audit_add(con, 1000 + i, "a", "login")
            self.assertEqual(db.audit_trim(con, 20), 30)
            rows = con.execute("SELECT ts FROM audit ORDER BY id").fetchall()
            self.assertEqual(len(rows), 20)
            self.assertEqual(rows[0]["ts"], 1030)
            self.assertEqual(db.audit_trim(con, 20), 0)
            self.assertEqual(db.audit_trim(con, 100), 0)

    def test_audit_trim_removes_routine_lines_first(self):
        with db.connect() as con:
            db.audit_add(con, 1000, "alice", "login")                  # oldest, but a security line
            db.audit_add(con, 1001, "system", "ip_blocked")
            for i in range(10):
                db.audit_add(con, 1100 + i, "bob", "valve_command")
            db.audit_add(con, 1200, "admin", "user_created")
            self.assertEqual(db.audit_trim(con, 8), 5)
            left = [r["action"] for r in con.execute("SELECT action FROM audit ORDER BY id")]
            self.assertIn("login", left)
            self.assertIn("ip_blocked", left)
            self.assertIn("user_created", left)
            self.assertEqual(left.count("valve_command"), 5)

    def test_audit_trim_falls_back_to_oldest_of_any_kind(self):
        with db.connect() as con:
            for i in range(6):
                db.audit_add(con, 1000 + i, "alice", "login")
            db.audit_add(con, 1100, "bob", "valve_command")
            self.assertEqual(db.audit_trim(con, 3), 4)
            left = [r["ts"] for r in con.execute("SELECT ts FROM audit ORDER BY id")]
            self.assertEqual(len(left), 3)
            self.assertEqual(left, [1003, 1004, 1005])      # the routine line went first, then the oldest logins


if __name__ == "__main__":
    unittest.main()


class Round7Db(Base):
    def test_refresh_tokens_are_capped_per_user(self):
        with db.connect() as con:
            u = add_user(con, "a")
            v = add_user(con, "b")
            for i in range(db.MAX_REFRESH_TOKENS_PER_USER + 5):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES (?,?,?)",
                            (f"t{i}", u["id"], 9e9))
                db.trim_refresh_tokens(con, u["id"])
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES ('other', ?, 9e9)", (v["id"],))
            db.trim_refresh_tokens(con, v["id"])
            mine = [r["token_hash"] for r in con.execute("SELECT token_hash FROM refresh_tokens WHERE user_id=?", (u["id"],))]
        self.assertEqual(len(mine), db.MAX_REFRESH_TOKENS_PER_USER)
        self.assertIn(f"t{db.MAX_REFRESH_TOKENS_PER_USER + 4}", mine)      # the newest stay
        self.assertNotIn("t0", mine)

    def test_expired_refresh_tokens_are_purged(self):
        with db.connect() as con:
            u = add_user(con, "a")
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES ('old', ?, 100)", (u["id"],))
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES ('new', ?, 900)", (u["id"],))
            db.purge_refresh_tokens(con, 500)
            left = [r[0] for r in con.execute("SELECT token_hash FROM refresh_tokens")]
        self.assertEqual(left, ["new"])

    def test_all_push_tokens_of_a_user_can_be_removed(self):
        with db.connect() as con:
            u = add_user(con, "a")
            v = add_user(con, "b")
            db.save_push_token(con, u["id"], "x" * 30, 1)
            db.save_push_token(con, u["id"], "y" * 30, 2)
            db.save_push_token(con, v["id"], "z" * 30, 3)
            self.assertEqual(db.remove_all_push_tokens(con, u["id"]), 2)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 1)

    def test_audit_detail_is_always_valid_json(self):
        import json
        with db.connect() as con:
            db.audit_add(con, 1, "x", "t", detail={"big": "a" * 5000})
            db.audit_add(con, 2, "x", "t", detail={"ok": 1})
            rows = [json.loads(r["detail"]) for r in con.execute("SELECT detail FROM audit ORDER BY id")]
        self.assertEqual(rows, [{"truncated": True}, {"ok": 1}])

    def test_save_inside_one_transaction_sees_the_latest_row(self):
        """The config save reads and writes in one BEGIN IMMEDIATE transaction: a second writer waits
        and then works from the row the first one wrote (it cannot restore an old value)."""
        import threading
        with db.connect() as con:
            add_device(con, "g1")
        order = []
        gate = threading.Event()

        def admin():
            with db.connect() as con:
                con.execute("BEGIN IMMEDIATE")
                gate.set()
                import time
                time.sleep(0.3)
                con.execute("UPDATE devices SET max_run_sec=120 WHERE id='g1'")
            order.append("admin")

        def user():
            gate.wait()
            with db.connect() as con:
                con.execute("BEGIN IMMEDIATE")          # waits for the admin
                row = con.execute("SELECT max_run_sec FROM devices WHERE id='g1'").fetchone()
                con.execute("UPDATE devices SET max_run_sec=? WHERE id='g1'", (row["max_run_sec"],))
            order.append("user")

        t1, t2 = threading.Thread(target=admin), threading.Thread(target=user)
        t1.start(); t2.start(); t1.join(); t2.join()
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT max_run_sec FROM devices").fetchone()[0], 120)
        self.assertEqual(order, ["admin", "user"])


class TokenVersion(Base):
    def test_new_and_migrated_databases_have_token_ver(self):
        with db.connect() as con:
            self.assertIn("token_ver", [r["name"] for r in con.execute("PRAGMA table_info(users)")])
        # an older database without the column is upgraded
        import sqlite3
        path = os.path.join(self.tmp.name, "old.db")
        c = sqlite3.connect(path)
        c.executescript("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, pw_hash TEXT, is_admin INTEGER DEFAULT 0, created_at INTEGER);"
                        "CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT, max_run_sec INTEGER, tz_min INTEGER, cfg_ver INTEGER, schedules TEXT, created_at INTEGER);"
                        "INSERT INTO users VALUES (1,'a','x',0,0);")
        c.row_factory = sqlite3.Row
        db.migrate(c)
        self.assertEqual(c.execute("SELECT token_ver FROM users").fetchone()[0], 0)


class WriteAheadLog(Base):
    def test_database_uses_wal(self):
        with db.connect() as con:
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")


class Round11Db(Base):
    def test_expired_timed_blocks_are_purged_but_permanent_ones_stay(self):
        with db.connect() as con:
            db.block_ip(con, "1.1.1.1", 1000, 1)        # until 4600
            db.block_ip(con, "2.2.2.2", 1000, 0)        # until removed by hand
            db.block_ip(con, "3.3.3.3", 1000, 100)
            self.assertEqual(db.purge_blocked_ips(con, 5000), 1)
            left = {r["ip"] for r in db.list_blocked(con)}
        self.assertEqual(left, {"2.2.2.2", "3.3.3.3"})

    def test_drop_family_ends_one_chain_only(self):
        with db.connect() as con:
            u = add_user(con, "bob")["id"]
            for name, fam in (("a1", "F1"), ("a2", "F1"), ("b1", "F2")):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family) VALUES (?,?,?,?)",
                            (name, u, 9e9, fam))
            self.assertEqual(db.drop_family(con, "F1"), 2)
            left = [r[0] for r in con.execute("SELECT token_hash FROM refresh_tokens")]
        self.assertEqual(left, ["b1"])

    def test_used_up_tokens_do_not_take_slots_and_are_kept_for_reuse_detection(self):
        import time
        now = int(time.time())
        with db.connect() as con:
            u = add_user(con, "dan")["id"]
            for i in range(db.MAX_REFRESH_TOKENS_PER_USER):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family) VALUES (?,?,?,?)",
                            (f"live{i}", u, now + 86400, f"f{i}"))
            for i in range(10):          # used up an hour ago: still needed to spot a replay
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                            "VALUES (?,?,?,?,?)", (f"used{i}", u, now + 86400, "f0", now - 3600))
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                        "VALUES ('ancient', ?, ?, 'f0', ?)", (u, now + 86400, now - db.REFRESH_REUSE_KEEP_SEC - 10))
            db.trim_refresh_tokens(con, u)
            left = {r[0] for r in con.execute("SELECT token_hash FROM refresh_tokens")}
        self.assertEqual(len([x for x in left if x.startswith("live")]), db.MAX_REFRESH_TOKENS_PER_USER)
        self.assertEqual(len([x for x in left if x.startswith("used")]), 10)
        self.assertIn("ancient", left)       # used up days ago, but not expired: a replay must still be recognised

    def test_used_up_tokens_are_kept_until_they_expire_and_capped(self):
        import time
        now = int(time.time())
        with db.connect() as con:
            u = add_user(con, "eve")["id"]
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                        "VALUES ('old_but_valid', ?, ?, 'f0', ?)", (u, now + 86400, now - 20 * 86400))
            con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                        "VALUES ('expired', ?, ?, 'f0', ?)", (u, now - 10, now - 20 * 86400))
            db.purge_refresh_tokens(con, now)
            left = {r[0] for r in con.execute("SELECT token_hash FROM refresh_tokens")}
            self.assertEqual(left, {"old_but_valid"})
            for i in range(db.MAX_USED_REFRESH_PER_USER + 5):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                            "VALUES (?,?,?,?,?)", (f"u{i}", u, now + 86400, "f0", now - 60))
            db.trim_refresh_tokens(con, u)
            n = con.execute("SELECT COUNT(*) FROM refresh_tokens WHERE rotated_at>0").fetchone()[0]
            # (1.0.57) recent used-up tokens are never forgotten to make room: they are a flood, handled by
            # flooded_family(); only the old one (20 days) went.
            self.assertEqual(n, db.MAX_USED_REFRESH_PER_USER + 5)
            self.assertEqual(db.flooded_family(con, u), "f0")
            self.assertIsNone(con.execute("SELECT 1 FROM refresh_tokens WHERE token_hash='old_but_valid'").fetchone())

    def test_old_used_tokens_over_the_cap_are_forgotten_and_it_is_not_a_flood(self):
        import time
        now = int(time.time())
        with db.connect() as con:
            u = add_user(con, "fay")["id"]
            for i in range(db.MAX_USED_REFRESH_PER_USER + 5):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, rotated_at) "
                            "VALUES (?,?,?,?,?)", (f"o{i}", u, now + 86400, "f0", now - 10 * 86400))
            db.trim_refresh_tokens(con, u)
            n = con.execute("SELECT COUNT(*) FROM refresh_tokens WHERE rotated_at>0").fetchone()[0]
            self.assertEqual(n, db.MAX_USED_REFRESH_PER_USER)
            self.assertIsNone(db.flooded_family(con, u))

    def test_old_database_gets_the_token_chain_columns(self):
        import sqlite3, tempfile, os
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        c = sqlite3.connect(path)
        c.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, pw_hash TEXT, created_at INTEGER);"
                        "CREATE TABLE devices(id TEXT PRIMARY KEY);"
                        "CREATE TABLE refresh_tokens(token_hash TEXT PRIMARY KEY, user_id INTEGER, expires_at INTEGER);"
                        "INSERT INTO refresh_tokens VALUES ('t', 1, 9999999999);")
        c.commit(); c.close()
        old = db.DB_PATH
        db.DB_PATH = path
        try:
            with db.connect() as con:
                db.migrate(con)
                row = con.execute("SELECT family, rotated_at, session_start FROM refresh_tokens").fetchone()
        finally:
            db.DB_PATH = old
        self.assertEqual(row["family"], "t")
        self.assertEqual(row["rotated_at"], 0)
        self.assertGreater(row["session_start"], 0)


    def test_trim_does_not_let_expired_tokens_take_slots(self):
        import time
        with db.connect() as con:
            u = add_user(con, "carol")["id"]
            for i in range(db.MAX_REFRESH_TOKENS_PER_USER - 1):
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES (?,?,?)",
                            (f"live{i}", u, int(time.time()) + 86400))
            for i in range(10):            # rotated away, already run out
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at) VALUES (?,?,?)",
                            (f"old{i}", u, int(time.time()) - 5))
            db.trim_refresh_tokens(con, u)
            left = {r[0] for r in con.execute("SELECT token_hash FROM refresh_tokens WHERE user_id=?", (u,))}
        self.assertEqual(len(left), db.MAX_REFRESH_TOKENS_PER_USER - 1)
        self.assertTrue(all(x.startswith("live") for x in left))
