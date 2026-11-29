"""Timetable watcher (from MacKur): notices changes in your KRÉTA timetable.

Nova's "Timetable changes" routine runs check() every 30 minutes. It reads the next
7 days from KRÉTA and compares them with the previous check (plain code, no AI, so it
can't miss or invent a change): cancelled lessons, substitute teachers, room changes,
moved lessons, new tests, and lessons that were added or removed. Lessons that have
already started are ignored. The routine shows the changes, pops up and sends them to
your phone.
"""
import json
import os
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import digest
import kreta

SNAP = Path(os.path.dirname(os.path.abspath(__file__))) / "data" / "timetable_snapshot.json"
INTERVAL_MIN = 30
DAYS = 7
DAY_NAMES = ["Mon (H)", "Tue (K)", "Wed (Sze)", "Thu (Cs)", "Fri (P)", "Sat (Szo)", "Sun (V)"]
_lock = threading.Lock()


def _load():
    try:
        return json.loads(SNAP.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(d):
    SNAP.parent.mkdir(parents=True, exist_ok=True)
    SNAP.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _future(l, now):
    return (l["date"], l["start"]) > (now.date().isoformat(), now.strftime("%H:%M"))


def _label(l):
    d = date.fromisoformat(l["date"])
    num = f"{l['num']}. óra " if l.get("num") is not None else ""
    return f"**{DAY_NAMES[d.weekday()]} {d:%m.%d}** {num}{l['start']} {l['subject']}"


def diff(old_lessons, window, new_lessons, now, keys_out=None):
    """Return a list of texts describing what changed. Keys of reported tests/substitutes/cancellations
    are added to keys_out, so the daily report (digest.py) won't repeat them."""
    keys_out = [] if keys_out is None else keys_out
    w_from, w_to = window
    in_window = lambda l: w_from <= l["date"] < w_to
    by_uid = {l["uid"]: l for l in old_lessons if l["uid"]}
    by_slot = {(l["date"], l["num"]): l for l in old_lessons if l.get("num") is not None}
    new_uids = {l["uid"] for l in new_lessons if l["uid"]}
    matched, changes = set(), []
    for n in new_lessons:
        if not in_window(n) or not _future(n, now):
            continue
        o = by_uid.get(n["uid"]) if n["uid"] else None
        if o is None and n.get("num") is not None:
            # same day + lesson number, but only if that old lesson really disappeared
            o = by_slot.get((n["date"], n["num"]))
            if o is not None and (id(o) in matched or (o["uid"] and o["uid"] in new_uids)):
                o = None
        key = (n["date"], n["start"])
        if o is None:
            changes.append((key, f"🆕 {_label(n)} — new lesson (room {n['room'] or '-'}, {n['teacher'] or '-'})"))
            keys_out.extend(digest.keys_for(n))
            continue
        matched.add(id(o))
        bits = []
        if n["cancelled"] and not o["cancelled"]:
            bits.append("❌ **CANCELLED (elmarad)**")
        if o["cancelled"] and not n["cancelled"]:
            bits.append("✅ back on (not cancelled anymore)")
        if n["subject"] != o["subject"]:
            bits.append(f"📚 subject changed: {o['subject']} → **{n['subject']}**")
        if n["substitute"] and n["substitute"] != o["substitute"]:
            bits.append(f"👤 substitute teacher (helyettes): **{n['substitute']}**")
        elif o["substitute"] and not n["substitute"]:
            bits.append("👤 no substitute anymore")
        if n["room"] != o["room"]:
            bits.append(f"🚪 room changed: {o['room'] or '-'} → **{n['room'] or '-'}**")
        if (n["start"], n["end"]) != (o["start"], o["end"]):
            bits.append(f"🕒 time changed: {o['start']}–{o['end']} → **{n['start']}–{n['end']}**")
        if n["test"] and not o["test"]:
            bits.append("📝 **new announced test (számonkérés)**")
        if bits:
            changes.append((key, f"{_label(n)} — " + "; ".join(bits)))
            keys_out.extend(k for k in digest.keys_for(n) if k not in digest.keys_for(o))
    for o in old_lessons:
        if id(o) not in matched and in_window(o) and _future(o, now) and o["date"] >= now.date().isoformat():
            changes.append(((o["date"], o["start"]), f"🗑 {_label(o)} — removed from the timetable"))
    return [t for _, t in sorted(changes)]


def check(now=None):
    """Fetch the timetable, compare with last time. Returns (changes, keys); the caller reports them
    and then calls digest.mark_seen(keys) so the daily report won't repeat them. Raises on KRÉTA errors."""
    with _lock:
        now = now or datetime.now()
        start = now.date()
        window = [start.isoformat(), (start + timedelta(days=DAYS)).isoformat()]
        snap = _load()
        try:
            new = kreta.lessons(start, DAYS)
        except Exception as e:
            snap.update({"last_check": now.isoformat(timespec="seconds"), "last_error": str(e)})
            _save(snap)
            raise
        first_time = "lessons" not in snap
        # Only compare the days both checks cover (today .. end of the OLD window).
        overlap = [window[0], snap.get("window", window)[1]]
        keys = []
        changes = [] if first_time else diff(snap["lessons"], overlap, new, now, keys)
        snap = {"window": window, "lessons": new, "last_check": now.isoformat(timespec="seconds"), "last_error": "",
                "last_changes": changes or snap.get("last_changes", []),
                "last_change_time": now.isoformat(timespec="seconds") if changes else snap.get("last_change_time")}
        _save(snap)
    return changes, keys


def report():
    """For the routine: text to show/send, or None when nothing changed (or on the first, baseline check)."""
    changes, keys = check()
    if not changes:
        return None
    digest.mark_seen(keys)   # the daily report won't repeat these
    return "📅 **Timetable change in KRÉTA**\n" + "\n".join(f"• {c}" for c in changes)


def status():
    s = _load()
    return {"active": kreta.status()["connected"], "last_check": s.get("last_check"), "last_error": s.get("last_error", ""),
            "last_changes": s.get("last_changes", []), "last_change_time": s.get("last_change_time"),
            "interval_min": INTERVAL_MIN}
