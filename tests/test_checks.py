from __future__ import annotations

import pytest

from steamos_tv_control import sim
from steamos_tv_control.checks import Status, diagnose
from steamos_tv_control.host import Host


def snapshot(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


@pytest.mark.parametrize(
    ("name", "failed", "unknown"),
    [
        ("good", set(), set()),
        ("native-off", {"usb_wake"}, set()),
        ("no-adapter", {"cec_device"}, {"cec_address", "tv"}),
        ("silent", {"tv"}, set()),
        ("bad-address", {"cec_address"}, {"tv"}),
        ("denied", {"cec_address"}, {"tv"}),
    ],
)
def test_scenarios(tmp_path, name, failed, unknown):
    world = sim.scenario(name, tmp_path / "root")
    before = snapshot(world.root)
    diag = diagnose(Host(world.root), world.tv, world.native)
    assert {c.id for c in diag.checks if c.status is Status.FAIL} == failed
    assert {c.id for c in diag.checks if c.status is Status.UNKNOWN} == unknown
    assert all(c.fix for c in diag.checks if c.status is Status.FAIL)
    # Diagnosis changes nothing: no files, no settings, no commands that affect the TV.
    assert snapshot(world.root) == before
    assert world.native.writes == [] and world.tv.log == []


def test_details_match_the_owners_pc(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    diag = diagnose(Host(world.root), world.tv, world.native)
    assert "Radeon RX 9060 XT" in diag.get("gpu").detail
    assert "2026) puck (28de:1304" in diag.get("controller").detail
    assert "3840x2160 at 60, 50, 30 Hz" in diag.get("modes").detail
    assert "120" not in diag.get("modes").detail
    assert "usb1 disabled" in diag.get("usb_wake").detail


def test_other_controller_is_named(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    sim.build_root(world.root, usb_id="28de:1142")
    check = diagnose(Host(world.root), world.tv, world.native).get("controller")
    assert check.status is Status.UNKNOWN and "Steam Controller (2015)" in check.detail


def test_disabled_usb_controller_fails(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    sim.build_root(world.root, pci_wakeup="disabled")
    assert diagnose(Host(world.root), world.tv, world.native).status("usb_wake") is Status.FAIL


def test_competing_tool_is_reported(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    unit = world.root / "etc/systemd/system/cec-sleep.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("")
    assert diagnose(Host(world.root), world.tv, world.native).status("conflicts") is Status.FAIL


def test_quiet_tv_is_not_called_broken(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    world.tv.reports_power = False
    check = diagnose(Host(world.root), world.tv, world.native).get("tv")
    assert check.status is Status.PASS and "does not say" in check.detail


def test_empty_system_gives_unknown_not_a_crash(tmp_path):
    world = sim.scenario("no-adapter", tmp_path / "root")
    diag = diagnose(Host(tmp_path / "nothing"), world.tv, world.native)
    assert diag.status("steamos") is Status.UNKNOWN
    assert diag.status("sleep") is Status.UNKNOWN


def test_competing_user_service_is_reported(tmp_path):
    world = sim.scenario("good", tmp_path / "root")
    units = tmp_path / "units"
    units.mkdir()
    (units / "steamos-cec-steam-button.service").write_text("")
    diag = diagnose(Host(world.root, units), world.tv, world.native)
    assert diag.status("conflicts") is Status.FAIL


def test_host_programs_do_not_inherit_bundled_libraries(monkeypatch):
    from steamos_tv_control.host import clean_env

    for key, value in {"LD_LIBRARY_PATH": "/tmp/bundle", "LD_LIBRARY_PATH_ORIG": "/opt/x",
                       "_PYI_ARCHIVE_FILE": "x", "QT_PLUGIN_PATH": "x"}.items():
        monkeypatch.setenv(key, value)
    env = clean_env()
    assert env["LD_LIBRARY_PATH"] == "/opt/x"
    assert not {"_PYI_ARCHIVE_FILE", "QT_PLUGIN_PATH", "LD_LIBRARY_PATH_ORIG"} & set(env)
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG")
    assert "LD_LIBRARY_PATH" not in clean_env()
