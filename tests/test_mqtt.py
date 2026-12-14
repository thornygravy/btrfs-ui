"""MQTT publishing: the settings, what is announced and published, and the Settings endpoints."""
# ruff: noqa: F811  (the pool fixture comes from test_api)
import json
import os
import stat
import types

import pytest

from app import mqtt, proc
from app.fs import ApiError
from app.proc import JobManager
from conftest import fixture
from test_api import H, make_client, pool  # noqa: F401

UUID = "81182bc3-6b88-4f7b-83b7-33f99a1f706e"
KEYS_HA_2023_KNOWS = {
    "name", "unique_id", "state_topic", "value_template", "json_attributes_topic",
    "json_attributes_template", "availability", "availability_mode", "unit_of_measurement",
    "state_class", "device_class", "icon", "entity_category", "device",
}


class Reason:
    def __init__(self, failed=False, text="Success"):
        self.is_failure, self.text = failed, text

    def __str__(self):
        return self.text


class FakeClient:
    """Stands in for the paho client: remembers what it is asked to send."""

    def __init__(self, client_id="x", refuse=None):
        self.client_id = client_id
        self.refuse = refuse
        self.sent = []          # (topic, payload, retain)
        self.subscribed = []
        self.will = None
        self.auth = None
        self.connected_to = None
        self.on_connect = self.on_disconnect = self.on_message = None

    def username_pw_set(self, user, password):
        self.auth = (user, password)

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, retain)

    def reconnect_delay_set(self, *a):
        pass

    def connect(self, host, port, keepalive=60):
        self.connected_to = (host, port)

    def loop_start(self):
        # the broker answers as soon as the loop runs
        if self.on_connect:
            self.on_connect(self, None, {}, self.refuse or Reason(), None)

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def subscribe(self, topic):
        self.subscribed.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.sent.append((topic, payload, retain))
        return types.SimpleNamespace(wait_for_publish=lambda t=None: None)

    def topics(self, ending=""):
        return [t for t, _, _ in self.sent if t.endswith(ending)]

    def last(self, topic):
        for t, p, _ in reversed(self.sent):
            if t == topic:
                return p
        raise KeyError(topic)


class Fs:
    def __init__(self, uuid=UUID, label="ABYSS", mount="/mnt/abyss"):
        self.id = self.uuid = uuid
        self.label = label
        self.primary = types.SimpleNamespace(mount_point=mount)


class Registry:
    def __init__(self, *fs):
        self.fs = list(fs)

    def all(self):
        return self.fs


def overview(**over):
    base = {
        "devices": [{"path": "/dev/sda", "error_total": 0, "errors": {"write_io_errs": 0}, "missing": False}],
        "allocation": [{"type": "Data", "profile": "RAID1", "total": 200, "used": 100}],
        "usage": {"device_size": 1000, "device_allocated": 400, "used": 250, "free_estimated": 600,
                  "free_estimated_min": 500},
    }
    base.update(over)
    return base


@pytest.fixture
def settings(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path))
    s.update({"enabled": True, "host": "broker.lan", "device_name": "btrfs-ui 192.168.1.166"})
    return s


@pytest.fixture
def fake_btrfs(monkeypatch):
    """What `btrfs scrub status` and `balance status` say; change it in a test through the dict."""
    say = {"scrub": fixture("scrub_status.txt"), "balance": fixture("balance_none.txt")}
    monkeypatch.setattr(proc, "run_many", lambda cmds, timeout=60: [
        (0, say["scrub"] if "scrub" in c else say["balance"], "") for c in cmds])
    return say


def make_publisher(settings, registry=None, collect=None, jobs=None, clients=None):
    clients = clients if clients is not None else []

    def factory(client_id):
        c = FakeClient(client_id)
        clients.append(c)
        return c

    pub = mqtt.Publisher(registry or Registry(Fs()), settings, collect or (lambda f: overview()),
                         jobs or JobManager(), "1.4.0", factory=factory)
    return pub, clients


# ---- settings ------------------------------------------------------------------------

def test_it_is_off_until_turned_on(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path))
    values, iid = s.snapshot()
    assert values["enabled"] is False and iid is None
    assert values["interval"] == 30 and values["prefix"] == "homeassistant"


