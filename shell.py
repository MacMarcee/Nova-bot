"""Windows integration: Nova's icon on the window/taskbar, Desktop + Start menu
shortcuts (pinnable to the taskbar), start with Windows, a single running copy,
and Windows notifications."""
import ctypes
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "nova.ico")
APP_ID = "Nova.LocalAssistant"  # ties the window, the shortcuts and pinned taskbar icon together
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
user32 = ctypes.windll.user32


def set_app_id():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError):
        pass


# ---------- single instance ----------
_mutex = None


def already_running():
    """True if another Nova is running (then it is brought to the front)."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\NovaLocalAssistant")
    if ctypes.windll.kernel32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = user32.FindWindowW(None, "Nova")
    if hwnd:
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    return True


# ---------- window icon ----------
def own_window(title):
    pid = os.getpid()
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        p = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value == title:
                found.append(hwnd)
        return True
    user32.EnumWindows(cb, 0)
    return found[0] if found else None


def set_window_icon(title):
    hwnd = own_window(title)
    if not hwnd or not os.path.exists(ICON):
        return False
    user32.LoadImageW.restype = ctypes.c_void_p
    big = user32.LoadImageW(None, ICON, 1, 256, 256, 0x10)    # IMAGE_ICON, LR_LOADFROMFILE
    small = user32.LoadImageW(None, ICON, 1, 32, 32, 0x10)
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.SendMessageW(hwnd, 0x80, 1, big)    # WM_SETICON, ICON_BIG
    user32.SendMessageW(hwnd, 0x80, 0, small)  # ICON_SMALL
    return True


def flash(title):
    """Make the taskbar button blink (used when a routine finishes in the background)."""
    hwnd = own_window(title)
    if hwnd and user32.GetForegroundWindow() != hwnd:
        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint),
                        ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]
        user32.FlashWindowEx(ctypes.byref(FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 5, 0)))


# ---------- shortcuts ----------
def pythonw():
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.basename(exe).lower() == "pythonw.exe":
        return exe
    # the WindowsApps alias survives Python updates; the real versioned path does not
    alias = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", "pythonw.exe")
    return alias if os.path.exists(alias) else w


def _folder(name):
    return {"desktop": os.path.join(os.path.expanduser("~"), "Desktop"),
            "start_menu": os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs"),
            "startup": os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs",
                                    "Startup")}[name]


# Microsoft Store Python secretly redirects writes under AppData\Roaming into its own private folder,
# so Windows would never see a Start menu / Startup shortcut written by Python. A PowerShell child
# process is not redirected: shortcuts are built in Nova's folder, then PowerShell copies them in place.
def _ps(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=30)


def _q(path):
    return "'" + path.replace("'", "''") + "'"


def _real_exists(path):
    return _ps(f"Test-Path -LiteralPath {_q(path)}").stdout.strip() == "True"


def _clean_redirected(path):
    """Remove a copy that Store Python's redirection created earlier (it would confuse later checks)."""
    roaming = os.environ.get("APPDATA", "")
    pkg = os.path.dirname(os.path.dirname(sys.executable)) if "WindowsApps" in sys.executable else ""
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages")
    if path.lower().startswith(roaming.lower()) and os.path.isdir(local):
        for d in os.listdir(local):
            if d.startswith("PythonSoftwareFoundation.Python"):
                p = os.path.join(local, d, "LocalCache", "Roaming", os.path.relpath(path, roaming))
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
    return pkg


def make_shortcut(path, minimized=False):
    stage = os.path.join(HERE, "data", "shortcuts", ("startup-" if minimized else "") + os.path.basename(path))
    os.makedirs(os.path.dirname(stage), exist_ok=True)
    _build_shortcut(stage, minimized)
    _clean_redirected(path)
    r = _ps(f"New-Item -ItemType Directory -Force -Path {_q(os.path.dirname(path))} | Out-Null; "
            f"Copy-Item -LiteralPath {_q(stage)} -Destination {_q(path)} -Force")
    if r.returncode != 0 or not _real_exists(path):
        raise OSError(f"could not create {path}: {r.stderr.strip()[:200]}")
    return path


def _build_shortcut(path, minimized=False):
    import pythoncom
    import win32com.client
    from win32com.propsys import propsys, pscon
    pythoncom.CoInitialize()
    try:
        if os.path.exists(path):
            os.remove(path)
        sc = win32com.client.Dispatch("WScript.Shell").CreateShortcut(path)
        sc.TargetPath = pythonw()
        sc.Arguments = f'"{os.path.join(HERE, "app.py")}"' + (" --minimized" if minimized else "")
        sc.WorkingDirectory = HERE
        sc.IconLocation = f"{ICON},0"
        sc.Description = "Nova, your local AI assistant"
        sc.WindowStyle = 7 if minimized else 1
        sc.Save()
        store = propsys.SHGetPropertyStoreFromParsingName(path, None, 2, propsys.IID_IPropertyStore)
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
        store.Commit()
    finally:
        pythoncom.CoUninitialize()
    return path


def install_shortcuts():
    """Desktop + Start menu shortcuts with Nova's icon. Replaces the old Nova.bat shortcut."""
    done = []
    for where in ("desktop", "start_menu"):
        p = os.path.join(_folder(where), "Nova.lnk")
        try:
            make_shortcut(p)
            done.append(p)
        except Exception as e:  # noqa: BLE001 - shortcuts are a convenience
            import logging
            logging.getLogger("nova").warning("shortcut %s failed: %s", p, e)
    return done


def startup_enabled():
    return _real_exists(os.path.join(_folder("startup"), "Nova.lnk"))


def set_startup(on):
    p = os.path.join(_folder("startup"), "Nova.lnk")
    if on:
        make_shortcut(p, minimized=True)
    else:
        _clean_redirected(p)
        _ps(f"Remove-Item -LiteralPath {_q(p)} -ErrorAction SilentlyContinue")
    return startup_enabled()


# ---------- notifications ----------
def notify(title, text, wait=False):
    """Windows toast notification (shown even when Nova is minimized). wait=True returns errors (for tests)."""
    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "''"))
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('<toast><visual><binding template=\"ToastGeneric\"><text>{esc(title)}</text>"
        f"<text>{esc(text[:250])}</text></binding></visual></toast>');"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)")
    try:
        if wait:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                               creationflags=NO_WINDOW, timeout=30)
            return r.returncode, r.stderr.strip()[:400]
        subprocess.Popen(["powershell", "-NoProfile", "-Command", script], creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
