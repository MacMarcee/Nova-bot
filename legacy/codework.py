"""Code creation. The model writes files as normal markdown code blocks whose
first line is `file: <name>` (as a comment). Code inside a tool call often
breaks Ollama's JSON parsing, so code never goes through tool arguments: Nova
saves these blocks itself, and the model only calls run_code (short args)."""
import os
import re
import shutil
import subprocess
import webbrowser

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)

# ```python\n# file: game/main.py\n...```   (also // file:, -- file:, <!-- file: -->, REM file:)
BLOCK = re.compile(
    r"```[^\n`]*\n[ \t]*(?:#|//|--|;|<!--|/\*|REM|::)[ \t]*file:[ \t]*([^\n]+?)[ \t]*(?:-->|\*/)?[ \t]*\n"
    r"(.*?)\n?```", re.S | re.I)
# fallback: ```python hello.py
INFO = re.compile(r"```[\w+#-]*[ \t]+([\w./\\-]+\.\w{1,6})[ \t]*\n(.*?)\n?```", re.S)

RUNNERS = {
    ".py": lambda p: ["python", "-u", p],
    ".js": lambda p: ["node", p],
    ".mjs": lambda p: ["node", p],
    ".ps1": lambda p: ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", p],
    ".bat": lambda p: ["cmd", "/c", p],
    ".cmd": lambda p: ["cmd", "/c", p],
    ".java": lambda p: ["java", p],
}
BROWSER = {".html", ".htm", ".svg"}


class Code:
    def __init__(self, folder):
        self.dir = os.path.abspath(os.path.expanduser(folder))
        os.makedirs(self.dir, exist_ok=True)

    def path(self, name):
        rel = name.strip().strip("`'\"*").replace("\\", "/").lstrip("/")
        p = os.path.normpath(os.path.join(self.dir, rel))
        if not p.startswith(self.dir + os.sep):
            raise ValueError(f"{name}: files must stay inside {self.dir}")
        return p

    def save_blocks(self, text):
        """Save every file block in text. Returns [{"name", "path", "lines"}]."""
        found = [(m.group(1), m.group(2)) for m in BLOCK.finditer(text)]
        if not found:
            found = [(m.group(1), m.group(2)) for m in INFO.finditer(text)]
        saved = []
        for name, body in found:
            try:
                p = self.path(name)
            except ValueError:
                continue
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(body.rstrip() + "\n")
            saved.append({"name": os.path.relpath(p, self.dir).replace("\\", "/"), "path": p,
                          "lines": body.count("\n") + 1})
        return saved

    def files(self):
        out = []
        for root, dirs, names in os.walk(self.dir):
            dirs[:] = [d for d in dirs if not d.startswith((".", "__")) and d != "node_modules"]
            for n in names:
                p = os.path.join(root, n)
                out.append((os.path.getmtime(p), os.path.relpath(p, self.dir).replace("\\", "/")))
        return [n for _t, n in sorted(out, reverse=True)]

    # ----- tools for the model -----
    def list_code(self):
        files = self.files()[:40]
        return f"Folder: {self.dir}\n" + ("\n".join(files) if files else "(empty)")

    def read_code(self, file):
        try:
            with open(self.path(file), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except (OSError, ValueError) as e:
            return f"ERROR: {e}"
        return "\n".join(f"{i + 1:4} {l}" for i, l in enumerate(lines[:400])) + \
            (f"\n[... {len(lines) - 400} more lines]" if len(lines) > 400 else "")

    def run_code(self, file, args="", stdin="", gui=False):
        try:
            p = self.path(file)
        except ValueError as e:
            return f"ERROR: {e}"
        if not os.path.isfile(p):
            return f"ERROR: {file} does not exist. Write it first as a code block with a file: line."
        ext = os.path.splitext(p)[1].lower()
        if ext in BROWSER:
            webbrowser.open("file:///" + p.replace("\\", "/"))
            return f"Opened {file} in the browser."
        if ext in (".lua", ".luau"):
            return ("Luau can't run on Windows directly. Paste it into Roblox Studio (ServerScriptService "
                    "for a Script, StarterPlayerScripts for a LocalScript).")
        if ext not in RUNNERS:
            return f"ERROR: I can't run {ext} files. I can run: {', '.join(sorted(RUNNERS))} and HTML."
        cmd = RUNNERS[ext](p) + (args.split() if args else [])
        if not shutil.which(cmd[0]):
            return f"ERROR: {cmd[0]} is not installed."
        if gui:
            subprocess.Popen(cmd, cwd=os.path.dirname(p), creationflags=NEW_CONSOLE)
            return f"Started {file} in its own window."
        try:
            r = subprocess.run(cmd, cwd=os.path.dirname(p), input=stdin or "", capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=30,
                               creationflags=NO_WINDOW,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1"))
        except subprocess.TimeoutExpired:
            return ("ERROR: still running after 30 s, stopped it. If it waits for input, pass stdin; "
                    "if it is a game/GUI, use gui=true.")
        out = r.stdout.strip()
        err = r.stderr.strip()
        text = f"exit code {r.returncode}\n" + (out[-3000:] or "(no output)")
        if err:
            text += f"\n--- errors ---\n{err[-2500:]}"
        return ("ERROR: program failed, " + text) if r.returncode else text

    def register(self, tools):
        _add = lambda tools, *a, **k: tools.add_tool(*a, group="code", **k)  # noqa: E731
        s = {"type": "string"}
        _add(tools, 
            "run_code", "Run one of the code files you wrote (Python, JavaScript, Java, PowerShell, batch; "
            "HTML opens in the browser) and get its output and errors, to test and fix it. Console "
            "programs: pass stdin text if it asks for input. Games/GUI windows: gui=true.",
            {"file": s, "args": s, "stdin": s, "gui": {"type": "boolean"}}, ["file"], True, self.run_code,
            preview=lambda a: f"Run {a.get('file')}" + (f" {a.get('args')}" if a.get("args") else "")
            + (" (in its own window)" if a.get("gui") else "") + f"\nfrom {self.dir}")
        _add(tools, "list_code", "List the code files in the user's code folder (newest first).",
                       {}, [], False, self.list_code)
        _add(tools, "read_code", "Read one of the code files (with line numbers) before changing it.",
                       {"file": s}, ["file"], False, self.read_code)

    # ----- for the UI buttons -----
    def open_console(self, file):
        """Run in a visible console that stays open, so the user can interact."""
        p = self.path(file)
        ext = os.path.splitext(p)[1].lower()
        if ext in BROWSER:
            webbrowser.open("file:///" + p.replace("\\", "/"))
            return "opened"
        if ext not in RUNNERS:
            os.startfile(p)
            return "opened"
        line = subprocess.list2cmdline(RUNNERS[ext](p))
        subprocess.Popen(["cmd", "/k", line], cwd=os.path.dirname(p), creationflags=NEW_CONSOLE)
        return "started"

    def show(self, file=""):
        p = self.path(file) if file else self.dir
        if os.path.isfile(p):
            subprocess.Popen(["explorer", "/select,", p])
        else:
            os.startfile(p)
