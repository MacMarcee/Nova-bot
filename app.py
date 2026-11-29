"""Nova desktop app: a native window (pywebview / Edge WebView2) around ui.html."""
import json
import logging
import os
import threading
import time
import uuid

import webview

import queue
import subprocess
import sys

import claude_helper
import discord_chat
import kreta
import mail
import moodle
import phone
import remote
import routines as routines_mod
import school
import selfdev
import shell
from agent import Agent
from codework import Code
from control import MODES, Control, decide  # importing control makes the app DPI-aware (exact clicks)
from saved_reels import SavedReels
from video import Video
from webknow import Knowledge, Web
from llm import Ollama
from settings import Settings
from tools import Memory, Tools, screenshot_b64
from voice import SentenceSplitter, Voice

HERE = os.path.dirname(os.path.abspath(__file__))
logging.basicConfig(filename=os.path.join(HERE, "nova.log"), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
log = logging.getLogger("nova")
for noisy in ("httpx", "huggingface_hub", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

_cfg = os.path.join(HERE, "config.json")
if not os.path.exists(_cfg):  # fresh clone: use the template
    _cfg = os.path.join(HERE, "config.example.json")
with open(_cfg, encoding="utf-8") as f:
    CFG = json.load(f)


class Emitter:
    """Sends events to the page. Tokens are batched every 30 ms so the UI
    doesn't redraw for every single token."""

    def __init__(self):
        self.window = None
        self.listeners = set()  # phone clients (remote.py): one queue each
        self.lock = threading.Lock()
        self.tokens = []
        threading.Thread(target=self._flusher, daemon=True).start()

    def _js(self, ev):
        for q in list(self.listeners):
            q.put(ev)
        if self.window:
            try:
                self.window.evaluate_js(f"window.onNova({json.dumps(ev, ensure_ascii=False)})")
            except Exception as e:  # noqa: BLE001 - window closing
                log.debug("emit failed: %s", e)

    def flush(self):
        with self.lock:
            text, self.tokens = "".join(self.tokens), []
        if text:
            self._js({"type": "token", "text": text})

    def __call__(self, ev):
        if ev["type"] == "token":
            with self.lock:
                self.tokens.append(ev["text"])
            return
        self.flush()
        self._js(ev)

    def _flusher(self):
        while True:
            time.sleep(0.03)
            self.flush()


class Api:
    """Methods JavaScript can call as window.pywebview.api.<name>()."""

    def __init__(self):
        self._emit = Emitter()
        self._llm = Ollama(CFG)
        self._memory = Memory(os.path.join(HERE, "data", "memory.json"))
        self._settings = Settings(os.path.join(HERE, "data", "settings.json"), CFG)
        CFG["think_for_code"] = bool(self._settings.get("think_for_code", False))
        self._tools = Tools(self._llm, self._memory)
        self._self = selfdev.SelfDev(self._tools, restart=self._restart, on_learn=self._learned)
        self._code = Code(CFG.get("code_dir", os.path.join(os.path.expanduser("~"), "NovaCode")))
        self._code.register(self._tools)
        self._kb = Knowledge(os.path.join(HERE, "data", "knowledge"), CFG["ollama_url"],
                             CFG.get("embed_model", "qwen3-embedding:0.6b"))
        self._web = Web(self._kb, log)
        self._memory.embedder = self._kb.embed  # long-term memory: recall only the facts that matter
        self._web.register(self._tools)
        self._control = Control(self._llm, screenshot_b64)
        self._control.register(self._tools)
        self._routines = routines_mod.Routines(os.path.join(HERE, "data", "routines.json"),
                                               self._queue_routine, on_change=self._routines_changed)
        self._routines.register(self._tools, self._routine_preview)
        school.register(self._tools, self._llm)
        claude_helper.register(self._tools, self._settings)
        CFG["claude_helper"] = bool(self._settings.get("claude_on", False))
        school.seed(self._routines, self._settings)  # MacKur's routines, created once
        self._video = Video(self._llm, None, self._kb, on_external=self._mark_tainted)  # voice set below
        self._video.register(self._tools)
        self._guard_rule_sources()
        self._saved = SavedReels(self._video, os.path.join(HERE, "data", "saved_reels.json"))
        self._saved.register(self._tools)
        # Text from strangers (videos, web pages, Moodle files) can contain instructions aimed at Nova.
        # Once any of it is in the current task, every action needs the user's OK again (any mode).
        for name in ("research", "read_webpage", "learn_topic", "web_search", "moodle_read_file",
                     "mail_inbox", "mail_read", "mail_search"):  # text from strangers: ask before acting afterwards
            self._tools.wrap(name, self._mark_tainted)
        self._tainted = False
        self._unattended = False  # a scheduled routine is running: nobody can click Allow
        self._suggestions = Settings(os.path.join(HERE, "data", "suggestions.json"), {})
        self._routine_q = queue.Queue()
        self._routine_mode = None  # while a routine runs: how much it may do without asking
        threading.Thread(target=self._routine_worker, daemon=True).start()
        self._agent = Agent(CFG, self._llm, self._tools, self._memory,
                            rules=selfdev.rules_text, problem=selfdev.log_problem, code=self._code,
                            recall=self._web.recall, extra_prompt=self._extra_prompt)
        self._always = set()  # tools the user allowed for the rest of this session
        self._voice = Voice(CFG, log, self._settings)
        self._voice.on_speaking = lambda on: self._emit({"type": "voice", "speaking": on})
        self._video.voice = self._voice  # videos use the same speech model
        self._dchat = discord_chat.Bot(self)
        self._window = None
        self._cancel = threading.Event()
        self._busy = threading.Lock()
        self._allow = {}
        self._ready = False

    def _extra_prompt(self):
        text = school.prompt()
        if self._settings.get("claude_on", False):
            text += (" | ask_claude sends ONE hard question (difficult code, debugging, tricky reasoning, or a plan for a big multi-step job: ask for numbered steps, then do the steps yourself with your tools) to Claude, "
                     "a much stronger AI. Use it only when you are unsure you can do it well yourself; never for "
                     "simple questions, small talk or private data. It uses the user's Claude limit.")
        return text

    # ----- startup -----
    def _startup(self):
        if getattr(self, "_started", False):  # page reloads fire "loaded" again
            self._emit({"type": "status", "text": "Ready" if self._ready else "Loading…",
                        "ready": self._ready})
            return
        self._started = True
        status =lambda text, ready=False: self._emit({"type": "status", "text": text, "ready": ready})
        try:
            status("Starting Ollama…")
            self._llm.ensure_server()
            status("Loading brain…")
            t = time.time()
            self._llm.warm(CFG["chat_model"])
            self._ready = True
            status("Ready", True)
            log.info("chat model ready in %.1fs", time.time() - t)
            self._routines.start()  # scheduled routines (and "at startup" ones) begin now
            self._dchat.start()  # two-way Discord chat, if you set it up
        except Exception as e:  # noqa: BLE001
            log.exception("startup failed")
            status(f"Error: {e}")
            return
        for name, job in (("web", self._kb.warm),
                          ("vision", self._warm_vision),
                          ("voice", self._voice.load)):
            try:
                job()
                self._emit({"type": "feature", "name": name, "ok": True})
            except Exception as e:  # noqa: BLE001
                log.exception("%s failed", name)
                self._emit({"type": "feature", "name": name, "ok": False, "error": str(e)})

    # ----- chat -----
    def info(self):
        return {"name": CFG["name"], "ready": self._ready, "voice": self._voice.ready,
                "mode": self.control_mode()}

    def send(self, text, spoken=False, origin="desktop"):
        text = (text or "").strip()
        if not text or not self._ready:
            return False
        if not self._busy.acquire(blocking=False):
            return False
        self._cancel.clear()
        self._origin = origin if origin == "phone" else "desktop"  # who asked: phone requests get less trust
        threading.Thread(target=self._run, args=(text, spoken), daemon=True).start()
        return True

    def _run(self, text, spoken):
        splitter = SentenceSplitter() if spoken else None

        def emit(ev):
            if splitter:
                if ev["type"] == "token":
                    for s in splitter.feed(ev["text"]):
                        self._voice.say(s)
                elif ev["type"] == "reset":
                    self._voice.stop_speaking()
                    splitter.flush()
                elif ev["type"] == "segment":
                    for s in splitter.flush():
                        self._voice.say(s)
                elif ev["type"] == "done":
                    for s in splitter.flush():
                        self._voice.say(s)
            self._emit(ev)

        t = time.time()
        self._tainted = False  # each new message starts clean
        try:
            self._agent.run(text, emit, self._ask_allow, self._cancel)
        except Exception as e:  # noqa: BLE001
            log.exception("chat failed")
            self._emit({"type": "error", "text": str(e)})
            self._emit({"type": "done", "text": ""})
        finally:
            log.info("answer in %.2fs", time.time() - t)
            self._busy.release()

    # ----- routines -----
    def _routine_preview(self, a):
        try:
            when = routines_mod.describe(routines_mod.parse_schedule(a.get("when", "")))
        except ValueError as e:
            when = f"(not understood: {e})"
        if a.get("when") is None and "task" not in a:
            when = "unchanged"
        return f"{a.get('name')}\nWhen: {when}\nTask: {a.get('task') or '(unchanged)'}"

    def _routines_changed(self):
        items = self._routines.public()
        if any(r["schedule"]["kind"] != "manual" and r.get("enabled", True) for r in items) \
                and not self._settings.get("startup_auto_done"):
            # scheduled routines need Nova running: start it with Windows (once; can be switched off)
            try:
                shell.set_startup(True)
                self._settings.set("startup_auto_done", True)
                self._emit({"type": "note", "text": "Nova will now start with Windows (minimized) so your "
                            "routines run on time. You can turn this off in Settings."})
            except Exception:  # noqa: BLE001
                log.exception("could not enable startup")
        self._emit({"type": "routines", "items": items})

    def _queue_routine(self, r, by):
        self._routine_q.put((r["id"], by))

    def _routine_worker(self):
        while True:
            rid, by = self._routine_q.get()
            while not self._ready:
                time.sleep(1)
            self._busy.acquire()  # wait for the current chat answer to finish
            try:
                self._run_routine(rid, by)
            finally:
                self._busy.release()

    def _run_routine(self, rid, by):
        try:
            r = self._routines.find(rid)
        except ValueError:
            return
        scheduled = by == "schedule"
        gap = school.missing(r.get("needs"))
        if gap:  # e.g. KRÉTA not connected yet: wait quietly instead of failing every 30 minutes
            names = {"kreta": "KRÉTA", "moodle": "Moodle", "phone": "Discord", "mail": "Email"}
            msg = f"Waiting for {', '.join(names[g] for g in gap)}: connect it in Settings > Accounts."
            self._routines.mark_ran(r["id"], msg, keep_report=False)
            if not scheduled:
                self._emit({"type": "note", "text": f"{r['name']}: {msg}"})
            return
        self._cancel.clear()
        t = time.time()
        if r.get("builtin"):
            result, quiet = self._run_builtin(r)
        else:
            result, quiet = self._run_ai_routine(r, by)
        log.info("routine %s done in %.1fs%s", r["name"], time.time() - t, " (nothing new)" if quiet else "")
        self._routines.mark_ran(r["id"], "Nothing new." if quiet else result, keep_report=not quiet)
        if quiet:
            if not scheduled:
                self._emit({"type": "note", "text": f"{r['name']}: nothing new since last time."})
            return
        if r.get("phone"):
            phone.try_send(f"**{r['name']}**\n{result}")
        if scheduled:
            plain = result.replace("**", "").replace("#", "")
            shell.notify(f"{CFG['name']}: {r['name']}", plain or "Done.")
            shell.flash(CFG["name"])

    def _run_builtin(self, r):
        """MacKur's code-made reports: no AI, same format every time."""
        try:
            text = school.BUILTINS[r["builtin"]]()
        except Exception as e:  # noqa: BLE001
            log.exception("builtin routine failed")
            text = f"Couldn't run it: {e}"
        if not text:
            return "", True
        spoken = ""
        if isinstance(text, tuple):  # (text, short version to say out loud)
            text, spoken = text
        if spoken and r.get("speak"):
            try:
                self._voice.say(spoken)
            except Exception:  # noqa: BLE001 - speech is a bonus
                log.exception("could not speak the routine")
        self._emit({"type": "routine_start", "name": r["name"], "by": "built-in"})
        self._emit({"type": "token", "text": text})
        self._emit({"type": "done", "text": text})
        return text, False

    def _run_ai_routine(self, r, by):
        scheduled = by == "schedule"
        mode = self._settings.get("control_mode", "careful")
        self._routine_mode = "trusted" if mode == "careful" else mode  # routines you saved run without nagging
        # scheduled runs are collected first, so "nothing new" never shows up in your chat
        buffered = []
        emit = buffered.append if scheduled else self._emit
        if not scheduled:
            self._emit({"type": "routine_start", "name": r["name"], "by": by})
        agent = Agent(CFG, self._llm, self._tools, self._memory, rules=selfdev.rules_text,
                      problem=selfdev.log_problem, code=self._code, recall=self._web.recall,
                      extra_prompt=self._extra_prompt)
        prev = r.get("last_report") or "(none, this is the first run)"
        prompt = (f"(Routine '{r['name']}', started {'on schedule' if scheduled else 'by ' + by}.) "
                  f"Do this task now, completely, without asking questions, then reply with a short report:\n"
                  f"{r['task']}\n\nYour previous report for this routine:\n{prev}")
        result = ""
        self._tainted = False
        self._unattended = scheduled
        try:
            result = agent.run(prompt, emit, self._ask_allow, self._cancel, all_tools=True)
        except Exception as e:  # noqa: BLE001
            log.exception("routine failed")
            result = f"Failed: {e}"
            emit({"type": "error", "text": str(e)})
            emit({"type": "done", "text": ""})
        finally:
            self._routine_mode = None
            self._unattended = False
        quiet = result.strip().strip(".") == school.NOTHING_NEW
        if scheduled and not quiet:
            self._emit({"type": "routine_start", "name": r["name"], "by": by})
            for ev in buffered:
                self._emit(ev)
        return result, quiet

    def routines_list(self):
        return self._routines.public()

    def routine_run(self, rid):
        try:
            self._queue_routine(self._routines.find(rid), "you")
            return "ok"
        except ValueError as e:
            return str(e)

    def routine_create(self, name, task, when):
        try:
            self._routines.create(name, task, when)
            return "ok"
        except ValueError as e:
            return str(e)

    def routine_toggle(self, rid, enabled):
        self._routines.update(rid, enabled=bool(enabled))

    def routine_delete(self, rid):
        self._routines.delete(rid)

    def parse_when(self, text):
        try:
            return {"ok": True, "text": routines_mod.describe(routines_mod.parse_schedule(text))}
        except ValueError as e:
            return {"ok": False, "text": str(e)}

    def routine_phone(self, rid, on):
        self._routines.update(rid, phone=bool(on))

    # ----- school accounts + phone (Settings > Accounts) -----
    def school_status(self):
        return {"kreta": kreta.status(), "moodle": moodle.status(), "phone": phone.status()}

    def _try(self, fn, *a):
        try:
            fn(*a)
            return {"ok": True, "status": self.school_status()}
        except Exception as e:  # noqa: BLE001 - shown to the user in Settings
            log.warning("school account: %s", e)
            return {"ok": False, "error": str(e), "status": self.school_status()}

    def kreta_search(self, query):
        try:
            return kreta.search_schools(query)
        except Exception as e:  # noqa: BLE001
            return [{"code": "", "name": f"Search failed: {e}", "label": ""}]

    def kreta_login(self, school_code, username, password):
        return self._try(kreta.login, school_code, username, password)

    def kreta_browser_start(self):
        import webbrowser
        webbrowser.open(kreta.browser_login_start())
        return True

    def kreta_browser_finish(self, pasted_url):
        return self._try(kreta.browser_login_finish, pasted_url)

    def kreta_logout(self):
        return self._try(kreta.logout)

    def moodle_login(self, username, password):
        return self._try(moodle.login, username, password)

    def moodle_logout(self):
        return self._try(moodle.logout)

    def phone_connect(self, url):
        return self._try(phone.connect, url)

    def phone_test(self):
        return self._try(phone.send, f"Hi from {CFG['name']}! Phone messages work.")

    def phone_disconnect(self):
        return self._try(phone.disconnect)

    def startup_get(self):
        return shell.startup_enabled()

    def startup_set(self, on):
        return shell.set_startup(bool(on))

    def stop(self):
        self._cancel.set()
        self._voice.stop_speaking()
        for ev in self._allow.values():
            ev["ok"] = False
            ev["event"].set()

    def new_chat(self):
        self.stop()
        self._agent.reset()

    # ----- Allow cards -----
    # tools that may get "Always allow" (this session only)
    ALWAYS_OK = {"ask_claude", "run_code", "click", "type_text", "press_keys", "pc_setting", "close_window"}

    def _guard_rule_sources(self):
        """Nova learns only from videos about AI: a rule whose source is a non-AI (or unwatched) video is refused."""
        d, props, req, allow, fn = self._tools.spec["add_rule"]

        def add_rule(rule, source=""):
            if not self._video.may_learn_from(source):
                selfdev.log_problem("rule_off_topic", rule=str(rule)[:200], source=str(source)[:120])
                return ("ERROR: not learned. I only learn from videos about making AI better or AI skills, "
                        "and that video isn't one (or I haven't watched it).")
            return fn(rule=rule, source=source)
        self._tools.spec["add_rule"] = (d, props, req, allow, add_rule)

    def _mark_tainted(self):
        self._tainted = True

    def _learned(self, rule, source):
        """Nova wrote a lesson into itself: always show it, so learning is never silent."""
        self._emit({"type": "learned", "rule": rule, "source": source})

    def learn_auto_get(self):
        return bool(self._settings.get("learn_auto", True))

    # ----- the user's own saved Instagram reels (Settings > Self-improvement) -----
    def saved_reels_status(self):
        return self._saved.status()

    def saved_reels_pick(self):
        """File picker for the Instagram data export. Returns the chosen path or ''."""
        r = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=(
            "Instagram export (*.zip;*.json;*.html)", "All files (*.*)"))
        return r[0] if r else ""

    # ----- Instagram (Settings > Instagram) -----
    def ig_status(self):
        import igbrowser
        return igbrowser.status()

    def ig_connect(self):
        """Opens a login window; the user logs in themselves. Blocks until done (max 5 min)."""
        import igbrowser
        try:
            name = igbrowser.connect()
            log.info("instagram connected (%s)", name or "?")
            return {"ok": True, "status": igbrowser.status()}
        except Exception as e:  # noqa: BLE001 - shown in Settings
            log.warning("instagram connect: %s", e)
            return {"ok": False, "error": str(e), "status": igbrowser.status()}

    def ig_disconnect(self):
        import igbrowser
        igbrowser.disconnect()
        return igbrowser.status()

    # ----- GPU saver (Settings > Speed & GPU) -----
    def _warm_vision(self):
        self._llm.keep_vision = bool(self._settings.get("keep_vision", False))
        if self._llm.keep_vision:
            self._llm.warm(CFG["vision_model"])  # else it loads the first time Nova needs to see

    def gpu_get(self):
        return {"keep_vision": bool(self._settings.get("keep_vision", False))}

    def gpu_set(self, keep_vision):
        self._settings.set("keep_vision", bool(keep_vision))
        self._llm.keep_vision = bool(keep_vision)
        threading.Thread(target=self._warm_vision if keep_vision else
                         lambda: self._llm.unload(CFG["vision_model"]), daemon=True).start()
        return self.gpu_get()

    def gpu_free_now(self):
        """Game mode: unload every model now. The next message loads the chat model again (~80 s)."""
        if self._busy.locked():
            return "Nova is busy right now. Try again when it has answered."
        for m in (CFG["chat_model"], CFG["vision_model"], CFG["embed_model"]):
            try:
                self._llm.unload(m)
            except Exception:  # noqa: BLE001
                pass
        return "GPU memory freed. Your next message will take about a minute while I load again."

    def rule_review_get(self):
        return bool(self._settings.get("rule_review", True))

    def rule_review_set(self, on):
        self._settings.set("rule_review", bool(on))
        return self.rule_review_get()

    def claude_status(self):
        return claude_helper.status(self._settings)

    def claude_set(self, on, model, key=""):
        self._settings.set("claude_on", bool(on))
        self._settings.set("claude_model", (model or claude_helper.DEFAULT_MODEL).strip())
        if key:
            claude_helper.set_key(key)
        CFG["claude_helper"] = bool(on)
        return self.claude_status()

    def claude_forget_key(self):
        claude_helper.set_key("")
        return self.claude_status()

    def claude_test(self):
        return claude_helper.ask("Reply with the single word OK.", "", self._settings.get(
            "claude_model", claude_helper.DEFAULT_MODEL), timeout=60)

    def learn_auto_set(self, on):
        self._settings.set("learn_auto", bool(on))
        return self.learn_auto_get()

    def _ask_allow(self, name, args):
        mode = self._routine_mode or self._settings.get("control_mode", "careful")
        from_phone = getattr(self, "_origin", "desktop") == "phone" and not self._routine_mode
        action, level, reason = decide(mode, name, args, self._always, self._tainted, self._unattended,
                                       learn_auto=bool(self._settings.get("learn_auto", True)),
                                       review_rules=bool(self._settings.get("rule_review", True)),
                                       from_phone=from_phone)
        if action == "allow":
            log.info("auto-allowed %s (%s mode%s)", name, mode, f", {reason}" if reason else "")
            return not self._cancel.is_set()
        if action == "suggest":
            self._add_suggestion(name, args)
            return "suggested"
        if action == "skip":
            return "skipped"
        aid = uuid.uuid4().hex[:8]
        slot = {"event": threading.Event(), "ok": False, "name": name, "level": level}
        self._allow[aid] = slot
        self._emit({"type": "allow", "id": aid, "name": name, "args": args,
                    "preview": self._tools.preview(name, args), "level": level, "reason": reason,
                    "from_phone": from_phone,
                    "always": name in self.ALWAYS_OK and level != "catastrophic"})
        slot["event"].wait(timeout=180)
        self._allow.pop(aid, None)
        return slot["ok"] and not self._cancel.is_set()

    def allow_reply(self, aid, ok, always=False):
        slot = self._allow.get(aid)
        if slot:
            slot["ok"] = bool(ok)
            if ok and always and slot.get("name") in self.ALWAYS_OK and slot.get("level") != "catastrophic":
                self._always.add(slot["name"])
            slot["event"].set()

    # ----- self-improvement suggestions (made while you were away) -----
    def _add_suggestion(self, name, args):
        items = self._suggestions.get("items", []) or []
        items.append({"id": uuid.uuid4().hex[:8], "tool": name, "args": args,
                      "preview": self._tools.preview(name, args) or json.dumps(args, ensure_ascii=False),
                      "when": time.strftime("%Y-%m-%d %H:%M")})
        self._suggestions.set("items", items[-30:])
        self._emit({"type": "suggestions", "count": len(items[-30:])})

    def suggestions_list(self):
        return self._suggestions.get("items", []) or []

    def suggestion_apply(self, sid):
        items = self.suggestions_list()
        s = next((x for x in items if x["id"] == sid), None)
        if not s:
            return "That suggestion is gone."
        result = self._tools.call(s["tool"], s["args"], lambda n, a: True)  # you just approved it
        if not result.startswith("ERROR"):
            self._suggestions.set("items", [x for x in items if x["id"] != sid])
        return result

    def suggestion_dismiss(self, sid):
        self._suggestions.set("items", [x for x in self.suggestions_list() if x["id"] != sid])

    def control_mode(self):
        return self._settings.get("control_mode", "careful")

    def set_control_mode(self, mode):
        if mode in MODES:
            self._settings.set("control_mode", mode)
            if mode == "careful":
                self._always.clear()
        return self.control_mode()

    # ----- internet / knowledge -----
    def open_url(self, url):
        import webbrowser
        if str(url).startswith(("http://", "https://")):
            webbrowser.open(url)

    def knowledge_stats(self):
        return self._kb.stats()

    def knowledge_clear(self):
        self._kb.clear()
        return self._kb.stats()

    # ----- code files -----
    def run_file(self, name):
        try:
            return self._code.open_console(name)
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    def show_file(self, name=""):
        try:
            self._code.show(name)
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    # ----- voice -----
    def start_recording(self):
        if not self._voice.ready:
            return False
        self._voice.start_recording()
        return True

    def stop_recording(self):
        text, lang = self._voice.stop_recording()
        return {"text": text, "lang": lang}

    def stop_speaking(self):
        self._voice.stop_speaking()

    def voice_settings(self):
        return {"voices": self._voice.voices(), "en": self._voice.current("en"),
                "hu": self._voice.current("hu"), "speed": self._settings.get("voice_speed", 1.0),
                "think_code": CFG["think_for_code"], "code_dir": self._code.dir}

    def set_think_code(self, on):
        CFG["think_for_code"] = bool(on)
        self._settings.set("think_for_code", bool(on))

    def set_voice(self, lang, vid):
        try:
            self._voice.set_voice(lang, vid)
        except Exception as e:  # noqa: BLE001
            log.exception("set_voice")
            return str(e)
        self._voice.test(lang)
        return "ok"

    def test_voice(self, lang, vid):
        self._voice.test(lang, vid)

    def set_speed(self, speed):
        self._voice.set_speed(speed)

    # ----- self-improvement -----
    def feedback(self, question, answer):
        selfdev.log_problem("user_disliked", request=(question or "")[:300], answer=(answer or "")[:300])

    def self_history(self):
        return {"changes": self._self.history(), "rules": selfdev.rules_text(),
                "plugins": sorted(self._tools.plugins)}

    def undo_self_change(self):
        return self._self.undo()

    def restart(self):
        self._restart()

    def _restart(self):
        log.info("restarting")
        subprocess.Popen(["cmd", "/c", "start", "", "pythonw", "app.py"], cwd=HERE,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            if self._window:
                self._window.destroy()
        finally:
            os._exit(0)

    # ----- email -----
    def mail_status(self):
        return mail.status()

    def mail_login(self, provider, address, password, imap_host="", smtp_host="", smtp_port=0):
        return self._try(mail.connect, provider, address, password, imap_host, smtp_host, smtp_port)

    def mail_logout(self):
        mail.disconnect()
        return mail.status()

    # ----- two-way Discord chat -----
    def dchat_status(self):
        s = discord_chat.status()
        s.update(running=self._dchat.running(), error=self._dchat.error, ignored=self._dchat.ignored)
        return s

    def dchat_connect(self, token, user_id):
        try:
            discord_chat.save(token, user_id)
        except ValueError as e:
            return {"ok": False, "error": str(e), **self.dchat_status()}
        self._dchat.stop()
        self._dchat.start()
        time.sleep(4)  # a bad token fails within a few seconds
        return {"ok": not self._dchat.error, "error": self._dchat.error, **self.dchat_status()}

    def dchat_disconnect(self):
        self._dchat.stop()
        discord_chat.forget()
        return self.dchat_status()

    # ----- phone access -----
    def remote_link(self):
        return remote.link()

    def remote_reset(self):
        remote.reset()

    # ----- memory -----
    def memory_list(self):
        return self._memory.facts()

    def memory_forget(self, fact):
        facts = [f for f in self._memory.facts() if f != fact]
        self._memory._save(facts)
        return facts


def main():
    shell.set_app_id()  # before any window: groups Nova under its own taskbar icon
    if shell.already_running():  # clicking the icon again just brings Nova forward
        return
    minimized = "--minimized" in sys.argv
    api = Api()
    window = webview.create_window(CFG["name"], os.path.join(HERE, "ui.html"), js_api=api,
                                   width=980, height=760, min_size=(520, 480),
                                   background_color="#171425", minimized=minimized,
                                   text_select=True)  # pywebview blocks selecting/copying text by default
    api._emit.window = window
    api._window = window
    remote.start(api, HERE)  # phone access over Tailscale

    def loaded():
        shell.set_window_icon(CFG["name"])
        threading.Thread(target=api._startup, daemon=True).start()
        threading.Thread(target=shell.install_shortcuts, daemon=True).start()
    window.events.loaded += loaded
    webview.start(debug=os.environ.get("NOVA_DEBUG") == "1")


if __name__ == "__main__":
    main()
