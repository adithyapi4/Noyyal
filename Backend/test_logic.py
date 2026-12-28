"""Run with:  python3 -m unittest -v   (standard library only)"""
import unittest

import logic


def sched(**over):
    s = {"en": True, "days": 127, "h": 6, "m": 0, "dur": 600}
    s.update(over)
    return s


class Passwords(unittest.TestCase):
    def test_roundtrip(self):
        h = logic.hash_password("correct horse battery")
        self.assertTrue(logic.verify_password("correct horse battery", h))
        self.assertFalse(logic.verify_password("wrong", h))

    def test_garbage_hash_is_rejected_not_crashing(self):
        self.assertFalse(logic.verify_password("x", "garbage"))
        self.assertFalse(logic.verify_password("x", "scrypt$a$b$c$d$e"))

    def test_dummy_hash_never_matches(self):
        self.assertFalse(logic.verify_password("anything", logic.DUMMY_HASH))


class Validation(unittest.TestCase):
    def test_ok(self):
        out = logic.validate_config(900, 330, [sched(), sched(h=18, dur=300)])
        self.assertEqual(out["max_run_sec"], 900)
        self.assertEqual(len(out["schedules"]), 2)

    def test_schedule_longer_than_max_water_time_rejected(self):
        with self.assertRaises(ValueError) as cm:
            logic.validate_config(300, 330, [sched(dur=600)])
        self.assertIn("maximum water time", str(cm.exception))

    def test_max_water_time_bounds(self):
        for bad in (logic.MIN_MAX_RUN_SEC - 1, logic.HARD_CEILING_SEC + 1, True, "900"):
            with self.assertRaises(ValueError):
                logic.validate_config(bad, 330, [])

    def test_too_many_schedules(self):
        with self.assertRaises(ValueError):
            logic.validate_config(900, 330, [sched()] * 4)

    def test_enabled_schedule_needs_a_day(self):
        with self.assertRaises(ValueError):
            logic.validate_config(900, 330, [sched(days=0)])
        logic.validate_config(900, 330, [sched(days=0, en=False)])   # disabled is fine

    def test_bad_time_and_types(self):
        for bad in (sched(h=24), sched(m=60), sched(dur=0), sched(en="yes"), sched(days=128)):
            with self.assertRaises(ValueError):
                logic.validate_config(900, 330, [bad])

    def test_payload_shape_matches_firmware(self):
        p = logic.device_config_payload(3, 900, 330, logic.validate_config(900, 330, [sched()])["schedules"])
        self.assertEqual(set(p), {"ver", "maxRunSec", "maxDailySec", "tzMin", "catchUp", "schedules"})
        self.assertEqual(p["maxDailySec"], 10800)
        self.assertEqual(set(p["schedules"][0]), {"en", "days", "h", "m", "dur", "every", "anchor"})


class Status(unittest.TestCase):
    def test_no_state_yet(self):
        s = logic.build_status(None, None, None, 1, 1000.0)
        self.assertIsNone(s["online"])
        self.assertIsNone(s["valve"])

    def test_remaining_counts_down_from_report_time(self):
        state = {"valve": "on", "src": "manual", "remainingSec": 100, "cfgVer": 2}
        s = logic.build_status(state, "online", 1000.0, 2, 1030.0)
        self.assertEqual(s["valve"], "on")
        self.assertEqual(s["remaining_sec"], 70)
        self.assertEqual(s["source"], "manual")
        self.assertTrue(s["config_applied"])

    def test_valve_assumed_closed_after_its_timer(self):
        state = {"valve": "on", "src": "schedule", "remainingSec": 20, "cfgVer": 1}
        s = logic.build_status(state, "offline", 1000.0, 1, 1100.0)
        self.assertEqual(s["valve"], "off")
        self.assertEqual(s["remaining_sec"], 0)
        self.assertFalse(s["online"])

    def test_config_not_applied_yet(self):
        s = logic.build_status({"valve": "off", "cfgVer": 1}, "online", 1000.0, 2, 1001.0)
        self.assertFalse(s["config_applied"])


class Topics(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(logic.parse_device_topic("garden/g0123abcd/state"), ("g0123abcd", "state"))
        self.assertEqual(logic.parse_device_topic("garden/g0123abcd/online"), ("g0123abcd", "online"))
        for bad in ("garden/d1-test/state", "garden/g0123abcd/cmd", "garden/g0123abcd",
                    "other/g0123abcd/state", "garden/G0123ABCD/state"):
            self.assertIsNone(logic.parse_device_topic(bad))

    def test_generated_credentials_match_what_the_broker_helper_accepts(self):
        for _ in range(50):
            self.assertRegex(logic.new_device_id(), r"^g[0-9a-f]{8}$")
            self.assertRegex(logic.new_device_password(), r"^[a-z0-9]{12,40}$")


def attempt_fails(t, key, now=None):
    """One wrong password the way the backend does it: begin() before the check, fail() after."""
    wait = t.begin(key, now)
    if not wait:
        t.fail(key, now)
    return wait


class Throttle(unittest.TestCase):
    def test_locks_after_five_failures_then_recovers(self):
        t = logic.LoginThrottle(max_fails=5, window_sec=900, lock_sec=900)
        for i in range(4):
            self.assertEqual(attempt_fails(t, "alice", 1000 + i), 0)
            self.assertEqual(t.blocked("alice", now=1005), 0)
        self.assertEqual(attempt_fails(t, "alice", 1004), 0)       # the 5th wrong password is still checked
        self.assertGreater(t.blocked("alice", now=1010), 0)       # and then the name is locked
        self.assertGreater(t.begin("alice", now=1011), 0)
        self.assertEqual(t.blocked("alice", now=1004 + 901), 0)
        self.assertEqual(t.blocked("bob", now=1010), 0)

    def test_success_clears(self):
        t = logic.LoginThrottle()
        for _ in range(4):
            attempt_fails(t, "alice", 1000)
        self.assertEqual(t.begin("alice", 1001), 0)
        t.success("alice")
        self.assertEqual(attempt_fails(t, "alice", 1002), 0)
        self.assertEqual(t.blocked("alice", 1003), 0)

    def test_parallel_attempts_cannot_all_be_checked(self):
        # 60 requests arrive before any of them finishes: only max_fails may get a password check
        import threading
        t = logic.LoginThrottle(max_fails=5)
        allowed = []
        gate = threading.Barrier(60)

        def worker():
            gate.wait()
            if t.begin("admin", now=1000) == 0:
                allowed.append(1)

        threads = [threading.Thread(target=worker) for _ in range(60)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len(allowed), 5)


class FailCounterReserveTests(unittest.TestCase):
    def test_reserve_allows_max_then_refuses(self):
        c = logic.FailCounter(max_fails=5)
        self.assertEqual([c.reserve("ip", now=1000 + i) for i in range(7)], [True] * 5 + [False] * 2)
        self.assertTrue(c.is_full("ip", now=1010))

    def test_refund_gives_the_attempt_back(self):
        c = logic.FailCounter(max_fails=5)
        for i in range(4):
            c.reserve("ip", now=1000 + i)
        self.assertTrue(c.reserve("ip", now=1005))      # 5th, and it succeeds
        c.refund("ip", now=1006)
        self.assertFalse(c.is_full("ip", now=1007))
        self.assertTrue(c.reserve("ip", now=1008))

    def test_parallel_reservations(self):
        import threading
        c = logic.FailCounter(max_fails=5)
        ok, gate = [], threading.Barrier(60)

        def worker():
            gate.wait()
            if c.reserve("ip", now=1000):
                ok.append(1)

        threads = [threading.Thread(target=worker) for _ in range(60)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len(ok), 5)

    def test_old_attempts_expire(self):
        c = logic.FailCounter(max_fails=2, window_sec=100)
        c.reserve("ip", now=1000)
        c.reserve("ip", now=1001)
        self.assertFalse(c.reserve("ip", now=1050))
        self.assertTrue(c.reserve("ip", now=1200))


class RateLimiterTests(unittest.TestCase):
    def test_limits_per_key_and_recovers(self):
        r = logic.RateLimiter(max_events=3, window_sec=100)
        self.assertEqual([r.allow("g1", now=1000 + i) for i in range(5)], [True] * 3 + [False] * 2)
        self.assertTrue(r.allow("g2", now=1005))
        self.assertTrue(r.allow("g1", now=1200))


class FailCounterTests(unittest.TestCase):
    def test_blocks_on_the_fifth_failure_only(self):
        c = logic.FailCounter(max_fails=5, window_sec=86400)
        self.assertEqual([c.record("1.2.3.4", now=1000 + i) for i in range(4)], [False] * 4)
        self.assertTrue(c.record("1.2.3.4", now=1004))

    def test_failures_older_than_the_window_do_not_count(self):
        c = logic.FailCounter(max_fails=5, window_sec=100)
        for i in range(4):
            c.record("a", now=1000 + i)
        self.assertFalse(c.record("a", now=1500))      # the first four are long gone

    def test_addresses_are_counted_separately(self):
        c = logic.FailCounter(max_fails=2)
        self.assertFalse(c.record("a", now=1))
        self.assertFalse(c.record("b", now=2))
        self.assertTrue(c.record("a", now=3))

    def test_forgets_after_blocking_and_stays_bounded(self):
        c = logic.FailCounter(max_fails=2, max_keys=50)
        c.record("a", now=1)
        self.assertTrue(c.record("a", now=2))
        self.assertFalse(c.record("a", now=3))          # counting starts afresh
        for i in range(500):
            c.record(f"ip{i}", now=10 + i)
        self.assertLessEqual(len(c._d), 50)

class IpKeyTests(unittest.TestCase):
    def test_ipv4_unchanged(self):
        self.assertEqual(logic.ip_key("203.0.113.7"), "203.0.113.7")

    def test_ipv6_grouped_by_64(self):
        a = logic.ip_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd")
        b = logic.ip_key("2001:db8:1:2::1")
        self.assertEqual(a, b)
        self.assertEqual(a, "2001:db8:1:2::/64")
        self.assertNotEqual(a, logic.ip_key("2001:db8:1:3::1"))

    def test_mapped_ipv4_and_network_text(self):
        self.assertEqual(logic.ip_key("::ffff:1.2.3.4"), "1.2.3.4")
        self.assertEqual(logic.ip_key("2001:db8:1:2::/64"), "2001:db8:1:2::/64")
        self.assertEqual(logic.ip_key("garbage"), "garbage")


class ThrottleBoundTests(unittest.TestCase):
    def test_unknown_names_do_not_grow_memory_forever(self):
        t = logic.LoginThrottle(max_keys=100)
        for i in range(1000):
            attempt_fails(t, f"name{i}", 1000 + i)
        self.assertLessEqual(len(t._d), 100)

    def test_unknown_and_real_names_lock_alike(self):
        t = logic.LoginThrottle()
        for _ in range(5):
            attempt_fails(t, "nobody-here", 1000)
        self.assertGreater(t.blocked("nobody-here", now=1001), 0)


class BodyLimitTests(unittest.TestCase):
    def run_app(self, headers, chunks, limit=100):
        import asyncio
        sent, seen = [], []

        async def inner(scope, receive, send):
            body = b""
            while True:
                msg = await receive()
                if msg["type"] != "http.request":
                    break
                body += msg.get("body", b"")
                if not msg.get("more_body"):
                    break
            seen.append(body)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        queue = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
                 for i, c in enumerate(chunks)]

        async def receive():
            return queue.pop(0) if queue else {"type": "http.disconnect"}

        async def send(m):
            sent.append(m)

        wrapped = logic.BodyLimit(inner, limit)
        asyncio.run(wrapped({"type": "http", "headers": headers}, receive, send))
        status = [m["status"] for m in sent if m["type"] == "http.response.start"]
        return status, seen

    def test_small_body_passes(self):
        status, seen = self.run_app([(b"content-length", b"5")], [b"hello"])
        self.assertEqual(status, [200])
        self.assertEqual(seen, [b"hello"])

    def test_big_content_length_refused_unread(self):
        status, seen = self.run_app([(b"content-length", b"101")], [b"x" * 101])
        self.assertEqual(status, [413])
        self.assertEqual(seen, [])

    def test_bad_content_length_refused(self):
        status, _ = self.run_app([(b"content-length", b"abc")], [b"x"])
        self.assertEqual(status, [413])

    def test_chunked_body_over_limit_refused(self):
        status, _ = self.run_app([], [b"x" * 60, b"x" * 60])
        self.assertEqual(status, [413])

    def test_non_http_passes_through(self):
        import asyncio
        called = []

        async def inner(scope, receive, send):
            called.append(scope["type"])

        asyncio.run(logic.BodyLimit(inner, 10)({"type": "lifespan"}, None, None))
        self.assertEqual(called, ["lifespan"])


class AuditLineNewTests(unittest.TestCase):
    def test_failed_password_change_line(self):
        row = {"id": 1, "ts": 1000, "actor": "alice", "action": "password_change_failed",
               "detail": {"ip": "203.0.113.7"}}
        line = logic.audit_line(row, 1001)
        self.assertEqual(line["kind"], "security")
        self.assertIn("alice", line["text"])
        self.assertIn("203.0.113.7", line["text"])

