"""Small encrypted store for login tokens and webhook links (KRÉTA, Moodle, Discord).
Encrypted with Windows DPAPI: only your Windows account on this PC can read them.
Passwords are never stored, only the tokens the services give back."""
import json
import os

import win32crypt

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "secrets")


def _path(name):
    return os.path.join(DIR, f"{name}.bin")


def load(name):
    try:
        with open(_path(name), "rb") as f:
            raw = win32crypt.CryptUnprotectData(f.read(), None, None, None, 0)[1]
        return json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, Exception):  # noqa: BLE001 - missing or unreadable = not connected
        return None


def save(name, data):
    os.makedirs(DIR, exist_ok=True)
    blob = win32crypt.CryptProtectData(json.dumps(data).encode("utf-8"), f"Nova {name}", None, None, None, 0)
    tmp = _path(name) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, _path(name))


def delete(name):
    try:
        os.remove(_path(name))
    except OSError:
        pass


def exists(name):
    return os.path.exists(_path(name))
