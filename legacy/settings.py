"""User settings changed from the app (data/settings.json), on top of config.json."""
import json
import os
import threading


class Settings:
    def __init__(self, path, defaults):
        self.path, self.defaults = path, dict(defaults)
        self.lock = threading.Lock()
        try:
            with open(path, encoding="utf-8-sig") as f:
                self.values = json.load(f)
        except (OSError, ValueError):
            self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, self.defaults.get(key, default))

    def set(self, key, value):
        with self.lock:
            self.values[key] = value
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.values, f, ensure_ascii=False, indent=1)
