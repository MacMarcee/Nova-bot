"""Send messages to your phone through a Discord webhook (from MacKur).

You create a webhook on your own Discord server (channel settings -> Integrations -> Webhooks),
paste its link into Nova (Settings > Accounts), and the Discord app on your phone notifies you.
The link is stored encrypted (secretstore.py). Anyone who has the link can post to
that channel, so keep it private. Messages pass through Discord's servers.
"""
import json
import re
import urllib.error
import urllib.request

import secretstore

WEBHOOK_RE = re.compile(r"^https://(?:(?:ptb|canary)\.)?(?:discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$")
UA = "Nova (personal study assistant, 1.0)"   # Discord rejects requests without a proper User-Agent


class PhoneError(Exception):
    pass


def _load():
    return secretstore.load("discord") or {}


def _store(d):
    secretstore.save("discord", d)


def status():
    d = _load()
    return {"connected": bool(d.get("url")), "channel": d.get("name", "")}


def connect(url):
    url = url.strip().split("?")[0]
    if not WEBHOOK_RE.match(url):
        raise PhoneError("That doesn't look like a Discord webhook link. It should start with "
                         "https://discord.com/api/webhooks/")
    try:   # reading the webhook checks the link without posting anything
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=15) as r:
            info = json.load(r)
    except urllib.error.HTTPError as e:
        raise PhoneError("Discord says this webhook doesn't exist (was it deleted?)." if e.code in (401, 404)
                         else f"Discord returned HTTP {e.code}.")
    except urllib.error.URLError as e:
        raise PhoneError(f"Couldn't reach Discord ({e.reason}).")
    d = _load()
    d.update({"url": url, "name": info.get("name", "")})
    _store(d)
    return status()


def disconnect():
    secretstore.delete("discord")


def send(text):
    d = _load()
    if not d.get("url"):
        raise PhoneError("Discord isn't connected. Connect it in Settings > Accounts.")
    text = text.strip() or "(empty message)"
    parts = [text[i:i + 1900] for i in range(0, len(text), 1900)][:4]   # Discord limit is 2000 characters
    for p in parts:
        body = json.dumps({"username": "Nova", "content": p,
                           "allowed_mentions": {"parse": []}}).encode()   # never ping @everyone etc.
        req = urllib.request.Request(d["url"], data=body, headers={"Content-Type": "application/json", "User-Agent": UA})
        try:
            urllib.request.urlopen(req, timeout=15).read()
        except urllib.error.HTTPError as e:
            raise PhoneError(f"Discord didn't accept the message (HTTP {e.code}).")


def try_send(text):
    """Send if connected; never crash the caller. Returns True if sent."""
    try:
        if status()["connected"]:
            send(text)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def send_to_phone(message):
    """Tool: send a message to the user's phone."""
    try:
        send(message)
    except PhoneError as e:
        return f"ERROR: {e}"
    return "Sent to your phone (Discord)."
