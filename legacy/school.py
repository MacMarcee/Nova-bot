"""School + phone, brought over from MacKur: KRÉTA (timetable, homework, tests, grades),
Moodle (courses, deadlines, files), Discord messages to your phone, and MacKur's routines:

  - "Timetable changes"         every 30 minutes, built-in (no AI): changes go to your phone
  - "Tomorrow's changes/exams"  every day 18:00, built-in: tests, substitutes, cancellations,
                                homework and Moodle deadlines, each reported only once
  - "Evening deadline check"    every day 18:00, Nova checks Moodle deadlines for the next 7 days
"""
import digest
import kreta
import moodle
import mail
import phone
import study
import todo
import watch

NOTHING_NEW = "NOTHING_NEW"

SEEDS = [
    {"seed": "timetable_watch", "name": "Timetable changes", "when": "every 30 minutes", "builtin": "timetable_watch",
     "phone": True, "needs": ["kreta"],
     "task": "(Built-in, no AI) Check KRÉTA for timetable changes in the next 7 days: cancelled lessons, substitute "
             "teachers, room or time changes, new tests. Only reports when something changed."},
    {"seed": "timetable_digest", "name": "Tomorrow's changes/exams", "when": "every day 18:00",
     "builtin": "timetable_digest", "phone": True, "needs": ["kreta"],
     "task": "(Built-in, no AI) Tests, substitute teachers and cancelled lessons from tomorrow through next week "
             "(each reported only once), plus KRÉTA homework and Moodle deadlines."},
    {"seed": "morning_briefing", "name": "Morning briefing", "when": "every day 07:00", "builtin": "morning_briefing",
     "phone": True, "speak": True, "needs": ["kreta"],
     "task": "(Built-in, no AI) Today's lessons, cancelled lessons, substitute teachers, open homework and tests "
             "this week, read out loud and sent to your phone. Stays quiet on days with nothing."},
    {"seed": "test_reminder", "name": "Test reminder", "when": "every day 17:00", "builtin": "test_reminder",
     "phone": True, "needs": ["kreta"],
     "task": "(Built-in, no AI) Reminds you about tests in the next 3 days and offers a practice quiz from your "
             "Moodle material. Each test is announced at most twice."},
    {"seed": "todo_reminders", "name": "Reminders", "when": "every 5 minutes", "builtin": "todo_due",
     "phone": True, "speak": True, "needs": [],
     "task": "(Built-in, no AI) Tells you, on your phone and out loud, about to-do items that just came due."},
    {"seed": "new_mail", "name": "New email", "when": "every 10 minutes", "builtin": "mail_watch",
     "phone": True, "needs": ["mail"],
     "task": "(Built-in, no AI) Sends the sender and subject of new unread emails to your phone. Reads nothing else."},
    {"seed": "learn_reels", "name": "Learn from reels", "when": "every sunday 18:00", "phone": False, "needs": [],
     "task": "Make yourself better. First call learn_saved_reels (count 5) to continue the user's own saved "
             "reels; only if none are waiting, find_videos for 3 public Instagram reels about improving an AI assistant or "
             "AI skills (prompting, AI agents, AI tools, local LLMs, AI coding: pick one), watch them with "
             "watch_video. Then write the single best REAL lesson into yourself with add_rule (in your own words, "
             "source = the reel link). Only learn from reels that are really about AI (skip any marked NOT "
             f"LEARNABLE). Be skeptical of hype. If nothing is truly worth learning, reply exactly {NOTHING_NEW}."},
    {"seed": "learn_youtube", "name": "Learn from YouTube", "when": "every wednesday 18:00", "phone": False,
     "needs": [],
     "task": "Make yourself better from YouTube. find_videos with site='youtube' for 3 videos (under 20 minutes) about "
             "improving an AI assistant or AI skills (prompting, AI agents, AI tools, local LLMs, AI coding: pick one "
             "topic), watch the best 2 with watch_video, skip any marked NOT LEARNABLE. Then write the single best REAL "
             "lesson into yourself with add_rule (in your own words, source = the video link). Be skeptical of hype. "
             f"If nothing is truly worth learning, reply exactly {NOTHING_NEW}."},
    {"seed": "deadline_check", "name": "Evening deadline check", "when": "every day 18:00", "phone": False,
     "needs": ["moodle"],
     "task": "Check my Moodle deadlines and assignments (moodle_deadlines). List everything due in the next 7 days, "
             "soonest first, with the course name and exact due date/time, and clearly mark anything overdue or due "
             "today. Compare with your previous report and put a ⭐ next to deadlines that are new since then. "
             f"If there are no deadlines at all in the next 7 days, reply exactly {NOTHING_NEW}."},
]


def connected():
    return {"kreta": kreta.status().get("connected", False), "moodle": moodle.status().get("connected", False),
            "phone": phone.status().get("connected", False), "mail": mail.status().get("connected", False)}


def missing(needs):
    c = connected()
    return [n for n in needs or [] if not c.get(n)]


# ---------- built-in routines (plain code, the same format every time) ----------
def _timetable_digest():
    text, keys = digest.timetable_digest()
    if text == digest.NOTHING_NEW:
        return None
    digest.mark_seen(keys)
    return text


