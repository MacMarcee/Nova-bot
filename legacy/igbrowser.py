"""Instagram through Nova's own browser profile (the user's Edge, a separate profile in data/browser).

Connect: a visible Edge window opens on Instagram's login page and the USER logs in themselves (Nova never
sees the password). After that Nova opens the same profile hidden in the background to:
  - read the user's Saved reels (links only),
  - find reels about AI (hashtag pages),
  - give yt-dlp the session cookies so reels that need a login can be watched.

READ ONLY: Nova only opens pages and scrolls. It never likes, follows, comments, sends messages or posts,
and goes slowly (pauses like a person, a few scrolls per page, at most one browser run per minute) so the
account is not flagged. The session cookies are kept DPAPI-encrypted (secretstore) and written to a temp
file only for the moment a download needs them.
"""
import os
import random
import re
import tempfile
import threading
import time

import secretstore

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.join(HERE, "data", "browser", "instagram")
SECRET = "instagram"
IG = "https://www.instagram.com"
APP_ID = "936619743392459"  # Instagram web app id, sent by instagram.com itself on its API calls
LOGIN_WAIT = 300  # seconds the user has to log in
MIN_GAP = 60  # seconds between two background browser runs
AI_TAGS = ("aitools", "chatgpt", "promptengineering", "aiagents", "artificialintelligence", "chatgpttips",
           "localllm", "aiautomation", "claudeai", "aicoding")
LINK_RE = re.compile(r"^/(?:[\w.]+/)?(reels?|p)/([\w-]+)/?")

_lock = threading.Lock()
_last_run = [0.0]


def status():
    d = secretstore.load(SECRET) or {}
    return {"connected": bool(d.get("cookies")), "username": d.get("username", "")}


def disconnect():
    secretstore.delete(SECRET)
    import shutil
    shutil.rmtree(PROFILE, ignore_errors=True)


def _pause(a=1.2, b=2.8):
    time.sleep(random.uniform(a, b))


def _launch(p, headless):
    os.makedirs(PROFILE, exist_ok=True)
    return p.chromium.launch_persistent_context(
        PROFILE, channel="msedge", headless=headless, viewport={"width": 1280, "height": 900},
        args=["--disable-blink-features=AutomationControlled"], locale="en-US")


def _has_session(ctx):
    return any(c["name"] == "sessionid" and c["value"] for c in ctx.cookies(IG))


def _save_session(ctx, username=None):
    d = secretstore.load(SECRET) or {}
    d["cookies"] = [c for c in ctx.cookies() if "instagram.com" in c.get("domain", "")]
    if username:
        d["username"] = username
    secretstore.save(SECRET, d)


def _username(page):
    uid = next((c["value"] for c in page.context.cookies(IG) if c["name"] == "ds_user_id"), "")
    if uid:
        try:
            r = page.evaluate("""async ([uid, app]) => {
                const r = await fetch(`/api/v1/users/${uid}/info/`, {headers: {"X-IG-App-ID": app}});
                return r.ok ? (await r.json()).user.username : "";
            }""", [uid, APP_ID])
            if r:
                return r
        except Exception:  # noqa: BLE001 - fall back to the page
            pass
    try:  # the profile link in the side menu
        return page.evaluate("""() => {
            for (const a of document.querySelectorAll('a[href^="/"]')) {
                const img = a.querySelector('img'); const h = a.getAttribute('href');
                if (img && /^\\/[\\w.]+\\/$/.test(h) && !/explore|reels|direct/.test(h)) return h.slice(1, -1);
            }
            return "";
        }""")
    except Exception:  # noqa: BLE001
        return ""


