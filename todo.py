"""Nova's own to-do and reminder list (data/todo.json).

Items have a text and an optional due time. A built-in routine ("Reminders", every 5 minutes) tells you
(phone + out loud) about items that just came due, once. Open items also show up in the morning briefing."""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "todo.json")
_lock = threading.Lock()
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
            "hétfő": 0, "kedd": 1, "szerda": 2, "csütörtök": 3, "péntek": 4, "szombat": 5, "vasárnap": 6}
UNITS = {"minute": 60, "min": 60, "perc": 60, "hour": 3600, "óra": 3600, "day": 86400, "nap": 86400, "week": 604800,
         "hét": 604800}


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(items):
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


def parse_due(text, now=None):
    """'2026-12-01 18:00', 'tomorrow 7:30', 'today 21:00', 'friday 16:00', 'in 2 hours', 'holnap 8:00' -> datetime.
    Date only = 09:00. Raises ValueError when it can't tell."""
    now = now or datetime.now()
    t = (text or "").strip().lower()
    if not t:
        return None
    m = re.search(r"(\d{1,2})[:.](\d{2})", t)
    hh, mm = (int(m.group(1)), int(m.group(2))) if m else (None, None)
    if hh is not None and (hh > 23 or mm > 59):
        raise ValueError(f"'{text}' is not a valid time")
    iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    day = None
    if iso:
        day = datetime(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
    elif (rel := re.search(r"(?:in|múlva)?\s*(\d+)\s*(minutes?|mins?|perc|hours?|óra|days?|nap|weeks?|hét)", t)) \
            and (t.startswith("in ") or "múlva" in t):
        unit = next(v for k, v in UNITS.items() if rel.group(2).startswith(k))
        return now + timedelta(seconds=int(rel.group(1)) * unit)
    elif "tomorrow" in t or "holnap" in t:
        day = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif re.search(r"(today|tonight|ma|ma este|mára)", t):
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        for name, wd in WEEKDAYS.items():
            if name in t:
                ahead = (wd - now.weekday()) % 7 or 7
                day = (now + timedelta(days=ahead)).replace(hour=0, minute=0, second=0, microsecond=0)
                break
    if day is None:
        if hh is not None:  # only a time: today if still ahead, else tomorrow
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            if day.replace(hour=hh, minute=mm) <= now:
                day += timedelta(days=1)
        else:
            raise ValueError(f"I couldn't understand the time '{text}'. Use 'YYYY-MM-DD HH:MM'.")
    return day.replace(hour=hh if hh is not None else 9, minute=mm if mm is not None else 0)


def _id(item):
    return hashlib.sha1(f"{item['text']}|{item['created']}".encode("utf-8")).hexdigest()[:5]


def _fmt(d):
    return datetime.fromisoformat(d).strftime("%a %Y-%m-%d %H:%M")


def todo_add(text, due=""):
    text = (text or "").strip()
    if not text:
        return "ERROR: what should I add?"
    when = parse_due(due) if due else None
    item = {"text": text, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "done": False,
            "due": when.isoformat(timespec="minutes") if when else "", "notified": False}
    with _lock:
        items = _load()
        items.append(item)
        _save(items)
    return f"Added [{_id(item)}]: {text}" + (f" (due {_fmt(item['due'])})" if item["due"] else "")


def open_items():
    items = [i for i in _load() if not i["done"]]
    return sorted(items, key=lambda i: (i["due"] == "", i["due"]))


def todo_list(show_done=""):
    items = _load() if str(show_done).lower() in ("1", "true", "yes", "all") else open_items()
    if not items:
        return "Your to-do list is empty."
    now = datetime.now().isoformat(timespec="minutes")
    lines = []
    for i in items:
        flag = "✔ " if i["done"] else ""
        due = f" (due {_fmt(i['due'])}{', OVERDUE' if i['due'] < now and not i['done'] else ''})" if i["due"] else ""
        lines.append(f"- [{_id(i)}] {flag}{i['text']}{due}")
    return "To-do list:\n" + "\n".join(lines)


def _find(items, which):
    which = (which or "").strip().lower()
    if which in ("all", "everything"):
        return [i for i in items if not i["done"]]
    hit = [i for i in items if _id(i) == which]
    return hit or [i for i in items if not i["done"] and which and which in i["text"].lower()]


def todo_done(which):
    with _lock:
        items = _load()
        hit = _find(items, which)
        if not hit:
            return f"ERROR: nothing open matches '{which}'. Call todo_list to see the ids."
        for i in hit:
            i["done"] = True
        _save(items)
    return "Done: " + "; ".join(i["text"] for i in hit)


def todo_remove(which):
    with _lock:
        items = _load()
        hit = _find(items, which) or [i for i in items if _id(i) == (which or "").strip().lower()]
        if not hit:
            return f"ERROR: nothing matches '{which}'."
        keep = [i for i in items if i not in hit]
        _save(keep)
    return "Removed: " + "; ".join(i["text"] for i in hit)


def due_reminders():
    """(text, spoken) for items that just came due (each once), or None."""
    now = datetime.now().isoformat(timespec="minutes")
    with _lock:
        items = _load()
        due = [i for i in items if not i["done"] and i["due"] and i["due"] <= now and not i["notified"]]
        if not due:
            return None
        for i in due:
            i["notified"] = True
        _save(items)
    text = "⏰ Reminder:\n" + "\n".join(f"- {i['text']}" for i in due)
    return text, "Reminder. " + ". ".join(i["text"] for i in due)


def briefing_lines():
    """Lines for the morning briefing: open items due today or overdue, plus undated ones."""
    today_end = datetime.now().replace(hour=23, minute=59).isoformat(timespec="minutes")
    items = [i for i in open_items() if not i["due"] or i["due"] <= today_end]
    if not items:
        return []
    return ["✅ To-do:"] + [f"  {i['text']}" + (f" (due {_fmt(i['due'])})" if i["due"] else "") for i in items[:8]]


def register(tools):
    s = {"type": "string"}
    add = lambda *a, **k: tools.add_tool(*a, group="personal", **k)  # noqa: E731
    add("todo_add", "Add something to the user's to-do list, optionally with a due time that triggers a reminder "
        "(phone + voice). due: 'YYYY-MM-DD HH:MM' (work it out from the current date and time), or 'tomorrow 18:00', "
        "'in 2 hours', 'friday 16:00'. Leave empty for no reminder.",
        {"text": s, "due": s}, ["text"], False, lambda text, due="": todo_add(text, due))
    add("todo_list", "Show the to-do list (open items). show_done='all' includes finished ones.",
        {"show_done": s}, [], False, lambda show_done="": todo_list(show_done))
    add("todo_done", "Mark a to-do as done. which = id, words from it, or 'all'.", {"which": s}, ["which"], False,
        lambda which: todo_done(which))
    add("todo_remove", "Delete a to-do from the list. which = id or words from it.", {"which": s}, ["which"], False,
        lambda which: todo_remove(which))


def prompt():
    return ("To-do list: todo_add when the user asks to be reminded or wants a task noted (put a due time whenever "
            "they gave one), todo_list to show it, todo_done when they finish something.")