def _morning_briefing():
    return study.briefing()  # (text, spoken) or None


BUILTINS = {"timetable_watch": watch.report, "timetable_digest": _timetable_digest,
            "todo_due": todo.due_reminders, "mail_watch": mail.new_mail,
            "morning_briefing": _morning_briefing, "test_reminder": study.test_reminder}


def seed(routines, settings):
    """Create MacKur's routines once. A routine you delete stays deleted."""
    done = set(settings.get("seeded", []) or [])
    for s in SEEDS:
        if s["seed"] in done:
            continue
        if not any(r.get("seed") == s["seed"] for r in routines.items):
            try:
                r = routines.create(s["name"], s["task"], s["when"])
            except ValueError:  # a routine with that name already exists
                done.add(s["seed"])
                continue
            routines.update(r["id"], extra={k: s[k] for k in ("seed", "builtin", "phone", "needs", "speak") if k in s})
        done.add(s["seed"])
    settings.set("seeded", sorted(done))


# ---------- what Nova knows in chat ----------
def prompt():
    c, out = connected(), []
    if c["kreta"]:
        s = kreta.status()
        out.append(f"The user's KRÉTA account ({s.get('school')}) is connected as {s.get('user')}: use kreta_timetable "
                   "(órarend, 'what lessons do I have tomorrow?'), kreta_homework, kreta_tests and kreta_grades. "
                   "Subject names are Hungarian; keep them as they are.")
    if c["moodle"]:
        s = moodle.status()
        out.append(f"The user's school Moodle ({s.get('site')}) is connected as {s.get('user')}: use the moodle_* "
                   "tools for courses, materials, assignments, deadlines and grades; moodle_read_file reads course files.")
    if c["phone"]:
        out.append("send_to_phone sends a Discord message to the user's phone.")
    if (c["kreta"] or c["moodle"]) and out:
        out.append(study.prompt())
    if not out:
        out = ["School accounts (KRÉTA, Moodle) and phone messages aren't connected yet. If the user asks about "
               "their timetable, homework, grades or deadlines, tell them to connect them in Settings > Accounts."]
    out.append(todo.prompt())
    if c["mail"]:
        out.append(mail.prompt())
    return " ".join(out)


# ---------- tools ----------
def _wrap(run, name):
    def call(**args):
        out = run(name, args)
        low = str(out).lower()
        if "isn't connected" in low or "has expired" in low or low.startswith(("kréta error", "moodle error")):
            return "ERROR: " + str(out)
        return out
    return call


def register(tools, llm=None):
    study.register(tools, llm)
    todo.register(tools)
    mail.register(tools)
    s = {"type": "string"}
    add = lambda *a, **k: tools.add_tool(*a, group="school", **k)  # noqa: E731
    add("kreta_timetable", "The user's school timetable (órarend) from KRÉTA, including cancelled lessons, substitute "
        "teachers, rooms and announced tests.",
        {"start_date": {"type": "string", "description": "'today', 'tomorrow' or YYYY-MM-DD (default today)"},
         "days": {"type": "string", "description": "how many days, 1-31 (default 7)"}}, [], False,
        _wrap(kreta.run, "kreta_timetable"))
    add("kreta_homework", "Homework (házi feladatok) from KRÉTA with due dates.",
        {"days_back": {"type": "string", "description": "include homework given up to this many days ago (default 7)"}},
        [], False, _wrap(kreta.run, "kreta_homework"))
    add("kreta_tests", "Upcoming announced tests / exams (bejelentett számonkérések) from KRÉTA.", {}, [], False,
        _wrap(kreta.run, "kreta_tests"))
    add("kreta_grades", "The user's grades (jegyek) from KRÉTA with weighted averages per subject.",
        {"subject": {"type": "string", "description": "optional subject, e.g. 'Matematika'"}}, [], False,
        _wrap(kreta.run, "kreta_grades"))
    add("moodle_courses", "List the user's school Moodle courses with their ids.", {}, [], False,
        _wrap(moodle.run, "moodle_courses"))
    add("moodle_course_contents", "Sections, activities and files of one Moodle course.",
        {"course_id": {"type": "string", "description": "course id from moodle_courses"}}, ["course_id"], False,
        _wrap(moodle.run, "moodle_course_contents"))
    add("moodle_assignments", "Moodle assignments with due dates and instructions.",
        {"course_id": {"type": "string", "description": "optional course id; empty = all courses"}}, [], False,
        _wrap(moodle.run, "moodle_assignments"))
    add("moodle_deadlines", "Upcoming (and recently overdue) deadlines from the Moodle calendar.", {}, [], False,
        _wrap(moodle.run, "moodle_deadlines"))
    add("moodle_grades", "The user's overall grade in each Moodle course.", {}, [], False,
        _wrap(moodle.run, "moodle_grades"))
    add("moodle_read_file", "Download a Moodle course file (PDF, Word, PowerPoint, text) and read its text.",
        {"url": s}, ["url"], False, _wrap(moodle.run, "moodle_read_file"))
    add("send_to_phone", "Send a message to the user's phone (Discord).", {"message": s}, ["message"], False,
        phone.send_to_phone)