class DailyLimitTests(unittest.TestCase):
    def test_default_is_three_hours(self):
        self.assertEqual(logic.DEFAULT_MAX_DAILY_SEC, 3 * 3600)
        self.assertEqual(logic.validate_config(900, 330, [])["max_daily_sec"], 10800)

    def test_bounds(self):
        logic.validate_config(900, 330, [], 60)
        logic.validate_config(900, 330, [], logic.MAX_MAX_DAILY_SEC)
        for bad in (59, logic.MAX_MAX_DAILY_SEC + 1, "3600", True, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                logic.validate_config(900, 330, [], bad)

    def test_schedules_must_fit_in_the_day(self):
        # The controller counts every run that ended in the last 24 h at full length. Repeated daily, a
        # plan therefore needs its daily total (2700 s) plus its longest run (900 s) as the limit.
        three = [sched(h=6, dur=900), sched(h=12, dur=900), sched(h=18, dur=900)]
        logic.validate_config(900, 330, three, 3604)
        with self.assertRaises(ValueError) as cm:
            logic.validate_config(900, 330, three, 3603)
        self.assertIn("3604", str(cm.exception))

    def test_only_enabled_schedules_on_the_same_day_add_up(self):
        a = sched(days=0b0000001, dur=900)       # Sunday only
        b = sched(days=0b0000010, dur=900)       # Monday only
        c = sched(days=0b0000010, dur=900, en=False)
        logic.validate_config(900, 330, [a, b, c], 1802)   # Sunday's run still counts at Monday's start; c is off
        with self.assertRaises(ValueError):
            logic.validate_config(900, 330, [a, b, c], 1801)

    def test_status_reports_what_is_left_today(self):
        st = logic.sanitize_state({"valve": "off", "dailyLeftSec": 7200})
        self.assertEqual(logic.build_status(st, "online", 1000.0, 1, 1000.0)["daily_left_sec"], 7200)
        self.assertIsNone(logic.sanitize_state({"valve": "off", "dailyLeftSec": -1}))
        self.assertIsNone(logic.sanitize_state({"valve": "off", "dailyLeftSec": 86401}))

    def test_daily_limit_refusal_has_a_text(self):
        self.assertIn("daily", logic.REJECT_TEXT["daily_limit"])
        self.assertIn("daily", logic.notification_text(
            {"event": "stopped", "reason": "daily_limit", "dev": "g1"}, "Lawn")[1])


class RobustParsingTests(unittest.TestCase):
    def test_deeply_nested_json_is_just_ignored(self):
        evil = "[" * 2046 + "]" * 2046
        self.assertIsNone(logic.sanitize_ack(logic.parse_json(evil)))
        self.assertIsNone(logic.sanitize_state(logic.parse_json(evil)))

    def test_garbage_and_valid(self):
        self.assertIsNone(logic.parse_json("not json"))
        self.assertEqual(logic.parse_json('{"a":1}'), {"a": 1})

    def test_ack_for_the_update_command_is_accepted(self):
        ack = logic.sanitize_ack({"id": "a1b2c3d4", "cmd": "ota", "ok": True, "reason": ""})
        self.assertEqual(ack["cmd"], "ota")
        self.assertIsNone(logic.sanitize_ack({"id": "a1b2c3d4", "cmd": "reboot", "ok": True, "reason": ""}))

class FloodGuardTests(unittest.TestCase):
    def test_turns_on_after_max_failures_once(self):
        g = logic.FloodGuard(max_fails=5, window_sec=600, hold_sec=600)
        turned = [g.failure(now=1000 + i) for i in range(5)]
        self.assertEqual(turned, [False, False, False, False, True])
        self.assertGreater(g.active_for(now=1010), 0)
        self.assertFalse(g.failure(now=1011))            # already on: no second signal

    def test_slow_failures_do_not_trigger(self):
        g = logic.FloodGuard(max_fails=5, window_sec=600, hold_sec=600)
        for i in range(20):
            self.assertFalse(g.failure(now=1000 + i * 200))
        self.assertEqual(g.active_for(now=1000 + 20 * 200), 0)

    def test_turns_off_after_hold(self):
        g = logic.FloodGuard(max_fails=3, window_sec=600, hold_sec=600)
        for i in range(3):
            g.failure(now=1000 + i)
        self.assertGreater(g.active_for(now=1100), 0)
        self.assertEqual(g.active_for(now=1002 + 601), 0)

    def test_refused_attempts_extend_it(self):
        g = logic.FloodGuard(max_fails=3, window_sec=600, hold_sec=600)
        for i in range(3):
            g.failure(now=1000 + i)
        until_before = g.active_for(now=1100)
        for i in range(3):
            g.refused(now=1500 + i)
        self.assertGreater(g.active_for(now=1700), until_before - 600)   # still on after the original end (1602)

    def test_seconds_remaining_is_rounded_up(self):
        g = logic.FloodGuard(max_fails=1, window_sec=600, hold_sec=600)
        g.failure(now=1000)
        self.assertEqual(g.active_for(now=1000.5), 600)


class SampledLogTests(unittest.TestCase):
    def test_first_events_pass_rest_counted(self):
        s = logic.SampledLog(limit=3, window_sec=3600)
        results = [s.take(now=1000 + i)[0] for i in range(10)]
        self.assertEqual(results, [True] * 3 + [False] * 7)

    def test_summary_comes_with_next_window(self):
        s = logic.SampledLog(limit=2, window_sec=3600)
        for i in range(6):
            s.take(now=1000 + i)
        allowed, summary = s.take(now=1000 + 3601)
        self.assertTrue(allowed)
        self.assertEqual(summary, 4)

    def test_flush_reports_once(self):
        s = logic.SampledLog(limit=1, window_sec=3600)
        for i in range(4):
            s.take(now=1000 + i)
        self.assertEqual(s.flush(now=1100), 0)            # window not over yet
        self.assertEqual(s.flush(now=1000 + 3700), 3)
        self.assertEqual(s.flush(now=1000 + 3800), 0)

    def test_new_audit_lines(self):
        row = {"id": 1, "ts": 1000, "actor": "system", "action": "login_failed_suppressed",
               "detail": {"count": 42}}
        self.assertIn("42", logic.audit_line(row, 1001)["text"])
        row = {"id": 2, "ts": 1000, "actor": "system", "action": "login_flood",
               "detail": {"fails": 60, "minutes": 10, "days": 30}}
        line = logic.audit_line(row, 1001)
        self.assertEqual(line["kind"], "security")
        self.assertIn("10 minutes", line["text"])

class Round5Tests(unittest.TestCase):
    def test_clean_text_removes_controls(self):
        self.assertEqual(logic.clean_text("a\x1b[31mb\nc\u2028d\x7f"), "a?[31mb?c?d?")
        self.assertEqual(logic.clean_text("plain text 1"), "plain text 1")

    def test_audit_line_is_clean(self):
        row = {"id": 1, "ts": 1000, "actor": "x\x1b[2Jy\nfake line", "action": "login_failed",
               "detail": {"ip": "1.2.3.4"}}
        line = logic.audit_line(row, 1001)
        for v in (line["text"], line["actor"]):
            self.assertNotIn("\x1b", v)
            self.assertNotIn("\n", v)

    def test_new_security_lines(self):
        for action, det in (("login_no_address", {"count": 3}), ("login_name_brake", {}), ("token_reuse", {}),
                            ("events_dropped", {"count": 7})):
            row = {"id": 1, "ts": 1000, "actor": "system", "action": action, "detail": det,
                   "device_name": "Front lawn"}
            line = logic.audit_line(row, 1001)
            self.assertEqual(line["kind"], "security")
        self.assertIn("7", logic.audit_line({"id": 1, "ts": 1, "actor": "system", "action": "events_dropped",
                                             "detail": {"count": 7}, "device_name": "Front lawn"}, 2)["text"])

    def test_lock_is_per_address(self):
        t = logic.LoginThrottle()
        for _ in range(5):
            self.assertEqual(t.begin("admin|9.9.9.9", now=100), 0)
            t.fail("admin|9.9.9.9", now=100)
        self.assertGreater(t.begin("admin|9.9.9.9", now=101), 0)       # attacker locked
        self.assertEqual(t.begin("admin|1.2.3.4", now=101), 0)         # the owner is not

    def test_name_brake_fills_once(self):
        f = logic.FailCounter(max_fails=50, window_sec=900)
        fills = 0
        for i in range(80):
            if f.reserve("admin", now=100 + i) and f.is_full("admin", now=100 + i):
                fills += 1
        self.assertEqual(fills, 1)
        self.assertTrue(f.is_full("admin", now=200))
        self.assertFalse(f.is_full("admin", now=100 + 2000))           # ages out


class Round6Tests(unittest.TestCase):
    def test_clean_name(self):
        self.assertEqual(logic.clean_name("  Front lawn "), "Front lawn")
        for bad in ("", "   ", "\t", "a\x1b[2Jb", "line\nbreak"):
            with self.assertRaises(ValueError):
                logic.clean_name(bad)

    def test_notification_text_is_clean(self):
        title, body = logic.notification_text({"event": "started", "source": "manual", "duration": 60},
                                              "Lawn\x1b[2J", "bob")
        self.assertNotIn("\x1b", title)

    def test_broker_limit_shape(self):
        r = logic.RateLimiter(max_events=10, window_sec=3600, max_keys=10)
        self.assertEqual([r.allow("broker", now=100 + i) for i in range(12)], [True] * 10 + [False] * 2)
        self.assertTrue(r.allow("broker", now=100 + 3700))


class Round7Tests(unittest.TestCase):
    def sched(self, h, m, dur, days=127, en=True):
        return {"en": en, "days": days, "h": h, "m": m, "dur": dur}

    def check(self, schedules, **kw):
        return logic.validate_config(900, 330, schedules, 10800)

    def test_same_start_time_is_refused(self):
        with self.assertRaises(ValueError) as cm:
            self.check([self.sched(6, 0, 300), self.sched(6, 0, 600)])
        self.assertIn("overlap", str(cm.exception))

    def test_running_into_the_next_schedule_is_refused(self):
        with self.assertRaises(ValueError):
            self.check([self.sched(6, 0, 600), self.sched(6, 5, 60)])      # 06:00 + 10 min covers 06:05

    def test_back_to_back_is_allowed(self):
        self.check([self.sched(6, 0, 600), self.sched(6, 10, 60)])         # first ends exactly at 06:10

    def test_different_days_or_disabled_do_not_clash(self):
        self.check([self.sched(6, 0, 300, days=0b0000001), self.sched(6, 0, 300, days=0b0000010)])
        self.check([self.sched(6, 0, 300), self.sched(6, 0, 300, en=False)])

    def test_overlap_wraps_past_midnight_and_the_week(self):
        with self.assertRaises(ValueError):
            self.check([self.sched(23, 55, 600, days=0b0000001),            # Sunday 23:55 for 10 min
                        self.sched(0, 2, 60, days=0b0000010)])              # Monday 00:02
        with self.assertRaises(ValueError):
            self.check([self.sched(23, 55, 600, days=0b1000000),            # Saturday 23:55 for 10 min
                        self.sched(0, 2, 60, days=0b0000001)])              # Sunday 00:02 (week wraps)

    def test_config_versions_only_go_up(self):
        self.assertEqual(logic.next_config_version(5, 1_000), 1_000)
        self.assertEqual(logic.next_config_version(1_000, 1_000), 1_001)          # same second
        self.assertEqual(logic.next_config_version(2_000_000_000, 1_700_000_000), 2_000_000_001)

    def test_stored_report_of_unknown_age_is_not_claimed_open(self):
        st = {"valve": "on", "remainingSec": 600, "cfgVer": 3}
        self.assertIsNone(logic.build_status(st, "online", None, 3, 1000)["valve"])
        self.assertEqual(logic.build_status(st, "online", 990, 3, 1000)["valve"], "on")

    def test_new_audit_lines(self):
        for action, det in (("system_login_left_behind", {"id": "g1234abcd"}), ("config_version_healed", {})):
            line = logic.audit_line({"id": 1, "ts": 1, "actor": "system", "action": action, "detail": det,
                                     "device_name": "Lawn"}, 2)
            self.assertEqual(line["kind"], "security")


class Round8Tests(unittest.TestCase):
    def test_unicode_tricks_in_names(self):
        for bad in ("a\u202eb", "x\u200by", "p\u2066q", "\ufeffname", "a\u2028b", "a\ue000b"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                logic.clean_name(bad)
        self.assertEqual(logic.clean_name("Vorgarten \u00e4\u00f6 \u0baa\u0bc1\u0bb2\u0bcd"), "Vorgarten \u00e4\u00f6 \u0baa\u0bc1\u0bb2\u0bcd")
        self.assertEqual(logic.clean_text("a\u202eb\u200bc"), "a?b?c")

    def test_password_policy(self):
        ok = ("correct horse battery", "garden-Wat3r-fall-77", "Tr0ub4dor&3-xylophone")
        for pw in ok:
            logic.check_password_policy(pw, "bob")
        bad = ("short", "password1234", "Password123!!!", "qwertyuiop12", "aaaaaaaaaaaaa", "123456789012",
               "bobbyboby1234", "abcdefghijkl", "Welcome12345")
        for pw in bad:
            with self.assertRaises(ValueError, msg=pw):
                logic.check_password_policy(pw, "bob")
        self.assertEqual(logic.MIN_PASSWORD_LEN, 12)


class Round9Tests(unittest.TestCase):
    def sched(self, wdays, h, m, dur):
        return {"en": True, "days": wdays, "h": h, "m": m, "dur": dur}

    def check(self, schedules, cap=3 * 3600):
        return logic.validate_config(7200, 330, schedules, cap)

    def test_rolling_24_hours_across_two_calendar_days(self):
        # Monday 22:00 for 2 h and Tuesday 20:00 for 2 h: each calendar day is within 3 h, but the
        # 24 hours before the end of the Tuesday run hold 4 h, so the controller would cut it short.
        mon, tue = 0b0000010, 0b0000100
        with self.assertRaises(ValueError) as cm:
            self.check([self.sched(mon, 22, 0, 7200), self.sched(tue, 20, 0, 7200)])
        self.assertIn("Tuesday 20:00", str(cm.exception))
        self.assertIn("cut short", str(cm.exception))
        self.check([self.sched(mon, 22, 0, 7200), self.sched(tue, 20, 0, 7200)], cap=4 * 3600 + 2)

    def test_rolling_window_wraps_the_week(self):
        sat, sun = 0b1000000, 0b0000001
        with self.assertRaises(ValueError):
            self.check([self.sched(sat, 22, 0, 7200), self.sched(sun, 20, 0, 7200)])

    def test_normal_plans_are_accepted(self):
        every = 127
        self.check([self.sched(every, 6, 0, 3600), self.sched(every, 12, 0, 3600), self.sched(every, 18, 0, 3600)],
                   cap=4 * 3600 + 4)
        self.check([self.sched(every, 6, 0, 900), self.sched(every, 12, 0, 900), self.sched(every, 18, 0, 900)])   # default plan size
        with self.assertRaises(ValueError):       # 3 h a day plus the longest run does not fit in 3 h
            self.check([self.sched(every, 6, 0, 3600), self.sched(every, 12, 0, 3600),
                        self.sched(every, 18, 0, 3600), self.sched(every, 20, 0, 600)])

    def test_ids_must_match_completely(self):
        self.assertIsNone(logic.DEVICE_ID_RE.fullmatch("g1234abcd\n"))
        self.assertIsNone(logic.USERNAME_RE.fullmatch("alice\n"))
        self.assertIsNone(logic.COMMAND_ID_RE.fullmatch("a1b2c3d4\n"))
        self.assertIsNotNone(logic.DEVICE_ID_RE.fullmatch("g1234abcd"))


class Round10Tests(unittest.TestCase):
    """The validator must accept only plans the controller runs in full (it trims a run to what is left of
    the 24-hour budget at its start, counting runs that ended in the 24 hours before)."""

    @staticmethod
    def simulate(schedules, cap, weeks=3):
        week = 7 * 86400
        runs = sorted((w * 86400 + c["h"] * 3600 + c["m"] * 60 + k * week, c["dur"])
                      for c in schedules if c["en"] for w in range(7) if c["days"] >> w & 1
                      for k in range(weeks))
        done, short = [], 0
        for start, dur in runs:
            used = sum(d + 1 for s, d in done if start - 86400 < s + d + 1 <= start)   # each run rounded up
            got = min(dur, max(0, cap - used))
            if got < dur:
                short += 1
            if got > 0:
                done.append((start, got))
        return short

    def test_one_run_as_long_as_the_whole_limit_every_day_is_refused(self):
        # the reviewer's repro: the firmware skipped every other day
        s = [{"en": True, "days": 127, "h": 0, "m": 0, "dur": 3600}]
        with self.assertRaises(ValueError):
            logic.validate_config(3600, 330, s, 3600)
        logic.validate_config(3600, 330, [dict(s[0], days=0b0101010)], 3601)     # every other day is fine

    def test_whatever_the_validator_accepts_the_controller_runs_in_full(self):
        import random
        rnd = random.Random(10)
        accepted = 0
        for _ in range(1500):
            cap = rnd.choice((1800, 3600, 7200, 10800))
            sch = [{"en": rnd.random() < 0.9, "days": rnd.randint(1, 127), "h": rnd.randint(0, 23),
                    "m": rnd.choice((0, 15, 30, 45)), "dur": rnd.choice((300, 900, 1800, 3600))}
                   for _ in range(3)]
            try:
                logic.validate_config(3600, 330, sch, cap)
            except ValueError:
                continue
            accepted += 1
            self.assertEqual(self.simulate(sch, cap), 0, msg=(cap, sch))
        self.assertGreater(accepted, 200)


class Round20Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_stop_has_no_budget_and_is_coalesced_per_system(self):
        src = self._read("app.py")
        valve = src.split("def valve(")[1].split("@app.put")[0]
        self.assertNotIn("stop_limiter", src)
        self.assertNotIn("429", valve.split("if body.action == \"on\":")[0])
        self.assertIn("STOP_COALESCE_SEC", valve)
        self.assertIn("_stop_sent[dev_id] = (time.monotonic(), cid)", valve)
        # the system is looked up (and access checked) before any budget is charged
        self.assertLess(valve.index("row = get_device(user, dev_id)"), valve.index("rate_limit_user(user)"))
        # a failed publish is not remembered, so it can be retried at once
        self.assertLess(valve.index("raise HTTPException(503"), valve.index("_stop_sent[dev_id] = "))

    def test_the_reported_config_version_margin_is_an_hour(self):
        src = self._read("app.py")
        self.assertIn("v > time.time() + 3600", src)
        self.assertNotIn("v > time.time() + 86400", src)

    def test_the_login_address_is_host_and_port_only(self):
        dart = self._read("..", "App", "lib", "login_screen.dart")
        self.assertIn("uri.userInfo.isNotEmpty || uri.hasQuery || uri.hasFragment || uri.path.isNotEmpty", dart)
        self.assertIn("uri.scheme != 'https'", dart)

    def test_a_wrong_phone_date_gets_a_hint(self):
        dart = self._read("..", "App", "lib", "api.dart")
        self.assertIn("contains('first day')", dart)
        self.assertIn("phone's date and time", dart)

    def test_the_docs_name_the_portal_pin_setting(self):
        for name in ("docs/06-USB-Flashing-Guide.md", "docs/08-Test-Checklist.md"):
            text = self._read("..", *name.split("/"))
            self.assertNotIn("hold D5 to GND", text)
            self.assertNotIn("hold **pin D5 to GND**", text)


class Round19Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_start_uses_the_same_online_rule_as_the_app(self):
        src = self._read("app.py")
        valve = src.split("def valve(")[1].split("# Every command carries an id")[0]
        self.assertIn('logic.build_status(state, online_msg, reported_at, row["cfg_ver"], time.time())["online"]', valve)
        self.assertNotIn('online != "online"', valve)

    def test_the_cli_logs_the_person_not_the_service_user(self):
        src = self._read("manage.py")
        self.assertIn('os.environ.get("SUDO_USER")', src)

    def test_firmware_rejects_wrongly_typed_config_fields(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        fn = ino.split("void applyConfigJson")[1].split("void saveConfig")[0]
        for old in ('d["maxRunSec"] | cfg.maxRunSec', 'd["maxDailySec"] | cfg.maxDailySec', 'd["tzMin"] | cfg.tzMin',
                    "constrain(h, 0, 23)", "constrain(m, 0, 59)", "constrain(dur"):
            self.assertNotIn(old, fn, old)          # no more silent fallback or clamping
        self.assertIn("numField(o[\"days\"], 0, 127, days)", fn)
        self.assertIn("numField(o[\"h\"], 0, 23, h)", fn)
        self.assertIn("numField(o[\"m\"], 0, 59, m)", fn)
        self.assertIn("is<bool>()", fn)
        helpers = ino.split("bool numField")[1].split("void applyConfigJson")[0]
        self.assertIn("v.is<int64_t>()", helpers)
        self.assertIn("v.is<uint32_t>()", helpers)

    def test_firmware_limits_match_the_servers(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        # days 0..127, hour 0..23, minute 0..59 and a duration up to the hard ceiling: the server's own limits
        self.assertEqual((logic.HARD_CEILING_SEC, logic.MAX_EVERY), (7200, 30))
        import re
        self.assertRegex(ino, r"HARD_CEILING_SEC\s*=\s*2UL \* 3600UL")
        self.assertRegex(ino, r"MAX_EVERY_DAYS\s*=\s*30")

    def test_a_version_that_is_present_but_invalid_is_ignored(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        hc = ino.split("void handleConfig")[1].split("\n}\n")[0]
        self.assertIn("if (!versionField(d, ver))", hc)
        self.assertIn("return;", hc.split("versionField")[1].split("\n")[0])

    def test_the_off_level_is_written_again_only_when_driven(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        loop = ino.split("void loop()")[1]
        block = loop.split("#if !RELAY_FLOAT_OFF")[1].split("#endif")[0]
        self.assertIn("!valveOn", block)
        self.assertIn("digitalWrite(RELAY_PIN, !RELAY_ON_LEVEL)", block)
        self.assertNotIn("relayOps", block)               # not a change: it must not look like one

    def test_the_delete_warning_mentions_an_offline_controller(self):
        dart = self._read("..", "App", "lib", "admin_screen.dart")
        self.assertIn("switched off or offline", dart)


class Round18Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    # -- stale "online" ---------------------------------------------------------------------------------
    def test_a_stale_report_is_offline_even_if_the_broker_still_says_online(self):
        st = {"valve": "off", "cfgVer": 1}
        self.assertTrue(logic.build_status(st, "online", 1000.0, 1, 1060.0)["online"])
        self.assertTrue(logic.build_status(st, "online", 1000.0, 1, 1090.0)["online"])
        self.assertFalse(logic.build_status(st, "online", 1000.0, 1, 1091.0)["online"])
        self.assertFalse(logic.build_status(st, "online", 1000.0, 1, 1000.0 + 3 * 86400)["online"])

    def test_a_report_of_unknown_age_is_waiting_not_online(self):
        st = {"valve": "off", "cfgVer": 1}
        self.assertIsNone(logic.build_status(st, "online", None, 1, 1000.0)["online"])

    def test_offline_and_nothing_heard_are_unchanged(self):
        st = {"valve": "off", "cfgVer": 1}
        self.assertFalse(logic.build_status(st, "offline", 1000.0, 1, 1010.0)["online"])
        self.assertIsNone(logic.build_status(st, None, 1000.0, 1, 1010.0)["online"])
        self.assertTrue(logic.build_status(None, "online", None, 1, 1000.0)["online"])    # no report to judge by

    def test_a_dead_controller_cannot_be_started_from_the_app_view(self):
        # the app enables Start only for online == True
        st = {"valve": "off", "cfgVer": 1}
        self.assertIsNot(logic.build_status(st, "online", 1.0, 1, 10 ** 9)["online"], True)

    # -- relay counter and restart reason ----------------------------------------------------------------
    def test_relay_counter_and_restart_reason_are_kept(self):
        raw = {"valve": "off", "relayOps": 12, "rst": "restart", "fw": "1.0.31"}
        clean = logic.sanitize_state(raw)
        self.assertEqual(clean["relayOps"], 12)
        self.assertEqual(clean["rst"], "restart")
        s = logic.build_status(clean, "online", 1000.0, 1, 1010.0)
        self.assertEqual(s["relay_ops"], 12)
        self.assertEqual(s["reset_reason"], "restart")

    def test_nonsense_counters_discard_the_report(self):
        for bad in ({"relayOps": -1}, {"relayOps": "x"}, {"relayOps": 2 ** 40}, {"rst": 5}, {"rst": "x" * 40}):
            self.assertIsNone(logic.sanitize_state(dict({"valve": "off"}, **bad)), bad)

    def test_old_firmware_without_the_new_fields_still_reports(self):
        s = logic.build_status(logic.sanitize_state({"valve": "off"}), "online", 1000.0, 1, 1001.0)
        self.assertIsNone(s["relay_ops"])
        self.assertIsNone(s["reset_reason"])

    # -- firmware source checks ----------------------------------------------------------------------------
    def test_personal_settings_live_in_device_config(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        cfg = self._read("..", "Firmware", "garden_valve", "device_config.example.h")
        self.assertIn('#include "device_config.h"', ino)
        self.assertIn("#error", ino.split('#include "device_config.h"')[1][:200])
        for name in ("RELAY_PIN", "RELAY_ON_LEVEL", "RELAY_FLOAT_OFF", "PORTAL_PIN", "USE_SERVER_NTP",
                     "WIFI_CONNECT_TIMEOUT_SEC", "SETUP_AP_PASSWORD", "CONFIG_CHECKED"):
            self.assertIn(name, cfg, name)
            self.assertNotRegex(ino, r"(?m)^(const [a-z0-9_]+\s+|#define )%s\b" % name)   # no second definition
        self.assertIn("CONFIG_CHECKED == 1", ino)
        self.assertIn("#define CONFIG_CHECKED 0", cfg)         # the shipped example refuses to compile
        self.assertIn('const char SETUP_AP_PASSWORD[] = "";', cfg)

    def test_the_gitignore_lists_the_private_files(self):
        text = self._read("..", ".gitignore")
        for name in ("device_config.h", "server_key.h", "sign_key.h", "*.key"):
            self.assertIn(name, text)

    def test_wifi_retry_after_a_soft_restart_cannot_loop(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        wifi = ino.split("void startWifi")[1].split("// Network updates")[0]
        self.assertIn("REASON_SOFT_RESTART", wifi)
        self.assertIn("wifiRetryMarkSet()", wifi)
        # the marker is cleared as soon as it has been seen, and is read back before the reset
        self.assertLess(wifi.index("if (retried) wifiRetryMark(0);"), wifi.index("ESP.reset();"))
        self.assertLess(wifi.index("wifiRetryMark(WIFI_RETRY_MARK);"), wifi.index("if (wifiRetryMarkSet()) {"))
        self.assertEqual(wifi.count("ESP.reset();"), 1)
        self.assertIn("const uint32_t WIFI_RETRY_BLOCK = 127;", ino)

    def test_the_relay_counter_is_reported(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("relayOps++;", ino)
        self.assertEqual(ino.count("relayOps++;"), 2)       # off and on
        self.assertIn('d["relayOps"]', ino)
        self.assertIn('d["rst"]', ino)


class Round17Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_setup_page_changes_are_saved(self):
        src = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        wifi = src.split("void startWifi")[1].split("// Network updates")[0]
        self.assertIn("if (shouldSaveSettings || changed) saveSettings();", wifi)
        self.assertIn("strcmp(settings.server, pSrv.getValue()) != 0", wifi)
        self.assertIn("pPw.getValue()[0] != '\\0';", wifi)

    def test_every_rejected_part_keeps_the_old_settings_version(self):
        src = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        fn = src.split("void applyConfigJson")[1].split("void saveConfig")[0]
        self.assertEqual(fn.count("allValid = false;"), 9)   # schedules not a list, max run, max daily, tz, catch-up, a 4th schedule, a bad schedule field, a bad interval

    def test_mosquitto_waits_for_the_network_and_keeps_trying(self):
        text = self._read("deploy", "mosquitto-wait-for-network.conf")
        for line in ("After=network-online.target", "Wants=network-online.target", "StartLimitIntervalSec=0",
                     "Restart=on-failure", "RestartSec=5"):
            self.assertIn(line, text)
        doc = self._read("..", "docs", "01-Initial-Deployment.md")
        self.assertIn("mosquitto-wait-for-network.conf", doc)

    def test_the_header_and_the_cleanup_are_in_the_backend(self):
        src = self._read("app.py")
        self.assertIn('response.headers["Cache-Control"] = "no-store"', src)
        self.assertIn('broker_user("del", dev_id)', src)
        self.assertIn("second_use", src)
        self.assertIn("2 more minutes", self._read("..", "docs", "04-API.md"))


class Round16Tests(unittest.TestCase):
    def test_weak_passwords_the_review_found_are_refused(self):
        for pw in ("pa55w0rd1234", "1q2w3e4r5t6y", "Abcdefabcdef", "correcthorse1", "P@ssw0rd2024!", "Qazwsxedc1234"):
            with self.assertRaises(ValueError, msg=pw):
                logic.check_password_policy(pw, "bob")
        for pw in ("purple-giraffe-tractor-84", "Tr0ub4dor&3-xylophone", "my dog eats 3 apples daily"):
            logic.check_password_policy(pw, "bob")

    def test_look_alike_user_names_are_not_aliases(self):
        self.assertEqual(logic.parse_username("  Kevin "), ("kevin", True))
        self.assertEqual(logic.parse_username("\u212aevin")[1], False)      # Kelvin sign
        self.assertEqual(logic.parse_username("al\u00efce")[1], False)
        self.assertEqual(logic.parse_username("ab")[1], False)
        self.assertEqual(logic.parse_username("alice")[1], True)

    def test_a_hash_is_rehashed_when_any_setting_is_weaker(self):
        n, r, p = logic._SCRYPT_N, logic._SCRYPT_R, logic._SCRYPT_P
        self.assertFalse(logic.needs_rehash(f"scrypt${n}${r}${p}$aa$bb"))
        self.assertTrue(logic.needs_rehash(f"scrypt${n * 2}${r}${p - 1}$aa$bb"))     # higher N, lower p
        self.assertTrue(logic.needs_rehash(f"scrypt${n // 2}${r}${p}$aa$bb"))

    def test_the_update_runner_stops_after_the_time_limit(self):
        import flash
        import sys
        flash.OTA_RUN_TIMEOUT_SEC, old = 1, flash.OTA_RUN_TIMEOUT_SEC
        try:
            code = flash.run_espota([sys.executable, "-c", "import time; time.sleep(30)"], "x")
        finally:
            flash.OTA_RUN_TIMEOUT_SEC = old
        self.assertEqual(code, 124)

    def test_small_races_are_closed(self):
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "app.py")) as f:
            self.assertIn("with _no_address_lock:", f.read())
        with open(os.path.join(here, "manage.py")) as f:
            self.assertIn("except sqlite3.IntegrityError", f.read())


class Round15Tests(unittest.TestCase):
    def _ino(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        with open(path) as f:
            return f.read()

    def test_manual_start_has_a_minimum_length_and_off_time(self):
        src = self._ino()
        self.assertIn("const uint32_t MIN_OFF_MS = 10000;", src)
        self.assertIn('"too_soon"', src)
        self.assertIn('"too_short"', src)
        manual = src.split('if (!strcmp(c, "on")) {')[1].split('} else if (!strcmp(c, "ota"))')[0]
        self.assertIn("closedOnce && millis() - lastCloseMs < MIN_OFF_MS", manual)
        # schedules call openValve directly and are exempt from the off time
        self.assertNotIn("MIN_OFF_MS", src.split("void checkSchedules()")[1].split("// Wi-Fi + setup portal")[0])
        # Stop is never limited
        stop = src.split('} else if (!strcmp(c, "off")) {')[1].split('} else if (!strcmp(c, "status"))')[0]
        self.assertNotIn("MIN_OFF_MS", stop)
        self.assertIn("lastCloseMs = millis();", src.split("void closeValve")[1].split("void ")[0])

    def test_the_server_refuses_a_start_under_ten_seconds(self):
        import os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")) as f:
            src = f.read()
        self.assertIn("duration_sec: int | None = Field(default=None, ge=logic.MIN_MAX_RUN_SEC", src)
        self.assertEqual(logic.MIN_MAX_RUN_SEC, 10)
        for reason in ("too_soon", "too_short"):
            self.assertIn(reason, logic.REJECT_TEXT)

    def test_the_config_version_is_taken_only_when_everything_was_accepted(self):
        src = self._ino()
        fn = src.split("void applyConfigJson")[1].split("void saveConfig")[0]
        self.assertIn("if (newVer && allValid) cfg.ver = newVer;", fn)
        self.assertNotIn("if (newVer) cfg.ver = newVer;", fn)
        self.assertEqual(fn.count("allValid = false;"), 9)     # schedules not a list, max run, max daily, tz, catch-up, a 4th schedule, a bad schedule field, invalid interval

    def test_a_stop_has_room_next_to_slow_requests(self):
        import os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")) as f:
            src = f.read()
        self.assertIn("THREAD_POOL = 100", src)
        self.assertIn("total_tokens = THREAD_POOL", src)
        self.assertEqual(src.count("_verify_slots.acquire(timeout=3)"), 2)
        self.assertNotIn("_verify_slots.acquire(timeout=10)", src)


class Round14aTests(unittest.TestCase):
    def test_password_policy_rejects_characters_that_cannot_be_stored(self):
        with self.assertRaises(ValueError):
            logic.check_password_policy("\ud800garden-Wat3r-fall-77", "bob")
        logic.check_password_policy("garden-Wat3r-fall-77 \u00e9\u4e2d", "bob")      # real Unicode is fine


class FlashPermissionMessage(unittest.TestCase):
    def test_a_private_home_folder_gives_advice_not_a_traceback(self):
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "manage.py")).read()
        self.assertIn("except PermissionError as e:", src)
        self.assertIn("cp ~/garden_valve.ino.bin.signed /srv/garden-fw/", src)


class FirmwareOtaDesign(unittest.TestCase):
    def test_the_update_service_starts_only_in_a_window_with_its_one_time_password(self):
        import os
        import re
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        src = open(path).read()
        self.assertNotIn("randomOtaPassword", src)
        self.assertNotIn("TRIAL", src)
        setup_ota = src.split("void setupOta()")[1].split("// ----")[0]
        self.assertNotIn("ArduinoOTA.begin", setup_ota)         # nothing listens at boot
        self.assertNotIn("setPassword", setup_ota)
        window = src.split("bool startOtaWindow(")[2].split("void closeOtaWindow()")[0]   # the definition, not the prototype
        self.assertLess(window.index("ArduinoOTA.setPassword(otaPw)"), window.index("ArduinoOTA.begin(false)"))
        self.assertIn("if (otaStarted)", window)                # the password cannot be replaced: one window per start
        self.assertIn("otaRestart = true;", src.split("void closeOtaWindow()")[1].split("}")[0])
        loop = src.split("void loop()")[1]
        self.assertIn("if (otaWindow) {\n      ArduinoOTA.handle();", loop)
        self.assertIn("if (otaRestart && !valveOn)", loop)


class IntervalScheduleTests(unittest.TestCase):
    NOW = 1_790_000_000                      # a fixed "now" (local day 20_732 at UTC+5:30)
    TODAY = (NOW + 330 * 60) // 86400

    def every(self, n, **over):
        over.setdefault("days", 127)
        return sched(every=n, anchor=self.TODAY, **over)

    def check(self, schedules, max_daily=3600, max_run=900):
        return logic.validate_config(max_run, 330, schedules, max_daily, now=self.NOW)

    def test_a_valid_interval_schedule_is_kept(self):
        out = self.check([self.every(2)])["schedules"][0]
        self.assertEqual((out["every"], out["anchor"], out["days"]), (2, self.TODAY, 127))

    def test_weekday_schedules_get_every_zero(self):
        out = self.check([sched()])["schedules"][0]
        self.assertEqual((out["every"], out["anchor"]), (0, 0))

    def test_interval_needs_no_weekday_but_weekday_mode_still_does(self):
        self.check([self.every(3, days=0)])
        with self.assertRaises(ValueError):
            self.check([sched(days=0)])

    def test_bad_intervals_are_refused(self):
        for bad in (self.every(1), self.every(31), sched(every=-1), sched(every="2", anchor=self.TODAY),
                    sched(every=True, anchor=self.TODAY), sched(every=2, anchor=0),
                    sched(every=2, anchor=17999), sched(every=2, anchor=self.TODAY + 2)):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.check([bad])

    def test_the_first_day_is_today_or_tomorrow_at_the_latest(self):
        self.check([sched(every=2, anchor=self.TODAY)])
        self.check([sched(every=2, anchor=self.TODAY + 1)])
        self.check([sched(every=2, anchor=18000)])          # an old first day (an existing schedule) stays valid
        for far in (self.TODAY + 2, self.TODAY + 30, self.TODAY + 366):
            with self.assertRaises(ValueError, msg=str(far)):
                self.check([sched(every=2, anchor=far)])

    def test_the_old_shape_without_the_new_fields_still_validates(self):
        self.assertEqual(self.check([{"en": True, "days": 5, "h": 6, "m": 0, "dur": 600}])["schedules"][0]["every"], 0)

    def test_two_interval_schedules_at_the_same_time_overlap_only_when_they_meet(self):
        a = self.every(2, h=6, dur=600)
        # every 3 days from the same day meets every 2 days every 6 days: the same time of day collides
        with self.assertRaises(ValueError) as cm:
            self.check([a, self.every(3, h=6, dur=600)])
        self.assertIn("overlap", str(cm.exception))
        # the second one starts the next day, so an every-2 and an every-2 schedule never meet
        b = sched(every=2, anchor=self.TODAY + 1, days=127, h=6, dur=600)
        self.check([a, b], max_daily=3600)

    def test_interval_and_weekday_schedules_are_compared_too(self):
        with self.assertRaises(ValueError):
            self.check([self.every(2, h=6, dur=600), sched(h=6, m=5, dur=600)])
        self.check([self.every(2, h=6, dur=600), sched(h=7, dur=600)], max_daily=3600)

    def test_the_daily_limit_counts_interval_runs(self):
        two = [self.every(2, h=6, dur=600), self.every(2, h=18, dur=600)]
        self.check(two, max_daily=1202)
        with self.assertRaises(ValueError) as cm:
            self.check(two, max_daily=1201)
        self.assertIn("every 2 days", str(cm.exception))

    def test_runs_two_days_apart_do_not_add_up(self):
        # one 15 minute run every 2 days needs only 15 minutes (+1 s rounding) of daily budget
        self.check([self.every(2, dur=900)], max_daily=901)
        with self.assertRaises(ValueError):
            self.check([self.every(2, dur=900)], max_daily=900)

    def test_runs_that_cross_midnight_collide_across_the_day_boundary(self):
        a = sched(every=2, anchor=self.TODAY, h=23, m=50, dur=1200)
        b = sched(every=2, anchor=self.TODAY + 1, h=0, m=5, dur=300)     # the day after a's start: 00:05
        with self.assertRaises(ValueError):
            self.check([a, b])

    def test_worst_case_period_is_still_fast(self):
        import time as _t
        t0 = _t.time()
        self.check([self.every(30, h=6), self.every(29, h=9), self.every(23, h=12)], max_daily=3600)
        self.assertLess(_t.time() - t0, 3)

    def test_disabled_interval_schedule_is_ignored_for_collisions(self):
        self.check([self.every(2, h=6, dur=600), self.every(2, h=6, dur=600, en=False)])

    def test_firmware_version_gate(self):
        self.assertFalse(logic.fw_supports_interval(None))
        self.assertFalse(logic.fw_supports_interval("1.0.21"))
        self.assertFalse(logic.fw_supports_interval("garbage"))
        self.assertFalse(logic.fw_supports_interval("1.0"))
        self.assertTrue(logic.fw_supports_interval("1.0.22"))
        self.assertTrue(logic.fw_supports_interval("1.1.0"))
        self.assertTrue(logic.fw_supports_interval("2.0.0"))

    def test_day_arithmetic_matches_the_firmware(self):
        # Firmware: run when day >= anchor and (day - anchor) % every == 0; weekday = (day + 4) % 7, Sunday = 0
        _, runs = logic._expand_runs([{"en": True, "days": 127, "h": 0, "m": 0, "dur": 60, "every": 3, "anchor": 100}])
        self.assertEqual([st // 86400 % 3 for st, _, _ in runs], [100 % 3] * len(runs))
        # 1 January 1970 (day 0) was a Thursday = weekday 4
        _, thursdays = logic._expand_runs([{"en": True, "days": 1 << 4, "h": 0, "m": 0, "dur": 60, "every": 0, "anchor": 0}])
        self.assertEqual([st // 86400 for st, _, _ in thursdays], [0])


class FirmwareIntervalSupportPresent(unittest.TestCase):
    def test_firmware_has_the_same_rules(self):
        import os
        import re
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        src = open(path).read()
        for needle in ("bool runsOnDay(", "s.every >= 2", "day >= (int32_t)s.anchor",
                       "(day - (int32_t)s.anchor) % s.every", "(day + 4) % 7",
                       'o["every"]', 'o["anchor"]', "runsOnDay(s, (int32_t)(local / 86400))"):
            self.assertIn(needle, src)
        for needle in ("rtcUserMemoryWrite", "rtcUserMemoryRead", "void budgetRestore()", "uptimeBase + (uint32_t)",
                       "pendingSec = durSec;", "budgetRestore();   //", "BR_EC_secp256r1"):
            self.assertIn(needle, src)
        self.assertEqual(int(re.search(r"MAX_EVERY_DAYS\s*=\s*(\d+)", src).group(1)), logic.MAX_EVERY)
        self.assertNotIn("t.tm_wday", src.split("void checkSchedules()")[1].split("// Wi-Fi + setup portal")[0])


class FirmwareLimitsMatchBackend(unittest.TestCase):
    """The controller and the server must agree on the ceilings, or the server accepts a value that the
    controller then ignores while showing "applied"."""
    def test_ceilings_are_the_same_in_the_firmware_and_the_backend(self):
        import os, re
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        src = open(path).read()

        def const(name):
            m = re.search(r"const uint32_t %s\s*=\s*([^;/]+);" % name, src)
            self.assertTrue(m, name)
            return eval(m.group(1).replace("UL", ""), {})
        self.assertEqual(const("HARD_CEILING_SEC"), logic.HARD_CEILING_SEC)
        self.assertEqual(const("MIN_MAX_RUN_SEC"), logic.MIN_MAX_RUN_SEC)
        self.assertEqual(const("MAX_MAX_DAILY_SEC"), logic.MAX_MAX_DAILY_SEC)
        self.assertEqual(const("MIN_MAX_DAILY_SEC"), logic.MIN_MAX_DAILY_SEC)
        self.assertEqual(const("DEFAULT_MAX_DAILY_SEC"), logic.DEFAULT_MAX_DAILY_SEC)
        self.assertEqual(const("DEFAULT_MAX_RUN_SEC"), logic.DEFAULT_MAX_RUN_SEC)


class FirmwareTlsRepairPresent(unittest.TestCase):
    def test_the_key_point_repair_is_still_in_the_firmware(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        src = open(path).read()
        for needle in ("ec->qlen == 64", "q[0] = 0x04", "ec->qlen = 65", "getLastSSLError"):
            self.assertIn(needle, src)


class ServiceUnitTests(unittest.TestCase):
    def test_service_unit_has_nothing_that_blocks_sudo(self):
        """These systemd options make "no new privileges" apply, and then sudo (the broker helper) fails."""
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy", "garden-backend.service")
        names = {line.split("=", 1)[0].strip() for line in open(path).read().splitlines()
                 if "=" in line and not line.lstrip().startswith("#")}
        banned = {"NoNewPrivileges", "ProtectSystem", "LockPersonality", "RestrictRealtime", "RestrictAddressFamilies",
                  "SystemCallArchitectures", "SystemCallFilter", "MemoryDenyWriteExecute", "RestrictNamespaces",
                  "RestrictSUIDSGID", "ProtectKernelTunables", "ProtectKernelModules", "ProtectKernelLogs",
                  "ProtectClock", "ProtectHostname", "PrivateDevices", "CapabilityBoundingSet", "PrivateUsers"}
        self.assertEqual(names & banned, set())


class VersionConsistency(unittest.TestCase):
    def test_every_place_that_names_the_version_agrees(self):
        import os
        import re
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        if not os.path.exists(os.path.join(root, "VERSION")):
            self.skipTest("only the Backend folder is here (as on the server): the other places are not")
        want = open(os.path.join(root, "VERSION")).read().strip()
        def has(path, pat):
            return re.search(pat % re.escape(want), open(os.path.join(root, path)).read()) is not None
        self.assertTrue(has("Backend/app.py", r'VERSION\s*=\s*"%s"'))
        self.assertTrue(has("Firmware/garden_valve/garden_valve.ino", r'FW_VERSION\s+"%s"'))
        self.assertTrue(has("README.md", r"# Noyyal %s"))
        self.assertTrue(has("README.md", r"\n%s \(see `CHANGELOG"))
        self.assertTrue(has("docs/02-Building-the-APK.md", r"%s\+1"))
        self.assertTrue(has("CHANGELOG.md", r"## %s\n"))


class Round14Tests(unittest.TestCase):
    def _ino(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve", "garden_valve.ino")
        if not os.path.exists(path):
            self.skipTest("the firmware folder is not here")
        with open(path) as f:
            return f.read()

    def test_budget_storage_fits_the_first_64_rtc_words(self):
        src = self._ino()
        self.assertIn("const uint8_t MAX_RUNS = 29;", src)
        self.assertIn("RTC_BLOCK + (sizeof(RtcBudget) + 3) / 4 <= 127", src)      # block 127 holds the Wi-Fi retry marker
        self.assertIn("const uint32_t RTC_BLOCK = 32;", src)
        self.assertNotIn("runs[32]", src)
        self.assertNotIn("nRuns == 32", src)
        self.assertIn("0x4E594C33", src)          # layout changed: the old saved copy must not be read
        self.assertEqual(5 + 2 * 29, 63)           # words used: header 5 + 29 runs of 2 = 63 <= 64

    def test_update_refusals_say_what_is_wrong(self):
        import flash
        for reason in ("no_key", "restarting", "bad", "valve_on", "no_time", "expired"):
            self.assertIn(reason, flash.OTA_REFUSALS)
            self.assertIn(reason, logic.REJECT_TEXT)
        self.assertNotIn("sign_key.h readable", flash.OTA_REFUSALS["bad"])
        src = self._ino()
        self.assertIn('"no_key"', src)
        self.assertIn('"restarting"', src)

    def test_requirements_are_pinned(self):
        import os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "requirements.txt")) as f:
            lines = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        self.assertIn("fastapi==0.165.0", lines)
        self.assertIn("starlette==1.10.0", lines)
        for l in lines:
            self.assertTrue("==" in l or "<" in l, l)       # every library has an upper limit

    def test_stop_is_left_unchecked_on_purpose(self):
        src = self._ino()
        stop = src.split('} else if (!strcmp(c, "off")) {')[1].split('} else if (!strcmp(c, "status"))')[0]
        self.assertNotIn("exp", stop)
        self.assertNotIn("alreadySeen", stop)
        self.assertNotIn("timeOk", stop)


class Round13Tests(unittest.TestCase):
    def test_only_new_or_changed_interval_schedules_need_the_firmware_check(self):
        every2 = {"en": True, "days": 127, "h": 6, "m": 0, "dur": 300, "every": 2, "anchor": 20000}
        weekly = {"en": False, "days": 5, "h": 18, "m": 0, "dur": 300}
        f = logic.new_interval_schedules
        self.assertEqual(f([every2, weekly], [every2, dict(weekly, en=True)]), [])      # unrelated toggle
        self.assertEqual(f([], [every2]), [every2])                                    # new
        self.assertEqual(f([every2], [dict(every2, anchor=20001)]), [dict(every2, anchor=20001)])   # restarted
        self.assertEqual(f([dict(every2, en=False)], [every2]), [every2])               # switched on
        self.assertEqual(f([every2], [dict(every2, en=False)]), [])                     # switched off
        self.assertEqual(f(None, [weekly]), [])

    def test_push_messages_expire_after_ten_minutes(self):
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "push.py")).read()
        self.assertIn('"ttl": "600s"', src)
        self.assertNotIn('"ttl": "3600s"', src)

    def test_healed_audit_line_is_limited_per_system(self):
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")).read()
        self.assertIn("_healed_audited", src)


class Round21Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_a_schedule_due_while_the_valve_is_open_waits_ten_seconds(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("SCHEDULE_WAIT_MS = 10000", ino)
        body = ino.split("void checkSchedules() {")[1].split("// Wi-Fi + setup portal")[0]
        self.assertIn("waitIdx = (int8_t)i;", body)
        # the waiting schedule is handled BEFORE the once-a-minute return, so it is looked at every pass
        self.assertLess(body.index("if (waitIdx >= 0)"), body.index("if (key == lastKey) return;"))
        self.assertIn("openValve(d, \"schedule\")", body)       # still goes through the normal caps
        self.assertIn("millis() - waitSince >= SCHEDULE_WAIT_MS", body)

    def test_key_files_are_user_owned_like_device_config(self):
        import os
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Firmware", "garden_valve")
        if not os.path.isdir(base):
            self.skipTest("no firmware folder")
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        for name in ("server_key", "sign_key"):
            self.assertIn('#if __has_include("%s.h")' % name, ino)
            self.assertTrue(os.path.exists(os.path.join(base, name + ".example.h")))
            self.assertIn("%s.h is missing" % name, ino)

    def test_creating_users_and_granting_systems_need_the_admins_password(self):
        src = self._read("app.py")
        self.assertIn("def confirm_admin(", src)
        create = src.split("def create_user(")[1].split("@app.delete")[0]
        self.assertLess(create.index("confirm_admin("), create.index("policy("))
        grant = src.split("def set_user_devices(")[1].split("@app.put")[0]
        self.assertIn("confirm_admin(admin, body.admin_password, request)", grant)
        for model in ("UserCreateIn", "UserDevicesIn"):     # the body must really carry the field the handler reads
            self.assertIn("admin_password: str", src.split("class %s(BaseModel):" % model)[1].split("class ")[0])
        dart = self._read("..", "App", "lib", "api.dart")
        self.assertEqual(dart.count("'admin_password': adminPassword"), 8)

    def test_reconnect_republishes_through_the_serialised_path(self):
        src = self._read("app.py")
        setup = src.split("def _setup(self, client):")[1].split("def _setup_retry")[0]
        self.assertIn("publish_latest(row[\"id\"])", setup)
        self.assertNotIn("self.publish_config(row)", setup)

    def test_a_failed_cleanup_cannot_hide_the_real_error(self):
        src = self._read("app.py")
        tail = src.split("INSERT INTO devices")[1].split("row = get_device(user, dev_id)")[0]
        self.assertIn("try:", tail)
        self.assertIn("log.exception", tail)

    def test_the_terminal_tool_cleans_what_a_controller_reports(self):
        src = self._read("manage.py")
        self.assertIn("logic.clean_text(state[key])", src)
        self.assertIn("logic.clean_text(current_fw)", src)
        self.assertIn("logic.clean_text(state.get('fw', '?'))", src)


class Round22Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_a_start_clears_the_same_stop_record(self):
        src = self._read("app.py")
        valve = src.split("def valve(")[1].split("@app.put")[0]
        on_branch = valve.split('if body.action == "on":')[1].split("else:")[0]
        self.assertIn("_stop_sent.pop(dev_id, None)", on_branch)

    def test_unknown_names_are_logged_as_a_fingerprint(self):
        import re
        src = self._read("app.py")
        self.assertNotIn(", shown, ip", src)
        self.assertNotIn("audit(shown[", src)
        self.assertIn("def name_for_log(", src)
        self.assertIn("shown_in_log", src)

    def test_the_broker_helper_restores_the_file_when_it_does_not_complete(self):
        text = self._read("deploy", "garden-broker-user")
        self.assertIn("trap undo EXIT", text)
        self.assertLess(text.index("trap undo EXIT"), text.index("case \"$action\" in"))
        self.assertTrue(text.rstrip().endswith('systemctl "$how" mosquitto\ncompleted=1'))

    def test_dangerous_admin_actions_are_confirmed_in_the_code_and_the_app(self):
        src = self._read("app.py")
        rot = src.split("def rotate_password(")[1].split("@app.delete")[0]
        self.assertIn("confirm_admin(user, body.admin_password, request)", rot)
        dele = src.split("def delete_device(")[1].split("@app.post")[0]
        self.assertLess(dele.index("confirm_admin("), dele.index("bridge.retire_device"))
        cfg = src.split("def put_config(")[1].split("# ----")[0]
        self.assertIn("max_run > old[\"max_run_sec\"] or max_daily > old[\"max_daily_sec\"]", cfg)
        dart = self._read("..", "App", "lib", "api.dart")
        self.assertIn("rotateDevicePassword(String id, String adminPassword)", dart)
        self.assertIn("deleteDevice(String id, String adminPassword)", dart)
        self.assertIn("if (adminPassword != null) 'admin_password'", dart)
        scr = self._read("..", "App", "lib", "device_screen.dart")
        self.assertIn("final raising = (runChanged && newMaxRun > _d.config.maxRunSec)", scr)

    def test_the_backend_may_only_touch_garden_topics(self):
        acl = self._read("deploy", "mosquitto-acl-backend")
        self.assertIn("topic readwrite garden/#", acl)
        self.assertNotIn("readwrite #", acl)

    def test_small_backend_fixes(self):
        src = self._read("app.py")
        self.assertIn("def _env_int(", src)
        self.assertIn('IP_FAIL_MAX = _env_int("GARDEN_IP_FAIL_MAX", 5)', src)
        self.assertIn("Please sign in again", src.split("def change_my_password(")[1].split("@app")[0])

    def test_firmware_connection_attempts_wait_for_a_closing_valve(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("bool closingSoon = valveOn && (remainingSec() < 15 || budgetLeftSec() < 15);", ino)
        self.assertIn("if (!closingSoon) mqttConnect();", ino)
        self.assertIn('schedules is not a list, ignored', ino)
        self.assertEqual(ino.count("allValid = false;"), 9)


class Round23Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_a_run_with_no_length_is_refused_not_given_the_maximum(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        body = ino.split("bool openValve(uint32_t durSec, const char* source) {")[1].split("uint32_t left = budgetLeftSec();")[0]
        self.assertIn("if (durSec == 0) {", body)
        self.assertIn("return false;", body)
        self.assertNotIn("durSec == 0 || durSec >", body)

    def test_a_waiting_schedule_is_checked_again_when_it_starts(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        wait = ino.split("if (waitIdx >= 0) {")[1].split("uint32_t key = ")[0]
        self.assertIn("n.en && n.dur > 0 && n.h == waited.h", wait)
        self.assertLess(wait.index("stillDue"), wait.index("openValve(d"))

    def test_every_openvalve_caller_passes_a_real_length(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        manual = ino.split('uint32_t dur = d["duration"] | 0u;')[1].split("openValve(dur")[0]
        self.assertIn("if (dur == 0) {", manual)               # Start without a length is refused before openValve
        self.assertIn("best >= 10", ino)                        # catch-up only with 10 s or more

    def test_the_limit_raise_is_decided_inside_the_transaction(self):
        src = self._read("app.py")
        cfg = src.split("def put_config(")[1].split("# ----")[0]
        self.assertLess(cfg.index("confirm_admin("), cfg.index("BEGIN IMMEDIATE"))
        self.assertLess(cfg.index("BEGIN IMMEDIATE"), cfg.index("not confirmed"))
        self.assertNotIn("cur = con.execute", cfg)

    def test_deleting_a_user_and_adding_a_system_are_confirmed(self):
        src = self._read("app.py")
        self.assertIn("confirm_admin(admin, body.admin_password, request)", src.split("def delete_user(")[1].split("@app")[0])
        self.assertIn("confirm_admin(user, body.admin_password, request)", src.split("def create_device(")[1].split("rate_limit_broker()")[0])
        dart = self._read("..", "App", "lib", "api.dart")
        self.assertIn("createDevice(String adminPassword, String name)", dart)
        self.assertIn("deleteUser(int id, String adminPassword)", dart)

    def test_the_password_dialog_is_shared_not_private_to_one_screen(self):
        # A private method of one State class is invisible to the other screens' classes (a 1.0.36 build failure).
        import os
        lib = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "App", "lib")
        if not os.path.isdir(lib):
            self.skipTest("no app folder")
        dialogs = self._read("..", "App", "lib", "dialogs.dart")
        self.assertIn("Future<String?> askOwnPassword(BuildContext context, String ok)", dialogs)
        for name in os.listdir(lib):
            if not name.endswith(".dart"):
                continue
            text = self._read("..", "App", "lib", name)
            self.assertNotIn("_askOwnPassword", text, name)
            if "askOwnPassword(context" in text:
                self.assertIn("import 'dialogs.dart';", text, name)

    def test_a_controller_reporting_a_non_text_ip_gives_a_clean_error(self):
        import flash
        for bad in (5, [1], {"a": 1}, None, 1.5):
            with self.assertRaises(flash.FlashError, msg=repr(bad)):
                flash.check_target_ip(bad)
        self.assertEqual(flash.check_target_ip(" 192.168.1.5 "), "192.168.1.5")


class Round24Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_a_failed_admin_confirmation_has_its_own_activity_line(self):
        row = {"id": 1, "ts": 1000, "actor": "admin", "action": "admin_confirm_failed", "detail": {"ip": "203.0.113.7"}}
        line = logic.audit_line(row, 1001)
        self.assertEqual(line["kind"], "security")
        self.assertIn("confirmed an admin action", line["text"])
        self.assertIn("203.0.113.7", line["text"])
        src = self._read("app.py")
        confirm = src.split("def confirm_admin(")[1].split("@app.get")[0]
        self.assertIn('"admin_confirm_failed"', confirm)
        self.assertNotIn('"password_change_failed"', confirm)
        self.assertIn('"password_change_failed"', src.split("def change_my_password(")[1].split("@app")[0])

    def test_a_rejected_config_version_is_looked_at_once(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        body = ino.split("void handleConfig(JsonDocument &d) {")[1].split("void onMessage")[0]
        self.assertIn("static uint32_t rejectedVer = 0;", body)
        self.assertLess(body.index("ver == rejectedVer) return;"), body.index("applyConfigJson(d);"))
        self.assertIn("rejectedVer = (ver != 0 && cfg.ver < ver) ? ver : 0;", body)

    def test_a_schedule_entry_that_is_not_an_object_is_rejected(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        loop = ino.split("for (JsonObjectConst o : arr) {")[1].split("bool fieldsOk = true;")[0]
        self.assertIn("if (o.isNull()) {", loop)
        self.assertIn("allValid = false;", loop)


class Round25Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path) as f:
            return f.read()

    def test_the_largest_possible_config_fits_the_controllers_buffers(self):
        import json
        sched = {"en": True, "days": 127, "h": 23, "m": 59, "dur": logic.HARD_CEILING_SEC,
                 "every": logic.MAX_EVERY, "anchor": 65535}
        payload = logic.device_config_payload(4294967295, logic.HARD_CEILING_SEC, -720,
                                              [sched] * logic.MAX_SCHEDULES, True, logic.MAX_MAX_DAILY_SEC)
        size = len(json.dumps(payload, separators=(",", ":")))
        # The controller's MQTT buffer is 1024 bytes for the WHOLE packet (topic and header included), and a
        # message that does not fit is dropped silently. Raising MAX_SCHEDULES needs a bigger buffer first.
        self.assertLess(size, 900, "config message is %d bytes" % size)
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("mqtt.setBufferSize(1024);", ino)
        self.assertIn("secureClient.setBufferSizes(1024, 512);", ino)
        self.assertEqual(logic.MAX_SCHEDULES, 3)
        self.assertIn("Schedule s[3];", ino)

    def test_an_unchanged_save_is_skipped_before_the_update(self):
        src = self._read("app.py")
        cfg = src.split("def put_config(")[1].split("# ----")[0]
        skip = cfg.index('json.dumps(clean["schedules"]) == old["schedules"]')
        self.assertLess(cfg.index("logic.validate_config("), skip)
        self.assertLess(skip, cfg.index("UPDATE devices SET"))
        self.assertLess(skip, cfg.index("publish_latest(dev_id)"))

    def test_status_prints_the_settings_version(self):
        src = self._read("manage.py")
        self.assertIn('("cfgVer", "Settings version")', src)

    def test_nosniff_and_signing_files_are_covered(self):
        src = self._read("app.py")
        self.assertIn('"X-Content-Type-Options"] = "nosniff"', src)
        ignore = self._read("..", ".gitignore")
        for pat in ("key.properties", "*.jks", "*.keystore", "google-services.json"):
            self.assertIn(pat, ignore.splitlines())


class Round12Tests(unittest.TestCase):
    def test_flooding_with_made_up_names_does_not_wipe_a_real_names_failures(self):
        f = logic.FailCounter(max_fails=10, window_sec=900, max_keys=5000)
        for i in range(8):
            f.reserve("admin", now=1000 + i)
        for i in range(6000):
            f.reserve(f"junk{i}", now=1010 + i / 10000)          # one attempt each, all newer than admin's
        self.assertTrue(f.reserve("admin", now=1020))     # 9th
        self.assertTrue(f.reserve("admin", now=1021))     # 10th
        self.assertTrue(f.is_full("admin", now=1022), "admin's earlier failures were forgotten")

    def test_promote_demote_and_unblock_lines_name_their_subject(self):
        def line(action, **d):
            return logic.audit_line({"id": 1, "action": action, "actor": "cli:root", "detail": d, "ts": 1000}, 1000)
        for action, d, word in (("user_promoted", {"user": "alice"}, "alice"),
                                ("user_demoted", {"user": "alice"}, "alice"),
                                ("ip_unblocked", {"ip": "1.2.3.4"}, "1.2.3.4")):
            self.assertIn(word, line(action, **d)["text"], action)

    def test_every_password_hash_in_app_goes_through_the_limiter(self):
        import os
        import re
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")).read()
        calls = [m.start() for m in re.finditer(r"logic\.hash_password\(", src)]
        self.assertEqual(len(calls), 1, "only the wrapper may call logic.hash_password")


class PasswordHashUpgradeTests(unittest.TestCase):
    def test_new_hash_uses_current_parameters(self):
        h = logic.hash_password("correct horse battery")
        self.assertTrue(h.startswith("scrypt$32768$8$3$"))
        self.assertFalse(logic.needs_rehash(h))

    def test_old_hash_still_verifies_and_is_flagged(self):
        import base64, hashlib, os
        salt = os.urandom(16)
        dk = hashlib.scrypt(b"old password 1", salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        old = "scrypt$16384$8$1$%s$%s" % (base64.b64encode(salt).decode(), base64.b64encode(dk).decode())
        self.assertTrue(logic.verify_password("old password 1", old))
        self.assertFalse(logic.verify_password("wrong", old))
        self.assertTrue(logic.needs_rehash(old))

    def test_garbage_is_not_flagged_and_oversized_is_refused(self):
        self.assertFalse(logic.needs_rehash("garbage"))
        self.assertFalse(logic.needs_rehash("scrypt$a$b$c$d$e"))
        self.assertFalse(logic.verify_password("x", "scrypt$1048576$8$1$AAAA$AAAA"))    # too much memory
        self.assertFalse(logic.verify_password("x", "scrypt$32768$32$1$AAAA$AAAA"))


class Round26Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_locked_names_survive_eviction_by_junk_names(self):
        t = logic.LoginThrottle(max_keys=20)
        now = 1000.0
        for _ in range(t.max_fails + 1):
            t.begin("victim", now)                  # the last begin locks the name
        self.assertGreater(t.begin("victim", now), 0)
        for i in range(200):
            t.begin("junk%d" % i, now + 1 + i)
        self.assertGreater(t.begin("victim", now + 300), 0, "the locked name was forgotten")

    def test_env_numbers_are_checked(self):
        import os
        src = self._read("app.py")
        for name in ("GARDEN_MQTT_PORT", "GARDEN_AUDIT_DAYS", "GARDEN_AUDIT_MAX_ROWS", "GARDEN_NAME_FAIL_MAX",
                     "GARDEN_LOGIN_FLOOD_MAX", "GARDEN_LOGIN_FLOOD_MINUTES", "GARDEN_IP_BLOCK_HOURS"):
            self.assertNotIn('int(os.environ.get("%s"' % name, src)
            self.assertNotIn('float(os.environ.get("%s"' % name, src)
        # _env_int must be defined before its first use
        self.assertLess(src.index("def _env_int("), src.index("= _env_int("))
        ns = {}
        start = src.index("def _env_int(")
        end = src.index("MQTT_HOST = ")
        exec("import os\n" + src[start:end], ns)
        for value, want in (("0", 1), ("-5", 1), ("abc", 10), ("", 10), ("7", 7)):
            os.environ["T_X"] = value
            self.assertEqual(ns["_env_int"]("T_X", 10), want, value)
        os.environ["T_X"] = "99999"
        self.assertEqual(ns["_env_int"]("T_X", 1883, 1, 65535), 65535)
        for value, want in (("nan", 24.0), ("x", 24.0), ("-1", 0.0), ("0", 0.0), ("2.5", 2.5)):
            os.environ["T_X"] = value
            self.assertEqual(ns["_env_float"]("T_X", 24.0), want, value)
        del os.environ["T_X"]

    def test_push_refuses_a_non_https_token_uri(self):
        self.assertIn('startswith("https://")', self._read("push.py"))

    def test_firmware_guards(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("static_assert(RELAY_PIN != PORTAL_PIN", ino)
        block = ino.split("if (cfg.catchUp) {")[1].split("}")[0]
        self.assertIn("catchUpOnce(local);", block)
        self.assertIn("lastKey = (uint32_t)(local / 60);", block)

    def test_the_new_password_dialog_comes_before_the_reload(self):
        dart = self._read("..", "App", "lib", "admin_screen.dart")
        add = dart.split("Future<void> _add()")[1].split("Future<void> _rotate")[0]
        self.assertLess(add.index("showCredentialsDialog("), add.index("_load()"))
        self.assertIn("navKey.currentContext", add)
        self.assertIn("import 'main.dart' show navKey;", dart)

    def test_the_mqtt_password_is_not_typed_into_the_shell_history(self):
        doc = self._read("..", "docs", "01-Initial-Deployment.md")
        self.assertNotIn("'<BACKEND-MQTT-PASSWORD>' |", doc)
        self.assertIn("read -rsp", doc)

    def test_versions_agree(self):
        v = self._read("..", "VERSION").strip()
        self.assertIn('VERSION = "%s"' % v, self._read("app.py"))
        self.assertIn('#define FW_VERSION "%s"' % v, self._read("..", "Firmware", "garden_valve", "garden_valve.ino"))


class Round27Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_budget_clock_is_saved_regularly(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("BUDGET_SAVE_MS", ino)
        loop = ino.split("void loop()")[1]
        self.assertIn("budgetSave();", loop.split("// 4. Heartbeat")[0])

    def test_late_retry_rules_are_in_the_refresh_code(self):
        src = self._read("app.py")
        self.assertIn("def _late_retry_ok(", src)
        self.assertIn('retried=1', src)
        db_src = self._read("db.py")
        self.assertIn("retried", db_src)
        self.assertIn("ALTER TABLE refresh_tokens ADD COLUMN retried", db_src)

    def test_login_no_longer_shadows_valid_name(self):
        src = self._read("app.py")
        self.assertNotIn("key, valid_name = ", src)

    def test_the_add_system_timeout_hint(self):
        dart = self._read("..", "App", "lib", "admin_screen.dart")
        add = dart.split("Future<void> _add()")[1].split("Future<void> _rotate")[0]
        self.assertIn("e.status == 0", add)
        self.assertIn("Rotate password", add)


class Round28Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_413_answer_has_the_safety_headers(self):
        import asyncio
        sent = []

        async def send(msg):
            sent.append(msg)

        async def inner(scope, receive, send):
            raise AssertionError("must not be reached")

        async def receive():
            return {"type": "http.request", "body": b"x" * 100, "more_body": False}

        wrapped = logic.BodyLimit(inner, limit=10)
        scope = {"type": "http", "headers": [(b"content-length", b"100")]}
        asyncio.run(wrapped(scope, receive, send))
        self.assertEqual(sent[0]["status"], 413)
        headers = dict(sent[0]["headers"])
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.assertEqual(headers[b"x-content-type-options"], b"nosniff")

    def test_the_bridge_disconnects_before_stopping_its_loop(self):
        stop = self._read("app.py").split("    def stop(self):")[1].split("    def connected")[0]
        self.assertLess(stop.index("self.client.disconnect()"), stop.index("self.client.loop_stop()"))

    def test_a_failed_login_leaves_nothing_behind(self):
        dart = self._read("..", "App", "lib", "api.dart")
        login = dart.split("Future<void> login(")[1].split("Future<void> logout")[0]
        self.assertIn("final previousUrl = baseUrl;", login)
        self.assertIn("catch (_)", login)
        self.assertIn("await _clearSession();", login)
        self.assertIn("baseUrl = previousUrl;", login)
        self.assertIn("rethrow;", login)


class Round29Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_flood_brake_cannot_be_held_for_ever(self):
        g = logic.FloodGuard(max_fails=60, window_sec=600, hold_sec=600)
        for i in range(60):
            g.failure(now=1000 + i)
        self.assertGreater(g.active_for(now=1100), 0)
        t = 1100.0
        while t < 1000 + 3 * 3600:                  # one refused attempt every 8 seconds (7.5 a minute) for 3 hours
            g.refused(now=t)
            t += 8
        self.assertEqual(g.active_for(now=1000 + 59 * 60 + 60 * 60), 0)     # long gone
        self.assertEqual(g.active_for(now=1000 + 3601 + 600), 0)

    def test_the_flood_brake_still_extends_inside_the_cap(self):
        g = logic.FloodGuard(max_fails=3, window_sec=600, hold_sec=600)
        for i in range(3):
            g.failure(now=1000 + i)
        for i in range(3):
            g.refused(now=1500 + i)
        self.assertGreater(g.active_for(now=1700), 0)
        for i in range(3):                              # the extension never reaches past the cap
            g.refused(now=1000 + 3500 + i)
        self.assertLessEqual(g.active_for(now=1000 + 3500), 3602 - 3500 + 1)

    def test_a_real_flood_turns_it_on_again_after_the_cap(self):
        g = logic.FloodGuard(max_fails=3, window_sec=600, hold_sec=600, max_total_sec=1200)
        for i in range(3):
            g.failure(now=1000 + i)
        self.assertEqual(g.active_for(now=1000 + 1300), 0)
        results = [g.failure(now=3000 + i) for i in range(3)]
        self.assertTrue(results[-1])
        self.assertGreater(g.active_for(now=3010), 0)

    def test_firmware_changes_are_logged_at_most_hourly_and_reports_are_limited(self):
        src = self._read("app.py")
        self.assertIn("def _audit_firmware(", src)
        self.assertIn("bridge.on_firmware = _audit_firmware", src)
        self.assertIn("self.report_limiter = logic.RateLimiter(", src)
        self.assertIn("if not self.report_limiter.allow(dev):", src)
        ns = {}
        fn = src[src.index("def _audit_firmware("):src.index("bridge.on_firmware = _audit_firmware")]
        lines = []
        import time as _t
        ns.update({"audit": lambda *a, **k: lines.append((a, k)), "time": _t})
        exec("_fw_audited = {}\n" + fn, ns)
        for i in range(2000):
            ns["_audit_firmware"]("g1", "1.0.%d" % i, "1.0.%d" % (i + 1))
        self.assertEqual(len(lines), 1)


class Round30Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_only_the_first_matching_ack_counts(self):
        src = self._read("app.py")
        self.assertIn('if entry["ok"] is not None or ack["cmd"] != entry["action"]:', src)
        self.assertLess(src.index('if entry["ok"] is not None or ack["cmd"]'), src.index("entry.update(ok=ack"))

    def test_token_reuse_removes_the_users_push_tokens(self):
        src = self._read("app.py")
        block = src.split('db.drop_family(con, row["family"] or token_hash)')[1].split("reused = ")[0]
        self.assertIn('db.remove_all_push_tokens(con, row["user_id"])', block)

    def test_docs_do_not_put_passwords_on_a_command_line(self):
        for name in ("01-Initial-Deployment.md", "04-API.md", "08-Test-Checklist.md"):
            text = self._read("..", "docs", name)
            self.assertNotIn('"password":"<password>"}\'', text, name)
            self.assertIn("read -rsp", text, name)


class Round31Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_each_device_id_in_a_user_systems_list_is_length_limited(self):
        src = self._read("app.py")
        self.assertIn("device_ids: list[Annotated[str, Field(max_length=32)]]", src)
        self.assertIn("from typing import Annotated, Literal", src)

    def test_known_limits_section_and_core_pin_are_documented(self):
        doc = self._read("..", "docs", "03-Maintenance.md")
        self.assertIn("\n## Known limits\n", doc)
        self.assertLess(doc.index("\n## Known limits\n"), doc.index("\n## Troubleshooting\n"))
        # the notes that used to be scattered through the update sections live only there now
        self.assertEqual(doc.count("**Known limit (documented, not changed)"), 0)
        self.assertEqual(doc.count("**Known limits (documented, not changed)"), 0)
        self.assertIn("**version 3.1.2**", self._read("..", "docs", "06-USB-Flashing-Guide.md"))

    def test_every_update_section_names_its_own_version_in_the_health_check(self):
        import re
        doc = self._read("..", "docs", "03-Maintenance.md")
        parts = re.split(r"\*\*Updating from (1\.0\.\d+) to (1\.0\.\d+)", doc)
        checked = 0
        for i in range(1, len(parts) - 2, 3):
            target, body = parts[i + 1], parts[i + 2]
            body = body.split("\n\n**Updating from")[0]
            for shown in re.findall(r'"version":"(1\.0\.\d+)"', body):
                self.assertEqual(shown, target, "update to %s shows %s" % (target, shown))
                checked += 1
        self.assertGreater(checked, 5)

    def test_the_update_steps_copy_every_backend_file(self):
        doc = self._read("..", "docs", "03-Maintenance.md")
        section = doc.split("**Updating from 1.0.45 to 1.0.46")[1].split("**Updating from 1.0.44")[0]
        self.assertIn("Get-ChildItem *.py", section)
        self.assertIn("sudo cp ~/noyyal-update/*.py /opt/garden-backend/", section)

    def test_no_stale_current_version_in_the_docs(self):
        v = self._read("..", "VERSION").strip()
        for rel in (("..", "README.md"), ("..", "Firmware", "README.md"), ("README.md",),
                    ("..", "docs", "04-API.md")):
            text = self._read(*rel)
            for m in __import__("re").finditer(r"1\.0\.\d+", text.splitlines()[0]):
                self.assertEqual(m.group(0), v, rel)


class Round32Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_late_retry_has_a_window_and_earns_no_known_address(self):
        src = self._read("app.py")
        self.assertIn("LATE_RETRY_MAX_SEC = 24 * 3600", src)
        helper = src.split("def _late_retry_ok(")[1].split('@app.post("/api/refresh")')[0]
        self.assertIn("now - row[\"rotated_at\"] > LATE_RETRY_MAX_SEC", helper)
        tail = src.split('@app.post("/api/refresh")')[1].split("@app.")[0]
        self.assertIn("if not late:", tail)
        self.assertLess(tail.index("if not late:"), tail.index("note_known_address("))

    def test_a_forwarded_header_without_an_address_gets_a_shared_bucket(self):
        src = self._read("app.py")
        self.assertIn('INVALID_ADDRESS = "invalid-address"', src)
        fn = src.split("def client_ip(request: Request):")[1].split("def no_address_count")[0]
        self.assertIn('"x-forwarded-for" in request.headers', fn)
        self.assertIn("return INVALID_ADDRESS", fn)
        for name in ("def note_known_address(ip):", "def is_known_address(ip):"):
            body = src.split(name)[1].split("\n\n\n")[0]
            self.assertIn("INVALID_ADDRESS", body, name)

    def test_the_client_ip_rule_in_isolation(self):
        # the same logic as client_ip(), run on stand-in requests
        import ipaddress
        src = self._read("app.py")
        fn = src[src.index("def client_ip(request: Request):"):src.index("def no_address_count")]
        ns = {"ipaddress": ipaddress, "Request": object, "INVALID_ADDRESS": "invalid-address"}
        exec(fn, ns)

        class C:
            def __init__(self, host): self.host = host

        class R:
            def __init__(self, host, headers):
                self.client = C(host) if host is not None else None
                self.headers = headers

        f = ns["client_ip"]
        self.assertEqual(f(R("203.0.113.5", {"x-forwarded-for": "203.0.113.5"})), "203.0.113.5")
        self.assertEqual(f(R("2001:db8::1", {"x-forwarded-for": "2001:db8::1"})), "2001:db8::1")
        self.assertIsNone(f(R("127.0.0.1", {})))                                   # the proxy itself, no header
        self.assertIsNone(f(R("127.0.0.1", {"x-forwarded-for": "127.0.0.1"})))     # a loopback claim: no rules
        self.assertEqual(f(R("garbage", {"x-forwarded-for": "garbage"})), "invalid-address")
        self.assertIsNone(f(R("testclient", {})))                                  # no header: as before
        self.assertIsNone(f(R(None, {"x-forwarded-for": "garbage"})))              # no peer at all

    def test_the_firmware_refuses_a_ceiling_that_does_not_fit_16_bits(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("static_assert(HARD_CEILING_SEC <= 65535UL,", ino)
        self.assertIn("uint16_t dur", ino)

    def test_the_second_spoof_check_and_the_passphrase_are_documented(self):
        self.assertIn("X-Forwarded-For: garbage", self._read("..", "docs", "01-Initial-Deployment.md"))
        self.assertIn("genrsa -aes256", self._read("..", "docs", "07-Keys-and-Secrets.md"))

    def test_floating_input_wording_is_exact(self):
        doc = self._read("..", "docs", "03-Maintenance.md")
        self.assertNotIn("left floating in this build", doc)
        self.assertIn("With `RELAY_FLOAT_OFF 1` (the example config uses `0`)", doc)


class Round33Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_a_system_being_deleted_is_not_healed(self):
        src = self._read("app.py")
        self.assertIn("self.retiring = set()", src)
        heal = src.split("def _heal_config_version(dev, state):")[1].split("try:")[0]
        self.assertIn("if dev in bridge.retiring:", heal)
        retire = src.split("def retire_device(self, row):")[1].split("def clear_device")[0]
        self.assertLess(retire.index("self.retiring.add(dev)"), retire.index("self.client.publish("))
        delete = src.split("def delete_device(")[1].split('@app.post("/api/devices/{dev_id}/valve")')[0]
        self.assertGreaterEqual(delete.count("bridge.retiring.discard(dev_id)"), 2)     # on failure and at the end

    def test_the_firmware_save_is_checked_and_retried(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("bool saveConfig() {", ino)
        self.assertIn("bool saveSettings() {", ino)
        self.assertIn('d["cfgVer"]       = cfgSavedVer;', ino)
        self.assertIn("cfgSavedVer = cfg.ver;", ino)
        self.assertIn("if (cfgSavePending && saveConfig()) publishState();", ino)
        self.assertIn("readJsonFileOrBak(\"/config.json\", d)", ino)
        self.assertIn("readJsonFileOrBak(\"/settings.json\", d)", ino)
        write = ino.split("bool writeJsonFile(")[1].split("bool saveSettings()")[0]
        self.assertIn("n != measureJson(d)", write)
        self.assertIn("LittleFS.rename(path, bak)", write)
        self.assertIn("LittleFS.rename(bak, path)", write)
        # the old file is never deleted before the new one is in place
        self.assertNotIn("LittleFS.remove(path)", write)

    def test_firmware_braces_and_parentheses_balance(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        import re
        code = re.sub(r"//[^\n]*", "", ino)
        code = re.sub(r'"(?:\\.|[^"\\])*"', '""', code)
        code = re.sub(r"'(?:\\.|[^'\\])'", "''", code)
        for a, b in ("{}", "()", "[]"):
            self.assertEqual(code.count(a), code.count(b), a + b)

    def test_manage_hint_has_no_fixed_user_name(self):
        self.assertNotIn("youruser", self._read("manage.py"))
        self.assertNotIn("youruser", self._read("..", "docs", "05-OTA-Guide.md"))

    def test_login_examples_build_json_safely(self):
        for name in ("01-Initial-Deployment.md", "04-API.md", "08-Test-Checklist.md"):
            text = self._read("..", "docs", name)
            self.assertNotIn("printf '{\"username\"", text, name)
            self.assertIn("json.dumps", text, name)
        self.assertNotIn("never been run", self._read("..", "docs", "01-Initial-Deployment.md"))
        self.assertNotIn("written without being able to run", self._read("..", "docs", "01-Initial-Deployment.md"))

    def test_backup_cleanup_and_new_checks_are_documented(self):
        self.assertIn("-name 'backup-*.db' -mtime +30 -delete", self._read("..", "docs", "03-Maintenance.md"))
        checks = self._read("..", "docs", "08-Test-Checklist.md")
        self.assertIn("A saved setting survives a power cut", checks)
        self.assertIn("Deleting an online system wipes its schedules", checks)


class Round34Tests(unittest.TestCase):
    def test_a_crossed_second_start_is_shown_as_confirmed(self):
        e = {"id": "a", "action": "on", "sent_at": 100.0, "ok": False, "reason": "already_on"}
        v = logic.command_view(e, 101.0)
        self.assertEqual(v["status"], "noop")
        self.assertIn("not needed", v["message"])

    def test_other_refusals_stay_refusals(self):
        for reason in ("expired", "daily_limit", "valve_on", "bad"):
            e = {"id": "a", "action": "on", "sent_at": 100.0, "ok": False, "reason": reason}
            self.assertEqual(logic.command_view(e, 101.0)["status"], "rejected")

    def test_valve_audit_cap_source_and_limit(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("_valve_audit_allowed(dev_id, body.action)", src)
        self.assertIn("VALVE_AUDIT_PER_HOUR = 60", src)

    def test_fake_bridge_has_a_real_retiring_set(self):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_api.py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("b.retiring = set()", src)


class Round35Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_docs_limits_match_the_code(self):
        doc = self._read("..", "docs", "04-API.md")
        self.assertIn(f"`max_run_sec` 10 to {logic.HARD_CEILING_SEC}", doc)
        self.assertIn(f"`max_daily_sec` 60 to {logic.MAX_MAX_DAILY_SEC}", doc)

    def test_suppressed_valve_lines_are_described_in_words(self):
        row = {"id": 1, "ts": 1000, "actor": "system", "action": "valve_log_suppressed",
               "device_id": "g1", "device_name": "Lawn", "command_id": None, "result": None,
               "detail": {"op": "off", "count": 7}}
        text = logic.audit_line(row, 1001)["text"]
        self.assertIn("7", text)
        self.assertIn("Stop", text)

    def test_noop_is_in_the_api_docs(self):
        self.assertIn("`noop`", self._read("..", "docs", "04-API.md"))


class Round36Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_command_expiry_is_balanced_against_the_firmware_window(self):
        self.assertEqual(logic.CMD_TTL_SEC, 60)
        self.assertLessEqual(logic.CMD_TTL_SEC, 120)

    def test_drop_family_ignores_an_empty_family(self):
        import tempfile, os
        import db
        with tempfile.TemporaryDirectory() as d:
            db.DB_PATH = os.path.join(d, "t.db")
            db.init()
            with db.connect() as con:
                con.execute("INSERT INTO users(username, pw_hash, is_admin, created_at) VALUES ('u','x',0,0)")
                uid = con.execute("SELECT id FROM users").fetchone()[0]
                con.execute("INSERT INTO refresh_tokens(token_hash, user_id, expires_at, family, session_start) "
                            "VALUES ('h', ?, 9999999999, '', 0)", (uid,))
                self.assertEqual(db.drop_family(con, ""), 0)
                self.assertEqual(db.drop_family(con, None), 0)
                self.assertEqual(con.execute("SELECT COUNT(*) FROM refresh_tokens").fetchone()[0], 1)

    def test_source_guards(self):
        src = self._read("app.py")
        self.assertIn('db.drop_family(con, row["family"] or token_hash)', src)
        self.assertIn("not valve_open_now and time.monotonic() - last[0] < STOP_COALESCE_SEC", src)
        self.assertIn("Clock difference of", src)

    def test_docs_describe_the_address_block_and_the_pubkey(self):
        self.assertIn("also for every action that asks for the admin's own password",
                      self._read("..", "docs", "04-API.md"))
        self.assertIn("GARDEN_SIGN_PUBKEY", self._read("..", "docs", "01-Initial-Deployment.md"))
        self.assertNotIn("-P <the backend MQTT password>", self._read("..", "docs", "08-Test-Checklist.md"))


class Round37Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_ota_expiry_equals_the_command_expiry(self):
        import flash
        self.assertEqual(flash.OTA_CMD_TTL_SEC, logic.CMD_TTL_SEC)

    def test_a_schedule_must_run_at_least_as_long_as_a_manual_start(self):
        sched = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 9}]
        with self.assertRaises(ValueError):
            logic.validate_config(900, 330, sched, 10800)
        sched[0]["dur"] = logic.MIN_MAX_RUN_SEC
        logic.validate_config(900, 330, sched, 10800)

    def test_sign_in_and_password_change_are_guarded_against_a_reset(self):
        src = self._read("app.py")
        self.assertIn("now_row[\"pw_hash\"] != seen_hash", src)
        self.assertIn("WHERE id=? AND pw_hash=?", src)
        self.assertIn('con.execute("BEGIN IMMEDIATE")\n        now = time.time()', src)

    def test_firmware_refuses_filesystem_uploads_and_the_app_guards_the_refresh(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("ArduinoOTA.getCommand() != U_FLASH", ino)
        api = self._read("..", "App", "lib", "api.dart")
        self.assertIn("if (_refresh != token) return _refresh != null;", api)
        self.assertIn("deleteToken()", self._read("..", "App", "lib", "push.dart"))

    def test_the_old_thirty_second_wording_is_gone(self):
        self.assertNotIn("for command expiry (30 s)", self._read("..", "docs", "03-Maintenance.md"))


class Round38Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_a_schedule_under_ten_seconds_is_named(self):
        sched = [{"en": True, "days": 127, "h": 6, "m": 0, "dur": 9}]
        with self.assertRaises(ValueError) as cm:
            logic.validate_config(900, 330, sched, 10800)
        self.assertIn("chedule", str(cm.exception))

    def test_source_guards_1_0_51(self):
        src = self._read("app.py")
        self.assertIn("dur: int = Field(ge=1, le=logic.HARD_CEILING_SEC)", src)
        self.assertIn('raise HTTPException(409, "This system is being removed")', src)
        self.assertIn('logic.next_config_version(row["cfg_ver"], time.time())', src)
        self.assertIn("valve_open_now = really_online and", src)
        a = src.index("def delete_device")
        body = src[a:a + 700]
        self.assertLess(body.index("confirm_admin("), body.rindex("row = get_device(user, dev_id)"))

    def test_app_and_firmware_1_0_51(self):
        api = self._read("..", "App", "lib", "api.dart")
        self.assertIn("pendingLogout", api)
        self.assertIn("e.status == 0 || e.status == 429 || e.status >= 500", api)
        self.assertIn("sec < 10", self._read("..", "App", "lib", "schedule_editor.dart"))
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        a = ino.index("ArduinoOTA.getCommand() != U_FLASH")
        self.assertLess(ino.index('closeValve("ota")', a), ino.index("ESP.restart()", a))


class Round39Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_flash_runner_ignores_the_current_folder(self):
        import flash
        cmd = flash.build_command("python3", "/x/espota.py", "10.0.0.5", "/x/fw.bin")
        self.assertEqual(cmd[1:3], ["-I", "-c"])

    def test_firmware_rtc_layout_and_stop(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("const uint32_t RTC_BLOCK = 32;", ino)
        self.assertIn("const uint32_t WIFI_RETRY_BLOCK = 127;", ino)
        a = ino.index("static int8_t   waitIdx = -1;")
        self.assertLess(a, ino.index("void handleCmd(JsonDocument &d) {"))
        off = ino.index('} else if (!strcmp(c, "off")) {')
        self.assertIn("waitIdx = -1;", ino[off:off + 300])
        self.assertEqual(ino.count("static int8_t   waitIdx"), 1)

    def test_queued_sign_out_survives_a_busy_or_down_server(self):
        api = self._read("..", "App", "lib", "api.dart")
        self.assertIn("e.status == 0 || e.status == 429 || e.status >= 500", api)
        self.assertIn("SingleChildScrollView(child: Column(", self._read("..", "App", "lib", "device_screen.dart"))

    def test_broker_helper_keeps_passwords_off_command_lines(self):
        sh = self._read("deploy", "garden-broker-user")
        self.assertNotIn("mosquitto_passwd -b", sh.replace("older builds do not", "").split("set_password()")[1].split("\n}\n")[0])
        self.assertIn("mosquitto_passwd -U", sh)


class Round40Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_refresh_limit_comes_after_the_reuse_check(self):
        src = self._read("app.py")
        a = src.index("def refresh(")
        body = src[a:a + 6000]
        self.assertLess(body.index("_late_retry_ok("), body.index("refresh_limiter.allow("))

    def test_valve_log_line_is_written_after_the_command_is_sent(self):
        src = self._read("app.py")
        a = src.index("def valve(")
        body = src[a:]
        self.assertLess(body.index("bridge.send_command(dev_id, payload)"), body.index('audit(user["username"], "valve_command"'))

    def test_rotate_rechecks_the_system(self):
        src = self._read("app.py")
        a = src.index("def rotate_password(")
        body = src[a:a + 700]
        self.assertGreater(body.count("get_device(user, dev_id)"), 1)
        self.assertIn("bridge.retiring", body)

    def test_waiting_schedule_is_compared_with_a_copy(self):
        ino = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("static Schedule waited;", ino)
        self.assertIn("waited = s;", ino)
        self.assertIn("n.anchor == waited.anchor && n.dur == waited.dur", ino)

    def test_broker_helper_stops_on_a_read_error(self):
        sh = self._read("deploy", "garden-broker-user")
        self.assertIn('if [ "$rc" -gt 1 ]', sh)
        self.assertNotIn('|| true; cat "$t"', sh)

    def test_class_names_are_unique(self):
        import re
        names = re.findall(r"^class (\w+)\(", self._read("test_logic.py"), re.M)
        self.assertEqual(len(names), len(set(names)))


class Round41Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_updates_never_go_through_tmp(self):
        doc = self._read("..", "docs", "03-Maintenance.md")
        self.assertNotIn("sudo cp /tmp/", doc)
        self.assertNotIn("sudo cp -r /tmp/", doc)
        self.assertNotIn(":/tmp/", doc)
        self.assertNotIn("sudo install -m 755 /tmp/", doc)
        self.assertNotIn("/tmp/<file>.bin", doc)

    def test_tests_on_the_server_run_as_the_service_account(self):
        for name in ("03-Maintenance.md", "01-Initial-Deployment.md"):
            doc = self._read("..", "docs", name)
            self.assertNotIn("sudo ./venv/bin/python -m unittest", doc)
            self.assertIn("sudo -u garden ./venv/bin/python -B -m unittest", doc)

    def test_every_scp_has_a_private_folder_before_it(self):
        lines = self._read("..", "docs", "03-Maintenance.md").split("\n")
        for i, l in enumerate(lines):
            if l.strip().startswith("scp ") and ":noyyal-update/" in l:
                prev = lines[i - 1] if i else ""
                self.assertIn("mkdir -m 700 noyyal-update", prev + (lines[i - 2] if i > 1 else ""))

    def test_valve_source_guards_1_0_54(self):
        src = self._read("app.py")
        a = src.index("def valve(")
        body = src[a:a + 4500]
        self.assertIn("bridge.retiring", body[:900])
        self.assertIn('really_online = logic.build_status(', body)
        self.assertNotIn("bool(_on)", body)

    def test_gitignore_and_readme_and_app(self):
        self.assertIn("*-firebase-adminsdk-*.json", self._read("..", ".gitignore"))
        self.assertIn("expiry (60 s)", self._read("..", "README.md"))
        push = self._read("..", "App", "lib", "push.dart")
        self.assertLess(push.index("_msgSub ??="), push.index("await fm.getToken()"))
        api = self._read("..", "App", "lib", "api.dart")
        self.assertIn("if (_authChanging) return false;", api)


if __name__ == "__main__":
    unittest.main()


class Round42Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def _bridge(self):
        import app
        b = app.Bridge.__new__(app.Bridge)
        return app, b

    def test_live_report_dated_by_server_clock(self):
        src = self._read("app.py")
        i = src.index("if not msg.retain:\n                # A live report is dated")
        j = src.index("self.states[dev] = (state, reported)")
        block = src[i:j]
        self.assertIn("reported = now", block)
        self.assertLess(block.index("reported = now"), block.index("reported = ts"))

    def test_unknown_tokens_skip_write_lock(self):
        src = self._read("app.py")
        r = src[src.index("def refresh("):src.index("def logout(")]
        self.assertLess(r.index("SELECT 1 FROM refresh_tokens"), r.index("BEGIN IMMEDIATE"))
        lo = src[src.index("def logout("):src.index("# ----------------------------------------------------------------- devices")]
        self.assertLess(lo.index("if row is None"), lo.index("DELETE FROM refresh_tokens"))

    def test_signin_and_password_limits_exist(self):
        src = self._read("app.py")
        self.assertIn("signin_limiter = logic.RateLimiter(max_events=20, window_sec=3600", src)
        self.assertIn("pwchange_limiter = logic.RateLimiter(max_events=5, window_sec=3600", src)
        self.assertIn("signin_limiter.allow(", src)
        self.assertIn("pwchange_limiter.allow(", src)

    def test_app_signs_out_on_server_first(self):
        src = self._read("..", "App", "lib", "home_screen.dart")
        i = src.index("Future<void> _signOut()")
        body = src[i:i + 700]
        self.assertLess(body.index("Api.instance.logout"), body.index("Push.unregister"))

    def test_readme_stop_wording(self):
        self.assertIn("only while the valve is reported closed", self._read("..", "README.md"))

    def test_skips_state_and_audit_line(self):
        s = logic.sanitize_state({"valve": "off", "skips": 3, "skipWhy": "busy"})
        self.assertEqual((s["skips"], s["skipWhy"]), (3, "busy"))
        self.assertIsNone(logic.sanitize_state({"valve": "off", "skips": -1}))
        import db
        self.assertIn("schedule_skipped", db.ROUTINE_ACTIONS)
        line = logic.audit_line({"id": 1, "ts": 0, "action": "schedule_skipped", "actor": "controller", "detail": {"count": 2, "why": "busy"}}, 0)
        self.assertIn("2 scheduled run", str(line))

    def test_firmware_reports_skips(self):
        fw = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn('d["skips"]', fw)
        self.assertIn('noteSkip("busy")', fw)
        self.assertNotIn("Catch-up skipped (daily limit)", fw)


class Round43Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_every_limiter_is_reset_in_api_test_setup(self):
        import re
        app_src, api_tests = self._read("app.py"), self._read("test_api.py")
        names = set(re.findall(r"^(\w+_limiter) = logic\.RateLimiter\(", app_src, re.M))
        self.assertIn("signin_limiter", names)
        setup = api_tests[api_tests.index("def setUp(self):"):api_tests.index("def tearDown")]
        for n in names:
            if n in ("event_limiter",):         # not per-user state the API tests touch
                continue
            self.assertIn("appmod.%s = " % n, setup, n + " is not reset in test_api.setUp")

    def test_password_limiter_counts_after_policy(self):
        src = self._read("app.py")
        f = src[src.index("def change_my_password("):src.index("def name_for_log(")]
        self.assertLess(f.index("policy(body.new_password"), f.index("pwchange_limiter.allow("))
        self.assertLess(f.index("pwchange_limiter.allow("), f.index("hash_password(body.new_password)"))

    def test_helper_del_is_repeatable(self):
        self.assertIn('grep -q "^${id}:" "$PASSWD_FILE"', self._read("deploy", "garden-broker-user"))

    def test_config_options_are_documented_in_device_config(self):
        for name in ("03-Maintenance.md", "06-USB-Flashing-Guide.md"):
            doc = self._read("..", "docs", name)
            self.assertNotIn("In `garden_valve.ino` change `#define USE_SERVER_NTP", doc)
            self.assertNotIn("raise it in the sketch", doc)
            self.assertNotIn("pin and level in the sketch", doc)

    def test_app_counts_requests_in_flight(self):
        src = self._read("..", "App", "lib", "device_screen.dart")
        self.assertIn("_inFlight", src)
        self.assertNotIn("_busy = false", src)
        self.assertNotIn("_busy = true", src)

    def test_firmware_saves_setup_values_before_failed_restart(self):
        fw = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        a = fw.index("if (shouldSaveSettings || changed) saveSettings();")
        b = fw.index('Serial.println("Wi-Fi/portal failed, restarting");')
        self.assertLess(a, b)


class Round44Tests(unittest.TestCase):
    def _read(self, *parts):
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
        if not os.path.exists(path):
            self.skipTest("not here: " + path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_refresh_fails_closed_on_a_flood(self):
        src = self._read("app.py")
        r = src[src.index("def refresh("):src.index("def logout(")]
        self.assertLess(r.index("chain_limiter.allow("), r.index("db.flooded_family("))
        self.assertLess(r.index("db.flooded_family("), r.index("issue_tokens("))
        self.assertIn('audit(flood_user, "token_chain_flood")', r)

    def test_brake_refusals_do_not_count_toward_the_block(self):
        src = self._read("app.py")
        i = src.index("if name_fails.is_full(key) and not is_known_address(ip):")
        branch = src[i:src.index("wait = throttle.begin(lock_key)", i)]
        self.assertIn("ip_ok(ipk)", branch)
        self.assertNotIn("ip_failed(", branch)

    def test_skips_are_flushed_hourly(self):
        src = self._read("app.py")
        self.assertIn("def _flush_skips():", src)
        p = src[src.index("def _purge_audit():"):]
        self.assertLess(p.index("_flush_skips()"), p.index("db.connect()"))

    def test_firmware_waits_for_broker_config(self):
        fw = self._read("..", "Firmware", "garden_valve", "garden_valve.ino")
        self.assertIn("cfgFromBroker = true;", fw)
        i = fw.index("void checkSchedules()")
        body = fw[i:fw.index("if (!catchUpDone) {", i)]
        self.assertIn("!cfgFromBroker && millis() - clockSince < CONFIG_WAIT_MS", body)
        self.assertLess(fw.index("bool cfgFromBroker"), fw.index("void handleConfig("))

    def test_audit_line_for_flood(self):
        line = logic.audit_line({"id": 1, "ts": 0, "actor": "bob", "action": "token_chain_flood"}, 0)
        self.assertEqual(line["kind"], "security")
