"""Routines: saved tasks Nova runs when you click their button, or by itself on a
schedule ("every Monday 8:00", "every day 7:30", "weekdays 16:00",
"every 30 minutes", "at startup"). Hungarian works too ("minden hétfőn 8-kor")."""
import datetime as dt
import json
import os
import re
import threading
import time
import uuid

DAY_NAMES = [
    ("monday", "mon", "hétfő", "hetfo"), ("tuesday", "tue", "kedd"), ("wednesday", "wed", "szerda"),
    ("thursday", "thu", "csütörtök", "csutortok"), ("friday", "fri", "péntek", "pentek"),
    ("saturday", "sat", "szombat"), ("sunday", "sun", "vasárnap", "vasarnap"),
]
DAY_LABEL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
CATCH_UP_HOURS = 24  # a run missed while the PC was off is done at the next start, if within a day


def parse_schedule(text):
    """Natural text -> {"kind": manual|startup|interval|weekly, ...}. Raises ValueError."""
    t = " " + (text or "").lower().strip() + " "
    if not t.strip() or re.search(r"\b(manual|button|click|only when i|never|on demand)\b|kézi|gombra|"
                                  r"csak ha|gombnyomás", t):
        return {"kind": "manual"}
    if re.search(r"start ?up|when (nova|the pc|windows|my computer) starts|on start|at boot|indításkor|"
                 r"induláskor|bekapcsoláskor", t):
        return {"kind": "startup"}
    m = re.search(r"every\s+(\d+)\s*(minutes?|mins?|m\b|hours?|hrs?|h\b)|(\d+)\s*(percenként|óránként)|"
                  r"\b(hourly|óránként|félóránként)\b", t)
    if m:
        if m.group(5):
            minutes = 30 if "fél" in m.group(5) else 60
        elif m.group(1):
            n, unit = int(m.group(1)), m.group(2)
            minutes = n * 60 if unit.startswith("h") else n
        else:
            n, unit = int(m.group(3)), m.group(4)
            minutes = n * 60 if unit.startswith("ó") else n
        if minutes < 5:
            raise ValueError("the shortest repeat is every 5 minutes")
        return {"kind": "interval", "minutes": minutes}
    # days
    if re.search(r"week ?days?|hétköznap|munkanap", t):
        days = [0, 1, 2, 3, 4]
    elif re.search(r"weekends?|hétvégén|hétvége", t):
        days = [5, 6]
    else:
        days = sorted({i for i, names in enumerate(DAY_NAMES)  # 'mon' must not match 'month'
                       for n in names if re.search(r"(?<![a-zá-ű])" + n + (r"\b" if len(n) == 3 else ""), t)})
        if not days:
            if re.search(r"every ?day|daily|each day|every (morning|evening|night|afternoon)|naponta|"
                         r"minden ?nap|mindennap|minden (reggel|este)|reggelente|esténként|\bnap\b", t):
                days = list(range(7))
            else:
                raise ValueError(f"I don't understand when to run it: '{text}'. Try 'every Monday 8:00', "
                                 "'every day 7:30', 'weekdays 16:00', 'every 30 minutes', 'at startup' or 'manual'.")
    # time
    hour, minute, suffix, found = 9, 0, "", False
    for rx in (r"(\d{1,2})[:.](\d{2})\s*(am|pm)?", r"(\d{1,2})\s*(am|pm)\b", r"\b(?:at|@)\s*(\d{1,2})\b",
               r"\b(\d{1,2})\s*(?:-kor|kor|órakor|óra|o'clock|h)\b",
               r"(?<![\d:.])\b(\d{1,2})\b(?![:.\d])"):  # a bare number: "every monday 8"
        m = re.search(rx, t)
        if m:
            g = m.groups()
            hour = int(g[0])
            if len(g) == 3:
                minute, suffix = int(g[1]), g[2] or ""
            elif len(g) == 2:
                suffix = g[1] or ""
            found = True
            break
    if found:
        if suffix == "pm" and hour < 12 or (re.search(r"délután|este", t) and hour < 12):
            hour += 12
        if suffix == "am" and hour == 12:
            hour = 0
    elif re.search(r"morning|reggel", t):
        hour = 8
    elif re.search(r"evening|este", t):
        hour = 19
    elif re.search(r"afternoon|délután", t):
        hour = 15
    elif re.search(r"\bnoon\b|dél\b|délben", t):
        hour = 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"{hour}:{minute:02d} is not a valid time")
    return {"kind": "weekly", "days": days, "time": f"{hour:02d}:{minute:02d}"}


