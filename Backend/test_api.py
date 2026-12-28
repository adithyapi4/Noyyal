"""API tests for app.py (sign-in, sessions, settings, systems). Run on the server, inside the backend's
virtual environment, after `pip install httpx`:

    cd /opt/garden-backend && venv/bin/python -m unittest -v test_api

They use a temporary database and a stand-in for the message broker, so nothing real is touched.
The tests skip themselves when FastAPI / httpx / paho are not installed.
"""
import time
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("GARDEN_JWT_SECRET", "test-secret-test-secret-test-secret-123456")
os.environ.setdefault("GARDEN_MQTT_PASS", "x")

try:
    from fastapi.testclient import TestClient
    import app as appmod
    HAVE = True
except Exception as exc:          # not installed here: skip everything
    HAVE = False
    SKIP_WHY = str(exc)

import db
import logic

PW = "correct horse battery"          # a sign-in password for the test users (policy-compliant)
NEW_PW = "garden-Wat3r-fall-77"


def _fake_bridge():
    b = mock.MagicMock()
    b.snapshot.return_value = (None, None, None)
    b.connected.return_value = True
    b.actor_of.return_value = None
    b.latest_command.return_value = None
    b.retiring = set()                                   # the real one is a set; a bare mock would ignore add()
    b.retire_device.side_effect = lambda row: b.retiring.add(row["id"])
    return b


