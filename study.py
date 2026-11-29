"""Study helpers for school: a homework tracker, quizzes made from your Moodle material,
the morning briefing and test reminders. Plain code where possible (same format every time,
nothing invented); the model only writes quiz questions and grades answers.

State lives in data/study.json: homework you marked done, the running quiz, which test
reminders were already sent, which subjects you practised."""
import hashlib
import json
import os
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta

import kreta
import moodle
import todo

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "study.json")
DAY_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_lock = threading.Lock()
LLM = None  # set by register(): the chat model, used for quiz questions and grading


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(s):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)


def _plain(t):
    return re.sub(r"<think>.*?</think>", "", t or "", flags=re.S).strip()


def _fold(t):
    """lowercase without accents, so 'Matematika' matches 'matematika' and 'Földrajz' 'foldrajz'."""
    return "".join(c for c in unicodedata.normalize("NFD", (t or "").lower()) if unicodedata.category(c) != "Mn")


# ---------------------------------------------------------------- homework tracker
def hid(h):
    return hashlib.sha1(f"{h['due']}|{h['subject']}|{h['text']}".encode("utf-8")).hexdigest()[:5]


def is_done(h):
    return hid(h) in (_load().get("done") or {})


def open_homework(days_back=7):
    return sorted((h for h in kreta.homework_items(days_back) if not is_done(h)), key=lambda h: h["due"])


def homework_list():
    items = open_homework(14)
    if not items:
        return "No open homework. Everything in KRÉTA is done (or nothing was given)."
    today = date.today().isoformat()
    return "Open homework (say 'done with <id>' when you finish one):\n" + "\n".join(
        f"- [{hid(h)}] due {h['due']}{' (OVERDUE)' if h['due'] < today else ''}: {h['subject']}: {h['text'][:160]}"
        for h in items)


def _match(items, which):
    which = (which or "").strip()
    if not which:
        return []
    if which.lower() in ("all", "everything", "mind"):
        return items
    toks = [t for t in re.split(r"[,\s]+", which.lower()) if t]
    by_id = [h for h in items if hid(h) in toks]
    if by_id:
        return by_id
    needle = _fold(which)
    return [h for h in items if needle in _fold(h["subject"]) or needle in _fold(h["text"])]


def homework_done(which):
    items = open_homework(14)
    hit = _match(items, which)
    if not hit:
        return f"ERROR: no open homework matches '{which}'. Call homework_list to see the ids."
    with _lock:
        s = _load()
        done = s.setdefault("done", {})
        for h in hit:
            done[hid(h)] = h["due"]
        cutoff = (date.today() - timedelta(days=60)).isoformat()
        s["done"] = {k: v for k, v in done.items() if v >= cutoff}
        _save(s)
    left = len(items) - len(hit)
    return "Marked as done: " + "; ".join(f"{h['subject']} (due {h['due']})" for h in hit) + f". {left} left."


def homework_undo(which):
    with _lock:
        s = _load()
        done = s.get("done") or {}
        every = [h for h in kreta.homework_items(14) if hid(h) in done]
        hit = _match(every, which)
        for h in hit:
            done.pop(hid(h), None)
        s["done"] = done
        _save(s)
    return ("Back on the list: " + "; ".join(h["subject"] for h in hit)) if hit else \
        f"ERROR: nothing marked done matches '{which}'."


# ---------------------------------------------------------------- tests (from the timetable)
def upcoming_tests(start, days):
    """[(date, subject, topic)] for lessons flagged as announced tests."""
    try:
        topics = kreta.test_topics()
    except Exception:  # noqa: BLE001
        topics = {}
    out = []
    for l in kreta.lessons(start, days):
        if l.get("test") and not l.get("cancelled"):
            out.append((l["date"], l["subject"], topics.get((l["date"], l.get("num")), "")))
    return sorted(set(out))


def _day(d):
    dd = date.fromisoformat(d)
    return f"{DAY_EN[dd.weekday()]} {d}"


