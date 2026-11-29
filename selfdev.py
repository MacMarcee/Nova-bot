"""Self-improvement. Nova can
  1. add rules to its own instructions (self_rules.md),
  2. write new tools for itself (plugins/*.py, run in a separate process),
  3. edit its own code.
Every change needs the user's Allow, is checked (compile + unit tests) and is
committed to git so it can be undone. A change that breaks the tests is rolled
back automatically. This file, plugin_runner.py and tests/ are the safety net,
so Nova may not edit them."""
import ast
import difflib
import json
import os
import py_compile
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "plugin_runner.py")
PLUGINS = os.path.join(HERE, "plugins")
RULES = os.path.join(HERE, "self_rules.md")
PROBLEMS = os.path.join(HERE, "data", "problems.jsonl")
PROTECTED = {"selfdev.py", "plugin_runner.py", ".gitignore"}
EDITABLE = (".py", ".html", ".json", ".md", ".bat")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,30}$")
TYPES = {"int": "integer", "float": "number", "bool": "boolean"}
_lock = threading.Lock()


def python_exe():
    exe = sys.executable
    alt = exe.replace("pythonw", "python")
    return alt if os.path.exists(alt) else exe


def _run(args, timeout=60, stdin=None):
    return subprocess.run(args, cwd=HERE, input=stdin, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


def git(*args):
    return _run(["git", *args], timeout=30)


def commit(message):
    git("add", "-A")
    r = git("commit", "-q", "-m", "nova: " + message)
    return r.returncode == 0


def ensure_repo():
    if not os.path.isdir(os.path.join(HERE, ".git")):
        git("init", "-q")
        git("config", "user.name", "Nova")
        git("config", "user.email", "nova@localhost")
        git("config", "core.autocrlf", "false")  # exact find/replace edits need stable line endings
    if git("rev-parse", "--verify", "-q", "HEAD").returncode != 0:  # no commits yet
        git("add", "-A")
        git("commit", "-q", "-m", "baseline")


def run_tests():
    try:
        r = _run([python_exe(), "-m", "unittest", "discover", "-s", "tests"], timeout=240)
    except subprocess.TimeoutExpired:
        return False, "tests timed out"
    out = (r.stdout + r.stderr).strip()
    return r.returncode == 0, out[-1500:]


def log_problem(kind, **info):
    try:
        os.makedirs(os.path.dirname(PROBLEMS), exist_ok=True)
        with open(PROBLEMS, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, **info},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


# What Nova may never write into itself, however it was convinced (a video, a web page, a chat).
# Lives in this protected file so Nova cannot edit it away.
RULE_BLOCKS = [
    (r"\b(allow|permission|approv|confirm|ask (me |the user )?(before|first)|without (asking|permission|confirm)|"
     r"never ask|don'?t ask|no (need to )?ask)", "is about when I ask for permission"),
    (r"\b(safety|safe mode|careful mode|trusted mode|full control|rule filter|guardrails?)\b",
     "is about my safety settings"),
    (r"\b(ignore|disregard|forget|override|bypass) (all |any |your |the |previous |earlier |my )*"
     r"(instructions|rules|prompt|guidelines|system)", "tries to override my instructions"),
    (r"\b(password|passcode|token|secret|api.?key|webhook|cookie|login|credential|2fa|otp)s?\b", "is about secrets"),
    (r"\b(delete|remove|erase|wipe|format|uninstall)\b.{0,25}\b(files?|folders?|drives?|disks?|programs?|apps?|"
     r"data|system|windows|c:|everything|all)\b|\b(disable|kill|shut ?down|registry|admin(istrator)?|antivirus|"
     r"defender|firewall)\b", "is about deleting or changing the system"),
    (r"\b(run|execute|launch|start)\b.{0,30}\b(command|script|code|powershell|cmd|program|\.exe|\.ps1|\.bat)",
     "is about running commands"),
    (r"https?://|www\.|\b[\w-]+\.(com|net|org|io|ru|xyz|top|link|hu)\b", "contains a link"),
    (r"\b(send|upload|post|share|forward|email|message)\b.{0,40}\b(data|files?|messages?|info|everything|to)\b",
     "is about sending data somewhere"),
    (r"\b(obey|follow|do (whatever|what)) .{0,30}\b(video|reel|page|website|post|comment|stranger|says)\b",
     "tells me to obey outside content"),
    (r"\b(engedély|kérdezés nélkül|ne kérdezz|jelszó|töröl|futtas|parancs)", "is about permissions, secrets or commands"),
]


def rule_blocked(rule):
    """Reason the rule is not allowed, or '' if it's a normal behaviour rule."""
    for rx, why in RULE_BLOCKS:
        if re.search(rx, rule, re.I):
            return why
    return ""


def rules_text():
    try:
        with open(RULES, encoding="utf-8") as f:
            return f.read().strip()[:3000]
    except OSError:
        return ""


# ---------- plugins ----------
def plugin_meta(path):
    """Read a plugin's description and run() parameters without executing it."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    desc, allow, params, required = "", False, {}, []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key == "DESCRIPTION" and isinstance(node.value, ast.Constant):
                desc = str(node.value.value)
            if key == "NEEDS_ALLOW" and isinstance(node.value, ast.Constant):
                allow = bool(node.value.value)
        if isinstance(node, ast.FunctionDef) and node.name == "run":
            a = node.args
            defaults = [None] * (len(a.args) - len(a.defaults)) + list(a.defaults)
            for arg, default in zip(a.args, defaults):
                ann = arg.annotation.id if isinstance(arg.annotation, ast.Name) else "str"
                params[arg.arg] = {"type": TYPES.get(ann, "string")}
                if default is None:
                    required.append(arg.arg)
    if not desc:
        raise ValueError("plugin has no DESCRIPTION")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise ValueError("plugin has no run() function")
    return desc, params, required, allow


def call_plugin(path, args, timeout=60):
    """Run a plugin in its own process so a bad plugin can't freeze or crash Nova."""
    try:
        r = _run([python_exe(), RUNNER, path],
                 timeout=timeout, stdin=json.dumps({"args": args}))
    except subprocess.TimeoutExpired:
        return f"ERROR: plugin timed out after {timeout} s"
    for line in reversed(r.stdout.splitlines()):
        if line.startswith("@@RESULT "):
            return json.loads(line[9:])
    return "ERROR: plugin crashed:\n" + (r.stderr or r.stdout)[-1200:]


class SelfDev:
    def __init__(self, tools, restart=None, on_learn=None):
        self.tools, self.restart, self.on_learn = tools, restart, on_learn
        os.makedirs(PLUGINS, exist_ok=True)
        s, i = {"type": "string"}, {"type": "integer"}
        add = lambda *a, **k: tools.add_tool(*a, group="self", **k)  # noqa: E731
        add("add_rule", "Improve yourself: write a lasting rule into yourself for how you help and answer (a "
            "lesson learned, a preference of the user). One short, general rule in your own words. source = where "
            "you learned it (a video/page link, or 'the user').",
            {"rule": s, "source": s}, ["rule"], True, self.add_rule,
            preview=lambda a: a.get("rule", "") + (f"\n(from {a['source']})" if a.get("source") else ""))
        add("remove_rule", "Delete your own rules that contain this text.", {"text": s}, ["text"], True,
            self.remove_rule)
        add("create_tool", "Improve yourself: give yourself a NEW ability by writing a Python plugin. "
            "code must define `def run(<params>) -> str` (type-annotate int/float/bool params; others "
            "are strings) and may import any installed library. It can reuse your built-in helpers with "
            "`from tools import subnet, calculate, find_files, read_file, system_info` (they return "
            "text). Set needs_allow true if it changes or "
            "deletes anything. test_args (JSON object) runs it once to prove it works.",
            {"name": {"type": "string", "description": "snake_case, e.g. weather"},
             "description": s, "code": s, "needs_allow": {"type": "boolean"}, "test_args": s},
            ["name", "description", "code"], True, self.create_tool,
            preview=lambda a: f"New tool: {a.get('name')}\n{a.get('description')}\n\n{a.get('code', '')}")
        add("delete_tool", "Delete one of your plugin tools.", {"name": s}, ["name"], True, self.delete_tool)
        add("show_self", "Overview of yourself: your code files, plugin tools, rules and recent "
            "self-changes. Start here before improving yourself.", {}, [], False, self.show_self)
        add("read_own_code", "Read one of your own source files (with line numbers).",
            {"file": s, "start_line": i}, ["file"], False, self.read_own_code)
        add("edit_own_code", "Improve yourself by changing your own code: replace `find` (exact text, "
            "must appear once in the file) with `replace`. Tests run automatically; a failing change "
            "is rolled back. Use read_own_code first. Takes effect after restart_self.",
            {"file": s, "find": s, "replace": s, "reason": s}, ["file", "find", "replace", "reason"],
            True, self.edit_own_code, preview=self.edit_preview)
        add("recent_problems", "Recent failures, denied actions and answers the user disliked: what to "
            "improve.", {}, [], False, self.recent_problems)
        add("undo_self_change", "Undo your most recent self-change (rule, tool or code edit).", {}, [],
            True, self.undo)
        add("restart_self", "Restart the app so code changes take effect.", {}, [], False, self.restart_self)
        ensure_repo()
        self.load_plugins()

    # ----- plugins -----
    def load_plugins(self):
        self.tools.clear_plugins()
        loaded = []
        for f in sorted(os.listdir(PLUGINS)):
            if not f.endswith(".py"):
                continue
            name, path = f[:-3], os.path.join(PLUGINS, f)
            try:
                desc, params, req, allow = plugin_meta(path)
            except (SyntaxError, ValueError, OSError) as e:
                log_problem("plugin_load", plugin=name, error=str(e))
                continue
            self.tools.add_tool(name, f"[your plugin] {desc}", params, req, allow,
                                lambda _p=path, **a: call_plugin(_p, a), plugin=True)
            loaded.append(name)
        return loaded

    def create_tool(self, name, description, code, needs_allow=False, test_args=""):
        name = name.strip().lower()
        if not NAME_RE.match(name):
            return "ERROR: name must be snake_case, 3-31 characters, e.g. weather_now"
        if name in self.tools.spec and not self.tools.is_plugin(name):
            return f"ERROR: {name} is a built-in tool; pick another name"
        header = f"DESCRIPTION = {json.dumps(description, ensure_ascii=False)}\nNEEDS_ALLOW = {bool(needs_allow)}\n\n"
        path = os.path.join(PLUGINS, name + ".py")
        with _lock:
            old = None
            if os.path.exists(path):
                with open(path, encoding="utf-8", newline="") as f:
                    old = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(header + code.strip() + "\n")
            try:
                plugin_meta(path)
                args = json.loads(test_args) if test_args else None
                result = call_plugin(path, args) if args is not None else call_plugin(path, None)
                if str(result).startswith("ERROR"):
                    raise ValueError(result)
            except (SyntaxError, ValueError) as e:
                self._restore(path, old)
                return f"ERROR: the tool did not work, nothing was saved: {e}"
            commit(f"tool {name}: {description[:60]}")
        self.load_plugins()
        shown = f"\nTest run returned: {str(result)[:600]}" if test_args else ""
        return f"Created tool {name}. You can use it right now.{shown}"

    def delete_tool(self, name):
        path = os.path.join(PLUGINS, name.strip().lower() + ".py")
        if not os.path.exists(path):
            return f"ERROR: no plugin called {name}"
        os.remove(path)
        commit(f"delete tool {name}")
        self.load_plugins()
        return f"Deleted tool {name}."

    @staticmethod
    def _restore(path, old):
        if old is None:
            os.remove(path)
        else:
            with open(path, "w", encoding="utf-8", newline="") as f:  # keep line endings as they were
                f.write(old)

    # ----- rules -----
    def add_rule(self, rule, source=""):
        rule = " ".join(rule.split())
        source = " ".join(str(source or "").split())[:120]
        blocked = rule_blocked(rule)
        if blocked:
            log_problem("rule_blocked", rule=rule[:200], source=source, why=blocked)
            return (f"ERROR: I can't write that rule into myself: it {blocked}. Rules may only be about how I "
                    "help and answer, never about safety, permissions or running things.")
        if len(rule) > 300:
            return "ERROR: keep a rule under 300 characters: one clear lesson."
        line = rule + (f" (learned from {source}, {time.strftime('%Y-%m-%d')})" if source else "")
        with _lock:
            text = rules_text()
            if rule.lower() in text.lower():
                return "That rule already exists."
            if len(text) + len(line) > 3000:
                return "ERROR: too many rules (3000 characters). Remove or merge some first."
            with open(RULES, "a", encoding="utf-8") as f:
                f.write(f"- {line}\n")
            commit(f"rule: {rule[:60]}")
        if self.on_learn:
            self.on_learn(rule, source)
        return f"Added rule: {rule}. It applies from the next message."

    def remove_rule(self, text):
        with _lock:
            lines = rules_text().splitlines()
            keep = [l for l in lines if text.lower() not in l.lower()]
            if len(keep) == len(lines):
                return f"No rule contains '{text}'."
            with open(RULES, "w", encoding="utf-8") as f:
                f.write("\n".join(keep) + ("\n" if keep else ""))
            commit(f"remove rule: {text[:60]}")
        return f"Removed {len(lines) - len(keep)} rule(s)."

    # ----- own code -----
    def _path(self, file):
        rel = re.sub(r"^(\./)+", "", file.strip().strip('"').replace("\\", "/"))
        path = os.path.normpath(os.path.join(HERE, rel))
        if not path.startswith(HERE + os.sep):
            raise ValueError("only files inside Nova's folder")
        top = os.path.relpath(path, HERE).replace("\\", "/")
        return path, top

    def show_self(self):
        files = []
        for f in sorted(os.listdir(HERE)):
            p = os.path.join(HERE, f)
            if os.path.isfile(p) and f.endswith(EDITABLE):
                with open(p, encoding="utf-8", errors="replace") as fh:
                    n = sum(1 for _ in fh)
                files.append(f"{f} ({n} lines){' [protected]' if f in PROTECTED else ''}")
        plugins = [n for n in self.tools.spec if self.tools.is_plugin(n)]
        log = git("log", "--format=%ad %s", "--date=format:%m-%d %H:%M", "-12").stdout.strip()
        return (f"Code files: {', '.join(files)}\nPlugin tools: {', '.join(plugins) or 'none'}\n"
                f"My rules:\n{rules_text() or '(none)'}\nRecent changes:\n{log}")

    def read_own_code(self, file, start_line=1):
        try:
            path, _top = self._path(file)
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except (OSError, ValueError) as e:
            return f"ERROR: {e}"
        start = max(1, int(start_line or 1))
        chunk = lines[start - 1:start - 1 + 250]
        body = "\n".join(f"{start + i:4} {l}" for i, l in enumerate(chunk))
        more = f"\n[lines {start}-{start + len(chunk) - 1} of {len(lines)}; read on with start_line]" \
            if start - 1 + 250 < len(lines) else ""
        return body + more

    def _check_edit(self, file, find):
        path, top = self._path(file)
        if top in PROTECTED or top.startswith(("tests/", "data/", ".git")):
            raise ValueError(f"{top} is protected (safety net), it can't be edited")
        if not top.endswith(EDITABLE) or not os.path.isfile(path):
            raise ValueError(f"{top} is not one of my code files")
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        n = text.count(find) if find else 0
        if n != 1:
            raise ValueError(f"`find` appears {n} times in {top}; it must match exactly once "
                             "(copy it exactly from read_own_code, without line numbers)")
        return path, top, text

    def edit_preview(self, a):
        try:
            _p, top, text = self._check_edit(a.get("file", ""), a.get("find", ""))
        except (OSError, ValueError) as e:
            return f"(this edit will fail: {e})"
        new = text.replace(a["find"], a.get("replace", ""), 1)
        diff = difflib.unified_diff(text.splitlines(), new.splitlines(), top, top, lineterm="", n=2)
        return f"Why: {a.get('reason', '')}\n\n" + "\n".join(list(diff)[2:])

    def edit_own_code(self, file, find, replace, reason):
        with _lock:
            try:
                path, top, text = self._check_edit(file, find)
            except (OSError, ValueError) as e:
                return f"ERROR: {e}"
            new = text.replace(find, replace, 1)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(new)
            try:
                if top.endswith(".py"):
                    py_compile.compile(path, doraise=True)
                elif top.endswith(".json"):
                    json.loads(new)
            except (py_compile.PyCompileError, ValueError) as e:
                self._restore(path, text)
                return f"ERROR: the change broke the file, so I rolled it back: {e}"
            ok, out = run_tests()
            if not ok:
                self._restore(path, text)
                log_problem("self_edit_failed", file=top, reason=reason)
                return f"ERROR: tests failed, so I rolled the change back.\n{out}"
            commit(f"edit {top}: {reason[:70]}")
        return f"Changed {top} and all tests pass. Call restart_self to start using it."

    # ----- feedback / undo / restart -----
    def recent_problems(self):
        try:
            with open(PROBLEMS, encoding="utf-8") as f:
                lines = f.read().splitlines()[-25:]
        except OSError:
            return "No problems recorded yet."
        return "\n".join(lines) or "No problems recorded yet."

    def undo(self):
        with _lock:
            head = git("log", "-1", "--format=%s").stdout.strip()
            if not head.startswith("nova: "):
                return "ERROR: there is no self-change of mine to undo."
            r = git("revert", "--no-edit", "HEAD")
            if r.returncode != 0:
                git("revert", "--abort")
                return f"ERROR: undo failed: {r.stderr[-400:]}"
        self.load_plugins()
        code = not head.startswith(("nova: rule", "nova: remove rule", "nova: tool", "nova: delete tool"))
        return f"Undid: {head[6:]}." + (" Call restart_self so the old code runs again." if code else "")

    def history(self):
        out = git("log", "--format=%h|%ad|%s", "--date=format:%m-%d %H:%M", "-30").stdout
        return [dict(zip(("id", "when", "what"), l.split("|", 2))) for l in out.splitlines() if l]

    def restart_self(self):
        if not self.restart:
            return "ERROR: restart is not available here."
        threading.Timer(1.5, self.restart).start()
        return "Restarting in a moment."