def test_saved_settings_survive_a_restart_and_keep_the_same_device(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path))
    s.update({"enabled": True, "host": "broker.lan", "port": 8883, "tls": True, "interval": 60})
    again = mqtt.MqttSettings(str(tmp_path))
    values, iid = again.snapshot()
    assert (values["host"], values["port"], values["tls"], values["interval"]) == ("broker.lan", 8883, True, 60)
    assert iid == s.snapshot()[1] and len(iid) == 8
    again.update({"device_name": "Renamed"})
    assert again.snapshot()[1] == iid


def test_the_file_is_private_and_the_password_is_never_given_back(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path))
    s.update({"enabled": True, "host": "b", "username": "ha", "password": "s3cret"})
    assert stat.S_IMODE(os.stat(tmp_path / "mqtt.json").st_mode) == 0o600
    assert "s3cret" not in json.dumps(s.public())
    assert s.public()["password_set"] is True


def test_the_password_changes_only_when_one_is_given(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path))
    s.update({"host": "b", "password": "one"})
    s.update({"host": "c"})
    s.update({"port": 1884, "password": None})
    assert s.snapshot()[0]["password"] == "one"
    s.update({"password": ""})
    assert s.snapshot()[0]["password"] == "" and s.public()["password_set"] is False


@pytest.mark.parametrize("change,text", [
    ({"enabled": "yes"}, "true or false"),
    ({"port": 0}, "Port"),
    ({"port": 70000}, "Port"),
    ({"port": "1883"}, "Port"),
    ({"port": True}, "Port"),
    ({"interval": 5}, "Update interval"),
    ({"interval": 99999}, "Update interval"),
    ({"host": "bad host!"}, "Broker address"),
    ({"prefix": "has space"}, "Discovery prefix"),
    ({"prefix": ""}, "Discovery prefix"),
    ({"device_name": ""}, "Device name"),
    ({"device_name": "x" * 65}, "Device name"),
    ({"nonsense": 1}, "Unknown MQTT setting 'nonsense'"),
    ({"password": 5}, "Password"),
])
def test_bad_settings_are_refused_and_nothing_is_saved(tmp_path, change, text):
    s = mqtt.MqttSettings(str(tmp_path))
    with pytest.raises(ApiError) as e:
        s.update(change)
    assert text in str(e.value)
    assert not (tmp_path / "mqtt.json").exists()


def test_turning_it_on_needs_a_broker_address(tmp_path):
    with pytest.raises(ApiError) as e:
        mqtt.MqttSettings(str(tmp_path)).update({"enabled": True})
    assert "address" in str(e.value)


def test_a_missing_or_read_only_data_folder_is_explained(tmp_path):
    s = mqtt.MqttSettings(str(tmp_path / "missing"))
    assert "Mount a folder" in s.reason
    with pytest.raises(ApiError):
        s.update({"host": "b"})


def test_a_damaged_file_is_left_alone(tmp_path):
    (tmp_path / "mqtt.json").write_text("{not json")
    s = mqtt.MqttSettings(str(tmp_path))
    assert "could not be read" in s.reason
    with pytest.raises(ApiError):
        s.update({"host": "b"})
    assert (tmp_path / "mqtt.json").read_text() == "{not json"


# ---- what is announced ---------------------------------------------------------------

def announced(settings, **info):
    base = {"id": UUID, "uuid": UUID, "label": "ABYSS", "path": "/mnt/abyss", "name": "ABYSS"}
    base.update(info)
    values, iid = settings.snapshot()
    return mqtt.discovery(base, values, iid, "1.4.0"), iid


def test_every_pool_gets_the_same_nine_entities(settings):
    msgs, iid = announced(settings)
    assert [c["name"] for _, c in msgs] == [
        f"ABYSS - {t}" for t in ("Scrub Status", "Scrub Progress", "Balance Status", "Balance Progress",
                                  "Trim Status", "Defrag Status", "Space Used", "Device Errors", "Problem")]
    assert len({c["unique_id"] for _, c in msgs}) == 9
    assert all(t.startswith(f"homeassistant/{'binary_sensor' if t.endswith('_problem/config') else 'sensor'}/"
                            f"btrfs_ui_{iid}/") for t, _ in msgs)


def test_the_device_is_this_btrfs_ui_and_the_same_for_every_pool(settings):
    a, _ = announced(settings)
    b, _ = announced(settings, uuid="other", label="TANK", name="TANK")
    devices = {json.dumps(c["device"], sort_keys=True) for _, c in a + b}
    assert len(devices) == 1
    device = a[0][1]["device"]
    assert device["name"] == "btrfs-ui 192.168.1.166" and device["sw_version"] == "1.4.0"
    assert len(device["identifiers"]) == 1


