from __future__ import annotations

import os
import re
import subprocess
from dataclasses import replace

import pytest

from steamos_tv_control import __version__, rootsteps, sim
from steamos_tv_control.checks import diagnose
from steamos_tv_control.host import Host
from steamos_tv_control.installer import Installer, InstallError
from steamos_tv_control.store import Settings, write_atomic


class Setup:
    def __init__(self, name, tmp_path, paths) -> None:
        self.world = sim.scenario(name, tmp_path / "root")
        self.host = Host(self.world.root)
        self.paths = paths
        self.app = tmp_path / "download.AppImage"
        self.app.write_text("app")
        self.installer = Installer(
            paths, self.host, self.world.native, self.world.systemctl,
            sim.sim_root_run(self.world.root),
        )

    def plan(self, method="native"):
        diag = diagnose(self.host, self.world.tv, self.world.native)
        return self.installer.plan(diag, method)

    def install(self, method="native"):
        return self.installer.apply(self.plan(method), self.app)

    def puck(self):
        return (self.world.root / "sys/bus/usb/devices/1-5/power/wakeup").read_text().strip()


@pytest.fixture
def make(tmp_path, paths):
    return lambda name="native-off": Setup(name, tmp_path, paths)


def tree(folder):
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in folder.rglob("*") if p.is_file() and not p.is_symlink()
    }


def test_plan_lists_everything_and_changes_nothing(make):
    s = make()
    before = tree(s.world.root)
    plan = s.plan()
    text = " ".join(f"{c.what} {c.detail}" for c in plan.changes)
    for part in ("launcher.sh", ".desktop", ".service", "off -> on", rootsteps.RULE_PATH,
                 rootsteps.KEEP_PATH, __version__):
        assert part in text
    assert [c.admin for c in plan.changes].count(True) == 2
    assert tree(s.world.root) == before and not s.paths.data.exists()
    assert s.world.native.writes == []


def test_every_file_written_was_in_the_plan(make):
    s = make()
    planned = " ".join(c.detail for c in s.plan().changes)
    system_before = tree(s.world.root)
    s.install()
    for name in set(tree(s.world.root)) - set(system_before):
        assert "/" + name in planned or name == "var/lib/steamos-tv-control/previous"
    for path in (s.paths.launcher, s.paths.unit, s.paths.desktop, s.paths.icon):
        assert str(path) in planned and path.is_file()


def test_install_then_uninstall_restores_everything(make):
    s = make()
    system, state = tree(s.world.root), s.world.native.state
    assert s.install() == []
    assert s.installer.problems() == [] and s.plan().changes == []
    assert s.world.native.state.suspend_tv and s.puck() == "enabled"
    assert s.world.systemctl.enabled and s.world.systemctl.active
    assert s.installer.uninstall() == []
    assert tree(s.world.root) == system
    assert s.world.native.state == state
    assert not s.paths.data.exists() and not s.paths.unit.exists()
    assert not s.world.systemctl.enabled and not s.world.systemctl.active


def test_no_admin_step_when_steamos_already_allows_wake(make):
    s = make("good")
    assert not any(c.admin for c in s.plan().changes)
    s.install()
    assert not (s.world.root / rootsteps.RULE_PATH[1:]).exists()


def test_existing_files_are_backed_up_and_restored(make):
    s = make()
    write_atomic(s.paths.desktop, "someone else's")
    assert any("backed up" in c.what for c in s.plan().changes)
    s.install()
    s.install()  # a repair must not back up our own file over the original
    s.installer.uninstall()
    assert s.paths.desktop.read_text() == "someone else's"


def test_user_choice_made_after_install_is_kept_on_uninstall(make):
    s = make()
    s.install()
    s.world.native.write(True, False)
    chosen = s.world.native.state
    s.installer.uninstall()
    assert s.world.native.state == chosen


def test_update_that_removes_files_is_found_and_repaired(make):
    s = make()
    s.install()
    s.paths.unit.unlink()
    (s.world.root / rootsteps.RULE_PATH[1:]).unlink()
    s.world.systemctl.enabled = False
    s.world.native.state = replace(s.world.native.state, suspend_tv=False)
    found = " ".join(s.installer.problems())
    for word in ("service is missing", "not start by itself", "CEC settings", "wake rule"):
        assert word in found
    assert s.install() == []
    assert s.installer.problems() == []


def test_declined_password_keeps_the_rest_working(make):
    s = make()

    def refuse(*_):
        raise rootsteps.RootStepError("You closed the password window")

    s.installer.root_run = refuse
    warnings = s.install()
    assert "Controller wake was not set up" in warnings[0]
    assert s.world.systemctl.active and "root" not in s.installer.record


def test_failed_admin_uninstall_removes_nothing(make):
    s = make()
    s.install()

    def refuse(*_):
        raise rootsteps.RootStepError("closed")

    s.installer.root_run = refuse
    with pytest.raises(InstallError, match="Nothing was removed"):
        s.installer.uninstall()
    assert s.installer.problems() == []


