"""Full PC control: mouse, keyboard, windows, on-screen elements, Windows
settings and administrator commands, plus the danger check that decides when
Nova must still ask (see safety levels in app.py)."""
import ctypes
import json
import os
import re
import subprocess
import tempfile
import time
from ctypes import wintypes

try:  # real pixels, so coordinates match screenshots on scaled displays
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (AttributeError, OSError):
    pass

user32 = ctypes.windll.user32
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---------------------------------------------------------------- danger check
DELETE = r"(remove-item|\brm\b|\brmdir\b|\brd\b|\bdel\b|\berase\b|\bri\b)"
PROTECTED = (r"(['\"\s]|^)([a-z]:\\?\*?|[a-z]:\\windows|[a-z]:\\users|[a-z]:\\users\\[^\\'\"\s]+|"
             r"[a-z]:\\program files( \(x86\))?|[a-z]:\\programdata|\$env:(systemroot|windir|userprofile|"
             r"homepath|programfiles)|~|.*system32)\\?(['\"\s]|$)")
CATASTROPHIC = [
    (re.compile(r"\bformat\b.*\b[a-z]:|\bformat-volume\b|\bmkfs\b", re.I), "formats a drive"),
    (re.compile(r"\b(diskpart|clear-disk|initialize-disk|remove-partition)\b", re.I), "erases disks or partitions"),
    (re.compile(r"\bbcdedit\b", re.I), "changes how Windows boots"),
    (re.compile(r"\bcipher\s+/w", re.I), "wipes free disk space"),
    (re.compile(r"vssadmin\s+delete", re.I), "deletes system restore points"),
    (re.compile(DELETE + r".*" + PROTECTED, re.I), "deletes Windows, Program Files, a whole drive or a user folder"),
]
DANGEROUS = [
    (re.compile(DELETE, re.I), "deletes files"),
    (re.compile(r"\breg(\.exe)?\s+(add|delete|import)|(set|new|remove)-itemproperty|\bhk(lm|cu):", re.I), "changes the registry"),
    (re.compile(r"stop-process|taskkill|stop-service|\bsc(\.exe)?\s+(stop|delete|config)", re.I), "stops programs or services"),
    (re.compile(r"\bwinget\b|\bchoco\b|msiexec|uninstall-|install-package|remove-appxpackage", re.I), "installs or removes software"),
    (re.compile(r"stop-computer|restart-computer|\bshutdown\b|logoff", re.I), "shuts down, restarts or signs out"),
    (re.compile(r"\bnetsh\b|set-netfirewall|disable-netadapter|new-netfirewallrule", re.I), "changes network or firewall"),
    (re.compile(r"set-mppreference|set-executionpolicy|disable-|\bnet\s+(user|localgroup)|new-localuser", re.I), "changes security or user accounts"),
    (re.compile(r"(iwr|invoke-webrequest|curl|wget|irm|invoke-restmethod)\b.*\|\s*(iex|invoke-expression)", re.I), "downloads and runs code"),
    (re.compile(r"schtasks|register-scheduledtask|unregister-scheduledtask", re.I), "changes scheduled tasks"),
    (re.compile(r"\bmove-item\b|\bmove\b|\brename-item\b|\bren\b", re.I), "moves or renames files"),
]
DANGEROUS_SETTINGS = {"shutdown", "restart", "sleep", "sign_out"}


def danger(name, args):
    """('catastrophic' | 'dangerous' | None, reason)."""
    args = args or {}
    text = " ".join(str(v) for v in args.values())
    if name == "mail_send":  # an email can't be taken back: always asks, in every mode
        return "catastrophic", "sends an email"
    if name in ("run_powershell", "type_text"):
        for rx, why in CATASTROPHIC:
            if rx.search(text):
                return "catastrophic", why
    if name == "run_powershell":
        if args.get("admin"):
            return "dangerous", "runs as administrator"
        for rx, why in DANGEROUS:
            if rx.search(text):
                return "dangerous", why
    if name == "pc_setting" and str(args.get("setting", "")).lower() in DANGEROUS_SETTINGS:
        return "dangerous", f"{args.get('setting')} the PC"
    if name == "close_window":
        return "dangerous", "closes a window (unsaved work could be lost)"
    if name == "write_file":
        p = os.path.expandvars(os.path.expanduser(str(args.get("path", ""))))
        if os.path.isabs(p) and os.path.exists(p):
            return "dangerous", "overwrites an existing file"
    return None, ""


MODES = ("careful", "trusted", "full")