def test_only_keys_old_home_assistant_accepts_are_sent(settings):
    # Home Assistant refuses a message with a key it does not know, so nothing newer may slip in.
    msgs, _ = announced(settings)
    for _, cfg in msgs:
        assert set(cfg) <= KEYS_HA_2023_KNOWS
        assert set(cfg["device"]) <= {"identifiers", "name", "manufacturer", "model", "sw_version"}
        assert "default_entity_id" not in cfg and "object_id" not in cfg


def test_no_entity_id_is_asked_for_so_home_assistant_builds_it_from_device_and_name(settings):
    msgs, _ = announced(settings)
    assert all("object_id" not in c and "default_entity_id" not in c for _, c in msgs)
    assert msgs[0][1]["name"] == "ABYSS - Scrub Status"


def test_an_entity_is_unavailable_when_btrfs_ui_or_the_pool_is(settings):
    msgs, iid = announced(settings)
    cfg = msgs[0][1]
    assert cfg["availability_mode"] == "all"
    assert [a["topic"] for a in cfg["availability"]] == [f"btrfs-ui/{iid}/status",
                                                         f"btrfs-ui/{iid}/{UUID}/availability"]


def test_a_pool_without_a_label_is_named_by_its_mount_path():
    f = Fs(label="", mount="/mnt/tank")
    assert mqtt.fs_info(f)["name"] == "/mnt/tank"
    assert mqtt.fs_info(Fs())["name"] == "ABYSS"


# ---- what is published ---------------------------------------------------------------

def state_for(scrub=None, balance=None, trim=None, defrag=None, usage="default"):
    from app import btrfs
    info = {"id": UUID, "uuid": UUID, "label": "ABYSS", "path": "/mnt/abyss", "name": "ABYSS"}
    scrub = btrfs.scrub_summary(scrub or fixture("scrub_status.txt"))
    balance = btrfs.balance_summary(balance or fixture("balance_none.txt"))
    return mqtt.build_state(info, scrub, balance, trim, defrag, overview() if usage == "default" else usage)


def test_idle_pool(fake_btrfs):
    state, space = state_for()
    assert state["scrub_status"] == "Finished" and state["scrub_progress"] == 0
    assert state["balance_status"] == "Idle" and state["balance_progress"] == 0
    assert state["trim_status"] == "Idle" and state["defrag_status"] == "Idle"
    assert state["problem"] == "OFF"
    assert space["space_used"] == 25.0 and space["device_errors"] == 0
    assert space["attr_space_used"]["data_profile"] == "RAID1"


def test_a_running_scrub_shows_progress_time_left_and_rate():
    state, _ = state_for(scrub=fixture("scrub_running.txt"))
    assert state["scrub_status"] == "Running"
    assert 0 < state["scrub_progress"] <= 100
    attrs = state["attr_scrub_status"]
    assert attrs["filesystem"] == "ABYSS" and attrs["uuid"] == UUID and attrs["rate"]
    assert state["attr_scrub_progress"]["rate"] == attrs["rate"]


def test_a_stopped_scrub_reads_zero_progress_but_keeps_how_far_it_got():
    text = fixture("scrub_running.txt").replace("running", "aborted")
    state, _ = state_for(scrub=text)
    assert state["scrub_status"] == "Aborted" and state["scrub_progress"] == 0
    assert state["attr_scrub_status"]["progress"] == 5.06


def test_a_scrub_that_found_errors_raises_the_problem_flag():
    text = fixture("scrub_status.txt").replace("no errors found", "csum=2")
    state, _ = state_for(scrub=text)
    assert state["problem"] == "ON"
    assert "csum=2" in state["attr_problem"]["reasons"][0]


def test_device_errors_and_a_missing_device_raise_the_problem_flag():
    bad = overview(devices=[
        {"path": "/dev/sda", "error_total": 3, "errors": {"read_io_errs": 3}, "missing": False},
        {"path": "/dev/sdb", "error_total": 0, "errors": {}, "missing": True}])
    state, space = state_for(usage=bad)
    assert state["problem"] == "ON" and space["device_errors"] == 3
    reasons = " ".join(state["attr_problem"]["reasons"])
    assert "3 errors" in reasons and "/dev/sdb" in reasons
    assert space["attr_device_errors"]["devices"]["/dev/sda"] == {"read_io_errs": 3}


