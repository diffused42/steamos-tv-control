"""The real service process on a private D-Bus, with stand-ins for SteamOS's services."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fakebus import FakeCecd, FakeLogind, FakeManager
from steamos_tv_control.agent import Lock, real_engine
from steamos_tv_control.cec import CecdBackend, CecError, NoDevice, Power
from steamos_tv_control.livetest import LiveTest
from steamos_tv_control.native import SteamOsNative
from steamos_tv_control.sim import SimTv
from steamos_tv_control.store import load_events

SRC = str(Path(__file__).parents[1] / "src")


class World:
    def __init__(self, tmp_path, paths) -> None:
        self.journal: list[str] = []
        self.paths = paths
        self.tmp = tmp_path
        self.parts: list = []
        self.logind = self.add(FakeLogind(self.journal))
        self.proc: subprocess.Popen | None = None

    def add(self, part):
        self.parts.append(part)
        return part

    def cecd(self, tv, **kw) -> FakeCecd:
        out = self.add(FakeCecd(tv, self.journal, **kw))
        self.manager = self.add(FakeManager(out))
        return out

    def agent(self) -> None:
        env = {**os.environ, "HOME": str(self.tmp / "home"), "PYTHONPATH": SRC,
               "XDG_RUNTIME_DIR": str(self.tmp / "run")}
        for key in ("XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            env.pop(key, None)
        app = os.environ.get("STC_APP")  # set in CI to test the packaged AppImage
        command = [app] if app else [sys.executable, "-m", "steamos_tv_control"]
        command.append("--agent")
        self.proc = subprocess.Popen(command, env=env)
        self.logind.wait_held()

    def event(self, name: str, seconds: float = 40) -> dict:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = [e for e in load_events(self.paths) if e["event"] == name]
            if found:
                return found[-1]
            time.sleep(0.1)
        raise AssertionError(f"no {name} event")

    def close(self) -> None:
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
        for part in reversed(self.parts):
            part.close()


@pytest.fixture
def world(bus, tmp_path, paths):
    out = World(tmp_path, paths)
    yield out
    out.close()


def test_standby_is_sent_before_the_pc_suspends(world):
    tv = SimTv()
    world.cecd(tv, suspend_tv=False)
    world.agent()
    waited = world.logind.sleep()
    assert world.journal == ["standby", "suspended"]
    assert waited < 3 and tv.power is Power.STANDBY
    assert world.event("sleep")["code"] == "sent"


def test_only_one_sender_when_steamos_handles_sleep(world):
    world.cecd(SimTv())
    world.agent()
    world.logind.sleep()
    assert world.journal == ["suspended"]


def test_full_cycle_with_slow_adapter(world):
    tv = SimTv()
    world.cecd(tv, suspend_tv=False, wake_tv=False)
    world.agent()
    world.logind.sleep()
    tv.ready_after, tv.address_after, tv.showing_pc = 1.5, 3.0, False
    tv.resume()
    world.logind.wake()
    assert world.event("wake")["code"] == "confirmed"
    sent = [entry for entry in world.journal if entry != "refresh"]
    assert sent == ["standby", "suspended", "resumed", "wake", "active_source"]
    assert tv.power is Power.ON and tv.showing_pc
    world.logind.wait_held()  # ready for the next sleep


def test_ten_cycles(world):
    tv = SimTv(turn_on_seconds=0.2)
    world.cecd(tv, suspend_tv=False, wake_tv=False)
    world.agent()
    for count in range(1, 11):
        world.logind.wait_held()
        world.logind.sleep()
        assert tv.power is Power.STANDBY
        world.logind.wake()
        end = time.monotonic() + 15
        while sum(e["event"] == "wake" for e in load_events(world.paths)) < count:
            assert time.monotonic() < end
            time.sleep(0.05)
        assert tv.power is Power.ON
    assert world.journal.count("standby") == 10


@pytest.mark.parametrize(
    ("kind", "showing", "expected"),
    [("power-off", True, ["standby", "down"]), ("reboot", True, ["down"]),
     ("power-off", False, ["down"]), (None, True, ["down"])],
)
def test_shutdown_and_reboot(world, kind, showing, expected):
    world.cecd(SimTv(showing_pc=showing))
    world.agent()
    assert world.logind.shutdown(kind) < 3
    assert world.journal == expected


def test_stuck_cec_service_does_not_block_sleep(world):
    world.agent()  # cecd is not running at all
    assert world.logind.sleep() < 3
    assert world.journal == ["suspended"]


def test_quick_sleep_after_wake(world):
    tv = SimTv(power=Power.STANDBY, wakes_ignored=99)
    world.cecd(tv, suspend_tv=False, wake_tv=False)
    world.agent()
    world.logind.wake()
    time.sleep(1)
    assert world.logind.sleep() < 5
    sent = len(world.journal)
    time.sleep(2)
    assert len(world.journal) == sent  # nothing more after going back to sleep


def test_backend_against_cecd(world):
    tv = SimTv(phys=0x2000)
    world.cecd(tv)
    backend = CecdBackend()
    assert backend.physical_address() == 0x2000
    assert backend.logical_addresses() == [4]
    assert backend.is_active() is True and backend.tv_present()
    assert backend.tv_power() is Power.ON and backend.tv_name() == "TV"
    tv.answers = False
    assert not backend.tv_present() and backend.tv_power() is None
    tv.device = False
    with pytest.raises(NoDevice):
        backend.physical_address()


def test_backend_without_cecd(bus):
    with pytest.raises(CecError):
        CecdBackend().physical_address()
    assert SteamOsNative().read().running is False


def test_native_settings_and_the_reset_bug(world):
    cecd = world.cecd(SimTv())
    native = SteamOsNative()
    assert not native.read().out_of_step
    cecd.config["SuspendTv"] = False  # issue 2916: the screen still shows "on"
    assert native.read().out_of_step
    state = native.write(True, True)
    assert cecd.config["SuspendTv"] and not state.out_of_step


def test_older_steamos_manager(world):
    cecd = world.add(FakeCecd(SimTv(), world.journal, wake_tv=False, suspend_tv=False))
    world.add(FakeManager(cecd, version=1))
    state = SteamOsNative().read()
    assert state.control == "HdmiCec1" and not state.out_of_step
    assert SteamOsNative().write(True, False).wake_tv is True


@pytest.mark.parametrize("service_running", [False, True])
def test_live_sleep_test(world, service_running):
    """The app handles the test itself, or lets the installed service do it. Never both."""
    tv = SimTv(turn_on_seconds=0.2)
    world.cecd(tv, suspend_tv=False, wake_tv=False)
    if service_running:
        world.agent()
    test = LiveTest(CecdBackend(), world.paths, real_engine(world.paths), sleep_timeout=30)
    result = test.run_sleep(lambda _: None)
    assert result.ok, result.text
    assert (result.sleep_handler, result.wake_outcome) == ("sent", "confirmed")
    assert world.journal.count("standby") == 1 and world.logind.suspend_calls == 1


def test_lock_is_exclusive(paths):
    first, second = Lock(paths.lock), Lock(paths.lock)
    assert first.acquire(wait=False) and not second.acquire(wait=False)
    first.release()
    assert second.acquire(wait=False)
    second.release()


def test_hung_steamos_manager_does_not_eat_the_sleep_window(world):
    tv = SimTv()
    world.cecd(tv, suspend_tv=False)
    world.manager.lock.acquire()  # it receives calls but never answers
    try:
        world.agent()
        assert world.logind.sleep() < 3
        assert world.journal == ["standby", "suspended"]
    finally:
        world.manager.lock.release()


def test_refused_setting_does_not_crash(world):
    world.cecd(SimTv(), suspend_tv=False)

    def refuse(*_):
        raise LookupError("no")

    original = world.manager.handle
    world.manager.handle = lambda p, i, m, b: refuse() if m == "Set" else original(p, i, m, b)
    assert SteamOsNative().write(True, True).suspend_tv is False


def test_input_test_then_sleep_then_wake_like_the_owner_did(world):
    """Both faults found on real hardware, through the real service interfaces."""
    tv = SimTv(turn_on_seconds=0.2, loses_cec_in_sleep=True)
    world.cecd(tv, suspend_tv=False, wake_tv=False)
    test = LiveTest(CecdBackend(), world.paths, real_engine(world.paths), sleep_timeout=40)
    tv.pick_input_by_remote(False)
    assert test.run_input(lambda _: None, wait=0.1).ok
    assert tv.showing_pc and tv.is_active()
    original = world.logind.wake

    def wake() -> None:
        tv.resume()
        original()

    world.logind.wake = wake
    result = test.run_sleep(lambda _: None)
    assert (result.sleep_handler, result.wake_outcome) == ("sent", "confirmed"), result.text
    assert tv.power is Power.ON
    assert [e["event"] for e in load_events(world.paths)] == ["sleep", "wake"]
