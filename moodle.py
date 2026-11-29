"""Read-only connection to your school Moodle, using Moodle's official app API
(the same one the Moodle mobile app uses).

Your password is used once to get an access key ("token") and is never saved.
The token is stored encrypted (secretstore.py); Disconnect in Settings removes it.
"""
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime

import secretstore
from docs import to_text

SITE = "https://moodle.njszki.hu"
UA = {"User-Agent": "Nova-assistant"}
MAX_CHARS = 20000


class MoodleError(Exception):
    pass


# ---------- connection ----------

def _post(url, params, timeout=30):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data, UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def status():
    s = secretstore.load("moodle")
    if not s:
        return {"connected": False}
    return {"connected": True, "site": s.get("sitename"), "user": s.get("fullname")}


def login(username, password):
    r = _post(f"{SITE}/login/token.php",
              {"username": username, "password": password, "service": "moodle_mobile_app"})
    if "token" not in r:
        raise MoodleError(r.get("error") or "Login failed")
    info = _post(f"{SITE}/webservice/rest/server.php",
                 {"wstoken": r["token"], "wsfunction": "core_webservice_get_site_info",
                  "moodlewsrestformat": "json"})
    if "userid" not in info:
        raise MoodleError(info.get("message") or "Could not read your Moodle profile")
    secretstore.save("moodle", {"token": r["token"], "userid": info["userid"],
                                "fullname": info.get("fullname"), "sitename": info.get("sitename")})
    return status()


def logout():
    secretstore.delete("moodle")


def _secret():
    s = secretstore.load("moodle")
    if not s:
        raise MoodleError("Moodle isn't connected. Tell the user to connect it in Settings > Accounts.")
    return s


def _flatten(prefix, value, out):
    if isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _flatten(f"{prefix}[{i}]", v, out)
    elif isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}[{k}]", v, out)
    else:
        out[prefix] = value


def call(function, **params):
    s = _secret()
    flat = {"wstoken": s["token"], "wsfunction": function, "moodlewsrestformat": "json"}
    for k, v in params.items():
        _flatten(k, v, flat)
    r = _post(f"{SITE}/webservice/rest/server.php", flat)
    if isinstance(r, dict) and r.get("exception"):
        if r.get("errorcode") in ("invalidtoken", "accessexception"):
            raise MoodleError("Moodle login has expired. Tell the user to connect Moodle again in Settings > Accounts.")
        raise MoodleError(r.get("message") or r.get("errorcode"))
    return r


# ---------- helpers ----------

