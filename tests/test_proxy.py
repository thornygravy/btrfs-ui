"""Behind a reverse proxy: the login limit counts each visitor on their own."""
# ruff: noqa: F811  (the fixtures come from the other test files)
import pytest
from test_api import H, make_client, pool  # noqa: F401

from app.config import Config
from app.proxy import client_address, parse_networks

PROXY = parse_networks("10.0.0.0/8")


@pytest.fixture(autouse=True)
def no_login_delay(monkeypatch):
    monkeypatch.setattr("app.server.time.sleep", lambda s: None)


def test_parse_networks():
    assert parse_networks("") == [] and parse_networks(None) == []
    assert [str(n) for n in parse_networks("172.18.0.0/16, 192.168.1.5 ,::1")] == [
        "172.18.0.0/16", "192.168.1.5/32", "::1/128"]
    for bad in ("nonsense", "10.0.0.0/99", "10.0.0.1;10.0.0.2", "10.0.0.1,,x"):
        with pytest.raises(ValueError):
            parse_networks(bad)


@pytest.mark.parametrize("peer,xff,nets,expected", [
    ("10.0.0.2", "203.0.113.9", PROXY, "203.0.113.9"),                  # the normal case
    ("10.0.0.2", "", PROXY, "10.0.0.2"),                                # nothing forwarded
    ("203.0.113.50", "198.51.100.1", PROXY, "203.0.113.50"),            # not from a proxy: never believed
    ("10.0.0.2", "198.51.100.1", [], "10.0.0.2"),                       # nothing trusted
    ("10.0.0.2", "1.2.3.4, 203.0.113.9", PROXY, "203.0.113.9"),         # what the visitor typed is on the left
    ("10.0.0.2", "203.0.113.9, 10.0.0.7", PROXY, "203.0.113.9"),        # a second proxy of ours in the chain
    ("10.0.0.2", "10.0.0.8, 10.0.0.7", PROXY, "10.0.0.8"),              # every hop is ours: the first one
    ("10.0.0.2", "not-an-address", PROXY, "10.0.0.2"),                  # garbage: do not guess
    ("10.0.0.2", "203.0.113.9, garbage", PROXY, "10.0.0.2"),
    ("10.0.0.2", "2001:db8::5", PROXY, "2001:db8::5"),                  # IPv6 visitor
    ("fe80::1", "203.0.113.9", parse_networks("fe80::/10"), "203.0.113.9"),
    ("", "203.0.113.9", PROXY, ""),
])
def test_client_address(peer, xff, nets, expected):
    assert client_address(peer, xff, nets) == expected


def test_config_reads_and_checks_the_setting():
    assert Config({"BTRFS_UI_AUTH": "off"}).trusted_networks == []
    c = Config({"BTRFS_UI_AUTH": "off", "BTRFS_UI_TRUSTED_PROXY": " 172.18.0.0/16 "})
    c.validate()
    assert [str(n) for n in c.trusted_networks] == ["172.18.0.0/16"]
    with pytest.raises(SystemExit, match="TRUSTED_PROXY"):
        Config({"BTRFS_UI_AUTH": "off", "BTRFS_UI_TRUSTED_PROXY": "my-proxy"}).validate()


def secure(pool, **env):
    return make_client(pool, BTRFS_UI_AUTH="on", BTRFS_UI_PASSWORD="s3cret",
                       BTRFS_UI_DATA_DIR="/nonexistent", **env)


def attempt(c, peer, visitor, password="wrong"):
    return c.post("/api/login", json={"password": password}, headers=H,
                  environ_overrides={"REMOTE_ADDR": peer},
                  environ_base={"HTTP_X_FORWARDED_FOR": visitor}).status_code


def test_visitors_behind_a_trusted_proxy_are_counted_one_by_one(pool):
    c = secure(pool, BTRFS_UI_TRUSTED_PROXY="10.0.0.0/8")
    assert [attempt(c, "10.0.0.2", "203.0.113.9") for _ in range(5)] == [401] * 5
    assert attempt(c, "10.0.0.2", "203.0.113.9") == 429          # that visitor is locked out
    assert attempt(c, "10.0.0.2", "198.51.100.4", "s3cret") == 200   # everyone else is not


def test_without_the_setting_everyone_behind_the_proxy_is_one_visitor(pool):
    c = secure(pool)
    assert [attempt(c, "10.0.0.2", "203.0.113.9") for _ in range(5)] == [401] * 5
    assert attempt(c, "10.0.0.2", "198.51.100.4", "s3cret") == 429


def test_a_visitor_cannot_dodge_the_limit_by_making_up_addresses(pool):
    c = secure(pool, BTRFS_UI_TRUSTED_PROXY="10.0.0.0/8")
    # straight to the port, so the peer is not a proxy and X-Forwarded-For means nothing
    assert [attempt(c, "203.0.113.50", f"198.51.100.{i}") for i in range(5)] == [401] * 5
    assert attempt(c, "203.0.113.50", "198.51.100.99", "s3cret") == 429
    # through the proxy, the left side of the header is the visitor's own and is ignored
    c = secure(pool, BTRFS_UI_TRUSTED_PROXY="10.0.0.0/8")
    assert [attempt(c, "10.0.0.2", f"1.1.1.{i}, 203.0.113.9") for i in range(5)] == [401] * 5
    assert attempt(c, "10.0.0.2", "9.9.9.9, 203.0.113.9") == 429


def test_old_failures_are_forgotten(pool, monkeypatch):
    import app.server as server
    app = server.create_app(Config({"BTRFS_UI_AUTH": "on", "BTRFS_UI_PASSWORD": "s3cret",
                                    "BTRFS_UI_DATA_DIR": "/nonexistent", "BTRFS_UI_MOUNTINFO": pool[1]}))
    c = app.test_client()
    for i in range(3):
        attempt(c, f"192.0.2.{i}", "")
    assert len(app.login_failures) == 3
    now = server.time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + 400)   # five minutes later
    assert attempt(c, "192.0.2.77", "") == 401
    assert list(app.login_failures) == ["192.0.2.77"]