@unittest.skipUnless(HAVE, "fastapi / httpx / paho-mqtt not installed")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw_hash = logic.hash_password(PW)        # slow on purpose: do it once

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db.DB_PATH = os.path.join(self.tmp.name, "t.db")
        db.init()
        # fresh limits and state for every test
        appmod.throttle = logic.LoginThrottle()
        appmod.pw_throttle = logic.LoginThrottle()
        appmod.user_limiter = logic.RateLimiter(max_events=30, window_sec=60, max_keys=500)
        appmod.refresh_limiter = logic.RateLimiter(max_events=10, window_sec=60, max_keys=500)
        appmod.signin_limiter = logic.RateLimiter(max_events=20, window_sec=3600, max_keys=500)
        appmod.chain_limiter = logic.RateLimiter(max_events=30, window_sec=3600, max_keys=2000)
        appmod.brake_refusals = logic.FailCounter(max_fails=20, window_sec=900, max_keys=5000)
        appmod.pwchange_limiter = logic.RateLimiter(max_events=5, window_sec=3600, max_keys=500)
        appmod._stop_audited.clear()
        appmod._stop_sent.clear()
        appmod.broker_limiter = logic.RateLimiter(max_events=10, window_sec=3600, max_keys=10)
        appmod.name_fails = logic.FailCounter(max_fails=appmod.NAME_FAIL_MAX, window_sec=900, max_keys=5000)
        appmod.ip_fails = logic.FailCounter(max_fails=appmod.IP_FAIL_MAX, window_sec=24 * 3600)
        appmod.unknown_name_log = logic.SampledLog(limit=20, window_sec=3600)
        appmod.flood = logic.FloodGuard(max_fails=appmod.LOGIN_FLOOD_MAX,
                                        window_sec=appmod.LOGIN_FLOOD_MINUTES * 60,
                                        hold_sec=appmod.LOGIN_FLOOD_MINUTES * 60)
        appmod.dropped_events.clear()
        self.patches = [
            mock.patch.object(appmod, "bridge", _fake_bridge()),
            mock.patch.object(appmod, "broker_user", mock.MagicMock()),
            mock.patch.object(appmod.time, "sleep", lambda s: None),
        ]
        for p in self.patches:
            p.start()
        with db.connect() as con:
            for name, admin in (("admin", 1), ("alice", 0), ("bob", 0)):
                con.execute("INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES (?,?,?,0)",
                            (name, self.pw_hash, admin))
        self.c = TestClient(appmod.app, client=("198.51.100.7", 50000))     # a normal outside address

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    # ----------------------------------------------------------- helpers
    def login(self, name="admin", pw=PW, client=None):
        return (client or self.c).post("/api/login", json={"username": name, "password": pw})

    def auth(self, name="admin"):
        r = self.login(name)
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["access_token"]}, r.json()

    def make_system(self, name="Lawn"):
        h, _ = self.auth("admin")
        r = self.c.post("/api/devices", json={"name": name, "admin_password": PW}, headers=h)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"], h

    def audit_texts(self):
        with db.connect() as con:
            return [logic.audit_line(r, 9e9)["text"] for r in db.audit_list(con, limit=500)]

    # ----------------------------------------------------------- sign-in
    def test_login_good_and_bad(self):
        self.assertEqual(self.login("admin").status_code, 200)
        r = self.login("admin", "wrong password!!")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.login("nobody", PW).status_code, 401)          # same answer for an unknown name

    def test_odd_user_names_are_logged_safely(self):
        self.login("a\x1b[31mevil\nname", "x")
        for text in self.audit_texts():
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\n", text)
        self.assertTrue(any("invalid-name" in t for t in self.audit_texts()))

    def test_a_stranger_cannot_lock_the_owner_out(self):
        attacker = TestClient(appmod.app, client=("203.0.113.9", 50000))
        codes = [self.login("admin", "wrong password!!", client=attacker).status_code for _ in range(7)]
        self.assertTrue(any(c in (403, 429) for c in codes[5:]), codes)   # the attacker's address is stopped
        self.assertEqual(self.login("admin").status_code, 200)  # the owner, from another address, is fine

    def test_a_header_with_no_usable_address_shares_one_bucket(self):
        # uvicorn put the client's own non-address "garbage" in place of the peer address
        odd = TestClient(appmod.app, client=("garbage", 50000))
        hdr = {"X-Forwarded-For": "garbage"}
        codes = [odd.post("/api/login", json={"username": "admin", "password": "wrong password!!"}, headers=hdr).status_code
                 for _ in range(7)]
        self.assertTrue(any(c in (403, 429) for c in codes[5:]), codes)     # blocked like any other address
        self.assertEqual(self.login("admin").status_code, 200)             # the owner, from a real address, is fine
        tok, _ = self.auth("admin")
        shown = TestClient(appmod.app, client=("garbage", 1)).get("/api/ip", headers={**tok, **hdr}).json()
        self.assertEqual(shown["ip"], "invalid-address")
        self.assertIs(shown["ip_rules_active"], True)

    def test_the_invalid_address_bucket_is_never_a_known_address(self):
        appmod.note_known_address("invalid-address")
        self.assertFalse(appmod.is_known_address("invalid-address"))
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM login_ok_ips WHERE ip='invalid-address'").fetchone()[0], 0)

    def test_a_request_without_the_header_still_has_no_address_rules(self):
        tok, _ = self.auth("admin")
        odd = TestClient(appmod.app, client=("garbage", 1))                       # a peer that is not an address, no header
        self.assertIsNone(odd.get("/api/ip", headers=tok).json()["ip"])

    def test_a_password_reset_during_sign_in_leaves_no_session(self):
        real = appmod.check_password

        def reset_while_checking(pw, h):
            ok = real(pw, h)
            with db.connect() as con:                     # the admin resets the password right now
                con.execute("UPDATE users SET pw_hash=?, token_ver=token_ver+1 WHERE username='alice'",
                            (logic.hash_password(PW),))
            return ok
        with mock.patch.object(appmod, "check_password", reset_while_checking):
            r = self.login("alice")
        self.assertEqual(r.status_code, 401)
        with db.connect() as con:
            n = con.execute("SELECT COUNT(*) FROM refresh_tokens").fetchone()[0]
        self.assertEqual(n, 0)

    def test_a_reset_during_a_password_change_wins(self):
        r = self.login("alice")
        h = {"Authorization": "Bearer " + r.json()["access_token"]}
        real = appmod.check_password_counted

        def reset_while_checking(*a, **k):
            ok = real(*a, **k)
            with db.connect() as con:
                con.execute("UPDATE users SET pw_hash=?, token_ver=token_ver+1 WHERE username='alice'",
                            (logic.hash_password(PW),))
            return ok
        with mock.patch.object(appmod, "check_password_counted", reset_while_checking):
            r = self.c.post("/api/me/password", headers=h,
                            json={"old_password": PW, "new_password": "A-brand-new-pass-7731"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.login("alice", "A-brand-new-pass-7731").status_code, 401)

    def test_old_access_token_dies_after_password_change(self):
        h, tokens = self.auth("alice")
        self.assertEqual(self.c.get("/api/me", headers=h).status_code, 200)
        r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": NEW_PW})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.get("/api/me", headers=h).status_code, 401)             # the old token is dead at once
        new_h = {"Authorization": "Bearer " + r.json()["access_token"]}
        self.assertEqual(self.c.get("/api/me", headers=new_h).status_code, 200)         # this device stays in
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code, 401)

    def test_weak_new_passwords_are_refused(self):
        h, _ = self.auth("alice")
        for bad in ("short", "password1234", "aliceisthebest1", "aaaaaaaaaaaaaaa"):
            r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": bad})
            self.assertEqual(r.status_code, 422, bad)
        ha, _ = self.auth("admin")
        r = self.c.post("/api/users", headers=ha, json={"admin_password": PW, "username": "carol", "password": "carolcarol1234"})
        self.assertEqual(r.status_code, 422)
        r = self.c.post("/api/users", headers=ha, json={"admin_password": PW, "username": "carol", "password": NEW_PW})
        self.assertEqual(r.status_code, 201, r.text)

    def test_rejected_new_passwords_do_not_use_up_the_hourly_budget(self):
        h, _ = self.auth("alice")
        for _ in range(6):                                  # more than the 5 changes an hour
            r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": "short"})
            self.assertEqual(r.status_code, 422)
        r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": NEW_PW})
        self.assertEqual(r.status_code, 200, r.text)

    def test_owner_is_not_blocked_by_name_brake_refusals(self):
        for _ in range(10):                                          # the name brake: 10 failures for "alice"
            appmod.name_fails.reserve("alice")
        newcomer = TestClient(appmod.app, client=("203.0.113.9", 50000))   # an address that never signed in
        for _ in range(6):                                           # the owner, right password, from there
            r = self.login("alice", PW, client=newcomer)
            self.assertEqual(r.status_code, 429, r.text)             # refused, but never 403: not blocked

    def test_a_chain_that_refreshes_too_fast_is_slowed(self):
        _, tokens = self.auth("alice")
        rt, last = tokens["refresh_token"], None
        for _ in range(31):
            appmod.refresh_limiter = logic.RateLimiter(max_events=10, window_sec=60, max_keys=500)
            last = self.c.post("/api/refresh", json={"refresh_token": rt})
            if last.status_code != 200:
                break
            rt = last.json()["refresh_token"]
        self.assertEqual(last.status_code, 429)

    def test_admin_reset_ends_everything(self):
        _, tokens = self.auth("alice")
        h_alice = {"Authorization": "Bearer " + tokens["access_token"]}
        tok = "t" * 30
        self.assertEqual(self.c.post("/api/push-token", headers=h_alice, json={"token": tok}).status_code, 204)
        ha, _ = self.auth("admin")
        uid = [u["id"] for u in self.c.get("/api/users", headers=ha).json() if u["username"] == "alice"][0]
        self.assertEqual(self.c.put(f"/api/users/{uid}/password", headers=ha, json={"admin_password": PW, "new_password": NEW_PW}).status_code, 204)
        self.assertEqual(self.c.get("/api/me", headers=h_alice).status_code, 401)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code, 401)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 0)

    def test_admin_reset_needs_the_admins_own_password(self):
        ha, _ = self.auth("admin")
        users = {u["username"]: u["id"] for u in self.c.get("/api/users", headers=ha).json()}
        url = f"/api/users/{users['alice']}/password"
        self.assertEqual(self.c.put(url, headers=ha, json={"admin_password": "wrong wrong wrong", "new_password": NEW_PW}).status_code, 403)
        self.assertEqual(self.c.put(url, headers=ha, json={"new_password": NEW_PW}).status_code, 422)
        # nobody resets their own password here, not even with the right password
        self.assertEqual(self.c.put(f"/api/users/{users['admin']}/password", headers=ha,
                                    json={"admin_password": PW, "new_password": NEW_PW}).status_code, 400)

    def test_creating_users_and_granting_systems_need_the_admins_own_password(self):
        ha, _ = self.auth("admin")
        mk = {"username": "dave", "password": NEW_PW}
        self.assertEqual(self.c.post("/api/users", headers=ha, json=mk).status_code, 422)          # field missing
        self.assertEqual(self.c.post("/api/users", headers=ha, json={**mk, "admin_password": "wrong wrong wrong"}).status_code, 403)
        with db.connect() as con:
            self.assertIsNone(con.execute("SELECT 1 FROM users WHERE username='dave'").fetchone())
        self.assertEqual(self.c.post("/api/users", headers=ha, json={**mk, "admin_password": PW}).status_code, 201)
        uid = self._uid("dave")
        url = f"/api/users/{uid}/devices"
        self.assertEqual(self.c.put(url, headers=ha, json={"device_ids": []}).status_code, 422)
        self.assertEqual(self.c.put(url, headers=ha, json={"admin_password": "wrong wrong wrong", "device_ids": []}).status_code, 403)
        self.assertEqual(self.c.put(url, headers=ha, json={"admin_password": PW, "device_ids": []}).status_code, 200)
        long_id = "g" * 5000
        r = self.c.put(url, headers=ha, json={"admin_password": PW, "device_ids": [long_id]})
        self.assertEqual(r.status_code, 422)
        self.assertNotIn(long_id, r.text)             # a huge value is not echoed back in the error

    def test_huge_ids_are_422_not_500(self):
        ha, _ = self.auth("admin")
        big = 2 ** 70
        self.assertEqual(self.c.delete(f"/api/users/{big}", headers=ha).status_code, 422)
        self.assertEqual(self.c.put(f"/api/users/{big}/password", headers=ha,
                                    json={"admin_password": PW, "new_password": NEW_PW}).status_code, 422)
        self.assertEqual(self.c.put(f"/api/users/{big}/devices", headers=ha, json={"admin_password": PW, "device_ids": []}).status_code, 422)

    def test_creating_the_same_user_twice_is_409(self):
        ha, _ = self.auth("admin")
        body = {"admin_password": PW, "username": "dupuser", "password": NEW_PW}
        self.assertEqual(self.c.post("/api/users", headers=ha, json=body).status_code, 201)
        self.assertEqual(self.c.post("/api/users", headers=ha, json=body).status_code, 409)

    def test_bad_query_values_and_lone_surrogates_are_422_not_500(self):
        ha, _ = self.auth("admin")
        for q in ("before=99999999999999999999999", "limit=0", "limit=100000", "before=-1"):
            self.assertEqual(self.c.get("/api/audit?" + q, headers=ha).status_code, 422, q)
        r = self.c.post("/api/login", content=b'{"username": "\\ud800", "password": "x"}',
                        headers={"Content-Type": "application/json"})
        self.assertIn(r.status_code, (401, 403, 422, 429))       # anything but a crash

    # ----------------------------------------------------------- sessions
    def test_refresh_token_has_a_short_grace_period(self):
        _, tokens = self.auth("alice")
        rt = tokens["refresh_token"]
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)   # a lost answer, retried
        with db.connect() as con:                       # after the grace period it is dead
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-200 WHERE token_hash=?", (appmod._sha256(rt),))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 401)

    def test_lost_refresh_answer_may_be_retried_for_two_minutes(self):
        _, tokens = self.auth("alice")
        rt = tokens["refresh_token"]
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)
        with db.connect() as con:                       # the retry comes 100 s later: still the same phone
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-100 WHERE token_hash=?", (appmod._sha256(rt),))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)

    def test_a_second_use_inside_the_grace_period_retires_the_first_answer(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        first = self.c.post("/api/refresh", json={"refresh_token": rt}).json()["refresh_token"]     # the phone
        second = self.c.post("/api/refresh", json={"refresh_token": rt}).json()["refresh_token"]    # a copy, 1 s later
        self.assertNotEqual(first, second)
        with db.connect() as con:                    # time passes: the retired one is no longer in its grace period
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-200 WHERE token_hash=?", (appmod._sha256(first),))
        # the phone uses what it was given: caught, and the whole chain ends (the copy loses its session too)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": first}).status_code, 401)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": second}).status_code, 401)
        with db.connect() as con:
            self.assertIn("token_reuse", [r["action"] for r in con.execute("SELECT action FROM audit")])

    def test_a_lost_answer_retried_still_leaves_one_working_token(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        self.c.post("/api/refresh", json={"refresh_token": rt})                                       # answer lost
        retry = self.c.post("/api/refresh", json={"refresh_token": rt}).json()["refresh_token"]
        again = self.c.post("/api/refresh", json={"refresh_token": retry})
        self.assertEqual(again.status_code, 200)

    def test_api_answers_are_never_cached(self):
        r = self.login("alice")
        self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_a_failed_add_leaves_no_broker_login_behind(self):
        h, _ = self.auth("admin")
        calls = []
        def helper(action, *args, **kwargs):
            calls.append(action)
            if action == "add":
                raise appmod.HTTPException(502, "Could not update broker credentials")
        old = appmod.broker_user.side_effect
        appmod.broker_user.side_effect = helper
        try:
            r = self.c.post("/api/devices", headers=h, json={"name": "Lawn", "admin_password": PW})
        finally:
            appmod.broker_user.side_effect = old
        self.assertEqual(r.status_code, 502)
        self.assertEqual(calls, ["add", "del"])

    def test_start_is_refused_for_a_controller_that_only_looks_online(self):
        import time as _t
        dev, h = self.make_system()
        state = {"valve": "off", "cfgVer": 1}
        body = {"action": "on", "duration_sec": 60}
        appmod.bridge.snapshot.return_value = (state, "online", _t.time() - 3 * 86400)          # retained, controller dead
        r = self.c.post(f"/api/devices/{dev}/valve", headers=h, json=body)
        self.assertEqual(r.status_code, 409)
        self.assertIn("offline", r.json()["detail"])
        appmod.bridge.snapshot.return_value = (state, "online", None)                            # stored report, age unknown
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json=body).status_code, 409)
        appmod.bridge.snapshot.return_value = (None, None, None)                                 # never heard
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json=body).status_code, 409)
        appmod.bridge.snapshot.return_value = (state, "online", _t.time() - 10)                  # live
        self.assertNotEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json=body).status_code, 409)

    def test_a_stale_online_message_does_not_make_a_dead_controller_look_online(self):
        import time as _t
        dev, h = self.make_system()
        state = {"valve": "off", "cfgVer": 1, "relayOps": 3, "rst": "restart"}
        appmod.bridge.snapshot.return_value = (state, "online", _t.time() - 20)
        view = self.c.get("/api/devices", headers=h).json()[0]["status"]
        self.assertIs(view["online"], True)
        self.assertEqual(view["relay_ops"], 3)
        self.assertEqual(view["reset_reason"], "restart")
        appmod.bridge.snapshot.return_value = (state, "online", _t.time() - 3 * 86400)
        view = self.c.get("/api/devices", headers=h).json()[0]["status"]
        self.assertIs(view["online"], False)

    def test_changing_the_password_removes_push_tokens(self):
        h, _ = self.auth("alice")
        self.c.post("/api/push-token", headers=h, json={"token": "t" * 30})
        r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": NEW_PW})
        self.assertEqual(r.status_code, 200, r.text)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 0)

    def test_a_publish_that_lost_the_link_is_queued_not_failed(self):
        b = appmod.Bridge.__new__(appmod.Bridge)
        b.client = mock.MagicMock()
        b.client.is_connected.return_value = True
        b.client.publish.return_value = mock.MagicMock(rc=appmod.mqtt.MQTT_ERR_NO_CONN)
        self.assertEqual(b.send_command("g1234abcd", {"cmd": "off"}), "queued")
        b.client.publish.return_value = mock.MagicMock(rc=appmod.mqtt.MQTT_ERR_QUEUE_SIZE)
        self.assertFalse(b.send_command("g1234abcd", {"cmd": "off"}))
        b.client.is_connected.return_value = False
        self.assertFalse(b.send_command("g1234abcd", {"cmd": "off"}))

    def test_replaying_a_used_up_token_ends_that_phones_chain_and_is_logged(self):
        _, mine = self.auth("alice")
        other = self.login("alice").json()                       # a second phone
        rt = mine["refresh_token"]
        newer = self.c.post("/api/refresh", json={"refresh_token": rt}).json()["refresh_token"]
        # the phone got its answer and used the new token, so the old one is now a stolen copy
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": newer}).status_code, 200)
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-200 WHERE token_hash=?", (appmod._sha256(rt),))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 401)   # the copy
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": newer}).status_code, 401)  # and its chain
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": other["refresh_token"]}).status_code, 200)
        with db.connect() as con:
            acts = [r["action"] for r in con.execute("SELECT action FROM audit")]
        self.assertIn("token_reuse", acts)

    def test_token_reuse_also_removes_the_users_push_tokens(self):
        h, mine = self.auth("alice")
        self.c.post("/api/push-token", headers=h, json={"token": "t" * 30})
        rt = mine["refresh_token"]
        newer = self.c.post("/api/refresh", json={"refresh_token": rt}).json()["refresh_token"]
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": newer}).status_code, 200)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 1)
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-200 WHERE token_hash=?", (appmod._sha256(rt),))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 401)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 0)

    def test_a_lost_answer_retried_hours_later_is_not_theft(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)   # answer lost
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-7200 WHERE token_hash=?", (appmod._sha256(rt),))
        r = self.c.post("/api/refresh", json={"refresh_token": rt})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": r.json()["refresh_token"]}).status_code, 200)
        with db.connect() as con:
            self.assertNotIn("token_reuse", [x["action"] for x in con.execute("SELECT action FROM audit")])

    def test_a_lost_answer_is_forgiven_for_a_day_not_for_days(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)   # answer lost
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-? WHERE token_hash=?",
                        (25 * 3600, appmod._sha256(rt)))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 401)
        with db.connect() as con:
            self.assertIn("token_reuse", [x["action"] for x in con.execute("SELECT action FROM audit")])

    def test_a_forgiven_late_retry_is_not_recorded_as_a_known_address(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        self.c.post("/api/refresh", json={"refresh_token": rt})
        appmod._known_written.clear()
        calls = []
        real = appmod.note_known_address
        appmod.note_known_address = lambda ip: calls.append(ip)
        try:
            with db.connect() as con:
                con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-7200 WHERE token_hash=?", (appmod._sha256(rt),))
            self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 200)   # forgiven
            self.assertEqual(calls, [])
            fresh = self.login("alice").json()["refresh_token"]      # a sign-in records its address too
            calls.clear()
            self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": fresh}).status_code, 200)  # an ordinary refresh
            self.assertEqual(len(calls), 1)
        finally:
            appmod.note_known_address = real

    def test_a_late_retry_is_forgiven_only_once_and_then_a_copy_is_caught(self):
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        self.c.post("/api/refresh", json={"refresh_token": rt})                                       # answer lost
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-7200 WHERE token_hash=?", (appmod._sha256(rt),))
        late = self.c.post("/api/refresh", json={"refresh_token": rt})                                # the phone, hours later
        self.assertEqual(late.status_code, 200)
        # a copy of the same old token arriving later is not forgiven again: the chain ends
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-7200 WHERE token_hash=?", (appmod._sha256(rt),))
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": rt}).status_code, 401)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": late.json()["refresh_token"]}).status_code, 401)
        with db.connect() as con:
            self.assertIn("token_reuse", [x["action"] for x in con.execute("SELECT action FROM audit")])

    def test_an_older_token_is_not_forgiven_when_a_newer_one_was_used(self):
        _, mine = self.auth("alice")
        a = mine["refresh_token"]
        b = self.c.post("/api/refresh", json={"refresh_token": a}).json()["refresh_token"]
        c = self.c.post("/api/refresh", json={"refresh_token": b}).json()["refresh_token"]
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-7200 WHERE rotated_at>0")
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": a}).status_code, 401)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": c}).status_code, 401)

    def test_a_chain_cannot_outlive_the_session_limit(self):
        _, tokens = self.auth("alice")
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET session_start=?, expires_at=?",
                        (int(time.time()) - appmod.SESSION_MAX_SEC + 100, int(time.time()) + 100))
        new = self.c.post("/api/refresh", json={"refresh_token": tokens["refresh_token"]}).json()
        with db.connect() as con:
            exp = con.execute("SELECT expires_at FROM refresh_tokens WHERE rotated_at=0").fetchone()[0]
        self.assertLessEqual(exp, int(time.time()) + 101)           # not another 30 days

    def test_logout_also_ends_the_token_a_refresh_just_replaced(self):
        _, tokens = self.auth("alice")
        old = tokens["refresh_token"]
        new = self.c.post("/api/refresh", json={"refresh_token": old}).json()["refresh_token"]
        self.assertEqual(self.c.post("/api/logout", json={"refresh_token": new}).status_code, 204)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": old}).status_code, 401)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": new}).status_code, 401)

    def test_logout_leaves_other_phones_alone(self):
        _, mine = self.auth("alice")
        other = self.login("alice").json()
        self.assertEqual(self.c.post("/api/logout", json={"refresh_token": mine["refresh_token"]}).status_code, 204)
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": other["refresh_token"]}).status_code, 200)

    def test_access_token_ends_with_logout_and_with_reuse_detection(self):
        h, tokens = self.auth("alice")
        self.assertEqual(self.c.get("/api/me", headers=h).status_code, 200)
        self.c.post("/api/logout", json={"refresh_token": tokens["refresh_token"]})
        self.assertEqual(self.c.get("/api/me", headers=h).status_code, 401)        # not 30 minutes later
        _, mine = self.auth("alice")
        rt = mine["refresh_token"]
        newer = self.c.post("/api/refresh", json={"refresh_token": rt}).json()
        # the phone got its answer and used the new token: the old one is now a stolen copy
        self.assertEqual(self.c.post("/api/refresh", json={"refresh_token": newer["refresh_token"]}).status_code, 200)
        with db.connect() as con:
            con.execute("UPDATE refresh_tokens SET rotated_at=rotated_at-200 WHERE token_hash=?", (appmod._sha256(rt),))
        self.c.post("/api/refresh", json={"refresh_token": rt})                      # the replay
        self.assertEqual(self.c.get("/api/me", headers={"Authorization": "Bearer " + newer["access_token"]}).status_code, 401)

    def test_a_burst_of_stops_is_one_log_line(self):
        dev, h = self.make_system()
        with db.connect() as con:
            before = con.execute("SELECT COUNT(*) FROM audit WHERE action='valve_command'").fetchone()[0]
        for _ in range(8):
            self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"}).status_code, 200)
        with db.connect() as con:
            after = con.execute("SELECT COUNT(*) FROM audit WHERE action='valve_command'").fetchone()[0]
        self.assertEqual(after - before, 1)

    def test_refresh_tokens_are_capped_per_user(self):
        appmod.signin_limiter = logic.RateLimiter(max_events=100, window_sec=3600, max_keys=500)   # signs in 23 times on purpose
        for _ in range(db.MAX_REFRESH_TOKENS_PER_USER + 3):
            self.assertEqual(self.login("alice").status_code, 200)
            appmod.name_fails = logic.FailCounter(max_fails=appmod.NAME_FAIL_MAX, window_sec=900, max_keys=5000)
        with db.connect() as con:
            n = con.execute("SELECT COUNT(*) FROM refresh_tokens").fetchone()[0]
        self.assertEqual(n, db.MAX_REFRESH_TOKENS_PER_USER)

    def test_refresh_still_works_from_a_blocked_address(self):
        _, tokens = self.auth("alice")
        for _ in range(appmod.IP_FAIL_MAX + 1):
            self.login("alice", "wrong password!!")
        self.assertEqual(self.login("alice").status_code, 403)            # sign-in is blocked for this address ...
        r = self.c.post("/api/refresh", json={"refresh_token": tokens["refresh_token"]})
        self.assertEqual(r.status_code, 200, r.text)                       # ... but phones there keep their session

    def test_logout_with_push_token_removes_it(self):
        h, tokens = self.auth("alice")
        tok = "p" * 30
        self.c.post("/api/push-token", headers=h, json={"token": tok})
        r = self.c.post("/api/logout", json={"refresh_token": tokens["refresh_token"], "push_token": tok})
        self.assertEqual(r.status_code, 204)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM push_tokens").fetchone()[0], 0)

    def test_notification_endpoints_are_rate_limited(self):
        h, _ = self.auth("alice")
        codes = [self.c.post("/api/push-token", headers=h, json={"token": "q" * 30}).status_code for _ in range(35)]
        self.assertEqual(codes[:30], [204] * 30)
        self.assertIn(429, codes[30:])

    def test_stop_is_never_refused_by_the_request_budget(self):
        dev, h = self.make_system()
        for _ in range(40):                 # burn the Start/settings budget
            self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "on", "duration_sec": 60})
        r = self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "on", "duration_sec": 60})
        self.assertEqual(r.status_code, 429)
        r = self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_hundred_stops_are_never_refused_and_do_not_flood_the_broker(self):
        dev, h = self.make_system()
        sent_before = appmod.bridge.send_command.call_count
        ids = set()
        for _ in range(100):
            r = self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"})
            self.assertEqual(r.status_code, 200, r.text)
            ids.add(r.json()["command_id"])
        self.assertEqual(len(ids), 1)                                           # the burst is one Stop
        self.assertEqual(appmod.bridge.send_command.call_count - sent_before, 1)

    def test_a_stop_a_moment_later_is_published_again(self):
        dev, h = self.make_system()
        first = self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"}).json()["command_id"]
        appmod._stop_sent[dev] = (appmod._stop_sent[dev][0] - 5, first)      # five seconds pass
        second = self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"}).json()["command_id"]
        self.assertNotEqual(first, second)

    def test_a_failed_stop_publish_can_be_retried_at_once(self):
        dev, h = self.make_system()
        appmod.bridge.send_command.return_value = False
        try:
            self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"}).status_code, 503)
        finally:
            appmod.bridge.send_command.return_value = True
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h, json={"action": "off"}).status_code, 200)

    def test_an_unknown_system_costs_no_start_budget(self):
        dev, h = self.make_system()
        for _ in range(40):
            self.assertEqual(self.c.post("/api/devices/gdeadbeef/valve", headers=h,
                                         json={"action": "on", "duration_sec": 60}).status_code, 404)
        self.assertNotEqual(self.c.post(f"/api/devices/{dev}/valve", headers=h,
                                        json={"action": "on", "duration_sec": 60}).status_code, 429)

    def test_new_password_must_differ_from_the_old_one(self):
        h, _ = self.auth("alice")
        r = self.c.post("/api/me/password", headers=h, json={"old_password": PW, "new_password": PW})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.login("alice").status_code, 200)       # nothing changed

    # ----------------------------------------------------------- systems and settings
    def test_system_names_are_checked(self):
        h, _ = self.auth("admin")
        for bad in ("   ", "a‮b", "x​y", "line\nbreak"):
            self.assertEqual(self.c.post("/api/devices", json={"name": bad, "admin_password": PW}, headers=h).status_code, 422, repr(bad))
        r = self.c.post("/api/devices", json={"name": "  Lawn  ", "admin_password": PW}, headers=h)
        self.assertEqual(r.json()["name"], "Lawn")

    def test_users_cannot_change_the_safety_settings(self):
        dev, ha = self.make_system()
        self.c.put(f"/api/users/{self._uid('alice')}/devices", headers=ha, json={"admin_password": PW, "device_ids": [dev]})
        hu, _ = self.auth("alice")
        r = self.c.put(f"/api/devices/{dev}/config", headers=hu, json={"max_run_sec": 3000})
        self.assertEqual(r.status_code, 403)

    def _uid(self, name):
        with db.connect() as con:
            return con.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()["id"]

    def test_a_schedule_save_cannot_undo_the_admins_cap(self):
        dev, ha = self.make_system()
        self.c.put(f"/api/users/{self._uid('alice')}/devices", headers=ha, json={"admin_password": PW, "device_ids": [dev]})
        hu, _ = self.auth("alice")
        seen = self.c.get(f"/api/devices/{dev}", headers=hu).json()["config"]["version"]
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"max_run_sec": 120})     # the admin lowers the cap
        self.assertEqual(r.status_code, 200, r.text)
        sched = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 60}]
        fresh = self.c.get(f"/api/devices/{dev}", headers=hu).json()["config"]["version"]
        r = self.c.put(f"/api/devices/{dev}/config", headers=hu, json={"schedules": sched, "base_ver": fresh})     # the user saves afterwards
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["config"]["max_run_sec"], 120)
        # and a save based on an outdated version is refused
        r = self.c.put(f"/api/devices/{dev}/config", headers=hu, json={"schedules": sched, "base_ver": seen})
        self.assertEqual(r.status_code, 409)

    def version(self, dev, headers):
        return self.c.get(f"/api/devices/{dev}", headers=headers).json()["config"]["version"]

    def test_every_n_days_schedule_needs_new_enough_controller_firmware(self):
        dev, ha = self.make_system()
        today = (int(time.time()) + 330 * 60) // 86400
        every2 = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 300, "every": 2, "anchor": today}]
        for state in (None, {"fw": "1.0.21"}):                 # not reported yet / too old: an old controller would water daily
            appmod.bridge.snapshot.return_value = (state, True, 1.0)
            r = self.c.put(f"/api/devices/{dev}/config", headers=ha,
                           json={"schedules": every2, "base_ver": self.version(dev, ha)})
            self.assertEqual(r.status_code, 422, r.text)
            self.assertIn("1.0.22", r.json()["detail"])
        appmod.bridge.snapshot.return_value = ({"fw": "1.0.22"}, True, 1.0)
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha,
                       json={"schedules": every2, "base_ver": self.version(dev, ha)})
        self.assertEqual(r.status_code, 200, r.text)
        got = r.json()["config"]["schedules"][0]
        self.assertEqual((got["every"], got["anchor"]), (2, today))
        # weekday schedules never need the new firmware
        appmod.bridge.snapshot.return_value = (None, None, None)
        weekly = [{"en": True, "days": 5, "h": 6, "m": 0, "dur": 300}]
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha,
                       json={"schedules": weekly, "base_ver": self.version(dev, ha)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["config"]["schedules"][0]["every"], 0)

    def test_switching_an_unrelated_schedule_needs_no_firmware_report(self):
        dev, ha = self.make_system()
        today = (int(time.time()) + 330 * 60) // 86400
        every2 = {"en": True, "days": 127, "h": 6, "m": 0, "dur": 300, "every": 2, "anchor": today}
        weekly = {"en": False, "days": 5, "h": 18, "m": 0, "dur": 300}
        appmod.bridge.snapshot.return_value = ({"fw": "1.0.25"}, True, 1.0)
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha,
                       json={"schedules": [every2, weekly], "base_ver": self.version(dev, ha)})
        self.assertEqual(r.status_code, 200, r.text)
        # the controller goes offline and reports nothing: switching the OTHER schedule must still work
        appmod.bridge.snapshot.return_value = (None, None, None)
        weekly_on = dict(weekly, en=True)
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha,
                       json={"schedules": [every2, weekly_on], "base_ver": self.version(dev, ha)})
        self.assertEqual(r.status_code, 200, r.text)

    def test_overlapping_schedules_and_lowering_below_a_schedule(self):
        dev, ha = self.make_system()
        two = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 300}, {"en": True, "days": 127, "h": 6, "m": 0, "dur": 600}]
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"schedules": two, "base_ver": self.version(dev, ha)})
        self.assertEqual(r.status_code, 422)
        self.assertIn("overlap", r.json()["detail"])
        one = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 600}]
        self.assertEqual(self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"schedules": one, "base_ver": self.version(dev, ha)}).status_code, 200)
        self.assertEqual(self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"schedules": one}).status_code, 428)
        r = self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"max_run_sec": 120})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Change that schedule first", r.json()["detail"])

    def test_config_versions_go_up_with_every_save(self):
        dev, ha = self.make_system()
        versions = []
        for secs in (300, 400, 500):
            r = self.c.put(f"/api/devices/{dev}/config", headers=ha, json={"max_run_sec": secs, "admin_password": PW})
            versions.append(r.json()["config"]["version"])
        self.assertEqual(versions, sorted(set(versions)))

    def test_an_unchanged_save_changes_nothing_and_publishes_nothing(self):
        dev, ha = self.make_system()
        url = f"/api/devices/{dev}/config"
        r = self.c.put(url, headers=ha, json={"max_run_sec": 600})
        self.assertEqual(r.status_code, 200)
        ver = r.json()["config"]["version"]
        with mock.patch.object(appmod, "publish_latest") as pub:
            for body in ({}, {"max_run_sec": 600}, {"catch_up": False}, {"schedules": [], "base_ver": ver}):
                r = self.c.put(url, headers=ha, json=body)
                self.assertEqual(r.status_code, 200, body)
                self.assertEqual(r.json()["config"]["version"], ver, body)
            pub.assert_not_called()
            # a real change still bumps the version and publishes
            r = self.c.put(url, headers=ha, json={"max_run_sec": 500})
            self.assertGreater(r.json()["config"]["version"], ver)
            pub.assert_called_once()

    def test_responses_say_nosniff(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_dangerous_admin_actions_need_the_admins_own_password(self):
        dev, ha = self.make_system()
        url = f"/api/devices/{dev}/config"
        # raising a limit: refused without the password, refused with a wrong one, fine with the right one
        self.assertEqual(self.c.put(url, headers=ha, json={"max_run_sec": 3000}).status_code, 403)
        self.assertEqual(self.c.put(url, headers=ha, json={"max_run_sec": 3000, "admin_password": "wrong wrong wrong"}).status_code, 403)
        self.assertEqual(self.c.put(url, headers=ha, json={"max_run_sec": 3000, "admin_password": PW}).status_code, 200)
        # lowering (or saving the same value) never asks
        self.assertEqual(self.c.put(url, headers=ha, json={"max_run_sec": 600}).status_code, 200)
        self.assertEqual(self.c.put(url, headers=ha, json={"max_run_sec": 600}).status_code, 200)
        self.assertEqual(self.c.put(url, headers=ha, json={"max_daily_sec": 20000}).status_code, 403)
        self.assertEqual(self.c.put(url, headers=ha, json={"max_daily_sec": 20000, "admin_password": PW}).status_code, 200)
        # rotating a controller password and deleting a system
        self.assertEqual(self.c.post(f"/api/devices/{dev}/rotate-password", headers=ha).status_code, 422)
        self.assertEqual(self.c.post(f"/api/devices/{dev}/rotate-password", headers=ha,
                                     json={"admin_password": "wrong wrong wrong"}).status_code, 403)
        self.assertEqual(self.c.post(f"/api/devices/{dev}/rotate-password", headers=ha,
                                     json={"admin_password": PW}).status_code, 200)
        self.assertEqual(self.c.request("DELETE", f"/api/devices/{dev}", headers=ha).status_code, 422)
        with db.connect() as con:
            self.assertIsNotNone(con.execute("SELECT 1 FROM devices WHERE id=?", (dev,)).fetchone())
        self.assertEqual(self.c.request("DELETE", f"/api/devices/{dev}", headers=ha,
                                        json={"admin_password": PW}).status_code, 204)

    def test_deleting_a_user_and_adding_a_system_need_the_admins_own_password(self):
        ha, _ = self.auth("admin")
        self.assertEqual(self.c.post("/api/devices", headers=ha, json={"name": "Lawn"}).status_code, 422)
        r = self.c.post("/api/devices", headers=ha, json={"name": "Lawn", "admin_password": "wrong wrong wrong"})
        self.assertEqual(r.status_code, 403)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM devices").fetchone()[0], 0)
        self.assertEqual(self.c.post("/api/devices", headers=ha, json={"name": "Lawn", "admin_password": PW}).status_code, 201)
        self.assertEqual(self.c.post("/api/users", headers=ha, json={"admin_password": PW, "username": "erin",
                                                                      "password": NEW_PW}).status_code, 201)
        url = f"/api/users/{self._uid('erin')}"
        self.assertEqual(self.c.request("DELETE", url, headers=ha).status_code, 422)
        self.assertEqual(self.c.request("DELETE", url, headers=ha, json={"admin_password": "wrong wrong wrong"}).status_code, 403)
        with db.connect() as con:
            self.assertIsNotNone(con.execute("SELECT 1 FROM users WHERE username='erin'").fetchone())
        self.assertEqual(self.c.request("DELETE", url, headers=ha, json={"admin_password": PW}).status_code, 204)

    def test_a_start_between_two_stops_makes_the_second_stop_a_new_one(self):
        dev, ha = self.make_system()
        appmod.bridge.snapshot.return_value = ({"valve": "off", "cfgVer": 1}, "online", time.time() - 5)
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=ha, json={"action": "off"}).status_code, 200)
        self.assertIn(dev, appmod._stop_sent)
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=ha, json={"action": "on", "duration_sec": 60}).status_code, 200)
        self.assertNotIn(dev, appmod._stop_sent)
        appmod.bridge.send_command.reset_mock()
        self.assertEqual(self.c.post(f"/api/devices/{dev}/valve", headers=ha, json={"action": "off"}).status_code, 200)
        appmod.bridge.send_command.assert_called_once()          # really published, not answered with the old id

    def test_an_unknown_name_is_never_written_to_the_logs(self):
        secret = "mypasswordtyped1234"
        with self.assertLogs(level="WARNING") as cm:
            self.assertEqual(self.c.post("/api/login", json={"username": secret, "password": "x" * 14}).status_code, 401)
        self.assertNotIn(secret, "\n".join(cm.output))
        self.assertTrue(all(secret not in t for t in self.audit_texts()))

    def test_broker_actions_are_limited_per_hour(self):
        h, _ = self.auth("admin")
        codes = [self.c.post("/api/devices", json={"name": f"S{i}", "admin_password": PW}, headers=h).status_code for i in range(12)]
        self.assertEqual(codes[:10], [201] * 10)
        self.assertEqual(codes[10:], [429, 429])

    def test_delete_says_so_when_the_broker_login_stays(self):
        dev, h = self.make_system()
        appmod.broker_user.side_effect = appmod.HTTPException(502, "Could not update broker credentials")
        r = self.c.request("DELETE", f"/api/devices/{dev}", headers=h, json={"admin_password": PW})
        self.assertEqual(r.status_code, 502)
        self.assertIn(f"garden-broker-user del {dev}", r.json()["detail"])
        self.assertTrue(any("could not be removed" in t for t in self.audit_texts()))
        with db.connect() as con:
            self.assertIsNone(con.execute("SELECT 1 FROM devices WHERE id=?", (dev,)).fetchone())

    def _cfg_ver(self, dev):
        with db.connect() as con:
            return con.execute("SELECT cfg_ver FROM devices WHERE id=?", (dev,)).fetchone()[0]

    def test_healing_leaves_a_system_that_is_being_deleted_alone(self):
        dev, h = self.make_system()
        v = self._cfg_ver(dev)
        appmod._heal_checked.clear()
        appmod.bridge.retiring.add(dev)
        try:
            appmod._heal_config_version(dev, {"cfgVer": v + 1})      # the controller reports the wipe's higher version
            self.assertEqual(self._cfg_ver(dev), v)                 # nothing was bumped or republished
        finally:
            appmod.bridge.retiring.discard(dev)
        appmod._heal_checked.clear()
        appmod._heal_config_version(dev, {"cfgVer": v + 1})          # an ordinary system: healed as before
        self.assertGreater(self._cfg_ver(dev), v + 1)

    def test_a_system_is_marked_as_retiring_only_while_it_is_deleted(self):
        dev, h = self.make_system()
        seen = []
        real = appmod.bridge.retire_device

        def spy(row):
            real(row)
            seen.append(dev in appmod.bridge.retiring)
        with mock.patch.object(appmod.bridge, "retire_device", spy):
            r = self.c.request("DELETE", f"/api/devices/{dev}", headers=h, json={"admin_password": PW})
        self.assertEqual(r.status_code, 204)
        self.assertEqual(seen, [True])
        self.assertNotIn(dev, appmod.bridge.retiring)

    def test_a_failed_delete_releases_the_system(self):
        dev, h = self.make_system()
        with mock.patch.object(appmod.time, "sleep", side_effect=RuntimeError("boom")):
            try:
                self.c.request("DELETE", f"/api/devices/{dev}", headers=h, json={"admin_password": PW})
            except RuntimeError:
                pass
        self.assertNotIn(dev, appmod.bridge.retiring)
        self.assertGreater(self._cfg_ver(dev), 0)                   # it still exists

    # ----------------------------------------------------------- misc
    def test_health_details_only_without_forwarding_headers(self):
        local = TestClient(appmod.app, client=("127.0.0.1", 50000))
        self.assertIn("version", local.get("/api/health").json())
        self.assertEqual(local.get("/api/health", headers={"X-Forwarded-For": "1.2.3.4"}).json(), {"ok": True})
        self.assertEqual(self.c.get("/api/health").json(), {"ok": True})            # a normal outside address

    def test_big_bodies_are_refused(self):
        r = self.c.post("/api/login", content=b"x" * 40_000, headers={"content-type": "application/json"})
        self.assertIn(r.status_code, (413, 422))


if __name__ == "__main__":
    unittest.main()
