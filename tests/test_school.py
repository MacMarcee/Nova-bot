"""MacKur's school routines in Nova, with a fake KRÉTA and Moodle (offline)."""
import datetime as dt
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest  # noqa: E402
import phone  # noqa: E402
import routines as R  # noqa: E402
import school  # noqa: E402
import secretstore  # noqa: E402
import watch  # noqa: E402
from settings import Settings  # noqa: E402
from tools import Memory, Tools  # noqa: E402

TOMORROW = dt.date.today() + dt.timedelta(days=1)


def lesson(num, start, end, subject, room="101", teacher="Kiss Anna", sub="", cancelled=False, test=False,
           day=TOMORROW, uid=None):
    return {"uid": uid or f"u{day}{num}", "date": day.isoformat(), "num": num, "start": start, "end": end,
            "subject": subject, "room": room, "teacher": teacher, "substitute": sub, "cancelled": cancelled,
            "test": test}


class SchoolBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = [mock.patch.object(watch, "SNAP", Path(self.dir) / "snap.json"),
                  mock.patch.object(digest, "SEEN", Path(self.dir) / "seen.json"),
                  mock.patch.object(secretstore, "DIR", os.path.join(self.dir, "secrets"))]
        for p in self.p:
            p.start()

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.dir, ignore_errors=True)


class DigestTests(SchoolBase):
    def run_digest(self, lessons, homework=(), deadlines=(), topics=None):
        with mock.patch.object(digest.kreta, "lessons", return_value=list(lessons)), \
                mock.patch.object(digest.kreta, "test_topics", return_value=topics or {}), \
                mock.patch.object(digest.kreta, "homework_items", return_value=list(homework)), \
                mock.patch.object(digest.moodle, "status", return_value={"connected": True}), \
                mock.patch.object(digest.moodle, "deadline_items", return_value=list(deadlines)):
            return school._timetable_digest()

    def test_same_format_as_mackur(self):
        text = self.run_digest(
            [lesson(4, "10:20", "11:05", "Német nyelv", room="035", teacher="Lucskai Ariella", test=True),
             lesson(7, "13:25", "14:10", "Angol nyelv", room="225", sub="Vitárius Balázs"),
             lesson(2, "08:55", "09:40", "Matematika")],
            deadlines=[{"when": dt.datetime(2026, 11, 16, 23, 59), "name": "1. projektfeladat esedékes",
                        "course": "11 IKT projektmunka II. IRAÜ1"}])
        self.assertIn("Lesson 4 (10:20-11:05): 🔴 Announced test in Német nyelv (room: 035, teacher: Lucskai Ariella).", text)
        self.assertIn("Lesson 7 (13:25-14:10): 🔵 Substitute teacher Vitárius Balázs is teaching Angol nyelv (room: 225).", text)
        self.assertNotIn("Matematika", text)  # nothing special about it
        self.assertIn("No homework is listed in KRÉTA.", text)
        self.assertIn("2026-11-16 23:59: 1. projektfeladat esedékes [11 IKT projektmunka II. IRAÜ1].", text)

    def test_each_thing_reported_only_once(self):
        ls = [lesson(4, "10:20", "11:05", "Német nyelv", test=True)]
        self.assertIsNotNone(self.run_digest(ls))
        self.assertIsNone(self.run_digest(ls))  # nothing new: the routine stays quiet