def test_the_space_is_left_out_until_it_is_known():
    state, space = state_for(usage=None)
    assert space is None and state["problem"] == "OFF"


def test_trim_and_defrag_show_the_job_state():
    job = {"state": "running", "title": "Trim", "started_text": "now", "rc": None, "output": ["a", "b"]}
    state, _ = state_for(trim=job, defrag=dict(job, state="failed", rc=1))
    assert state["trim_status"] == "Running" and state["defrag_status"] == "Failed"
    assert state["attr_trim_status"]["output"] == "a\nb"
    assert state["attr_defrag_status"]["exit_code"] == 1


def test_time_left_is_written_short():
    assert [mqtt.fmt_left(x) for x in (None, 42, 95, 8040)] == [None, "42s", "1m 35s", "2h 14m"]


# ---- the publisher -------------------------------------------------------------------

def connect(pub):
    pub._cycle()          # connects; the fake broker says yes at once
    pub._cycle()          # then publishes
    return pub._client


def test_nothing_is_done_while_it_is_off(tmp_path, fake_btrfs):
    pub, clients = make_publisher(mqtt.MqttSettings(str(tmp_path)))
    pub._cycle()
    assert clients == [] and pub.status()["state"] == "off"


def test_it_announces_then_publishes_the_state(settings, fake_btrfs):
    pub, clients = make_publisher(settings)
    client = connect(pub)
    iid = settings.snapshot()[1]
    assert clients[0].client_id == f"btrfs-ui-{iid}"
    assert client.connected_to == ("broker.lan", 1883)
    assert client.will == (f"btrfs-ui/{iid}/status", "offline", True)
    assert client.last(f"btrfs-ui/{iid}/status") == "online"
    assert len(client.topics("/config")) == 9
    assert client.subscribed == ["homeassistant/status"]
    state = json.loads(client.last(f"btrfs-ui/{iid}/{UUID}/state"))
    assert state["scrub_status"] == "Finished"
    assert json.loads(client.last(f"btrfs-ui/{iid}/{UUID}/space"))["space_used"] == 25.0
    assert client.last(f"btrfs-ui/{iid}/{UUID}/availability") == "online"
    assert pub.status()["state"] == "connected"
    assert all(retain for _, _, retain in client.sent)