# ---------------------------------------------------------------- morning briefing
def briefing():
    """(text, spoken) for today, or None when there is nothing to say (no school, nothing open)."""
    today = date.today()
    iso = today.isoformat()
    lines, say = [], []
    lessons = [l for l in kreta.lessons(today, 1) if l["date"] == iso and not l.get("cancelled")]
    allday = [l for l in kreta.lessons(today, 1) if l["date"] == iso]
    cancelled = [l for l in allday if l.get("cancelled")]
    subs = [l for l in allday if l.get("substitute") and not l.get("cancelled")]
    if lessons:
        first, last = min(l["start"] for l in lessons), max(l["end"] for l in lessons)
        lines.append(f"Good morning! {DAY_EN[today.weekday()]}: {len(lessons)} lessons, {first}-{last}.")
        say.append(f"Good morning. You have {len(lessons)} lessons today, starting at {first}.")
        for l in sorted(lessons, key=lambda x: x["start"]):
            room = f", room {l['room']}" if l.get("room") else ""
            lines.append(f"  {l['num'] if l.get('num') is not None else '-'}. {l['start']} {l['subject']}{room}")
    else:
        lines.append(f"Good morning! No lessons today ({DAY_EN[today.weekday()]}).")
    for l in cancelled:
        lines.append(f"❌ Cancelled: {l['subject']} at {l['start']}.")
    if cancelled:
        say.append(f"{len(cancelled)} lesson{'s are' if len(cancelled) > 1 else ' is'} cancelled: "
                   + ", ".join(l["subject"] for l in cancelled) + ".")
    for l in subs:
        lines.append(f"🔵 Substitute: {l['substitute']} teaches {l['subject']} at {l['start']}.")
    if subs:
        say.append(f"Substitute teacher in {', '.join(l['subject'] for l in subs)}.")
    try:
        hw = [h for h in open_homework(14) if h["due"] <= (today + timedelta(days=2)).isoformat()]
        if hw:
            lines.append("📚 Homework still open:")
            lines += [f"  {h['due']}: {h['subject']}: {h['text'][:140]}" for h in hw]
            say.append(f"{len(hw)} homework item{'s' if len(hw) > 1 else ''} still open.")
    except Exception as e:  # noqa: BLE001
        lines.append(f"(Couldn't read homework: {e})")
    try:
        tests = upcoming_tests(today, 7)
        if tests:
            lines.append("🔴 Tests this week:")
            lines += [f"  {_day(d)}: {subj}" + (f" ({topic})" if topic else "") for d, subj, topic in tests]
            say.append("Tests this week: " + ", ".join(f"{s} on {DAY_EN[date.fromisoformat(d).weekday()]}"
                                                       for d, s, _t in tests) + ".")
    except Exception as e:  # noqa: BLE001
        lines.append(f"(Couldn't read tests: {e})")
    if moodle.status().get("connected"):
        try:
            week = datetime.now() + timedelta(days=7)
            dl = [x for x in moodle.deadline_items(8) if x["when"] <= week]
            if dl:
                lines.append("⏰ Moodle deadlines this week:")
                lines += [f"  {x['when']:%a %H:%M}: {x['name']} [{x['course']}]" for x in dl]
                say.append(f"{len(dl)} Moodle deadline{'s' if len(dl) > 1 else ''} this week.")
        except Exception as e:  # noqa: BLE001
            lines.append(f"(Couldn't read Moodle: {e})")
    mine = todo.briefing_lines()
    if mine:
        lines += mine
        say.append(f"{len(mine) - 1} thing{'s' if len(mine) > 2 else ''} on your to-do list.")
    if not lessons and not cancelled and len(lines) <= 1:
        return None  # a quiet weekend: stay silent
    return "\n".join(lines), " ".join(say)


# ---------------------------------------------------------------- test reminders
def test_reminder():
    """New reminders for tests in the next 3 days (once at 3-2 days, once the day before). Else None."""
    today = date.today()
    with _lock:
        s = _load()
        sent = set(s.get("reminded") or [])
        practised = s.get("practised") or {}
        out = []
        for d, subj, topic in upcoming_tests(today + timedelta(days=1), 3):
            left = (date.fromisoformat(d) - today).days
            key = f"{d}|{subj}|{'near' if left <= 1 else 'far'}"
            if key in sent:
                continue
            sent.add(key)
            when = "tomorrow" if left <= 1 else f"in {left} days ({_day(d)})"
            tip = "" if _fold(subj) in {_fold(k) for k in practised} else \
                f" Say \"quiz me on {subj}\" and I'll practise with you from your Moodle material."
            out.append(f"📝 Test {when}: {subj}" + (f" ({topic})" if topic else "") + "." + tip)
        s["reminded"] = sorted(k for k in sent if k[:10] >= (today - timedelta(days=7)).isoformat())
        _save(s)
    return "\n".join(out) or None


