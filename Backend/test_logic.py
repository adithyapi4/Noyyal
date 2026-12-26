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
        p = logic.device_config_payload(3, 900, 330, [sched()])
        self.assertEqual(set(p), {"ver", "maxRunSec", "tzMin", "catchUp", "schedules"})
        self.assertEqual(set(p["schedules"][0]), {"en", "days", "h", "m", "dur"})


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


class Throttle(unittest.TestCase):
    def test_locks_after_five_failures_then_recovers(self):
        t = logic.LoginThrottle(max_fails=5, window_sec=900, lock_sec=900)
        for i in range(4):
            t.fail("alice", now=1000 + i)
            self.assertEqual(t.blocked("alice", now=1005), 0)
        t.fail("alice", now=1004)
        self.assertGreater(t.blocked("alice", now=1010), 0)
        self.assertEqual(t.blocked("alice", now=1004 + 901), 0)
        self.assertEqual(t.blocked("bob", now=1010), 0)

    def test_success_clears(self):
        t = logic.LoginThrottle()
        for _ in range(4):
            t.fail("alice")
        t.success("alice")
        t.fail("alice")
        self.assertEqual(t.blocked("alice"), 0)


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


if __name__ == "__main__":
    unittest.main()
