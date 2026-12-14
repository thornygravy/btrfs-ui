"""Optional MQTT publishing, so Home Assistant can show btrfs-ui as a device.

Turn it on in Settings → MQTT. btrfs-ui then connects to your broker and announces itself
with MQTT discovery: one device for this btrfs-ui and, for every filesystem, a few entities
(scrub, balance, trim, defrag, space, device errors and a problem flag). The details go in
each entity's attributes, so there are not hundreds of entities.

The settings are kept in <data_dir>/mqtt.json. That file holds the broker password, so it is
readable only by this user. The password is never sent to the browser.

Only keys that Home Assistant 2023.11 already knows are used in the discovery messages, so
the same messages work on old and new versions (the parser rejects keys it does not know).
"""

import json
import logging
import os
import re
import secrets
import ssl
import tempfile
import threading
import time

from . import btrfs, proc
from .fs import ApiError
from .stale import StaleCache

log = logging.getLogger("btrfs-ui")
B = btrfs.BTRFS

SETTINGS_FILE = "mqtt.json"
BASE = "btrfs-ui"            # first part of every topic this publishes to
SLOW_EVERY = 300             # seconds between looks at space and device errors (slow while a scrub runs)
DEFAULTS = {"enabled": False, "host": "", "port": 1883, "username": "", "password": "", "tls": False,
            "prefix": "homeassistant", "device_name": "btrfs-ui", "interval": 30}
_HOST = re.compile(r"[A-Za-z0-9._:-]+")
_PREFIX = re.compile(r"[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*")


class MqttError(Exception):
    pass


# ---- settings --------------------------------------------------------------

class MqttSettings:
    def __init__(self, data_dir):
        self.dir = data_dir
        self.path = os.path.join(data_dir, SETTINGS_FILE)
        self.lock = threading.Lock()
        self.values = dict(DEFAULTS)
        self.instance_id = None   # random, made the first time settings are saved
        self.reason = None        # why the settings cannot be changed, or None when they can
        self._load()

    def _load(self):
        if not os.path.isdir(self.dir):
            self.reason = f"Mount a folder at {self.dir} to use MQTT."
            return
        if not os.access(self.dir, os.W_OK):
            self.reason = f"{self.dir} is not writable, so MQTT cannot be set up."
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            data = None
        try:
            values = self.checked(data.get("settings", {}), base=dict(DEFAULTS), partial=True)
            iid = data.get("instance_id")
            if not (isinstance(iid, str) and re.fullmatch(r"[0-9a-f]{8}", iid)):
                raise ApiError("bad instance id")
        except (AttributeError, ApiError):
            # Never "repair" it by overwriting: the file may be the only copy of the password.
            self.reason = f"{self.path} could not be read. Fix or remove it, then restart."
            return
        self.values, self.instance_id = values, iid

    def snapshot(self):
        with self.lock:
            return dict(self.values), self.instance_id

    def public(self):
        v = {k: x for k, x in self.snapshot()[0].items() if k != "password"}
        v["password_set"] = bool(self.snapshot()[0]["password"])
        return v

    @staticmethod
    def checked(data, base, partial=False):
        """`base` with the given changes applied, or ApiError. The password changes only when given."""
        if not isinstance(data, dict):
            raise ApiError("Missing MQTT settings")
        out = dict(base)
        for key in data:
            if key not in DEFAULTS:
                if partial:
                    continue
                raise ApiError(f"Unknown MQTT setting '{key}'")
            value = data[key]
            if key == "password":
                if value is None:
                    continue   # not given: keep the one saved
                if not isinstance(value, str) or len(value) > 256:
                    raise ApiError("Password must be text of up to 256 characters")
            elif key in ("enabled", "tls"):
                if not isinstance(value, bool):
                    raise ApiError(f"'{key}' must be true or false")
            elif key in ("port", "interval"):
                lo, hi = (1, 65535) if key == "port" else (10, 3600)
                if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                    raise ApiError(f"{'Port' if key == 'port' else 'Update interval'} must be a number "
                                   f"from {lo} to {hi}")
            else:
                if not isinstance(value, str):
                    raise ApiError(f"'{key}' must be text")
                value = value.strip()
                if key == "host" and value and (len(value) > 253 or not _HOST.fullmatch(value)):
                    raise ApiError("Broker address may only contain letters, digits, dots, dashes and colons")
                if key == "prefix" and not (len(value) <= 64 and _PREFIX.fullmatch(value)):
                    raise ApiError("Discovery prefix may only contain letters, digits, dashes, underscores "
                                   "and slashes (default: homeassistant)")
                if key == "device_name" and not (1 <= len(value) <= 64 and value.isprintable()):
                    raise ApiError("Device name must be 1 to 64 characters")
                if key == "username" and (len(value) > 128 or not value.isprintable()):
                    raise ApiError("Username must be up to 128 characters")
            out[key] = value
        return out

    def update(self, data):
        if self.reason:
            raise ApiError(self.reason)
        with self.lock:
            new = self.checked(data, self.values)
            if new["enabled"] and not new["host"]:
                raise ApiError("Enter the address of your MQTT broker first")
            iid = self.instance_id or secrets.token_hex(4)
            try:
                self._write(new, iid)
            except OSError as e:
                raise ApiError(f"Could not save: {e.strerror or e}", 500) from None
            self.values, self.instance_id = new, iid

    def _write(self, values, iid):
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".mqtt-", suffix=".tmp")   # mode 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "instance_id": iid, "settings": values}, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