def describe(s):
    k = s.get("kind")
    if k == "manual":
        return "When you click it"
    if k == "startup":
        return "When Nova starts"
    if k == "interval":
        m = s["minutes"]
        return f"Every {m} minutes" if m < 60 or m % 60 else ("Every hour" if m == 60 else f"Every {m // 60} hours")
    days = s["days"]
    if days == list(range(7)):
        when = "Every day"
    elif days == [0, 1, 2, 3, 4]:
        when = "Weekdays"
    elif days == [5, 6]:
        when = "Weekends"
    else:
        when = "Every " + ", ".join(DAY_LABEL[d] for d in days)
    return f"{when} at {s['time']}"


def last_slot(s, now):
    """Most recent scheduled moment at or before `now` (weekly kind)."""
    hh, mm = map(int, s["time"].split(":"))
    for back in range(8):
        day = (now - dt.timedelta(days=back)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if day.weekday() in s["days"] and day <= now:
            return day
    return None


def next_run(s, last, now):
    k = s.get("kind")
    if k == "interval":
        return (last or now) + dt.timedelta(minutes=s["minutes"]) if last else now
    if k != "weekly":
        return None
    hh, mm = map(int, s["time"].split(":"))
    for ahead in range(8):
        day = (now + dt.timedelta(days=ahead)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if day.weekday() in s["days"] and day > now:
            return day
    return None


def is_due(r, now, starting=False):
    s = r["schedule"]
    if not r.get("enabled", True):
        return False
    last = dt.datetime.fromisoformat(r["last_run"]) if r.get("last_run") else None
    if s["kind"] == "startup":
        return starting
    if s["kind"] == "interval":
        return last is None or now - last >= dt.timedelta(minutes=s["minutes"])
    if s["kind"] == "weekly":
        slot = last_slot(s, now)
        created = dt.datetime.fromisoformat(r["created"])
        if not slot or slot <= created or (last and last >= slot):
            return False
        return now - slot <= dt.timedelta(hours=CATCH_UP_HOURS)  # too old: skip, wait for the next one
    return False


class Routines:
    def __init__(self, path, run_callback, on_change=None):
        self.path, self.run_callback, self.on_change = path, run_callback, on_change
        self.lock = threading.Lock()
        try:
            with open(path, encoding="utf-8-sig") as f:  # -sig: a file saved with a BOM still loads
                self.items = json.load(f)
        except OSError:
            self.items = []
        except ValueError:  # unreadable: keep a copy so starting empty can't destroy the original
            import shutil
            shutil.copyfile(path, path + ".corrupt")
            self.items = []
        self._stop = threading.Event()

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        if self.on_change:
            self.on_change()

    def public(self):
        now = dt.datetime.now()
        out = []
        for r in self.items:
            last = dt.datetime.fromisoformat(r["last_run"]) if r.get("last_run") else None
            nxt = next_run(r["schedule"], last, now) if r.get("enabled", True) else None
            out.append({**r, "when": describe(r["schedule"]),
                        "next": nxt.strftime("%a %d %b %H:%M") if nxt else None})
        return out

    def find(self, name_or_id):
        q = str(name_or_id).strip().lower()
        for r in self.items:
            if r["id"] == q or r["name"].lower() == q:
                return r
        hits = [r for r in self.items if q and q in r["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        raise ValueError(f"no routine called '{name_or_id}'" if not hits else
                         f"'{name_or_id}' matches several routines: {', '.join(r['name'] for r in hits)}")

    def create(self, name, task, when):
        sched = parse_schedule(when)
        name = " ".join(name.split())[:60] or "Routine"
        with self.lock:
            if any(r["name"].lower() == name.lower() for r in self.items):
                raise ValueError(f"there is already a routine called '{name}'")
            r = {"id": uuid.uuid4().hex[:8], "name": name, "task": task.strip(), "schedule": sched,
                 "schedule_text": when, "enabled": True, "created": dt.datetime.now().isoformat(timespec="seconds"),
                 "last_run": None, "last_result": "", "runs": 0}
            self.items.append(r)
            self._save()
        return r

    def update(self, name_or_id, **changes):
        with self.lock:
            r = self.find(name_or_id)
            if "when" in changes and changes["when"] is not None:
                r["schedule"] = parse_schedule(changes.pop("when"))
                r["schedule_text"] = describe(r["schedule"])
                r["created"] = dt.datetime.now().isoformat(timespec="seconds")  # don't fire for past slots
            for k in ("name", "task", "enabled", "phone"):
                if changes.get(k) is not None:
                    r[k] = changes[k]
            r.update(changes.get("extra") or {})
            self._save()
            return r

    def delete(self, name_or_id):
        with self.lock:
            r = self.find(name_or_id)
            self.items.remove(r)
            self._save()
            return r

    def mark_ran(self, rid, result, keep_report=True):
        """keep_report=False (e.g. 'nothing new') keeps the previous report for the next comparison."""
        with self.lock:
            for r in self.items:
                if r["id"] == rid:
                    r["last_run"] = dt.datetime.now().isoformat(timespec="seconds")
                    r["last_result"] = (result or "").strip()[:400]
                    if keep_report and result:
                        r["last_report"] = result.strip()[:4000]
                    r["runs"] = r.get("runs", 0) + 1
            self._save()

    # ----- scheduler -----
    def check(self, now=None, starting=False):
        now = now or dt.datetime.now()
        due = [r for r in list(self.items) if is_due(r, now, starting)]
        for r in due:
            # mark first, so a slow run is never started twice
            with self.lock:
                r["last_run"] = now.isoformat(timespec="seconds")
                self._save()
            self.run_callback(r, "schedule")
        return due

    def start(self):
        def loop():
            self.check(starting=True)
            while not self._stop.wait(20):
                try:
                    self.check()
                except Exception:  # noqa: BLE001 - the scheduler must keep running
                    time.sleep(5)
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    # ----- tools for the model -----
    def register(self, tools, preview_when):
        s = {"type": "string"}
        add = lambda *a, **k: tools.add_tool(*a, group="routines", **k)  # noqa: E731
        add("create_routine", "Save a routine: a task you will do again later, when the user clicks its button "
            "or automatically on a schedule. task = clear instructions to your future self (what to do and "
            "what to report). when = 'manual' (button only), 'every Monday 8:00', 'every day 7:30', "
            "'weekdays 16:00', 'every 30 minutes' or 'at startup'.",
            {"name": s, "task": s, "when": s}, ["name", "task", "when"], True, self._create_tool,
            preview=preview_when)
        add("list_routines", "List saved routines, when they run and their last result.", {}, [], False,
            self._list_tool)
        add("run_routine", "Run a saved routine now.", {"name": s}, ["name"], False, self._run_tool)
        add("change_routine", "Change a routine: new task, new when, enabled true/false to pause/resume, "
            "send_to_phone true/false to also send its results to the user's phone.",
            {"name": s, "task": s, "when": s, "enabled": {"type": "boolean"}, "send_to_phone": {"type": "boolean"}},
            ["name"], True, self._change_tool, preview=preview_when)
        add("delete_routine", "Delete a routine.", {"name": s}, ["name"], True, self._delete_tool)

    def _create_tool(self, name, task, when):
        try:
            r = self.create(name, task, when)
        except ValueError as e:
            return f"ERROR: {e}"
        return f"Saved routine '{r['name']}': {describe(r['schedule'])}. The user can also run it with its button."

    def _list_tool(self):
        if not self.items:
            return "No routines yet."
        return "\n".join(f"- {r['name']} ({r['when']}{', paused' if not r.get('enabled', True) else ''}"
                         f"{', sends to phone' if r.get('phone') else ''}{', built-in' if r.get('builtin') else ''}"
                         f"{', next ' + r['next'] if r.get('next') else ''}): {r['task'][:120]}"
                         f"{' | last result: ' + r['last_result'][:120] if r.get('last_result') else ''}"
                         for r in self.public())

    def _run_tool(self, name):
        try:
            r = self.find(name)
        except ValueError as e:
            return f"ERROR: {e}"
        self.run_callback(r, "you asked")
        return f"Started routine '{r['name']}'. It runs right after this answer."

    def _change_tool(self, name, task=None, when=None, enabled=None, send_to_phone=None):
        try:
            r = self.update(name, task=task, when=when, enabled=enabled, phone=send_to_phone)
        except ValueError as e:
            return f"ERROR: {e}"
        return (f"Changed '{r['name']}': {describe(r['schedule'])}"
                f"{'' if r.get('enabled', True) else ' (paused)'}"
                f"{', results also go to the phone' if r.get('phone') else ''}.")

    def _delete_tool(self, name):
        try:
            r = self.delete(name)
        except ValueError as e:
            return f"ERROR: {e}"
        return f"Deleted routine '{r['name']}'."
