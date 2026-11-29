"""Built-in timetable report: tests, substitute teachers and cancelled lessons
from tomorrow through the next week, plus homework and Moodle deadlines.

Written by plain code (no AI), so the format is always the same and nothing is invented.
Each item is reported ONLY ONCE: everything already sent is remembered in
data/timetable_seen.json, which the 30-minute change watch shares, so the same
substitute or test never pings you twice. (From MacKur.)
"""
import json
import os
import threading
from datetime import date, timedelta
from pathlib import Path

import kreta
import moodle
import study

SEEN = Path(os.path.dirname(os.path.abspath(__file__))) / "data" / "timetable_seen.json"
NOTHING_NEW = "NOTHING_NEW"
DAYS_AHEAD = 8   # tomorrow + the following week
DAY_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_lock = threading.Lock()


# ---------- "already told you" memory (shared with watch.py) ----------

def _seen():
    try:
        return set(json.loads(SEEN.read_text(encoding="utf-8")))
    except Exception:
        return set()


def mark_seen(keys):
    with _lock:
        s = _seen() | set(keys)
        # keep only keys for lessons that could still matter (keys start with the lesson date)
        cutoff = (date.today() - timedelta(days=3)).isoformat()
        s = {k for k in s if k[:10] >= cutoff}
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(json.dumps(sorted(s), ensure_ascii=False), encoding="utf-8")


def keys_for(lesson):
    """The notable things about a lesson, as keys like '2026-11-09|<uid>|test'."""
    base = f"{lesson['date']}|{lesson['uid'] or lesson['num']}"
    ks = []
    if lesson["cancelled"]:
        ks.append(f"{base}|cancelled")
    if lesson["substitute"]:
        ks.append(f"{base}|sub:{lesson['substitute']}")
    if lesson["test"]:
        ks.append(f"{base}|test")
    return ks


# ---------- the report ----------

def _lesson_line(l, kind, topic=""):
    num = f"Lesson {l['num']}" if l.get("num") is not None else "Lesson"
    head = f"{num} ({l['start']}-{l['end']}): "
    room = l["room"] or "-"
    if kind == "cancelled":
        return head + f"❌ Cancelled: {l['subject']} (room: {room}, teacher: {l['teacher'] or '-'})."
    if kind == "sub":
        return head + f"🔵 Substitute teacher {l['substitute']} is teaching {l['subject']} (room: {room})."
    teacher = l["substitute"] or l["teacher"] or "-"
    return head + f"🔴 Announced test in {l['subject']} (room: {room}, teacher: {teacher})" + (f" — topic: {topic}." if topic else ".")


def timetable_digest(only_new=True):
    """Returns (report_text, keys_to_mark_seen). report_text is NOTHING_NEW if there's nothing new."""
    start = date.today() + timedelta(days=1)
    end = start + timedelta(days=DAYS_AHEAD)
    lessons = sorted(kreta.lessons(start, DAYS_AHEAD), key=lambda l: (l["date"], l["start"], l["subject"]))
    try:
        topics = kreta.test_topics()
    except Exception:
        topics = {}
    seen = _seen() if only_new else set()

    by_day, new_keys = {}, []
    for l in lessons:
        for k in keys_for(l):
            if k in seen:
                continue
            kind = k.rsplit("|", 1)[1].split(":")[0]
            by_day.setdefault(l["date"], []).append(_lesson_line(l, kind, topics.get((l["date"], l.get("num")), "")))
            new_keys.append(k)
    if not new_keys:
        return NOTHING_NEW, []

    out = []
    for d in sorted(by_day):
        dd = date.fromisoformat(d)
        if out:
            out.append("")
        out.append(f"{DAY_EN[dd.weekday()]} ({d}):")
        out.extend(by_day[d])

    out.append("")
    out.append("Other Notes:")
    try:
        hw = [h for h in kreta.homework_items() if start.isoformat() <= h["due"] < end.isoformat()
              and not study.is_done(h)]
        if hw:
            out.append("Homework listed in KRÉTA:")
            out.extend(f"{h['due']}: {h['subject']} — {h['text'][:200]}." for h in sorted(hw, key=lambda h: h["due"]))
        else:
            out.append("No homework is listed in KRÉTA.")
    except Exception as e:
        out.append(f"Couldn't read KRÉTA homework ({e}).")
    if moodle.status()["connected"]:
        try:
            dl = moodle.deadline_items()
            if dl:
                out.append("Upcoming Moodle deadlines include:")
                out.extend(f"{x['when']:%Y-%m-%d %H:%M}: {x['name']} [{x['course']}]." for x in dl)
            else:
                out.append("No upcoming Moodle deadlines.")
        except Exception as e:
            out.append(f"Couldn't read Moodle deadlines ({e}).")
    return "\n".join(out), new_keys


BUILTINS = {"timetable_digest": "Tests, substitute teachers and cancelled lessons from tomorrow through next week "
                                "(each reported only once), plus KRÉTA homework and Moodle deadlines."}