# ---- what is published -----------------------------------------------------

# key, platform, title, extra discovery keys, which topic carries it ("state" every cycle, "space" slowly)
ENTITIES = (
    ("scrub_status", "sensor", "Scrub Status", {"icon": "mdi:shield-search"}, "state"),
    ("scrub_progress", "sensor", "Scrub Progress",
     {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:progress-clock"}, "state"),
    ("balance_status", "sensor", "Balance Status", {"icon": "mdi:scale-balance"}, "state"),
    ("balance_progress", "sensor", "Balance Progress",
     {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:progress-clock"}, "state"),
    ("trim_status", "sensor", "Trim Status", {"icon": "mdi:content-cut"}, "state"),
    ("defrag_status", "sensor", "Defrag Status", {"icon": "mdi:harddisk"}, "state"),
    ("space_used", "sensor", "Space Used",
     {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:harddisk"}, "space"),
    ("device_errors", "sensor", "Device Errors",
     {"state_class": "measurement", "icon": "mdi:alert-circle-outline"}, "space"),
    ("problem", "binary_sensor", "Problem", {"device_class": "problem"}, "state"),
)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")


def fmt_left(seconds):
    """Time left, the short way the page writes it: 2h 14m, 1m 35s, 42s."""
    if seconds is None:
        return None
    s = int(seconds)
    if s >= 3600:
        return f"{s // 3600}h {s % 3600 // 60}m"
    if s >= 60:
        return f"{s // 60}m {s % 60}s"
    return f"{s}s"


def fs_info(f):
    path = f.primary.mount_point
    return {"id": f.id, "uuid": f.uuid, "label": f.label or "", "path": path, "name": f.label or path}


def discovery(info, settings, iid, version):
    """[(topic, payload)] announcing every entity of one filesystem."""
    node = f"btrfs_ui_{iid}"
    base = f"{BASE}/{iid}"
    fsbase = f"{base}/{info['uuid']}"
    device = {"identifiers": [node], "name": settings["device_name"], "manufacturer": "btrfs-ui",
              "model": "btrfs-ui", "sw_version": version}
    out = []
    for key, platform, title, extra, where in ENTITIES:
        topic = f"{fsbase}/{where}"
        cfg = {
            "name": f"{info['name']} - {title}",
            "unique_id": f"{node}_{info['uuid']}_{key}",
            "state_topic": topic,
            "value_template": "{{ value_json." + key + " }}",
            "json_attributes_topic": topic,
            "json_attributes_template": "{{ value_json.attr_" + key + " | tojson }}",
            "availability": [{"topic": f"{base}/status"}, {"topic": f"{fsbase}/availability"}],
            "availability_mode": "all",
            "device": device,
        }
        cfg.update(extra)
        out.append((f"{settings['prefix']}/{platform}/{node}/{info['uuid']}_{key}/config", cfg))
    return out


def job_state(job):
    return "Idle" if job is None else job["state"].capitalize()


def build_state(info, scrub, balance, trim, defrag, usage):
    """(state, space): the values and attributes to publish. `space` is None until it is known."""
    who = {"filesystem": info["label"] or info["path"], "path": info["path"], "uuid": info["uuid"]}
    pairs = dict(scrub.get("pairs") or [])

    s_running = bool(scrub.get("running"))
    s_attrs = dict(who, status=scrub.get("status"), progress=scrub.get("progress"),
                   time_left=fmt_left(scrub.get("time_left")), time_left_seconds=scrub.get("time_left"))
    s_attrs.update({slug(k): v for k, v in pairs.items() if slug(k) not in s_attrs and slug(k) != "status"})
    errors = pairs.get("Error summary")
    scrub_bad = bool(scrub.get("status") == "finished" and errors is not None
                     and errors.strip().lower() != "no errors found")

    b_state = balance.get("state")
    b_active = b_state in ("running", "paused", "cancelling")
    b_attrs = dict(who, state=b_state, progress=balance.get("progress"), details=balance.get("text"))

    def job_attrs(job):
        if job is None:
            return dict(who)
        return dict(who, title=job["title"], started=job["started_text"], result=job["state"],
                    exit_code=job["rc"], output="\n".join(job["output"]))

    scrub_state = scrub.get("status") or "unknown"
    reasons = []
    if scrub_bad:
        reasons.append("The last scrub found errors: " + errors.strip())

    space = None
    if usage is not None:
        u = usage.get("usage") or {}
        used_pct = round(u["used"] / u["device_size"] * 100, 1) if u.get("device_size") else 0
        devices = usage.get("devices") or []
        total = sum(d.get("error_total", 0) for d in devices)
        missing = [d["path"] for d in devices if d.get("missing")]
        if total:
            reasons.append(f"Devices have reported {total} error{'s' if total != 1 else ''}")
        if missing:
            reasons.append("Missing device: " + ", ".join(missing))
        alloc = {}
        for a in usage.get("allocation") or []:
            t = slug(a["type"])
            alloc.update({f"{t}_profile": a["profile"], f"{t}_allocated": a["total"], f"{t}_used": a["used"]})
        space = {
            "space_used": used_pct,
            "attr_space_used": dict(who, raw_size=u.get("device_size"), allocated=u.get("device_allocated"),
                                    used=u.get("used"), free_estimated=u.get("free_estimated"),
                                    free_estimated_min=u.get("free_estimated_min"),
                                    devices=[d["path"] for d in devices], **alloc),
            "device_errors": total,
            "attr_device_errors": dict(who, missing_devices=missing, devices={
                d["path"]: d.get("errors", {}) for d in devices}),
        }

    state = {
        "scrub_status": scrub_state.capitalize(),
        "attr_scrub_status": s_attrs,
        "scrub_progress": (scrub.get("progress") or 0) if s_running else 0,
        "attr_scrub_progress": dict(who, time_left=s_attrs["time_left"],
                                    time_left_seconds=s_attrs["time_left_seconds"], rate=pairs.get("Rate")),
        "balance_status": "Idle" if b_state in ("none", None) else b_state.capitalize(),
        "attr_balance_status": b_attrs,
        "balance_progress": (balance.get("progress") or 0) if b_active else 0,
        "attr_balance_progress": dict(who, state=b_state),
        "trim_status": job_state(trim), "attr_trim_status": job_attrs(trim),
        "defrag_status": job_state(defrag), "attr_defrag_status": job_attrs(defrag),
        "problem": "ON" if reasons else "OFF",
        "attr_problem": dict(who, reasons=reasons),
    }
    return state, space


# ---- the publisher ---------------------------------------------------------

def _paho_client(client_id):
    import paho.mqtt.client as mqtt
    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)


def _failed(reason_code):
    return bool(getattr(reason_code, "is_failure", reason_code not in (0, None)))


CONNECTION_KEYS = ("host", "port", "username", "password", "tls", "prefix")


class Publisher:
    def __init__(self, registry, settings, collect, jobs, version, factory=None):
        self.registry = registry
        self.settings = settings
        self.collect = collect            # f -> the Overview data (space, devices, ...); slow
        self.jobs = jobs
        self.version = version
        self._factory = factory or _paho_client
        self._slow = StaleCache(fresh=SLOW_EVERY)
        self._wake = threading.Event()
        self._thread = None
        self._client = None
        self._key = None                  # the connection settings the open client was made with
        self._up = threading.Event()      # set while the broker has accepted us
        self._error = None
        self._refused = False             # the broker said no; close and try again later
        self._force = True                # publish everything, even what has not changed
        self._last = {}                   # topic -> what was published last
        self._announced = {}              # filesystem uuid -> the discovery messages sent
        self._online = set()              # filesystems last published as available
        self.published = None             # when something was last published

    # -- control --

    def start(self):
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="mqtt", daemon=True)
        self._thread.start()

    def poke(self):
        """The settings changed: look at them now."""
        self._wake.set()

    def status(self):
        values, _ = self.settings.snapshot()
        if not values["enabled"]:
            state = "off"
        elif self._up.is_set():
            state = "connected"
        elif self._error:
            state = "error"
        else:
            state = "connecting"
        return {"state": state, "error": self._error if state != "connected" else None,
                "broker": f"{values['host']}:{values['port']}" if values["host"] else None,
                "published": self.published}

    # -- the loop --

    def _loop(self):
        while True:
            try:
                self._cycle()
            except Exception as e:  # noqa: BLE001 - keep publishing whatever went wrong this time
                log.exception("MQTT cycle failed")
                self._error = f"Unexpected error: {e}"
            values, _ = self.settings.snapshot()
            wait = values["interval"] if self._up.is_set() else min(values["interval"], 30)
            self._wake.wait(wait)
            self._wake.clear()

    def _cycle(self):
        values, iid = self.settings.snapshot()
        if not values["enabled"]:
            if self._client:
                self._close(say_offline=True)
            self._error = None
            return
        if not values["host"] or not iid:
            self._error = "No broker address set"
            return
        if self._refused:
            self._refused = False
            self._close(say_offline=False)   # the reason stays on show; the next round tries again
            return
        key = tuple(values[k] for k in CONNECTION_KEYS)
        if self._client and key != self._key:
            self._close(say_offline=True)
        if not self._client and not self._open(values, iid):
            return
        if not self._up.is_set():
            return   # waiting for the broker to say yes; on_connect wakes this loop
        self._publish_all(values, iid)

    # -- the connection --

    def _configure(self, client, values):
        if values["username"]:
            client.username_pw_set(values["username"], values["password"] or None)
        if values["tls"]:
            client.tls_set_context(ssl.create_default_context())

    def _open(self, values, iid):
        try:
            client = self._factory(f"btrfs-ui-{iid}")
        except ImportError:
            self._error = "The MQTT library (paho-mqtt) is not installed"
            return False
        self._configure(client, values)
        client.will_set(f"{BASE}/{iid}/status", "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        try:
            client.reconnect_delay_set(2, 60)
        except AttributeError:
            pass
        try:
            client.connect(values["host"], values["port"], keepalive=60)
        except (OSError, ValueError) as e:
            self._error = f"Could not reach {values['host']}:{values['port']}: {getattr(e, 'strerror', None) or e}"
            return False
        self._client = client
        self._key = tuple(values[k] for k in CONNECTION_KEYS)
        self._error = None
        client.loop_start()
        return True

    def _close(self, say_offline):
        client, self._client = self._client, None
        was_up = self._up.is_set()
        self._up.clear()
        self._last.clear()
        self._announced.clear()
        self._online.clear()
        self._force = True
        if client is None:
            return
        try:
            if say_offline and was_up:
                _, iid = self.settings.snapshot()
                client.publish(f"{BASE}/{iid}/status", "offline", qos=1, retain=True).wait_for_publish(2)
            client.disconnect()
            client.loop_stop()
        except Exception:  # noqa: BLE001 - closing must never fail the caller
            log.debug("closing the MQTT client failed", exc_info=True)

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if client is not self._client:
            return
        values, iid = self.settings.snapshot()
        if _failed(reason_code):
            self._error = f"The broker refused the connection: {reason_code}"
            self._refused = True
            self._wake.set()
            return
        self._error = None
        self._force = True
        client.publish(f"{BASE}/{iid}/status", "online", qos=1, retain=True)
        client.subscribe(f"{values['prefix']}/status")   # Home Assistant says "online" after it restarts
        self._up.set()
        self._wake.set()

    def _on_disconnect(self, client, userdata, *args):
        if client is not self._client:
            return
        self._up.clear()
        reason = args[1] if len(args) > 1 else None
        if reason is not None and _failed(reason) and not self._error:
            # (a refused login is followed by a hang-up; keep the more useful of the two messages)
            self._error = "Lost the connection to the broker. Trying again."

    def _on_message(self, client, userdata, msg):
        if msg.payload == b"online":
            self._force = True    # Home Assistant forgot its entities: announce them again
            self._wake.set()

    # -- publishing --

    def _pub(self, topic, payload, retain=True, qos=0):
        text = payload if isinstance(payload, str) else json.dumps(payload, separators=(",", ":"), sort_keys=True)
        if not self._force and self._last.get(topic) == text:
            return
        self._client.publish(topic, text, qos=qos, retain=retain)
        self._last[topic] = text
        self.published = time.time()

    def _publish_all(self, values, iid):
        seen = set()
        for f in self.registry.all():
            info = fs_info(f)
            seen.add(info["uuid"])
            try:
                self._publish_fs(f, info, values, iid)
            except Exception as e:  # one filesystem failing must not stop the rest
                log.warning("MQTT: could not read %s: %s", info["name"], e)
                self._pub(f"{BASE}/{iid}/{info['uuid']}/availability", "offline", qos=1)
                self._online.discard(info["uuid"])
        for gone in self._online - seen:
            self._pub(f"{BASE}/{iid}/{gone}/availability", "offline", qos=1)
        self._online &= seen
        self._force = False

    def _publish_fs(self, f, info, values, iid):
        fsbase = f"{BASE}/{iid}/{info['uuid']}"
        messages = discovery(info, values, iid, self.version)
        if self._force or self._announced.get(info["uuid"]) != messages:
            for topic, cfg in messages:
                self._pub(topic, cfg, qos=1)
            self._announced[info["uuid"]] = messages

        mp = info["path"]
        scrub_r, balance_r = proc.run_many([[B, "scrub", "status", mp], [B, "balance", "status", mp]])
        scrub = btrfs.scrub_summary(scrub_r[1] or scrub_r[2])
        balance = btrfs.balance_summary(balance_r[1] or balance_r[2])
        try:
            usage, _ = self._slow.get(f.uuid, lambda: self.collect(f))
        except Exception as e:  # the quick values are still worth sending
            log.warning("MQTT: could not read the space of %s: %s", info["name"], e)
            usage = None
        state, space = build_state(info, scrub, balance, self._job(f, "trim"), self._job(f, "defrag"), usage)
        self._pub(f"{fsbase}/availability", "online", qos=1)
        self._online.add(info["uuid"])
        self._pub(f"{fsbase}/state", state)
        if space is not None:
            self._pub(f"{fsbase}/space", space)

    def _job(self, f, kind):
        for j in self.jobs.list():       # newest first
            if j.key == f"{kind}:{f.id}":
                return j.to_dict()
        return None

    # -- the Test button --

    def test(self, data):
        """Connect once with the given settings (not saved) and report whether the broker said yes."""
        base, _ = self.settings.snapshot()
        values = MqttSettings.checked(data, base)
        if not values["host"]:
            raise ApiError("Enter the address of your MQTT broker first")
        try:
            client = self._factory("btrfs-ui-test-" + secrets.token_hex(3))
        except ImportError:
            raise ApiError("The MQTT library (paho-mqtt) is not installed", 500) from None
        done = threading.Event()
        answer = {}

        def on_connect(c, userdata, flags, reason_code, properties=None):
            answer["error"] = str(reason_code) if _failed(reason_code) else None
            done.set()

        client.on_connect = on_connect
        self._configure(client, values)
        try:
            client.connect(values["host"], values["port"], keepalive=10)
        except (OSError, ValueError) as e:
            raise ApiError(f"Could not reach {values['host']}:{values['port']}: "
                           f"{getattr(e, 'strerror', None) or e}", 502) from None
        client.loop_start()
        try:
            if not done.wait(8):
                raise ApiError(f"{values['host']}:{values['port']} did not answer within 8 seconds", 502)
            if answer.get("error"):
                raise ApiError(f"The broker refused the connection: {answer['error']}", 502)
        finally:
            try:
                client.disconnect()
                client.loop_stop()
            except Exception:
                log.debug("closing the test connection failed", exc_info=True)