def connect():
    """Visible window: the user logs in. Returns the username. Raises ValueError on timeout."""
    from playwright.sync_api import sync_playwright
    with _lock, sync_playwright() as p:
        ctx = _launch(p, headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(IG + "/accounts/login/", wait_until="domcontentloaded")
            end = time.time() + LOGIN_WAIT
            while not _has_session(ctx):
                if time.time() > end:
                    raise ValueError("no login within 5 minutes; click Connect again when you're ready")
                if page.is_closed():
                    raise ValueError("the login window was closed before logging in")
                time.sleep(1)
            _pause(2, 3)  # let Instagram finish the redirect after login
            page.goto(IG + "/", wait_until="domcontentloaded")
            _pause(2, 3)
            name = _username(page)
            _save_session(ctx, name)
            return name
        finally:
            ctx.close()


def _collect(page, scrolls):
    links = []
    for i in range(scrolls + 1):
        for h in page.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))"):
            m = LINK_RE.match(h or "")
            if m:
                kind = "reel" if m.group(1).startswith("reel") else "p"
                u = f"{IG}/{kind}/{m.group(2)}/"
                if u not in links:
                    links.append(u)
        if i < scrolls:
            page.mouse.wheel(0, random.randint(1400, 2200))
            _pause()
    return links


def _run(job):
    """One hidden browser run on the user's logged-in profile."""
    if not status()["connected"]:
        raise ValueError("Instagram isn't connected. Connect it in Settings > Instagram first.")
    from playwright.sync_api import sync_playwright
    with _lock:
        wait = MIN_GAP - (time.time() - _last_run[0])
        if wait > 0:
            time.sleep(wait)
        with sync_playwright() as p:
            ctx = _launch(p, headless=True)
            try:
                page = ctx.new_page()
                if not _has_session(ctx):
                    raise ValueError("Instagram logged Nova out. Connect it again in Settings > Instagram.")
                out = job(page)
                _save_session(ctx)  # refreshed cookies for downloads
                return out
            finally:
                ctx.close()
                _last_run[0] = time.time()


def saved_links(limit=60):
    """Links of the user's saved posts/reels, newest first."""
    def job(page):
        user = status()["username"] or _username(page)
        if not user:
            raise ValueError("couldn't find your Instagram username; connect again")
        page.goto(f"{IG}/{user}/saved/all-posts/", wait_until="domcontentloaded")
        _pause(2.5, 4)
        if "/accounts/login" in page.url:
            raise ValueError("Instagram logged Nova out. Connect it again in Settings > Instagram.")
        return _collect(page, scrolls=max(1, min(limit // 12, 8)))[:limit]
    return _run(job)


def ai_reel_links(topic="", limit=12):
    """Reels about AI from Instagram's hashtag pages (topic words become hashtags, else a random AI tag)."""
    words = re.sub(r"[^\w ]", "", topic.lower()).split()
    tags = ["".join(words)] if words else []
    tags += random.sample(AI_TAGS, 2)

    def job(page):
        links = []
        for tag in tags:
            page.goto(f"{IG}/explore/tags/{tag}/", wait_until="domcontentloaded")
            _pause(2.5, 4)
            links += [u for u in _collect(page, scrolls=1) if u not in links]
            if len(links) >= limit:
                break
        return links[:limit]
    return _run(job)


class cookie_file:
    """with cookie_file() as path: a temp Netscape cookies.txt for yt-dlp (None when not connected)."""
    def __enter__(self):
        d = secretstore.load(SECRET) or {}
        self.path = None
        if d.get("cookies"):
            fd, self.path = tempfile.mkstemp(prefix="nova_ig_", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("# Netscape HTTP Cookie File\n")
                for c in d["cookies"]:
                    dom = c["domain"]
                    exp = int(c.get("expires") or 0)
                    f.write("\t".join([dom, "TRUE" if dom.startswith(".") else "FALSE", c.get("path", "/"),
                                       "TRUE" if c.get("secure") else "FALSE", str(max(exp, 0)),
                                       c["name"], c["value"]]) + "\n")
        return self.path

    def __exit__(self, *exc):
        if self.path:
            try:
                os.remove(self.path)
            except OSError:
                pass
