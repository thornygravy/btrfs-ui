"""Display preferences (theme, text size, units, ...), kept in <data_dir>/preferences.json.

They used to live in each browser's localStorage. Saved here they follow you to every browser
and phone. Without a /data volume nothing can be saved, and the page keeps its browser copy.
"""

import json
import os
import tempfile
import threading

from .fs import ApiError

FILE = "preferences.json"

# Same keys and values as SETTING_VALUES in app.js
ALLOWED = {
    "theme": ("auto", "light", "dark"),
    "size": ("small", "normal", "large"),
    "units": ("binary", "decimal"),
    "clock": ("24", "12", "auto"),
    "motion": ("on", "off"),
    "tab": ("overview", "subvolumes", "snapper", "schedules", "maintenance"),
}


class Preferences:
    def __init__(self, data_dir):
        self.dir = data_dir
        self.path = os.path.join(data_dir, FILE)
        self.lock = threading.Lock()
        self.values = None   # None until something has been saved
        self.reason = None   # why nothing can be saved, or None when it can
        self._load()

    def _load(self):
        if not os.path.isdir(self.dir):
            self.reason = f"Mount a folder at {self.dir} to save these in the app."
            return
        if not os.access(self.dir, os.W_OK):
            self.reason = f"{self.dir} is not writable, so these cannot be saved in the app."
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            data = None
        saved = data.get("settings") if isinstance(data, dict) else None
        if not isinstance(saved, dict):
            # Never "repair" it by overwriting: the file may be the only copy of the choices.
            self.reason = f"{self.path} could not be read. Fix or remove it, then restart."
            return
        # A value this version does not know (a newer or hand-edited file) is left out.
        self.values = {k: v for k, v in saved.items() if k in ALLOWED and v in ALLOWED[k]}

    def get(self):
        return None if self.values is None else dict(self.values)

    def save(self, settings):
        """Remember the given choices. Only the ones given change."""
        if self.reason:
            raise ApiError(self.reason)
        if not isinstance(settings, dict) or not settings:
            raise ApiError("Missing display settings")
        for key, value in settings.items():
            if key not in ALLOWED:
                raise ApiError(f"Unknown setting '{key}'")
            if not isinstance(value, str) or value not in ALLOWED[key]:
                raise ApiError(f"'{value}' is not a choice for '{key}'")
        with self.lock:
            merged = {**(self.values or {}), **settings}
            try:
                self._write(merged)
            except OSError as e:
                raise ApiError(f"Could not save: {e.strerror or e}", 500) from None
            self.values = merged

    def _write(self, settings):
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".preferences-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "settings": settings}, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
