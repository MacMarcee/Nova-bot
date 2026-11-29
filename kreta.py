"""Read-only connection to e-KRÉTA (timetable, homework, announced tests, grades).

KRÉTA has no official public API. This uses the same login as the official
KRÉTA student app (OAuth2 + PKCE at idp.e-kreta.hu), based on the open-source
kreta-tui project (github.com/aronkv/kreta-tui). KRÉTA may change it at any time.

Your password is used once to log in and is never saved. Only the access tokens
are stored, encrypted (secretstore.py). Disconnect in Settings removes them.
"""
import base64
import hashlib
import html
import http.cookiejar
import json
import re
import secrets as rnd
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
import secretstore

IDP = "https://idp.e-kreta.hu"
CLIENT_ID = "kreta-ellenorzo-student-mobile-ios"
REDIRECT_URI = "https://mobil.e-kreta.hu/ellenorzo-student/prod/oauthredirect"
SCOPE = ("openid email offline_access kreta-ellenorzo-webapi.public kreta-eugyintezes-webapi.public "
         "kreta-fileservice-webapi.public kreta-mobile-global-webapi.public kreta-dkt-webapi.public "
         "kreta-ier-webapi.public")
BROWSER_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
TOKEN_UA = "eKretaStudent/264745 CFNetwork/1494.0.7 Darwin/23.4.0"
API_UA = "hu.ekreta.student/1.0.5/Android/0/0"
MAX_CHARS = 20000
_pending = {}  # PKCE verifier waiting for a browser login


class KretaError(Exception):
    pass


def _tok(n):
    return base64.urlsafe_b64encode(rnd.token_bytes(n)).rstrip(b"=").decode()


# ---------- school search ----------