# ---------------------------------------------------------------- quizzes
def _course_for(subject):
    toks = [t for t in re.split(r"\W+", _fold(subject)) if len(t) > 2]
    best, score = None, 0
    for c in moodle._courses() or []:
        name = _fold(c["fullname"])
        sc = sum(t in name for t in toks)
        if sc > score:
            best, score = c, sc
    return best


def _material(course, topic, limit=11000):
    """Text from a Moodle course: section/activity descriptions plus the files that best match the topic."""
    secs = moodle.call("core_course_get_contents", courseid=int(course["id"]))
    texts, files = [], []
    for sec in secs:
        if sec.get("summary"):
            texts.append(moodle._plain(sec["summary"])[:600])
        for m in sec.get("modules", []):
            if not m.get("uservisible", True):
                continue
            if m.get("description"):
                texts.append(f"{m['name']}: {moodle._plain(m['description'])[:400]}")
            for f in m.get("contents", []) or []:
                if f.get("type") == "file" and f.get("fileurl"):
                    files.append((f["filename"], f["fileurl"]))
    toks = [t for t in re.split(r"\W+", _fold(topic)) if len(t) > 2]
    files.sort(key=lambda f: -sum(t in _fold(f[0]) for t in toks))
    body, used = "\n".join(t for t in texts if t.strip()), []
    for name, url in files[:3]:
        if len(body) > limit:
            break
        try:
            t = moodle.moodle_read_file(url)
        except Exception:  # noqa: BLE001
            continue
        if "isn't a readable" in t or t.startswith("Moodle refused"):
            continue
        body += "\n\n" + t
        used.append(name)
    return body[:limit], used


def _ask_json(prompt, system):
    text, _ = LLM.chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}])
    text = _plain(text)
    a, b = text.find("["), text.rfind("]")
    if a < 0 or b < a:
        raise ValueError("the model did not return a question list")
    qs = [{"q": str(x["q"]).strip(), "a": str(x["a"]).strip()} for x in json.loads(text[a:b + 1])
          if isinstance(x, dict) and x.get("q") and x.get("a")]
    if not qs:
        raise ValueError("no usable questions")
    return qs


def make_quiz(subject, topic="", count="8"):
    n = max(3, min(15, int(re.sub(r"\D", "", str(count)) or 8)))
    if not topic:  # use what the teacher announced for the next test in this subject
        try:
            for d, subj, t in upcoming_tests(date.today(), 21):
                if _fold(subject) in _fold(subj) or _fold(subj) in _fold(subject):
                    topic = t or ""
                    break
        except Exception:  # noqa: BLE001
            pass
    material, used, source = "", [], ""
    try:
        course = _course_for(subject)
        if course:
            material, used = _material(course, f"{subject} {topic}")
            source = course["fullname"]
    except Exception as e:  # noqa: BLE001 - Moodle not connected or down: fall back to the topic alone
        material = ""
        source = f"(Moodle unavailable: {e})"
    if len(material.strip()) < 200 and not topic:
        return (f"ERROR: I found no Moodle material for '{subject}' and no announced topic. Tell me the topic "
                f"(make_quiz with topic) or check the course name.")
    basis = (f"Study material:\n{material}" if len(material.strip()) >= 200 else
             f"No course material found. Use general school-level knowledge about: {topic}")
    system = ("You write exam practice questions for a Hungarian IT technical school student. Reply with ONLY a "
              'JSON list: [{"q": "question", "a": "short correct answer (one or two sentences)"}]. Questions must '
              "be answerable from the material, varied (definitions, why, how, small calculations) and in the same "
              "language as the material.")
    try:
        qs = _ask_json(f"Subject: {subject}. Topic: {topic or 'whole material'}.\nWrite {n} questions.\n\n{basis}",
                       system)[:n]
    except Exception as e:  # noqa: BLE001
        return f"ERROR: couldn't make the quiz: {e}"
    with _lock:
        s = _load()
        s["quiz"] = {"subject": subject, "topic": topic, "qs": qs, "i": 0, "score": 0.0, "pending": False}
        _save(s)
    src = f" from {source}" + (f" ({', '.join(used)})" if used else "") if source else " from the topic"
    return f"Quiz ready: {len(qs)} questions on {subject}{src}. Now call quiz_next and ask the first question."


