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
