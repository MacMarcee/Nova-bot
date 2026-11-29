"""Learning from the user's OWN saved Instagram reels.

Instagram doesn't let apps read your saved reels without logging in, and logging Nova into the account would
risk a ban. So the user downloads their data from Instagram (Accounts Center > Your information and
permissions > Download your information > Saved, format JSON) and gives Nova the .zip (or the folder / the
saved_posts.json / .html, or just pasted links). Nova pulls the reel links out, puts them in a queue and
watches a few at a time with the normal watch_video (so the AI-only filter applies: off-topic reels are skipped).
"""
import json
import os
import re
import threading
import time
import zipfile

LINK_RE = re.compile(r"https?://(?:www\.)?(?:instagram\.com/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+"
                     r"|tiktok\.com/@[\w.-]+/video/\d+|youtube\.com/shorts/[\w-]+)", re.I)
READ_EXT = (".json", ".html", ".htm", ".txt")
MAX_FILE = 20 * 1024 * 1024
MAX_PER_RUN = 10

_lock = threading.Lock()


def normalize(link):
    link = link.split("?")[0].rstrip("/")
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(reels?|p|tv)/([\w-]+)", link, re.I)
    if m:
        kind = "reel" if m.group(1).lower().startswith("reel") else m.group(1).lower()
        return f"https://www.instagram.com/{kind}/{m.group(2)}/"
    return link


def links_in(text):
    """All reel/video links in a text, in order, without duplicates."""
    out = []
    for m in LINK_RE.finditer(text.replace("\\/", "/")):  # JSON exports escape slashes
        u = normalize(m.group(0))
        if u not in out:
            out.append(u)
    return out


def _texts_from_export(path):
    """Text of the 'saved' files in an Instagram data export (zip, folder or single file)."""
    path = os.path.expandvars(os.path.expanduser(path.strip().strip("\"'")))
    if not os.path.exists(path):
        raise ValueError(f"I can't find {path}")
    if os.path.isfile(path) and path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith(READ_EXT) and z.getinfo(n).file_size < MAX_FILE]
            saved = [n for n in names if "saved" in n.lower()] or names
            return [z.read(n).decode("utf-8", "replace") for n in saved]
    if os.path.isfile(path):
        if not path.lower().endswith(READ_EXT):
            raise ValueError("give me the Instagram export .zip, its folder, or saved_posts.json / .html")
        with open(path, encoding="utf-8", errors="replace") as f:
            return [f.read(MAX_FILE)]
    files = []
    for root, _dirs, names in os.walk(path):
        for n in names:
            full = os.path.join(root, n)
            if n.lower().endswith(READ_EXT) and os.path.getsize(full) < MAX_FILE:
                files.append(full)
    saved = [f for f in files if "saved" in f.lower()] or files
    out = []
    for f in saved[:200]:
        with open(f, encoding="utf-8", errors="replace") as fh:
            out.append(fh.read())
    return out


class SavedReels:
    def __init__(self, video, state_path):
        self.video, self.path = video, state_path

    # ----- state: {"queue": [links], "done": {link: "ai" | "off" | "error"}} -----
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d.setdefault("queue", [])
        d.setdefault("done", {})
        return d

    def _save(self, d):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)

    def status(self):
        d = self._load()
        done = list(d["done"].values())
        return {"waiting": len(d["queue"]), "ai": done.count("ai"), "off": done.count("off"),
                "failed": done.count("error")}

    def add(self, path="", links=""):
        """Queue new links from an export and/or pasted text. Returns how many were new."""
        found = []
        if path:
            for t in _texts_from_export(path):
                found += [u for u in links_in(t) if u not in found]
        if links:
            found += [u for u in links_in(links) if u not in found]
        with _lock:
            d = self._load()
            new = [u for u in found if u not in d["queue"] and u not in d["done"]]
            d["queue"] += new
            self._save(d)
        return len(found), len(new)

    def _sync_from_instagram(self, every=12 * 3600):
        """When Instagram is connected: pull new Saved reels straight from it (at most every 12 h)."""
        try:
            import igbrowser
            if not igbrowser.status()["connected"]:
                return ""
            d = self._load()
            if d["queue"] and time.time() - d.get("synced", 0) < every:
                return ""
            links = igbrowser.saved_links()
        except Exception as e:  # noqa: BLE001 - the queue still works without it
            return f"(Couldn't read your Saved reels on Instagram: {e})\n"
        with _lock:
            d = self._load()
            new = [u for u in links if u not in d["queue"] and u not in d["done"]]
            d["queue"] += new
            d["synced"] = time.time()
            self._save(d)
        return f"Checked your Instagram Saved: {len(links)} posts, {len(new)} new.\n"

    # ----- tool -----
    def learn_saved_reels(self, path="", links="", count=5):
        try:
            count = max(1, min(int(count or 5), MAX_PER_RUN))
        except (TypeError, ValueError):
            count = 5
        head = ""
        if path or links:
            try:
                found, new = self.add(path, links)
            except (ValueError, OSError, zipfile.BadZipFile) as e:
                return f"ERROR: {e}"
            if not found:
                return ("ERROR: I found no reel links there. In the Instagram export, the saved reels are in "
                        "your_instagram_activity/saved/saved_posts.json (choose JSON format when downloading).")
            head = f"Found {found} saved reel links ({new} new, {found - new} already known).\n"
        head += self._sync_from_instagram()
        with _lock:
            batch = self._load()["queue"][:count]
        if not batch:
            s = self.status()
            return head + (f"No saved reels are waiting (learned from {s['ai']} AI reels so far, skipped "
                           f"{s['off']} off-topic, {s['failed']} couldn't be opened). Give me your Instagram export "
                           "or paste links to add more.")
        ai, off, failed = [], 0, 0
        for url in batch:
            report = self.video.watch_video(url)
            if report.startswith("ERROR"):
                state, failed = "error", failed + 1
            elif "NOT LEARNABLE" in report:
                state, off = "off", off + 1
            else:
                state = "ai"
                ai.append(report[:1800])
            with _lock:
                d = self._load()
                if url in d["queue"]:
                    d["queue"].remove(url)
                d["done"][url] = state
                d.setdefault("when", {})[url] = time.strftime("%Y-%m-%d")
                self._save(d)
        left = self._load()["queue"]
        out = (head + f"Watched {len(batch)} of your saved reels: {len(ai)} about AI (saved to your knowledge), "
               f"{off} not about AI (skipped, not learned), {failed} couldn't be opened (private or deleted). "
               f"{len(left)} still waiting" + (": call learn_saved_reels again to continue." if left else "."))
        if ai:
            out += ("\n\nThe AI reels (write the best real lessons into yourself with add_rule, source = the reel "
                    "link; be skeptical of hype):\n\n" + "\n\n".join(ai))
        return out

    def register(self, tools):
        s = {"type": "string"}
        tools.add_tool("learn_saved_reels", "Learn from the user's OWN saved Instagram reels. path = their Instagram "
                       "data export (.zip, folder or saved_posts.json/.html), or links = pasted reel links; both "
                       "empty = continue the waiting queue. Watches `count` reels (default 5, max 10); only AI "
                       "reels are learned.", {"path": s, "links": s, "count": {"type": "integer"}}, [], False,
                       self.learn_saved_reels, group="video")
