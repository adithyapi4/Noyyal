"""Tests for push.py and the notification parts of logic.py / db.py."""
import json
import os
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import db
import logic
import push
from test_db import add_user, add_device


def make_credentials(tmp):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    path = os.path.join(tmp, "sa.json")
    with open(path, "w") as f:
        json.dump({"project_id": "proj", "client_email": "x@proj.iam", "private_key": pem}, f)
    return path


class FakeHttp:
    def __init__(self, fcm_status=200, fcm_text="{}"):
        self.calls, self.fcm_status, self.fcm_text = [], fcm_status, fcm_text

    def __call__(self, url, headers, body, timeout=10):
        self.calls.append((url, headers, body))
        if "oauth2" in url:
            return 200, json.dumps({"access_token": "tok", "expires_in": 3600})
        return self.fcm_status, self.fcm_text


class TrackerTests(unittest.TestCase):
    def test_start_and_stop_events(self):
        t = logic.WateringTracker()
        self.assertIsNone(t.update("g1", {"valve": "off"}, 100, now=100))
        ev = t.update("g1", {"valve": "on", "src": "app", "remainingSec": 600}, 200, now=200)
        self.assertEqual((ev["event"], ev["source"], ev["duration"]), ("started", "app", 600))
        self.assertIsNone(t.update("g1", {"valve": "on", "src": "app", "remainingSec": 590}, 210, now=210))
        ev = t.update("g1", {"valve": "off", "last": "manual_off"}, 260, now=260)
        self.assertEqual((ev["event"], ev["reason"], ev["ran"]), ("stopped", "manual_off", 60))

    def test_first_report_while_on_is_silent_then_stop_is_reported(self):
        t = logic.WateringTracker()
        self.assertIsNone(t.update("g1", {"valve": "on", "remainingSec": 100}, 0, now=0))
        ev = t.update("g1", {"valve": "off", "last": "timeout"}, 100, now=100)
        self.assertEqual(ev["event"], "stopped")
        self.assertIsNone(ev["ran"])

    def test_tick_infers_stop_once(self):
        t = logic.WateringTracker()
        t.update("g1", {"valve": "off"}, 0, now=0)
        t.update("g1", {"valve": "on", "remainingSec": 60}, 100, now=100)
        self.assertEqual(t.tick(now=150), [])
        out = t.tick(now=100 + 60 + logic.WateringTracker.GRACE_SEC + 1)
        self.assertEqual([e["reason"] for e in out], ["timer"])
        self.assertIsNone(t.update("g1", {"valve": "off", "last": "timeout"}, 300, now=300))
        self.assertEqual(t.tick(now=1000), [])

    def test_forget(self):
        t = logic.WateringTracker()
        t.update("g1", {"valve": "on", "remainingSec": 5}, 0, now=0)
        t.forget("g1")
        self.assertIsNone(t.update("g1", {"valve": "on", "remainingSec": 5}, 1, now=1))


class TextTests(unittest.TestCase):
    def test_texts(self):
        self.assertEqual(logic.fmt_duration(600), "10 min")
        self.assertEqual(logic.fmt_duration(3900), "1 h 5 min")
        t, b = logic.notification_text({"event": "started", "source": "schedule", "duration": 600}, "Lawn")
        self.assertEqual((t, b), ("Lawn: watering started", "Scheduled run · up to 10 min"))
        t, b = logic.notification_text({"event": "started", "source": "app", "duration": 300}, "Lawn", "sam")
        self.assertIn("by sam", b)
        t, b = logic.notification_text({"event": "stopped", "reason": "manual_off", "ran": 180}, "Lawn", "sam")
        self.assertEqual(b, "Stopped manually by sam after 3 min")
        t, b = logic.notification_text({"event": "stopped", "reason": "timeout", "ran": 600}, "Lawn")
        self.assertEqual(b, "Finished after 10 min")


class HardeningTests(unittest.TestCase):
    def test_sanitize_state(self):
        ok = {"valve": "on", "remainingSec": 30.0, "rssi": -60, "timeOk": True, "fw": "0.3.0", "extra": 1}
        out = logic.sanitize_state(ok)
        self.assertEqual(out["remainingSec"], 30)
        self.assertNotIn("extra", out)
        for bad in ({"valve": "on", "remainingSec": "bad"},
                    {"valve": "on", "remainingSec": float("nan")},
                    {"valve": "on", "remainingSec": float("inf")},
                    {"valve": "on", "remainingSec": -5},
                    {"valve": "on", "remainingSec": True},
                    {"valve": "maybe"}, {"valve": "on", "timeOk": "yes"},
                    {"valve": "on", "fw": "x" * 100}, [1], None):
            self.assertIsNone(logic.sanitize_state(bad), bad)
        # the ESP8266 reports a signal strength of +31 while Wi-Fi is down: the rest of the report is kept
        self.assertEqual(logic.sanitize_state({"valve": "off", "rssi": 31}), {"valve": "off"})

    def test_scrypt_bounds(self):
        h = logic.hash_password("correct horse")
        self.assertTrue(logic.verify_password("correct horse", h))
        evil = h.split("$"); evil[1] = str(2 ** 24)
        self.assertFalse(logic.verify_password("correct horse", "$".join(evil)))

    def test_queue_is_bounded(self):
        n = push.Notifier(push.FcmSender(""), lambda d: (None, []), lambda t: None)
        n.sender.configured = True
        for i in range(500):
            n.feed("g1", {"valve": "on" if i % 2 else "off", "remainingSec": 5}, i)
        self.assertLessEqual(n._q.qsize(), 200)