def test_blocked_without_adapter_or_with_another_tool(make):
    s = make("no-adapter")
    assert s.plan().blocked
    with pytest.raises(InstallError):
        s.install()
    assert not s.paths.data.exists()


def test_app_method_turns_off_steamos_standby(make):
    s = make("good")
    s.install("app")
    assert s.world.native.state.suspend_tv is False
    assert s.world.native.state.wake_tv is True


def test_switching_behaviour_off_also_switches_steamos_off(make):
    s = make("good")
    s.install()
    Settings(off_on_sleep=False, on_at_wake=False).save(s.paths.settings)
    s.installer.match_native()
    assert s.world.native.state.suspend_tv is False and s.world.native.state.wake_tv is False
    assert s.installer.problems() == [] and s.plan().changes == []


def test_steamos_refusing_the_setting_is_reported(make):
    s = make()
    s.world.native.accepts = False
    assert "did not accept" in s.install()[0]


def test_running_from_source_leaves_no_half_install(make):
    s = make()
    with pytest.raises(InstallError, match="AppImage"):
        s.installer.apply(s.plan(), None)
    assert not s.installer.installed and not s.paths.data.exists()


def test_missing_password_is_explained_before_the_step(make, monkeypatch):
    s = make()
    monkeypatch.setattr(s.host, "has_password", lambda: False)
    assert "passwd" in s.plan().note
    monkeypatch.setattr(s.host, "has_password", lambda: True)
    assert s.plan().note == ""


def test_app_method_is_explained(make):
    assert "instead" in make("good").plan("app").note


def test_unit_file_is_valid(make, tmp_path):
    s = make()
    s.install()
    text = s.paths.unit.read_text()
    assert f'ExecStart="{s.paths.launcher}" --agent' in text


# --- the admin script -----------------------------------------------------------------------


def root_script(root, *args):
    return subprocess.run(
        ["/bin/sh", "-c", rootsteps.script(str(root)), "x", *args], capture_output=True, text=True,
        check=False,
    )


@pytest.mark.parametrize("args", [
    ("install", '28de:1304"', "none"), ("install", "28de:13zz", "none"), ("install", "", "none"),
    ("install", "28de:1304:1", "none"), ("install", "28de:1304", "../../etc"),
    ("install", "28de:1304", '0000:0c:00.0"'), ("other", "28de:1304", "none"),
    ("install", "28de:1304\nRUN", "none"),
])
def test_admin_script_refuses_odd_input(make, args):
    s = make()
    before = tree(s.world.root)
    assert root_script(s.world.root, *args).returncode != 0
    assert tree(s.world.root) == before


def test_admin_script_will_not_touch_a_foreign_file_or_link(make, tmp_path):
    s = make()
    rule = s.world.root / rootsteps.RULE_PATH[1:]
    rule.parent.mkdir(parents=True)
    rule.write_text("not ours\n")
    assert root_script(s.world.root, "install", "28de:1304", "none").returncode == 3
    assert rule.read_text() == "not ours\n"
    rule.unlink()
    victim = tmp_path / "victim"
    victim.write_text("# Managed by SteamOS TV Control\nkeep")
    rule.symlink_to(victim)
    assert root_script(s.world.root, "uninstall", "none", "none").returncode == 3
    assert victim.exists()


def test_admin_script_uninstall_ignores_a_tampered_note(make):
    s = make()
    root_script(s.world.root, "install", "28de:1304", "none")
    target = s.world.root / "etc/os-release"
    before = target.read_bytes()
    note = s.world.root / "var/lib/steamos-tv-control/previous"
    note.write_text(
        "/etc/os-release enabled\n"
        "/sys/bus/usb/devices/../../../../etc/os-release/power/wakeup enabled\n"
        "/sys/bus/usb/devices/1-5/power/wakeup rm -rf\n"
    )
    assert root_script(s.world.root, "uninstall", "none", "none").returncode == 0
    assert target.read_bytes() == before


def test_admin_script_files(make):
    s = make()
    s.world.root.joinpath("sys/bus/pci/devices/0000:0c:00.0/power/wakeup").write_text("disabled\n")
    assert root_script(s.world.root, "install", "28de:1304", "0000:0c:00.0").returncode == 0
    rule = s.world.root / rootsteps.RULE_PATH[1:]
    lines = [ln for ln in rule.read_text().splitlines() if not ln.startswith("#")]
    pattern = r'(\w+(\{[\w/]+\})?(==|=)"[^"]*"(, )?)+'
    assert len(lines) == 2 and all(re.fullmatch(pattern, ln) for ln in lines)
    keep = s.world.root / rootsteps.KEEP_PATH[1:]
    kept = [ln for ln in keep.read_text().splitlines() if not ln.startswith("#")]
    assert kept == [rootsteps.RULE_PATH, rootsteps.KEEP_PATH]
    for path in (rule, keep):
        assert path.stat().st_mode & 0o777 == 0o644 and path.stat().st_uid == os.geteuid()


def test_admin_script_uses_no_network_or_user_files():
    text = rootsteps.script()
    for word in ("curl", "wget", "http", "/home", "$HOME", "pacman", "steamos-readonly", "eval"):
        assert word not in text
