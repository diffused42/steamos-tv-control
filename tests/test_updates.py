"""Version store, updater and launcher."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess

import pytest

from steamos_tv_control import updater
from steamos_tv_control.installer import _asset
from steamos_tv_control.store import Settings, write_atomic
from steamos_tv_control.updater import ASSET, UpdateError, download, newer, releases
from steamos_tv_control.versions import VersionError, VersionStore, sort_key

GOOD_APP = """#!/bin/sh
echo "VERSION $@" >>"{log}"
case "$1" in --self-check) exit 0 ;; --version) echo VERSION; exit 0 ;; esac
printf 'VERSION\\n' >"{base}/last_good"
exit 0
"""


class FakeGitHub:
    def __init__(self, body: bytes = b"new app", version: str = "0.2.0") -> None:
        self.body = body
        self.version = version
        self.sums = f"{hashlib.sha256(body).hexdigest()}  {ASSET}\n"
        self.length = len(body)
        self.break_after: int | None = None

    def open(self, url):
        if "api.github.com" in url:
            data = [
                {"tag_name": f"v{self.version}", "body": "Notes", "assets": [
                    {"name": ASSET, "browser_download_url": "app"},
                    {"name": "SHA256SUMS", "browser_download_url": "sums"}]},
                {"tag_name": "v9.9.9", "draft": True},
                {"tag_name": "v8.0.0", "assets": []},
                {"tag_name": "nightly"},
            ]
            raw = json.dumps(data).encode()
        elif url == "sums":
            raw = self.sums.encode()
        else:
            return Breaking(self.body, self.break_after), self.length
        return io.BytesIO(raw), len(raw)


class Breaking(io.BytesIO):
    def __init__(self, body: bytes, limit: int | None) -> None:
        super().__init__(body)
        self.limit = limit

    def read(self, size=-1):
        if self.limit is not None:
            if self.tell() >= self.limit:
                raise ConnectionResetError("cable pulled")
            size = min(size, self.limit - self.tell())
        return super().read(size)


@pytest.fixture
def store(paths) -> VersionStore:
    out = VersionStore(paths)
    install(out, "0.1.0")
    Settings().save(paths.settings)
    write_atomic(paths.unit, "unit for 0.1.0\n")
    return out


def install(store: VersionStore, version: str, body: str = "old app") -> None:
    source = store.paths.data.parent / "source"
    write_atomic(source, body)
    store.add_file(source, version)
    write_atomic(store.paths.data / "current", version + "\n")
    write_atomic(store.paths.data / "last_good", version + "\n")


def get(store, hub, **kw):
    kw.setdefault("self_check", lambda _a, _v: None)
    download(store, releases(hub)[0], hub, **kw)


def assert_untouched(store):
    assert store.current == store.last_good == "0.1.0"
    assert store.app("0.1.0").read_text() == "old app"
    assert [s.version for s in store.list()] == ["0.1.0"]
    assert not list(store.root.glob(".staging-*"))


def test_version_order():
    names = ["0.1.0rc1", "0.1.0", "0.1.0a2", "0.10.0", "0.2.0", "0.1.0rc10", "0.1.0b1"]
    assert sorted(names, key=sort_key) == [
        "0.1.0a2", "0.1.0b1", "0.1.0rc1", "0.1.0rc10", "0.1.0", "0.2.0", "0.10.0"]
    for bad in ("", "1.0", "../1.0.0", "1.0.0/..", "v1.0.0", "1.0.0-rc1"):
        with pytest.raises(VersionError):
            sort_key(bad)


def test_good_update_is_pending_until_confirmed(store):
    get(store, FakeGitHub())
    assert (store.current, store.last_good) == ("0.2.0", "0.1.0")
    assert store.app("0.2.0").read_bytes() == b"new app"
    assert store.app("0.2.0").stat().st_mode & 0o777 == 0o755
    assert store.confirm("0.2.0") and store.last_good == "0.2.0"
    assert not store.confirm("0.2.0")


def test_interrupted_update(store):
    hub = FakeGitHub(b"x" * 1000)
    hub.break_after = 400
    with pytest.raises(UpdateError, match="interrupted"):
        get(store, hub)
    assert_untouched(store)


def test_short_download(store):
    hub = FakeGitHub()
    hub.length = 5000
    with pytest.raises(UpdateError, match="interrupted"):
        get(store, hub)
    assert_untouched(store)


def test_bad_checksum(store):
    hub = FakeGitHub()
    hub.sums = f"{'0' * 64}  {ASSET}\n"
    with pytest.raises(UpdateError, match="checksum"):
        get(store, hub)
    assert_untouched(store)


def test_missing_checksum(store):
    hub = FakeGitHub()
    hub.sums = f"{'0' * 64}  something-else\n"
    with pytest.raises(UpdateError, match="no checksum"):
        get(store, hub)
    assert_untouched(store)


def test_failed_self_check(store):
    def broken(_app, _version):
        raise UpdateError("does not start")

    with pytest.raises(UpdateError):
        get(store, FakeGitHub(), self_check=broken)
    assert_untouched(store)


def test_cancelled(store):
    with pytest.raises(UpdateError, match="cancelled"):
        get(store, FakeGitHub(), cancelled=lambda: True)
    assert_untouched(store)


def test_power_cut_leftovers_are_cleaned(store):
    (store.staging() / "app.AppImage").write_text("half")
    assert store.current == "0.1.0" and len(store.list()) == 1
    get(store, FakeGitHub())
    assert not list(store.root.glob(".staging-*"))


def test_older_version_is_refused(store):
    with pytest.raises(UpdateError, match="not newer"):
        get(store, FakeGitHub(version="0.0.9"))
    assert_untouched(store)


def test_self_check_runs_the_file(tmp_path):
    app = tmp_path / "app"
    write_atomic(app, '#!/bin/sh\n[ "$1" = --version ] && echo 0.2.0\nexit 0\n', 0o755)
    updater.run_self_check(app, "0.2.0")
    with pytest.raises(UpdateError):
        updater.run_self_check(app, "0.3.0")
    write_atomic(app, "not a program", 0o755)
    with pytest.raises(UpdateError):
        updater.run_self_check(app, "0.2.0")


def test_prereleases_are_opt_in():
    found = releases(FakeGitHub(version="0.2.0rc1"))
    assert newer(found, False, "0.1.0") is None
    assert newer(found, True, "0.1.0") is not None
    assert newer(found, False, "0.1.0rc1") is not None  # already testing
    assert newer(found, True, "0.2.0") is None


@pytest.mark.parametrize("url", [
    "http://github.com/x", "https://evil.example/x", "https://github.com.evil.example/x",
    "file:///etc/passwd", "https://notgithubusercontent.com/x"])
def test_only_github_over_https(url):
    with pytest.raises(UpdateError):
        updater.HttpsFetcher().open(url)


def test_three_versions_are_kept(store):
    for version in ("0.2.0", "0.3.0", "0.4.0", "0.5.0"):
        get(store, FakeGitHub(version=version))
        store.confirm(version)
    assert [s.version for s in store.list()] == ["0.5.0", "0.4.0", "0.3.0"]


def test_revert_restores_settings_and_service(store):
    paths = store.paths
    Settings(off_on_sleep=False).save(paths.settings)
    get(store, FakeGitHub())
    store.confirm("0.2.0")
    write_atomic(paths.unit, "unit for 0.2.0\n")
    Settings(off_on_sleep=True, prereleases=True).save(paths.settings)
    assert store.revert("0.1.0") is True
    assert store.current == store.last_good == "0.1.0"
    assert paths.unit.read_text() == "unit for 0.1.0\n"
    assert Settings.load(paths.settings) == Settings(off_on_sleep=False)
    store.revert("0.2.0")  # and forward again
    assert paths.unit.read_text() == "unit for 0.2.0\n"
    assert Settings.load(paths.settings).prereleases


def test_revert_refuses_missing_and_failed(store):
    with pytest.raises(VersionError):
        store.revert("0.0.1")
    install(store, "0.2.0")
    store.mark_failed("0.1.0")
    with pytest.raises(VersionError, match="did not start"):
        store.revert("0.1.0")


# --- launcher -------------------------------------------------------------------------------


@pytest.fixture
def launcher(store):
    base = store.paths.data
    write_atomic(store.paths.launcher, _asset("launcher.sh"), 0o755)

    def app(version: str, script: str | None = None) -> None:
        text = (script or GOOD_APP).replace("{log}", str(base / "log")).replace("{base}", str(base))
        path = store.app(version)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, text.replace("VERSION", version), 0o755)

    def run(*args: str) -> tuple[int, list[str]]:
        (base / "log").unlink(missing_ok=True)
        done = subprocess.run([store.paths.launcher, *args], timeout=30, check=False)
        log = base / "log"
        return done.returncode, log.read_text().splitlines() if log.exists() else []

    app("0.1.0")
    return app, run


def test_launcher_starts_current(launcher):
    _, run = launcher
    assert run("a b") == (0, ["0.1.0 a b"])


def test_launcher_proves_a_new_version(launcher, store):
    app, run = launcher
    app("0.2.0")
    store.activate_new("0.2.0")
    assert run("--agent") == (0, ["0.1.0 --agent"])  # the service waits for proof
    write_atomic(store.paths.data / "last_good", "0.1.0\n")
    assert run() == (0, ["0.2.0 --self-check", "0.2.0 "])
    assert store.last_good == "0.2.0"


@pytest.mark.parametrize("script", [
    "#!/bin/sh\nexit 1\n",
    '#!/bin/sh\n[ "$1" = --self-check ] && exit 0\nexit 139\n',  # passes, then crashes
    "damaged",
])
def test_launcher_falls_back(launcher, store, script):
    app, run = launcher
    app("0.2.0", script)
    store.activate_new("0.2.0")
    code, log = run()
    assert code == 0 and log == ["0.1.0 --after-fallback 0.2.0"]
    assert store.current == store.last_good == "0.1.0"


def test_launcher_survives_damaged_markers(launcher, store):
    _, run = launcher
    for text in ("", "../../evil\n", "9.9.9\n", "\x00\xff"):
        (store.paths.data / "current").write_text(text, encoding="latin-1")
        (store.paths.data / "last_good").write_text(text, encoding="latin-1")
        assert run()[0] == 0
        assert store.current == "0.1.0"


def test_launcher_without_any_version(launcher, store):
    _, run = launcher
    store.app("0.1.0").unlink()
    assert run()[0] == 1