class AckAndAuditTests(unittest.TestCase):
    def test_sanitize_ack(self):
        good = {"id": "a1b2c3d4", "cmd": "on", "ok": True, "reason": "", "valve": "on"}
        self.assertEqual(logic.sanitize_ack(good), {"id": "a1b2c3d4", "cmd": "on", "ok": True, "reason": ""})
        for bad in ({**good, "id": "zz"}, {**good, "cmd": "status"}, {**good, "ok": 1},
                    {**good, "reason": "x" * 30}, {k: v for k, v in good.items() if k != "id"}, "x", None):
            self.assertIsNone(logic.sanitize_ack(bad), bad)

    def test_command_view(self):
        e = {"id": "a1b2c3d4", "action": "on", "sent_at": 100.0, "ok": None, "reason": ""}
        self.assertEqual(logic.command_view(e, 105)["status"], "sent")
        self.assertEqual(logic.command_view(e, 100 + logic.ACK_TIMEOUT_SEC + 1)["status"], "no_response")
        e.update(ok=True)
        self.assertEqual(logic.command_view(e, 105)["status"], "confirmed")
        e.update(ok=False, reason="expired")
        v = logic.command_view(e, 105)
        self.assertEqual(v["status"], "rejected")
        self.assertIn("too late", v["message"])
        e.update(ok=False, reason="something new")
        self.assertEqual(logic.command_view(e, 105)["status"], "rejected")

    def test_ack_topic_parsed(self):
        self.assertEqual(logic.parse_device_topic("garden/g00000001/ack"), ("g00000001", "ack"))
        self.assertIsNone(logic.parse_device_topic("garden/g00000001/cmd"))

    def test_audit_db_and_text(self):
        tmp = tempfile.mkdtemp()
        db.DB_PATH = os.path.join(tmp, "a.db")
        db.init()
        with db.connect() as con:
            add_device(con, "g00000001")
            con.execute("UPDATE devices SET name='Lawn' WHERE id='g00000001'")
            a = db.audit_add(con, 1000, "sam", "valve_command", "g00000001", command_id="a1b2c3d4",
                             detail={"op": "on", "duration": 600})
            db.audit_add(con, 1100, "controller", "watering_started", "g00000001",
                         detail={"source": "manual", "duration": 600})
            db.audit_add(con, 1200, "admin", "system_deleted", "g00000001")
            con.execute("DELETE FROM devices WHERE id='g00000001'")       # the log must survive this
        with db.connect() as con:
            rows = db.audit_list(con, limit=10)
            self.assertEqual([r["action"] for r in rows],
                             ["system_deleted", "watering_started", "valve_command"])
            self.assertEqual(rows[0]["device_name"], "Lawn")              # name kept after deletion
            lines = [logic.audit_line(r, 5000)["text"] for r in rows]
            self.assertIn("no answer from the controller", lines[2])
            self.assertTrue(db.audit_set_result(con, "a1b2c3d4", "confirmed", {"x": 1}))
            self.assertFalse(db.audit_set_result(con, "ffffffff", "confirmed"))
            r = db.audit_list(con, limit=10)[2]
            self.assertIn("confirmed by the controller", logic.audit_line(r, 5000)["text"])
            self.assertEqual(db.audit_list(con, limit=1, before_id=rows[0]["id"])[0]["action"], "watering_started")
            self.assertEqual(db.audit_purge(con, 1150), 2)
            self.assertEqual(len(db.audit_list(con)), 1)