def should_ask(mode, name, args, always=()):
    """Decide whether Nova asks before a tool that needs permission.
    careful: always ask (unless the user chose 'Always allow' for this tool this session)
    trusted: ask only for dangerous actions
    full:    never ask
    Catastrophic actions ask in EVERY mode and can't be 'always allowed'.
    Returns (ask, level, reason)."""
    level, reason = danger(name, args)
    if level == "catastrophic":
        return True, level, reason
    if mode == "full":
        return False, level, reason
    if mode == "trusted":
        return level == "dangerous", level, reason
    return name not in always, level, reason


SELF_TOOLS = {"add_rule", "remove_rule", "create_tool", "delete_tool", "edit_own_code"}
SELF_CODE_TOOLS = {"create_tool", "delete_tool", "edit_own_code"}


def decide(mode, name, args, always=(), tainted=False, unattended=False, learn_auto=False,
           review_rules=False, from_phone=False):
    """The full permission decision. Returns (action, level, reason), action is one of:
    'allow' (go ahead), 'ask' (show an Allow card), 'suggest' (save for the user to approve later),
    'skip' (needs an OK but nobody is there).
    tainted: content from strangers (video, web page) is in this task -> ask for everything, any mode.
    unattended: a scheduled routine is running -> nobody can answer an Allow card.
    review_rules: lessons that came from outside content (videos, web pages) never apply by themselves:
    they wait in the suggestion list for one tap. from_phone: the request came from the phone page, so
    "Full control" is treated as "Trusted" (deleting, installing, admin commands and shutdowns still ask).
    learn_auto: the user lets Nova write lessons (rules) into itself by itself. add_rule then goes ahead
    even with outside content or nobody there: selfdev's rule filter blocks anything about safety,
    permissions, secrets, links or commands. New tools and code changes still need the user."""
    if name == "add_rule":
        own = str((args or {}).get("source", "")).strip().lower() in ("", "the user", "user", "you", "chat")
        if review_rules and (tainted or not own):  # a lesson from a video/page waits for the user's tap
            return "suggest", None, "lessons from outside content wait for your OK"
        if learn_auto:
            return "allow", None, "learning by itself (rule filter applies)"
    if from_phone and mode == "full":  # a command from the phone never gets more than Trusted
        mode = "trusted"
    if name in SELF_CODE_TOOLS:  # changing its own code/tools always needs the user, in every mode
        return ("suggest" if unattended else "ask"), "dangerous", "changes Nova's own code or tools"
    if tainted:
        mode, always = "careful", ()
    ask, level, reason = should_ask(mode, name, args, set(always))
    if not ask:
        return "allow", level, reason
    if unattended:
        return ("suggest" if name in SELF_TOOLS else "skip"), level, reason
    return "ask", level, reason


# ---------------------------------------------------------------- low-level input
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x2, 0x4
MOUSE = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
WHEEL = 0x800


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _key(vk=0, scan=0, flags=0):
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


