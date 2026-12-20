"""Display preferences saved in the app: storage, the endpoint and the front end's list of choices."""
# ruff: noqa: F811  (the fixtures come from the other test files)
import json
import pathlib
import re

import pytest

from app import prefs
from test_api import H, make_client, pool  # noqa: F401

APP_JS = pathlib.Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"


def put(c, settings):
    return c.put("/api/preferences", json={"settings": settings}, headers=H)


def test_nothing_is_saved_at_first(pool, tmp_path):
    s = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path)).get("/api/session").get_json()
    assert s["preferences"] is None and s["preferencesReason"] is None


def test_saved_choices_come_back_in_the_session_and_in_the_file(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    r = put(c, {"theme": "dark", "units": "decimal"})
    assert r.status_code == 200 and r.get_json()["settings"] == {"theme": "dark", "units": "decimal"}
    assert c.get("/api/session").get_json()["preferences"] == {"theme": "dark", "units": "decimal"}
    assert json.loads((tmp_path / "preferences.json").read_text())["settings"] == {"theme": "dark", "units": "decimal"}


def test_only_the_given_choices_change(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    put(c, {"theme": "dark", "size": "large"})
    put(c, {"theme": "light"})
    assert c.get("/api/session").get_json()["preferences"] == {"theme": "light", "size": "large"}


def test_choices_survive_a_restart(pool, tmp_path):
    put(make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path)), {"clock": "12", "tab": "schedules"})
    again = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    assert again.get("/api/session").get_json()["preferences"] == {"clock": "12", "tab": "schedules"}


@pytest.mark.parametrize("payload,text", [
    (None, "Missing"),
    ({}, "Missing"),
    ("dark", "Missing"),
    ({"nonsense": "on"}, "Unknown setting 'nonsense'"),
    ({"theme": "purple"}, "not a choice for 'theme'"),
    ({"theme": None}, "not a choice for 'theme'"),
    ({"theme": ["dark"]}, "not a choice for 'theme'"),
    ({"motion": True}, "not a choice for 'motion'"),
    ({"tab": "settings"}, "not a choice for 'tab'"),
    ({"theme": "dark", "size": "huge"}, "not a choice for 'size'"),
])
def test_bad_choices_are_refused_and_nothing_is_written(pool, tmp_path, payload, text):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    r = c.put("/api/preferences", json={"settings": payload}, headers=H)
    assert r.status_code == 400 and text in r.get_json()["error"]
    assert not (tmp_path / "preferences.json").exists()


def test_a_bad_request_leaves_the_saved_choices_alone(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    put(c, {"theme": "dark"})
    assert put(c, {"theme": "light", "size": "huge"}).status_code == 400
    assert c.get("/api/session").get_json()["preferences"] == {"theme": "dark"}


def test_needs_a_data_folder(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path / "missing"))
    assert "Mount a folder" in c.get("/api/session").get_json()["preferencesReason"]
    r = put(c, {"theme": "dark"})
    assert r.status_code == 400 and "Mount a folder" in r.get_json()["error"]


def test_a_folder_that_cannot_be_written_is_said_so(pool, tmp_path, monkeypatch):
    monkeypatch.setattr(prefs.os, "access", lambda *a, **k: False)   # root ignores file modes
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    assert "not writable" in c.get("/api/session").get_json()["preferencesReason"]
    assert put(c, {"theme": "dark"}).status_code == 400


def test_a_damaged_file_is_never_overwritten(pool, tmp_path):
    (tmp_path / "preferences.json").write_text("{not json")
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    assert "could not be read" in c.get("/api/session").get_json()["preferencesReason"]
    assert put(c, {"theme": "dark"}).status_code == 400
    assert (tmp_path / "preferences.json").read_text() == "{not json"


def test_a_choice_this_version_does_not_know_is_left_out(pool, tmp_path):
    (tmp_path / "preferences.json").write_text(json.dumps(
        {"version": 1, "settings": {"theme": "dark", "size": "gigantic", "colour": "red"}}))
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    assert c.get("/api/session").get_json()["preferences"] == {"theme": "dark"}


def test_read_only_mode_can_still_save_how_the_page_looks(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path), BTRFS_UI_READONLY="1")
    assert put(c, {"theme": "dark"}).status_code == 200
    assert c.get("/api/session").get_json()["preferences"] == {"theme": "dark"}


def test_needs_a_signed_in_user(pool, tmp_path):
    put(make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path)), {"theme": "dark"})
    c = make_client(pool, BTRFS_UI_AUTH="on", BTRFS_UI_PASSWORD="s3cret", BTRFS_UI_DATA_DIR=str(tmp_path))
    assert put(c, {"theme": "light"}).status_code == 401
    s = c.get("/api/session").get_json()
    assert s["preferences"] is None and s["preferencesReason"] is None
    assert json.loads((tmp_path / "preferences.json").read_text())["settings"] == {"theme": "dark"}


def test_needs_the_request_header(pool, tmp_path):
    c = make_client(pool, BTRFS_UI_DATA_DIR=str(tmp_path))
    assert c.put("/api/preferences", json={"settings": {"theme": "dark"}}).status_code == 400
    assert not (tmp_path / "preferences.json").exists()


def test_the_front_end_and_the_server_agree_on_the_choices():
    js = APP_JS.read_text()
    block = re.search(r"const SETTING_VALUES = \{(.*?)\n\};", js, re.S).group(1)
    in_js = {k: tuple(re.findall(r"'([^']*)'", v))
             for k, v in re.findall(r"(\w+): \[(.*?)\]", block)}
    assert in_js == prefs.ALLOWED
    defaults = dict(re.findall(r"(\w+): '([^']*)'", re.search(r"SETTING_DEFAULTS = \{(.*?)\};", js).group(1)))
    assert set(defaults) == set(prefs.ALLOWED)
    assert all(defaults[k] in prefs.ALLOWED[k] for k in defaults)
