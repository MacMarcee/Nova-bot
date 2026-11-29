"""Homework tracker, quizzes, morning briefing, test reminders, rule review, phone trust,
long-term memory recall and the Claude helper (all offline, with fakes)."""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_helper  # noqa: E402
import control  # noqa: E402
import kreta  # noqa: E402
import moodle  # noqa: E402
import secretstore  # noqa: E402
import study  # noqa: E402
from tools import Memory, Tools  # noqa: E402

TODAY = dt.date.today()
TOMORROW = TODAY + dt.timedelta(days=1)


def lesson(num, start, end, subject, day=TODAY, **kw):
    d = {"uid": f"u{day}{num}", "date": day.isoformat(), "num": num, "start": start, "end": end,
         "subject": subject, "room": "101", "teacher": "Kiss Anna", "substitute": "", "cancelled": False,
         "test": False}
    d.update(kw)
    return d


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)

    def chat(self, messages, tools=None, **kw):
        return self.replies.pop(0), []


class StudyBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = [mock.patch.object(study, "PATH", os.path.join(self.dir, "study.json")),
                  mock.patch.object(secretstore, "DIR", os.path.join(self.dir, "secrets"))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


HW = [{"due": TOMORROW.isoformat(), "subject": "Matematika", "text": "Feladatok 12-15"},
      {"due": TOMORROW.isoformat(), "subject": "Angol", "text": "Write an essay"}]


class HomeworkTests(StudyBase):
    def test_done_undo_and_filtering(self):
        with mock.patch.object(kreta, "homework_items", return_value=HW):
            self.assertIn("Matematika", study.homework_list())
            hid = study.hid(HW[0])
            self.assertIn("Marked as done", study.homework_done(hid))
            self.assertNotIn("Matematika", study.homework_list())
            self.assertTrue(study.is_done(HW[0]))
            self.assertIn("Angol", study.homework_list())
            self.assertIn("Back on the list", study.homework_undo("matematika"))
            self.assertIn("Matematika", study.homework_list())

    def test_by_subject_word_and_all(self):
        with mock.patch.object(kreta, "homework_items", return_value=HW):
            self.assertIn("Angol", study.homework_done("angol"))
            self.assertTrue(study.homework_done("nothing like this").startswith("ERROR"))
            study.homework_done("all")
            self.assertIn("No open homework", study.homework_list())


class QuizTests(StudyBase):
    def test_quiz_flow_and_grading(self):
        qs = json.dumps([{"q": "What is 2+2?", "a": "4"}, {"q": "Capital of Hungary?", "a": "Budapest"}])
        llm = FakeLLM("<think>x</think>" + qs, "CORRECT", "WRONG")
        study.LLM = llm
        long_text = "Material about arithmetic and cities. " * 20
        with mock.patch.object(study, "upcoming_tests", return_value=[]), \
                mock.patch.object(moodle, "_courses", return_value=[{"id": 7, "fullname": "Matematika 10"}]), \
                mock.patch.object(study, "_material", return_value=(long_text, ["notes.pdf"])):
            made = study.make_quiz("matematika", "", "2")
        self.assertIn("Quiz ready: 2 questions", made)
        self.assertIn("Question 1/2: What is 2+2?", study.quiz_next())
        self.assertTrue(study.quiz_check("four").startswith("CORRECT"))
        self.assertIn("Question 2/2", study.quiz_next())
        self.assertIn("Score so far: 1/2", study.quiz_check("Vienna"))
        self.assertIn("Quiz finished: 1/2", study.quiz_next())
        self.assertIn("matematika", study._load()["practised"])
        self.assertTrue(study.quiz_next().startswith("ERROR"))

    def test_no_material_no_topic_is_an_error(self):
        study.LLM = FakeLLM()
        with mock.patch.object(study, "upcoming_tests", return_value=[]), \
                mock.patch.object(moodle, "_courses", return_value=[]):
            self.assertTrue(study.make_quiz("Zene").startswith("ERROR"))

    def test_grading_falls_back_to_keywords(self):
        study.LLM = None
        self.assertEqual(study._grade("q", "the router forwards packets", "a router forwards packets"), "CORRECT")
        self.assertEqual(study._grade("q", "the router forwards packets", "bananas"), "WRONG")


class BriefingTests(StudyBase):
    def test_briefing_and_quiet_weekend(self):
        lessons = [lesson(1, "08:00", "08:45", "Fizika"), lesson(2, "09:00", "09:45", "Kémia", cancelled=True),
                   lesson(3, "10:00", "10:45", "Angol", substitute="Nagy Béla")]
        with mock.patch.object(kreta, "lessons", return_value=lessons), \
                mock.patch.object(kreta, "homework_items", return_value=HW), \
                mock.patch.object(kreta, "test_topics", return_value={}), \
                mock.patch.object(moodle, "status", return_value={"connected": False}):
            text, spoken = study.briefing()
        self.assertIn("2 lessons", text)
        self.assertIn("Cancelled: Kémia", text)
        self.assertIn("Substitute: Nagy Béla", text)
        self.assertIn("Matematika", text)
        self.assertIn("2 lessons today", spoken)
        with mock.patch.object(kreta, "lessons", return_value=[]), \
                mock.patch.object(kreta, "homework_items", return_value=[]), \
                mock.patch.object(kreta, "test_topics", return_value={}), \
                mock.patch.object(moodle, "status", return_value={"connected": False}):
            self.assertIsNone(study.briefing())

    def test_test_reminder_only_once_per_stage(self):
        les = [lesson(2, "09:00", "09:45", "Matematika", day=TODAY + dt.timedelta(days=3), test=True)]
        with mock.patch.object(kreta, "lessons", return_value=les), \
                mock.patch.object(kreta, "test_topics", return_value={}):
            first = study.test_reminder()
            self.assertIn("Matematika", first)
            self.assertIn("quiz me on Matematika", first)
            self.assertIsNone(study.test_reminder())  # already told


class SafetyTests(unittest.TestCase):
    RULE = {"rule": "Explain subnetting step by step", "source": "https://instagram.com/reel/abc"}

    def test_rules_from_outside_wait_for_approval(self):
        d = control.decide
        self.assertEqual(d("trusted", "add_rule", self.RULE, learn_auto=True, review_rules=True)[0], "suggest")
        self.assertEqual(d("trusted", "add_rule", {"rule": "x", "source": "the user"}, learn_auto=True,
                           review_rules=True)[0], "allow")
        self.assertEqual(d("trusted", "add_rule", {"rule": "x", "source": "the user"}, learn_auto=True,
                           review_rules=True, tainted=True)[0], "suggest")
        self.assertEqual(d("trusted", "add_rule", self.RULE, learn_auto=True, review_rules=False)[0], "allow")

    def test_phone_requests_never_get_full_control(self):
        ps = {"command": "Remove-Item C:\\Users\\x\\file.txt"}
        self.assertEqual(control.decide("full", "run_powershell", ps)[0], "allow")
        self.assertEqual(control.decide("full", "run_powershell", ps, from_phone=True)[0], "ask")
        self.assertEqual(control.decide("full", "run_powershell", {"command": "Get-Date"}, from_phone=True)[0],
                         "allow")


class MemoryTests(unittest.TestCase):
    def test_few_facts_all_many_facts_relevant(self):
        d = tempfile.mkdtemp()
        try:
            m = Memory(os.path.join(d, "memory.json"))
            for i in range(5):
                m.add(f"fact {i}")
            self.assertEqual(len(m.relevant("anything here")), 5)
            topics = ["likes pizza", "studies CCNA subnetting", "plays Roblox", "has a cat", "uses Windows 11",
                      "dislikes mornings", "owns an RTX GPU", "learns Hungarian grammar", "builds Nova",
                      "uses Tailscale", "reads manga", "drives a bike", "codes in Python", "runs Ollama"]
            for t in topics:
                m.add(t)

            def embed(texts, query=False):
                import numpy as np
                v = np.array([[1.0 if "subnet" in t.lower() or "ccna" in t.lower() else 0.1,
                               float(len(t) % 5)] for t in texts], np.float32)
                return v / np.linalg.norm(v, axis=1, keepdims=True)
            m.embedder = embed
            got = m.relevant("help me with subnetting", k=3)
            self.assertIn("studies CCNA subnetting", got)
            self.assertLessEqual(len(got), 4)  # k + the newest fact
            m.embedder = mock.Mock(side_effect=RuntimeError("ollama down"))
            self.assertEqual(len(m.relevant("anything")), Memory.LIMIT)  # falls back, never breaks
        finally:
            shutil.rmtree(d, ignore_errors=True)


class ClaudeHelperTests(StudyBase):
    class S(dict):
        pass

    def test_needs_switch_and_key(self):
        settings = self.S()
        tools = Tools(None, Memory(os.path.join(self.dir, "m.json")))
        claude_helper.register(tools, settings)
        self.assertIn("switched off", tools.call("ask_claude", {"question": "hi"}, lambda n, a: True))
        settings.get = lambda k, d=None: {"claude_on": True}.get(k, d)
        self.assertIn("no OmniRoute key", tools.call("ask_claude", {"question": "hi"}, lambda n, a: True))
        self.assertIn("did NOT allow", tools.call("ask_claude", {"question": "hi"}, lambda n, a: False))

    def test_asks_omniroute(self):
        claude_helper.set_key("sk-test")
        reply = json.dumps({"choices": [{"message": {"content": " use a set "}}]}).encode()
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = reply
        with mock.patch("urllib.request.urlopen", return_value=resp) as op:
            out = claude_helper.ask("How to dedupe?", "list of ints", "ac/claude-sonnet-5-5")
        self.assertEqual(out, "use a set")
        req = op.call_args[0][0]
        self.assertEqual(req.get_header("Authorization"), "Bearer sk-test")
        self.assertIn("ac/claude-sonnet-5-5", req.data.decode())
        with mock.patch("urllib.request.urlopen", side_effect=OSError("refused")):
            self.assertTrue(claude_helper.ask("q").startswith("ERROR"))


class YouTubeTests(unittest.TestCase):
    def test_clean_links(self):
        import video
        want = "https://www.youtube.com/watch?v=V6WB43m6I_g"
        for u in ("https://tv.youtube.com/watch/V6WB43m6I_g?vpp=2AEA", "https://www.youtube.com/watch/?v=V6WB43m6I_g",
                  "https://youtu.be/V6WB43m6I_g?t=4", "https://www.youtube.com/watch?v=V6WB43m6I_g&list=x"):
            self.assertEqual(video.youtube_url(u), want)
        self.assertEqual(video.youtube_url("https://example.com/watch?v=V6WB43m6I_g"), "")


if __name__ == "__main__":
    unittest.main()