def _mouse(flags, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(0, 0, data, flags, 0, 0)
    return i


VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
      "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
      "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "printscreen": 0x2C, "capslock": 0x14, "menu": 0x5D, "apps": 0x5D,
      "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD, "mute": 0xAD,
      "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1, "mediastop": 0xB2}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
MEDIA_KEYS = {0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3}  # safe to press whatever window is in front


def _vk(name):
    n = name.strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        r = user32.VkKeyScanW(ord(n))
        if r != -1:
            return r & 0xFF
    raise ValueError(f"unknown key '{name}'")


# ---------------------------------------------------------------- windows
def _title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _proc(hwnd):
    try:
        import psutil
        return psutil.Process(_pid(hwnd)).name()
    except Exception:  # noqa: BLE001
        return "?"


def _is_own(hwnd):
    """Nova's own window. Nova must never click/type there: it could press its own Allow button."""
    return bool(hwnd) and _pid(user32.GetAncestor(hwnd, 2) or hwnd) == os.getpid()


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def _window_at(x, y):
    user32.WindowFromPoint.argtypes = [_POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    return user32.WindowFromPoint(_POINT(x, y))


def windows():
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # no owner = real app window
            t = _title(hwnd)
            if t and t not in ("Program Manager", "Windows Input Experience"):
                out.append((hwnd, t, _proc(hwnd)))
        return True
    user32.EnumWindows(cb, 0)
    return out


def foreground():
    h = user32.GetForegroundWindow()
    return f"{_title(h) or '(no title)'} [{_proc(h)}]" if h else "(none)"


def _find_window(query):
    q = query.lower().strip()
    wins = windows()
    for h, t, p in wins:
        if q == t.lower() or q == p.lower().removesuffix(".exe"):
            return h, t
    for h, t, p in wins:
        if q in t.lower() or q in p.lower():
            return h, t
    raise ValueError(f"no open window matches '{query}'. Open windows: " + "; ".join(t for _h, t, _p in wins[:15]))


def _focus(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # restore
    _send(_key(0x12), _key(0x12, flags=KEYEVENTF_KEYUP))  # lets SetForegroundWindow work
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)


class Control:
    def __init__(self, llm=None, screenshot=None):
        self.llm, self.screenshot = llm, screenshot
        self.elements = []  # last ui_elements() result

    # ----- tools: windows -----
    def list_windows(self):
        wins = windows()
        return f"Active: {foreground()}\nOpen windows:\n" + "\n".join(f"- {t} [{p}]" for _h, t, p in wins[:40])

    def focus_window(self, window):
        try:
            h, t = _find_window(window)
        except ValueError as e:
            return f"ERROR: {e}"
        _focus(h)
        return f"Switched to: {foreground()}"

    def window_action(self, window, action):
        try:
            h, t = _find_window(window)
        except ValueError as e:
            return f"ERROR: {e}"
        a = action.lower()
        codes = {"minimize": 6, "maximize": 3, "restore": 9}
        if a not in codes:
            return "ERROR: action must be minimize, maximize or restore (use close_window to close)"
        user32.ShowWindow(h, codes[a])
        return f"{a.capitalize()}d '{t}'. Active: {foreground()}"

    def close_window(self, window):
        try:
            h, t = _find_window(window)
        except ValueError as e:
            return f"ERROR: {e}"
        user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE: the app can still ask to save
        time.sleep(0.5)
        return f"Asked '{t}' to close. Active: {foreground()}"

    # ----- tools: what is on screen -----
    def ui_elements(self, window=""):
        """Clickable things in the active window (or the named one), numbered for click."""
        import uiautomation as auto
        try:
            hwnd = _find_window(window)[0] if window else user32.GetForegroundWindow()
        except ValueError as e:
            return f"ERROR: {e}"
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return "ERROR: can't read that window."
        kinds = {"Button", "MenuItem", "ListItem", "Hyperlink", "Edit", "TabItem", "CheckBox", "RadioButton",
                 "TreeItem", "ComboBox", "MenuBar", "SplitButton", "Document", "DataItem", "Text"}
        found, deadline = [], time.time() + 2.0
        stack = [(root, 0)]
        while stack and len(found) < 150 and time.time() < deadline:
            c, d = stack.pop()
            try:
                kids = c.GetChildren()
            except Exception:  # noqa: BLE001
                continue
            for ch in reversed(kids):
                stack.append((ch, d + 1)) if d < 25 else None
            try:
                kind = c.ControlTypeName.removesuffix("Control")
                name = (c.Name or "").strip()
                if c is root or kind not in kinds or not name or c.IsOffscreen:
                    continue
                if kind == "Text" and len(name) > 60:
                    continue
                r = c.BoundingRectangle
                if r.width() <= 0 or r.height() <= 0:
                    continue
                found.append((kind, name[:70], (r.left + r.right) // 2, (r.top + r.bottom) // 2))
            except Exception:  # noqa: BLE001
                continue
        self.elements = found
        if not found:
            return f"Active: {foreground()}\nNo readable elements. Use look_at_screen or click with a description."
        return f"Active: {foreground()}\n" + "\n".join(
            f"[{i + 1}] {k} '{n}'" for i, (k, n, _x, _y) in enumerate(found))

    def _locate(self, target):
        t = str(target).strip()
        m = re.fullmatch(r"\[?(\d+)\]?", t)
        if m and self.elements:
            i = int(m.group(1)) - 1
            if 0 <= i < len(self.elements):
                k, n, x, y = self.elements[i]
                return x, y, f"{k} '{n}'"
        m = re.fullmatch(r"\(?\s*(\d+)\s*[, ]\s*(\d+)\s*\)?", t)
        if m:
            return int(m.group(1)), int(m.group(2)), f"({m.group(1)}, {m.group(2)})"
        if not self.elements:
            self.ui_elements()
        low = t.lower().strip("'\"")
        for k, n, x, y in self.elements:
            if n.lower() == low:
                return x, y, f"{k} '{n}'"
        for k, n, x, y in self.elements:
            if low in n.lower():
                return x, y, f"{k} '{n}'"
        return self._vision_locate(t)

    def _vision_locate(self, description):
        if not (self.llm and self.screenshot):
            raise ValueError(f"couldn't find '{description}' on screen")
        b64, (w, h) = self.screenshot(with_size=True)
        reply = self.llm.vision(
            f"Find this on the screenshot: {description}. Reply ONLY with JSON "
            '{"x": <0-1000>, "y": <0-1000>} (coordinates relative to the image, 0-1000 scale), '
            'or {"none": true} if it is not visible.', b64)
        if "none" in reply.lower():
            raise ValueError(f"'{description}' is not visible on the screen")
        m = re.search(r'"x"\s*:\s*(\d+(?:\.\d+)?).*?"y"\s*:\s*(\d+(?:\.\d+)?)', reply, re.S)
        if not m:
            raise ValueError(f"couldn't find '{description}' on screen")
        x, y = float(m.group(1)), float(m.group(2))
        return int(x * w / 1000), int(y * h / 1000), f"'{description}' (found by looking)"

    # ----- tools: mouse + keyboard -----
    def _bring(self, window):
        """Bring `window` to the front and make sure it really is in front. Raises ValueError."""
        deadline = time.time() + 5  # an app that was just opened needs a moment to show its window
        while True:
            try:
                h, t = _find_window(window)
                break
            except ValueError:
                if time.time() > deadline:
                    raise
                time.sleep(0.3)
        if _is_own(h):
            raise ValueError("that is my own window, I don't click or type in it")
        for _ in range(2):
            _focus(h)
            fg = user32.GetForegroundWindow()
            if fg == h or (fg and _pid(fg) == _pid(h)):
                return h, t
        raise ValueError(f"couldn't bring '{t}' to the front (the active window is {foreground()}), "
                         "so I did nothing")

    def click(self, target, button="left", double=False):
        try:
            x, y, what = self._locate(target)
        except ValueError as e:
            return f"ERROR: {e}"
        if _is_own(_window_at(x, y)):
            return "ERROR: that spot is inside my own window. I never click there (it could approve my own actions)."
        down, up = MOUSE.get(str(button).lower(), MOUSE["left"])
        user32.SetCursorPos(x, y)
        time.sleep(0.05)
        for _ in range(2 if double else 1):
            _send(_mouse(down), _mouse(up))
            time.sleep(0.08)
        time.sleep(0.4)
        self.elements = []  # the screen probably changed
        return f"{'Double-c' if double else 'C'}licked {what} at ({x}, {y}). Active: {foreground()}"

    def type_text(self, text, window, press_enter=False):
        try:
            self._bring(window)
        except ValueError as e:
            return f"ERROR: {e}. Nothing was typed."
        events = []
        for ch in text:
            if ch == "\n":
                events += [_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP)]
                continue
            raw = ch.encode("utf-16-le")  # 1 unit, or a surrogate pair for emoji
            for j in range(0, len(raw), 2):
                u = int.from_bytes(raw[j:j + 2], "little")
                events += [_key(scan=u, flags=KEYEVENTF_UNICODE),
                           _key(scan=u, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)]
        for i in range(0, len(events), 200):
            _send(*events[i:i + 200])
            time.sleep(0.01)
        if press_enter:
            _send(_key(0x0D), _key(0x0D, flags=KEYEVENTF_KEYUP))
        time.sleep(0.2)
        return f"Typed {len(text)} characters{' and pressed Enter' if press_enter else ''}. Active: {foreground()}"

    def press_keys(self, keys, window=""):
        """'ctrl+s', 'alt+tab', 'win+d', 'enter', or several separated by spaces: 'ctrl+a delete'."""
        try:
            combos = [[_vk(k) for k in combo.split("+") if k] for combo in keys.split()]
            if window:
                self._bring(window)
            elif _is_own(user32.GetForegroundWindow()) and not all(c and c[0] == 0x5B or
                                                                     set(c) <= MEDIA_KEYS for c in combos):
                raise ValueError("my own window is in front; say which window the keys are for")
            for vks in combos:
                _send(*[_key(v) for v in vks], *[_key(v, flags=KEYEVENTF_KEYUP) for v in reversed(vks)])
                time.sleep(0.12)
        except ValueError as e:
            return f"ERROR: {e}"
        time.sleep(0.3)
        self.elements = []
        return f"Pressed {keys}. Active: {foreground()}"

    def scroll(self, direction="down", amount=5, target=""):
        if target:
            try:
                x, y, _w = self._locate(target)
                user32.SetCursorPos(x, y)
            except ValueError as e:
                return f"ERROR: {e}"
        step = 120 * max(1, min(int(amount or 5), 50))
        _send(_mouse(WHEEL, (step if str(direction).lower() == "up" else -step) & 0xFFFFFFFF))
        time.sleep(0.3)
        self.elements = []
        return f"Scrolled {direction}. Active: {foreground()}"

    # ----- tools: settings -----
    SETTINGS = ("volume", "mute", "unmute", "dark_mode", "light_mode", "brightness", "wallpaper", "clipboard",
                "copy_to_clipboard", "lock", "sleep", "restart", "shutdown", "cancel_shutdown", "sign_out",
                "settings_page", "media")

    def pc_setting(self, setting, value=""):
        s, v = str(setting).lower().strip(), str(value or "").strip()
        try:
            if s in ("volume", "mute", "unmute"):
                from pycaw.pycaw import AudioUtilities
                ep = AudioUtilities.GetSpeakers().EndpointVolume
                if s != "volume":
                    ep.SetMute(1 if s == "mute" else 0, None)
                    return f"Sound {'muted' if s == 'mute' else 'on'}."
                if not v:
                    return f"Volume is {round(ep.GetMasterVolumeLevelScalar() * 100)}%."
                now = ep.GetMasterVolumeLevelScalar() * 100
                level = now + float(v) if v[0] in "+-" else float(v.rstrip("%"))
                level = max(0, min(100, level))
                ep.SetMasterVolumeLevelScalar(level / 100, None)
                if level > 0:
                    ep.SetMute(0, None)
                return f"Volume set to {round(level)}%."
            if s in ("dark_mode", "light_mode"):
                light = 1 if s == "light_mode" or v.lower() in ("off", "false", "0") else 0
                key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
                for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                    subprocess.run(["reg", "add", key, "/v", name, "/t", "REG_DWORD", "/d", str(light), "/f"],
                                   capture_output=True, creationflags=NO_WINDOW, check=True)
                return f"{'Light' if light else 'Dark'} mode on."
            if s == "brightness":
                r = _ps(f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
                        f".WmiSetBrightness(1,{int(float(v.rstrip('%') or 50))})")
                if "error" in r.lower() or "not supported" in r.lower() or "invalid" in r.lower():
                    return ("ERROR: this monitor doesn't let Windows change its brightness (normal for desktop "
                            "monitors; use the monitor's own buttons).")
                return f"Brightness set to {v}%."
            if s == "wallpaper":
                p = os.path.abspath(os.path.expandvars(os.path.expanduser(v)))
                if not os.path.isfile(p):
                    return f"ERROR: image not found: {p}"
                ok = user32.SystemParametersInfoW(20, 0, p, 3)
                return f"Wallpaper changed to {p}." if ok else "ERROR: Windows refused that image."
            if s == "clipboard":
                return "Clipboard contains:\n" + (_ps("Get-Clipboard -Raw")[:4000] or "(empty)")
            if s == "copy_to_clipboard":
                subprocess.run(["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"], input=v,
                               text=True, encoding="utf-8", creationflags=NO_WINDOW, timeout=10)
                return "Copied to the clipboard."
            if s == "lock":
                user32.LockWorkStation()
                return "Locked the PC."
            if s == "sleep":
                subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=NO_WINDOW)
                return "Putting the PC to sleep."
            if s in ("restart", "shutdown"):
                secs = int(v) if v.isdigit() else 30
                subprocess.run(["shutdown", "/r" if s == "restart" else "/s", "/t", str(secs)],
                               creationflags=NO_WINDOW, check=True)
                return f"The PC will {s} in {secs} seconds (say 'cancel shutdown' to stop it)."
            if s == "cancel_shutdown":
                r = subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=NO_WINDOW)
                return "Cancelled." if r.returncode == 0 else "There was nothing to cancel."
            if s == "sign_out":
                subprocess.Popen(["shutdown", "/l"], creationflags=NO_WINDOW)
                return "Signing out."
            if s == "settings_page":
                page = re.sub(r"[^a-z0-9-]", "", v.lower()) or "home"
                os.startfile(f"ms-settings:{page}")
                return f"Opened Settings > {page}."
            if s == "media":
                key = {"play": "playpause", "pause": "playpause", "next": "nexttrack", "previous": "prevtrack",
                       "stop": "mediastop"}.get(v.lower(), "playpause")
                vk = VK[key]
                _send(_key(vk), _key(vk, flags=KEYEVENTF_KEYUP))
                return f"Media: {v or 'play/pause'}."
        except Exception as e:  # noqa: BLE001
            return f"ERROR: {type(e).__name__}: {e}"
        return f"ERROR: unknown setting '{setting}'. Known: {', '.join(self.SETTINGS)}"

    def register(self, tools):
        s, i, b = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
        add = lambda *a, **k: tools.add_tool(*a, group="control", **k)  # noqa: E731
        add("list_windows", "List open app windows and which one is active.", {}, [], False, self.list_windows)
        add("focus_window", "Bring an open app window to the front (by title or app name).",
            {"window": s}, ["window"], False, self.focus_window)
        add("window_action", "Minimize, maximize or restore a window.", {"window": s, "action": s},
            ["window", "action"], False, self.window_action)
        add("close_window", "Close an app window (the app may ask to save).", {"window": s}, ["window"], True,
            self.close_window)
        add("ui_elements", "See the buttons, menus, fields and links in the active window (or a named one), "
            "numbered so you can click them. Do this before clicking in an app.", {"window": s}, [], False,
            self.ui_elements)
        add("click", "Click something: a number from ui_elements like '3', its name like 'Save', 'x,y' screen "
            "pixels, or a short description of what it looks like (then I look at the screen to find it).",
            {"target": s, "button": s, "double": b}, ["target"], True, self.click,
            preview=lambda a: f"Click {a.get('target')}" + (" twice" if a.get("double") else ""))
        add("type_text", "Type text like a keyboard (any language) into a window. window = the app's title or "
            "name (e.g. 'Notepad'); it is brought to the front first and nothing is typed if that fails. "
            "press_enter=true presses Enter after.", {"text": s, "window": s, "press_enter": b},
            ["text", "window"], True, self.type_text,
            preview=lambda a: f"Type into {a.get('window')}:\n{a.get('text', '')}"
            + ("\n(then press Enter)" if a.get("press_enter") else ""))
        add("press_keys", "Press keys or shortcuts in a window: 'ctrl+s', 'alt+tab', 'enter', 'ctrl+a delete'. "
            "Give window (app title or name) so the keys go to the right app; not needed for win+... or media "
            "keys.", {"keys": s, "window": s}, ["keys"], True, self.press_keys,
            preview=lambda a: f"Press {a.get('keys')} in {a.get('window') or foreground()}")
        add("scroll", "Scroll up or down (optionally over a target).", {"direction": s, "amount": i, "target": s},
            ["direction"], False, self.scroll)
        add("pc_setting", "Change Windows settings directly. setting: volume (value 0-100, '+10', '-10' or empty "
            "to read), mute, unmute, dark_mode, light_mode, brightness (0-100), wallpaper (image path), clipboard "
            "(read), copy_to_clipboard (value=text), media (play/pause/next/previous), lock, sleep, restart, "
            "shutdown (value=seconds), cancel_shutdown, sign_out, settings_page (value e.g. bluetooth, "
            "network-wifi, display, windowsupdate).", {"setting": s, "value": s}, ["setting"], True,
            self.pc_setting, preview=lambda a: f"{a.get('setting')} {a.get('value', '')}".strip())


def _ps(command, timeout=30):
    from tools import PS_UTF8
    r = subprocess.run(["powershell", "-NoProfile", "-Command", PS_UTF8 + command], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)
    return ((r.stdout or "") + (r.stderr or "")).strip()


def run_powershell_admin(command, timeout=120):
    """Run elevated: Windows shows its UAC prompt. Output comes back through a temp file."""
    d = tempfile.mkdtemp(prefix="nova_admin_")
    script, out = os.path.join(d, "cmd.ps1"), os.path.join(d, "out.txt")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(f"& {{\n{command}\n}} *>&1 | Out-File -FilePath '{out}' -Encoding utf8\n"
                f"exit $LASTEXITCODE\n")
    launcher = (f"try {{ $p = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru "
                f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','{script}'; exit $p.ExitCode }} "
                f"catch {{ Write-Output 'UAC_DECLINED'; exit 1223 }}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", launcher], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return f"ERROR: the admin command was still running after {timeout} s"
    if "UAC_DECLINED" in r.stdout or r.returncode == 1223:
        return "ERROR: the Windows admin prompt was declined, so nothing ran."
    try:
        with open(out, encoding="utf-8-sig", errors="replace") as f:
            text = f.read().strip()
    except OSError:
        text = ""
    return f"(ran as administrator) exit code {r.returncode}\n{text[:4000] or '(no output)'}"
