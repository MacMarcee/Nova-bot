"""Claude as a helper for hard jobs. Nova's own brain (qwen3:14b) is fast and free but weaker at difficult
code and reasoning, so with this switched on it can send ONE hard question to Claude through OmniRoute
(an OpenAI-compatible gateway running on this PC, localhost:20128) and keep everything else local.

Off by default (Settings > Brain & memory). The OmniRoute key is stored encrypted (DPAPI, secretstore).
Only the question text Nova writes is sent, never files, screenshots or passwords. Every call counts against
your Claude limits."""
import json
import re
import urllib.request

import secretstore

URL = "http://localhost:20128/v1/chat/completions"
DEFAULT_MODEL = "ac/claude-sonnet-5-5"
SYSTEM = ("You are helping a small local AI assistant with a hard question from a student at an IT technical "
          "school. Answer correctly and concisely; for code give a complete working example.")
HARD_WORK = re.compile(r"\b(ask claude|use claude|claude|hard|difficult|complex|complicated|architecture|"
                       r"optimi[sz]e|refactor|algorithm|debug|plan|planning|organi[sz]e|strategy|step by step|"
                       r"figure out how|research and (write|build|make))\b|nehéz|bonyolult|tervez", re.I)


def status(settings):
    return {"on": bool(settings.get("claude_on", False)), "has_key": secretstore.exists("omniroute"),
            "model": settings.get("claude_model", DEFAULT_MODEL)}


def set_key(key):
    key = (key or "").strip()
    if key:
        secretstore.save("omniroute", {"key": key})
    else:
        secretstore.delete("omniroute")


def ask(question, context="", model=DEFAULT_MODEL, timeout=180):
    sec = secretstore.load("omniroute")
    if not sec or not sec.get("key"):
        return "ERROR: no OmniRoute key saved (Settings > Brain & memory > Claude helper)."
    msg = question if not context else f"{question}\n\nContext:\n{context}"
    body = json.dumps({"model": model, "max_tokens": 2000, "messages": [
        {"role": "system", "content": SYSTEM}, {"role": "user", "content": msg[:12000]}]}).encode("utf-8")
    req = urllib.request.Request(URL, data=body, headers={
        "Content-Type": "application/json", "Authorization": "Bearer " + sec["key"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read())
        return data["choices"][0]["message"]["content"].strip() or "ERROR: Claude sent an empty answer."
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        return f"ERROR: OmniRoute said {e.code}: {detail}"
    except Exception as e:  # noqa: BLE001 - OmniRoute not running, timeout, bad JSON
        return f"ERROR: couldn't reach Claude through OmniRoute ({e})."


def register(tools, settings):
    s = {"type": "string"}

    def run(question, context=""):
        if not settings.get("claude_on", False):
            return "ERROR: the Claude helper is switched off in Settings."
        return ask(question, context, settings.get("claude_model", DEFAULT_MODEL))

    tools.add_tool("ask_claude", "Ask Claude (a much stronger AI) ONE hard question: difficult code, debugging, "
                   "maths or reasoning you are not sure about. Costs the user's Claude limit, so only for hard "
                   "things, never for simple questions or private data. Put everything Claude needs in the question.",
                   {"question": s, "context": s}, ["question"], True, run, group="claude",
                   preview=lambda a: "Send this to Claude:\n" + str(a.get("question", ""))[:600])
