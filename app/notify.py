"""Optional webhook messages, for example to Home Assistant.

Set BTRFS_UI_WEBHOOK_URL and btrfs-ui sends a small JSON document to that
address when something needs attention:

    {"event": "scrub_errors", "title": "...", "message": "...", "filesystem": "tank"}

Events: scrub_started, scrub_errors, scrub_ok, schedule_failed and test (the button in
Settings). All but the last can be switched on or off in Settings. The choices are kept in
<data_dir>/notifications.json. Until one is made, errors and failures are on, a scrub
starting is off, and clean scrubs are on only with BTRFS_UI_WEBHOOK_SCRUB_OK=1.

The URL usually contains a secret (Home Assistant's webhook id), so it is
never logged or sent to the browser; only its host is.
"""

import json
import logging
import os
import tempfile
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import btrfs, proc
from .fs import ApiError

log = logging.getLogger("btrfs-ui")
B = btrfs.BTRFS

EVENTS = ("scrub_started", "scrub_errors", "scrub_ok", "schedule_failed")  # the ones that can be switched
CHOICES_FILE = "notifications.json"


class NotifyError(Exception):
    pass


def _post(url, payload, timeout=10):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "btrfs-ui"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(1024)
    except urllib.error.HTTPError as e:
        raise NotifyError(f"The webhook answered HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        raise NotifyError("Could not reach the webhook: " + str(getattr(e, "reason", e))) from None


def _scrub_status(f):
    rc, out, err = proc.run([B, "scrub", "status", f.primary.mount_point], check=False)
    return btrfs.scrub_summary(out or err)


class Notifier:
    def __init__(self, cfg, registry, post=None, scrub_status=None):
        self.url = cfg.webhook_url
        self.defaults = {"scrub_started": False, "scrub_errors": True, "scrub_ok": cfg.webhook_scrub_ok,
                         "schedule_failed": True}
        self.dir = cfg.data_dir
        self.path = os.path.join(self.dir, CHOICES_FILE)
        self.lock = threading.Lock()
        self.choices = {}   # what was ticked or unticked in Settings
        self.reason = None  # why the choices cannot be changed, or None when they can
        self._load()
        self.registry = registry
        self._post = post or _post
        self._scrub_status = scrub_status or _scrub_status
        self._seen = {}  # filesystem id -> (scrub running, "Scrub started" text)
        self._thread = None

    @property
    def enabled(self):
        return bool(self.url)

    @property
    def host(self):
        """Where messages go, without the secret part of the address."""
        if not self.url:
            return None
        u = urlsplit(self.url)
        return f"{u.hostname}:{u.port}" if u.port else u.hostname

    # -- which messages are wanted --

    def _load(self):
        if not os.path.isdir(self.dir):
            self.reason = f"Mount a folder at {self.dir} to change these."
            return
        if not os.access(self.dir, os.W_OK):
            self.reason = f"{self.dir} is not writable, so these cannot be changed."
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            data = None
        events = data.get("events") if isinstance(data, dict) else None
        if not isinstance(events, dict) or not all(isinstance(v, bool) for v in events.values()):
            # Never "repair" it by overwriting: the file may be the only copy of the choices.
            self.reason = f"{self.path} could not be read. Fix or remove it, then restart."
            return
        self.choices = {k: v for k, v in events.items() if k in EVENTS}

    def wants(self, event):
        if event not in EVENTS:
            return True  # the test message is always sent
        return self.choices.get(event, self.defaults[event])

    def events(self):
        return {e: self.wants(e) for e in EVENTS}

    def save(self, events):
        """Remember which messages are wanted. Only the ones given change."""
        if self.reason:
            raise ApiError(self.reason)
        if not isinstance(events, dict) or not events:
            raise ApiError("Missing notification settings")
        for name, value in events.items():
            if name not in EVENTS:
                raise ApiError(f"Unknown notification '{name}'")
            if not isinstance(value, bool):
                raise ApiError(f"'{name}' must be true or false")
        with self.lock:
            merged = {**self.choices, **events}
            try:
                self._write(merged)
            except OSError as e:
                raise ApiError(f"Could not save: {e.strerror or e}", 500) from None
            self.choices = merged

    def _write(self, events):
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".notifications-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "events": events}, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # -- sending --

    def send(self, event, title, message, filesystem=None):
        """Send one message and wait for the answer. Raises NotifyError."""
        self._post(self.url, {"event": event, "title": title,
                              "message": message, "filesystem": filesystem})

    def notify(self, event, title, message, filesystem=None):
        """Send in the background. A message that cannot be delivered is logged."""
        if not self.enabled or not self.wants(event):
            return

        def work():
            try:
                self.send(event, title, message, filesystem)
            except NotifyError as e:
                log.warning("Webhook message '%s' was not delivered: %s", event, e)

        threading.Thread(target=work, name="webhook", daemon=True).start()

    # -- watching scrubs --

    def start(self, interval=60):
        if not self.enabled or self._thread:
            return

        def loop():
            while True:
                try:
                    self.check_scrubs()
                except Exception:
                    log.exception("scrub check failed")
                threading.Event().wait(interval)

        self._thread = threading.Thread(target=loop, name="scrub-watch", daemon=True)
        self._thread.start()
        log.info("Webhook notifications go to %s", self.host)

    def check_scrubs(self):
        """Look at every filesystem once and report scrubs that started or finished since the last look.

        Nothing is reported on the first look, so a restart does not repeat old results.
        """
        for f in self.registry.all():
            try:
                summary = self._scrub_status(f)
            except Exception:
                log.exception("could not read the scrub status of %s", f.label)
                continue
            self._scrub_seen(f, summary)

    def _scrub_seen(self, f, summary):
        pairs = dict(summary["pairs"])
        started = pairs.get("Scrub started")
        before = self._seen.get(f.id)
        self._seen[f.id] = (summary["running"], started)
        if before is None:
            return
        if summary["running"]:
            # Running now, and not running (or a different scrub) at the last look.
            if self.wants("scrub_started") and (not before[0] or started != before[1]):
                name = f.label or f.primary.mount_point
                self.notify("scrub_started", f"btrfs-ui: Scrub started on {name}",
                            f"A scrub started on {name}. The disks will be busy and slower until it finishes.", name)
            return
        was_running, started_before = before
        # Finished while we watched, or so quickly that it was never seen running.
        if not (was_running or started != started_before):
            return
        if summary["status"] != "finished":
            return  # cancelled or interrupted, not a result
        errors = pairs.get("Error summary")
        if errors is None:
            return
        name = f.label or f.primary.mount_point
        if errors.strip().lower() == "no errors found":
            if self.wants("scrub_ok"):
                self.notify("scrub_ok", f"btrfs-ui: Scrub successful on {name}",
                            f"The scrub on {name} finished with no errors.", name)
        else:
            counts = [f"{k.lower()} {pairs[k]}" for k in ("Corrected", "Uncorrectable", "Unverified")
                      if k in pairs]
            bad = pairs.get("Uncorrectable", "0").strip() not in ("0", "")
            self.notify("scrub_errors", f"btrfs-ui: Scrub found {'uncorrectable ' if bad else ''}errors on {name}",
                        f"The scrub on {name} finished with errors: {errors}"
                        + (f" ({', '.join(counts)})." if counts else "."), name)
