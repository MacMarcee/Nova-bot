import datetime as dt
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routines as R  # noqa: E402
from tools import Memory, Tools  # noqa: E402

MON_8 = dt.datetime(2026, 11, 30, 8, 0)  # a Monday


class ParseTests(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(R.describe(R.parse_schedule(text)), expected, text)

    def test_english(self):
        self.check("every monday 8:00", "Every Monday at 08:00")
        self.check("every Monday at 8", "Every Monday at 08:00")
        self.check("mondays and fridays at 7:30pm", "Every Monday, Friday at 19:30")
        self.check("every day 7:30", "Every day at 07:30")
        self.check("daily at 9am", "Every day at 09:00")
        self.check("weekdays 16:00", "Weekdays at 16:00")
        self.check("on weekends at 10", "Weekends at 10:00")
        self.check("every morning", "Every day at 08:00")
        self.check("every 30 minutes", "Every 30 minutes")
        self.check("every 2 hours", "Every 2 hours")
        self.check("hourly", "Every hour")
        self.check("at startup", "When Nova starts")
        self.check("manual", "When you click it")
        self.check("", "When you click it")

    def test_hungarian(self):
        self.check("minden hétfőn reggel 8-kor", "Every Monday at 08:00")
        self.check("hétköznap 16:30", "Weekdays at 16:30")
        self.check("minden nap este 9-kor", "Every day at 21:00")
        self.check("csütörtökön délután 3 órakor", "Every Thursday at 15:00")
        self.check("óránként", "Every hour")
        self.check("indításkor", "When Nova starts")
        self.check("csak ha gombra kattintok", "When you click it")

    def test_tricky(self):
        with self.assertRaises(ValueError):
            R.parse_schedule("every month")  # 'mon' is not Monday here
        with self.assertRaises(ValueError):
            R.parse_schedule("every 2 minutes")  # too often
        with self.assertRaises(ValueError):
            R.parse_schedule("every monday 25:00")


class DueTests(unittest.TestCase):
    def routine(self, when, created, last=None, enabled=True):
        return {"schedule": R.parse_schedule(when), "created": created.isoformat(), "enabled": enabled,
                "last_run": last.isoformat() if last else None}

    def test_weekly(self):
        r = self.routine("every monday 8:00", MON_8 - dt.timedelta(days=2))
        self.assertFalse(R.is_due(r, MON_8 - dt.timedelta(minutes=1)))
        self.assertTrue(R.is_due(r, MON_8 + dt.timedelta(seconds=30)))
        r["last_run"] = (MON_8 + dt.timedelta(seconds=30)).isoformat()
        self.assertFalse(R.is_due(r, MON_8 + dt.timedelta(minutes=5)))  # once per slot
        self.assertTrue(R.is_due(r, MON_8 + dt.timedelta(days=7, minutes=1)))

    def test_not_for_slots_before_it_existed(self):
        r = self.routine("every monday 8:00", MON_8 + dt.timedelta(hours=1))  # made Monday 9:00
        self.assertFalse(R.is_due(r, MON_8 + dt.timedelta(hours=2)))

    def test_catch_up_after_pc_was_off(self):
        r = self.routine("every monday 8:00", MON_8 - dt.timedelta(days=3))
        self.assertTrue(R.is_due(r, MON_8 + dt.timedelta(hours=5)))  # turned on at 13:00: run it
        self.assertFalse(R.is_due(r, MON_8 + dt.timedelta(days=2)))  # two days late: skip

    def test_interval_startup_paused(self):
        r = self.routine("every 30 minutes", MON_8, last=MON_8)
        self.assertFalse(R.is_due(r, MON_8 + dt.timedelta(minutes=29)))
        self.assertTrue(R.is_due(r, MON_8 + dt.timedelta(minutes=30)))
        s = self.routine("at startup", MON_8)
        self.assertTrue(R.is_due(s, MON_8, starting=True))
        self.assertFalse(R.is_due(s, MON_8))
        self.assertFalse(R.is_due(self.routine("every monday 8:00", MON_8 - dt.timedelta(days=1), enabled=False),
                                  MON_8 + dt.timedelta(minutes=1)))
        self.assertFalse(R.is_due(self.routine("manual", MON_8), MON_8 + dt.timedelta(days=9)))

    def test_next_run(self):
        s = R.parse_schedule("every monday 8:00")
        self.assertEqual(R.next_run(s, None, MON_8 + dt.timedelta(minutes=1)), MON_8 + dt.timedelta(days=7))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ran = []
        self.rt = R.Routines(os.path.join(self.dir, "r.json"), lambda r, by: self.ran.append((r["name"], by)))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_create_find_persist(self):
        self.rt.create("Monday plan", "Check the weather", "every monday 8:00")
        with self.assertRaises(ValueError):
            self.rt.create("monday plan", "x", "manual")  # same name
        self.assertEqual(self.rt.find("monday")["name"], "Monday plan")
        again = R.Routines(os.path.join(self.dir, "r.json"), lambda r, by: None)
        self.assertEqual(again.items[0]["task"], "Check the weather")

    def test_scheduler_runs_once(self):
        r = self.rt.create("Plan", "x", "every monday 8:00")
        r["created"] = (MON_8 - dt.timedelta(days=1)).isoformat()
        self.rt.check(MON_8 + dt.timedelta(seconds=10))
        self.rt.check(MON_8 + dt.timedelta(seconds=30))
        self.assertEqual(self.ran, [("Plan", "schedule")])

    def test_pause_and_change(self):
        self.rt.create("Plan", "x", "every monday 8:00")
        self.rt.update("Plan", enabled=False)
        self.assertFalse(self.rt.find("Plan")["enabled"])
        self.rt.update("Plan", when="every day 7:00", task="y")
        self.assertEqual(R.describe(self.rt.find("Plan")["schedule"]), "Every day at 07:00")

    def test_tools(self):
        tools = Tools(None, Memory(os.path.join(self.dir, "m.json")))
        self.rt.register(tools, lambda a: "")
        ok = lambda n, a: True  # noqa: E731
        self.assertIn("Every Monday at 08:00", tools.call("create_routine",
                      {"name": "Plan", "task": "x", "when": "every monday 8"}, ok))
        self.assertTrue(tools.call("create_routine", {"name": "Bad", "task": "x", "when": "every month"},
                                   ok).startswith("ERROR"))
        self.assertIn("Plan (Every Monday at 08:00", tools.call("list_routines", {}))
        self.assertIn("Started", tools.call("run_routine", {"name": "plan"}))
        self.assertEqual(self.ran, [("Plan", "you asked")])
        self.assertIn("paused", tools.call("change_routine", {"name": "Plan", "enabled": False}, ok))
        self.assertIn("Deleted", tools.call("delete_routine", {"name": "Plan"}, ok))
        self.assertTrue(tools.needs_allow("create_routine"))


if __name__ == "__main__":
    unittest.main()
