import os

import pytest

from app import mounts
from app.fs import ApiError, Fs, clean_rel


def mountinfo(tmp_path, lines):
    p = tmp_path / "mountinfo"
    p.write_text("\n".join(lines) + "\n")
    return str(p)


def test_read_btrfs_mounts(tmp_path):
    top = tmp_path / "pool"; top.mkdir()
    home = tmp_path / "my stuff"; home.mkdir()
    ext4 = tmp_path / "other"; ext4.mkdir()
    hostname = tmp_path / "hostname"; hostname.write_text("x")
    esc = str(home).replace(" ", "\\040")
    path = mountinfo(tmp_path, [
        f"50 27 0:41 / {top} rw,relatime - btrfs /dev/sda rw,subvolid=5,subvol=/",
        f"51 27 0:41 /@home {esc} rw - btrfs /dev/sda rw,subvolid=257,subvol=/@home",
        f"52 27 0:30 / {ext4} rw - ext4 /dev/sdb rw",
        f"53 27 0:41 /@/docker/hostname {hostname} rw - btrfs /dev/sda rw,subvolid=5,subvol=/",   # a file
        "garbage line",
    ])
    found = {m.mount_point: m for m in mounts.read_btrfs_mounts(path)}
    assert set(found) == {str(top), str(home)}
    assert found[str(top)].subvolid == 5 and found[str(top)].root_rel == ""
    assert found[str(home)].root_rel == "@home" and found[str(home)].subvol == "/@home"


def test_reach_prefers_most_specific_mount(tmp_path):
    top = mounts.Mount("/mnt/pool", "/", "/dev/sda", "/", 5, "")
    data = mounts.Mount("/srv/data", "/@data", "/dev/sda", "/@data", 256, "")
    fs = Fs("u", "l", [top, data])
    assert fs.reach("@data/photos") == "/srv/data/photos"
    assert fs.reach("@data") == "/srv/data"
    assert fs.reach("@home/x") == "/mnt/pool/@home/x"
    only_data = Fs("u", "l", [data])
    assert only_data.reach("@home/x") is None
    assert only_data.reach("@data-old/x") is None      # prefix must be a whole path component
    assert fs.primary is top


def test_clean_rel():
    assert clean_rel("/@data/photos/") == "@data/photos"
    for bad in ["", "   ", "../x", "a/../b", "a//b", "./a", "a\x00b"]:
        with pytest.raises(ApiError):
            clean_rel(bad)


def test_resolve_rejects_escapes(tmp_path):
    root = tmp_path / "pool"; root.mkdir()
    (root / "sub").mkdir()
    outside = tmp_path / "outside"; outside.mkdir()
    os.symlink(outside, root / "link")
    fs = Fs("u", "l", [mounts.Mount(str(root), "/", "/dev/x", "/", 5, "")])

    assert fs.resolve("sub") == str(root / "sub")
    assert fs.resolve(str(root / "sub")) == str(root / "sub")
    assert fs.resolve("sub/new", must_exist=False) == str(root / "sub" / "new")
    with pytest.raises(ApiError):
        fs.resolve("../outside")
    with pytest.raises(ApiError):
        fs.resolve(str(root) + "/../outside")
    with pytest.raises(ApiError):
        fs.resolve("link")                       # symlink leading out of the filesystem
    with pytest.raises(ApiError):
        fs.resolve("link/new", must_exist=False)
    with pytest.raises(ApiError):
        fs.resolve("missing")


def test_is_mounted(tmp_path):
    from app.mounts import is_mounted
    info = tmp_path / "mountinfo"
    info.write_text(
        "1 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
        "2 1 8:1 /s /etc/snapper ro - ext4 /dev/sda1 rw\n"
        "3 1 8:1 /c /etc/cfg\\040dir/inner rw - ext4 /dev/sda1 rw\n"
        "4 1 8:1 /o /etc/snapper-old rw - ext4 /dev/sda1 rw\n")
    assert is_mounted("/etc/snapper", str(info))
    assert is_mounted("/etc/snapper/", str(info))
    assert is_mounted("/etc/cfg dir", str(info))           # something mounted below it counts
    assert not is_mounted("/etc/snapper-new", str(info))
    assert not is_mounted("/etc/snap", str(info))           # a prefix of a name is not a parent directory
    assert not is_mounted("/etc/snapper", str(tmp_path / "missing"))


# ---- the filesystem list ----------------------------------------------------------