class CatchUpTests(unittest.TestCase):
    def test_payload_and_text(self):
        self.assertTrue(logic.device_config_payload(1, 900, 330, [], True)["catchUp"])
        self.assertFalse(logic.device_config_payload(1, 900, 330, [])["catchUp"])
        _, b = logic.notification_text({"event": "started", "source": "catchup", "duration": 240}, "Lawn", "sam")
        self.assertIn("Resumed", b)
        self.assertNotIn("sam", b)

    def test_migration_adds_column(self):
        import sqlite3
        tmp = tempfile.mkdtemp()
        db.DB_PATH = os.path.join(tmp, "old.db")
        con = sqlite3.connect(db.DB_PATH)
        con.execute("CREATE TABLE devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, max_run_sec INTEGER NOT NULL, "
                    "tz_min INTEGER NOT NULL, cfg_ver INTEGER NOT NULL DEFAULT 1, schedules TEXT NOT NULL DEFAULT '[]', "
                    "created_at INTEGER NOT NULL)")
        con.execute("INSERT INTO devices VALUES ('g00000001','x',900,330,1,'[]',0)")
        con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, pw_hash TEXT, created_at INTEGER)")
        con.commit(); con.close()
        db.init()
        with db.connect() as c:
            self.assertEqual(c.execute("SELECT catch_up FROM devices").fetchone()["catch_up"], 0)


class DbNotifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        db.DB_PATH = os.path.join(self.tmp, "t.db")
        db.init()

    def test_recipients_and_prefs(self):
        with db.connect() as con:
            admin = add_user(con, "admin", True)
            a = add_user(con, "alice")
            b = add_user(con, "bob")
            c = add_user(con, "carol")
            add_device(con, "g00000001")
            db.set_user_devices(con, a["id"], ["g00000001"])
            db.set_user_devices(con, b["id"], ["g00000001"])
            for u, tok in ((admin, "T-admin"), (a, "T-alice"), (b, "T-bob"), (c, "T-carol")):
                db.save_push_token(con, u["id"], tok, 1)
            got = {r["token"] for r in db.notification_recipients(con, "g00000001")}
            self.assertEqual(got, {"T-admin", "T-alice", "T-bob"})      # carol has no access
            self.assertTrue(db.notify_enabled(con, a["id"], "g00000001"))
            db.set_notify(con, a["id"], "g00000001", False)
            self.assertFalse(db.notify_enabled(con, a["id"], "g00000001"))
            got = {r["token"] for r in db.notification_recipients(con, "g00000001")}
            self.assertEqual(got, {"T-admin", "T-bob"})                 # only alice's own switch
            db.set_notify(con, admin["id"], "g00000001", False)
            got = {r["token"] for r in db.notification_recipients(con, "g00000001")}
            self.assertEqual(got, {"T-bob"})

    def test_token_limits_move_and_cascade(self):
        with db.connect() as con:
            a = add_user(con, "alice"); b = add_user(con, "bob")
            for i in range(7):
                db.save_push_token(con, a["id"], f"tok{i}" * 5, i)
            self.assertEqual(con.execute("SELECT COUNT(*) c FROM push_tokens WHERE user_id=?",
                                         (a["id"],)).fetchone()["c"], db.MAX_PUSH_TOKENS_PER_USER)
            db.save_push_token(con, b["id"], "tok6" * 5, 99)            # same phone, other user
            self.assertEqual(con.execute("SELECT user_id FROM push_tokens WHERE token=?",
                                         ("tok6" * 5,)).fetchone()["user_id"], b["id"])
            self.assertEqual(db.remove_push_token(con, "tok6" * 5, a["id"]), 0)   # not hers
            con.execute("DELETE FROM users WHERE id=?", (b["id"],))
            self.assertEqual(con.execute("SELECT COUNT(*) c FROM push_tokens WHERE user_id=?",
                                         (b["id"],)).fetchone()["c"], 0)

    def test_prefs_removed_with_device_and_user(self):
        with db.connect() as con:
            a = add_user(con, "alice"); add_device(con, "g00000002")
            db.set_notify(con, a["id"], "g00000002", False)
            con.execute("DELETE FROM devices WHERE id='g00000002'")
            self.assertEqual(con.execute("SELECT COUNT(*) c FROM notify_prefs").fetchone()["c"], 0)


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.creds = make_credentials(self.tmp)

    def test_unconfigured(self):
        self.assertFalse(push.FcmSender("").configured)
        self.assertFalse(push.FcmSender("/nonexistent.json").configured)

    def test_send_ok_and_token_cached(self):
        http = FakeHttp()
        s = push.FcmSender(self.creds, http_post=http)
        self.assertTrue(s.configured)
        self.assertEqual(s.send("devtok", "T", "B", {"device_id": "g1"}, tag="g1"), "ok")
        self.assertEqual(s.send("devtok", "T", "B"), "ok")
        self.assertEqual(sum("oauth2" in c[0] for c in http.calls), 1)
        url, headers, body = [c for c in http.calls if "fcm" in c[0]][0]
        self.assertIn("/projects/proj/", url)
        self.assertEqual(headers["Authorization"], "Bearer tok")
        msg = json.loads(body)["message"]
        self.assertEqual(msg["token"], "devtok")
        self.assertEqual(msg["android"]["notification"]["tag"], "g1")
        self.assertEqual(msg["data"], {"device_id": "g1"})

    def test_invalid_and_error(self):
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(404, "{}")).send("t", "a", "b"), "error")   # e.g. wrong project id
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(404, '{"error":{"status":"NOT_FOUND","details":[{"errorCode":"UNREGISTERED"}]}}')).send("t", "a", "b"), "invalid")
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(400, '{"error":{"status":"UNREGISTERED"}}')).send("t", "a", "b"), "invalid")
        # a malformed token is dropped, but any other 400 (maybe our own message) keeps the tokens
        bad = '{"error":{"status":"INVALID_ARGUMENT","message":"The registration token is not a valid FCM registration token"}}'
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(400, bad)).send("t", "a", "b"), "invalid")
        other = '{"error":{"status":"INVALID_ARGUMENT","message":"Invalid JSON payload received"}}'
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(400, other)).send("t", "a", "b"), "error")
        self.assertEqual(push.FcmSender(self.creds, http_post=FakeHttp(500, "oops")).send("t", "a", "b"), "error")

        def boom(*a, **k):
            raise OSError("offline")
        self.assertEqual(push.FcmSender(self.creds, http_post=boom).send("t", "a", "b"), "error")

    def test_notifier_delivers_and_drops_dead_tokens(self):
        http = FakeHttp()
        sender = push.FcmSender(self.creds, http_post=http)
        dropped = []
        n = push.Notifier(sender, lambda dev: ("Lawn", ["good", "dead"]), dropped.append)
        orig = sender.send
        sender.send = lambda tok, *a, **k: "invalid" if tok == "dead" else orig(tok, *a, **k)
        sent = n.deliver({"dev": "g1", "event": "started", "source": "schedule", "duration": 60})
        self.assertEqual((sent, dropped), (1, ["dead"]))
        n2 = push.Notifier(sender, lambda dev: (None, ["x"]), dropped.append)   # system deleted
        self.assertEqual(n2.deliver({"dev": "g1", "event": "stopped"}), 0)

    def test_events_reach_the_log_even_without_push(self):
        seen = []
        n = push.Notifier(push.FcmSender(""), lambda d: (None, []), lambda t: None, on_event=seen.append, tick_sec=0.2)
        self.assertFalse(n.enabled)
        import time as _t
        n.feed("g1", {"valve": "off"}, _t.time())
        n.feed("g1", {"valve": "on", "remainingSec": 600, "src": "app"}, _t.time())
        self.assertEqual(n._q.qsize(), 1)
        n.start()
        for _ in range(50):
            if seen:
                break
            _t.sleep(0.1)
        n.stop()
        self.assertEqual([e["event"] for e in seen], ["started"])


    def test_a_slow_push_does_not_delay_the_activity_log(self):
        import threading
        import time as _t
        seen, release = [], threading.Event()

        class Slow(push.FcmSender):
            configured = True
        n = push.Notifier(Slow(""), lambda d: (None, []), lambda t: None, on_event=seen.append, tick_sec=0.1)
        n.deliver = lambda ev: release.wait(5)            # the push hangs (FCM unreachable)
        n.start()
        for i in range(5):
            n.feed(f"g{i}", {"valve": "off"}, _t.time())
            n.feed(f"g{i}", {"valve": "on", "remainingSec": 600, "src": "app"}, _t.time())
        for _ in range(30):
            if len(seen) == 5:
                break
            _t.sleep(0.1)
        release.set()
        n.stop()
        self.assertEqual(len(seen), 5, "the log waited for the stuck push")


if __name__ == "__main__":
    unittest.main()


class StaleReports(unittest.TestCase):
    def test_stored_reports_do_not_start_a_finished_timer(self):
        import time as _t
        n = push.Notifier(push.FcmSender(""), lambda d: (None, []), lambda t: None)
        on = {"valve": "on", "remainingSec": 600, "src": "app"}
        n.feed("g1", on, None)                       # a stored report with no usable time
        n.feed("g1", on, _t.time() - 3600)           # a stored report from an hour ago
        self.assertEqual(n.tracker.tick(now=_t.time() + 4000), [])
        self.assertNotIn("g1", n.tracker._s)         # nothing was even remembered

    def test_live_reports_still_work(self):
        import time as _t
        n = push.Notifier(push.FcmSender(""), lambda d: (None, []), lambda t: None)
        n.feed("g1", {"valve": "off"}, _t.time())
        n.feed("g1", {"valve": "on", "remainingSec": 60, "src": "app"}, _t.time())
        self.assertTrue(n.tracker._s["g1"]["on"])