class WatchTests(SchoolBase):
    def check(self, lessons, now):
        with mock.patch.object(watch.kreta, "lessons", return_value=list(lessons)):
            return watch.check(now=now)

    def test_detects_changes_like_mackur(self):
        now = dt.datetime.combine(dt.date.today(), dt.time(7, 0))
        base = [lesson(1, "08:00", "08:45", "Fizika"), lesson(2, "08:55", "09:40", "Kémia"),
                lesson(3, "09:50", "10:35", "Töri")]
        self.assertEqual(self.check(base, now)[0], [])  # first check = baseline, no alerts
        new = [lesson(1, "08:00", "08:45", "Fizika", cancelled=True),
               lesson(2, "08:55", "09:40", "Kémia", room="210", sub="Nagy Béla", test=True)]
        changes, keys = self.check(new, now)
        text = "\n".join(changes)
        self.assertIn("CANCELLED", text)
        self.assertIn("substitute teacher (helyettes): **Nagy Béla**", text)
        self.assertIn("room changed: 101 → **210**", text)
        self.assertIn("new announced test", text)
        self.assertIn("Töri — removed from the timetable", text)
        self.assertTrue(keys)

    def test_report_marks_seen_so_digest_does_not_repeat(self):
        now = dt.datetime.combine(dt.date.today(), dt.time(7, 0))
        with mock.patch.object(watch.kreta, "lessons", return_value=[lesson(2, "08:55", "09:40", "Kémia")]):
            self.assertIsNone(watch.report())  # baseline
        with mock.patch.object(watch.kreta, "lessons",
                               return_value=[lesson(2, "08:55", "09:40", "Kémia", test=True)]), \
                mock.patch.object(watch, "datetime") as fake:
            fake.now.return_value = now
            text = watch.report()
        self.assertIn("Timetable change in KRÉTA", text)
        self.assertTrue(any(k.endswith("|test") for k in digest._seen()))

    def test_past_lessons_ignored(self):
        later = dt.datetime.combine(TOMORROW, dt.time(12, 0))
        self.check([lesson(1, "08:00", "08:45", "Fizika")], later - dt.timedelta(days=1))
        changes, _ = self.check([lesson(1, "08:00", "08:45", "Fizika", cancelled=True)], later)
        self.assertEqual(changes, [])  # it already happened


class SeedAndAccountTests(SchoolBase):
    def test_seeds_mackur_routines_once(self):
        rt = R.Routines(os.path.join(self.dir, "r.json"), lambda r, by: None)
        st = Settings(os.path.join(self.dir, "s.json"), {})
        school.seed(rt, st)
        names = {r["name"]: r for r in rt.public()}
        self.assertEqual(names["Timetable changes"]["when"], "Every 30 minutes")
        self.assertEqual(names["Tomorrow's changes/exams"]["when"], "Every day at 18:00")
        self.assertEqual(names["Evening deadline check"]["when"], "Every day at 18:00")
        self.assertEqual(names["Timetable changes"]["builtin"], "timetable_watch")
        self.assertTrue(names["Timetable changes"]["phone"])
        self.assertEqual(names["Learn from reels"]["when"], "Every Sunday at 18:00")
        rt.delete("Evening deadline check")
        school.seed(rt, st)  # deleted stays deleted
        self.assertEqual(len(rt.items), 8)  # + briefing, test reminder, YouTube, reminders, new email
        self.assertTrue(names["Morning briefing"]["speak"])

    def test_missing_accounts(self):
        self.assertEqual(school.missing(["kreta", "moodle"]), ["kreta", "moodle"])
        self.assertEqual(school.missing([]), [])

    def test_tools_say_error_when_not_connected(self):
        tools = Tools(None, Memory(os.path.join(self.dir, "m.json")))
        school.register(tools)
        self.assertTrue(tools.call("kreta_timetable", {}).startswith("ERROR"))
        self.assertTrue(tools.call("moodle_deadlines", {}).startswith("ERROR"))
        self.assertTrue(tools.call("send_to_phone", {"message": "hi"}).startswith("ERROR"))
        self.assertIn("Settings > Accounts", school.prompt())

    def test_secrets_encrypted_roundtrip(self):
        secretstore.save("x", {"token": "abc123"})
        raw = open(os.path.join(self.dir, "secrets", "x.bin"), "rb").read()
        self.assertNotIn(b"abc123", raw)  # not readable as plain text
        self.assertEqual(secretstore.load("x"), {"token": "abc123"})
        secretstore.delete("x")
        self.assertIsNone(secretstore.load("x"))

    def test_phone_rejects_bad_link(self):
        with self.assertRaises(phone.PhoneError):
            phone.connect("https://evil.example/api/webhooks/1/x")


if __name__ == "__main__":
    unittest.main()