U1 = "11111111-1111-4111-8111-111111111111"
U2 = "22222222-2222-4222-8222-222222222222"
U9 = "99999999-9999-4999-8999-999999999999"
SHOW = "Label: '{label}'  uuid: {uuid}\n\tTotal devices 1 FS bytes used 1\n\tdevid    1 size 10 used 5 path /dev/sda\n\n"


class FakeShow:
    """Stands in for proc.run: answers `btrfs filesystem show` and counts the questions."""

    def __init__(self, answers):
        self.answers = answers      # mount point -> (label, uuid), or None for a failure
        self.asked = []

    def __call__(self, args, timeout=60, check=True):
        mp = args[-1]
        self.asked.append(mp)
        answer = self.answers[mp]
        if answer is None:
            return 1, "", "ERROR: not a btrfs filesystem\n"
        return 0, SHOW.format(label=answer[0], uuid=answer[1]), ""


def registry(tmp_path, monkeypatch, answers, **kw):
    from app import proc
    from app.config import Config
    from app.fs import Registry
    dirs = {}
    for name in answers:
        d = tmp_path / name; d.mkdir(exist_ok=True); dirs[name] = str(d)
    info = mountinfo(tmp_path, [
        f"{50 + i} 27 0:41 /{n} {d} rw - btrfs /dev/sda rw,subvolid={256 + i},subvol=/{n}"
        for i, (n, d) in enumerate(dirs.items())])
    fake = FakeShow({dirs[n]: a for n, a in answers.items()})
    monkeypatch.setattr(proc, "run", fake)
    return Registry(Config({"BTRFS_UI_AUTH": "off", "BTRFS_UI_MOUNTINFO": info}), **kw), fake, info


def test_registry_remembers_which_filesystem_a_mount_is(tmp_path, monkeypatch):
    reg, fake, _ = registry(tmp_path, monkeypatch, {"a": ("pool", U1), "b": ("pool", U1), "c": ("other", U2)}, ttl=0)
    for _ in range(4):                       # ttl=0: the list is rebuilt every time
        found = reg.all()
    assert sorted((f.uuid, len(f.mounts)) for f in found) == [(U1, 2), (U2, 1)]
    assert len(fake.asked) == 3              # one `show` per mount, not one per rebuild


def test_registry_asks_again_after_a_while(tmp_path, monkeypatch):
    reg, fake, _ = registry(tmp_path, monkeypatch, {"a": ("pool", U1)}, ttl=0, identity_ttl=0)
    reg.all(); reg.all()
    assert len(fake.asked) == 2


def test_registry_notices_a_new_mount_at_once(tmp_path, monkeypatch):
    reg, fake, info = registry(tmp_path, monkeypatch, {"a": ("pool", U1)}, ttl=0)
    reg.all()
    new = tmp_path / "b"; new.mkdir()
    fake.answers[str(new)] = ("later", U9)
    with open(info, "a") as fh:
        fh.write(f"70 27 0:42 /b {new} rw - btrfs /dev/sdb rw,subvolid=300,subvol=/b\n")
    assert sorted(f.uuid for f in reg.all()) == [U1, U9]
    assert fake.asked.count(str(tmp_path / "a")) == 1    # the known one was not asked again


def test_registry_does_not_remember_a_failure(tmp_path, monkeypatch):
    reg, fake, _ = registry(tmp_path, monkeypatch, {"a": None}, ttl=0)
    assert reg.all() == []
    fake.answers[str(tmp_path / "a")] = ("pool", U1)    # it works now
    assert [f.uuid for f in reg.all()] == [U1]


def test_registry_forgets_mounts_that_went_away(tmp_path, monkeypatch):
    reg, fake, info = registry(tmp_path, monkeypatch, {"a": ("pool", U1)}, ttl=0)
    reg.all()
    open(info, "w").write("")
    assert reg.all() == [] and reg._known == {}


# ---- running commands side by side --------------------------------------------------

def test_run_many_runs_together_and_keeps_the_order():
    import time
    from app import proc
    started = time.time()
    results = proc.run_many([["sh", "-c", "sleep 0.5; echo one"], ["sh", "-c", "echo two; exit 3"],
                             ["sh", "-c", "sleep 0.3; echo three >&2"]])
    assert time.time() - started < 0.9       # about 0.5 s, not 0.8 s one after the other
    assert [(rc, out.strip(), err.strip()) for rc, out, err in results] == [
        (0, "one", ""), (3, "two", ""), (0, "", "three")]
    assert proc.run_many([]) == []


def test_run_many_reports_a_missing_program():
    from app import proc
    with pytest.raises(proc.CmdError, match="not installed"):
        proc.run_many([["sh", "-c", "true"], ["no-such-program-xyz"]])