def quiz_next():
    with _lock:
        s = _load()
        q = s.get("quiz")
        if not q:
            return "ERROR: no quiz is running. Call make_quiz first."
        if q["i"] >= len(q["qs"]):
            total, score = len(q["qs"]), q["score"]
            s.setdefault("practised", {})[q["subject"]] = date.today().isoformat()
            s["quiz"] = None
            _save(s)
            return (f"Quiz finished: {score:g}/{total}. Tell the user their score and what to review "
                    f"(the ones they missed). Don't ask more questions.")
        q["pending"] = True
        _save(s)
        return f"Question {q['i'] + 1}/{len(q['qs'])}: {q['qs'][q['i']]['q']}\n(Ask exactly this, then wait for the answer.)"


def _grade(question, expected, answer):
    if LLM is not None:
        try:
            text, _ = LLM.chat([
                {"role": "system", "content": "You grade a student's answer. Reply with exactly one word: "
                                              "CORRECT, PARTIAL or WRONG. Accept other wording with the same meaning; "
                                              "ignore typos and spelling."},
                {"role": "user", "content": f"Question: {question}\nCorrect answer: {expected}\n"
                                            f"Student answer: {answer}"}])
            w = _plain(text).upper()
            for k in ("CORRECT", "PARTIAL", "WRONG"):
                if w.startswith(k):
                    return k
        except Exception:  # noqa: BLE001
            pass
    exp = {t for t in re.split(r"\W+", _fold(expected)) if len(t) > 3}
    got = {t for t in re.split(r"\W+", _fold(answer)) if len(t) > 3}
    r = len(exp & got) / max(1, len(exp))
    return "CORRECT" if r >= .6 else "PARTIAL" if r >= .3 else "WRONG"


def quiz_check(answer):
    with _lock:
        s = _load()
        q = s.get("quiz")
        if not q or not q.get("pending"):
            return "ERROR: there is no open question. Call quiz_next first."
        cur = q["qs"][q["i"]]
    verdict = _grade(cur["q"], cur["a"], answer)
    with _lock:
        s = _load()
        q = s.get("quiz")
        if not q:
            return "ERROR: the quiz was reset."
        q["score"] += {"CORRECT": 1, "PARTIAL": .5, "WRONG": 0}[verdict]
        q["i"] += 1
        q["pending"] = False
        _save(s)
        score, done, total = q["score"], q["i"], len(q["qs"])
    return (f"{verdict}. Correct answer: {cur['a']}\nScore so far: {score:g}/{done} (of {total} questions). "
            f"Tell the user briefly if they were right (explain if wrong or partial), then call quiz_next.")


# ---------------------------------------------------------------- tools + chat hint
def prompt():
    return ("Homework tracker: homework_list shows what's still open; when the user says they finished something call "
            "homework_done (id or subject), homework_undo to put it back. Quizzes: make_quiz(subject) builds "
            "practice questions from their Moodle material; then ask ONE question at a time with quiz_next, send "
            "the user's reply to quiz_check, and repeat until quiz_next says it's finished. When they answer by "
            "voice just keep the same flow, short.")


def register(tools, llm):
    global LLM
    LLM = llm
    s = {"type": "string"}
    add = lambda *a, **k: tools.add_tool(*a, group="school", **k)  # noqa: E731
    add("homework_list", "Homework that is still open (not marked done), with ids.", {}, [], False,
        lambda: homework_list())
    add("homework_done", "Mark homework as done so reminders skip it. which = an id from homework_list, "
        "a subject or word from it, or 'all'.", {"which": s}, ["which"], False, lambda which: homework_done(which))
    add("homework_undo", "Put homework marked done back on the open list.", {"which": s}, ["which"], False,
        lambda which: homework_undo(which))
    add("make_quiz", "Make a practice quiz for a school subject from the user's Moodle course material (and the "
        "topic announced for the next test). Start here when asked to quiz/test/practise them.",
        {"subject": {"type": "string", "description": "school subject, e.g. 'Matematika' or 'Hálózatok'"},
         "topic": {"type": "string", "description": "optional topic; default = the announced test topic"},
         "count": {"type": "string", "description": "number of questions, 3-15 (default 8)"}},
        ["subject"], False, lambda subject, topic="", count="8": make_quiz(subject, topic, count))
    add("quiz_next", "Next question of the running quiz (or the final score).", {}, [], False, lambda: quiz_next())
    add("quiz_check", "Grade the user's answer to the open quiz question.", {"answer": s}, ["answer"], False,
        lambda answer: quiz_check(answer))