def search_schools(query):
    q = query.strip()
    if len(q) < 3:
        return []
    req = urllib.request.Request(f"{IDP}/logininstituteselector?searchValue={urllib.parse.quote(q)}",
                                 headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        page = r.read().decode("utf-8", "replace")
    out = []
    for code, text in re.findall(r'data-val="([^"]*)"[^>]*>([^<]*)</a>', page):
        code, text = html.unescape(code), html.unescape(text.strip())
        if code:
            name = text.rsplit(" (", 1)[0] if text.endswith(")") else text
            out.append({"code": code, "name": name, "label": text})
    return out[:15]


# ---------- login ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _authorize_url():
    verifier = _tok(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = urllib.parse.urlencode({
        "prompt": "login", "nonce": _tok(32), "response_type": "code", "code_challenge_method": "S256",
        "scope": SCOPE, "code_challenge": challenge, "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID, "state": _tok(16)})
    return verifier, f"{IDP}/connect/authorize?{q}"


def _code_from(url):
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    return (q.get("code") or [None])[0]


def _follow(opener, req):
    """Walk redirects by hand; stop when KRÉTA sends us to the app's redirect address with the code."""
    for _ in range(12):
        try:
            with opener.open(req, timeout=30) as r:
                return None, r.geturl(), r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                return None, e.geturl(), e.read().decode("utf-8", "replace")
            nxt = urllib.parse.urljoin(req.full_url, e.headers.get("Location", ""))
            if nxt.startswith(REDIRECT_URI):
                code = _code_from(nxt)
                if not code:
                    raise KretaError("KRÉTA redirected without a login code.")
                return code, nxt, ""
            req = urllib.request.Request(nxt, headers={"User-Agent": BROWSER_UA})
    raise KretaError("Too many redirects during KRÉTA login.")


def _attr(page, name):
    m = re.search(rf'name="{re.escape(name)}"[^>]*?value="([^"]*)"', page)
    return html.unescape(m.group(1)) if m else None


def login(institute_code, username, password):
    verifier, auth_url = _authorize_url()
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect)
    _, login_url, page = _follow(opener, urllib.request.Request(auth_url, headers={"User-Agent": BROWSER_UA}))
    token = _attr(page, "__RequestVerificationToken")
    if not token:
        raise KretaError("Couldn't find the KRÉTA login form (KRÉTA may have changed its site). "
                         "Try 'Log in with browser' instead.")
    form = urllib.parse.urlencode({
        "ReturnUrl": _attr(page, "ReturnUrl") or "", "IsTemporaryLogin": "False", "UserName": username,
        "Password": password, "InstituteCode": institute_code, "loginType": "InstituteLogin",
        "ClientId": "", "__RequestVerificationToken": token}).encode()
    req = urllib.request.Request(f"{IDP}/account/login", data=form, headers={
        "User-Agent": BROWSER_UA, "Referer": login_url, "Origin": IDP,
        "Content-Type": "application/x-www-form-urlencoded"})
    code, _, body = _follow(opener, req)
    if not code:
        m = re.search(r'(?s)class="[^"]*validation-summary-errors[^"]*"[^>]*>(.*?)</div>', body)
        if m:
            raise KretaError(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).split()))
        cb = re.search(r"""(/connect/authorize/callback\?[^"'\s<>]+)""", body)
        if cb:
            code, _, _ = _follow(opener, urllib.request.Request(IDP + html.unescape(cb.group(1)),
                                                                headers={"User-Agent": BROWSER_UA}))
        if not code:
            if "g-recaptcha" in body or "data-sitekey" in body:
                raise KretaError("KRÉTA is asking for a captcha. Use 'Log in with browser' instead.")
            raise KretaError("KRÉTA login failed. Check your details, or try 'Log in with browser'.")
    return _save(_token({"code": code, "code_verifier": verifier, "redirect_uri": REDIRECT_URI,
                         "client_id": CLIENT_ID, "grant_type": "authorization_code"}))


def browser_login_start():
    verifier, url = _authorize_url()
    _pending["verifier"] = verifier
    return url


def browser_login_finish(pasted_url):
    code = _code_from(pasted_url.strip())
    if not code or "verifier" not in _pending:
        raise KretaError("That address doesn't contain a login code. Copy the full address of the page you "
                         "land on after logging in (it starts with https://mobil.e-kreta.hu/...).")
    return _save(_token({"code": code, "code_verifier": _pending.pop("verifier"), "redirect_uri": REDIRECT_URI,
                         "client_id": CLIENT_ID, "grant_type": "authorization_code"}))


def _token(form):
    req = urllib.request.Request(f"{IDP}/connect/token", data=urllib.parse.urlencode(form).encode(),
                                 headers={"User-Agent": TOKEN_UA, "Accept": "*/*",
                                          "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            t = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            t = json.loads(e.read())
        except Exception:
            raise KretaError(f"KRÉTA token request failed (HTTP {e.code}).")
    if t.get("error") or not t.get("access_token"):
        raise KretaError(f"KRÉTA refused the login: {t.get('error_description') or t.get('error') or 'no token'}")
    payload = t["access_token"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return {"access_token": t["access_token"], "refresh_token": t.get("refresh_token", ""),
            "expires_at": time.time() + int(t.get("expires_in") or 1800),
            "institute_code": claims.get("kreta:institute_code", ""), "username": claims.get("kreta:user_name", "")}


def _save(s, old=None):
    old = old or {}
    for k in ("institute_code", "username", "refresh_token", "name", "school"):
        if not s.get(k) and old.get(k):
            s[k] = old[k]
    secretstore.save("kreta", s)
    if not s.get("name"):  # fill in the student's name and school once
        try:
            info = _get("TanuloAdatlap")
            s["name"], s["school"] = info.get("Nev", ""), info.get("IntezmenyNev", "")
            secretstore.save("kreta", s)
        except Exception:
            pass
    return status()


def status():
    s = secretstore.load("kreta")
    if not s:
        return {"connected": False}
    return {"connected": True, "user": s.get("name") or s.get("username"), "school": s.get("school") or s.get("institute_code")}


def logout():
    s = secretstore.load("kreta")
    if s:
        try:  # tell KRÉTA to cancel the token too (best effort)
            urllib.request.urlopen(urllib.request.Request(f"{IDP}/connect/revocation", data=urllib.parse.urlencode(
                {"token": s.get("refresh_token", ""), "token_type_hint": "refresh_token", "client_id": CLIENT_ID}).encode(),
                headers={"User-Agent": TOKEN_UA, "Content-Type": "application/x-www-form-urlencoded"}), timeout=15)
        except Exception:
            pass
    secretstore.delete("kreta")


# ---------- API ----------

def _session(force_refresh=False):
    s = secretstore.load("kreta")
    if not s:
        raise KretaError("KRÉTA isn't connected. Tell the user to connect it in Settings > Accounts.")
    if force_refresh or time.time() + 30 >= s.get("expires_at", 0):
        try:
            new = _token({"refresh_token": s["refresh_token"], "institute_code": s["institute_code"],
                          "client_id": CLIENT_ID, "grant_type": "refresh_token", "refresh_user_data": "false"})
        except KretaError:
            raise KretaError("KRÉTA login has expired. Tell the user to connect KRÉTA again in Settings > Accounts.")
        _save(new, old=s)
        s = secretstore.load("kreta")
    return s


def _get(path):
    for attempt in range(2):
        s = _session(force_refresh=attempt > 0)
        req = urllib.request.Request(f"https://{s['institute_code']}.e-kreta.hu/ellenorzo/V3/Sajat/{path}",
                                     headers={"User-Agent": API_UA, "Authorization": f"Bearer {s['access_token']}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 401 and attempt == 0:
                continue
            raise KretaError(f"KRÉTA returned HTTP {e.code} for {path.split('?')[0]}.")


def _dt(s):
    """KRÉTA times are usually UTC ('...Z'); show them in local time."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone() if d.tzinfo else d.replace(tzinfo=timezone.utc).astimezone()


def _sub(x, *path):
    for k in path:
        x = (x or {}).get(k) if isinstance(x, dict) else None
    return (x or "").strip() if isinstance(x, str) else (x if x is not None else "")


def _plain(t):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", t or "")).split())


def _clip(t):
    return t if len(t) <= MAX_CHARS else t[:MAX_CHARS] + "\n... [cut off]"


def _parse_day(s):
    s = (s or "").strip().lower()
    today = date.today()
    if s in ("", "today", "ma"):
        return today
    if s in ("tomorrow", "holnap"):
        return today + timedelta(days=1)
    return date.fromisoformat(s)


HU_DAYS = ["Monday (hétfő)", "Tuesday (kedd)", "Wednesday (szerda)", "Thursday (csütörtök)",
           "Friday (péntek)", "Saturday (szombat)", "Sunday (vasárnap)"]


def homework_items(days_back=14):
    """Homework as simple dicts: due (date), subject, text."""
    since = date.today() - timedelta(days=days_back)
    out = []
    for h in _get(f"HaziFeladatok?datumTol={since.isoformat()}") or []:
        due = _dt(h.get("HataridoDatuma"))
        out.append({"due": due.date().isoformat() if due else "", "subject": _sub(h, "Tantargy", "Nev") or _sub(h, "TantargyNeve"),
                    "text": _plain(h.get("Szoveg"))})
    return out


def test_topics():
    """Announced tests keyed by (date, lesson number) -> topic text."""
    out = {}
    for e in _get("BejelentettSzamonkeresek") or []:
        d = _dt(e.get("Datum"))
        if d:
            out[(d.date().isoformat(), e.get("OrarendiOraOraszama"))] = _sub(e, "Temaja") or _sub(e, "Modja", "Leiras")
    return out


def lessons(start, days):
    """Timetable as simple dicts (used by the timetable-change watcher)."""
    iso = lambda d: datetime(d.year, d.month, d.day).astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    out = []
    for l in _get(f"OrarendElemek?datumTol={iso(start)}&datumIg={iso(start + timedelta(days=days))}") or []:
        st, en = _dt(l.get("KezdetIdopont")), _dt(l.get("VegIdopont"))
        if not st:
            continue
        out.append({
            "uid": str(l.get("Uid") or ""),
            "date": st.date().isoformat(),
            "num": l.get("Oraszam"),
            "start": st.strftime("%H:%M"),
            "end": en.strftime("%H:%M") if en else "",
            "subject": _sub(l, "Tantargy", "Nev") or _sub(l, "Nev"),
            "room": _sub(l, "TeremNeve").replace("_", " "),
            "teacher": _sub(l, "TanarNeve"),
            "substitute": _sub(l, "HelyettesTanarNeve"),
            "cancelled": _sub(l, "Allapot", "Nev") == "Elmaradt",
            "test": bool(_sub(l, "BejelentettSzamonkeresUid") or l.get("BejelentettSzamonkeresUids")),
        })
    return out


# ---------- tools Nova can use ----------

def kreta_timetable(start_date="", days="7"):
    start = _parse_day(start_date)
    n = max(1, min(31, int(days or 7)))
    iso = lambda d: datetime(d.year, d.month, d.day).astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    items = _get(f"OrarendElemek?datumTol={iso(start)}&datumIg={iso(start + timedelta(days=n))}")
    if not items:
        return f"No lessons in KRÉTA from {start} for {n} day(s) (weekend or holiday?)."
    items.sort(key=lambda l: l.get("KezdetIdopont") or "")
    out, day = [], None
    for l in items:
        st, en = _dt(l.get("KezdetIdopont")), _dt(l.get("VegIdopont"))
        if not st:
            continue
        if st.date() != day:
            day = st.date()
            out.append(f"\n## {HU_DAYS[day.weekday()]} {day}")
        subject = _sub(l, "Tantargy", "Nev") or _sub(l, "Nev")
        extra = []
        if _sub(l, "Allapot", "Nev") == "Elmaradt":
            extra.append("CANCELLED (elmaradt)")
        if _sub(l, "HelyettesTanarNeve"):
            extra.append(f"substitute teacher (helyettes): {_sub(l, 'HelyettesTanarNeve')}")
        if _sub(l, "BejelentettSzamonkeresUid") or l.get("BejelentettSzamonkeresUids"):
            extra.append("announced test (számonkérés)")
        if _sub(l, "HaziFeladatUid"):
            extra.append("has homework")
        if _sub(l, "TanuloJelenlet", "Nev") == "Hianyzas":
            extra.append("you were absent")
        num = l.get("Oraszam")
        end_s = en.strftime("%H:%M") if en else "?"
        out.append(f"- {str(num) + '. ' if num is not None else ''}{st:%H:%M}-{end_s} {subject}"
                   f" | room: {_sub(l, 'TeremNeve').replace('_', ' ') or '-'} | teacher: {_sub(l, 'TanarNeve') or '-'}"
                   + (f" | topic: {_sub(l, 'Tema')}" if _sub(l, "Tema") else "")
                   + (f" | {'; '.join(extra)}" if extra else ""))
    return _clip("KRÉTA timetable (órarend):" + "\n".join(out))


def kreta_homework(days_back="7"):
    since = date.today() - timedelta(days=max(0, min(60, int(days_back or 7))))
    items = _get(f"HaziFeladatok?datumTol={since.isoformat()}")
    if not items:
        return "No homework in KRÉTA."
    items.sort(key=lambda h: h.get("HataridoDatuma") or "")
    rows = []
    for h in items:
        due = _dt(h.get("HataridoDatuma"))
        rows.append(f"- due {due:%Y-%m-%d %a} | {_sub(h, 'Tantargy', 'Nev') or _sub(h, 'TantargyNeve')} | "
                    f"{_plain(h.get('Szoveg'))[:400]} (teacher: {_sub(h, 'RogzitoTanarNeve') or '-'})"
                    if due else f"- {_plain(h.get('Szoveg'))[:400]}")
    return _clip("KRÉTA homework (házi feladatok):\n" + "\n".join(rows))


def kreta_tests():
    items = _get("BejelentettSzamonkeresek")
    today = date.today()
    items = [e for e in items if (_dt(e.get("Datum")) or datetime.max.replace(tzinfo=timezone.utc)).date() >= today - timedelta(days=1)]
    if not items:
        return "No upcoming announced tests in KRÉTA."
    items.sort(key=lambda e: e.get("Datum") or "")
    rows = []
    for e in items:
        d = _dt(e.get("Datum"))
        rows.append(f"- {d:%Y-%m-%d %a} lesson {e.get('OrarendiOraOraszama') or '?'} | "
                    f"{_sub(e, 'Tantargy', 'Nev') or _sub(e, 'TantargyNeve')} | {_sub(e, 'Modja', 'Leiras') or 'test'}: "
                    f"{_sub(e, 'Temaja') or '-'} (teacher: {_sub(e, 'RogzitoTanarNeve') or '-'})")
    return "Announced tests (bejelentett számonkérések):\n" + "\n".join(rows)


def kreta_grades(subject=""):
    items = _get("Ertekelesek")
    if subject.strip():
        items = [g for g in items if subject.strip().lower() in (_sub(g, "Tantargy", "Nev") or "").lower()]
    if not items:
        return "No grades found in KRÉTA" + (f" for '{subject}'." if subject.strip() else ".")
    items.sort(key=lambda g: g.get("RogzitesDatuma") or g.get("KeszitesDatuma") or "", reverse=True)
    by_subj, rows = {}, []
    for g in items:
        subj = _sub(g, "Tantargy", "Nev")
        val, weight = g.get("SzamErtek"), g.get("SulySzazalekErteke") or 100
        if isinstance(val, (int, float)) and 1 <= val <= 5 and _sub(g, "Tipus", "Nev") == "evkozi_jegy_ertekeles":
            by_subj.setdefault(subj, []).append((val, weight))
        d = _dt(g.get("RogzitesDatuma") or g.get("KeszitesDatuma"))
        rows.append(f"- {d:%Y-%m-%d} | {subj} | {_sub(g, 'SzovegesErtek') or val} (weight {weight}%)"
                    f" | {_sub(g, 'Tema') or _sub(g, 'Mod', 'Leiras') or '-'}" if d else f"- {subj} {val}")
    avgs = [f"- {s}: {sum(v * w for v, w in xs) / sum(w for _, w in xs):.2f} ({len(xs)} grades)"
            for s, xs in sorted(by_subj.items())]
    return _clip("Weighted averages (during the year):\n" + ("\n".join(avgs) or "-")
                 + "\n\nGrades, newest first:\n" + "\n".join(rows[:60]))


FUNCS = {f.__name__: f for f in (kreta_timetable, kreta_homework, kreta_tests, kreta_grades)}


def run(name, args):
    try:
        return FUNCS[name](**(args or {}))
    except KretaError as e:
        return str(e)
    except Exception as e:
        return f"KRÉTA error: {e}"


def _tool(name, desc, required=(), **params):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "required": list(required),
                       "properties": {k: {"type": "string", "description": v} for k, v in params.items()}}}}


SCHEMAS = [
    _tool("kreta_timetable", "The user's school timetable (órarend) from KRÉTA, including cancelled lessons, "
          "substitute teachers, rooms and announced tests.",
          start_date="First day: 'today', 'tomorrow' or YYYY-MM-DD (default today)",
          days="How many days to show, 1-31 (default 7)"),
    _tool("kreta_homework", "Homework (házi feladatok) from KRÉTA with due dates.",
          days_back="Also include homework given up to this many days ago (default 7)"),
    _tool("kreta_tests", "Upcoming announced tests / exams (bejelentett számonkérések) from KRÉTA."),
    _tool("kreta_grades", "The user's grades (jegyek) from KRÉTA with weighted averages per subject.",
          subject="Optional subject name to filter, e.g. 'Matematika'"),
]


def prompt():
    s = status()
    if not s["connected"]:
        return ""
    return (f"\n\nThe user's KRÉTA account (Hungarian school system, {s['school']}) is connected as {s['user']}. "
            "Use kreta_timetable for their schedule/órarend (\"what lessons do I have tomorrow?\"), kreta_homework, "
            "kreta_tests for announced tests and kreta_grades for grades. Today's date matters for these - "
            "use the current date given below. Subject names are in Hungarian; keep them as they are.")
