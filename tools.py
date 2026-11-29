"""Tools the model can call. Every tool returns plain text; failures start with
'ERROR:' so the model can't pretend something worked."""
import ast
import base64
import datetime as dt
import io
import ipaddress
import json
import math
import operator
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOME = os.path.expanduser("~")
# PowerShell writes in the console code page by default; force UTF-8 so Hungarian text survives
PS_UTF8 = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $OutputEncoding = [Text.Encoding]::UTF8; "


class Memory:
    """Facts the user asked to remember, kept in a small JSON file."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def facts(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return []

    def _save(self, facts):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(facts, f, ensure_ascii=False, indent=1)

    embedder = None  # set by the app: Knowledge.embed (the embedding model Nova already has)
    LIMIT = 12       # up to this many facts go in the prompt as they are; beyond it, only the relevant ones

    def relevant(self, text, k=10):
        """The facts that matter for this message. Few facts: all of them. Many: the k closest by meaning
        (one embedding of the message; fact vectors are cached), so memory can grow without slowing Nova."""
        facts = self.facts()
        if len(facts) <= self.LIMIT or not self.embedder or len(text.strip()) < 4:
            return facts[-self.LIMIT:] if len(facts) > self.LIMIT else facts
        try:
            import numpy as np
            cache_path = os.path.join(os.path.dirname(self.path), "memory_vectors.json")
            try:
                with open(cache_path, encoding="utf-8") as f:
                    cache = json.load(f)
            except (OSError, ValueError):
                cache = {}
            todo = [f for f in facts if f not in cache]
            if todo:
                for f, v in zip(todo, self.embedder(todo)):
                    cache[f] = [float(x) for x in v]
            with open(cache_path, "w", encoding="utf-8") as fh:
                json.dump({f: cache[f] for f in facts}, fh)
            q = self.embedder([text[:500]], query=True)[0]
            mat = np.asarray([cache[f] for f in facts], np.float32)
            order = np.argsort(-(mat @ q))[:k]
            keep = set(int(i) for i in order) | {len(facts) - 1}  # the newest fact always stays
            return [f for i, f in enumerate(facts) if i in keep]
        except Exception:  # noqa: BLE001 - embeddings are a bonus: fall back to the newest facts
            return facts[-self.LIMIT:]

    def add(self, fact):
        with self.lock:
            facts = self.facts()
            if fact not in facts:
                facts.append(fact)
                self._save(facts)

    def remove(self, text):
        with self.lock:
            facts = self.facts()
            keep = [f for f in facts if text.lower() not in f.lower()]
            self._save(keep)
            return len(facts) - len(keep)


# ---------- safe calculator ----------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {n: getattr(math, n) for n in ("sqrt", "sin", "cos", "tan", "log", "log2", "log10",
                                        "exp", "floor", "ceil", "factorial", "radians", "degrees")}
_FUNCS.update(abs=abs, round=round, min=min, max=max)
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("unsupported expression")


def calculate(expression):
    expr = expression.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", ".")
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except Exception as e:  # noqa: BLE001 - report any math error to the model
        return f"ERROR: could not calculate '{expression}': {e}"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        value = int(value)
    return f"{expression} = {value}"


# ---------- subnetting (CCNA) ----------
def subnet(address, new_prefix=None):
    a = address.strip()
    m = re.match(r"^([\d.]+)\s+([\d.]+)$", a)  # "192.168.1.0 255.255.255.0"
    if m:
        a = f"{m.group(1)}/{m.group(2)}"
    try:
        iface = ipaddress.ip_interface(a)
    except ValueError as e:
        return f"ERROR: {e}"
    net = iface.network
    lines = [f"Address: {iface.ip}", f"Network: {net.network_address}/{net.prefixlen}",
             f"Subnet mask: {net.netmask}", f"Wildcard mask: {net.hostmask}"]
    if net.version == 4:
        lines.append(f"Broadcast: {net.broadcast_address}")
        if net.prefixlen <= 30:
            lines.append(f"Usable hosts: {net.network_address + 1} - {net.broadcast_address - 1}"
                         f" ({net.num_addresses - 2} hosts)")
        else:
            lines.append(f"Addresses: {net.num_addresses} (/{net.prefixlen}, point-to-point or host)")
        first = int(str(net.network_address).split(".")[0])
        cls = "A" if first < 128 else "B" if first < 192 else "C" if first < 224 else "D/E"
        lines.append(f"Class: {cls}, private: {net.is_private}")
    else:
        lines.append(f"Addresses: {net.num_addresses}")
    if new_prefix:
        try:
            p = int(str(new_prefix).lstrip("/"))
            subs = list(net.subnets(new_prefix=p))
        except ValueError as e:
            return f"ERROR: {e}"
        lines.append(f"Split into /{p}: {len(subs)} subnets")
        for s in subs[:16]:
            if s.version == 4 and s.prefixlen <= 30:
                lines.append(f"  {s} hosts {s.network_address + 1}-{s.broadcast_address - 1}"
                             f" broadcast {s.broadcast_address}")
            else:
                lines.append(f"  {s}")
        if len(subs) > 16:
            lines.append(f"  ... {len(subs) - 16} more")
    return "\n".join(lines)


# ---------- PC tools ----------
_apps_cache = {"t": 0, "apps": []}


def start_apps():
    """Installed apps from the Start menu (name, AppID). Cached for 10 minutes."""
    if time.time() - _apps_cache["t"] < 600 and _apps_cache["apps"]:
        return _apps_cache["apps"]
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             PS_UTF8 + "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            creationflags=NO_WINDOW).stdout or ""
        data = json.loads(out) if out.strip() else []
        apps = [(d["Name"], d["AppID"]) for d in (data if isinstance(data, list) else [data])]
    except (OSError, ValueError, subprocess.TimeoutExpired, KeyError):
        apps = []
    _apps_cache.update(t=time.time(), apps=apps)
    return apps


def best_app(query, apps):
    q = query.lower().strip()
    best, score = None, 0
    for name, appid in apps:
        n = name.lower()
        s = 3 if n == q else 2 if n.startswith(q) else 1 if q in n else 0
        if s > score or (s == score and s and len(name) < len(best[0])):
            best, score = (name, appid), s
    return best


def open_thing(target):
    t = target.strip().strip('"')
    if re.match(r"^(https?://|www\.)", t, re.I) or re.match(r"^[\w-]+\.(com|hu|org|net|io|dev|gg)(/\S*)?$", t, re.I):
        url = t if t.lower().startswith("http") else "https://" + t
        webbrowser.open(url)
        return f"Opened {url} in the browser."
    p = os.path.expandvars(os.path.expanduser(t))
    if os.path.exists(p):
        os.startfile(p)
        return f"Opened {p}"
    app = best_app(t, start_apps())
    if app:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app[1]}"], creationflags=NO_WINDOW)
        return f"Started {app[0]}."
    exe = shutil.which(t)
    if exe:
        subprocess.Popen([exe], creationflags=NO_WINDOW)
        return f"Started {exe}"
    return f"ERROR: no app, file or website called '{t}' was found. Nothing was opened."


SKIP_DIRS = {"appdata", "node_modules", ".git", "__pycache__", "$recycle.bin", ".cache", "site-packages"}


def find_files(query, folder=""):
    root = os.path.expandvars(os.path.expanduser(folder)) if folder else HOME
    if not os.path.isdir(root):
        return f"ERROR: folder not found: {root}"
    words = [w.lower() for w in query.split() if w]
    found, deadline = [], time.time() + 5
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames + dirnames:
            if all(w in name.lower() for w in words):
                found.append(os.path.join(dirpath, name))
                if len(found) >= 30:
                    break
        if len(found) >= 30 or time.time() > deadline:
            break
    if not found:
        return f"No files matching '{query}' in {root}."
    return "\n".join(found)


def read_file(path):
    p = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
    if not os.path.isfile(p):
        return f"ERROR: file not found: {p}"
    if p.lower().endswith(".docx"):
        try:
            import docx  # python-docx, optional
            return "\n".join(par.text for par in docx.Document(p).paragraphs)[:15000]
        except ImportError:
            return "ERROR: reading .docx needs python-docx (pip install python-docx)"
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read(15001)
    except OSError as e:
        return f"ERROR: {e}"
    return text[:15000] + ("\n[... cut, file is longer]" if len(text) > 15000 else "")


CODE_EXT = (".py", ".js", ".mjs", ".ts", ".html", ".htm", ".css", ".java", ".cs", ".c", ".cpp", ".h",
            ".ps1", ".bat", ".cmd", ".lua", ".luau", ".sh", ".php", ".rb", ".go", ".rs", ".kt", ".swift")


def write_file(path, content):
    if path.strip().strip('"').lower().endswith(CODE_EXT):
        name = os.path.basename(path.strip().strip('"'))
        return (f"ERROR: code is not saved with write_file. Write it in your answer as a code block whose "
                f"first line is `# file: {name}` (or `// file:` / `<!-- file: -->`), the app saves it "
                f"in the code folder, then use run_code.")
    p = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
    if not os.path.isabs(p):
        p = os.path.join(HOME, "Desktop", p)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        return f"ERROR: {e}"
    return f"Saved {len(content)} characters to {p}"


def run_powershell(command, admin=False):
    if admin:
        from control import run_powershell_admin
        return run_powershell_admin(command)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", PS_UTF8 + command],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "ERROR: command timed out after 60 s"
    out = ((r.stdout or "") + ("\n" + r.stderr if (r.stderr or "").strip() else "")).strip()
    return f"exit code {r.returncode}\n{out[:4000] or '(no output)'}"


def system_info():
    import psutil
    lines = [f"CPU: {psutil.cpu_percent(interval=0.3)}% used",
             f"RAM: {psutil.virtual_memory().percent}% used of {psutil.virtual_memory().total / 2**30:.0f} GB"]
    for d in ("C:\\", "E:\\"):
        try:
            u = psutil.disk_usage(d)
            lines.append(f"Disk {d} {u.free / 2**30:.0f} GB free of {u.total / 2**30:.0f} GB")
        except OSError:
            pass
    try:
        g = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                            "--format=csv,noheader"], capture_output=True, text=True, timeout=5,
                           creationflags=NO_WINDOW).stdout.strip()
        if g:
            lines.append(f"GPU: {g}")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "\n".join(lines)


def screenshot_b64(with_size=False):
    from PIL import ImageGrab
    img = ImageGrab.grab()
    size = img.size  # real screen pixels, for turning vision coordinates into clicks
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=80)
    b64 = base64.b64encode(buf.getvalue()).decode()
    return (b64, size) if with_size else b64


# ---------- registry ----------
def _p(**props):
    return props


class Tools:
    def __init__(self, llm, memory):
        self.llm, self.memory = llm, memory
        s = {"type": "string"}
        # name: (description, properties, required, needs_allow, function)
        self.spec = {
            "get_time": ("Current date and time.", {}, [], False,
                         lambda: dt.datetime.now().strftime("%Y-%m-%d %A %H:%M")),
            "calculate": ("Exact math. Use for ANY arithmetic instead of guessing.",
                          _p(expression=s), ["expression"], False, calculate),
            "subnet": ("IPv4/IPv6 subnet calculator: network, mask, broadcast, hosts. "
                       "Optional new_prefix splits it into smaller subnets.",
                       _p(address={"type": "string", "description": "e.g. 192.168.1.0/24"},
                          new_prefix={"type": "integer"}), ["address"], False, subnet),
            "open": ("Open an app (by name), a website or a file/folder on the PC.",
                     _p(target=s), ["target"], False, open_thing),
            "find_files": ("Search files and folders by name. folder defaults to the user's home.",
                           _p(query=s, folder=s), ["query"], False, find_files),
            "read_file": ("Read a text or .docx file.", _p(path=s), ["path"], False, read_file),
            "write_file": ("Create or overwrite a text/notes file (NOT code: code goes in a `file:` code "
                           "block in your answer). Relative paths go to the Desktop.",
                           _p(path=s, content=s), ["path", "content"], True, write_file),
            "run_powershell": ("Run a PowerShell command on the PC and get its output. admin=true runs it as "
                               "administrator (Windows asks the user to confirm) for system-wide changes.",
                               _p(command=s, admin={"type": "boolean"}), ["command"], True, run_powershell),
            "look_at_screen": ("Look at the user's screen and answer a question about it.",
                               _p(question=s), ["question"], False, self._look),
            "system_info": ("PC status: CPU and RAM usage, FREE DISK SPACE on C: and E:, GPU usage and "
                            "temperature. Use this (not run_powershell) for any 'how much space / RAM / "
                            "how busy is my PC' question.", {}, [], False, system_info),
            "remember": ("Save a lasting fact about the user: their subjects, projects, preferences, goals, setup or "
                         "routines. Call it when they ask you to remember something AND when they tell you something "
                         "about themselves that will matter later. One short fact per call, in plain words.",
                         _p(fact=s), ["fact"], False, self._remember),
            "forget": ("Delete remembered facts containing this text.", _p(text=s), ["text"], False,
                       self._forget),
        }

        self.previews = {}
        self.plugins = set()
        self.groups = {}

    def add_tool(self, name, description, properties, required, needs_allow, fn, preview=None,
                 plugin=False, group="core"):
        self.spec[name] = (description, properties, required, needs_allow, fn)
        self.groups[name] = "plugins" if plugin else group
        if preview:
            self.previews[name] = preview
        if plugin:
            self.plugins.add(name)

    def clear_plugins(self):
        for n in self.plugins:
            self.spec.pop(n, None)
        self.plugins = set()

    def is_plugin(self, name):
        return name in self.plugins

    def preview(self, name, args):
        fn = self.previews.get(name)
        try:
            return fn(args) if fn else None
        except Exception as e:  # noqa: BLE001 - a preview must never break the Allow card
            return f"(no preview: {e})"

    def schemas(self, exclude=(), groups=None):
        """groups=None: every tool; else only tools in those groups (core and plugins always)."""
        keep = None if groups is None else set(groups) | {"core", "plugins"}
        return [{"type": "function", "function": {
            "name": n, "description": d,
            "parameters": {"type": "object", "properties": props, "required": req}}}
            for n, (d, props, req, _a, _f) in self.spec.items()
            if n not in exclude and (keep is None or self.groups.get(n, "core") in keep)]

    def wrap(self, name, before):
        """Run before() each time the tool is used (e.g. to note that outside content came in)."""
        d, props, req, allow, fn = self.spec[name]

        def wrapped(**a):
            before()
            return fn(**a)
        self.spec[name] = (d, props, req, allow, wrapped)

    def group_of(self, name):
        return self.groups.get(name, "core")

    def needs_allow(self, name):
        return name in self.spec and self.spec[name][3]

    def call(self, name, args, ask_allow=None):
        if name not in self.spec:
            return f"ERROR: there is no tool called {name}."
        _d, props, req, allow, fn = self.spec[name]
        args = {k: v for k, v in (args or {}).items() if k in props}
        missing = [r for r in req if r not in args or args[r] in ("", None)]
        if missing:
            return f"ERROR: missing argument(s): {', '.join(missing)}"
        if allow:
            answer = ask_allow(name, args) if ask_allow else False
            if answer == "suggested":
                return ("Not done yet: saved as a suggestion. The user can approve it later in Settings > "
                        "Self-improvement. Tell them it is waiting for their OK.")
            if answer == "skipped":
                return "ERROR: this needs the user's OK and nobody is here (scheduled run), so it was skipped."
            if not answer:
                return "ERROR: the user did NOT allow this. It was not done."
        try:
            return str(fn(**args))
        except Exception as e:  # noqa: BLE001 - surface any tool failure to the model
            return f"ERROR: {type(e).__name__}: {e}"

    def _look(self, question):
        return self.llm.vision(
            f"Describe what is on this screenshot that answers: {question}. Be short and concrete.",
            screenshot_b64())

    def _remember(self, fact):
        self.memory.add(fact.strip())
        return f"Remembered: {fact.strip()}"

    def _forget(self, text):
        n = self.memory.remove(text)
        return f"Forgot {n} fact(s)." if n else f"No remembered fact contains '{text}'."