def test_unchanged_values_are_not_sent_again(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    client = connect(pub)
    count = len(client.sent)
    pub._cycle()
    assert len(client.sent) == count


def test_a_change_is_sent_and_nothing_else(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    client = connect(pub)
    count = len(client.sent)
    fake_btrfs["scrub"] = fixture("scrub_running.txt")
    pub._cycle()
    assert [t.rsplit("/", 1)[1] for t in client.topics()[count:]] == ["state"]


def test_home_assistant_restarting_makes_it_announce_everything_again(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    client = connect(pub)
    before = len(client.topics("/config"))
    pub._on_message(client, None, types.SimpleNamespace(payload=b"offline"))
    pub._cycle()
    assert len(client.topics("/config")) == before
    pub._on_message(client, None, types.SimpleNamespace(payload=b"online"))
    pub._cycle()
    assert len(client.topics("/config")) == before * 2


def test_renaming_the_pool_announces_it_again_under_the_same_id(settings, fake_btrfs):
    fs = Fs()
    pub, _ = make_publisher(settings, registry=Registry(fs))
    client = connect(pub)
    fs.label = "VAULT"
    pub._cycle()
    names = [json.loads(p)["name"] for t, p, _ in client.sent if t.endswith("_scrub_status/config")]
    assert names == ["ABYSS - Scrub Status", "VAULT - Scrub Status"]
    ids = {json.loads(p)["unique_id"] for t, p, _ in client.sent if t.endswith("_scrub_status/config")}
    assert len(ids) == 1


def test_a_pool_that_cannot_be_read_goes_unavailable_but_the_other_carries_on(settings, fake_btrfs, monkeypatch):
    good, bad = Fs(uuid="good", label="GOOD"), Fs(uuid="bad", label="BAD")
    real = proc.run_many
    monkeypatch.setattr(proc, "run_many", lambda cmds, timeout=60: (
        (_ for _ in ()).throw(proc.CmdError("boom")) if "bad" in cmds[0][-1] else real(cmds, timeout)))
    bad.primary.mount_point = "/mnt/bad"
    good.primary.mount_point = "/mnt/good"
    pub, _ = make_publisher(settings, registry=Registry(bad, good))
    client = connect(pub)
    iid = settings.snapshot()[1]
    assert client.last(f"btrfs-ui/{iid}/bad/availability") == "offline"
    assert client.last(f"btrfs-ui/{iid}/good/availability") == "online"
    assert f"btrfs-ui/{iid}/good/state" in client.topics("/state")


def test_a_pool_that_disappears_is_marked_unavailable(settings, fake_btrfs):
    reg = Registry(Fs())
    pub, _ = make_publisher(settings, registry=reg)
    client = connect(pub)
    iid = settings.snapshot()[1]
    reg.fs = []
    pub._cycle()
    assert client.last(f"btrfs-ui/{iid}/{UUID}/availability") == "offline"


def test_turning_it_off_says_offline_and_disconnects(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    client = connect(pub)
    iid = settings.snapshot()[1]
    settings.update({"enabled": False})
    pub._cycle()
    assert client.last(f"btrfs-ui/{iid}/status") == "offline"
    assert pub._client is None and pub.status()["state"] == "off"


def test_changing_the_broker_connects_again_to_the_new_one(settings, fake_btrfs):
    pub, clients = make_publisher(settings)
    connect(pub)
    settings.update({"host": "other.lan", "username": "ha", "password": "pw"})
    connect(pub)
    assert len(clients) == 2 and clients[1].connected_to == ("other.lan", 1883)
    assert clients[1].auth == ("ha", "pw")
    assert clients[1].topics("/config")


def test_a_refused_login_is_shown_and_tried_again_later(settings, fake_btrfs):
    clients = []

    def factory(client_id):
        c = FakeClient(client_id, refuse=Reason(True, "Not authorized") if not clients else None)
        clients.append(c)
        return c

    pub = mqtt.Publisher(Registry(Fs()), settings, lambda f: overview(), JobManager(), "1.4.0", factory=factory)
    pub._cycle()
    st = pub.status()
    assert st["state"] == "error" and "Not authorized" in st["error"]
    pub._cycle()                # lets go of the refused connection
    assert pub._client is None
    pub._cycle()                # the second try is accepted
    pub._cycle()
    assert pub.status()["state"] == "connected" and clients[1].topics("/config")


def test_the_hang_up_after_a_refused_login_does_not_hide_the_reason(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    pub._cycle()
    client = pub._client
    pub._on_connect(client, None, {}, Reason(True, "Not authorized"), None)
    pub._on_disconnect(client, None, {}, Reason(True, "Unspecified error"), None)
    assert "Not authorized" in pub.status()["error"]


def test_a_broker_that_cannot_be_reached_is_shown(settings, fake_btrfs):
    class Unreachable(FakeClient):
        def connect(self, host, port, keepalive=60):
            raise ConnectionRefusedError(111, "Connection refused")

    pub = mqtt.Publisher(Registry(Fs()), settings, lambda f: overview(), JobManager(), "1.4.0",
                         factory=lambda cid: Unreachable(cid))
    pub._cycle()
    st = pub.status()
    assert st["state"] == "error" and "broker.lan:1883" in st["error"] and "Connection refused" in st["error"]


def test_losing_the_broker_is_shown_and_it_recovers(settings, fake_btrfs):
    pub, _ = make_publisher(settings)
    client = connect(pub)
    pub._on_disconnect(client, None, {}, Reason(True, "Unspecified error"), None)
    assert pub.status()["state"] == "error"
    pub._on_connect(client, None, {}, Reason(), None)
    assert pub.status()["state"] == "connected"


def test_the_slow_numbers_are_not_asked_for_every_time(settings, fake_btrfs):
    asked = []
    pub, _ = make_publisher(settings, collect=lambda f: asked.append(1) or overview())
    connect(pub)
    pub._cycle()
    pub._cycle()
    assert len(asked) == 1


def test_trim_state_comes_from_the_running_job(settings, fake_btrfs):
    jobs = JobManager()
    job = types.SimpleNamespace(key=f"trim:{UUID}", to_dict=lambda: {
        "state": "running", "title": "Trim", "started_text": "now", "rc": None, "output": []})
    jobs.list = lambda: [job]
    pub, _ = make_publisher(settings, jobs=jobs)
    client = connect(pub)
    iid = settings.snapshot()[1]
    assert json.loads(client.last(f"btrfs-ui/{iid}/{UUID}/state"))["trim_status"] == "Running"


def test_the_test_button_reports_what_the_broker_said(settings):
    pub, _ = make_publisher(settings)
    pub.test({"host": "broker.lan"})
    refusing = mqtt.Publisher(Registry(), settings, lambda f: {}, JobManager(), "1",
                              factory=lambda cid: FakeClient(cid, refuse=Reason(True, "Not authorized")))
    with pytest.raises(ApiError) as e:
        refusing.test({"host": "broker.lan"})
    assert "Not authorized" in str(e.value)
    with pytest.raises(ApiError):
        pub.test({"host": ""})
    with pytest.raises(ApiError):
        pub.test({"host": "broker.lan", "port": 0})


def test_the_test_button_uses_the_saved_password_unless_a_new_one_is_typed(settings):
    settings.update({"username": "ha", "password": "saved"})
    seen = []

    def factory(cid):
        c = FakeClient(cid)
        seen.append(c)
        return c

    pub = mqtt.Publisher(Registry(), settings, lambda f: {}, JobManager(), "1", factory=factory)
    pub.test({"host": "broker.lan", "username": "ha", "password": None})
    pub.test({"host": "broker.lan", "username": "ha", "password": "typed"})
    assert [c.auth for c in seen] == [("ha", "saved"), ("ha", "typed")]
    assert settings.snapshot()[0]["password"] == "saved"      # a test saves nothing


# ---- the Settings endpoints ----------------------------------------------------------

def test_endpoints_show_the_settings_without_the_password(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    r = c.get("/api/mqtt").get_json()
    assert r["settings"]["enabled"] is False and r["status"]["state"] == "off" and r["reason"] is None
    r = c.put("/api/mqtt", json={"host": "broker.lan", "username": "ha", "password": "s3cret"}, headers=H)
    assert r.status_code == 200
    assert "s3cret" not in r.get_data(as_text=True)
    assert r.get_json()["settings"]["password_set"] is True
    assert "s3cret" not in c.get("/api/mqtt").get_data(as_text=True)


def test_endpoints_refuse_bad_settings(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    r = c.put("/api/mqtt", json={"port": 0}, headers=H)
    assert r.status_code == 400 and "Port" in r.get_json()["error"]
    assert not (tmp_path / "mqtt.json").exists()


def test_endpoints_need_a_data_folder(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path / "missing"))
    assert "Mount a folder" in c.get("/api/mqtt").get_json()["reason"]
    r = c.put("/api/mqtt", json={"host": "b"}, headers=H)
    assert r.status_code == 400 and "Mount a folder" in r.get_json()["error"]


def test_saving_is_locked_in_read_only_mode(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path), BTRFS_UI_READONLY="1")
    assert c.put("/api/mqtt", json={"host": "b"}, headers=H).status_code == 403


def test_endpoints_need_a_signed_in_user(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_AUTH="on", BTRFS_UI_PASSWORD="s3cret", BTRFS_UI_DATA_DIR=str(tmp_path))
    assert c.get("/api/mqtt").status_code == 401
    assert c.put("/api/mqtt", json={"host": "b"}, headers=H).status_code == 401
    assert c.post("/api/mqtt/test", json={"host": "b"}, headers=H).status_code == 401


def test_testing_a_connection_is_allowed_in_read_only_mode(pool, tmp_path, monkeypatch):
    # Publishing changes nothing on the disks, and the test saves nothing.
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path), BTRFS_UI_READONLY="1")
    monkeypatch.setattr(mqtt, "_paho_client", lambda cid: FakeClient(cid))
    c.application.mqtt._factory = lambda cid: FakeClient(cid)
    r = c.post("/api/mqtt/test", json={"host": "broker.lan"}, headers=H)
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert not (tmp_path / "mqtt.json").exists()


def test_a_failed_test_comes_back_as_an_error(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    c.application.mqtt._factory = lambda cid: FakeClient(cid, refuse=Reason(True, "Not authorized"))
    r = c.post("/api/mqtt/test", json={"host": "broker.lan"}, headers=H)
    assert r.status_code == 502 and "Not authorized" in r.get_json()["error"]