def _date(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "no date"


def _plain(html_text):
    return to_text("x.html", (html_text or "").encode()).strip()


def _clip(t):
    return t if len(t) <= MAX_CHARS else t[:MAX_CHARS] + f"\n... [cut off, {len(t) - MAX_CHARS} more characters]"


def _courses():
    return call("core_enrol_get_users_courses", userid=_secret()["userid"])


# ---------- tools Nova can use ----------

def moodle_courses():
    cs = _courses()
    if not cs:
        return "You aren't enrolled in any courses."
    return "Your Moodle courses:\n" + "\n".join(
        f"- [id {c['id']}] {c['fullname']}" + (f"  (progress {round(c['progress'])}%)" if c.get("progress") is not None else "")
        for c in cs)


def moodle_course_contents(course_id):
    sections = call("core_course_get_contents", courseid=int(course_id))
    lines = []
    for sec in sections:
        mods = [m for m in sec.get("modules", []) if m.get("uservisible", True)]
        if not mods and not sec.get("summary"):
            continue
        lines.append(f"\n## {sec.get('name') or 'Section'}")
        if sec.get("summary"):
            lines.append(_plain(sec["summary"])[:500])
        for m in mods:
            lines.append(f"- {m['name']}  ({m['modname']})")
            if m.get("description"):
                lines.append("    " + _plain(m["description"])[:300].replace("\n", " "))
            for f in m.get("contents", []) or []:
                if f.get("type") == "file" and f.get("fileurl"):
                    lines.append(f"    file: {f['filename']}  url: {f['fileurl']}")
    return _clip("Course contents:" + "\n".join(lines) if lines else "This course has no visible content.")


def moodle_assignments(course_id=""):
    ids = [int(course_id)] if str(course_id).strip() else [c["id"] for c in _courses()]
    r = call("mod_assign_get_assignments", courseids=ids)
    lines = []
    for c in r.get("courses", []):
        for a in c.get("assignments", []):
            lines.append(f"- [{c['fullname']}] {a['name']} - due {_date(a.get('duedate'))}"
                         + (f"\n    {_plain(a.get('intro'))[:400]}" if a.get("intro") else ""))
    return _clip("Assignments:\n" + "\n".join(lines) if lines else "No assignments found.")


def deadline_items(days_ahead=60):
    """Upcoming Moodle deadlines as simple dicts: when (datetime), name, course."""
    now = int(time.time())
    r = call("core_calendar_get_action_events_by_timesort",
             timesortfrom=now, timesortto=now + days_ahead * 86400, limitnum=50)
    out = []
    for e in r.get("events", []):
        when = e.get("timesort") or e.get("timestart")
        if when:
            out.append({"when": datetime.fromtimestamp(when), "name": e["name"],
                        "course": (e.get("course") or {}).get("fullname", "")})
    return sorted(out, key=lambda x: x["when"])


def moodle_deadlines():
    now = int(time.time())
    r = call("core_calendar_get_action_events_by_timesort",
             timesortfrom=now - 14 * 86400, timesortto=now + 60 * 86400, limitnum=40)
    ev = r.get("events", [])
    if not ev:
        return "No upcoming deadlines in Moodle."
    out = []
    for e in ev:
        when = e.get("timesort") or e.get("timestart")
        tag = "OVERDUE " if when and when < now else ""
        course = (e.get("course") or {}).get("fullname", "")
        out.append(f"- {tag}{_date(when)}  {e['name']}  [{course}]")
    return "Deadlines (from 2 weeks ago to 2 months ahead):\n" + "\n".join(out)


def moodle_grades():
    r = call("gradereport_overview_get_course_grades", userid=_secret()["userid"])
    names = {c["id"]: c["fullname"] for c in _courses()}
    rows = [f"- {names.get(g['courseid'], g['courseid'])}: {g.get('grade') or '-'}" for g in r.get("grades", [])]
    return "Course grades:\n" + "\n".join(rows) if rows else "No grades available."


def moodle_read_file(url):
    url = url.strip()
    if not url.startswith(SITE + "/"):
        return f"Only files from {SITE} can be read."
    url = url.replace("/pluginfile.php/", "/webservice/pluginfile.php/").replace(
        "/webservice/webservice/", "/webservice/")
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(f"{url}{sep}token={_secret()['token']}", headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read(30 * 1024 * 1024)
    name = urllib.parse.unquote(url.split("?")[0].rsplit("/", 1)[-1])
    if data[:1] == b"{" and b"errorcode" in data[:300]:
        return "Moodle refused to send this file: " + data[:300].decode("utf-8", "replace")
    text = to_text(name, data)
    return _clip(f"{name}:\n{text}") if text is not None else f"{name} isn't a readable text/PDF/Word/PowerPoint file."


FUNCS = {f.__name__: f for f in (moodle_courses, moodle_course_contents, moodle_assignments,
                                 moodle_deadlines, moodle_grades, moodle_read_file)}


def run(name, args):
    try:
        return FUNCS[name](**(args or {}))
    except MoodleError as e:
        return str(e)
    except Exception as e:
        return f"Moodle error: {e}"


def _tool(name, desc, required=(), **params):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "required": list(required),
                       "properties": {k: {"type": "string", "description": v} for k, v in params.items()}}}}


SCHEMAS = [
    _tool("moodle_courses", "List the user's school Moodle courses with their ids."),
    _tool("moodle_course_contents", "Show the sections, activities and files of one Moodle course.",
          required=["course_id"], course_id="Course id from moodle_courses"),
    _tool("moodle_assignments", "List assignments with due dates and instructions.",
          course_id="Optional course id; leave empty for all courses"),
    _tool("moodle_deadlines", "List upcoming (and recently overdue) deadlines from the Moodle calendar."),
    _tool("moodle_grades", "Show the user's overall grade in each Moodle course."),
    _tool("moodle_read_file", "Download a file from Moodle (PDF, Word, PowerPoint, text) and read its text.",
          required=["url"], url="The file url shown by moodle_course_contents"),
]


def prompt():
    s = status()
    if not s["connected"]:
        return ""
    return (f"\n\nThe user's school Moodle ({s['site']}) is connected as {s['user']}. Use the moodle_* tools "
            "to look up their courses, materials, assignments, deadlines and grades; read course files "
            "with moodle_read_file. Course content may be in Hungarian; answer in the language the user writes in.")
